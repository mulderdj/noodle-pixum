"""Album maker for Noodle Gallery / Immich: design freely, export a Pixum .mcfx."""
import asyncio
import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import tempfile
import time
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from lxml import etree
from pydantic import BaseModel, Field

import artwork
import resize
from exporter import build, printable
from mcfx_writer import Album

URL = os.environ.get('NOODLE_URL', '').rstrip('/')
KEY = os.environ.get('NOODLE_API_KEY', '')
PASSWORD = os.environ.get('APP_PASSWORD', '')
DATA = Path(os.environ.get('DATA_DIR', 'data'))
MAX_TEMPLATE = 300 * 1024 * 1024

noodle = httpx.AsyncClient(base_url=f'{URL}/api', headers={'x-api-key': KEY}, timeout=60)
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
jobs = {}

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


class Design(BaseModel):
    rev: int
    name: str = Field(min_length=1, max_length=200)
    photos: list[Photo] = Field([], max_length=10000)
    adjust: Adjust | None = None  # for every photo in the book
    spreads: dict[Annotated[str, Field(pattern=r'^(cover|\d{1,3})$')], Spread]


@app.middleware('http')
async def guard(request: Request, call_next):
    if PASSWORD:
        try:
            given = base64.b64decode(request.headers.get('authorization', '')[6:]).split(b':', 1)[1]
        except (ValueError, IndexError):
            given = b''
        if not secrets.compare_digest(given, PASSWORD.encode()):
            return Response(status_code=401, headers={'WWW-Authenticate': 'Basic realm="Albums"'})
    if request.method not in ('GET', 'HEAD') and \
            request.headers.get('sec-fetch-site', 'same-origin') not in ('same-origin', 'none'):
        return Response(status_code=403)
    response = await call_next(request)
    response.headers['Content-Security-Policy'] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "frame-ancestors 'none'")
    response.headers['X-Content-Type-Options'] = 'nosniff'
    if request.url.path.startswith('/api') and 'cache-control' not in response.headers:
        response.headers['Cache-Control'] = 'no-store'
    return response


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
        raise HTTPException(502, f'Noodle Gallery answered {reply.status_code}')
    return reply


@app.get('/api/albums')
async def albums():
    found = (await ask('GET', '/albums')).json()
    found.sort(key=lambda a: a.get('endDate') or a.get('createdAt') or '', reverse=True)
    return [{'id': a['id'], 'name': a['albumName'], 'count': a['assetCount']} for a in found]


def _facts(asset):
    """Size, and a mark that changes whenever the photo is edited in Noodle."""
    exif = asset.get('exifInfo') or {}
    mark = f'{asset.get("updatedAt")} {asset.get("thumbhash")}'
    return {'w': asset.get('width') or exif.get('exifImageWidth'),
            'h': asset.get('height') or exif.get('exifImageHeight'),
            'version': hashlib.sha256(mark.encode()).hexdigest()[:12]}


@app.post('/api/photos/check')
async def check_photos(ids: Annotated[list[uuid.UUID], Field(max_length=10000)]):
    """Current facts of photos already in an album; deleted photos are left out."""
    limit, facts = asyncio.Semaphore(8), {}

    async def one(asset):
        async with limit:
            try:
                facts[str(asset)] = _facts((await ask('GET', f'/assets/{asset}')).json())
            except HTTPException:
                pass
    await asyncio.gather(*map(one, ids))
    return facts


@app.get('/api/photos')
async def photos(album: uuid.UUID | None = None, page: int = 1):
    """One page of an album (oldest first), or of the whole library (newest first)."""
    query = {'type': 'IMAGE', 'withExif': True, 'size': 250, 'page': max(1, page),
             'order': 'asc' if album else 'desc'}
    if album:
        query['albumIds'] = [str(album)]
    found = (await ask('POST', '/search/metadata', json=query)).json()['assets']
    items = []
    for asset in found['items']:
        items.append({'id': asset['id'], 'name': asset['originalFileName'], **_facts(asset),
                      'taken': asset.get('localDateTime') or ''})
    return {'items': items, 'next': int(found['nextPage']) if found.get('nextPage') else None}


@app.get('/api/image/{asset}')
async def image(asset: uuid.UUID, size: Literal['thumbnail', 'preview'] = 'thumbnail',
                v: str = ''):
    reply = await ask('GET', f'/assets/{asset}/thumbnail', params={'size': size, 'edited': 'true'})
    kind = reply.headers.get('content-type', '')
    if not kind.startswith('image/') or 'svg' in kind:
        raise HTTPException(502, 'Not an image')
    return Response(reply.content, media_type=kind, headers={
        'Cache-Control': 'private, max-age=86400' if v else 'private, no-cache'})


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
    partial = folder / 'project.json.part'
    partial.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    partial.replace(folder / 'project.json')


@app.get('/api/projects')
def projects():
    found = [load(p.parent) for p in (DATA / 'projects').glob('*/project.json')]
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
                            for key in ['cover', *map(str, range(0, book['pages'] + 1, 2))]}}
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
    # No await between load and store, so saves cannot interleave.
    folder = folder_of(project)
    data = load(folder)
    if design.rev != data['rev']:
        raise HTTPException(409, 'This album was changed in another window')
    if set(design.spreads) != set(data['spreads']):
        raise HTTPException(400, 'The pages do not match this book')
    data.update(design.model_dump(mode='json'), rev=data['rev'] + 1, saved=time.time())
    store(folder, data)
    return {'rev': data['rev']}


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
                       'rev': 1, 'saved': time.time(), 'book': book, 'spreads': spreads})
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    return {'id': made}


