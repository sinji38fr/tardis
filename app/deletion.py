"""Durable, engine-independent deletion, executed only by the storage worker."""
import fcntl
import json
from uuid import UUID

from .queue import public_job
from .storage import remove_tree
from .store import now, uid


def request_deletion(store, identifier):
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        backup = db.execute('SELECT * FROM backups WHERE id=?', (identifier,)).fetchone()
        if backup is None:
            raise LookupError('Sauvegarde introuvable.')
        previous = db.execute("SELECT * FROM jobs WHERE backup_id=? AND kind='delete_backup' ORDER BY created_at DESC LIMIT 1",
                              (identifier,)).fetchone()
        if previous and previous['state'] in ('queued', 'running'):
            return public_job(previous)
        if db.execute("SELECT 1 FROM jobs WHERE backup_id=? AND state IN ('queued','running')", (identifier,)).fetchone():
            raise ValueError('Attendre la fin des opérations avant de supprimer cette sauvegarde.')
        # This transaction also blocks scheduling, edits and new restores. Keep
        # the catalogue until physical cleanup succeeds, so failures are retryable.
        db.execute('UPDATE backups SET enabled=0 WHERE id=?', (identifier,))
        db.execute("UPDATE snapshots SET state='deleting' WHERE backup_id=? AND state='ready'", (identifier,))
        if previous:
            job_id = previous['id']
            db.execute("UPDATE jobs SET state='queued',started_at=NULL,finished_at=NULL,error=NULL WHERE id=?", (job_id,))
        else:
            job_id = uid()
            configuration = {'id': identifier, 'name': backup['name'], 'timeout_seconds': backup['timeout_seconds']}
            db.execute('''INSERT INTO jobs (id,backup_id,kind,state,trigger,configuration,created_at)
                          VALUES (?,?,'delete_backup','queued','manual',?,?)''',
                       (job_id, identifier, json.dumps(configuration), now()))
        store.audit(db, 'backup.deletion_requested', identifier)
        return public_job(db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone())


def purge_backup(worker, job, checkpoint):
    root = worker.settings.backup_dir
    identifier = job['backup_id']

    def owned_path(category, resource_id, suffix=''):
        # Never construct a removal path from a name, source folder or engine option.
        if str(UUID(resource_id)) != resource_id:
            raise ValueError('Identifiant de stockage invalide.')
        parent = root / category
        target = parent / (resource_id + suffix)
        if parent.is_symlink() or target.is_symlink():
            raise ValueError('Suppression refusée : chemin de stockage symbolique.')
        return target

    with worker.store.connect() as db:
        snapshots = [r[0] for r in db.execute('SELECT id FROM snapshots WHERE backup_id=?', (identifier,))]
        jobs = [r[0] for r in db.execute('SELECT id FROM jobs WHERE backup_id=?', (identifier,))]
    # Validate all paths before deleting anything, including already pruned trees.
    work = owned_path('work', identifier)
    versions = [(owned_path('snapshots', sid), owned_path('integrity', sid, '.json')) for sid in snapshots]
    staging = [owned_path('staging', jid) for jid in jobs]
    for directory, reference in versions:
        checkpoint()
        lease = None
        try:
            try:
                lease = open(directory / '.lease', 'rb')
            except FileNotFoundError:
                pass  # Missing NAS data, or a tree partially removed before a crash.
            if lease:
                waiting = False
                while True:
                    try:
                        fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        if not waiting:
                            worker.append_log(job['id'], 'Attente de la fin du téléchargement de cette version.')
                            waiting = True
                        checkpoint()
                        worker.stop.wait(0.25)
            if directory.exists():
                remove_tree(directory)
            reference.unlink(missing_ok=True)
        finally:
            if lease:
                lease.close()
    for directory in [*staging, work]:
        checkpoint()
        if directory.exists():
            remove_tree(directory)
    checkpoint()
    result = {'deleted': True, 'versions': len(snapshots)}
    # Record success with catalogue removal. Restarting cannot leave an invisible
    # failed deletion after the last byte has been removed.
    with worker.store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('DELETE FROM snapshots WHERE backup_id=?', (identifier,))
        db.execute('DELETE FROM backup_revisions WHERE backup_id=?', (identifier,))
        db.execute('DELETE FROM backups WHERE id=?', (identifier,))
        db.execute("UPDATE jobs SET state='succeeded',finished_at=?,error=NULL,result=? WHERE id=?",
                   (now(), json.dumps(result), job['id']))
        worker.store.audit(db, 'backup.deleted', identifier)
    worker.append_log(job['id'], 'Sauvegarde supprimée : configuration, versions, références SHA256 et cache retirés.')
    return result
