import json
import random
import shutil
import subprocess
from pathlib import Path

import pytest

import geometry

BOOK = {'pages': 26, 'width': 280, 'height': 210, 'coverWidth': 570, 'coverHeight': 214}


@pytest.mark.skipif(not shutil.which('node'), reason='needs node')
def test_the_editor_has_the_same_rules():
    numbers = random.Random(1)
    books = [BOOK, {**BOOK, 'coverWidth': 560}, {**BOOK, 'coverWidth': 500}]
    boxes = [[numbers.choice([0, .4, .6, -3, -3.1, 557, numbers.uniform(-20, 300)]),
              numbers.choice([0, .5, -2, 100]), numbers.choice([560, 280, 3, 275, 283.5]),
              numbers.choice([210, 110, 209.6, 213.2])] for _ in range(300)]
    code = '''
        import { coverZones, bledBox } from './static/geometry.js';
        const [books, boxes] = JSON.parse(process.argv[1]);
        console.log(JSON.stringify([books.map(coverZones), boxes.map(([x, y, w, h]) =>
            Object.values(bledBox({ x, y, w, h }, { w: 560, h: 210 }, 3)))]));'''
    reply = subprocess.run(['node', '--input-type=module', '-e', code, json.dumps([books, boxes])],
                           check=True, capture_output=True, text=True,
                           cwd=Path(__file__).parent).stdout
    zones, bled = json.loads(reply)
    assert zones == [[list(z) for z in geometry.cover_zones(b)] for b in books]
    for box, theirs in zip(boxes, bled):
        assert theirs == pytest.approx(geometry.bled_box(box, (560, 210), 3)), box


def test_bleed_at_the_fold():
    def at(x, width, left, turn=0):
        return geometry.inner_bleed((x, 10, width, 50), turn, left, 280, 3)
    assert at(0, 280, True) == ((0, 10, 283, 50), False)
    assert at(0, 280, False)[1] and at(280, 280, True)[1]
    assert at(280.3, 100, False) == ((277, 10, 103.30000000000001, 50), False)
    assert at(100, 300, True) == at(100, 300, False) == ((100, 10, 300, 50), False)  # goes on
    assert at(100, 100, True) == ((100, 10, 100, 50), False)
    assert at(205, 100, True, 90) == ((205, 10, 100, 50), False)  # turned: left as it is
