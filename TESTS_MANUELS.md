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

## A. Tests sans risque (Mint, MX Linux ou Zorin OS)

### A1. Propriété des fichiers après un audit
1. Zone 9 : lancez un audit.
2. Dans un terminal : `ls -la ~/.karediag ~/.karediag/audits`

**Attendu** : le propriétaire est **votre nom d'utilisateur**, pas `root`.

### A2. Lanceur et icône
KareDiag installé par le paquet : le lanceur « KareDiag » apparaît **une seule
fois** dans le menu, avec son icône, et ouvre la version installée.
`ls ~/.local/share/applications/karediag.desktop` doit répondre que le fichier
n'existe pas (depuis la 8.8.10, seul le lanceur du paquet est utilisé).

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

## C. Spécifique session Live (MX Linux ou Zorin OS sur clé)

### C1. La clé de démarrage est protégée
1. Démarrez en Live depuis votre clé (MX Linux, Zorin OS...).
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
disque de test en ext4, puis en NTFS, puis en exFAT, puis en FAT32.
**Attendu** : « Formatage réussi » à chaque fois, et `lsblk -f /dev/sdX` montre
une partition portant le nom choisi.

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
- **E3. Formatage** ext4, NTFS, exFAT, FAT32 (Zone 7), vérifié avec `blkid`.
- **E4. Clonage** NVMe de test → image, puis image → NVMe de test (Zone 4),
  avec arrêt puis reprise (comme D2 et D6). Attendu : refus si la destination
  est le disque système.
- **E5. Protection du système** : sélectionner le NVMe système en Zone 7 et en
  Zone 4 comme cible. Attendu : « Opération interdite », avant toute confirmation.
- **E6. Sauvetage en lecture seule** (Zone 17) d'une partition du NVMe de test.
- **E7. « Comprendre ce rapport »** (Zone 5, 8.8.10) sur le NVMe : verdict et
  lexique lisibles (usure, réserve, erreurs de données).

## F. Fluidité pendant les tâches de fond (version 8.8.0)

Disques de test uniquement. Pendant chaque opération : déplacez la fenêtre,
tapez du texte dans un éditeur, ouvrez une page web.

### F1. Formatage et suppression des partitions (Zone 7) ⚠
Formatez en ext4, NTFS, exFAT puis FAT32, puis supprimez les partitions. Essayez de
fermer KareDiag pendant l'opération.
**Attendu** : la fenêtre reste dessinée, la fermeture est ignorée jusqu'à la
fin, puis tout redevient cliquable.

### F2. Clonage Disque → Disque, arrêt et reprise (Zone 4) ⚠
La ligne « Commande » doit contenir `--odirect`. Refaites D2 et D6 (étapes 1 et 2).
Pendant le clonage : `watch -n1 "grep -E '^(Dirty|Writeback):' /proc/meminfo"`.
**Attendu** : ces deux valeurs n'augmentent pas fortement à cause du clonage ; le débit est comparable
à celui de la 8.7.3 (notez les deux). Arrêtez, reprenez aussitôt et laissez
tourner plus d'une minute : le clonage repris ne doit pas s'arrêter seul.

### F3. Sauvetage de documents (Zone 17)
Copiez plusieurs Go, puis recommencez et cliquez **Arrêter** en cours de route.
**Attendu** : la progression avance, l'arrêt répond, le rapport est écrit.

### F4. SMART (Zone 5) et capteurs (Zone 15)
Lecture SMART sur un disque en veille, puis surveillance à 1 s.
**Attendu** : aucune fenêtre grisée « ne répond pas ».

### F5. Deux tests SMART en même temps (Zones 5 et 14)
1. Lancez un test étendu sur deux disques de test différents.
   **Attendu** : deux lignes en Zone 14, avec le nom et le modèle de chaque
   disque. Après une à deux minutes, le pourcentage restant apparaît.
2. Choisissez un des deux disques en Zone 2, puis « Arrêter le test ».
   **Attendu** : seul ce disque passe à « arrêté avant la fin ».
   Contrôle : `sudo smartctl -c /dev/sdX` sur les deux disques.

