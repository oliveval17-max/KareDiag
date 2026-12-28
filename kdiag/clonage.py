# KareDiag — Clonage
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
"""Clonage avec ddrescue (Zone 4) : progression, journal, reprise, bilan.

ddrescue sait reprendre là où il s'est arrêté, à condition de retrouver le
MÊME journal (« mapfile »). Le nom du journal est donc déterminé par la source
et la destination, et non par l'heure de lancement.
"""

import contextlib
import hashlib
import mmap
import os
import re
import stat
import subprocess
import tempfile

from kdiag.commun import taille_humaine
from kdiag.utilisateur import (
    HISTORY_DIR, en_tant_qu_utilisateur_original,
    rendre_dossier_historique_a_utilisateur
)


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


# Délai laissé à ddrescue pour vider son cache disque et enregistrer son
# journal après SIGTERM, avant l'arrêt forcé. Sur un disque USB lent, cette
# étape dure couramment 20 s : un délai trop court fait perdre la progression
# depuis le dernier enregistrement du journal.
DELAI_ARRET_DDRESCUE_MS = 60000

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
