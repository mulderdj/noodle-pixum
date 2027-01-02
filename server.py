"""Album maker for Noodle Gallery / Immich: design freely, export a Pixum .mcfx, a PDF or JPEGs."""
import asyncio
import base64
import errno
import hashlib
import io
import json
import logging
import os
import re
import secrets
import shutil
import sqlite3
import tempfile
import threading
import time
import uuid
import zipfile
import zlib
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from lxml import etree
from PIL import Image
from pydantic import BaseModel, Field, StringConstraints, ValidationError
from starlette.background import BackgroundTask

import adjust
import artwork
import exporter
import pdf_writer
import resize
import safekeeping
import shops
from mcfx_writer import Album

URL = os.environ.get('NOODLE_URL', '').rstrip('/')
KEY = os.environ.get('NOODLE_API_KEY', '')
PASSWORD = os.environ.get('APP_PASSWORD', '')
LISTEN = os.environ.get('LISTEN', '').strip('[]')  # set by docker-compose.yml
OPEN_PROXY = os.environ.get('ALLOW_UNAUTHENTICATED_PROXY') == '1'
DATA = Path(os.environ.get('DATA_DIR', 'data'))
MAX_TEMPLATE = 300 * 1024 * 1024
MAX_BACKUP = 2 * 1024 ** 3

noodle = httpx.AsyncClient(base_url=f'{URL}/api', headers={'x-api-key': KEY}, timeout=60)


@asynccontextmanager
async def lifespan(_):
    await asyncio.to_thread(safekeeping.sweep, DATA)
    yield
    await noodle.aclose()
    await artwork.web.aclose()


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


def hide_links(record):
    """Who can read the log must not get the links of shared albums with it."""
    record.args = tuple(re.sub(r'(/share/[^/]*/)[^/?]+', r'\1[hidden]', a) if isinstance(a, str)
                        else a for a in record.args or ())
    return True


logging.getLogger('uvicorn.access').addFilter(hide_links)
jobs = {}
# Some requests run in threads of their own. Whoever reads a file and writes it back holds the lock
# of that album, and never during an `await`, because others then wait for it on the event loop.
album_locks, layouts_lock, restore_lock = defaultdict(threading.RLock), threading.RLock(), threading.Lock()


def locked(project):
    return album_locks[str(project)]


tries = defaultdict(list)  # (what, visitor) -> when


def too_many(what, visitor, count=False, limit=20, seconds=60):
    """Did this visitor do this too often in the last minute? `count` adds one try."""
    now = time.monotonic()
    recent = [t for t in tries[what, visitor] if now - t < seconds]
    if count:
        recent.append(now)
    if recent:
        tries[what, visitor] = recent
    else:
        del tries[what, visitor]
    return len(recent) >= limit


# What the shared page needs, besides its own addresses. There is nothing private in these.
PUBLIC = re.compile(r'/(?:healthz|style\.css|view\.js|draw\.js|adjust\.js|geometry\.js|'
                    r'fonts/[\w-]+\.woff2|fonts/print/[\w-]+\.ttf)')

Color = Annotated[str, Field(pattern=r'^#[0-9a-fA-F]{6}$')]
Place = Annotated[float, Field(ge=-2000, le=2000, allow_inf_nan=False)]
Size = Annotated[float, Field(ge=1, le=2000, allow_inf_nan=False)]
Unit = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


Amount = Annotated[float, Field(ge=-100, le=100, allow_inf_nan=False)]


class Adjust(BaseModel):
    exposure: Amount = 0
    contrast: Amount = 0
    shadows: Amount = 0
    highlights: Amount = 0
    warmth: Amount = 0
    saturation: Amount = 0
    sharpness: Annotated[float, Field(ge=0, le=100)] = 0
    bw: bool = False


class Item(BaseModel):
    id: str = Field(max_length=40)
    type: Literal['photo', 'text', 'shape']
    x: Place
    y: Place
    w: Size
    h: Size
    r: Annotated[float, Field(ge=-3600, le=3600, allow_inf_nan=False)] = 0
    asset: uuid.UUID | None = None
    fx: Unit = 0.5
    fy: Unit = 0.5
    zoom: Annotated[float, Field(ge=1, le=10)] = 1
    borderWidth: Annotated[float, Field(ge=0, le=50)] = 0
    borderColor: Color = '#ffffff'
    radius: Annotated[float, Field(ge=0, le=500)] = 0
    opacity: Unit = 1
    shadow: bool = False
    adjust: Adjust | None = None
    text: str = Field('', max_length=20000)
    font: str = Field('Arial', pattern=r'^[\w .-]{1,60}$')
    size: Annotated[int, Field(ge=4, le=400)] = 14
    color: Color = '#000000'
    align: Literal['left', 'center', 'right'] = 'left'
    valign: Literal['top', 'middle', 'bottom'] = 'top'
    bold: bool = False
    italic: bool = False
    style: str | None = Field(None, max_length=40)  # the id of a TextStyle


class Backdrop(BaseModel):
    asset: uuid.UUID
    fx: Unit = 0.5
    fy: Unit = 0.5
    zoom: Annotated[float, Field(ge=1, le=10)] = 1
    opacity: Unit = 1
    adjust: Adjust | None = None


class Background(BaseModel):
    left: Color | None = None
    right: Color | None = None
    images: dict[Literal['left', 'right', 'both'], Backdrop] = {}


class Spread(BaseModel):
    background: Background = Background()
    items: list[Item] = Field([], max_length=300)


class Photo(BaseModel):
    id: uuid.UUID
    name: str = Field('', max_length=500)
    w: int | None = None
    h: int | None = None
    taken: str = Field('', max_length=40)


class TextStyle(BaseModel):
    """A look that texts share. The texts hold the values too, so an export can ignore it."""
    id: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=60)
    font: str = Field('Arial', pattern=r'^[\w .-]{1,60}$')
    size: Annotated[int, Field(ge=4, le=400)] = 14
    color: Color = '#000000'
    bold: bool = False
    italic: bool = False
    align: Literal['left', 'center', 'right'] = 'left'


class Lines(BaseModel):
    x: list[Place] = Field([], max_length=50)
    y: list[Place] = Field([], max_length=50)


class Guides(BaseModel):
    """Lines to align to, in mm. They are the same on all pages and are not printed."""
    pages: Lines = Lines()
    cover: Lines = Lines()


class Layout(BaseModel):
    """A saved arrangement of frames, texts and colour blocks, for a space of w by h mm."""
    id: uuid.UUID = Field(default_factory=uuid.uuid4)
    name: str = Field(min_length=1, max_length=60)
    w: Size
    h: Size
    items: list[Item] = Field(min_length=1, max_length=100)


Millimetres = Annotated[float, Field(ge=50, le=1500, allow_inf_nan=False)]
Bleed = Annotated[float, Field(ge=0, le=30, allow_inf_nan=False)]


class Print(BaseModel):
    """Who prints the book, and in what sizes; shops.py explains the choices."""
    shop: Literal[tuple(shops.SHOPS)]
    format: Literal['pdf', 'jpg']
    layout: Literal['single', 'double']
    cover: Literal['ends', 'apart', 'none']
    inner: bool
    width: Millimetres
    height: Millimetres
    bleed: Bleed
    coverWidth: Millimetres
    coverHeight: Millimetres
    coverBleed: Bleed


