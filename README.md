# 🩺 KareDiag

**KareDiag V-8.8.11** — Logiciel de maintenance, de diagnostic et de sauvetage de disques pour Linux, en Python (`karediag.py` et son dossier `kdiag`), interface 100 % française à thème sombre.

*Conception : oliveval17-max avec Mistral Vibe Code et Claude (Anthropic) — optimisé pour Debian et dérivés 🇫🇷*

> KareDiag est conçu pour **Debian et ses dérivés**, et validé au quotidien sur **Linux Mint** et **MX Linux**. Il fonctionne sur n'importe quelle distribution à base de Debian/Ubuntu disposant des prérequis ci-dessous. L'interface s'adapte à votre système : la distribution réelle est détectée et affichée dans le titre de la fenêtre, et la Zone 15 s'adapte à votre carte mère et à votre matériel (capteurs génériques + configuration automatique par modèle de puce, GPU NVIDIA inclus).

---

## ⚠️ Avertissement important

Certaines zones sont **destructrices par nature** : le clonage (Zone 4) **écrase systématiquement la destination** (disque ou image), le formatage et la suppression de partitions (Zone 7) effacent vos données de façon irréversible. Relisez toujours la cible sélectionnée avant de confirmer. Aucune sauvegarde ne remplace un utilisateur attentif !

---

## 🔍 Transparence et limites connues

KareDiag s'adresse au **grand public amateur** : quelqu'un qui veut tenter de récupérer ses données ou vérifier l'état de sa machine sans maîtriser la ligne de commande. Il réunit en une seule fenêtre, en français, des outils qui existent déjà séparément (ddrescue, PhotoRec, TestDisk, smartmontools…) et ne prétend remplacer ni GParted, ni Clonezilla, ni aucun d'eux.

**Comment il a été conçu.** Par un amateur, avec l'aide de deux IA : **Mistral (Vibe Code)** et **Claude (Anthropic)**. Chaque correction a été relue, vérifiée dans le code, puis testée sur de **vrais disques sacrifiables** (liste dans [TESTS_MANUELS.md](TESTS_MANUELS.md)). Le dépôt contient aussi des tests automatiques et un contrôle de qualité du code (ruff) à chaque modification.

**Où il fonctionne.**
- **Linux uniquement, famille Debian** (apt). Il n'a **jamais été prévu pour Windows ni pour macOS**, et ne le sera pas.
- Testé sur **Linux Mint, MX Linux et Zorin OS** (y compris en session Live). Rien n'est garanti sur les autres familles de distributions.

**Ce qu'il faut savoir avant de s'en servir.**
- Il peut **détruire des données** (clonage, formatage, suppression de partitions). Il refuse d'agir sur le disque du système et sur la clé Live, demande des confirmations claires et prévient si un clonage repris n'a plus la même source ; mais **essayez-le d'abord sur un disque sans importance**.
- Un clonage peut se terminer **incomplet** si des zones de la source sont illisibles : KareDiag l'annonce en orange, avec la quantité perdue. Gardez alors le disque d'origine.
- Il s'exécute avec les **droits administrateur** (fenêtre de mot de passe standard de Linux, `pkexec`).
- Il est fourni **sans aucune garantie**, comme le prévoit la licence GPL.
- Les tests destructifs en réel ont été faits sur des disques **SATA/USB** ; les **NVMe / M.2** n'ont pas encore été testés en écriture (c'est prévu).
- Un disque monté via un adaptateur USB n'expose pas toujours son état SMART : la lecture peut alors être « inconnue ».

**Limites techniques connues.**
- Les fenêtres sont encore toutes dans **un seul fichier** (`karediag.py`, ~6 900 lignes). Le reste du code est déjà découpé en modules dans `kdiag`.
- Pendant une opération à ne pas interrompre (formatage, suppression de partitions, lecture SMART…), la fenêtre reste affichée mais **ignore volontairement les clics et la fermeture**.
- Le formatage n'affiche pas de pourcentage : sa durée n'est pas prévisible.
- L'interface utilise **PyQt5**. Un passage à PyQt6 est envisagé à long terme.

