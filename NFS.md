# Stockage NAS pour TARDIS

Ce profil est compatible avec les images 1.0.x et Docker Engine sous Linux. Il utilise un export NFS pour les fichiers sauvegardés ; SQLite, ses copies automatiques et le coffre privé restent dans leurs volumes locaux. Aucune modification du firmware NAS n’est effectuée.

Depuis TARDIS 1.0.2, la vue **Stockage** affiche le montage vu par le service Web (type NFS,
source de l’export et point de montage) et permet de parcourir les fichiers de TARDIS en lecture seule.
Ce montage Docker ne doit pas être confondu avec un montage de test fait manuellement sous `/mnt`
sur l’hôte. La vue **Versions** reste destinée aux téléchargements et restaurations.

## Préparer le NAS

Dans l’export NFS, créer un dossier ordinaire nommé `tardis`, sur le même sous-volume Btrfs pour les caches et les versions. Pour un export `/mnt/sda2`, les commandes suivantes sont à exécuter **sur le NAS** avec les droits nécessaires :

```sh
mkdir -p /mnt/sda2/tardis
chown 10001:10001 /mnt/sda2/tardis
chmod 750 /mnt/sda2/tardis
```

Ces commandes ciblent uniquement le dossier dédié, sans changer récursivement les autres données du NAS. L’export doit autoriser l’adresse de Tochiro en lecture/écriture et laisser passer l’UID/GID numérique 10001 utilisé par TARDIS. Une règle de mappage de tous les utilisateurs vers un autre UID devra être adaptée aux droits du dossier.

Ne pas placer les sous-répertoires `work`, `staging` et `snapshots` dans des sous-volumes Btrfs distincts : TARDIS utilise des liens physiques entre eux.

## Activer le profil sur Tochiro

Depuis le dossier de l’installation existante, récupérer le profil si la version clonée ne le contient pas encore :

```sh
curl -fsSL https://raw.githubusercontent.com/sinji38fr/tardis/main/compose.nfs.yaml -o compose.nfs.yaml
```

Ajouter ou modifier ces valeurs dans le `.env` **privé de Tochiro**, en remplaçant l’adresse par celle du NAS :

```dotenv
TARDIS_NFS_SERVER=ADRESSE_IP_DU_NAS
TARDIS_NFS_EXPORT=/mnt/sda2
COMPOSE_FILE=compose.yaml:compose.nfs.yaml
```

`COMPOSE_FILE` rend ce profil persistant pour les commandes Compose ordinaires sous Linux. Il ne faut pas repasser ultérieurement à une commande `-f compose.yaml` seule : elle réactiverait le stockage local. Garder aussi le même nom de projet Compose et le même dossier d’installation pour retrouver les volumes existants.

Vérifier la configuration et le stockage avant de modifier les conteneurs en cours :

```sh
docker compose config --quiet
docker compose run --rm --no-deps storage-check
```

Le test est exécuté comme l’utilisateur TARDIS et vérifie le montage NFS, l’écriture, les liens physiques et l’exclusion des verrous. Il crée puis supprime uniquement un dossier temporaire dédié dans `tardis`. Si le test échoue, corriger l’export ou les droits avant de poursuivre.

## Installation sans anciennes versions

Après réussite du test :

```sh
docker compose up -d --wait
```

Le worker utilise `/backups/tardis`, correspondant au dossier `tardis` dans l’export. Le Web accède au même stockage en lecture seule. Les services de test et de migration ont un profil optionnel et ne démarrent pas avec l’application.

## Migration des sauvegardes locales existantes

Le changement de volume ne copie pas automatiquement les données. Les UUID de versions enregistrés dans SQLite doivent retrouver leurs fichiers sur le NAS. Utiliser un dossier NAS dédié à cette installation ; ne pas fusionner les données de plusieurs instances.

Une fois le test NFS réussi, arrêter les écritures et prévisualiser la copie :

```sh
docker compose stop worker web
docker compose run --rm --no-deps storage-migrate
```

Cette commande est un **dry-run** (`-n`). Si les chemins sont corrects, lancer la copie effective :

```sh
docker compose run --rm --no-deps storage-migrate \
  -aH --numeric-ids --info=progress2 /previous/ /nas/tardis/
```

L’option `-H` conserve les liens physiques entre les caches et les versions. Le volume précédent est monté en lecture seule ; la copie ne supprime pas l’original et n’utilise pas `--delete`. Une interruption permet de relancer la même commande avant de redémarrer les services.

Vérifier ensuite le contenu et les métadonnées par comparaison avec checksum :

```sh
docker compose run --rm --no-deps storage-migrate \
  -aHnc --numeric-ids --itemize-changes /previous/ /nas/tardis/
```

Un résultat sans différences confirme cette comparaison, qui peut prendre du temps. Relancer enfin :

```sh
docker compose up -d --wait
```

Ouvrir une ancienne version et récupérer un fichier de contrôle. Conserver le volume local d’origine jusqu’à validation de la bascule. Ne pas utiliser `docker compose down -v`, qui supprimerait aussi la base et le coffre locaux.

## Comportement et limites

- Docker monte directement le volume NFS : une erreur de montage empêche le démarrage des services concernés au lieu de créer un dossier de repli local. `nocopy` empêche le remplissage initial du NAS à partir du contenu de l’image.
- Le montage `hard` attend le retour du NAS en cas de panne pendant l’exécution. Une opération peut rester bloquée en entrée/sortie, y compris au-delà du délai applicatif, mais ne bascule pas sur le disque local.
- NFSv3/TCP est choisi pour les NAS Alt-F anciens. Les verrous sont locaux au noyau de Tochiro (`local_lock=all`) : Web et worker partagent le même volume Docker sur ce même hôte. Ce profil suppose **un seul hôte écrivain** par dossier TARDIS.
- Un export accessible au montage n’implique pas que l’UID 10001 puisse écrire : le test du service `storage-check` est indispensable sur l’installation réelle.
- Ce profil ne reformate pas le NAS, ne modifie pas son RAID et n’active pas ses services NFS à distance.

Références : [volumes NFS Docker](https://docs.docker.com/engine/storage/volumes/), [fusion des volumes Compose par cible](https://docs.docker.com/reference/compose-file/merge/), [options NFS Linux](https://man7.org/linux/man-pages/man5/nfs.5.html).
