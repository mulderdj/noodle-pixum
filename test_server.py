import errno
import io
import json
import logging
import os
import shutil
import sqlite3
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from fastapi.testclient import TestClient
from lxml import etree
from PIL import Image

import resize
import safekeeping
import server
from mcfx_writer import END_TAG

TEMPLATE = os.environ['MCFX_TEMPLATE']  # see conftest.py
JPEG, HEIC, RAW, CUT = (str(uuid.UUID(int=n)) for n in (1, 2, 3, 4))
asked = []


def picture(kind, size=(3000, 2000)):
    data = io.BytesIO()
    Image.new('RGB', size, 'navy').save(data, kind)
    return data.getvalue()


def noodle(request):
    assert request.headers['x-api-key'] == 'key'
    path = request.url.path
    asked.append(path)
    if path == '/api/search/metadata':
        return httpx.Response(200, json={'assets': {'nextPage': '2', 'items': [
            {'id': JPEG, 'originalFileName': 'a.jpg', 'width': 3000, 'height': 2000,
             'localDateTime': '2026-01-01T00:00:00'}]}})
    if path.endswith('/original'):
        body = {JPEG: picture('JPEG'), HEIC: picture('HEIF'),
                CUT: picture('JPEG')[:9000]}.get(path.split('/')[3], b'raw data')
        return httpx.Response(200, content=body)
    if path == f'/api/assets/{JPEG}':
        return httpx.Response(200, json={'id': JPEG, 'width': 300, 'height': 200,
                                         'updatedAt': 'now', 'thumbhash': 'x'})
    if path == f'/api/assets/{RAW}':
        return httpx.Response(400)
    return httpx.Response(200, content=picture('JPEG', (600, 400)),
                          headers={'content-type': 'image/jpeg'})


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server, 'DATA', tmp_path)
    monkeypatch.setattr(server, 'URL', 'http://noodle')
    monkeypatch.setattr(server, 'KEY', 'key')
    server.tries.clear()
    monkeypatch.setattr(server, 'noodle', httpx.AsyncClient(
        base_url='http://noodle/api', headers={'x-api-key': 'key'},
        transport=httpx.MockTransport(noodle)))
    with TestClient(server.app) as client:
        yield client


@pytest.fixture
def project(client):
    with open(TEMPLATE, 'rb') as file:
        reply = client.post('/api/projects', params={'name': 'Trip: 2026'}, content=file.read())
    assert reply.status_code == 200
    return reply.json()


def item(kind, **values):
    return {'id': uuid.uuid4().hex, 'type': kind, 'x': 10, 'y': 10, 'w': 90, 'h': 60, **values}


def test_design_survives_save_and_export(client, project):
    url = f'/api/projects/{project["id"]}'
    project['spreads']['2'] = {'background': {'left': '#ffeecc', 'right': None}, 'items': [
        item('text', text='Under', size=20),
        item('photo', asset=JPEG, zoom=2, fx=0, r=30, borderWidth=2, radius=5, opacity=.5),
        item('photo', asset=HEIC), item('photo', asset=RAW), item('photo'),
        item('shape', color='#123456'), item('text', text='Over', italic=True, valign='bottom')]}
    project['spreads']['cover']['items'] = [item('photo', asset=JPEG, x=220)]
    assert client.put(url, json=project).json() == {'rev': 2}
    assert client.put(url, json=project).status_code == 409

    client.post(f'{url}/export')
    while (job := client.get(f'{url}/export').json())['state'] == 'running':
        time.sleep(.05)
    assert job['state'] == 'ready', job
    assert any('fullsize' in w['text'] for w in job['warnings'])
    assert any('empty photo frame' in w['text'] and w['page'] == '2' and w['known']
               for w in job['warnings'])

    reply = client.get(f'{url}/export.mcfx')
    assert 'Trip_ 2026.mcfx' in reply.headers['content-disposition'].replace('%20', ' ')
    target = server.DATA / 'check.mcfx'
    target.write_bytes(reply.content)
    with sqlite3.connect(target) as db:
        files = dict(db.execute('SELECT Filename, Data FROM Files'))
    data = files['data.mcf']
    root = etree.fromstring(data[:data.index(END_TAG) + len(END_TAG)])
    page = next(p for p in root.iter('page') if p.get('pagenr') == '2')
    order = [(a.get('areatype'), int(a.find('position').get('zposition')))
             for a in page.iter('area')]
    assert [kind for kind, _ in order] == ['imagearea', 'textarea', 'imagearea', 'imagearea',
                                           'imagearea', 'imagearea', 'textarea']
    assert [z for _, z in order] == sorted({z for _, z in order})
    for image in root.iter('image'):
        body = files[image.get('filename').removeprefix('safecontainer:/')]
        assert Image.open(io.BytesIO(body)).format in ('JPEG', 'PNG')


def test_artwork_as_background(client, project):
    url = f'/api/projects/{project["id"]}'
    paper = client.post(f'{url}/art', params={'name': 'Paper'}, content=picture('PNG')).json()
    assert client.get(f'{url}/art/{paper["id"]}').headers['content-type'] == 'image/webp'
    assert client.get(url).json()['art'] == [paper]
    image = {'asset': paper['id'], 'opacity': .4}
    project['spreads']['4'] = {'background': {'left': '#ffeecc', 'images': {'both': image}},
                               'items': [item('photo', asset=JPEG)]}
    project['spreads']['cover']['background']['images'] = {'both': {'asset': JPEG}}
    assert client.put(url, json=project).status_code == 200
    client.post(f'{url}/export')
    while (job := client.get(f'{url}/export').json())['state'] == 'running':
        time.sleep(.05)
    assert job['state'] == 'ready', job
    with sqlite3.connect(server.DATA / 'projects' / project['id'] / 'export.mcfx') as db:
        data = db.execute("SELECT Data FROM Files WHERE Filename='data.mcf'").fetchone()[0]
    root = etree.fromstring(data[:data.index(END_TAG) + len(END_TAG)])
    page = next(p for p in root.iter('page') if p.get('pagenr') == '4')
    color, backdrop, photo = page.findall('area')
    width = float(page.find('bundlesize').get('width'))
    assert float(backdrop.find('position').get('width')) == width + 60  # 3 mm at both ends
    assert backdrop.find('decoration').get('alpha') == '0.4'
    assert paper['id'] in backdrop.find('image').get('filename')


