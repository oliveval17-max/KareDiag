# Tests manuels de KareDiag

Les tests automatiques (`python3 tests/test_sans_gui.py`) vérifient la logique. Ceux-ci vérifient ce qu'un
programme ne peut pas vérifier seul : le vrai pkexec, les vrais disques et
l'interface. Faites-les dans l'ordre. Notez pour chacun : OK, KO, ou
« pas pu tester ».

> **Règle de prudence** : n'utilisez, pour les tests marqués ⚠, qu'une clé USB
> **vide ou sans importance**. Ne testez jamais un clonage ou un formatage
> sur un disque contenant des données que vous voulez garder.

## 0. Préparation (une seule fois)

```bash
git clone https://github.com/oliveval17-max/KareDiag.git ~/KareDiag-test
cd ~/KareDiag-test
python3 tests/test_sans_gui.py
python3 karediag.py
```

Sans réseau ni `git` : téléchargez le ZIP du dépôt, décompressez-le, puis
lancez `python3 karediag.py` depuis le dossier décompressé. Cela ne remplace
pas la version déjà installée par le paquet.

**Attendu** : « OK » à la fin des tests (certains sont « skipped » si vous
n'êtes pas root, c'est normal), puis la fenêtre KareDiag s'ouvre après la
demande de mot de passe habituelle.

## A. Tests sans risque (Mint ou Kaisen)

### A1. Propriété des fichiers après un audit
1. Zone 9 : lancez un audit.
2. Dans un terminal : `ls -la ~/.karediag ~/.karediag/audits`

**Attendu** : le propriétaire est **votre nom d'utilisateur**, pas `root`.

### A2. Lanceur et icône
Dans un terminal : `ls -la ~/.local/share/applications/karediag.desktop`

**Attendu** : propriétaire = votre nom d'utilisateur. Le lanceur « KareDiag »
apparaît dans le menu avec son icône.

### A3. Historique corrompu : rien n'est perdu
1. Fermez KareDiag.
2. `echo '{' > ~/.karediag/audit_history.json`
3. Relancez KareDiag, puis faites un audit (Zone 9).
4. `ls ~/.karediag ~/.karediag/audits`

**Attendu** : un fichier `audit_history.json.corrompu-<date>` existe, et les
anciens rapports de `audits/` sont toujours là.

### A4. Fermeture par la touche Échap
1. Zone 12 (journal direct) : démarrez le suivi, puis fermez la fenêtre avec **Échap**.
2. Dans un terminal : `pgrep -a journalctl`

**Attendu** : aucune ligne `journalctl -f` ne reste.

### A5. Journal d'erreurs
Si une fenêtre « Erreur inattendue » apparaît pendant vos tests : KareDiag doit
rester ouvert. Envoyez-moi le contenu de `~/.karediag/erreurs.log`.

### A6. Zone 17 : dossiers personnels retrouvés
1. Sur une clé USB de test : créez `Documents/lib/test.pdf` et `projets/dev/test.pdf`
   (fichiers vides acceptés), puis débranchez-rebranchez la clé.
2. Zone 17 : choisissez la partition, « Monter en lecture seule », cochez PDF,
   lancez la recherche.

**Attendu** : les deux fichiers sont trouvés. Le journal affiche une ligne
« Dossiers système ignorés : … » si la racine en contient.

### A7. Zone 17 : montage vraiment en lecture seule
Clé de test formatée en **ext4**. Après « Monter en lecture seule » :
```bash
findmnt /mnt/karediag_sauvetage        # OPTIONS doit contenir « ro » et « noload » (ou « norecovery » : même option, affichée ainsi par le noyau)
sudo blockdev --getro /dev/sdX1        # doit afficher 1  (remplacez sdX1)
```
Puis « Démonter » dans KareDiag, et `sudo blockdev --getro /dev/sdX1`
doit afficher **0**.

## B. Tests avec une clé USB de test ⚠

