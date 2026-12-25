#!/usr/bin/env bash
# CI (root, Docker) : l'essai de comptabilité par ses vraies routes. Vérifie que l'hôte joint
# l'application sur son réseau interne, qu'elle n'atteint rien et n'est jointe par aucun autre
# conteneur, qu'admin/admin et les autres comptes sont fermés, qu'un chargement raté laisse
# l'essai en place, puis l'arrêt et le retour.
set -euo pipefail
cd "$(dirname "$0")/.."
LOCALE=copronome-comptabilite:essai
FICTIVE="ghcr.io/jqh63/copronome@sha256:$(printf '0%.0s' {1..64})"
APP=http://10.83.0.10:8123
t="$(mktemp -d)"
menage() {
  COPRONOME_ESSAI_IMAGE=$LOCALE COPRONOME_ESSAI_DONNEES="$t" \
    docker compose -f comptabilite/compose.yaml down >/dev/null 2>&1 || true
  rm -rf "$t"
}
trap menage EXIT
echec() {
  echo "ECHEC : $*" >&2
  docker logs --tail 40 copronome-essai-comptabilite-diacamma-1 >&2 || true
  exit 1
}

docker image inspect "$LOCALE" >/dev/null || echec "image $LOCALE absente (docker build -t $LOCALE comptabilite)"

# Vraies routes, vrai docker ; seule l'image publiée est remplacée par celle du commit.
mkdir -p "$t/bin" "$t/code/comptabilite"
cp comptabilite/compose.yaml "$t/code/comptabilite/"
echo "$FICTIVE" >"$t/code/comptabilite/image"
vrai="$(command -v docker)"
cat >"$t/bin/docker" <<FIN
#!/usr/bin/env bash
[ "\$1" != pull ] || exit 0
[ -z "\${COPRONOME_ESSAI_IMAGE:-}" ] || export COPRONOME_ESSAI_IMAGE=$LOCALE
args=()
for a in "\$@"; do [ "\$a" != "$FICTIVE" ] || a="$LOCALE"; args+=("\$a"); done
exec "$vrai" "\${args[@]}"
FIN
chmod 755 "$t/bin/docker"
route() {
  PATH="$t/bin:$PATH" COPRONOME_CODE_DIR="$t/code" COPRONOME_DONNEES_DIR="$t/donnees" \
    COPRONOME_VERROU="$t/verrou" SSH_ORIGINAL_COMMAND="$1" bash exploitation/serveur/aiguillage.sh
}
connexion() { # <compte> <mot de passe>
  curl -s --max-time 30 --data-urlencode "login=$1" --data-urlencode "password=$2" "$APP/CORE/authentification"
}

docker run --rm -i --network none --tmpfs /srv/jeu:uid=10002,mode=700 -e ESSAI_RACINE=/srv/jeu \
  --entrypoint python "$LOCALE" - <docker/essai-comptabilite-jeu.py >"$t/jeu.lbkf" || echec "jeu minimal"

route charger-comptabilite <"$t/jeu.lbkf" >"$t/sortie" || echec "chargement"
grep -qx "copropriétaires : 1" "$t/sortie" || echec "sortie du chargement : $(cat "$t/sortie")"

[ "$(curl -s -o /dev/null -w '%{http_code}' "$APP/web/index.html")" = 200 ] || echec "page injoignable depuis l'hôte"
[ "$(curl -s -o /dev/null -w '%{http_code}' "$APP/static/lucterios.CORE/images/ok.png")" = 200 ] \
  || echec "images de l'interface non servies"
mdp="$(cat "$t/donnees/essai-comptabilite/motdepasse")"
connexion admin "$mdp" | grep -q '"data": *"OK"' || echec "mot de passe tiré refusé"
for essai in "admin admin" "intrus intrus-fictif"; do
  # shellcheck disable=SC2086
  if connexion $essai | grep -q '"data": *"OK"'; then echec "connexion $essai acceptée"; fi
done

c=copronome-essai-comptabilite-diacamma-1
[ "$(docker exec "$c" id -u)" = 10002 ] || echec "conteneur root"
[ -z "$(docker port "$c")" ] || echec "port publié"
joint() { # <réseau> <hôte> <port> : depuis un autre conteneur
  docker run --rm --network "$1" --entrypoint python "$LOCALE" -c \
    "import socket; socket.create_connection(('$2', $3), 5)" 2>/dev/null
}
joint copronome-essai-comptabilite 10.83.0.10 8123 || echec "témoin : voisin du même réseau"
if joint bridge 10.83.0.10 8123; then echec "joint depuis un autre réseau"; fi
joint bridge 1.1.1.1 443 || echec "témoin : pas de sortie Internet sur ce serveur"
if docker exec "$c" python -c "import socket; socket.create_connection(('1.1.1.1', 443), 5)" 2>/dev/null; then
  echec "sortie Internet ouverte"
fi

# Archive tronquée : refusée, l'essai en cours répond toujours.
head -c 1000 "$t/jeu.lbkf" >"$t/tronquee"
if route "charger-comptabilite remplacer" <"$t/tronquee"; then echec "archive tronquée acceptée"; fi
connexion admin "$mdp" | grep -q '"data": *"OK"' || echec "essai perdu après une archive refusée"

route "deployer-comptabilite arreter"
[ -z "$(docker ps -q --filter name=copronome-essai-comptabilite)" ] || echec "conteneur encore là"
route deployer-comptabilite
connexion admin "$mdp" | grep -q '"data": *"OK"' || echec "données perdues après l'arrêt"
echo "mémoire : $(docker stats --no-stream --format '{{.MemUsage}}' "$c")"
echo "OK essai de comptabilité"
