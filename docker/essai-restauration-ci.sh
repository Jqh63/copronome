#!/usr/bin/env bash
# CI : joue exploitation/essai-restauration.sh sur la sauvegarde laissée par
# essai-conteneurs.sh (COPRONOME_ESSAI_EXPORT), poste de la clé compris.
set -euo pipefail
cd "$(dirname "$0")/.."
export_=$1
outil=exploitation/essai-restauration.sh
echange="$export_/echange"
echec() { echo "ECHEC : $*" >&2; exit 1; }
rechiffrer() {
    for p in base.dump.age fichiers.tar.age; do
        age -d -i - "$echange/$p" <"$export_/cle" | age -R "$echange/destinataire.txt" -o "$echange/rechiffre-$p"
    done
}

$outil preparer "$export_/sauvegardes" "$echange"
if $outil jouer "$echange" 2>/dev/null; then echec "joué sans parties rechiffrées"; fi
rechiffrer
# Sur un vrai serveur (réseau du cluster présent) : refus, et rien d'effacé.
docker network create copronome-base >/dev/null
if $outil jouer "$echange" 2>/dev/null; then echec "accepté sur un vrai serveur"; fi
docker network inspect copronome-base >/dev/null || echec "réseau du serveur effacé"
[ -f "$echange/rechiffre-base.dump.age" ] || echec "échange effacé par un refus"
docker network rm copronome-base >/dev/null
# Partie rechiffrée tronquée : échec, et le ménage est fait quand même.
cp "$echange/rechiffre-base.dump.age" "$export_/bon"
head -c 300 "$export_/bon" >"$echange/rechiffre-base.dump.age"
if $outil jouer "$echange" 2>/dev/null; then echec "partie tronquée acceptée"; fi
if docker network inspect copronome-base >/dev/null 2>&1; then echec "ménage non fait après échec"; fi
cp "$export_/bon" "$echange/rechiffre-base.dump.age"

sortie=$($outil jouer "$echange") || echec "essai : $sortie"
echo "$sortie"
grep -q 'ESSAI REUSSI' <<<"$sortie" || echec "verdict absent"
grep -q 'copro.Copropriete : 1' <<<"$sortie" || echec "copropriété non restaurée"
[ ! -e "$echange" ] && [ ! -e "$echange.cle" ] || echec "échange ou clé jetable laissés"
if docker ps -a --format '{{.Names}}' | grep essairestaur; then echec "conteneurs laissés"; fi
echo "essai de restauration : OK"
