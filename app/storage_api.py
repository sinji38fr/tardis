"""Read-only inspection of the configured backup volume, including NFS mounts."""
import errno
import heapq
import json
import os
import re
import stat
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from fastapi import HTTPException, Query


def read_mounts():
    try:
        return parse_mounts(Path('/proc/self/mountinfo').read_text())
    except OSError:
        return []


def parse_mounts(text):
    def decode(value):
        return re.sub(r'\\([0-7]{3})', lambda match: chr(int(match[1], 8)), value)

    mounts = []
    for line in text.splitlines():
        try:
            before, after = line.split(' - ', 1)
            fields, filesystem = before.split(), after.split()
            mounts.append({'mountpoint': decode(fields[4]), 'filesystem': filesystem[0],
                           'source': decode(filesystem[1]), 'read_only': 'ro' in fields[5].split(','),
                           'nfs_version': next((o.split('=', 1)[1] for o in filesystem[2].split(',')
                                                if o.startswith('vers=')), None)})
        except (ValueError, IndexError):
            continue
    return mounts


def backing_mount(path, mounts):
    matches = [mount for mount in mounts if path == mount['mountpoint']
               or path.startswith(mount['mountpoint'].rstrip('/') + '/')]
    return max(matches, key=lambda mount: len(mount['mountpoint']), default=None)


def browse_directory(root, path, after, limit):
    requested = PurePosixPath(path)
    if (requested.is_absolute() or '..' in requested.parts or '\\' in path
            or any(ord(char) < 32 for char in path)):
        raise HTTPException(400, 'Chemin refusé : rester dans le stockage des sauvegardes.')
    relative = '' if str(requested) == '.' else str(requested)
    # Pin each directory by descriptor. A remote symlink, including one swapped
    # between validation and traversal, can never escape this read-only root.
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as stack:
        descriptor = os.open(root, flags)
        stack.callback(os.close, descriptor)
        for component in requested.parts:
            descriptor = os.open(component, flags, dir_fd=descriptor)
            stack.callback(os.close, descriptor)
        def order(entry):
            return (entry.name.casefold(), entry.name)
        cursor = (after.casefold(), after) if after is not None else None
        with os.scandir(descriptor) as entries:
            selected = heapq.nsmallest(limit + 1,
                (entry for entry in entries if cursor is None or order(entry) > cursor), key=order)
        result = []
        for entry in selected[:limit]:
            try:
                info = entry.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue  # Concurrent rotation/deletion is normal on a live volume.
            kind = ('directory' if stat.S_ISDIR(info.st_mode) else 'file' if stat.S_ISREG(info.st_mode)
                    else 'symlink' if stat.S_ISLNK(info.st_mode) else 'special')
            result.append({'name': entry.name, 'path': str(PurePosixPath(relative) / entry.name),
                           'kind': kind, 'bytes': info.st_size if kind == 'file' else None,
                           'permissions': stat.filemode(info.st_mode), 'uid': info.st_uid, 'gid': info.st_gid,
                           'modified_at': datetime.fromtimestamp(info.st_mtime, timezone.utc).isoformat()})
        return {'path': relative, 'parent': str(requested.parent) if requested.parent != PurePosixPath('.') else '',
                'entries': result, 'next_after': selected[limit - 1].name if len(selected) > limit else None}


def install_storage(api, settings):
    root = os.path.abspath(settings.backup_dir)

    @api.get('/api/v1/storage')
    def storage():
        mount = backing_mount(root, read_mounts())
        with api.state.store.connect() as db:
            row = db.execute("SELECT value FROM worker_state WHERE name='storage'").fetchone()
        return {'root': root, 'mount': mount, 'usage': json.loads(row[0]) if row else None,
                'path_in_mount': str(PurePosixPath(root).relative_to(mount['mountpoint'])) if mount else None}

    @api.get('/api/v1/storage/files')
    def files(path: str = Query(default='', max_length=4096),
              after: str | None = Query(default=None, max_length=1024),
              limit: int = Query(default=200, ge=1, le=500)):
        try:
            listing = browse_directory(root, path, after, limit)
        except FileNotFoundError:
            raise HTTPException(404, 'Dossier indisponible : vérifier le chemin et le montage du stockage.') from None
        except PermissionError:
            raise HTTPException(403, 'Lecture refusée pour l’utilisateur TARDIS (UID/GID 10001).') from None
        except OSError as error:
            if error.errno in (errno.ENOTDIR, errno.ELOOP):
                raise HTTPException(400, 'Un dossier est attendu ; les liens symboliques ne sont pas suivis.') from None
            raise HTTPException(503, 'Stockage indisponible : vérifier le montage et le NAS.') from None
        # Add readable labels to physical UUID folders without renaming them.
        table = {'snapshots': 'snapshots', 'work': 'backups'}.get(listing['path'])
        identifiers = [entry['name'] for entry in listing['entries']]
        if table and identifiers:
            placeholders = ','.join('?' for _ in identifiers)
            columns = "id,json_extract(configuration,'$.name') AS name,created_at" if table == 'snapshots' else 'id,name'
            with api.state.store.connect() as db:
                labels = {row['id']: dict(row) for row in db.execute(
                    f'SELECT {columns} FROM {table} WHERE id IN ({placeholders})', identifiers)}
            for entry in listing['entries']:
                entry['backup'] = labels.get(entry['name'])
        return listing
