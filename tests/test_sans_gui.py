#!/usr/bin/env python3
"""Tests hors interface de KareDiag : n'exige ni PyQt5 ni matériel.

Compile les sources puis éprouve les fonctions pures (extraites du
module par AST, car karediag.py importe PyQt5 en tête).
"""

import ast
import errno
import glob
import json
import os
import pwd
import py_compile
import re
import subprocess
import sys
import tempfile
import time
import unittest

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODULE = os.path.join(RACINE, "karediag.py")
MODULES = [MODULE] + sorted(glob.glob(os.path.join(RACINE, "kdiag", "*.py")))


def symbole(arbre, nom):
    for noeud in arbre.body:
        if isinstance(noeud, (ast.FunctionDef, ast.ClassDef)) and noeud.name == nom:
            return noeud
        if (isinstance(noeud, ast.Assign)
                and isinstance(noeud.targets[0], ast.Name)
                and noeud.targets[0].id == nom):
            return noeud
    raise AssertionError(f"Symbole introuvable : {nom}")


class EnvironnementKareDiag:
    """Charge les fonctions pures du module sans PyQt5."""

    def __init__(self):
        self.arbre = ast.Module(body=[], type_ignores=[])
        for chemin in MODULES:
            with open(chemin, encoding="utf-8") as f:
                self.arbre.body += ast.parse(f.read()).body
        self.env = {"os": os, "re": re, "subprocess": subprocess}

    def charger(self, nom):
        if nom not in self.env:
            noeud = symbole(self.arbre, nom)
            exec(compile(ast.Module(body=[noeud], type_ignores=[]),
                         nom, "exec"), self.env)
        return self.env[nom]


def methode_de_classe(env_kd, classe, nom):
    """Extrait une méthode d'une classe du module (sans importer Qt)."""
    for noeud in env_kd.arbre.body:
        if isinstance(noeud, ast.ClassDef) and noeud.name == classe:
            for m in noeud.body:
                if isinstance(m, ast.FunctionDef) and m.name == nom:
                    espace = dict(env_kd.env)
                    exec(compile(ast.Module(body=[m], type_ignores=[]),
                                 f"{classe}.{nom}", "exec"), espace)
                    return espace[nom]
    raise AssertionError(f"Méthode introuvable : {classe}.{nom}")


class TestCompilation(unittest.TestCase):
    def test_compile_karediag(self):
        for chemin in MODULES:
            py_compile.compile(chemin, doraise=True)

    def test_aucun_nom_defini_dans_deux_modules(self):
        """Une copie oubliée dans karediag.py masquerait celle du module."""
        vus = {}
        for chemin in MODULES:
            with open(chemin, encoding="utf-8") as f:
                for noeud in ast.parse(f.read()).body:
                    noms = [noeud.name] if hasattr(noeud, "name") else [
                        c.id for c in getattr(noeud, "targets", [])
                        if isinstance(c, ast.Name)]
                    for nom in noms:
                        self.assertEqual(vus.setdefault(nom, chemin), chemin, nom)

    def test_modules_sans_interface(self):
        """Chacun s'importe seul, sans PyQt5 ni karediag.py."""
        for chemin in MODULES[1:]:
            nom = "kdiag." + os.path.basename(chemin)[:-3]
            code = ("import sys; sys.modules['PyQt5'] = None; "
                    f"import {nom}; assert 'karediag' not in sys.modules")
            r = subprocess.run([sys.executable, "-B", "-c", code], cwd=RACINE,
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, nom + " : " + r.stderr)

    def test_compile_generer_icone(self):
        py_compile.compile(
            os.path.join(RACINE, "deb", "generer_icone.py"), doraise=True)


class TestHelpers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kd = EnvironnementKareDiag()
        for nom in ("taille_humaine", "normaliser_extensions",
                    "nom_destination_unique", "distro_detectee"):
            cls.kd.charger(nom)

    def test_taille_humaine(self):
        f = self.kd.env["taille_humaine"]
        self.assertEqual(f(None), "?")
        self.assertEqual(f(500), "500 o")
        self.assertEqual(f(512110), "500.1 Ko")
        self.assertEqual(f(2147483648), "2.0 Go")

    def test_normaliser_extensions(self):
        f = self.kd.env["normaliser_extensions"]
        self.assertEqual(f("jpg, PNG; .heic"), {".jpg", ".png", ".heic"})
        self.assertEqual(f("  ,, ;; "), set())

    def test_distro_detectee(self):
        f = self.kd.env["distro_detectee"]
        with tempfile.NamedTemporaryFile("w", suffix=".release",
                                         delete=False) as tmp:
            tmp.write('NAME="Ma Distro"\nPRETTY_NAME="Ma Distro 1.2"\n')
            chemin = tmp.name
        try:
            self.assertEqual(f(chemin), "Ma Distro 1.2")
        finally:
            os.unlink(chemin)
        self.assertEqual(f("/non/existant"), "Linux")

    def test_nom_destination_unique(self):
        f = self.kd.env["nom_destination_unique"]
        with tempfile.TemporaryDirectory() as d:
            cible = os.path.join(d, "photo.jpg")
            self.assertEqual(f(cible), cible)
            open(cible, "w").close()
            self.assertEqual(f(cible), os.path.join(d, "photo_1.jpg"))
            open(os.path.join(d, "photo_1.jpg"), "w").close()
            self.assertEqual(f(cible), os.path.join(d, "photo_2.jpg"))


class TestRechercheSauvetage(unittest.TestCase):
    """Zone 17 : construction find, exclusions système, plan de copies."""

    @classmethod
    def setUpClass(cls):
        cls.kd = EnvironnementKareDiag()
        for nom in ("DOSSIERS_SYSTEME_EXCLUS", "DOSSIERS_SYSTEME_PARTOUT",
                    "FSTYPES_NON_MONTABLES",
                    "CORBEILLES_EXCLUES", "construire_args_recherche",
                    "est_dossier_systeme", "dossiers_systeme_ignores",
                    "planifier_copies", "cibles_montables"):
            cls.kd.charger(nom)

    def setUp(self):
        self.d = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.d, "photos"))
        os.makedirs(os.path.join(self.d, "proc"))
        os.makedirs(os.path.join(self.d, ".Trash-1000"))
        for p in ("photos/vacances.JPG", "rapport.pdf", "musique.mp3",
                  "proc/fantome.jpg", ".Trash-1000/corbeille.jpg"):
            open(os.path.join(self.d, p), "w").close()

    def tearDown(self):
        subprocess.run(["rm", "-rf", self.d], check=True)

    def test_find_exclut_les_dossiers_systeme_et_corbeilles(self):
        f = self.kd.env["construire_args_recherche"]
        args = f(self.d, [".jpg", ".pdf"])
        self.assertIsNotNone(args)
        r = subprocess.run(args, capture_output=True, text=True, check=True)
        trouves = sorted(
            os.path.relpath(l, self.d) for l in r.stdout.splitlines())
        self.assertEqual(trouves, ["photos/vacances.JPG", "rapport.pdf"])

    def test_find_sans_exclusion_garde_tout(self):
        f = self.kd.env["construire_args_recherche"]
        args = f(self.d, [".jpg"], exclure_systeme=False,
                 exclure_corbeilles=False)
        r = subprocess.run(args, capture_output=True, text=True, check=True)
        trouves = sorted(
            os.path.relpath(l, self.d) for l in r.stdout.splitlines())
        self.assertIn(".Trash-1000/corbeille.jpg", trouves)
        self.assertIn("proc/fantome.jpg", trouves)

    def test_find_sans_dossiers_systeme_exclut_quand_meme_corbeilles(self):
        f = self.kd.env["construire_args_recherche"]
        args = f(self.d, [".jpg"], exclure_systeme=False)
        r = subprocess.run(args, capture_output=True, text=True, check=True)
        trouves = sorted(
            os.path.relpath(l, self.d) for l in r.stdout.splitlines())
        self.assertIn("proc/fantome.jpg", trouves)
        self.assertNotIn(".Trash-1000/corbeille.jpg", trouves)

    def test_find_inclut_les_corbeilles_si_demande(self):
        f = self.kd.env["construire_args_recherche"]
        args = f(self.d, [".jpg", ".pdf"], exclure_corbeilles=False)
        r = subprocess.run(args, capture_output=True, text=True, check=True)
        trouves = sorted(
            os.path.relpath(l, self.d) for l in r.stdout.splitlines())
        self.assertIn(".Trash-1000/corbeille.jpg", trouves)
        self.assertNotIn("proc/fantome.jpg", trouves)

    def _trouves(self, racine, **kw):
        args = self.kd.env["construire_args_recherche"](racine, [".jpg", ".pdf"], **kw)
        r = subprocess.run(args, capture_output=True, text=True, check=True)
        return sorted(os.path.relpath(l, racine) for l in r.stdout.splitlines())

    def test_dossiers_perso_nommes_comme_le_systeme_restent_visibles(self):
        for sous in ("projets/dev", "Documents/lib", "travail/run", "photos/tmp"):
            os.makedirs(os.path.join(self.d, sous))
            open(os.path.join(self.d, sous, "garde.pdf"), "w").close()
        trouves = self._trouves(self.d)
        for sous in ("projets/dev", "Documents/lib", "travail/run", "photos/tmp"):
            self.assertIn(sous + "/garde.pdf", trouves)
        self.assertNotIn("proc/fantome.jpg", trouves)

    def test_appdata_ignore_a_tout_niveau(self):
        os.makedirs(os.path.join(self.d, "Users/bob/AppData/Local"))
        open(os.path.join(self.d, "Users/bob/AppData/Local/cache.jpg"), "w").close()
        open(os.path.join(self.d, "Users/bob/photo.jpg"), "w").close()
        trouves = self._trouves(self.d)
        self.assertIn("Users/bob/photo.jpg", trouves)
        self.assertNotIn("Users/bob/AppData/Local/cache.jpg", trouves)

    def test_racine_avec_jokers_et_barre_finale(self):
        racine = os.path.join(self.d, "disque [1]*?")
        os.makedirs(os.path.join(racine, "proc"))
        os.makedirs(os.path.join(racine, "ok"))
        open(os.path.join(racine, "proc", "x.jpg"), "w").close()
        open(os.path.join(racine, "ok", "y.jpg"), "w").close()
        self.assertEqual(self._trouves(racine), ["ok/y.jpg"])
        self.assertEqual(self._trouves(racine + "/"), ["ok/y.jpg"])

    def test_dossiers_systeme_ignores_listes(self):
        f = self.kd.env["dossiers_systeme_ignores"]
        os.makedirs(os.path.join(self.d, "Windows"))
        self.assertEqual(f(self.d), ["Windows", "proc"])
        self.assertEqual(f(os.path.join(self.d, "inexistant")), [])

    def test_est_dossier_systeme_meme_regle(self):
        f = self.kd.env["est_dossier_systeme"]
        self.assertTrue(f(self.d + "/proc/x.jpg", self.d))
        self.assertTrue(f(self.d + "/Users/bob/AppData/x.jpg", self.d))
        self.assertFalse(f(self.d + "/projets/dev/x.jpg", self.d))

    def test_corbeilles_separees_des_dossiers_systeme(self):
        systeme = self.kd.env["DOSSIERS_SYSTEME_EXCLUS"]
        corbeilles = self.kd.env["CORBEILLES_EXCLUES"]
        self.assertEqual(corbeilles, {".trash*", "trash"})
        self.assertFalse(systeme & corbeilles)

    def test_find_vide_sur_arguments_insuffisants(self):
        f = self.kd.env["construire_args_recherche"]
        self.assertIsNone(f("", [".jpg"]))
        self.assertIsNone(f(self.d, []))

    def test_planifier_copies_plat_dedoublonne(self):
        f = self.kd.env["planifier_copies"]
        src1 = os.path.join(self.d, "photos/vacances.JPG")
        src2 = os.path.join(self.d, "musique.mp3")
        copies, introuvables = f([src1, src1, src2], self.d, "/dest", False)
        self.assertEqual(introuvables, [])
        noms = [os.path.basename(c) for _, c, _ in copies]
        self.assertEqual(len(noms), 3)
        self.assertEqual(len(set(noms)), 3)

    def test_planifier_copies_signale_les_introuvables(self):
        f = self.kd.env["planifier_copies"]
        absent = os.path.join(self.d, "disparu.jpg")
        copies, introuvables = f([absent], self.d, "/dest", False)
        self.assertEqual(copies, [])
        self.assertEqual(introuvables, [absent])

    def test_cibles_montables(self):
        f = self.kd.env["cibles_montables"]
        blocs = [
            {"type": "part", "nom": "/dev/sdb1"},
            {"type": "disk", "nom": "/dev/sda"},
            {"type": "disk", "nom": "/dev/sdc", "fstype": "vfat"},
        ]
        cibles = [b["nom"] for b in f(blocs)]
        self.assertEqual(cibles, ["/dev/sdb1", "/dev/sdc"])

    def test_disque_entier_chiffre_ou_raid_exclu(self):
        f = self.kd.env["cibles_montables"]
        blocs = [
            {"type": "disk", "nom": "/dev/sdc", "fstype": "ext4"},
            {"type": "disk", "nom": "/dev/sdd", "fstype": "crypto_LUKS"},
            {"type": "disk", "nom": "/dev/sde", "fstype": "LVM2_member"},
            {"type": "disk", "nom": "/dev/sdf", "fstype": "linux_raid_member"},
            {"type": "part", "nom": "/dev/sdg1", "fstype": "crypto_LUKS"},
        ]
        # Les partitions restent proposées (comportement inchangé).
        self.assertEqual([b["nom"] for b in f(blocs)], ["/dev/sdc", "/dev/sdg1"])

    def test_lsblk_demande_la_colonne_fstype(self):
        with open(MODULE, encoding="utf-8") as fh:
            source = fh.read()
        self.assertIn("MOUNTPOINT,FSTYPE", source)


