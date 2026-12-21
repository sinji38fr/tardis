"""Never touch the volumes as root.

The published image once ended on the test stage (USER root), so every
service ran as UID 0. With cap_drop: [ALL] that root has no DAC_OVERRIDE
and cannot even write into the 10001-owned volumes; with the default
capabilities it could, but would leave root-owned database and vault
files that the 10001 web/worker services cannot use afterwards.

The image now ends on the runtime stage (USER tardis) and compose pins
user: "10001:10001". As a belt-and-braces measure for an old image or a
compose forcing user: 0:0, initialize drops to the service user before
opening any volume when it starts as root. If the drop is impossible
(SETUID/SETGID removed by cap_drop: [ALL]), startup fails with the exact
fix instead of a bare lock PermissionError.
"""
import os

SERVICE_UID = 10001
SERVICE_GID = 10001


def drop_to_service_user(uid=SERVICE_UID, gid=SERVICE_GID):
    """Drop root to the service user. Returns True when a drop happened."""
    if os.getuid() != 0:
        return False
    try:
        os.setgroups([])
        os.setgid(gid)
        os.setuid(uid)
    except OSError as exc:
        raise RuntimeError(
            'Initialize lancé en root (UID 0) sans pouvoir basculer vers '
            f'l’utilisateur du service (UID {uid}) : les capabilities '
            'SETUID/SETGID sont retirées par cap_drop: [ALL]. Ne pas '
            'forcer user: 0:0 ; fixer user: "10001:10001" sur les '
            'services initialize, web et worker (ou reprendre le '
            'compose.yaml du dépôt), puis relancer docker compose up -d. '
            'Si les droits des volumes sont aussi à réparer, sans '
            'supprimer de données : docker compose run --rm --user 0:0 '
            '--cap-add CHOWN --cap-add DAC_OVERRIDE --entrypoint chown '
            'initialize -R 10001:10001 /data /secrets /public-keys '
            '/database-backups'
        ) from exc
    os.environ.setdefault('HOME', '/home/tardis')
    return True
