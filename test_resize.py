import pytest

import resize

OLD = {'pages': 26, 'width': 200, 'height': 300, 'coverWidth': 420, 'coverHeight': 310}


def item(kind='photo', **values):
    return {'type': kind, 'x': 0, 'y': 0, 'w': 100, 'h': 60, 'r': 0, 'asset': None, 'size': 20,
            'borderWidth': 2, 'radius': 4, **values}


def book(**spreads):
    empty = {'background': {'left': None, 'right': None, 'images': {}}, 'items': []}
    return {key: {**empty, **spreads.get(f's{key}', {})}
            for key in ['cover', *map(str, range(0, OLD['pages'] + 1, 2))]}


def test_same_size_moves_nothing():
    design = book(s2={'items': [item(x=12.345, r=17)]})
    assert resize.fit(design, OLD, {**OLD, 'coverWidth': 421}) == (design, [])


def test_same_shape_scales_everything():
    design = book(s2={'items': [item(x=250, y=30, r=30), item('text')]})
    new = {**OLD, 'width': 100, 'height': 150}
    photo, text = resize.fit(design, OLD, new)[0]['2']['items']
    assert [photo[k] for k in ('x', 'y', 'w', 'h', 'r')] == [125, 15, 50, 30, 30]
    assert (photo['borderWidth'], photo['radius'], text['size']) == (1, 2, 10)
    assert design['2']['items'][0]['x'] == 250  # the original is not touched


def test_other_shape():
    design = book(s2={'items': [
        item(w=400, h=300), item(x=50, y=100, r=90), item(x=50, y=100, asset='art'),
        item(w=200, h=300, asset='art')]})
    new = {**OLD, 'width': 300, 'height': 300}
    full, turned, art, art_page = resize.fit(design, OLD, new, {'art'})[0]['2']['items']
    assert (full['w'], full['h']) == (600, 300)  # a full spread stays full
    assert (turned['w'], turned['h']) == (100, 90)  # lying on its side: its height runs across
    assert (art['x'], art['y'], art['w'], art['h']) == (100, 100, 100, 60)
    assert (art_page['w'], art_page['h']) == (300, 300)


def test_fewer_and_more_pages():
    both = {'left': None, 'right': '#ffffff', 'images': {'both': {'asset': 'a'}}}
    design = book(s20={'background': both, 'items': [item(x=10), item(x=250)]},
                  s24={'items': [item(x=250)]})
    result, lost = resize.fit(design, OLD, {**OLD, 'pages': 20})
    assert lost == [21, 25] and list(result)[-1] == '20'
    assert [i['x'] for i in result['20']['items']] == [10]
    assert result['20']['background'] == {'left': None, 'right': None,
                                          'images': {'left': {'asset': 'a'}}}
    result, lost = resize.fit(design, OLD, {**OLD, 'pages': 34})
    assert lost == [] and result['34']['items'] == [] and result['24'] == design['24']


@pytest.mark.parametrize('pages', [20, 26, 34])
def test_every_spread_exists(pages):
    result, _ = resize.fit(book(), OLD, {**OLD, 'pages': pages})
    assert set(result) == {'cover', *map(str, range(0, pages + 1, 2))}


def test_cover_keeps_its_parts_when_the_spine_grows():
    old = {**OLD, 'coverWidth': 410, 'coverHeight': 300}
    parts = [item(x=100, w=100), item(x=210, w=200, h=300), item(w=410, h=300), item(w=205, h=300),
             item('text', x=105, w=200, h=8, y=146, r=90), item(x=250, w=40, r=45),
             item(x=300, w=100, asset='art')]
    grown = resize.fit(book(scover={'items': parts}), old, {**old, 'coverWidth': 430})[0]['cover']
    back, front, whole, half, spine, turned, art = grown['items']
    assert (back['x'], back['w']) == (100, 100)
    assert (front['x'], front['w']) == (230, 200)
    assert (whole['x'], whole['w']) == (0, 430)
    assert (half['x'], half['w']) == (0, 215)
    assert spine['x'] + spine['w'] / 2 == 215 and spine['w'] == 200 and spine['size'] == 20
    assert (turned['x'], turned['w']) == (270, 40) and (art['x'], art['w']) == (320, 100)
    thin = resize.fit(book(scover={'items': parts}), old, {**old, 'coverWidth': 400})[0]['cover']
    assert (thin['items'][1]['x'], thin['items'][4]['x'] + 100) == (200, 200)
    guides = {'pages': {'x': [], 'y': []}, 'cover': {'x': [200, 210, 410], 'y': [150]}}
    assert resize.helpers({'guides': guides, 'styles': []}, old, {**old, 'coverWidth': 430})[
        'guides']['cover'] == {'x': [200, 230, 430], 'y': [150]}
