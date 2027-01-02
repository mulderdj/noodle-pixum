"""Trash, earlier versions and backups of albums."""
import json
import re
import shutil
import time
import uuid
import zipfile
from pathlib import Path

HOUR, DAY = 3600, 86400
KEEP = 30 * DAY
DESIGN = ('name', 'photos', 'adjust', 'guides', 'styles', 'spreads')  # what going back restores
MAX_FILE = 300 * 1024 * 1024
ID = r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}'
MEMBER = re.compile(rf'layouts\.json|({ID})/(project\.json|template\.mcfx|comments\.json|versions/\d{{1,12}}\.json|'
                    rf'art/{ID}\.(?:json|jpg|png|preview\.webp|thumbnail\.webp))')


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def write(path, data):
    partial = path.with_name(path.name + '.part')
    partial.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    partial.replace(path)


def versions(folder):
    """Earlier states of an album, newest first, named after the second they were saved."""
    return sorted((folder / 'versions').glob('*.json'), key=lambda p: int(p.stem), reverse=True)


def remember(folder, data, always=False):
    """Keep this state before it is replaced: once an hour, and after every pause of an hour."""
    found, now = versions(folder), time.time()
    last = int(found[0].stem) if found else 0
    if not always and data['saved'] - last < HOUR and now - data['saved'] < HOUR:
        return
    (folder / 'versions').mkdir(exist_ok=True)
    write(folder / 'versions' / f'{int(data["saved"])}.json', data)
    days = set()
    for path in versions(folder):  # all of the last day, then the last one of each day
        age, day = now - int(path.stem), int(path.stem) // DAY
        if age > KEEP or (age > DAY and day in days):
            path.unlink()
        days.add(day)


def discard(folder, trash):
    """Move an album to the trash, without the large files an export can make again."""
    trash.mkdir(exist_ok=True)
    for path in [folder / 'prints', *folder.glob('work-*')]:
        shutil.rmtree(path, ignore_errors=True)
    for path in [*folder.glob('export.*'), *folder.glob('share.json')]:  # the link stops working
        path.unlink()
    write(folder / 'project.json', {**read(folder / 'project.json'), 'deleted': time.time()})
    folder.rename(trash / folder.name)


def discarded(trash):
    """What is in the trash, newest first; what has been there too long is removed for good."""
    found = []
    for path in trash.glob('*/project.json'):
        data = read(path)
        if time.time() - data['deleted'] > KEEP:
            shutil.rmtree(path.parent)
        else:
            found.append({k: data[k] for k in ('id', 'name', 'deleted')})
    return sorted(found, key=lambda p: p['deleted'], reverse=True)


def recover(folder, projects):
    data = read(folder / 'project.json')
    data.pop('deleted', None)
    write(folder / 'project.json', data)
    folder.rename(projects / folder.name)


def pack(projects, target):
    """Everything needed to restore the albums. The photos themselves stay in Noodle."""
    layouts = projects.parent / 'layouts.json'
    with zipfile.ZipFile(target, 'w') as out:
        if layouts.exists():
            out.write(layouts, layouts.name, zipfile.ZIP_DEFLATED)
        for project in sorted(projects.glob('*/project.json')):
            folder = project.parent
            for path in [project, folder / 'template.mcfx', *folder.glob('comments.json'),
                         *folder.glob('versions/*.json'),
                         *folder.glob('art/*')]:
                name = path.relative_to(projects).as_posix()
                if MEMBER.fullmatch(name):
                    out.write(path, name, zipfile.ZIP_DEFLATED if path.suffix in ('.json', '.mcfx')
                              else zipfile.ZIP_STORED)


def unpack(source, target):
    """Take a backup apart into one folder per album. Anything unexpected raises ValueError."""
    with zipfile.ZipFile(source) as backup:
        for info in backup.infolist():
            if not MEMBER.fullmatch(info.filename):
                raise ValueError(f'Unexpected file {info.filename!r}')
            path = target / info.filename
            path.parent.mkdir(parents=True, exist_ok=True)
            size = 0
            with backup.open(info) as file, open(path, 'wb') as out:
                while chunk := file.read(1 << 20):
                    size += len(chunk)
                    if size > MAX_FILE:
                        raise ValueError(f'{info.filename} is too large')
                    out.write(chunk)
    return sorted(p for p in target.iterdir() if p.is_dir())


def new_name(folder, projects):
    """An album that is still there is not replaced: the restored one becomes a copy."""
    return str(uuid.uuid4()) if (projects / folder.name).exists() else folder.name