@app.delete('/api/projects/{project}')
def delete(project: uuid.UUID):
    shutil.rmtree(folder_of(project))
    return {}


Query = Annotated[str, Field(min_length=1, max_length=200)]
Source = Literal['commons', 'openverse']


@app.get('/api/settings')
def settings():
    return {'openverse': bool(artwork.OPENVERSE_ID and artwork.OPENVERSE_SECRET)}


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


@app.post('/api/projects/{project}/art')
async def upload_art(project: uuid.UUID, request: Request,
                     name: Annotated[str, Field(max_length=300)] = ''):
    folder, data = folder_of(project), bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > artwork.MAX_BYTES:
            raise HTTPException(413, 'That image file is too large')
    facts = {'source': 'upload', 'name': name or 'Image', 'by': '', 'license': '',
             'licenseUrl': '', 'page': '', 'credit': False}
    return await asyncio.to_thread(artwork.keep, folder / 'art', bytes(data), facts)


@app.post('/api/projects/{project}/art/{source}/{key}')
async def add_art(project: uuid.UUID, source: Source, key: str):
    folder, found = folder_of(project), artwork.known(source, key)
    data, _ = await artwork.download(found['file'])
    facts = {k: found[k] for k in
             ('source', 'name', 'by', 'license', 'licenseUrl', 'page', 'credit')}
    return await asyncio.to_thread(artwork.keep, folder / 'art', data, facts)


@app.get('/api/projects/{project}/art/{key}')
def show_art(project: uuid.UUID, key: uuid.UUID,
             size: Literal['thumbnail', 'preview'] = 'thumbnail'):
    path = folder_of(project) / 'art' / f'{key}.{size}.webp'
    if not path.exists():
        raise HTTPException(404, 'Image not found')
    return FileResponse(path, media_type='image/webp',
                        headers={'Cache-Control': 'private, max-age=31536000, immutable'})


async def fetch(asset, folder, warnings):
    """Download one original; fall back to Noodle's own rendering for RAW and the like."""
    sources = [('original', {'edited': 'true'}),
               ('thumbnail', {'size': 'fullsize', 'edited': 'true'}),
               ('thumbnail', {'size': 'preview', 'edited': 'true'})]
    raw = folder / f'{asset}.download'
    for index, (kind, params) in enumerate(sources):
        try:
            async with noodle.stream('GET', f'/assets/{asset}/{kind}', params=params) as reply:
                reply.raise_for_status()
                with open(raw, 'wb') as out:
                    async for chunk in reply.aiter_bytes():
                        out.write(chunk)
            result = await asyncio.to_thread(printable, raw, folder, asset)
        except Exception:  # unreadable or missing: try the next rendering
            continue
        finally:
            raw.unlink(missing_ok=True)
        if index:
            warnings.append('The original of a photo could not be used, so Noodle\'s '
                            f'{params["size"]} version was: {asset}')
        return result
    return None


async def run_export(job, folder):
    try:
        data = load(folder)
        wanted = {item['asset'] for spread in data['spreads'].values()
                  for item in spread['items'] if item['type'] == 'photo' and item['asset']}
        wanted |= {image['asset'] for spread in data['spreads'].values()
                   for image in spread['background'].get('images', {}).values()}
        art = {r['id']: r for r in artwork.listing(folder / 'art') if r['id'] in wanted}
        wanted -= set(art)
        job['total'] = len(wanted)
        with tempfile.TemporaryDirectory(dir=folder) as temp:
            temp, limit = Path(temp), asyncio.Semaphore(4)
            files = {key: artwork.file_of(folder / 'art', key) for key in art}

            async def one(asset):
                async with limit:
                    path = await fetch(asset, temp, job['warnings'])
                if path:
                    files[asset] = path
                job['done'] += 1

            await asyncio.gather(*map(one, wanted))
            job['warnings'] += await asyncio.to_thread(
                build, folder / 'template.mcfx', data, files, temp, folder / 'export.mcfx', art)
        for image in art.values():
            if image['credit']:
                job['warnings'].append(
                    f'Name the maker somewhere in the book: “{image["name"]}” by '
                    f'{image["by"] or "unknown"}, {image["license"]}, {image["page"]}')
        job['state'] = 'ready'
    except Exception as error:
        job.update(state='failed', error=f'{type(error).__name__}: {error}')


@app.post('/api/projects/{project}/export')
async def export(project: uuid.UUID):
    folder = folder_of(project)
    job = jobs.get(project)
    if not job or job['state'] != 'running':
        job = jobs[project] = {'state': 'running', 'done': 0, 'total': 0, 'warnings': []}
        job['task'] = asyncio.create_task(run_export(job, folder))
    return {}


@app.get('/api/projects/{project}/export')
def export_status(project: uuid.UUID):
    job = jobs.get(project) or {'state': 'none'}
    return {k: v for k, v in job.items() if k != 'task'}


@app.get('/api/projects/{project}/export.mcfx')
def download(project: uuid.UUID):
    folder = folder_of(project)
    if jobs.get(project, {}).get('state') != 'ready':
        raise HTTPException(404, 'Export the album first')
    name = re.sub(r'[^\w .-]+', '_', load(folder)['name']).strip('. ') or 'album'
    return FileResponse(folder / 'export.mcfx', filename=f'{name}.mcfx',
                        media_type='application/octet-stream')


app.mount('/', StaticFiles(directory=Path(__file__).parent / 'static', html=True))