### F6. Nouveautés de la 8.8.2
1. Formatez un disque de test en ext4, ouvrez-le, collez-y un fichier.
   **Attendu** : le collage fonctionne sans commande ni droits administrateur.
2. Confirmations de formatage, de suppression et de clonage.
   **Attendu** : modèle et numéro de série affichés, texte lisible, boutons
   « Oui » et « Non ».
3. Clonage. **Attendu** : barre de progression fixe au-dessus du journal. Si un
   disque est branché en USB 2, l'avertissement apparaît avant la confirmation.

### F7. Choix du disque de destination (8.8.4)
1. Zone 7 : formatez deux disques de test. **Attendu** : un nom est demandé,
   avec une proposition différente pour chacun.
2. Zone 17, « Choisir le disque... ». **Attendu** : le disque source n'est pas
   dans la liste. Un disque démonté y figure et s'ouvre quand on le choisit.
3. « Je ne reconnais pas mon disque » : débranchez puis rebranchez le disque de
   destination. **Attendu** : il est retrouvé et sélectionné.
4. Recommencez en débranchant le disque source (disque de test uniquement).
   **Attendu** : message « STOP », aucun disque sélectionné.
5. Lancez la copie. **Attendu** : phrase « DEPUIS ... VERS ... », puis dossier
   `Sauvetage_<date>` créé, qui vous appartient.

### F8. Corrections après la revue de Mistral (8.8.5)
1. **Session Live MX Linux** : démarrez sur une clé Live MX, puis refaites C1
   et C2 (formatage et clonage vers la clé Live).
   **Attendu** : refus immédiat. Si une confirmation apparaît : **Non**.
   Zone 17 : la clé Live ne doit pas être proposée comme destination.
2. Zone 17, « Je ne reconnais pas mon disque » : débranchez puis rebranchez le
   disque **source**. **Attendu** : « STOP », puis retour à la Zone 17. Après
   « Rafraîchir », la source n'est jamais proposée comme destination, même si
   son nom a changé (`sda` devenu `sdc`).
3. Zone 17, « Parcourir (avancé) » : choisissez comme destination une autre
   partition du disque source. **Attendu** : « Opération interdite : même
   disque », rien n'est copié.
4. Session Live, quelle que soit la distribution : `losetup -l -O NAME,BACK-MAJ:MIN,BACK-FILE`
   montre l'image du système Live. KareDiag protège le disque qui la porte, même
   si son point de montage lui est inconnu (8.8.7). Refaites C1 sur chaque
   nouvelle distribution essayée.
5. PC démarré sur son système installé, clé Live branchée : en Zones 3 et 17,
   « Choisir le disque... ». **Attendu** : la clé est grisée, « clé de
   démarrage Linux : non utilisable ici » (8.8.8). Elle reste formatable en
   Zone 7.

## G. Version 8.8.10

### G1. « Comprendre ce rapport » (Zone 5)
1. Disque **sain** : choisissez-le en Zone 2, puis « Comprendre ce rapport ».
   **Attendu** : « ⚪ Aucun signe d'alerte détecté », jamais « BON », et le
   lexique de ses attributs en français.