PageKey = Annotated[str, Field(pattern=r'^(cover|\d{1,3})$')]


class Comment(BaseModel):
    page: PageKey
    name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=60)] = ''
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class StoredComment(Comment):
    id: uuid.UUID
    near: list[Annotated[str, Field(max_length=40)]] = Field([], max_length=300)
    at: Annotated[float, Field(ge=0, le=1e11)]
    done: bool = False


class Art(BaseModel):
    """The facts artwork.keep stores beside an image, checked when a backup is restored."""
    id: uuid.UUID
    source: str = Field(max_length=40)
    name: str = Field(max_length=1000)
    by: str = Field(max_length=1000)
    license: str = Field(max_length=200)
    licenseUrl: str = Field(max_length=2000)
    page: str = Field(max_length=2000)
    credit: bool
    w: int
    h: int
    added: float


class Design(BaseModel):
    rev: int
    by: str = Field('', max_length=40)  # the window that saves
    name: str = Field(min_length=1, max_length=200)
    photos: list[Photo] = Field([], max_length=10000)
    adjust: Adjust | None = None  # for every photo in the book
    guides: Guides | None = None
    styles: list[TextStyle] | None = Field(None, max_length=50)
    print: Print | None = None  # None for Pixum
    spreads: dict[PageKey, Spread]


@app.middleware('http')
async def guard(request: Request, call_next):
    if not PASSWORD and LISTEN not in ('', 'localhost', '::1') and not LISTEN.startswith('127.'):
        return Response('Other devices can reach this app, so it needs a password. '
                        'Set APP_PASSWORD in .env and start it again.', 503)
    if not PASSWORD and not OPEN_PROXY and \
            (request.headers.get('x-forwarded-for') or request.headers.get('forwarded')):
        return Response('This app is behind a proxy, so it needs a password. Set APP_PASSWORD in '
                        '.env and start it again. If the proxy asks for a login itself, set '
                        'ALLOW_UNAUTHENTICATED_PROXY=1 instead.', 503)
    # The path that the routes see; `request.url` also depends on headers of the visitor.
    path = request.scope['path']
    shared = path.startswith('/share/')
    if shared and request.method not in ('GET', 'HEAD'):
        size = request.headers.get('content-length', '')
        if not size.isdecimal() or int(size) > 20000:
            return Response(status_code=413)
    claude = path.startswith('/claude/')  # has a key of its own; see `with_key`
    if claude and request.method not in ('GET', 'HEAD'):
        size = request.headers.get('content-length', '')
        if not size.isdecimal() or int(size) > 5e6:
            return Response(status_code=413)
    if PASSWORD and not shared and not claude and not PUBLIC.fullmatch(path):
        visitor, login = request.client and request.client.host, request.headers.get('authorization')
        if login and too_many('login', visitor):
            return Response('Too many wrong passwords. Try again in a minute', 429,
                            {'Retry-After': '60'})
        try:
            given = base64.b64decode((login or '')[6:]).split(b':', 1)[1]
        except (ValueError, IndexError):
            given = b''
        if not secrets.compare_digest(given, PASSWORD.encode()):
            if login:  # browsers first ask without one
                too_many('login', visitor, count=True)
            return Response(status_code=401, headers={'WWW-Authenticate': 'Basic realm="Albums"'})
    if request.method not in ('GET', 'HEAD') and \
            request.headers.get('sec-fetch-site', 'same-origin') not in ('same-origin', 'none'):
        return Response(status_code=403)
    response = await call_next(request)
    response.headers['Content-Security-Policy'] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "frame-ancestors 'none'")
    response.headers['X-Content-Type-Options'] = 'nosniff'
    if shared:
        response.headers['Referrer-Policy'] = 'no-referrer'  # the address is the key
        response.headers['X-Robots-Tag'] = 'noindex'
    if (shared or claude or path.startswith('/api')) and 'cache-control' not in response.headers:
        response.headers['Cache-Control'] = 'no-store'
    return response


@app.get('/healthz')
async def healthz():
    return {'ok': True}


class Gone(HTTPException):
    """Noodle has no such thing (any more)."""


RETRY = .5, 1.5  # seconds to wait before asking again


async def ask(method, path, **kwargs):
    if not URL or not KEY:
        raise HTTPException(503, 'Set NOODLE_URL and NOODLE_API_KEY first')
    try:
        reply = await noodle.request(method, path, **kwargs)
    except httpx.HTTPError as error:
        raise HTTPException(502, f'Cannot reach Noodle Gallery: {type(error).__name__}') from error
    if reply.status_code in (401, 403):
        raise HTTPException(502, 'Noodle Gallery refused the API key. It needs album.read, '
                                 'asset.read, asset.view and asset.download')
    if reply.status_code != 200:
        raise (Gone if reply.status_code in (400, 404) else HTTPException)(
            502, f'Noodle Gallery answered {reply.status_code}')
    return reply


async def ask_json(method, path, **kwargs):
    try:
        return (await ask(method, path, **kwargs)).json()
    except ValueError as error:
        raise HTTPException(502, 'Noodle Gallery sent an unreadable answer') from error


@app.get('/api/albums')
async def albums():
    found = await ask_json('GET', '/albums')
    found.sort(key=lambda a: a.get('endDate') or a.get('createdAt') or '', reverse=True)
    return [{'id': a['id'], 'name': a['albumName'], 'count': a['assetCount']} for a in found]


def _facts(asset):
    """Size, and a mark that changes whenever the photo is edited in Noodle."""
    exif = asset.get('exifInfo') or {}
    mark = f'{asset.get("updatedAt")} {asset.get("thumbhash")}'
    size = asset.get('width'), asset.get('height')
    if not all(size):  # as the camera wrote it: possibly on its side
        size = exif.get('exifImageWidth'), exif.get('exifImageHeight')
        if str(exif.get('orientation')) in '5678':
            size = size[::-1]
    return {'w': size[0], 'h': size[1],
            'version': hashlib.sha256(mark.encode()).hexdigest()[:12]}


seen_faces = {}  # asset: (when, faces); they rarely change


async def faces(asset):
    """Faces as parts of the photo: [left, top, right, bottom]. None if Noodle does not tell."""
    when, known = seen_faces.get(asset, (0, None))
    if time.time() - when < 600:
        return known
    try:
        reply = await noodle.request('GET', '/faces', params={'id': str(asset)})
        if reply.status_code != 200:
            return None
        known = [[min(1, max(0, v)) for v in (
            f['boundingBoxX1'] / f['imageWidth'], f['boundingBoxY1'] / f['imageHeight'],
            f['boundingBoxX2'] / f['imageWidth'], f['boundingBoxY2'] / f['imageHeight'])]
            for f in reply.json() if f['imageWidth'] and f['imageHeight']]
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return None
    # Faces in the background do not matter for a layout.
    known = [f for f in known if f[2] - f[0] > .01 and f[3] - f[1] > .04]
    if len(seen_faces) > 20000:
        seen_faces.clear()
    seen_faces[asset] = time.time(), known
    return known


