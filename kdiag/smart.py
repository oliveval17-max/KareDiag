# KareDiag — Santé des disques (SMART)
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
"""Lecture SMART et explication en clair (Zones 5 et 14).

Un test SMART tourne dans le disque lui-même : KareDiag ne fait que
l'interroger. Chaque disque a donc son propre suivi.
"""

import json
import re
import subprocess
from html import escape

from kdiag.commun import duree_lisible
from kdiag.securite import prefixe_privilege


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
