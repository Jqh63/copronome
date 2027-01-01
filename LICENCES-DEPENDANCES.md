# Licences des dépendances

> Dernière mise à jour : 2027-01-01
> Statut : stable

Inventaire de ce que l'image de Copronome embarque, tenu à jour avec `requirements.txt` (le banc `tests/test_licences.py` échoue si un paquet est ajouté ou retiré sans passer ici, ou si la licence qu'il déclare change ; les versions se lisent dans `requirements.txt`). Il sert à vérifier la compatibilité avec l'AGPL-3.0 et à préparer toute double licence ou cession (ADR domaine et instances, § 11). Relevé sur les métadonnées des paquets installés (`License-Expression`, fichiers de licence du paquet) ; **ce n'est pas une analyse juridique**.

## Paquets Python de l'image (`requirements.txt`)

| Paquet | Licence déclarée | Licence retenue | Remarque |
|---|---|---|---|
| asgiref | BSD-3-Clause | BSD-3-Clause | |
| cffi | MIT-0 | MIT-0 | |
| cryptography | Apache-2.0 OR BSD-3-Clause | Apache-2.0 OR BSD-3-Clause | au choix |
| django | BSD-3-Clause | BSD-3-Clause | |
| django-allauth | MIT | MIT | |
| fido2 | OSI Approved :: Apache Software License ; OSI Approved :: BSD License ; OSI Approved :: Mozilla Public License 2.0 (MPL 2.0) | BSD-2-Clause | `fido2/hid/*` sous Apache-2.0, `public_suffix_list.dat` sous MPL-2.0 (fichiers du paquet) |
| gunicorn | MIT | MIT | |
| psycopg | LGPL-3.0-only | LGPL-3.0-only | bibliothèque utilisée sans modification |
| psycopg-binary | LGPL-3.0-only | LGPL-3.0-only | embarque libpq et ses bibliothèques (OpenSSL, Kerberos, OpenLDAP, Cyrus SASL), chacune sous sa licence : **à inventorier** avant une vente |
| pycparser | BSD-3-Clause | BSD-3-Clause | |
| qrcode | OSI Approved :: BSD License ; Other/Proprietary License | BSD (texte du paquet) | texte du paquet lu le 2027-01-01 : BSD, et MIT pour le code d'origine ; rien de propriétaire, « QR Code » y est cité comme marque déposée |
| sqlparse | OSI Approved :: BSD License | BSD-3-Clause | |
| typing-extensions | PSF-2.0 | PSF-2.0 | |
| whitenoise | MIT | MIT | |

## Images Docker

| Image | Rôle | Licence |
|---|---|---|
| `python:3.12-slim-trixie` | base de l'image de l'app | Python (PSF-2.0) sur Debian (paquets sous leurs licences propres) |
| `postgres:17-alpine` | base de données | PostgreSQL License |
| `caddy:2-alpine` | proxy TLS | Apache-2.0 |

Les images tierces ne sont pas redistribuées par ce dépôt : `compose.yaml` les tire de Docker Hub.

## Outils de développement

`requirements-dev.txt` (pytest, ruff, playwright, pip-audit…) ne part pas dans l'image : hors inventaire.

## Lecture

- Aucune dépendance sous GPL ou AGPL : toutes sont permissives (BSD, MIT, Apache, PSF) ou à copyleft faible (LGPL, MPL), compatibles avec la distribution de Copronome sous AGPL-3.0.
- Une licence non libre du code de Copronome (double licence, cession) resterait possible côté dépendances, à condition de respecter leurs avis de copyright et, pour psycopg (LGPL) et le fichier MPL de fido2, de redistribuer leur source inchangée ou modifiée. À faire confirmer avant toute vente.
- Ajouter ou retirer une dépendance : recaler cette table dans la même PR que `requirements.txt`.
- Le banc refuse une licence changée : lire la nouvelle licence, puis recaler « déclarée » et « retenue ».
- Il ne voit pas le code embarqué dans un paquet (`psycopg-binary`, fichiers de `fido2`) ni les images Docker : à relire avant une vente.