@app.post('/api/photos/check')
async def check_photos(ids: Annotated[list[uuid.UUID], Field(max_length=10000)]):
    """Current facts of photos already in an album, which ones are deleted, and whether Noodle did
    not tell about some."""
    limit, facts, missing, unreachable = asyncio.Semaphore(8), {}, [], []

    async def one(asset):
        async with limit:
            try:
                found = await ask_json('GET', f'/assets/{asset}')
            except Gone:
                return missing.append(str(asset))
            except HTTPException:
                return unreachable.append(str(asset))
            if found.get('isTrashed'):
                return missing.append(str(asset))
            exif = found.get('exifInfo') or {}
            # Only shown in the editor; an album does not store where its photos were taken.
            facts[str(asset)] = {**_facts(found), 'faces': await faces(asset), **{
                name: (exif.get(name) or '').strip()[:500]
                for name in ('city', 'state', 'country', 'description')}}
    await asyncio.gather(*map(one, ids))
    return {'facts': facts, 'missing': missing, 'unreachable': bool(unreachable)}


@app.get('/api/photos')
async def photos(album: uuid.UUID | None = None, page: int = 1):
    """One page of an album (oldest first), or of the whole library (newest first)."""
    query = {'type': 'IMAGE', 'withExif': True, 'size': 250, 'page': max(1, page),
             'order': 'asc' if album else 'desc'}
    if album:
        query['albumIds'] = [str(album)]
    found = (await ask_json('POST', '/search/metadata', json=query))['assets']
    items = []
    for asset in found['items']:
        items.append({'id': asset['id'], 'name': asset['originalFileName'], **_facts(asset),
                      'taken': asset.get('localDateTime') or ''})
    return {'items': items, 'next': int(found['nextPage']) if found.get('nextPage') else None}


@app.get('/api/image/{asset}')
async def image(asset: uuid.UUID, size: Literal['thumbnail', 'preview'] = 'thumbnail',
                v: str = ''):
    # `v` is the version in Noodle: a photo that was edited there gets another address.
    return await picture(asset, size, 'max-age=31536000, immutable' if v else 'no-cache')


async def picture(asset, size, keep):
    reply = await ask('GET', f'/assets/{asset}/thumbnail', params={'size': size, 'edited': 'true'})
    kind = reply.headers.get('content-type', '')
    if not kind.startswith('image/') or 'svg' in kind:
        raise HTTPException(502, 'Not an image')
    return Response(reply.content, media_type=kind, headers={'Cache-Control': f'private, {keep}'})


def folder_of(project: uuid.UUID):
    folder = DATA / 'projects' / str(project)
    if not (folder / 'project.json').exists():
        raise HTTPException(404, 'Album not found')
    return folder


def load(folder):
    return json.loads((folder / 'project.json').read_text(encoding='utf-8'))


@lru_cache(256)
def product_of(folder):
    """Read from the template, which never changes, so that older albums have it too."""
    try:
        return Album(folder / 'template.mcfx').product
    except (ValueError, sqlite3.Error, etree.XMLSyntaxError):
        return ''


def store(folder, data):
    safekeeping.write(folder / 'project.json', {**data, 'schemaVersion': safekeeping.SCHEMA})


@app.get('/api/projects')
def projects():
    found = [p for _, p in safekeeping.readable((DATA / 'projects').glob('*/project.json'))]
    found.sort(key=lambda p: p['saved'], reverse=True)
    return [{'id': p['id'], 'name': p['name'], 'saved': p['saved'], 'book': p['book'],
             'product': product_of(DATA / 'projects' / p['id'])}
            for p in found]


async def receive(request, path):
    """Store an uploaded empty book; return its sizes."""
    size = 0
    with open(path, 'wb') as out:
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_TEMPLATE:
                raise HTTPException(413, 'That template is too large')
            out.write(chunk)
    return measure(path)


def page_keys(book):
    return ['cover', *map(str, range(0, book['pages'] + 1, 2))]


def measure(path):
    try:
        album = Album(path)
        (width, height), (cover_w, cover_h) = album.page_size(1), album.page_size('cover')
        return {'pages': album.page_count, 'width': width, 'height': height,
                'coverWidth': cover_w, 'coverHeight': cover_h}
    except (ValueError, sqlite3.Error, etree.XMLSyntaxError, StopIteration,
            AttributeError, TypeError) as error:
        raise HTTPException(
            400, 'That is not a photo book saved as .mcfx by Pixum Fotowelt') from error


@app.post('/api/projects')
async def create(request: Request, name: Annotated[str, Field(min_length=1, max_length=200)]):
    """The request body is the template .mcfx saved by Fotowelt."""
    project = str(uuid.uuid4())
    folder = DATA / 'projects' / project
    folder.mkdir(parents=True)
    try:
        book = await receive(request, folder / 'template.mcfx')
        data = {'id': project, 'name': name, 'rev': 1, 'saved': time.time(), 'photos': [],
                'book': book,
                'spreads': {key: {'background': {'left': None, 'right': None, 'images': {}},
                                  'items': []}
                            for key in page_keys(book)}}
        store(folder, data)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return {**data, 'art': []}


@app.get('/api/projects/{project}')
def read(project: uuid.UUID):
    folder = folder_of(project)
    data = load(folder)
    for spread in data['spreads'].values():  # albums from before background images
        spread['background'].setdefault('images', {})
    return {**data, 'art': artwork.listing(folder / 'art'), 'product': product_of(folder)}


@app.put('/api/projects/{project}')
async def save(project: uuid.UUID, design: Design):
    with locked(project):
        folder = folder_of(project)
        data = load(folder)
        # Whoever saved last may save again: the answer to that save can have been lost.
        if design.rev != data['rev'] and not (design.by and design.by == data.get('by')):
            raise HTTPException(409, 'This album was changed in another window')
        if set(design.spreads) != set(data['spreads']):
            raise HTTPException(400, 'The pages do not match this book')
        if data['rev'] > 1:  # the album as it was created is empty
            safekeeping.remember(folder, data)
        data.update(design.model_dump(mode='json'), rev=data['rev'] + 1, saved=time.time())
        store(folder, data)
        return {'rev': data['rev']}


@app.post('/api/projects/{project}/copy')
async def copy(project: uuid.UUID, design: Design):
    """Keep a design that could not be saved, because another window changed the album."""
    folder = folder_of(project)
    data = load(folder)
    if set(design.spreads) != set(data['spreads']):
        raise HTTPException(400, 'The pages do not match this book')
    return {'id': await duplicate(folder, {**data, **design.model_dump(mode='json'),
                                           'name': f'{design.name[:190]} (copy)'})}


async def duplicate(folder, data, allowed=None):
    """Store `data` as a new album with the book and the artwork of this one; return its id."""
    made = str(uuid.uuid4())
    target = DATA / 'projects' / made
    target.mkdir()
    try:
        await asyncio.to_thread(shutil.copyfile, folder / 'template.mcfx',
                                target / 'template.mcfx')
        if (folder / 'art').exists():
            await asyncio.to_thread(shutil.copytree, folder / 'art', target / 'art')
        if allowed:
            safekeeping.write(target / 'claude.json', allowed)
        store(target, {**data, 'id': made, 'rev': 1, 'saved': time.time()})
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    return made


