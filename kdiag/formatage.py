# KareDiag — Formatage
# Copyright (C) 2026 oliveval17-max
# SPDX-License-Identifier: GPL-3.0-or-later
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <https://www.gnu.org/licenses/>.
"""Scripts et règles du formatage (Zone 7) : noms, formats, effacement."""

import re
import subprocess
import unicodedata


# Effacement des signatures d'un disque : d'abord celles des partitions
# (tant que leurs fichiers /dev/xxxN existent encore), puis celles du disque
# lui-même (table de partitions). Le code de retour est 0 seulement si
# TOUS les effacements ont réussi ; partprobe (relecture de la table) ne
# masque plus un échec de wipefs. Le disque est passé en argument ($1) :
# aucune citation de chemin à construire.
SCRIPT_EFFACER_SIGNATURES = r'''
D="$1"
rc=0
for p in "$D"?*; do
    [ -b "$p" ] || continue
    wipefs -a "$p" || rc=1
done
wipefs -a "$D" || rc=1
partprobe "$D" 2>/dev/null || true
exit $rc
'''

LONGUEUR_NOM_DISQUE = {"ext4": 16, "NTFS": 32, "exFAT": 11, "FAT32": 11}
FORMATS_DISQUE = ["ext4", "NTFS", "exFAT", "FAT32"]
AIDE_FORMATS = ("Quel format ? <b>exFAT</b> : iPhone, Mac et Windows (le plus polyvalent) · "
                "<b>NTFS</b> : Windows · <b>ext4</b> : Linux · <b>FAT32</b> : vieux appareils "
                "(fichiers de 4 Go maximum, trop peu pour une vidéo).")


def option_nom_exfat():
    """Option du nom de disque de mkfs.exfat : « -L » pour exfatprogs (actuel),
    « -n » pour l'ancien exfat-utils."""
    try:
        res = subprocess.run(["mkfs.exfat", "-V"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return "-L"
    return "-L" if "exfatprogs" in (res.stdout + res.stderr) else "-n"


def nettoyer_nom_disque(nom, format_choisi):
    """Nom accepté par le format choisi : lettres sans accent, chiffres,
    « _ » et « - ». Ne peut donc pas être interprété par le shell."""
    nom = unicodedata.normalize("NFKD", nom).encode("ascii", "ignore").decode()
    nom = re.sub(r"[^A-Za-z0-9_-]+", "_", nom.strip()).lstrip("-_")
    if format_choisi == "FAT32":
        nom = nom.upper()
    return nom[:LONGUEUR_NOM_DISQUE[format_choisi]].rstrip("-_") or "KAREDIAG"


def script_formatage(type_partition, commande_mkfs):
    """Script bash de formatage complet. Le disque est passé en argument ($1) :
    aucune citation de chemin à construire. type_partition et commande_mkfs
    viennent de la table des formats (constantes), jamais de la saisie."""
    return f"""set -e
DISQUE="$1"
for p in "$DISQUE"?*; do
    [ -b "$p" ] || continue
    wipefs -a "$p" || true
done
wipefs -a "$DISQUE"
partprobe "$DISQUE"
udevadm settle
parted -s "$DISQUE" mklabel gpt
parted -s "$DISQUE" mkpart "KareDiag" {type_partition} 1MiB 100%
udevadm settle
partprobe "$DISQUE"
part=""
essai=0
while [ $essai -lt 20 ]; do
    part=$(lsblk -rno NAME "$DISQUE" | sed -n '2p' || true)
    if [ -n "$part" ]; then
        break
    fi
    sleep 0.5
    essai=$((essai + 1))
done
[ -n "$part" ] || exit 3
{commande_mkfs}
sync
udevadm settle
"""
