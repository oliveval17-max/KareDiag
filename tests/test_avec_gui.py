#!/usr/bin/env python3
"""Tests de réactivité de l'interface (PyQt5 requis, aucun matériel touché).

Un « battement » de 20 ms tourne dans le fil de l'interface : le plus long
silence mesuré est la durée pendant laquelle la fenêtre était figée.
Lancés par la CI ; à la main : python3 tests/test_avec_gui.py
"""

import contextlib
import importlib
import json
import os
import pkgutil
import pwd
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from PyQt5.QtCore import QObject, QProcess, QTimer, Qt, QThread
    from PyQt5.QtTest import QTest
    from PyQt5.QtWidgets import (QApplication, QDialog, QInputDialog, QMessageBox,
                                 QPushButton, QWidget)
except ImportError:
    # Une erreur, pas un succès : sinon la CI serait verte sans rien tester.
    sys.exit(f"PyQt5 absent de {sys.executable} : AUCUN test d'interface exécuté.")

import karediag as kd  # noqa: E402

import kdiag  # noqa: E402
from kdiag import destinations, disques, sauvetage, securite, smart  # noqa: E402

MODULES = [kd] + [importlib.import_module("kdiag." + m.name)
                  for m in pkgutil.iter_modules(kdiag.__path__)]


@contextlib.contextmanager
def simuler(nom, valeur=mock.DEFAULT, **options):
    """Remplace une fonction de KareDiag dans TOUS ses modules : ne la
    remplacer que dans karediag.py laisserait les autres appeler la vraie."""
    if valeur is mock.DEFAULT:
        valeur = mock.MagicMock(**options)
    cibles = [m for m in MODULES if hasattr(m, nom)]
    if not cibles:
        raise AttributeError(nom)
    with contextlib.ExitStack() as pile:
        for module in cibles:
            pile.enter_context(mock.patch.object(module, nom, valeur))
        yield valeur


app = QApplication.instance() or QApplication([])
GEL_MAX = 0.4
# Aucun test ne doit attendre une saisie : nom de disque accepté tel quel.
QInputDialog.getText = staticmethod(lambda *a: (a[4] if len(a) > 4 else "", True))


class Battement(QObject):
    def __enter__(self):
        self.dernier = time.monotonic()
        self.silence = 0.0
        self.minuteur = QTimer()
        self.minuteur.timeout.connect(self.battre)
        self.minuteur.start(20)
        return self

    def battre(self):
        maintenant = time.monotonic()
        self.silence = max(self.silence, maintenant - self.dernier)
        self.dernier = maintenant

    def __exit__(self, *_):
        self.battre()
        self.minuteur.stop()


def attendre(condition, delai=10):
    fin = time.monotonic() + delai
    while not condition() and time.monotonic() < fin:
        app.processEvents()
        time.sleep(0.005)
    return condition()


class TestArrierePlan(unittest.TestCase):
    def test_commande_longue_ne_fige_pas(self):
        with Battement() as b:
            r = kd.executer_commande(["sh", "-c", "sleep 1.5; echo ok"],
                                     capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (0, "ok\n"))
        self.assertLess(b.silence, GEL_MAX)

    def test_erreurs_transmises(self):
        # PermissionError si un dossier du PATH est illisible (test sans root).
        with self.assertRaises((FileNotFoundError, PermissionError)):
            kd.executer_commande(["commande-inexistante-kd"])
        with self.assertRaises(subprocess.TimeoutExpired):
            kd.executer_commande(["sleep", "5"], timeout=0.2)
        self.assertIsNone(QApplication.overrideCursor())

    def test_clic_et_fermeture_ignores_puis_retablis(self):
        fenetre = QWidget()
        bouton = QPushButton("x", fenetre)
        clics = []
        bouton.clicked.connect(lambda: clics.append(1))
        fenetre.show()
        QTimer.singleShot(150, lambda: QTest.mouseClick(bouton, Qt.LeftButton))
        QTimer.singleShot(200, fenetre.close)
        kd.executer_commande(["sleep", "0.6"])
        self.assertEqual(clics, [])
        self.assertTrue(fenetre.isVisible())
        QTest.mouseClick(bouton, Qt.LeftButton)
        self.assertEqual(clics, [1])
        fenetre.close()
        self.assertFalse(fenetre.isVisible())

    def test_boite_ouverte_pendant_l_attente_reste_utilisable(self):
        fermee = []

        def ouvrir():
            boite = QMessageBox()
            bouton = boite.addButton(QMessageBox.Ok)
            QTimer.singleShot(100, lambda: QTest.mouseClick(bouton, Qt.LeftButton))
            QTimer.singleShot(1500, lambda: boite.done(0))  # secours si bloquée
            boite.exec_()
            fermee.append(boite.clickedButton() is bouton)

        QTimer.singleShot(50, ouvrir)
        kd.executer_commande(["sleep", "0.8"])
        self.assertTrue(attendre(lambda: fermee, 3))
        self.assertEqual(fermee, [True])

    def test_messages_affiches_dans_le_fil_de_l_interface(self):
        recus = []

        def travail(log_fn):
            for i in range(5):
                log_fn(i)

        kd.en_arriere_plan(travail, log_fn=lambda m: recus.append(
            (m, QThread.currentThread() == app.thread())))
        self.assertEqual(recus, [(i, True) for i in range(5)])


def attribut(numero, nom, brut, valeur=100, seuil=10, echec=""):
    return {"id": numero, "name": nom, "value": valeur, "worst": valeur, "thresh": seuil,
            "when_failed": echec, "raw": {"value": 0, "string": str(brut)}}


def disque_sata(*attributs, passe=True, heures=12000, temperature=35, rotation=7200):
    return {"model_name": "TOSHIBA HDWD110", "serial_number": "92SZ1D4NS",
            "rotation_rate": rotation, "smart_status": {"passed": passe},
            "power_on_time": {"hours": heures}, "temperature": {"current": temperature},
            "ata_smart_data": {"self_test": {"status": {"value": 0}}},
            "ata_smart_attributes": {"table": [
                attribut(1, "Raw_Read_Error_Rate", 123456789),  # Seagate : sans gravité
                attribut(5, "Reallocated_Sector_Ct", 0),
                attribut(9, "Power_On_Hours", heures),
                attribut(188, "Command_Timeout", "0 0 0"),
                attribut(194, "Temperature_Celsius", f"{temperature} (Min/Max 20/45)"),
                attribut(197, "Current_Pending_Sector", 0),
                attribut(198, "Offline_Uncorrectable", 0),
                attribut(199, "UDMA_CRC_Error_Count", 0),
            ] + list(attributs)}}


def nvme(**champs):
    journal = {"critical_warning": 0, "temperature": 40, "available_spare": 100,
               "available_spare_threshold": 10, "percentage_used": 3, "media_errors": 0,
               "num_err_log_entries": 57, "unsafe_shutdowns": 12}
    journal.update(champs)
    return {"model_name": "Samsung SSD 980", "serial_number": "S64DNX0R123456",
            "smart_status": {"passed": True}, "nvme_smart_health_information_log": journal}