def test_adjustments_reach_the_print_file(client, project):
    url = f'/api/projects/{project["id"]}'
    paper = client.post(f'{url}/art', content=picture('PNG')).json()['id']
    project['adjust'] = {'exposure': 40}
    project['spreads']['2'] = {
        'background': {'images': {'left': {'asset': JPEG, 'adjust': {'bw': True}}}},
        'items': [item('photo', asset=JPEG), item('photo', asset=JPEG, x=110),
                  item('photo', asset=JPEG, adjust={'contrast': 30}), item('photo', asset=paper),
                  item('photo', asset=paper, adjust={'warmth': 30})]}
    assert client.put(url, json=project).status_code == 200
    assert client.get(url).json()['adjust']['exposure'] == 40
    client.post(f'{url}/export')
    while (job := client.get(f'{url}/export').json())['state'] == 'running':
        time.sleep(.05)
    assert job['state'] == 'ready', job
    with sqlite3.connect(server.DATA / 'projects' / project['id'] / 'export.mcfx') as db:
        files = dict(db.execute('SELECT Filename, Data FROM Files'))
    data = files['data.mcf']
    root = etree.fromstring(data[:data.index(END_TAG) + len(END_TAG)])
    page = next(p for p in root.iter('page') if p.get('pagenr') == '2')
    images = list(page.iter('image'))
    names = [i.get('filename').removeprefix('safecontainer:/') for i in images]
    assert names[1] == names[2] and len(set(names)) == 5  # equal prints are stored once
    assert [i.get('useABK') for i in images] == ['0', '0', '0', '0', '1', '0']
    grey = Image.open(io.BytesIO(files[names[0]])).getpixel((50, 50))
    assert max(grey) - min(grey) <= 2
    assert Image.open(io.BytesIO(files[names[1]])).getpixel((50, 50))[2] > 140


def export(client, url):
    client.post(f'{url}/export')
    while (job := client.get(f'{url}/export').json())['state'] == 'running':
        time.sleep(.05)
    return job


def test_export_for_another_shop(client, project, monkeypatch):
    url, shops = f'/api/projects/{project["id"]}', client.get('/api/settings').json()['shops']
    project['spreads']['2']['items'] = [
        item('photo', asset=JPEG, w=200, h=200), item('text', text='Rome', font='Georgia')]
    project['print'] = {'shop': 'saal', 'width': 900, 'height': 900, 'coverWidth': 1000,
                        'coverHeight': 200, **{k: shops['saal'][k] for k in (
                            'format', 'layout', 'cover', 'inner', 'bleed', 'coverBleed')}}
    client.put(url, json=project).raise_for_status()
    assert client.get(url).json()['print'] == project['print']
    project['spreads']['2']['items'][1].update(text='Rome \U0010fffd')
    project['spreads']['4']['items'] = [item('text', text='word ' * 400),
                                        item('text', text='Fits'), item('photo')]
    project['spreads']['4']['background']['images'] = {'left': {'asset': JPEG, 'zoom': 2}}
    project['photos'] = [{'id': JPEG, 'name': 'a.jpg', 'w': 3000, 'h': 2000, 'taken': ''}]
    client.put(url, json={**project, 'rev': 2}).raise_for_status()
    found = client.get(f'{url}/preflight').json()
    low, text = (i['id'] for i in project['spreads']['2']['items'])
    assert found['texts'] == [
        {'page': '2', 'item': text, 'unknown': 1, 'full': False},
        {'page': '4', 'item': project['spreads']['4']['items'][0]['id'], 'unknown': 0, 'full': True}]
    assert [(d.get('item'), d.get('side'), round(d['dpi'])) for d in found['dpi']] == [
        (low, None, 76), (None, 'left', 28)]
    job = export(client, url)
    assert job['state'] == 'ready' and job['files'] == ['.pdf', '-cover.pdf'], job
    assert any('only 76 dpi' in w['text'] for w in job['warnings'])
    assert client.get(f'{url}/export.pdf').content[:5] == b'%PDF-'
    reply = client.get(f'{url}/export-cover.pdf')
    assert reply.content[:5] == b'%PDF-' and '-cover.pdf' in reply.headers['content-disposition']
    assert client.get(f'{url}/export.mcfx').status_code == 404
    server.jobs.clear()
    assert client.get(f'{url}/export').json()['files'] == job['files']

    project['print'] = None
    client.put(url, json={**project, 'rev': 3}).raise_for_status()
    assert client.get(f'{url}/preflight').json() == {'texts': [], 'dpi': []}
    monkeypatch.setitem(server.jobs, uuid.UUID(project['id']), {'state': 'running', 'shop': 'saal'})
    assert client.post(f'{url}/export').status_code == 409
    server.jobs.clear()
    assert export(client, url)['files'] == ['.mcfx']
    assert client.get(f'{url}/export.pdf').status_code == 404


def pictures(project, page):
    with sqlite3.connect(server.DATA / 'projects' / project['id'] / 'export.mcfx') as db:
        data = db.execute("SELECT Data FROM Files WHERE Filename='data.mcf'").fetchone()[0]
    root = etree.fromstring(data[:data.index(END_TAG) + len(END_TAG)])
    holder = next(p for p in root.iter('page') if p.get(page[0]) == page[1])
    size = [float(holder.find('bundlesize').get(k)) for k in ('width', 'height')]
    boxes = [[float(a.find('position').get(k)) for k in ('left', 'top', 'width', 'height')]
             for a in holder.findall('area') if a.get('areatype') == 'imagearea']
    return size, boxes


def test_pictures_on_the_edge_run_on_past_it(client, project):
    url, book = f'/api/projects/{project["id"]}', project['book']
    w, h = book['width'], book['height']
    project['spreads']['2'] = {
        'background': {'left': '#ffeecc', 'images': {'right': {'asset': JPEG}}},
        'items': [item('photo', asset=JPEG, x=w, y=0, w=w, h=h), item('shape', x=0, y=50),
                  item('photo', asset=JPEG, x=30, y=40), item('shape', x=0, y=50, radius=3),
                  item('shape', x=0, y=50, r=10)]}
    project['spreads']['cover']['background'] = {'left': '#112233'}
    client.put(url, json=project).raise_for_status()
    assert export(client, url)['state'] == 'ready'
    w, h = 10 * w, 10 * h
    size, boxes = pictures(project, ('pagenr', '2'))
    assert boxes == [[-30, -30, w + 30, h + 60], [w, -30, w + 30, h + 60],
                     [w, -30, w + 30, h + 60], [-30, 500, 930, 600], [300, 400, 900, 600],
                     [0, 500, 900, 600], [0, 500, 900, 600]]
    (w, h), boxes = pictures(project, ('type', 'fullcover'))
    assert boxes == [[-100, -100, w + 200, h + 200]]


