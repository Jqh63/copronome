#!/usr/bin/env bash
# Essai de bout en bout (CI, ou à la main avec Docker) : un registre de deux
# instances, créées par exploitation/creer.py, dont les bases sont
# provisionnées dans le cluster Postgres partagé (exploitation/postgres.py),
# derrière le frontal généré par exploitation/frontal.py. Vérifie l'isolement
# des bases (rôles de A refusés sur la base de B, superutilisateur refusé par
# le réseau, provisionnement rejouable), le routage par nom d'hôte (chaque nom
# atteint sa copropriété), l'ancien slug redirigé, le nom inconnu refusé,
# l'absence de port publié par les instances, puis à travers le frontal la
# sonde, les en-têtes de sécurité, les statiques servis par l'app, la limite
# de corps (413), l'absence de jeton dans le journal (avec contrôle positif),
# le rôle Postgres restreint, les cookies __Host- et les rappels, puis la
# sauvegarde chiffrée de A (exploitation/sauvegarder.py, `age` requis) et sa
# restauration dans une instance jetable R (exploitation/restaurer.py), puis sur
# place dans A (restaurer_sur_place.py). Avec COPRONOME_ESSAI_RETOUR=1 (CI) :
# l'image publiée d'avant tourne sur la base migrée de B. Projets
# compose isolés, détruits à la sortie (volumes compris).
set -euo pipefail
cd "$(dirname "$0")/.."

HTTPS=18443
HTTP=18080
DOMAINE=copro.example.org
A=iessai0000000a
B=iessai0000000b
R=iessai0000000r
HOTE_A="tilleuls-essai.$DOMAINE"
HOTE_B="parc-essai.$DOMAINE"
ANCIEN_A="ancien-tilleuls-essai.$DOMAINE"

racine=$(mktemp -d)
mkdir "$racine/conf"
export COPRONOME_FRONTAL_CONF="$racine/conf" COPRONOME_FRONTAL_HTTPS=$HTTPS COPRONOME_FRONTAL_HTTP=$HTTP
export COPRONOME_CORPS_MAX_MO=3 COPRONOME_POSTGRES_CONF="$racine/_cluster/conf"
frontal() { docker compose -f frontal/compose.yaml -p copronome-essai-frontal "$@"; }
pg() { docker compose -f postgres/compose.yaml -p copronome-essai-postgres --env-file "$racine/_cluster/postgres.env" "$@"; }
provisionner() {
    python3 -m exploitation.postgres sql "$racine/$1/instance.env" | pg exec -T -u postgres postgres psql -q -d postgres
}
instance() { local id=$1; shift; docker compose -p "copronome-essai-$id" --env-file "$racine/$id/instance.env" "$@"; }
# curl vers le frontal local, sous le nom d'hôte demandé (SNI et Host).
requete() { local hote=$1 chemin=$2; shift 2; curl -sk --resolve "$hote:$HTTPS:127.0.0.1" "$@" "https://$hote:$HTTPS$chemin"; }

echec() {
    echo "ECHEC : $*" >&2
    frontal logs --no-color --tail 40 >&2 || true
    pg logs --no-color --tail 40 >&2 || true
    for id in $A $B $R; do instance "$id" logs --no-color --tail 40 >&2 || true; done
    exit 1
}
menage() {
    for id in $A $B $R; do instance "$id" down -v --remove-orphans >/dev/null 2>&1 || true; done
    frontal down -v --remove-orphans >/dev/null 2>&1 || true
    pg down -v --remove-orphans >/dev/null 2>&1 || true
    rm -rf "$racine"
}
trap menage EXIT

cat >"$racine/registre.toml" <<EOF
version = 1
domaine = "$DOMAINE"

[[instance]]
id = "$A"
slug = "tilleuls-essai"
nom = "Essai A"
commune = "Exempleville"
etat = "active"
anciens_slugs = ["ancien-tilleuls-essai"]

[[instance]]
id = "$B"
slug = "parc-essai"
nom = "Essai B"
commune = "Exempleville"
etat = "active"
EOF