class TestComprendreSmart(unittest.TestCase):
    """Zone 5, « Comprendre ce rapport » : ne jamais rassurer à tort."""

    def verdict(self, donnees):
        return kd.analyser_sante_smart(donnees)["verdict"]

    def remplacer(self, donnees, numero, brut, **reste):
        table = donnees["ata_smart_attributes"]["table"]
        for i, a in enumerate(table):
            if a["id"] == numero:
                table[i] = attribut(numero, a["name"], brut, **reste)
        return donnees

    def test_disque_sans_alerte_jamais_dit_bon(self):
        analyse = kd.analyser_sante_smart(disque_sata())
        self.assertEqual(analyse["verdict"], "blanc")
        titre, conseil = kd.VERDICTS_SMART["blanc"][1:]
        self.assertNotIn("BON", titre + conseil)
        self.assertIn("ne garantit PAS", conseil)

    def test_verdict_passed_mais_secteurs_abimes(self):
        """Le cas qui trompait l'ancien « Rapport rédigé »."""
        for numero, brut in ((5, 12), (197, 3), (198, 1), (187, 2), (196, 4)):
            donnees = disque_sata(attribut(187, "Reported_Uncorrect", 0),
                                  attribut(196, "Reallocated_Event_Count", 0))
            self.remplacer(donnees, numero, brut)
            analyse = kd.analyser_sante_smart(donnees)
            self.assertEqual(analyse["verdict"], "rouge", numero)
            self.assertEqual(analyse["lignes"][0][3], "rouge")  # le plus grave en tête
            self.assertIn(str(brut), " ".join(analyse["raisons"]))

    def test_vrai_disque_use_d_un_testeur(self):
        """Rapport réel envoyé par un testeur : la 8.8.9 disait « BON »."""
        chemin = os.path.join(os.path.dirname(__file__), "donnees", "smart_hdd_use_testeur.txt")
        table = []
        with open(chemin, encoding="utf-8") as f:
            for ligne in f:
                champs = ligne.split()
                if len(champs) >= 10 and champs[0].isdigit():
                    echec = "" if champs[8] == "-" else champs[8]
                    table.append(attribut(int(champs[0]), champs[1], " ".join(champs[9:]),
                                          valeur=int(champs[3]), seuil=int(champs[5]),
                                          echec=echec))
        self.assertEqual(len(table), 20)
        donnees = {"smart_status": {"passed": True}, "rotation_rate": 7200,
                   "power_on_time": {"hours": 33597}, "temperature": {"current": 25},
                   "ata_smart_attributes": {"table": table}}
        analyse = kd.analyser_sante_smart(donnees)
        self.assertEqual(analyse["verdict"], "rouge")
        raisons = " ".join(analyse["raisons"])
        for attendu in ("111", "70", "64", "chauffé", "638774"):
            self.assertIn(attendu, raisons)
        self.assertNotIn("passé sous le seuil", raisons)
        niveaux = {nom: niveau for nom, _, _, niveau in analyse["lignes"]}
        self.assertEqual(niveaux["Parcages des têtes (n°193)"], "orange")
        self.assertIsNone(niveaux["Erreurs de lecture brutes (n°1)"])  # Seagate : sans gravité

    def test_parcages_normaux_sans_alerte(self):
        donnees = disque_sata(attribut(193, "Load_Cycle_Count", 15000, valeur=95, seuil=0))
        self.assertEqual(self.verdict(donnees), "blanc")

    def test_pastille_toujours_pleine(self):
        for verdict in ("rouge", "orange", "blanc"):
            titre = kd.titre_verdict_affiche(kd.VERDICTS_SMART[verdict][1])
            self.assertTrue(titre.startswith("● "), titre)
        inconnu = kd.VERDICTS_SMART["inconnu"][1]
        self.assertEqual(kd.titre_verdict_affiche(inconnu), inconnu)

    def test_cas_rouges(self):
        self.assertEqual(self.verdict(disque_sata(passe=False)), "rouge")
        donnees = disque_sata()
        donnees["ata_smart_data"]["self_test"]["status"]["value"] = 0x79
        self.assertEqual(self.verdict(donnees), "rouge")
        for echec in ("now", "FAILING_NOW"):
            donnees = self.remplacer(disque_sata(), 1, 0, valeur=5, seuil=6, echec=echec)
            self.assertEqual(self.verdict(donnees), "rouge")

    def test_cas_orange(self):
        self.assertEqual(self.verdict(self.remplacer(disque_sata(), 199, 40)), "orange")
        self.assertEqual(self.verdict(disque_sata(temperature=58)), "orange")
        self.assertEqual(self.verdict(disque_sata(heures=45000)), "orange")
        self.assertEqual(self.verdict(disque_sata(attribut(177, "Wear_Leveling_Count", 900,
                                                          valeur=8, seuil=0), rotation=0)),
                         "orange")
        donnees = self.remplacer(disque_sata(), 1, 0, valeur=50, seuil=6, echec="past")
        self.assertEqual(self.verdict(donnees), "orange")
        # Un SSD tiède n'est pas une alerte.
        self.assertEqual(self.verdict(disque_sata(temperature=58, rotation=0)), "blanc")

    def test_nvme(self):
        self.assertEqual(self.verdict(nvme()), "blanc")  # 57 entrées de journal : normal
        self.assertEqual(self.verdict(nvme(media_errors=2)), "rouge")
        self.assertEqual(self.verdict(nvme(critical_warning=4)), "rouge")
        self.assertEqual(self.verdict(nvme(available_spare=5)), "rouge")
        self.assertEqual(self.verdict(nvme(percentage_used=104)), "rouge")
        self.assertEqual(self.verdict(nvme(percentage_used=93)), "orange")

    def test_rien_a_lire(self):
        self.assertEqual(self.verdict({}), "inconnu")
        self.assertEqual(self.verdict({"model_name": "Clé USB"}), "inconnu")

    def test_lexique_en_clair(self):
        html = kd.html_comprendre_smart(kd.analyser_sante_smart(
            self.remplacer(disque_sata(attribut(240, "Head_Flying_Hours", 9)), 197, 3)))
        for attendu in ("Secteurs en attente", "Zones que le disque n", "Pourquoi ce verdict",
                        "Attribut du fabricant (Head_Flying_Hours)"):
            self.assertIn(attendu, html)

    def test_numero_de_serie_masque_pour_l_ia(self):
        rapport = ("Device Model:     TOSHIBA HDWD110\nSerial Number:    92SZ1D4NS\n"
                   "LU WWN Device Id: 5 000039 fc5e9d75d\nSN rappelé : 92SZ1D4NS\n"
                   "Namespace 1 IEEE EUI-64: 002538 b311b0e4d5\n")
        texte = kd.texte_pour_ia(rapport, {"serial_number": "92SZ1D4NS"})
        for secret in ("92SZ1D4NS", "fc5e9d75d", "b311b0e4d5"):
            self.assertNotIn(secret, texte)
        self.assertIn("TOSHIBA HDWD110", texte)
        self.assertTrue(texte.startswith(smart.CONSIGNE_IA))
        self.assertIn("Ne me rassure pas", texte)

    def test_fenetre_et_bouton(self):
        rapport = "Device Model: TOSHIBA\nSerial Number:    92SZ1D4NS\n"
        donnees = self.remplacer(disque_sata(), 5, 12)

        def faux_run(args, **kw):
            sortie = json.dumps(donnees) if "-j" in args else rapport
            return subprocess.CompletedProcess(args, 4, sortie, "")

        f = kd.KDiskApp()
        f.combo_disks.clear()
        f.combo_disks.addItem("/dev/kdA - TOSHIBA", "/dev/kdA")
        self.assertEqual(f.btn_rep_redige.text(), "Comprendre ce rapport")
        with mock.patch.object(kd.subprocess, "run", faux_run), \
                mock.patch.object(kd.shutil, "which", lambda n: "/bin/" + n), \
                mock.patch.object(kd.KComprendreSmartWindow, "exec_"), \
                mock.patch.object(QMessageBox, "critical") as critique:
            f.comprendre_rapport_smart()
        self.assertEqual(critique.call_count, 0)
        fenetre = f.fenetre_comprendre
        self.assertIn("Arrêtez", fenetre.lbl_verdict.text())
        self.assertTrue(fenetre.lbl_verdict.text().startswith("● "))
        with mock.patch.object(QMessageBox, "information"):
            fenetre.copier_pour_ia()
        copie = QApplication.clipboard().text()
        self.assertIn("Device Model: TOSHIBA", copie)
        self.assertNotIn("92SZ1D4NS", copie)
        fenetre.close()
        f.close()


class TestBilanPhotoRec(unittest.TestCase):
    """Fin de PhotoRec : rassurer sans faire trier."""

    def test_bilan_par_famille(self):
        with tempfile.TemporaryDirectory() as d:
            ancien = os.path.join(d, "recup.1")
            nouveau = os.path.join(d, "recup.2")
            for dossier, noms in ((ancien, ["f1.jpg"]),
                                  (nouveau, ["f2.JPG", "f3.png", "f4.pdf", "f5.mp4",
                                             "f6.xyz", "f7", "report.xml"])):
                os.makedirs(dossier)
                for nom in noms:
                    open(os.path.join(dossier, nom), "w").close()
            bilan = kd.bilan_recuperation([nouveau])
            self.assertEqual((bilan["photos"], bilan["documents"], bilan["vidéos"],
                              bilan["autres"], bilan["musiques"]), (2, 1, 1, 2, 0))
            self.assertEqual(kd.texte_bilan_recuperation(bilan),
                             "2 photos • 1 vidéo • 1 document • 2 autres")
            self.assertEqual(kd.texte_bilan_recuperation({"photos": 2104}), "2 104 photos")

            # Fenêtre : seuls les dossiers créés par CETTE récupération comptent.
            f = kd.KRecuperationWindow()
            f.txt_dest.setText(d)
            f.dossier_photorec = d
            f.dossiers_avant = {ancien}
            vus = []

            def exec_boite(boite):
                vus.append(boite.text())
                return 0

            with mock.patch.object(QMessageBox, "exec_", exec_boite), \
                    simuler("rendre_proprietaire"):
                f.operation_terminee("PhotoRec", 0, QProcess.NormalExit)
                f.arret_demande = True
                f.operation_terminee("PhotoRec", 0, QProcess.CrashExit)
                f.dossiers_avant = {ancien, nouveau}
                f.arret_demande = False
                f.operation_terminee("PhotoRec", 0, QProcess.NormalExit)
            self.assertIn("6 fichier(s) récupéré(s), dans", vus[0])
            self.assertIn("2 photos", vus[0])
            self.assertIn("à l'abri", vus[0])
            self.assertIn("avant l'arrêt", vus[1])
            self.assertIn("aucun fichier", vus[2])
            f.close()

    def test_ouvrir_dossier_jamais_en_root(self):
        lances = []
        with mock.patch.object(kd.shutil, "which", lambda n: "/bin/" + n), \
                simuler("est_root", lambda: True), \
                simuler("uid_proprietaire_original", lambda: (1000, 1000)), \
                simuler("nom_utilisateur_original", lambda: "olivier"), \
                mock.patch.object(pwd, "getpwuid",
                                  lambda u: mock.Mock(pw_dir="/home/olivier")), \
                mock.patch.object(kd.subprocess, "Popen",
                                  lambda c, **k: lances.append(c)):
            self.assertTrue(kd.ouvrir_dossier_utilisateur("/media/x/Recup"))
            self.assertEqual(lances[0][:4], ["runuser", "-u", "olivier", "--"])
            self.assertEqual(lances[0][-2:], ["xdg-open", "/media/x/Recup"])
            self.assertIn("XDG_RUNTIME_DIR=/run/user/1000", lances[0])
        with simuler("est_root", lambda: True), \
                simuler("uid_proprietaire_original", lambda: None):
            self.assertFalse(kd.ouvrir_dossier_utilisateur("/x"))


