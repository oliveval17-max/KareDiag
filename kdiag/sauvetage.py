# KareDiag — Récupération et sauvetage de documents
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
"""Recherche, copie et bilan des fichiers sauvés (Zones 3 et 17)."""

import contextlib
import errno
import os
import re
import shutil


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
