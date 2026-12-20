# TARDIS

Sauvegardes centralisées de serveurs Linux, avec interface Web en français et API REST.

[GitHub](https://github.com/sinji38fr/tardis) · [Docker Hub](https://hub.docker.com/r/shinji38fr/tardis) · [Exploitation](OPERATIONS.md)

Pour stocker les versions sur un NAS tout en gardant SQLite locale : [configuration NFS et migration des données](NFS.md).

## Installation

Docker Engine et Docker Compose sont nécessaires. Les images sont prévues pour Linux amd64 et arm64.

```sh
git clone --branch v1.0.2 https://github.com/sinji38fr/tardis.git
cd tardis
cp .env.example .env
docker compose pull
docker compose up -d
```

Ouvrir **http://localhost:8088/tardis/** (la racine `/` y redirige). L’interface s’ouvre directement, sans fenêtre de connexion.

Pour accéder à l’installation depuis un autre poste, modifier `.env` avant le démarrage :

```dotenv
TARDIS_PUBLIC_URL=http://adresse-du-serveur:8088/tardis
TARDIS_PREFIX=/tardis
TARDIS_BIND_ADDRESS=0.0.0.0
TARDIS_PORT=8088
TARDIS_IMAGE=shinji38fr/tardis:latest
```

Le préfixe d’URI se règle comme sur les autres projets, avec `TARDIS_PREFIX` (défaut `/tardis`, vide ou `/` pour aucun préfixe). `GET /` redirige en 302 vers `<préfixe>/`. Un reverse proxy doit transmettre le préfixe complet, sans le retirer ; le DNS, le certificat et le proxy sont configurés séparément. Le port interne reste 8000.

`TARDIS_PUBLIC_URL` reste l’adresse externe de l’instance : elle sert à autoriser l’hôte et l’origine des requêtes du navigateur, et à afficher l’adresse de l’instance. Sans `TARDIS_PREFIX`, son chemin est repris comme préfixe (compatibilité avec les installations existantes, par exemple `https://outils.example/tardis`), sinon le défaut `/tardis` s’applique.

Pour la supervision HTTP, `GET /tardis/api/v1/info` renvoie l’identité en JSON : `{"name": "tardis", "version": "x.y.z", "status": "ok"}` ; `/tardis/health` et `/tardis/healthz` donnent les mêmes nom et version.

L’application n’intègre pas d’authentification : les personnes qui peuvent joindre l’instance peuvent l’administrer. Le port est limité à `127.0.0.1` par défaut.

## Fonctionnalités

- Ajout manuel des serveurs et validation de leur clé d’hôte SSH.
- Une sauvegarde = serveur + login + clé SSH + liste de dossiers.
- Import de clés existantes, avec ou sans phrase secrète ; réutilisation entre sauvegardes.
- Coffre privé isolé du Web, avec migration automatique des clés des versions précédentes.
- Moteurs interchangeables : rsnapshot disponible, basé sur rsync et les liens physiques.
- Sauvegardes manuelles et planifiées, rétention, historique et journaux persistants.
- Suppression complète d’une sauvegarde, de ses versions et de son cache, avec confirmation.
- Exploration des versions avec les vrais chemins sources, téléchargement de fichiers.
- Restauration sur le serveur avec aperçu et confirmation ; aucun écrasement par défaut.
- Références SHA256 et vérification de contenu à la demande.
- Statistiques physiques tenant compte des fichiers partagés par liens physiques.
- Vue Stockage : montage local/NFS, source de l’export, espace disponible et explorateur en lecture seule.
- Copies SQLite cohérentes au démarrage puis chaque heure, intégrité vérifiée et rétention.
- Webhooks avec signature HMAC facultative, file persistante et réessais.
- API documentée dans `/docs` et schéma `/openapi.json`.

## Première sauvegarde

1. Ajouter le serveur et son port SSH dans **Serveurs**.
2. Lire puis approuver son empreinte après vérification auprès du serveur.
3. Importer une clé privée dans **Clés SSH**. La clé publique dérivée est disponible pour la copier dans `authorized_keys` sur le serveur.
4. Créer une sauvegarde : serveur, login (y compris `root` si autorisé par le serveur), clé et dossiers absolus.
5. Tester, puis lancer la sauvegarde ou attendre son horaire.
6. Dans **Versions**, explorer les fichiers, les télécharger ou demander une restauration.

Le serveur distant nécessite SSH et rsync. Le login doit pouvoir lire les dossiers. TARDIS n’installe pas d’agent et ne modifie pas les règles SSH du serveur.

## Supprimer une sauvegarde

Dans **Sauvegardes**, cliquer sur **Supprimer**, puis confirmer **Supprimer la sauvegarde et ses versions**.
Le worker retire les versions, les références SHA256, le cache de toutes les révisions et les transferts
incomplets de cette sauvegarde, puis sa configuration. Le serveur source et ses fichiers, la clé SSH,
les autres sauvegardes et les copies SQLite restent conservés. Les journaux d’exécution restent consultables.

Une opération en attente ou en cours bloque la demande. Après confirmation, les nouvelles collectes,
restaurations et modifications sont bloquées ; les téléchargements déjà commencés peuvent finir.
La suppression apparaît dans **Exécutions**. Si elle échoue, utiliser **Réessayer la suppression** ; un
redémarrage du worker reprend une suppression interrompue. Le worker doit être actif et le NAS accessible.
L’espace est libéré lorsque le dernier lien vers les fichiers est retiré ; les copies indépendantes sur
un second disque ou les snapshots Btrfs éventuels ne sont pas supprimés.

API : `DELETE /api/v1/backups/{id}` avec l’en-tête `X-Tardis-Request: 1` renvoie une opération `202`.
Cette suppression est irréversible dès sa confirmation et ne peut pas être annulée.

## Voir le stockage et le montage NFS

La vue **Stockage** indique le système de fichiers réellement monté dans le conteneur Web,
sa source (par exemple `192.0.2.1:/mnt/sda2`), son point de montage et le dossier utilisé par TARDIS.
L’espace libre affiché provient de la dernière mesure datée du worker, sans rescanner le NAS à
chaque ouverture. Un montage déclaré ne garantit pas que le serveur NFS répond actuellement.

L’explorateur parcourt uniquement `TARDIS_BACKUP_DIR`, en lecture seule : tailles des fichiers,
dates, droits et UID/GID. Les dossiers UUID de `snapshots` et `work` sont accompagnés du nom
de la sauvegarde. Les gros dossiers sont paginés (200 entrées par page), les liens symboliques
ne sont pas suivis, et les fichiers ne sont ni ouverts ni modifiés. Pour télécharger ou restaurer,
utiliser **Versions**. La vue ne donne pas accès au coffre privé ni au système complet de l’hôte.

Un volume NFS géré par Docker peut ne pas apparaître dans le `df` exécuté sur l’hôte. Vérifier
le montage affiché dans **Stockage** et garder le profil Compose NFS activé.

API : `GET /api/v1/storage`, `GET /api/v1/storage/files?path=work&limit=200`.
La page suivante utilise le curseur `after` renvoyé dans `next_after`.

## Protection de SQLite

Une copie est créée au démarrage puis toutes les heures, indépendamment des transferts. Chaque copie est vérifiée et accompagnée d’un SHA256. Les 30 dernières sont conservées par défaut.

```dotenv
TARDIS_DATABASE_BACKUP_INTERVAL=3600
TARDIS_DATABASE_BACKUP_KEEP=30
```

Les copies sont téléchargeables dans **Protection SQLite**. Conserver également le volume de secrets pour pouvoir déchiffrer les clés après une reprise. Voir [OPERATIONS.md](OPERATIONS.md).

## Notifications

Réglages facultatifs dans `.env` :

```dotenv
TARDIS_WEBHOOK_URL=https://votre-service.example/evenements
TARDIS_WEBHOOK_SECRET=un-secret-partage
```

Le secret permet au destinataire de vérifier la signature HMAC SHA256. Le corps JSON contient le type d’événement, son identifiant, la date et un résumé du résultat ; il ne contient pas les fichiers sauvegardés ni les clés privées. Le statut de livraison est visible dans **Notifications**.

## Mise à jour et développement

Les données sont dans des volumes Docker persistants. Ne pas utiliser `docker compose down -v` pour mettre à jour.

```sh
docker compose pull
docker compose up -d
```

Pour construire depuis les sources :

```sh
docker compose -f compose.yaml -f compose.build.yaml up -d --build
```

Tests API et intégration SSH dans un conteneur jetable :

```sh
docker build --target test -t tardis-test .
docker run --rm tardis-test
node --test tests/snapshot-paths.test.cjs
```

Les tests ne contactent aucun serveur de votre infrastructure. La CI GitHub exécute ces vérifications à chaque publication de code.

Code TARDIS sous licence MIT. Les outils et bibliothèques de l’image conservent leurs licences respectives : voir [NOTICE](NOTICE).
