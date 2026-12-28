# KareDiag — Identification des disques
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
"""Lister, décrire et reconnaître les disques branchés."""

import json
import os
import re
import subprocess

from kdiag.commun import duree_lisible


def lister_blocs():
    """Liste les disques et partitions : [{"nom", "type", "taille", "parent", "affichage"}]."""
    entrees = []
    try:
        res = subprocess.run(
            ["lsblk", "-b", "-o", "NAME,TYPE,SIZE,ROTA,MODEL,SERIAL,MOUNTPOINT,FSTYPE", "--json"],
            capture_output=True, text=True, check=True
        )
        data = json.loads(res.stdout)

        def ajouter(noeud, parent=None):
            nom_bas = noeud.get("name", "")
            if not nom_bas:
                return
            nom = f"/dev/{nom_bas}"
            typ = noeud.get("type", "")
            taille = noeud.get("size")
            if isinstance(taille, int) and taille > 0:
                if taille >= 1024 ** 3:
                    taille_str = f"{taille / 1024**3:.2f} Go"
                else:
                    taille_str = f"{max(1, round(taille / 1024**2))} Mo"
            else:
                taille_str = "taille inconnue"
            if typ == "disk":
                rota = noeud.get("rota")
                type_disque = "SSD" if rota is False else "HDD" if rota is True else "Type inconnu"
                modele = (noeud.get("model") or "Modèle inconnu").strip()
                serial = (noeud.get("serial") or "S/N inconnu").strip()
                affichage = f"{nom} — {modele} ({type_disque}) [S/N: {serial}] — {taille_str}"
                entrees.append({"nom": nom, "type": "disk", "taille": taille, "parent": None, "affichage": affichage, "fstype": noeud.get("fstype")})
            elif typ == "part":
                point = noeud.get("mountpoint")
                suffixe = f" (montée : {point})" if point else ""
                affichage = f"{nom} — partition de {parent}{suffixe} — {taille_str}"
                entrees.append({"nom": nom, "type": "part", "taille": taille, "parent": parent, "affichage": affichage, "fstype": noeud.get("fstype")})
            for enfant in noeud.get("children", []) or []:
                ajouter(enfant, nom if typ == "disk" else parent)

        for disque in data.get("blockdevices", []):
            ajouter(disque)
    except Exception:
        pass
    return entrees


def description_peripherique(chemin, blocs=None):
    """Nom, modèle, numéro de série et taille : de quoi ne pas confondre
    deux disques avant une opération destructrice."""
    blocs = lister_blocs() if blocs is None else blocs
    par_nom = {b["nom"]: b for b in blocs}
    bloc = par_nom.get(chemin)
    if bloc is None:
        return chemin
    parent = par_nom.get(bloc.get("parent"))
    if parent is None:
        return bloc["affichage"]
    return f"{bloc['affichage']}\n    sur le disque {parent['affichage']}"


def serie_peripherique(chemin, blocs):
    """Numéro de série d'un disque d'après lister_blocs(), ou None."""
    for bloc in blocs:
        if bloc["nom"] == chemin:
            trouve = re.search(r"\[S/N: ([^\]]*)\]", bloc["affichage"])
            if trouve and trouve.group(1) not in ("", "S/N inconnu"):
                return trouve.group(1)
    return None


def identite_affichee(chemin, blocs):
    """Modèle, numéro de série et taille, sans le nom (sda, sdb...)."""
    for bloc in blocs:
        if bloc["nom"] == chemin:
            return bloc["affichage"].partition(" — ")[2] or None
    return None


def vitesse_usb(chemin_bloc, racine_sys="/sys"):
    """Vitesse négociée en Mbit/s d'un disque USB (480 = USB 2, 5000 et plus
    = USB 3), ou None s'il n'est pas en USB."""
    chemin = os.path.realpath(
        os.path.join(racine_sys, "class/block", os.path.basename(chemin_bloc)))
    racine = os.path.realpath(racine_sys)
    while chemin.startswith(racine + os.sep):
        # « speed » existe aussi ailleurs : idVendor confirme un appareil USB.
        if os.path.exists(os.path.join(chemin, "idVendor")):
            try:
                with open(os.path.join(chemin, "speed"), encoding="ascii") as f:
                    return int(float(f.read()))
            except (OSError, ValueError):
                return None
        chemin = os.path.dirname(chemin)
    return None


DEBIT_USB2 = 40 * 1000 * 1000  # octets par seconde, en pratique


def avertissement_usb2(chemins, taille):
    """Texte d'alerte si l'un des disques est limité par une liaison USB 2."""
    lents = [c for c in chemins if (vitesse_usb(c) or 5000) < 5000]
    if not lents:
        return ""
    texte = (f"⚠ {' et '.join(lents)} : liaison USB 2, copie limitée à environ "
             "40 Mo/s")
    if taille:
        texte += f", soit environ {duree_lisible(taille / DEBIT_USB2)} au total"
    return texte + (".\nVérifiez le port et le câble : en USB 3, c'est souvent "
                    "3 à 5 fois plus rapide.")


