# KareDiag — Protection des disques et démontage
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
"""Fonctions de sécurité : quel disque ne faut-il surtout pas effacer ?

Aucune interface ici (pas de PyQt5) : ce module se teste seul. En cas de
doute, chaque fonction répond de façon à faire REFUSER l'opération.
"""

import json
import os
import re
import stat
import subprocess
import time


def est_root():
    return os.geteuid() == 0


def prefixe_privilege():
    """Préfixe des commandes sensibles : vide si KareDiag tourne déjà en root."""
    return [] if est_root() else ["pkexec"]


def disques_de_sortie_lsblk(sortie):
    """Disques physiques (ou boucles) d'une sortie « lsblk -snr -o NAME,TYPE ».

    Avec -s, lsblk liste le périphérique puis TOUS ses ancêtres : partition,
    volume chiffré (crypt), volume LVM (lvm), disque (disk). Le parent
    direct ne suffit pas : un volume LVM ou LUKS a pour parent une
    partition, pas le disque."""
    disques = set()
    for ligne in sortie.splitlines():
        mots = ligne.split()
        if len(mots) >= 2 and mots[1] in ("disk", "loop"):
            disques.add("/dev/" + mots[0])
    return disques


def disques_sous_jacents(chemin_bloc):
    """Ensemble des disques sur lesquels repose un périphérique (vide si
    lsblk ne sait pas répondre, ou si le chemin n'est pas un périphérique)."""
    try:
        res = subprocess.run(
            ["lsblk", "-snr", "-o", "NAME,TYPE", chemin_bloc],
            capture_output=True, text=True, timeout=15)
    except Exception:
        return set()
    if res.returncode != 0:
        return set()
    return disques_de_sortie_lsblk(res.stdout)


def peripherique_de_sortie_findmnt(sortie):
    """Périphérique d'une sortie « findmnt -n -o SOURCE » : retire le suffixe
    « [/sous-volume] » de btrfs ; vide si la source n'est pas un /dev/."""
    ligne = (sortie.strip().splitlines() or [""])[0].strip()
    ligne = re.sub(r"\[.*\]$", "", ligne)
    return ligne if ligne.startswith("/dev/") else ""


def disques_du_chemin(chemin):
    """Disques qui portent un chemin : un périphérique (partition, volume
    LVM...), ou le système de fichiers qui contient un fichier ou un dossier
    (une image .img fait partie du disque sur lequel elle est stockée)."""
    try:
        if stat.S_ISBLK(os.stat(chemin).st_mode):
            return disques_sous_jacents(chemin)
        res = subprocess.run(
            ["findmnt", "-n", "-o", "SOURCE", "--target", os.path.realpath(chemin)],
            capture_output=True, text=True, timeout=15)
        if res.returncode != 0:
            return set()
        peripherique = peripherique_de_sortie_findmnt(res.stdout)
        return disques_sous_jacents(peripherique) if peripherique else set()
    except Exception:
        return set()


# Points de montage dont le disque ne doit jamais être effacé, formaté ni
# servir de destination de clonage : le système actif, et en session Live
# le support de démarrage (clé USB, DVD) et sa persistance.
POINTS_MONTAGE_PROTEGES = {
    "/", "/boot", "/boot/efi", "/home", "/usr", "/var", "/etc", "/opt",
}

PREFIXES_MONTAGE_LIVE = (
    "/cdrom", "/run/live", "/lib/live/mount", "/run/initramfs/live",
    "/live",  # antiX et MX Linux (/live/boot-dev)
)


def decoder_lsblk(mot):
    """Décode les \\xNN d'une sortie brute de lsblk. Chaque \\xNN est un OCTET :
    « é » arrive en deux morceaux (\\xc3\\xa9), à réunir avant de lire l'UTF-8."""
    return os.fsdecode(re.sub(rb"\\x([0-9a-fA-F]{2})",
                              lambda m: bytes([int(m.group(1), 16)]),
                              os.fsencode(mot)))


def liste_points_montage(sortie_lsblk):
    """Décode une sortie « lsblk -rno MOUNTPOINT(S) » en liste de chemins.

    En mode brut, lsblk écrit les espaces sous la forme \\x20 et sépare les
    montages multiples d'une même partition par la séquence \\x0a (et non
    par un vrai retour à la ligne) : « /\\x0a/home » désigne DEUX montages.
    """
    points = []
    for mot in sortie_lsblk.split():
        for morceau in mot.split("\\x0a"):
            point = decoder_lsblk(morceau)
            if point and point not in points:
                points.append(point)
    return points


