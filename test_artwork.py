import asyncio
import io

import httpcore
import httpx
import pytest
from fastapi import HTTPException
from PIL import Image

import artwork

SVG = (b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 10">'
       b'<circle cx="5" cy="5" r="4" fill="red"/></svg>')


def commons_page(key, license_code, mime='image/svg+xml'):
    return {'pageid': key, 'title': f'File:Flower {key}.svg', 'index': key, 'imageinfo': [{
        'width': 20, 'height': 10, 'mime': mime, 'url': f'https://files.test/{key}',
        'thumburl': f'https://files.test/{key}/thumb', 'descriptionurl': 'https://commons.test/x',
        'extmetadata': {'License': {'value': license_code},
                        'LicenseShortName': {'value': license_code.upper()},
                        'Artist': {'value': '<a href="x">Ann &amp; Bo</a>'}}}]}


@pytest.fixture
def web(monkeypatch):
    seen = []

    def answer(request):
        seen.append(request)
        url = str(request.url)
        if url.startswith(artwork.COMMONS):
            return httpx.Response(200, json={'continue': {}, 'query': {'pages': [
                commons_page(3, 'cc-by-sa-4.0'), commons_page(2, 'cc-by-nc-4.0'),
                commons_page(1, 'cc0'), commons_page(4, 'pd', 'application/pdf')]}})
        if url.endswith('/token/'):
            return httpx.Response(200, json={'access_token': 'T', 'expires_in': 3600})
        if '/v1/images/' in url:
            return httpx.Response(200, json={'page_count': 1, 'results': [{
                'id': 'abc', 'title': None, 'license': 'by', 'license_version': '2.0',
                'url': 'https://files.test/abc'}]})
        if url.endswith('/away'):
            return httpx.Response(302, headers={'location': 'http://192.168.1.1/admin'})
        return httpx.Response(200, content=SVG)

    async def lookup(host, port, **_):
        return [(2, 1, 6, '', ('93.184.216.34' if host == 'files.test' else host, port))]

    monkeypatch.setattr(artwork, 'web', httpx.AsyncClient(transport=httpx.MockTransport(answer)))
    monkeypatch.setattr(asyncio.BaseEventLoop, 'getaddrinfo',
                        lambda self, *args, **kwargs: lookup(*args, **kwargs))
    artwork.results.clear()
    return seen


def test_commons_shows_only_free_images_unless_asked(web):
    free = asyncio.run(artwork.search_commons('flower', 'clipart', False, 1))
    assert [r['id'] for r in free['items']] == ['1'] and free['next'] == 2
    assert free['items'][0]['by'] == 'Ann & Bo' and 'file' not in free['items'][0]
    assert 'haslicense:unrestricted' in web[0].url.params['gsrsearch']
    more = asyncio.run(artwork.search_commons('flower', 'all', True, 2))
    assert [(r['id'], r['credit']) for r in more['items']] == [('1', False), ('3', True)]


def test_commons_tells_when_it_cannot_search(monkeypatch):
    busy = httpx.MockTransport(lambda _: httpx.Response(200, json={
        'error': {'code': 'cirrussearch-too-busy-error', 'info': 'Search is currently too busy.'}}))
    monkeypatch.setattr(artwork, 'web', httpx.AsyncClient(transport=busy))
    with pytest.raises(HTTPException) as caught:
        asyncio.run(artwork.search_commons('flower', 'all', False, 1))
    assert caught.value.status_code == 503 and 'Try again later' in caught.value.detail


def test_openverse_uses_the_key(web, monkeypatch):
    with pytest.raises(HTTPException):
        asyncio.run(artwork.search_openverse('sea', 'all', False, 1))
    monkeypatch.setattr(artwork, 'OPENVERSE_ID', 'i')
    monkeypatch.setattr(artwork, 'OPENVERSE_SECRET', 's')
    found = asyncio.run(artwork.search_openverse('sea', 'all', True, 1))['items'][0]
    assert found['license'] == 'CC BY 2.0' and found['credit'] and found['name'] == 'Untitled'
    assert web[-1].headers['authorization'] == 'Bearer T'


@pytest.mark.parametrize('url', ['http://127.0.0.1/', 'http://192.168.1.1/x', 'file:///etc/passwd',
                                 'http://169.254.169.254/', 'https://files.test/away'])
def test_never_reaches_the_home_network(web, url):
    with pytest.raises(HTTPException):
        asyncio.run(artwork.download(url))
    assert all(r.url.host == 'files.test' for r in web)


