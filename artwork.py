"""Free images and clipart: search Wikimedia Commons and Openverse, keep copies per album."""
import asyncio
import html
import io
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
import time
import uuid
from collections import OrderedDict
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from urllib.request import getproxies

import httpcore
import httpx
from fastapi import HTTPException
from PIL import Image

import safekeeping
from exporter import printable

OPENVERSE_ID = os.environ.get('OPENVERSE_ID', '')
OPENVERSE_SECRET = os.environ.get('OPENVERSE_SECRET', '')
CONTACT = os.environ.get('ARTWORK_CONTACT', '').strip()
MAX_BYTES = 100 * 1024 * 1024
COMMONS = 'https://commons.wikimedia.org/w/api.php'
OPENVERSE = 'https://api.openverse.org/v1'


async def _addresses(host, port):
    """Where a site is. Fails if any of that is in the home network."""
    try:
        found = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as error:
        raise HTTPException(502, f'Cannot reach {host}') from error
    found = [f[4][0] for f in found]
    if not found or not all(ipaddress.ip_address(f.split('%')[0]).is_global for f in found):
        raise HTTPException(502, 'That image has an unusable address')
    return found


class PublicOnly(httpcore.AnyIOBackend):
    """Connects to the very address that was checked: a second lookup could give another one."""

    async def connect_tcp(self, host, port, **options):
        problem = None
        for address in await _addresses(host, port):
            try:
                return await super().connect_tcp(address, port, **options)
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as error:
                problem = error
        raise problem


def _transport():
    if getproxies():  # then the proxy looks up the addresses
        return None
    transport = httpx.AsyncHTTPTransport()
    transport._pool._network_backend = PublicOnly()  # httpx has no setting for it
    return transport


web = httpx.AsyncClient(timeout=60, transport=_transport(), headers={
    'user-agent': 'album-maker/1.0' + (f' ({CONTACT})' if CONTACT else '')})
results = OrderedDict()  # (source, id) -> search result; images are only fetched from here
busy = asyncio.Semaphore(4)
_token = {'value': '', 'until': 0}


def _plain(text):
    return ' '.join(html.unescape(re.sub(r'<[^>]+>', ' ', text or '')).split())[:200]


def _remember(found):
    for result in found:
        results[result['source'], result['id']] = result
        results.move_to_end((result['source'], result['id']))
    while len(results) > 3000:
        results.popitem(last=False)
    return [{k: v for k, v in r.items() if k not in ('file', 'thumb')} for r in found]


async def _json(name, method, url, **kwargs):
    try:
        reply = await web.request(method, url, **kwargs)
    except httpx.HTTPError as error:
        raise HTTPException(502, f'Cannot reach {name}') from error
    if reply.status_code == 429:
        raise HTTPException(503, f'{name} says there were too many requests. Try again later')
    if reply.status_code in (400, 401, 403) and name == 'Openverse':
        raise HTTPException(502, 'Openverse refused the request. Check OPENVERSE_ID and '
                                 'OPENVERSE_SECRET, and that you confirmed your email address')
    if reply.status_code != 200:
        raise HTTPException(502, f'{name} answered {reply.status_code}')
    try:
        return reply.json()
    except ValueError as error:
        raise HTTPException(502, f'{name} sent an unreadable answer') from error


async def search_commons(query, kind, credit, page):
    search = query
    if kind != 'all':
        search += ' filetype:drawing' if kind == 'clipart' else ' filetype:bitmap'
    if not credit:
        search += ' haslicense:unrestricted'
    size = 40
    body = await _json('Wikimedia Commons', 'GET', COMMONS, params={
        'action': 'query', 'format': 'json', 'formatversion': 2, 'generator': 'search',
        'gsrnamespace': 6, 'gsrsearch': search, 'gsrlimit': size, 'gsroffset': (page - 1) * size,
        'prop': 'imageinfo', 'iiprop': 'url|size|mime|extmetadata', 'iiurlwidth': 320,
        'iiextmetadatafilter': 'License|LicenseShortName|LicenseUrl|Artist'})
    if 'error' in body:  # sent with status 200, for example when the search is too busy
        raise HTTPException(503, 'Wikimedia Commons cannot search right now. Try again later')
    found = []
    for entry in sorted(body.get('query', {}).get('pages', []), key=lambda p: p.get('index', 0)):
        facts = (entry.get('imageinfo') or [{}])[0]
        extra = {k: _plain(str(v.get('value', ''))) for k, v in facts.get('extmetadata', {}).items()}
        code = extra.get('License', '').lower()
        free = code.startswith(('cc0', 'pd'))
        shared = re.match(r'cc-by(-sa)?(-\d|$)', code)
        if facts.get('mime') not in ('image/jpeg', 'image/png', 'image/svg+xml', 'image/webp',
                                     'image/tiff', 'image/gif') \
                or not facts.get('thumburl') or not (free or credit and shared):
            continue
        found.append({
            'source': 'commons', 'id': str(entry['pageid']),
            'name': re.sub(r'\.\w+$', '', entry['title'].removeprefix('File:'))[:200],
            'by': extra.get('Artist', ''), 'license': extra.get('LicenseShortName') or code,
            'licenseUrl': extra.get('LicenseUrl', ''), 'page': facts['descriptionurl'],
            'credit': not free, 'w': facts['width'], 'h': facts['height'],
            'vector': facts['mime'] == 'image/svg+xml',
            'file': facts['url'], 'thumb': facts['thumburl']})
    return {'items': _remember(found), 'next': page + 1 if 'continue' in body else None}