@pytest.mark.parametrize('change', [None, {'exposure': 20}])
def test_a_damaged_photo_does_not_stop_the_export(client, project, change):
    url = f'/api/projects/{project["id"]}'
    project['photos'] = [{'id': CUT, 'name': 'beach.jpg'}]
    project['adjust'] = change
    project['spreads']['2']['items'] = [item('photo', asset=CUT), item('photo', asset=JPEG)]
    client.put(url, json=project).raise_for_status()
    job = export(client, url)
    assert job['state'] == 'ready' and len(pictures(project, ('pagenr', '2'))[1]) == 2
    assert any('beach.jpg' in w['text'] and w['asset'] == CUT for w in job['warnings'])


def test_next_export_only_makes_what_changed(client, project, monkeypatch):
    url = f'/api/projects/{project["id"]}'
    photos = [item('photo', asset=JPEG), item('photo', asset=JPEG, adjust={'contrast': 9})]
    project['spreads']['2']['items'] = photos
    client.put(url, json=project).raise_for_status()

    def downloads():
        asked.clear()
        assert export(client, url)['state'] == 'ready'
        return sum(path.endswith('/original') for path in asked)
    assert [downloads(), downloads()] == [1, 0]
    photos[1]['adjust'] = {'contrast': 10}
    client.put(url, json={**project, 'rev': 2}).raise_for_status()
    assert [downloads(), downloads()] == [1, 0]
    folder = server.DATA / 'projects' / project['id']
    assert len(list((folder / 'prints').iterdir())) == 2 and not list(folder.glob('work-*'))
    monkeypatch.setattr(server, '_facts', lambda asset: {'version': 'edited'})
    assert downloads() == 1


def test_finished_export_survives_a_restart(client, project, monkeypatch):
    url = f'/api/projects/{project["id"]}'
    assert client.get(f'{url}/export').json() == {'state': 'none'}
    export(client, url)
    monkeypatch.setattr(server, 'jobs', {})
    assert client.get(f'{url}/export').json()['state'] == 'ready'
    assert client.get(f'{url}/export.mcfx').status_code == 200


def test_full_disk_is_reported_as_such(client, project, monkeypatch):
    url = f'/api/projects/{project["id"]}'
    project['spreads']['2']['items'] = [item('photo', asset=JPEG)]
    client.put(url, json=project).raise_for_status()

    def full(*_):
        raise OSError(errno.ENOSPC, 'No space left on device')
    monkeypatch.setattr(server.exporter, 'finish', full)
    job = export(client, url)
    assert job['state'] == 'failed' and 'disk' in job['error'] and not job['warnings']


def test_saving_from_two_windows(client, project):
    url = f'/api/projects/{project["id"]}'
    assert client.put(url, json={**project, 'by': 'a'}).json() == {'rev': 2}
    # The answer got lost, so window a sends it again; window b is too late.
    assert client.put(url, json={**project, 'by': 'a'}).json() == {'rev': 3}
    mine = {**project, 'by': 'b', 'name': 'Mine'}
    assert client.put(url, json=mine).status_code == 409
    made = client.post(f'{url}/copy', json=mine).json()['id']
    assert client.get(f'/api/projects/{made}').json()['name'] == 'Mine (copy)'
    assert client.get(url).json()['name'] == project['name']


def test_guides_and_text_styles(client, project):
    url = f'/api/projects/{project["id"]}'
    project['guides'] = {'pages': {'x': [20.5], 'y': []}, 'cover': {'x': [], 'y': [100]}}
    project['styles'] = [{'id': 's', 'name': 'Title', 'size': 30, 'bold': True}]
    project['spreads']['2']['items'] = [item('text', text='Hi', style='s')]
    client.put(url, json=project).raise_for_status()
    found = client.get(url).json()
    assert found['guides'] == project['guides'] and found['styles'][0]['font'] == 'Arial'
    assert found['spreads']['2']['items'][0]['style'] == 's'
    made = client.post(f'{url}/product', content=open(TEMPLATE, 'rb').read()).json()['id']
    assert client.get(f'/api/projects/{made}').json()['guides'] == project['guides']
    client.put(url, json={**project, 'rev': 2, 'guides': None, 'styles': []}).raise_for_status()
    at = client.get(f'{url}/versions').json()[0]['at']
    client.post(f'{url}/versions/{at}').raise_for_status()
    assert client.get(url).json()['styles'] == found['styles']
    for bad in ({'guides': {'pages': {'x': ['a']}}}, {'styles': [{'id': 's', 'name': ''}]}):
        assert client.put(url, json={**project, 'rev': 4, **bad}).status_code == 422


def test_guides_and_styles_scale_with_the_page():
    old = {'width': 200, 'height': 200, 'coverWidth': 420, 'coverHeight': 200}
    new = {'width': 300, 'height': 400, 'coverWidth': 630, 'coverHeight': 400}
    data = {'guides': {k: {'x': [10], 'y': [10]} for k in ('pages', 'cover')}, 'styles': [{'size': 10}]}
    made = resize.helpers(data, old, new)
    assert made == {'guides': {k: {'x': [15], 'y': [20]} for k in ('pages', 'cover')},
                    'styles': [{'size': 15}]}
    assert data['styles'] == [{'size': 10}]
    assert resize.helpers({}, old, new) == {'guides': None, 'styles': None}


def test_saved_layouts(client, project):
    layout = {'name': 'Mine', 'w': 200, 'h': 200, 'items': [item('photo', asset=JPEG), item('text')]}
    client.post('/api/layouts', json=layout).raise_for_status()
    saved = client.get('/api/layouts').json()
    assert saved[0]['name'] == 'Mine' and saved[0]['items'][0]['asset'] is None
    assert client.post('/api/layouts', json={**layout, 'items': []}).status_code == 422
    backup = client.get('/api/backup').content
    client.post('/api/backup', content=backup).raise_for_status()
    assert client.get('/api/layouts').json() == saved  # no doubles
    client.delete(f'/api/layouts/{saved[0]["id"]}').raise_for_status()
    assert client.get('/api/layouts').json() == []
    client.post('/api/backup', content=backup).raise_for_status()
    assert client.get('/api/layouts').json() == saved


@pytest.fixture
def link(client, project):
    """A shared album with one photo and one image in it, and one unused photo."""
    url = f'/api/projects/{project["id"]}'
    art = [client.post(f'{url}/art', content=picture('PNG')).json()['id'] for _ in range(2)]
    project['photos'] = [{'id': i, 'name': 'secret.jpg', 'taken': '2026'} for i in (JPEG, HEIC)]
    project['spreads']['2']['items'] = [item('photo', asset=JPEG), item('photo', asset=art[0])]
    client.put(url, json=project).raise_for_status()
    client.post(f'{url}/share').raise_for_status()
    secret = client.get(f'{url}/share').json()['secret']
    return f'/share/{project["id"]}/{secret}', url, art


