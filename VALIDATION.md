# Vérification de la version 1.0.2

Vérifié le 14 décembre 2026 avec Docker Engine Linux sous WSL :

- Suite Python complète : **58 tests réussis**.
- Explorateur de stockage : **14 tests également réussis sous UID/GID 10001**.
- Navigation JavaScript : **9 tests réussis**, incluant l’affichage NFS, l’échappement HTML,
  la pagination et le refus de remplacer le dossier courant par une réponse réseau arrivée en retard.
- Détection NFSv3/NFSv4, espaces échappés dans les chemins et sélection du montage le plus précis.
- Métadonnées de fichiers, droits, liens symboliques non suivis, fichiers spéciaux non ouverts,
  refus des traversées de répertoires, pagination et erreurs explicites de stockage indisponible.
- L’inventaire des montages lit la table du noyau et les statistiques déjà mesurées par le worker :
  il n’effectue aucune traversée supplémentaire du NAS.

Ces tests utilisent des répertoires temporaires et des tables de montages NFS simulées ; ils ne
contactent pas le NAS de l’utilisateur. Le nouveau parcours n’ajoute aucune opération d’écriture.

## Vérification de la version 1.0.1

Vérifié le 7 décembre 2026 avec Docker Engine Linux sous WSL :

- Suite Python complète : **44 tests réussis**, incluant les collectes et restaurations SSH isolées.
- Suppression : **12 tests réussis également sous UID/GID 10001**, sans accès à un serveur réel.
- Suppression des versions, références SHA256, caches et staging de la seule sauvegarde choisie ;
  conservation des fichiers partagés par liens physiques avec une autre sauvegarde, sans modifier leurs droits.
- Refus pendant une collecte, une restauration, un aperçu ou une vérification en attente ou en cours.
- Blocage des modifications, collectes et annulations après confirmation ; demande idempotente.
- Attente d’un téléchargement sous verrou partagé, reprise après interruption, réessai après échec NAS,
  refus d’un répertoire de stockage remplacé par un lien symbolique.
- Navigation frontend : **6 tests réussis** ; syntaxe JavaScript et configurations Compose locale/NFS validées.

Le stockage NFS réel a été contrôlé par l’utilisateur sur son installation. Les tests de suppression
utilisent uniquement des données temporaires dans les conteneurs et n’effacent aucune sauvegarde réelle.

## Vérification initiale de la version 1.0

Vérifié le 16 novembre 2026 avec Docker Desktop (moteur Linux).

- Construction de l’image de test : réussie.
- Tests API, persistance et intégration : **32 tests**, avec suite SSH isolée et dépendances verrouillées.
- Navigation frontend : **6 tests réussis**.
- Vérification syntaxique JavaScript avec `node --check` : réussie.
- Validation de la configuration avec `docker compose config --quiet` : réussie.
- Construction et lancement du service réel avec Compose : réussis.
- Le contrôle de l’instance après mise à jour vérifie la version 1.0, le heartbeat du worker et la présence d’une copie SQLite d’intégrité `ok`.

Les tests couvrent les sauvegardes distinctes sur un même serveur, le partage d’une clé entre sauvegardes, les révisions, l’import par fichier d’une clé protégée par phrase secrète, le chiffrement, les erreurs sans secrets, les références protégées contre la suppression, les chemins invalides, la protection intersites et le routage sous `/tardis`.

Les tests de collecte utilisent un **vrai serveur SSH jetable sur 127.0.0.1 à l’intérieur du conteneur** et les binaires rsync/rsnapshot. Ils vérifient les chemins contenant des espaces, les exclusions, le partage des inodes des fichiers inchangés, la conservation du contenu précédent, le téléchargement d’un ancien fichier, le refus des traversées et liens symboliques, la non-publication d’un transfert incomplet et la rétention différée pendant un téléchargement. Une collecte supplémentaire est exécutée avec l’UID non privilégié 10001 utilisé en production.

Régression SSH : collecte réelle sur le port standard 22 avec une clé utilisateur RSA et une clé d’hôte ED25519. Le fichier known_hosts utilise le nom d’hôte sans crochets sur le port 22 et la forme `[hôte]:port` pour les ports non standards. Le contrôle strict reste activé.

Les copies SQLite sont testées pendant des écritures concurrentes, avec contrôle d’intégrité, rétention, téléchargement et relecture de leur contenu. Les tests vérifient également la tâche automatique indépendante, la copie avant migration 0.1, la reprise de file après interruption, la déduplication de planification, l’idempotence, l’annulation et le verrou de worker unique. Un second adaptateur de test confirme que la publication reste indépendante de rsnapshot.

La version 1.0 ajoute les tests du Web sans montage du coffre privé, la migration des anciennes clés, le refus de remplacer une clé privée de coffre manquante, les mesures physiques par inode, la purge des caches, les webhooks signés et leurs réessais. Les restaurations de fichiers et de dossiers sont exécutées via SSH après aperçu ; les tests contrôlent l’idempotence, le refus des collisions et le refus d’écrasement si la destination a changé après l’aperçu. Un test de checksum détecte une corruption volontaire.

La vérification visuelle dans un navigateur n’a pas pu être réalisée avec les outils disponibles. Aucun serveur réel de l’infrastructure utilisateur n’est contacté par les tests.

Reproduire les tests :

```sh
docker build --target test -t tardis-test:1.0.0 .
docker run --rm tardis-test:1.0.0
node --test tests/snapshot-paths.test.cjs
```