def points_montage_proteges(sortie_lsblk):
    """Extrait d'une sortie « lsblk -rno MOUNTPOINT(S) » les points protégés."""
    trouves = []
    for point in liste_points_montage(sortie_lsblk):
        if not point.startswith("/"):
            continue
        point = os.path.normpath(point)
        protege = point in POINTS_MONTAGE_PROTEGES or any(
            point == pre or point.startswith(pre + "/")
            for pre in PREFIXES_MONTAGE_LIVE
        )
        if protege and point not in trouves:
            trouves.append(point)
    return trouves


def type_racine(fichier="/proc/self/mountinfo"):
    """Système de fichiers de « / », lu directement dans le noyau."""
    trouve = None
    try:
        with open(fichier, encoding="utf-8") as f:
            for ligne in f:
                avant, _, apres = ligne.partition(" - ")
                if avant.split()[4:5] == ["/"] and apres.split():
                    trouve = apres.split()[0]  # le dernier montage l'emporte
    except OSError:
        pass
    return trouve


def disques_support_live(racine_sys="/sys"):
    """Disques d'où tourne la session Live, quel que soit leur point de montage.

    En session Live, « / » est une superposition posée sur une image
    compressée, elle-même lue par un périphérique loop. Le noyau sait sur
    quel disque se trouve cette image : on ne dépend donc pas du chemin de
    montage, qui varie d'une distribution à l'autre.

    Ensemble vide hors session Live, ou si l'image est en mémoire. None si
    c'est INDÉTERMINABLE : l'appelant doit alors refuser d'effacer.
    """
    racine = type_racine()
    if racine is None:
        return None
    if racine not in ("overlay", "aufs", "squashfs", "erofs"):
        return set()
    try:
        res = subprocess.run(["losetup", "-l", "-J", "-O", "NAME,BACK-MAJ:MIN"],
                             capture_output=True, text=True, timeout=15)
        if res.returncode != 0:
            return None
        boucles = json.loads(res.stdout)["loopdevices"]
    except Exception:
        return None
    disques = set()
    doute = not boucles
    for boucle in boucles:
        numero = (boucle.get("back-maj:min") or "").strip()
        if not numero:
            doute = True
            continue
        chemin = os.path.join(racine_sys, "dev/block", numero)
        if not os.path.exists(chemin):
            # 0:NN = fichier en mémoire, pas un disque ; sinon, inexplicable.
            doute = doute or not numero.startswith("0:")
            continue
        porteurs = disques_sous_jacents(
            "/dev/" + os.path.basename(os.path.realpath(chemin)))
        doute = doute or not porteurs
        disques |= porteurs
    return None if doute else disques


def device_contient_systeme(chemin):
    """Vrai si le disque porte le système actif ou le support de démarrage.

    En cas de doute (lsblk inutilisable), renvoie vrai : mieux vaut refuser
    une opération destructrice que de risquer d'effacer le mauvais disque.
    """
    # MOUNTPOINTS (util-linux >= 2.37) liste tous les montages d'une
    # partition ; MOUNTPOINT est le repli pour les versions plus anciennes.
    for colonne in ("MOUNTPOINTS", "MOUNTPOINT"):
        try:
            res = subprocess.run(
                ["lsblk", "-rno", colonne, chemin],
                capture_output=True, text=True
            )
        except Exception:
            continue
        if res.returncode == 0:
            if points_montage_proteges(res.stdout):
                return True
            support = disques_support_live()
            if not support:
                return support is None  # indéterminable : on refuse
            disques = disques_du_chemin(chemin)
            return not disques or bool(support & disques)
    return True


def point_montage_de(chemin_bloc):
    """Renvoie le point de montage d'un périphérique bloc (ou None)."""
    try:
        res = subprocess.run(
            ["lsblk", "-rno", "MOUNTPOINT", chemin_bloc],
            capture_output=True, text=True, timeout=15
        )
        for point in liste_points_montage(res.stdout):
            if point != "[SWAP]":
                return point
    except Exception:
        pass
    return None