@app.post('/api/projects/{project}/product')
async def change_product(project: uuid.UUID, request: Request, check: bool = False,
                         drop: bool = False):
    """Copy an album into another empty book (the request body), fitted to its pages.

    `check` only reports what would happen; `drop` allows losing pages that do not fit.
    """
    folder = folder_of(project)
    made = str(uuid.uuid4())
    target = DATA / 'projects' / made
    target.mkdir()
    try:
        book = await receive(request, target / 'template.mcfx')
        data = load(folder)
        art = {r['id'] for r in artwork.listing(folder / 'art')}
        spreads, lost = resize.fit(data['spreads'], data['book'], book, art)
        if check:
            report = {'old': {'product': product_of(folder), 'book': data['book']},
                      'new': {'product': Album(target / 'template.mcfx').product, 'book': book},
                      'lost': lost}
            shutil.rmtree(target)
            return report
        if lost and not drop:
            raise HTTPException(409, 'Some pages with content do not fit in the new book')
        if (folder / 'art').exists():
            await asyncio.to_thread(shutil.copytree, folder / 'art', target / 'art')
        store(target, {**data, 'id': made, 'name': f'{data["name"][:180]} (new product)',
                       'rev': 1, 'saved': time.time(), 'book': book, 'spreads': spreads,
                       'print': None,  # the new book is one of Pixum
                       **resize.helpers(data, data['book'], book)})
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    return {'id': made}


@app.delete('/api/projects/{project}')
def delete(project: uuid.UUID):
    with locked(project):
        if jobs.get(project, {}).get('state') == 'running':
            raise HTTPException(409, 'This album is being exported. Wait until that is done')
        safekeeping.discard(folder_of(project), DATA / 'trash')
        jobs.pop(project, None)
        return {}


@app.get('/api/trash')
def trash():
    return safekeeping.discarded(DATA / 'trash')


def trashed(project):
    folder = DATA / 'trash' / str(project)
    if not folder.exists():
        raise HTTPException(404, 'Album not found')
    return folder


@app.post('/api/trash/{project}/restore')
def untrash(project: uuid.UUID):
    with locked(project):
        folder = trashed(project)
        if (DATA / 'projects' / folder.name).exists():
            raise HTTPException(409, 'This album is already in the list')
        safekeeping.recover(folder, DATA / 'projects')
        return {}


@app.delete('/api/trash/{project}')
def erase(project: uuid.UUID):
    with locked(project):
        shutil.rmtree(trashed(project))
        return {}


@app.get('/api/projects/{project}/versions')
def versions(project: uuid.UUID):
    found = []
    for path in safekeeping.versions(folder_of(project)):
        data = safekeeping.read(path)
        found.append({'at': int(path.stem), 'name': data['name'],
                      'items': sum(len(s['items']) for s in data['spreads'].values())})
    return found


@app.post('/api/projects/{project}/versions/{at}')
async def go_back(project: uuid.UUID, at: int):
    with locked(project):
        folder = folder_of(project)
        path, data = folder / 'versions' / f'{at}.json', load(folder)
        if not path.exists():
            raise HTTPException(404, 'That version is no longer there')
        old = safekeeping.read(path)
        safekeeping.remember(folder, data, always=True)
        store(folder, {**data, **{k: old.get(k) for k in safekeeping.DESIGN},
                       'rev': data['rev'] + 1, 'by': '', 'saved': time.time()})
        return {}


@app.get('/api/layouts')
def layouts():
    path = DATA / 'layouts.json'
    return safekeeping.read(path) if path.exists() else []


@app.post('/api/layouts')
async def add_layout(layout: Layout):
    with layouts_lock:
        found = layouts()
        if len(found) >= 200:
            raise HTTPException(409, 'There are 200 saved layouts. Delete one first.')
        for item in layout.items:  # only the arrangement is kept, not the photos
            item.asset = item.adjust = item.style = None
        DATA.mkdir(exist_ok=True)
        safekeeping.write(DATA / 'layouts.json', [*found, layout.model_dump(mode='json')])
        return {}


@app.delete('/api/layouts/{layout}')
async def delete_layout(layout: uuid.UUID):
    with layouts_lock:
        safekeeping.write(DATA / 'layouts.json', [i for i in layouts() if i['id'] != str(layout)])
        return {}


@app.get('/api/backup')
def backup():
    DATA.mkdir(exist_ok=True)
    for old in DATA.glob('backup-*.zip'):  # of a download that was broken off
        if time.time() - old.stat().st_mtime > safekeeping.DAY:
            old.unlink(missing_ok=True)
    handle, path = tempfile.mkstemp(prefix='backup-', suffix='.zip', dir=DATA)
    os.close(handle)
    path = Path(path)
    try:
        safekeeping.pack(DATA / 'projects', path, locked)
    except BaseException as error:
        path.unlink(missing_ok=True)
        if getattr(error, 'errno', None) == errno.ENOSPC:
            raise HTTPException(507, 'The disk of the server is full') from error
        raise
    return FileResponse(path, filename=f'albums-{time.strftime("%Y-%m-%d")}.zip',
                        media_type='application/zip', background=BackgroundTask(path.unlink))


class TooNew(ValueError):
    pass


def check_art(folder):
    """Every piece of artwork is complete and can be opened."""
    for path in folder.glob('art/*.json'):
        if str(Art(**safekeeping.read(path)).id) != path.stem:
            raise ValueError('Artwork with a wrong name')
    for path in folder.glob('art/*'):
        kind = {'.jpg': 'JPEG', '.png': 'PNG', '.webp': 'WEBP'}.get(path.suffix)
        if kind:
            try:
                with Image.open(path, formats=[kind]) as image:
                    image.load()
            except (OSError, SyntaxError, Image.DecompressionBombError) as error:
                raise ValueError('Damaged artwork') from error


def adopt(folder):
    """Check one album of a backup, make it complete and add it to the list."""
    book = measure(folder / 'template.mcfx')
    found = safekeeping.read(folder / 'project.json')
    if found.get('schemaVersion', 1) > safekeeping.SCHEMA:
        raise TooNew('This backup was made by a newer version of this app. Update the app first')
    design = Design(**{**found, 'by': ''})
    if set(design.spreads) != set(page_keys(book)):
        raise ValueError('The pages do not match the book')
    check_art(folder)
    for path in safekeeping.versions(folder):
        old = Design(**safekeeping.read(path))
        if set(old.spreads) != set(design.spreads):
            raise ValueError('A version does not match the book')
        safekeeping.write(path, {**old.model_dump(mode='json'), 'saved': int(path.stem)})
    if (folder / 'comments.json').exists():
        store_comments(folder, [StoredComment(**c).model_dump(mode='json')
                                for c in safekeeping.read(folder / 'comments.json')])
    made = safekeeping.new_name(folder, DATA / 'projects')
    data = {**design.model_dump(mode='json'), 'id': made, 'rev': 2, 'saved': time.time(),
            'book': book}
    if made != folder.name:
        data['name'] = f'{data["name"][:180]} (restored)'
    store(folder, data)
    return made


def bring_back(source, target):
    with restore_lock:  # two at once could choose the same names
        return _bring_back(source, target)