python3 -m exploitation.creer "$racine/registre.toml" "$racine" >/dev/null || echec "création des instances"
# Variable ajoutée à la main, gardée au rejeu ; petite limite pour le 413.
echo "COPRONOME_DOCUMENT_TAILLE_MAX_MO=2" >>"$racine/$A/instance.env"
rejeu=$(python3 -m exploitation.creer "$racine/registre.toml" "$racine")
grep -q "$A (tilleuls-essai) : inchangée" <<<"$rejeu" || echec "rejeu de la création : $rejeu"
python3 -m exploitation.frontal "$racine/registre.toml" "$racine/conf/Caddyfile" --tls-interne >/dev/null
python3 -m exploitation.postgres configurer "$racine/registre.toml" "$racine" >/dev/null || echec "configuration du cluster"

frontal config --quiet
validation=$(frontal run --rm --no-deps -T caddy caddy validate --config /etc/caddy/Caddyfile 2>&1) ||
    echec "Caddyfile généré invalide : $(tail -5 <<<"$validation")"
frontal up -d --wait --wait-timeout 60 || echec "démarrage du frontal"
pg config --quiet
pg up -d --wait --wait-timeout 60 || echec "démarrage du cluster Postgres"
for id in $A $B; do
    provisionner "$id" || echec "provisionnement de $id"
    provisionner "$id" || echec "provisionnement de $id rejoué"
done
for id in $A $B; do
    instance "$id" config --quiet
    conf=$(instance "$id" config)
    if grep -qE '^\s+published:' <<<"$conf"; then echec "instance $id : port publié"; fi
    instance "$id" up -d --build --wait --wait-timeout 180 || echec "démarrage de l'instance $id"
done
instance $B exec -T app python manage.py copropriete --nom "Essai B" --commune Exempleville --code-insee 99999 \
    >/dev/null || echec "identité de B"

# Routage : chaque nom atteint sa copropriété, et pas l'autre.
page_a=$(requete "$HOTE_A" /invitation/inexistante/) || echec "A injoignable par le frontal (curl $?)"
page_b=$(requete "$HOTE_B" /invitation/inexistante/) || echec "B injoignable par le frontal (curl $?)"
grep -q 'Essai B' <<<"$page_b" || echec "B : titre « Essai B » absent : $(grep -m1 '<title' <<<"$page_b")"
if grep -q 'Essai B' <<<"$page_a"; then echec "le nom de A sert la page de B"; fi

code=$(requete "$HOTE_A" /sante/ -o /tmp/sante.json -w '%{http_code}')
[ "$code" = 200 ] || echec "sonde A : HTTP $code"
grep -q '"ok"' /tmp/sante.json || echec "sonde A : corps inattendu"

loc=$(requete "$ANCIEN_A" /sante/?x=1 -o /dev/null -w '%{http_code} %{redirect_url}')
[ "$loc" = "308 https://$HOTE_A/sante/?x=1" ] || echec "ancien slug : $loc"

# Nom inconnu : pas de certificat en HTTPS, connexion fermée en HTTP.
if requete "inconnu.$DOMAINE" /sante/ -o /dev/null; then echec "nom inconnu servi en HTTPS"; fi
if curl -s -o /dev/null -H "Host: inconnu.$DOMAINE" "http://127.0.0.1:$HTTP/"; then
    echec "nom inconnu servi en HTTP"
fi
# Nom TLS de A, en-tête Host de B : refusé (strict_sni_host).
code=$(requete "$HOTE_A" /sante/ -H "Host: $HOTE_B" -o /dev/null -w '%{http_code}' || true)
[ "$code" = 421 ] || echec "SNI de A, Host de B : HTTP $code au lieu de 421"

entetes=$(requete "$HOTE_A" /compte/login/ -D - -o /dev/null)
for e in content-security-policy strict-transport-security x-content-type-options; do
    grep -qi "^$e:" <<<"$entetes" || echec "en-tête $e absent"
done

# Statiques servis par l'app (WhiteNoise) : la page cite le nom haché, servi
# avec un cache immuable ; le frontal ne fait que relayer.
css=$(grep -o '/static/[^"]*\.css' <<<"$page_a" | head -1 || true)
[ -n "$css" ] || echec "aucune feuille de style citée : $(head -c 300 <<<"$page_a")"
grep -qE '^/static/copronome\.[0-9a-f]{12}\.css$' <<<"$css" || echec "feuille de style non hachée : '${css}'"
entetes_css=$(requete "$HOTE_A" "$css" -D - -o /dev/null -H 'Accept-Encoding: gzip')
grep -q '^HTTP/[0-9.]* 200' <<<"$entetes_css" || echec "statique $css : $(head -1 <<<"$entetes_css")"
grep -qi '^cache-control:.*immutable' <<<"$entetes_css" || echec "statique $css : pas de cache immuable"

