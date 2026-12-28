# KareDiag — Fichiers et identité de l'utilisateur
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
"""Agir au nom de l'utilisateur d'origine, même quand KareDiag tourne en root.

Les fichiers créés doivent lui appartenir, et un lien symbolique piégé ne doit
jamais être suivi avec les droits administrateur.
"""

import contextlib
import json
import os
import pwd
import shutil
import subprocess
import tempfile

from kdiag.securite import est_root


def uid_proprietaire_original():
    """(uid, gid) de l'utilisateur d'origine, avant l'élévation pkexec/sudo.

    Renvoie None si l'identifiant est absent ou inconnu (contexte de test,
    lancement direct en root...).
    """
    valeur = os.environ.get("PKEXEC_UID") or os.environ.get("SUDO_UID") or ""
    try:
        uid = int(valeur)
    except ValueError:
        return None
    try:
        return (uid, pwd.getpwuid(uid).pw_gid)
    except KeyError:
        return None


def rendre_proprietaire(chemin, log_fn=None):
    """Rend un fichier, un dossier (récursif) ou une liste de chemins à
    l'utilisateur d'origine.

    KareDiag et les outils qu'il lance tournent en root : tout ce qu'ils
    créent dans l'espace de l'utilisateur (sorties PhotoRec, journal
    ddrescue, images clonées, copies du sauvetage, exports divers) lui
    appartiendrait sinon, et il ne pourrait ni les lire, ni les déplacer,
    ni les supprimer. Sans effet si KareDiag ne tourne pas élevé ou si
    l'utilisateur d'origine est introuvable ; les échecs sont seulement
    journalisés (l'opération reste réussie).
    """
    if not est_root():
        return
    cible = uid_proprietaire_original()
    if cible is None:
        if log_fn:
            log_fn("Utilisateur d'origine inconnu (PKEXEC_UID absent) : "
                   "fichiers laissés en propriété de root.")
        return
    uid, gid = cible
    chemins = [chemin] if isinstance(chemin, str) else list(chemin)
    args = ["chown", "-R", f"{uid}:{gid}", "--"] + chemins
    try:
        resultat = subprocess.run(args, capture_output=True, text=True)
        if resultat.returncode == 0:
            if log_fn:
                log_fn(f"Fichiers rendus à l'utilisateur d'origine (uid {uid}).")
        elif log_fn:
            log_fn("chown a échoué : "
                   + (resultat.stderr.strip() or f"code retour {resultat.returncode}"))
    except OSError as e:
        if log_fn:
            log_fn(f"chown impossible : {e}")


@contextlib.contextmanager
def en_tant_qu_utilisateur_original():
    """Abandonne temporairement les droits root pour écrire chez l'utilisateur.

    KareDiag tourne en root (pkexec). Écrit en root dans le dossier
    personnel, un fichier suit les liens symboliques : un programme
    malveillant de l'utilisateur pourrait y placer un lien vers un fichier
    système, qui serait alors écrasé. Dans ce bloc, le processus agit avec
    l'identité de l'utilisateur d'origine : ses fichiers lui appartiennent
    dès leur création, et un lien piégé donne « Permission refusée ».

    Sans effet si KareDiag n'est pas root ou si l'utilisateur d'origine est
    inconnu (ou est root lui-même). Les droits root sont toujours restaurés
    en sortie, même en cas d'erreur.
    """
    cible = uid_proprietaire_original() if est_root() else None
    if cible is None or cible[0] == 0:
        yield
        return
    uid, gid = cible
    anciens_groupes = os.getgroups()
    try:
        os.initgroups(pwd.getpwuid(uid).pw_name, gid)
        os.setegid(gid)
        os.seteuid(uid)
    except BaseException:
        # Abandon incomplet : on revient à root, puis on signale l'échec.
        os.seteuid(0)
        os.setegid(0)
        os.setgroups(anciens_groupes)
        raise
    try:
        yield
    finally:
        os.seteuid(0)
        os.setegid(0)
        os.setgroups(anciens_groupes)