def test_a_link_shows_one_album_only(client, project, link, monkeypatch):
    link, url, art = link
    monkeypatch.setattr(server, 'PASSWORD', 'x')
    page = client.get(f'{link}/')
    assert page.status_code == 200 and page.headers['referrer-policy'] == 'no-referrer'
    seen = client.get(f'{link}/album')
    assert seen.json()['photos'] == [{'id': JPEG, 'w': None, 'h': None}]
    assert [a['id'] for a in seen.json()['art']] == art[:1] and 'secret.jpg' not in seen.text
    assert client.get(f'{link}/photo/{JPEG}').status_code == 200
    assert client.get(f'{link}/art/{art[0]}').status_code == 200
    for path in (f'{link}/photo/{HEIC}', f'{link}/photo/{art[1]}', f'{link}/art/{art[1]}',
                 f'{link[:-1]}/album', f'/share/{uuid.uuid4()}/x/album'):
        assert client.get(path).status_code == 404, path
    for path in ('/', '/index.html', '/api/projects', url, f'{url}/share', f'/api/image/{JPEG}',
                 '/api/backup', '/share', '/view.html', '/fonts/../index.html',
                 '/fonts/%2e%2e/index.html'):
        assert client.get(path).status_code == 401, path
    assert client.get('/api/projects', headers={'host': 'x/share/?'}).status_code == 401
    for path in ('/share/..%2fapi/projects', '/share/%2e%2e/api/projects', '/share//api/projects'):
        assert client.get(path).status_code in (401, 404), path
    for path in ('/style.css', '/view.js', '/draw.js', '/adjust.js'):
        assert client.get(path).status_code == 200, path

    mine = {'auth': ('me', 'x')}
    client.delete(f'{url}/share', **mine).raise_for_status()
    assert client.get(f'{link}/album').status_code == 404
    assert 'Loading' in client.get(f'{link}/').text  # this page then tells that it is over
    client.post(f'{url}/share', **mine).raise_for_status()
    assert client.get(f'{link}/album').status_code == 404  # a new link, not the old one


def test_deleting_an_album_stops_its_link(client, project, link):
    link, url, _ = link
    client.delete(url).raise_for_status()
    assert client.get(f'{link}/album').status_code == 404
    client.post(f'/api/trash/{project["id"]}/restore').raise_for_status()
    assert client.get(f'{link}/album').status_code == 404


def test_comments(client, project, link):
    link, url, _ = link
    found = client.post(f'{link}/comments', json={'page': '2', 'name': ' Ann ', 'text': ' Nice '})
    note = found.json()[0]
    assert (note['name'], note['text'], note['done']) == ('Ann', 'Nice', False)
    assert note['near'] == [i['id'] for i in project['spreads']['2']['items']]
    for bad, status in (({'page': '2', 'text': '  '}, 422), ({'page': '999', 'text': 'x'}, 400),
                        ({'page': '2', 'text': 'x' * 2001}, 422), ({'text': 'x' * 30000}, 413)):
        assert client.post(f'{link}/comments', json=bad).status_code == status
    assert client.post(f'{link}/comments', content=iter([b'{}'])).status_code == 413
    client.post(f'{url}/comments/{note["id"]}?done=true').raise_for_status()
    assert client.get(f'{link}/album').json()['comments'][0]['done'] is True

    backup = client.get('/api/backup').content
    assert b'share.json' not in backup
    shutil.rmtree(server.DATA)
    client.post('/api/backup', content=backup).raise_for_status()
    assert client.get(f'{url}/share').json() == {'secret': None, 'comments': [{**note, 'done': True}]}
    client.delete(f'{url}/comments/{note["id"]}').raise_for_status()
    assert client.get(f'{url}/share').json()['comments'] == []


def test_photo_details(client, monkeypatch):
    allowed = [True]

    def answer(request):
        if request.url.path == '/api/faces':
            box = {'imageWidth': 1000, 'imageHeight': 500, 'boundingBoxY1': 50, 'boundingBoxY2': 150}
            return httpx.Response(200 if allowed[0] else 403, json=[
                {**box, 'boundingBoxX1': 100, 'boundingBoxX2': 200},
                {**box, 'boundingBoxX1': 300, 'boundingBoxX2': 305},  # far away
                {**box, 'boundingBoxX1': -20, 'boundingBoxX2': 90, 'imageWidth': 0}])
        return httpx.Response(200, json={'id': JPEG, 'width': 300, 'height': 200, 'exifInfo': {
            'city': 'Rome', 'state': None, 'country': 'Italy', 'description': ' Dinner '}})
    monkeypatch.setattr(server, 'noodle', httpx.AsyncClient(
        base_url='http://noodle/api', transport=httpx.MockTransport(answer)))
    monkeypatch.setattr(server, 'seen_faces', {})
    allowed[0] = False
    assert client.post('/api/photos/check', json=[JPEG]).json()['facts'][JPEG]['faces'] is None
    allowed[0] = True
    found = client.post('/api/photos/check', json=[JPEG]).json()['facts'][JPEG]
    assert found['faces'] == [[.1, .1, .2, .3]]
    assert [found[n] for n in ('city', 'state', 'country', 'description')] == [
        'Rome', '', 'Italy', 'Dinner']


def test_finds_lost_light(client, project, monkeypatch):
    grey = io.BytesIO()
    Image.new('RGB', (100, 100), (200, 200, 200)).save(grey, 'PNG')
    monkeypatch.setattr(server, 'noodle', httpx.AsyncClient(
        base_url='http://noodle/api', transport=httpx.MockTransport(lambda request: httpx.Response(
            200, content=grey.getvalue(), headers={'content-type': 'image/png'}))))
    url = f'/api/projects/{project["id"]}'
    light, dark = item('photo', asset=JPEG, adjust={'exposure': 100}), item('photo', asset=JPEG)
    project['spreads']['2']['items'] = [light, dark, item('photo', asset=HEIC, adjust={'warmth': 5})]
    skin = io.BytesIO()
    Image.new('RGB', (100, 100), (230, 150, 130)).save(skin, 'PNG')
    art = client.post(f'{url}/art', content=skin.getvalue()).json()['id']
    strong = item('photo', asset=art, adjust={'saturation': 100})
    project['spreads']['4']['items'] = [strong]
    client.put(url, json=project).raise_for_status()
    found = client.get(f'{url}/light').json()
    assert sorted(found, key=lambda f: f['page']) == [
        {'page': '2', 'item': light['id'], 'asset': JPEG, 'white': 1, 'black': 0,
         'color': 0},
        {'page': '4', 'item': strong['id'], 'asset': art, 'white': 0, 'black': 0, 'color': 1}]


