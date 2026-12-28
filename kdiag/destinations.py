# KareDiag — Choix du disque de destination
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
"""Disques utilisables comme destination (Zones 3 et 17)."""

import contextlib
import json
import os
import re
import shutil
import subprocess
from datetime import datetime

from kdiag.commun import taille_humaine
from kdiag.securite import (
    disques_support_live, est_root, peripherique_de_sortie_findmnt,
    point_montage_de, points_montage_proteges
)
from kdiag.utilisateur import (
    nom_utilisateur_original, rendre_proprietaire, uid_proprietaire_original
)


FS_DESTINATION = {"ext2", "ext3", "ext4", "xfs", "btrfs", "f2fs", "ntfs",
                  "vfat", "exfat"}
TAILLE_MINI_DESTINATION = 1024 ** 3  # écarte les partitions EFI, récupération...

# Partitions propres aux clés de démarrage : données conservées par les
# sessions Live (Ubuntu, Zorin, Mint, Debian) et amorçage de Ventoy.
ETIQUETTES_CLE_LIVE = {"writable", "casper-rw", "home-rw", "persistence", "vtoyefi"}


def est_cle_de_demarrage(noeuds):
    """Vrai si ce disque est une clé d'installation ou Live Linux, même si
    le PC n'a pas démarré dessus (image ISO copiée, partition de session)."""
    return any(n.get("fstype") == "iso9660"
               or (n.get("label") or "").strip().lower() in ETIQUETTES_CLE_LIVE
               for n in noeuds)


def destinations_depuis_lsblk(donnees, disques_exclus, dev_perso=None, dossier_perso=None):
    """Destinations possibles d'après « lsblk -b --json » (fonction pure).

    Écarte le disque à sauver (disques_exclus) en entier, les volumes non
    inscriptibles ou trop petits, et le disque du système, dont seul le
    dossier personnel est proposé (en dernier).
    """
    externes, internes = [], []

    def points(noeud):
        return [p for p in (noeud.get("mountpoints") or [noeud.get("mountpoint")]) if p]

    def descendants(noeud):
        yield noeud
        for enfant in noeud.get("children") or []:
            yield from descendants(enfant)

    for disque in donnees.get("blockdevices", []):
        chemin_disque = disque.get("path") or "/dev/" + disque.get("name", "")
        if disque.get("type") != "disk" or chemin_disque in disques_exclus:
            continue
        noeuds = list(descendants(disque))
        systeme = bool(points_montage_proteges("\n".join(
            p.replace(" ", "\\x20") for n in noeuds for p in points(n))))
        if not systeme and est_cle_de_demarrage(noeuds):
            # Montrée, pour que l'utilisateur comprenne, mais inutilisable.
            externes.append({
                "dev": chemin_disque, "disque": chemin_disque, "fstype": None,
                "modele": (disque.get("model") or "Clé USB").strip(),
                "serie": (disque.get("serial") or "").strip(),
                "taille": disque.get("size") or 0, "etiquette": "",
                "usb": disque.get("tran") == "usb", "systeme": False,
                "point": None, "cle_live": True,
            })
            continue
        for noeud in noeuds:
            dev = noeud.get("path") or "/dev/" + noeud.get("name", "")
            if (noeud.get("fstype") not in FS_DESTINATION
                    or (noeud.get("size") or 0) < TAILLE_MINI_DESTINATION
                    or noeud.get("ro") in (True, "1")):
                continue
            if systeme and dev != dev_perso:
                continue
            montes = points(noeud)
            entree = {
                "dev": dev, "disque": chemin_disque, "fstype": noeud.get("fstype"),
                "modele": (disque.get("model") or "Disque").strip(),
                "serie": (disque.get("serial") or "").strip(),
                "taille": disque.get("size") or 0,
                "etiquette": (noeud.get("label") or "").strip(),
                "usb": disque.get("tran") == "usb",
                "systeme": systeme,
                "point": dossier_perso if systeme else (montes[0] if montes else None),
            }
            (internes if systeme else externes).append(entree)
    # Les clés de démarrage, inutilisables, passent après les vrais choix.
    externes.sort(key=lambda d: bool(d.get("cle_live")))
    return externes + internes


def lister_destinations(disques_exclus):
    """Destinations possibles, avec l'espace libre de celles déjà ouvertes."""
    dossier_perso = os.path.expanduser("~")
    dev_perso = None
    try:
        res = subprocess.run(
            ["findmnt", "-n", "-o", "SOURCE", "--target", dossier_perso],
            capture_output=True, text=True, timeout=15)
        dev_perso = peripherique_de_sortie_findmnt(res.stdout)
        # MOUNTPOINTS (util-linux >= 2.37) : tous les montages d'un volume.
        for colonne in ("MOUNTPOINTS", "MOUNTPOINT"):
            res = subprocess.run(
                ["lsblk", "-b", "--json", "-o",
                 f"NAME,PATH,TYPE,SIZE,MODEL,SERIAL,{colonne},FSTYPE,LABEL,RO,TRAN"],
                capture_output=True, text=True, timeout=30)
            if res.returncode == 0:
                break
        support = disques_support_live()
        destinations = destinations_depuis_lsblk(
            json.loads(res.stdout), set(disques_exclus) | (support or set()),
            dev_perso, dossier_perso)
        if support is None:
            # Session Live dont la clé n'a pas pu être identifiée : chaque
            # disque externe pourrait être cette clé.
            for d in destinations:
                d["doute_live"] = not d["systeme"]
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return []
    for d in destinations:
        d["libre"] = None
        d["lecture_seule"] = False
        if d["point"]:
            try:
                etat = os.statvfs(d["point"])
                d["libre"] = etat.f_bavail * etat.f_frsize
                d["lecture_seule"] = bool(etat.f_flag & os.ST_RDONLY)
            except OSError:
                pass
    return destinations