async def _openverse_token():
    if time.time() > _token['until']:
        body = await _json('Openverse', 'POST', f'{OPENVERSE}/auth_tokens/token/', data={
            'grant_type': 'client_credentials', 'client_id': OPENVERSE_ID,
            'client_secret': OPENVERSE_SECRET})
        _token.update(value=body['access_token'], until=time.time() + body['expires_in'] - 300)
    return {'authorization': f'Bearer {_token["value"]}'}


async def search_openverse(query, kind, credit, page):
    if not (OPENVERSE_ID and OPENVERSE_SECRET):
        raise HTTPException(503, 'Openverse needs a free key: set OPENVERSE_ID and OPENVERSE_SECRET')
    params = {'q': query, 'page': page, 'page_size': 20,
              'license': 'cc0,pdm,by,by-sa' if credit else 'cc0,pdm'}
    if kind != 'all':
        params['category'] = 'illustration' if kind == 'clipart' else 'photograph,digitized_artwork'
    body = await _json('Openverse', 'GET', f'{OPENVERSE}/images/', params=params,
                       headers=await _openverse_token())
    names = {'cc0': 'CC0', 'pdm': 'Public domain'}
    found = [{
        'source': 'openverse', 'id': r['id'], 'name': (r.get('title') or 'Untitled')[:200],
        'by': (r.get('creator') or '')[:200],
        'license': names.get(r['license'])
        or f'CC {r["license"].upper()} {r.get("license_version") or ""}'.strip(),
        'licenseUrl': r.get('license_url') or '', 'page': r.get('foreign_landing_url') or '',
        'credit': r['license'] not in names, 'w': r.get('width'), 'h': r.get('height'),
        'vector': r.get('filetype') == 'svg', 'file': r['url'],
        'thumb': f'{OPENVERSE}/images/{r["id"]}/thumb/'} for r in body.get('results', [])]
    return {'items': _remember(found), 'next': page + 1 if page < body.get('page_count', 0) else None}


async def _check_public(url):
    """Openverse links to other sites: never let such a link reach the home network."""
    parts = urlsplit(url)
    if parts.scheme not in ('http', 'https') or not parts.hostname:
        raise HTTPException(502, 'That image has an unusable address')
    await _addresses(parts.hostname, parts.port or 443)


async def download(url, limit=MAX_BYTES, headers=None, to=None):
    """Returns (the file itself, or nothing if it goes into the file `to`; its type)."""
    async with busy:
        for _ in range(5):
            await _check_public(url)
            own = headers if url.startswith(OPENVERSE) else None
            try:
                async with web.stream('GET', url, headers=own) as reply:
                    if reply.is_redirect:
                        place = reply.headers.get('location')
                        if not place:
                            raise HTTPException(502, 'The image site sent an incomplete answer')
                        url = urljoin(url, place)
                        continue
                    if reply.status_code == 429:
                        raise HTTPException(503, 'Too many requests to that site. Try again later')
                    if reply.status_code != 200:
                        raise HTTPException(502, f'The image site answered {reply.status_code}')
                    with open(to, 'wb') if to else io.BytesIO() as out:
                        async for chunk in reply.aiter_bytes():
                            out.write(chunk)
                            if out.tell() > limit:
                                raise HTTPException(413, 'That image file is too large')
                        return None if to else out.getvalue(), reply.headers.get('content-type', '')
            except httpx.HTTPError as error:
                raise HTTPException(502, 'The image could not be downloaded') from error
    raise HTTPException(502, 'The image site keeps redirecting')


def known(source, key):
    if (source, key) not in results:
        raise HTTPException(404, 'Search again to use this image')
    return results[source, key]


async def thumbnail(source, key):
    found = known(source, key)
    headers = await _openverse_token() if source == 'openverse' else None
    data, kind = await download(found['thumb'], 5 * 1024 * 1024, headers)
    if kind.split(';')[0] not in ('image/jpeg', 'image/png', 'image/webp', 'image/gif'):
        raise HTTPException(502, 'Not an image')
    return data, kind


def keep(folder, data, facts):
    """Store one image in the album folder as a printable file plus screen-size copies.

    `data` is the image itself, or the path of a file, which is then gone.
    """
    folder.mkdir(exist_ok=True)
    key = str(uuid.uuid4())
    raw, drawn = folder / f'{key}.raw', folder / f'{key}.drawn'
    try:
        if isinstance(data, bytes):
            raw.write_bytes(data)
        else:
            data.replace(raw)
        source = raw
        with open(raw, 'rb') as file:
            head = file.read(65536).lstrip(b'\xef\xbb\xbf \t\r\n')
        if head.startswith(b'<') and b'<svg' in head.lower():
            subprocess.run([sys.executable, str(Path(__file__).with_name('svg.py')),
                            str(raw), str(drawn)], check=True, timeout=60, capture_output=True)
            source = drawn
        final = printable(source, folder, key)
        with Image.open(final) as image:
            size = image.size
            small = image.convert('RGBA' if image.has_transparency_data else 'RGB')
        for name, side in (('preview', 1600), ('thumbnail', 400)):
            small.thumbnail((side, side))
            small.save(folder / f'{key}.{name}.webp', quality=85)
    except Exception as error:
        for path in folder.glob(f'{key}.*'):
            path.unlink()
        raise HTTPException(400, 'That file is not an image this app can read') from error
    finally:
        raw.unlink(missing_ok=True)
        drawn.unlink(missing_ok=True)
    record = {**facts, 'id': key, 'w': size[0], 'h': size[1], 'added': time.time()}
    safekeeping.write(folder / f'{key}.json', record)  # last: `listing` sees only finished ones
    return record


def listing(folder):
    found = [json.loads(p.read_text(encoding='utf-8')) for p in folder.glob('*.json')]
    return sorted(found, key=lambda r: r['added'])


def file_of(folder, key):
    return next((p for p in (folder / f'{key}.jpg', folder / f'{key}.png') if p.exists()), None)