head -c $((4 * 1024 * 1024)) /dev/zero >/tmp/gros.bin
code=$(requete "$HOTE_A" /documents/ -o /dev/null -w '%{http_code}' --data-binary @/tmp/gros.bin)
[ "$code" = 413 ] || echec "corps de 4 Mio : HTTP $code au lieu de 413"

jeton="JETONESSAI$(openssl rand -hex 8)"
requete "$HOTE_A" "/agenda/ical/$jeton/" -o /dev/null
requete "$HOTE_A" "/invitation/$jeton/" -o /dev/null -H "Referer: https://$HOTE_A/invitation/$jeton/"
sleep 1
journal=$(frontal logs --no-color caddy; instance $A logs --no-color app)
if grep -q "$jeton" <<<"$journal"; then echec "jeton présent dans le journal"; fi
grep -q '/agenda/ical/\[jeton\]' <<<"$journal" || echec "contrôle positif : URI masquée absente du journal"

# Rechargement à chaud : régénéré sans changement, puis rechargé, A répond.
regen=$(python3 -m exploitation.frontal "$racine/registre.toml" "$racine/conf/Caddyfile" --tls-interne)
grep -q inchangé <<<"$regen" || echec "régénération du frontal : $regen"
frontal exec -T caddy caddy reload --config /etc/caddy/Caddyfile || echec "rechargement du frontal"
code=$(requete "$HOTE_A" /sante/ -o /dev/null -w '%{http_code}')
[ "$code" = 200 ] || echec "après rechargement : HTTP $code"

# L'app tourne sous le rôle restreint de son instance : ni superutilisateur,
# ni UPDATE, DELETE ou TRUNCATE sur le journal d'audit ; INSERT = contrôle positif.
role=$(instance $A exec -T app python manage.py shell <<'PY'
from django.db import connection
with connection.cursor() as c:
    c.execute(
        "SELECT current_user, rolsuper, current_database() FROM pg_roles WHERE rolname = current_user"
    )
    nom, superu, base = c.fetchone()
    c.execute(
        "SELECT has_table_privilege('audit_journalaudit', 'UPDATE'),"
        " has_table_privilege('audit_journalaudit', 'DELETE'),"
        " has_table_privilege('audit_journalaudit', 'TRUNCATE'),"
        " has_table_privilege('audit_journalaudit', 'INSERT')"
    )
    print("BASE=%s ROLE=%s SUPER=%s UPDATE=%s DELETE=%s TRUNCATE=%s INSERT=%s" % (base, nom, superu, *c.fetchone()))
PY
) || echec "rôle de l'app : shell en échec"
attendu="BASE=copronome_$A ROLE=copronome_${A}_app SUPER=False UPDATE=False DELETE=False TRUNCATE=False INSERT=True"
grep -qF "$attendu" <<<"$role" || echec "rôle de l'app : $role"

# Isolement des bases dans le cluster : depuis l'app de A, sa base répond
# (contrôle positif), la base de B refuse les rôles de A, et le
# superutilisateur est refusé par le réseau même avec son mot de passe.
super=$(sed -n 's/^COPRONOME_POSTGRES_PASSWORD=//p' "$racine/_cluster/postgres.env")
isolement=$(instance $A exec -T -e ESSAI_BASE_B="copronome_$B" -e ESSAI_SUPER="$super" app python - <<'PY'
import os, psycopg
hote, role, mdp = "copronome-postgres", os.environ["COPRONOME_DB_USER"], os.environ["COPRONOME_DB_PASSWORD"]
def essai(base, utilisateur, mot_de_passe):
    try:
        psycopg.connect(host=hote, dbname=base, user=utilisateur, password=mot_de_passe, connect_timeout=5).close()
        return "ok"
    except psycopg.OperationalError as e:
        return "refus-hba" if "pg_hba.conf" in str(e) else "autre:" + str(e).splitlines()[0]
print("PROPRE=%s AUTRE=%s SUPER=%s" % (
    essai(os.environ["COPRONOME_DB_NAME"], role, mdp),
    essai(os.environ["ESSAI_BASE_B"], role, mdp),
    essai("postgres", "postgres", os.environ["ESSAI_SUPER"]),
))
PY
) || echec "isolement des bases : shell en échec"
grep -qF "PROPRE=ok AUTRE=refus-hba SUPER=refus-hba" <<<"$isolement" || echec "isolement des bases : $isolement"
regen=$(python3 -m exploitation.postgres configurer "$racine/registre.toml" "$racine")
grep -q inchangé <<<"$regen" || echec "reconfiguration du cluster : $regen"