def _bring_back(source, target):
    folders = safekeeping.unpack(source, target)
    saved = target / 'layouts.json'
    extra = [Layout(**i) for i in safekeeping.read(saved)] if saved.exists() else []
    names = [adopt(folder) for folder in folders]  # all of them are good before any is added
    if extra:
        with layouts_lock:
            have = layouts()
            known = {i['id'] for i in have}
            safekeeping.write(DATA / 'layouts.json', have + [
                i.model_dump(mode='json') for i in extra if str(i.id) not in known])
    (DATA / 'projects').mkdir(exist_ok=True)
    for folder, name in zip(folders, names):
        folder.rename(DATA / 'projects' / name)
    return len(names)


@app.post('/api/backup')
async def restore(request: Request):
    """The request body is a backup made by this app."""
    DATA.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='restore-', dir=DATA) as temp:
        source, target = Path(temp) / 'backup.zip', Path(temp) / 'albums'
        target.mkdir()
        size = 0
        with open(source, 'wb') as out:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_BACKUP:
                    raise HTTPException(413, 'That backup is too large')
                out.write(chunk)
        try:
            return {'count': await asyncio.to_thread(bring_back, source, target)}
        except TooNew as error:
            raise HTTPException(400, str(error)) from error
        except (zipfile.BadZipFile, ValidationError, ValueError, KeyError, TypeError,
                RuntimeError, zlib.error, FileNotFoundError, HTTPException) as error:
            raise HTTPException(400, 'That is not a complete backup made by this app; '
                                     'nothing was restored') from error


Query = Annotated[str, Field(min_length=1, max_length=200)]
Source = Literal['commons', 'openverse']


@app.get('/api/settings')
def settings():
    return {'openverse': bool(artwork.OPENVERSE_ID and artwork.OPENVERSE_SECRET),
            'shops': shops.SHOPS}


@app.get('/api/artwork')
async def find_artwork(q: Query, source: Source = 'commons',
                       page: Annotated[int, Field(ge=1, le=100)] = 1,
                       kind: Literal['all', 'clipart', 'photo'] = 'all', credit: bool = False):
    search = artwork.search_commons if source == 'commons' else artwork.search_openverse
    return await search(q, kind, credit, page)


@app.get('/api/artwork/{source}/{key}')
async def artwork_thumbnail(source: Source, key: str):
    data, kind = await artwork.thumbnail(source, key)
    return Response(data, media_type=kind, headers={'Cache-Control': 'private, max-age=86400'})


@asynccontextmanager
async def arriving(folder):
    """A place for a file that is still coming in."""
    folder.mkdir(exist_ok=True)
    path = folder / f'{uuid.uuid4()}.raw'
    try:
        yield path
    finally:
        path.unlink(missing_ok=True)


@app.post('/api/projects/{project}/art')
async def upload_art(project: uuid.UUID, request: Request,
                     name: Annotated[str, Field(max_length=300)] = ''):
    folder = folder_of(project)
    facts = {'source': 'upload', 'name': name or 'Image', 'by': '', 'license': '',
             'licenseUrl': '', 'page': '', 'credit': False}
    async with arriving(folder / 'art') as raw:
        with open(raw, 'wb') as out:
            async for chunk in request.stream():
                out.write(chunk)
                if out.tell() > artwork.MAX_BYTES:
                    raise HTTPException(413, 'That image file is too large')
        return await asyncio.to_thread(artwork.keep, folder / 'art', raw, facts)


@app.post('/api/projects/{project}/art/{source}/{key}')
async def add_art(project: uuid.UUID, source: Source, key: str):
    folder, found = folder_of(project), artwork.known(source, key)
    facts = {k: found[k] for k in
             ('source', 'name', 'by', 'license', 'licenseUrl', 'page', 'credit')}
    async with arriving(folder / 'art') as raw:
        await artwork.download(found['file'], to=raw)
        return await asyncio.to_thread(artwork.keep, folder / 'art', raw, facts)


@app.get('/api/projects/{project}/art/{key}')
def show_art(project: uuid.UUID, key: uuid.UUID,
             size: Literal['thumbnail', 'preview'] = 'thumbnail'):
    path = folder_of(project) / 'art' / f'{key}.{size}.webp'
    if not path.exists():
        raise HTTPException(404, 'Image not found')
    return FileResponse(path, media_type='image/webp',
                        headers={'Cache-Control': 'private, max-age=31536000, immutable'})


@app.delete('/api/projects/{project}/art/{key}')
async def delete_art(project: uuid.UUID, key: uuid.UUID):
    with locked(project):
        folder = folder_of(project)
        if str(key) in pictures(load(folder)):
            raise HTTPException(409, 'This artwork is still on a page')
        found = list((folder / 'art').glob(f'{key}.*'))
        if not found:
            raise HTTPException(404, 'Image not found')
        for path in found:
            path.unlink(missing_ok=True)
        return {}


def secret_of(folder):
    path = folder / 'share.json'
    return safekeeping.read(path)['secret'] if path.exists() else None


def comments_of(folder):
    path = folder / 'comments.json'
    return safekeeping.read(path) if path.exists() else []


def store_comments(folder, comments):
    safekeeping.write(folder / 'comments.json', comments)


@app.get('/api/projects/{project}/share')
def sharing(project: uuid.UUID):
    folder = folder_of(project)
    return {'secret': secret_of(folder), 'comments': comments_of(folder)}


@app.post('/api/projects/{project}/share')
async def share(project: uuid.UUID):
    with locked(project):
        folder = folder_of(project)
        if not secret_of(folder):
            safekeeping.write(folder / 'share.json', {'secret': secrets.token_urlsafe(24)})
        return {}


@app.delete('/api/projects/{project}/share')
async def unshare(project: uuid.UUID):
    with locked(project):
        (folder_of(project) / 'share.json').unlink(missing_ok=True)
        return {}


@app.post('/api/projects/{project}/comments/{comment}')
async def mark_comment(project: uuid.UUID, comment: uuid.UUID, done: bool):
    with locked(project):
        folder = folder_of(project)
        store_comments(folder, [{**c, 'done': done} if c['id'] == str(comment) else c
                                for c in comments_of(folder)])
        return {}


@app.delete('/api/projects/{project}/comments/{comment}')
async def delete_comment(project: uuid.UUID, comment: uuid.UUID):
    with locked(project):
        folder = folder_of(project)
        store_comments(folder, [c for c in comments_of(folder) if c['id'] != str(comment)])
        return {}


def shared_folder(project: uuid.UUID, secret: str):
    """The album behind a shared link. All data under /share must come through here."""
    folder = DATA / 'projects' / str(project)
    known = secret_of(folder)
    if not known or not secrets.compare_digest(known.encode(), secret.encode()):
        raise HTTPException(404, 'This album is no longer shared')
    return folder


Shared = Annotated[Path, Depends(shared_folder)]


def pictures(data):
    return {i['asset'] for spread in data['spreads'].values()
            for i in [*spread['items'], *spread['background'].get('images', {}).values()]
            if i.get('asset')}