### B1. Reprise d'un clonage interrompu (Zone 4)
Il faut une clé de test d'au moins 4 Go, pour avoir le temps d'interrompre.
1. Zone 4, mode **« Disque → Image (.img) »** : source = la clé de test (le
   disque entier), destination = `~/copie_test.img`. Lancez le clonage, puis
   cliquez **Arrêter** vers 30–50 %.
2. Relancez **le même clonage** (mêmes source et destination, même clé).

**Attendu** : une boîte « Clonage interrompu retrouvé » propose Reprendre /
Repartir de zéro / Annuler, avec une quantité cohérente. « Reprendre » continue
sans tout recopier. Si la boîte n'apparaît pas :
`ls -la ~/.karediag/clonages/` et envoyez-moi le contenu du fichier `.log`.

### B2. Annuler un clonage ne démonte rien (Zone 4)
1. Mode « Disque → Disque » avec une **clé de test** comme destination, montée
   (visible dans le gestionnaire de fichiers).
2. Lancez le clonage, puis cliquez **Non** à la « Confirmation critique ».

**Attendu** : la clé de test est toujours montée (`findmnt | grep sdX`).

### B3. Fermer la fenêtre arrête PhotoRec (Zone 3)
Lancez PhotoRec sur la clé de test, fermez avec **Échap**, puis
`pgrep -a photorec`. **Attendu** : rien.

### B4. Clé sans table de partitions (Zone 17), facultatif
Formatez directement la clé de test : `sudo mkfs.ext4 -F /dev/sdX` (le disque
entier, **pas** sdX1). Zone 17, « Rafraîchir ». **Attendu** : `/dev/sdX`
apparaît dans la liste.

## C. Spécifique session Live (Kaisen sur clé)

### C1. La clé de démarrage est protégée
1. Démarrez Kaisen en Live depuis votre clé.
2. Zone 7 : sélectionnez **le disque de la clé Live** comme cible, puis
   lancez le formatage ou la suppression des partitions.

**Attendu** : message « Opération interdite : contient le système actif ou le
support de démarrage (clé Live) », **avant** toute confirmation.
⚠ Si une boîte de confirmation de formatage apparaît à la place : cliquez
**Non** immédiatement, et prévenez-moi.

### C2. Même vérification en clonage
Zone 4 : choisissez la clé Live comme **destination**. **Attendu** : refus.

## Que m'envoyer
- Pour chaque test : OK / KO / pas testé.
- En cas de KO : une capture d'écran, et si possible `~/.karediag/erreurs.log`.
- Votre distribution et sa version (`cat /etc/os-release`).

## D. Clonage, formatage et reprise (validés sur la version 8.7.x)

### D1. Suppression de toutes les partitions (Zone 7), disque de test
Le script d'effacement a changé (partitions d'abord, puis table ; un échec de
wipefs est maintenant signalé). Testé sur une image de fichier seulement.
1. Disque de test **avec au moins une partition** (ex. le WD après un formatage
   KareDiag). Vérifiez son nom : `lsblk -o NAME,SIZE,MODEL`.
2. Zone 7 : supprimer toutes les partitions du disque de test, confirmer.
3. `lsblk -o NAME,FSTYPE /dev/sdX` puis `sudo wipefs /dev/sdX`

**Attendu** : message « Disque vierge », aucune partition listée, `wipefs`
n'affiche aucune signature.

### D2. Arrêt d'un clonage (Zone 4)
Lancer un clonage Disque → Disque, **Arrêter** vers 1 minute.
**Attendu** : message « patientez... », fin sans « arrêt forcé », sans
« Erreur de processus », et sans caractères `[A` dans le journal.

### D3. Image stockée sur le disque de destination (Zone 4)
1. Mode « Disque → Image (.img) » : source = le disque de test A, destination =
   un fichier image placé **sur un disque monté** B. Cela doit être accepté
   (disques différents).
