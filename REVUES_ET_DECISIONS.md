# KareDiag : revues de code et décisions

Base examinée : v8.8.10, commit `5058a19`. Ouvert le 27/12/2026.
**État au 28/12/2026 : B1 à B4 et C1 à C4 codés pour la 8.8.11, avec leurs tests.** Restent la 8.9 (D2), les onglets (D3) et D5.

| Point | Résultat |
|---|---|
| B1 | Corrigé. Vérifié avec ddrescue 1.27 et un journal contenant 1 Mo marqué illisible. Un journal illisible n'est plus un succès non plus. Relancer un clonage incomplet ne parle plus d'« interruption » : garder la copie (par défaut) ou repartir de zéro. |
| B2 | Corrigé. Vérifié sur un btrfs RAID1 monté (loop) : refus, et aucune erreur au `scrub`. RAID, LVM et ZFS **non testés** (indisponibles dans l'environnement de test). |
| B3 | Corrigé, vérifié sur un vrai montage « Mes données ». Troisième lecture brute de `lsblk` corrigée en Zone 5 (`KOutilsDisquesWindow.point_montage`). |
| B4 | Reproduit puis corrigé : un outil mettant 3,5 s à écrire son journal était tué par l'ancien délai de 3 s. |
| C1 à C4 | Codés. `release.yml` appelle `ci.yml` avant de publier. |

Niveaux de preuve : **reproduit** (constaté en exécutant), **lu** (déduit du code), **supposé** (à vérifier).

## Décisions validées

| N° | Décision |
|---|---|
| D1 | La 8.8.11 regroupe les corrections B1 à B4 (avec leurs tests) et la CI (C1 à C4). |
| D2 | La 8.9 contient le découpage en modules **seul**, à comportement identique, en commençant par les fonctions de sécurité. |
| D3 | Les trois onglets passent dans la version suivante. Feuille de route du README corrigée. |
| D4 | Clonage incomplet : avertissement **orange**, quantité perdue, conseil de garder l'original. |
| D5 | Plus tard : attestation GitHub des paquets (plutôt que minisign) et avertissement au formatage ext4 en session root directe. |

## Bugs à corriger (8.8.11)

### B1. Clonage incomplet annoncé comme un succès (priorité haute)
- **Preuve : reproduit.** ddrescue 1.27, source simulée récupérée à 87,5 % (1 Mo illisible) : code 0, puis boîte « Clonage terminé avec succès ».
- **Où :** `KClonageWindow.clonage_termine`.
- **Solution :** lire le journal ddrescue à la fin (`analyser_journal_ddrescue`) et appliquer D4.
- **Test :** journal avec zone `-` et code 0 = avertissement ; journal complet = succès.

### B2. Membre d'un btrfs multi-disques non protégé (rare, destructeur)
- **Preuve : reproduit** sur un RAID1 btrfs monté (disques virtuels, point de montage de test déclaré protégé) : le second disque est jugé non protégé et ddrescue l'écrase. Le formatage est bloqué par `wipefs`.
- **Supposé :** même défaut avec ZFS.
- **Où :** `device_contient_systeme`, `lancer_clonage`.
- **Solution :** après démontage et juste avant l'écriture, ouvrir la destination avec `O_EXCL` ; refuser si le noyau la dit occupée. Devrait aussi couvrir RAID et LVM (à tester).
- **Test :** btrfs RAID1 sur périphériques loop, en root.

### B3. Noms de disques avec espace ou accent
- **Preuve : reproduit** pour la fonction : « MON DISQUE » donne `MON\x20DISQUE`, « Données » donne `Donn\xc3\xa9es`, chemins inexistants.
- **Conséquences (lu) :** Zone 17, passage en lecture seule en échec et recherche sur un mauvais chemin ; Zones 3 et 17, « Erreur inattendue » si la destination choisie n'est pas encore montée.
- **Où :** `point_montage_de` ; `liste_points_montage` décode l'espace mais pas les accents (« DonnÃ©es »).
- **Solution :** un seul décodage, en octets puis UTF-8, partagé par les deux fonctions.
- **Test :** espace, accent, et les deux ensemble.

### B4. Fermeture de la fenêtre pendant un clonage
- **Preuve : lu**, puis reproduit le 28/12. « Arrêter » laisse 60 s à ddrescue ; la fermeture 3 s avant arrêt forcé. Risque : perte d'une partie de la progression.
- **Où :** `nettoyer_a_la_fermeture` de `KClonageWindow`, `arreter_outil_fermeture`.
- **Solution :** demander confirmation, puis laisser le même délai de 60 s.

## CI et release (8.8.11)

- **C1.** Exécuter `tests/test_avec_gui.py` en CI avec `QT_QPA_PLATFORM=offscreen` (sans `xvfb` : 51 tests en 13 s).
- **C2.** L'absence de PyQt5 doit y être une erreur : le script sort aujourd'hui avec le code 0 sans rien tester. PyQt5 installé par `apt` peut être invisible du Python de `setup-python`.
- **C3.** Lancer aussi les tests qui exigent root avec `sudo` (12 tests sautés chez Mistral, cause probable ; aucun sauté en root).
- **C4.** `release.yml` doit lancer les tests avant de publier.

## Revue n° 1 : Mistral (8,5/10)

| Point de Mistral | Avis | Suite |
|---|---|---|
| 1. Fichier unique de 9 821 lignes | D'accord | D2 |
| 2. Tests GUI absents de la CI | D'accord, prioritaire | C1, C2 |
| 3. Repli sans écriture directe discret | Un message prévient déjà ; seule la réactivité est en jeu | Rien |
| 4. Formatage en root | En partie faux : `SUDO_UID` est pris en compte. Reste la session root directe, en ext4 | D5 |
| 5. Échappement `lsblk` dans `destinations_depuis_lsblk` | Sans danger à cet endroit ; le vrai bug est B3 | B3 |
| 6. Paquet non signé | Utile, pas urgent | D5 |

État vérifié : 143 tests hors GUI et 51 tests GUI réussis, ruff sans erreur.
