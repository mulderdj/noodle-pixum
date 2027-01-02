"""Trash, earlier versions and backups of albums."""
import json
import logging
import os
import re
import shutil
import tempfile
import time
import uuid
import zipfile
from pathlib import Path

HOUR, DAY = 3600, 86400
KEEP = 30 * DAY
SCHEMA = 1  # of project.json; albums from before this number have none
DESIGN = ('name', 'photos', 'adjust', 'guides', 'styles', 'print', 'spreads')  # what going back restores
MAX_FILE = 300 * 1024 * 1024
MAX_BACKUP, MAX_FILES = 4 * 1024 ** 3, 10000  # when unpacked
ID = r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}'
MEMBER = re.compile(rf'layouts\.json|({ID})/(project\.json|template\.mcfx|comments\.json|versions/\d{{1,12}}\.json|'
                    rf'art/{ID}\.(?:json|jpg|png|preview\.webp|thumbnail\.webp))')


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def write(path, data):
    """Replace a file as a whole, in such a way that it also survives a power cut."""
    handle, partial = tempfile.mkstemp(prefix=f'.{path.name}.', suffix='.part', dir=path.parent)
    try:
        with open(handle, 'w', encoding='utf-8') as file:
            json.dump(data, file, ensure_ascii=False)
            file.flush()
            os.fsync(file.fileno())
        os.replace(partial, path)
    except BaseException:
        Path(partial).unlink(missing_ok=True)
        raise
    folder = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(folder)
    except OSError:
        pass  # some network drives cannot do this for a folder
    finally:
        os.close(folder)


def readable(paths):
    """The contents of these files. A damaged one must not hide the others."""
    for path in paths:
        try:
            yield path, read(path)
        except FileNotFoundError:
            pass  # moved to the trash just now
        except (OSError, ValueError) as error:
            logging.getLogger('uvicorn.error').warning('Cannot read %s: %s', path, error)


def sweep(data):
    """Remove what a crash left half done. Only for the start, when nothing else is running."""
    for path in [*data.glob('restore-*'), *data.glob('projects/*/work-*')]:
        shutil.rmtree(path, ignore_errors=True)
    for pattern in ('.*.part', 'projects/*/.*.part', 'projects/*/versions/.*.part',
                    'projects/*/export*.part*', 'projects/*/art/*.raw', 'projects/*/art/*.drawn'):
        for path in data.glob(pattern):
            path.unlink(missing_ok=True)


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
    at = int(data['saved'])
    while (folder / 'versions' / f'{at}.json').exists():  # going back twice in one second
        at += 1
    write(folder / 'versions' / f'{at}.json', data)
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
    for path in [*folder.glob('export*'), *folder.glob('share.json')]:  # the link stops working
        path.unlink()
    write(folder / 'project.json', {**read(folder / 'project.json'), 'deleted': time.time()})
    folder.rename(trash / folder.name)


def discarded(trash):
    """What is in the trash, newest first; what has been there too long is removed for good."""
    found = []
    for path, data in readable(trash.glob('*/project.json')):
        if time.time() - data['deleted'] > KEEP:
            shutil.rmtree(path.parent, ignore_errors=True)
        else:
            found.append({k: data[k] for k in ('id', 'name', 'deleted')})
    return sorted(found, key=lambda p: p['deleted'], reverse=True)


def recover(folder, projects):
    data = read(folder / 'project.json')
    data.pop('deleted', None)
    write(folder / 'project.json', data)
    folder.rename(projects / folder.name)


def pack(projects, target, locked):
    """Everything needed to restore the albums. The photos themselves stay in Noodle.

    `locked(name)` is a lock that keeps others from moving that album.
    """
    layouts = projects.parent / 'layouts.json'
    with zipfile.ZipFile(target, 'w') as out:
        if layouts.exists():
            out.write(layouts, layouts.name, zipfile.ZIP_DEFLATED)
        for project, _ in readable(sorted(projects.glob('*/project.json'))):
            _pack_album(out, project.parent, locked(project.parent.name))


def _pack_album(out, folder, lock):
    with lock:
        try:
            place = os.open(folder, os.O_RDONLY)  # stays valid when the album is moved to the trash
        except FileNotFoundError:
            return
        names = [p.relative_to(folder).as_posix() for p in [
            folder / 'project.json', folder / 'template.mcfx', *folder.glob('comments.json'),
            *folder.glob('versions/*.json'), *folder.glob('art/*')]]
        names = [n for n in names if MEMBER.fullmatch(f'{folder.name}/{n}')]
        texts = {n: (folder / n).read_bytes() for n in names if n.endswith('.json')}
    try:
        for name in names:
            full = f'{folder.name}/{name}'
            if name in texts:
                out.writestr(full, texts[name], zipfile.ZIP_DEFLATED)
                continue
            try:
                file = open(name, 'rb', opener=lambda path, how: os.open(path, how, dir_fd=place))
            except FileNotFoundError:
                continue  # removed in the meantime
            with file, out.open(zipfile.ZipInfo(full, time.localtime()[:6]), 'w') as member:
                shutil.copyfileobj(file, member, 1 << 20)
    finally:
        os.close(place)


def unpack(source, target):
    """Take a backup apart into one folder per album. Anything unexpected raises ValueError."""
    with zipfile.ZipFile(source) as backup:
        total = 0
        if len(backup.infolist()) > MAX_FILES:
            raise ValueError('That backup has too many files')
        for info in backup.infolist():
            if not MEMBER.fullmatch(info.filename):
                raise ValueError(f'Unexpected file {info.filename!r}')
            path = target / info.filename
            path.parent.mkdir(parents=True, exist_ok=True)
            size = 0
            with backup.open(info) as file, open(path, 'wb') as out:
                while chunk := file.read(1 << 20):
                    size += len(chunk)
                    total += len(chunk)
                    if total > MAX_BACKUP:
                        raise ValueError('That backup is too large')
                    if size > MAX_FILE:
                        raise ValueError(f'{info.filename} is too large')
                    out.write(chunk)
    return sorted(p for p in target.iterdir() if p.is_dir())


def new_name(folder, projects):
    """An album that is still there is not replaced: the restored one becomes a copy."""
    return str(uuid.uuid4()) if (projects / folder.name).exists() else folder.name