@app.get('/share/{project}/{secret}/')
def shared_page():
    """The same empty page for every link; `seen` decides whether there is something in it."""
    return FileResponse(Path(__file__).parent / 'static' / 'view.html')


@app.get('/share/{project}/{secret}/album')
def seen(folder: Shared):
    """Only what is needed to draw the pages: no file names, dates or unused photos."""
    data = load(folder)
    used = pictures(data)
    for spread in data['spreads'].values():
        spread['background'].setdefault('images', {})
    return {**{k: data.get(k) for k in ('name', 'rev', 'book', 'adjust', 'print', 'spreads')},
            'photos': [{k: p.get(k) for k in ('id', 'w', 'h')} for p in data['photos']
                       if p['id'] in used],
            'art': [{k: a[k] for k in ('id', 'w', 'h')}
                    for a in artwork.listing(folder / 'art') if a['id'] in used],
            'comments': comments_of(folder)}


def check_used(folder, asset):
    if str(asset) not in pictures(load(folder)):
        raise HTTPException(404, 'Image not found')


@app.get('/share/{project}/{secret}/photo/{asset}')
async def shared_photo(folder: Shared, asset: uuid.UUID, v: str = '',
                       size: Literal['thumbnail', 'preview'] = 'preview'):
    check_used(folder, asset)
    # `v` counts the changes of the album here, and does not tell when a photo was edited.
    return await picture(asset, size, 'max-age=86400' if v else 'no-cache')


@app.get('/share/{project}/{secret}/art/{asset}')
def shared_art(folder: Shared, project: uuid.UUID, asset: uuid.UUID,
               size: Literal['thumbnail', 'preview'] = 'preview'):
    check_used(folder, asset)
    return show_art(project, asset, size)


@app.post('/share/{project}/{secret}/comments')
async def comment(folder: Shared, new: Comment, request: Request):
    if too_many('comment', request.client and request.client.host, count=True, limit=21):
        raise HTTPException(429, 'Too many comments at once. Try again in a minute')
    with locked(folder.name):
        return add_comment(folder, new)


def add_comment(folder, new):
    found, spreads = comments_of(folder), load(folder)['spreads']
    if new.page not in spreads:
        raise HTTPException(400, 'That page is not in this album')
    if len(found) >= 500:
        raise HTTPException(409, 'This album has 500 comments already')
    near = [i['id'] for i in spreads[new.page]['items']]
    found.append({**new.model_dump(), 'id': str(uuid.uuid4()), 'near': near,
                  'at': time.time(), 'done': False})
    store_comments(folder, found)
    return found


@app.get('/api/projects/{project}/light')
async def light(project: uuid.UUID):
    """Photos that lose detail because of their adjustment, judged on small versions."""
    folder = folder_of(project)
    data, limit, found = load(folder), asyncio.Semaphore(8), []
    art = {r['id'] for r in artwork.listing(folder / 'art')}

    async def one(asset, changes):
        async with limit:
            try:
                if asset in art:
                    picture = await asyncio.to_thread(
                        (folder / 'art' / f'{asset}.thumbnail.webp').read_bytes)
                else:
                    picture = (await image(uuid.UUID(asset), 'thumbnail')).body
                for name, change in changes.items():
                    white, black, color = await asyncio.to_thread(adjust.lost, picture, change)
                    if max(white, black) >= .05 or color >= .1:
                        found.append({'asset': asset, 'recipe': name, 'white': white,
                                      'black': black, 'color': color})
            except (HTTPException, OSError, ValueError):
                pass  # the export reports pictures that cannot be read
    await asyncio.gather(*(
        one(asset, {name: c for name, c in changes.items() if c})
        for asset, changes in exporter.wanted(data, art).items()
        if any(changes.values())))
    lost = {(f['asset'], f['recipe']): f for f in found}
    return [{'page': key, 'item': use.get('id'), 'white': hit['white'], 'black': hit['black'],
             'color': hit['color'], 'asset': use['asset']}
            for key, use, name in exporter.uses(data, art)
            if (hit := lost.get((use['asset'], name)))]


@app.get('/api/projects/{project}/preflight')
def preflight(project: uuid.UUID):
    """How the album turns out at the shop it is for. Nothing to tell for Pixum."""
    folder = folder_of(project)
    data = load(folder)
    if not data.get('print'):
        return {'texts': [], 'dpi': []}
    return pdf_writer.inspect(data, {r['id']: r for r in artwork.listing(folder / 'art')})


ENDINGS = '.mcfx', '.pdf', '-cover.pdf', '.zip'  # of the files an export can make


async def fetch(path, params, target, waits):
    for wait in (*waits, None):
        try:
            async with noodle.stream('GET', path, params=params) as reply:
                reply.raise_for_status()
                with open(target, 'wb') as out:
                    async for chunk in reply.aiter_bytes():
                        out.write(chunk)
            return
        except httpx.HTTPError as error:
            code = error.response.status_code if isinstance(error, httpx.HTTPStatusError) else 503
            if wait is None or code < 500 and code != 429:
                raise
        await asyncio.sleep(wait)


async def prepare(asset, changes, work, prints, pool):
    """Make the pictures of one photo, or reuse those of an earlier export.

    Returns where they came from and {recipe: file}. Falls back to Noodle's own rendering for
    RAW and for damaged files.
    """
    try:
        version = _facts(await ask_json('GET', f'/assets/{asset}'))['version']
    except (HTTPException, AttributeError):
        version = None  # not known, so do not reuse anything
    for kind in ('original', 'fullsize'):
        if version and (files := exporter.kept(prints, f'{asset}-{version}-{kind}', changes)):
            return kind, files
    raw, shaky = work / f'{asset}.download', ''
    for kind in ('original', 'fullsize', 'preview'):
        path = f'/assets/{asset}/{"original" if kind == "original" else "thumbnail"}'
        params = {'edited': 'true', **({} if kind == 'original' else {'size': kind})}
        try:
            await fetch(path, params, raw, RETRY if kind == 'original' else ())
        except httpx.HTTPError:
            shaky = '-retry'  # may work next time, so do not reuse what comes instead
            continue
        try:
            return kind, await asyncio.get_running_loop().run_in_executor(
                pool, exporter.finish, raw, changes, work, prints,
                f'{asset}-{version}-{kind}{shaky}')
        except Exception as error:  # unreadable: try the next rendering
            if getattr(error, 'errno', None) == errno.ENOSPC:
                raise
        finally:
            raw.unlink(missing_ok=True)
    return None, {}


def clean(folder):
    """Remove what a stopped export left behind."""
    for path in folder.glob('work-*'):
        shutil.rmtree(path, ignore_errors=True)
    for path in [*folder.glob('export.mcfx.part*'), folder / 'export.json']:
        path.unlink(missing_ok=True)


def write(folder, data, files, work, art):
    """Write the finished pages; return the warnings and the endings of the files made."""
    if not data.get('print'):
        album = Album(folder / 'template.mcfx')
        return exporter.build(album, data, files, work, work / 'export.mcfx', art), ['.mcfx']
    each = 800e6 if data['print']['format'] == 'jpg' else 400e6  # a page in full, or a photo
    sheets = pdf_writer.Sheets(data, work, exporter.workers(each))
    warnings = exporter.build(sheets, data, files, work, work / 'export', art, sheets.bleeds)
    return [{'text': note} for note in sheets.notes] + warnings, sheets.files