def test_trash(client, project):
    url, trash = f'/api/projects/{project["id"]}', f'/api/trash/{project["id"]}'
    export(client, url)
    assert client.delete(url).status_code == 200
    assert client.get(url).status_code == 404 and client.get('/api/projects').json() == []
    assert [p['id'] for p in client.get('/api/trash').json()] == [project['id']]
    client.post(f'{trash}/restore').raise_for_status()
    assert client.get(url).json()['name'] == project['name']
    assert client.get(f'{url}/export').json() == {'state': 'none'}
    client.delete(url)
    path = server.DATA / 'trash' / project['id'] / 'project.json'
    path.write_text(json.dumps({**json.loads(path.read_text()), 'deleted': time.time() - 31 * 86400}))
    assert client.get('/api/trash').json() == [] and not path.parent.exists()


def test_earlier_versions(client, project, monkeypatch):
    url, now = f'/api/projects/{project["id"]}', time.time()
    clock = [now - 40 * 86400]
    monkeypatch.setattr(time, 'time', lambda: clock[0])

    def save(name, later):
        clock[0] += later
        data = client.get(url).json()
        client.put(url, json={**data, 'name': name}).raise_for_status()
    save('Old', 0)
    save('B', 60)
    clock[0] = now - 3 * 86400 - now % 86400
    for n in range(3):
        save(f'Hour {n}', 3700)
    clock[0] = now
    save('Today', 0)
    save('Oops', 60)
    save('Oops 2', 60)
    found = client.get(f'{url}/versions').json()
    assert [v['name'] for v in found] == ['Today', 'Hour 2']  # hourly today, daily before, 30 days
    client.post(f'{url}/versions/{found[0]["at"]}').raise_for_status()
    assert client.get(url).json()['name'] == 'Today'
    assert client.get(f'{url}/versions').json()[0]['name'] == 'Oops 2'
    assert client.post(f'{url}/versions/12').status_code == 404


def test_backup_and_restore(client, project):
    url = f'/api/projects/{project["id"]}'
    art = client.post(f'{url}/art', content=picture('PNG')).json()
    project['spreads']['2']['items'] = [item('photo', asset=art['id'], adjust={'warmth': 9})]
    for rev in (1, 2):
        client.put(url, json={**project, 'rev': rev}).raise_for_status()
    backup = client.get('/api/backup')
    assert backup.headers['content-type'] == 'application/zip'
    assert not list(server.DATA.glob('backup-*'))
    assert client.post('/api/backup', content=backup.content).json() == {'count': 1}
    assert sorted(p['name'] for p in client.get('/api/projects').json()) == [
        'Trip: 2026', 'Trip: 2026 (restored)']

    shutil.rmtree(server.DATA)  # a new server
    client.post('/api/backup', content=backup.content).raise_for_status()
    data = client.get(url).json()
    assert data['art'] == [art] and data['book'] == project['book']
    assert data['spreads']['2']['items'][0]['adjust']['warmth'] == 9
    assert len(client.get(f'{url}/versions').json()) == 1
    client.put(url, json=data).raise_for_status()
    assert export(client, url)['state'] == 'ready'


def test_rejects_bad_backups(client, project):
    good = client.get('/api/backup').content

    def changed(name, body):
        out = io.BytesIO(good)
        with zipfile.ZipFile(out, 'a') as file:
            file.writestr(name, body)
        return out.getvalue()
    other = uuid.uuid4()
    for bad in (b'no zip', changed('../x.json', '{}'), changed(f'{other}/project.json', '{}'),
                changed(f'{project["id"]}/art/{other}.json', '{"id": 1}'), good[:-500]):
        assert client.post('/api/backup', content=bad).status_code == 400
    assert len(client.get('/api/projects').json()) == 1 and not list(server.DATA.glob('restore-*'))


@pytest.mark.parametrize('listen, status', [('0.0.0.0', 503), ('192.168.1.5', 503), ('', 200),
                                            ('127.0.0.1', 200), ('[::1]', 200)])
def test_needs_a_password_on_the_network(client, monkeypatch, listen, status):
    monkeypatch.setattr(server, 'LISTEN', listen.strip('[]'))
    assert client.get('/').status_code == status
    monkeypatch.setattr(server, 'PASSWORD', 'x')
    assert client.get('/', auth=('me', 'x')).status_code == 200


def test_rejects_wild_adjustments(client, project):
    project['adjust'] = {'exposure': 1000}
    assert client.put(f'/api/projects/{project["id"]}', json=project).status_code == 422


def test_photos_are_checked_for_changes(client):
    reply = client.post('/api/photos/check', json=[JPEG, RAW]).json()
    facts = reply['facts']
    assert reply['missing'] == [RAW] and not reply['unreachable']
    assert list(facts) == [JPEG] and facts[JPEG]['w'] == 300 and len(facts[JPEG]['version']) == 12


def test_product_is_shown(client, project):
    with sqlite3.connect(TEMPLATE) as db:
        data = db.execute("SELECT Data FROM Files WHERE Filename='data.mcf'").fetchone()[0]
    code = etree.fromstring(data[:data.index(END_TAG) + len(END_TAG)]).get('productname')
    shown = client.get(f'/api/projects/{project["id"]}').json()['product']
    assert code in shown and '%' not in shown
    assert client.get('/api/projects').json()[0]['product'] == shown


def other_book(path, width, height, pages):
    """The template with another page size and fewer pages."""
    shutil.copy(TEMPLATE, path)
    with sqlite3.connect(path) as db:
        data = db.execute("SELECT Data FROM Files WHERE Filename='data.mcf'").fetchone()[0]
        end = data.index(END_TAG) + len(END_TAG)
        root = etree.fromstring(data[:end])
        for page in list(root.iter('page')):
            if page.get('type') == 'normalpage' and int(page.get('pagenr')) > pages:
                page.getparent().remove(page)
            elif page.get('type') != 'fullcover' and page.find('bundlesize') is not None:
                page.find('bundlesize').set('width', str(width * 20))
                page.find('bundlesize').set('height', str(height * 10))
        db.execute("UPDATE Files SET Data=? WHERE Filename='data.mcf'",
                   (etree.tostring(root) + data[end:],))
    return path.read_bytes()