class TestFormatsZone17(unittest.TestCase):
    def test_rien_coche_et_tout_cocher(self):
        f = kd.KSauvetageWindow()
        cases = f.chk_familles.values()
        self.assertFalse(any(c.isChecked() for c in cases))  # le choix reste à l'utilisateur
        QTest.mouseClick(f.btn_tout_cocher, Qt.LeftButton)
        self.assertTrue(all(c.isChecked() for c in cases))
        self.assertEqual(f.btn_tout_cocher.text(), "Tout décocher")
        f.chk_familles["Audio"].setChecked(False)
        self.assertEqual(f.btn_tout_cocher.text(), "Tout cocher")
        QTest.mouseClick(f.btn_tout_cocher, Qt.LeftButton)
        self.assertTrue(all(c.isChecked() for c in cases))
        QTest.mouseClick(f.btn_tout_cocher, Qt.LeftButton)
        self.assertFalse(any(c.isChecked() for c in cases))
        f.close()


class TestLanceur(unittest.TestCase):
    def test_lanceur_ecrit_par_karediag(self):
        with tempfile.TemporaryDirectory() as d:
            def ecrire(nom, texte):
                chemin = os.path.join(d, nom)
                with open(chemin, "w", encoding="utf-8") as f:
                    f.write(texte)
                return chemin
            ancien = ecrire("a", '[Desktop Entry]\nName=KareDiag\n'
                                 'Exec=python3 "/home/x/KareDiag-test/karediag.py"\n')
            perso = ecrire("b", "[Desktop Entry]\nName=KareDiag\nExec=/opt/karediag\n")
            lien = os.path.join(d, "c")
            os.symlink(ancien, lien)
            self.assertTrue(kd.lanceur_cree_par_karediag(ancien))
            self.assertFalse(kd.lanceur_cree_par_karediag(perso))
            self.assertFalse(kd.lanceur_cree_par_karediag(lien))
            self.assertFalse(kd.lanceur_cree_par_karediag(os.path.join(d, "absent")))
            source = ecrire("k.py", 'x = 1\nVERSION_APPLICATION = "8.8.10"\n')
            self.assertEqual(kd.version_du_paquet(source), "8.8.10")
            self.assertIsNone(kd.version_du_paquet(os.path.join(d, "absent")))
        self.assertLess(kd.version_tuple("8.8.9"), kd.version_tuple("8.8.10"))


