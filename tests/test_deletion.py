import fcntl
import json
import os
import threading
from uuid import uuid4

import pytest

from app.queue import enqueue
from app.store import now
from app.worker import Worker
from test_api import backup, client, create_resources, settings, HEADERS


def configured(client, name='Documents'):
    server, key = create_resources(client)
    data = backup(server, key, name=name)
    response = client.post('/api/v1/backups', headers=HEADERS, json=data)
    assert response.status_code == 201
    return response.json(), data


def version(client, settings, config):
    identifier = str(uuid4())
    root = settings.backup_dir / 'snapshots' / identifier
    root.mkdir(parents=True)
    (root / '.lease').touch()
    (root / 'file.txt').write_text('precious content')
    with client.app.state.store.connect() as db:
        db.execute('''INSERT INTO jobs (id,backup_id,kind,state,trigger,configuration,created_at)
                      VALUES (?,?,'backup','succeeded','manual',?,?)''',
                   (identifier, config['id'], json.dumps(config), now()))
        db.execute('INSERT INTO snapshots (id,backup_id,job_id,engine,configuration,created_at) VALUES (?,?,?,?,?,?)',
                   (identifier, config['id'], identifier, config['engine'], json.dumps(config), now()))
    return identifier, root


def test_delete_removes_only_selected_backup_storage_and_keeps_history(client, settings):
    config, data = configured(client)
    other = client.post('/api/v1/backups', headers=HEADERS, json={**data, 'name': 'Other'}).json()
    snapshot, root = version(client, settings, config)
    other_snapshot, other_root = version(client, settings, other)
    # One physical inode is shared with another backup. Deletion must unlink,
    # never chmod a regular file (which would alter the retained version).
    (other_root / 'file.txt').unlink()
    os.link(root / 'file.txt', other_root / 'file.txt')
    (root / 'file.txt').chmod(0o400)
    cache = settings.backup_dir / 'work' / config['id'] / 'revision-1' / 'cache'
    cache.mkdir(parents=True)
    os.link(root / 'file.txt', cache / 'cached.txt')
    cache.chmod(0o500)
    staging = settings.backup_dir / 'staging' / snapshot
    staging.mkdir(parents=True)
    (staging / 'incomplete').write_text('partial')
    integrity = settings.backup_dir / 'integrity' / f'{snapshot}.json'
    integrity.parent.mkdir()
    integrity.write_text('{}')
    endpoint = '/api/v1/backups/' + config['id']
    deleted = client.delete(endpoint, headers=HEADERS)
    assert deleted.status_code == 202, deleted.text
    job = deleted.json()
    assert client.delete(endpoint, headers=HEADERS).json()['id'] == job['id']
    assert client.get('/api/v1/backups').json()[0]['deletion_state'] == 'queued'
    assert client.get('/api/v1/snapshots', params={'backup_id': config['id']}).json() == []
    assert client.get(f'/api/v1/snapshots/{snapshot}/download', params={'path': 'file.txt'}).status_code == 404
    assert client.post(f"/api/v1/jobs/{job['id']}/cancel", headers=HEADERS).status_code == 409
    assert client.put(endpoint, headers=HEADERS, json=data).status_code == 409
    assert client.post(endpoint + '/run', headers=HEADERS, json={}).status_code == 409
    assert client.post(endpoint + '/test', headers=HEADERS, json={}).status_code == 409
    worker = Worker(settings)
    worker.execute(worker.claim())
    final = client.get('/api/v1/jobs/' + job['id']).json()
    assert final['state'] == 'succeeded', final['log']
    assert final['result']['deleted']
    assert [b['id'] for b in client.get('/api/v1/backups').json()] == [other['id']]
    assert not root.exists() and not cache.parent.parent.exists() and not staging.exists() and not integrity.exists()
    assert (other_root / 'file.txt').read_text() == 'precious content'
    assert (other_root / 'file.txt').stat().st_mode & 0o777 == 0o400
    assert client.get('/api/v1/servers').json() and client.get('/api/v1/keys').json()
    with worker.store.connect() as db:
        assert not db.execute('SELECT 1 FROM backup_revisions WHERE backup_id=?', (config['id'],)).fetchone()
        assert db.execute('SELECT 1 FROM jobs WHERE id=?', (snapshot,)).fetchone()
    assert client.delete(endpoint, headers=HEADERS).status_code == 404