def test_change_product(client, project, tmp_path):
    url = f'/api/projects/{project["id"]}'
    art = client.post(f'{url}/art', content=picture('PNG')).json()['id']
    project['spreads']['2']['items'] = [item('photo', asset=JPEG, x=0, y=0), item('photo', asset=art)]
    project['spreads']['24']['items'] = [item('text', text='Bye')]
    project['print'] = {'shop': 'own', 'format': 'pdf', 'layout': 'single', 'cover': 'none',
                        'inner': True, 'width': 200, 'height': 200, 'bleed': 3, 'coverBleed': 3,
                        'coverWidth': 400, 'coverHeight': 200}
    client.put(url, json=project).raise_for_status()
    before = client.get(url).json()
    small = other_book(tmp_path / 'small.mcfx', 102.5, 135, 20)

    report = client.post(f'{url}/product?check=true', content=small).json()
    assert report['lost'] == [24] and report['new']['book']['width'] == 102.5
    assert client.post(f'{url}/product', content=small).status_code == 409
    assert client.post(f'{url}/product', content=b'no').status_code == 400
    assert len(client.get('/api/projects').json()) == 1  # nothing is left behind

    made = client.post(f'{url}/product?drop=true', content=small).json()['id']
    assert client.get(url).json() == before
    copy = client.get(f'/api/projects/{made}').json()
    assert copy['print'] is None and copy['spreads']['2']['items'][0]['w'] == 45 and copy['art'][0]['id'] == art
    assert client.put(f'/api/projects/{made}', json=copy).status_code == 200
    client.post(f'/api/projects/{made}/export')
    while (job := client.get(f'/api/projects/{made}/export').json())['state'] == 'running':
        time.sleep(.05)
    assert job['state'] == 'ready', job


def test_photos_are_listed(client):
    reply = client.get('/api/photos', params={'album': str(uuid.uuid4())}).json()
    assert reply['next'] == 2 and reply['items'][0]['w'] == 3000


def test_rejects_bad_template(client):
    assert client.post('/api/projects', params={'name': 'x'}, content=b'nope').status_code == 400
    assert client.get('/api/projects').json() == []


def test_password_and_foreign_sites(client, monkeypatch):
    assert client.post('/api/projects', params={'name': 'x'},
                       headers={'sec-fetch-site': 'cross-site'}).status_code == 403
    monkeypatch.setattr(server, 'PASSWORD', 'sécret')
    assert client.get('/api/projects').status_code == 401
    assert client.get('/').status_code == 401
    assert client.get('/', auth=('me', 'wrong')).status_code == 401
    assert client.get('/', auth=('me', 'sécret')).status_code == 200


def test_needs_a_password_behind_a_proxy(client, monkeypatch):
    for name in ('X-Forwarded-For', 'Forwarded'):
        assert client.get('/api/projects', headers={name: 'for=1.2.3.4'}).status_code == 503
    monkeypatch.setattr(server, 'OPEN_PROXY', True)
    assert client.get('/api/projects', headers={'X-Forwarded-For': '1.2.3.4'}).status_code == 200
    monkeypatch.setattr(server, 'OPEN_PROXY', False)
    monkeypatch.setattr(server, 'PASSWORD', 'x')
    assert client.get('/api/projects', auth=('', 'x'),
                      headers={'X-Forwarded-For': '1.2.3.4'}).status_code == 200


def test_guessing_the_password_is_slow(client, monkeypatch):
    clock = [time.monotonic()]
    monkeypatch.setattr(time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(server, 'PASSWORD', 'x')
    for _ in range(30):  # a browser that asks first is not guessing
        assert client.get('/').status_code == 401
    for _ in range(20):
        assert client.get('/', auth=('', 'wrong')).status_code == 401
    assert client.get('/', auth=('', 'x')).status_code == 429
    clock[0] += 61
    assert client.get('/', auth=('', 'x')).status_code == 200


def test_a_damaged_album_does_not_hide_the_others(client, project):
    broken = server.DATA / 'projects' / str(uuid.uuid4())
    broken.mkdir()
    (broken / 'project.json').write_text('')
    assert [p['id'] for p in client.get('/api/projects').json()] == [project['id']]
    backup = client.get('/api/backup').content
    assert client.post('/api/backup', content=backup).json() == {'count': 1}


def test_saving_at_the_same_time(tmp_path):
    path = tmp_path / 'x.json'
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda n: safekeeping.write(path, ['x' * 5000, n]), range(200)))
    assert safekeeping.read(path)[0] == 'x' * 5000 and list(tmp_path.iterdir()) == [path]


def test_layouts_saved_at_the_same_time_are_all_kept(client):
    def save(n):
        return client.post('/api/layouts', json={'id': str(uuid.uuid4()), 'name': str(n), 'w': 100,
                                                 'h': 100, 'items': [item('photo')]}).status_code
    with ThreadPoolExecutor(8) as pool:
        assert set(pool.map(save, range(40))) == {200}
    assert len(client.get('/api/layouts').json()) == 40


def test_backups_that_are_too_large(client, project, monkeypatch):
    backup = client.get('/api/backup').content
    monkeypatch.setattr(server, 'MAX_BACKUP', 1000)
    assert client.post('/api/backup', content=backup).status_code == 413
    monkeypatch.setattr(server, 'MAX_BACKUP', 2 ** 31)
    for name, value in (('MAX_BACKUP', 100000), ('MAX_FILES', 1)):
        with monkeypatch.context() as patch:
            patch.setattr(safekeeping, name, value)
            assert client.post('/api/backup', content=backup).status_code == 400
    assert len(client.get('/api/projects').json()) == 1
    assert not list(server.DATA.glob('restore-*'))


@pytest.mark.parametrize('code', [
    'CREATE TRIGGER t AFTER UPDATE ON Files BEGIN DELETE FROM Files; END',
    'CREATE VIEW v AS SELECT 1', 'CREATE TABLE Other(a)'])
def test_rejects_books_with_code_inside(client, tmp_path, code):
    path = tmp_path / 'bad.mcfx'
    shutil.copy(TEMPLATE, path)
    with sqlite3.connect(path) as db:
        db.execute(code)
    assert client.post('/api/projects', params={'name': 'x'},
                       content=path.read_bytes()).status_code == 400


def answers(monkeypatch, answer):
    monkeypatch.setattr(server, 'noodle', httpx.AsyncClient(
        base_url='http://noodle/api', headers={'x-api-key': 'key'},
        transport=httpx.MockTransport(answer)))


def test_photos_that_are_gone_and_photos_that_cannot_be_asked(client, monkeypatch):
    def answer(request):
        asset = request.url.path.split('/')[-1]
        if asset == RAW:
            return httpx.Response(429)
        return httpx.Response(404) if asset == JPEG else \
            httpx.Response(200, json={'id': asset, 'isTrashed': True})
    answers(monkeypatch, answer)
    assert client.post('/api/photos/check', json=[JPEG]).json() == {
        'facts': {}, 'missing': [JPEG], 'unreachable': False}
    reply = client.post('/api/photos/check', json=[JPEG, HEIC, RAW]).json()
    assert sorted(reply['missing']) == [JPEG, HEIC] and reply['unreachable']
    answers(monkeypatch, lambda request: httpx.Response(200, text='<html>Sign in</html>'))
    assert client.get('/api/albums').status_code == client.get('/api/photos').status_code == 502