def points_montage_partition(chemin_part):
    """Liste tous les points de montage d'une partition ([SWAP] compris).

    Interroge MOUNTPOINTS (tous les montages, util-linux >= 2.37) avec
    repli sur MOUNTPOINT. L'option -d limite la réponse au périphérique
    lui-même : sans elle, un disque renverrait les montages de ses
    partitions. Renvoie None si lsblk est inutilisable.
    """
    for colonne in ("MOUNTPOINTS", "MOUNTPOINT"):
        try:
            res = subprocess.run(
                ["lsblk", "-drno", colonne, chemin_part],
                capture_output=True, text=True, timeout=30
            )
        except Exception:
            continue
        if res.returncode == 0:
            return liste_points_montage(res.stdout)
    return None


def demonter_chemin(chemin_part, log_fn=None):
    erreurs = []
    r = None
    for essai in range(3):
        r = subprocess.run(
            prefixe_privilege() + ["umount", chemin_part],
            capture_output=True, text=True
        )
        if r.returncode == 0:
            break
        if essai < 2:
            time.sleep(1)  # laisse finir une écriture ou une indexation en cours
    if r is None or r.returncode != 0:
        erreurs.append(f"umount {chemin_part} : " + (r.stderr.strip() if r else "échec"))
    elif log_fn:
        log_fn(f"{chemin_part} démonté")
    return erreurs


MAX_DEMONTAGES_PAR_PARTITION = 8


def demonter_destination(chemin, log_fn=None):
    """Démonte les partitions et désactive le swap du disque ou de la partition cible.

    Une partition peut être montée plusieurs fois (sous-volumes btrfs,
    montage manuel en double) : on démonte en boucle jusqu'à ce qu'il ne
    reste plus aucun montage. Renvoie la liste des erreurs (vide si tout
    est démonté proprement).
    """
    erreurs = []
    try:
        res = subprocess.run(
            ["lsblk", "-rno", "NAME", chemin],
            capture_output=True, text=True, timeout=30
        )
        for nom in res.stdout.split():
            chemin_part = f"/dev/{nom}"
            for _ in range(MAX_DEMONTAGES_PAR_PARTITION):
                points = points_montage_partition(chemin_part)
                if points is None:
                    erreurs.append(f"lsblk illisible pour {chemin_part}")
                    break
                if "[SWAP]" in points:
                    r = subprocess.run(
                        prefixe_privilege() + ["swapoff", chemin_part],
                        capture_output=True, text=True
                    )
                    if r.returncode != 0:
                        erreurs.append(f"swapoff {chemin_part} : {r.stderr.strip()}")
                    elif log_fn:
                        log_fn(f"Swap désactivé sur {chemin_part}")
                    break
                if not points:
                    break
                err = demonter_chemin(chemin_part, log_fn)
                if err:
                    erreurs.extend(err)
                    break
            else:
                erreurs.append(f"{chemin_part} reste monté après "
                               f"{MAX_DEMONTAGES_PAR_PARTITION} tentatives")
        subprocess.run(["udevadm", "settle"], capture_output=True, text=True, timeout=30)
    except Exception as e:
        erreurs.append(str(e))
    return erreurs


# Ouvre un périphérique en exclusivité, en lecture : le noyau refuse (EBUSY)
# si le disque ou l'une de ses partitions sert encore à quelque chose. Code de
# sortie : 0 = libre, 3 = occupé, 4 = vérification impossible.
SCRIPT_DESTINATION_LIBRE = """
import errno, os, sys, time
for essai in range(3):
    try:
        os.close(os.open(sys.argv[1], os.O_RDONLY | os.O_EXCL))
        sys.exit(0)
    except OSError as e:
        if e.errno != errno.EBUSY:
            print(e.strerror)
            sys.exit(4)
    time.sleep(1)
sys.exit(3)
"""


def destination_occupee(chemin):
    """None si le noyau confirme que la destination est libre, sinon la raison.

    lsblk n'affiche le montage d'un btrfs réparti sur plusieurs disques que
    sur l'un d'eux : les autres semblent libres alors qu'ils servent. Le
    noyau, lui, le sait. À appeler après démontage, juste avant d'écrire.
    """
    try:
        res = subprocess.run(
            prefixe_privilege() + ["python3", "-I", "-c", SCRIPT_DESTINATION_LIBRE, chemin],
            capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as e:
        return f"vérification impossible ({e})"
    if res.returncode == 0:
        return None
    if res.returncode == 3:
        return ("ce disque est encore utilisé par le système (volume réparti "
                "sur plusieurs disques : btrfs, RAID, LVM, ZFS..., ou disque "
                "chiffré ouvert)")
    raison = (res.stdout or res.stderr).strip()
    return f"vérification impossible ({raison or 'autorisation refusée'})"