# Cookies d'une instance sous un domaine partagé : préfixe __Host-, Secure,
# Path=/, sans Domain (ADR domaine et instances, § 3).
cookie=$(requete "$HOTE_A" /compte/login/ -D - -o /dev/null | grep -i '^set-cookie: __Host-csrftoken=') ||
    echec "cookie CSRF __Host- absent"
grep -qi 'secure' <<<"$cookie" && grep -qi 'path=/' <<<"$cookie" || echec "cookie CSRF : $cookie"
if grep -qi 'domain=' <<<"$cookie"; then echec "cookie CSRF avec Domain : $cookie"; fi

vivant=""
for _ in $(seq 1 30); do
    rappels=$(instance $A logs --no-color rappels)
    if grep -q 'rappels : passe terminée' <<<"$rappels"; then vivant=1; break; fi
    sleep 2
done
[ -n "$vivant" ] || echec "rappels : aucun signe de vie"

# Sauvegarde chiffrée de A : un fichier témoin dans ses fichiers, une clé age
# propre à A (le serveur n'a que la clé publique). Rien de lisible en clair ;
# la clé de A déchiffre une copie Postgres et le témoin (contrôle positif), une
# autre clé échoue.
temoin="temoin-$(openssl rand -hex 6)"
instance $A exec -T app python -c "open('/srv/media/$temoin.txt', 'w').write('$temoin')" || echec "dépôt du témoin"
instance $A exec -T app python manage.py copropriete --nom "Essai A" --commune Exempleville --code-insee 99998 \
    >/dev/null || echec "identité de A"
# Empreinte des données d'une instance : comparée après restauration.
# `--no-imports` : sinon Django affiche le nombre de modèles importés, qui change
# d'une version à l'autre sans que les données aient bougé.
donnees() {
    instance "$1" exec -T app python manage.py shell --no-imports <<'PY'
from django.db import connection
with connection.cursor() as c:
    c.execute("SELECT nom FROM copro_copropriete")
    noms = [r[0] for r in c.fetchall()]
    c.execute("SELECT count(*) FROM audit_journalaudit")
    print("NOMS=%s AUDIT=%s" % (noms, c.fetchone()[0]))
PY
}
avant=$(donnees $A) || echec "données de A"
age-keygen -o "$racine/cle-$A.txt" 2>/dev/null
age-keygen -o "$racine/autre-cle.txt" 2>/dev/null
echo "COPRONOME_SAUVEGARDE_DESTINATAIRE=$(age-keygen -y "$racine/cle-$A.txt")" >>"$racine/$A/instance.env"
python3 -m exploitation.sauvegarder "$racine/$A/instance.env" "$racine/sauvegardes" --projet "copronome-essai-$A" ||
    echec "sauvegarde de A"
sauvegarde=$(ls -d "$racine/sauvegardes/$A"/2*)
for partie in base.dump.age fichiers.tar.age; do
    [ -s "$sauvegarde/$partie" ] || echec "sauvegarde : $partie absent ou vide"
    if grep -qaE "PGDMP|$temoin" "$sauvegarde/$partie"; then echec "sauvegarde : $partie lisible en clair"; fi
done
# Déchiffré dans des fichiers : `| head` ou `| grep -q` couperait le tube (141 sous pipefail).
age -d -i "$racine/cle-$A.txt" -o "$racine/base.dump" "$sauvegarde/base.dump.age" || echec "déchiffrement de la base"
age -d -i "$racine/cle-$A.txt" -o "$racine/fichiers.tar" "$sauvegarde/fichiers.tar.age" || echec "déchiffrement des fichiers"
[ "$(head -c 5 "$racine/base.dump")" = PGDMP ] || echec "sauvegarde : la base déchiffrée n'est pas une copie Postgres"
tar -tf "$racine/fichiers.tar" >"$racine/fichiers.liste" || echec "sauvegarde : archive des fichiers illisible"
grep -q "$temoin.txt" "$racine/fichiers.liste" || echec "sauvegarde : témoin absent des fichiers"
if age -d -i "$racine/autre-cle.txt" "$sauvegarde/base.dump.age" >/dev/null 2>&1; then
    echec "sauvegarde : déchiffrée par une autre clé"