@pytest.mark.parametrize('turn, size', [(None, (4000, 3000)), (1, (4000, 3000)), ('6', (3000, 4000)),
                                        (8, (3000, 4000))])
def test_size_of_a_photo_the_camera_stored_sideways(turn, size):
    exif = {'exifImageWidth': 4000, 'exifImageHeight': 3000, 'orientation': turn}
    assert tuple(server._facts({'exifInfo': exif})[n] for n in 'wh') == size
    known = server._facts({'width': 30, 'height': 40, 'exifInfo': exif})
    assert (known['w'], known['h']) == (30, 40)


def test_asks_again_for_an_original(client, project, monkeypatch):
    monkeypatch.setattr(server, 'RETRY', (0, 0))
    url, tries = f'/api/projects/{project["id"]}', []

    def answer(request):
        if request.url.path.endswith('/original'):
            tries.append(1)
            if len(tries) < 3:
                return httpx.Response(503)
        return noodle(request)
    answers(monkeypatch, answer)
    project['spreads']['2']['items'] = [item('photo', asset=JPEG)]
    client.put(url, json=project).raise_for_status()
    assert export(client, url)['warnings'] == [] and len(tries) == 3


def test_deletes_artwork_that_is_not_used(client, project):
    url = f'/api/projects/{project["id"]}'
    skin = io.BytesIO()
    Image.new('RGB', (50, 50), 'navy').save(skin, 'PNG')
    art = client.post(f'{url}/art', content=skin.getvalue()).json()['id']
    project['spreads']['2']['background']['images'] = {'left': {'asset': art}}
    rev = client.put(url, json=project).json()['rev']
    assert client.delete(f'{url}/art/{art}').status_code == 409
    project['spreads']['2']['background']['images'] = {}
    client.put(url, json={**project, 'rev': rev}).raise_for_status()
    assert client.delete(f'{url}/art/{art}').status_code == 200
    assert client.get(url).json()['art'] == [] and not list(server.DATA.glob(f'projects/*/art/{art}*'))
    assert client.delete(f'{url}/art/{art}').status_code == 404