class TestZones(unittest.TestCase):
    def test_formatage_et_suppression_sans_gel(self):
        fenetre = kd.KDiskApp()
        fenetre.combo_disks.clear()
        fenetre.combo_disks.addItem("factice", "/dev/kd-factice")
        fenetre.show()
        vrai_run = subprocess.run
        lancees = []

        def faux_run(args, **kw):
            lancees.append(args)
            if "bash" in args:  # jamais de vraie commande destructive
                return vrai_run(["sleep", "1.5"], **kw)
            return vrai_run(["true"], **kw)

        with mock.patch.object(kd.subprocess, "run", faux_run), \
                simuler("device_contient_systeme", lambda d: False), \
                mock.patch.object(kd.shutil, "which", lambda n: "/bin/" + n), \
                mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), \
                mock.patch.object(QMessageBox, "information") as info, \
                mock.patch.object(QMessageBox, "critical") as critique:
            for action in (fenetre.lancer_formatage, fenetre.supprimer_partitions):
                fenetre.combo_disks.clear()
                fenetre.combo_disks.addItem("factice", "/dev/kd-factice")
                with Battement() as b:
                    action()
                self.assertLess(b.silence, GEL_MAX)
        self.assertEqual(critique.call_count, 0, critique.call_args)
        self.assertEqual(info.call_count, 2)
        self.assertEqual(sum("bash" in a for a in lancees), 2)
        fenetre.close()

    def test_deux_tests_smart_suivis_separement(self):
        def etat(valeur, serie):
            return json.dumps({"serial_number": serie, "ata_smart_data":
                               {"self_test": {"status": {"value": valeur}}}})

        commandes = []
        etats = {"/dev/kdA": etat(0xF7, "A"), "/dev/kdB": etat(0xF2, "B")}
        refus = []

        def faux_run(args, **kw):
            commandes.append(args)
            disque = args[-1]
            if "-X" in args:
                sortie = "Self-testing aborted!"
            elif "-j" in args:
                sortie = etats[disque]
            elif disque in refus:
                sortie = ("Can't start self-test without aborting current test "
                          "(70% remaining),\nadd '-t force' option to override")
            else:
                minutes = 300 if disque == "/dev/kdA" else 90
                sortie = f"Testing has begun.\nPlease wait {minutes} minutes for test"
            return subprocess.CompletedProcess(args, 0, sortie, "")

        f = kd.KDiskApp()
        f.combo_disks.clear()
        f.combo_disks.addItem("/dev/kdA - WDC Bleu (HDD SATA) [S/N: A]", "/dev/kdA")
        f.combo_disks.addItem("/dev/kdB - Seagate (HDD SATA) [S/N: B]", "/dev/kdB")
        f.show()

        def lignes():
            return f.lbl_tests_smart.text().split("<br>")

        with mock.patch.object(kd.subprocess, "run", faux_run), \
                simuler("est_root", lambda: True), \
                mock.patch.object(kd.shutil, "which", lambda n: "/bin/" + n), \
                mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), \
                mock.patch.object(QMessageBox, "information"), \
                mock.patch.object(QMessageBox, "warning") as alerte, \
                mock.patch.object(QMessageBox, "critical") as critique:
            f.combo_disks.setCurrentIndex(0)
            f.executer_action_smart("extended")
            f.combo_disks.setCurrentIndex(1)
            f.executer_action_smart("extended")
            self.assertEqual(len(lignes()), 2)
            self.assertIn("WDC Bleu", lignes()[0])
            self.assertIn("environ 4 h 59", lignes()[0])
            self.assertIn("Seagate", lignes()[1])
            self.assertIn("environ 1 h 29", lignes()[1])

            # Relancer un test déjà en cours ne remet pas son compteur à zéro.
            fin = f.tests_smart["/dev/kdB"]["fin"]
            refus.append("/dev/kdB")
            f.executer_action_smart("extended")
            self.assertEqual(alerte.call_count, 1)
            self.assertEqual(f.tests_smart["/dev/kdB"]["fin"], fin)

            # État réel demandé aux disques.
            for test in f.tests_smart.values():
                test["prochain_releve"] = 0
            self.assertTrue(attendre(
                lambda: "70 %" in lignes()[0] and "20 %" in lignes()[1]))

            # Arrêt : seulement le disque sélectionné.
            f.arreter_test_smart()
            self.assertIn(["smartctl", "-X", "/dev/kdB"], commandes)
            self.assertIn("arrêté", lignes()[1])
            self.assertEqual(f.tests_smart["/dev/kdA"]["etat"], "en_cours")

            # Fin réelle, avant la durée annoncée.
            etats["/dev/kdA"] = etat(0x00, "A")
            f.tests_smart["/dev/kdA"]["prochain_releve"] = 0
            self.assertTrue(attendre(lambda: "sans erreur" in lignes()[0]))
            self.assertTrue(attendre(lambda: not f.timer_decompte.isActive(), 3))
            self.assertEqual(critique.call_count, 0)
        f.close()

    def test_adaptateur_usb_inconnu(self):
        """Realtek RTL9201 : smartctl exige « -d sat » (cas réel)."""
        REFUS = ("smartctl 7.4\n/dev/kdA: Unknown USB bridge [0x0bda:0x9201 (0x22e0)]\n"
                 "Please specify device type with the -d option.\n")
        commandes = []
        types_ok = {"sat"}

        def faux_run(args, **kw):
            commandes.append(args)
            if "-d" not in args:
                return subprocess.CompletedProcess(args, 1, REFUS, "")
            if args[args.index("-d") + 1] not in types_ok:
                return subprocess.CompletedProcess(args, 2, "INQUIRY failed", "")
            sortie = "Serial Number:    X123\n"
            if "-t" in args:
                sortie = "Testing has begun.\nPlease wait 120 minutes for test"
            elif "-X" in args:
                sortie = "Self-testing aborted!"
            return subprocess.CompletedProcess(args, 0, sortie, "")

        f = kd.KDiskApp()
        f.combo_disks.clear()
        f.combo_disks.addItem("/dev/kdA - TOSHIBA HDWD110 (HDD SATA) [S/N: X123] - 1T", "/dev/kdA")
        with mock.patch.object(kd.subprocess, "run", faux_run), \
                simuler("est_root", lambda: True), \
                mock.patch.object(kd.shutil, "which", lambda n: "/bin/" + n), \
                mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes) as question, \
                mock.patch.object(QMessageBox, "information"), \
                mock.patch.object(QMessageBox, "critical") as critique:
            f.executer_action_smart("extended")
            self.assertIn(["smartctl", "-d", "sat", "-t", "long", "/dev/kdA"], commandes)
            self.assertIn("TOSHIBA HDWD110 [S/N: X123]", f.lbl_tests_smart.text())
            f.arreter_test_smart()
            self.assertIn(["smartctl", "-d", "sat", "-X", "/dev/kdA"], commandes)
            self.assertEqual(critique.call_count, 0)

            # Formater un disque en test : prévenir, puis arrêter le test.
            f.executer_action_smart("extended")
            commandes.clear()
            question.return_value = QMessageBox.No
            with simuler("device_contient_systeme", lambda d: False):
                f.lancer_formatage()
            self.assertIn("Un test SMART est en cours", question.call_args[0][2])
            # « Non » ne touche à rien (lsblk ne fait que lire).
            self.assertEqual([c for c in commandes if c[0] != "lsblk"], [])
            self.assertTrue(f.liberer_du_test_smart("/dev/kdA"))
            self.assertFalse(f.test_smart_en_cours("/dev/kdA"))

            # Aucun type ne convient : jamais de faux « test lancé ».
            types_ok.clear()
            f.tests_smart.clear()
            f.executer_action_smart("extended")
            self.assertEqual(f.tests_smart, {})
            self.assertIn("n'est pas reconnu", critique.call_args[0][2])
            f.afficher_rapport("hdd")
            self.assertEqual(critique.call_count, 2)
        f.close()

    def test_boutons_en_francais(self):
        traducteur = kd.BoutonsEnFrancais(app)
        app.installTranslator(traducteur)
        try:
            boite = QMessageBox()
            boite.setStandardButtons(QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel)
            textes = [boite.button(b).text().replace("&", "")
                      for b in (QMessageBox.Yes, QMessageBox.No, QMessageBox.Cancel)]
            self.assertEqual(textes, ["Oui", "Non", "Annuler"])
            boite.setStandardButtons(QMessageBox.Ok)
            self.assertEqual(boite.button(QMessageBox.Ok).text().replace("&", ""), "OK")
        finally:
            app.removeTranslator(traducteur)

    def test_confirmations_nomment_le_disque(self):
        blocs = [
            {"nom": "/dev/kdA", "parent": None, "affichage": "/dev/kdA — TOSHIBA [S/N: 111]"},
            {"nom": "/dev/kdA1", "parent": "/dev/kdA", "affichage": "/dev/kdA1 — partition de /dev/kdA"},
        ]
        self.assertIn("S/N: 111", kd.description_peripherique("/dev/kdA", blocs))
        self.assertIn("S/N: 111", kd.description_peripherique("/dev/kdA1", blocs))
        self.assertEqual(kd.description_peripherique("/x.img", blocs), "/x.img")
        f = kd.KDiskApp()
        f.combo_disks.clear()
        f.combo_disks.addItem("x", "/dev/kdA")
        with simuler("lister_blocs", lambda: blocs), \
                simuler("device_contient_systeme", lambda d: False), \
                mock.patch.object(kd.shutil, "which", lambda n: "/bin/" + n), \
                mock.patch.object(QMessageBox, "question", return_value=QMessageBox.No) as q:
            f.lancer_formatage()
            self.assertIn("S/N: 111", q.call_args[0][2])
            f.supprimer_partitions()
            self.assertIn("S/N: 111", q.call_args[0][2])
        f.close()

    def test_progression_du_clonage_hors_du_journal(self):
        """Sortie réelle de ddrescue 1.29, reçue par morceaux quelconques."""
        bloc = (
            "ipos:   {0} MB, non-trimmed:        0 B,   current rate:    192 MB/s\n"
            "opos:   {0} MB, non-scraped:        0 B,   average rate:    191 MB/s\n"
            "non-tried:  976456 MB,  bad-sector:        0 B,     error rate:       0 B/s\n"
            "rescued:   {0} MB,   bad areas:          0,       run time:      1m 27s\n"
            "pct rescued:    2.37%, read errors:          0, remaining time:      1h 24m\n"
            "time since last successful read:          0s\n"
            "Copying non-tried blocks... Pass 1 (forwards)\n")
        sortie = ("GNU ddrescue 1.29\nPress Ctrl-C to interrupt\nInitial status (read from mapfile)\n"
                  "rescued: 7103 MB, tried: 0 B, bad-sector: 0 B, bad areas: 0\n"
                  + "".join(bloc.format(23000 + i) for i in range(50))
                  + "Interrupted by user")
        for taille in (7, 100, 100000):
            suivi = kd.SuiviDdrescue()
            journal = []
            for i in range(0, len(sortie), taille):
                journal += suivi.recevoir(sortie[i:i + taille])
            journal += suivi.terminer()
            self.assertEqual(journal, [
                "GNU ddrescue 1.29", "Initial status (read from mapfile)",
                "rescued: 7103 MB, tried: 0 B, bad-sector: 0 B, bad areas: 0",
                "Copying non-tried blocks... Pass 1 (forwards)", "Interrupted by user"])
            self.assertEqual(suivi.pourcent(), 2.37)
            for attendu in ("23049 Mo", "192 Mo/s", "191 Mo/s", "1h 24m", "1m 27s"):
                self.assertIn(attendu, suivi.resume())

    def test_bouton_arreter_un_seul_clic(self):
        for classe, message in ((kd.KClonageWindow, "Arrêt demandé"),
                                (kd.KRecuperationWindow, "Arrêt demandé"),
                                (kd.KOutilsDisquesWindow, "Interruption demandée")):
            f = classe()
            f.show()
            f.process = QProcess(f)
            f.process.start("sh", ["-c", "trap '' TERM; while :; do sleep 0.1; done"])
            f.process.waitForStarted()
            f.btn_arreter.setEnabled(True)
            QTest.mouseClick(f.btn_arreter, Qt.LeftButton)
            QTest.mouseClick(f.btn_arreter, Qt.LeftButton)
            self.assertEqual(f.log_text.toPlainText().count(message), 1, classe.__name__)
            processus, f.process = f.process, None
            processus.kill()
            processus.waitForFinished(2000)
            f.close()

    def test_erreurs_ddrescue_jamais_perdues(self):
        """Messages réels de ddrescue, y compris collés à une ligne d'état."""
        for erreur in ("ddrescue: /dev/sdb: Write error: No space left on device",
                       "ddrescue: /x: Can't open input file: No such file or directory"):
            suivi = kd.SuiviDdrescue()
            self.assertIn(erreur, suivi.recevoir(
                "ipos: 1 MB, non-trimmed: 0 B, current rate: 1 MB/s\n" + erreur + "\n"))
            suivi = kd.SuiviDdrescue()
            journal = suivi.recevoir("time since last successful read:    0s" + erreur + "\n")
            self.assertTrue(any(erreur in x for x in journal))

    def test_alerte_liaison_usb2(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "class/block"))
            for nom, vitesse in (("lent", "480"), ("rapide", "5000"), ("sata", None)):
                appareil = os.path.join(d, "devices", nom)
                bloc = os.path.join(appareil, "host0", "block", nom)
                os.makedirs(bloc)
                os.symlink(bloc, os.path.join(d, "class/block", nom))
                if vitesse:
                    for fichier, texte in (("speed", vitesse), ("idVendor", "0bda")):
                        with open(os.path.join(appareil, fichier), "w") as h:
                            h.write(texte + "\n")
            self.assertEqual([disques.vitesse_usb("/dev/" + n, d) for n in ("lent", "rapide", "sata")],
                             [480, 5000, None])
        with simuler("vitesse_usb", {"/dev/a": 5000, "/dev/b": 480}.get):
            texte = kd.avertissement_usb2(["/dev/a", "/dev/b"], 10 ** 12)
            self.assertIn("/dev/b : liaison USB 2", texte)
            self.assertIn("6 h 56 min", texte)
            self.assertEqual(kd.avertissement_usb2(["/dev/a", "/dev/sata"], 10 ** 12), "")

    LSBLK = {"blockdevices": [
        {"name": "sda", "path": "/dev/sda", "type": "disk", "size": 10 ** 12, "tran": "usb",
         "model": "TOSHIBA HDWD110", "serial": "92SZ1D4NS", "children": [
             {"name": "sda1", "path": "/dev/sda1", "type": "part", "size": 10 ** 12,
              "fstype": "ext4", "label": "KAREDIAG", "mountpoint": "/media/x/KAREDIAG"}]},
        {"name": "sdb", "path": "/dev/sdb", "type": "disk", "size": 10 ** 12, "tran": "usb",
         "model": "TOSHIBA HDWD110", "serial": "Y8NNHG3FS", "children": [
             {"name": "sdb1", "path": "/dev/sdb1", "type": "part", "size": 10 ** 12,
              "fstype": "ext4", "label": "KAREDIAG", "mountpoint": None}]},
        {"name": "nvme0n1", "path": "/dev/nvme0n1", "type": "disk", "size": 10 ** 12, "tran": "nvme",
         "model": "SSD", "serial": "S1", "children": [
             {"name": "nvme0n1p1", "path": "/dev/nvme0n1p1", "type": "part", "size": 5 * 10 ** 8,
              "fstype": "vfat", "mountpoint": "/boot/efi"},
             {"name": "nvme0n1p2", "path": "/dev/nvme0n1p2", "type": "part", "size": 10 ** 11,
              "fstype": "ext4", "mountpoint": "/"},
             {"name": "nvme0n1p3", "path": "/dev/nvme0n1p3", "type": "part", "size": 10 ** 11,
              "fstype": "ntfs", "mountpoint": None}]},
        {"name": "sdc", "path": "/dev/sdc", "type": "disk", "size": 10 ** 12, "model": "Swap",
         "children": [{"name": "sdc1", "path": "/dev/sdc1", "type": "part",
                       "size": 10 ** 11, "fstype": "swap", "mountpoint": None}]},
    ]}

    def test_destinations_proposees(self):
        d = destinations.destinations_depuis_lsblk(self.LSBLK, {"/dev/sda"}, "/dev/nvme0n1p2", "/home/x")
        # Ni la source, ni l'EFI, ni une autre partition du disque système, ni le swap.
        self.assertEqual([x["dev"] for x in d], ["/dev/sdb1", "/dev/nvme0n1p2"])
        self.assertEqual(d[1]["point"], "/home/x")
        self.assertIsNone(d[0]["point"])
        texte = kd.texte_destination(d[0])
        for attendu in ("TOSHIBA HDWD110", "(USB)", "Y8NNHG3FS", "pas encore ouvert"):
            self.assertIn(attendu, texte)
        # Session Live : la clé de démarrage n'est jamais proposée.
        live = {"blockdevices": [{"path": "/dev/sdz", "type": "disk", "size": 10 ** 11, "children": [
            {"path": "/dev/sdz1", "type": "part", "size": 10 ** 10, "fstype": "vfat",
             "mountpoint": "/run/live/medium"},
            {"path": "/dev/sdz2", "type": "part", "size": 10 ** 10, "fstype": "ext4",
             "mountpoint": None}]}]}
        self.assertEqual(destinations.destinations_depuis_lsblk(live, set(), None, "/home/x"), [])

    def test_reperage_debrancher_rebrancher(self):
        a, b, c = "/dev/sda", "/dev/sdb", "/dev/sdc"
        reperage = kd.Reperage({a, b}, {a})
        self.assertEqual(reperage.observer({a, b}), "debrancher")
        self.assertEqual(reperage.observer({a}), "rebrancher")
        self.assertEqual(reperage.observer({a}), "rebrancher")
        self.assertEqual(reperage.observer({a, c}), "trouve")  # revient sous un autre nom
        self.assertEqual(reperage.trouve, c)
        # Pas encore branché au départ.
        reperage = kd.Reperage({a}, {a})
        self.assertEqual(reperage.observer({a, b}), "trouve")
        # Le disque à sauver est débranché par erreur, avant ou pendant.
        reperage = kd.Reperage({a, b}, {a})
        self.assertEqual(reperage.observer({b}), "erreur_source")
        self.assertEqual(reperage.observer({a, b}), "recommencer")
        self.assertIsNone(reperage.trouve)
        reperage = kd.Reperage({a, b}, {a})
        reperage.observer({a})
        self.assertEqual(reperage.observer(set()), "erreur_source")
        # Deux disques dans le même boîtier.
        reperage = kd.Reperage({a, b, c}, {a})
        self.assertEqual(reperage.observer({a}), "plusieurs")
        self.assertEqual(reperage.observer({a, b, c}), "recommencer")
        self.assertIsNone(reperage.trouve)

    def test_cle_live_mx_linux_protegee(self):
        """antiX et MX montent leur clé Live dans /live/boot-dev."""
        self.assertEqual(securite.points_montage_proteges("/live/boot-dev"), ["/live/boot-dev"])
        self.assertEqual(securite.points_montage_proteges("/livestock\n/media/x/CLE"), [])
        live = {"blockdevices": [{"path": "/dev/sdz", "type": "disk", "size": 10 ** 11, "children": [
            {"path": "/dev/sdz1", "type": "part", "size": 10 ** 11, "fstype": "ext4",
             "mountpoint": "/live/boot-dev"}]}]}
        self.assertEqual(destinations.destinations_depuis_lsblk(live, set(), None, "/home/x"), [])

    def test_cle_de_demarrage_grisee(self):
        """Cas réel : clé Zorin branchée, PC démarré sur son système installé."""
        zorin = {"path": "/dev/sdc", "type": "disk", "size": 16 * 10 ** 9, "tran": "usb",
                 "model": "STORE N GO", "serial": "1244000000001C2C", "fstype": "iso9660",
                 "children": [
                     {"path": "/dev/sdc1", "type": "part", "size": 4 * 10 ** 9, "fstype": "iso9660"},
                     {"path": "/dev/sdc2", "type": "part", "size": 5 * 10 ** 6, "fstype": "vfat"},
                     {"path": "/dev/sdc3", "type": "part", "size": 11 * 10 ** 9, "fstype": "ext4",
                      "label": "writable"}]}
        donnees = {"blockdevices": [zorin, self.LSBLK["blockdevices"][1]]}
        d = destinations.destinations_depuis_lsblk(donnees, set(), None, "/home/x")
        self.assertEqual([x["dev"] for x in d], ["/dev/sdb1", "/dev/sdc"])
        self.assertIn("clé de démarrage Linux", kd.texte_destination(d[1]))
        # Un nom contenant « live » reste un disque ordinaire (concerts...).
        concert = {"blockdevices": [{"path": "/dev/sdd", "type": "disk", "size": 10 ** 12, "children": [
            {"path": "/dev/sdd1", "type": "part", "size": 10 ** 12, "fstype": "ext4",
             "label": "Concerts-Live"}]}]}
        self.assertFalse(destinations.destinations_depuis_lsblk(concert, set())[0].get("cle_live"))
        for x in d:
            x.update(libre=None, lecture_seule=False)
        with simuler("lister_destinations", lambda exclus: d), \
                simuler("disques_sous_jacents", lambda c: {"/dev/sda"}), \
                simuler("signature_disque", lambda n: "1"):
            f = kd.FenetreDestination(None, "/dev/sda1", "Sauvetage")
            f.show()
            app.processEvents()
            self.assertEqual(f.liste.selectedItems(), [])
            f.charger("/dev/sdc")
            self.assertFalse(f.btn_choisir.isEnabled())
            zone = f.liste.visualItemRect(f.liste.item(1)).center()
            QTest.mouseClick(f.liste.viewport(), Qt.LeftButton, pos=zone)
            self.assertFalse(f.btn_choisir.isEnabled())
            if os.environ.get("KD_CAPTURE"):
                f.grab().save(os.environ["KD_CAPTURE"])
            f.close()

    def reperer(self, avant, apres, observations):
        """Joue « débrancher / rebrancher » ; renvoie la fenêtre de destination."""
        def blocs(disques):
            return [{"nom": n, "type": "disk", "parent": None, "taille": 1,
                     "affichage": f"{n} — M (HDD) [S/N: {serie}] — 1 Go"}
                    for n, serie in disques.items()]

        def destinations(exclus, disques):
            return [{"dev": n + "1", "disque": n, "fstype": "ext4", "modele": "M", "serie": serie,
                     "taille": 1, "etiquette": "", "usb": True, "systeme": False, "point": None,
                     "libre": None, "lecture_seule": False}
                    for n, serie in disques.items() if n not in exclus]

        etat = {"disques": avant}

        class FauxReperage:
            def __init__(self, *_):
                self.reperage = kd.Reperage(avant, {"/dev/sda"})

            def exec_(self):
                for presents in observations:
                    self.reperage.observer(presents)
                etat["disques"] = apres
                return QDialog.Accepted if self.reperage.trouve else QDialog.Rejected

        with simuler("lister_blocs", lambda: blocs(etat["disques"])), \
                simuler("lister_destinations",
                                  lambda exclus: destinations(exclus, etat["disques"])), \
                simuler("disques_sous_jacents", lambda c: {"/dev/sda"}), \
                simuler("demonter_orphelins"), \
                simuler("signature_disque", lambda d: etat["disques"].get(d)), \
                simuler("FenetreReperage", FauxReperage), \
                mock.patch.object(QMessageBox, "warning") as alerte:
            f = kd.FenetreDestination(None, "/dev/sda1", "Sauvetage")
            f.reperer()
            f.alertes = alerte.call_count
            f.info = f.lbl_info.text()
            selection = f.liste.selectedItems()
            f.choisi = selection[0].data(Qt.UserRole)["disque"] if selection else None
            f.charger()
            f.proposes = [f.liste.item(i).data(Qt.UserRole)["disque"]
                          for i in range(f.liste.count())]
        return f

    def test_reperage_verifie_l_identite(self):
        a, b, c = "/dev/sda", "/dev/sdb", "/dev/sdc"
        # Même disque revenu sous un autre nom : sélectionné.
        f = self.reperer({a: "S", b: "D"}, {a: "S", c: "D"}, [{a}, {a, c}])
        self.assertEqual(f.choisi, c)
        # Un autre disque a été branché à la place : signalé, pas sélectionné.
        f = self.reperer({a: "S", b: "D"}, {a: "S", c: "AUTRE"}, [{a}, {a, c}])
        self.assertIsNone(f.choisi)
        # Disque à sauver débranché, revenu sous le nom sdc : jamais proposé.
        f = self.reperer({a: "S", b: "D"}, {b: "D", c: "S"}, [{b}, {b, c}])
        self.assertTrue(f.source_debranchee)
        self.assertEqual(f.alertes, 1)
        self.assertEqual(f.proposes, [])
        # Échange plus rapide que deux observations : identité quand même vérifiée.
        reperage = kd.Reperage({a, b}, {a})
        self.assertEqual(reperage.observer({a, c}), "trouve")
        self.assertEqual(reperage.parti, b)
        f = self.reperer({a: "S", b: "D"}, {a: "S", c: "AUTRE"}, [{a, c}])
        self.assertIsNone(f.choisi)
        # Sans numéro de série : jamais sélectionné d'office.
        for observations in ([{a, c}], [{a}, {a, c}]):
            f = self.reperer({a: "S", b: "S/N inconnu"}, {a: "S", c: "S/N inconnu"}, observations)
            self.assertIsNone(f.choisi)
            self.assertIn("sélectionnez-le", f.info)
        # Le numéro de série disparaît ou apparaît : identités différentes.
        f = self.reperer({a: "S", b: "D"}, {a: "S", c: "S/N inconnu"}, [{a}, {a, c}])
        self.assertIsNone(f.choisi)
        self.assertIn("AUTRE disque", f.info)
        # Identité du disque débranché illisible (lsblk en échec) : pas de choix d'office.
        vraie = kd.identite_affichee
        with simuler("identite_affichee",
                               lambda c, blocs: None if c == b else vraie(c, blocs)):
            f = self.reperer({a: "S", b: "D"}, {a: "S", c: "AUTRE"}, [{a}, {a, c}])
        self.assertIsNone(f.choisi)
        self.assertIn("n'a pas pu lire", f.info)
        # Premier branchement : rien à comparer, sélectionné.
        f = self.reperer({a: "S"}, {a: "S", c: "S/N inconnu"}, [{a}, {a, c}])
        self.assertEqual(f.choisi, c)

    def test_source_sans_numero_de_serie_debranchee(self):
        """Revenue sous un autre nom, elle ne doit jamais être proposée."""
        sans_serie = [{"dev": "/dev/sdc1", "disque": "/dev/sdc", "fstype": "ext4", "modele": "M",
                       "serie": "", "taille": 1, "etiquette": "", "usb": True, "systeme": False,
                       "point": None, "libre": None, "lecture_seule": False}]
        signatures = {"/dev/sda": "12"}
        with simuler("lister_destinations", lambda exclus: sans_serie), \
                simuler("disques_sous_jacents", lambda c: {"/dev/sda"}), \
                simuler("lister_blocs", lambda: []), \
                simuler("signature_disque", signatures.get), \
                mock.patch.object(QMessageBox, "warning") as alerte:
            for apres in ({}, {"/dev/sda": "15"}):  # absente, ou même nom rebranché
                signatures.clear()
                signatures["/dev/sda"] = "12"
                f = kd.FenetreDestination(None, "/dev/sda1", "Sauvetage")
                f.liste.setCurrentRow(0)
                signatures.clear()
                signatures.update(apres)
                f.valider()
                self.assertTrue(f.source_debranchee)
                self.assertIsNone(f.chemin)
                self.assertEqual(f.liste.count(), 0)
            # Déjà débranchée à l'ouverture.
            signatures.clear()
            f = kd.FenetreDestination(None, "/dev/sda1", "Sauvetage")
            self.assertEqual(f.exec_(), QDialog.Rejected)
            self.assertEqual(alerte.call_count, 3)

    def test_support_live_reconnu_sans_son_chemin(self):
        """Le noyau dit sur quel disque est l'image du système Live."""
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "dev/block"))
            os.makedirs(os.path.join(d, "x/sdz/sdz1"))
            os.symlink(os.path.join(d, "x/sdz/sdz1"), os.path.join(d, "dev/block/8:17"))
            def support(racine, numeros, code=0, porteurs=None):
                sortie = json.dumps({"loopdevices": [{"name": "x", "back-maj:min": n}
                                                     for n in numeros]})

                def faux_run(args, **kw):
                    if code is None:
                        raise FileNotFoundError("losetup")
                    return subprocess.CompletedProcess(args, code, "" if code else sortie, "")

                with mock.patch.object(kd.subprocess, "run", faux_run), \
                        simuler("type_racine", lambda: racine), \
                        simuler("disques_sous_jacents",
                                          lambda c: {"/dev/sdz"} if porteurs is None else porteurs):
                    return securite.disques_support_live(d)

            self.assertEqual(support("overlay", ["8:17", "0:25"]), {"/dev/sdz"})
            self.assertEqual(support("overlay", ["0:25"]), set())  # tout en mémoire
            self.assertEqual(support("ext4", []), set())           # système installé
            # Réserve de Mistral : tout échec doit donner « indéterminable ».
            self.assertIsNone(support("overlay", ["8:17"], code=1))
            self.assertIsNone(support("overlay", ["8:17"], code=None))
            self.assertIsNone(support("overlay", []))
            self.assertIsNone(support("overlay", ["8:17", ""]))
            self.assertIsNone(support("overlay", ["8:99"]))
            self.assertIsNone(support("overlay", ["8:17"], porteurs=set()))
            self.assertIsNone(support(None, []))
        self.assertIsNotNone(securite.type_racine())
        with simuler("disques_support_live", lambda: None), \
                mock.patch.object(kd.subprocess, "run", lambda a, **k:
                                  subprocess.CompletedProcess(a, 0, "/endroit/inconnu\n", "")):
            self.assertTrue(kd.device_contient_systeme("/dev/sdz"))
        with simuler("disques_support_live", lambda: {"/dev/sdz"}), \
                simuler("disques_du_chemin", lambda c: {c}), \
                mock.patch.object(kd.subprocess, "run", lambda a, **k:
                                  subprocess.CompletedProcess(a, 0, "/endroit/inconnu\n", "")):
            self.assertTrue(kd.device_contient_systeme("/dev/sdz"))
            self.assertFalse(kd.device_contient_systeme("/dev/sdb"))

    def test_cle_live_non_identifiee_demande_confirmation(self):
        with tempfile.TemporaryDirectory() as dossier:
            d = destinations.destinations_depuis_lsblk(self.LSBLK, {"/dev/sda"})[:1]
            d[0].update(libre=None, lecture_seule=False, doute_live=True)
            with simuler("lister_destinations", lambda exclus: d), \
                    simuler("disques_sous_jacents", lambda c: {"/dev/sda"}), \
                    simuler("signature_disque", lambda n: "1"), \
                    simuler("ouvrir_disque", lambda x: (dossier, None)), \
                    mock.patch.object(QMessageBox, "question",
                                      return_value=QMessageBox.No) as question:
                f = kd.FenetreDestination(None, "/dev/sda1", "Sauvetage")
                f.liste.setCurrentRow(0)
                f.valider()
                self.assertIsNone(f.chemin)
                self.assertIn("clé", question.call_args[0][2])
                self.assertEqual(question.call_args[0][4], QMessageBox.No)
                question.return_value = QMessageBox.Yes
                f.valider()
                self.assertIsNotNone(f.chemin)

    def test_fenetre_destination(self):
        with tempfile.TemporaryDirectory() as dossier:
            base = destinations.destinations_depuis_lsblk(self.LSBLK, {"/dev/sda"})
            base[0].update(libre=None, lecture_seule=False)
            ro = dict(base[0], disque="/dev/sdd", lecture_seule=True, libre=5, point="/x")
            ouverts = []

            def ouvrir(d):
                ouverts.append(d["dev"])
                return dossier, None

            with simuler("lister_destinations", lambda exclus: [ro] + base), \
                    simuler("disques_sous_jacents", lambda c: {"/dev/sda"}), \
                    simuler("signature_disque", lambda d: "1"), \
                    simuler("ouvrir_disque", ouvrir):
                f = kd.FenetreDestination(None, "/dev/sda1", "Sauvetage")
                self.assertFalse(f.btn_choisir.isEnabled())
                f.charger("/dev/sdd")  # lecture seule : pas sélectionnable
                self.assertFalse(f.btn_choisir.isEnabled())
                f.charger("/dev/sdb")  # comme après « débrancher / rebrancher »
                self.assertTrue(f.btn_choisir.isEnabled())
                f.valider()
            self.assertEqual(f.result(), QDialog.Accepted)
            self.assertEqual(ouverts, ["/dev/sdb1"])
            self.assertTrue(f.automatique)
            self.assertTrue(os.path.basename(f.chemin).startswith("Sauvetage_20"))
            self.assertFalse(os.path.exists(f.chemin))  # créé au lancement seulement
            os.makedirs(os.path.join(f.chemin, "deja"))
            self.assertTrue(kd.dossier_date(dossier, "Sauvetage").endswith("_2"))

    def test_reperage_bloque_pendant_un_test_smart(self):
        principale = kd.KDiskApp()
        principale.tests_smart["/dev/x"] = {"etat": "en_cours"}
        zone = kd.KSauvetageWindow(principale)
        with simuler("lister_destinations", lambda exclus: []), \
                simuler("signature_disque", lambda d: "1"), \
                simuler("FenetreReperage") as reperage, \
                mock.patch.object(QMessageBox, "warning") as alerte:
            f = kd.FenetreDestination(zone, "/dev/sda1", "Sauvetage")
            f.reperer()
            self.assertEqual((alerte.call_count, reperage.call_count), (1, 0))
        principale.tests_smart.clear()
        zone.close()
        principale.close()

    def test_sauvetage_dossier_date_et_confirmation(self):
        with tempfile.TemporaryDirectory() as d:
            f, source, dest = self.sauvetage(d, 3, 2048)
            auto = os.path.join(dest, "Sauvetage_test")
            f.dossier_auto = auto
            f.txt_destination.setText(auto)
            self.assertIn("espace libre", f.lbl_resume.text())
            self.assertNotIn("inconnu", f.lbl_resume.text())
            with mock.patch.object(QMessageBox, "information"), \
                    simuler("disques_du_chemin",
                                      lambda c: {"/dev/s"} if c == source else {"/dev/d"}), \
                    mock.patch.object(QMessageBox, "question", return_value=QMessageBox.No) as q:
                f.lancer_sauvetage()
                self.assertFalse(os.path.exists(auto))  # « Non » ne crée rien
                texte = q.call_args[0][2]
                for attendu in ("3 fichier(s)", "DEPUIS", "/dev/s", "VERS", "/dev/d", auto):
                    self.assertIn(attendu, texte)
                self.assertNotIn("MÊME DISQUE", texte)
                q.return_value = QMessageBox.Yes
                f.lancer_sauvetage()
            self.assertEqual(len([n for n in os.listdir(auto) if n.endswith(".jpg")]), 3)
            # Même disque (autre partition) : interdit, sans question ni dossier créé.
            avant = sorted(os.listdir(dest))
            f.dossier_auto = os.path.join(dest, "Autre")
            f.txt_destination.setText(f.dossier_auto)
            with simuler("disques_du_chemin", lambda c: {"/dev/s"}), \
                    mock.patch.object(QMessageBox, "critical") as critique, \
                    mock.patch.object(QMessageBox, "question") as q:
                f.lancer_sauvetage()
            self.assertIn("MÊME DISQUE", critique.call_args[0][2])
            self.assertEqual(q.call_count, 0)
            self.assertEqual(sorted(os.listdir(dest)), avant)
            # Disques non identifiables : question, « Non » par défaut.
            with simuler("disques_du_chemin", lambda c: set()), \
                    mock.patch.object(QMessageBox, "question", return_value=QMessageBox.No) as q:
                f.lancer_sauvetage()
            self.assertIn("n'a pas pu vérifier", q.call_args[0][2])
            self.assertEqual(q.call_args[0][4], QMessageBox.No)
            # Dossier racine de la source elle-même : refusé (ne l'était pas).
            f.txt_destination.setText(source)
            with mock.patch.object(QMessageBox, "critical") as critique:
                f.lancer_sauvetage()
            self.assertEqual(critique.call_count, 1)
            f.close()

    def test_nom_de_disque(self):
        n = kd.nettoyer_nom_disque
        self.assertEqual(n("Sauvegarde été 2026", "ext4"), "Sauvegarde_ete_2")
        self.assertEqual(n("Photos famille", "FAT32"), "PHOTOS_FAMI")
        self.assertEqual(n("$(rm -rf /); `x`", "NTFS"), "rm_-rf_x")
        self.assertEqual(n('-L "a"', "NTFS"), "L_a")
        self.assertEqual(n("  ", "ext4"), "KAREDIAG")
        self.assertEqual(n("Photos iPhone 2026", "exFAT"), "Photos_iPho")  # casse gardée

    def test_formats_proposes(self):
        f = kd.KDiskApp()
        formats = [f.combo_format.itemText(i) for i in range(f.combo_format.count())]
        self.assertEqual(formats, ["ext4", "NTFS", "exFAT", "FAT32"])
        for nom in formats:
            self.assertIn(nom, kd.LONGUEUR_NOM_DISQUE)
        aide = f.lbl_aide_formats.text()
        self.assertIn("iPhone", aide)
        self.assertIn("4 Go", aide)
        f.close()

    def test_option_nom_exfat(self):
        def sortie(texte):
            return lambda *a, **k: subprocess.CompletedProcess(a, 0, texte, "")
        with mock.patch.object(kd.subprocess, "run", sortie("exfatprogs version : 1.2.2")):
            self.assertEqual(kd.option_nom_exfat(), "-L")
        with mock.patch.object(kd.subprocess, "run", sortie("mkexfatfs 1.3.0")):
            self.assertEqual(kd.option_nom_exfat(), "-n")  # ancien exfat-utils
        with mock.patch.object(kd.subprocess, "run", side_effect=FileNotFoundError):
            self.assertEqual(kd.option_nom_exfat(), "-L")

    def test_formatage_exfat_commande(self):
        """La commande envoyée : partition Microsoft, mkfs.exfat avec le nom."""
        f = kd.KDiskApp()
        f.combo_disks.clear()
        f.combo_disks.addItem("/dev/kdA - SAMSUNG 870 EVO [S/N: S6P] - 1T", "/dev/kdA")
        f.combo_format.setCurrentText("exFAT")
        commandes = []

        def faux_executer(cmd, **k):
            commandes.append(cmd)
            return subprocess.CompletedProcess(cmd, 1, "", "simulé")
        f.demonter_partitions = lambda d: []
        with simuler("device_contient_systeme", lambda d: False), \
                simuler("option_nom_exfat", lambda: "-L"), \
                mock.patch.object(kd.shutil, "which", lambda n: "/bin/" + n), \
                simuler("executer_commande", faux_executer), \
                mock.patch.object(QInputDialog, "getText", return_value=("Photos iPhone", True)), \
                mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), \
                mock.patch.object(QMessageBox, "critical"), \
                mock.patch.object(QMessageBox, "warning"), \
                mock.patch.object(QMessageBox, "information"):
            f.lancer_formatage()
        scripts = [c[c.index("bash") + 2] for c in commandes if "bash" in c]
        self.assertEqual(len(scripts), 1)
        self.assertIn('mkpart "KareDiag" ntfs 1MiB', scripts[0])
        self.assertIn('mkfs.exfat -L Photos_iPho "/dev/$part"', scripts[0])
        self.assertEqual(commandes[0][-1], "/dev/kdA")
        f.close()

    def sauvetage(self, dossier, nombre, taille):
        source = os.path.join(dossier, "src")
        dest = os.path.join(dossier, "dst")
        # Deux dossiers temporaires du même disque : on simule deux disques.
        simulation = mock.patch.object(
            kd, "disques_du_chemin",
            lambda c: {"/dev/kd-source"} if c.startswith(source) else {"/dev/kd-dest"})
        simulation.start()
        self.addCleanup(simulation.stop)
        os.makedirs(source)
        os.makedirs(dest)
        f = kd.KSauvetageWindow()
        f.show()
        f.resultats = []
        for i in range(nombre):
            chemin = os.path.join(source, f"f{i}.jpg")
            with open(chemin, "wb") as h:
                h.write(os.urandom(1024) * (taille // 1024))
            f.resultats.append((chemin, taille))
        f.racine_recherche = source
        f.txt_destination.setText(dest)
        return f, source, dest

    def test_sauvetage_complet(self):
        with tempfile.TemporaryDirectory() as d:
            f, source, dest = self.sauvetage(d, 300, 200 * 1024)
            f.resultats.append((os.path.join(source, "disparu.jpg"), 10))
            with mock.patch.object(QMessageBox, "information"), \
                    mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), \
                    Battement() as b:
                f.lancer_sauvetage()
            self.assertLess(b.silence, GEL_MAX)
            for i in range(300):
                with open(os.path.join(source, f"f{i}.jpg"), "rb") as a, \
                        open(os.path.join(dest, f"f{i}.jpg"), "rb") as c:
                    self.assertEqual(a.read(), c.read())
            self.assertTrue(f.btn_sauver.isEnabled())
            with open(os.path.join(dest, "rapport_sauvetage_karediag.txt"), encoding="utf-8") as r:
                rapport = r.read()
            self.assertIn("Disque source :", rapport)
            self.assertIn("/dev/kd-source", rapport)
            f.close()

    def test_sauvetage_arret_par_le_bouton(self):
        with tempfile.TemporaryDirectory() as d:
            f, _, dest = self.sauvetage(d, 3, 1024)
            vraie = sauvetage.copier_fichier_par_blocs

            def lente(*a, **k):
                time.sleep(0.5)
                return vraie(*a, **k)

            QTimer.singleShot(200, lambda: QTest.mouseClick(f.btn_arreter, Qt.LeftButton))
            with mock.patch.object(QMessageBox, "information"), \
                    mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), \
                    simuler("copier_fichier_par_blocs", lente):
                f.lancer_sauvetage()
            self.assertIn("interrompu", f.log_text.toPlainText())
            self.assertNotIn("f2.jpg", os.listdir(dest))
            f.close()

    def test_capteurs_lents_sans_gel(self):
        f = kd.KCapteursWindow()

        def lent():
            time.sleep(1)
            return [1000.0], [], []

        with mock.patch.object(f, "mesurer_capteurs", lent), Battement() as b:
            f.basculer_surveillance_capteurs()
            self.assertTrue(attendre(lambda: f.table_capteurs.rowCount() > 0))
        self.assertLess(b.silence, GEL_MAX)
        f.close()
        self.assertTrue(attendre(lambda: not kd.FilDeFond.actifs))

    def test_outil_bavard(self):
        """Un outil qui écrit 200 000 lignes ne fige ni ne gonfle le journal."""
        f = kd.KOutilsDisquesWindow()
        with Battement() as b:
            f.lancer_process(["seq", "200000"], "bavard", lourd=True)
            self.assertTrue(attendre(lambda: f.process is None))
        self.assertLess(b.silence, GEL_MAX)
        self.assertIn("200000", f.log_text.toPlainText())
        self.assertIn("code retour 0", f.log_text.toPlainText())
        f.close()

    def test_journal_borne_et_rapide(self):
        f = kd.KOutilsDisquesWindow()
        f.show()
        pire = 0
        for lot in range(60):
            f.tampon.ajouter("\n".join(f"ligne {lot}-{i}" for i in range(200)))
            debut = time.monotonic()
            f.tampon.vider()
            app.processEvents()
            pire = max(pire, time.monotonic() - debut)
        self.assertLess(pire, GEL_MAX)
        self.assertLess(f.log_text.document().blockCount(),
                        kd.MAX_LIGNES_JOURNAL * 1.2 + 1)
        self.assertTrue(f.log_text.toPlainText().endswith("ligne 59-199"))
        f.close()

    def test_arret_force_ne_tue_pas_l_operation_suivante(self):
        for classe in (kd.KClonageWindow, kd.KRecuperationWindow):
            f = classe()
            ancien, nouveau = QProcess(f), QProcess(f)
            nouveau.start("sleep", ["5"])
            nouveau.waitForStarted()
            f.process = nouveau
            f.forcer_arret(ancien)
            self.assertEqual(nouveau.state(), QProcess.Running)
            f.forcer_arret(nouveau)
            self.assertTrue(nouveau.waitForFinished(2000))
            f.process = None
            f.close()