fi
python3 - "$sauvegarde" <<'PY' || echec "sauvegarde : manifeste incohérent"
import hashlib, json, pathlib, sys
d = pathlib.Path(sys.argv[1])
m = json.loads((d / "MANIFESTE").read_text())
for nom, attendu in m["parties"].items():
    assert hashlib.sha256((d / nom).read_bytes()).hexdigest() == attendu["sha256"], nom
PY

# Restauration testée (ADR § 9) : la sauvegarde de A dans une instance jetable
# R, créée par le même chemin qu'une vraie (registre, creer, pg_hba rechargé,
# provisionnement), base et volume vides. Les données, le témoin, les droits
# du rôle de l'app de R et le trigger d'ajout seul doivent revenir ; une
# sauvegarde altérée et une cible non vide sont refusées.
cat >>"$racine/registre.toml" <<FIN

[[instance]]
id = "$R"
slug = "restauration-essai"
nom = "Essai R"
commune = "Exempleville"
etat = "active"
FIN
python3 -m exploitation.creer "$racine/registre.toml" "$racine" "$R" >/dev/null || echec "création de R"
python3 -m exploitation.postgres configurer "$racine/registre.toml" "$racine" >/dev/null || echec "pg_hba avec R"
pg exec -T -u postgres postgres psql -q -c 'SELECT pg_reload_conf()' >/dev/null || echec "rechargement du pg_hba"
provisionner $R || echec "provisionnement de R"
instance $R create >/dev/null 2>&1 || echec "création des conteneurs de R"
restaurer() { python3 -m exploitation.restaurer "$1" "$racine/cle-$A.txt" "$racine/$R/instance.env" --projet "copronome-essai-$R"; }
alteree="$racine/sauvegarde-alteree"
cp -r "$sauvegarde" "$alteree" && printf 'x' >>"$alteree/base.dump.age"
if restaurer "$alteree" 2>/dev/null; then echec "restauration d'une sauvegarde altérée acceptée"; fi
restaurer "$sauvegarde" || echec "restauration de A dans R"
if restaurer "$sauvegarde" 2>/dev/null; then echec "restauration par-dessus une base non vide acceptée"; fi
instance $R up -d --wait --wait-timeout 180 || echec "démarrage de R restaurée"
apres=$(donnees $R) || echec "données de R"
grep -qF "NOMS=['Essai A']" <<<"$avant" || echec "contrôle positif : identité de A absente avant sauvegarde : $avant"
[ "$apres" = "$avant" ] || echec "R restaurée : $apres au lieu de $avant"
instance $R exec -T app python - "$temoin" <<'PY' || echec "R restaurée : fichiers"
import pathlib, sys
t = sys.argv[1]
assert pathlib.Path(f"/srv/media/{t}.txt").read_text() == t, "témoin"
pathlib.Path("/srv/media/ecriture-apres-restauration").write_text("ok")  # propriétaire conservé
PY
droits_r=$(instance $R exec -T app python manage.py shell <<'PY'
from django.db import connection
with connection.cursor() as c:
    c.execute(
        "SELECT current_user, has_table_privilege('audit_journalaudit', 'INSERT'),"
        " has_table_privilege('audit_journalaudit', 'UPDATE'),"
        " (SELECT count(*) FROM pg_trigger WHERE tgname = 'ajout_seul'"
        "  AND tgrelid = 'audit_journalaudit'::regclass)"
    )
    print("ROLE=%s INSERT=%s UPDATE=%s TRIGGER=%s" % c.fetchone())
PY
) || echec "R restaurée : droits"
grep -qF "ROLE=copronome_${R}_app INSERT=True UPDATE=False TRIGGER=1" <<<"$droits_r" || echec "R restaurée : $droits_r"

# Retour arrière des données (README) : A abîmée après sa sauvegarde, puis
# restaurée sur place ; l'état abîmé est gardé de côté.
instance $A exec -T app python manage.py copropriete --nom "Abimee" --commune Exempleville --code-insee 99998 \
    >/dev/null || echec "altération de A"