def nom_destination(d):
    """« TOSHIBA HDWD110, S/N Y8NNHG3FS » : pour les phrases de confirmation."""
    if d["systeme"]:
        return "ce PC (dossier personnel)"
    return d["modele"] + (f", S/N {d['serie']}" if d["serie"] else "")


def texte_destination(d):
    """Deux lignes : ce qu'on reconnaît, puis les détails."""
    if d["systeme"]:
        titre = "Ce PC — dossier personnel"
    else:
        titre = f"{d['modele']} — {taille_humaine(d['taille'])}" + (" (USB)" if d["usb"] else "")
    if d.get("cle_live"):
        etat = "clé de démarrage Linux : non utilisable ici"
    elif d.get("lecture_seule"):
        etat = "lecture seule : impossible d'y copier"
    elif d.get("libre") is not None:
        etat = f"{taille_humaine(d['libre'])} libres"
    else:
        etat = "pas encore ouvert : KareDiag l'ouvrira"
    details = [etat]
    if d["etiquette"] and not d["systeme"]:
        details.append(f"nom : {d['etiquette']}")
    if d["serie"] and not d["systeme"]:
        details.append(f"S/N {d['serie']}")
    return titre + "\n      " + "   •   ".join(details)


def dossier_date(point, prefixe):
    """Dossier du jour, encore inexistant ou vide, sur la destination."""
    base = os.path.join(point, f"{prefixe}_{datetime.now().strftime('%Y-%m-%d')}")
    chemin, indice = base, 2
    while os.path.lexists(chemin):
        try:
            if not os.listdir(chemin):
                break
        except OSError:
            pass
        chemin = f"{base}_{indice}"
        indice += 1
    return chemin


def ouvrir_disque(d):
    """Monte la destination et renvoie (point de montage, erreur).

    D'abord comme le ferait le gestionnaire de fichiers (udisks, au nom de
    l'utilisateur) ; à défaut, montage direct dans /media/<utilisateur>.
    """
    point = point_montage_de(d["dev"])
    if point:
        return point, None
    nom = nom_utilisateur_original()
    erreur = "udisksctl introuvable"
    if shutil.which("udisksctl"):
        commande = ["udisksctl", "mount", "-b", d["dev"]]
        if est_root():
            commande.append("--no-user-interaction")
            if nom and nom != "root" and shutil.which("runuser"):
                commande = ["runuser", "-u", nom, "--"] + commande
        res = subprocess.run(commande, capture_output=True, text=True, timeout=60)
        point = point_montage_de(d["dev"])
        if point:
            return point, None
        erreur = (res.stderr or res.stdout).strip()
    if not est_root() or not nom:
        return None, erreur
    cible = uid_proprietaire_original() or (0, 0)
    nom_dossier = re.sub(r"[^\w.-]", "_", d["etiquette"]) or os.path.basename(d["dev"])
    base = os.path.join("/media", nom, nom_dossier)
    point, indice = base, 1
    while os.path.ismount(point) or (os.path.isdir(point) and os.listdir(point)):
        point, indice = f"{base}{indice}", indice + 1
    os.makedirs(point, exist_ok=True)
    # nosuid,nodev comme udisks : un disque inconnu ne doit pas pouvoir
    # apporter un programme qui s'exécuterait en administrateur.
    options = "nosuid,nodev"
    if d["fstype"] in ("ntfs", "vfat", "exfat"):
        options += f",uid={cible[0]},gid={cible[1]}"
    res = subprocess.run(["mount", "-o", options, d["dev"], point], capture_output=True, text=True, timeout=60)
    if res.returncode != 0:
        with contextlib.suppress(OSError):
            os.rmdir(point)
        return None, (res.stderr or erreur).strip()
    return point, None


def creer_dossier_destination(chemin):
    """Crée le dossier du jour, au nom de l'utilisateur d'origine."""
    os.makedirs(chemin, exist_ok=True)
    rendre_proprietaire(chemin)


def demonter_orphelins(fichier="/proc/mounts"):
    """Retire de /media les montages d'un disque débranché : sinon l'ancien
    dossier, mort, resterait à côté du nouveau."""
    if not est_root():
        return
    try:
        with open(fichier, encoding="utf-8") as f:
            lignes = [ligne.split() for ligne in f]
    except OSError:
        return
    for champs in lignes:
        if (len(champs) > 1 and champs[0].startswith("/dev/")
                and champs[1].startswith(("/media/", "/run/media/"))
                and not os.path.exists(champs[0])):
            point = champs[1].replace("\\040", " ")
            subprocess.run(["umount", "-l", point], capture_output=True, text=True)
