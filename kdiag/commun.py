# KareDiag — Petites fonctions communes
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
"""Petites fonctions communes : durées, tailles, lecture de fichiers, texte des
journaux.
"""

import os
import re
import shutil


def priorite_basse():
    """Préfixe des travaux lourds : processeur et disque sont cédés en
    priorité au bureau (souris, clavier, navigateur...)."""
    prefixe = []
    if shutil.which("nice"):
        prefixe += ["nice", "-n", "19"]
    if shutil.which("ionice"):
        prefixe += ["ionice", "-c", "3"]
    return prefixe


MAX_LIGNES_PAR_AFFICHAGE = 200


def limiter_lignes(lignes, maximum=MAX_LIGNES_PAR_AFFICHAGE):
    """Garde les dernières lignes d'un lot, en signalant celles omises."""
    if len(lignes) <= maximum:
        return list(lignes)
    omises = len(lignes) - maximum
    return [f"... ({omises} lignes omises)"] + list(lignes[-maximum:])


def distro_detectee(chemin="/etc/os-release"):
    """Nom de la distribution linux détectée, lu depuis /etc/os-release
    (champ PRETTY_NAME, sinon NAME). Repli : « Linux » si non détectable."""
    try:
        with open(chemin, encoding="utf-8") as f:
            paires = {}
            for ligne in f:
                if "=" in ligne:
                    cle, valeur = ligne.split("=", 1)
                    paires[cle.strip()] = valeur.strip()
        nom = paires.get("PRETTY_NAME") or paires.get("NAME") or ""
        return nom.strip().strip('"') or "Linux"
    except Exception:
        return "Linux"


def est_session_live():
    """Détecte une session Live ISO (MX Linux, Zorin OS ou Mint sur clé USB...)
    via les répertoires de montage d'initramfs ou la ligne de commande noyau."""
    for marqueur in ("/run/live", "/run/casper", "/run/initramfs/live", "/run/miso"):
        if os.path.isdir(marqueur):
            return True
    if os.path.ismount("/live/boot-dev") or os.path.ismount("/live/linux"):
        return True  # antiX, MX Linux
    try:
        with open("/proc/cmdline", "r", encoding="utf-8") as f:
            cmdline = f.read().lower()
    except OSError:
        return False
    return "boot=live" in cmdline or "boot=casper" in cmdline


def lire_texte_fichier(chemin):
    try:
        with open(chemin, "r", encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return ""


def lire_entier_fichier(chemin, diviseur=1):
    try:
        return int(lire_texte_fichier(chemin)) / diviseur
    except (ValueError, OSError):
        return None


COULEUR_AVERTISSEMENT_JOURNAL = "#f5a623"  # orange : attire l'œil sans effrayer


def html_ligne_avertissement(message):
    """Ligne de journal en orange et en gras (l'échappement HTML protège
    contre un message contenant « < » ou « & »)."""
    texte = (message.replace("&", "&amp;").replace("<", "&lt;")
             .replace(">", "&gt;"))
    return (f'<span style="color:{COULEUR_AVERTISSEMENT_JOURNAL}; '
            f'font-weight:bold;">{texte}</span>')


def nettoyer_sortie_terminal(texte):
    """Retire les séquences d'écran des outils en mode texte (ddrescue,
    PhotoRec) : déplacement du curseur, couleurs, effacement. Dans un
    simple journal, elles s'affichent comme « [A[A » ou « [39;49m »."""
    texte = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", texte)
    texte = re.sub(r"\x1b[()][A-Za-z0-9]|\x1b[=>78]", "", texte)
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", texte)


def taille_humaine(nb_octets):
    """Taille lisible : 512110 -> '500.1 Ko', 2147483648 -> '2.0 Go'."""
    if nb_octets is None:
        return "?"
    nb = float(nb_octets)
    if nb < 1024:
        return f"{int(nb)} o"
    for unite in ("Ko", "Mo", "Go", "To"):
        nb /= 1024.0
        if nb < 1024 or unite == "To":
            return f"{nb:.1f} {unite}"


def duree_lisible(secondes):
    """3 h 05 min, 12 min 30 s, 45 s."""
    minutes, sec = divmod(max(0, int(secondes)), 60)
    heures, minutes = divmod(minutes, 60)
    if heures:
        return f"{heures} h {minutes:02d} min"
    if minutes:
        return f"{minutes} min {sec:02d} s"
    return f"{sec} s"