Remarques, bugs et idées sont les bienvenus : [ouvrir un ticket](https://github.com/oliveval17-max/KareDiag/issues). Les critiques constructives font progresser le projet.

---

## 🧰 Les 18 zones

| Zone | Nom | Privèges | Description |
|------|-----|----------|-------------|
| 1 | Connexion SU | — | Authentification PolicyKit **à la demande** : les zones protégées se débloquent quand vous en avez besoin |
| 2 | Sélection cible | 🔒 | Choix du disque ou de la partition à traiter, rafraîchissement automatique |
| 3 | Récupération de données | à la demande | Fichiers effacés (PhotoRec) et partitions perdues (TestDisk), destination toujours sur un autre disque |
| 4 | Clonage disques/partitions | à la demande | Disque→disque, disque→image, image→disque, partition→partition (ddrescue), avec **empreinte SHA-256** calculée/vérifiée automatiquement après clonage |
| 5 | Tests et formatage | 🔒 | Lecture et tests SMART (rapide, étendu), « Comprendre ce rapport » (verdict en clair, lexique, copie pour une IA) + dépannage avancé : réparation (fsck), test de surface, SSD/NVMe, formatage |
| 6 | Parcage des têtes HDD | 🔒 | Lecture de l'état du disque (têtes en vol ou parquées, via `hdparm -C`) et réglage du délai de parcage (jamais / 300 s / 500 s) pour les disques mécaniques |
| 7 | Partitionnement et formatage | 🔒 | Partitionnement et formatage cible : ext4, NTFS, **exFAT** (iPhone, Mac et Windows) ou FAT32, avec une aide au choix du format |
| 8 | Tests des périphériques | non | Bus USB, réseau, périphériques d'entrée |
| 9 | Audit global machine | à la demande | Score de santé /100, recommandations de sécurité, export HTML, historique |
| 10 | Comparaison de rapports d'audit | non | Évolution avant/après du score et des recommandations entre deux audits |
| 11 | Vérification des mises à jour et paquets | à la demande | Contrôles APT/DPKG : listes, mises à jour disponibles, paquets brisés et orphelins |
| 12 | Journal d'exécution direct | non | Journal système en direct (journalctl) : filtres, priorités, colorisation, export |
| 13 | Détection des signes d'alerte | non | Scan du journal et du matériel : unités en échec, erreurs de disques, OOM, surchauffe, partitions saturées — filtre intelligent des faux positifs Live ISO (casper/live-boot) et des bruits bénins du noyau |
| 14 | Décompte de temps des opérations | 🔒 | Suivi des tests SMART, **une ligne par disque** (durée annoncée et pourcentage restant donné par le disque) ; pendant un **formatage** : message d'état (en cours / terminé / échoué — durée non prévisible) |
| 15 | Surveillance capteurs et CPU | non | **Temps réel** : fréquences des cœurs, charge, températures, ventilateurs, tensions (annuaire par puce + `/etc/sensors3.conf`), puissances et **GPU NVIDIA** (nvidia-smi). Fenêtre dédiée + export CSV |
| 16 | Guide de récupération de données | non | Guide intégré du novice : vrai/faux du formatage (rapide = récupérable, complet = zéros, SSD = TRIM), **règle n°1 (ne rien écrire sur le disque)**, protocole recommandé (SMART → clone image → TestDisk → PhotoRec → sauvetage), quand appeler un professionnel |
| 17 | Sauvetage de documents | à la demande (montage) | Recherche par formats cochés (.jpg, .png, .svg, .xcf, .pdf, .doc, .odt, .flac, .mp4…) et copie vers un disque annexe ; **montage lecture seule** du disque fatigué recommandé, dossiers système exclus, **corbeilles exclues par défaut** (case « Inclure les corbeilles » pour les récupérer), fichiers illisibles sautés et tracés, rapport de sauvetage écrit sur la destination |
| 18 | Conception | non | Crédits et version (aucune fonction active) |

Les zones 🔒 (2, 5, 6, 7 et 14) se débloquent après authentification Zone 1 ; pour les zones « à la demande » (3, 4, 9, 11, 17 ainsi que certaines actions avancées), KareDiag invoque PolicyKit au moment de la commande sensible. Aucune authentification pour les zones « non ».

---

## 📥 Installation

### Méthode 1 — Téléchargement simple (ZIP)

1. Téléchargez le **ZIP** (bouton vert **Code ▾ → Download ZIP**) et extrayez-le en entier. `karediag.py` a besoin du dossier `kdiag` : gardez-les toujours ensemble.
2. Dans un terminal (sans sudo) :

```bash
python3 karediag.py
```

3. C'est tout ! **Au premier lancement**, KareDiag installe automatiquement :
   - son **icône** dans `~/.local/share/icons/hicolor/128x128/apps/` ;
   - un **lanceur** dans `~/.local/share/applications/` → « KareDiag » apparaît ensuite dans le **menu Applications** de votre bureau (Mint/Cinnamon et autres), avec sa propre icône. Vous pouvez alors l'épingler au bureau ou à la barre des tâches.

> 💡 L'icône du fichier `karediag.py` dans le gestionnaire de fichiers reste l'icône Python : c'est l'association de type de fichier de votre système, ce n'est pas un bug. C'est le **lanceur** qui porte l'icône KareDiag.

KareDiag n'a **jamais besoin** d'être lancé avec sudo : il demande lui-même les privilèges via PolicyKit quand une zone les exige.

### Méthode 2 — Paquet Debian (.deb)

Construisez puis installez le paquet (voir [deb/README.md](deb/README.md)) :

```bash
./deb/construire_deb.sh
sudo apt install ./karediag_8.8.11_all.deb
```

Le paquet installe tout au niveau système (`/usr/bin/karediag`, icône et lanceur partagés).

### Prérequis

Debian/Ubuntu/Mint/MX Linux :

```bash
sudo apt install python3 python3-pyqt5 policykit-1 smartmontools \
    gddrescue testdisk hdparm lm-sensors nvme-cli parted util-linux \
    usbutils pciutils dosfstools ntfs-3g exfatprogs
```

### Utiliser KareDiag dans une session Live

Dans une session Live (clé USB), rien n'est installé : il faut d'abord ajouter les outils, puis lancer KareDiag depuis le dépôt.

```bash
sudo apt update
sudo apt install -y git python3-pyqt5 gddrescue testdisk smartmontools
git clone https://github.com/oliveval17-max/KareDiag.git
cd KareDiag
python3 karediag.py
```

- Testé en session Live sous **Zorin OS 18** (Ubuntu 24.04) : la clé Live et son système sont protégés contre tout formatage, effacement ou clonage (Zones 4 et 7).
- Le support Live, toujours plein à 100 %, n'est pas compté comme un disque saturé dans l'audit.

- **GPU NVIDIA** (facultatif) : si les pilotes NVIDIA sont installés, `nvidia-smi` fournit température, ventilateur, charge, puissance et mémoire vidéo en Zone 15 — sans lui, la section GPU est simplement absente.
- **lm-sensors** est facultatif mais recommandé (détection complète des ventilateurs et tensions, voir ci-dessous).

---

## 🌡️ Capteurs : acter la détection de sa carte mère (une fois)

Pour les ventilateurs et tensions, le mieux est d'exécuter une fois :

```bash
sudo sensors-detect
```

Répondez `y` aux propositions par défaut. À la fin, la liste des modules nécessaires s'affiche (par exemple `coretemp` + `it87` sur un chipset **ITE IT8620E** comme un Gigabyte H97-HD3) et `sensors-detect` peut les ajouter automatiquement à `/etc/modules`. Chargez-les immédiatement :

```bash
sudo modprobe coretemp it87
```

Rechargez KareDiag : la Zone 15 remonte températures, ventilateurs et tensions. **Elle s'adapte à votre matériel** :

- lecture universelle de `/sys/class/hwmon` (cartes mère toutes marques) ;
- **annuaire embarqué par modèle de puce** (`RAILS_PAR_PUCE`) : quand la puce est connue (ex. ITE IT8620E, ratios décodés pour +12 V, +5 V, +3,3 V, Vcore…), les libellés et ratios exacts sont appliqués automatiquement ;
- les tensions hors de ±10 % de leur valeur nominale sont affichées brutes avec préfixe, jamais étiquetées à tort ;
- **personnalisable** : vos propres sections `chip "..."` de `/etc/sensors3.conf` (labels et `compute`) sont prioritaires sur l'annuaire embarqué — aucune modification de code nécessaire ;
- les sondes fantômes (typiquement −128 °C) sont filtrées, les ventilateurs à 0 tr/min ignorés.

---

## ❓ Questions fréquentes

**La Zone 13 signale-t-elle beaucoup d'erreurs sur une clé USB Live ISO ?** Non : les unités systemd propres aux sessions Live (`casper`, `live-boot`, etc.) sont filtrées comme faux positifs, ainsi que quelques messages bénins du noyau (voir aussi le symbole de service devant les unités, correctement retiré).

**L'authentification est demandée à chaque lancement ?** Oui — une seule fois par session via PolicyKit, et uniquement si vous démarrez sans privilèges. Vous pouvez aussi la refuser : KareDiag continue alors en mode restreint avec les zones non privilégiées.

**J'ai lancé KareDiag avec sudo et le lanceur ne s'installe pas.** C'est voulu : avec sudo, KareDiag refuse d'écrire dans vos fichiers personnels. Lancez-le **sans sudo** — il s'élève lui-même proprement.

**Puis-je cloner un disque de 1 To vers un disque plus petit ?** Pas avec la Zone 4 : elle copie secteur par secteur et exige une destination au moins aussi grande que la source. Pour ne copier que les données utilisées (clonage « intelligent »), utilisez **Clonezilla** ; c'est volontairement hors du périmètre de KareDiag, qui reste simple. Sur un disque défaillant, faites d'abord l'image complète avec la Zone 4, puis travaillez sur la copie.

**Mon clavier ou ma souris sans fil saccade pendant une opération.** Un disque USB 3 peut brouiller les récepteurs sans fil 2,4 GHz. Branchez le récepteur sur un port USB 2, avec une rallonge, à environ un mètre des disques.

**« Unknown USB bridge » ou SMART illisible sur un disque USB.** Certains adaptateurs récents (ex. Realtek RTL9201) sont inconnus de smartctl. KareDiag cherche alors lui-même le bon mode d'accès ; si aucun ne convient, il le dit clairement au lieu d'annoncer un test qui n'a pas démarré.

**« Clonage terminé, mais incomplet » : que faire ?** ddrescue a copié tout ce qu'il a pu, mais des zones de la source sont illisibles ; le message donne la quantité perdue. La copie reste utile : travaillez dessus (Zones 3 et 17) et **gardez le disque d'origine**, un laboratoire pourra peut-être lire le reste.

**Mon clonage est très lent (environ 40 Mo/s).** C'est le plafond d'une liaison USB 2 : un seul port ou câble USB 2 suffit à ralentir toute la copie. KareDiag le signale avant de lancer le clonage. Passez les deux disques en USB 3 (port **et** câble).

**Je ne retrouve pas mon disque de destination.** En Zones 3 et 17, « Choisir le disque... » affiche les disques utilisables avec leur modèle, leur numéro de série et la place libre ; le disque à sauver n'est jamais proposé. En cas de doute, « Je ne reconnais pas mon disque » le retrouve en vous le faisant débrancher puis rebrancher. Au formatage (Zone 7), donnez un nom facile à reconnaître à chaque disque.

**Que veut dire le verdict de « Comprendre ce rapport » ?** 🔴 : le disque se dégrade (secteurs réalloués, en attente ou illisibles…), sauvez vos données d'abord. 🟠 : un point à surveiller (câble, chaleur, âge). ⚪ : aucun signe d'alerte, ce qui ne garantit **pas** que le disque est sain. « Copier pour une IA » copie le rapport complet, numéro de série masqué, avec une consigne ; une IA peut se tromper, gardez la prudence.

**Puis-je fermer KareDiag pendant un test SMART ?** Oui : le test se déroule dans le disque et continue tout seul. Pour l'arrêter, choisissez le disque en Zone 2 puis « Arrêter le test » en Zone 5. Plusieurs disques peuvent être testés en même temps, chacun a sa ligne en Zone 14.

**Mon GPU NVIDIA n'apparaît pas.** Vérifiez `nvidia-smi` en terminal. Sans pilote NVIDIA installé, la section GPU est absente de la Zone 15 (comportement normal).

---

## 🛠️ Développement

- `karediag.py` : les fenêtres et le lancement (~6 900 lignes, PyQt5, aucune autre dépendance Python).
- Dossier `kdiag` : tout ce qui n'a pas besoin de fenêtre, testable sans PyQt5 :
  - `kdiag/securite.py` : disques à ne jamais effacer, démontage, destination occupée
  - `kdiag/clonage.py` : ddrescue, journal, reprise, bilan ; `kdiag/smart.py` : santé des disques
  - `kdiag/sauvetage.py` : recherche et copie des documents ; `kdiag/destinations.py` : choix du disque de destination
  - `kdiag/disques.py` : identification des disques ; `kdiag/formatage.py` : formats et effacement
  - `kdiag/capteurs.py` : Zone 15 ; `kdiag/audit.py` : audit et alertes
  - `kdiag/utilisateur.py` : fichiers au nom de l'utilisateur ; `kdiag/commun.py` : petites fonctions partagées
- Chaque zone est une classe `QDialog` dédiée (`KRcupWindow`, `KClonageWindow`, `KCapteursWindow`, …) ouverte depuis la fenêtre principale.
- L'**icône et le drapeau sont dessinés en pur code** (QPainter, aucun fichier binaire embarqué) ; l'icône reproduit fidèlement le SVG de conception (écran sombre, « K » cyan, pastille verte).
- Les privilèges : élévation unique au lancement (`elever_application` via pkexec) ou authentification à la demande (Zone 1) ; en mode élevé, l'installation du lanceur vise l'utilisateur d'origine (`PKEXEC_UID`).

### Feuille de route

- [x] **Montage en lecture seule** d'un disque/partition fatigué — réalisé dans la **Zone 17** (sauvetage de documents)
- [x] Distribuer le `.deb` via les pages GitHub Releases — https://github.com/oliveval17-max/KareDiag/releases
- [x] Fiabilisation complète (revue de code, protections, reprise de clonage, tests sur disques réels, contrôle de qualité en CI)
- [ ] **Tests destructifs en réel sur disques NVMe / M.2** (protocole : [TESTS_MANUELS.md](TESTS_MANUELS.md), section E) — à faire
- [x] Rapport SMART en clair : verdict honnête, lexique, copie pour une IA (8.8.10)
- [x] Opérations longues (formatage, suppression de partitions, SMART, audit, sauvetage) en **arrière-plan**, en priorité basse pour que le PC reste utilisable
- [x] **8.8.11** — Clonage incomplet signalé, disque membre d'un btrfs multi-disques protégé, noms de disques avec espaces ou accents, fermeture pendant un clonage ; tests de l'interface en CI et avant chaque publication (détails : [REVUES_ET_DECISIONS.md](REVUES_ET_DECISIONS.md))
- [ ] **8.9 — Découpage** de `karediag.py` en modules **seul**, à comportement identique, en commençant par les fonctions de sécurité (étapes 1 et 2 faites : tout le code sans fenêtre est dans `kdiag` ; reste à découper les fenêtres)
- [ ] **Version suivante — Rangement de l'interface** en trois onglets (voir ci-dessous)
- [ ] Plus tard : attestation GitHub des paquets, avertissement au formatage ext4 en session root directe
- [ ] Passage à **PyQt6** — maintenance à long terme
- [ ] Montage **en lecture seule d'une image disque** (explorer/extraire une image .img sans re-cloner) — en suspens

### Règle des nouvelles fonctions

KareDiag fait déjà beaucoup, surtout pour un débutant. Depuis la 8.8.10, **on n'ajoute plus de fonction par défaut**. Deux portes :

- **Toujours ouverte** : corrections de bugs, sécurité des données, clarté des messages, fiabilité. Corriger un défaut n'est pas « ajouter une fonction ».
- **Presque fermée** : les nouvelles fonctions. Une idée n'entre que si elle répond **oui aux quatre questions** :
  1. Sert-elle **la mission** : aider un débutant à mettre ses données à l'abri ?
  2. Répond-elle à un **besoin constaté** (testeur, cas réel), et pas à un « ce serait bien » ?
  3. **Aucun outil reconnu** ne le fait-il déjà mieux ? Sinon, on l'indique dans le guide au lieu de le refaire (comme Clonezilla ou Reclaim).
  4. Vaut-elle **ce qu'elle coûte** en complexité, en tests et en maintenance ?

Exemple : l'aperçu des fichiers récupérés par PhotoRec a été écarté (le but est de sauver, pas de trier).

### Rangement prévu de l'interface (après la 8.9)

On ne supprime rien : on range. Au démarrage, le débutant voit **6 étapes dans l'ordre** au lieu de 18 zones. Trois onglets :

- **« Sauver mes données »** (ouvert au démarrage) : Étape 1 choisir le disque · Étape 2 vérifier sa santé (SMART, « Comprendre ce rapport ») · Étape 3 cloner · Étape 4 récupérer les fichiers effacés (PhotoRec, TestDisk) · Étape 5 copier ses documents · Étape 6 guide et suivi des opérations.
- **« Préparer un disque »** : formatage, suppression des partitions, parcage des têtes, dépannage avancé. Les opérations qui effacent sont séparées de celles qui sauvent.
- **« Outils système (avancé) »** : périphériques, audit et comparaison, mises à jour, journal, alertes, capteurs.

L'authentification reste en haut et la conception en bas. Les numéros de zones disparaissent de l'affichage (« Étape N » dans le premier onglet, simples titres ailleurs) ; le guide, ce README et `TESTS_MANUELS.md` seront réécrits avec ce vocabulaire. Si c'est trop lourd, on garde les numéros en interne.

---

## 📜 Licence

KareDiag est un logiciel libre distribué sous licence **GNU GPL v3 ou ultérieure** (GPL-3.0-or-later). Vous êtes libre de l'utiliser, de l'étudier, de le modifier et de le redistribuer, à condition de conserver cette licence (voir le fichier [LICENSE](LICENSE)).

---

## ✒️ Crédits

KareDiag — **oliveval17-max avec Mistral Vibe Code et Claude (Anthropic)** : KareDiag V-8.8.11 optimisé pour Debian et dérivés 🇫🇷