class TestClonage(unittest.TestCase):
    """Zone 4 : fin de clonage, fermeture de la fenêtre, destination occupée."""

    def setUp(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.d = dossier.name
        self.journal = os.path.join(self.d, "j.log")
        self.f = kd.KClonageWindow()
        self.f.chk_empreinte.setChecked(False)
        self.addCleanup(self.f.deleteLater)

    def terminer(self, contenu):
        with open(self.journal, "w") as h:
            h.write(contenu)
        with mock.patch.object(QMessageBox, "information") as info, \
                mock.patch.object(QMessageBox, "warning") as alerte:
            self.f.clonage_termine(0, QProcess.NormalExit, self.journal)
        return info, alerte

    def test_clonage_complet(self):
        info, alerte = self.terminer("0x0 + 1\n0x0 0x800000 +\n")
        self.assertEqual((info.call_count, alerte.call_count), (1, 0))

    def test_clonage_incomplet_malgre_le_code_0(self):
        info, alerte = self.terminer(
            "0x0 + 1\n0x0 0x700000 +\n0x700000 0x100000 -\n")
        self.assertEqual((info.call_count, alerte.call_count), (0, 1))
        self.assertIn("1.0 Mo", alerte.call_args[0][2])
        self.assertIn("Gardez le disque", self.f.log_text.toPlainText())
        self.assertNotIn("succès", self.f.log_text.toPlainText())

    def lancer_faux_ddrescue(self, delai_arret):
        """Un outil qui met du temps à écrire son journal, comme ddrescue."""
        fini = os.path.join(self.d, "journal_ecrit")
        script = (f"trap 'sleep {delai_arret}; touch {fini}; trap - TERM; kill -TERM $$' TERM; "
                  "echo pret; while :; do sleep 0.05; done")
        self.f.process = QProcess(self.f)
        self.f.process.finished.connect(
            lambda code, statut: self.f.clonage_termine(code, statut, self.journal))
        self.f.process.start("bash", ["-c", script])
        self.assertTrue(self.f.process.waitForReadyRead(5000))
        return fini

    def test_fermeture_refusee_laisse_le_clonage(self):
        self.lancer_faux_ddrescue(0)
        self.f.show()
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.No) as q:
            self.assertFalse(self.f.close())  # croix
            self.f.reject()                   # Échap
        self.assertEqual(q.call_count, 2)
        self.assertTrue(self.f.isVisible())
        self.assertEqual(self.f.process.state(), QProcess.Running)
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            self.assertTrue(self.f.close())

    def test_fermeture_attend_l_ecriture_du_journal(self):
        """3,5 s d'écriture : l'ancien délai de 3 s la coupait."""
        fini = self.lancer_faux_ddrescue(3.5)
        self.f.show()
        encore_la = []

        def echap_pendant_l_attente():
            self.f.reject()
            encore_la.append(self.f.isVisible())

        QTimer.singleShot(500, echap_pendant_l_attente)
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes) as q, \
                mock.patch.object(QMessageBox, "warning") as alerte, Battement() as b:
            self.assertTrue(self.f.close())
        self.assertTrue(os.path.exists(fini))
        self.assertEqual(encore_la, [True])
        self.assertEqual((q.call_count, alerte.call_count), (1, 0))
        self.assertLess(b.silence, GEL_MAX)
        self.assertIsNone(self.f.process)
        self.assertFalse(self.f.isVisible())

    def test_fermeture_forcee_si_l_outil_ne_repond_pas(self):
        self.lancer_faux_ddrescue(30)
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), \
                simuler("DELAI_ARRET_DDRESCUE_MS", 300):
            self.assertTrue(self.f.close())
        self.assertIsNone(self.f.process)

    def test_relance_d_un_clonage_incomplet(self):
        """ddrescue n'est pas lancé (start simulé) : on teste le dialogue."""
        source, image = (os.path.join(self.d, n) for n in ("s", "copie.img"))
        for chemin in (source, image):
            with open(chemin, "wb") as h:
                h.truncate(8 * 1024 * 1024)
        f = self.f
        f.combo_mode.setCurrentText("Disque → Image (.img)")
        f.combo_source.clear()
        f.combo_source.addItem("factice", source)
        f.txt_image_dest.setText(image)
        bloc = {"nom": source, "taille": 8 * 1024 * 1024,
                "type": "disk", "affichage": "factice"}
        contenu = "0x0 + 1\n0x0 0x700000 +\n0x700000 0x100000 -\n"
        textes = []
        for choix, lances in (("Garder la copie", 0), ("Repartir de zéro", 1)):
            with open(self.journal, "w") as h:
                h.write(contenu)
            with simuler("lister_blocs", lambda: [bloc]), \
                    mock.patch.object(kd.shutil, "which", lambda n: "/bin/" + n), \
                    simuler("disques_du_chemin",
                                      lambda c: {"src" if c == source else "dst"}), \
                    simuler("preparer_journal_clonage",
                                      lambda *a: (self.journal, None)), \
                    mock.patch.object(QMessageBox, "exec_",
                                      lambda b: textes.append(b.text())), \
                    mock.patch.object(QMessageBox, "clickedButton", lambda b, c=choix: next(
                        x for x in b.buttons() if x.text() == c)), \
                    mock.patch.object(kd.QProcess, "start") as start, \
                    mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                f.lancer_clonage()
            self.assertEqual(start.call_count, lances)
            self.assertEqual(os.path.exists(image), not lances)
            self.assertEqual(os.path.exists(self.journal), not lances)
            self.assertIn("1.0 Mo", textes[-1])
            self.assertNotIn("interrompu", textes[-1])
        f.process = None

    def test_destination_occupee_rien_n_est_ecrit(self):
        source = os.path.join(self.d, "s.img")
        with open(source, "wb") as h:
            h.truncate(1024 * 1024)
        self.f.combo_mode.setCurrentText("Image (.img) → Disque / Partition")
        self.f.txt_image_src.setText(source)
        self.f.combo_dest.clear()
        self.f.combo_dest.addItem("factice", "/dev/kd-factice")
        bloc = {"nom": "/dev/kd-factice", "taille": 2 * 1024 * 1024,
                "type": "disk", "affichage": "factice"}
        for raison, lances in (("disque en service", 0), (None, 1)):
            with simuler("lister_blocs", lambda: [bloc]), \
                    mock.patch.object(kd.shutil, "which", lambda n: "/bin/" + n), \
                    simuler("DOSSIER_CLONAGES", self.d), \
                    simuler("rendre_dossier_historique_a_utilisateur"), \
                    simuler("disques_du_chemin", lambda c: {c}), \
                    simuler("device_contient_systeme", lambda c: False), \
                    simuler("demonter_destination", lambda c, log_fn: []), \
                    simuler("destination_occupee", lambda c, r=raison: r), \
                    mock.patch.object(kd.QProcess, "start") as start, \
                    mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), \
                    mock.patch.object(QMessageBox, "critical") as critique:
                self.f.lancer_clonage()
            self.assertEqual(start.call_count, lances, critique.call_args)
            self.assertEqual(critique.call_count, 1 - lances)
        self.f.process = None


if __name__ == "__main__":
    unittest.main(verbosity=2)