@pytest.mark.parametrize('kind', ['backup', 'restore', 'restore_preview', 'verify'])
@pytest.mark.parametrize('state', ['queued', 'running'])
def test_delete_refuses_active_operation(client, kind, state):
    config, _ = configured(client)
    with client.app.state.store.connect() as db:
        db.execute('''INSERT INTO jobs (id,backup_id,kind,state,trigger,configuration,created_at)
                      VALUES (?,?,?,?,'manual',?,?)''',
                   (str(uuid4()), config['id'], kind, state, json.dumps(config), now()))
    assert client.delete('/api/v1/backups/' + config['id'], headers=HEADERS).status_code == 409
    assert client.get('/api/v1/backups').json()[0]['enabled']


def test_failed_cleanup_can_be_retried_without_reenabling_backup(client, settings, monkeypatch):
    config, data = configured(client)
    snapshot, root = version(client, settings, config)
    endpoint = '/api/v1/backups/' + config['id']
    deletion = client.delete(endpoint, headers=HEADERS).json()
    worker = Worker(settings)
    import app.deletion as module
    original = module.remove_tree
    def interrupted(path):
        original(path)
        raise OSError('NAS disconnected after removing a tree')
    monkeypatch.setattr(module, 'remove_tree', interrupted)
    worker.execute(worker.claim())
    assert not root.exists()
    assert client.get('/api/v1/jobs/' + deletion['id']).json()['state'] == 'failed'
    assert client.get('/api/v1/backups').json()[0]['deletion_state'] == 'failed'
    assert client.put(endpoint, headers=HEADERS, json=data).status_code == 409
    with pytest.raises(ValueError, match='Suppression'):
        enqueue(worker.store, config['id'])
    monkeypatch.setattr(module, 'remove_tree', original)
    assert client.delete(endpoint, headers=HEADERS).json()['id'] == deletion['id']
    # Simulate a crash after claim: the next worker resumes the durable request.
    worker.claim()
    worker.recover()
    worker.execute(worker.claim())
    assert client.get('/api/v1/jobs/' + deletion['id']).json()['state'] == 'succeeded'
    assert client.get('/api/v1/backups').json() == []


def test_delete_waits_for_existing_download_lease(client, settings, monkeypatch):
    config, _ = configured(client)
    snapshot, root = version(client, settings, config)
    with open(root / '.lease', 'rb') as lease:
        fcntl.flock(lease, fcntl.LOCK_SH)
        deletion = client.delete('/api/v1/backups/' + config['id'], headers=HEADERS).json()
        worker = Worker(settings)
        waiting = threading.Event()
        original = worker.append_log
        def append(identifier, message):
            original(identifier, message)
            if 'téléchargement' in message:
                waiting.set()
        monkeypatch.setattr(worker, 'append_log', append)
        thread = threading.Thread(target=worker.execute, args=(worker.claim(),))
        thread.start()
        try:
            assert waiting.wait(5)
            assert (root / 'file.txt').read_text() == 'precious content'
        finally:
            fcntl.flock(lease, fcntl.LOCK_UN)
            thread.join(10)
            if thread.is_alive():
                worker.stop.set()
                thread.join(5)
        assert not thread.is_alive()
    assert client.get('/api/v1/jobs/' + deletion['id']).json()['state'] == 'succeeded'
    assert not root.exists()


def test_delete_refuses_symlinked_storage_parent(client, settings, tmp_path):
    config, _ = configured(client)
    outside = tmp_path / 'outside'
    protected = outside / config['id']
    protected.mkdir(parents=True)
    (protected / 'keep').write_text('untouched')
    settings.backup_dir.mkdir(exist_ok=True)
    (settings.backup_dir / 'work').symlink_to(outside, target_is_directory=True)
    deletion = client.delete('/api/v1/backups/' + config['id'], headers=HEADERS).json()
    worker = Worker(settings)
    worker.execute(worker.claim())
    assert client.get('/api/v1/jobs/' + deletion['id']).json()['state'] == 'failed'
    assert (protected / 'keep').read_text() == 'untouched'