instance $A exec -T app rm "/srv/media/$temoin.txt" || echec "retrait du témoin de A"
abimee=$(donnees $A) || echec "données de A abîmée"
grep -qF "NOMS=['Abimee']" <<<"$abimee" || echec "contrôle positif : A non abîmée : $abimee"
sur_place() {
    python3 -m exploitation.restaurer_sur_place "$sauvegarde" "$1" "$racine/$A/instance.env" --projet "copronome-essai-$A"
}
if sur_place "$racine/autre-cle.txt" 2>/dev/null; then echec "restauration sur place avec une autre clé acceptée"; fi
[ "$(donnees $A)" = "$abimee" ] || echec "A touchée par une restauration refusée"
sur_place "$racine/cle-$A.txt" || echec "restauration de A sur place"
instance $A up -d --wait --wait-timeout 180 || echec "démarrage de A restaurée sur place"
apres=$(donnees $A) || echec "données de A restaurée sur place"
[ "$apres" = "$avant" ] || echec "A restaurée sur place : $apres au lieu de $avant"
instance $A exec -T app grep -qx "$temoin" "/srv/media/$temoin.txt" || echec "A restaurée sur place : témoin"
cote=$(pg exec -T -u postgres postgres psql -tAX -c \
    "SELECT datname FROM pg_database WHERE datname LIKE 'copronome\\_${A}\\_avant\\_%'") || echec "liste des bases"
nom_cote=$(pg exec -T -u postgres postgres psql -tAX -d "$cote" -c "SELECT nom FROM copro_copropriete") ||
    echec "base mise de côté illisible : '$cote'"
[ "$nom_cote" = Abimee ] || echec "base mise de côté : « $nom_cote »"
volume_cote=$(docker volume ls -q | grep "^copronome-essai-${A}_media_avant_") || echec "fichiers mis de côté absents"
docker volume rm "$volume_cote" >/dev/null || echec "retrait du volume mis de côté"

# Retour arrière du code (README) : la version d'avant, telle que publiée,
# démarre sur la base migrée par celle-ci et y lit les mêmes données.
if [ -n "${COPRONOME_ESSAI_RETOUR:-}" ]; then
    precedente=""
    # Un commit de documentation seule n'a pas d'image : on remonte.
    for sha in $(git rev-list --first-parent -n 15 HEAD^1); do
        if docker pull -q "ghcr.io/jqh63/copronome:sha-$sha" >/dev/null 2>&1; then
            precedente="ghcr.io/jqh63/copronome:sha-$sha"
            break
        fi
    done
    [ -n "$precedente" ] || echec "aucune image publiée dans les 15 versions d'avant"
    avant_b=$(donnees $B) || echec "données de B"
    COPRONOME_IMAGE="$precedente" instance $B up -d --no-build --wait --wait-timeout 180 ||
        echec "la version d'avant ne démarre pas sur la base migrée : $precedente"
    [ "$(docker inspect -f '{{.Config.Image}}' "copronome-essai-$B-app-1")" = "$precedente" ] || echec "B ne tourne pas sur $precedente"
    [ "$(donnees $B)" = "$avant_b" ] || echec "données de B changées par le retour arrière"
    code=$(requete "$HOTE_B" /compte/login/ -o /dev/null -w '%{http_code}')
    [ "$code" = 200 ] || echec "version d'avant : page de connexion HTTP $code"
    echo "retour arrière du code : $precedente sur la base migrée, OK"
fi

# Sonde de santé du cluster sous l'utilisateur postgres : aucun échec
# d'authentification au journal après plusieurs minutes de sondes (5 s).
journal_pg=$(pg logs --no-color 2>&1) || echec "lecture du journal du cluster"
if grep -q "authentication failed" <<<"$journal_pg"; then
    echec "journal du cluster : la sonde de santé échoue à s'authentifier"
fi

# Laissé à essai-restauration-ci.sh : la sauvegarde de A et sa clé d'essai.
if [ -n "${COPRONOME_ESSAI_EXPORT:-}" ]; then
    mkdir -p "$COPRONOME_ESSAI_EXPORT/sauvegardes"
    cp -r "$sauvegarde" "$COPRONOME_ESSAI_EXPORT/sauvegardes/"
    cp "$racine/cle-$A.txt" "$COPRONOME_ESSAI_EXPORT/cle"
fi

echo "essai des conteneurs : OK"
