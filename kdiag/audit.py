# KareDiag — Audit et alertes système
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
"""Audit de la machine, son historique, et tri des alertes (Zones 9, 10 et 13)."""

import glob
import json
import os
import re
import shutil
import subprocess
from datetime import datetime

from kdiag.securite import prefixe_privilege
from kdiag.smart import smartctl
from kdiag.utilisateur import (
    HISTORY_DIR, ecrire_json_atomique, en_tant_qu_utilisateur_original,
    rendre_dossier_historique_a_utilisateur
)


UNITS_FAUX_POSITIF_LIVE = ("casper", "live-boot", "live-tools", "livesys")
MOTIF_FAUX_POSITIF_LIVE = re.compile(
    r"\b(casper|live-boot|live-tools|livesys)\b", re.IGNORECASE)
MOTIF_BENIN_NOYAU = re.compile(
    r"\bnvme\d+\s*:.*shutdown timeout set to \d+ seconds", re.IGNORECASE)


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


HISTORY_FILE = os.path.join(HISTORY_DIR, "audit_history.json")


def audit_run_cmd(command, timeout=10):
    try:
        res = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
        return res.returncode == 0, res.stdout, res.stderr
    except Exception as e:
        return False, "", str(e)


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


def audit_mettre_de_cote_historique():
    """Renomme un historique illisible pour le conserver au lieu de l'écraser."""
    horodatage = datetime.now().strftime("%Y%m%d_%H%M%S")
    try:
        with en_tant_qu_utilisateur_original():
            os.replace(HISTORY_FILE, f"{HISTORY_FILE}.corrompu-{horodatage}")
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