def remade(backup, change):
    """The backup with each file passed through `change(name, data)`."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(backup)) as old, zipfile.ZipFile(out, 'w') as new:
        for name in old.namelist():
            new.writestr(name, change(name, old.read(name)))
    return out.getvalue()


def test_backup_from_another_version_or_with_damaged_artwork(client, project):
    url = f'/api/projects/{project["id"]}'
    skin = io.BytesIO()
    Image.effect_noise((200, 200), 50).convert('RGB').save(skin, 'JPEG')
    client.post(f'{url}/art', content=skin.getvalue()).raise_for_status()
    good = client.get('/api/backup').content

    def version(number):
        def change(name, data):
            if not name.endswith('/project.json'):
                return data
            album = json.loads(data)
            assert album.pop('schemaVersion') == 1
            return json.dumps({**album, **({'schemaVersion': number} if number else {})})
        return client.post('/api/backup', content=remade(good, change))
    assert version(None).json() == {'count': 1}
    assert version(2).status_code == 400 and 'newer version' in version(2).json()['detail']
    for ending in ('.jpg', '.preview.webp'):
        for damage in (lambda data: data[:len(data) // 2], lambda data: b'GIF89a' + data[6:]):
            bad = remade(good, lambda name, data: damage(data) if name.endswith(ending) else data)
            assert client.post('/api/backup', content=bad).status_code == 400
    assert len(client.get('/api/projects').json()) == 2


def test_going_back_restores_the_shop_even_within_a_second(client, project, monkeypatch):
    url = f'/api/projects/{project["id"]}'
    size = {'format': 'pdf', 'layout': 'double', 'cover': 'apart', 'inner': False, 'bleed': 3,
            'coverBleed': 3, 'width': 200, 'height': 200, 'coverWidth': 410, 'coverHeight': 200}
    monkeypatch.setattr(server.time, 'time', lambda: 1.8e9)
    rev = client.put(url, json={**project, 'print': {'shop': 'saal', **size}}).json()['rev']
    client.put(url, json={**project, 'rev': rev, 'name': 'Two'}).raise_for_status()
    first = client.get(f'{url}/versions').json()[-1]['at']
    client.post(f'{url}/versions/{first}').raise_for_status()
    assert client.get(url).json()['print']['shop'] == 'saal'
    client.post(f'{url}/versions/{first}').raise_for_status()
    found = client.get(f'{url}/versions').json()
    assert len(found) == 3 and 'Two' in [v['name'] for v in found]


def test_start_removes_what_a_crash_left(tmp_path, monkeypatch):
    monkeypatch.setattr(server, 'DATA', tmp_path)
    album = tmp_path / 'projects' / 'a'
    keep = [album / 'project.json', album / 'prints' / 'x.jpg', album / 'art' / 'x.png',
            album / 'export.mcfx', tmp_path / 'layouts.json']
    lose = [tmp_path / 'restore-1' / 'backup.zip', album / 'work-1' / 'x', album / 'art' / 'x.raw',
            album / 'export.mcfx.part', album / '.project.json.1.part']
    for path in keep + lose:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    with TestClient(server.app):
        assert all(p.exists() for p in keep) and not any(p.exists() for p in lose)
        assert not (album / 'work-1').exists() and not (tmp_path / 'restore-1').exists()


def test_health_needs_no_password(client, monkeypatch):
    monkeypatch.setattr(server, 'PASSWORD', 'secret')
    assert client.get('/healthz').json() == {'ok': True}
    assert client.get('/api/projects').status_code == 401


def test_log_hides_shared_links(caplog):
    log = logging.getLogger('uvicorn.access')
    was, log.propagate = log.propagate, True
    try:
        with caplog.at_level('INFO', 'uvicorn.access'):
            log.info('%s - "%s %s HTTP/%s" %d', '1.2.3.4:5', 'GET', '/share/abc/s3cret/album?v=2',
                     '1.1', 200)
    finally:
        log.propagate = was
    assert 's3cret' not in caplog.text and '/share/abc/[hidden]/album?v=2' in caplog.text


def test_how_long_browsers_keep_pictures(client, project, monkeypatch):
    asked = []

    def answer(request):
        if request.url.path.endswith('/thumbnail'):
            asked.append(request.url.params['size'])
        return noodle(request)
    answers(monkeypatch, answer)
    url = f'/api/projects/{project["id"]}'
    project['spreads']['2']['items'] = [item('photo', asset=JPEG)]
    client.put(url, json=project).raise_for_status()

    def kept(path, **params):
        reply = client.get(path, params=params)
        assert reply.status_code == 200
        return reply.headers['cache-control']
    assert kept(f'/api/image/{JPEG}', v='1') == 'private, max-age=31536000, immutable'
    assert kept(f'/api/image/{JPEG}') == 'private, no-cache'
    client.post(f'{url}/share').raise_for_status()
    secret = client.get(f'{url}/share').json()['secret']
    photo = f'/share/{project["id"]}/{secret}/photo/{JPEG}'
    assert kept(photo, v='1', size='thumbnail') == kept(photo, v='1') == 'private, max-age=86400'
    assert asked == ['thumbnail', 'thumbnail', 'thumbnail', 'preview']
    assert client.get(photo, params={'size': 'original'}).status_code == 422


def test_claude_sees_only_what_is_switched_on(client, project, monkeypatch):
    monkeypatch.setattr(server, 'PASSWORD', 'secret')
    me, url = ('', 'secret'), f'/api/projects/{project["id"]}'
    mine = f'/claude/albums/{project["id"]}'
    project['photos'] = [{'id': JPEG, 'name': 'Anna.jpg', 'w': 3000, 'h': 2000}]
    project['spreads']['2']['items'] = [item('photo', asset=JPEG), item('text', text='Rome')]
    client.put(url, json=project, auth=me).raise_for_status()
    assert client.get('/claude/albums').status_code == 401
    key = client.post('/api/claude/key', auth=me).json()['key']
    assert key not in (server.DATA / 'claude.json').read_text()
    claude = {'authorization': f'Bearer {key}'}

    def get(path):
        return client.get(path, headers=claude)
    looks = [f'{mine}/pages/2', f'{mine}/photos/{JPEG}']
    asked.clear()
    assert get('/claude/albums').json() == []  # everything is off at first
    for path in (mine, f'{mine}/facts', f'{mine}/texts', *looks):
        assert get(path).status_code == 404
    assert client.post(f'{mine}/copy', headers=claude | {'content-length': '0'}).status_code == 404
    client.put(f'{url}/claude', json={'work': False, 'photos': True}, auth=me)
    assert [get(path).status_code for path in looks] == [404, 404]

    client.put(f'{url}/claude', json={'work': True}, auth=me)
    assert [a['photos'] for a in get('/claude/albums').json()] == [False]
    assert 'Anna' not in get(mine).text and get(mine).json()['photos'][0]['id'] == JPEG
    assert set(get(f'{mine}/facts').json()['facts'][JPEG]) == {'w', 'h', 'faces', 'city',
                                                              'country'}
    assert [get(path).status_code for path in looks] == [403, 403]
    assert not [path for path in asked if 'thumbnail' in path]

    client.put(f'{url}/claude', json={'work': True, 'photos': True}, auth=me)
    page = get(looks[0])
    assert page.headers['content-type'] == 'image/jpeg'
    image = Image.open(io.BytesIO(page.content)).convert('RGB')
    assert image.size == (1000, 659) and image.getpixel((150, 100))[2] > 90  # the navy photo
    assert image.getpixel((900, 600)) == (255, 255, 255)
    assert get(f'{mine}/pages/cover').status_code == get(f'{mine}/pages/0').status_code == 200
    assert get(looks[1]).status_code == 200
    assert get(f'{mine}/photos/{HEIC}').status_code == 404  # in Noodle, but not in this album
    # The key opens nothing else, and the password of the app is not a key.
    assert get('/api/projects').status_code == get(url).status_code == 401
    assert client.get('/claude/albums', auth=me).status_code == 401
    old = claude['authorization']
    claude['authorization'] = f'Bearer {client.post("/api/claude/key", auth=me).json()["key"]}'
    assert client.get(mine, headers={'authorization': old}).status_code == 401
    assert get(mine).status_code == 200
    client.delete('/api/claude/key', auth=me)
    assert get(mine).status_code == 401


def test_claude_changes_only_its_copy(client, project):
    url, mine = f'/api/projects/{project["id"]}', f'/claude/albums/{project["id"]}'
    project['photos'] = [{'id': JPEG, 'w': 3000, 'h': 2000}]
    client.put(url, json=project).raise_for_status()
    client.put(f'{url}/claude', json={'work': True, 'photos': True})
    claude = {'authorization': f'Bearer {client.post("/api/claude/key").json()["key"]}'}
    page = {'items': [item('photo', asset=JPEG)]}
    change = {'rev': 2, 'spreads': {'2': page}}
    assert client.put(mine, json=change, headers=claude).status_code == 403
    made = client.post(f'{mine}/copy', headers=claude).json()['id']
    copy = f'/claude/albums/{made}'
    assert client.post(f'{copy}/copy', headers=claude).status_code == 409
    assert client.put(copy, json=change, headers=claude).status_code == 409
    change['rev'] = 1
    assert client.put(copy, json=change, headers=claude).json() == {'rev': 2}
    found = client.get(f'/api/projects/{made}').json()
    assert found['name'] == 'Trip: 2026 (Claude)' and len(found['spreads']['2']['items']) == 1
    assert client.get(url).json()['spreads']['2']['items'] == []
    for wrong in ({'2': {'items': [item('photo', asset=HEIC)]}}, {'998': page}):
        assert client.put(copy, json={'rev': 2, 'spreads': wrong},
                          headers=claude).status_code == 400
    assert client.delete(copy, headers=claude | {'content-length': '0'}).status_code == 405
    # A copy by the user is off, and switching off the original also does that for Claude's copy.
    other = client.post(f'{url}/copy', json=project).json()['id']
    assert not client.get(f'/api/projects/{other}/claude').json()['work']
    client.put(f'{url}/claude', json={'work': True, 'photos': False})
    assert client.get(f'{copy}/pages/2', headers=claude).status_code == 403
    client.put(f'{url}/claude', json={'work': False})
    assert client.get('/claude/albums', headers=claude).json() == []


def test_claude_extension(client):
    path = '/api/claude/album-maker.mcpb'
    reply = client.get(path, params={'at': 'http://nas:8095/'})
    with zipfile.ZipFile(io.BytesIO(reply.content)) as pack:
        manifest = json.loads(pack.read('manifest.json'))
        assert manifest['server']['entry_point'] in pack.namelist()
        assert manifest['user_config']['url']['default'] == 'http://nas:8095/'
    assert client.get(path, params={'at': 'javascript:1'}).status_code == 422
