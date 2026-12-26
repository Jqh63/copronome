# Copronome

Logiciel libre de gestion de copropriété, pensé pour le **conseil syndical** et le **syndic coopératif** (ou bénévole).

> Statut : en construction — aucune version utilisable pour l'instant.

## Ce que Copronome veut faire

Par couches, dans cet ordre :

1. **Fonctionnement du conseil syndical** : bâtiments, lots et tantièmes, personnes, incidents et suivi des demandes au syndic, documents, agenda, échéances réglementaires, relevés d'index des compteurs d'eau (tournée par bâtiment, index en baisse signalés, m³ par lot exportés pour la clé eau du logiciel de comptabilité ; Copronome ne répartit pas l'eau en euros).
2. **Syndic coopératif** : assemblées générales (convocation, vote par correspondance, majorités, procès-verbal), contrats, sinistres, carnet d'entretien.
3. **Comptabilité** : d'abord par interfaçage avec [Diacamma Syndic](https://www.diacamma.org/), logiciel libre existant.

Copronome ne rend jamais obligatoire un accès numérique : tout document se génère en PDF imprimable, et un vote papier se saisit.

## Principes

- **Une instance par copropriété** : chaque copropriété a sa propre base, ses fichiers et sa configuration.
- **Aucune donnée réelle dans ce dépôt** : uniquement des données de démonstration fictives.
- **Réversibilité** : export complet lisible sans l'application.
- **Sécurité** : comptes sur invitation, second facteur pour les rôles qui écrivent, contrôle d'accès centralisé et testé.

## Stack prévue

Python / Django, Postgres, htmx, Caddy, déploiement par Docker Compose.

## Développer

```bash
python3 -m venv .venv
.venv/bin/pip install --require-hashes -r requirements.txt -r requirements-dev.txt
.venv/bin/pytest -q
COPRONOME_DEBUG=1 .venv/bin/python manage.py migrate
COPRONOME_DEBUG=1 .venv/bin/python manage.py charger_demo --activite   # base vide seulement
COPRONOME_DEBUG=1 .venv/bin/python manage.py importer_lots < lots.tsv         # contrôle ; --appliquer pour enregistrer
COPRONOME_DEBUG=1 .venv/bin/python manage.py runserver
```

`charger_demo` crée une résidence fictive : 3 bâtiments, 32 lots (logements, caves, parkings),
les clés générale, bâtiment, escalier, ascenseur, portail, chaudières et stationnements. `--activite`
y ajoute des échéances, des incidents, des rendez-vous et des relevés d'eau datés autour du jour du chargement.

Essai dans un vrai navigateur (Chromium sans tête, joué aussi par la CI) : invitation, second facteur
(code TOTP ou clé d'accès simulée), incident, reconnexion.

```bash
.venv/bin/python -m playwright install chromium-headless-shell
.venv/bin/pytest -q tests_navigateur
```

En production, la configuration se lit dans les variables `COPRONOME_*` (modèle : `env.exemple`).

## Lancer avec Docker Compose

`compose.yaml` démarre une instance : l'app (gunicorn, fichiers statiques compris) et les rappels d'échéances quotidiens, suivis de la purge des anciens copropriétaires et occupants : coordonnées effacées 5 ans après la fin de leur dernier lien avec un lot (délai de prescription, loi de 1965 art. 42 et code civil art. 2224 ; détail dans `copro/purge.py`), jamais pour une personne liée à un compte actif. L'instance ne publie aucun port : le frontal (`frontal/compose.yaml`, un Caddy par serveur) joint l'app par le réseau partagé `copronome-frontal`. Sa base vit dans le cluster Postgres du serveur (`postgres/compose.yaml`, un par serveur), joint par le réseau interne `copronome-base`, sans sortie. Un service ponctuel `migrer` applique les migrations sous le rôle Postgres propriétaire de la base, puis donne au rôle restreint de l'app ses droits (`manage.py appliquer_droits_base`) : ni superutilisateur ni propriétaire, sans UPDATE ni DELETE sur les journaux (audit, incidents, échéances, relevés d'eau), qu'un trigger protège aussi.

Les instances se créent depuis le registre (section suivante) ; pour essayer en local, un registre d'une instance sous `copro.localhost` suffit (les navigateurs résolvent `*.localhost` vers la machine) :

```bash
python -m exploitation.creer registre.toml instances/          # instances/<id>/instance.env
mkdir -p frontal/conf && python -m exploitation.frontal registre.toml frontal/conf/Caddyfile --tls-interne
COPRONOME_FRONTAL_CONF=$PWD/frontal/conf docker compose -f frontal/compose.yaml up -d   # d'abord : crée le réseau
python -m exploitation.postgres configurer registre.toml instances/   # instances/_cluster/{conf/pg_hba.conf,postgres.env}
COPRONOME_POSTGRES_CONF=$PWD/instances/_cluster/conf docker compose -f postgres/compose.yaml \
  --env-file instances/_cluster/postgres.env up -d --wait          # d'abord aussi : crée le réseau de la base
python -m exploitation.postgres sql instances/<id>/instance.env |
  docker compose -f postgres/compose.yaml exec -T -u postgres postgres psql -q -d postgres   # rôles et base, rejouable
docker compose -p copronome-<id> --env-file instances/<id>/instance.env up -d --build
docker compose -p copronome-<id> --env-file instances/<id>/instance.env run --rm app copropriete --nom "<nom>" --commune "<commune>" --code-insee <code>
docker compose -p copronome-<id> --env-file instances/<id>/instance.env run --rm app inviter ...   # toute commande manage.py
docker/essai-conteneurs.sh                                    # essai de bout en bout, deux instances (rejoué en CI)
```

`copropriete` saisit l'identité de l'instance (nom, commune et code INSEE, adresse, numéro d'immatriculation au registre national), affichée dans les pages, l'objet et l'expéditeur des mails (« <nom> via Copronome ») et le nom du calendrier iCal ; rejouable, elle ne crée jamais un second enregistrement. Tant qu'elle n'est pas saisie, l'instance s'affiche « Copronome ».

Variables propres au déploiement (défaut entre parenthèses) : `COPRONOME_DOMAINE` (`localhost`), `COPRONOME_URL_PUBLIQUE` (`https://localhost:8443`), `COPRONOME_RAPPELS_INTERVALLE` (`86400` secondes), `COPRONOME_GUNICORN_WORKERS` (`2`), `COPRONOME_TRUSTED_PROXY_COUNT` (`1` derrière le frontal : IP du client pour la limite de tentatives de connexion), `COPRONOME_INSTANCE_ID` (`local`), `COPRONOME_DB_NAME` et `COPRONOME_DB_OWNER` (`copronome`). Plusieurs instances sous un même domaine (`<slug>.example.org`) : hôtes autorisés et origines CSRF sont un nom exact (joker refusé au démarrage), les cookies portent le préfixe `__Host-` (ni `Domain`, ni partage entre sous-domaines) et seuls le propriétaire et le rôle de l'app se connectent à la base (`REVOKE CONNECT … FROM PUBLIC`). Le journal d'accès du frontal masque les jetons des URL (iCal, invitation, réinitialisation, confirmation) ; gunicorn n'en écrit pas.

## Héberger plusieurs copropriétés : le registre des instances

Chaque copropriété est une instance (sa base, ses fichiers, son adresse `https://<slug>.<domaine>`). Le registre des instances est un fichier TOML, une table `[[instance]]` par copropriété : identifiant opaque et immuable (il nomme la base, les rôles, les volumes et les sauvegardes), slug, nom, commune, état (`active`, `suspendue`, `supprimee`), anciens slugs. Un slug n'est jamais réattribué, même après une suppression ou un renommage ; les slugs d'infrastructure (`www`, `admin`, `api`, `mail`…) sont réservés. Le registre réel nomme des copropriétés : gardez-le hors du dépôt. Le modèle fictif est `exploitation/registre.exemple.toml`.

```bash
python -m exploitation.registre verifier <registre.toml>   # 0 = valide ; sinon toutes les erreurs
python -m exploitation.registre nouvel-id                  # identifiant d'une nouvelle instance
python -m exploitation.creer <registre.toml> <racine> [<id> ...]   # crée ou recale <racine>/<id>/instance.env
python -m exploitation.frontal <registre.toml> <conf>/Caddyfile [--tls-interne]   # configuration du frontal
docker compose -f frontal/compose.yaml exec caddy caddy reload --config /etc/caddy/Caddyfile
python -m exploitation.postgres configurer <registre.toml> <racine>   # pg_hba du cluster et secret du superutilisateur
python -m exploitation.postgres sql <racine>/<id>/instance.env       # SQL des rôles et de la base, pour psql
python -m exploitation.sauvegarder <racine>/<id>/instance.env <destination> [--garder N]   # sauvegarde chiffrée
```

`creer` est idempotent : pour chaque instance active (ou celles nommées), il écrit `<racine>/<id>/instance.env` (mode 600) avec les variables du contrat dérivées du registre (identifiant, `COPRONOME_DOMAINE` = `<slug>.<domaine>`, URL publique, base et rôles Postgres `copronome_<id>` et `copronome_<id>_app`) et des secrets propres à l'instance (`SECRET_KEY`, mots de passe des deux rôles), générés une seule fois et jamais régénérés. Rejoué après un renommage, il recale l'adresse sans toucher aux secrets ; une variable ajoutée à la main (identifiants mail) est conservée.

`postgres configurer` écrit la configuration du cluster sous `<racine>/_cluster/` : `conf/pg_hba.conf`, généré depuis le registre (chaque base n'accepte que ses deux rôles, `scram-sha-256` ; le superutilisateur n'entre que par la socket locale du conteneur ; tout le reste est refusé), et `postgres.env` (mode 600), mot de passe du superutilisateur généré une fois, que l'image exige à l'initialisation et que le `pg_hba` rend inutilisable par le réseau. Après un changement du registre (instance créée ou supprimée) : rejouer `configurer`, puis `docker compose -f postgres/compose.yaml exec -u postgres postgres psql -c 'SELECT pg_reload_conf()'`. `postgres sql` écrit le SQL idempotent qui crée ou recale les deux rôles de l'instance (sans attribut d'administration, mots de passe de `instance.env`) et sa base (propriétaire, `REVOKE ALL … FROM PUBLIC`, `CONNECT` pour le rôle de l'app) ; il passe à `psql` par l'entrée standard, jamais en argument. Limites assumées (ADR) : un cluster par serveur partage les mises à jour majeures et le plafond de connexions (`max_connections`, 100 par défaut, environ `COPRONOME_GUNICORN_WORKERS` + 2 par instance) ; sur le réseau de la base, comme sur celui du frontal, une instance joint l'app des autres en direct.

`sauvegarder` copie la base (`pg_dump -Fc` dans le cluster) puis les fichiers de l'instance (volume lu en lecture seule par un conteneur jetable sans réseau), chacun chiffré à la volée par `age` pour la clé publique de l'instance, `COPRONOME_SAUVEGARDE_DESTINATAIRE` (`age1…`, à ajouter à `instance.env`) : aucun clair n'est écrit sur le disque. Le serveur ne détient que la clé publique ; la clé privée (`age-keygen`) reste chez l'exploitant, copiée hors ligne : un serveur compromis ne relit pas ses sauvegardes, et perdre la clé, c'est perdre les sauvegardes de l'instance. Résultat : `<destination>/<id>/<AAAAMMJJTHHMMSSZ>/` avec `base.dump.age`, `fichiers.tar.age` et un `MANIFESTE` (taille et SHA-256 des parties chiffrées), écrit sous `.partiel` puis renommé ; `--garder` (14) retire les plus anciennes, `--projet` (`copronome-<id>`) nomme le volume `<projet>_media`. La base est copiée avant les fichiers : un document ajouté entre les deux peut manquer à la base, jamais l'inverse. `age` doit être installé sur le serveur.

`exploitation/essai-restauration.sh` joue une vraie sauvegarde sur une autre machine que le serveur (cluster et instance jetables, sans sortie réseau, effacés à la fin), sans y apporter la clé privée : le poste qui la détient déchiffre et rechiffre pour une clé jetable. Mode d'emploi en tête du script.

`frontal` génère le Caddyfile du frontal : un bloc par instance active (proxy vers l'alias `copronome-<id>`), une redirection 308 par ancien slug, 503 pour une instance suspendue ; une instance supprimée ou un nom inconnu n'obtient rien (pas de certificat en HTTPS, connexion fermée en HTTP). Le nom TLS doit égaler l'en-tête `Host` (`strict_sni_host`). Le fichier n'est réécrit que s'il change, puis `caddy reload` l'applique à chaud ; le frontal n'a ni socket Docker ni état propre. `COPRONOME_CORPS_MAX_MO` (`21`) borne le corps des envois de fichiers au frontal, à garder au-dessus de `COPRONOME_DOCUMENT_TAILLE_MAX_MO` ; il ne vaut que sur les pages d'envoi, pour un compte connecté (le frontal le demande à l'app, `/envoi-autorise/`, avant de recevoir le fichier) ; partout ailleurs, 256 Kio. L'app doit donc être à jour avant le frontal ; `COPRONOME_FRONTAL_HTTP` et `COPRONOME_FRONTAL_HTTPS` (`80`, `443`) choisissent les ports publiés. Limite assumée : sur le réseau du frontal, une instance joint l'app des autres directement, sans passer par le frontal.

## Préparer un serveur : amorçage et canal d'exploitation

Un serveur Copronome (Debian 13) se prépare une fois, en root, depuis une copie du dépôt :

```bash
sudo bash exploitation/serveur/amorcer.sh <clé-du-canal.pub> [<clé-d-approbation.pub>]
```

`amorcer.sh` installe Docker (paquets Debian : `docker-cli`, seulement recommandé par `docker.io`, et `docker compose`) et `age`, et active les mises à jour de sécurité automatiques, sans redémarrage. Il pose aussi un pare-feu nftables (entrées 22, 80 et 443 seulement), dans une table à lui sans `flush ruleset`, pour qu'un rechargement n'efface pas les règles de Docker. Il passe SSH en clés seules, sans connexion root, ajoute 1 Go de swap et borne les journaux : 10 Mo × 3 par conteneur, 200 Mo pour le journal système. Il est rejouable. Avant de modifier quoi que ce soit, il refuse de tourner si l'administrateur qui le lance n'a pas de clé SSH, car couper les mots de passe l'enfermerait dehors.

Il crée enfin le compte `deploiement`. Sa clé (`restrict`, commande forcée) ne peut lancer que `exploitation/serveur/aiguillage.sh`, installé sous `/opt/copronome/serveur/` et exécuté en root par une règle sudoers sans argument. La commande demandée par le client n'est comparée qu'à une liste blanche : une ligne, caractères `a-z 0-9 -` seulement, chaque argument validé. Chaque appel est journalisé (`journalctl -t copronome-aiguillage`). Routes de lecture : `aide`, `etat`, `journaux <conteneur> [100|500|2000]`, `maj-en-attente`, `empreintes` (SHA-256 de tout ce qu'`amorcer.sh` a installé, à comparer au dépôt), `approbation` (dernier tir du pin, SHA installé, image approuvée, et l'image de chaque instance comparée à celle-ci).

**Mises à jour par approbation** (ADR knowledge-base `2026-11-30-vps-copronome-par-ack-omv`). Le compte `approbation`, dont la clé est la 2ᵉ passée à `amorcer.sh`, ne peut lancer que `recevoir.sh` (`/opt/copronome/pin/`, hors du dossier lu par `empreintes`), par un fragment sudoers à part ; la clé du canal n'y a aucun droit. Il reçoit `pin <SHA de main>`, lance le tir détaché (`systemd-run`) et rend la main ; `etat` et `journal` le suivent. Le tir, sous le verrou du canal, refuse sans rien changer un commit hors de `main`, qui ne descend pas du SHA installé, dont l'image `sha-<SHA>` est absente de ghcr.io (digest calculé sur l'index, `linux/amd64` exigé), dont l'arbre porte un lien ou un fichier spécial, ou dont un script échoue à `bash -n`. Il rejoue ensuite `amorcer.sh --garder-cles` **de ce commit** (clés déjà posées ; tout est préparé et les sudoers vérifiés avant d'écrire, puis aiguillage.sh et le code basculent d'un bloc), redéploie chaque instance active sur l'image du commit, et écrit alors le SHA installé et l'image approuvée (`/var/lib/copronome-pin/`). Un échec à mi-course laisse le SHA installé inchangé : le tir se rejoue. Sans clé d'approbation, `amorcer.sh` désactive le compte (retour arrière : mises à jour par amorçage manuel seulement).

Routes d'écriture, une à la fois (verrou) :

```bash
ssh <alias> registre-poser < registre.toml        # vérifié (registre verifier) avant d'être posé, 64 Kio au plus ; domaine et [mail] figés dès qu'une instance existe, aucune instance retirée (état `supprimee`)
ssh <alias> deployer-base                         # pg_hba depuis le registre, cluster démarré, pg_hba relu
ssh <alias> deployer-frontal                      # Caddyfile depuis le registre, frontal démarré et rechargé
ssh <alias> deployer-instance <id>                # instance active à l'image approuvée (ghcr.io/jqh63/copronome@sha256:<digest>) ; si l'image change, sauvegarde chiffrée d'abord, sinon rien n'est migré
ssh <alias> importer-lots <id> [appliquer] < lots.tsv   # lots et tantièmes (`manage.py importer_lots`), 64 Kio au plus ; contrôle seul sans `appliquer` ; refusé si la base a déjà des lots
ssh <alias> importer-suivi <id> [appliquer] < suivi.json   # identité et échéances (`manage.py importer_suivi`), 64 Kio au plus ; contrôle seul sans `appliquer` ; ne modifie rien de déjà saisi
ssh <alias> deposer-document <id> [appliquer] < fiche-et-fichier   # un document (`manage.py deposer_document`) : fiche JSON sur la première ligne, puis le fichier ; contrôle seul sans `appliquer` ; visible du conseil syndical seul
ssh <alias> agent <id> [appliquer [avec-mails]] < demande   # un geste de l'agent (`manage.py agent`) ; aussi `agent <id> gestes` et `agent <id> annuler <n> [appliquer]`
ssh <alias> deployer-comptabilite [arreter]       # essai de comptabilité (ci-dessous) : démarre l'image épinglée, ou l'arrête en gardant les données
ssh <alias> charger-comptabilite [remplacer] < archive.lbkf   # jeu à noms fictifs, 20 Mio au plus ; `remplacer` écarte le jeu en cours, gardé une fois
ssh <alias> redemarrer                            # redémarrage dans 15 s, détaché, sous le verrou (une sauvegarde ou un tir en cours finit d'abord) ; refusé pendant une mise à jour apt et dans les 10 min après un démarrage ; preuve : `etat` (ligne `demarrage` différente)
```

**Une image publiée est une image testée** : sur `main`, `image.yml` joue les tests et l'essai des conteneurs, puis publie `sha-<SHA>` seulement s'ils sont verts. Le serveur refusant un commit sans image, un commit rouge ne peut pas être mis en ligne.

### Essai de comptabilité (Diacamma)

`comptabilite/` fait tourner [Diacamma Syndic](https://www.diacamma.org) (GPL-3.0) à côté de Copronome, pour un essai **à noms fictifs seulement**. Rien n'est partagé avec les instances : ni code, ni réseau, ni base. Diacamma n'ayant ni double authentification ni limite d'essais, aucun port n'est publié ; l'administrateur du serveur l'ouvre par un tunnel, `ssh -N -L 8123:10.83.0.10:8123 <alias admin>`, puis `http://localhost:8123`. Le mot de passe de `admin`, tiré au premier chargement, se lit en root dans `/srv/copronome/essai-comptabilite/motdepasse`.

- **Charger une archive, c'est exécuter du code** : la restauration de Diacamma évalue une partie du fichier. `gerer.py` contrôle l'archive d'abord, dans un conteneur jetable sans réseau et un dossier neuf ; l'essai en cours n'est remplacé que si tout a réussi, autres comptes fermés et `admin/admin` refusé.
- **Mettre à jour l'image** : `comptabilite.yml` la publie sous `comptabilite-<SHA>` ; son empreinte s'écrit dans `comptabilite/image` par une PR, puis pin, ack et `deployer-comptabilite`.
- **Avant toute donnée réelle** : retirer `charger-comptabilite` du canal (sa clé suffirait à lire les données) et mettre en place la sauvegarde. L'essai n'est pas sauvegardé.

### Historique des données

Sous Postgres, la base note l'état d'avant et d'après de chaque ligne métier, quel que soit le chemin d'écriture (`historique/base.sql`, triggers posés après chaque `migrate`). Le rôle de l'app ne peut que lire cet historique. Un président annule un geste depuis la page « Historique » : tout ou rien, refusé si une ligne a changé depuis, si l'application a changé de schéma ou si l'assemblée est close ; l'annulation s'annule aussi. Durée : 12 mois ; un fichier retiré reste 90 jours. Les comptes et accès sont notés, mais ne se remettent que depuis « Membres ». Limites : l'auteur est déclaré par l'app, et le propriétaire de la base garde tout pouvoir : seule une sauvegarde hors de sa portée protège d'un administrateur.

### Retour arrière

- **Le code est mauvais, les données sont bonnes** : `git revert` par une PR, puis le chemin normal (image, pin, ack). La version d'avant tourne sur la base migrée : règle « base compatible » de `CLAUDE.md`, et la CI démarre à chaque PR l'image publiée d'avant sur la base de la nouvelle. En attendant, si l'app fait des dégâts : `etat = "suspendue"` au registre, `registre-poser`, `deployer-frontal` (page 503).
- **Les données sont abîmées** : `deployer-instance` a copié la base et les fichiers juste avant la migration (`/srv/copronome/sauvegardes/<id>/`, les 3 plus récentes, copies quotidiennes comprises). Tout ce qui a été saisi depuis est perdu pour l'instance, mais gardé de côté.
  1. Suspendre l'instance (ci-dessus) et installer d'abord une version saine : la version fautive rejouerait sa migration.
  2. En root sur le serveur, clé privée de l'instance copiée dans `/dev/shm` le temps du geste :
     ```bash
     cd /opt/copronome/serveur/code && sudo flock -w 60 /run/lock/copronome-aiguillage \
       python3 -E -s -m exploitation.restaurer_sur_place /srv/copronome/sauvegardes/<id>/<date> \
       /dev/shm/cle /srv/copronome/instances/<id>/instance.env
     sudo rm -f /dev/shm/cle
     ```
     Rien n'est effacé : la base et les fichiers d'avant le geste restent sous `…_avant_<date>`, à retirer à la main une fois l'instance vérifiée. Une clé ou une sauvegarde mauvaise est refusée avant tout arrêt.
  3. `etat = "active"`, `registre-poser`, `deployer-instance <id>`, `deployer-frontal`.

Route de l'app, hors verrou :

```bash
echo "<adresse> president" | ssh <alias> inviter <id>   # premier président, invité par l'instance démarrée
```

L'adresse ne passe pas la ligne de commande du canal (`@`, `.`) : elle arrive sur l'entrée standard, une ligne de 320 caractères au plus, ASCII imprimable, validée avec le rôle avant le `docker compose exec`. La route n'amorce que le **premier président** : rôle `president` seul, et `manage.py inviter --premier-president` refuse dès qu'un président actif existe, ou qu'une invitation président attend pour une autre adresse (renvoi à la même adresse permis ; faute de frappe ⇒ attendre l'expiration à 7 jours) ; ensuite le président invite les autres comptes depuis l'application. Le lien pointe vers l'adresse publique de l'instance (`COPRONOME_URL_PUBLIQUE`, défaut de `manage.py inviter` sans `--url`).

**Mail.** La table `[mail]` du registre (relais, port STARTTLS 587 ou 2587, adresse d'expédition dans le domaine du registre) est recopiée par `creer` dans chaque `instance.env` (`COPRONOME_EMAIL_HOST`, `_PORT`, `_FROM`) ; l'app ajoute le nom affiché « <copropriété> via Copronome ». L'identifiant SMTP, propre à chaque instance et révocable, est un secret : l'administrateur le saisit sur le serveur, jamais par le canal, puis relance `deployer-instance` pour que l'app relise son environnement :

```bash
cd /opt/copronome/serveur/code && sudo python3 -E -s -m exploitation.mail poser /srv/copronome/instances/<id>/instance.env
```

Le mot de passe est lu sans écho et n'est jamais affiché. Les valeurs sont limitées à `A-Z a-z 0-9 . _ @ + : / = -`, parce que compose interprète le fichier. `creer` conserve les deux clés quand il recalcule le fichier.

`deployer-instance` crée ou recale `instance.env` (`exploitation.creer`), provisionne rôles et base (le SQL passe à `psql` par l'entrée standard), tire l'image au digest donné et démarre l'instance sans construire d'image (`COPRONOME_IMAGE`, `--no-build`). Sur le serveur, le registre vit dans `/etc/copronome/`, les instances et le cluster sous `/srv/copronome/instances/`, le Caddyfile sous `/srv/copronome/frontal/`. Le frontal demande ses certificats dès son démarrage : ne le déployer qu'une fois le DNS en place.

Modèle de confiance : `aiguillage.sh`, le code d'exploitation (`exploitation/*.py`, stdlib seulement) et les fichiers compose qu'il lance sont copiés sous `/opt/copronome/serveur/` par `amorcer.sh`, donc par l'administrateur ; aucune route ne les remplace. Les mettre à jour, c'est rejouer `amorcer.sh` depuis un commit plus récent. Le client du canal choisit seulement le registre, qui est validé, et le digest de l'image de l'app, qui tourne sans privilège (`read_only`, `cap_drop: ALL`, `no-new-privileges`). Une route qui installerait du code depuis un commit choisi par le client rendrait root sur le serveur quiconque peut fusionner dans ce dépôt. Le banc `tests/test_aiguillage.py` vérifie les refus et l'enchaînement de chaque route d'écriture, avec le vrai code d'exploitation et un faux `docker`.

## Contribuer : aucun secret, aucune donnée réelle

Avant le premier commit, dans votre clone :

```bash
git config core.hooksPath .githooks   # active le contrôle avant commit
```

Le hook refuse un commit qui contient un secret, un IBAN, un numéro de téléphone ou une adresse mail hors domaines fictifs (`.gitleaks.toml`, avec [gitleaks](https://github.com/gitleaks/gitleaks) installé). Il vérifie aussi les termes privés de votre copropriété (nom, adresse, noms des personnes), listés un par ligne **hors du dépôt**, dans `~/.config/copronome/termes-prives.txt`. La CI rejoue le même scan sur chaque PR.

Toute contribution extérieure suppose l'acceptation de l'[accord de contribution](CLA.md) : vous restez auteur, et le mainteneur peut aussi licencier votre contribution sous d'autres conditions que l'AGPL. Les licences des dépendances sont inventoriées dans [`LICENCES-DEPENDANCES.md`](LICENCES-DEPENDANCES.md), à tenir à jour avec `requirements.txt`.

## Licence

[AGPL-3.0](LICENSE) : si vous proposez une version modifiée de Copronome en service à d'autres personnes, vous devez en publier le code source.
