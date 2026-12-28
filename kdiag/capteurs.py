# KareDiag — Capteurs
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
"""Températures, ventilateurs, tensions, fréquences (Zone 15)."""

import ast
import glob
import os
import re
import shutil
import subprocess

from kdiag.commun import lire_entier_fichier, lire_texte_fichier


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