def dossier_cree_par_dialogue(chemin, instant_avant):
    """True si chemin est un dossier apparu depuis instant_avant — signature
    typique d'un dossier créé par le dialogue de sélection pendant qu'il
    était ouvert. Marge de 2 s pour la granularité des horodatages du
    système de fichiers ; un faux positif est sans conséquence (rendre à
    l'utilisateur un dossier qui lui appartient déjà)."""
    try:
        return os.path.isdir(chemin) and os.stat(chemin).st_ctime >= instant_avant - 2
    except OSError:
        return False


def nom_utilisateur_original():
    cible = uid_proprietaire_original()
    try:
        return pwd.getpwuid(cible[0] if cible else os.getuid()).pw_name
    except KeyError:
        return None


def ouvrir_dossier_utilisateur(chemin):
    """Ouvre un dossier dans le gestionnaire de fichiers de l'utilisateur,
    jamais en administrateur. Renvoie faux si ce n'est pas possible."""
    if not shutil.which("xdg-open"):
        return False
    commande = ["xdg-open", chemin]
    if est_root():
        cible = uid_proprietaire_original()
        nom = nom_utilisateur_original()
        if not cible or not nom or nom == "root" or not shutil.which("runuser"):
            return False
        environnement = [f"{v}={os.environ[v]}" for v in
                         ("DISPLAY", "XAUTHORITY", "WAYLAND_DISPLAY") if os.environ.get(v)]
        session = f"/run/user/{cible[0]}"
        environnement += [f"XDG_RUNTIME_DIR={session}",
                          f"DBUS_SESSION_BUS_ADDRESS=unix:path={session}/bus",
                          f"HOME={pwd.getpwuid(cible[0]).pw_dir}"]
        commande = ["runuser", "-u", nom, "--", "env"] + environnement + commande
    try:
        subprocess.Popen(commande, start_new_session=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError:
        return False


def disques_dans_media(racines=None):
    """Points de montage des disques branchés (/media/<nom>/..., /run/media)."""
    if racines is None:
        nom = nom_utilisateur_original()
        racines = [os.path.join(r, nom) for r in ("/media", "/run/media")] if nom else []
    points = []
    for racine in racines:
        try:
            points += [os.path.join(racine, n) for n in sorted(os.listdir(racine))
                       if os.path.ismount(os.path.join(racine, n))]
        except OSError:
            continue
    return points


def bureau_utilisateur():
    """Chemin du bureau de l'utilisateur (Desktop ou Bureau), sinon HOME."""
    return os.path.expanduser(
        next((p for p in ["~/Desktop", "~/Bureau"]
              if os.path.isdir(os.path.expanduser(p))), "~")
    )


HISTORY_DIR = os.path.expanduser("~/.karediag")


def ecrire_json_atomique(chemin, donnees):
    """Écrit un fichier JSON sans jamais le laisser à moitié écrit.

    On écrit d'abord dans un fichier temporaire du même dossier, puis on
    le renomme d'un coup : une coupure de courant ou un plantage pendant
    l'écriture laisse l'ancien fichier intact au lieu de le corrompre.
    """
    dossier = os.path.dirname(chemin) or "."
    fd, tmp = tempfile.mkstemp(dir=dossier, prefix=".tmp_", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(donnees, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, chemin)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def rendre_dossier_historique_a_utilisateur():
    """Rend à l'utilisateur ~/.karediag s'il appartient à root.

    Les versions précédentes créaient ce dossier en root : l'utilisateur
    ne pouvait plus y écrire hors élévation. Le parcours se fait par
    descripteurs de fichiers, sans jamais suivre un lien symbolique :
    un lien piégé est changé lui-même, jamais sa cible.
    """
    cible = uid_proprietaire_original() if est_root() else None
    if cible is None or cible[0] == 0:
        return
    uid, gid = cible
    try:
        for _, _, _, fd_dossier in os.fwalk(HISTORY_DIR, follow_symlinks=False):
            if os.fstat(fd_dossier).st_uid == 0:
                os.chown(fd_dossier, uid, gid)
            for nom in os.listdir(fd_dossier):
                try:
                    if os.stat(nom, dir_fd=fd_dossier,
                               follow_symlinks=False).st_uid == 0:
                        os.chown(nom, uid, gid, dir_fd=fd_dossier,
                                 follow_symlinks=False)
                except OSError:
                    pass
    except OSError:
        pass
