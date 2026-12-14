import json
import os

import pytest

import app.storage_api as module
from app.storage_api import backing_mount, parse_mounts
from test_api import client, settings, HEADERS
from test_deletion import configured, version


def test_mountinfo_decodes_nfs_and_selects_longest_mount():
    mounts = parse_mounts(r'''22 1 0:1 / / rw - overlay overlay rw
23 22 0:2 / /backups ro - nfs 192.0.2.1:/mnt/sda2 rw,vers=3,proto=tcp
24 23 0:3 / /backups/with\040spaces ro - nfs4 [2001:db8::1]:/export\040name rw,vers=4.2
malformed line''')
    assert len(mounts) == 3
    nfs = backing_mount('/backups/tardis', mounts)
    assert nfs['filesystem'] == 'nfs' and nfs['nfs_version'] == '3' and nfs['read_only']
    assert nfs['source'] == '192.0.2.1:/mnt/sda2'
    nested = backing_mount('/backups/with spaces/tardis', mounts)
    assert nested['source'] == '[2001:db8::1]:/export name'
    assert backing_mount('/backups-other/tardis', mounts)['filesystem'] == 'overlay'
    assert backing_mount('/anything', []) is None


def test_inventory_uses_mount_table_and_cached_usage_without_scanning_nas(client, settings, monkeypatch):
    mount = {'mountpoint': str(settings.backup_dir.parent), 'filesystem': 'nfs',
             'source': '192.0.2.1:/mnt/sda2', 'read_only': True, 'nfs_version': '3'}
    monkeypatch.setattr(module, 'read_mounts', lambda: [mount])
    def forbidden(*args, **kwargs):
        raise AssertionError('Inventory must not traverse an unavailable NAS')
    monkeypatch.setattr(module.os, 'scandir', forbidden)
    usage = {'filesystem_free_bytes': 12345, 'measured_at': '2026-12-14T19:00:00+00:00'}
    with client.app.state.store.connect() as db:
        db.execute("INSERT INTO worker_state VALUES ('storage',?)", (json.dumps(usage),))
    response = client.get('/api/v1/storage')
    assert response.status_code == 200
    assert response.json() == {'root': str(settings.backup_dir), 'mount': mount,
                               'path_in_mount': 'backups', 'usage': usage}


def test_browse_read_only_files_symlinks_and_special_files(client, settings, tmp_path):
    root = settings.backup_dir
    root.mkdir(exist_ok=True)
    (root / 'nested').mkdir()
    (root / 'file.txt').write_text('must not return contents')
    (root / 'file.txt').chmod(0o000)
    (root / 'link').symlink_to(tmp_path)
    os.mkfifo(root / 'fifo')
    try:
        response = client.get('/api/v1/storage/files')
        assert response.status_code == 200, response.text
        data = response.json()
        entries = {entry['name']: entry for entry in data['entries']}
        assert entries['nested']['kind'] == 'directory' and entries['nested']['bytes'] is None
        assert entries['file.txt']['kind'] == 'file' and entries['file.txt']['bytes'] == 24
        assert entries['file.txt']['permissions'] == '----------'
        assert entries['file.txt']['uid'] == os.getuid()
        assert entries['link']['kind'] == 'symlink' and entries['fifo']['kind'] == 'special'
        assert 'must not return contents' not in response.text
        assert client.get('/api/v1/storage/files', params={'path': 'nested'}).json()['entries'] == []
        assert client.get('/api/v1/storage/files', params={'path': 'file.txt'}).status_code == 400
        for method in ('post', 'put', 'delete'):
            assert getattr(client, method)('/api/v1/storage/files', headers=HEADERS).status_code == 405
    finally:
        (root / 'file.txt').chmod(0o600)


@pytest.mark.parametrize('path', ['..', '../secrets', 'nested/../../secrets', '/etc', '\\etc', 'bad\x00path'])
def test_browse_refuses_escape(client, settings, path):
    settings.backup_dir.mkdir(exist_ok=True)
    assert client.get('/api/v1/storage/files', params={'path': path}).status_code == 400


@pytest.mark.parametrize('path', ['link', 'link/nested'])
def test_browse_never_follows_directory_symlink(client, settings, tmp_path, path):
    root = settings.backup_dir
    root.mkdir(exist_ok=True)
    outside = tmp_path / 'outside'
    (outside / 'nested').mkdir(parents=True)
    (outside / 'nested' / 'secret').write_text('private')
    (root / 'link').symlink_to(outside, target_is_directory=True)
    response = client.get('/api/v1/storage/files', params={'path': path})
    assert response.status_code == 400
    assert 'private' not in response.text


def test_storage_pagination_and_missing_directory(client, settings):
    root = settings.backup_dir
    root.mkdir(exist_ok=True)
    names = ['Alpha', 'alpha', 'b', 'C', 'd', 'e', 'F', 'g', 'h']
    for name in names:
        (root / name).touch()
    found, query = [], {'limit': 3}
    while True:
        response = client.get('/api/v1/storage/files', params=query)
        assert response.status_code == 200, response.text
        data = response.json()
        assert len(data['entries']) <= 3
        found.extend(entry['name'] for entry in data['entries'])
        if not data['next_after']:
            break
        query['after'] = data['next_after']
    assert found == sorted(names, key=lambda value: (value.casefold(), value))
    assert client.get('/api/v1/storage/files', params={'path': 'missing'}).status_code == 404
    assert client.get('/api/v1/storage/files', params={'limit': 501}).status_code == 422


def test_physical_uuid_directories_include_backup_labels(client, settings):
    config, _ = configured(client)
    identifier, directory = version(client, settings, config)
    (settings.backup_dir / 'work' / config['id']).mkdir(parents=True)
    snapshots = client.get('/api/v1/storage/files', params={'path': 'snapshots'}).json()
    entry = snapshots['entries'][0]
    assert entry['name'] == identifier and entry['backup']['name'] == config['name']
    assert entry['backup']['created_at']
    work = client.get('/api/v1/storage/files', params={'path': 'work'}).json()
    assert work['entries'][0]['backup']['name'] == config['name']
    assert directory.exists()  # The explorer never mutates a snapshot.


def test_browse_returns_clear_error_on_nas_io_failure(client, monkeypatch):
    def unavailable(*args):
        raise OSError(116, 'Stale file handle')
    monkeypatch.setattr(module, 'browse_directory', unavailable)
    response = client.get('/api/v1/storage/files')
    assert response.status_code == 503 and 'NAS' in response.json()['detail']