def disque_parent(chemin_bloc):
    try:
        res = subprocess.run(["lsblk", "-rno", "PKNAME", chemin_bloc], capture_output=True, text=True)
        nom = res.stdout.strip().splitlines()[0].strip() if res.stdout.strip() else ""
        return f"/dev/{nom}" if nom else None
    except Exception:
        return None


def fstype_de(chemin_bloc):
    """Type de système de fichiers d'un périphérique (ou None)."""
    try:
        res = subprocess.run(
            ["lsblk", "-rno", "FSTYPE", chemin_bloc],
            capture_output=True, text=True, timeout=15
        )
        for ligne in res.stdout.splitlines():
            if ligne.strip():
                return ligne.strip()
    except Exception:
        pass
    return None


# Contenus d'un disque entier qui ne sont PAS un système de fichiers
# montable : volumes chiffrés, grappes RAID/LVM, swap, ZFS...
FSTYPES_NON_MONTABLES = {
    "crypto_luks", "lvm2_member", "lvm1_member", "linux_raid_member",
    "isw_raid_member", "ddf_raid_member", "swap", "zfs_member", "bcache",
}


def cibles_montables(blocs):
    """Filtre pour la Zone 17 : les cibles montables uniquement.

    On garde les partitions (le système de fichiers y vit) et les disques
    entiers portant DIRECTEMENT un système de fichiers (clés USB sans
    table de partitions). Un disque à table de partitions classique
    (ex. /dev/sda) n'est PAS montable → exclu pour éviter l'erreur
    « superbloc erroné ». Un disque entier chiffré ou membre d'une grappe
    (LUKS, LVM, RAID...) est aussi exclu : le monter échouerait.
    """
    cibles = []
    for b in blocs:
        if b.get("type") == "part":
            cibles.append(b)
        elif b.get("type") == "disk" and b.get("fstype"):
            if b["fstype"].lower() not in FSTYPES_NON_MONTABLES:
                cibles.append(b)
    return cibles


def disques_branches(racine="/sys/block"):
    """Noms des disques présents (lecture de /sys : aucun accès disque)."""
    presents = set()
    for nom in os.listdir(racine):
        if nom.startswith(("loop", "ram", "zram", "dm-", "md", "sr", "fd")):
            continue
        try:
            with open(os.path.join(racine, nom, "size"), encoding="ascii") as f:
                if int(f.read()) > 0:  # 0 = lecteur de cartes vide
                    presents.add("/dev/" + nom)
        except (OSError, ValueError):
            continue
    return presents


def signature_disque(disque, racine="/sys/block"):
    """Identifiant propre à CE branchement du disque (None s'il est absent).
    Change dès qu'il est débranché, même s'il revient sous le même nom, et
    ne dépend pas d'un numéro de série, que certains adaptateurs n'ont pas."""
    dossier = os.path.join(racine, os.path.basename(disque))
    try:
        with open(os.path.join(dossier, "diskseq"), encoding="ascii") as f:
            return f.read().strip()
    except OSError:
        pass
    try:  # noyau antérieur à 5.15
        return str(os.stat(dossier).st_ino)
    except OSError:
        return None


class Reperage:
    """Retrouve un disque parce que l'utilisateur le débranche puis le
    rebranche. Logique seule, sans interface."""

    def __init__(self, presents, disques_interdits):
        self.avant = set(presents)
        self.interdits = set(disques_interdits)
        self.etape = "debrancher"
        self.trouve = None
        self.parti = None
        self.source_debranchee = False

    def observer(self, presents):
        presents = set(presents)
        partis = self.avant - presents
        nouveaux = presents - self.avant
        if len(partis) == 1:
            # Noté même si un autre disque apparaît au même instant : son
            # identité sera comparée à celle du disque trouvé.
            self.parti = next(iter(partis))
        if partis & self.interdits:
            self.etape = "erreur_source"
            self.source_debranchee = True
        elif self.etape == "erreur_source":
            # Disque à sauver rebranché (éventuellement sous un autre nom) :
            # la liste n'est plus fiable, on demande de recommencer.
            self.etape = "recommencer"
        elif self.etape in ("trouve", "recommencer"):
            pass
        elif len(partis) > 1:
            self.etape = "plusieurs"
        elif self.etape == "plusieurs":
            self.etape = "recommencer"
        elif len(nouveaux) == 1:
            # Rebranché, ou branché pour la première fois.
            self.trouve = nouveaux.pop()
            self.etape = "trouve"
        elif partis:
            self.etape = "rebrancher"
            self.avant = presents
        return self.etape