2. Disque **avec des secteurs réalloués ou en attente** (s'il en traîne un).
   **Attendu** : « 🔴 Arrêtez d'utiliser ce disque », raison affichée en haut.
   Notez la valeur de « Secteurs réalloués » et comparez avec « Rapport général ».
3. Un **SSD** ou un **NVMe** si vous en avez un. **Attendu** : verdict cohérent,
   lexique lisible (usure, réserve, erreurs de données).
4. Disque derrière l'adaptateur Realtek RTL9201 : le verdict doit s'afficher.
5. « Copier pour une IA », puis collez dans un éditeur de texte.
   **Attendu** : consigne en tête, rapport complet, **aucun numéro de série**
   (ni « Serial Number », ni « LU WWN »). Si rien ne se colle, essayez
   « Enregistrer pour une IA (.txt) » : un fichier apparaît sur le bureau.

### G2. Ancien raccourci du menu
1. Recréez la situation de la 8.6.6 : `mkdir -p ~/KD-ancien && cp /usr/share/karediag/karediag.py ~/KD-ancien/`
   puis `python3 ~/KD-ancien/karediag.py` une fois, et refermez-le.
2. Installez le paquet 8.8.10.
   **Attendu** : le message « ancien raccourci du menu retiré », puis
   KareDiag ouvert depuis le menu affiche 8.8.10 en Zone 18.
3. Relancez `python3 ~/KD-ancien/karediag.py`. **Attendu** : si sa version
   diffère, un avertissement indique la version du paquet installé.
   Puis `rm -r ~/KD-ancien`.

### G3. Bilan de PhotoRec (Zone 3)
Lancez PhotoRec sur un disque de test (les 40 vidéos d'essai conviennent),
vers un autre disque. **Attendu** : à la fin, le nombre de fichiers par
famille, le dossier, « vos fichiers sont à l'abri », et un bouton « Ouvrir le
dossier » qui ouvre votre gestionnaire de fichiers **en tant que vous** (pas
en administrateur). Recommencez en cliquant sur « Arrêter » en cours de route :
le bilan indique « avant l'arrêt ».

### G4. Formats de la Zone 17
**Attendu** : aucune case cochée à l'ouverture, la phrase « Dans le doute,
cochez tout » au-dessus, et un bouton « Tout cocher » qui devient « Tout
décocher » quand toutes les cases le sont.

### G5. Guide (Zone 16)
**Attendu** : un paragraphe présente Reclaim, ses limites (pas d'ext4,
préversion) et précise qu'il ne fait pas partie de KareDiag.

### G6. Rapport de sauvetage (Zone 17)
Faites une petite copie avec la Zone 17. **Attendu** : le fichier
`rapport_sauvetage_karediag.txt` contient une ligne « Disque source : » avec
le modèle et le numéro de série du disque d'où viennent les fichiers.

### G7. Formatage exFAT (Zone 7)
Sur un disque de test : « exFAT » dans la liste, nom « Photos iPhone ».
**Attendu** : sous la ligne, la phrase d'aide sur les formats ; le disque
formaté apparaît avec `blkid` en `TYPE="exfat"` et `LABEL="Photos_iPho"`
(11 caractères maximum). Copiez-y un fichier de plus de 4 Go : il doit passer
(en FAT32, il serait refusé). Si possible, branchez-le ensuite sur un
iPhone (app Fichiers), un Windows ou un Mac : il doit être lu sans rien faire.
Si `mkfs.exfat` manque, KareDiag doit proposer `sudo apt install exfatprogs`.

## H. Version 8.8.11

### H1. Clonage incomplet (Zone 4)
Seulement si vous avez un disque **avec des secteurs illisibles** : clonez-le
vers une image ou un disque de test. **Attendu** : « Clonage terminé, mais
incomplet » en orange, la quantité perdue, et le conseil de garder l'original.
Avec un disque sain : « Clonage terminé avec succès », comme avant.
Relancez ensuite le même clonage incomplet. **Attendu** : « Clonage déjà
terminé, mais incomplet » ; « Garder la copie » ne modifie rien.

### H2. Fermeture pendant un clonage (Zone 4)
1. Lancez un clonage vers un disque **USB lent**, puis fermez la fenêtre par la
   croix. **Attendu** : une question ; « Non » laisse le clonage continuer.
2. Recommencez avec la touche Échap, puis « Oui ». **Attendu** : la fenêtre
   reste ouverte le temps d'écrire le journal (jusqu'à 60 s), puis se ferme.
3. Relancez le même clonage. **Attendu** : « Reprendre » repart au bon endroit.

### H3. Noms de disques avec espace et accent (Zones 3 et 17)
Formatez une clé de test en la nommant « Mes données » **depuis un autre outil**
(GParted, Windows). **Attendu** : en Zone 17, montage en lecture seule et
recherche normaux ; comme destination non montée en Zones 3 et 17, elle
s'ouvre sans « Erreur inattendue ».

### H4. Disque d'un volume réparti (Zone 4, facultatif)
Déjà vérifié automatiquement avec un btrfs RAID1. Si vous avez un disque de
test membre d'un **RAID, LVM ou ZFS en service**, choisissez-le comme
destination. **Attendu** : « Destination occupée », rien n'est écrit.