def problem(error):
    while isinstance(error, ExceptionGroup):
        error = error.exceptions[0]
    if getattr(error, 'errno', None) == errno.ENOSPC or 'disk is full' in str(error):
        return 'The disk of the server is full. Make room and export again'
    return f'{type(error).__name__}: {error}'


async def run_export(job, folder):
    pool = ThreadPoolExecutor(exporter.workers())
    work = None
    try:
        data = load(folder)
        art = {r['id']: r for r in artwork.listing(folder / 'art')}
        if data.get('print'):
            data = pdf_writer.fitted(data, art)
        wanted = exporter.wanted(data, art)
        art = {key: art[key] for key in wanted if key in art}
        names = {p['id']: p['name'] for p in data['photos']}
        job['total'] = len(wanted)
        clean(folder)
        work, prints = Path(tempfile.mkdtemp(prefix='work-', dir=folder)), folder / 'prints'
        prints.mkdir(exist_ok=True)
        limit, files = asyncio.Semaphore(pool._max_workers + 2), {}

        async def one(asset, changes):
            async with limit:
                if asset in art:
                    made = await asyncio.get_running_loop().run_in_executor(
                        pool, exporter.decorate, artwork.file_of(folder / 'art', asset),
                        changes, work, prints, f'{asset}-art')
                else:
                    kind, made = await prepare(asset, changes, work, prints, pool)
                    if kind in ('fullsize', 'preview'):
                        job['warnings'].append({
                            'text': f'The original of “{names.get(asset) or asset}” could not be '
                                    f"used, so Noodle's {kind} version was",
                            'asset': asset})
            files.update({(asset, name): path for name, path in made.items()})
            job['done'] += 1

        async with asyncio.TaskGroup() as group:
            for asset, changes in wanted.items():
                group.create_task(one(asset, changes))
        warnings, made = await asyncio.to_thread(write, folder, data, files, work, art)
        job['warnings'] += warnings
        job['files'] = made
        with locked(folder.name):
            for ending in ENDINGS:
                if ending in made:
                    (work / f'export{ending}').replace(folder / f'export{ending}')
                else:
                    (folder / f'export{ending}').unlink(missing_ok=True)
            safekeeping.write(folder / 'export.json', {
                'warnings': job['warnings'], 'files': made, 'shop': job['shop']})
        used = set(files.values())
        for path in prints.iterdir():
            if path not in used:
                path.unlink()
        job['state'] = 'ready'
    except Exception as error:
        job.update(state='failed', error=problem(error))
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
        if work:
            shutil.rmtree(work, ignore_errors=True)


def status(project, folder):
    """The running or last export; a finished one is remembered across restarts."""
    job = jobs.get(project)
    if not job and (folder / 'export.json').exists():
        job = {'state': 'ready', 'done': 0, 'total': 0, 'files': ['.mcfx'], 'shop': None,
               **json.loads((folder / 'export.json').read_text('utf-8'))}
        if not all((folder / f'export{ending}').exists() for ending in job['files']):
            job = None
    return job or {'state': 'none'}


@app.post('/api/projects/{project}/export')
async def export(project: uuid.UUID):
    with locked(project):
        folder = folder_of(project)
        job, shop = jobs.get(project), (load(folder).get('print') or {}).get('shop')
        if job and job['state'] == 'running' and job['shop'] != shop:
            raise HTTPException(409, 'The export for another shop is not finished yet. '
                                     'Try again in a moment')
        if not job or job['state'] != 'running':
            job = jobs[project] = {'state': 'running', 'done': 0, 'total': 0, 'warnings': [],
                                   'shop': shop}
            job['task'] = asyncio.create_task(run_export(job, folder))
        return {}


@app.get('/api/projects/{project}/export')
def export_status(project: uuid.UUID):
    return {k: v for k, v in status(project, folder_of(project)).items() if k != 'task'}


@app.get('/api/projects/{project}/export{ending}')
def download(project: uuid.UUID, ending: Literal[ENDINGS]):
    folder = folder_of(project)
    job = status(project, folder)
    if job['state'] != 'ready' or ending not in job['files']:
        raise HTTPException(404, 'Export the album first')
    name = re.sub(r'[^\w .-]+', '_', load(folder)['name']).strip('. ') or 'album'
    return FileResponse(folder / f'export{ending}', filename=f'{name}{ending}',
                        media_type='application/octet-stream')


# ---------- Claude ----------
# The user switches this on for each album, in two steps: to work on it, and to see small photos.
# Claude has a key of its own that only opens the addresses under /claude, and it changes nothing
# but the copies that it made. claude/server.mjs is the program that uses them.

class Allowed(BaseModel):
    work: bool = False
    photos: bool = False


def allowed_in(folder):
    """{'work', 'photos', 'of': the album this is Claude's copy of}. Nothing unless switched on."""
    path = folder / 'claude.json'
    found = safekeeping.read(path) if path.exists() else {}
    work = found.get('work') is True
    return {'work': work, 'photos': work and found.get('photos') is True, 'of': found.get('of')}


@app.get('/api/claude')
def claude_state():
    return {'key': (DATA / 'claude.json').exists()}


@app.post('/api/claude/key')
async def claude_key():
    """A new key; the old one stops working. Only its hash is stored, so it is shown once."""
    key = secrets.token_urlsafe(32)
    safekeeping.write(DATA / 'claude.json', {'hash': hashlib.sha256(key.encode()).hexdigest()})
    return {'key': key}


@app.delete('/api/claude/key')
async def claude_lock():
    (DATA / 'claude.json').unlink(missing_ok=True)
    return {}


@app.get('/api/claude/album-maker.mcpb')
def claude_extension(at: Annotated[str, Field(pattern=r'^https?://[^\s"<>]{1,300}$')]):
    """The program as an extension for Claude Desktop; `at` is the address of this app."""
    here, out = Path(__file__).parent, io.BytesIO()
    manifest = json.loads((here / 'claude' / 'manifest.json').read_text('utf-8'))
    manifest['user_config']['url']['default'] = at
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as pack:
        pack.writestr('manifest.json', json.dumps(manifest, indent=2))
        pack.writestr('package.json', '{"type": "module"}')
        for name in ('claude/server.mjs', 'static/layouts.js', 'static/geometry.js'):
            pack.write(here / name, name)
    return Response(out.getvalue(), media_type='application/octet-stream', headers={
        'Content-Disposition': 'attachment; filename="album-maker.mcpb"'})


@app.get('/api/projects/{project}/claude')
def claude_allowed(project: uuid.UUID):
    return allowed_in(folder_of(project))


@app.put('/api/projects/{project}/claude')
async def claude_allow(project: uuid.UUID, choice: Allowed):
    """What is switched off for an album is also switched off for the copies Claude made of it."""
    with locked(project):
        folder = folder_of(project)
        safekeeping.write(folder / 'claude.json', {**allowed_in(folder), **choice.model_dump()})
    for path in (DATA / 'projects').glob('*/claude.json'):
        with locked(path.parent.name):
            if path.exists() and (now := allowed_in(path.parent))['of'] == str(project):
                safekeeping.write(path, {**now, 'work': now['work'] and choice.work,
                                         'photos': now['photos'] and choice.photos})
    return allowed_in(folder)


