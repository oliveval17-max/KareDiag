#!/usr/bin/env python3
# KareDiag — Maintenance et diagnostic système pour Linux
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

import sys
import re
import ast
import contextlib
import errno
import subprocess
import json
import os
import shlex
import stat
import shutil
import glob
import getpass
import hashlib
import mmap
import tempfile
import traceback
import unicodedata
import pwd
import time
import queue
from datetime import datetime
from html import escape
from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QGroupBox, QLabel, QLineEdit, QPushButton, QComboBox, QMessageBox,
    QTextEdit, QDialog, QFileDialog, QStackedWidget, QSizePolicy,
    QProgressBar, QTableWidget, QTableWidgetItem, QHeaderView,
    QAbstractItemView, QScrollArea, QFrame, QCheckBox, QTextBrowser,
    QInputDialog, QListWidget, QListWidgetItem
)
from PyQt5.QtCore import (Qt, QTimer, QProcess, QPoint, QObject, QThread,
                          QEvent, QEventLoop, QTranslator, QUrl)
from PyQt5.QtGui import (QColor, QBrush, QIcon, QPixmap, QPainter, QPen,
                         QFont, QPainterPath, QTextCursor)

NOM_APPLICATION = "KareDiag"
VERSION_APPLICATION = "8.8.11"


# ============================================================
# KareDiag - Travaux en arrière-plan
# Une commande longue lancée dans le fil de l'interface fige la fenêtre :
# elle est exécutée dans un fil séparé pendant que Qt continue de vivre.
# Règle absolue : aucun objet graphique n'est touché depuis un autre fil.
# ============================================================
class FilDeFond(QThread):
    """Exécute une fonction sans interface dans un fil séparé."""

    actifs = set()  # un QThread détruit pendant son exécution fait planter Qt

    def __init__(self, fonction):
        super().__init__()
        self.fonction = fonction
        self.resultat = None
        self.erreur = None
        self.finished.connect(self.oublier)
        FilDeFond.actifs.add(self)

    def run(self):
        try:
            self.resultat = self.fonction()
        except BaseException as e:  # relancée dans le fil de l'interface
            self.erreur = e

    def oublier(self):
        self.wait()  # « finished » est émis juste avant la vraie fin du fil
        FilDeFond.actifs.discard(self)

    @classmethod
    def attendre_tous(cls):
        """À la fermeture de KareDiag : laisse finir les mesures en cours."""
        for fil in list(cls.actifs):
            fil.wait(12000)


class FiltreEntrees(QObject):
    """Ignore clics, touches et fermeture pendant une opération à ne pas
    interrompre (formatage...). La fenêtre reste dessinée et déplaçable.
    Une boîte de dialogue ouverte entre-temps reste utilisable."""

    BLOQUES = frozenset((
        QEvent.MouseButtonPress, QEvent.MouseButtonRelease,
        QEvent.MouseButtonDblClick, QEvent.KeyPress, QEvent.KeyRelease,
        QEvent.Shortcut, QEvent.ShortcutOverride, QEvent.Wheel,
        QEvent.ContextMenu, QEvent.TouchBegin, QEvent.TouchEnd, QEvent.Close,
    ))

    def __init__(self):
        super().__init__()
        self.modale = QApplication.activeModalWidget()

    def eventFilter(self, objet, evenement):
        if (evenement.type() in self.BLOQUES
                and QApplication.activeModalWidget() is self.modale):
            evenement.ignore()
            return True
        return False


def en_arriere_plan(fonction, *args, log_fn=None, bloquer=True, **kwargs):
    """Exécute fonction(*args) dans un fil séparé et renvoie son résultat.

    L'appelant attend, mais l'interface reste vivante. Avec bloquer=True
    (par défaut), les clics et la fermeture sont ignorés pendant l'attente.
    log_fn, si fourni, est transmis à la fonction par une file : les
    messages sont affichés depuis le fil de l'interface.
    """
    app = QApplication.instance()
    if app is None or QThread.currentThread() != app.thread():
        if log_fn is not None:
            kwargs["log_fn"] = log_fn
        return fonction(*args, **kwargs)

    messages = queue.SimpleQueue()

    def vider_messages():
        while not messages.empty():
            log_fn(messages.get())

    if log_fn is not None:
        kwargs["log_fn"] = messages.put
    fil = FilDeFond(lambda: fonction(*args, **kwargs))
    boucle = QEventLoop()
    fil.finished.connect(boucle.quit)
    releve = QTimer()
    if log_fn is not None:
        releve.timeout.connect(vider_messages)
        releve.start(100)
    filtre = None
    if bloquer:
        filtre = FiltreEntrees()
        app.installEventFilter(filtre)
        QApplication.setOverrideCursor(Qt.BusyCursor)
    try:
        fil.start()
        boucle.exec_()
        fil.wait()
    finally:
        releve.stop()
        if filtre is not None:
            app.removeEventFilter(filtre)
            QApplication.restoreOverrideCursor()
    if log_fn is not None:
        vider_messages()
    if fil.erreur is not None:
        raise fil.erreur
    return fil.resultat


def executer_commande(*args, **kwargs):
    """subprocess.run sans figer la fenêtre (mêmes paramètres et résultat)."""
    return en_arriere_plan(subprocess.run, *args, **kwargs)


class BoutonsEnFrancais(QTranslator):
    """Traduit les boutons standard de Qt (« Yes », « Cancel »...) sans
    dépendre du paquet de traductions de Qt, souvent absent."""

    TEXTES = {
        "&Yes": "&Oui", "Yes": "Oui", "&No": "&Non", "No": "Non",
        "Cancel": "Annuler", "&Cancel": "&Annuler", "Close": "Fermer",
        "&Close": "&Fermer", "Save": "Enregistrer", "&Save": "&Enregistrer",
        "Open": "Ouvrir", "&Open": "&Ouvrir",
        # Fenêtre de choix d'un dossier ou d'un fichier.
        "&Choose": "&Choisir", "Look in:": "Regarder dans :",
        "Directory:": "Dossier :", "File &name:": "&Nom du fichier :",
        "Files of type:": "Type :", "Directories": "Dossiers",
        "Name": "Nom", "Size": "Taille", "Date Modified": "Modifié le",
        "Folder": "Dossier", "File Folder": "Dossier", "Computer": "Ordinateur",
        "My Computer": "Ordinateur", "Back": "Précédent", "Forward": "Suivant",
        "Parent Directory": "Dossier parent", "List View": "Liste",
        "Detail View": "Détails", "Create New Folder": "Créer un dossier",
        "New Folder": "Nouveau dossier", "&New Folder": "&Nouveau dossier",
        "&Rename": "&Renommer", "&Delete": "&Supprimer",
        "Show &hidden files": "Afficher les fichiers &cachés",
    }

    def isEmpty(self):
        return False

    def translate(self, contexte, texte, precision=None, n=-1):
        return self.TEXTES.get(texte)


def priorite_basse():
    """Préfixe des travaux lourds : processeur et disque sont cédés en
    priorité au bureau (souris, clavier, navigateur...)."""
    prefixe = []
    if shutil.which("nice"):
        prefixe += ["nice", "-n", "19"]
    if shutil.which("ionice"):
        prefixe += ["ionice", "-c", "3"]
    return prefixe


MAX_LIGNES_JOURNAL = 5000
MAX_LIGNES_PAR_AFFICHAGE = 200


def limiter_lignes(lignes, maximum=MAX_LIGNES_PAR_AFFICHAGE):
    """Garde les dernières lignes d'un lot, en signalant celles omises."""
    if len(lignes) <= maximum:
        return list(lignes)
    omises = len(lignes) - maximum
    return [f"... ({omises} lignes omises)"] + list(lignes[-maximum:])


def elaguer_journal(zone_texte):
    """Retire d'un seul coup les plus vieilles lignes d'un journal trop long.

    setMaximumBlockCount ferait la même chose ligne par ligne, mais coûte
    environ 3 ms par ajout sur 5000 lignes : il ralentirait l'affichage.
    """
    trop = zone_texte.document().blockCount() - MAX_LIGNES_JOURNAL
    if trop < MAX_LIGNES_JOURNAL // 5:
        return
    curseur = QTextCursor(zone_texte.document())
    curseur.movePosition(QTextCursor.NextBlock, QTextCursor.KeepAnchor, trop)
    curseur.removeSelectedText()


class TamponJournal(QObject):
    """Regroupe les lignes d'un outil bavard (PhotoRec, ddrescue) et les
    affiche au plus trois fois par seconde."""

    def __init__(self, parent, log_fn):
        super().__init__(parent)
        self.fenetre = parent
        self.log_fn = log_fn
        self.lignes = []
        self.minuteur = QTimer(self)
        self.minuteur.setSingleShot(True)
        self.minuteur.timeout.connect(self.vider)

    def ajouter(self, texte):
        self.lignes += [ligne.strip() for ligne in re.split(r"[\r\n\b]+", texte)
                        if ligne.strip()]
        if self.lignes and not self.minuteur.isActive():
            self.minuteur.start(330)

    def vider(self):
        self.minuteur.stop()
        lignes, self.lignes = self.lignes, []
        for ligne in limiter_lignes(lignes):
            self.log_fn(ligne)
        elaguer_journal(self.fenetre.log_text)


# ============================================================
# KareDiag - Gestion des privilèges
# Authentification unique : l'application est élevée en root
# une seule fois au lancement (via PolicyKit), comme GParted.
# ============================================================
def est_root():
    return os.geteuid() == 0


def prefixe_privilege():
    """Préfixe des commandes sensibles : vide si KareDiag tourne déjà en root."""
    return [] if est_root() else ["pkexec"]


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


CATEGORIES_RECUPERATION = (
    ("photos", {"jpg", "jpeg", "png", "gif", "bmp", "tif", "tiff", "heic", "webp", "raw",
                "cr2", "cr3", "nef", "arw", "dng", "orf", "rw2", "psd"}),
    ("vidéos", {"mp4", "mov", "avi", "mkv", "mts", "m2ts", "3gp", "wmv", "mpg", "mpeg",
                "m4v", "webm", "flv"}),
    ("musiques", {"mp3", "flac", "wav", "m4a", "ogg", "wma", "aac", "opus", "aiff"}),
    ("documents", {"pdf", "doc", "docx", "odt", "xls", "xlsx", "ods", "ppt", "pptx", "odp",
                   "txt", "rtf", "csv", "epub"}),
)


def bilan_recuperation(dossiers):
    """Compte les fichiers récupérés par grande famille : {famille: nombre}."""
    bilan = {nom: 0 for nom, _ in CATEGORIES_RECUPERATION}
    bilan["autres"] = 0
    for dossier in dossiers:
        for _, _, fichiers in os.walk(dossier):
            for nom_fichier in fichiers:
                if nom_fichier == "report.xml":  # journal de PhotoRec, pas un fichier sauvé
                    continue
                extension = nom_fichier.rpartition(".")[2].lower()
                famille = next((nom for nom, extensions in CATEGORIES_RECUPERATION
                                if extension in extensions), "autres")
                bilan[famille] += 1
    return bilan


def texte_bilan_recuperation(bilan):
    """« 2 104 photos • 812 documents • 496 autres » (familles vides omises)."""
    return " • ".join(f"{nombre:,} {famille if nombre > 1 else famille[:-1]}".replace(",", " ")
                      for famille, nombre in bilan.items() if nombre)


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


def choisir_dossier(parent, titre, dossier_initial, log_fn=None):
    """Ouvre un dialogue de choix de dossier et renvoie le chemin choisi.

    KareDiag tournant en root, un dossier créé depuis le dialogue lui
    appartiendrait : si le dossier choisi est apparu pendant le dialogue,
    il est rendu à l'utilisateur d'origine. Les dossiers préexistants ne
    sont jamais touchés.
    """
    instant_avant = time.time()
    dialogue = QFileDialog(parent, titre, dossier_initial)
    dialogue.setFileMode(QFileDialog.Directory)
    dialogue.setOptions(QFileDialog.ShowDirsOnly | QFileDialog.DontUseNativeDialog)
    # Raccourcis : dossier personnel et disques branchés, introuvables sinon
    # depuis le dossier personnel.
    raccourcis = [os.path.expanduser("~")] + disques_dans_media()
    dialogue.setSidebarUrls([QUrl.fromLocalFile(c) for c in raccourcis])
    dossier = ""
    if dialogue.exec_() == QFileDialog.Accepted and dialogue.selectedFiles():
        dossier = dialogue.selectedFiles()[0]
    if dossier and dossier_cree_par_dialogue(dossier, instant_avant):
        rendre_proprietaire(dossier, log_fn=log_fn)
    return dossier


def elever_application():
    """Une seule demande PolicyKit au lancement : relance KareDiag en root.

    Renvoie le code retour de l'instance élevée (0 si fermée normalement).
    """
    script = os.path.abspath(__file__)
    env_args = [
        f"{var}={os.environ[var]}" for var in (
            "DISPLAY", "XAUTHORITY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR",
            "XDG_SESSION_TYPE", "DBUS_SESSION_BUS_ADDRESS", "HOME", "LANG",
        ) if var in os.environ
    ]
    try:
        return subprocess.run(
            ["pkexec", "env"] + env_args + [sys.executable, script]
        ).returncode
    except Exception:
        # pkexec absent ou impossible à lancer : même cas qu'un refus.
        return CODE_PKEXEC_NON_AUTORISE


# Codes de pkexec quand l'élévation n'a pas eu lieu : 126 = fenêtre
# d'authentification fermée ou refusée, 127 = autorisation impossible.
CODE_PKEXEC_NON_AUTORISE = 126
CODES_PKEXEC_ELEVATION_REFUSEE = (126, 127)


def elevation_refusee(code):
    """Faut-il ouvrir KareDiag en mode restreint après la tentative
    d'élévation ? Oui seulement si pkexec n'a pas pu élever (refus,
    fenêtre fermée). Tout autre code non nul vient de l'instance
    administrateur elle-même (plantage, erreur fatale déjà affichée) :
    on ne rouvre alors pas une seconde fenêtre par-dessus."""
    return code in CODES_PKEXEC_ELEVATION_REFUSEE


def bureau_utilisateur():
    """Chemin du bureau de l'utilisateur (Desktop ou Bureau), sinon HOME."""
    return os.path.expanduser(
        next((p for p in ["~/Desktop", "~/Bureau"]
              if os.path.isdir(os.path.expanduser(p))), "~")
    )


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


class RapportWindow(QDialog):
    """Fenêtre dédiée pour afficher les rapports SMART au format texte"""
    def __init__(self, titre, contenu_texte):
        super().__init__(parent=None)
        self.setWindowTitle(titre)
        self.resize(750, 600)

        layout = QVBoxLayout(self)

        self.text_edit = QTextEdit()
        self.text_edit.setReadOnly(True)
        self.text_edit.setPlainText(contenu_texte)
        self.text_edit.setStyleSheet("""
            background-color: #121417;
            color: #98c379;
            font-family: monospace;
            font-size: 12px;
            border: 1px solid #3e4451;
            border-radius: 4px;
        """)

        layout.addWidget(self.text_edit)

        btn_layout = QHBoxLayout()
        self.btn_save = QPushButton("Enregistrer en .txt")
        self.btn_save.clicked.connect(self.sauvegarder_fichier)
        self.btn_close = QPushButton("Fermer")
        self.btn_close.clicked.connect(self.close)

        btn_layout.addWidget(self.btn_save)
        btn_layout.addWidget(self.btn_close)
        layout.addLayout(btn_layout)

        self.contenu = contenu_texte

    def sauvegarder_fichier(self):
        try:
            chemin = os.path.join(
                bureau_utilisateur(),
                f"rapport_karediag_smart_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
            )
            with open(chemin, "w", encoding="utf-8") as f:
                f.write(self.contenu)
            rendre_proprietaire(chemin)
            QMessageBox.information(self, "Succès", f"Rapport enregistré sur le bureau :\n{chemin}")
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Impossible d'enregistrer :\n{e}")


class KComprendreSmartWindow(QDialog):
    """Zone 5 : verdict en clair, lexique et copie pour une IA."""

    def __init__(self, parent, disque, donnees, rapport):
        super().__init__(parent)
        self.setWindowTitle(f"KareDiag - Comprendre le rapport SMART - {disque}")
        self.resize(760, 680)
        self.setStyleSheet(STYLE_DIALOGUE + """
            QTextBrowser { background-color: #121417; border: 1px solid #3e4451;
                           border-radius: 4px; }
        """)
        self.donnees = donnees
        self.rapport = rapport
        analyse = analyser_sante_smart(donnees)
        self.analyse = analyse
        couleur, titre, conseil = VERDICTS_SMART[analyse["verdict"]]
        layout = QVBoxLayout(self)
        modele = donnees.get("model_name") or donnees.get("model_family") or disque
        entete = QLabel(f"{disque} — {modele}")
        entete.setStyleSheet("color: #7f848e;")
        layout.addWidget(entete)
        self.lbl_verdict = QLabel(titre_verdict_affiche(titre))
        self.lbl_verdict.setStyleSheet(
            f"color: {couleur}; font-size: 20px; font-weight: bold;")
        layout.addWidget(self.lbl_verdict)
        lbl_conseil = QLabel(conseil)
        lbl_conseil.setWordWrap(True)
        lbl_conseil.setStyleSheet(f"color: {couleur}; font-size: 13px;")
        layout.addWidget(lbl_conseil)
        self.lexique = QTextBrowser()
        self.lexique.setHtml(html_comprendre_smart(analyse))
        layout.addWidget(self.lexique)
        note = QLabel("KareDiag lit ce que le disque déclare de lui-même. Un disque peut "
                      "aussi lâcher sans aucun signe avant-coureur.")
        note.setWordWrap(True)
        note.setStyleSheet("color: #7f848e; font-size: 11px;")
        layout.addWidget(note)
        rangee = QHBoxLayout()
        self.btn_ia = QPushButton("Copier pour une IA")
        self.btn_ia.setToolTip("Copie le rapport complet, numéro de série masqué, avec une "
                               "consigne prête à coller dans l'IA de votre choix.")
        self.btn_ia.clicked.connect(self.copier_pour_ia)
        self.btn_enregistrer = QPushButton("Enregistrer pour une IA (.txt)")
        self.btn_enregistrer.clicked.connect(self.enregistrer_pour_ia)
        self.btn_complet = QPushButton("Rapport complet")
        self.btn_complet.clicked.connect(
            lambda: RapportWindow(f"Rapport Général SMART - {disque}", rapport).exec_())
        fermer = QPushButton("Fermer")
        fermer.clicked.connect(self.close)
        for bouton in (self.btn_ia, self.btn_enregistrer, self.btn_complet, fermer):
            rangee.addWidget(bouton)
        layout.addLayout(rangee)

    def texte_ia(self):
        return texte_pour_ia(self.rapport, self.donnees)

    def copier_pour_ia(self):
        QApplication.clipboard().setText(self.texte_ia())
        QMessageBox.information(
            self, "Copié",
            "Le rapport est copié, numéro de série masqué.\n\n"
            "Collez-le (Ctrl+V) dans l'IA de votre choix AVANT de fermer KareDiag.\n"
            "Si rien ne se colle, utilisez « Enregistrer pour une IA (.txt) ».\n\n"
            "⚠ Une IA peut se tromper. En cas de doute, protégez d'abord vos données.")

    def enregistrer_pour_ia(self):
        try:
            chemin = os.path.join(
                bureau_utilisateur(),
                f"smart_pour_ia_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt")
            with open(chemin, "w", encoding="utf-8") as f:
                f.write(self.texte_ia())
            rendre_proprietaire(chemin)
            QMessageBox.information(
                self, "Enregistré",
                f"Fichier enregistré (numéro de série masqué) :\n{chemin}\n\n"
                "Ouvrez-le, copiez tout son contenu et collez-le dans l'IA de votre choix.")
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Impossible d'enregistrer :\n{e}")


class KPVWindow(QDialog):
    """KareDiag - Périphériques : tests USB, réseau et périphériques d'entrée.
    Tous les tests sont lisibles sans privilèges : aucun root requis."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("KareDiag - Tests des périphériques (Zone 8)")
        self.resize(720, 620)
        self.setMinimumSize(650, 550)

        self.setStyleSheet("""
            QDialog { background-color: #181a1f; }
            QGroupBox {
                color: #00bcd4;
                font-weight: bold;
                font-size: 13px;
                border: 2px solid #3e4451;
                border-radius: 8px;
                margin-top: 12px;
                background-color: rgba(33, 37, 43, 210);
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 12px;
                padding: 0 5px;
            }
            QPushButton {
                background-color: #2188ff;
                color: white;
                border-radius: 4px;
                padding: 6px 12px;
                font-weight: bold;
                border: none;
            }
            QPushButton:hover { background-color: #006fe6; }
            QPushButton:disabled { background-color: #3b4252; color: #606b7d; }
            QLabel { color: #abb2bf; font-size: 12px; }
        """)

        layout = QVBoxLayout(self)

        titre = QLabel("KareDiag - Tests de validation matérielle")
        titre.setStyleSheet("font-size: 14px; font-weight: bold; color: #00bcd4;")
        titre.setAlignment(Qt.AlignCenter)
        layout.addWidget(titre)

        # Voyants d'état
        indicators_frame = QGroupBox(" État des modules de test ")
        grid = QGridLayout(indicators_frame)

        self.voyant_usb = self.creer_voyant()
        self.voyant_net = self.creer_voyant()
        self.voyant_input = self.creer_voyant()

        grid.addWidget(self.voyant_usb, 0, 0)
        grid.addWidget(QLabel("Périphériques USB (bus & périphériques)"), 0, 1)
        grid.addWidget(self.voyant_net, 1, 0)
        grid.addWidget(QLabel("Interfaces réseau & connectivité Internet"), 1, 1)
        grid.addWidget(self.voyant_input, 2, 0)
        grid.addWidget(QLabel("Périphériques d'entrée (claviers, souris, événements)"), 2, 1)
        layout.addWidget(indicators_frame)

        # Boutons
        btn_frame = QHBoxLayout()
        self.run_btn = QPushButton("▶ Lancer les tests")
        self.run_btn.clicked.connect(self.run_all_tests)
        self.save_btn = QPushButton("Exporter le rapport (JSON)")
        self.save_btn.setEnabled(False)
        self.save_btn.clicked.connect(self.save_report)

        btn_frame.addWidget(self.run_btn)
        btn_frame.addWidget(self.save_btn)
        layout.addLayout(btn_frame)

        # Journal
        log_frame = QGroupBox(" Journal des opérations et détails ")
        log_layout = QVBoxLayout(log_frame)
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setStyleSheet("""
            background-color: #1e1e1e;
            color: #00ff00;
            font-family: monospace;
            font-size: 10px;
            border: 1px solid #3e4451;
            border-radius: 4px;
        """)
        log_layout.addWidget(self.log_text)
        layout.addWidget(log_frame)

        self.last_report = None

    def creer_voyant(self):
        voyant = QLabel()
        voyant.setFixedSize(18, 18)
        voyant.setStyleSheet("background-color: #606b7d; border-radius: 9px;")
        return voyant

    def set_voyant(self, voyant, couleur):
        voyant.setStyleSheet(f"background-color: {couleur}; border-radius: 9px;")

    def log(self, message):
        self.log_text.append(message)

    def run_cmd(self, command, timeout=15):
        try:
            result = executer_commande(command, capture_output=True, text=True, timeout=timeout)
            return {"success": result.returncode == 0,
                    "output": result.stdout.strip() or result.stderr.strip()}
        except Exception as e:
            return {"success": False, "output": str(e)}

    def run_all_tests(self):
        self.log_text.clear()
        self.log(f"=== Début des tests KareDiag - {datetime.now().strftime('%d/%m/%Y %H:%M:%S')} ===")

        self.set_voyant(self.voyant_usb, "#606b7d")
        self.set_voyant(self.voyant_net, "#606b7d")
        self.set_voyant(self.voyant_input, "#606b7d")
        self.save_btn.setEnabled(False)
        QApplication.processEvents()

        self.last_report = {
            "timestamp": datetime.now().isoformat(),
            "execution_user": getpass.getuser(),
        }

        # Test USB
        self.log("\n[*] Analyse du bus USB...")
        res_usb = self.run_cmd(["lsusb"])
        if res_usb["success"] and res_usb["output"]:
            count = len(res_usb["output"].splitlines())
            self.log(f"[OK] Succès : {count} périphériques détectés.")
            self.set_voyant(self.voyant_usb, "#4CAF50")
            self.last_report["usb"] = {"status": "PASS", "details": res_usb["output"]}
        else:
            self.log(f"[KO] Échec USB : {res_usb['output']}")
            self.set_voyant(self.voyant_usb, "#F44336")
            self.last_report["usb"] = {"status": "FAIL", "details": res_usb["output"]}
        QApplication.processEvents()

        # Test Réseau
        self.log("\n[*] Analyse des interfaces réseau...")
        res_net = self.run_cmd(["ip", "-br", "link", "show"])
        ping_res = self.run_cmd(["ping", "-c", "1", "-W", "3", "8.8.8.8"], timeout=10)
        connectivity = "ONLINE" if ping_res["success"] else "OFFLINE"
        if res_net["success"]:
            self.log(f"[OK] Interfaces réseau lues. Connectivité Internet : {connectivity}")
            self.set_voyant(self.voyant_net, "#4CAF50")
            self.last_report["network"] = {
                "status": "PASS",
                "interfaces": res_net["output"],
                "connectivity": connectivity,
            }
        else:
            self.log("[KO] Échec de la lecture des interfaces réseau.")
            self.set_voyant(self.voyant_net, "#F44336")
            self.last_report["network"] = {"status": "FAIL", "details": res_net["output"]}
        QApplication.processEvents()

        # Test Entrées
        self.log("\n[*] Analyse des périphériques d'entrée...")
        try:
            with open("/proc/bus/input/devices", "r", encoding="utf-8") as f:
                lignes = [l.rstrip() for l in f if l.startswith("N:") or l.startswith("H:")]
            if lignes:
                nb = sum(1 for l in lignes if l.startswith("N:"))
                self.log(f"[OK] Succès : {nb} périphériques d'entrée reconnus par le noyau.")
                self.set_voyant(self.voyant_input, "#4CAF50")
                self.last_report["input_devices"] = {"status": "PASS", "details": "\n".join(lignes)}
            else:
                raise ValueError("Aucun périphérique d'entrée listé")
        except Exception as e:
            self.log(f"[KO] Échec de la lecture des périphériques d'entrée : {e}")
            self.set_voyant(self.voyant_input, "#F44336")
            self.last_report["input_devices"] = {"status": "FAIL", "details": str(e)}

        self.log("\n=== Fin de l'exécution des tests ===")
        self.save_btn.setEnabled(True)

    def save_report(self):
        if not self.last_report:
            return
        home_dir = os.path.expanduser("~")
        report_path = os.path.join(
            home_dir, f"karediag_peripheriques_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        )
        try:
            with open(report_path, "w", encoding="utf-8") as f:
                json.dump(self.last_report, f, indent=4, ensure_ascii=False)
            QMessageBox.information(self, "Rapport exporté",
                                    f"Le rapport JSON a été enregistré ici :\n{report_path}")
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Erreur lors de l'enregistrement :\n{e}")


# ============================================================
# KareDiag - Zone 11 : vérification des mises à jour et paquets
# (Debian et dérivés : APT/DPKG — contrôles sans modification)
# ============================================================
class KMAJWindow(QDialog):
    """Zone 11 : état des mises à jour et santé des paquets APT/DPKG."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("KareDiag - Vérification des mises à jour et paquets (Zone 11)")
        self.resize(780, 620)
        self.setMinimumSize(700, 560)

        self.setStyleSheet("""
            QDialog { background-color: #181a1f; }
            QGroupBox {
                color: #00bcd4;
                font-weight: bold;
                font-size: 13px;
                border: 2px solid #3e4451;
                border-radius: 8px;
                margin-top: 12px;
                background-color: rgba(33, 37, 43, 210);
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 12px;
                padding: 0 5px;
            }
            QPushButton {
                background-color: #2188ff;
                color: white;
                border-radius: 4px;
                padding: 6px 12px;
                font-weight: bold;
                border: none;
            }
            QPushButton:hover { background-color: #006fe6; }
            QPushButton:disabled { background-color: #3b4252; color: #606b7d; }
            QLabel { color: #abb2bf; font-size: 12px; }
        """)

        layout = QVBoxLayout(self)

        titre = QLabel("KareDiag - Vérification des mises à jour et paquets")
        titre.setStyleSheet("font-size: 14px; font-weight: bold; color: #00bcd4;")
        titre.setAlignment(Qt.AlignCenter)
        layout.addWidget(titre)

        note = QLabel(
            "Contrôles APT/DPKG (aucune modification du système).\n"
            "« Actualiser les listes » requiert l'authentification PolicyKit ;\n"
            "les autres vérifications se font sans privilèges."
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        btn_frame = QGridLayout()
        self.btn_update = QPushButton("Actualiser les listes (apt update)")
        self.btn_update.clicked.connect(self.lancer_maj_listes)
        self.btn_upgradable = QPushButton("Paquets à mettre à jour")
        self.btn_upgradable.clicked.connect(self.lister_maj_disponibles)
        self.btn_brises = QPushButton("Paquets brisés / dépendances")
        self.btn_brises.clicked.connect(self.verifier_paquets_bries)
        self.btn_orphelins = QPushButton("Paquets orphelins (autoremove)")
        self.btn_orphelins.clicked.connect(self.lister_orphelins)
        self.btn_export = QPushButton("Exporter le rapport")
        self.btn_export.setEnabled(False)
        self.btn_export.clicked.connect(self.exporter_rapport)

        btn_frame.addWidget(self.btn_update, 0, 0)
        btn_frame.addWidget(self.btn_upgradable, 0, 1)
        btn_frame.addWidget(self.btn_brises, 1, 0)
        btn_frame.addWidget(self.btn_orphelins, 1, 1)
        btn_frame.addWidget(self.btn_export, 2, 0, 1, 2)
        layout.addLayout(btn_frame)

        log_frame = QGroupBox(" Rapport des vérifications ")
        log_layout = QVBoxLayout(log_frame)
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setStyleSheet("""
            background-color: #1e1e1e;
            color: #00ff00;
            font-family: monospace;
            font-size: 10px;
            border: 1px solid #3e4451;
            border-radius: 4px;
        """)
        log_layout.addWidget(self.log_text)
        layout.addWidget(log_frame)

        self.boutons = [self.btn_update, self.btn_upgradable, self.btn_brises, self.btn_orphelins]

    def log(self, message):
        self.log_text.append(message)
        QApplication.processEvents()

    def set_boutons(self, actif):
        for bouton in self.boutons:
            bouton.setEnabled(actif)

    def run_cmd(self, commande, timeout=300):
        try:
            res = executer_commande(commande, capture_output=True, text=True, timeout=timeout)
            return res.returncode == 0, ((res.stdout or "") + (res.stderr or ""))
        except FileNotFoundError:
            return False, f"Commande introuvable : {commande[0]}"
        except Exception as e:
            return False, str(e)

    def afficher_sortie(self, sortie, max_lignes=60):
        lignes = [l for l in sortie.splitlines() if l.strip()]
        if len(lignes) > max_lignes:
            lignes = lignes[:max_lignes] + [
                f"... ({len(lignes) - max_lignes} lignes supplémentaires omises)"]
        for l in lignes:
            self.log("   " + l)

    def lancer_maj_listes(self):
        if shutil.which("apt-get") is None:
            self.log("[KO] apt-get introuvable : vérification réservée aux "
                     "distributions à base de Debian (Debian, Ubuntu, Mint...).")
            return
        self.set_boutons(False)
        self.log(f"\n[{datetime.now().strftime('%H:%M:%S')}] "
                 "Actualisation des listes de paquets (apt-get update)...")
        ok, sortie = self.run_cmd(prefixe_privilege() + ["apt-get", "update"], timeout=600)
        self.afficher_sortie(sortie)
        if ok:
            self.log("[OK] Listes de paquets actualisées.")
        else:
            self.log("[KO] Échec de l'actualisation (authentification refusée "
                     "ou dépôts inaccessibles).")
        self.set_boutons(True)

    def lister_maj_disponibles(self):
        if shutil.which("apt") is None:
            self.log("[KO] apt introuvable : vérification réservée aux "
                     "distributions à base de Debian (Debian, Ubuntu, Mint...).")
            return
        self.set_boutons(False)
        self.log("\n[*] Recherche des paquets à mettre à jour...")
        ok, sortie = self.run_cmd(["env", "LC_ALL=C", "apt", "list", "--upgradable"])
        paquets = [l for l in sortie.splitlines() if "/" in l]
        if ok and paquets:
            self.log(f"[ALERTE] {len(paquets)} paquet(s) peuvent être mis à jour :")
            self.afficher_sortie("\n".join(paquets))
            self.log("[i] Utilisez « sudo apt upgrade » pour les installer.")
        elif ok:
            self.log("[OK] Aucune mise à jour disponible : le système est à jour.")
        else:
            self.log(f"[KO] Échec de la lecture des mises à jour : {sortie.strip()}")
        self.set_boutons(True)

    def verifier_paquets_bries(self):
        self.set_boutons(False)
        self.log("\n[*] Vérification de l'état des paquets (dpkg --audit)...")
        ok, sortie = self.run_cmd(["env", "LC_ALL=C", "dpkg", "--audit"])
        if sortie.strip():
            self.log("[ALERTE] Des paquets sont endommagés ou incohérents :")
            self.afficher_sortie(sortie)
            self.log("[i] Lancez « sudo dpkg --configure -a » puis "
                     "« sudo apt install -f » pour réparer.")
        else:
            self.log("[OK] DPKG : aucun paquet endommagé.")
        if shutil.which("apt-get") is None:
            self.set_boutons(True)
            return
        self.log("[*] Simulation de correction des dépendances (apt-get -s install -f)...")
        ok2, sortie2 = self.run_cmd(["env", "LC_ALL=C", "apt-get", "-s", "install", "-f"])
        actions = [l for l in sortie2.splitlines() if l.startswith(("Inst ", "Remv ", "Purg "))]
        if ok2:
            if actions:
                self.log(f"[ALERTE] Des dépendances demandent une correction "
                         f"({len(actions)} action(s) simulée(s)) :")
                self.afficher_sortie("\n".join(actions))
            else:
                self.log("[OK] Dépendances APT : aucune correction nécessaire.")
        else:
            self.log(f"[KO] Simulation impossible : {sortie2.strip()}")
        self.set_boutons(True)

    def lister_orphelins(self):
        if shutil.which("apt-get") is None:
            self.log("[KO] apt-get introuvable : vérification réservée aux "
                     "distributions à base de Debian (Debian, Ubuntu, Mint...).")
            return
        self.set_boutons(False)
        self.log("\n[*] Recherche des paquets orphelins (simulation d'autoremove)...")
        ok, sortie = self.run_cmd(["env", "LC_ALL=C", "apt-get", "-s", "autoremove"])
        orphelins = [l for l in sortie.splitlines() if l.startswith(("Remv ", "Purg "))]
        if ok and orphelins:
            self.log(f"[i] {len(orphelins)} paquet(s) devenu(s) orphelin(s) :")
            self.afficher_sortie("\n".join(orphelins))
            self.log("[i] « sudo apt autoremove » les supprimera (vérifiez la liste avant).")
        elif ok:
            self.log("[OK] Aucun paquet orphelin.")
        else:
            self.log(f"[KO] Simulation impossible : {sortie.strip()}")
        self.set_boutons(True)

    def exporter_rapport(self):
        RapportWindow("Rapport - Mises à jour et paquets (Zone 11)",
                      self.log_text.toPlainText()).exec_()


# ============================================================
# KareDiag - Zone 12 : journal d'exécution direct (journalctl)
# Affichage en temps réel avec filtres, priorités et export.
# ============================================================
class DialogueAvecNettoyage(QDialog):
    """Fenêtre qui arrête ses outils à la fermeture, quelle que soit la façon.

    Qt n'appelle closeEvent que si la fenêtre est fermée par la croix. La
    touche Échap, elle, passe par reject() → done() et laisse les outils
    (PhotoRec, ddrescue, badblocks...) tourner en tâche de fond, en root,
    dans une fenêtre devenue invisible. Les sous-classes définissent
    nettoyer_a_la_fermeture(), qui doit pouvoir être appelée deux fois, et
    au besoin fermeture_autorisee(), qui peut refuser la fermeture.
    """

    def fermeture_autorisee(self):
        return True

    def nettoyer_a_la_fermeture(self):
        pass

    def done(self, resultat):
        if not self.fermeture_autorisee():
            return
        self.nettoyer_a_la_fermeture()
        super().done(resultat)

    def closeEvent(self, event):
        if not self.fermeture_autorisee():
            event.ignore()
            return
        self.nettoyer_a_la_fermeture()
        event.accept()


class KJournalWindow(DialogueAvecNettoyage):
    """Zone 12 : suivi en direct du journal système via journalctl."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("KareDiag - Journal d'exécution direct (Zone 12)")
        self.resize(860, 640)
        self.setMinimumSize(760, 560)

        self.setStyleSheet("""
            QDialog { background-color: #181a1f; }
            QGroupBox {
                color: #00bcd4;
                font-weight: bold;
                font-size: 13px;
                border: 2px solid #3e4451;
                border-radius: 8px;
                margin-top: 12px;
                background-color: rgba(33, 37, 43, 210);
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 12px;
                padding: 0 5px;
            }
            QPushButton {
                background-color: #2188ff;
                color: white;
                border-radius: 4px;
                padding: 6px 12px;
                font-weight: bold;
                border: none;
            }
            QPushButton:hover { background-color: #006fe6; }
            QPushButton:disabled { background-color: #3b4252; color: #606b7d; }
            QLabel, QComboBox { color: #abb2bf; font-size: 12px; }
            QComboBox, QLineEdit {
                background-color: #21252b;
                border: 1px solid #4b5263;
                border-radius: 4px;
                padding: 4px;
                color: #abb2bf;
            }
        """)

        layout = QVBoxLayout(self)

        titre = QLabel("KareDiag - Journal d'exécution direct")
        titre.setStyleSheet("font-size: 14px; font-weight: bold; color: #00bcd4;")
        titre.setAlignment(Qt.AlignCenter)
        layout.addWidget(titre)

        note = QLabel(
            "Journal système en direct (journalctl). Sans privilèges, une partie du "
            "journal système peut rester masquée : ajoutez votre utilisateur aux groupes "
            "« systemd-journal » et « adm », ou utilisez le mode administrateur."
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        ctrl_frame = QGroupBox(" Contrôles du suivi ")
        grid = QGridLayout(ctrl_frame)

        grid.addWidget(QLabel("Source :"), 0, 0)
        self.combo_source = QComboBox()
        self.combo_source.addItems(["Système complet", "Noyau (dmesg)", "Session utilisateur"])
        grid.addWidget(self.combo_source, 0, 1)

        grid.addWidget(QLabel("Priorité minimale :"), 0, 2)
        self.combo_prio = QComboBox()
        self.combo_prio.addItems(
            ["Toutes", "Information et supérieur", "Avertissements et supérieur", "Erreurs et supérieur"])
        grid.addWidget(self.combo_prio, 0, 3)

        grid.addWidget(QLabel("Filtre texte :"), 1, 0)
        self.ed_filtre = QLineEdit()
        self.ed_filtre.setPlaceholderText("N'affiche que les lignes contenant ce texte...")
        grid.addWidget(self.ed_filtre, 1, 1, 1, 3)
        layout.addWidget(ctrl_frame)

        btn_frame = QHBoxLayout()
        self.btn_suivi = QPushButton("▶ Démarrer le suivi")
        self.btn_suivi.clicked.connect(self.basculer_suivi)
        self.btn_pause = QPushButton("⏸ Pause")
        self.btn_pause.setEnabled(False)
        self.btn_pause.clicked.connect(self.basculer_pause)
        self.btn_export = QPushButton("Sauvegarder le journal")
        self.btn_export.clicked.connect(self.sauvegarder)
        self.btn_vider = QPushButton("Vider l'affichage")

        btn_frame.addWidget(self.btn_suivi)
        btn_frame.addWidget(self.btn_pause)
        btn_frame.addWidget(self.btn_export)
        btn_frame.addWidget(self.btn_vider)
        layout.addLayout(btn_frame)

        log_frame = QGroupBox(" Journal en direct ")
        log_layout = QVBoxLayout(log_frame)
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setStyleSheet("""
            background-color: #1e1e1e;
            color: #00ff00;
            font-family: monospace;
            font-size: 10px;
            border: 1px solid #3e4451;
            border-radius: 4px;
        """)
        log_layout.addWidget(self.log_text)
        layout.addWidget(log_frame)

        self.process = None
        self.tampon = ""
        self.en_pause = False
        self.file_pause = []
        self.couleur_normale = QColor("#00ff00")
        self.btn_vider.clicked.connect(self.log_text.clear)

    def log(self, message, couleur=None):
        if couleur is not None:
            self.log_text.setTextColor(couleur)
        self.log_text.append(message)
        self.log_text.setTextColor(self.couleur_normale)

    def args_journal(self):
        args = ["journalctl", "-f", "-n", "200", "--no-pager"]
        source = self.combo_source.currentIndex()
        if source == 1:
            args.append("-k")
        elif source == 2:
            args.append("--user")
        prio = ["", "6", "4", "3"][self.combo_prio.currentIndex()]
        if prio:
            args += ["-p", prio]
        return args

    def basculer_suivi(self):
        if self.process is None:
            self.demarrer_suivi()
        else:
            self.arreter_suivi()

    def demarrer_suivi(self):
        if shutil.which("journalctl") is None:
            self.log("[KO] journalctl introuvable sur ce système.", QColor("#e06c75"))
            return
        args = self.args_journal()
        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.MergedChannels)
        self.process.readyReadStandardOutput.connect(self.lire_sortie)
        self.process.finished.connect(self.suivi_termine)
        self.process.errorOccurred.connect(self.erreur_processus)
        self.process.start(args[0], args[1:])
        self.tampon = ""
        self.file_pause = []
        self.en_pause = False
        self.btn_pause.setText("⏸ Pause")
        self.btn_pause.setEnabled(True)
        self.btn_suivi.setText("■ Arrêter le suivi")
        self.log(f"[i] Suivi démarré ({' '.join(args[1:])}) : les nouvelles entrées s'affichent ici.",
                 QColor("#e5c07b"))

    def arreter_suivi(self):
        if self.process is None:
            return
        self.process.kill()
        self.process.waitForFinished(2000)
        self.process = None
        self.btn_suivi.setText("▶ Démarrer le suivi")
        self.btn_pause.setEnabled(False)
        self.log("[i] Suivi arrêté.", QColor("#e5c07b"))

    def basculer_pause(self):
        self.en_pause = not self.en_pause
        self.btn_pause.setText("▶ Reprendre" if self.en_pause else "⏸ Pause")
        if not self.en_pause:
            for ligne in self.file_pause:
                self.ajouter_ligne(ligne)
            self.file_pause = []

    def lire_sortie(self):
        data = self.process.readAllStandardOutput().data().decode("utf-8", errors="replace")
        self.tampon += data
        if "\n" not in self.tampon:
            return
        lignes, self.tampon = self.tampon.rsplit("\n", 1)
        for ligne in lignes.splitlines():
            self.ajouter_ligne(ligne)
        elaguer_journal(self.log_text)

    def ajouter_ligne(self, ligne):
        filtre = self.ed_filtre.text().strip().lower()
        if filtre and filtre not in ligne.lower():
            return
        if self.en_pause:
            self.file_pause.append(ligne)
            if len(self.file_pause) > 2000:
                self.file_pause.pop(0)
            return
        bas = ligne.lower()
        rouge = any(m in bas for m in (
            "error", "erreur", "failed", "échec", "critique", "critical", "fatal",
            "emerg", "segfault", "segmentation fault", "out of memory", "oom-killer"))
        jaune = not rouge and any(m in bas for m in (
            "warn", "avertissement", "attention", "timeout", "refused", "degraded"))
        if rouge:
            self.log(ligne, QColor("#e06c75"))
        elif jaune:
            self.log(ligne, QColor("#e5c07b"))
        else:
            self.log(ligne)

    def suivi_termine(self):
        if self.process is not None:
            self.process = None
            self.btn_suivi.setText("▶ Démarrer le suivi")
            self.btn_pause.setEnabled(False)
            self.log("[i] Suivi terminé (commande terminée).", QColor("#e5c07b"))

    def erreur_processus(self, erreur):
        self.log(f"[KO] journalctl : {erreur}", QColor("#e06c75"))
        self.process = None
        self.btn_suivi.setText("▶ Démarrer le suivi")
        self.btn_pause.setEnabled(False)

    def sauvegarder(self):
        chemin, _ = QFileDialog.getSaveFileName(
            self, "Sauvegarder le journal",
            os.path.join(bureau_utilisateur(),
                         f"karediag_journal_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"),
            "Fichiers texte (*.txt)")
        if not chemin:
            return
        try:
            with open(chemin, "w", encoding="utf-8") as f:
                f.write(self.log_text.toPlainText())
            rendre_proprietaire(chemin)
            QMessageBox.information(self, "Journal exporté",
                                    f"Le journal a été enregistré ici :\n{chemin}")
        except Exception as e:
            QMessageBox.critical(self, "Erreur",
                                 f"Erreur lors de l'enregistrement :\n{e}")

    def nettoyer_a_la_fermeture(self):
        self.arreter_suivi()


# ============================================================
# KareDiag - Zone 13 : détection des signes d'alerte système
# (unités en échec, erreurs noyau, OOM, surchauffe, disques saturés)
# ============================================================
UNITS_FAUX_POSITIF_LIVE = ("casper", "live-boot", "live-tools", "livesys")
MOTIF_FAUX_POSITIF_LIVE = re.compile(
    r"\b(casper|live-boot|live-tools|livesys)\b", re.IGNORECASE)
MOTIF_BENIN_NOYAU = re.compile(
    r"\bnvme\d+\s*:.*shutdown timeout set to \d+ seconds", re.IGNORECASE)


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


def unite_faux_positif_live(nom_unite):
    """Un service est un faux positif Live ISO (casper-mdcheck, live-boot...)
    si son nom commence par un des préfixes connus des outils de session live."""
    base = os.path.basename((nom_unite or "").strip().lower())
    return base.startswith(UNITS_FAUX_POSITIF_LIVE)

SUFFIXES_UNITE_SYSTEMD = (".service", ".timer", ".socket", ".mount", ".slice",
                          ".scope", ".target", ".device", ".automount", ".path")


def nom_unite_systemd(ligne):
    """Extrait le nom d'unité d'une ligne de « systemctl list-units »,
    quel que soit le symbole de listage (●, *, ✱, ...) qui la précède."""
    for champ in ligne.replace("\u25cf", " ").lstrip("*✱∗●◉∙·◦○").split():
        if champ.endswith(SUFFIXES_UNITE_SYSTEMD):
            return champ
    champs = ligne.split()
    return champs[0] if champs else ligne


class KAlertesWindow(QDialog):
    """Zone 13 : scan des signes d'alerte du système avec sévérité."""
    MOTIFS = [
        ("Mémoire : kill OOM (manque de RAM) détecté", [r"out of memory", r"oom-?killer", r"killed process"], True),
        ("Disques : erreurs d'E/S ou de système de fichiers",
         [r"i/o error", r"ext4-fs error", r"read-only file system", r"bad block",
          r"medium error", r"scsi error"], True),
        ("Matériel : erreurs ATA/NVMe", [r"ata\d+.*\berror\b", r"nvme\d+.*\berror\b", r"nvme\d+.*timeout"], False),
        ("Processus : segfault détecté", [r"segmentation fault", r"general protection fault"], False),
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("KareDiag - Détection des signes d'alerte système (Zone 13)")
        self.resize(860, 640)
        self.setMinimumSize(760, 560)

        self.setStyleSheet("""
            QDialog { background-color: #181a1f; }
            QGroupBox {
                color: #00bcd4;
                font-weight: bold;
                font-size: 13px;
                border: 2px solid #3e4451;
                border-radius: 8px;
                margin-top: 12px;
                background-color: rgba(33, 37, 43, 210);
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 12px;
                padding: 0 5px;
            }
            QPushButton {
                background-color: #2188ff;
                color: white;
                border-radius: 4px;
                padding: 6px 12px;
                font-weight: bold;
                border: none;
            }
            QPushButton:hover { background-color: #006fe6; }
            QPushButton:disabled { background-color: #3b4252; color: #606b7d; }
            QLabel { color: #abb2bf; font-size: 12px; }
        """)

        layout = QVBoxLayout(self)

        titre = QLabel("KareDiag - Détection des signes d'alerte système")
        titre.setStyleSheet("font-size: 14px; font-weight: bold; color: #00bcd4;")
        titre.setAlignment(Qt.AlignCenter)
        layout.addWidget(titre)

        note = QLabel(
            "Analyse du journal et du matériel : unités systemd en échec, erreurs de "
            "disques, manque de mémoire, surchauffe, partitions saturées. "
            "Sans privilèges, le journal système complet peut rester partiellement inaccessible."
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        btn_frame = QHBoxLayout()
        self.btn_scan = QPushButton("Scanner maintenant")
        self.btn_scan.clicked.connect(self.scanner)
        self.btn_export = QPushButton("Exporter le rapport")
        self.btn_export.setEnabled(False)
        self.btn_export.clicked.connect(self.exporter_rapport)

        btn_frame.addWidget(self.btn_scan)
        btn_frame.addWidget(self.btn_export)
        layout.addLayout(btn_frame)

        self.lbl_resume = QLabel("Aucun scan effectué.")
        self.lbl_resume.setStyleSheet("font-weight: bold; color: #e5c07b;")
        layout.addWidget(self.lbl_resume)

        log_frame = QGroupBox(" Résultat du scan ")
        log_layout = QVBoxLayout(log_frame)
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setStyleSheet("""
            background-color: #1e1e1e;
            color: #00ff00;
            font-family: monospace;
            font-size: 10px;
            border: 1px solid #3e4451;
            border-radius: 4px;
        """)
        log_layout.addWidget(self.log_text)
        layout.addWidget(log_frame)

        self.nb_critiques = 0
        self.nb_avertissements = 0

    def log(self, message):
        self.log_text.append(message)
        QApplication.processEvents()

    def signaler(self, critique, message):
        if critique:
            self.nb_critiques += 1
            self.log(f"[CRITIQUE] {message}")
        else:
            self.nb_avertissements += 1
            self.log(f"[AVERTISSEMENT] {message}")

    def run_cmd(self, commande, timeout=120):
        try:
            res = executer_commande(commande, capture_output=True, text=True, timeout=timeout)
            return res.returncode == 0, ((res.stdout or "") + (res.stderr or ""))
        except FileNotFoundError:
            return False, f"Commande introuvable : {commande[0]}"
        except Exception as e:
            return False, str(e)

    def scanner(self):
        self.btn_scan.setEnabled(False)
        self.log_text.clear()
        self.nb_critiques = 0
        self.nb_avertissements = 0
        self.log(f"=== Scan des signes d'alerte du "
                 f"{datetime.now().strftime('%d/%m/%Y %H:%M:%S')} ===\n")
        if est_session_live():
            self.log("[INFO] Session Live ISO détectée — les services "
                     "casper/live-boot sont ignorés (sans gravité).\n")

        self.verifier_unites_echec()
        self.verifier_journal_erreurs()
        self.verifier_journal_noyau()
        self.verifier_capteurs()
        self.verifier_partitions_saturees()
        self.verifier_memoire()

        resume = (f"Scan terminé : {self.nb_critiques} critique(s), "
                  f"{self.nb_avertissements} avertissement(s).")
        self.log("")
        self.log("=== " + resume + " ===")
        if self.nb_critiques == 0 and self.nb_avertissements == 0:
            self.lbl_resume.setText("✅ " + resume)
            self.lbl_resume.setStyleSheet("font-weight: bold; color: #98c379;")
        elif self.nb_critiques == 0:
            self.lbl_resume.setText("⚠️ " + resume)
            self.lbl_resume.setStyleSheet("font-weight: bold; color: #e5c07b;")
        else:
            self.lbl_resume.setText(resume)
            self.lbl_resume.setStyleSheet("font-weight: bold; color: #e06c75;")
        self.btn_export.setEnabled(True)
        self.btn_scan.setEnabled(True)

    def verifier_unites_echec(self):
        self.log("[*] Unités systemd en échec...")
        ok, sortie = self.run_cmd(
            ["env", "LC_ALL=C", "systemctl", "list-units",
             "--state=failed", "--no-legend", "--no-pager"])
        if not ok:
            self.log("[INFO] systemctl indisponible ou inaccessible.")
            return
        unites = [l.strip() for l in sortie.splitlines() if " failed " in l]
        unites = [u.replace("\u25cf", " ").lstrip("*✱∗●◉∙·◦○ ").strip()
                  for u in unites]
        propres = [u for u in unites
                   if not unite_faux_positif_live(nom_unite_systemd(u))]
        ignores = len(unites) - len(propres)
        if ignores:
            if est_session_live():
                self.log(f"[INFO] {ignores} unité(s) Live ISO ignorée(s) : "
                         "comportement normal sur une session live.")
            else:
                self.log(f"[INFO] {ignores} unité(s) Live ISO ignorée(s) : "
                         "services de session live sans gravité.")
        if propres:
            self.signaler(True, f"{len(propres)} unité(s) systemd en échec :")
            for l in propres[:15]:
                self.log("   " + l)
        elif unites:
            self.log("[OK] Seules des unités de Live ISO sont en échec — sans gravité.")
        else:
            self.log("[OK] Aucune unité systemd en échec.")

    def verifier_journal_erreurs(self):
        self.log("[*] Entrées de niveau ERREUR depuis le démarrage (journalctl -p 3)...")
        ok, sortie = self.run_cmd(
            ["env", "LC_ALL=C", "journalctl", "-p", "3", "-b", "-q", "--no-pager"],
            timeout=180)
        if not ok:
            self.log("[INFO] Journal système inaccessible sans privilèges (scan partiel).")
            return
        brutes = sortie.splitlines()
        lignes = [l for l in brutes if not MOTIF_FAUX_POSITIF_LIVE.search(l)]
        ignores = len(brutes) - len(lignes)
        if ignores:
            self.log(f"[INFO] {ignores} entrée(s) Live ISO ignorée(s) "
                     "(casper/live-boot : normal sur un système live).")
        if lignes:
            self.signaler(False, f"{len(lignes)} entrée(s) de niveau ERREUR depuis le démarrage :")
            for l in lignes[-30:]:
                self.log("   " + l)
        else:
            self.log("[OK] Aucune erreur système enregistrée depuis le démarrage.")

    def verifier_journal_noyau(self):
        self.log("[*] Journal noyau : OOM, disques, matériel...")
        ok, sortie = self.run_cmd(
            ["env", "LC_ALL=C", "journalctl", "-k", "-b", "-q", "--no-pager"],
            timeout=180)
        if not ok:
            self.log("[INFO] Journal noyau inaccessible sans privilèges.")
            return
        brutes = sortie.splitlines()
        lignes = [l for l in brutes
                  if not MOTIF_BENIN_NOYAU.search(l)]
        ignores = len(brutes) - len(lignes)
        if ignores:
            self.log(f"[INFO] {ignores} message(s) noyau informatif(s) ignoré(s) "
                     "(réglage annoncé par le pilote, pas une erreur).")
        interroges = 0
        for libelle, motifs, critique in self.MOTIFS:
            correspondances = [l for l in lignes
                               if any(re.search(m, l, re.IGNORECASE) for m in motifs)]
            if correspondances:
                self.signaler(critique, f"{libelle} — {len(correspondances)} entrée(s) :")
                for l in correspondances[-10:]:
                    self.log("   " + l)
                interroges += 1
        if interroges == 0:
            self.log("[OK] Aucun motif d'alerte détecté dans le journal noyau.")

    def verifier_capteurs(self):
        self.log("[*] Capteurs : températures et alarmes matérielles...")
        capteurs = mesures_hwmon()
        alertes = 0
        ventilateurs_a_zero = []
        for c in capteurs:
            if c["type"] != "Ventilateur":
                continue
            if c["etat"] == "—":
                ventilateurs_a_zero.append(c)
                continue
            try:
                if float(c["valeur"]) == 0:
                    ventilateurs_a_zero.append(c)
            except ValueError:
                pass
        if ventilateurs_a_zero:
            noms = ", ".join(c["nom"] for c in ventilateurs_a_zero)
            self.log(f"[INFO] {len(ventilateurs_a_zero)} ventilateur(s) à 0 tr/min "
                     f"ignoré(s) ({noms}) : prise vide ou ventilateur hors tension.")
        for capteur in capteurs:
            if capteur in ventilateurs_a_zero:
                continue
            if capteur["etat"] != "OK":
                alertes += 1
                texte = (f"{capteur['source']} : {capteur['nom']} = "
                         f"{capteur['valeur']} {capteur['unite']} "
                         f"(limite {capteur['limite']})")
                self.signaler(capteur["etat"] == "ALERTE", texte)
        if alertes == 0:
            self.log(f"[OK] {len(capteurs)} capteur(s) interrogé(s), aucune alerte.")

    def verifier_partitions_saturees(self):
        self.log("[*] Espace disque des partitions montées...")
        ok, sortie = self.run_cmd(["df", "-PT"])
        if not ok:
            self.log("[INFO] Lecture de l'espace disque impossible.")
            return
        saturees = 0
        for ligne in sortie.splitlines()[1:]:
            champs = ligne.split()
            if len(champs) < 7 or not champs[0].startswith("/dev/"):
                continue
            if any(champs[0].startswith(p) for p in ("/dev/loop", "/dev/squashfs")):
                continue
            # Support Live (ISO), toujours plein à 100 % : pas une alerte.
            if champs[1].lower() in FS_IGNORES_AUDIT_ESPACE:
                continue
            try:
                pourcentage = int(champs[5].rstrip("%"))
            except ValueError:
                continue
            point = " ".join(champs[6:])
            if pourcentage > 95:
                self.signaler(True, f"{champs[0]} monté sur {point} : {pourcentage} % occupé.")
                saturees += 1
            elif pourcentage > 90:
                self.signaler(False, f"{champs[0]} monté sur {point} : {pourcentage} % occupé.")
                saturees += 1
        if saturees == 0:
            self.log("[OK] Aucune partition saturée (> 90 %).")

    def verifier_memoire(self):
        self.log("[*] Mémoire vive et swap...")
        informations = {}
        try:
            with open("/proc/meminfo", "r", encoding="utf-8") as f:
                for ligne in f:
                    cle, _, reste = ligne.partition(":")
                    informations[cle.strip()] = int(reste.strip().split()[0])
        except (OSError, ValueError, IndexError):
            self.log("[INFO] Lecture de /proc/meminfo impossible.")
            return
        total = informations.get("MemTotal", 0)
        disponible = informations.get("MemAvailable", total)
        swap_total = informations.get("SwapTotal", 0)
        swap_libre = informations.get("SwapFree", 0)
        if total and disponible / total < 0.05:
            self.signaler(True, f"Mémoire vive presque saturée : {disponible // 1024} Mo disponibles sur {total // 1024} Mo.")
        else:
            self.log("[OK] Mémoire vive disponible.")
        if swap_total and swap_libre / swap_total < 0.10:
            self.signaler(False, f"Swap presque saturé : {int(100 * swap_libre / swap_total)} % libre.")

    def exporter_rapport(self):
        RapportWindow("Rapport - Signes d'alerte (Zone 13)",
                      self.log_text.toPlainText()).exec_()


# ============================================================
# KareDiag - Zone 15 : utilitaires capteurs (hwmon), vitesses
# CPU et charge — lecture directe, sans privilèges
# ============================================================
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


def capteur_etat(alarme, ratio):
    """État d'un capteur : ALERTE / À surveiller / OK (ratio : valeur / limite critique)."""
    if alarme or (ratio is not None and ratio >= 0.9):
        return "ALERTE"
    if ratio is not None and ratio >= 0.75:
        return "À surveiller"
    return "OK"


def mesures_hwmon():
    """Liste des capteurs de la carte mère depuis /sys/class/hwmon :
    températures, ventilateurs, tensions, courants et puissances."""
    capteurs = []
    for chemin_chip in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
        nom_chip = lire_texte_fichier(os.path.join(chemin_chip, "name")) or "inconnu"

        for chemin in sorted(glob.glob(os.path.join(chemin_chip, "temp*_input"))):
            cle = os.path.basename(chemin)[: -len("_input")]
            valeur = lire_entier_fichier(chemin, 1000)
            if valeur is None:
                continue
            etiquette = (lire_texte_fichier(os.path.join(chemin_chip, cle + "_label"))
                         or f"Température {cle}")
            critique = lire_entier_fichier(os.path.join(chemin_chip, cle + "_crit"), 1000)
            alarme = lire_texte_fichier(os.path.join(chemin_chip, cle + "_alarm")) == "1"
            ratio = (valeur / critique) if critique else None
            capteurs.append({
                "source": nom_chip,
                "type": "Température",
                "nom": etiquette,
                "valeur": f"{valeur:.1f}",
                "unite": "°C",
                "limite": f"{critique:.0f} °C" if critique else "—",
                "etat": capteur_etat(alarme, ratio),
            })

        for chemin in sorted(glob.glob(os.path.join(chemin_chip, "fan*_input"))):
            cle = os.path.basename(chemin)[: -len("_input")]
            valeur = lire_entier_fichier(chemin)
            if valeur is None:
                continue
            alarme = lire_texte_fichier(os.path.join(chemin_chip, cle + "_alarm")) == "1"
            capteurs.append({
                "source": nom_chip,
                "type": "Ventilateur",
                "nom": lire_texte_fichier(os.path.join(chemin_chip, cle + "_label")) or cle,
                "valeur": f"{valeur:.0f}",
                "unite": "tr/min",
                "limite": "—",
                "etat": capteur_etat(alarme, None),
            })

        for chemin in sorted(glob.glob(os.path.join(chemin_chip, "in*_input"))):
            cle = os.path.basename(chemin)[: -len("_input")]
            valeur = lire_entier_fichier(chemin, 1000)
            if valeur is None:
                continue
            alarme = lire_texte_fichier(os.path.join(chemin_chip, cle + "_alarm")) == "1"
            capteurs.append({
                "source": nom_chip,
                "type": "Tension",
                "nom": lire_texte_fichier(os.path.join(chemin_chip, cle + "_label")) or cle,
                "valeur": f"{valeur:.3f}",
                "unite": "V",
                "limite": "—",
                "etat": capteur_etat(alarme, None),
            })

        for chemin in sorted(glob.glob(os.path.join(chemin_chip, "curr*_input"))):
            cle = os.path.basename(chemin)[: -len("_input")]
            valeur = lire_entier_fichier(chemin, 1000)
            if valeur is None:
                continue
            alarme = lire_texte_fichier(os.path.join(chemin_chip, cle + "_alarm")) == "1"
            capteurs.append({
                "source": nom_chip,
                "type": "Courant",
                "nom": lire_texte_fichier(os.path.join(chemin_chip, cle + "_label")) or cle,
                "valeur": f"{valeur:.3f}",
                "unite": "A",
                "limite": "—",
                "etat": capteur_etat(alarme, None),
            })

        for chemin in sorted(glob.glob(os.path.join(chemin_chip, "power*_input"))):
            cle = os.path.basename(chemin)[: -len("_input")]
            valeur = lire_entier_fichier(chemin, 1000000)
            if valeur is None:
                continue
            alarme = lire_texte_fichier(os.path.join(chemin_chip, cle + "_alarm")) == "1"
            capteurs.append({
                "source": nom_chip,
                "type": "Puissance",
                "nom": lire_texte_fichier(os.path.join(chemin_chip, cle + "_label")) or cle,
                "valeur": f"{valeur:.2f}",
                "unite": "W",
                "limite": "—",
                "etat": capteur_etat(alarme, None),
            })

    return affiner_capteurs(capteurs)


# Tables embarquées (extensibles : ajouter une entrée par puce).
# Préfixe de puce -> canal -> (libellé ou None, ratio de conversion,
# tension nominale en V ou None). Une nominale à None accepte la
# conversion sans contrôle ; une nominale chiffrée n'accepte la
# conversion que si le résultat reste à ±10 % de la valeur nominale.
RAILS_PAR_PUCE = {
    "it8620": {  # ITE IT8620E, cartes Gigabyte série H97 (configs lm-sensors de référence)
        "in0": ("CPU Vcore", 1.0, 0.8),
        "in1": ("+3.3V", 1.68, 3.3),
        "in2": ("+12V", 6.0, 12.0),
        "in3": ("+5V", 2.5, 5.0),
        "in4": ("+3.3V", 1.649, 3.3),
        "in5": ("CPU VRIN", 0.99, 1.7),
        "in6": ("VDRAM", 1.0, 1.5),
    },
}


def evaluer_expression_arithmetique(texte):
    """Calcule une expression avec + - * / et parenthèses, SANS eval().

    Renvoie un float, ou None si l'expression est invalide, trop longue
    ou contient autre chose (puissances, appels, noms...). Un eval() même
    filtré restait dangereux : « 9**9**9 » passait le filtre et gelait
    l'application au démarrage.
    """
    if not isinstance(texte, str) or len(texte) > 200:
        return None

    def calculer(noeud):
        if isinstance(noeud, ast.Constant) and type(noeud.value) in (int, float):
            return float(noeud.value)
        if isinstance(noeud, ast.UnaryOp) and isinstance(noeud.op, (ast.UAdd, ast.USub)):
            valeur = calculer(noeud.operand)
            return valeur if isinstance(noeud.op, ast.UAdd) else -valeur
        if isinstance(noeud, ast.BinOp):
            gauche = calculer(noeud.left)
            droite = calculer(noeud.right)
            if isinstance(noeud.op, ast.Add):
                return gauche + droite
            if isinstance(noeud.op, ast.Sub):
                return gauche - droite
            if isinstance(noeud.op, ast.Mult):
                return gauche * droite
            if isinstance(noeud.op, ast.Div):
                return gauche / droite
        raise ValueError("expression non autorisée")

    try:
        return calculer(ast.parse(texte.strip(), mode="eval").body)
    except Exception:
        return None


def lire_rails_sensors3_conf(chemin="/etc/sensors3.conf"):
    """Lit une configuration lm-sensors : pour chaque section « chip "..." »,
    recueille les libellés (« label inN \"Nom\" ») et les ratios
    (« compute inN @*facteur, @/facteur ») des canaux de tension.
    Retourne {préfixe_puce: {canal: (libellé ou None, ratio, None)}}."""
    try:
        with open(chemin, "r", encoding="utf-8", errors="replace") as f:
            texte = f.read()
    except OSError:
        return {}
    rails_par_puce = {}
    prefixe_courant = None
    for brut in texte.splitlines():
        ligne = brut.split("#", 1)[0].strip()
        if not ligne:
            continue
        m = re.match(r'chip\s+"([^"]*)"', ligne)
        if m:
            prefixe_courant = m.group(1).split("*")[0].lower().rstrip("-_")
            continue
        if prefixe_courant is None:
            continue
        m = re.match(r'label\s+(in\d+)\s+"([^"]*)"', ligne)
        if m:
            entree = rails_par_puce.setdefault(prefixe_courant, {}).get(m.group(1))
            libelle = m.group(2) or None
            ratio = entree[1] if entree else 1.0
            rails_par_puce[prefixe_courant][m.group(1)] = (libelle, ratio, None)
            continue
        m = re.match(r'compute\s+(in\d+)\s+([^,]+),', ligne)
        if m:
            expression = m.group(2).strip()
            if "@" not in expression:
                continue
            quotient = expression.replace("@", "1")
            if not re.fullmatch(r"[0-9.()+*/ ]+", quotient):
                continue
            ratio = evaluer_expression_arithmetique(quotient)
            # Écarte aussi nan et l'infini (comparaisons fausses avec nan).
            if ratio is None or not (0 < ratio < 1e12):
                continue
            entree = rails_par_puce.setdefault(prefixe_courant, {}).get(m.group(1))
            libelle = entree[0] if entree else None
            rails_par_puce[prefixe_courant][m.group(1)] = (libelle, ratio, None)
            continue
    return rails_par_puce


RAILS_CONF = lire_rails_sensors3_conf()


def rails_pour_puce(nom_puce):
    """Rails applicables à une puce : la configuration utilisateur
    (/etc/sensors3.conf) prime sur les tables embarquées."""
    puce = (nom_puce or "").strip().lower()
    rails = {}
    for table in (RAILS_PAR_PUCE, RAILS_CONF):
        for prefixe, entree in table.items():
            if prefixe and puce.startswith(prefixe):
                rails.update(entree)
    return rails


def affiner_capteurs(capteurs):
    """Applique les libellés et ratios calibrés (table embarquée de la puce
    puis éventuellement /etc/sensors3.conf).

    Un canal converti n'est étiqueté que si le résultat reste à ±10 % de sa
    tension nominale (quand une nominale est définie) ; sinon la lecture
    brute est conservée sous forme « inN (brute) ». Retire les sondes non
    connectées (lecture fantôme temp2 = -128 °C) et neutralise l'état des
    ventilateurs à l'arrêt.
    """
    resultats = []
    rails_par_source = {}
    for capteur in capteurs:
        if capteur["type"] == "Température":
            try:
                if float(capteur["valeur"]) <= -55:
                    continue
            except ValueError:
                pass
            resultats.append(capteur)
            continue
        if capteur["type"] == "Tension":
            source = capteur.get("source", "")
            if source not in rails_par_source:
                rails_par_source[source] = rails_pour_puce(source)
            nom = capteur["nom"]
            definition = rails_par_source[source].get(nom)
            if definition:
                libelle, ratio, nominale = definition
                try:
                    valeur_reelle = float(capteur["valeur"]) * ratio
                except (TypeError, ValueError):
                    resultats.append(capteur)
                    continue
                accepte = (nominale is None
                           or abs(valeur_reelle - nominale) <= 0.1 * nominale)
                if accepte:
                    if libelle:
                        capteur["nom"] = libelle
                    if ratio != 1.0 or nominale is not None:
                        capteur["valeur"] = f"{valeur_reelle:.2f}"
                else:
                    capteur["nom"] = f"{nom} (brute)"
            resultats.append(capteur)
            continue
        if capteur["type"] == "Ventilateur":
            if capteur["valeur"] == "0":
                capteur["etat"] = "—"
            elif capteur["nom"] == "fan1":
                capteur["nom"] = "Ventilateur CPU"
        resultats.append(capteur)
    return resultats

def frequences_cpu():
    """Fréquence actuelle (MHz) de chaque cœur logique depuis /proc/cpuinfo."""
    freqs = []
    try:
        with open("/proc/cpuinfo", "r", encoding="utf-8") as f:
            for ligne in f:
                if ligne.lower().startswith("cpu mhz"):
                    try:
                        freqs.append(float(ligne.split(":", 1)[1].strip()))
                    except (ValueError, IndexError):
                        pass
    except OSError:
        pass
    return freqs


def mesures_nvidia(executable="nvidia-smi"):
    """Données GPU NVIDIA via `nvidia-smi` (température, ventilateur,
    charge, mémoire VRAM, puissance du/des GPU). Liste vide si
    nvidia-smi est absent (pas de pilote NVIDIA) ou indisponible."""
    if shutil.which(executable) is None:
        return []
    try:
        res = subprocess.run(
            [executable,
             "--query-gpu=name,temperature.gpu,fan.speed,utilization.gpu,"
             "power.draw,memory.used,memory.total",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10)
    except Exception:
        return []
    capteurs = []
    for i, brut in enumerate(res.stdout.splitlines()):
        champs = [c.strip() for c in brut.split(",")]
        if len(champs) < 7:
            continue
        nom_gpu = champs[0] or f"GPU {i + 1}"
        prefixe = f"GPU NVIDIA — {nom_gpu}"

        try:
            temperature = float(champs[1])
        except (ValueError, TypeError, IndexError):
            pass
        else:
            if temperature > 0:
                capteurs.append({
                    "type": "Température", "nom": prefixe,
                    "valeur": f"{temperature:.0f}", "unite": "°C", "limite": "95",
                    "etat": capteur_etat(temperature >= 85, temperature / 95.0)})

        try:
            ventilo = float(champs[2])
        except (ValueError, TypeError, IndexError):
            pass
        else:
            if ventilo >= 0:
                capteurs.append({
                    "type": "Ventilateur", "nom": prefixe,
                    "valeur": f"{ventilo:.0f}", "unite": "%",
                    "limite": "100", "etat": "OK" if ventilo > 0 else "À surveiller"})

        try:
            charge = float(champs[3])
        except (ValueError, TypeError, IndexError):
            pass
        else:
            if charge >= 0:
                capteurs.append({
                    "type": "Charge", "nom": prefixe,
                    "valeur": f"{charge:.0f}", "unite": "%", "limite": "—",
                    "etat": "À surveiller" if charge >= 95 else "OK"})

        try:
            watts = float(champs[4])
        except (ValueError, TypeError, IndexError):
            pass
        else:
            if watts > 0:
                capteurs.append({
                    "type": "Puissance", "nom": prefixe,
                    "valeur": f"{watts:.1f}", "unite": "W", "limite": "—", "etat": "OK"})

        try:
            vram_utilisee = float(champs[5])
            vram_totale = float(champs[6])
        except (ValueError, TypeError, IndexError):
            pass
        else:
            if vram_totale > 0:
                ratio_vram = vram_utilisee / vram_totale
                capteurs.append({
                    "type": "Mémoire VRAM", "nom": prefixe,
                    "valeur": f"{vram_utilisee:.0f} / {vram_totale:.0f}", "unite": "MiB",
                    "limite": f"{vram_totale:.0f}",
                    "etat": "À surveiller" if ratio_vram >= 0.95 else "OK"})

    return capteurs


MOTIF_CAPTEUR_SENSORS = re.compile(
    r"^(.+?):\s+\+?(-?[\d.]+)\s*(°C|C|RPM|mV|V|A|W)\b")


def capteurs_depuis_sensors(texte=None):
    """Repli : lecture de la commande `sensors` (lm-sensors) pour les
    ventilateurs, tensions, courants et puissances non exposés par hwmon.
    Détectables après configuration par « sudo sensors-detect »."""
    if texte is None:
        if shutil.which("sensors") is None:
            return []
        try:
            res = subprocess.run(["sensors"], capture_output=True, text=True, timeout=10)
        except Exception:
            return []
        texte = res.stdout
    capteurs = []
    puce = ""
    for brut in (texte or "").splitlines():
        ligne = brut.strip()
        if not ligne:
            puce = ""
            continue
        if not brut.startswith((" ", "\t")) and ":" not in ligne:
            puce = ligne
            continue
        m = MOTIF_CAPTEUR_SENSORS.match(ligne)
        if not m:
            continue
        nom, valeur, unite = m.group(1).strip(), float(m.group(2)), m.group(3)
        if unite == "RPM":
            capteurs.append({
                "source": puce or "sensors", "type": "Ventilateur", "nom": nom,
                "valeur": f"{valeur:.0f}", "unite": "tr/min", "limite": "—",
                "etat": "OK" if valeur > 0 else "À surveiller"})
        elif unite in ("V", "mV"):
            if unite == "mV":
                valeur /= 1000
            capteurs.append({
                "source": puce or "sensors", "type": "Tension", "nom": nom,
                "valeur": f"{valeur:.3f}", "unite": "V", "limite": "—", "etat": "OK"})
        elif unite == "A":
            capteurs.append({
                "source": puce or "sensors", "type": "Courant", "nom": nom,
                "valeur": f"{valeur:.3f}", "unite": "A", "limite": "—", "etat": "OK"})
        elif unite == "W":
            capteurs.append({
                "source": puce or "sensors", "type": "Puissance", "nom": nom,
                "valeur": f"{valeur:.2f}", "unite": "W", "limite": "—", "etat": "OK"})
        elif unite in ("°C", "C"):
            capteurs.append({
                "source": puce or "sensors", "type": "Température", "nom": nom,
                "valeur": f"{valeur:.1f}", "unite": "°C", "limite": "—", "etat": "OK"})
    return capteurs


# ============================================================
# KareDiag - Zone 15 (fenêtre) : surveillance des capteurs et
# vitesse du CPU en temps réel (tableau complet + export CSV)
# ============================================================
class KCapteursWindow(DialogueAvecNettoyage):
    """Zone 15 : mesures en direct des fréquences CPU, de la charge,
    des capteurs de la carte mère (températures, ventilateurs, tensions,
    courants, puissances) et du GPU NVIDIA via nvidia-smi."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("KareDiag - Surveillance des capteurs et CPU (Zone 15)")
        self.resize(900, 640)
        self.setMinimumSize(780, 560)

        self.setStyleSheet("""
            QDialog { background-color: #181a1f; }
            QGroupBox {
                color: #00bcd4;
                font-weight: bold;
                font-size: 13px;
                border: 2px solid #3e4451;
                border-radius: 8px;
                margin-top: 12px;
                background-color: rgba(33, 37, 43, 210);
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 12px;
                padding: 0 5px;
            }
            QPushButton {
                background-color: #2188ff;
                color: white;
                border-radius: 4px;
                padding: 6px 12px;
                font-weight: bold;
                border: none;
            }
            QPushButton:hover { background-color: #006fe6; }
            QPushButton:disabled { background-color: #3b4252; color: #606b7d; }
            QLabel, QComboBox { color: #abb2bf; font-size: 12px; }
            QComboBox {
                background-color: #21252b;
                border: 1px solid #4b5263;
                border-radius: 4px;
                padding: 4px;
            }
        """)

        layout = QVBoxLayout(self)

        titre = QLabel("KareDiag - Surveillance des capteurs et vitesse du CPU (temps réel)")
        titre.setStyleSheet("font-size: 14px; font-weight: bold; color: #00bcd4;")
        titre.setAlignment(Qt.AlignCenter)
        layout.addWidget(titre)

        note = QLabel(
            "Toutes les mesures s'affichent ici sans privilèges : CPU, carte mère et GPU "
            "NVIDIA (si nvidia-smi est installé). Changez l'intervalle de rafraîchissement "
            "à tout moment ; l'export CSV enregistre le dernier instantané affiché."
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        layout_z15_ctrl = QHBoxLayout()
        self.btn_capteurs = QPushButton("▶ Démarrer la surveillance")
        self.btn_capteurs.clicked.connect(self.basculer_surveillance_capteurs)

        self.combo_capteurs_intervalle = QComboBox()
        self.combo_capteurs_intervalle.addItems(["1 s", "2 s", "5 s"])

        self.btn_capteurs_export = QPushButton("Exporter (CSV)")
        self.btn_capteurs_export.clicked.connect(self.exporter_capteurs_csv)

        self.lbl_capteurs_etat = QLabel("Surveillance arrêtée — aucune mesure.")
        self.lbl_capteurs_etat.setStyleSheet("color: #606b7d; font-style: italic;")

        layout_z15_ctrl.addWidget(self.btn_capteurs)
        layout_z15_ctrl.addWidget(QLabel("Intervalle :"))
        layout_z15_ctrl.addWidget(self.combo_capteurs_intervalle)
        layout_z15_ctrl.addWidget(self.btn_capteurs_export)
        layout_z15_ctrl.addWidget(self.lbl_capteurs_etat, stretch=1)
        layout.addLayout(layout_z15_ctrl)

        self.table_capteurs = QTableWidget(0, 6)
        self.table_capteurs.setHorizontalHeaderLabels(
            ["Capteur", "Type", "Valeur", "Unité", "Limite", "État"])
        self.table_capteurs.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table_capteurs.horizontalHeader().setStretchLastSection(True)
        self.table_capteurs.verticalHeader().setVisible(False)
        self.table_capteurs.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table_capteurs.setSelectionMode(QAbstractItemView.NoSelection)
        self.table_capteurs.setAlternatingRowColors(True)
        self.table_capteurs.setStyleSheet("""
            QTableWidget {
                background-color: #1e1e1e;
                color: #abb2bf;
                border: 1px solid #3e4451;
                border-radius: 4px;
                gridline-color: #3e4451;
                font-size: 11px;
            }
            QHeaderView::section {
                background-color: #21252b;
                color: #00bcd4;
                border: 1px solid #3e4451;
                padding: 4px;
                font-weight: bold;
            }
        """)
        layout.addWidget(self.table_capteurs)

        self.fil_capteurs = None
        self.timer_capteurs = QTimer(self)
        self.timer_capteurs.timeout.connect(self.maj_capteurs)
        self.combo_capteurs_intervalle.currentIndexChanged.connect(self.changer_intervalle_capteurs)
        self.cpu_temps_precedent = None

    def intervalle_capteurs_ms(self):
        return [1000, 2000, 5000][self.combo_capteurs_intervalle.currentIndex()]

    def changer_intervalle_capteurs(self):
        if self.timer_capteurs.isActive():
            self.timer_capteurs.start(self.intervalle_capteurs_ms())

    def basculer_surveillance_capteurs(self):
        if self.timer_capteurs.isActive():
            self.timer_capteurs.stop()
            self.btn_capteurs.setText("▶ Démarrer la surveillance")
            self.lbl_capteurs_etat.setText("Surveillance arrêtée.")
            self.lbl_capteurs_etat.setStyleSheet("color: #606b7d; font-style: italic;")
        else:
            self.timer_capteurs.start(self.intervalle_capteurs_ms())
            self.maj_capteurs()

    @staticmethod
    def mesurer_capteurs():
        """Lectures matérielles (nvidia-smi et sensors peuvent prendre
        plusieurs secondes) : exécuté dans un fil séparé."""
        capteurs = mesures_hwmon()
        types_lus = {c["type"] for c in capteurs}
        manquants = {"Ventilateur", "Tension"} - types_lus
        if manquants:
            capteurs += [c for c in capteurs_depuis_sensors()
                         if c["type"] in manquants]
        return frequences_cpu(), mesures_nvidia(), capteurs

    def temps_cpu(self):
        """(inactif, total) depuis /proc/stat, ou None si indisponible."""
        try:
            with open("/proc/stat", "r", encoding="utf-8") as f:
                valeurs = [int(v) for v in f.readline().split()[1:]]
        except (OSError, ValueError, IndexError):
            return None
        inactif = valeurs[3] + (valeurs[4] if len(valeurs) > 4 else 0)
        return inactif, sum(valeurs)

    def maj_capteurs(self):
        if self.fil_capteurs is not None:
            return  # mesure précédente pas encore finie : on saute ce tour
        self.fil_capteurs = FilDeFond(self.mesurer_capteurs)
        self.fil_capteurs.finished.connect(self.mesure_terminee)
        self.fil_capteurs.start()

    def mesure_terminee(self):
        fil, self.fil_capteurs = self.fil_capteurs, None
        if fil is None or not self.timer_capteurs.isActive():
            return  # surveillance arrêtée entre-temps
        if fil.erreur is not None:
            self.lbl_capteurs_etat.setText(f"Mesure impossible : {fil.erreur}")
            return
        self.afficher_capteurs(*fil.resultat)

    def afficher_capteurs(self, frequences, capteurs_gpu, capteurs):
        lignes = []

        for i, mhz in enumerate(frequences):
            lignes.append((f"CPU cœur {i}", "Fréquence", f"{mhz:.0f}", "MHz", "—", "—"))

        temps = self.temps_cpu()
        if temps and self.cpu_temps_precedent:
            idle_avant, total_avant = self.cpu_temps_precedent
            inactif, total = temps
            allocation = total - total_avant
            if allocation > 0:
                charge = 100.0 * (1.0 - (inactif - idle_avant) / allocation)
                etat_charge = "ALERTE" if charge >= 99.5 else ("À surveiller" if charge >= 90 else "OK")
                lignes.append(("Charge CPU (tous cœurs)", "Charge",
                               f"{charge:.0f}", "%", "—", etat_charge))
        self.cpu_temps_precedent = temps

        conseils = []
        if not any(c["type"] == "Ventilateur" for c in capteurs):
            conseils.append("ventilateurs non détectés — lancez « sudo sensors-detect » puis redémarrez")
        if not any(c["type"] == "Tension" for c in capteurs):
            conseils.append("tensions CPU non exposées par cette carte mère")

        for capteur in capteurs:
            lignes.append((capteur["nom"], capteur["type"], capteur["valeur"],
                           capteur["unite"], capteur["limite"], capteur["etat"]))
        for capteur in capteurs_gpu:
            lignes.append((capteur["nom"], capteur["type"], capteur["valeur"],
                           capteur["unite"], capteur["limite"], capteur["etat"]))

        couleurs_etat = {"OK": "#98c379", "À surveiller": "#e5c07b", "ALERTE": "#e06c75"}
        self.table_capteurs.setRowCount(len(lignes))
        for r, entree in enumerate(lignes):
            for c, contenu in enumerate(entree):
                item = QTableWidgetItem(str(contenu))
                if c == 5 and contenu in couleurs_etat:
                    item.setForeground(QBrush(QColor(couleurs_etat[contenu])))
                    item.setTextAlignment(Qt.AlignCenter)
                self.table_capteurs.setItem(r, c, item)

        texte_etat = (f"Dernière mesure : {datetime.now().strftime('%H:%M:%S')} — "
                      f"{len(frequences)} cœur(s) CPU, {len(capteurs)} capteur(s) de la carte mère"
                      + (f", {len(capteurs_gpu)} mesure(s) GPU NVIDIA." if capteurs_gpu else "."))
        if conseils:
            texte_etat += "  [i] " + ". ".join(conseils) + "."
        self.lbl_capteurs_etat.setText(texte_etat)
        self.lbl_capteurs_etat.setStyleSheet("color: #98c379; font-style: italic;")

    def exporter_capteurs_csv(self):
        if self.table_capteurs.rowCount() == 0:
            QMessageBox.information(
                self, "Aucune mesure",
                "Démarrez la surveillance pour collecter des mesures avant l'export.")
            return
        chemin, _ = QFileDialog.getSaveFileName(
            self, "Exporter les capteurs (CSV)",
            os.path.join(bureau_utilisateur(),
                         f"karediag_capteurs_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"),
            "Fichiers CSV (*.csv)")
        if not chemin:
            return
        try:
            with open(chemin, "w", encoding="utf-8") as f:
                f.write("Capteur;Type;Valeur;Unite;Limite;Etat\n")
                for r in range(self.table_capteurs.rowCount()):
                    valeurs = []
                    for c in range(self.table_capteurs.columnCount()):
                        item = self.table_capteurs.item(r, c)
                        valeurs.append(item.text() if item else "")
                    f.write(";".join(valeurs) + "\n")
            rendre_proprietaire(chemin)
            QMessageBox.information(self, "Export réalisé",
                                    f"Les données ont été enregistrées ici :\n{chemin}")
        except Exception as e:
            QMessageBox.critical(self, "Erreur",
                                 f"Erreur lors de l'export :\n{e}")

    def nettoyer_a_la_fermeture(self):
        self.timer_capteurs.stop()
        self.btn_capteurs.setText("▶ Démarrer la surveillance")
        self.lbl_capteurs_etat.setText("Surveillance arrêtée.")
        self.lbl_capteurs_etat.setStyleSheet("color: #606b7d; font-style: italic;")


# KareDiag - Audit global : score de santé, recommandations,
# export HTML, historique (portage corrigé d'OmniAudit)
# ============================================================
HISTORY_DIR = os.path.expanduser("~/.karediag")
HISTORY_FILE = os.path.join(HISTORY_DIR, "audit_history.json")


def audit_run_cmd(command, timeout=10):
    try:
        res = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
        return res.returncode == 0, res.stdout, res.stderr
    except Exception as e:
        return False, "", str(e)


# Adaptateurs USB absents de la base de smartctl (ex. Realtek RTL9201 avec
# smartmontools 7.4) : il refuse de répondre tant qu'on ne précise pas le type.
MOTIF_TYPE_SMART_INCONNU = re.compile(
    r"Unknown USB bridge|specify device type with the -d option")
TYPES_SMART_A_ESSAYER = ("sat", "sntrealtek")


def smartctl(options, disque, timeout=None):
    """Lance « smartctl <options> <disque> » et renvoie le résultat.

    Si l'adaptateur USB est inconnu, cherche le type qui permet d'identifier
    le disque (simple lecture), puis relance la commande avec ce type. Le
    premier essai n'a alors rien fait : aucun test n'est lancé deux fois.
    """
    base = prefixe_privilege() + ["smartctl"]

    def lancer(args):
        return subprocess.run(base + args + [disque], capture_output=True,
                              text=True, timeout=timeout)

    res = lancer(list(options))
    if not MOTIF_TYPE_SMART_INCONNU.search((res.stdout or "") + (res.stderr or "")):
        return res
    for type_disque in TYPES_SMART_A_ESSAYER:
        identite = lancer(["-d", type_disque, "-i"])
        if re.search(r"^Serial Number:\s*\S", identite.stdout or "", re.MULTILINE):
            return lancer(["-d", type_disque] + list(options))
    return res


def erreur_smart(res):
    """Message si smartctl n'a pas pu parler au disque, sinon None. Son code
    de retour ne suffit pas : il est aussi non nul pour un disque usé."""
    sortie = (res.stdout or "") + (res.stderr or "")
    if MOTIF_TYPE_SMART_INCONNU.search(sortie):
        return ("L'adaptateur USB de ce disque n'est pas reconnu par smartctl : "
                "SMART inaccessible.\nEssayez le disque sur un autre "
                "emplacement, un autre boîtier ou en SATA direct.\n\n" + sortie.strip())
    if not (res.stdout or "").strip():
        return sortie.strip() or "smartctl n'a retourné aucune donnée pour ce disque."
    return None


def audit_smart_status(disque):
    if not disque:
        return "Non vérifié (aucun disque sélectionné dans KareDiag)"
    if not shutil.which("smartctl"):
        return "Inconnu (smartmontools non installé)"
    try:
        out = smartctl(["-H"], disque, timeout=15).stdout or ""
    except Exception:
        out = ""
    if "PASSED" in out:
        return "PASSED"
    if "FAILED" in out:
        return "FAILED"
    return "Inconnu (privilèges refusés ou disque non supporté)"


# Systèmes de fichiers qui n'ont aucun sens dans un audit d'espace disque :
# un support Live (ISO) est en lecture seule et toujours plein à 100 % ;
# efivarfs, squashfs, etc. sont des pseudo-systèmes ou des images.
FS_IGNORES_AUDIT_ESPACE = {
    "iso9660", "udf", "squashfs", "efivarfs", "overlay", "tmpfs",
    "devtmpfs", "ramfs", "sysfs", "proc", "cgroup2", "securityfs",
}


def partitions_depuis_df(sortie_df):
    """Extrait les partitions réelles d'une sortie « df -PlT »."""
    parts = []
    for ligne in sortie_df.splitlines()[1:]:
        cols = ligne.split()
        if len(cols) < 7:
            continue
        source, type_fs, pourcent = cols[0], cols[1].lower(), cols[5]
        point = " ".join(cols[6:])
        if not point.startswith("/"):
            continue
        pct = pourcent.rstrip("%")
        if not pct.isdigit():
            continue
        if type_fs in FS_IGNORES_AUDIT_ESPACE:
            continue
        if source.startswith(("/dev/loop", "tmpfs", "udev", "overlay", "squashfs")):
            continue
        parts.append({"mountpoint": point, "filesystem": source,
                      "percent_used": int(pct)})
    return parts


def audit_partitions():
    ok, out, _ = audit_run_cmd(["df", "-PlT"])
    if not ok:
        return []
    return partitions_depuis_df(out)


def audit_secure_boot():
    if not os.path.exists("/sys/firmware/efi"):
        return {"mode": "Legacy (BIOS)", "secure_boot": None}
    efi_path = "/sys/firmware/efi/efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c"
    if os.path.exists(efi_path):
        try:
            with open(efi_path, "rb") as f:
                data = f.read()
            return {"mode": "UEFI", "secure_boot": len(data) >= 5 and data[4] == 1}
        except PermissionError:
            return {"mode": "UEFI", "secure_boot": None}
    return {"mode": "UEFI", "secure_boot": None}


def audit_ram():
    try:
        with open("/proc/meminfo", "r") as f:
            info = {}
            for ligne in f:
                cle, val = ligne.split(":", 1)
                info[cle.strip()] = int(val.strip().split()[0])
        total = info.get("MemTotal", 0)
        dispo = info.get("MemAvailable", 0)
        return {
            "total_gb": round(total / 1024**2, 2),
            "available_gb": round(dispo / 1024**2, 2),
            "percent_used": round(100 * (total - dispo) / total, 1) if total else 0,
        }
    except Exception:
        return {"total_gb": "N/A", "available_gb": "N/A", "percent_used": "N/A"}


def services_en_echec(sortie):
    """Noms des unités en échec d'une sortie « systemctl list-units --failed »
    et nombre d'unités de session Live ignorées (casper, live-boot... :
    sans gravité). Le symbole « ● » devant les unités en échec n'est pas
    un nom d'unité."""
    noms = [nom_unite_systemd(l) for l in sortie.splitlines() if l.strip()]
    propres = [n for n in noms if not unite_faux_positif_live(n)]
    return propres, len(noms) - len(propres)


def audit_failed_services():
    if not shutil.which("systemctl"):
        return {"count": 0, "services": [], "status": "systemd non disponible"}
    ok, out, _ = audit_run_cmd(["systemctl", "list-units", "--state=failed", "--no-legend", "--no-pager"])
    services, ignores = services_en_echec(out) if ok else ([], 0)
    return {"count": len(services), "services": services,
            "ignored_live": ignores, "status": "Analysé"}


def audit_firewall():
    if shutil.which("ufw"):
        ok, out, _ = audit_run_cmd(
            prefixe_privilege() + ["env", "LC_ALL=C", "ufw", "status"]
        )
        if ok and "Status:" in out:
            return {"installed": True, "active": "Status: active" in out, "name": "ufw"}
        actif, _, _ = audit_run_cmd(["systemctl", "is-active", "ufw"])
        return {"installed": True, "active": actif, "name": "ufw"}
    if shutil.which("firewall-cmd"):
        ok, out, _ = audit_run_cmd(prefixe_privilege() + ["firewall-cmd", "--state"])
        if ok and out.strip():
            return {"installed": True, "active": out.strip() == "running", "name": "firewalld"}
        actif, _, _ = audit_run_cmd(["systemctl", "is-active", "firewalld"])
        return {"installed": True, "active": actif, "name": "firewalld"}
    return {"installed": False, "active": False, "name": None}


def audit_ssh_root_login():
    chemins = sorted(glob.glob("/etc/ssh/sshd_config.d/*.conf")) + ["/etc/ssh/sshd_config"]
    if not any(os.path.exists(c) for c in chemins):
        return {"status": "SSH non installé", "permit_root_login": "Inconnu"}
    for chemin in chemins:
        if not os.path.exists(chemin):
            continue
        try:
            with open(chemin, "r") as f:
                for ligne in f:
                    ligne = ligne.strip()
                    if not ligne or ligne.startswith("#"):
                        continue
                    parts = ligne.split()
                    if len(parts) >= 2 and parts[0].lower() == "permitrootlogin":
                        return {"status": "Analysé", "permit_root_login": parts[1].lower(), "source": chemin}
        except Exception:
            continue
    return {"status": "Analysé", "permit_root_login": "Non spécifié"}


def audit_uid_zero():
    users = []
    try:
        with open("/etc/passwd", "r") as f:
            for ligne in f:
                parts = ligne.strip().split(":")
                if len(parts) >= 3 and parts[2] == "0":
                    users.append(parts[0])
    except Exception:
        return {"status": "Erreur", "root_users": []}
    return {"status": "Analysé", "root_users": users}


def audit_ports():
    ok, out, _ = audit_run_cmd(["ss", "-tuln"])
    if not ok:
        return {"status": "Non disponible", "ports": []}
    ports = []
    for ligne in out.splitlines():
        cols = ligne.split()
        if len(cols) >= 5 and cols[0] in ("tcp", "udp"):
            if (cols[0] == "tcp" and "LISTEN" in ligne) or (cols[0] == "udp" and "UNCONN" in ligne):
                ports.append({"protocol": cols[0].upper(), "address": cols[4]})
    return {"status": "Analysé", "ports": ports}


def audit_analyser(hw, sw):
    score = 100
    recs = []

    bios = hw["bios"]
    if bios["mode"] == "UEFI" and bios["secure_boot"] is False:
        score -= 15
        recs.append({"category": "Sécurité / BIOS", "level": "warning",
                     "title": "Secure Boot désactivé",
                     "description": "Le Secure Boot est désactivé dans l'UEFI.",
                     "action": "Activer le Secure Boot dans le BIOS/UEFI."})

    smart = hw["smart_status"]
    if "FAILED" in smart:
        score -= 40
        recs.append({"category": "Matériel / Stockage", "level": "critical",
                     "title": "Défaillance disque imminente (S.M.A.R.T)",
                     "description": f"État : {smart}",
                     "action": "Sauvegarder et remplacer le disque d'urgence."})
    elif "non installé" in smart:
        recs.append({"category": "Matériel / Stockage", "level": "warning",
                     "title": "Santé SMART non vérifiable",
                     "description": "smartmontools n'est pas installé.",
                     "action": "Installer smartmontools : sudo apt install smartmontools"})

    for p in hw["partitions"]:
        if p["percent_used"] > 90:
            score -= 20
            recs.append({"category": "Performance / Stockage", "level": "critical",
                         "title": f"Espace disque critique sur {p['mountpoint']}",
                         "description": f"Rempli à {p['percent_used']}% ({p['filesystem']})",
                         "action": "Nettoyer les caches et fichiers temporaires."})

    failed = sw["failed_services"]
    if failed["count"] > 0:
        score -= min(20, 5 * failed["count"])
        recs.append({"category": "Logiciel / Système", "level": "warning",
                     "title": f"{failed['count']} service(s) systemd en échec",
                     "description": f"Services : {', '.join(failed['services'])}",
                     "action": "Vérifier avec : systemctl status <service>"})

    fw = sw["firewall"]
    if not fw["installed"]:
        score -= 10
        recs.append({"category": "Sécurité / Réseau", "level": "warning",
                     "title": "Aucun pare-feu détecté",
                     "description": "Ni UFW ni firewalld ne sont installés.",
                     "action": "Installer et activer un pare-feu : sudo apt install ufw && sudo ufw enable"})
    elif not fw["active"]:
        score -= 15
        recs.append({"category": "Sécurité / Réseau", "level": "warning",
                     "title": f"Pare-feu {fw['name']} inactif",
                     "description": f"{fw['name']} est installé mais désactivé.",
                     "action": f"Activer avec : sudo {fw['name']} enable"})

    ssh = sw["ssh"]
    if ssh["permit_root_login"] == "yes":
        score -= 15
        recs.append({"category": "Sécurité / SSH", "level": "warning",
                     "title": "Connexion root SSH autorisée",
                     "description": f"PermitRootLogin yes détecté ({ssh.get('source', 'sshd_config')}).",
                     "action": "Définir PermitRootLogin no dans la configuration SSH."})

    uid_zero = sw["uid_zero"]["root_users"]
    if len(uid_zero) > 1:
        score -= 40
        recs.append({"category": "Sécurité / Utilisateurs", "level": "critical",
                     "title": "Plusieurs comptes avec les privilèges root (UID 0)",
                     "description": f"Comptes UID 0 détectés : {', '.join(uid_zero)}",
                     "action": "Vérifier et supprimer les comptes non autorisés."})

    score = max(0, min(100, score))
    return {"score": score, "recommendations": recs}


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


def audit_lire_historique():
    """Renvoie (liste, lisible).

    Fichier absent : ([], True) — premier audit, rien d'anormal.
    Fichier présent mais illisible ou de forme inattendue : ([], False).
    La distinction est essentielle : un historique corrompu ne doit pas
    être confondu avec un historique vide (voir audit_sauver_historique).
    """
    try:
        with en_tant_qu_utilisateur_original():
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                donnees = json.load(f)
    except FileNotFoundError:
        return [], True
    except Exception:
        return [], False
    if not isinstance(donnees, list):
        return [], False
    return [e for e in donnees if isinstance(e, dict)], True


def audit_charger_historique():
    return audit_lire_historique()[0]


# ============================================================
# KareDiag - Erreurs inattendues
# Avec PyQt5, une exception non rattrapée dans un bouton ou un minuteur
# ferme brutalement tout le programme, au milieu d'un clonage éventuel.
# Ce gestionnaire l'enregistre, informe l'utilisateur, et laisse
# l'application ouverte.
# ============================================================
ERREURS_LOG = os.path.join(HISTORY_DIR, "erreurs.log")
_erreur_en_cours = False


def formater_erreur_non_geree(exc_type, exc, tb):
    """Texte complet d'une erreur : date, version de KareDiag, traceback."""
    corps = "".join(traceback.format_exception(exc_type, exc, tb))
    return (f"=== {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} — "
            f"KareDiag {VERSION_APPLICATION} ===\n{corps}\n")


def resume_erreur(texte, lignes=12):
    """Fin du texte d'erreur (la plus utile), pour une boîte de dialogue."""
    tout = [l for l in texte.strip().splitlines() if l.strip()]
    if len(tout) <= lignes:
        return "\n".join(tout)
    return "...\n" + "\n".join(tout[-lignes:])


def enregistrer_erreur(texte, chemin=None, taille_max=256 * 1024):
    """Ajoute l'erreur à ~/.karediag/erreurs.log (renouvelé au-delà de 256 Ko).

    Renvoie True si l'écriture a réussi. N'échoue jamais bruyamment : un
    gestionnaire d'erreurs qui plante ne sert à rien.
    """
    chemin = chemin or ERREURS_LOG
    try:
        rendre_dossier_historique_a_utilisateur()
        with en_tant_qu_utilisateur_original():
            os.makedirs(os.path.dirname(chemin), exist_ok=True)
            try:
                if os.path.getsize(chemin) > taille_max:
                    os.replace(chemin, chemin + ".1")
            except OSError:
                pass
            with open(chemin, "a", encoding="utf-8") as f:
                f.write(texte)
        return True
    except Exception:
        return False


def gerer_exception_non_geree(exc_type, exc, tb):
    """sys.excepthook de KareDiag : enregistre, informe, ne ferme rien."""
    global _erreur_en_cours
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc, tb)
        return
    texte = formater_erreur_non_geree(exc_type, exc, tb)
    try:
        sys.stderr.write(texte)
    except Exception:
        pass
    enregistrer_erreur(texte)
    if _erreur_en_cours:
        return  # une boîte est déjà ouverte : pas de cascade de fenêtres
    _erreur_en_cours = True
    try:
        if QApplication.instance() is not None:
            QMessageBox.critical(
                None, "Erreur inattendue",
                "Une erreur inattendue s'est produite. KareDiag reste ouvert, "
                "mais l'action en cours a pu échouer : vérifiez son résultat "
                "avant de continuer.\n\n"
                f"Détails enregistrés dans :\n{ERREURS_LOG}\n\n"
                + resume_erreur(texte))
    except Exception:
        pass
    finally:
        _erreur_en_cours = False


def audit_mettre_de_cote_historique():
    """Renomme un historique illisible pour le conserver au lieu de l'écraser."""
    horodatage = datetime.now().strftime("%Y%m%d_%H%M%S")
    try:
        with en_tant_qu_utilisateur_original():
            os.replace(HISTORY_FILE, f"{HISTORY_FILE}.corrompu-{horodatage}")
    except OSError:
        pass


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


def audit_sauver_historique(score, nb_critiques, nb_avertissements, fichier=None):
    rendre_dossier_historique_a_utilisateur()
    with en_tant_qu_utilisateur_original():
        os.makedirs(HISTORY_DIR, exist_ok=True)
    hist, lisible = audit_lire_historique()
    if not lisible:
        audit_mettre_de_cote_historique()
    hist.append({"date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                 "score": score, "critiques": nb_critiques,
                 "avertissements": nb_avertissements, "fichier": fichier})
    hist = hist[-50:]
    with en_tant_qu_utilisateur_original():
        ecrire_json_atomique(HISTORY_FILE, hist)
    audit_nettoyer_rapports()


# ============================================================
# KareDiag - Zone 10 : comparaison de rapports d'audit
# ============================================================
AUDITS_DIR = os.path.join(HISTORY_DIR, "audits")


def audit_sauver_rapport_complet(resultat):
    """Archive le rapport d'audit complet (recommandations incluses).

    Alimente la comparaison avant/après de la Zone 10.
    Renvoie le chemin du fichier JSON créé."""
    rendre_dossier_historique_a_utilisateur()
    chemin = os.path.join(
        AUDITS_DIR,
        f"audit_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    )
    with en_tant_qu_utilisateur_original():
        os.makedirs(AUDITS_DIR, exist_ok=True)
        ecrire_json_atomique(chemin, resultat)
    return chemin


def audit_charger_rapport(chemin):
    """Charge un rapport d'audit complet ; None si absent ou illisible."""
    if not chemin or not os.path.isfile(chemin):
        return None
    try:
        with en_tant_qu_utilisateur_original():
            with open(chemin, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        return None


def rapports_audit_a_supprimer(chemins, gardes, conserver=50):
    """Rapports complets à supprimer (fonction pure, testable).

    On ne supprime qu'un rapport qui n'est ni cité par l'historique ni
    parmi les « conserver » plus récents (le nom contient la date). Ainsi
    un historique perdu ou abîmé n'entraîne plus l'effacement de tous les
    anciens rapports.
    """
    recents = set(sorted(chemins, key=os.path.basename)[-conserver:])
    return [c for c in chemins if c not in gardes and c not in recents]


def audit_nettoyer_rapports():
    """Supprime les rapports complets devenus inutiles (voir ci-dessus)."""
    try:
        hist, lisible = audit_lire_historique()
        if not lisible:
            return
        gardes = {e.get("fichier") for e in hist}
        with en_tant_qu_utilisateur_original():
            chemins = glob.glob(os.path.join(AUDITS_DIR, "audit_*.json"))
            for chemin in rapports_audit_a_supprimer(chemins, gardes):
                os.remove(chemin)
    except Exception:
        pass


def couleur_score_audit(score):
    """Couleur standardisée de l'affichage du score /100."""
    if score >= 80:
        return "#98c379"
    if score >= 50:
        return "#e5c07b"
    return "#e06c75"


# ============================================================
# KareDiag - Utilitaires communs (Zones 3 et 4)
# ============================================================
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


class SuiviDdrescue:
    """Extrait la progression des 7 lignes que ddrescue réaffiche chaque
    seconde, pour l'afficher à un endroit fixe au lieu de remplir le journal."""

    MOTIF_ETAT = re.compile(
        r"^(ipos:|opos:|non-tried:|pct rescued:|time since last|rescued:.*run time:)")
    MOTIF_PHASE = re.compile(r"^(Copying|Trimming|Scraping|Retrying)\b")
    CHAMPS = {
        "copie": r"^rescued:\s*(.+?),", "pourcent": r"pct rescued:\s*([\d.]+)%",
        "debit": r"current rate:\s*([^,]+)", "moyenne": r"average rate:\s*([^,]+)",
        "reste": r"remaining time:\s*([^,]+)", "duree": r"run time:\s*([^,]+)",
        "erreurs": r"read errors:\s*(\d+)", "illisible": r"bad-sector:\s*([^,]+)",
    }

    def __init__(self):
        self.valeurs = {}
        self.phase = None
        self.fragment = ""

    def recevoir(self, texte):
        """Absorbe un morceau de sortie ; renvoie les lignes à journaliser."""
        lignes = re.split(r"[\r\n]", self.fragment + texte)
        self.fragment = lignes.pop()  # ligne peut-être incomplète
        return [x for x in map(self.traiter, lignes) if x]

    def terminer(self):
        ligne, self.fragment = self.fragment, ""
        reste = self.traiter(ligne)
        return [reste] if reste else []

    def traiter(self, ligne):
        ligne = ligne.strip()
        debut = ligne.find("ddrescue: ")
        if debut >= 0:  # erreur, même collée au bout d'une ligne d'état
            return ligne[debut:]
        if ligne == "Press Ctrl-C to interrupt":
            return None  # sans objet ici : il y a un bouton « Arrêter »
        if self.MOTIF_PHASE.match(ligne):
            if ligne == self.phase:
                return None
            self.phase = ligne
            return ligne
        if not self.MOTIF_ETAT.match(ligne):
            return ligne
        for nom, motif in self.CHAMPS.items():
            trouve = re.search(motif, ligne)
            if trouve:
                self.valeurs[nom] = trouve.group(1).strip()
        return None

    def pourcent(self):
        try:
            return float(self.valeurs["pourcent"])
        except (KeyError, ValueError):
            return 0.0

    def resume(self):
        def v(nom):
            valeur = self.valeurs.get(nom, "n/a")
            valeur = re.sub(r"\b([kMGT]?)B\b", r"\1o", valeur)
            return "?" if valeur == "n/a" else valeur
        return (f"Copié : {v('copie')} ({v('pourcent')} %)   —   Débit : {v('debit')} "
                f"(moyenne {v('moyenne')})\nÉcoulé : {v('duree')}   —   Reste : {v('reste')}   —   "
                f"Erreurs de lecture : {v('erreurs')}   —   Illisible : {v('illisible')}")


def disque_parent(chemin_bloc):
    try:
        res = subprocess.run(["lsblk", "-rno", "PKNAME", chemin_bloc], capture_output=True, text=True)
        nom = res.stdout.strip().splitlines()[0].strip() if res.stdout.strip() else ""
        return f"/dev/{nom}" if nom else None
    except Exception:
        return None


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


# ============================================================
# KareDiag - Journal ddrescue (Zone 4) : reprise d'un clonage interrompu
# ddrescue sait reprendre là où il s'est arrêté, à condition de retrouver
# le MÊME journal (« mapfile »). Le nom du journal est donc déterminé par
# la source et la destination, et non plus par l'heure de lancement.
# ============================================================
# Délai laissé à ddrescue pour vider son cache disque et enregistrer son
# journal après SIGTERM, avant l'arrêt forcé. Sur un disque USB lent, cette
# étape dure couramment 20 s : un délai trop court fait perdre la progression
# depuis le dernier enregistrement du journal.
DELAI_ARRET_DDRESCUE_MS = 60000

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


DOSSIER_CLONAGES = os.path.join(HISTORY_DIR, "clonages")


def identite_depuis_lsblk(chemin, sortie):
    """Identité d'un périphérique d'après « lsblk -dnr -o SERIAL,WWN,SIZE,MODEL ».

    Avec un numéro de série ou un WWN, l'identité ne dépend PAS du nom
    (/dev/sda ou /dev/sdb change d'un branchement à l'autre) : un clonage
    interrompu est retrouvé quel que soit le nom reçu au rebranchement. Sans
    numéro de série (clés bon marché), le nom entre dans l'identité : deux
    clés identiques ne doivent pas être confondues.

    En mode « brut », un champ vide est une chaîne vide entre deux espaces :
    on découpe donc sur l'espace simple, sans retirer les espaces du début."""
    lignes = sortie.strip("\n").splitlines()
    ligne = lignes[0] if lignes else ""
    champs = ligne.split(" ")
    if len(champs) >= 4 and (champs[0] or champs[1]):
        return "bloc:" + ligne
    return f"bloc-sans-serie:{chemin}:{ligne}"


def identite_peripherique(chemin):
    try:
        res = subprocess.run(
            ["lsblk", "-dnr", "-o", "SERIAL,WWN,SIZE,MODEL", chemin],
            capture_output=True, text=True, timeout=15)
        return identite_depuis_lsblk(chemin, res.stdout)
    except Exception:
        return "inconnue"


def identite_source_clonage(src):
    """Texte qui identifie la source : un autre disque, ou une image modifiée,
    ne doit jamais reprendre le journal d'un clonage précédent."""
    try:
        if os.path.isfile(src):
            st = os.stat(src)
            return f"fichier:{st.st_size}:{st.st_mtime_ns}"
    except OSError:
        return "inconnue"
    return identite_peripherique(src)


def identite_destination_clonage(dst):
    """Identité de la destination : un disque (par son numéro de série) ou le
    chemin d'une image (dont la taille change pendant l'écriture)."""
    try:
        if stat.S_ISBLK(os.stat(dst).st_mode):
            return identite_peripherique(dst)
    except OSError:
        pass
    return "fichier:" + os.path.abspath(dst)


def cle_clonage(identite_src, identite_dst, taille_src):
    """Clé courte et stable d'un clonage (identités de source et de
    destination, taille de la source)."""
    brut = "\0".join([str(identite_src), str(identite_dst), str(taille_src)])
    return hashlib.sha256(brut.encode("utf-8", "replace")).hexdigest()[:16]


# Empreinte du début de la source : si elle a changé entre l'interruption et
# la reprise (disque reformaté, modifié), reprendre mélangerait deux contenus.
TAILLE_EMPREINTE_SOURCE = 1024 * 1024


def empreinte_debut_source(src):
    """SHA-256 du premier Mo de la source (None si illisible)."""
    try:
        with open(src, "rb") as f:
            return hashlib.sha256(f.read(TAILLE_EMPREINTE_SOURCE)).hexdigest()
    except OSError:
        return None


def source_modifiee(enregistree, actuelle):
    """Vrai seulement si les deux empreintes existent et diffèrent."""
    return bool(enregistree and actuelle and enregistree != actuelle)


def chemin_empreinte(journal):
    return journal + ".empreinte"


def lire_empreinte_clonage(journal):
    try:
        with en_tant_qu_utilisateur_original():
            with open(chemin_empreinte(journal), "r", encoding="ascii") as f:
                texte = f.read().strip()
        return texte if re.fullmatch(r"[0-9a-f]{64}", texte) else None
    except (OSError, UnicodeDecodeError):
        return None


def ecrire_empreinte_clonage(journal, empreinte):
    """Enregistre l'empreinte à côté du journal ; renvoie une erreur ou None."""
    if not empreinte:
        return None
    try:
        with en_tant_qu_utilisateur_original():
            with open(chemin_empreinte(journal), "w", encoding="ascii") as f:
                f.write(empreinte + "\n")
    except OSError as e:
        return str(e)
    return None


def analyser_journal_ddrescue(texte):
    """Résume un journal ddrescue : {"recupere", "total", "restant"} en octets.

    « restant » compte ce que ddrescue n'a pas fini d'essayer ; les zones
    déclarées illisibles (« - ») n'en font pas partie.

    Format : commentaires « # », puis une ligne d'état courant, puis des
    lignes « position taille statut » (statut « + » = récupéré). Renvoie
    None si le journal est vide ou illisible.
    """
    lignes = [l.strip() for l in texte.splitlines()
              if l.strip() and not l.lstrip().startswith("#")]
    recupere = total = restant = 0
    for ligne in lignes[1:]:  # la 1re ligne est l'état courant
        champs = ligne.split()
        if len(champs) < 3 or len(champs[2]) != 1 or champs[2] not in "?*/-+":
            continue
        try:
            taille = int(champs[1], 0)
        except ValueError:
            continue
        total += taille
        if champs[2] == "+":
            recupere += taille
        elif champs[2] != "-":
            restant += taille
    if total <= 0:
        return None
    return {"recupere": recupere, "total": total, "restant": restant}


def bilan_clonage(etat):
    """Verdict d'un clonage que ddrescue a mené à son terme (fonction pure).

    ddrescue renvoie le code 0 même quand des zones sont restées illisibles :
    seul son journal dit si la copie est complète. Renvoie None si elle l'est,
    sinon l'avertissement à afficher.
    """
    conseil = ("Gardez le disque d'origine : ne l'effacez pas, ne le jetez pas, "
               "et évitez de vous en servir.")
    if etat is None:
        return ("Le journal de ddrescue est illisible : KareDiag ne peut pas "
                "confirmer que la copie est complète.\n\n" + conseil)
    perdu = etat["total"] - etat["recupere"]
    if perdu <= 0:
        return None
    # Arrondi vers le bas : une copie incomplète n'est jamais « 100 % ».
    pourcent = etat["recupere"] * 10000 // etat["total"] / 100
    return (f"{taille_humaine(perdu)} n'ont pas pu être lus sur "
            f"{taille_humaine(etat['total'])} ({pourcent:.2f} % récupérés).\n"
            "Des fichiers de la copie peuvent être abîmés ou manquants.\n\n"
            + conseil)


def decision_reprise(etat, image_existe, destination_fichier):
    """Que faire d'un journal trouvé ? (fonction pure)

    "neuf"             : pas de journal exploitable, clonage normal
    "reprise_possible" : clonage interrompu, on peut le reprendre
    "incomplet"        : clonage allé au bout, il ne manque que des zones
                         illisibles : reprendre ne relirait rien
    "termine"          : le clonage précédent était complet : on repart à neuf
    "journal_orphelin" : le journal existe mais l'image a disparu : inutilisable
                         (ddrescue croirait les données déjà copiées)
    """
    if etat is None:
        return "neuf"
    if destination_fichier and not image_existe:
        return "journal_orphelin"
    if etat["recupere"] >= etat["total"]:
        return "termine"
    if etat.get("restant") == 0:
        return "incomplet"
    return "reprise_possible"


def preparer_journal_clonage(src, dst, taille_src):
    """Prépare ~/.karediag/clonages et renvoie (chemin_journal, erreur).

    Tout se fait sous l'identité de l'utilisateur ; un dossier ou un journal
    qui serait un lien symbolique est refusé (ddrescue, lui, écrit en root).
    """
    journal = os.path.join(
        DOSSIER_CLONAGES,
        "ddrescue_" + cle_clonage(identite_source_clonage(src),
                                  identite_destination_clonage(dst),
                                  taille_src) + ".log")
    try:
        rendre_dossier_historique_a_utilisateur()
        with en_tant_qu_utilisateur_original():
            os.makedirs(DOSSIER_CLONAGES, exist_ok=True)
            if os.path.islink(DOSSIER_CLONAGES) or not os.path.isdir(DOSSIER_CLONAGES):
                return None, f"{DOSSIER_CLONAGES} n'est pas un dossier ordinaire."
            if os.path.islink(journal):
                os.remove(journal)  # supprime le lien lui-même, jamais sa cible
    except OSError as e:
        return None, str(e)
    return journal, None


def lire_etat_journal_clonage(journal):
    """Analyse un journal existant (None s'il est absent ou illisible)."""
    try:
        with en_tant_qu_utilisateur_original():
            with open(journal, "r", encoding="utf-8", errors="replace") as f:
                return analyser_journal_ddrescue(f.read())
    except OSError:
        return None


def supprimer_journal_clonage(journal):
    """Supprime un journal ; renvoie un message d'erreur ou None."""
    for fichier in (journal, chemin_empreinte(journal)):
        try:
            with en_tant_qu_utilisateur_original():
                os.remove(fichier)
        except FileNotFoundError:
            pass
        except OSError as e:
            return str(e)
    return None


# Écriture directe (O_DIRECT) : sans elle, ddrescue remplit la mémoire vive
# de données en attente d'écriture, et tout le PC (souris et clavier compris)
# se bloque le temps que le disque lent les absorbe. Les écritures directes
# n'étant pas regroupées par le noyau, on copie par blocs de 256 Kio
# (512 secteurs) au lieu de 64.
OPTIONS_DDRESCUE_DIRECT = ["--odirect", "--cluster-size=512"]


def ecriture_directe_possible(destination, est_fichier):
    """La destination accepte-t-elle des écritures directes de 512 octets
    (taille de secteur de ddrescue) ? Refusé par certains systèmes de
    fichiers et par les disques à secteurs logiques de 4096 octets."""
    if not est_fichier:
        nom = os.path.basename(os.path.realpath(destination))
        base = os.path.join("/sys/class/block", nom)
        for chemin in (os.path.join(base, "queue/logical_block_size"),
                       os.path.join(os.path.dirname(os.path.realpath(base)),
                                    "queue/logical_block_size")):
            try:
                with open(chemin, encoding="ascii") as f:
                    return int(f.read()) == 512
            except (OSError, ValueError):
                continue
        return False
    essai = None
    try:
        fd, essai = tempfile.mkstemp(prefix=".karediag_essai_",
                                     dir=os.path.dirname(destination) or ".")
        os.close(fd)
        fd = os.open(essai, os.O_WRONLY | os.O_DIRECT)
        try:
            with mmap.mmap(-1, mmap.PAGESIZE) as tampon:
                with memoryview(tampon) as vue, vue[:512] as secteur:
                    return os.write(fd, secteur) == 512
        finally:
            os.close(fd)
    except OSError:
        return False
    finally:
        if essai:
            with contextlib.suppress(OSError):
                os.remove(essai)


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


TAILLE_BLOC_COPIE = 4 * 1024 * 1024
# Au-delà, on attend que le disque ait réellement écrit : sinon la mémoire
# se remplit de données en attente et tout le PC ralentit.
OCTETS_AVANT_ECRITURE_REELLE = 32 * 1024 * 1024


def ecrire_reellement(fichier):
    """Force l'écriture sur le disque puis libère la mémoire cache."""
    fichier.flush()
    try:
        os.fdatasync(fichier.fileno())
        os.posix_fadvise(fichier.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
    except OSError as e:
        # Fonction absente de certains systèmes de fichiers : sans gravité.
        # Une vraie erreur (disque plein, panne) est transmise.
        if e.errno not in (errno.EINVAL, errno.ENOSYS, errno.EOPNOTSUPP):
            raise


def copier_fichier_par_blocs(source, cible, doit_arreter=None, apres_bloc=None,
                             taille_bloc=TAILLE_BLOC_COPIE):
    """Copie un fichier par blocs (métadonnées conservées, comme copy2).

    Entre deux blocs, appelle apres_bloc() (pour garder l'interface vivante)
    puis doit_arreter() : si celle-ci est vraie, la copie s'arrête et le
    fichier incomplet est supprimé. Renvoie True si la copie est complète,
    False si elle a été interrompue ; les erreurs de lecture ou d'écriture
    sont propagées à l'appelant.
    """
    interrompu = False
    en_attente = 0
    with open(source, "rb") as src, open(cible, "xb") as dst:
        while True:
            bloc = src.read(taille_bloc)
            if not bloc:
                break
            dst.write(bloc)
            en_attente += len(bloc)
            if en_attente >= OCTETS_AVANT_ECRITURE_REELLE:
                ecrire_reellement(dst)
                en_attente = 0
            if apres_bloc:
                apres_bloc()
            if doit_arreter and doit_arreter():
                interrompu = True
                break
        if not interrompu and en_attente >= 1024 * 1024:
            ecrire_reellement(dst)
    if interrompu:
        try:
            os.remove(cible)
        except OSError:
            pass
        return False
    shutil.copystat(source, cible)
    return True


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


# ============================================================
# KareDiag - Zone 17 : Sauvetage de documents (helpers purs)
# Recherche par formats et copie vers un disque annexe pour
# récupérer les données d'un disque fatigué avant sa mort.
# ============================================================

FAMILLES_FORMATS = [
    ("Images", [".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp",
                ".tiff", ".tif", ".svg", ".svgz", ".xcf"]),
    ("Documents", [".pdf", ".doc", ".docx", ".odt", ".xls", ".xlsx",
                   ".ods", ".ppt", ".pptx", ".odp", ".txt", ".rtf", ".csv"]),
    ("Audio", [".mp3", ".wav", ".flac", ".m4a", ".ogg", ".opus",
               ".aif", ".aiff", ".dsf", ".dff", ".ape", ".wv", ".wma"]),
    ("Vidéo", [".mp4", ".avi", ".mkv", ".mov", ".wmv", ".mpg", ".mpeg", ".mts"]),
    ("Archives", [".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz"]),
    ("E-mails et bases", [".pst", ".eml", ".dbx", ".mbox"]),
]

# Dossiers système exclus de la recherche (insensible à la casse).
# Ils ne sont écartés qu'À LA RACINE du disque exploré : un dossier
# personnel « dev », « lib » ou « run » situé plus bas doit rester visible.
DOSSIERS_SYSTEME_EXCLUS = {
    "windows", "program files", "program files (x86)", "programdata",
    "$recycle.bin", "system volume information",
    "proc", "sys", "dev", "run", "var", "usr", "bin", "sbin",
    "lib", "lib32", "lib64", "libx32", "boot", "etc", "opt",
    "snap", "flatpak", "tmp", ".snapshots",
}

# Données d'applications Windows : écartées à tout niveau
# (C:\Users\<nom>\AppData ne se trouve pas à la racine).
DOSSIERS_SYSTEME_PARTOUT = {"appdata"}

# Corbeilles (.trash* : .Trash, .Trash-1000, .Trashes... et tout dossier
# « trash »), exclues par défaut : elles contiennent des fichiers que
# l'utilisateur a volontairement supprimés. La Zone 17 permet toutefois
# de les inclure (case « Inclure les corbeilles »).
CORBEILLES_EXCLUES = {
    ".trash*", "trash",
}

POINT_MONTAGE_SAUVETAGE = "/mnt/karediag_sauvetage"


def options_montage_lecture_seule(fstype):
    """Options de « mount » pour une lecture VRAIMENT sans écriture.

    « -o ro » seul ne suffit pas : ext3/ext4 rejoue son journal au montage
    et XFS rejoue son log, ce qui ÉCRIT sur un disque peut-être mourant.
    « noload » (ext) et « norecovery » (xfs) l'en empêchent.
    """
    fstype = (fstype or "").strip().lower()
    if fstype in ("ext3", "ext4"):
        return "ro,noload"
    if fstype == "xfs":
        return "ro,norecovery"
    return "ro"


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


def normaliser_extensions(texte):
    """Transforme un texte libre ("jpg, PNG; heic") en ensemble {".jpg", ".png", ".heic"}."""
    extensions = set()
    for morceau in texte.replace(",", " ").replace(";", " ").split():
        morceau = morceau.strip().lower().lstrip(".")
        if not morceau:
            continue
        if all(c.isalnum() or c in "_-" for c in morceau):
            extensions.add("." + morceau)
    return extensions


def extensions_familles_actives(cases, perso=""):
    """cases : {nom_de_famille: bool} + extensions personnalisées → ensemble."""
    ens = set()
    for nom, exts in FAMILLES_FORMATS:
        if cases.get(nom):
            ens.update(e.lower() for e in exts)
    ens.update(normaliser_extensions(perso))
    return ens


def est_dossier_systeme(chemin, racine):
    """True si le chemin est dans un dossier système (même règle que find)."""
    try:
        relatif = os.path.relpath(chemin, racine)
    except ValueError:
        return False
    composants = [c.lower() for c in relatif.split(os.sep)]
    if composants and composants[0] in DOSSIERS_SYSTEME_EXCLUS:
        return True
    return any(c in DOSSIERS_SYSTEME_PARTOUT for c in composants)


def dossiers_systeme_ignores(racine):
    """Dossiers de la racine que la recherche va ignorer (pour en informer)."""
    try:
        noms = os.listdir(racine)
    except OSError:
        return []
    return sorted(n for n in noms
                  if n.lower() in DOSSIERS_SYSTEME_EXCLUS
                  and os.path.isdir(os.path.join(racine, n)))


def nom_destination_unique(chemin):
    """Ajoute _1, _2... avant l'extension si le fichier existe déjà."""
    if not os.path.exists(chemin):
        return chemin
    base, ext = os.path.splitext(chemin)
    indice = 1
    while os.path.exists(f"{base}_{indice}{ext}"):
        indice += 1
    return f"{base}_{indice}{ext}"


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


def construire_args_recherche(racine, extensions, exclure_systeme=True,
                              exclure_corbeilles=True):
    """Construit la liste d'arguments de find (fonction pure, testable).

    Prune les dossiers système et (sauf demande explicite) les corbeilles,
    puis imprime les fichiers dont le nom correspond à l'une des
    extensions (insensible à la casse).
    """
    if not racine or not extensions:
        return None
    # Sans barre finale, pour que « racine + / + nom » corresponde aux
    # chemins affichés par find (pour « / », le préfixe est vide).
    racine = racine.rstrip("/") or "/"
    args = ["find", racine]
    if exclure_systeme:
        # Dossiers système : seulement directement sous la racine.
        # -ipath interprète * ? [ \ comme des jokers : on les neutralise.
        prefixe = re.sub(r"([\\*?\[])", r"\\\1", racine.rstrip("/"))
        args += ["(", "-type", "d", "("]
        for i, nom in enumerate(sorted(DOSSIERS_SYSTEME_EXCLUS)):
            if i:
                args += ["-o"]
            args += ["-ipath", prefixe + "/" + nom]
        args += [")", "-prune", ")", "-o"]
        # Données d'applications : à tout niveau.
        args += ["(", "-type", "d", "("]
        for i, nom in enumerate(sorted(DOSSIERS_SYSTEME_PARTOUT)):
            if i:
                args += ["-o"]
            args += ["-iname", nom]
        args += [")", "-prune", ")", "-o"]
    if exclure_corbeilles:
        args += ["(", "-type", "d", "("]
        for i, nom in enumerate(sorted(CORBEILLES_EXCLUES)):
            if i:
                args += ["-o"]
            args += ["-iname", nom]
        args += [")", "-prune", ")", "-o"]
    args += ["-type", "f", "("]
    for i, ext in enumerate(sorted(extensions)):
        if i:
            args += ["-o"]
        args += ["-iname", "*" + ext]
    args += [")", "-print"]
    return args


def planifier_copies(resultats, racine, destination, garder_arbo):
    """Calcule la liste des copies [(source, cible)] avec dédoublonnage à plat.

    resultats : liste de chemins ; renvoie [(source, cible, taille)] et la
    liste des fichiers introuvables depuis la recherche.
    """
    copies = []
    introuvables = []
    occupes = set()
    for chemin in resultats:
        taille = None
        try:
            taille = os.stat(chemin).st_size
        except OSError:
            introuvables.append(chemin)
            continue
        if garder_arbo:
            try:
                relatif = os.path.relpath(chemin, racine)
            except ValueError:
                relatif = os.path.basename(chemin)
            cible = os.path.join(destination, relatif)
        else:
            cible = os.path.join(destination, os.path.basename(chemin))
        # Dédoublonnage simulé : la copie réelle utilisera nom_destination_unique
        if not garder_arbo:
            base, ext = os.path.splitext(cible)
            indice = 1
            while cible.lower() in occupes:
                cible = f"{base}_{indice}{ext}"
                indice += 1
        occupes.add(cible.lower())
        copies.append((chemin, cible, taille))
    return copies, introuvables


def mesurer_fichiers(chemins):
    """[(chemin, taille)] des fichiers accessibles, et nombre d'inaccessibles."""
    resultats = []
    inaccessibles = 0
    for chemin in chemins:
        if not chemin:
            continue
        try:
            resultats.append((chemin, os.stat(chemin).st_size))
        except OSError:
            inaccessibles += 1
    return resultats, inaccessibles


def copier_fichiers(copies, doit_arreter, avancement, log_fn):
    """Copie [(source, cible, taille)] en sautant les fichiers illisibles.

    Conçue pour un fil séparé : ne touche à aucun objet graphique. Tient à
    jour avancement = [fichiers traités, octets copiés]. Renvoie (nombre
    copié, octets copiés, erreurs, chemins à rendre à l'utilisateur).
    """
    copies_ok = 0
    octets_ok = 0
    erreurs = []
    a_rendre = []
    total = len(copies)
    for i, (source, cible, taille) in enumerate(copies, 1):
        if doit_arreter():
            log_fn(f"Sauvetage interrompu à la demande ({i - 1}/{total} fichiers traités).")
            break
        cible_finale = None
        try:
            dossier_cible = os.path.dirname(cible)
            if dossier_cible and not os.path.isdir(dossier_cible):
                os.makedirs(dossier_cible, exist_ok=True)
                a_rendre.append(dossier_cible)
            cible_finale = nom_destination_unique(cible)
            if not copier_fichier_par_blocs(source, cible_finale,
                                            doit_arreter=doit_arreter):
                # Fichier incomplet déjà supprimé : on s'arrête là.
                log_fn(f"Sauvetage interrompu à la demande "
                       f"({i - 1}/{total} fichiers traités en entier).")
                break
            a_rendre.append(cible_finale)
            copies_ok += 1
            octets_ok += taille
        except Exception as e:
            erreurs.append(f"{source} — {e}")
            # Une copie interrompue laisse un fichier tronqué qui
            # ressemble à un fichier valide : on le supprime. Son nom
            # a été choisi inexistant (nom_destination_unique), donc
            # ce n'est jamais un fichier préexistant de l'utilisateur.
            if cible_finale and os.path.isfile(cible_finale):
                with contextlib.suppress(OSError):
                    os.remove(cible_finale)
            if len(erreurs) <= 50:
                log_fn(f"⚠ ILLISIBLE, sauté : {source}")
        avancement[0] = i
        avancement[1] = octets_ok
    return copies_ok, octets_ok, erreurs, a_rendre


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


# ============================================================
# KareDiag - Guide de récupération de données (Zone 16)
# Contenu HTML statique (fonction pure, testable sans Qt).
# ============================================================

def html_guide_recuperation():
    """Contenu du guide : vrai/faux du formatage, réflexes, protocole."""
    return """
<div style='color:#abb2bf; font-size:12px;'>
<p style='color:#00bcd4; font-size:14px; font-weight:bold;'>Guide : récupérer des données — ce qu'il faut savoir AVANT d'agir</p>

<p style='color:#e5c07b; font-size:13px; font-weight:bold;'>⚠️ Règle n°1 : NE RIEN ÉCRIRE sur le disque en détresse</p>
<ul>
<li>Pas d'installation de logiciel, pas de téléchargement, pas de photo, rien.</li>
<li>Chaque octet écrit peut écraser définitivement un fichier encore récupérable.</li>
<li>Ne re-formatez JAMAIS « pour réparer » : un formatage rapide de plus ne détruit pas les données, mais un formatage complet les efface pour de bon.</li>
<li>Idéal : éteindre la machine et travailler depuis une session de secours (votre clé KareDiag !).</li>
</ul>

<p style='color:#e5c07b; font-size:13px; font-weight:bold;'>Le vrai/faux du formatage</p>
<table width='100%' cellpadding='4' cellspacing='0' border='1' style='border-color:#3e4451;'>
<tr style='color:#00bcd4;'><td><b>Situation</b></td><td><b>Ce qui s'est réellement passé</b></td><td><b>Récupérable ?</b></td></tr>
<tr><td>Formatage <b>rapide</b> (défaut Windows)</td><td>Seule la table des fichiers (l'index !) est effacée. Les données sont toujours sur le disque, comme un livre dont on aurait arraché le sommaire.</td><td style='color:#98c379;'><b>OUI, de bons espoirs</b></td></tr>
<tr><td>Formatage <b>complet</b> (Windows récent)</td><td>Windows a écrit des zéros sur tout le disque.</td><td style='color:#d16969;'>Très difficile, réservé aux laboratoires</td></tr>
<tr><td>HDD effacé <b>puis réutilisé</b></td><td>Les nouvelles données ont écrasé des secteurs.</td><td style='color:#e5c07b;'>Partiel : ce qui n'a pas été réécrit</td></tr>
<tr><td><b>SSD</b> effacé</td><td>Le TRIM purge les blocs libres en arrière-plan, sous quelques jours.</td><td style='color:#d16969;'>Quasiment impossible après coup</td></tr>
</table>

<p style='color:#e5c07b; font-size:13px; font-weight:bold;'>Le protocole recommandé (dans l'ordre)</p>
<ol>
<li><b>Arrêter d'utiliser le disque</b> (règle n°1).</li>
<li><b>Zone 5 — Lecture SMART</b> : le diagnostic de santé (secteurs réalloués, erreurs). C'est lui qui décide de la suite.</li>
<li><b>Disque qui rame, cliquette ou affiche des secteurs défectueux ? → Zone 4 : cloner en image .img</b> (ddrescue). Ensuite on travaille EXCLUSIVEMENT sur l'image : l'original ne reçoit plus un seul accès. C'est la règle d'or des professionnels.</li>
<li><b>Zone 3 — TestDisk</b> : tente de reconstruire la table effacée → le disque (ou l'image) retrouve ses fichiers comme avant. Le jackpot.</li>
<li><b>Zone 3 — PhotoRec</b> : si la table est perdue, il scanne les secteurs bruts à la recherche de signatures (JPEG, PDF, MP3…) et reforge les fichiers un par un. Noms perdus (f123456.jpg) mais contenu sauvé.</li>
<li><b>Zone 17 — Sauvetage de documents</b> : sur le disque monté en lecture seule (ou sur l'image), copie filtrée par formats vers un disque annexe sain, avec rapport.</li>
<li><b>Restituer</b> : vérifiez les fichiers importants, remettez-les au propriétaire AVEC le rapport (fichiers sauvés / fichiers perdus).</li>
</ol>

<p style='color:#e5c07b; font-size:13px; font-weight:bold;'>Cloner vers un disque plus petit ?</p>
<p>La Zone 4 copie <b>secteur par secteur</b> : la destination doit être <b>au moins aussi grande que la source</b>, même si celle-ci est presque vide. Pour ne copier que les données utilisées vers un disque plus petit (par exemple 400 Go de données d'un disque de 1 To vers un disque de 750 Go), utilisez <b>Clonezilla</b>, conçu pour ce « clonage intelligent ». Sur un disque défaillant, faites d'abord l'image complète avec la Zone 4, puis travaillez sur la copie.</p>

<p style='color:#e5c07b; font-size:13px; font-weight:bold;'>Un outil plus visuel pour les disques Windows</p>
<p><b>Reclaim</b> (github.com/sudo-py-dev/reclaim) récupère les fichiers effacés avec un <b>aperçu des images</b> et une recherche par nom, plus parlants que PhotoRec. Il lit les disques et clés au format Windows (NTFS, FAT, exFAT), mais <b>pas encore l'ext4</b> de Linux ni les vidéos MP4/MOV, et il se présente lui-même comme une préversion. À essayer en complément de PhotoRec, pas à sa place. Il ne fait pas partie de KareDiag.</p>

<p style='color:#e5c07b; font-size:13px; font-weight:bold;'>Quand appeler un professionnel ?</p>
<ul>
<li>Le disque <b>cliquette</b>, gratte ou fait un bruit métallique → ÉTEIGNEZ, ne retentez pas.</li>
<li>Le disque <b>n'est plus détecté</b> du tout par le BIOS/la machine.</li>
<li>Électronique brûlée, chute, liquide renversé.</li>
<li>Dans ces cas c'est de la <b>chirurgie mécanique</b> (salle blanche, échange de têtes) : 500 à 2000 €, dans un laboratoire spécialisé. Aucun logiciel ne peut le faire.</li>
<li>⚠️ N'ouvrez JAMAIS un disque dur vous-même : une poussière invisible sur les plateaux peut détruire les données à jamais.</li>
</ul>

<p style='color:#e5c07b; font-size:13px; font-weight:bold;'>Mots rassurants</p>
<ul>
<li>Un formatage rapide (le plus fréquent) n'est PAS une condamnation : TestDisk ou PhotoRec récupèrent l'essentiel dans la majorité des cas.</li>
<li>Un fichier effacé par erreur se récupère souvent intégralement s'il n'a pas été réécrit.</li>
<li>La seule bêtise vraiment irréparable, c'est d'écrire dessus. À partir du moment où vous ne touchez plus à rien… vous avez déjà gagné. </li>
</ul>
</div>
"""


# ============================================================
# KareDiag - Fenêtre d'audit global (Zone 9)
# ============================================================
class KAuditWindow(QDialog):
    """Zone 9 : audit global de la machine.
    Score de santé /100, recommandations classées par niveau de gravité,
    synthèse matériel / logiciel / sécurité, export HTML et historique."""

    NIVEAUX = {
        "critical": ("CRITIQUE", "#e06c75"),
        "warning": ("Avertissement", "#e5c07b"),
    }

    def __init__(self, parent=None, disque_courant=None):
        super().__init__(parent)
        self.setWindowTitle("KareDiag - Audit global de la machine (Zone 9)")
        self.resize(880, 760)
        self.setMinimumSize(780, 660)
        self.disque_courant = disque_courant
        self.resultat_audit = None

        self.setStyleSheet("""
            QDialog { background-color: #181a1f; }
            QGroupBox {
                color: #00bcd4; font-weight: bold; font-size: 13px;
                border: 2px solid #3e4451; border-radius: 8px;
                margin-top: 12px; background-color: rgba(33, 37, 43, 210);
            }
            QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 5px; }
            QPushButton {
                background-color: #2188ff; color: white; border-radius: 4px;
                padding: 6px 12px; font-weight: bold; border: none;
            }
            QPushButton:hover { background-color: #006fe6; }
            QPushButton:disabled { background-color: #3b4252; color: #606b7d; }
            QLabel { color: #abb2bf; font-size: 12px; }
            QTableWidget {
                background-color: #121417; color: #abb2bf;
                border: 1px solid #3e4451; border-radius: 4px;
                gridline-color: #3e4451;
            }
            QHeaderView::section {
                background-color: #21252b; color: #00bcd4;
                border: none; padding: 4px; font-weight: bold;
            }
            QTextEdit {
                background-color: #121417; color: #00ff00;
                font-family: monospace; font-size: 10px;
                border: 1px solid #3e4451; border-radius: 4px;
            }
            QProgressBar {
                background-color: #21252b; border: 1px solid #3e4451;
                border-radius: 6px; color: #abb2bf; text-align: center;
                font-weight: bold; min-height: 24px;
            }
            QProgressBar::chunk { border-radius: 5px; }
        """)

        layout = QVBoxLayout(self)

        titre = QLabel("Zone 9 - Audit global de la machine")
        titre.setStyleSheet("font-size: 14px; font-weight: bold; color: #00bcd4;")
        titre.setAlignment(Qt.AlignCenter)
        layout.addWidget(titre)

        note = QLabel(
            "Analyse du matériel, du logiciel et de la sécurité de la machine.\n"
            "Score sur 100 : chaque anomalie détectée retire des points et génère une recommandation."
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        row_btns = QHBoxLayout()
        self.btn_lancer = QPushButton("Lancer l'audit")
        self.btn_lancer.clicked.connect(self.lancer_audit)
        self.btn_export_html = QPushButton("Exporter le rapport (HTML)")
        self.btn_export_html.setEnabled(False)
        self.btn_export_html.clicked.connect(self.exporter_html)
        row_btns.addWidget(self.btn_lancer)
        row_btns.addWidget(self.btn_export_html)
        row_btns.addStretch(1)
        layout.addLayout(row_btns)

        groupe_score = QGroupBox(" Score de santé ")
        lay_score = QHBoxLayout(groupe_score)

        self.lbl_score = QLabel("—")
        self.lbl_score.setFixedWidth(140)
        self.lbl_score.setAlignment(Qt.AlignCenter)
        self.lbl_score.setStyleSheet("font-size: 42px; font-weight: bold; color: #606b7d;")
        lay_score.addWidget(self.lbl_score)

        col_score = QVBoxLayout()
        self.barre_score = QProgressBar()
        self.barre_score.setRange(0, 100)
        self.barre_score.setValue(0)
        self.barre_score.setFormat("%v / 100")
        self.lbl_verdict = QLabel("Aucun audit effectué — cliquez sur « Lancer l'audit ».")
        self.lbl_verdict.setStyleSheet("font-weight: bold; color: #abb2bf;")
        self.lbl_verdict.setWordWrap(True)
        col_score.addWidget(self.barre_score)
        col_score.addWidget(self.lbl_verdict)
        lay_score.addLayout(col_score, stretch=1)

        layout.addWidget(groupe_score)

        groupe_synthese = QGroupBox(" Synthèse du système ")
        lay_synthese = QVBoxLayout(groupe_synthese)
        self.txt_synthese = QTextEdit()
        self.txt_synthese.setReadOnly(True)
        self.txt_synthese.setMinimumHeight(140)
        self.txt_synthese.setPlainText(
            "Matériel     : (non audité)\n"
            "Système      : (non audité)\n"
            "Sécurité     : (non audité)"
        )
        lay_synthese.addWidget(self.txt_synthese)
        layout.addWidget(groupe_synthese)

        groupe_recs = QGroupBox(" Recommandations ")
        lay_recs = QVBoxLayout(groupe_recs)
        self.table_recs = QTableWidget(0, 4)
        self.table_recs.setHorizontalHeaderLabels(["Niveau", "Catégorie", "Constat", "Action recommandée"])
        self.table_recs.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table_recs.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table_recs.setColumnWidth(0, 115)
        self.table_recs.setColumnWidth(1, 160)
        self.table_recs.verticalHeader().setVisible(False)
        self.table_recs.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table_recs.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table_recs.setWordWrap(True)
        self.table_recs.setAlternatingRowColors(True)
        lay_recs.addWidget(self.table_recs)
        layout.addWidget(groupe_recs, stretch=1)

        groupe_hist = QGroupBox(" Historique des audits (10 derniers sur 50, ~/.karediag) ")
        lay_hist = QVBoxLayout(groupe_hist)
        self.txt_historique = QTextEdit()
        self.txt_historique.setReadOnly(True)
        self.txt_historique.setMinimumHeight(90)
        lay_hist.addWidget(self.txt_historique)
        layout.addWidget(groupe_hist)

        self.afficher_historique()

    def lancer_audit(self):
        self.btn_lancer.setEnabled(False)
        self.btn_export_html.setEnabled(False)
        self.lbl_verdict.setText("Audit en cours...")
        self.lbl_verdict.setStyleSheet("font-weight: bold; color: #e5c07b;")
        QApplication.processEvents()
        try:
            def collecter():
                return ({
                    "bios": audit_secure_boot(),
                    "smart_status": audit_smart_status(self.disque_courant),
                    "partitions": audit_partitions(),
                    "ram": audit_ram(),
                }, {
                    "failed_services": audit_failed_services(),
                    "firewall": audit_firewall(),
                    "ssh": audit_ssh_root_login(),
                    "uid_zero": audit_uid_zero(),
                    "ports": audit_ports(),
                })

            hw, sw = en_arriere_plan(collecter)
            resultat = audit_analyser(hw, sw)
            resultat["hw"] = hw
            resultat["sw"] = sw
            resultat["timestamp"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            resultat["disque"] = self.disque_courant
            self.resultat_audit = resultat

            nb_critiques = sum(1 for r in resultat["recommendations"] if r["level"] == "critical")
            nb_avertissements = sum(1 for r in resultat["recommendations"] if r["level"] == "warning")
            try:
                chemin_rapport = audit_sauver_rapport_complet(resultat)
                audit_sauver_historique(resultat["score"], nb_critiques,
                                        nb_avertissements, chemin_rapport)
            except Exception:
                pass

            self.afficher_resultat()
        except Exception as e:
            QMessageBox.critical(self, "Erreur d'audit", f"L'audit a échoué :\n{e}")
        finally:
            self.btn_lancer.setEnabled(True)

    def couleur_score(self, score):
        if score >= 80:
            return "#98c379"
        if score >= 50:
            return "#e5c07b"
        return "#e06c75"

    def afficher_resultat(self):
        if not self.resultat_audit:
            return
        score = self.resultat_audit["score"]
        recs = self.resultat_audit["recommendations"]
        nb_critiques = sum(1 for r in recs if r["level"] == "critical")
        nb_avertissements = sum(1 for r in recs if r["level"] == "warning")
        couleur = self.couleur_score(score)

        self.lbl_score.setText(str(score))
        self.lbl_score.setStyleSheet(f"font-size: 42px; font-weight: bold; color: {couleur};")
        self.barre_score.setValue(score)
        self.barre_score.setStyleSheet(
            f"QProgressBar::chunk {{ background-color: {couleur}; border-radius: 5px; }}"
        )

        if nb_critiques:
            verdict = (f"État PRÉOCCUPANT : {nb_critiques} problème(s) critique(s) et "
                       f"{nb_avertissements} avertissement(s). Agissez sans tarder.")
        elif nb_avertissements:
            verdict = (f"État CORRECT : aucun problème critique, mais {nb_avertissements} "
                       "avertissement(s) méritent votre attention.")
        else:
            verdict = "État EXCELLENT : aucune anomalie détectée par l'audit."
        self.lbl_verdict.setText(verdict)
        self.lbl_verdict.setStyleSheet(f"font-weight: bold; color: {couleur};")

        hw = self.resultat_audit["hw"]
        sw = self.resultat_audit["sw"]

        bios = hw["bios"]
        secure_boot = ("activé" if bios["secure_boot"] else
                       "désactivé" if bios["secure_boot"] is False else "inconnu")
        ram = hw["ram"]
        ram_str = ("N/A" if ram["total_gb"] == "N/A"
                   else f"{ram['available_gb']} Go libres / {ram['total_gb']} Go ({ram['percent_used']}% utilisée)")

        partitions = hw["partitions"]
        encombrement = ("Aucune partition montée détectée" if not partitions
                        else " | ".join(f"{p['mountpoint']} à {p['percent_used']}%" for p in partitions))

        failed = sw["failed_services"]
        fw = sw["firewall"]
        ssh = sw["ssh"]
        uid0 = sw["uid_zero"]
        ports = sw["ports"]
        firewall_str = ("aucun pare-feu installé" if not fw["installed"]
                        else f"{fw['name']} ({'actif' if fw['active'] else 'INACTIF'})")

        self.txt_synthese.setPlainText(
            f"Matériel     : Firmware {bios['mode']} | Secure Boot : {secure_boot}\n"
            f"               SMART disque : {hw['smart_status']}\n"
            f"               RAM : {ram_str}\n"
            f"               Partitions : {encombrement}\n"
            f"Système      : Services systemd en échec : {failed['count']}\n"
            f"               Ports en écoute : {len(ports['ports'])}\n"
            f"Sécurité     : Pare-feu : {firewall_str}\n"
            f"               Connexion root SSH : {ssh['permit_root_login']} ({ssh['status']})\n"
            f"               Comptes UID 0 : {', '.join(uid0['root_users']) or 'aucun'}"
        )

        self.table_recs.setRowCount(0)
        for r in recs:
            libelle, _ = self.NIVEAUX.get(r["level"], (r["level"], "#abb2bf"))
            ligne = self.table_recs.rowCount()
            self.table_recs.insertRow(ligne)
            self.table_recs.setItem(ligne, 0, QTableWidgetItem(libelle))
            for colonne, texte in enumerate((r["category"], r["title"], r["action"]), start=1):
                self.table_recs.setItem(ligne, colonne, QTableWidgetItem(texte))
        self.table_recs.resizeRowsToContents()

        self.btn_export_html.setEnabled(True)
        self.afficher_historique()

    def afficher_historique(self):
        hist = audit_charger_historique()
        if not hist:
            self.txt_historique.setPlainText("(aucun audit enregistré)")
            return
        lignes = []
        for h in hist[-10:]:
            lignes.append(
                f"{h.get('date', '?')}   Score {h.get('score', '?'):>3}/100   "
                f"{h.get('critiques', 0)} critique(s), {h.get('avertissements', 0)} avertissement(s)"
            )
        self.txt_historique.setPlainText("\n".join(lignes))

    def exporter_html(self):
        if not self.resultat_audit:
            return
        try:
            r = self.resultat_audit
            score = r["score"]
            couleur = self.couleur_score(score)
            recs_html = ""
            for item in r["recommendations"]:
                libelle, couleur_niveau = self.NIVEAUX.get(item["level"], (item["level"], "#abb2bf"))
                recs_html += f"""
                <tr>
                  <td style="color:{couleur_niveau};font-weight:bold;white-space:nowrap;">{escape(str(libelle))}</td>
                  <td>{escape(str(item['category']))}</td>
                  <td><b>{escape(str(item['title']))}</b><br/>{escape(str(item['description']))}</td>
                  <td>{escape(str(item['action']))}</td>
                </tr>"""
            if not r["recommendations"]:
                recs_html = ('<tr><td colspan="4" style="color:#98c379;text-align:center;">'
                             "Aucune anomalie détectée</td></tr>")

            hw = r["hw"]
            sw = r["sw"]
            secure_boot = ("activé" if hw["bios"]["secure_boot"]
                           else "désactivé" if hw["bios"]["secure_boot"] is False else "inconnu")
            ram = hw["ram"]
            ram_str = ("N/A" if ram["total_gb"] == "N/A"
                       else f"{ram['available_gb']} Go libres / {ram['total_gb']} Go")
            partitions = hw["partitions"]
            partitions_str = ("aucune" if not partitions
                              else "<br/>".join(
                                  escape(f"{p['mountpoint']} : {p['percent_used']}% ({p['filesystem']})")
                                  for p in partitions))
            fw = sw["firewall"]
            firewall_str = ("aucun" if not fw["installed"]
                            else f"{fw['name']} ({'actif' if fw['active'] else 'inactif'})")
            detail = f"""
            <table>
              <tr><th>Élément</th><th>Valeur</th></tr>
              <tr><td>Firmware</td><td>{escape(str(hw['bios']['mode']))} (Secure Boot : {secure_boot})</td></tr>
              <tr><td>SMART disque</td><td>{escape(str(hw['smart_status']))}</td></tr>
              <tr><td>RAM</td><td>{escape(ram_str)}</td></tr>
              <tr><td>Partitions</td><td>{partitions_str}</td></tr>
              <tr><td>Services en échec</td><td>{escape(str(sw['failed_services']['count']))}</td></tr>
              <tr><td>Pare-feu</td><td>{escape(firewall_str)}</td></tr>
              <tr><td>Connexion root via SSH</td><td>{escape(str(sw['ssh']['permit_root_login']))}</td></tr>
              <tr><td>Comptes UID 0</td><td>{escape(', '.join(sw['uid_zero']['root_users'])) or 'aucun'}</td></tr>
              <tr><td>Ports en écoute</td><td>{len(sw['ports']['ports'])}</td></tr>
            </table>"""

            html = f"""<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="utf-8"/>
<title>Rapport d'audit KareDiag</title>
<style>
  body {{ background-color:#181a1f; color:#abb2bf; font-family:sans-serif; margin:2em; }}
  h1, h2 {{ color:#00bcd4; }}
  .score {{ font-size:3em; font-weight:bold; color:{couleur}; }}
  table {{ border-collapse:collapse; width:100%; margin-top:1em; }}
  th, td {{ border:1px solid #3e4451; padding:6px 10px; text-align:left; vertical-align:top; }}
  th {{ background-color:#21252b; color:#00bcd4; }}
  .meta {{ color:#606b7d; font-size:0.9em; }}
</style>
</head>
<body>
<h1>Rapport d'audit KareDiag</h1>
<p class="meta">Édité le {escape(str(r['timestamp']))} — Disque cible : {escape(str(r['disque'] or 'aucun'))}</p>
<p>Score de santé : <span class="score">{score}/100</span></p>
<h2>Synthèse</h2>
{detail}
<h2>Recommandations</h2>
<table>
  <tr><th>Niveau</th><th>Catégorie</th><th>Constat</th><th>Action</th></tr>
{recs_html}
</table>
</body>
</html>"""

            chemin = os.path.join(
                bureau_utilisateur(),
                f"karediag_audit_{datetime.now().strftime('%Y%m%d_%H%M%S')}.html"
            )
            with open(chemin, "w", encoding="utf-8") as f:
                f.write(html)
            rendre_proprietaire(chemin)
            QMessageBox.information(
                self, "Rapport exporté",
                f"Le rapport HTML a été enregistré ici :\n{chemin}"
            )
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Erreur lors de l'export HTML :\n{e}")


class KAuditCompareWindow(QDialog):
    """Zone 10 : comparaison de deux rapports d'audit (avant / après).

    Évolution du score /100, tendance des derniers audits et diff des
    recommandations (résolues / apparues / persistantes), export HTML."""

    STATUTS = {
        "resolue": ("RÉSOLUE",),
        "apparue": ("APPARUE",),
        "persistante": ("PERSISTANTE",),
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("KareDiag - Comparaison de rapports d'audit (Zone 10)")
        self.resize(920, 780)
        self.setMinimumSize(820, 660)
        self.audits = []
        self.resultat_compare = None

        self.setStyleSheet("""
            QDialog { background-color: #181a1f; }
            QGroupBox {
                color: #00bcd4; font-weight: bold; font-size: 13px;
                border: 2px solid #3e4451; border-radius: 8px;
                margin-top: 12px; background-color: rgba(33, 37, 43, 210);
            }
            QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 5px; }
            QPushButton {
                background-color: #2188ff; color: white; border-radius: 4px;
                padding: 6px 12px; font-weight: bold; border: none;
            }
            QPushButton:hover { background-color: #006fe6; }
            QPushButton:disabled { background-color: #3b4252; color: #606b7d; }
            QLabel { color: #abb2bf; font-size: 12px; }
            QComboBox, QLineEdit {
                background-color: #21252b; border: 1px solid #4b5263;
                border-radius: 4px; padding: 4px; color: #abb2bf;
            }
            QTableWidget {
                background-color: #121417; color: #abb2bf;
                border: 1px solid #3e4451; border-radius: 4px;
                gridline-color: #3e4451;
            }
            QHeaderView::section {
                background-color: #21252b; color: #00bcd4;
                border: none; padding: 4px; font-weight: bold;
            }
            QTextEdit {
                background-color: #121417; color: #00ff00;
                font-family: monospace; font-size: 10px;
                border: 1px solid #3e4451; border-radius: 4px;
            }
            QProgressBar {
                background-color: #21252b; border: 1px solid #3e4451;
                border-radius: 6px; color: #abb2bf; text-align: center;
                font-weight: bold; min-height: 22px;
            }
            QProgressBar::chunk { border-radius: 5px; }
        """)

        layout = QVBoxLayout(self)

        titre = QLabel("Zone 10 - Comparaison de rapports d'audit")
        titre.setStyleSheet("font-size: 14px; font-weight: bold; color: #00bcd4;")
        titre.setAlignment(Qt.AlignCenter)
        layout.addWidget(titre)

        note = QLabel(
            "Compare deux audits enregistrés par la Zone 9 : évolution du score et diff des recommandations.\n"
            "Lancez au moins deux audits dans la Zone 9 pour pouvoir les comparer."
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        groupe_choix = QGroupBox(" Audits à comparer ")
        grille = QGridLayout(groupe_choix)

        self.combo_avant = QComboBox()
        self.combo_avant.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.combo_apres = QComboBox()
        self.combo_apres.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.btn_comparer = QPushButton("Comparer")
        self.btn_comparer.clicked.connect(self.comparer)
        self.btn_export_html = QPushButton("Exporter la comparaison (HTML)")
        self.btn_export_html.setEnabled(False)
        self.btn_export_html.clicked.connect(self.exporter_comparaison)

        grille.addWidget(QLabel("Audit A (avant) :"), 0, 0)
        grille.addWidget(self.combo_avant, 0, 1)
        grille.addWidget(QLabel("Audit B (après) :"), 1, 0)
        grille.addWidget(self.combo_apres, 1, 1)
        grille.addWidget(self.btn_comparer, 0, 2)
        grille.addWidget(self.btn_export_html, 1, 2)
        layout.addWidget(groupe_choix)

        groupe_score = QGroupBox(" Évolution du score ")
        lay_score = QGridLayout(groupe_score)

        self.lbl_titre_a = QLabel("Audit A — (non sélectionné)")
        self.lbl_titre_a.setStyleSheet("font-weight: bold; color: #00bcd4;")
        self.lbl_titre_b = QLabel("Audit B — (non sélectionné)")
        self.lbl_titre_b.setStyleSheet("font-weight: bold; color: #00bcd4;")
        self.lbl_score_a = QLabel("—")
        self.lbl_score_a.setAlignment(Qt.AlignCenter)
        self.lbl_score_a.setStyleSheet("font-size: 34px; font-weight: bold; color: #606b7d;")
        self.lbl_score_b = QLabel("—")
        self.lbl_score_b.setAlignment(Qt.AlignCenter)
        self.lbl_score_b.setStyleSheet("font-size: 34px; font-weight: bold; color: #606b7d;")
        self.barre_a = QProgressBar()
        self.barre_a.setRange(0, 100)
        self.barre_a.setFormat("%v / 100")
        self.barre_b = QProgressBar()
        self.barre_b.setRange(0, 100)
        self.barre_b.setFormat("%v / 100")
        fleche = QLabel("▶")
        fleche.setAlignment(Qt.AlignCenter)
        fleche.setStyleSheet("font-size: 18px; color: #abb2bf;")
        self.lbl_delta = QLabel("")
        self.lbl_delta.setAlignment(Qt.AlignCenter)

        lay_score.addWidget(self.lbl_titre_a, 0, 0)
        lay_score.addWidget(self.lbl_score_a, 1, 0)
        lay_score.addWidget(self.barre_a, 2, 0)
        lay_score.addWidget(fleche, 1, 1)
        lay_score.addWidget(self.lbl_titre_b, 0, 2)
        lay_score.addWidget(self.lbl_score_b, 1, 2)
        lay_score.addWidget(self.barre_b, 2, 2)
        lay_score.addWidget(self.lbl_delta, 1, 3)
        layout.addWidget(groupe_score)

        groupe_tendance = QGroupBox(" Tendance des scores (du plus ancien au plus récent) ")
        lay_tendance = QVBoxLayout(groupe_tendance)
        self.txt_tendance = QTextEdit()
        self.txt_tendance.setReadOnly(True)
        self.txt_tendance.setMinimumHeight(70)
        lay_tendance.addWidget(self.txt_tendance)
        layout.addWidget(groupe_tendance)

        groupe_diff = QGroupBox(" Recommandations : diff A → B ")
        lay_diff = QVBoxLayout(groupe_diff)
        self.table_diff = QTableWidget(0, 4)
        self.table_diff.setHorizontalHeaderLabels(["Statut", "Niveau", "Constat", "Action recommandée"])
        self.table_diff.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table_diff.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table_diff.setColumnWidth(0, 150)
        self.table_diff.setColumnWidth(1, 90)
        self.table_diff.verticalHeader().setVisible(False)
        self.table_diff.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table_diff.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table_diff.setWordWrap(True)
        self.table_diff.setAlternatingRowColors(True)
        lay_diff.addWidget(self.table_diff)
        layout.addWidget(groupe_diff, stretch=1)

        self.lbl_etat = QLabel("")
        self.lbl_etat.setStyleSheet("color: #e5c07b; font-style: italic;")
        self.lbl_etat.setWordWrap(True)
        layout.addWidget(self.lbl_etat)

        self.charger_audits()

    def charger_audits(self):
        self.audits = []
        for e in audit_charger_historique():
            if isinstance(e, dict) and e.get("date"):
                self.audits.append(e)
        try:
            self.audits.sort(key=lambda e: e.get("date", ""))
        except Exception:
            pass

        self.combo_avant.clear()
        self.combo_apres.clear()
        for i, e in enumerate(self.audits):
            texte = f"{e['date']} — Score {e.get('score', '?')}/100"
            self.combo_avant.addItem(texte, i)
            self.combo_apres.addItem(texte, i)
        if len(self.audits) >= 2:
            self.combo_avant.setCurrentIndex(0)
            self.combo_apres.setCurrentIndex(len(self.audits) - 1)
        elif len(self.audits) == 1:
            self.combo_avant.setCurrentIndex(0)
            self.combo_apres.setCurrentIndex(0)
            self.lbl_etat.setText("Un seul audit enregistré — la comparaison A/B nécessite au moins deux audits.")
        else:
            self.lbl_etat.setText("Aucun audit enregistré — lancez un premier audit dans la Zone 9.")
        self.generer_tendance()

    def generer_tendance(self):
        if not self.audits:
            self.txt_tendance.setPlainText("(aucun audit enregistré)")
            return
        blocs = "▁▂▃▄▅▆▇█"
        morceaux = []
        for e in self.audits:
            try:
                score = int(e.get("score", 0) or 0)
            except Exception:
                score = 0
            score = max(0, min(100, score))
            morceaux.append(blocs[score * (len(blocs) - 1) // 100])
        dates = [e.get("date", "?") for e in self.audits]
        scores = []
        for e in self.audits:
            try:
                scores.append(int(e.get("score", 0) or 0))
            except Exception:
                pass
        if not scores:
            scores = [0]
        lignes = [
            "Evolution : " + " ".join(morceaux),
            f"Période   : {dates[0]} → {dates[-1]}",
            f"Scores    : minimum {min(scores)} — maximum {max(scores)} — actuel {scores[-1]}",
        ]
        self.txt_tendance.setPlainText("\n".join(lignes))

    def comparer(self):
        idx_a = self.combo_avant.currentData()
        idx_b = self.combo_apres.currentData()
        if idx_a is None or idx_b is None or not self.audits:
            QMessageBox.information(
                self, "Comparaison impossible",
                "Aucun audit à comparer.\nLancez d'abord des audits dans la Zone 9."
            )
            return
        avant = self.audits[idx_a]
        apres = self.audits[idx_b]

        try:
            score_a = int(avant.get("score", 0) or 0)
        except Exception:
            score_a = 0
        try:
            score_b = int(apres.get("score", 0) or 0)
        except Exception:
            score_b = 0
        delta = score_b - score_a

        couleur_a = couleur_score_audit(score_a)
        couleur_b = couleur_score_audit(score_b)
        self.lbl_titre_a.setText(f"Audit A — {avant.get('date', '?')}")
        self.lbl_titre_b.setText(f"Audit B — {apres.get('date', '?')}")
        self.lbl_score_a.setText(str(score_a))
        self.lbl_score_a.setStyleSheet(f"font-size: 34px; font-weight: bold; color: {couleur_a};")
        self.lbl_score_b.setText(str(score_b))
        self.lbl_score_b.setStyleSheet(f"font-size: 34px; font-weight: bold; color: {couleur_b};")
        self.barre_a.setValue(score_a)
        self.barre_a.setStyleSheet(
            f"QProgressBar::chunk {{ background-color: {couleur_a}; border-radius: 5px; }}"
        )
        self.barre_b.setValue(score_b)
        self.barre_b.setStyleSheet(
            f"QProgressBar::chunk {{ background-color: {couleur_b}; border-radius: 5px; }}"
        )
        if delta > 0:
            self.lbl_delta.setText(f"▲\n▲ +{delta} pts")
            self.lbl_delta.setStyleSheet("font-weight: bold; color: #98c379; font-size: 13px;")
        elif delta < 0:
            self.lbl_delta.setText(f"▼\n▼ {delta} pts")
            self.lbl_delta.setStyleSheet("font-weight: bold; color: #e06c75; font-size: 13px;")
        else:
            self.lbl_delta.setText("=\n= 0 pt")
            self.lbl_delta.setStyleSheet("font-weight: bold; color: #606b7d; font-size: 13px;")

        rapport_avant = audit_charger_rapport(avant.get("fichier"))
        rapport_apres = audit_charger_rapport(apres.get("fichier"))

        def cle(rec):
            return (rec.get("category", ""), rec.get("title", ""))

        lignes_diff = []
        detail_disponible = rapport_avant is not None and rapport_apres is not None
        if detail_disponible:
            recs_avant = {cle(r): r for r in rapport_avant.get("recommendations", [])}
            recs_apres = {cle(r): r for r in rapport_apres.get("recommendations", [])}
            for k in recs_apres:
                if k not in recs_avant:
                    lignes_diff.append({"statut": "apparue", "rec": recs_apres[k]})
            for k in recs_avant:
                if k not in recs_apres:
                    lignes_diff.append({"statut": "resolue", "rec": recs_avant[k]})
                else:
                    lignes_diff.append({"statut": "persistante", "rec": recs_apres[k]})
            ordre = {"resolue": 0, "apparue": 1, "persistante": 2}
            lignes_diff.sort(key=lambda d: (ordre[d["statut"]], d["rec"]["category"], d["rec"]["title"]))
            self.lbl_etat.setText("")
        else:
            self.lbl_etat.setText(
                "Diff détaillé indisponible : au moins un des deux audits date d'une version antérieure\n"
                "à l'archivage complet. Seuls le score et la tendance sont comparés.\n"
                "Relancez un audit (Zone 9) avec cette version pour obtenir le diff complet."
            )

        self.table_diff.setRowCount(0)
        for item in lignes_diff:
            libelle = self.STATUTS[item["statut"]][0]
            rec = item["rec"]
            ligne = self.table_diff.rowCount()
            self.table_diff.insertRow(ligne)
            self.table_diff.setItem(ligne, 0, QTableWidgetItem(libelle))
            self.table_diff.setItem(ligne, 1, QTableWidgetItem(rec.get("level", "")))
            self.table_diff.setItem(ligne, 2, QTableWidgetItem(rec.get("title", "")))
            self.table_diff.setItem(ligne, 3, QTableWidgetItem(rec.get("action", "")))
        self.table_diff.resizeRowsToContents()

        self.resultat_compare = {
            "avant": avant,
            "apres": apres,
            "delta": delta,
            "detail_disponible": detail_disponible,
            "lignes_diff": lignes_diff,
        }
        self.btn_export_html.setEnabled(True)

    def exporter_comparaison(self):
        if not self.resultat_compare:
            return
        try:
            d = self.resultat_compare
            avant = d["avant"]
            apres = d["apres"]
            score_a = avant.get("score", 0)
            score_b = apres.get("score", 0)
            delta = d["delta"]
            couleur_delta = ("#98c379" if delta > 0 else "#e06c75" if delta < 0 else "#606b7d")

            def table_statut(statut, motif, couleur):
                items = [x for x in d["lignes_diff"] if x["statut"] == statut]
                if not items:
                    return ('<tr><td colspan="4" style="color:#606b7d;text-align:center;">'
                            "Aucune recommandation pour ce statut</td></tr>")
                html = ""
                for x in items:
                    rec = x["rec"]
                    html += f"""
                <tr>
                  <td style="color:{couleur};white-space:nowrap;"><b>{motif}</b></td>
                  <td>{escape(str(rec.get('category', '')))}</td>
                  <td><b>{escape(str(rec.get('title', '')))}</b><br/>{escape(str(rec.get('description', '')))}</td>
                  <td>{escape(str(rec.get('action', '')))}</td>
                </tr>"""
                return html

            motif_resolue, couleur_resolue = "RÉSOLUE", "#98c379"
            motif_apparue, couleur_apparue = "APPARUE", "#e06c75"
            motif_persistante, couleur_persistante = "PERSISTANTE", "#e5c07b"
            html = f"""<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="utf-8"/>
<title>Comparaison d'audits KareDiag</title>
<style>
  body {{ background-color:#181a1f; color:#abb2bf; font-family:sans-serif; margin:2em; }}
  h1, h2 {{ color:#00bcd4; }}
  .delta {{ font-size:2.2em; font-weight:bold; color:{couleur_delta}; }}
  table {{ border-collapse:collapse; width:100%; margin-top:1em; }}
  th, td {{ border:1px solid #3e4451; padding:6px 10px; text-align:left; vertical-align:top; }}
  th {{ background-color:#21252b; color:#00bcd4; }}
  .meta {{ color:#606b7d; font-size:0.9em; }}
</style>
</head>
<body>
<h1>Comparaison d'audits KareDiag</h1>
<p class="meta">Éditée le {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</p>
<p>
  Audit A : {escape(str(avant.get('date', '?')))} — score <b>{score_a}/100</b><br/>
  Audit B : {escape(str(apres.get('date', '?')))} — score <b>{score_b}/100</b><br/>
  Évolution : <span class="delta">{'+' if delta > 0 else ''}{delta} points</span>
</p>
<h2>Recommandations</h2>
<table>
  <tr><th>Statut</th><th>Catégorie</th><th>Constat</th><th>Action</th></tr>
{table_statut('resolue', motif_resolue, couleur_resolue)}
{table_statut('apparue', motif_apparue, couleur_apparue)}
{table_statut('persistante', motif_persistante, couleur_persistante)}
</table>
</body>
</html>"""
            chemin = os.path.join(
                bureau_utilisateur(),
                f"karediag_comparaison_{datetime.now().strftime('%Y%m%d_%H%M%S')}.html"
            )
            with open(chemin, "w", encoding="utf-8") as f:
                f.write(html)
            rendre_proprietaire(chemin)
            QMessageBox.information(
                self, "Comparaison exportée",
                f"Le rapport HTML a été enregistré ici :\n{chemin}"
            )
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Erreur lors de l'export de la comparaison :\n{e}")


class KOutilsDisquesWindow(DialogueAvecNettoyage):
    """Zone 5 avancée : fsck, test de surface, TRIM et attributs NVMe.

    Vérification = lecture seule. Réparation = partition démontée +
    confirmation explicite. Aucun mode destructeur (badblocks -w,
    btrfs check --repair) n'est exposé.
    """

    FS_OUTILS = {
        "ext2": ("e2fsck", ["-fn"], ["-fy"]),
        "ext3": ("e2fsck", ["-fn"], ["-fy"]),
        "ext4": ("e2fsck", ["-fn"], ["-fy"]),
        "xfs": ("xfs_repair", ["-n"], []),
        "vfat": ("fsck.vfat", ["-n"], ["-a"]),
        "fat32": ("fsck.vfat", ["-n"], ["-a"]),
        "msdos": ("fsck.vfat", ["-n"], ["-a"]),
        "ntfs": ("ntfsfix", ["-n"], ["-d"]),
        "exfat": ("fsck.exfat", ["-n"], ["-y"]),
    }

    def __init__(self, parent=None, disque_courant=None):
        super().__init__(parent)
        self.setWindowTitle("KareDiag - Outils disques avancés (Zone 5)")
        self.resize(860, 760)
        self.setMinimumSize(780, 660)
        self.tampon = TamponJournal(self, self.log)
        self.process = None
        self.disque_courant = disque_courant
        self.fin_callback = None
        self.sortie = ""
        self.t0 = datetime.now()
        self.duree_op = 0

        self.setStyleSheet("""
            QDialog { background-color: #181a1f; }
            QGroupBox {
                color: #00bcd4; font-weight: bold; font-size: 13px;
                border: 2px solid #3e4451; border-radius: 8px;
                margin-top: 12px; background-color: rgba(33, 37, 43, 210);
            }
            QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 5px; }
            QPushButton {
                background-color: #2188ff; color: white; border-radius: 4px;
                padding: 6px 12px; font-weight: bold; border: none;
            }
            QPushButton:hover { background-color: #006fe6; }
            QPushButton:disabled { background-color: #3b4252; color: #606b7d; }
            QLabel { color: #abb2bf; font-size: 12px; }
            QComboBox {
                background-color: #21252b; border: 1px solid #4b5263;
                border-radius: 4px; padding: 4px; color: #abb2bf;
            }
            QTextEdit {
                background-color: #1e1e1e; color: #00ff00;
                font-family: monospace; font-size: 10px;
                border: 1px solid #3e4451; border-radius: 4px;
            }
        """)

        layout = QVBoxLayout(self)

        titre = QLabel("Zone 5 avancée - Outils disques (fsck / surface / SSD-NVMe)")
        titre.setStyleSheet("font-size: 14px; font-weight: bold; color: #00bcd4;")
        titre.setAlignment(Qt.AlignCenter)
        layout.addWidget(titre)

        note = QLabel(
            "Vérification et réparation des systèmes de fichiers, test de surface, TRIM, attributs NVMe.\n"
            "Vérification = lecture seule. Réparation = partition démontée + confirmation obligatoire."
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        groupe_cible = QGroupBox(" Cible ")
        row_cible = QHBoxLayout()
        row_cible.addWidget(QLabel("Disque / partition :"))
        self.combo_cible = QComboBox()
        self.combo_cible.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.btn_rafraichir = QPushButton("Rafraîchir")
        self.btn_rafraichir.clicked.connect(self.charger_cibles)
        row_cible.addWidget(self.combo_cible, stretch=1)
        row_cible.addWidget(self.btn_rafraichir)
        groupe_cible.setLayout(row_cible)
        layout.addWidget(groupe_cible)

        self.lbl_etat_cible = QLabel("Analyse en cours...")
        self.lbl_etat_cible.setWordWrap(True)
        layout.addWidget(self.lbl_etat_cible)

        groupe_fs = QGroupBox(" Systèmes de fichiers ")
        lay_fs = QVBoxLayout(groupe_fs)
        row_fs = QHBoxLayout()
        self.btn_demonter = QPushButton("Démonter la cible")
        self.btn_demonter.clicked.connect(self.demonter_cible)
        self.btn_verifier_fs = QPushButton("Vérifier (lecture seule)")
        self.btn_verifier_fs.clicked.connect(self.verifier_fs)
        self.btn_reparer_fs = QPushButton("Réparer (confirmation)")
        self.btn_reparer_fs.clicked.connect(self.reparer_fs)
        row_fs.addWidget(self.btn_demonter)
        row_fs.addWidget(self.btn_verifier_fs)
        row_fs.addWidget(self.btn_reparer_fs)
        lay_fs.addLayout(row_fs)
        self.lbl_fs_info = QLabel(
            "ext2/3/4 : e2fsck — xfs : xfs_repair — vfat : fsck.vfat — ntfs : ntfsfix — exfat : fsck.exfat — btrfs : scrub (monté)."
        )
        self.lbl_fs_info.setStyleSheet("color: #606b7d; font-style: italic;")
        self.lbl_fs_info.setWordWrap(True)
        lay_fs.addWidget(self.lbl_fs_info)
        layout.addWidget(groupe_fs)

        groupe_surface = QGroupBox(" Test de surface ")
        lay_surface = QVBoxLayout(groupe_surface)
        row_surface = QHBoxLayout()
        self.btn_debit = QPushButton("⏱️ Débit lecture (~10 s)")
        self.btn_debit.clicked.connect(self.lancer_debit)
        self.btn_badblocks = QPushButton("badblocks complet (heures)")
        self.btn_badblocks.clicked.connect(self.lancer_badblocks)
        row_surface.addWidget(self.btn_debit)
        row_surface.addWidget(self.btn_badblocks)
        lay_surface.addLayout(row_surface)
        lbl_surface = QLabel(
            "Les deux tests sont en LECTURE SEULE : aucune écriture sur vos données.\n"
            "Le débit moyen anormal (comparé aux autres disques) révèle des secteurs lents."
        )
        lbl_surface.setStyleSheet("color: #606b7d; font-style: italic;")
        lbl_surface.setWordWrap(True)
        lay_surface.addWidget(lbl_surface)
        layout.addWidget(groupe_surface)

        groupe_ssd = QGroupBox(" SSD / NVMe ")
        lay_ssd = QVBoxLayout(groupe_ssd)
        row_ssd = QHBoxLayout()
        self.btn_trim = QPushButton("✨ fstrim (partitions montées)")
        self.btn_trim.clicked.connect(self.lancer_trim)
        self.btn_nvme = QPushButton("Attributs NVMe (usure, température)")
        self.btn_nvme.clicked.connect(self.lancer_nvme)
        row_ssd.addWidget(self.btn_trim)
        row_ssd.addWidget(self.btn_nvme)
        lay_ssd.addLayout(row_ssd)
        self.lbl_trim_timer = QLabel("TRIM périodique : vérification...")
        self.lbl_trim_timer.setWordWrap(True)
        lay_ssd.addWidget(self.lbl_trim_timer)
        layout.addWidget(groupe_ssd)

        row_btns = QHBoxLayout()
        self.btn_arreter = QPushButton("Arrêter l'opération en cours")
        self.btn_arreter.setEnabled(False)
        self.btn_arreter.clicked.connect(self.arreter)
        row_btns.addWidget(self.btn_arreter)
        layout.addLayout(row_btns)

        groupe_log = QGroupBox(" Journal des opérations ")
        log_layout = QVBoxLayout(groupe_log)
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setStyleSheet("""
            background-color: #1e1e1e;
            color: #00ff00;
            font-family: monospace;
            font-size: 10px;
            border: 1px solid #3e4451;
            border-radius: 4px;
        """)
        log_layout.addWidget(self.log_text)
        layout.addWidget(groupe_log, stretch=1)

        self.charger_cibles()
        self.maj_trim_timer()

    def log(self, message):
        self.log_text.append(message)

    def charger_cibles(self):
        avant = self.combo_cible.currentData() or self.disque_courant
        self.combo_cible.clear()
        for b in lister_blocs():
            self.combo_cible.addItem(b["affichage"], b["nom"])
        if avant:
            idx = self.combo_cible.findData(avant)
            if idx >= 0:
                self.combo_cible.setCurrentIndex(idx)
        self.maj_etat_cible()

    def cible_courante(self):
        return self.combo_cible.currentData()

    def exiger_cible(self):
        cible = self.cible_courante()
        if not cible:
            QMessageBox.warning(
                self, "Cible invalide", "Sélectionnez un disque ou une partition."
            )
        return cible

    def fstype_cible(self, cible):
        try:
            res = subprocess.run(
                ["lsblk", "-rno", "FSTYPE", cible], capture_output=True, text=True
            )
            for ligne in res.stdout.splitlines():
                ligne = ligne.strip()
                if ligne:
                    return ligne
        except Exception:
            pass
        return None

    def point_montage(self, cible):
        try:
            res = subprocess.run(
                ["lsblk", "-rno", "MOUNTPOINT", cible], capture_output=True, text=True
            )
            for point in liste_points_montage(res.stdout):
                return point
        except Exception:
            pass
        return None

    def maj_etat_cible(self):
        cible = self.cible_courante()
        if not cible:
            self.lbl_etat_cible.setText("Aucune cible détectée — cliquez sur Rafraîchir.")
            self.lbl_etat_cible.setStyleSheet("font-weight: bold; color: #e5c07b;")
            return
        fstype = self.fstype_cible(cible)
        mp = self.point_montage(cible)
        morceaux = [cible, "système de fichiers : " + (fstype or "inconnu")]
        if mp:
            morceaux.append("montée sur " + mp + (" (SYSTÈME ACTIF)" if mp == "/" else ""))
        else:
            morceaux.append("démontée ✅")
        self.lbl_etat_cible.setText("Cible : " + " — ".join(morceaux))
        if mp == "/":
            self.lbl_etat_cible.setStyleSheet("font-weight: bold; color: #e06c75;")
        elif mp:
            self.lbl_etat_cible.setStyleSheet("font-weight: bold; color: #e5c07b;")
        else:
            self.lbl_etat_cible.setStyleSheet("font-weight: bold; color: #98c379;")

    def maj_trim_timer(self):
        try:
            actif = subprocess.run(
                ["systemctl", "is-enabled", "fstrim.timer"],
                capture_output=True, text=True
            ).returncode == 0
        except Exception:
            actif = False
        if actif:
            self.lbl_trim_timer.setText("TRIM périodique (fstrim.timer) : ✅ activé")
        else:
            self.lbl_trim_timer.setText(
                "TRIM périodique (fstrim.timer) : ❌ désactivé\n"
                "sudo systemctl enable --now fstrim.timer"
            )

    def demonter_cible(self):
        cible = self.cible_courante()
        if not cible:
            return False
        fstype = self.fstype_cible(cible)
        if fstype == "swap":
            r = executer_commande(
                prefixe_privilege() + ["swapoff", cible], capture_output=True, text=True
            )
            if r.returncode == 0:
                self.log("Swap désactivé sur " + cible)
            else:
                self.log("swapoff a échoué : " + (r.stderr.strip() or "erreur inconnue"))
        else:
            erreurs = en_arriere_plan(demonter_chemin, cible, log_fn=self.log)
            if erreurs:
                QMessageBox.critical(
                    self, "Démontage impossible",
                    "Impossible de démonter la cible :\n" + "\n".join(erreurs)
                )
                return False
        if self.point_montage(cible):
            self.maj_etat_cible()
            QMessageBox.critical(
                self, "Démontage impossible", "La cible est encore montée."
            )
            return False
        self.maj_etat_cible()
        return True

    def verifier_fs(self):
        cible = self.exiger_cible()
        if not cible:
            return
        mp = self.point_montage(cible)
        if mp == "/":
            QMessageBox.critical(
                self, "Opération interdite",
                "La cible contient le système actif.\n"
                "Un fsck sur une racine montée est refusé."
            )
            return
        fstype = self.fstype_cible(cible)
        if fstype == "btrfs":
            if not mp:
                QMessageBox.warning(
                    self, "btrfs non montée",
                    "La vérification btrfs (scrub) s'exécute sur un système MONTÉ.\n"
                    "Montez la partition puis relancez la vérification."
                )
                return
            args = prefixe_privilege() + ["btrfs", "scrub", "start", "-B", mp]
        elif fstype in self.FS_OUTILS:
            outil, args_verif, _ = self.FS_OUTILS[fstype]
            if not shutil.which(outil):
                QMessageBox.critical(
                    self, "Outil manquant",
                    f"{outil} est introuvable sur ce système.\n"
                    "Installez le paquet requis :\n\n"
                    "sudo apt install e2fsprogs  (ou xfsprogs, dosfstools, ntfs-3g, exfatprogs)"
                )
                return
            if mp:
                reponse = QMessageBox.question(
                    self, "Partition montée",
                    f"{cible} est montée sur {mp}.\n"
                    "La vérification doit se faire à froid.\n\n"
                    "La démonter maintenant ?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No
                )
                if reponse != QMessageBox.Yes or not self.demonter_cible():
                    return
            args = prefixe_privilege() + [outil] + args_verif + [cible]
        else:
            QMessageBox.warning(
                self, "Type non géré",
                f"Type « {fstype or 'inconnu'} » non géré par l'assistant fsck."
            )
            return
        self.lancer_process(args, "Vérification fs (lecture seule)", lourd=True)

    def reparer_fs(self):
        cible = self.exiger_cible()
        if not cible:
            return
        fstype = self.fstype_cible(cible)
        if fstype == "btrfs":
            QMessageBox.warning(
                self, "Réparation btrfs",
                "La réparation manuelle btrfs (check --repair) est jugée trop\n"
                "dangereuse pour être proposée ici : utilisez scrub (monté),\n"
                "ou effectuez d'abord une image de secours via la Zone 4."
            )
            return
        if fstype not in self.FS_OUTILS:
            QMessageBox.warning(
                self, "Type non géré",
                f"Type « {fstype or 'inconnu'} » non géré : pas de réparation automatique."
            )
            return
        outil, _, args_rep = self.FS_OUTILS[fstype]
        if not shutil.which(outil):
            QMessageBox.critical(
                self, "Outil manquant",
                f"{outil} est introuvable sur ce système."
            )
            return
        mp = self.point_montage(cible)
        if mp:
            QMessageBox.critical(
                self, "Partition montée",
                f"{cible} est montée sur {mp}.\n"
                "Démontez-la d'abord (bouton « Démonter la cible »)."
            )
            return
        reponse = QMessageBox.question(
            self, "Réparation du système de fichiers",
            f"Réparer {cible} ({fstype}) avec : {outil} {' '.join(args_rep)} {cible}\n\n"
            "Une réparation MODIFIE le système de fichiers. Si les données sont\n"
            "importantes, sauvegardez-les avant (Zone 4 : clonage / image).",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )
        if reponse != QMessageBox.Yes:
            return
        self.lancer_process(
            prefixe_privilege() + [outil] + args_rep + [cible], "Réparation fs", lourd=True
        )

    def lancer_debit(self):
        cible = self.exiger_cible()
        if not cible:
            return
        args = prefixe_privilege() + [
            "dd", f"if={cible}", "of=/dev/null", "bs=1M", "count=1024"
        ]
        self.lancer_process(args, "Test de débit (1 Go en lecture)", self.fin_debit)

    def fin_debit(self, code):
        if code == 0 and self.duree_op > 0:
            self.log(f"Débit moyen : {1024 / self.duree_op:.0f} Mo/s")

    def lancer_badblocks(self):
        cible = self.exiger_cible()
        if not cible:
            return
        if not shutil.which("badblocks"):
            QMessageBox.critical(
                self, "Outil manquant",
                "badblocks est introuvable sur ce système.\n\n"
                "sudo apt install e2fsprogs"
            )
            return
        reponse = QMessageBox.question(
            self, "Test de surface complet",
            "badblocks va LIRE l'intégralité de la surface.\n\n"
            "Très long (plusieurs heures sur un disque de grande capacité)\n"
            "mais inoffensif : LECTURE SEULE, aucune écriture.\n\n"
            f"Lancer le test sur {cible} ?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )
        if reponse == QMessageBox.Yes:
            args = prefixe_privilege() + ["badblocks", "-sv", "-b", "4096", cible]
            self.lancer_process(args, "Test de surface (badblocks)", lourd=True)

    def lancer_trim(self):
        self.lancer_process(prefixe_privilege() + ["fstrim", "-av"], "TRIM (fstrim -a)", lourd=True)

    def lancer_nvme(self):
        cible = self.exiger_cible()
        if not cible or "nvme" not in os.path.basename(cible):
            QMessageBox.warning(
                self, "Cible non NVMe",
                "Sélectionnez un disque NVMe (ou une de ses partitions)."
            )
            return
        dev = disque_parent(cible) or cible
        if shutil.which("nvme"):
            self.lancer_process(
                prefixe_privilege() + ["nvme", "smart-log", dev],
                "Attributs NVMe", self.fin_nvme
            )
        elif shutil.which("smartctl"):
            self.lancer_process(
                prefixe_privilege() + ["smartctl", "-a", dev],
                "SMART NVMe (smartctl)", self.fin_nvme
            )
        else:
            QMessageBox.critical(
                self, "Outil manquant",
                "Ni nvme-cli ni smartmontools ne sont installés.\n\n"
                "sudo apt install nvme-cli"
            )

    def fin_nvme(self, code):
        if code != 0:
            return
        texte = self.sortie

        def cherche(motif):
            m = re.search(motif, texte, re.IGNORECASE)
            return m.group(1).strip() if m else None

        morceaux = []
        usure = cherche(r"percentage[_ ]used\s*:\s*(\d+)")
        if usure is not None:
            morceaux.append(f"usure : {usure} %")
        temp = cherche(r"temperature\s*:?\s*(-?\d+)")
        if temp is not None:
            morceaux.append(f"{temp} °C")
        duw = cherche(r"data[_ ]units[_ ]written\s*:\s*([\d, .]+)")
        if duw:
            chiffres = re.sub(r"[^\d]", "", duw)
            if chiffres:
                morceaux.append(f"{int(chiffres) * 512000 / 1e12:.2f} To écrits")
        erreurs = cherche(r"media[_ ]errors\s*:\s*([\d,]+)")
        if erreurs is not None:
            morceaux.append("erreurs médias : " + erreurs.replace(",", ""))
        if morceaux:
            self.log("Synthèse NVMe : " + " · ".join(morceaux))

    def set_boutons_actifs(self, actif):
        for b in (self.btn_demonter, self.btn_verifier_fs, self.btn_reparer_fs,
                  self.btn_debit, self.btn_badblocks, self.btn_trim, self.btn_nvme,
                  self.btn_rafraichir):
            b.setEnabled(actif)
        self.btn_arreter.setEnabled(not actif)

    def lancer_process(self, args, titre, fin=None, lourd=False):
        if self.process is not None:
            QMessageBox.warning(
                self, "Opération en cours",
                "Un outil est déjà en cours d'exécution."
            )
            return
        if lourd:
            prefixe = prefixe_privilege()
            if args[:len(prefixe)] != prefixe:
                prefixe = []  # commande sans élévation : ne rien lui retirer
            args = prefixe + priorite_basse() + args[len(prefixe):]
        self.op_titre = titre
        self.fin_callback = fin
        self.t0 = datetime.now()
        self.duree_op = 0
        self.sortie = ""
        self.log("---")
        self.log("Commande : " + " ".join(args))
        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.MergedChannels)
        self.process.readyReadStandardOutput.connect(self.lire_sortie)
        self.process.finished.connect(lambda code, statut: self.operation_terminee(titre, code))
        self.process.errorOccurred.connect(self.erreur_processus)
        self.process.start(args[0], args[1:])
        self.set_boutons_actifs(False)

    def lire_sortie(self):
        if self.process is None:
            return
        donnees = bytes(self.process.readAllStandardOutput()).decode("utf-8", "replace")
        self.sortie = (self.sortie + donnees)[-200000:]
        self.tampon.ajouter(donnees)

    ERREURS_PROCESSUS = {
        0: "impossible de démarrer (commande introuvable ?)",
        1: "interrompu (arrêt demandé ou plantage)",
        2: "délai dépassé",
        3: "erreur d'écriture",
        4: "erreur de lecture",
        5: "erreur inconnue",
    }

    def decrire_code_retour(self, code):
        if code in (9, 137, -9):
            return "interrompu par l'utilisateur (bouton « Arrêter »)"
        if code in (15, 143, -15):
            return "interrompu (SIGTERM)"
        if code == 1:
            return "échec — voir les messages ci-dessus dans le journal"
        return None

    def operation_terminee(self, titre, code):
        try:
            duree = (datetime.now() - self.t0).total_seconds()
        except Exception:
            duree = 0
        self.duree_op = duree
        self.tampon.vider()
        rappel = self.fin_callback
        self.fin_callback = None
        cause = self.decrire_code_retour(code)
        suffixe = f" ({cause})" if cause else ""
        self.log(f"[{titre}] terminé — code retour {code}{suffixe} — {duree:.0f} s")
        if self.process is not None:
            self.process.deleteLater()
            self.process = None
        self.set_boutons_actifs(True)
        if rappel:
            try:
                rappel(code)
            except Exception as e:
                self.log(f"Erreur d'analyse du résultat : {e}")

    def erreur_processus(self, erreur):
        if self.process is None:
            return
        motif = self.ERREURS_PROCESSUS.get(erreur, f"code {erreur}")
        self.log(f"Erreur du processus : {motif}")
        self.fin_callback = None
        self.process.deleteLater()
        self.process = None
        self.set_boutons_actifs(True)

    def arreter(self):
        if self.process is not None:
            self.btn_arreter.setEnabled(False)
            self.log("Interruption demandée par l'utilisateur...")
            self.process.kill()

    def nettoyer_a_la_fermeture(self):
        if self.process is not None:
            self.fin_callback = None
            arreter_outil_fermeture(self.process, "L'outil en cours", log_fn=self.log)


def arreter_outil_fermeture(processus, nom, log_fn=None):
    """Arrête un outil lancé (QProcess) à la fermeture de sa fenêtre.

    Arrêt doux (SIGTERM), puis forcé (SIGKILL) si l'outil ne répond pas
    dans les 3 secondes. Sans cette attente suivie d'un arrêt forcé, un
    outil lancé en root (photorec, ddrescue) peut survivre à la fenêtre
    et continuer en tâche de fond, orphelin.
    """
    if processus is None or processus.state() == QProcess.NotRunning:
        return
    processus.terminate()
    if not processus.waitForFinished(3000):
        if log_fn:
            log_fn(f"{nom} ne répond pas : arrêt forcé.")
        processus.kill()
        processus.waitForFinished(1000)


# ============================================================
# KareDiag - Choix du disque de destination (Zones 3 et 17)
# Un débutant pense « mon gros disque noir », pas « /media/x/KAREDIAG1 » :
# on lui montre des disques, jamais des chemins.
# ============================================================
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


STYLE_DIALOGUE = """
    QDialog { background-color: #181a1f; }
    QLabel { color: #abb2bf; font-size: 13px; }
    QPushButton {
        background-color: #2188ff; color: white; border-radius: 4px;
        padding: 6px 12px; font-weight: bold; border: none;
    }
    QPushButton:hover { background-color: #006fe6; }
    QPushButton:disabled { background-color: #3b4252; color: #606b7d; }
    QListWidget {
        background-color: #21252b; border: 1px solid #4b5263;
        border-radius: 4px; color: #abb2bf; font-size: 13px;
    }
    QListWidget::item { padding: 8px; border-bottom: 1px solid #3e4451; }
    QListWidget { outline: 0; }
    QListWidget::item:hover { background-color: #2c313a; }
    QListWidget::item:selected { background-color: #2188ff; color: white; }
    QListWidget::item:disabled { background-color: #21252b; color: #606b7d; }
"""


class FenetreReperage(QDialog):
    """« Je ne reconnais pas mon disque » : débrancher puis rebrancher."""

    TEXTES = {
        "debrancher": ("#e5c07b", "Étape 1 sur 2\n\nDébranchez maintenant le câble USB du disque\n"
                       "où vous voulez COPIER vos fichiers.\n\n"
                       "S'il n'est pas encore branché, branchez-le simplement."),
        "rebrancher": ("#e5c07b", "Étape 2 sur 2\n\nParfait. Attendez 5 secondes,\n"
                       "puis rebranchez ce même disque."),
        "trouve": ("#98c379", "Disque trouvé !\n\nOuverture en cours..."),
        "erreur_source": ("#e06c75", "STOP : c'est le disque À SAUVER !\n\nRebranchez-le, "
                          "puis fermez cette fenêtre et recommencez\navec l'autre disque."),
        "plusieurs": ("#e06c75", "Plusieurs disques sont partis en même temps :\n"
                      "ils partagent le même boîtier ou le même câble.\n\n"
                      "Rebranchez-les et utilisez plutôt le numéro de série,\n"
                      "écrit sur l'étiquette du disque."),
        "recommencer": ("#e5c07b", "Disque rebranché.\n\nFermez cette fenêtre, puis recommencez."),
    }

    def __init__(self, parent, disques_interdits, nom_source):
        super().__init__(parent)
        self.setWindowTitle("Retrouver mon disque")
        self.setMinimumWidth(520)
        self.setStyleSheet(STYLE_DIALOGUE)
        self.interdits = disques_interdits
        self.reperage = Reperage(disques_branches(), disques_interdits)
        self.attente = 0
        layout = QVBoxLayout(self)
        alerte = QLabel(f"⚠ Ne débranchez JAMAIS le disque à sauver :\n{nom_source}")
        alerte.setStyleSheet("color: #e06c75; font-weight: bold;")
        alerte.setWordWrap(True)
        layout.addWidget(alerte)
        self.lbl_etape = QLabel("")
        self.lbl_etape.setAlignment(Qt.AlignCenter)
        self.lbl_etape.setMinimumHeight(150)
        layout.addWidget(self.lbl_etape)
        self.bouton = QPushButton("Annuler")
        self.bouton.clicked.connect(self.reject)
        layout.addWidget(self.bouton, alignment=Qt.AlignRight)
        self.afficher()
        self.minuteur = QTimer(self)
        self.minuteur.timeout.connect(self.observer)
        self.minuteur.start(500)

    def afficher(self):
        couleur, texte = self.TEXTES[self.reperage.etape]
        self.lbl_etape.setText(texte)
        self.bouton.setText("Fermer" if self.reperage.etape in (
            "recommencer", "erreur_source", "plusieurs") else "Annuler")
        self.lbl_etape.setStyleSheet(f"font-size: 15px; font-weight: bold; color: {couleur};")

    def observer(self):
        if self.reperage.etape == "trouve":
            self.attente += 1  # laisse le temps de lire les partitions
            if self.attente >= 6:
                self.minuteur.stop()
                self.accept()
            return
        self.reperage.observer(disques_branches())
        self.afficher()

    def done(self, resultat):
        self.minuteur.stop()
        super().done(resultat)


class FenetreDestination(QDialog):
    """Choix du disque de destination dans une liste reconnaissable."""

    def __init__(self, parent, cible_source, prefixe, log_fn=None):
        super().__init__(parent)
        self.setWindowTitle("Où copier vos fichiers ?")
        self.resize(680, 460)
        self.setStyleSheet(STYLE_DIALOGUE)
        self.prefixe = prefixe
        self.log_fn = log_fn
        self.chemin = None       # dossier choisi
        self.automatique = False  # dossier daté, à créer au lancement
        self.destination = None
        self.disques_source = set()
        if cible_source:
            self.disques_source = disques_sous_jacents(cible_source) or {cible_source}
        blocs = lister_blocs()
        # Rebranché, le disque à sauver peut changer de nom (sda → sdc) : son
        # numéro de série permet de continuer à l'écarter.
        self.series_source = {serie_peripherique(d, blocs) for d in self.disques_source} - {None}
        self.signatures_source = {d: signature_disque(d) for d in self.disques_source}
        self.source_debranchee = False
        self.nom_source = " ".join(
            description_peripherique(d, blocs) for d in sorted(self.disques_source)) or "inconnu"

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Choisissez le disque sur lequel copier :"))
        self.liste = QListWidget()
        # Sans cela, la première ligne paraît choisie à l'ouverture.
        self.liste.setFocusPolicy(Qt.ClickFocus)
        self.liste.itemSelectionChanged.connect(self.maj_bouton)
        self.liste.itemDoubleClicked.connect(lambda _: self.valider())
        layout.addWidget(self.liste)
        self.lbl_info = QLabel("")
        self.lbl_info.setWordWrap(True)
        layout.addWidget(self.lbl_info)
        note = QLabel(f"Non proposé, car c'est le disque à sauver : {self.nom_source}")
        note.setWordWrap(True)
        note.setStyleSheet("color: #e5c07b; font-size: 12px;")
        layout.addWidget(note)

        rangee = QHBoxLayout()
        self.btn_reperer = QPushButton("Je ne reconnais pas mon disque")
        self.btn_reperer.clicked.connect(self.reperer)
        self.btn_actualiser = QPushButton("Actualiser")
        self.btn_actualiser.clicked.connect(lambda: self.charger())
        self.btn_parcourir = QPushButton("Parcourir (avancé)...")
        self.btn_parcourir.clicked.connect(self.parcourir)
        for bouton in (self.btn_reperer, self.btn_actualiser, self.btn_parcourir):
            bouton.setAutoDefault(False)
            rangee.addWidget(bouton)
        layout.addLayout(rangee)
        rangee = QHBoxLayout()
        rangee.addStretch(1)
        annuler = QPushButton("Annuler")
        annuler.setAutoDefault(False)
        annuler.clicked.connect(self.reject)
        self.btn_choisir = QPushButton("Choisir ce disque")
        self.btn_choisir.setDefault(True)
        self.btn_choisir.clicked.connect(self.valider)
        rangee.addWidget(annuler)
        rangee.addWidget(self.btn_choisir)
        layout.addLayout(rangee)
        self.charger()

    def source_a_change(self):
        return any(signature_disque(d) != avant or avant is None
                   for d, avant in self.signatures_source.items())

    def abandonner_source_debranchee(self):
        """Nom et montage de la source ont pu changer : tout reprendre."""
        self.source_debranchee = True
        self.liste.clear()
        self.maj_bouton()
        QMessageBox.warning(
            self, "Disque à sauver débranché",
            "Le disque à sauver a été débranché.\n\n"
            "S'il ne l'est pas déjà, rebranchez-le. Cliquez ensuite sur « Rafraîchir »,\n"
            "sélectionnez-le, puis recommencez le choix de la destination.")
        self.reject()

    def exec_(self):
        # Source déjà débranchée à l'ouverture : ne rien proposer.
        return QDialog.Rejected if self.source_debranchee else super().exec_()

    def charger(self, disque_a_choisir=None):
        self.liste.clear()
        if self.source_a_change():
            self.abandonner_source_debranchee()
            return
        destinations = [d for d in en_arriere_plan(lister_destinations, self.disques_source)
                        if not d["serie"] or d["serie"] not in self.series_source]
        for d in destinations:
            element = QListWidgetItem(texte_destination(d))
            element.setData(Qt.UserRole, d)
            utilisable = not (d["lecture_seule"] or d.get("cle_live"))
            if not utilisable:
                element.setFlags(element.flags() & ~Qt.ItemIsEnabled)
            self.liste.addItem(element)
            if disque_a_choisir and d["disque"] == disque_a_choisir and utilisable:
                self.liste.setCurrentItem(element)
        if not any(not (d["lecture_seule"] or d.get("cle_live")) for d in destinations):
            self.lbl_info.setText(
                "Aucun disque utilisable. Branchez un disque USB, puis « Actualiser ». "
                "S'il est neuf ou vide, formatez-le d'abord en Zone 7.")
        else:
            self.lbl_info.setText("")
        self.maj_bouton()

    def maj_bouton(self):
        self.btn_choisir.setEnabled(bool(self.liste.selectedItems()))

    def operation_en_cours(self):
        """Un test SMART tourne : ce n'est pas le moment de débrancher."""
        fenetre = self.parent()
        while fenetre is not None:
            if any(t.get("etat") == "en_cours"
                   for t in getattr(fenetre, "tests_smart", {}).values()):
                return True
            fenetre = fenetre.parent()
        return False

    def reperer(self):
        if self.operation_en_cours():
            QMessageBox.warning(
                self, "Test en cours",
                "Un test SMART est en cours (Zone 14).\n"
                "Attendez sa fin ou arrêtez-le avant de débrancher un disque.")
            return
        en_arriere_plan(os.sync)  # rien ne doit rester à écrire
        blocs_avant = lister_blocs()
        fenetre = FenetreReperage(self, self.disques_source, self.nom_source)
        accepte = fenetre.exec_() == QDialog.Accepted
        trouve = fenetre.reperage.trouve if accepte else None
        en_arriere_plan(demonter_orphelins)
        if fenetre.reperage.source_debranchee:
            self.abandonner_source_debranchee()
            return
        if not trouve:
            self.charger()
            return
        blocs = lister_blocs()
        parti = fenetre.reperage.parti
        avant = identite_affichee(parti, blocs_avant) if parti else None
        apres = identite_affichee(trouve, blocs)
        if parti and avant is None:
            # Rien à quoi comparer : on ne désigne pas un disque à l'aveugle.
            self.charger()
            self.lbl_info.setText(
                f"Disque rebranché : {apres or trouve}.\nKareDiag n'a pas pu lire l'identité "
                "du disque débranché : si c'est bien le vôtre, sélectionnez-le dans la liste.")
            return
        if avant and avant != apres:
            self.charger()
            self.lbl_info.setText(
                f"⚠ Vous avez rebranché un AUTRE disque que celui débranché.\n"
                f"Débranché : {avant}\nRebranché : {apres or 'inconnu'}\n"
                "Choisissez vous-même dans la liste.")
            return
        if parti and not serie_peripherique(trouve, blocs):
            # Modèle et taille identiques, mais rien ne prouve que c'est lui.
            self.charger()
            self.lbl_info.setText(
                f"Ce disque vient d'être rebranché : {apres}.\nSon adaptateur ne donne pas "
                "de numéro de série : si c'est bien le vôtre, sélectionnez-le dans la liste.")
            return
        self.charger(trouve)
        if trouve:
            if self.liste.selectedItems():
                self.lbl_info.setText("C'est celui-ci : il est sélectionné dans la liste.")
            elif any(self.liste.item(i).data(Qt.UserRole).get("cle_live")
                     and self.liste.item(i).data(Qt.UserRole)["disque"] == trouve
                     for i in range(self.liste.count())):
                self.lbl_info.setText(
                    "C'est une clé de démarrage Linux : gardez-la pour démarrer un PC, "
                    "et choisissez un autre disque.")
            else:
                self.lbl_info.setText(
                    f"Disque trouvé ({description_peripherique(trouve)}), mais il n'est pas "
                    "utilisable tel quel. S'il est vide, formatez-le en Zone 7.")

    def valider(self):
        elements = self.liste.selectedItems()
        if not elements:
            return
        if self.source_a_change():
            self.abandonner_source_debranchee()
            return
        d = elements[0].data(Qt.UserRole)
        if d.get("doute_live") and QMessageBox.question(
                self, "Clé de démarrage non identifiée",
                "KareDiag n'a pas pu identifier la clé sur laquelle cette session a "
                f"démarré.\n\nÊtes-vous sûr que ce disque N'EST PAS votre clé de "
                f"démarrage ?\n\n{nom_destination(d)}",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        point = d["point"]
        if not point:
            try:
                point, erreur = en_arriere_plan(ouvrir_disque, d)
            except Exception as e:
                point, erreur = None, str(e)
            if not point:
                QMessageBox.critical(
                    self, "Ouverture impossible",
                    f"KareDiag n'a pas pu ouvrir {nom_destination(d)}.\n\n{erreur}")
                return
        if os.statvfs(point).f_flag & os.ST_RDONLY:
            QMessageBox.critical(
                self, "Disque en lecture seule",
                f"{nom_destination(d)} est en lecture seule : impossible d'y copier.\n"
                "Disque Windows mal éteint ou protégé ? Choisissez-en un autre.")
            self.charger()
            return
        self.destination = d
        self.chemin = dossier_date(point, self.prefixe)
        self.automatique = True
        self.accept()

    def parcourir(self):
        points = disques_dans_media()
        depart = os.path.dirname(points[0]) if points else os.path.expanduser("~")
        chemin = choisir_dossier(self, "Dossier de destination", depart, log_fn=self.log_fn)
        if chemin:
            self.chemin = chemin
            self.accept()


class KRecuperationWindow(DialogueAvecNettoyage):
    """Zone 3 : récupération de données (PhotoRec non-interactif, TestDisk)."""

    def __init__(self, parent=None, disque_courant=None):
        super().__init__(parent)
        self.setWindowTitle("KareDiag - Récupération de données (Zone 3)")
        self.resize(800, 640)
        self.setMinimumSize(700, 560)
        self.tampon = TamponJournal(self, self.logg)
        self.process = None
        self.disque_courant = disque_courant

        self.setStyleSheet("""
            QDialog { background-color: #181a1f; }
            QGroupBox {
                color: #00bcd4; font-weight: bold; font-size: 13px;
                border: 2px solid #3e4451; border-radius: 8px;
                margin-top: 12px; background-color: rgba(33, 37, 43, 210);
            }
            QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 5px; }
            QPushButton {
                background-color: #2188ff; color: white; border-radius: 4px;
                padding: 6px 12px; font-weight: bold; border: none;
            }
            QPushButton:hover { background-color: #006fe6; }
            QPushButton:disabled { background-color: #3b4252; color: #606b7d; }
            QLabel { color: #abb2bf; font-size: 12px; }
            QComboBox, QLineEdit {
                background-color: #21252b; border: 1px solid #4b5263;
                border-radius: 4px; padding: 4px; color: #abb2bf;
            }
        """)

        layout = QVBoxLayout(self)

        titre = QLabel("Zone 3 - Récupération de données")
        titre.setStyleSheet("font-size: 14px; font-weight: bold; color: #00bcd4;")
        titre.setAlignment(Qt.AlignCenter)
        layout.addWidget(titre)

        note = QLabel(
            "PhotoRec récupère les fichiers effacés ; TestDisk (interactif, dans un terminal) répare les partitions perdues.\n"
            "La destination doit TOUJOURS être sur un autre disque que la cible.\n"
            "Disque défaillant ? Clonez-le d'abord (Zone 4), puis scannez l'image .img."
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        row_guide = QHBoxLayout()
        self.btn_guide = QPushButton("❓ Guide : récupérer des données sans faire de bêtises")
        self.btn_guide.setStyleSheet("background-color: #3f7f3f;")
        self.btn_guide.clicked.connect(self.ouvrir_kguide)
        row_guide.addWidget(self.btn_guide)
        row_guide.addStretch(1)
        layout.addLayout(row_guide)

        groupe_cible = QGroupBox(" Cible à analyser ")
        row_cible = QHBoxLayout()
        row_cible.addWidget(QLabel("Disque / partition :"))
        self.combo_cible = QComboBox()
        self.combo_cible.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        row_cible.addWidget(self.combo_cible, stretch=1)
        self.btn_rafraichir = QPushButton("Rafraîchir")
        self.btn_rafraichir.clicked.connect(self.charger_cibles)
        row_cible.addWidget(self.btn_rafraichir)
        groupe_cible.setLayout(row_cible)
        layout.addWidget(groupe_cible)

        groupe_dest = QGroupBox(" Dossier de destination (sur un AUTRE disque) ")
        row_dest = QHBoxLayout()
        self.txt_dest = QLineEdit()
        self.dossier_auto = None
        self.btn_dest = QPushButton("Choisir le disque...")
        self.btn_dest.clicked.connect(self.choisir_destination)
        row_dest.addWidget(self.txt_dest, stretch=1)
        row_dest.addWidget(self.btn_dest)
        groupe_dest.setLayout(row_dest)
        layout.addWidget(groupe_dest)

        self.lbl_outils = QLabel("Outils : vérification en cours...")
        self.lbl_outils.setStyleSheet("font-weight: bold;")
        layout.addWidget(self.lbl_outils)

        row_btns = QHBoxLayout()
        self.btn_photorec = QPushButton("Lancer PhotoRec")
        self.btn_photorec.clicked.connect(self.lancer_photorec)
        self.btn_testdisk = QPushButton("Ouvrir TestDisk (terminal)")
        self.btn_testdisk.clicked.connect(self.ouvrir_testdisk)
        self.btn_arreter = QPushButton("Arrêter")
        self.btn_arreter.setEnabled(False)
        self.btn_arreter.clicked.connect(self.arreter)
        row_btns.addWidget(self.btn_photorec)
        row_btns.addWidget(self.btn_testdisk)
        row_btns.addWidget(self.btn_arreter)
        layout.addLayout(row_btns)

        groupe_log = QGroupBox(" Journal des opérations ")
        log_layout = QVBoxLayout(groupe_log)
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setStyleSheet("""
            background-color: #1e1e1e;
            color: #00ff00;
            font-family: monospace;
            font-size: 10px;
            border: 1px solid #3e4451;
            border-radius: 4px;
        """)
        log_layout.addWidget(self.log_text)
        layout.addWidget(groupe_log)

        self.txt_dest.setText(bureau_utilisateur())
        self.charger_cibles()
        self.verifier_outils()

    def logg(self, message):
        self.log_text.append(message)

    def ouvrir_kguide(self):
        self.fenetre_kguide = KGuideRecuperationWindow(self)
        self.fenetre_kguide.exec_()

    def charger_cibles(self):
        avant = self.combo_cible.currentData()
        self.combo_cible.clear()
        for b in lister_blocs():
            self.combo_cible.addItem(b["affichage"], b["nom"])
        for cible in (avant, self.disque_courant):
            if cible:
                idx = self.combo_cible.findData(cible)
                if idx >= 0:
                    self.combo_cible.setCurrentIndex(idx)
                    break

    def choisir_destination(self):
        fenetre = FenetreDestination(
            self, self.combo_cible.currentData(), "Recuperation", log_fn=self.logg)
        if fenetre.exec_() == QDialog.Accepted:
            self.dossier_auto = fenetre.chemin if fenetre.automatique else None
            self.txt_dest.setText(fenetre.chemin)
        elif fenetre.source_debranchee:
            self.charger_cibles()

    def verifier_outils(self):
        photorec = shutil.which("photorec")
        testdisk = shutil.which("testdisk")
        ddrescue = shutil.which("ddrescue")
        self.lbl_outils.setText(
            "Outils : PhotoRec " + ("✅" if photorec else "❌")
            + " | TestDisk " + ("✅" if testdisk else "❌")
            + " | ddrescue " + ("✅" if ddrescue else "❌")
        )
        if photorec and testdisk:
            self.lbl_outils.setStyleSheet("font-weight: bold; color: #98c379;")
        else:
            self.lbl_outils.setStyleSheet("font-weight: bold; color: #e5c07b;")
            self.logg("Outils manquants — installation : sudo apt install testdisk gddrescue")
        return bool(photorec)

    def verifier_destination(self, cible):
        if not os.path.exists(cible):
            QMessageBox.critical(
                self, "Disque absent",
                f"{cible} n'est plus branché. Rebranchez-le, puis « Rafraîchir ».")
            return False
        dossier = chemin = self.txt_dest.text().strip()
        if chemin and chemin == self.dossier_auto and not os.path.isdir(chemin):
            # Dossier du jour : créé seulement une fois le disque vérifié.
            chemin = os.path.dirname(chemin)
        if not chemin or not os.path.isdir(chemin):
            QMessageBox.critical(
                self, "Destination invalide",
                "Choisissez un dossier de destination existant."
            )
            return False
        try:
            res = subprocess.run(["df", "-P", chemin], capture_output=True, text=True)
            lignes = res.stdout.strip().splitlines()
            if len(lignes) >= 2:
                device_dest = lignes[1].split()[0]
                disques_dest = disques_sous_jacents(device_dest) or {device_dest}
                disques_cible = disques_sous_jacents(cible) or {cible}
                if disques_dest & disques_cible:
                    QMessageBox.critical(
                        self, "Opération interdite",
                        "La destination se trouve sur le même disque que la cible.\n"
                        "Récupérer vers le même disque risque d'écraser les données\n"
                        "à récupérer. Choisissez un dossier sur un autre disque."
                    )
                    return False
            if dossier != chemin:
                creer_dossier_destination(dossier)
        except Exception as e:
            QMessageBox.critical(self, "Vérification impossible", str(e))
            return False
        return True

    def lancer_photorec(self):
        if self.process is not None:
            QMessageBox.warning(self, "Opération en cours", "Une analyse est déjà en cours.")
            return
        cible = self.combo_cible.currentData()
        if not cible:
            QMessageBox.warning(self, "Cible invalide", "Sélectionnez un disque ou une partition à analyser.")
            return
        if not shutil.which("photorec"):
            QMessageBox.critical(
                self, "Outil manquant",
                "photorec est introuvable sur ce système.\n"
                "Installez le paquet requis :\n\nsudo apt install testdisk"
            )
            return
        if not self.verifier_destination(cible):
            return
        prefixe_recup = os.path.join(self.txt_dest.text().strip(), "recup")
        # PhotoRec crée recup.1, recup.2... : on retient ceux d'avant pour
        # ne compter, à la fin, que les fichiers de cette récupération.
        self.dossier_photorec = self.txt_dest.text().strip()
        self.dossiers_avant = set(glob.glob(prefixe_recup + ".*"))
        args = prefixe_privilege() + priorite_basse() + [
            "photorec", "/d", prefixe_recup, "/cmd", cible, "fileopt,everything,enable,search"
        ]
        self.logg("---")
        self.logg("Commande : " + " ".join(args))
        QApplication.processEvents()
        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.MergedChannels)
        self.process.readyReadStandardOutput.connect(self.lire_sortie)
        self.process.finished.connect(lambda code, statut: self.operation_terminee("PhotoRec", code, statut))
        self.process.errorOccurred.connect(self.erreur_processus)
        self.arret_demande = False
        self.process.start(args[0], args[1:])
        self.btn_photorec.setEnabled(False)
        self.btn_arreter.setEnabled(True)
        self.logg(
            f"PhotoRec lancé sur {cible}.\n"
            f"Les fichiers seront récupérés sous : {self.txt_dest.text().strip()}/recup.X\n"
            "(appuyez sur Arrêter pour interrompre à tout moment)"
        )

    def ouvrir_testdisk(self):
        cible = self.combo_cible.currentData()
        if not cible:
            QMessageBox.warning(self, "Cible invalide", "Sélectionnez un disque ou une partition.")
            return
        if not shutil.which("testdisk"):
            QMessageBox.critical(
                self, "Outil manquant",
                "testdisk est introuvable sur ce système.\n"
                "Installez le paquet requis :\n\nsudo apt install testdisk"
            )
            return
        cible_sh = shlex.quote(cible)
        script = (
            f"pkexec testdisk {cible_sh}\n"
            "code=$?\n"
            "if [ $code -eq 126 ] || [ $code -eq 127 ]; then\n"
            "    echo \"\"\n"
            "    echo \"Authentification PolicyKit refusée ou annulée.\"\n"
            "    printf 'Relancer TestDisk SANS privilèges (analyse seule, aucune "
            "écriture possible) ? [o/N] '\n"
            "    read -r reponse\n"
            f"    case \"$reponse\" in o|O|oui|Oui) testdisk {cible_sh} ;; esac\n"
            "fi\n"
            "echo \"\"\n"
            "echo \"Appuyez sur Entrée pour fermer ce terminal.\"\n"
            "read -r _\n"
        )
        candidats = [
            ["x-terminal-emulator", "-e", "sh", "-c", script],
            ["konsole", "-e", "sh", "-c", script],
            ["gnome-terminal", "--", "sh", "-c", script],
            ["xfce4-terminal", "-e", "sh", "-c", script],
            ["qterminal", "-e", "sh", "-c", script],
            ["xterm", "-e", "sh", "-c", script],
        ]
        for cmd in candidats:
            if shutil.which(cmd[0]):
                try:
                    subprocess.Popen(cmd, start_new_session=True)
                    self.logg(f"TestDisk lancé avec privilèges (pkexec) dans {cmd[0]} sur {cible}.")
                    self.logg("Le mot de passe est demandé dans une fenêtre graphique "
                              "PolicyKit (pas dans le terminal). Si vous le refusez, le "
                              "terminal proposera de relancer TestDisk sans privilèges "
                              "(analyse seule, aucune écriture possible).")
                    return
                except Exception:
                    continue
        QMessageBox.critical(
            self, "Terminal introuvable",
            "Aucun terminal détecté (xterm, konsole, gnome-terminal...).\n"
            f"Lancez manuellement : testdisk {cible}"
        )

    def lire_sortie(self):
        if self.process is None:
            return
        donnees = nettoyer_sortie_terminal(
            bytes(self.process.readAllStandardOutput()).decode("utf-8", "replace"))
        self.tampon.ajouter(donnees)

    def operation_terminee(self, nom, code, statut):
        self.tampon.vider()
        self.process = None
        self.btn_photorec.setEnabled(True)
        self.btn_arreter.setEnabled(False)
        dest = self.txt_dest.text().strip()
        if dest:
            for dossier_recup in sorted(glob.glob(os.path.join(dest, "recup") + "*")):
                en_arriere_plan(rendre_proprietaire, dossier_recup, log_fn=self.logg)
        interrompu = statut == QProcess.CrashExit or getattr(self, "arret_demande", False)
        if interrompu:
            self.logg(f"{nom} : interrompu.")
        elif code == 0:
            self.logg(f"{nom} : terminé avec succès.")
        else:
            self.logg(f"{nom} : terminé avec le code retour {code}.")
        self.afficher_bilan_photorec(interrompu or code != 0)

    def afficher_bilan_photorec(self, incomplet):
        """Rassure : combien de fichiers sont à l'abri, de quelles familles, où."""
        dossier = getattr(self, "dossier_photorec", "") or self.txt_dest.text().strip()
        nouveaux = sorted(set(glob.glob(os.path.join(dossier, "recup.*")))
                          - getattr(self, "dossiers_avant", set()))
        bilan = en_arriere_plan(bilan_recuperation, nouveaux)
        total = sum(bilan.values())
        self.logg(f"Bilan : {total} fichier(s) récupéré(s)"
                  + (f" ({texte_bilan_recuperation(bilan)})" if total else "") + ".")
        boite = QMessageBox(self)
        if total:
            boite.setIcon(QMessageBox.Information)
            boite.setWindowTitle("Récupération interrompue" if incomplet else "Récupération terminée")
            boite.setText(
                f"✅ {total:,} fichier(s) récupéré(s)".replace(",", " ")
                + (" avant l'arrêt" if incomplet else "") + f", dans :\n{dossier}\n\n"
                f"{texte_bilan_recuperation(bilan)}\n\n"
                "Les noms d'origine sont perdus (f123456.jpg...) : c'est normal avec PhotoRec.\n"
                "Vos fichiers sont à l'abri. Triez-les plus tard, à votre rythme.")
        else:
            boite.setIcon(QMessageBox.Warning)
            boite.setWindowTitle("Aucun fichier récupéré")
            boite.setText(
                "PhotoRec n'a récupéré aucun fichier" + (" avant l'arrêt" if incomplet else "")
                + ".\n\nConsultez le journal ci-dessous. Si le disque est très abîmé, voyez le "
                "guide (Zone 16) avant de réessayer.")
        bouton_ouvrir = boite.addButton("Ouvrir le dossier", QMessageBox.ActionRole) \
            if total else None
        boite.addButton(QMessageBox.Ok)
        boite.exec_()
        if bouton_ouvrir is not None and boite.clickedButton() is bouton_ouvrir:
            if not ouvrir_dossier_utilisateur(dossier):
                QMessageBox.information(
                    self, "Ouvrir le dossier",
                    f"Ouvrez ce dossier dans votre gestionnaire de fichiers :\n{dossier}")

    def erreur_processus(self, erreur):
        if erreur == QProcess.Crashed and getattr(self, "arret_demande", False):
            return  # fin normale d'un arrêt voulu : rien à signaler
        self.logg(f"Erreur de processus : {erreur}")
        if erreur == QProcess.FailedToStart:
            # Le processus n'a jamais démarré : « finished » ne sera pas émis,
            # il faut donc rendre la main nous-mêmes.
            self.process = None
            self.btn_photorec.setEnabled(True)
            self.btn_arreter.setEnabled(False)
            self.logg("PhotoRec n'a pas pu démarrer (outil absent, ou "
                      "autorisation refusée).")
            QMessageBox.warning(
                self, "Démarrage impossible",
                "PhotoRec n'a pas pu démarrer.\n"
                "Vérifiez que le paquet testdisk est installé et que "
                "l'authentification administrateur n'a pas été refusée.")

    def arreter(self):
        if self.process is not None:
            self.arret_demande = True
            self.btn_arreter.setEnabled(False)
            self.logg("Arrêt demandé...")
            self.process.terminate()
            processus = self.process
            QTimer.singleShot(3000, lambda: self.forcer_arret(processus))

    def forcer_arret(self, processus):
        # Une nouvelle opération a pu démarrer depuis : ne jamais la tuer.
        if self.process is processus and processus.state() != QProcess.NotRunning:
            self.logg("PhotoRec ne répond pas : arrêt forcé.")
            self.process.kill()

    def nettoyer_a_la_fermeture(self):
        if self.process is not None:
            self.logg("Fermeture de la fenêtre : arrêt de PhotoRec...")
            arreter_outil_fermeture(self.process, "PhotoRec", log_fn=self.logg)


class KClonageWindow(DialogueAvecNettoyage):
    """Zone 4 : clonage de disques et de partitions via ddrescue."""

    MODES = {
        "Disque → Disque": ("disk", "disk"),
        "Disque → Image (.img)": ("disk", "fichier"),
        "Partition → Partition": ("part", "part"),
        "Image (.img) → Disque / Partition": ("fichier", "tout"),
    }

    def __init__(self, parent=None, disque_courant=None):
        super().__init__(parent)
        self.setWindowTitle("KareDiag - Clonage (Zone 4)")
        self.resize(820, 660)
        self.setMinimumSize(740, 580)
        self.tampon = TamponJournal(self, self.logg)
        self.suivi = SuiviDdrescue()
        self.process = None
        self.blocs = []
        self.disque_courant = disque_courant
        self.process_empreinte = None
        self.mode_empreinte = None
        self.chemin_empreinte = None
        self.chemin_reference = None
        self.arret_demande = False
        self.fermeture_en_cours = False

        self.setStyleSheet("""
            QDialog { background-color: #181a1f; }
            QGroupBox {
                color: #00bcd4; font-weight: bold; font-size: 13px;
                border: 2px solid #3e4451; border-radius: 8px;
                margin-top: 12px; background-color: rgba(33, 37, 43, 210);
            }
            QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 5px; }
            QPushButton {
                background-color: #2188ff; color: white; border-radius: 4px;
                padding: 6px 12px; font-weight: bold; border: none;
            }
            QPushButton:hover { background-color: #006fe6; }
            QPushButton:disabled { background-color: #3b4252; color: #606b7d; }
            QLabel, QCheckBox { color: #abb2bf; font-size: 12px; }
            QComboBox, QLineEdit {
                background-color: #21252b; border: 1px solid #4b5263;
                border-radius: 4px; padding: 4px; color: #abb2bf;
            }
            QProgressBar {
                background-color: #21252b; border: 1px solid #4b5263;
                border-radius: 4px; color: white; text-align: center;
            }
            QProgressBar::chunk { background-color: #2188ff; border-radius: 3px; }
        """)

        layout = QVBoxLayout(self)

        titre = QLabel("Zone 4 - Clonage de disques ou de partitions")
        titre.setStyleSheet("font-size: 14px; font-weight: bold; color: #00bcd4;")
        titre.setAlignment(Qt.AlignCenter)
        layout.addWidget(titre)

        note = QLabel(
            "Outil : ddrescue (reprise possible après interruption, journal d'erreurs conservé).\n"
            "ATTENTION : la DESTINATION est entièrement écrasée. Vérifiez le sens du clonage.\n"
            "Source et destination doivent être sur des disques différents."
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        groupe_sd = QGroupBox(" Source et destination ")
        gr = QGridLayout(groupe_sd)

        self.combo_mode = QComboBox()
        self.combo_mode.addItems(list(self.MODES.keys()))
        gr.addWidget(QLabel("Mode :"), 0, 0)
        gr.addWidget(self.combo_mode, 0, 1)
        self.btn_rafraichir = QPushButton("Rafraîchir")
        self.btn_rafraichir.clicked.connect(self.charger_cibles)
        gr.addWidget(self.btn_rafraichir, 0, 2)

        gr.addWidget(QLabel("Source :"), 1, 0)
        self.stack_source = QStackedWidget()
        page_src_device = QWidget()
        lay_src = QVBoxLayout(page_src_device)
        lay_src.setContentsMargins(0, 0, 0, 0)
        self.combo_source = QComboBox()
        self.combo_source.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.combo_source.currentIndexChanged.connect(self.maj_resume)
        lay_src.addWidget(self.combo_source)
        page_src_fichier = QWidget()
        lay_srcf = QHBoxLayout(page_src_fichier)
        lay_srcf.setContentsMargins(0, 0, 0, 0)
        self.txt_image_src = QLineEdit()
        self.txt_image_src.setPlaceholderText("Chemin de l'image source (.img)...")
        self.txt_image_src.textChanged.connect(self.maj_resume)
        self.btn_image_src = QPushButton("Parcourir...")
        self.btn_image_src.clicked.connect(self.choisir_image_src)
        lay_srcf.addWidget(self.txt_image_src, stretch=1)
        lay_srcf.addWidget(self.btn_image_src)
        self.stack_source.addWidget(page_src_device)
        self.stack_source.addWidget(page_src_fichier)
        gr.addWidget(self.stack_source, 1, 1, 1, 2)

        gr.addWidget(QLabel("Destination :"), 2, 0)
        self.stack_dest = QStackedWidget()
        page_dst_device = QWidget()
        lay_dst = QVBoxLayout(page_dst_device)
        lay_dst.setContentsMargins(0, 0, 0, 0)
        self.combo_dest = QComboBox()
        self.combo_dest.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.combo_dest.currentIndexChanged.connect(self.maj_resume)
        lay_dst.addWidget(self.combo_dest)
        page_dst_fichier = QWidget()
        lay_dstf = QHBoxLayout(page_dst_fichier)
        lay_dstf.setContentsMargins(0, 0, 0, 0)
        self.txt_image_dest = QLineEdit()
        self.txt_image_dest.setPlaceholderText("Chemin de l'image à créer (.img)...")
        self.txt_image_dest.textChanged.connect(self.maj_resume)
        self.btn_image_dest = QPushButton("Parcourir...")
        self.btn_image_dest.clicked.connect(self.choisir_image_dest)
        lay_dstf.addWidget(self.txt_image_dest, stretch=1)
        lay_dstf.addWidget(self.btn_image_dest)
        self.stack_dest.addWidget(page_dst_device)
        self.stack_dest.addWidget(page_dst_fichier)
        gr.addWidget(self.stack_dest, 2, 1, 1, 2)

        layout.addWidget(groupe_sd)

        self.lbl_resume = QLabel("")
        self.lbl_resume.setStyleSheet("font-weight: bold; color: #e5c07b;")
        layout.addWidget(self.lbl_resume)

        row_btns = QHBoxLayout()
        self.btn_lancer = QPushButton("Lancer le clonage")
        self.btn_lancer.clicked.connect(self.lancer_clonage)
        self.btn_arreter = QPushButton("Arrêter")
        self.btn_arreter.setEnabled(False)
        self.btn_arreter.clicked.connect(self.arreter)
        row_btns.addWidget(self.btn_lancer)
        row_btns.addWidget(self.btn_arreter)
        layout.addLayout(row_btns)

        row_empreinte = QHBoxLayout()
        self.chk_empreinte = QCheckBox(
            "Calculer l'empreinte SHA-256 après un clonage vers une image")
        self.chk_empreinte.setChecked(True)
        self.btn_verif_empreinte = QPushButton("Vérifier une image")
        self.btn_verif_empreinte.clicked.connect(self.verifier_image)
        row_empreinte.addWidget(self.chk_empreinte)
        row_empreinte.addWidget(self.btn_verif_empreinte)
        layout.addLayout(row_empreinte)

        self.barre_clonage = QProgressBar()
        self.barre_clonage.setRange(0, 10000)
        self.lbl_clonage = QLabel("")
        self.lbl_clonage.setStyleSheet("color: #98c379; font-weight: bold;")
        self.lbl_clonage.setWordWrap(True)
        for element in (self.barre_clonage, self.lbl_clonage):
            element.hide()
            layout.addWidget(element)

        groupe_log = QGroupBox(" Journal du clonage ")
        log_layout = QVBoxLayout(groupe_log)
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setStyleSheet("""
            background-color: #1e1e1e;
            color: #00ff00;
            font-family: monospace;
            font-size: 10px;
            border: 1px solid #3e4451;
            border-radius: 4px;
        """)
        log_layout.addWidget(self.log_text)
        layout.addWidget(groupe_log)

        self.combo_mode.currentTextChanged.connect(self.maj_mode)
        self.charger_cibles()
        self.maj_mode()
        self.verifier_outils()

    def logg(self, message):
        self.log_text.append(message)

    def logg_avertissement(self, message):
        """Ligne d'avertissement en orange, bien visible dans le flot vert."""
        self.log_text.append(html_ligne_avertissement(message))

    def verifier_outils(self):
        if shutil.which("ddrescue"):
            return True
        self.logg("ddrescue introuvable — installation : sudo apt install gddrescue")
        return False

    def types_autorises(self, cle):
        if cle == "disk":
            return {"disk"}
        if cle == "part":
            return {"part"}
        return {"disk", "part"}

    def remplir_combo(self, combo, types, preselection=None):
        avant = combo.currentData()
        combo.clear()
        for b in self.blocs:
            if b["type"] in types:
                combo.addItem(b["affichage"], b["nom"])
        for cible in (avant, preselection):
            if cible:
                idx = combo.findData(cible)
                if idx >= 0:
                    combo.setCurrentIndex(idx)
                    break

    def charger_cibles(self):
        type_src, type_dst = self.MODES[self.combo_mode.currentText()]
        self.blocs = lister_blocs()
        self.remplir_combo(self.combo_source, self.types_autorises(type_src), self.disque_courant)
        self.remplir_combo(self.combo_dest, self.types_autorises(type_dst))
        self.maj_resume()

    def maj_mode(self):
        type_src, type_dst = self.MODES[self.combo_mode.currentText()]
        self.stack_source.setCurrentIndex(0 if type_src != "fichier" else 1)
        self.stack_dest.setCurrentIndex(0 if type_dst != "fichier" else 1)
        self.charger_cibles()

    def chemin_source(self):
        type_src, _ = self.MODES[self.combo_mode.currentText()]
        if type_src == "fichier":
            return self.txt_image_src.text().strip() or None
        return self.combo_source.currentData()

    def chemin_destination(self):
        _, type_dst = self.MODES[self.combo_mode.currentText()]
        if type_dst == "fichier":
            return self.txt_image_dest.text().strip() or None
        return self.combo_dest.currentData()

    def choisir_image_src(self):
        chemin, _ = QFileDialog.getOpenFileName(
            self, "Image disque source", os.path.expanduser("~"),
            "Images disque (*.img *.iso *.dd *.bin);;Tous les fichiers (*)"
        )
        if chemin:
            self.txt_image_src.setText(chemin)
            self.maj_resume()

    def choisir_image_dest(self):
        chemin, _ = QFileDialog.getSaveFileName(
            self, "Image disque à créer",
            os.path.join(os.path.expanduser("~"), "karediag_clonage.img"),
            "Images disque (*.img)"
        )
        if chemin:
            self.txt_image_dest.setText(chemin)
            self.maj_resume()

    def maj_resume(self):
        src = self.chemin_source()
        dst = self.chemin_destination()
        self.lbl_resume.setText(
            f"SOURCE : {src or 'à choisir'}   ➔   DESTINATION : {dst or 'à choisir'}   (la destination sera écrasée)"
        )

    def lancer_clonage(self):
        if self.process is not None:
            QMessageBox.warning(self, "Opération en cours", "Un clonage est déjà en cours.")
            return
        if not shutil.which("ddrescue"):
            QMessageBox.critical(
                self, "Outil manquant",
                "ddrescue est introuvable sur ce système.\n"
                "Installez le paquet requis :\n\nsudo apt install gddrescue"
            )
            return
        mode = self.combo_mode.currentText()
        type_src, type_dst = self.MODES[mode]
        src = self.chemin_source()
        dst = self.chemin_destination()
        if not src:
            QMessageBox.warning(self, "Source manquante", "Choisissez une source valide.")
            return
        if not dst:
            QMessageBox.warning(self, "Destination manquante", "Choisissez une destination valide.")
            return

        if type_src == "fichier" and not os.path.isfile(src):
            QMessageBox.critical(self, "Source introuvable", f"L'image {src} n'existe pas.")
            return
        if type_dst == "fichier":
            dossier = os.path.dirname(dst) or "."
            if not os.path.isdir(dossier):
                QMessageBox.critical(self, "Destination invalide", f"Le dossier {dossier} n'existe pas.")
                return

        # Un fichier image compte pour le disque qui le porte : cloner un
        # disque vers une image stockée sur lui-même (ou une image vers le
        # disque qui la contient) détruirait la source.
        dossier_dst = dst if type_dst != "fichier" else (os.path.dirname(dst) or ".")
        if src == dst or (disques_du_chemin(src) & disques_du_chemin(dossier_dst)):
            QMessageBox.critical(
                self, "Collision interdite",
                "Source et destination sont sur le même disque\n"
                "(une image .img appartient au disque qui la contient).\n"
                "Le clonage écraserait la source — opération refusée."
            )
            return

        # Tailles relues à l'instant : les disques ont pu être débranchés ou
        # remplacés depuis l'ouverture de la fenêtre.
        try:
            blocs_actuels = lister_blocs() or self.blocs
        except Exception:
            blocs_actuels = self.blocs
        tailles = {b["nom"]: b["taille"] for b in blocs_actuels if isinstance(b["taille"], int)}
        if type_src == "fichier":
            taille_src = os.path.getsize(src)
        else:
            taille_src = tailles.get(src)

        if type_dst != "fichier":
            taille_dst = tailles.get(dst)
            if taille_src is None:
                QMessageBox.critical(
                    self, "Taille inconnue",
                    "Taille de la source inconnue. Cliquez sur Rafraîchir et réessayez."
                )
                return
            if taille_dst is None:
                QMessageBox.critical(
                    self, "Taille inconnue",
                    "Taille de la destination inconnue. Cliquez sur Rafraîchir et réessayez."
                )
                return
            if taille_src > taille_dst:
                QMessageBox.critical(
                    self, "Destination trop petite",
                    f"La destination ({taille_dst / 1024**3:.2f} Go) est plus petite que "
                    f"la source ({taille_src / 1024**3:.2f} Go).\nClonage refusé."
                )
                return

            if device_contient_systeme(dst):
                QMessageBox.critical(
                    self, "Opération interdite",
                    f"{dst} contient le système actif ou le support de démarrage "
                    "(clé Live),\nou KareDiag n'a pas pu vérifier le contraire.\nClonage refusé."
                )
                return
        else:
            dossier = os.path.dirname(dst) or "."
            if taille_src is not None:
                try:
                    libre = shutil.disk_usage(dossier).free
                    # Une image déjà présente (reprise possible) occupe déjà
                    # une partie de la place nécessaire.
                    deja = os.path.getsize(dst) if os.path.isfile(dst) else 0
                    if libre + deja < taille_src:
                        QMessageBox.critical(
                            self, "Espace insuffisant",
                            f"L'espace libre de {dossier} ({libre / 1024**3:.2f} Go) est "
                            f"insuffisant pour une image de {taille_src / 1024**3:.2f} Go.\n"
                            "Choisissez une destination avec plus d'espace."
                        )
                        return
                except OSError:
                    pass

        # Une image est limitée par la liaison du disque qui la contient.
        peripheriques = []
        for chemin, genre in ((src, type_src), (dst, type_dst)):
            if genre == "fichier":
                dossier_image = chemin if os.path.exists(chemin) else os.path.dirname(chemin)
                peripheriques += sorted(disques_du_chemin(dossier_image or ".") or [])
            else:
                peripheriques.append(chemin)
        alerte_usb = avertissement_usb2(peripheriques, taille_src)
        if alerte_usb:
            self.logg_avertissement(alerte_usb)
        confirmation = QMessageBox.question(
            self, "Confirmation critique",
            f"SOURCE :\n{description_peripherique(src, blocs_actuels)}\n\n"
            f"DESTINATION :\n{description_peripherique(dst, blocs_actuels)}\n\n"
            + (alerte_usb + "\n\n" if alerte_usb else "") +
            "TOUTES les données de la DESTINATION seront écrasées.\n"
            "Vérifiez bien le sens du clonage.\n\nConfirmez-vous ?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )
        if confirmation != QMessageBox.Yes:
            return

        journal, erreur_journal = preparer_journal_clonage(src, dst, taille_src)
        if erreur_journal:
            QMessageBox.critical(
                self, "Journal impossible",
                "Impossible de préparer le journal de clonage :\n" + erreur_journal)
            return
        etat = lire_etat_journal_clonage(journal)
        decision = decision_reprise(
            etat, type_dst == "fichier" and os.path.exists(dst), type_dst == "fichier")
        empreinte_actuelle = en_arriere_plan(empreinte_debut_source, src)
        reprise = False
        if decision == "reprise_possible":
            changee = source_modifiee(lire_empreinte_clonage(journal), empreinte_actuelle)
            boite = QMessageBox(self)
            boite.setIcon(QMessageBox.Warning if changee else QMessageBox.Question)
            boite.setWindowTitle("Clonage interrompu retrouvé")
            texte = (
                f"Un clonage précédent de {src} vers {dst} a été interrompu :\n"
                f"{taille_humaine(etat['recupere'])} récupérés sur "
                f"{taille_humaine(etat['total'])}.\n\n")
            if changee:
                texte += (
                    "⚠ Le début du disque source a CHANGÉ depuis l'interruption "
                    "(reformatage ou modification).\nReprendre mélangerait deux "
                    "contenus différents : repartir de zéro est recommandé.\n\n")
            boite.setText(texte + "Reprendre là où il s'était arrêté ?")
            bouton_reprise = boite.addButton("Reprendre", QMessageBox.AcceptRole)
            bouton_zero = boite.addButton("Repartir de zéro", QMessageBox.DestructiveRole)
            boite.addButton(QMessageBox.Cancel)
            boite.setDefaultButton(bouton_zero if changee else bouton_reprise)
            boite.exec_()
            choisi = boite.clickedButton()
            if choisi is bouton_reprise:
                reprise = True
            elif choisi is bouton_zero:
                decision = "termine"  # même traitement : on efface le journal
            else:
                return
        elif decision == "incomplet":
            changee = source_modifiee(lire_empreinte_clonage(journal), empreinte_actuelle)
            perdu = taille_humaine(etat["total"] - etat["recupere"])
            boite = QMessageBox(self)
            boite.setIcon(QMessageBox.Warning)
            boite.setWindowTitle("Clonage déjà terminé, mais incomplet")
            texte = (
                f"Le clonage de {src} vers {dst} est déjà allé au bout.\n"
                f"Il manque {perdu} sur {taille_humaine(etat['total'])} : "
                "ces zones du disque source sont illisibles.\n\n")
            if changee:
                texte += ("⚠ Le début du disque source a CHANGÉ depuis : cette "
                          "copie correspond à son ancien contenu.\n\n")
            boite.setText(
                texte + "Conseil : gardez cette copie et le disque d'origine.\n"
                "Repartir de zéro EFFACE la copie actuelle ; si le disque s'est "
                "abîmé entre-temps, la nouvelle pourrait être moins bonne.")
            bouton_garder = boite.addButton("Garder la copie", QMessageBox.RejectRole)
            bouton_zero = boite.addButton("Repartir de zéro", QMessageBox.DestructiveRole)
            boite.setDefaultButton(bouton_garder)
            boite.setEscapeButton(bouton_garder)
            boite.exec_()
            if boite.clickedButton() is not bouton_zero:
                self.logg("Copie existante conservée : rien n'a été modifié.")
                return
        if decision in ("termine", "incomplet", "journal_orphelin"):
            erreur = supprimer_journal_clonage(journal)
            if erreur:
                QMessageBox.critical(
                    self, "Journal impossible",
                    f"Impossible de supprimer l'ancien journal :\n{erreur}")
                return
            self.logg("Ancien journal de clonage supprimé : nouveau clonage complet.")
        elif reprise:
            self.logg("Reprise du clonage interrompu (journal conservé).")
        if not reprise or lire_empreinte_clonage(journal) is None:
            # Nouveau clonage (ou ancien journal sans empreinte) : on retient
            # l'empreinte du début de la source pour une éventuelle reprise.
            ecrire_empreinte_clonage(journal, empreinte_actuelle)

        if type_dst == "fichier" and os.path.exists(dst) and not reprise:
            reponse_image = QMessageBox.question(
                self, "Image existante",
                f"Le fichier {dst} existe déjà.\n"
                "ddrescue ne vide pas un fichier existant : des restes d'un "
                "ancien clonage demeureraient à la fin de l'image et la "
                "corrompraient.\n\nLe supprimer pour repartir d'une image neuve ?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            )
            if reponse_image != QMessageBox.Yes:
                return
            try:
                os.remove(dst)
            except OSError as e:
                QMessageBox.critical(
                    self, "Suppression impossible",
                    f"Impossible de supprimer {dst} :\n{e}"
                )
                return

        if type_dst != "fichier":
            # Démontage seulement maintenant : après la confirmation et les
            # questions de reprise, pour qu'un « Annuler » ne laisse rien
            # de modifié sur la destination.
            erreurs = en_arriere_plan(demonter_destination, dst, log_fn=self.logg)
            if erreurs:
                QMessageBox.critical(
                    self, "Opération interdite",
                    "Impossible de démonter la destination :\n" + "\n".join(erreurs)
                    + "\n\nClonage annulé."
                )
                return
            occupee = en_arriere_plan(destination_occupee, dst)
            if occupee:
                self.logg(f"Clonage refusé, destination {dst} : {occupee}.")
                QMessageBox.critical(
                    self, "Destination occupée",
                    f"{dst} : {occupee}.\n\n"
                    "L'écraser pourrait détruire des données en service.\n"
                    "Clonage annulé, rien n'a été écrit sur ce disque."
                )
                return
        args = prefixe_privilege() + priorite_basse() + ["ddrescue"]
        if type_dst != "fichier":
            args.append("-f")
        if en_arriere_plan(ecriture_directe_possible, dst, type_dst == "fichier"):
            args += OPTIONS_DDRESCUE_DIRECT
        else:
            self.logg("[i] Écriture directe non disponible sur cette destination : "
                      "le PC peut être moins réactif pendant le clonage.")
        args += [src, dst, journal]
        self.logg("---")
        self.logg("Commande : " + " ".join(args))
        QApplication.processEvents()
        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.MergedChannels)
        self.process.readyReadStandardOutput.connect(self.lire_sortie)
        self.suivi = SuiviDdrescue()
        self.barre_clonage.hide()
        self.lbl_clonage.hide()
        chemin_image = dst if type_dst == "fichier" else None
        self.process.finished.connect(lambda code, statut: self.clonage_termine(code, statut, journal, chemin_image))
        self.process.errorOccurred.connect(self.erreur_processus)
        self.arret_demande = False
        self.process.start(args[0], args[1:])
        self.btn_lancer.setEnabled(False)
        self.btn_arreter.setEnabled(True)
        self.combo_mode.setEnabled(False)
        self.logg("Clonage en cours (progression affichée au-dessus du journal)...")

    def clonage_termine(self, code, statut, journal, chemin_image=None):
        self.tampon.ajouter("\n".join(self.suivi.terminer()))
        self.tampon.vider()
        if self.suivi.valeurs:
            self.afficher_progression()
            self.logg(self.suivi.resume())
        self.process = None
        self.btn_lancer.setEnabled(True)
        self.btn_arreter.setEnabled(False)
        self.combo_mode.setEnabled(True)
        if journal and os.path.exists(journal):
            rendre_proprietaire(journal, log_fn=self.logg)
        if chemin_image and os.path.isfile(chemin_image):
            rendre_proprietaire(chemin_image, log_fn=self.logg)
        if statut == QProcess.CrashExit:
            self.logg("Clonage interrompu.")
            if self.fermeture_en_cours and self.arret_demande:
                return  # l'utilisateur vient de confirmer cet arrêt
            QMessageBox.warning(
                self, "Interrompu",
                "Le clonage a été interrompu.\n"
                f"Le journal ddrescue est conservé : {journal}\n"
                "ddrescue peut reprendre : relancez le même clonage."
            )
            return
        if code == 0:
            avertissement = bilan_clonage(lire_etat_journal_clonage(journal))
            if avertissement:
                self.logg_avertissement(
                    "Clonage terminé, mais INCOMPLET. "
                    + avertissement.replace("\n\n", " ").replace("\n", " "))
                QMessageBox.warning(
                    self, "Clonage incomplet",
                    f'<p style="color:{COULEUR_AVERTISSEMENT_JOURNAL};"><b>'
                    "Clonage terminé, mais incomplet</b></p>"
                    + escape(avertissement + "\n\nJournal ddrescue :\n" + journal)
                    .replace("\n", "<br>")
                )
            else:
                self.logg("Clonage terminé avec succès.")
                QMessageBox.information(
                    self, "Succès",
                    "Clonage terminé avec succès.\nJournal ddrescue :\n" + journal
                )
            if (self.chk_empreinte.isChecked()
                    and self.MODES[self.combo_mode.currentText()][1] == "fichier"
                    and self.chemin_destination()):
                self.calculer_empreinte(self.chemin_destination())
        else:
            self.logg(f"Clonage terminé avec le code retour {code}.")
            QMessageBox.warning(
                self, "Terminé avec anomalies",
                f"Le clonage s'est terminé avec le code {code}.\n"
                "Si la source a des secteurs défectueux, consultez le journal :\n" + journal
            )

    def lire_sortie(self):
        if self.process is None:
            return
        donnees = nettoyer_sortie_terminal(
            bytes(self.process.readAllStandardOutput()).decode("utf-8", "replace"))
        self.tampon.ajouter("\n".join(self.suivi.recevoir(donnees)))
        if self.suivi.valeurs:
            self.afficher_progression()

    def afficher_progression(self):
        pourcent = self.suivi.pourcent()
        self.barre_clonage.setValue(int(pourcent * 100))
        self.barre_clonage.setFormat(f"{pourcent:.2f} %")
        self.lbl_clonage.setText(self.suivi.resume())
        self.barre_clonage.show()
        self.lbl_clonage.show()

    def erreur_processus(self, erreur):
        if erreur == QProcess.Crashed and getattr(self, "arret_demande", False):
            return  # fin normale d'un arrêt voulu : rien à signaler
        self.logg(f"Erreur de processus : {erreur}")
        if erreur == QProcess.FailedToStart:
            # « finished » ne sera pas émis : on rend la main nous-mêmes.
            self.process = None
            self.btn_lancer.setEnabled(True)
            self.btn_arreter.setEnabled(False)
            self.combo_mode.setEnabled(True)
            self.logg("ddrescue n'a pas pu démarrer (outil absent, ou "
                      "autorisation refusée).")
            QMessageBox.warning(
                self, "Démarrage impossible",
                "ddrescue n'a pas pu démarrer.\n"
                "Vérifiez que le paquet gddrescue est installé et que "
                "l'authentification administrateur n'a pas été refusée.")

    def erreur_empreinte(self, erreur):
        self.logg(f"Erreur du calcul d'empreinte : {erreur}")
        if erreur == QProcess.FailedToStart:
            self.process_empreinte = None
            self.btn_verif_empreinte.setEnabled(True)
            self.logg("sha256sum n'a pas pu démarrer.")

    def arreter(self):
        if self.process is not None:
            self.arret_demande = True
            self.btn_arreter.setEnabled(False)
            self.logg_avertissement(
                "Arrêt demandé : ddrescue termine d'écrire son journal "
                f"(jusqu'à {DELAI_ARRET_DDRESCUE_MS // 1000} s), patientez...")
            self.process.terminate()
            processus = self.process
            QTimer.singleShot(DELAI_ARRET_DDRESCUE_MS, lambda: self.forcer_arret(processus))

    def forcer_arret(self, processus):
        # Une nouvelle opération a pu démarrer depuis : ne jamais la tuer.
        if self.process is processus and processus.state() != QProcess.NotRunning:
            self.logg("ddrescue ne répond pas : arrêt forcé (le journal permet la reprise).")
            self.process.kill()

    def verifier_image(self):
        chemin, _ = QFileDialog.getOpenFileName(
            self, "Image disque à vérifier", os.path.expanduser("~"),
            "Images disque (*.img *.iso *.dd *.bin);;Tous les fichiers (*)"
        )
        if not chemin:
            return
        reference = chemin + ".sha256"
        if os.path.isfile(reference):
            self.calculer_empreinte(chemin, reference)
        else:
            self.logg("Aucun fichier de référence adjacent trouvé "
                      f"({os.path.basename(reference)} absent) — "
                      "calcul de l'empreinte seule.")
            self.calculer_empreinte(chemin)

    def calculer_empreinte(self, chemin, chemin_reference=None):
        """Calcule l'empreinte SHA-256 d'une image (via sha256sum, élevé si
        nécessaire). Si une référence .sha256 est fournie, compare et rend
        un verdict conforme / corrompu."""
        if self.process_empreinte is not None:
            self.logg("Un calcul d'empreinte est déjà en cours.")
            return
        if not shutil.which("sha256sum"):
            self.logg("sha256sum introuvable — installez le paquet « coreutils ».")
            return
        self.mode_empreinte = "verification" if chemin_reference else "calcul"
        self.chemin_empreinte = chemin
        self.chemin_reference = chemin_reference
        args = prefixe_privilege() + priorite_basse() + ["sha256sum", chemin]
        self.process_empreinte = QProcess(self)
        self.process_empreinte.setProcessChannelMode(QProcess.MergedChannels)
        self.process_empreinte.finished.connect(self.empreinte_terminee)
        self.process_empreinte.errorOccurred.connect(self.erreur_empreinte)
        self.process_empreinte.start(args[0], args[1:])
        self.btn_verif_empreinte.setEnabled(False)
        if chemin_reference:
            self.logg(f"Vérification SHA-256 de {chemin} en cours "
                      "(peut prendre plusieurs minutes pour une grande image)...")
        else:
            self.logg(f"Calcul de l'empreinte SHA-256 de {chemin} en cours "
                      "(peut prendre plusieurs minutes pour une grande image)...")

    def empreinte_terminee(self, code, statut):
        donnees = b""
        if self.process_empreinte is not None:
            donnees = bytes(self.process_empreinte.readAllStandardOutput())
            self.process_empreinte = None
        self.btn_verif_empreinte.setEnabled(True)
        if statut == QProcess.CrashExit:
            self.logg("Calcul d'empreinte interrompu.")
            return
        if code != 0:
            self.logg(f"Calcul d'empreinte échoué (code {code}).")
            QMessageBox.warning(
                self, "Échec",
                "Le calcul de l'empreinte a échoué.\n"
                "Vérifiez que le fichier est lisible (image créée en "
                "mode administrateur ?) et que sha256sum est installé.")
            return
        lignes_sortie = donnees.decode("utf-8", "replace").split()
        if not lignes_sortie:
            self.logg("sha256sum n'a rien renvoyé : empreinte non calculée.")
            QMessageBox.warning(
                self, "Échec",
                "sha256sum n'a renvoyé aucune empreinte.\n"
                "Vérifiez que le fichier est lisible, puis recommencez.")
            return
        empreinte = lignes_sortie[0].lower()

        if self.mode_empreinte == "calcul":
            fichier = self.chemin_empreinte + ".sha256"
            try:
                with open(fichier, "w", encoding="utf-8") as f:
                    f.write(f"{empreinte}  {os.path.basename(self.chemin_empreinte)}\n")
            except OSError as e:
                self.logg(f"Empreinte calculée mais non enregistrée : {e}")
                QMessageBox.information(
                    self, "Empreinte SHA-256",
                    "Empreinte calculée :\n" + empreinte
                    + "\n\n(enregistrement impossible à côté de l'image)")
                return
            rendre_proprietaire(fichier, log_fn=self.logg)
            self.logg(f"Empreinte SHA-256 calculée et enregistrée : {fichier}\n{empreinte}")
            QMessageBox.information(
                self, "Empreinte SHA-256 enregistrée",
                "Empreinte de l'image calculée :\n\n" + empreinte[:32] + "...\n\n"
                "Elle est enregistrée à côté de l'image :\n" + fichier
                + "\n\nConservez ce fichier : il prouvera plus tard que l'image "
                "n'a pas été corrompue.")
            return

        try:
            with open(self.chemin_reference, "r", encoding="utf-8") as f:
                attendue = f.read().split()[0].lower()
        except (OSError, IndexError):
            self.logg("Fichier de référence illisible — empreinte : " + empreinte)
            QMessageBox.warning(
                self, "Référence illisible",
                "Le fichier .sha256 n'a pas pu être lu.\nEmpreinte calculée :\n"
                + empreinte)
            return
        if attendue == empreinte:
            self.logg("Vérification SHA-256 : EMPREINTES IDENTIQUES.\n"
                      "  image :   " + empreinte + "\n"
                      "  fichier : " + attendue)
            QMessageBox.information(
                self, "Image conforme \u2705",
                "L'empreinte SHA-256 de l'image est IDENTIQUE à la référence.\n\n"
                "L'image n'a subi aucune corruption depuis son enregistrement.")
        else:
            self.logg("Vérification SHA-256 : EMPREINTES DIFFÉRENTES !\n"
                      "  image :   " + empreinte + "\n"
                      "  fichier : " + attendue)
            QMessageBox.critical(
                self, "Image corrompue",
                "L'empreinte SHA-256 de l'image est DIFFÉRENTE de la référence.\n\n"
                "L'image a été corrompue ou modifiée depuis l'enregistrement.\n"
                "Ne l'utilisez pas pour une restauration.")

    def fermeture_autorisee(self):
        """Pendant un clonage : demande confirmation, puis laisse à ddrescue
        le même délai que le bouton « Arrêter » pour écrire son journal."""
        if self.fermeture_en_cours:
            return False  # déjà en train de poser la question ou d'attendre
        if self.process is None:
            return True
        self.fermeture_en_cours = True
        try:
            if not self.arret_demande:
                reponse = QMessageBox.question(
                    self, "Clonage en cours",
                    "Un clonage est en cours.\n\n"
                    "Fermer cette fenêtre l'arrête. La progression est conservée : "
                    "relancez le même clonage pour le reprendre.\n\n"
                    "Arrêter le clonage et fermer ?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                if reponse != QMessageBox.Yes:
                    return False
                self.arreter()  # sans effet si le clonage vient de se terminer
            self.attendre_fin_ddrescue()
        finally:
            self.fermeture_en_cours = False
        return True

    def attendre_fin_ddrescue(self):
        """Attend la fin de ddrescue sans figer la fenêtre. forcer_arret()
        agit au bout du délai ; la marge évite d'attendre sans fin un
        processus que KareDiag n'aurait pas le droit d'arrêter."""
        processus = self.process
        if processus is None or processus.state() == QProcess.NotRunning:
            return
        boucle = QEventLoop()
        processus.finished.connect(boucle.quit)
        garde = QTimer()
        garde.setSingleShot(True)
        garde.timeout.connect(boucle.quit)
        garde.start(DELAI_ARRET_DDRESCUE_MS + 5000)
        boucle.exec_()
        garde.stop()

    def nettoyer_a_la_fermeture(self):
        if self.process is not None:
            self.logg("Fermeture de la fenêtre : arrêt de ddrescue (le journal permet la reprise)...")
            arreter_outil_fermeture(self.process, "ddrescue", log_fn=self.logg)
        if self.process_empreinte is not None:
            arreter_outil_fermeture(self.process_empreinte, "Le calcul d'empreinte", log_fn=self.logg)


# ============================================================
# KareDiag - Suivi des tests SMART (Zones 5 et 14)
# Le test tourne dans le disque lui-même : KareDiag ne fait que
# l'interroger. Chaque disque a donc son propre suivi.
# ============================================================
def analyser_etat_autotest(sortie_json):
    """Lit « smartctl -j -i -c -l selftest » : {"etat", "reste", "serie"}.

    etat : "en_cours", "reussi", "arrete", "interrompu", "echec" ou None
    (indéterminable). reste : pourcentage restant si le test est en cours.
    """
    resultat = {"etat": None, "reste": None, "serie": None}
    try:
        donnees = json.loads(sortie_json)
        resultat["serie"] = donnees.get("serial_number")
        if "nvme_self_test_log" in donnees:
            journal = donnees["nvme_self_test_log"]
            if journal["current_self_test_operation"]["value"] != 0:
                resultat["etat"] = "en_cours"
                fait = journal.get("current_self_test_completion_percent")
                if fait is not None:
                    resultat["reste"] = 100 - int(fait)
                return resultat
            code = int(journal["table"][0]["self_test_result"]["value"])
            resultat["etat"] = {0: "reussi", 1: "arrete", 2: "interrompu",
                                5: "echec", 6: "echec", 7: "echec",
                                }.get(code, "interrompu")
            return resultat
        valeur = int(donnees["ata_smart_data"]["self_test"]["status"]["value"])
        code = valeur >> 4
        if code == 15:
            resultat["etat"] = "en_cours"
            resultat["reste"] = (valeur & 0x0F) * 10
        elif 3 <= code <= 8:
            resultat["etat"] = "echec"
        else:
            resultat["etat"] = {0: "reussi", 1: "arrete", 2: "interrompu"}.get(code)
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        pass
    return resultat


# Lexique des attributs SMART des disques SATA : (nom en clair, explication,
# gravité si la valeur brute dépasse 0). « rouge » : le disque se dégrade ;
# « orange » : à surveiller ; None : simple information.
LEXIQUE_SMART = {
    1: ("Erreurs de lecture brutes", "Taux d'erreurs de lecture. Chez certains fabricants "
        "(Seagate), ce nombre est toujours énorme et ne veut rien dire seul.", None),
    3: ("Temps de démarrage du moteur", "Temps mis par le disque pour atteindre sa vitesse.", None),
    4: ("Démarrages et arrêts", "Nombre de fois où le moteur a démarré.", None),
    5: ("Secteurs réalloués", "Zones abîmées que le disque a remplacées par des zones de "
        "réserve. Au-dessus de 0, la surface se dégrade.", "rouge"),
    7: ("Erreurs de positionnement", "Valeur brute propre au fabricant, souvent énorme sans "
        "gravité. Seule la valeur normalisée compte.", None),
    9: ("Heures de fonctionnement", "Durée totale pendant laquelle le disque a été allumé.", None),
    10: ("Démarrages du moteur ratés", "Le moteur a dû s'y reprendre pour démarrer : "
         "alimentation ou mécanique fragile.", "orange"),
    12: ("Mises sous tension", "Nombre d'allumages du disque.", None),
    177: ("Usure de la mémoire (SSD)", "La valeur normalisée part de 100 et descend vers 0 "
          "avec l'usure.", None),
    181: ("Échecs d'écriture (SSD)", "Écritures que la mémoire a refusées.", "orange"),
    182: ("Échecs d'effacement (SSD)", "Effacements de mémoire qui ont échoué.", "orange"),
    183: ("Blocs défectueux en marche", "Zones devenues défectueuses pendant l'utilisation.",
          "orange"),
    184: ("Erreurs internes de transfert", "Données corrompues à l'intérieur même du disque.",
          "rouge"),
    187: ("Lectures non corrigées", "Le disque n'a pas pu corriger certaines lectures : des "
          "données ont pu être perdues.", "rouge"),
    188: ("Commandes sans réponse", "Le disque n'a pas répondu à temps. Souvent dû au câble, "
          "à l'alimentation ou à l'adaptateur USB.", None),
    190: ("Température de l'air", "Température mesurée dans le disque.", None),
    192: ("Retraits d'urgence des têtes", "Fois où les têtes ont dû se ranger en urgence, "
          "souvent lors d'une coupure de courant.", None),
    193: ("Parcages des têtes", "Fois où les têtes de lecture se sont rangées pour économiser "
          "l'énergie. Chaque parcage use un peu la mécanique ; la valeur normalisée descend "
          "vers 0 avec l'usure.", None),
    194: ("Température", "Température du disque.", None),
    196: ("Remplacements de secteurs", "Nombre d'opérations de remplacement de zones abîmées.",
          "rouge"),
    197: ("Secteurs en attente", "Zones que le disque n'arrive plus à lire. C'est le signe le "
          "plus urgent : chaque lecture peut empirer.", "rouge"),
    198: ("Secteurs illisibles", "Zones définitivement illisibles trouvées par l'autotest du "
          "disque.", "rouge"),
    199: ("Erreurs de câble", "Erreurs de transmission entre le disque et l'ordinateur : "
          "souvent le câble ou l'adaptateur USB, pas le disque lui-même.", "orange"),
    231: ("Durée de vie restante (SSD)", "Pourcentage de vie restant estimé par le disque.",
          None),
    232: ("Réserve disponible (SSD)", "Mémoire de secours encore disponible.", None),
    233: ("Indicateur d'usure (SSD)", "La valeur normalisée descend de 100 vers 0 avec l'usure.",
          None),
    241: ("Données écrites", "Quantité totale de données écrites sur le disque.", None),
    242: ("Données lues", "Quantité totale de données lues.", None),
}
ATTRIBUTS_USURE_SSD = (177, 202, 231, 233)  # valeur normalisée : 100 = neuf
ATTRIBUTS_USURE_MECANIQUE = (193,)          # valeur normalisée : descend vers 0
ATTRIBUTS_TEMPERATURE = (190, 194)
HEURES_DISQUE_AGE = 40000                   # environ 4 ans et demi allumé en continu

VERDICTS_SMART = {
    "rouge": ("#e06c75", "🔴 Arrêtez d'utiliser ce disque",
              "Sauvez d'abord vos données (Zone 4 pour cloner, Zone 17 pour copier vos "
              "documents), puis remplacez-le. Chaque utilisation peut aggraver son état."),
    "orange": ("#e5c07b", "🟠 À surveiller",
               "Rien d'alarmant pour vos données à cet instant, mais un point mérite votre "
               "attention. Faites une sauvegarde si ce n'est pas déjà fait."),
    "blanc": ("#d7dae0", "⚪ Aucun signe d'alerte détecté",
              "Cela ne garantit PAS que le disque est sain : un disque peut tomber en panne "
              "sans prévenir. Gardez toujours une sauvegarde de vos fichiers importants."),
    "inconnu": ("#abb2bf", "Impossible de juger",
                "KareDiag n'a pas pu lire les informations de santé de ce disque "
                "(adaptateur USB, carte mémoire ou disque trop ancien). Cela ne dit rien de "
                "son état."),
}


def titre_verdict_affiche(titre):
    """Remplace la pastille emoji par « ● », un caractère présent dans toutes
    les polices : coloré par la feuille de style, il reste un rond plein
    (certaines polices dessinent ⚪ comme un simple cercle vide)."""
    for pastille in ("🔴", "🟠", "⚪"):
        if titre.startswith(pastille):
            return "●" + titre[len(pastille):]
    return titre


def nombre_brut(attribut):
    """Premier nombre de la valeur brute (« 36 (Min/Max 20/45) » donne 36)."""
    trouve = re.match(r"\s*(\d+)", str((attribut.get("raw") or {}).get("string", "")))
    if trouve:
        return int(trouve.group(1))
    valeur = (attribut.get("raw") or {}).get("value")
    return valeur if isinstance(valeur, int) else None


def analyser_sante_smart(donnees):
    """Juge la santé d'un disque d'après « smartctl -j -a » (dictionnaire).

    Renvoie {"verdict": rouge / orange / blanc / inconnu, "raisons": [...],
    "lignes": [(nom, valeur, explication, niveau), ...], "ssd": bool}.
    Ne conclut JAMAIS que le disque est en bon état : au mieux, aucun
    signe d'alerte n'a été trouvé.
    """
    raisons = {"rouge": [], "orange": []}
    lignes = []
    nvme = donnees.get("nvme_smart_health_information_log")
    attributs = (donnees.get("ata_smart_attributes") or {}).get("table") or []
    ssd = bool(nvme) or donnees.get("rotation_rate") == 0
    statut = donnees.get("smart_status") or {}
    if not nvme and not attributs and "passed" not in statut:
        return {"verdict": "inconnu", "raisons": [], "lignes": [], "ssd": ssd}

    if statut.get("passed") is False:
        raisons["rouge"].append("Le disque lui-même annonce une défaillance (verdict SMART "
                                "« FAILED »).")
    if analyser_etat_autotest(json.dumps(donnees))["etat"] == "echec":
        raisons["rouge"].append("Le dernier autotest du disque a échoué.")

    for a in attributs:
        numero = a.get("id")
        nom, explication, gravite = LEXIQUE_SMART.get(numero, (
            f"Attribut du fabricant ({a.get('name', '?')})",
            "Pas d'interprétation générale : sa signification dépend du fabricant.", None))
        brut = nombre_brut(a)
        niveau = None
        if gravite and brut:
            niveau = gravite
            raisons[gravite].append(f"{nom} : {brut}. {explication}")
        echec = a.get("when_failed") or ""
        # « now » / « past » en JSON (libellés du rapport texte acceptés aussi).
        if echec in ("now", "FAILING_NOW"):
            niveau = "rouge"
            if numero in ATTRIBUTS_TEMPERATURE:
                raisons["rouge"].append(f"{nom} : le disque chauffe au-delà de la limite "
                                        "fixée par le fabricant.")
            else:
                raisons["rouge"].append(f"{nom} : a atteint le seuil de panne fixé par le "
                                        "fabricant.")
        elif echec in ("past", "In_the_past") and niveau is None:
            niveau = "orange"
            if numero in ATTRIBUTS_TEMPERATURE:
                raisons["orange"].append(f"{nom} : le disque a déjà chauffé au-delà de la "
                                         "limite fixée par le fabricant.")
            else:
                raisons["orange"].append(f"{nom} : a déjà atteint le seuil de panne fixé par "
                                         "le fabricant, par le passé.")
        if numero in ATTRIBUTS_USURE_SSD and isinstance(a.get("value"), int) \
                and a["value"] <= 10 and niveau is None:
            niveau = "orange"
            raisons["orange"].append(f"{nom} : la mémoire est presque usée "
                                     f"(valeur {a['value']} sur 100).")
        if numero in ATTRIBUTS_USURE_MECANIQUE and isinstance(a.get("value"), int) \
                and a["value"] <= 10 and niveau is None:
            niveau = "orange"
            raisons["orange"].append(f"{nom} : {brut}. La mécanique des têtes est très usée "
                                     f"(valeur {a['value']}, elle descend vers 0).")
        valeur = (a.get("raw") or {}).get("string", "?")
        lignes.append((f"{nom} (n°{numero})", valeur, explication, niveau))

    if nvme:
        alerte = nvme.get("critical_warning") or 0
        if alerte:
            raisons["rouge"].append(f"Le disque signale une alerte critique (code {alerte}).")
        erreurs = nvme.get("media_errors") or 0
        reserve = nvme.get("available_spare")
        seuil = nvme.get("available_spare_threshold")
        usure = nvme.get("percentage_used")
        lignes += [
            ("Alerte critique", str(alerte), "0 = aucune alerte. Tout autre nombre est grave.",
             "rouge" if alerte else None),
            ("Erreurs de données", str(erreurs), "Données que le disque n'a pas pu lire ou "
             "écrire correctement.", "rouge" if erreurs else None),
            ("Réserve disponible", f"{reserve} %", f"Mémoire de secours restante (seuil "
             f"critique : {seuil} %).", "rouge" if reserve is not None and seuil is not None
             and reserve < seuil else None),
            ("Usure", f"{usure} %", "Part de la durée de vie prévue déjà consommée. Peut "
             "dépasser 100 %.", "rouge" if (usure or 0) >= 100 else
             "orange" if (usure or 0) >= 90 else None),
            ("Coupures brutales", str(nvme.get("unsafe_shutdowns", "?")), "Arrêts sans "
             "extinction propre (coupure de courant, bouton maintenu).", None),
        ]
        if erreurs:
            raisons["rouge"].append(f"Erreurs de données : {erreurs}.")
        if reserve is not None and seuil is not None and reserve < seuil:
            raisons["rouge"].append("La mémoire de secours est épuisée.")
        if (usure or 0) >= 100:
            raisons["rouge"].append(f"Usure : {usure} %, la durée de vie prévue est dépassée.")
        elif (usure or 0) >= 90:
            raisons["orange"].append(f"Usure : {usure} %, le disque approche de sa fin de vie.")

    temperature = (donnees.get("temperature") or {}).get("current")
    if isinstance(temperature, int) and temperature > (70 if ssd else 55):
        raisons["orange"].append(f"Température élevée : {temperature} °C. Vérifiez la "
                                 "ventilation.")
    heures = (donnees.get("power_on_time") or {}).get("hours")
    if isinstance(heures, int) and heures > HEURES_DISQUE_AGE:
        raisons["orange"].append(f"Disque très âgé : {heures} heures de fonctionnement "
                                 f"(environ {heures // 8760} ans allumé en continu).")

    # Les problèmes les plus graves d'abord dans le lexique.
    rang = {"rouge": 0, "orange": 1, None: 2}
    lignes.sort(key=lambda ligne: rang[ligne[3]])
    verdict = "rouge" if raisons["rouge"] else "orange" if raisons["orange"] else "blanc"
    return {"verdict": verdict, "raisons": raisons["rouge"] + raisons["orange"],
            "lignes": lignes, "ssd": ssd}


def html_comprendre_smart(analyse):
    """Lexique des attributs du disque, en clair (HTML pour QTextBrowser)."""
    couleurs = {"rouge": "#e06c75", "orange": "#e5c07b", None: "#abb2bf"}
    morceaux = []
    if analyse["raisons"]:
        morceaux.append("<p style='color:#00bcd4; font-weight:bold;'>Pourquoi ce verdict</p><ul>")
        morceaux += [f"<li style='color:#d7dae0;'>{escape(raison)}</li>"
                     for raison in analyse["raisons"]]
        morceaux.append("</ul>")
    if analyse["lignes"]:
        morceaux.append("<p style='color:#00bcd4; font-weight:bold;'>Lexique : ce que "
                        "mesure ce disque</p><table cellpadding='4' width='100%'>")
        for nom, valeur, explication, niveau in analyse["lignes"]:
            couleur = couleurs[niveau]
            morceaux.append(
                f"<tr><td style='color:{couleur}; font-weight:bold;'>{escape(nom)}</td>"
                f"<td style='color:{couleur};'>{escape(str(valeur))}</td></tr>"
                f"<tr><td colspan='2' style='color:#7f848e; padding-bottom:8px;'>"
                f"{escape(explication)}</td></tr>")
        morceaux.append("</table>")
    return "<div style='font-size:12px; color:#abb2bf;'>" + "".join(morceaux) + "</div>"


CONSIGNE_IA = (
    "Voici le rapport SMART complet d'un disque (numéro de série masqué). Je suis débutant "
    "et je veux surtout protéger mes données.\n"
    "Explique-moi simplement l'état de ce disque : quels attributs sont inquiétants et "
    "pourquoi, et ce que je dois faire maintenant.\n"
    "Ne me rassure pas sans raison : s'il y a des secteurs réalloués, en attente ou "
    "illisibles, dis-le clairement. Si tu n'es pas sûr, dis-le aussi.\n"
)


def masquer_identifiants(texte, donnees=None):
    """Retire d'un rapport smartctl ce qui identifie le disque."""
    texte = re.sub(r"^((?:Serial Number|LU WWN Device Id|(?:Namespace \d+ )?IEEE EUI-64"
                   r"|Logical Unit id|Device Identifier)\s*:).*$",
                   r"\1 [masqué]", texte, flags=re.MULTILINE)
    serie = str((donnees or {}).get("serial_number") or "").strip()
    if len(serie) >= 4:
        texte = texte.replace(serie, "[masqué]")
    return texte


def texte_pour_ia(rapport, donnees=None):
    return CONSIGNE_IA + "\n" + masquer_identifiants(rapport, donnees)


def lire_sante_smart(disque):
    """(données JSON, rapport texte) de smartctl ; JSON vide si illisible."""
    rapport = smartctl(["-a"], disque)
    try:
        donnees = json.loads(smartctl(["-j", "-a"], disque).stdout or "{}")
    except ValueError:
        donnees = {}
    return donnees, rapport


def duree_lisible(secondes):
    """3 h 05 min, 12 min 30 s, 45 s."""
    minutes, sec = divmod(max(0, int(secondes)), 60)
    heures, minutes = divmod(minutes, 60)
    if heures:
        return f"{heures} h {minutes:02d} min"
    if minutes:
        return f"{minutes} min {sec:02d} s"
    return f"{sec} s"


def texte_suivi_smart(test, maintenant):
    """(texte, couleur) de la ligne de Zone 14 d'un test SMART."""
    fins = {
        "reussi": ("terminé sans erreur ✅ (détails : « Rapport général »)", "#98c379"),
        "echec": ("ÉCHEC ❌ le disque signale un défaut : voir « Rapport général »", "#e06c75"),
        "arrete": ("arrêté avant la fin", "#e5c07b"),
        "interrompu": ("interrompu (coupure, veille ou réinitialisation du disque)", "#e5c07b"),
        "absent": ("suivi perdu : un autre disque porte maintenant ce nom", "#e5c07b"),
    }
    debut = f"{test['nom']} — {test['type']} : "
    if test["etat"] in fins:
        texte, couleur = fins[test["etat"]]
        return debut + texte, couleur
    reste = f" (reste {test['reste']} % selon le disque)" if test["reste"] is not None else ""
    if test["fin"] is None:
        return debut + "en cours" + reste, "#98c379"
    secondes = test["fin"] - maintenant
    if secondes > 0:
        return debut + "environ " + duree_lisible(secondes) + reste, "#98c379"
    if test["reste"] is not None:
        return debut + "plus long que prévu" + reste, "#e5c07b"
    return (debut + "durée annoncée écoulée, vérifiez avec « Rapport général »",
            "#e5c07b")


# ============================================================
# KareDiag - Fenêtre de sauvetage de documents (Zone 17)
# Recherche par formats et copie vers un disque annexe.
# ============================================================
class KSauvetageWindow(DialogueAvecNettoyage):
    """Zone 17 : récupération des documents d'un disque fatigué."""

    def __init__(self, parent=None, disque_courant=None):
        super().__init__(parent)
        self.setWindowTitle("KareDiag - Sauvetage de documents (Zone 17)")
        self.resize(860, 700)
        self.setMinimumSize(780, 620)
        self.disque_courant = disque_courant
        self.process_recherche = None
        self.resultats = []
        self.racine_recherche = None
        self.description_source = None
        self.arret = False
        self.point_montage_karediag = None
        self.dev_mis_en_ro = None

        self.setStyleSheet("""
            QDialog { background-color: #181a1f; }
            QGroupBox {
                color: #00bcd4; font-weight: bold; font-size: 13px;
                border: 2px solid #3e4451; border-radius: 8px;
                margin-top: 12px; background-color: rgba(33, 37, 43, 210);
            }
            QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 5px; }
            QPushButton {
                background-color: #2188ff; color: white; border-radius: 4px;
                padding: 6px 12px; font-weight: bold; border: none;
            }
            QPushButton:hover { background-color: #006fe6; }
            QPushButton:disabled { background-color: #3b4252; color: #606b7d; }
            QLabel { color: #abb2bf; font-size: 12px; }
            QComboBox, QLineEdit {
                background-color: #21252b; border: 1px solid #4b5263;
                border-radius: 4px; padding: 4px; color: #abb2bf;
            }
            QTextEdit {
                background-color: #21252b; border: 1px solid #4b5263;
                color: #98c379; font-family: monospace; font-size: 11px;
            }
            QCheckBox { color: #abb2bf; font-size: 12px; }
        """)

        layout = QVBoxLayout(self)

        titre = QLabel("Zone 17 - Sauvetage de documents (disque fatigué → disque annexe)")
        titre.setStyleSheet("font-size: 14px; font-weight: bold; color: #00bcd4;")
        titre.setAlignment(Qt.AlignCenter)
        layout.addWidget(titre)

        note = QLabel(
            "Recherche les fichiers aux formats cochés et les copie vers le disque annexe.\n"
            "Les fichiers illisibles (secteurs morts) sont SAUTÉS et notés dans le rapport : la copie ne s'arrête jamais.\n"
            "Pour un disque fatigué, utilisez le montage en LECTURE SEULE : le disque n'est jamais modifié."
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        # ---- Source ----
        groupe_src = QGroupBox(" Source (disque ou partition à sauver) ")
        ly_src = QGridLayout(groupe_src)

        self.combo_source = QComboBox()
        self.combo_source.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        ly_src.addWidget(QLabel("Cible :"), 0, 0)
        ly_src.addWidget(self.combo_source, 0, 1, 1, 2)

        self.btn_rafraichir = QPushButton("Rafraîchir")
        self.btn_rafraichir.clicked.connect(self.charger_cibles)
        ly_src.addWidget(self.btn_rafraichir, 0, 3)

        self.chk_lecture_seule = QCheckBox("Monter en lecture seule (recommandé : le disque fatigué n'est jamais modifié)")
        self.chk_lecture_seule.setChecked(True)
        ly_src.addWidget(self.chk_lecture_seule, 1, 0, 1, 3)

        self.btn_monter = QPushButton("Monter en lecture seule")
        self.btn_monter.clicked.connect(self.monter_lecture_seule)
        ly_src.addWidget(self.btn_monter, 2, 0)

        self.btn_demonter = QPushButton("Démonter")
        self.btn_demonter.clicked.connect(self.demonter)
        ly_src.addWidget(self.btn_demonter, 2, 1)

        self.lbl_montage = QLabel("")
        self.lbl_montage.setStyleSheet("color: #e5c07b; font-weight: bold;")
        ly_src.addWidget(self.lbl_montage, 2, 2, 1, 2)

        layout.addWidget(groupe_src)

        # ---- Formats ----
        groupe_fmt = QGroupBox(" Formats à sauver ")
        ly_fmt = QGridLayout(groupe_fmt)

        conseil = QLabel("Dans le doute, cochez tout : vous trierez plus tard, une fois vos "
                         "fichiers à l'abri.")
        conseil.setWordWrap(True)
        conseil.setStyleSheet("color: #98c379; font-weight: bold;")
        ly_fmt.addWidget(conseil, 0, 0, 1, 2)
        self.btn_tout_cocher = QPushButton("Tout cocher")
        self.btn_tout_cocher.clicked.connect(self.basculer_formats)
        ly_fmt.addWidget(self.btn_tout_cocher, 0, 2)

        self.chk_familles = {}
        for i, (nom, exts) in enumerate(FAMILLES_FORMATS):
            chk = QCheckBox(f"{nom}  ({' '.join(exts[:6])}{'…' if len(exts) > 6 else ''})")
            chk.setToolTip(" ".join(exts))
            chk.setChecked(False)  # le choix reste à l'utilisateur
            chk.toggled.connect(self.maj_bouton_formats)
            self.chk_familles[nom] = chk
            ly_fmt.addWidget(chk, i // 2 + 1, i % 2)

        ligne_perso = (len(FAMILLES_FORMATS) + 1) // 2 + 1
        ly_fmt.addWidget(QLabel("Personnalisés (séparés par des espaces) :"), ligne_perso, 0)
        self.txt_perso = QLineEdit()
        self.txt_perso.setPlaceholderText("ex. .cr2 .psd .ai .gcode")
        ly_fmt.addWidget(self.txt_perso, ligne_perso, 1, 1, 2)

        self.chk_arbo = QCheckBox("Conserver l'arborescence (recommandé ; sinon tout à plat avec renommage)")
        self.chk_arbo.setChecked(True)
        ly_fmt.addWidget(self.chk_arbo, ligne_perso + 1, 0, 1, 3)

        self.chk_systeme = QCheckBox("⚠ Inclure aussi les dossiers système (déconseillé, très long)")
        self.chk_systeme.setChecked(False)
        ly_fmt.addWidget(self.chk_systeme, ligne_perso + 2, 0, 1, 3)

        self.chk_corbeilles = QCheckBox("Inclure les corbeilles (.Trash-1000, etc. : fichiers supprimés, parfois précieux)")
        self.chk_corbeilles.setChecked(False)
        ly_fmt.addWidget(self.chk_corbeilles, ligne_perso + 3, 0, 1, 3)

        layout.addWidget(groupe_fmt)

        # ---- Destination ----
        groupe_dst = QGroupBox(" Destination (disque annexe sain) ")
        ly_dst = QHBoxLayout(groupe_dst)

        self.txt_destination = QLineEdit()
        self.txt_destination.setPlaceholderText("Dossier de destination sur le disque annexe...")
        self.txt_destination.textChanged.connect(self.maj_resume)
        self.dossier_auto = None
        self.btn_parcourir_dest = QPushButton("Choisir le disque...")
        self.btn_parcourir_dest.clicked.connect(self.choisir_destination)

        ly_dst.addWidget(QLabel("Dossier :"))
        ly_dst.addWidget(self.txt_destination, stretch=1)
        ly_dst.addWidget(self.btn_parcourir_dest)

        layout.addWidget(groupe_dst)

        self.lbl_resume = QLabel("")
        self.lbl_resume.setStyleSheet("font-weight: bold; color: #e5c07b;")
        self.lbl_resume.setWordWrap(True)
        layout.addWidget(self.lbl_resume)

        row_btns = QHBoxLayout()
        self.btn_rechercher = QPushButton("Rechercher les fichiers")
        self.btn_rechercher.clicked.connect(self.lancer_recherche)
        self.btn_sauver = QPushButton("Lancer le sauvetage")
        self.btn_sauver.clicked.connect(self.lancer_sauvetage)
        self.btn_sauver.setEnabled(False)
        self.btn_arreter = QPushButton("Arrêter")
        self.btn_arreter.setEnabled(False)
        self.btn_arreter.clicked.connect(self.demander_arret)
        row_btns.addWidget(self.btn_rechercher)
        row_btns.addWidget(self.btn_sauver)
        row_btns.addWidget(self.btn_arreter)
        layout.addLayout(row_btns)

        self.lbl_progression = QLabel("")
        self.lbl_progression.setStyleSheet("color: #98c379; font-weight: bold;")
        layout.addWidget(self.lbl_progression)

        groupe_log = QGroupBox(" Journal ")
        log_layout = QVBoxLayout(groupe_log)
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        log_layout.addWidget(self.log_text)
        layout.addWidget(groupe_log, stretch=1)

        self.charger_cibles()

    # ---------- Journal ----------

    def basculer_formats(self):
        """« Tout cocher », ou « Tout décocher » si tout l'est déjà."""
        tout = all(c.isChecked() for c in self.chk_familles.values())
        for case in self.chk_familles.values():
            case.setChecked(not tout)

    def maj_bouton_formats(self):
        tout = all(c.isChecked() for c in self.chk_familles.values())
        self.btn_tout_cocher.setText("Tout décocher" if tout else "Tout cocher")
    def logg(self, message):
        self.log_text.append(message)

    # ---------- Source ----------
    def charger_cibles(self):
        avant = self.combo_source.currentData()
        self.combo_source.clear()
        self.blocs = cibles_montables(lister_blocs())
        for b in self.blocs:
            self.combo_source.addItem(b["affichage"], b["nom"])
        preselection = avant
        if not preselection and self.disque_courant:
            # Si la cible courante est un disque entier, préférez sa première partition
            for b in self.blocs:
                if b["nom"] == self.disque_courant:
                    preselection = b["nom"]
                    break
                if b["type"] == "part" and b.get("parent") == self.disque_courant:
                    preselection = b["nom"]
                    break
        if preselection:
            idx = self.combo_source.findData(preselection)
            if idx >= 0:
                self.combo_source.setCurrentIndex(idx)

    def source_selectionnee(self):
        return self.combo_source.currentData()

    def monter_lecture_seule(self):
        dev = self.source_selectionnee()
        if not dev:
            QMessageBox.warning(self, "Source manquante", "Choisissez d'abord un disque ou une partition.")
            return
        point_existant = point_montage_de(dev)
        if point_existant:
            if device_contient_systeme(dev):
                # Remonter « / » (ou la clé Live) en lecture seule gèlerait
                # le système en cours d'utilisation : on n'y touche pas.
                self.lbl_montage.setText(f"ℹ️ {point_existant} (système actif, non modifié)")
                self.logg(f"{dev} porte le système actif ou le support de démarrage : "
                          "KareDiag ne le remonte pas en lecture seule (recherche possible, "
                          "mais prudence : ce disque est en cours d'utilisation).")
                self.point_montage_karediag = None
                return
            if self.chk_lecture_seule.isChecked():
                self.logg(f"{dev} déjà monté sur {point_existant} : re-montage en lecture seule...")
                QApplication.processEvents()
                r = executer_commande(
                    prefixe_privilege() + ["mount", "-o", "remount,ro", point_existant],
                    capture_output=True, text=True
                )
                if r.returncode == 0:
                    self.lbl_montage.setText(f"✅ {point_existant} (lecture seule)")
                    self.logg(f"{point_existant} remonté en lecture seule.")
                else:
                    self.logg(f"Re-montage lecture seule impossible : {r.stderr.strip()}")
                    QMessageBox.warning(
                        self, "Re-montage impossible",
                        f"Impossible de remonter {point_existant} en lecture seule.\n"
                        f"{r.stderr.strip()}\n\n"
                        "Démontez-le puis utilisez « Monter en lecture seule », "
                        "ou continuez en lecture/écriture à vos risques et périls.")
            else:
                self.lbl_montage.setText(f"ℹ️ {point_existant} (lecture/écriture)")
                self.logg(f"{dev} déjà monté sur {point_existant} (lecture/écriture).")
            self.point_montage_karediag = None
            return
        if not self.chk_lecture_seule.isChecked():
            QMessageBox.warning(
                self, "Lecture seule décochée",
                "Sans montage en lecture seule, KareDiag n'effectuera pas de montage automatique :\n"
                "montez le disque manuellement ou recochez la case.")
            return
        self.logg(f"Montage de {dev} en lecture seule sur {POINT_MONTAGE_SAUVETAGE}...")
        QApplication.processEvents()
        r_mkdir = executer_commande(
            prefixe_privilege() + ["mkdir", "-p", POINT_MONTAGE_SAUVETAGE],
            capture_output=True, text=True
        )
        if r_mkdir.returncode != 0:
            self.logg("mkdir échoué : " + r_mkdir.stderr.strip())
            QMessageBox.critical(self, "Montage impossible", r_mkdir.stderr.strip() or "mkdir a échoué.")
            return
        # Verrou au niveau du noyau : plus aucune écriture possible sur ce
        # périphérique tant que KareDiag ne le relâche pas (démontage).
        r_get = executer_commande(
            prefixe_privilege() + ["blockdev", "--getro", dev],
            capture_output=True, text=True
        )
        if r_get.returncode == 0 and r_get.stdout.strip() == "0":
            r_set = executer_commande(
                prefixe_privilege() + ["blockdev", "--setro", dev],
                capture_output=True, text=True
            )
            if r_set.returncode == 0:
                self.dev_mis_en_ro = dev
                self.logg(f"{dev} verrouillé en lecture seule (noyau).")
            else:
                self.logg("blockdev --setro impossible : " + r_set.stderr.strip())
        options = options_montage_lecture_seule(fstype_de(dev))
        r_mount = executer_commande(
            prefixe_privilege() + ["mount", "-o", options, dev, POINT_MONTAGE_SAUVETAGE],
            capture_output=True, text=True
        )
        if r_mount.returncode != 0:
            self.liberer_verrou_lecture_seule()
            self.logg("mount échoué : " + r_mount.stderr.strip())
            QMessageBox.critical(
                self, "Montage impossible",
                (r_mount.stderr.strip() or "mount a échoué.")
                + "\n\nPistes :\n"
                "• Si vous avez choisi un DISQUE ENTIER (ex. /dev/sda), choisissez plutôt "
                "une PARTITION (ex. /dev/sda1) — le système de fichiers vit sur la partition.\n"
                "• La partition est peut-être corrompue (Zone 5 : réparation fsck).\n"
                "• Ou son système de fichiers n'est pas supporté.")
            return
        self.point_montage_karediag = POINT_MONTAGE_SAUVETAGE
        self.lbl_montage.setText(f"✅ {POINT_MONTAGE_SAUVETAGE} (lecture seule)")
        self.logg(f"{dev} monté en lecture seule sur {POINT_MONTAGE_SAUVETAGE}.")

    def liberer_verrou_lecture_seule(self):
        """Rend le périphérique inscriptible s'il a été verrouillé par KareDiag."""
        if not self.dev_mis_en_ro:
            return
        r = executer_commande(
            prefixe_privilege() + ["blockdev", "--setrw", self.dev_mis_en_ro],
            capture_output=True, text=True
        )
        if r.returncode == 0:
            self.logg(f"{self.dev_mis_en_ro} : verrou lecture seule levé.")
        else:
            self.logg("blockdev --setrw impossible : " + r.stderr.strip())
        self.dev_mis_en_ro = None

    def demonter(self):
        dev = self.source_selectionnee()
        if self.point_montage_karediag:
            r = executer_commande(
                prefixe_privilege() + ["umount", self.point_montage_karediag],
                capture_output=True, text=True
            )
            if r.returncode == 0:
                self.logg(f"{self.point_montage_karediag} démonté.")
                executer_commande(prefixe_privilege() + ["rmdir", self.point_montage_karediag],
                               capture_output=True, text=True)
                self.liberer_verrou_lecture_seule()
                self.lbl_montage.setText("")
            else:
                self.logg("Démontage impossible : " + r.stderr.strip())
            self.point_montage_karediag = None
            return
        if dev:
            point_existant = point_montage_de(dev)
            if point_existant:
                self.logg(f"{point_existant} est un montage existant du système : KareDiag n'y touche pas "
                          "(déconnectez-le proprement via l'explorateur de fichiers si besoin).")

    # ---------- Formats ----------
    def extensions_actives(self):
        cases = {nom: chk.isChecked() for nom, chk in self.chk_familles.items()}
        return extensions_familles_actives(cases, self.txt_perso.text())

    # ---------- Destination ----------
    def choisir_destination(self):
        if not self.source_selectionnee():
            QMessageBox.warning(self, "Source manquante",
                                "Choisissez d'abord le disque à sauver.")
            return
        fenetre = FenetreDestination(
            self, self.source_selectionnee(), "Sauvetage", log_fn=self.logg)
        if fenetre.exec_() == QDialog.Accepted:
            self.dossier_auto = fenetre.chemin if fenetre.automatique else None
            self.txt_destination.setText(fenetre.chemin)
            self.maj_resume()
        elif fenetre.source_debranchee:
            # Les chemins trouvés par la recherche ne sont plus valables.
            self.resultats = []
            self.btn_sauver.setEnabled(False)
            self.lbl_progression.setText("Disque à sauver débranché : relancez la recherche.")
            self.charger_cibles()

    def dossier_existant(self, dest):
        """Le dossier lui-même, ou son parent s'il sera créé par KareDiag."""
        if dest and dest == self.dossier_auto and not os.path.isdir(dest):
            return os.path.dirname(dest)
        return dest

    def maj_resume(self):
        dest = self.txt_destination.text().strip()
        if not dest:
            self.lbl_resume.setText("")
            return
        try:
            libre = shutil.disk_usage(self.dossier_existant(dest)).free
            self.lbl_resume.setText(f"Destination : {dest} — espace libre : {taille_humaine(libre)}")
        except Exception:
            self.lbl_resume.setText(f"Destination : {dest} — espace libre inconnu (chemin inexistant ?)")

    # ---------- Recherche ----------
    def racine_source(self):
        """Point de montage utilisable pour la recherche, ou None."""
        dev = self.source_selectionnee()
        if not dev:
            return None
        if self.point_montage_karediag:
            return self.point_montage_karediag
        return point_montage_de(dev)

    def lancer_recherche(self):
        if self.process_recherche is not None:
            QMessageBox.warning(self, "Recherche en cours", "Une recherche est déjà en cours.")
            return
        extensions = self.extensions_actives()
        if not extensions:
            QMessageBox.warning(
                self, "Aucun format",
                "Cochez au moins une famille de formats\nou saisissez des extensions personnalisées.")
            return
        racine = self.racine_source()
        if not racine:
            QMessageBox.warning(
                self, "Source non montée",
                "Le disque choisi n'est pas monté.\n"
                "Cliquez sur « Monter en lecture seule » (recommandé pour un disque fatigué).")
            return
        self.racine_recherche = racine
        args = construire_args_recherche(
            racine, extensions,
            exclure_systeme=not self.chk_systeme.isChecked(),
            exclure_corbeilles=not self.chk_corbeilles.isChecked())
        if not args:
            return
        self.logg("---")
        self.logg("Recherche (" + str(len(extensions)) + " formats) dans " + racine + " ...")
        if not self.chk_systeme.isChecked():
            ignores = dossiers_systeme_ignores(racine)
            if ignores:
                self.logg("Dossiers système ignorés : " + ", ".join(ignores)
                          + " (cochez « Inclure aussi les dossiers système » pour les explorer)")
        QApplication.processEvents()
        self.process_recherche = QProcess(self)
        self.process_recherche.setProcessChannelMode(QProcess.SeparateChannels)
        self.process_recherche.finished.connect(
            lambda code, statut: self.recherche_terminee(code, statut))
        self.process_recherche.errorOccurred.connect(self.erreur_recherche)
        args = priorite_basse() + args
        self.process_recherche.start(args[0], args[1:])
        self.btn_rechercher.setEnabled(False)
        self.btn_arreter.setEnabled(True)
        self.lbl_progression.setText("Recherche en cours...")

    def erreur_recherche(self, erreur):
        if self.process_recherche is not None and self.process_recherche.state() == QProcess.NotRunning:
            self.process_recherche = None
            self.btn_rechercher.setEnabled(True)
            self.btn_arreter.setEnabled(False)
            self.lbl_progression.setText("")
            self.logg("Recherche impossible (find introuvable ?)")

    def recherche_terminee(self, code, statut):
        process = self.process_recherche
        self.process_recherche = None
        self.btn_rechercher.setEnabled(True)
        self.btn_arreter.setEnabled(False)
        if process is None:
            return
        lignes = bytes(process.readAllStandardOutput()).decode("utf-8", "replace").splitlines()
        if statut == QProcess.CrashExit or self.arret:
            self.arret = False
            self.lbl_progression.setText("Recherche interrompue.")
            self.logg("Recherche interrompue.")
            return
        self.resultats, ignores = en_arriere_plan(mesurer_fichiers, lignes)
        total = sum(t for _, t in self.resultats)
        self.logg(f"{len(self.resultats)} fichier(s) trouvé(s) — {taille_humaine(total)} au total"
                  + (f" ({ignores} déjà inaccessibles)" if ignores else ""))
        if not self.resultats:
            self.lbl_progression.setText("Aucun fichier trouvé — cochez d'autres formats ?")
            self.btn_sauver.setEnabled(False)
            return
        dest = self.txt_destination.text().strip()
        message = (f"{len(self.resultats)} fichier(s) trouvé(s) — {taille_humaine(total)} à copier")
        if dest:
            try:
                libre = shutil.disk_usage(self.dossier_existant(dest)).free
                message += f" — libre sur destination : {taille_humaine(libre)}"
                if libre < total:
                    message += " ⚠ INSUFFISANT"
                    self.logg("⚠ Espace libre insuffisant sur la destination !")
            except Exception:
                pass
        self.lbl_progression.setText(message)
        self.btn_sauver.setEnabled(True)

    # ---------- Sauvetage ----------
    def demander_arret(self):
        self.arret = True
        self.btn_arreter.setEnabled(False)
        if self.process_recherche is not None:
            self.process_recherche.kill()
        self.lbl_progression.setText("Arrêt demandé...")

    def lancer_sauvetage(self):
        if not self.resultats:
            QMessageBox.warning(self, "Rien à copier", "Lancez d'abord la recherche.")
            return
        dest = self.txt_destination.text().strip()
        existant = self.dossier_existant(dest)
        if not dest or not os.path.isdir(existant):
            QMessageBox.warning(self, "Destination invalide",
                                "Cliquez sur « Choisir le disque... » pour indiquer où copier\n"
                                "(un autre disque, PAS le disque à sauver).")
            return
        racine = self.racine_recherche
        if racine and (os.path.realpath(existant) + os.sep).startswith(
                os.path.realpath(racine).rstrip(os.sep) + os.sep) and (
                os.path.realpath(racine) != os.sep
                or os.stat(existant).st_dev == os.stat(racine).st_dev):
            QMessageBox.critical(
                self, "Danger : destination sur la source",
                "La destination se trouve SUR le disque que vous voulez sauver !\n"
                "Choisissez un dossier sur un AUTRE disque (annexe).")
            return
        copies, introuvables = en_arriere_plan(
            planifier_copies, [c for c, _ in self.resultats], racine, dest, self.chk_arbo.isChecked())
        if not copies:
            QMessageBox.critical(
                self, "Fichiers introuvables",
                "Aucun des fichiers trouvés n'est encore accessible : le disque à "
                "sauver a été débranché ou démonté.\nRelancez la recherche.")
            return
        total_octets = sum(t for _, _, t in copies)
        try:
            libre = shutil.disk_usage(existant).free
            if libre < total_octets:
                QMessageBox.critical(
                    self, "Espace insuffisant",
                    f"Il faut {taille_humaine(total_octets)} mais il n'y a que "
                    f"{taille_humaine(libre)} de libre sur {dest}.\n"
                    "Libérez de l'espace ou changez de destination.")
                return
        except Exception:
            pass
        source = en_arriere_plan(disques_du_chemin, racine)
        cible = en_arriere_plan(disques_du_chemin, existant)
        blocs = lister_blocs()

        def nommer(disques, defaut):
            return "\n".join(description_peripherique(d, blocs) for d in sorted(disques)) or defaut

        if source & cible:
            QMessageBox.critical(
                self, "Opération interdite : même disque",
                "La destination se trouve sur LE MÊME DISQUE que les fichiers à sauver,\n"
                f"même si c'est une autre partition :\n\n{nommer(source & cible, racine)}\n\n"
                "Écrire sur un disque fatigué peut l'achever, et s'il tombe en panne\n"
                "vous perdriez aussi la copie.\n\n"
                "Cliquez sur « Choisir le disque... » et prenez un AUTRE disque.")
            return
        doute = ""
        if not source or not cible:
            doute = ("\n⚠ KareDiag n'a pas pu vérifier que ce sont deux disques "
                     "différents.\nVérifiez-le vous-même avant de continuer.\n")
        reponse = QMessageBox.question(
            self, "Lancer la copie ?",
            f"Copier {len(copies)} fichier(s) ({taille_humaine(total_octets)})\n\n"
            f"DEPUIS :\n{nommer(source, racine)}\n\n"
            f"VERS :\n{nommer(cible, existant)}\n"
            f"dossier : {dest}\n{doute}\nLancer la copie ?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No if doute else QMessageBox.Yes)
        if reponse != QMessageBox.Yes:
            return
        self.description_source = nommer(source, racine)
        if dest != existant:
            try:
                creer_dossier_destination(dest)
            except OSError as e:
                QMessageBox.critical(self, "Dossier impossible à créer", str(e))
                return
        if introuvables:
            self.logg(f"{len(introuvables)} fichier(s) déjà devenu(s) inaccessible(s) depuis la recherche.")
        self.logg("---")
        self.logg(f"Sauvetage de {len(copies)} fichier(s) ({taille_humaine(total_octets)}) vers {dest}")
        QApplication.processEvents()
        self.arret = False
        self.btn_sauver.setEnabled(False)
        self.btn_rechercher.setEnabled(False)
        self.btn_arreter.setEnabled(True)
        total = len(copies)
        avancement = [0, 0]  # fichiers traités, octets copiés (écrit par le fil)

        def afficher_avancement():
            if not self.arret:
                self.lbl_progression.setText(
                    f"Copié {avancement[0]}/{total} fichiers — "
                    f"{taille_humaine(avancement[1])} / {taille_humaine(total_octets)}")

        rafraichir = QTimer(self)
        rafraichir.timeout.connect(afficher_avancement)
        rafraichir.start(300)
        try:
            # bloquer=False : le bouton « Arrêter » doit rester utilisable.
            copies_ok, octets_ok, erreurs, a_rendre = en_arriere_plan(
                copier_fichiers, copies, lambda: self.arret, avancement,
                log_fn=self.logg, bloquer=False)
        finally:
            rafraichir.stop()
            rafraichir.deleteLater()
            self.btn_sauver.setEnabled(True)
            self.btn_rechercher.setEnabled(True)
            self.btn_arreter.setEnabled(False)
        afficher_avancement()
        if a_rendre:
            en_arriere_plan(rendre_proprietaire, a_rendre, log_fn=self.logg)
        self.ecrire_rapport(dest, copies_ok, octets_ok, total, erreurs, introuvables)
        titre = "Sauvetage terminé ✅" if not self.arret else "Sauvetage interrompu"
        message = (f"{copies_ok}/{total} fichier(s) copié(s) ({taille_humaine(octets_ok)}).\n"
                   f"{len(erreurs)} fichier(s) illisible(s) sauté(s).\n\n"
                   f"Rapport complet : {os.path.join(dest, 'rapport_sauvetage_karediag.txt')}")
        if self.arret:
            self.arret = False
        if erreurs:
            QMessageBox.warning(self, titre, message)
        else:
            QMessageBox.information(self, titre, message)

    def ecrire_rapport(self, dest, copies_ok, octets_ok, total, erreurs, introuvables):
        chemin_rapport = os.path.join(dest, "rapport_sauvetage_karediag.txt")
        try:
            with open(chemin_rapport, "w", encoding="utf-8") as f:
                f.write(f"KareDiag V-{VERSION_APPLICATION} — Rapport de sauvetage de documents (Zone 17)\n")
                f.write(f"Date : {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}\n")
                f.write(f"Source : {self.racine_recherche}\n")
                description = self.description_source
                if description and description != self.racine_recherche:
                    f.write("Disque source :\n    " + description.replace("\n", "\n    ") + "\n")
                f.write(f"Destination : {dest}\n")
                f.write(f"Fichiers copiés : {copies_ok}/{total} ({taille_humaine(octets_ok)})\n")
                f.write(f"Fichiers illisibles sautés : {len(erreurs)}\n")
                if erreurs:
                    f.write("\n=== Fichiers illisibles (secteurs morts ou permissions) ===\n")
                    for ligne in erreurs:
                        f.write(ligne + "\n")
                if introuvables:
                    f.write("\n=== Fichiers disparus entre la recherche et la copie ===\n")
                    for ligne in introuvables:
                        f.write(ligne + "\n")
            rendre_proprietaire(chemin_rapport, log_fn=self.logg)
            self.logg("Rapport écrit : " + chemin_rapport)
        except Exception as e:
            self.logg(f"⚠ Rapport non écrit : {e}")

    def nettoyer_a_la_fermeture(self):
        self.arret = True
        if self.process_recherche is not None:
            self.process_recherche.kill()


# ============================================================
# KareDiag - Fenêtre guide de récupération (Zone 16)
# Pure information : guide le novice et prévient les bêtises.
# ============================================================
class KGuideRecuperationWindow(QDialog):
    """Zone 16 : guide de récupération de données (aucune action)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("KareDiag - Guide : récupérer des données (Zone 16)")
        self.resize(860, 720)
        self.setMinimumSize(760, 560)

        self.setStyleSheet("""
            QDialog { background-color: #181a1f; }
            QPushButton {
                background-color: #2188ff; color: white; border-radius: 4px;
                padding: 6px 12px; font-weight: bold; border: none;
            }
            QPushButton:hover { background-color: #006fe6; }
            QTextBrowser {
                background-color: #21252b; border: 1px solid #4b5263;
                border-radius: 6px; padding: 8px;
            }
        """)

        layout = QVBoxLayout(self)

        titre = QLabel("Zone 16 - Guide : récupérer des données sans faire de bêtises")
        titre.setStyleSheet("font-size: 14px; font-weight: bold; color: #00bcd4;")
        titre.setAlignment(Qt.AlignCenter)
        layout.addWidget(titre)

        navigateur = QTextBrowser()
        navigateur.setOpenExternalLinks(False)
        navigateur.setHtml(html_guide_recuperation())
        layout.addWidget(navigateur, stretch=1)

        boutons = QHBoxLayout()
        boutons.addStretch(1)
        btn_fermer = QPushButton("Fermer")
        btn_fermer.clicked.connect(self.accept)
        boutons.addWidget(btn_fermer)
        layout.addLayout(boutons)


class KDiskApp(QMainWindow):
    def __init__(self):
        super().__init__()
        titre_fenetre = (
            f"KareDiag - Maintenance et diagnostic système ({distro_detectee()})"
        )
        if est_root():
            titre_fenetre += "  —  [Mode Administrateur]"
        self.setWindowTitle(titre_fenetre)
        hauteur_ecran = QApplication.primaryScreen().availableGeometry().height()
        largeur_ecran = QApplication.primaryScreen().availableGeometry().width()
        self.resize(min(1160, largeur_ecran), min(1040, int(hauteur_ecran * 0.93)))

        self.setStyleSheet("""
            QMainWindow, QMessageBox, QInputDialog { background-color: #181a1f; }
            QGroupBox {
                color: #00bcd4;
                font-weight: bold;
                font-size: 13px;
                border: 2px solid #3e4451;
                border-radius: 8px;
                margin-top: 12px;
                background-color: rgba(33, 37, 43, 210);
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 12px;
                padding: 0 5px;
            }
            QPushButton {
                background-color: #2188ff;
                color: white;
                border-radius: 4px;
                padding: 6px 12px;
                font-weight: bold;
                border: none;
            }
            QPushButton:hover { background-color: #006fe6; }
            QPushButton:disabled { background-color: #3b4252; color: #606b7d; }
            QLabel, QComboBox { color: #abb2bf; font-size: 12px; }
            QComboBox, QLineEdit {
                background-color: #21252b;
                border: 1px solid #4b5263;
                border-radius: 4px;
                padding: 4px;
                color: #abb2bf;
            }
        """)

        # Zone de défilement : toutes les zones restent accessibles,
        # même sur les écrans où la fenêtre complète est plus haute que l'écran.
        zone_defilable = QScrollArea()
        zone_defilable.setWidgetResizable(True)
        zone_defilable.setFrameShape(QFrame.NoFrame)

        central_widget = QWidget()
        central_widget.setObjectName("zone_defilement")
        # Sélecteur par identifiant : uniquement ce conteneur est recoloré,
        # sans écraser le style bleu des boutons des zones filles.
        central_widget.setStyleSheet("#zone_defilement { background-color: #181a1f; }")
        zone_defilable.setWidget(central_widget)
        self.setCentralWidget(zone_defilable)
        main_layout = QVBoxLayout(central_widget)

        self.zones_privilegiees = []

        # ==========================================
        # ZONE 1 : Connexion SU (PolicyKit)
        # ==========================================
        self.group_zone1 = QGroupBox(" Zone 1 : Connexion SU ")
        layout_zone1 = QHBoxLayout()

        self.btn_auth = QPushButton("S'authentifier (PolicyKit)")
        self.btn_auth.clicked.connect(self.authenticate)

        self.lbl_status = QLabel(
            "Statut : Privilèges à la demande "
            "(cliquez sur « S'authentifier (PolicyKit) » au besoin)")
        self.lbl_status.setStyleSheet("color: #e5c07b; font-weight: bold;")

        layout_zone1.addWidget(self.btn_auth)
        layout_zone1.addWidget(self.lbl_status)
        layout_zone1.setContentsMargins(9, 2, 9, 2)
        self.group_zone1.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.group_zone1.setLayout(layout_zone1)
        main_layout.addWidget(self.group_zone1)

        # ==========================================
        # ZONE 2 : Sélection cible
        # ==========================================
        self.group_zone2 = QGroupBox(" Zone 2 : Sélection cible ")
        layout_zone2 = QHBoxLayout()

        self.combo_disks = QComboBox()
        self.btn_refresh = QPushButton("Rafraîchir")
        self.btn_refresh.clicked.connect(self.charger_disques)

        layout_zone2.addWidget(QLabel("Disque cible :"))
        layout_zone2.addWidget(self.combo_disks, stretch=1)
        layout_zone2.addWidget(self.btn_refresh)
        self.group_zone2.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.group_zone2.setLayout(layout_zone2)
        main_layout.addWidget(self.group_zone2)
        self.zones_privilegiees.append(self.group_zone2)

        # ==========================================
        # ZONE 3 : Récupération de données
        # (hors zone verrouillée : garde-fous internes à la fenêtre)
        # ==========================================
        self.group_zone3 = QGroupBox(" Zone 3 : Récupération de données ")
        layout_zone3 = QHBoxLayout()

        lbl_krec = QLabel("Fichiers effacés (PhotoRec) et partitions perdues (TestDisk). Destination : toujours sur un autre disque. "
                          "TestDisk s'ouvre dans un terminal : le mot de passe est demandé dans une fenêtre graphique PolicyKit, pas dans le terminal.")
        self.btn_open_krec = QPushButton("Ouvrir la récupération de données")
        self.btn_open_krec.clicked.connect(self.ouvrir_krec)

        layout_zone3.addWidget(lbl_krec, stretch=1)
        layout_zone3.addWidget(self.btn_open_krec)
        layout_zone3.setContentsMargins(9, 2, 9, 2)
        self.group_zone3.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.group_zone3.setLayout(layout_zone3)
        main_layout.addWidget(self.group_zone3)

        # ==========================================
        # ZONE 4 : Clonage de disques ou de partitions
        # (hors zone verrouillée : garde-fous internes à la fenêtre)
        # ==========================================
        self.group_zone4 = QGroupBox(" Zone 4 : Clonage de disques ou de partitions ")
        layout_zone4 = QHBoxLayout()

        lbl_kclone = QLabel("Disque→disque, disque→image, image→disque, partition→partition (ddrescue). ATTENTION : la destination est écrasée.")
        self.btn_open_kclonage = QPushButton("Ouvrir le clonage")
        self.btn_open_kclonage.clicked.connect(self.ouvrir_kclonage)

        layout_zone4.addWidget(lbl_kclone, stretch=1)
        layout_zone4.addWidget(self.btn_open_kclonage)
        layout_zone4.setContentsMargins(9, 2, 9, 2)
        self.group_zone4.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.group_zone4.setLayout(layout_zone4)
        main_layout.addWidget(self.group_zone4)

        # ==========================================
        # ZONE 5 : Tests des disques HDD ou SSD
        # ==========================================
        self.group_zone5 = QGroupBox(" Zone 5 : Tests des disques HDD ou SSD ")
        layout_zone5 = QVBoxLayout()

        layout_z5_n1 = QHBoxLayout()
        self.btn_smart_read = QPushButton("Lecture SMART")
        self.btn_smart_read.clicked.connect(lambda: self.executer_action_smart("read"))
        self.btn_smart_quick = QPushButton("Test SMART rapide")
        self.btn_smart_quick.clicked.connect(lambda: self.executer_action_smart("quick"))
        self.btn_smart_ext = QPushButton("Test SMART étendu")
        self.btn_smart_ext.clicked.connect(lambda: self.executer_action_smart("extended"))

        layout_z5_n1.addWidget(self.btn_smart_read)
        layout_z5_n1.addWidget(self.btn_smart_quick)
        layout_z5_n1.addWidget(self.btn_smart_ext)
        self.btn_smart_stop = QPushButton("⏹ Arrêter le test")
        self.btn_smart_stop.setToolTip(
            "Arrête le test SMART du disque choisi en Zone 2.")
        self.btn_smart_stop.clicked.connect(self.arreter_test_smart)
        layout_z5_n1.addWidget(self.btn_smart_stop)
        layout_zone5.addLayout(layout_z5_n1)

        layout_z5_n2 = QHBoxLayout()
        self.btn_rep_gen = QPushButton("Rapport général")
        self.btn_rep_gen.clicked.connect(lambda: self.afficher_rapport("general"))
        self.btn_rep_hdd = QPushButton("Rapport crucial HDD")
        self.btn_rep_hdd.clicked.connect(lambda: self.afficher_rapport("hdd"))
        self.btn_rep_ssd = QPushButton("Rapport crucial SSD")
        self.btn_rep_ssd.clicked.connect(lambda: self.afficher_rapport("ssd"))
        self.btn_rep_redige = QPushButton("Comprendre ce rapport")
        self.btn_rep_redige.setToolTip(
            "Verdict en clair, explication de chaque mesure et copie pour une IA.")
        self.btn_rep_redige.clicked.connect(self.comprendre_rapport_smart)

        layout_z5_n2.addWidget(self.btn_rep_gen)
        layout_z5_n2.addWidget(self.btn_rep_hdd)
        layout_z5_n2.addWidget(self.btn_rep_ssd)
        layout_z5_n2.addWidget(self.btn_rep_redige)
        layout_zone5.addLayout(layout_z5_n2)

        layout_z5_n3 = QHBoxLayout()
        self.btn_outils_disques = QPushButton(
            "Dépannage avancé des disques (réparation, surface, NVMe)")
        self.btn_outils_disques.clicked.connect(self.ouvrir_koutils_disques)
        layout_z5_n3.addWidget(self.btn_outils_disques)
        layout_zone5.addLayout(layout_z5_n3)

        self.group_zone5.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.group_zone5.setLayout(layout_zone5)
        main_layout.addWidget(self.group_zone5)
        self.zones_privilegiees.append(self.group_zone5)

        # ==========================================
        # ZONE 6 : Parcage des têtes HDD
        # ==========================================
        self.group_zone6 = QGroupBox(" Zone 6 : Parcage des têtes HDD ")
        layout_zone6 = QHBoxLayout()

        self.btn_read_park = QPushButton("État du disque")
        self.btn_read_park.clicked.connect(self.lire_reglage_parcage)

        self.txt_park_status = QLineEdit()
        self.txt_park_status.setReadOnly(True)
        self.txt_park_status.setPlaceholderText("État du disque (actif / têtes parquées)...")

        self.combo_park = QComboBox()
        self.combo_park.addItems(["Jamais", "300 secondes", "500 secondes"])

        self.btn_apply_park = QPushButton("Réglage")
        self.btn_apply_park.clicked.connect(self.appliquer_reglage_parcage)

        layout_zone6.addWidget(self.btn_read_park)
        layout_zone6.addWidget(self.txt_park_status, stretch=1)
        layout_zone6.addWidget(self.combo_park)
        layout_zone6.addWidget(self.btn_apply_park)
        self.group_zone6.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.group_zone6.setLayout(layout_zone6)
        main_layout.addWidget(self.group_zone6)
        self.zones_privilegiees.append(self.group_zone6)

        # ==========================================
        # ZONE 7 : Partitionnement et Formatage
        # ==========================================
        self.group_zone7 = QGroupBox(" Zone 7 : Partitionnement et Formatage ")
        layout_zone7 = QHBoxLayout()

        self.btn_del_part = QPushButton("Supprimer toutes les partitions")
        self.btn_del_part.setStyleSheet("background-color: #d16969;")
        self.btn_del_part.clicked.connect(self.supprimer_partitions)

        self.combo_format = QComboBox()
        self.combo_format.addItems(FORMATS_DISQUE)
        self.combo_format.setFixedWidth(80)

        self.btn_format = QPushButton("Formater")
        self.btn_format.setFixedWidth(90)
        self.btn_format.clicked.connect(self.lancer_formatage)

        self.lbl_warning_format = QLabel("Êtes vous certain de la sélection du disque ?")
        self.lbl_warning_format.setStyleSheet("font-weight: bold; color: #e5c07b;")

        layout_zone7.addWidget(self.btn_del_part)
        layout_zone7.addWidget(QLabel("Format :"))
        layout_zone7.addWidget(self.combo_format)
        layout_zone7.addWidget(self.btn_format)
        layout_zone7.addWidget(self.lbl_warning_format, stretch=1)
        layout_zone7.setContentsMargins(0, 0, 0, 0)
        self.lbl_aide_formats = QLabel(AIDE_FORMATS)
        self.lbl_aide_formats.setTextFormat(Qt.RichText)
        self.lbl_aide_formats.setWordWrap(True)
        self.lbl_aide_formats.setStyleSheet("color: #abb2bf;")
        conteneur_zone7 = QVBoxLayout()
        conteneur_zone7.addLayout(layout_zone7)
        conteneur_zone7.addWidget(self.lbl_aide_formats)
        conteneur_zone7.setContentsMargins(9, 2, 9, 2)
        self.group_zone7.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.group_zone7.setLayout(conteneur_zone7)
        main_layout.addWidget(self.group_zone7)
        self.zones_privilegiees.append(self.group_zone7)

        self.combo_disks.currentIndexChanged.connect(self.maj_cible_formatage)
        self.maj_cible_formatage()

        # ==========================================
        # ZONE 8 : Tests des périphériques
        # (hors zone verrouillée : aucun privilège requis)
        # ==========================================
        self.group_zone8 = QGroupBox(" Zone 8 : Tests des périphériques ")
        layout_zone8 = QHBoxLayout()

        lbl_kpv = QLabel("Tests sans privilèges : bus USB, réseau, périphériques d'entrée.")
        self.btn_open_kpv = QPushButton("Lancer les tests périphériques")
        self.btn_open_kpv.clicked.connect(self.ouvrir_kpv)

        layout_zone8.addWidget(lbl_kpv, stretch=1)
        layout_zone8.addWidget(self.btn_open_kpv)
        layout_zone8.setContentsMargins(9, 2, 9, 2)
        self.group_zone8.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.group_zone8.setLayout(layout_zone8)
        main_layout.addWidget(self.group_zone8)

        # ==========================================
        # ZONE 9 : Audit global machine
        # (hors zone verrouillée : fonctionne sans privilèges)
        # ==========================================
        self.group_zone9 = QGroupBox(" Zone 9 : Audit global machine ")
        layout_zone9 = QHBoxLayout()

        lbl_kaudit = QLabel("Score de santé /100, recommandations de sécurité, export HTML, historique.")
        self.btn_open_kaudit = QPushButton("Lancer l'audit global")
        self.btn_open_kaudit.clicked.connect(self.ouvrir_kaudit)

        layout_zone9.addWidget(lbl_kaudit, stretch=1)
        layout_zone9.addWidget(self.btn_open_kaudit)
        layout_zone9.setContentsMargins(9, 2, 9, 2)
        self.group_zone9.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.group_zone9.setLayout(layout_zone9)
        main_layout.addWidget(self.group_zone9)

        # ==========================================
        # ZONE 10 : Comparaison de rapports d'audit
        # (hors zone verrouillée : aucun privilège requis)
        # ==========================================
        self.group_zone10 = QGroupBox(" Zone 10 : Comparaison de rapports d'audit ")
        layout_zone10 = QHBoxLayout()

        lbl_kcomparaison = QLabel("Avant / après : évolution du score /100 et diff des recommandations entre deux audits de la Zone 9.")
        self.btn_open_kcomparaison = QPushButton("Comparer deux audits")
        self.btn_open_kcomparaison.clicked.connect(self.ouvrir_kcomparaison)

        layout_zone10.addWidget(lbl_kcomparaison, stretch=1)
        layout_zone10.addWidget(self.btn_open_kcomparaison)
        layout_zone10.setContentsMargins(9, 2, 9, 2)
        self.group_zone10.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.group_zone10.setLayout(layout_zone10)
        main_layout.addWidget(self.group_zone10)

        # ==========================================
        # ZONE 11 : Vérification des mises à jour et paquets
        # (hors zone verrouillée : fonctionne sans privilèges)
        # ==========================================
        self.group_zone11 = QGroupBox(" Zone 11 : Vérification des mises à jour et paquets ")
        layout_zone11 = QHBoxLayout()

        lbl_kmaj = QLabel("Contrôles APT/DPKG : listes de paquets, mises à jour disponibles, paquets brisés et orphelins.")
        self.btn_open_kmaj = QPushButton("Ouvrir la vérification des mises à jour")
        self.btn_open_kmaj.clicked.connect(self.ouvrir_kmaj)

        layout_zone11.addWidget(lbl_kmaj, stretch=1)
        layout_zone11.addWidget(self.btn_open_kmaj)
        layout_zone11.setContentsMargins(9, 2, 9, 2)
        self.group_zone11.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.group_zone11.setLayout(layout_zone11)
        main_layout.addWidget(self.group_zone11)

        # ==========================================
        # ZONE 12 : Journal d'exécution direct
        # (hors zone verrouillée : fonctionne sans privilèges)
        # ==========================================
        self.group_zone12 = QGroupBox(" Zone 12 : Journal d'exécution direct ")
        layout_zone12 = QHBoxLayout()

        lbl_kjournal = QLabel("Journal système en direct (journalctl) : filtres, priorités, colorisation des erreurs, export.")
        self.btn_open_kjournal = QPushButton("Ouvrir le journal direct")
        self.btn_open_kjournal.clicked.connect(self.ouvrir_kjournal)

        layout_zone12.addWidget(lbl_kjournal, stretch=1)
        layout_zone12.addWidget(self.btn_open_kjournal)
        layout_zone12.setContentsMargins(9, 2, 9, 2)
        self.group_zone12.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.group_zone12.setLayout(layout_zone12)
        main_layout.addWidget(self.group_zone12)

        # ==========================================
        # ZONE 13 : Détection des signes d'alerte système
        # (hors zone verrouillée : fonctionne sans privilèges)
        # ==========================================
        self.group_zone13 = QGroupBox(" Zone 13 : Détection des signes d'alerte système ")
        layout_zone13 = QHBoxLayout()

        lbl_kalertes = QLabel("Scan du journal et du matériel : unités en échec, erreurs disques, OOM, surchauffe, partitions saturées.")
        self.btn_open_kalertes = QPushButton("Scanner les signes d'alerte")
        self.btn_open_kalertes.clicked.connect(self.ouvrir_kalertes)

        layout_zone13.addWidget(lbl_kalertes, stretch=1)
        layout_zone13.addWidget(self.btn_open_kalertes)
        layout_zone13.setContentsMargins(9, 2, 9, 2)
        self.group_zone13.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.group_zone13.setLayout(layout_zone13)
        main_layout.addWidget(self.group_zone13)

        # ==========================================
        # ZONE 14 : Décompte de temps des opérations
        # ==========================================
        self.group_zone14 = QGroupBox(" Zone 14 : Décompte de temps des opérations ")
        layout_zone14 = QVBoxLayout()
        self.ligne_operation = QWidget()
        layout_operation = QHBoxLayout(self.ligne_operation)
        layout_operation.setContentsMargins(0, 0, 0, 0)

        self.lbl_countdown_title = QLabel("Temps restant :")
        self.lbl_countdown_val = QLabel("En attente d'opération...")
        self.lbl_countdown_val.setStyleSheet("color: #98c379; font-weight: bold;")

        layout_operation.addWidget(self.lbl_countdown_title)
        layout_operation.addWidget(self.lbl_countdown_val, stretch=1)
        layout_zone14.addWidget(self.ligne_operation)
        # Une ligne par disque testé, indépendante du formatage.
        self.lbl_tests_smart = QLabel("")
        self.lbl_tests_smart.setTextFormat(Qt.RichText)
        self.lbl_tests_smart.setWordWrap(True)
        self.lbl_tests_smart.hide()
        layout_zone14.addWidget(self.lbl_tests_smart)
        self.group_zone14.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.group_zone14.setLayout(layout_zone14)
        main_layout.addWidget(self.group_zone14)
        self.zones_privilegiees.append(self.group_zone14)

        self.timer_decompte = QTimer(self)
        self.timer_decompte.timeout.connect(self.tic_decompte)
        self.tests_smart = {}  # chemin du disque -> suivi de son test
        self.fil_smart = None
        self.formatage_affiche = False

        # ==========================================
        # ZONE 15 : Surveillance des capteurs et vitesse du CPU
        # (présentation compacte : les données complètes s'affichent
        # dans une fenêtre dédiée ouverte par le bouton)
        # ==========================================
        self.group_zone15 = QGroupBox(" Zone 15 : Surveillance des capteurs et vitesse du CPU (temps réel) ")
        layout_zone15 = QHBoxLayout()

        lbl_kcapteurs = QLabel("Fréquences CPU, charge, températures, ventilateurs, tensions, puissances et GPU NVIDIA (nvidia-smi) — relevés en direct.")
        self.btn_open_kcapteurs = QPushButton("▶ Démarrer la surveillance")
        self.btn_open_kcapteurs.clicked.connect(self.ouvrir_kcapteurs)

        layout_zone15.addWidget(lbl_kcapteurs, stretch=1)
        layout_zone15.addWidget(self.btn_open_kcapteurs)
        layout_zone15.setContentsMargins(9, 2, 9, 2)
        self.group_zone15.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.group_zone15.setLayout(layout_zone15)
        main_layout.addWidget(self.group_zone15)

        # ==========================================
        # ZONE 16 : Guide de récupération de données
        # (information pure : aucun privilège requis)
        # ==========================================
        self.group_zone16 = QGroupBox(" Zone 16 : Guide de récupération de données ")
        layout_zone16 = QHBoxLayout()

        lbl_kguide = QLabel("Vrai / Faux formatage, réflexes d'or, protocole recommandé (Zones 5 → 4 → 3 → 17), quand appeler un professionnel.")
        self.btn_open_kguide = QPushButton("❓ Ouvrir le guide")
        self.btn_open_kguide.setStyleSheet("background-color: #3f7f3f;")
        self.btn_open_kguide.clicked.connect(self.ouvrir_kguide)

        layout_zone16.addWidget(lbl_kguide, stretch=1)
        layout_zone16.addWidget(self.btn_open_kguide)
        layout_zone16.setContentsMargins(9, 2, 9, 2)
        self.group_zone16.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.group_zone16.setLayout(layout_zone16)
        main_layout.addWidget(self.group_zone16)

        # ==========================================
        # ZONE 17 : Sauvetage de documents
        # (hors zone verrouillée : le montage éventuel
        #  s'élève à la demande dans la fenêtre dédiée)
        # ==========================================
        self.group_zone17 = QGroupBox(" Zone 17 : Sauvetage de documents ")
        layout_zone17 = QHBoxLayout()

        lbl_ksauvetage = QLabel("Recherche par formats (.jpg, .png, .pdf, .doc, .odt...) et copie vers un disque annexe — pour récupérer les données d'un disque fatigué (montage lecture seule recommandé).")
        lbl_ksauvetage.setWordWrap(False)
        self.btn_open_ksauvetage = QPushButton("Sauvetage de documents")
        self.btn_open_ksauvetage.clicked.connect(self.ouvrir_ksauvetage)

        layout_zone17.addWidget(lbl_ksauvetage, stretch=1)
        layout_zone17.addWidget(self.btn_open_ksauvetage)
        layout_zone17.setContentsMargins(9, 2, 9, 2)
        self.group_zone17.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.group_zone17.setLayout(layout_zone17)
        main_layout.addWidget(self.group_zone17)

        # ==========================================
        # ZONE 18 : Signature / crédits
        # (aucune fonction active : présentation uniquement)
        # ==========================================
        self.group_zone18 = QGroupBox(" Zone 18 : Conception ")
        layout_zone18 = QHBoxLayout()

        lbl_kredits = QLabel(
            f"oliveval17-max avec Mistral Vibe Code et Claude (Anthropic) : KareDiag "
            f"V-{VERSION_APPLICATION} optimisé pour Debian et dérivés — "
            f"GNU GPL v3 ou ultérieure")
        lbl_kredits.setAlignment(Qt.AlignVCenter)
        lbl_kredits.setStyleSheet("color: #7a8190; font-style: italic; font-size: 11px;")

        lbl_drapeau = QLabel()
        lbl_drapeau.setPixmap(drapeau_francais())
        lbl_drapeau.setAlignment(Qt.AlignVCenter)

        ligne_kredits = QHBoxLayout()
        ligne_kredits.addStretch(1)
        ligne_kredits.addWidget(lbl_kredits)
        ligne_kredits.addSpacing(6)
        ligne_kredits.addWidget(lbl_drapeau)
        ligne_kredits.addStretch(1)
        layout_zone18.addLayout(ligne_kredits, stretch=1)
        layout_zone18.setContentsMargins(9, 2, 9, 2)
        self.group_zone18.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.group_zone18.setLayout(layout_zone18)
        main_layout.addWidget(self.group_zone18)

        main_layout.addStretch(1)
        self.set_zones_enabled(False)

        # Déverrouillage immédiat si KareDiag a été élevé au lancement
        if est_root():
            self.btn_auth.setEnabled(False)
            self.lbl_status.setText("Statut : Mode Administrateur actif (authentification unique)")
            self.lbl_status.setStyleSheet("color: #98c379; font-weight: bold;")
            self.set_zones_enabled(True)
            self.charger_disques()

    # ==========================================
    # OUTILS DE LA FENÊTRE PRINCIPALE
    # ==========================================
    def set_zones_enabled(self, enabled):
        for zone in self.zones_privilegiees:
            zone.setEnabled(enabled)

    # ==========================================
    # ZONE 1 : CONNEXION SU
    # ==========================================
    def authenticate(self):
        # Secours uniquement : si l'app tourne en mode restreint
        # (élévation refusée au lancement).
        try:
            res = executer_commande(["pkexec", "true"], capture_output=True, text=True)
            if res.returncode == 0:
                self.lbl_status.setText("Statut : Autorisation obtenue (le mot de passe peut être redemandé à chaque action)")
                self.lbl_status.setStyleSheet("color: #98c379; font-weight: bold;")
                self.btn_auth.setEnabled(False)
                self.set_zones_enabled(True)
                self.charger_disques()
            else:
                QMessageBox.warning(
                    self, "Authentification refusée",
                    "Authentification PolicyKit annulée ou échouée.\n"
                    "Les zones privilégiées (2, 5, 6, 7 et 14) restent verrouillées."
                )
        except FileNotFoundError:
            QMessageBox.critical(self, "Erreur", "pkexec est introuvable sur ce système.")
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"PolicyKit indisponible :\n{e}")

    # ==========================================
    # ZONE 2 : LISTE DES DISQUES
    # ==========================================
    def charger_disques(self):
        disque_avant = self.combo_disks.currentData()
        self.combo_disks.clear()
        try:
            cmd = ["lsblk", "-d", "-o", "NAME,MODEL,SIZE,ROTA,MOUNTPOINT,SERIAL", "--json"]
            result = subprocess.run(cmd, capture_output=True, text=True, check=True)
            data = json.loads(result.stdout)
            disques = data.get("blockdevices", [])

            count = 0
            for d in disques:
                nom = f"/dev/{d.get('name', 'inconnu')}"
                modele = (d.get('model') or "Modèle inconnu").strip()
                taille = d.get('size', 'N/A')
                rota = d.get('rota')
                if rota is True:
                    type_disque = "HDD SATA"
                elif rota is False:
                    type_disque = "SSD"
                else:
                    type_disque = "Type inconnu"
                mount = d.get('mountpoint')
                mount_str = f"Monté sur : {mount}" if mount else "Non monté"
                serial = (d.get('serial') or "S/N inconnu").strip()

                ligne_affichage = f"{nom} - {modele} ({type_disque}) [S/N: {serial}] - {taille} - {mount_str}"
                self.combo_disks.addItem(ligne_affichage, nom)
                count += 1

            if count == 0:
                self.combo_disks.addItem("Aucun disque détecté")
        except Exception:
            self.combo_disks.addItem("Erreur lors de la lecture des disques")

        # Préserver la sélection de l'utilisateur à travers les rafraîchissements
        idx = self.combo_disks.findData(disque_avant)
        if idx >= 0:
            self.combo_disks.setCurrentIndex(idx)
        self.maj_cible_formatage()

    def maj_cible_formatage(self):
        disque = self.extraire_chemin_disque()
        if disque:
            self.lbl_warning_format.setText(f"Cible sélectionnée : {disque}")
            self.lbl_warning_format.setStyleSheet("font-weight: bold; color: #e5c07b;")

    def extraire_chemin_disque(self):
        return self.combo_disks.currentData()

    def verifier_cible_destructive(self, disque):
        if device_contient_systeme(disque):
            QMessageBox.critical(
                self, "Opération interdite",
                f"{disque} contient le système actif ou le support de démarrage "
                "(clé Live),\nou KareDiag n'a pas pu vérifier le contraire.\n"
                "Cette opération destructrice est refusée."
            )
            return False
        return True

    def demonter_partitions(self, disque):
        """Démonte toutes les partitions et désactive le swap du disque cible.

        Renvoie la liste des erreurs (vide si tout est démonté proprement).
        """
        return en_arriere_plan(demonter_destination, disque, log_fn=self.lbl_warning_format.setText)

    # ==========================================
    # ZONE 7 : SUPPRESSION / FORMATAGE
    # ==========================================
    def supprimer_partitions(self):
        disque = self.extraire_chemin_disque()
        if not disque:
            QMessageBox.warning(self, "Erreur", "Veuillez sélectionner un disque valide.")
            return

        if not self.verifier_cible_destructive(disque):
            return

        confirmation = QMessageBox.question(
            self, "Confirmation critique",
            "Êtes-vous SÛR de vouloir supprimer TOUTES les partitions de ce disque ?\n\n"
            + description_peripherique(disque)
            + self.avertissement_test_smart(disque),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )
        if confirmation == QMessageBox.Yes:
            if not self.liberer_du_test_smart(disque):
                return
            erreurs = self.demonter_partitions(disque)
            if erreurs:
                QMessageBox.critical(
                    self, "Opération interdite",
                    "Impossible de démonter certaines partitions (en cours d'utilisation) :\n"
                    + "\n".join(erreurs) + "\n\nOpération annulée."
                )
                return
            try:
                self.lbl_warning_format.setText("Suppression en cours...")
                QApplication.processEvents()
                executer_commande(["udevadm", "settle"], capture_output=True, text=True, timeout=30)
                cmd = prefixe_privilege() + [
                    "bash", "-c", SCRIPT_EFFACER_SIGNATURES, "kare-effacer", disque
                ]
                result = executer_commande(cmd, capture_output=True, text=True)
                if result.returncode == 0:
                    self.charger_disques()
                    verif = executer_commande(
                        ["lsblk", "-rno", "NAME", disque], capture_output=True, text=True
                    )
                    reste = max(0, len(verif.stdout.splitlines()) - 1)
                    if reste == 0:
                        self.lbl_warning_format.setText("Disque vierge (aucune partition)")
                        self.lbl_warning_format.setStyleSheet("font-weight: bold; color: #98c379;")
                        QMessageBox.information(
                            self, "Succès", f"Partitions supprimées sur {disque}.\nDisque totalement vierge."
                        )
                    else:
                        self.lbl_warning_format.setText(
                            f"Attention : {reste} partition(s) encore détectée(s)"
                        )
                        self.lbl_warning_format.setStyleSheet("font-weight: bold; color: #e5c07b;")
                else:
                    self.lbl_warning_format.setText("Échec de la suppression")
                    self.lbl_warning_format.setStyleSheet("font-weight: bold; color: #e06c75;")
                    QMessageBox.critical(self, "Erreur", f"Échec :\n{result.stderr}")
            except Exception as e:
                QMessageBox.critical(self, "Erreur système", str(e))

    def lancer_formatage(self):
        disque = self.extraire_chemin_disque()
        if not disque:
            QMessageBox.warning(self, "Erreur", "Veuillez sélectionner un disque cible valide.")
            return

        if not self.verifier_cible_destructive(disque):
            return

        format_choisi = self.combo_format.currentText()
        if format_choisi not in LONGUEUR_NOM_DISQUE:
            return
        # Proposition différente pour chaque disque : fin du numéro de série.
        serie = re.search(r"\[S/N: ([^\]]*)\]", self.combo_disks.currentText())
        fin_serie = re.sub(r"[^A-Za-z0-9]", "", serie.group(1))[-4:] if serie else ""
        nom, accepte = QInputDialog.getText(
            self, "Nom du disque",
            "Comment voulez-vous appeler ce disque ?\n"
            "(un nom facile à reconnaître, par exemple SAUVETAGE)",
            QLineEdit.Normal, f"DISQUE-{fin_serie}" if fin_serie else "SAUVETAGE")
        if not accepte:
            return
        nom = nettoyer_nom_disque(nom, format_choisi)
        # ext4 retient un propriétaire : sans cela, le disque appartiendrait
        # à root et l'utilisateur ne pourrait rien y écrire.
        proprietaire = uid_proprietaire_original()
        if proprietaire is None:
            proprietaire = (os.getuid(), os.getgid())
        option_proprietaire = "-E root_owner=%d:%d" % proprietaire
        option_exfat = option_nom_exfat() if format_choisi == "exFAT" else "-L"
        reglages = {
            "ext4": {"outil": "mkfs.ext4", "paquet": "e2fsprogs", "type": "ext4",
                     "mkfs": f'mkfs.ext4 -F {option_proprietaire} -L {nom} "/dev/$part"'},
            "NTFS": {"outil": "mkfs.ntfs", "paquet": "ntfs-3g", "type": "ntfs",
                     "mkfs": f'mkfs.ntfs -f -L {nom} "/dev/$part"'},
            # Partition « données Microsoft », comme NTFS : c'est le type
            # qu'attendent Windows, macOS et l'iPhone pour un disque exFAT.
            "exFAT": {"outil": "mkfs.exfat", "paquet": "exfatprogs", "type": "ntfs",
                      "mkfs": f'mkfs.exfat {option_exfat} {nom} "/dev/$part"'},
            "FAT32": {"outil": "mkfs.fat", "paquet": "dosfstools", "type": "fat32",
                      "mkfs": f'mkfs.fat -F32 -n {nom} "/dev/$part"'},
        }
        reglage = reglages[format_choisi]

        if not shutil.which("parted"):
            QMessageBox.critical(
                self, "Outil manquant",
                "parted est introuvable sur ce système.\n"
                "Installez le paquet requis :\n\nsudo apt install parted"
            )
            return
        if not shutil.which(reglage["outil"]):
            QMessageBox.critical(
                self, "Outil manquant",
                f"{reglage['outil']} est introuvable sur ce système.\n"
                f"Installez le paquet requis :\n\nsudo apt install {reglage['paquet']}"
            )
            return

        confirmation = QMessageBox.question(
            self, "Confirmation de formatage",
            f"Voulez-vous vraiment formater ce disque en {format_choisi} ?\n\n"
            f"{description_peripherique(disque)}\n"
            f"Nouveau nom : {nom}\n\n"
            "Attention : tout le disque sera effacé, puis une table de partitions GPT\n"
            "et une partition unique recouvrant tout le disque seront créées."
            + self.avertissement_test_smart(disque),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )
        if confirmation == QMessageBox.Yes:
            if not self.liberer_du_test_smart(disque):
                return
            try:
                erreurs = self.demonter_partitions(disque)
                if erreurs:
                    QMessageBox.critical(
                        self, "Opération interdite",
                        "Impossible de démonter certaines partitions (en cours d'utilisation) :\n"
                        + "\n".join(erreurs) + "\n\nFormatage annulé."
                    )
                    return
                self.lbl_warning_format.setText("Formatage en cours...")
                self.lbl_warning_format.setStyleSheet("font-weight: bold; color: #e5c07b;")
                # Zone 14 : durée non prévisible, on affiche donc un message
                # informatif plutôt qu'un décompte.
                # Les tests SMART des autres disques gardent leur propre ligne.
                self.tests_smart.pop(disque, None)
                self.formatage_affiche = True
                self.ligne_operation.show()
                self.afficher_tests_smart()
                self.lbl_countdown_title.setText("Formatage :")
                self.lbl_countdown_val.setText(
                    f"en cours sur {disque} — durée non prévisible (jusqu'à ~30 min selon le disque)"
                )
                self.lbl_countdown_val.setStyleSheet("font-weight: bold; color: #e5c07b;")
                QApplication.processEvents()
                script = script_formatage(reglage["type"], reglage["mkfs"])
                result = executer_commande(
                    prefixe_privilege() + priorite_basse()
                    + ["bash", "-c", script, "kare-formater", disque],
                    capture_output=True, text=True, timeout=1800
                )
                if result.returncode == 0:
                    self.charger_disques()
                    part_info = ""
                    try:
                        verif = executer_commande(
                            ["lsblk", "-rno", "NAME", disque], capture_output=True, text=True
                        )
                        lignes = verif.stdout.splitlines()
                        if len(lignes) > 1:
                            part_info = f"\nPartition créée : /dev/{lignes[1].strip()}"
                    except Exception:
                        pass
                    self.lbl_warning_format.setText("Opérations terminées")
                    self.lbl_warning_format.setStyleSheet("font-weight: bold; color: #98c379;")
                    self.lbl_countdown_title.setText("Formatage :")
                    self.lbl_countdown_val.setText(f"terminé sur {disque} ✅")
                    self.lbl_countdown_val.setStyleSheet("font-weight: bold; color: #98c379;")
                    QMessageBox.information(
                        self, "Succès",
                        f"Formatage réussi en {format_choisi}.{part_info}"
                    )
                else:
                    self.lbl_warning_format.setText("Échec du formatage")
                    self.lbl_warning_format.setStyleSheet("font-weight: bold; color: #e06c75;")
                    self.lbl_countdown_title.setText("Formatage :")
                    self.lbl_countdown_val.setText(f"échoué sur {disque} ❌")
                    self.lbl_countdown_val.setStyleSheet("font-weight: bold; color: #e06c75;")
                    raison = result.stderr.strip() or result.stdout.strip() or "Raison inconnue"
                    if result.returncode == 3:
                        raison = "La partition n'a pas pu être détectée après le partitionnement."
                    QMessageBox.critical(self, "Erreur", f"Échec du formatage en {format_choisi} :\n{raison}")
            except Exception as e:
                self.lbl_warning_format.setText("Échec du formatage")
                self.lbl_warning_format.setStyleSheet("font-weight: bold; color: #e06c75;")
                self.lbl_countdown_title.setText("Formatage :")
                self.lbl_countdown_val.setText(f"échoué sur {disque} ❌")
                self.lbl_countdown_val.setStyleSheet("font-weight: bold; color: #e06c75;")
                QMessageBox.critical(self, "Erreur système", str(e))

    # ==========================================
    # ZONE 5 : SMART
    # ==========================================
    def verifier_smartctl(self):
        if shutil.which("smartctl"):
            return True
        QMessageBox.critical(
            self, "Outil manquant",
            "smartctl est introuvable sur ce système.\n"
            "Installez le paquet requis :\n\nsudo apt install smartmontools"
        )
        return False

    def executer_action_smart(self, action):
        disque = self.extraire_chemin_disque()
        if not disque:
            QMessageBox.warning(self, "Erreur", "Veuillez sélectionner un disque cible.")
            return
        if not self.verifier_smartctl():
            return

        try:
            if action == "read":
                res = en_arriere_plan(smartctl, ["-A"], disque)
                if erreur_smart(res):
                    QMessageBox.critical(self, "Erreur SMART", erreur_smart(res))
                    return
                self.ouvrir_fenetre_rapport(f"Lecture SMART - {disque}", res.stdout)
            elif action == "quick":
                self.lancer_test_smart(disque, "short", "test rapide", 2)
            elif action == "extended":
                self.lancer_test_smart(disque, "long", "test étendu", 120)
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Impossible d'exécuter la commande SMART :\n{e}")

    def extraire_duree_test(self, sortie_smartctl, valeur_defaut_minutes):
        correspondance = re.search(r"Please wait (\d+) minutes", sortie_smartctl)
        if correspondance:
            return int(correspondance.group(1))
        return valeur_defaut_minutes

    def lancer_test_smart(self, disque, option, type_test, duree_defaut):
        res = en_arriere_plan(smartctl, ["-t", option], disque)
        sortie = (res.stdout or "") + (res.stderr or "")
        if "has begun" in sortie:
            self.suivre_test_smart(
                disque, type_test, self.extraire_duree_test(sortie, duree_defaut))
            QMessageBox.information(
                self, "Test SMART lancé",
                f"{type_test.capitalize()} lancé sur {self.nom_disque(disque)}.\n\n"
                "Le test se déroule dans le disque : il continue même si vous "
                "fermez KareDiag. Suivi en Zone 14.")
        elif "without aborting current test" in sortie:
            # Test lancé plus tôt (ou avant un redémarrage de KareDiag) : on
            # garde son suivi, sans remettre son compteur à zéro.
            if self.tests_smart.get(disque, {}).get("etat") != "en_cours":
                self.suivre_test_smart(disque, "test SMART", None)
            QMessageBox.warning(
                self, "Test déjà en cours",
                f"Un test SMART est déjà en cours sur {self.nom_disque(disque)}.\n"
                "Attendez sa fin (Zone 14) ou arrêtez-le avec "
                "« Arrêter le test ».")
        else:
            QMessageBox.critical(
                self, "Erreur SMART",
                f"Le test n'a pas démarré sur {disque}.\n\n"
                + (erreur_smart(res) or sortie.strip()))

    def nom_disque(self, disque):
        """« /dev/sdb - WDC WD10EZEX [S/N: ...] » : le numéro de série
        distingue deux disques du même modèle."""
        idx = self.combo_disks.findData(disque)
        if idx < 0:
            return disque
        texte = self.combo_disks.itemText(idx)
        serie = re.search(r"\[S/N: [^\]]*\]", texte)
        return texte.split(" (")[0] + (f" {serie.group(0)}" if serie else "")

    def suivre_test_smart(self, disque, type_test, minutes):
        fin = None if minutes is None else time.monotonic() + minutes * 60
        self.tests_smart[disque] = {
            "nom": self.nom_disque(disque), "type": type_test, "fin": fin,
            "etat": "en_cours", "reste": None, "serie": None,
            "prochain_releve": time.monotonic() + (60 if minutes else 1),
        }
        self.timer_decompte.start(1000)
        self.afficher_tests_smart()

    def abandonner_test_smart(self, disque):
        """Arrête le test du disque ; renvoie un message d'erreur ou None."""
        try:
            res = en_arriere_plan(smartctl, ["-X"], disque)
        except Exception as e:
            return str(e)
        sortie = (res.stdout or "") + (res.stderr or "")
        if "aborted" not in sortie.lower():
            return erreur_smart(res) or sortie.strip()
        if disque in self.tests_smart:
            self.tests_smart[disque]["etat"] = "arrete"
            self.afficher_tests_smart()
        return None

    def avertissement_test_smart(self, disque):
        if not self.test_smart_en_cours(disque):
            return ""
        return ("\n\n⚠ Un test SMART est en cours sur ce disque : "
                "il sera arrêté avant de continuer.")

    def liberer_du_test_smart(self, disque):
        """Arrête le test SMART avant une opération destructrice. Renvoie
        faux (et prévient) s'il n'a pas pu être arrêté."""
        if not self.test_smart_en_cours(disque):
            return True
        erreur = self.abandonner_test_smart(disque)
        if erreur:
            QMessageBox.critical(
                self, "Opération annulée",
                f"Le test SMART de {disque} n'a pas pu être arrêté :\n{erreur}")
        return not erreur

    def test_smart_en_cours(self, disque):
        return self.tests_smart.get(disque, {}).get("etat") == "en_cours"

    def arreter_test_smart(self):
        disque = self.extraire_chemin_disque()
        if not disque:
            QMessageBox.warning(self, "Erreur", "Veuillez sélectionner un disque cible.")
            return
        if not self.verifier_smartctl():
            return
        nom = self.nom_disque(disque)
        reponse = QMessageBox.question(
            self, "Arrêter le test SMART",
            f"Arrêter le test SMART en cours sur :\n{nom} ?\n\n"
            "Sans danger pour le disque et ses données, mais le test devra "
            "être refait en entier.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if reponse != QMessageBox.Yes:
            return
        erreur = self.abandonner_test_smart(disque)
        if erreur:
            QMessageBox.critical(
                self, "Arrêt impossible",
                f"Le test n'a pas pu être arrêté sur {nom}.\n\n{erreur}")
            return
        QMessageBox.information(
            self, "Arrêt demandé", f"Plus aucun test SMART en cours sur {nom}.")

    def tic_decompte(self):
        self.afficher_tests_smart()
        en_cours = {d: t for d, t in self.tests_smart.items() if t["etat"] == "en_cours"}
        if not en_cours:
            self.timer_decompte.stop()
            return
        # L'état réel est demandé au disque une fois par minute, en fond. En
        # mode restreint, ce serait un mot de passe par minute : on s'en passe.
        if self.fil_smart is not None or not est_root():
            return
        maintenant = time.monotonic()
        for disque, test in en_cours.items():
            if maintenant >= test["prochain_releve"]:
                test["prochain_releve"] = maintenant + 60
                fil = FilDeFond(lambda d=disque: smartctl(
                    ["-j", "-i", "-c", "-l", "selftest"], d, timeout=10).stdout)
                self.fil_smart = fil
                self.releve_smart = test
                fil.finished.connect(self.releve_smart_termine)
                fil.start()
                return  # un seul disque à la fois

    def releve_smart_termine(self):
        fil, self.fil_smart = self.fil_smart, None
        test = self.releve_smart
        if fil is None or fil.erreur is not None or test["etat"] != "en_cours":
            return  # relevé impossible, ou test arrêté entre-temps
        releve = analyser_etat_autotest(fil.resultat)
        if releve["serie"]:
            if test["serie"] and test["serie"] != releve["serie"]:
                test["etat"] = "absent"
                self.afficher_tests_smart()
                return
            test["serie"] = releve["serie"]
        if releve["etat"] is not None:
            test["etat"] = releve["etat"]
            test["reste"] = releve["reste"]
        self.afficher_tests_smart()

    def afficher_tests_smart(self):
        maintenant = time.monotonic()
        lignes = []
        for disque in sorted(self.tests_smart):
            texte, couleur = texte_suivi_smart(self.tests_smart[disque], maintenant)
            lignes.append(f'<span style="color:{couleur}; font-weight:bold;">'
                          f'{escape(texte)}</span>')
        self.lbl_tests_smart.setText("<br>".join(lignes))
        self.lbl_tests_smart.setVisible(bool(lignes))
        self.ligne_operation.setVisible(self.formatage_affiche or not lignes)

    # ==========================================
    # ZONE 15 : OUVERTURE DE LA SURVEILLANCE
    # ==========================================
    def ouvrir_kcapteurs(self):
        self.fenetre_kcapteurs = KCapteursWindow(self)
        self.fenetre_kcapteurs.exec_()

    def afficher_rapport(self, type_rapport):
        disque = self.extraire_chemin_disque()
        if not disque:
            QMessageBox.warning(self, "Erreur", "Veuillez sélectionner un disque cible.")
            return
        if not self.verifier_smartctl():
            return

        try:
            res = en_arriere_plan(smartctl, ["-a"], disque)
            brut = res.stdout
            if erreur_smart(res):
                QMessageBox.critical(self, "Erreur SMART", erreur_smart(res))
                return

            if type_rapport == "general":
                titre = f"Rapport Général SMART - {disque}"
                contenu = brut

            elif type_rapport == "hdd":
                titre = f"Rapport Crucial HDD (IDs 5, 187, 188, 194, 197, 198) - {disque}"
                lignes_filtrees = [
                    "ID# ATTRIBUTE_NAME          FLAG     VALUE WORST THRESH TYPE      UPDATED  WHEN_FAILED RAW_VALUE",
                    "-" * 95
                ]
                for ligne in brut.splitlines():
                    if any(ligne.strip().startswith(x) for x in ["5 ", "197 ", "198 ", "187 ", "188 ", "194 ", "220 "]):
                        lignes_filtrees.append(ligne)
                contenu = "\n".join(lignes_filtrees) if len(lignes_filtrees) > 2 else "Aucun attribut HDD critique trouvé ou disque de type SSD."

            elif type_rapport == "ssd":
                titre = f"Rapport Crucial SSD (IDs 3, 5, 177, 231, 232, 233) - {disque}"
                lignes_filtrees = [
                    "ID# ATTRIBUTE_NAME          FLAG     VALUE WORST THRESH TYPE      UPDATED  WHEN_FAILED RAW_VALUE",
                    "-" * 95
                ]
                for ligne in brut.splitlines():
                    if any(ligne.strip().startswith(x) for x in ["5 ", "3 ", "177 ", "231 ", "232 ", "233 "]):
                        lignes_filtrees.append(ligne)
                contenu = "\n".join(lignes_filtrees) if len(lignes_filtrees) > 2 else "Attributs SSD spécifiques non trouvés dans le rapport brut."

            self.ouvrir_fenetre_rapport(titre, contenu)
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Erreur lors de la génération du rapport :\n{e}")

    def comprendre_rapport_smart(self):
        disque = self.extraire_chemin_disque()
        if not disque:
            QMessageBox.warning(self, "Erreur", "Veuillez sélectionner un disque cible.")
            return
        if not self.verifier_smartctl():
            return
        try:
            donnees, rapport = en_arriere_plan(lire_sante_smart, disque)
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Lecture SMART impossible :\n{e}")
            return
        if erreur_smart(rapport):
            QMessageBox.critical(self, "Erreur SMART", erreur_smart(rapport))
            return
        self.fenetre_comprendre = KComprendreSmartWindow(
            self, disque, donnees, rapport.stdout)
        self.fenetre_comprendre.exec_()

    # ==========================================
    # ZONE 6 : PARCAGE DES TÊTES
    # ==========================================
    def lire_reglage_parcage(self):
        disque = self.extraire_chemin_disque()
        if not disque:
            QMessageBox.warning(self, "Erreur", "Veuillez sélectionner un disque cible.")
            return

        try:
            cmd = prefixe_privilege() + ["hdparm", "-C", disque]
            res = executer_commande(cmd, capture_output=True, text=True)
            correspondance = re.search(r"drive state is:\s*(.+)", res.stdout)
            if res.returncode != 0 or not correspondance:
                self.txt_park_status.setText("État indisponible (SSD / NVMe / Non géré)")
                return
            etat = correspondance.group(1).strip().lower()
            libelles = {
                "active/idle": "Actif — têtes en vol",
                "standby": "En veille — têtes parquées",
                "sleeping": "En sommeil — têtes parquées",
                "unknown": "État inconnu (le disque ne répond pas)",
            }
            libelle = libelles.get(etat, etat)
            self.txt_park_status.setText(f"État du disque : {libelle}")
        except Exception:
            self.txt_park_status.setText("Erreur de lecture")

    def appliquer_reglage_parcage(self):
        disque = self.extraire_chemin_disque()
        if not disque:
            QMessageBox.warning(self, "Erreur", "Veuillez sélectionner un disque cible.")
            return

        choix = self.combo_park.currentText()

        # hdparm -S travaille en unités de 5 secondes
        if choix == "Jamais":
            valeur_s = "0"
        elif choix == "300 secondes":
            valeur_s = "60"
        else:
            valeur_s = "100"

        try:
            cmd = prefixe_privilege() + ["hdparm", "-S", valeur_s, disque]
            res = executer_commande(cmd, capture_output=True, text=True)

            if res.returncode == 0:
                self.txt_park_status.setText(f"Réglage appliqué : {choix}")
                QMessageBox.information(
                    self, "Succès",
                    f"Réglage de parcage ({choix}) appliqué avec succès sur {disque}."
                )
            else:
                self.txt_park_status.setText("Fonction non supportée (SSD / NVMe / Non géré)")
                QMessageBox.warning(
                    self, "Avertissement",
                    "Le disque cible (ex: SSD) ne prend pas en charge le minuteur de veille."
                )
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Impossible d'appliquer le réglage :\n{e}")

    # ==========================================
    # ZONES 3, 4, 8 et 9 : OUVERTURE DES FENÊTRES
    # ==========================================
    def ouvrir_kpv(self):
        self.fenetre_kpv = KPVWindow(self)
        self.fenetre_kpv.exec_()

    def ouvrir_krec(self):
        self.fenetre_krec = KRecuperationWindow(self, self.extraire_chemin_disque())
        self.fenetre_krec.exec_()

    def ouvrir_kclonage(self):
        self.fenetre_kclonage = KClonageWindow(self, self.extraire_chemin_disque())
        self.fenetre_kclonage.exec_()

    def ouvrir_ksauvetage(self):
        self.fenetre_ksauvetage = KSauvetageWindow(self, self.extraire_chemin_disque())
        self.fenetre_ksauvetage.exec_()

    def ouvrir_kguide(self):
        self.fenetre_kguide = KGuideRecuperationWindow(self)
        self.fenetre_kguide.exec_()

    def ouvrir_koutils_disques(self):
        self.fenetre_koutils_disques = KOutilsDisquesWindow(self, self.extraire_chemin_disque())
        self.fenetre_koutils_disques.exec_()

    def ouvrir_kaudit(self):
        self.fenetre_kaudit = KAuditWindow(self, self.extraire_chemin_disque())
        self.fenetre_kaudit.exec_()

    def ouvrir_kcomparaison(self):
        self.fenetre_kcomparaison = KAuditCompareWindow(self)
        self.fenetre_kcomparaison.exec_()

    def ouvrir_kmaj(self):
        self.fenetre_kmaj = KMAJWindow(self)
        self.fenetre_kmaj.exec_()

    def ouvrir_kjournal(self):
        self.fenetre_kjournal = KJournalWindow(self)
        self.fenetre_kjournal.exec_()

    def ouvrir_kalertes(self):
        self.fenetre_kalertes = KAlertesWindow(self)
        self.fenetre_kalertes.exec_()

    def ouvrir_fenetre_rapport(self, titre, texte):
        self.fenetre_rapport = RapportWindow(titre, texte)
        self.fenetre_rapport.exec_()


def icone_karediag(taille=64):
    """Icône KareDiag en pur code (aucun fichier binaire) : reproduction
    fidèle du SVG de conception oliveval17-max — écran de diagnostic sombre,
    bord cyan, « K », lignes grises et pastille verte d'état. Le dessin est
    vectoriel : net à toutes les tailles (barre des tâches, bureau...)."""
    def g(valeur):
        return int(round(valeur * (taille / 128)))

    pixmap = QPixmap(taille, taille)
    pixmap.fill(Qt.transparent)
    peintre = QPainter(pixmap)
    peintre.setRenderHint(QPainter.Antialiasing)

    fond = QPainterPath()
    fond.addRoundedRect(g(4), g(4), g(120), g(120), g(24), g(24))
    peintre.fillPath(fond, QColor("#181a1f"))
    peintre.setPen(QPen(QColor("#3e4451"), g(2)))
    peintre.drawPath(fond)

    ecran = QPainterPath()
    ecran.addRoundedRect(g(28), g(42), g(72), g(48), g(8), g(8))
    peintre.fillPath(ecran, QColor("#21252b"))
    peintre.setPen(QPen(QColor("#00bcd4"), g(3)))
    peintre.drawPath(ecran)

    peintre.setPen(Qt.NoPen)
    peintre.setBrush(QColor(0x00, 0xbc, 0xd4, 64))
    peintre.drawRoundedRect(g(36), g(72), g(56), g(10), g(5), g(5))

    peintre.setBrush(QColor("#3e4451"))
    peintre.drawRoundedRect(g(36), g(50), g(40), g(4), g(2), g(2))
    peintre.drawRoundedRect(g(36), g(60), g(28), g(4), g(2), g(2))

    police = QFont("Arial")
    police.setPixelSize(g(30))
    police.setBold(True)
    peintre.setFont(police)
    peintre.setPen(QPen(QColor("#00bcd4")))
    peintre.drawText(0, 0, g(116), g(72),
                     Qt.AlignHCenter | Qt.AlignBottom, "K")

    peintre.setPen(Qt.NoPen)
    peintre.setBrush(QColor("#98c379"))
    peintre.drawEllipse(QPoint(g(88), g(77)), g(5), g(5))

    peintre.end()
    return QIcon(pixmap)


def drapeau_francais(largeur=27, hauteur=18):
    """Petit drapeau tricolore dessiné pur code (bleu, blanc, rouge),
    coins arrondis et fin liseré sombre, afin d'être indépendant des
    polices emoji du système (les drapeaux emojis s'affichent souvent
    en lettres « FR » sous Linux)."""
    largeur, hauteur = int(largeur), int(hauteur)
    pixmap = QPixmap(largeur, hauteur)
    pixmap.fill(Qt.transparent)
    peintre = QPainter(pixmap)
    peintre.setRenderHint(QPainter.Antialiasing, True)
    chemin = QPainterPath()
    chemin.addRoundedRect(0.5, 0.5, largeur - 1, hauteur - 1, 3, 3)
    peintre.setClipPath(chemin)
    tiers = largeur // 3
    peintre.fillRect(0, 0, tiers, hauteur, QColor("#0055A4"))
    peintre.fillRect(tiers, 0, tiers, hauteur, QColor("#FFFFFF"))
    peintre.fillRect(2 * tiers, 0, largeur - 2 * tiers, hauteur,
                     QColor("#EF4135"))
    peintre.setPen(QPen(QColor("#3e4451"), 1))
    peintre.drawRoundedRect(1, 1, largeur - 2, hauteur - 2, 3, 3)
    peintre.end()
    return pixmap

CHEMIN_PAQUET = "/usr/share/karediag/karediag.py"
LANCEUR_PAQUET = "/usr/share/applications/karediag.desktop"


def lanceur_cree_par_karediag(chemin):
    """Vrai si ce .desktop a été écrit par KareDiag lui-même (pas par le
    paquet ni par l'utilisateur) : lui seul peut être retiré sans risque."""
    try:
        if os.path.islink(chemin):
            return False
        with open(chemin, encoding="utf-8") as f:
            contenu = f.read(4096)
    except (OSError, UnicodeDecodeError):
        return False
    return ("\nName=KareDiag\n" in contenu
            and re.search(r'^Exec=python3 ".*karediag\.py"$', contenu, re.MULTILINE) is not None)


def version_tuple(version):
    return tuple(int(x) for x in re.findall(r"\d+", version or ""))


def version_du_paquet(chemin=CHEMIN_PAQUET):
    """Version de KareDiag installée par le paquet, ou None."""
    try:
        with open(chemin, encoding="utf-8") as f:
            trouve = re.search(r'^VERSION_APPLICATION = "([^"]+)"', f.read(), re.MULTILINE)
        return trouve.group(1) if trouve else None
    except OSError:
        return None


def installer_lanceur_et_icone():
    """Installe l'icône KareDiag dans le thème hicolor et crée un lanceur
    « .desktop » utilisateur (~/.local/share/applications) afin que
    KareDiag apparaisse dans le menu avec son icône, comme un logiciel
    installé. KareDiag tournant généralement via pkexec, l'installation
    vise l'utilisateur d'origine (PKEXEC_UID) et non root : authentifié
    comme ses fichiers, changés en conséquence. Sans effet si un problème
    survient (l'application reste utilisable, l'icône est purement
    cosmétique)."""
    uid = os.geteuid()
    if uid == 0:
        try:
            uid = int(os.environ.get("PKEXEC_UID", ""))
        except ValueError:
            return
        base = os.path.expanduser("~")
        if base in ("", "/root"):
            return
    else:
        base = os.path.expanduser("~")
    app = QApplication.instance()
    if app is None:
        return
    try:
        pixmap = icone_karediag(128).pixmap(128, 128)
        if pixmap.isNull():
            return
        chemin_script = os.path.abspath(sys.argv[0])
        if os.path.exists(LANCEUR_PAQUET):
            # Paquet installé : son lanceur suffit. Un lanceur personnel le
            # masquerait dans le menu et pourrait relancer une ancienne copie.
            with en_tant_qu_utilisateur_original():
                ancien = os.path.join(base, ".local/share/applications/karediag.desktop")
                if lanceur_cree_par_karediag(ancien):
                    os.remove(ancien)
            return
        # Tout ce qui touche au dossier personnel se fait avec l'identité de
        # l'utilisateur : pas de lien symbolique piégé suivi en root, et les
        # fichiers et dossiers créés lui appartiennent d'emblée.
        with en_tant_qu_utilisateur_original():
            dossier_icone = os.path.join(
                base, ".local/share/icons/hicolor/128x128/apps")
            os.makedirs(dossier_icone, exist_ok=True)
            chemin_icone = os.path.join(dossier_icone, "karediag.png")
            pixmap.save(chemin_icone, "PNG")

            dossier_app = os.path.join(base, ".local/share/applications")
            os.makedirs(dossier_app, exist_ok=True)
            chemin_desktop = os.path.join(dossier_app, "karediag.desktop")
            with open(chemin_desktop, "w", encoding="utf-8") as f:
                f.write("[Desktop Entry]\n"
                        "Type=Application\n"
                        "Name=KareDiag\n"
                        "Comment=Maintenance et diagnostic système\n"
                        f"Exec=python3 \"{chemin_script}\"\n"
                        f"Icon={chemin_icone}\n"
                        "Terminal=false\n"
                        "Categories=System;Utility;\n")
    except Exception:
        return


if __name__ == "__main__":
    sys.excepthook = gerer_exception_non_geree
    try:
        # Authentification unique : une seule demande PolicyKit au lancement.
        # Si l'utilisateur refuse ou si l'élévation échoue, l'app continue
        # en mode restreint (Zones 3, 4, 8, 9 et 10 ouvertes sans privilèges).
        if os.geteuid() != 0:
            code = elever_application()
            if not elevation_refusee(code):
                sys.exit(code)

        app = QApplication(sys.argv)
        try:
            app.setWindowIcon(icone_karediag(128))
        except Exception:
            pass
        installer_lanceur_et_icone()
        boutons_francais = BoutonsEnFrancais(app)
        app.installTranslator(boutons_francais)
        window = KDiskApp()
        window.show()
        installee = version_du_paquet()
        if (installee and os.path.realpath(sys.argv[0]) != CHEMIN_PAQUET
                and version_tuple(installee) != version_tuple(VERSION_APPLICATION)):
            QMessageBox.warning(
                window, "Autre version installée",
                f"Vous lancez une copie de KareDiag {VERSION_APPLICATION} située dans :\n"
                f"{os.path.realpath(sys.argv[0])}\n\n"
                f"Le paquet installé est en version {installee}. Pour l'utiliser, lancez "
                "KareDiag depuis le menu, ou tapez « karediag » dans un terminal.")
        app.aboutToQuit.connect(FilDeFond.attendre_tous)
        sys.exit(app.exec_())
    except SystemExit:
        raise
    except Exception:
        err = traceback.format_exc()
        try:
            if QApplication.instance() is None:
                app = QApplication(sys.argv)
            QMessageBox.critical(None, "Erreur fatale KareDiag", err)
        except Exception:
            pass
        try:
            with en_tant_qu_utilisateur_original():
                with open(os.path.expanduser("~/karediag_erreur.txt"), "w") as f:
                    f.write(err)
        except Exception:
            pass
        sys.exit(1)