def test_svg_becomes_a_large_transparent_png(tmp_path):
    record = artwork.keep(tmp_path / 'art', SVG, {'name': 'Dot'})
    path = artwork.file_of(tmp_path / 'art', record['id'])
    with Image.open(path) as image:
        assert image.format == 'PNG' and image.size == (4000, 2000)
        assert image.getpixel((3999, 0))[3] == 0 and image.getpixel((1000, 1000))[0] == 255
    assert [r['id'] for r in artwork.listing(tmp_path / 'art')] == [record['id']]


def test_svg_cannot_read_files(tmp_path):
    secret = tmp_path / 'secret.png'
    Image.new('RGB', (10, 10), '#00ff00').save(secret)
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
           f'width="10" height="10"><image width="10" height="10" xlink:href="{secret.as_uri()}"/>'
           '</svg>').encode()
    record = artwork.keep(tmp_path / 'art', svg, {})
    with Image.open(artwork.file_of(tmp_path / 'art', record['id'])) as image:
        assert image.convert('RGBA').getextrema()[3] == (0, 0)


def test_rejects_other_files(tmp_path):
    with pytest.raises(HTTPException):
        artwork.keep(tmp_path / 'art', b'<html>no</html>', {})
    assert list((tmp_path / 'art').iterdir()) == []


def test_transparent_webp_stays_transparent(tmp_path):
    data = io.BytesIO()
    Image.new('RGBA', (30, 30), (0, 0, 0, 0)).save(data, 'WEBP')
    record = artwork.keep(tmp_path / 'art', data.getvalue(), {})
    assert artwork.file_of(tmp_path / 'art', record['id']).suffix == '.png'


def test_connects_to_the_address_that_was_checked(monkeypatch):
    asked, connected = [], []

    async def lookup(self, host, port, **_):
        asked.append(host)
        # The second answer is another one, as a hostile site could arrange.
        return [(2, 1, 6, '', ('93.184.216.34' if len(asked) == 1 else '192.168.1.1', port))]

    async def connect(self, host, port, **_):
        connected.append(host)
        raise httpcore.ConnectError('offline')
    monkeypatch.setattr(asyncio.BaseEventLoop, 'getaddrinfo', lookup)
    monkeypatch.setattr(httpcore.AnyIOBackend, 'connect_tcp', connect)
    monkeypatch.setattr(artwork, 'getproxies', dict)
    monkeypatch.setattr(artwork, 'web', httpx.AsyncClient(transport=artwork._transport(),
                                                          trust_env=False))
    with pytest.raises(HTTPException):
        asyncio.run(artwork.download('http://files.test/x'))
    assert connected == [] and len(asked) == 2
    with pytest.raises(httpcore.ConnectError):
        asked.clear()
        asyncio.run(artwork.PublicOnly().connect_tcp('files.test', 80))
    assert connected == ['93.184.216.34']


def test_texts_in_a_drawing_have_letters(tmp_path):
    svg = (b'<svg xmlns="http://www.w3.org/2000/svg" width="100" height="40"><text x="5" y="30" '
           b'font-size="30" font-family="%s">%s</text></svg>')
    seen = set()
    for font in (b'Carlito', b'Gelasio'):
        for text in (b'iii', b'WWW'):
            record = artwork.keep(tmp_path / 'art', svg % (font, text), {})
            with Image.open(artwork.file_of(tmp_path / 'art', record['id'])) as image:
                seen.add(image.getchannel('A').getbbox())
    assert None not in seen and len(seen) == 4


def test_a_huge_drawing(tmp_path):
    svg = SVG.replace(b'viewBox="0 0 20 10"', b'viewBox="0 0 20 10" width="25000" height="12500"')
    record = artwork.keep(tmp_path / 'art', svg, {})
    assert (record['w'], record['h']) == (4000, 2000)


def test_downloads_into_a_file(web, tmp_path):
    asyncio.run(artwork.download('https://files.test/1', to=tmp_path / 'x'))
    assert (tmp_path / 'x').read_bytes() == SVG
    record = artwork.keep(tmp_path / 'art', tmp_path / 'x', {})
    assert record['w'] == 4000 and not (tmp_path / 'x').exists()
    with pytest.raises(HTTPException) as error:
        asyncio.run(artwork.download('https://files.test/1', 50, to=tmp_path / 'x'))
    assert error.value.status_code == 413


def test_redirect_to_nowhere(monkeypatch):
    monkeypatch.setattr(artwork, 'web', httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(302))))
    with pytest.raises(HTTPException) as error:
        asyncio.run(artwork.download('https://files.test/1'))
    assert error.value.status_code == 502