def with_key(request: Request):
    path = DATA / 'claude.json'
    kind, _, key = request.headers.get('authorization', '').partition(' ')
    known = safekeeping.read(path)['hash'] if path.exists() else ''
    given = hashlib.sha256(key.strip().encode()).hexdigest()
    if kind.lower() != 'bearer' or not known or not secrets.compare_digest(given, known):
        raise HTTPException(401, 'The key for Claude is not right (any more). Make a new one in '
                                 'the Claude window of an album')


def claude_folder(project: uuid.UUID, _: Annotated[None, Depends(with_key)]):
    """An album that Claude may work on. All data under /claude must come through here."""
    folder = DATA / 'projects' / str(project)
    if not (folder / 'project.json').exists() or not allowed_in(folder)['work']:
        raise HTTPException(404, 'There is no such album, or it is not switched on for Claude')
    return folder


def claude_photos(folder: Annotated[Path, Depends(claude_folder)]):
    if not allowed_in(folder)['photos']:
        raise HTTPException(403, 'The user does not share photos of this album. They can switch '
                                 'on “Also share small photos” in its Claude window')
    return folder


ForClaude = Annotated[Path, Depends(claude_folder)]
SeenByClaude = Annotated[Path, Depends(claude_photos)]


@app.get('/claude/albums', dependencies=[Depends(with_key)])
def claude_albums():
    found = []
    for path, data in safekeeping.readable((DATA / 'projects').glob('*/project.json')):
        allowed = allowed_in(path.parent)
        if allowed.pop('work'):
            found.append({'id': data['id'], 'name': data['name'], 'pages': data['book']['pages'],
                          'saved': data['saved'], **allowed})
    return sorted(found, key=lambda a: a['saved'], reverse=True)


@app.get('/claude/albums/{project}')
def claude_album(folder: ForClaude):
    """The pages and the photos to choose from, without file names, comments or links."""
    data = load(folder)
    return {**{k: data.get(k) for k in ('id', 'name', 'rev', 'book', 'spreads')},
            'safe': shops.SHOPS[data['print']['shop']]['safe'] if data.get('print') else 5,
            'photos': [{k: p.get(k) for k in ('id', 'w', 'h', 'taken')} for p in data['photos']],
            'art': [{k: a[k] for k in ('id', 'w', 'h')}
                    for a in artwork.listing(folder / 'art')], 'of': allowed_in(folder)['of']}


@app.get('/claude/albums/{project}/facts')
async def claude_facts(folder: ForClaude):
    """Places, and where faces are, so that the program can keep them in view."""
    found = await check_photos([uuid.UUID(p['id']) for p in load(folder)['photos']])
    return {'missing': found['missing'], 'facts': {
        asset: {k: facts[k] for k in ('w', 'h', 'faces', 'city', 'country')}
        for asset, facts in found['facts'].items()}}


@app.get('/claude/albums/{project}/texts')
def claude_texts(folder: ForClaude):
    """Texts that do not fit in their box, or have characters that cannot be printed."""
    data = load(folder)
    return pdf_writer.inspect(data if data.get('print') else pdf_writer.plain(data),
                              {r['id']: r for r in artwork.listing(folder / 'art')})['texts']


@app.post('/claude/albums/{project}/copy')
async def claude_copy(folder: ForClaude):
    allowed, data = allowed_in(folder), load(folder)
    if allowed['of']:
        raise HTTPException(409, 'This is a copy already; work on it, or copy the original')
    made = sum(allowed_in(p.parent)['of'] == data['id']
               for p in (DATA / 'projects').glob('*/claude.json'))
    if made >= 10:
        raise HTTPException(409, 'There are 10 copies for Claude of this album already. '
                                 'The user can delete some')
    return {'id': await duplicate(folder, {**data, 'name': f'{data["name"][:190]} (Claude)'},
                                  {**allowed, 'of': data['id']})}


class Pages(BaseModel):
    rev: int
    spreads: dict[PageKey, Spread] = Field(min_length=1, max_length=20)


@app.put('/claude/albums/{project}')
async def claude_save(folder: ForClaude, pages: Pages):
    """Replace some pages of a copy."""
    with locked(folder.name):
        # Once more, because a switch can have been turned while this request waited.
        if not (allowed := allowed_in(folder))['work'] or not allowed['of']:
            raise HTTPException(403, 'Claude can only change a copy. Make one first')
        data = load(folder)
        if pages.rev != data['rev']:
            raise HTTPException(409, 'The album was changed meanwhile. Read it again')
        new = pages.model_dump(mode='json')['spreads']
        known = {p['id'] for p in data['photos']} | {
            a['id'] for a in artwork.listing(folder / 'art')} | pictures(data)
        if not new.keys() <= data['spreads'].keys() or not pictures({'spreads': new}) <= known:
            raise HTTPException(400, 'That page or photo is not in this album')
        if data['rev'] > 1:
            safekeeping.remember(folder, data)
        data['spreads'].update(new)
        data.update(rev=data['rev'] + 1, saved=time.time(), by='claude')
        store(folder, data)
        return {'rev': data['rev']}


@app.get('/claude/albums/{project}/photos/{asset}')
async def claude_photo(folder: SeenByClaude, asset: uuid.UUID):
    if str(asset) not in {p['id'] for p in load(folder)['photos']}:
        raise HTTPException(404, 'That photo is not in this album')
    return await picture(asset, 'thumbnail', 'no-store')


drawing = asyncio.Semaphore(2)


@app.get('/claude/albums/{project}/pages/{key}')
async def claude_page(folder: SeenByClaude, key: PageKey):
    """A small picture of two pages, or of the cover."""
    data = load(folder)
    if key not in data['spreads']:
        raise HTTPException(404, 'That page is not in this album')
    data['spreads'] = {key: data['spreads'][key]}
    data['spreads'][key]['background'].setdefault('images', {})
    art, files = {r['id'] for r in artwork.listing(folder / 'art')}, {}
    async with drawing:
        with tempfile.TemporaryDirectory(prefix='page-') as work:
            work = Path(work)

            async def one(asset, changes):
                source = folder / 'art' / f'{asset}.preview.webp'
                try:
                    if asset not in art:
                        source = work / f'{asset}.download'
                        source.write_bytes((await picture(uuid.UUID(asset), 'preview', '')).body)
                    made = await asyncio.to_thread(
                        exporter.decorate if asset in art else exporter.finish,
                        source, changes, work, work, asset)
                except (HTTPException, OSError, ValueError):
                    return  # its place stays white
                files.update({(asset, name): path for name, path in made.items()})
            await asyncio.gather(*(one(*w) for w in exporter.wanted(data, art).items()))
            sheets = pdf_writer.Glance(pdf_writer.plain(data), work)
            await asyncio.to_thread(exporter.build, sheets, data, files, work, work / 'page.jpg',
                                    art, sheets.bleeds)
            return Response((work / 'page.jpg').read_bytes(), media_type='image/jpeg')


app.mount('/', StaticFiles(directory=Path(__file__).parent / 'static', html=True))