class TestProtectionDisques(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kd = EnvironnementKareDiag()
        for nom in ("POINTS_MONTAGE_PROTEGES", "PREFIXES_MONTAGE_LIVE",
                    "decoder_lsblk", "liste_points_montage",
                    "points_montage_proteges"):
            cls.kd.charger(nom)
        cls.f = staticmethod(cls.kd.env["points_montage_proteges"])

    def test_racine_protegee(self):
        self.assertEqual(self.f("/\n"), ["/"])

    def test_disque_de_donnees_non_protege(self):
        self.assertEqual(self.f("\n/media/user/DATA\n/mnt/backup\n"), [])

    def test_cle_live_protegee(self):
        for point in ("/run/live/medium", "/lib/live/mount/medium",
                      "/cdrom", "/run/initramfs/live",
                      "/run/live/persistence/sdb2"):
            self.assertEqual(self.f(point), [point], point)

    def test_boot_efi_et_home_proteges(self):
        sortie = "/boot/efi\n/home\n/media/x\n"
        self.assertEqual(self.f(sortie), ["/boot/efi", "/home"])

    def test_montages_multiples_sur_une_partition(self):
        # Btrfs : une seule partition, plusieurs montages (MOUNTPOINTS).
        self.assertEqual(self.f("/ /home /var/log"), ["/", "/home"])

    def test_montages_multiples_au_format_reel_de_lsblk(self):
        # lsblk -r sépare les montages par la SÉQUENCE \\x0a, pas par un
        # vrai retour à la ligne : « /mnt/x\\x0a/ » = deux montages.
        self.assertEqual(self.f("/mnt/x\\x0a/"), ["/"])
        self.assertEqual(self.f("/\\x0a/home"), ["/", "/home"])
        self.assertEqual(self.f("/media/a\\x0a/media/b"), [])

    def test_pas_de_faux_positif_sur_prefixe_proche(self):
        # /homework ou /cdrom2 ne sont pas /home ou /cdrom.
        self.assertEqual(self.f("/homework\n/cdrom2\n/run/livestream"), [])

    def test_ignore_swap_vide_et_non_chemins(self):
        self.assertEqual(self.f("[SWAP]\n\n"), [])

    def test_espaces_echappes_et_slash_final(self):
        self.assertEqual(self.f("/media/Ma\\x20cle"), [])
        self.assertEqual(self.f("/run/live/medium/"), ["/run/live/medium"])


class TestMontageLectureSeule(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kd = EnvironnementKareDiag()
        cls.f = staticmethod(cls.kd.charger("options_montage_lecture_seule"))

    def test_ext_sans_rejeu_du_journal(self):
        self.assertEqual(self.f("ext4"), "ro,noload")
        self.assertEqual(self.f("ext3"), "ro,noload")

    def test_xfs_sans_recuperation(self):
        self.assertEqual(self.f("xfs"), "ro,norecovery")

    def test_autres_systemes_et_inconnu(self):
        for fs in ("ntfs", "vfat", "exfat", "btrfs", "", None):
            self.assertEqual(self.f(fs), "ro", fs)

    def test_casse_et_espaces_ignores(self):
        self.assertEqual(self.f(" EXT4\n"), "ro,noload")


class TestHistoriqueAudit(unittest.TestCase):
    """Un historique corrompu ne doit jamais effacer les rapports."""

    @classmethod
    def setUpClass(cls):
        cls.kd = EnvironnementKareDiag()
        import json as _json
        import tempfile as _tempfile
        import contextlib as _contextlib
        cls.kd.env.update({"json": _json, "tempfile": _tempfile,
                           "contextlib": _contextlib, "pwd": pwd})
        for nom in ("est_root", "uid_proprietaire_original",
                    "en_tant_qu_utilisateur_original",
                    "audit_lire_historique", "ecrire_json_atomique",
                    "rapports_audit_a_supprimer"):
            cls.kd.charger(nom)

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.fichier = os.path.join(self.d, "audit_history.json")
        self.kd.env["HISTORY_FILE"] = self.fichier

    def tearDown(self):
        subprocess.run(["rm", "-rf", self.d], check=True)

    def test_fichier_absent_est_normal(self):
        self.assertEqual(self.kd.env["audit_lire_historique"](), ([], True))

    def test_fichier_corrompu_est_signale(self):
        with open(self.fichier, "w") as f:
            f.write('[{"date": "2026-01-01", "sco')
        self.assertEqual(self.kd.env["audit_lire_historique"](), ([], False))

    def test_forme_inattendue_est_signalee(self):
        with open(self.fichier, "w") as f:
            f.write('{"pas": "une liste"}')
        self.assertEqual(self.kd.env["audit_lire_historique"](), ([], False))

    def test_entrees_non_dict_ignorees(self):
        with open(self.fichier, "w") as f:
            f.write('[{"date": "a"}, 3, "x"]')
        self.assertEqual(self.kd.env["audit_lire_historique"](), ([{"date": "a"}], True))

    def test_ecriture_atomique_remplace_sans_residu(self):
        ecrire = self.kd.env["ecrire_json_atomique"]
        ecrire(self.fichier, [{"a": 1}])
        ecrire(self.fichier, [{"a": 2}])
        self.assertEqual(self.kd.env["audit_lire_historique"](), ([{"a": 2}], True))
        self.assertEqual(os.listdir(self.d), ["audit_history.json"])
        self.assertEqual(os.stat(self.fichier).st_mode & 0o777, 0o644)

    def test_echec_decriture_garde_l_ancien_fichier(self):
        ecrire = self.kd.env["ecrire_json_atomique"]
        ecrire(self.fichier, [{"a": 1}])
        with self.assertRaises(TypeError):
            ecrire(self.fichier, [object()])
        self.assertEqual(self.kd.env["audit_lire_historique"](), ([{"a": 1}], True))
        self.assertEqual(os.listdir(self.d), ["audit_history.json"])

    def test_rapports_recents_conserves_meme_sans_historique(self):
        f = self.kd.env["rapports_audit_a_supprimer"]
        chemins = [f"/x/audit_2026010{i}_000000.json" for i in range(1, 10)]
        self.assertEqual(f(chemins, set()), [])

    def test_rapports_anciens_orphelins_supprimes(self):
        f = self.kd.env["rapports_audit_a_supprimer"]
        chemins = [f"/x/audit_202601{i:02d}_000000.json" for i in range(1, 8)]
        a_supprimer = f(chemins, {chemins[0]}, conserver=3)
        # gardés : le 1er (historique) et les 3 plus récents ; supprimés : 2e à 4e
        self.assertEqual(a_supprimer, chemins[1:4])


@unittest.skipUnless(os.geteuid() == 0, "nécessite d'être root (test réel des droits)")
class TestAbandonDesDroits(unittest.TestCase):
    """en_tant_qu_utilisateur_original : vrai abandon puis restauration de root."""

    @classmethod
    def setUpClass(cls):
        import contextlib as _contextlib
        cls.kd = EnvironnementKareDiag()
        cls.kd.env.update({"pwd": pwd, "contextlib": _contextlib})
        for nom in ("est_root", "uid_proprietaire_original",
                    "en_tant_qu_utilisateur_original",
                    "rendre_dossier_historique_a_utilisateur"):
            cls.kd.charger(nom)
        cls.cm = staticmethod(cls.kd.env["en_tant_qu_utilisateur_original"])
        cls.uid = 65534  # nobody

    def setUp(self):
        self.d = tempfile.mkdtemp()
        os.chmod(self.d, 0o755)
        os.chown(self.d, self.uid, self.uid)
        self.secret = os.path.join(self.d, "..", f"secret_root_{os.getpid()}.txt")
        self.secret = os.path.abspath(self.secret)
        with open(self.secret, "w") as f:
            f.write("ORIGINAL\n")
        os.chmod(self.secret, 0o600)
        self.ancien_env = os.environ.get("PKEXEC_UID")
        os.environ["PKEXEC_UID"] = str(self.uid)

    def tearDown(self):
        if self.ancien_env is None:
            os.environ.pop("PKEXEC_UID", None)
        else:
            os.environ["PKEXEC_UID"] = self.ancien_env
        os.seteuid(0)
        subprocess.run(["rm", "-rf", self.d, self.secret], check=True)

    def test_identite_changee_puis_restauree(self):
        with self.cm():
            self.assertEqual(os.geteuid(), self.uid)
            self.assertEqual(os.getegid(), self.uid)
        self.assertEqual(os.geteuid(), 0)
        self.assertEqual(os.getegid(), 0)

    def test_fichier_cree_appartient_a_l_utilisateur(self):
        chemin = os.path.join(self.d, "mon_fichier.txt")
        with self.cm():
            with open(chemin, "w") as f:
                f.write("x")
        self.assertEqual(os.stat(chemin).st_uid, self.uid)

    def test_lien_symbolique_piege_refuse(self):
        lien = os.path.join(self.d, "karediag_erreur.txt")
        os.symlink(self.secret, lien)
        with self.cm():
            with self.assertRaises(PermissionError):
                with open(lien, "w") as f:
                    f.write("ECRASE")
        with open(self.secret) as f:
            self.assertEqual(f.read(), "ORIGINAL\n")

    def test_root_restaure_apres_exception(self):
        with self.assertRaises(ValueError):
            with self.cm():
                raise ValueError("boum")
        self.assertEqual(os.geteuid(), 0)
        self.assertEqual(os.getegid(), 0)

    def test_groupes_restaures(self):
        avant = sorted(os.getgroups())
        with self.cm():
            pass
        self.assertEqual(sorted(os.getgroups()), avant)

    def test_sans_pkexec_uid_aucun_effet(self):
        del os.environ["PKEXEC_UID"]
        os.environ.pop("SUDO_UID", None)
        with self.cm():
            self.assertEqual(os.geteuid(), 0)

    def _arbre_root(self):
        racine = os.path.join(self.d, "karediag_root")
        os.makedirs(os.path.join(racine, "audits"))
        for rel in ("audit_history.json", "audits/audit_1.json"):
            with open(os.path.join(racine, rel), "w") as f:
                f.write("[]")
        os.symlink(self.secret, os.path.join(racine, "lien_piege"))
        return racine

    def test_migration_rend_le_dossier_sans_suivre_les_liens(self):
        racine = self._arbre_root()
        self.kd.env["HISTORY_DIR"] = racine
        self.kd.env["rendre_dossier_historique_a_utilisateur"]()
        for rel in ("", "audit_history.json", "audits", "audits/audit_1.json"):
            self.assertEqual(os.stat(os.path.join(racine, rel)).st_uid, self.uid, rel)
        # La cible du lien piégé (fichier root) n'a pas bougé.
        self.assertEqual(os.stat(self.secret).st_uid, 0)

    def test_migration_ignore_un_dossier_qui_est_un_lien(self):
        racine = self._arbre_root()
        lien = os.path.join(self.d, "karediag_lien")
        os.symlink(racine, lien)
        self.kd.env["HISTORY_DIR"] = lien
        self.kd.env["rendre_dossier_historique_a_utilisateur"]()
        self.assertEqual(os.stat(racine).st_uid, 0)
        self.assertEqual(os.stat(os.path.join(racine, "audit_history.json")).st_uid, 0)

    def test_migration_sans_effet_hors_pkexec(self):
        racine = self._arbre_root()
        del os.environ["PKEXEC_UID"]
        os.environ.pop("SUDO_UID", None)
        self.kd.env["HISTORY_DIR"] = racine
        self.kd.env["rendre_dossier_historique_a_utilisateur"]()
        self.assertEqual(os.stat(racine).st_uid, 0)

    def _charger_audit(self):
        import contextlib as _c, glob as _g, json as _j, tempfile as _t
        from datetime import datetime as _dt
        self.kd.env.update({"contextlib": _c, "glob": _g, "json": _j,
                            "tempfile": _t, "datetime": _dt})
        for nom in ("ecrire_json_atomique", "audit_lire_historique",
                    "audit_mettre_de_cote_historique",
                    "rapports_audit_a_supprimer", "audit_nettoyer_rapports",
                    "audit_sauver_historique", "audit_sauver_rapport_complet"):
            self.kd.charger(nom)
        racine = os.path.join(self.d, "karediag_root")
        os.makedirs(racine)  # ancien dossier créé par root
        self.kd.env.update({
            "HISTORY_DIR": racine,
            "HISTORY_FILE": os.path.join(racine, "audit_history.json"),
            "AUDITS_DIR": os.path.join(racine, "audits")})
        return racine

    def test_audit_complet_sous_utilisateur_apres_ancienne_install(self):
        racine = self._charger_audit()
        chemin = self.kd.env["audit_sauver_rapport_complet"]({"score": 90})
        self.kd.env["audit_sauver_historique"](90, 0, 1, chemin)
        for rel in ("", "audit_history.json", "audits", os.path.relpath(chemin, racine)):
            self.assertEqual(os.stat(os.path.join(racine, rel)).st_uid, self.uid, rel)
        self.assertEqual(os.geteuid(), 0)

    def test_audit_ne_suit_pas_un_lien_piege(self):
        racine = self._charger_audit()
        os.symlink(self.secret, os.path.join(racine, "audit_history.json"))
        # Le lien pointe vers un fichier root illisible : lecture refusée, donc
        # « illisible » ; l'historique est mis de côté, jamais écrit à travers.
        self.kd.env["audit_sauver_historique"](50, 1, 0, None)
        with open(self.secret) as f:
            self.assertEqual(f.read(), "ORIGINAL\n")
        self.assertEqual(os.geteuid(), 0)

    def test_utilisateur_root_aucun_effet(self):
        os.environ["PKEXEC_UID"] = "0"
        with self.cm():
            self.assertEqual(os.geteuid(), 0)


class TestErreursNonGerees(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import contextlib as _c, traceback as _tb
        from datetime import datetime as _dt
        cls.kd = EnvironnementKareDiag()
        cls.kd.env.update({"contextlib": _c, "traceback": _tb, "pwd": pwd,
                           "datetime": _dt, "sys": __import__("sys"),
                           "VERSION_APPLICATION": "9.9.9",
                           "HISTORY_DIR": "/n/existe/pas"})
        for nom in ("est_root", "uid_proprietaire_original",
                    "en_tant_qu_utilisateur_original",
                    "rendre_dossier_historique_a_utilisateur",
                    "_erreur_en_cours", "formater_erreur_non_geree",
                    "resume_erreur", "enregistrer_erreur",
                    "gerer_exception_non_geree"):
            cls.kd.charger(nom)

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.log = os.path.join(self.d, "sous", "erreurs.log")
        self.kd.env["ERREURS_LOG"] = self.log

    def tearDown(self):
        subprocess.run(["rm", "-rf", self.d], check=True)

    def _erreur(self):
        try:
            1 / 0  # noqa: B018  (erreur volontaire pour le test)
        except ZeroDivisionError:
            import sys
            return sys.exc_info()

    def test_formatage_contient_version_et_traceback(self):
        texte = self.kd.env["formater_erreur_non_geree"](*self._erreur())
        self.assertIn("KareDiag 9.9.9", texte)
        self.assertIn("ZeroDivisionError", texte)

    def test_enregistrement_ajoute_et_cree_le_dossier(self):
        f = self.kd.env["enregistrer_erreur"]
        self.assertTrue(f("premier\n", self.log))
        self.assertTrue(f("second\n", self.log))
        with open(self.log) as fh:
            self.assertEqual(fh.read(), "premier\nsecond\n")

    def test_rotation_du_journal(self):
        f = self.kd.env["enregistrer_erreur"]
        f("x" * 50, self.log)
        f("nouveau\n", self.log, taille_max=10)
        self.assertTrue(os.path.exists(self.log + ".1"))
        with open(self.log) as fh:
            self.assertEqual(fh.read(), "nouveau\n")

    def test_enregistrement_impossible_ne_leve_pas(self):
        f = self.kd.env["enregistrer_erreur"]
        self.assertFalse(f("x", "/proc/interdit/erreurs.log"))

    def test_resume_garde_la_fin(self):
        f = self.kd.env["resume_erreur"]
        texte = "\n".join(f"ligne{i}" for i in range(40))
        r = f(texte, lignes=3)
        self.assertEqual(r, "...\nligne37\nligne38\nligne39")
        self.assertEqual(f("a\nb"), "a\nb")

    def test_gestionnaire_ne_leve_jamais_et_enregistre(self):
        # Sans interface (pas de QApplication dans ce contexte de test), le
        # gestionnaire doit quand même journaliser et rendre la main.
        self.kd.env["gerer_exception_non_geree"](*self._erreur())
        with open(self.log) as fh:
            self.assertIn("ZeroDivisionError", fh.read())
        self.assertFalse(self.kd.env["_erreur_en_cours"])

    def test_ctrl_c_n_est_pas_avale(self):
        import sys
        appels = []
        ancien = sys.__excepthook__
        sys.__excepthook__ = lambda *a: appels.append(a[0])
        try:
            self.kd.env["gerer_exception_non_geree"](KeyboardInterrupt, KeyboardInterrupt(), None)
        finally:
            sys.__excepthook__ = ancien
        self.assertEqual(appels, [KeyboardInterrupt])
        self.assertFalse(os.path.exists(self.log))


class _FauxQProcess:
    NotRunning, Starting, Running = 0, 1, 2
    FailedToStart, Crashed = 0, 1

    def __init__(self, etat=2):
        self.etat = etat
        self.appels = []

    def state(self):
        return self.etat

    def terminate(self):
        self.appels.append("terminate")

    def kill(self):
        self.appels.append("kill")

    def waitForFinished(self, ms):
        self.appels.append("wait")
        return False


class _Bouton:
    def __init__(self):
        self.actif = None

    def setEnabled(self, v):
        self.actif = v


class TestFermetureEtEchecDeDemarrage(unittest.TestCase):
    """Fenêtres : fermeture par Échap, et reprise après FailedToStart."""

    @classmethod
    def setUpClass(cls):
        cls.kd = EnvironnementKareDiag()
        cls.appels = []

        class FauxDialogue:
            def done(self, resultat):
                FauxDialogue.dernier = resultat

        cls.FauxDialogue = FauxDialogue
        cls.avertissements = []

        class FauxMessageBox:
            @staticmethod
            def warning(*args):
                TestFermetureEtEchecDeDemarrage.avertissements.append(args[1])

        cls.kd.env.update({"QDialog": FauxDialogue, "QProcess": _FauxQProcess,
                           "QMessageBox": FauxMessageBox})
        cls.kd.charger("DialogueAvecNettoyage")
        cls.kd.charger("arreter_outil_fermeture")

    def setUp(self):
        self.avertissements.clear()

    def test_echap_declenche_le_nettoyage(self):
        Base = self.kd.env["DialogueAvecNettoyage"]
        journal = []

        class Fenetre(Base):
            def nettoyer_a_la_fermeture(self):
                journal.append("nettoye")

        Fenetre().done(0)  # Échap → reject() → done()
        self.assertEqual(journal, ["nettoye"])
        self.assertEqual(self.FauxDialogue.dernier, 0)

    def test_croix_declenche_le_nettoyage_et_accepte(self):
        Base = self.kd.env["DialogueAvecNettoyage"]
        journal = []

        class Fenetre(Base):
            def nettoyer_a_la_fermeture(self):
                journal.append("nettoye")

        class Evenement:
            accepte = False

            def accept(self):
                self.accepte = True

        evt = Evenement()
        Fenetre().closeEvent(evt)
        self.assertEqual(journal, ["nettoye"])
        self.assertTrue(evt.accepte)

    def test_outil_deja_arrete_n_est_pas_retue(self):
        f = self.kd.env["arreter_outil_fermeture"]
        arrete = _FauxQProcess(etat=0)
        f(arrete, "PhotoRec")
        self.assertEqual(arrete.appels, [])
        actif = _FauxQProcess(etat=2)
        f(actif, "PhotoRec")
        self.assertEqual(actif.appels, ["terminate", "wait", "kill", "wait"])

    def _fenetre(self, **attributs):
        class Fenetre:
            def __init__(self):
                self.journal = []
                for k, v in attributs.items():
                    setattr(self, k, v)

            def logg(self, texte):
                self.journal.append(texte)

        return Fenetre()

    def test_photorec_ne_demarre_pas_boutons_rendus(self):
        f = methode_de_classe(self.kd, "KRecuperationWindow", "erreur_processus")
        fen = self._fenetre(process=object(), btn_photorec=_Bouton(), btn_arreter=_Bouton())
        f(fen, _FauxQProcess.FailedToStart)
        self.assertIsNone(fen.process)
        self.assertTrue(fen.btn_photorec.actif)
        self.assertFalse(fen.btn_arreter.actif)
        self.assertEqual(len(self.avertissements), 1)

    def test_photorec_autre_erreur_ne_touche_pas_aux_boutons(self):
        f = methode_de_classe(self.kd, "KRecuperationWindow", "erreur_processus")
        courant = object()
        fen = self._fenetre(process=courant, btn_photorec=_Bouton(), btn_arreter=_Bouton())
        f(fen, _FauxQProcess.Crashed)  # « finished » suivra et fera le ménage
        self.assertIs(fen.process, courant)
        self.assertIsNone(fen.btn_photorec.actif)
        self.assertEqual(self.avertissements, [])

    def test_ddrescue_ne_demarre_pas_boutons_rendus(self):
        f = methode_de_classe(self.kd, "KClonageWindow", "erreur_processus")
        fen = self._fenetre(process=object(), btn_lancer=_Bouton(),
                            btn_arreter=_Bouton(), combo_mode=_Bouton())
        f(fen, _FauxQProcess.FailedToStart)
        self.assertIsNone(fen.process)
        self.assertTrue(fen.btn_lancer.actif)
        self.assertFalse(fen.btn_arreter.actif)
        self.assertTrue(fen.combo_mode.actif)

    def test_empreinte_ne_demarre_pas_bouton_rendu(self):
        f = methode_de_classe(self.kd, "KClonageWindow", "erreur_empreinte")
        fen = self._fenetre(process_empreinte=object(), btn_verif_empreinte=_Bouton())
        f(fen, _FauxQProcess.FailedToStart)
        self.assertIsNone(fen.process_empreinte)
        self.assertTrue(fen.btn_verif_empreinte.actif)


JOURNAL_EXEMPLE = """# Mapfile. Created by GNU ddrescue version 1.27
# Command line: ddrescue /dev/sdb /dev/sdc carte.log
# Start time:   2026-12-07 18:00:00
# Current time: 2026-12-07 18:10:00
# Copying non-tried blocks... Pass 1 (forwards)
# current_pos  current_status  current_pass
0x40000000     ?               1
#      pos        size  status
0x00000000  0x30000000  +
0x30000000  0x00001000  -
0x30001000  0x0FFFF000  ?
"""


class TestJournalDdrescue(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import contextlib as _c, hashlib as _h
        cls.kd = EnvironnementKareDiag()
        cls.kd.env.update({"hashlib": _h, "contextlib": _c, "pwd": pwd,
                           "HISTORY_DIR": "/n/existe/pas"})
        for nom in ("est_root", "uid_proprietaire_original",
                    "en_tant_qu_utilisateur_original",
                    "rendre_dossier_historique_a_utilisateur",
                    "cle_clonage", "analyser_journal_ddrescue",
                    "taille_humaine", "bilan_clonage",
                    "decision_reprise", "identite_source_clonage",
                    "preparer_journal_clonage", "lire_etat_journal_clonage",
                    "supprimer_journal_clonage", "identite_depuis_lsblk",
                    "identite_destination_clonage", "identite_peripherique",
                    "empreinte_debut_source", "source_modifiee",
                    "chemin_empreinte", "lire_empreinte_clonage",
                    "ecrire_empreinte_clonage", "TAILLE_EMPREINTE_SOURCE"):
            cls.kd.charger(nom)
        cls.kd.env["stat"] = __import__("stat")
        cls.kd.env["re"] = __import__("re")

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.kd.env["DOSSIER_CLONAGES"] = os.path.join(self.d, "clonages")

    def tearDown(self):
        subprocess.run(["rm", "-rf", self.d], check=True)

    def test_bilan_clonage(self):
        analyser = self.kd.env["analyser_journal_ddrescue"]
        f = self.kd.env["bilan_clonage"]
        entete = "0x0 + 1\n"
        self.assertIsNone(f(analyser(entete + "0x0 0x800000 +\n")))
        avis = f(analyser(entete + "0x0 0x700000 +\n0x700000 0x100000 -\n"))
        self.assertIn("1.0 Mo", avis)
        self.assertIn("87.50 %", avis)
        self.assertIn("Gardez le disque d'origine", avis)
        # Un seul secteur perdu sur 1 To : jamais « 100 % ».
        avis = f({"recupere": 10**12 - 512, "total": 10**12})
        self.assertIn("512 o", avis)
        self.assertIn("99.99 %", avis)
        self.assertIn("ne peut pas", f(None))  # journal illisible

    def test_clonage_incomplet_n_est_pas_interrompu(self):
        analyser = self.kd.env["analyser_journal_ddrescue"]
        f = self.kd.env["decision_reprise"]
        debut = "0x0 + 1\n0x0 0x700000 +\n0x700000 0x80000 -\n0x780000 0x80000 "
        self.assertEqual(f(analyser(debut + "-\n"), True, True), "incomplet")
        for statut in "?*/":  # ddrescue a encore des essais à faire
            self.assertEqual(f(analyser(debut + statut + "\n"), True, True),
                             "reprise_possible", statut)
        self.assertEqual(f(analyser(debut + "-\n"), False, True), "journal_orphelin")

    def test_analyse_du_journal(self):
        etat = self.kd.env["analyser_journal_ddrescue"](JOURNAL_EXEMPLE)
        self.assertEqual(etat["recupere"], 0x30000000)
        self.assertEqual(etat["total"], 0x30000000 + 0x1000 + 0x0FFFF000)

    def test_journal_vide_ou_illisible(self):
        f = self.kd.env["analyser_journal_ddrescue"]
        self.assertIsNone(f(""))
        self.assertIsNone(f("# seulement un commentaire\n"))
        self.assertIsNone(f("0x0 ? 1\n"))
        self.assertIsNone(f("n'importe quoi\ntrois mots ici\nab cd ef\n"))

    def test_decisions(self):
        f = self.kd.env["decision_reprise"]
        partiel = {"recupere": 10, "total": 100}
        complet = {"recupere": 100, "total": 100}
        self.assertEqual(f(None, True, True), "neuf")
        self.assertEqual(f(partiel, True, True), "reprise_possible")
        self.assertEqual(f(partiel, True, False), "reprise_possible")
        self.assertEqual(f(complet, True, True), "termine")
        # image supprimée entre-temps : le journal mentirait à ddrescue
        self.assertEqual(f(partiel, False, True), "journal_orphelin")
        # destination = disque : pas d'image à retrouver
        self.assertEqual(f(partiel, False, False), "reprise_possible")

    def test_cle_stable_et_discriminante(self):
        f = self.kd.env["cle_clonage"]
        a = f("bloc:S1", "bloc:S2", 1000)
        self.assertEqual(a, f("bloc:S1", "bloc:S2", 1000))
        self.assertEqual(len(a), 16)
        for autre in (f("bloc:S1", "bloc:S3", 1000),    # autre destination
                      f("bloc:S9", "bloc:S2", 1000),    # autre source
                      f("bloc:S2", "bloc:S1", 1000),    # sens inversé
                      f("bloc:S1", "bloc:S2", 2000)):   # autre taille
            self.assertNotEqual(a, autre)

    def test_identite_avec_serie_ne_depend_pas_du_nom(self):
        f = self.kd.env["identite_depuis_lsblk"]
        ligne = "WD-WMAYUA987236  500107862016 WDC\\x20WD5000AAKX\n"
        self.assertEqual(f("/dev/sda", ligne), f("/dev/sdb", ligne))

    def test_identite_sans_serie_depend_du_nom(self):
        f = self.kd.env["identite_depuis_lsblk"]
        ligne = "  16008609792 USB\\x20DISK\n"
        self.assertNotEqual(f("/dev/sdb", ligne), f("/dev/sdc", ligne))

    def test_identite_wwn_seul_suffit(self):
        f = self.kd.env["identite_depuis_lsblk"]
        ligne = " 0x5000c5000000abcd 500107862016 DISQUE\n"
        self.assertEqual(f("/dev/sda", ligne), f("/dev/sdz", ligne))

    def test_identite_lsblk_muet(self):
        f = self.kd.env["identite_depuis_lsblk"]
        self.assertIn("/dev/sda", f("/dev/sda", ""))

    def test_empreinte_du_debut_de_la_source(self):
        f = self.kd.env["empreinte_debut_source"]
        img = os.path.join(self.d, "src.img")
        with open(img, "wb") as fh:
            fh.write(b"A" * 5000)
        a = f(img)
        self.assertEqual(len(a), 64)
        with open(img, "r+b") as fh:
            fh.write(b"B")
        self.assertNotEqual(a, f(img))
        self.assertIsNone(f(os.path.join(self.d, "inexistante")))

    def test_source_modifiee(self):
        f = self.kd.env["source_modifiee"]
        self.assertFalse(f("a" * 64, "a" * 64))
        self.assertTrue(f("a" * 64, "b" * 64))
        self.assertFalse(f(None, "b" * 64))   # pas d'empreinte enregistrée
        self.assertFalse(f("a" * 64, None))   # source illisible

    def test_empreinte_enregistree_puis_supprimee_avec_le_journal(self):
        src = os.path.join(self.d, "src.img")
        open(src, "w").close()
        journal, _ = self.kd.env["preparer_journal_clonage"](src, "/dev/sdc", 0)
        empreinte = "c" * 64
        self.assertIsNone(self.kd.env["ecrire_empreinte_clonage"](journal, empreinte))
        self.assertEqual(self.kd.env["lire_empreinte_clonage"](journal), empreinte)
        self.assertIsNone(self.kd.env["supprimer_journal_clonage"](journal))
        self.assertIsNone(self.kd.env["lire_empreinte_clonage"](journal))

    def test_empreinte_corrompue_ignoree(self):
        src = os.path.join(self.d, "src.img")
        open(src, "w").close()
        journal, _ = self.kd.env["preparer_journal_clonage"](src, "/dev/sdc", 0)
        with open(self.kd.env["chemin_empreinte"](journal), "w") as fh:
            fh.write("n'importe quoi")
        self.assertIsNone(self.kd.env["lire_empreinte_clonage"](journal))

    def test_identite_d_une_image_change_si_elle_change(self):
        f = self.kd.env["identite_source_clonage"]
        img = os.path.join(self.d, "src.img")
        with open(img, "wb") as fh:
            fh.write(b"abc")
        avant = f(img)
        os.utime(img, ns=(10**18, 10**18))
        self.assertNotEqual(avant, f(img))

    def test_preparation_et_lecture(self):
        f = self.kd.env["preparer_journal_clonage"]
        src = os.path.join(self.d, "src.img")
        open(src, "w").close()
        journal, erreur = f(src, "/dev/sdc", 0)
        self.assertIsNone(erreur)
        self.assertTrue(os.path.isdir(self.kd.env["DOSSIER_CLONAGES"]))
        self.assertTrue(os.path.basename(journal).startswith("ddrescue_"))
        self.assertIsNone(self.kd.env["lire_etat_journal_clonage"](journal))
        with open(journal, "w") as fh:
            fh.write(JOURNAL_EXEMPLE)
        self.assertIsNotNone(self.kd.env["lire_etat_journal_clonage"](journal))
        self.assertIsNone(self.kd.env["supprimer_journal_clonage"](journal))
        self.assertIsNone(self.kd.env["supprimer_journal_clonage"](journal))  # déjà absent
        self.assertFalse(os.path.exists(journal))

    def test_dossier_clonages_lien_symbolique_refuse(self):
        cible = os.path.join(self.d, "ailleurs")
        os.makedirs(cible)
        os.symlink(cible, self.kd.env["DOSSIER_CLONAGES"])
        src = os.path.join(self.d, "src.img")
        open(src, "w").close()
        journal, erreur = self.kd.env["preparer_journal_clonage"](src, "/dev/sdc", 0)
        self.assertIsNone(journal)
        self.assertIn("pas un dossier ordinaire", erreur)

    def test_journal_lien_symbolique_supprime_sans_toucher_la_cible(self):
        f = self.kd.env["preparer_journal_clonage"]
        src = os.path.join(self.d, "src.img")
        open(src, "w").close()
        journal, _ = f(src, "/dev/sdc", 0)
        secret = os.path.join(self.d, "secret.txt")
        with open(secret, "w") as fh:
            fh.write("A")
        os.symlink(secret, journal)
        journal2, erreur = f(src, "/dev/sdc", 0)
        self.assertIsNone(erreur)
        self.assertEqual(journal, journal2)
        self.assertFalse(os.path.lexists(journal))
        with open(secret) as fh:
            self.assertEqual(fh.read(), "A")


class TestOrdreDuClonage(unittest.TestCase):
    def test_demontage_apres_la_confirmation(self):
        """Annuler à la confirmation ne doit rien démonter."""
        with open(MODULE, encoding="utf-8") as f:
            arbre = ast.parse(f.read())
        for noeud in arbre.body:
            if isinstance(noeud, ast.ClassDef) and noeud.name == "KClonageWindow":
                for m in noeud.body:
                    if isinstance(m, ast.FunctionDef) and m.name == "lancer_clonage":
                        source = ast.unparse(m)
                        self.assertLess(source.index("Confirmation critique"),
                                        source.index("demonter_destination"))
                        return
        self.fail("lancer_clonage introuvable")


class TestDisquesSousJacents(unittest.TestCase):
    """Un volume LVM ou LUKS repose sur un disque : même disque = collision."""

    @classmethod
    def setUpClass(cls):
        cls.kd = EnvironnementKareDiag()
        cls.f = staticmethod(cls.kd.charger("disques_de_sortie_lsblk"))

    def test_partition_simple(self):
        sortie = "sdb1 part\nsdb disk\n"
        self.assertEqual(self.f(sortie), {"/dev/sdb"})

    def test_volume_lvm_sur_partition(self):
        sortie = "vg-home lvm\nsdb2 part\nsdb disk\n"
        self.assertEqual(self.f(sortie), {"/dev/sdb"})

    def test_luks_sur_lvm_sur_deux_disques(self):
        sortie = ("home_crypt crypt\nvg-home lvm\nsdb2 part\nsdb disk\n"
                  "sdc1 part\nsdc disk\n")
        self.assertEqual(self.f(sortie), {"/dev/sdb", "/dev/sdc"})

    def test_disque_entier_et_image_boucle(self):
        self.assertEqual(self.f("sda disk\n"), {"/dev/sda"})
        self.assertEqual(self.f("loop0 loop\n"), {"/dev/loop0"})

    def test_sortie_vide_ou_bruit(self):
        self.assertEqual(self.f(""), set())
        self.assertEqual(self.f("ligne\n\n"), set())


class TestNettoyageSortieTerminal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kd = EnvironnementKareDiag()
        cls.f = staticmethod(cls.kd.charger("nettoyer_sortie_terminal"))

    def test_deplacement_curseur_ddrescue(self):
        brut = "\x1b[A\x1b[A\x1b[A     ipos:   7751 MB"
        self.assertEqual(self.f(brut), "     ipos:   7751 MB")

    def test_codes_photorec(self):
        brut = "\x1b[39;49m\x1b[37m\x1b[40m\x1b[H\x1b[2Jdpng: 13 recovered\x1b[?1049l\x1b[23;0;0t"
        self.assertEqual(self.f(brut), "dpng: 13 recovered")

    def test_texte_normal_et_accents_intacts(self):
        texte = "Fichiers rendus à l'utilisateur d'origine (uid 1000).\n"
        self.assertEqual(self.f(texte), texte)

    def test_retour_chariot_conserve(self):
        self.assertEqual(self.f("a\rb\n"), "a\rb\n")


class TestServicesEnEchec(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kd = EnvironnementKareDiag()
        for nom in ("UNITS_FAUX_POSITIF_LIVE", "SUFFIXES_UNITE_SYSTEMD",
                    "unite_faux_positif_live", "nom_unite_systemd",
                    "services_en_echec", "MOTIF_FAUX_POSITIF_LIVE"):
            cls.kd.charger(nom)
        cls.f = staticmethod(cls.kd.env["services_en_echec"])

    def test_puce_de_systemd_n_est_pas_un_nom(self):
        sortie = "\u25cf cups.service loaded failed failed CUPS\n"
        self.assertEqual(self.f(sortie), (["cups.service"], 0))

    def test_unites_live_ignorees_mais_comptees(self):
        sortie = ("\u25cf casper-md5check.service loaded failed failed x\n"
                  "\u25cf live-tools.service loaded failed failed y\n"
                  "\u25cf ssh.service loaded failed failed z\n")
        self.assertEqual(self.f(sortie), (["ssh.service"], 2))

    def test_sortie_vide(self):
        self.assertEqual(self.f(""), ([], 0))

    def test_journal_live_tools_reconnu(self):
        motif = self.kd.env["MOTIF_FAUX_POSITIF_LIVE"]
        self.assertTrue(motif.search("systemd[1]: live-tools.service: Failed"))
        self.assertFalse(motif.search("systemd[1]: cups.service: Failed"))


class TestEffacementSignatures(unittest.TestCase):
    """Le script d'effacement signale ses échecs et nettoie vraiment."""

    @classmethod
    def setUpClass(cls):
        cls.kd = EnvironnementKareDiag()
        cls.script = cls.kd.charger("SCRIPT_EFFACER_SIGNATURES")

    def _lancer(self, cible):
        return subprocess.run(["bash", "-c", self.script, "test", cible],
                              capture_output=True, text=True)

    def test_syntaxe(self):
        r = subprocess.run(["bash", "-n", "-c", self.script],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_cible_inexistante_est_un_echec(self):
        if not os.path.exists("/usr/sbin/wipefs"):
            self.skipTest("wipefs absent")
        r = self._lancer("/dev/kare-inexistant")
        self.assertNotEqual(r.returncode, 0)

    def test_signature_effacee_sur_fichier(self):
        if not (os.path.exists("/usr/sbin/wipefs")
                and os.path.exists("/usr/sbin/mkfs.ext4")):
            self.skipTest("wipefs ou mkfs.ext4 absent")
        with tempfile.TemporaryDirectory() as d:
            image = os.path.join(d, "disque.img")
            with open(image, "wb") as f:
                f.truncate(16 * 1024 * 1024)
            subprocess.run(["mkfs.ext4", "-F", "-q", image], check=True)
            avant = subprocess.run(["wipefs", image], capture_output=True, text=True)
            self.assertIn("ext4", avant.stdout)
            r = self._lancer(image)
            self.assertEqual(r.returncode, 0, r.stderr)
            apres = subprocess.run(["wipefs", image], capture_output=True, text=True)
            self.assertEqual(apres.stdout.strip(), "")


class TestFormatageEtImages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kd = EnvironnementKareDiag()
        cls.script_formatage = staticmethod(cls.kd.charger("script_formatage"))
        cls.source_findmnt = staticmethod(
            cls.kd.charger("peripherique_de_sortie_findmnt"))
        cls.kd.env["stat"] = __import__("stat")
        cls.kd.charger("disques_de_sortie_lsblk")
        cls.kd.charger("disques_sous_jacents")
        cls.disques_du_chemin = staticmethod(cls.kd.charger("disques_du_chemin"))

    def test_script_formatage_syntaxe_et_argument(self):
        for type_p, mkfs in (("ext4", 'mkfs.ext4 -F -L KAREDIAG "/dev/$part"'),
                             ("ntfs", 'mkfs.ntfs -f -L KAREDIAG "/dev/$part"'),
                             ("ntfs", 'mkfs.exfat -L KAREDIAG "/dev/$part"'),
                             ("fat32", 'mkfs.fat -F32 -n KAREDIAG "/dev/$part"')):
            script = self.script_formatage(type_p, mkfs)
            r = subprocess.run(["bash", "-n", "-c", script],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('DISQUE="$1"', script)
            self.assertIn(mkfs, script)

    def test_formatage_efface_partitions_avant_table(self):
        script = self.script_formatage("ext4", "true")
        self.assertLess(script.index('wipefs -a "$p"'),
                        script.index('wipefs -a "$DISQUE"'))

    def test_findmnt_source_simple(self):
        self.assertEqual(self.source_findmnt("/dev/sdb1\n"), "/dev/sdb1")

    def test_findmnt_btrfs_sous_volume(self):
        self.assertEqual(self.source_findmnt("/dev/sda2[/@home]\n"), "/dev/sda2")

    def test_findmnt_sans_peripherique(self):
        self.assertEqual(self.source_findmnt("tmpfs\n"), "")
        self.assertEqual(self.source_findmnt(""), "")

    def test_chemin_inexistant(self):
        self.assertEqual(self.disques_du_chemin("/chemin/inexistant/kare"), set())


class TestSystemeActifNonRemonte(unittest.TestCase):
    def test_garde_avant_le_remontage(self):
        """Zone 17 : un disque portant le système actif n'est jamais remonté."""
        with open(MODULE, encoding="utf-8") as f:
            arbre = ast.parse(f.read())
        for noeud in arbre.body:
            if isinstance(noeud, ast.ClassDef) and noeud.name == "KSauvetageWindow":
                for m in noeud.body:
                    if isinstance(m, ast.FunctionDef) and m.name == "monter_lecture_seule":
                        source = ast.unparse(m)
                        self.assertLess(source.index("device_contient_systeme"),
                                        source.index("remount,ro"))
                        return
        self.fail("monter_lecture_seule introuvable")


class TestLigneAvertissementJournal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kd = EnvironnementKareDiag()
        cls.kd.charger("COULEUR_AVERTISSEMENT_JOURNAL")
        cls.f = staticmethod(cls.kd.charger("html_ligne_avertissement"))

    def test_orange_et_gras(self):
        html = self.f("patientez...")
        self.assertIn("#f5a623", html)
        self.assertIn("bold", html)
        self.assertIn("patientez...", html)

    def test_ni_rouge_ni_html_injecte(self):
        html = self.f("a <b>&</b>")
        self.assertNotIn("<b>", html)
        self.assertIn("&lt;b&gt;&amp;&lt;/b&gt;", html)
        self.assertNotIn("red", html.lower())


class TestElevationRefusee(unittest.TestCase):
    """Quand ouvrir la fenêtre restreinte après la tentative pkexec."""

    @classmethod
    def setUpClass(cls):
        cls.kd = EnvironnementKareDiag()
        cls.kd.charger("CODES_PKEXEC_ELEVATION_REFUSEE")
        cls.kd.charger("elevation_refusee")

    def test_refus_ou_fenetre_fermee(self):
        f = self.kd.env["elevation_refusee"]
        self.assertTrue(f(126))
        self.assertTrue(f(127))

    def test_fermeture_normale_ou_plantage_ne_relance_pas(self):
        f = self.kd.env["elevation_refusee"]
        self.assertFalse(f(0))
        self.assertFalse(f(1))
        self.assertFalse(f(-11))


class TestRobustesseAffichage(unittest.TestCase):
    """Cas limites qui faisaient planter des fenêtres."""

    @classmethod
    def setUpClass(cls):
        cls.kd = EnvironnementKareDiag()

    def test_tendance_sans_score_exploitable(self):
        f = methode_de_classe(self.kd, "KAuditCompareWindow", "generer_tendance") \
            if self._classe_existe("KAuditCompareWindow") else None
        if f is None:
            self.skipTest("classe d'audit introuvable")

        class Texte:
            contenu = ""
            def setPlainText(self, t):
                self.contenu = t

        class Fenetre:
            audits = [{"date": "2026-12-10", "score": "abc"}]
            txt_tendance = Texte()
        f(Fenetre)
        self.assertIn("minimum 0", Fenetre.txt_tendance.contenu)

    def _classe_existe(self, nom):
        return any(isinstance(n, ast.ClassDef) and n.name == nom
                   for n in self.kd.arbre.body)


class TestProprietaireOriginal(unittest.TestCase):
    """Identification de l'utilisateur d'origine (chown des sorties)."""

    @classmethod
    def setUpClass(cls):
        cls.kd = EnvironnementKareDiag()
        cls.kd.charger("uid_proprietaire_original")
        cls.kd.env["pwd"] = pwd

    def test_pkexec_uid_reconnu(self):
        f = self.kd.env["uid_proprietaire_original"]
        sauves = {v: os.environ.get(v) for v in ("PKEXEC_UID", "SUDO_UID")}
        try:
            os.environ["PKEXEC_UID"] = str(os.getuid())
            attendu = (os.getuid(), pwd.getpwuid(os.getuid()).pw_gid)
            self.assertEqual(f(), attendu)
        finally:
            for v, ancien in sauves.items():
                if ancien is None:
                    os.environ.pop(v, None)
                else:
                    os.environ[v] = ancien

    def test_valeur_non_numerique_rejetee(self):
        f = self.kd.env["uid_proprietaire_original"]
        sauves = {v: os.environ.get(v) for v in ("PKEXEC_UID", "SUDO_UID")}
        try:
            os.environ["PKEXEC_UID"] = "pas_un_nombre"
            os.environ.pop("SUDO_UID", None)
            self.assertIsNone(f())
        finally:
            for v, ancien in sauves.items():
                if ancien is None:
                    os.environ.pop(v, None)
                else:
                    os.environ[v] = ancien

    def test_absent_renvoie_none(self):
        f = self.kd.env["uid_proprietaire_original"]
        sauves = {v: os.environ.get(v) for v in ("PKEXEC_UID", "SUDO_UID")}
        try:
            for v in sauves:
                os.environ.pop(v, None)
            self.assertIsNone(f())
        finally:
            for v, ancien in sauves.items():
                if ancien is not None:
                    os.environ[v] = ancien


class TestDossierCreeParDialogue(unittest.TestCase):
    """Détection des dossiers créés par le dialogue « Parcourir » (chown)."""

    @classmethod
    def setUpClass(cls):
        cls.kd = EnvironnementKareDiag()
        cls.kd.charger("dossier_cree_par_dialogue")

    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        subprocess.run(["rm", "-rf", self.d], check=True)

    def test_dossier_apparu_pendant_le_dialogue(self):
        f = self.kd.env["dossier_cree_par_dialogue"]
        instant_avant = time.time()
        nouveau = os.path.join(self.d, "nouveau")
        os.makedirs(nouveau)
        self.assertTrue(f(nouveau, instant_avant))
        self.assertTrue(f(nouveau, 0))

    def test_dossier_preexistant_non_signale(self):
        f = self.kd.env["dossier_cree_par_dialogue"]
        self.assertFalse(f(self.d, time.time() + 3600))

    def test_fichier_et_chemin_absent_rejetes(self):
        f = self.kd.env["dossier_cree_par_dialogue"]
        fichier = os.path.join(self.d, "fichier.txt")
        open(fichier, "w").close()
        self.assertFalse(f(fichier, 0))
        self.assertFalse(f(os.path.join(self.d, "absent"), 0))


class TestSensors3Conf(unittest.TestCase):
    """Zone 15 : lecture des libellés et ratios de /etc/sensors3.conf."""

    @classmethod
    def setUpClass(cls):
        cls.kd = EnvironnementKareDiag()
        cls.kd.env["ast"] = ast
        cls.kd.charger("evaluer_expression_arithmetique")
        cls.kd.charger("lire_rails_sensors3_conf")

    def lire(self, contenu):
        f = self.kd.env["lire_rails_sensors3_conf"]
        with tempfile.NamedTemporaryFile("w", suffix=".conf",
                                         delete=False) as tmp:
            tmp.write(contenu)
            chemin = tmp.name
        try:
            return f(chemin)
        finally:
            os.unlink(chemin)

    def test_labels_et_ratios(self):
        rails = self.lire(
            'chip "it8620-*"\n'
            '    label in2 "+12V"\n'
            '    compute in2 @*6.0, @/6.0\n'
            '    label in3 "+5V"\n'
            '    compute in3 @*2.5, @/2.5\n')
        self.assertEqual(rails["it8620"]["in2"], ("+12V", 6.0, None))
        self.assertEqual(rails["it8620"]["in3"], ("+5V", 2.5, None))

    def test_expression_suspecte_rejetee(self):
        rails = self.lire(
            'chip "it8620-*"\n'
            '    compute in2 @*__import__("os"), @/1\n')
        self.assertEqual(rails, {})

    def test_puissance_geante_ne_gele_plus(self):
        # Avec l'ancien eval(), cette ligne bloquait le programme.
        debut = time.time()
        rails = self.lire(
            'chip "it8620-*"\n'
            '    compute in2 @*9**9**9**9, @/1\n')
        self.assertEqual(rails, {})
        self.assertLess(time.time() - debut, 2)

    def test_evaluation_arithmetique(self):
        f = self.kd.env["evaluer_expression_arithmetique"]
        self.assertEqual(f("1*6.0"), 6.0)
        self.assertEqual(f("(1+1.1/1)*2"), 4.2)
        self.assertEqual(f("-1/4"), -0.25)
        for mauvais in ("9**9", "1/0", "__import__('os')", "1 2", "", "()",
                        "a+1", "1;2", "9" * 201, "(" * 150 + "1" + ")" * 150):
            self.assertIsNone(f(mauvais), mauvais)

    def test_ratio_nul_negatif_ou_infini_ecarte(self):
        for expr in ("@*0", "-@*2", "@*" + "9" * 190 + "*" + "9" * 5):
            rails = self.lire('chip "x-*"\n    compute in1 %s, @/1\n' % expr)
            self.assertEqual(rails, {}, expr)

    def test_fichier_absent(self):
        f = self.kd.env["lire_rails_sensors3_conf"]
        self.assertEqual(f("/n/existe/pas.conf"), {})


class FauxSubprocess:
    """Simule lsblk/umount/swapoff pour une partition montée plusieurs fois."""

    class _Res:
        def __init__(self, sortie="", code=0):
            self.stdout, self.stderr, self.returncode = sortie, "", code

    def __init__(self, montages, swap=False):
        self.montages = list(montages)
        self.swap = swap
        self.appels = []

    def run(self, commande, **kw):
        self.appels.append(commande)
        if commande[0] == "lsblk":
            options, colonne, cible = commande[1], commande[2], commande[3]
            if colonne == "NAME":
                # Comme le vrai lsblk : le disque, puis ses partitions.
                return self._Res("sdz\nsdz1\n")
            if colonne == "MOUNTPOINTS":
                seul = "d" in options
                if cible == "/dev/sdz" and seul:
                    return self._Res("\n")  # le disque lui-même n'est pas monté
                if self.swap:
                    return self._Res("[SWAP]\n")
                # Sans -d, lsblk sur le disque renvoie aussi ses partitions.
                return self._Res("\\x0a".join(self.montages) + "\n")
        if "umount" in commande:
            if commande[-1] == "/dev/sdz":
                return self._Res("", 32)  # « non monté »
            if self.montages:
                self.montages.pop()
            return self._Res()
        if "swapoff" in commande:
            self.swap = False
            return self._Res()
        return self._Res()


class TestDemontageMontagesMultiples(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kd = EnvironnementKareDiag()
        for nom in ("decoder_lsblk", "liste_points_montage", "prefixe_privilege",
                    "points_montage_partition", "MAX_DEMONTAGES_PAR_PARTITION",
                    "demonter_chemin", "demonter_destination"):
            cls.kd.charger(nom)
        cls.kd.env["time"] = type("T", (), {"sleep": staticmethod(lambda s: None)})
        cls.kd.env["prefixe_privilege"] = lambda: []

    def lancer(self, faux):
        self.kd.env["subprocess"] = faux
        try:
            return self.kd.env["demonter_destination"]("/dev/sdz")
        finally:
            self.kd.env["subprocess"] = subprocess

    def test_partition_montee_trois_fois_entierement_demontee(self):
        faux = FauxSubprocess(["/mnt/a", "/mnt/b", "/mnt/c"])
        self.assertEqual(self.lancer(faux), [])
        self.assertEqual(faux.montages, [])
        self.assertEqual(sum(1 for c in faux.appels if "umount" in c), 3)

    def test_le_disque_entier_n_est_jamais_demonte(self):
        faux = FauxSubprocess(["/mnt/a"])
        self.assertEqual(self.lancer(faux), [])
        self.assertFalse(any(c[-1] == "/dev/sdz" for c in faux.appels
                             if "umount" in c))

    def test_partition_non_montee_ne_demonte_rien(self):
        faux = FauxSubprocess([])
        self.assertEqual(self.lancer(faux), [])
        self.assertFalse(any("umount" in c for c in faux.appels))

    def test_swap_desactive(self):
        faux = FauxSubprocess([], swap=True)
        self.assertEqual(self.lancer(faux), [])
        self.assertTrue(any("swapoff" in c for c in faux.appels))


class TestCopieParBlocs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kd = EnvironnementKareDiag()
        import shutil as _shutil
        cls.kd.env["shutil"] = _shutil
        cls.kd.charger("TAILLE_BLOC_COPIE")
        cls.kd.env["errno"] = errno
        cls.kd.charger("OCTETS_AVANT_ECRITURE_REELLE")
        cls.kd.charger("ecrire_reellement")
        cls.f = staticmethod(cls.kd.charger("copier_fichier_par_blocs"))

    def setUp(self):
        self.dossier = tempfile.mkdtemp()
        self.source = os.path.join(self.dossier, "source.bin")
        self.donnees = os.urandom(10_000)
        with open(self.source, "wb") as f:
            f.write(self.donnees)
        os.utime(self.source, (1_000_000_000, 1_000_000_000))
        self.cible = os.path.join(self.dossier, "cible.bin")

    def test_copie_complete_et_date_conservee(self):
        self.assertTrue(self.f(self.source, self.cible, taille_bloc=1024))
        with open(self.cible, "rb") as f:
            self.assertEqual(f.read(), self.donnees)
        self.assertEqual(int(os.stat(self.cible).st_mtime), 1_000_000_000)

    def test_interface_rendue_entre_les_blocs(self):
        appels = []
        self.f(self.source, self.cible, apres_bloc=lambda: appels.append(1),
               taille_bloc=1024)
        self.assertEqual(len(appels), 10)  # 10 000 octets / 1 024

    def test_arret_en_cours_de_copie_supprime_le_fichier_incomplet(self):
        compteur = []

        def arret():
            compteur.append(1)
            return len(compteur) >= 3

        self.assertFalse(self.f(self.source, self.cible, doit_arreter=arret,
                                taille_bloc=1024))
        self.assertFalse(os.path.exists(self.cible))
        self.assertTrue(os.path.exists(self.source))

    def test_ne_remplace_jamais_un_fichier_existant(self):
        with open(self.cible, "wb") as f:
            f.write(b"precieux")
        with self.assertRaises(FileExistsError):
            self.f(self.source, self.cible)
        with open(self.cible, "rb") as f:
            self.assertEqual(f.read(), b"precieux")


class TestSuiviSmart(unittest.TestCase):
    """Zone 14 : état réel des tests SMART et durées lisibles."""

    @classmethod
    def setUpClass(cls):
        cls.kd = EnvironnementKareDiag()
        cls.kd.env["json"] = json
        cls.f = staticmethod(cls.kd.charger("analyser_etat_autotest"))
        cls.duree = staticmethod(cls.kd.charger("duree_lisible"))
        cls.texte = staticmethod(cls.kd.charger("texte_suivi_smart"))

    def ata(self, valeur):
        return self.f(json.dumps(
            {"ata_smart_data": {"self_test": {"status": {"value": valeur}}}}))

    def test_ata(self):
        self.assertEqual((self.ata(249)["etat"], self.ata(249)["reste"]), ("en_cours", 90))
        self.assertEqual(self.ata(0)["etat"], "reussi")
        self.assertEqual(self.ata(25)["etat"], "arrete")
        self.assertEqual(self.ata(0x21)["etat"], "interrompu")
        self.assertEqual(self.ata(0x79)["etat"], "echec")

    def test_nvme(self):
        def nvme(operation, resultat=0, fait=0):
            return self.f(json.dumps({"nvme_self_test_log": {
                "current_self_test_operation": {"value": operation},
                "current_self_test_completion_percent": fait,
                "table": [{"self_test_result": {"value": resultat}}]}}))
        self.assertEqual((nvme(2, fait=12)["etat"], nvme(2, fait=12)["reste"]), ("en_cours", 88))
        self.assertEqual(nvme(0)["etat"], "reussi")
        self.assertEqual(nvme(0, 1)["etat"], "arrete")
        self.assertEqual(nvme(0, 7)["etat"], "echec")

    def test_reponse_illisible_jamais_prise_pour_un_succes(self):
        for sortie in ("", "pas du json", "[]", "{}", '{"nvme_self_test_log": {}}', None):
            self.assertIsNone(self.f(sortie)["etat"])

    def test_durees(self):
        self.assertEqual(self.duree(18000), "5 h 00 min")
        self.assertEqual(self.duree(125), "2 min 05 s")
        self.assertEqual(self.duree(-3), "0 s")

    def test_duree_ecoulee_sans_releve_n_annonce_pas_un_succes(self):
        test = {"nom": "/dev/sdb", "type": "test étendu", "fin": 10,
                "etat": "en_cours", "reste": None}
        self.assertNotIn("terminé", self.texte(test, 20)[0])


class TestAuditPartitionsLive(unittest.TestCase):
    """Un support Live plein à 100 % n'est pas une alerte d'espace disque."""

    SORTIE_ZORIN_LIVE = (
        "Filesystem     Type     1024-blocks    Used Available Capacity Mounted on\n"
        "/dev/loop0     squashfs     3000000 3000000         0     100% /rofs\n"
        "efivarfs       efivarfs         256     166        86      66% /sys/firmware/efi/efivars\n"
        "/dev/sdb1      iso9660      4000000 4000000         0     100% /cdrom\n"
        "/dev/sdb3      ext4        11000000   40000  10400000       1% /var/log\n"
        "/dev/sda1      ext4       480000000   90000 455000000       1% /media/zorin/KAREDIAG\n"
        "/dev/nvme0n1p2 ext4       240000000 36000000 192000000     16% /\n"
    )

    @classmethod
    def setUpClass(cls):
        cls.kd = EnvironnementKareDiag()
        cls.kd.charger("FS_IGNORES_AUDIT_ESPACE")
        cls.f = staticmethod(cls.kd.charger("partitions_depuis_df"))

    def test_support_live_et_pseudo_systemes_ignores(self):
        points = [p["mountpoint"] for p in self.f(self.SORTIE_ZORIN_LIVE)]
        self.assertNotIn("/cdrom", points)
        self.assertNotIn("/rofs", points)
        self.assertNotIn("/sys/firmware/efi/efivars", points)

    def test_vraies_partitions_conservees(self):
        points = [p["mountpoint"] for p in self.f(self.SORTIE_ZORIN_LIVE)]
        self.assertEqual(points, ["/var/log", "/media/zorin/KAREDIAG", "/"])

    def test_un_vrai_disque_plein_reste_signale(self):
        sortie = ("Filesystem Type 1024-blocks Used Available Capacity Mounted on\n"
                  "/dev/sdc1 ext4 1000 980 20 98% /mnt/donnees\n")
        res = self.f(sortie)
        self.assertEqual(res[0]["percent_used"], 98)

    def test_point_de_montage_avec_espace(self):
        sortie = ("Filesystem Type 1024-blocks Used Available Capacity Mounted on\n"
                  "/dev/sdc1 ext4 1000 100 900 10% /media/Ma cle\n")
        self.assertEqual(self.f(sortie)[0]["mountpoint"], "/media/Ma cle")


class TestNomsDeDisques(unittest.TestCase):
    """Noms de disques avec espaces et accents, au format réel de lsblk."""

    CAS = (("/media/x/MON\\x20DISQUE", "/media/x/MON DISQUE"),
           ("/media/x/Donn\\xc3\\xa9es", "/media/x/Données"),
           ("/media/x/Mes\\x20donn\\xc3\\xa9es", "/media/x/Mes données"),
           ("/media/x/Données", "/media/x/Données"),
           ("/media/x/a\\x5cx20b", "/media/x/a\\x20b"))  # vraie barre oblique

    @classmethod
    def setUpClass(cls):
        cls.kd = EnvironnementKareDiag()
        for nom in ("decoder_lsblk", "liste_points_montage", "point_montage_de"):
            cls.kd.charger(nom)

    def test_decodage_partage(self):
        for brut, attendu in self.CAS:
            faux = type("S", (), {"run": staticmethod(
                lambda *a, _s=brut, **k: subprocess.CompletedProcess(a, 0, "\n[SWAP]\n" + _s + "\n", ""))})
            self.assertEqual(self.kd.env["liste_points_montage"](brut), [attendu])
            self.kd.env["subprocess"] = faux
            try:
                self.assertEqual(self.kd.env["point_montage_de"]("/dev/sdz1"), attendu)
            finally:
                self.kd.env["subprocess"] = subprocess


@unittest.skipUnless(os.geteuid() == 0, "nécessite d'être root (périphériques loop)")
class TestDestinationOccupee(unittest.TestCase):
    """Vrais périphériques loop : le noyau doit dire si un disque sert."""

    @classmethod
    def setUpClass(cls):
        cls.kd = EnvironnementKareDiag()
        for nom in ("est_root", "prefixe_privilege", "SCRIPT_DESTINATION_LIBRE",
                    "destination_occupee", "decoder_lsblk",
                    "liste_points_montage", "point_montage_de"):
            cls.kd.charger(nom)
        cls.f = staticmethod(cls.kd.env["destination_occupee"])

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(subprocess.run, ["rm", "-rf", "--one-file-system", self.d])
        self.boucles = []
        for i in range(2):
            image = os.path.join(self.d, f"{i}.img")
            with open(image, "wb") as h:
                h.truncate(300 * 1024 * 1024)
            r = subprocess.run(["losetup", "-f", "--show", image],
                               capture_output=True, text=True)
            if r.returncode != 0:
                self.skipTest("périphériques loop indisponibles : " + r.stderr.strip())
            self.boucles.append(r.stdout.strip())
            self.addCleanup(subprocess.run, ["losetup", "-d", r.stdout.strip()])

    def monter(self, dev, nom):
        point = os.path.join(self.d, nom)
        os.mkdir(point)
        r = subprocess.run(["mount", dev, point], capture_output=True, text=True)
        if r.returncode != 0:
            self.skipTest("montage impossible ici : " + r.stderr.strip())
        self.addCleanup(subprocess.run, ["umount", point], capture_output=True)
        return point

    def test_btrfs_sur_deux_disques(self):
        if subprocess.run(["which", "mkfs.btrfs"], capture_output=True).returncode:
            self.skipTest("mkfs.btrfs absent")
        subprocess.run(["mkfs.btrfs", "-q", "-f", "-d", "raid1", "-m", "raid1"]
                       + self.boucles, check=True, capture_output=True)
        self.assertEqual([self.f(b) for b in self.boucles], [None, None])
        point = self.monter(self.boucles[0], "raid")
        for boucle in self.boucles:  # y compris le disque que lsblk dit libre
            self.assertIn("encore utilisé", self.f(boucle) or "", boucle)
        subprocess.run(["umount", point], check=True)
        self.assertEqual([self.f(b) for b in self.boucles], [None, None])

    def test_nom_avec_espace_et_accent_reellement_monte(self):
        subprocess.run(["mkfs.ext4", "-F", "-q", self.boucles[0]], check=True)
        point = self.monter(self.boucles[0], "Mes données")
        self.assertEqual(self.kd.env["point_montage_de"](self.boucles[0]), point)

    def test_verification_impossible_est_un_refus(self):
        self.assertIn("vérification impossible", self.f("/dev/kd-inexistant"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