2. Même mode, mais avec un fichier image placé **sur le disque A lui-même**
   (disque monté).

**Attendu** : au point 2, « Collision interdite » avant toute écriture.

### D4. Système actif non remonté (Zone 17)
Sélectionnez la partition qui porte `/` (ex. `/dev/nvme0n1p2`), cochez la
lecture seule, « Monter en lecture seule ».
**Attendu** : un message du journal dit que le système actif n'est pas remonté,
et `findmnt /` montre toujours `rw`.

### D5. Formatage complet (Zone 14), disque de test
Le script de formatage a été réécrit (disque passé en argument). Formatez le
disque de test en ext4, puis en NTFS, puis en FAT32.
**Attendu** : « Formatage réussi » à chaque fois, et `lsblk -f /dev/sdX` montre
une partition avec l'étiquette KAREDIAG.

### D6. Reprise d'un clonage : disques rebranchés, source modifiée (Zone 4)
Disques de test uniquement (le test 3 écrit sur le disque SOURCE de test).
1. Clonage Disque → Disque (source WD, destination Seagate, noms vérifiés avec
   `lsblk -o NAME,SIZE,MODEL`). **Arrêter** après environ 30 secondes.
2. **Débranchez puis rebranchez** les deux disques, dans l'autre ordre si
   possible, pour qu'ils changent de nom (`sda` ↔ `sdb`). Relancez le même
   clonage avec les nouveaux noms.
   **Attendu** : la boîte « Clonage interrompu retrouvé » apparaît (avant,
   elle n'apparaissait pas quand les noms avaient changé). **Arrêter** à nouveau.
3. Modifiez le début du disque source de test (**vérifiez son nom !**) :
   `sudo dd if=/dev/zero of=/dev/sdX bs=1M count=1` (ne touchez qu'au WD ou au
   Seagate de test, jamais au disque système).
   Relancez le même clonage.
   **Attendu** : la boîte affiche « ⚠ Le début du disque source a CHANGÉ... »
   et « Repartir de zéro » est le bouton par défaut.


## E. Disques NVMe et M.2 (à faire — pas encore réalisés en réel)

Les tests destructifs ci-dessus ont été faits sur des disques SATA/USB. Ceux-ci
restent à faire sur un **NVMe ou M.2 secondaire sans importance**.

> ⚠ **Règle de sécurité absolue** : en ajoutant un second NVMe, Linux peut
> **renuméroter** les disques : le disque système peut devenir `nvme1n1` au
> lieu de `nvme0n1`. Identifiez toujours le disque de test par son **MODÈLE,
> sa TAILLE et son NUMÉRO DE SÉRIE**, jamais par son nom :
> `lsblk -o NAME,SIZE,MODEL,SERIAL,MOUNTPOINTS`. Le disque qui porte `/` et
> `/boot/efi` ne doit jamais être touché.

À vérifier, un par un :
- **E1. Attributs NVMe** (Zone 5, « Attributs NVMe ») : avec le disque entier
  sélectionné, puis avec une de ses partitions (`nvmeXn1pY`). Attendu : usure et
  température lisibles, ou un message clair si `nvme-cli` manque.
- **E2. Suppression des partitions** (Zone 7) sur le NVMe de test. Attendu : plus
  aucune partition (`lsblk`), démontage préalable correct (noms en `…n1p1`).
- **E3. Formatage** ext4, NTFS, FAT32 (Zone 7), vérifié avec `blkid`.
- **E4. Clonage** NVMe de test → image, puis image → NVMe de test (Zone 4),
  avec arrêt puis reprise (comme D2 et D6). Attendu : refus si la destination
  est le disque système.
- **E5. Protection du système** : sélectionner le NVMe système en Zone 7 et en
  Zone 4 comme cible. Attendu : « Opération interdite », avant toute confirmation.
- **E6. Sauvetage en lecture seule** (Zone 17) d'une partition du NVMe de test.
