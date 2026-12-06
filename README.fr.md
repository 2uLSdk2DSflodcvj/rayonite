# Rayonite

[English](README.md) · **Français**

**Glissez un fichier, maintenez une touche, déposez-le sur un format.**

Rayonite est un convertisseur et une boîte à outils de fichiers pour **Windows et Linux**, pilotés par une roue
radiale animée qui apparaît sous le curseur pendant que vous glissez un fichier. C'est une réinterprétation
indépendante de [Tangerine](https://tangerineformac.com) (Mac, par [@th2049](https://x.com/th2049)), avec en plus
un **éditeur pour couper les vidéos et l'audio**.

<p align="center">
  <img src="docs/screenshots/wheel-convert.webp" width="380" alt="Roue Convertir">
  <img src="docs/screenshots/wheel-tools.webp" width="380" alt="Roue Outils">
</p>

Tout se passe sur votre ordinateur : aucun fichier n'est envoyé en ligne.

## Comment ça marche

| Geste | Roue |
| --- | --- |
| Glisser un fichier en maintenant **Maj (⇧)** | **Convertir** : les formats proposés dépendent du fichier |
| Glisser en maintenant **Ctrl** | **Outils** : compresser, recadrer, couper, annoter… |
| Glisser en maintenant **Alt** | **Actions** : flotter, copier, chemin, déplacer, terminal, zip… |

- La touche peut être pressée **avant ou pendant** le glisser, et changée en cours de route pour passer d'une roue à
  l'autre (ou survolez les onglets sous la roue).
- Déposez le fichier sur un segment : la conversion démarre et une carte de progression s'affiche en bas à droite.
  Cliquez dessus pour afficher le résultat.
- Déposer au centre annule. Survoler « Plus » une demi-seconde affiche la page suivante.
- Le fichier d'origine n'est **jamais modifié ni déplacé** : le résultat est créé à côté (`Photo.png`,
  `Photo Recadré.jpg`, `Clip Coupé.mp4`…), ou dans un dossier de votre choix.

Autres façons d'ouvrir la roue :

- **Raccourci clavier** (par défaut **Ctrl + Alt + Espace**) : sélectionnez des fichiers dans l'Explorateur, Nautilus,
  Dolphin… puis appuyez sur le raccourci. Choisissez avec les flèches, **Entrée** pour valider, **Tab** pour changer de
  roue, **1-9** pour choisir directement, **Échap** pour annuler.
  Le raccourci ne copie la sélection que depuis un gestionnaire de fichiers ou le bureau : ailleurs (un
  terminal par exemple) il affiche simplement un rappel.
- **Clic droit → Ouvrir avec Rayonite** (et « Envoyer vers » sous Windows).
- **La bulle flottante** : déposez vos fichiers dessus (affichée automatiquement sous Wayland).
- **La fenêtre principale** : zone de dépôt, raccourcis et fichiers récents.
- **En ligne de commande**, sans interface : `rayonite --convert png *.heic`

## Formats

| Type | Conversions |
| --- | --- |
| Images | JPG, PNG, WEBP, HEIC, AVIF, PDF, TIFF, BMP, GIF, ICO, DOCX (+ SVG, PSD, JFIF… en entrée, GIF/WEBP animés conservés, GIF → MP4/WEBM, OCR → TXT si Tesseract est installé) |
| Vidéo | MP4, MOV, MKV, WEBM, GIF, AVI, WMV, et extraction audio MP3, M4A, WAV, FLAC (copie des flux sans perte quand c'est possible) |
| Audio | MP3, M4A, WAV, FLAC, OGG, OPUS, AIFF, WMA, AAC |
| PDF | DOCX, JPG, PNG, WEBP, TIFF (300 DPI), TXT, Markdown, PPTX, HTML, EPUB, XLSX (tableaux) |
| Documents | DOCX, PDF, Markdown, TXT, HTML, EPUB (+ ODT, RTF avec LibreOffice ; DOC/RTF/ODT en entrée) |
| Présentations | PPTX/PPT/ODP → PDF, JPG, PNG, TXT, MD (LibreOffice pour le rendu) |
| Tableurs | XLSX, CSV, TSV, ODS, JSON, HTML, Markdown, PDF (+ XLS en entrée) |
| Sous-titres | SRT, VTT, TXT (+ ASS/SSA en entrée) |
| Archives | ZIP, TAR, TAR.GZ, TAR.XZ, extraction (7Z/RAR avec 7-Zip) |
| Données | JSON, YAML, CSV, XLSX (+ TOML, XML en entrée) |

## Outils (roue Ctrl)

- **Images** : Compresser (estimation de taille en direct), Métadonnées (EXIF, GPS, suppression sans perte),
  Retoucher (filtres et réglages), Annoter (flèches, formes, texte, surligneur, numéros, pixeliser, flouter),
  Ajouter un fond (dégradés, marge, coins, ombre, format), Recadrer, Caviarder, Redimensionner, Pivoter,
  Lire un QR code ; avec plusieurs images : Combiner en PDF, GIF animé.
- **Vidéo** : **Couper** (voir ci-dessous), Compresser, Recadrer, Vitesse, Muet, Redimensionner, Pivoter, Enregistrer
  une image, Normaliser le son, Métadonnées ; avec plusieurs vidéos : Fusionner.
- **Audio** : Couper, Compresser, Normaliser, Vitesse, Étiquettes (titre, artiste, album…), Fusionner.
- **PDF** : Compresser, Diviser, Organiser les pages (glisser pour réordonner, pivoter, supprimer, extraire),
  Fusionner, Pivoter, **Caviardage réel** (le contenu est supprimé, pas seulement masqué), Métadonnées,
  Protéger / Déverrouiller par mot de passe (AES-256).
- **Documents** : nombre de mots. **Archives** : extraire.

### Couper une vidéo

![Éditeur de découpe](docs/screenshots/cutter.webp)

- Lecture avec aperçu, pellicule de miniatures et forme d'onde.
- **S** coupe à la tête de lecture, **Suppr** retire (ou restaure) la partie sélectionnée, **I / O** fixent début
  et fin, les poignées orange se glissent pour rogner, les limites se déplacent et s'aimantent à la tête de lecture.
- **← / →** image par image (Maj : une seconde), **Espace** lecture/pause, **+ / −** zoom, **Ctrl+Z** annuler.
- Lecture qui saute les parties supprimées pour prévisualiser le résultat.
- Export **Précis** (réencodage, coupe à l'image près) ou **Rapide** (sans réencodage, instantané et sans perte, coupes
  sur les images clés), en un seul fichier ou en fichiers séparés.

<p align="center">
  <img src="docs/screenshots/add-background.webp" width="370" alt="Ajouter un fond">
  <img src="docs/screenshots/crop.webp" width="370" alt="Recadrer">
</p>
<p align="center">
  <img src="docs/screenshots/organize.webp" width="440" alt="Organiser les pages d'un PDF">
  <img src="docs/screenshots/edit.webp" width="300" alt="Retoucher">
</p>

## Installation

Les versions prêtes à l'emploi sont sur la page [**Releases**](../../releases) du dépôt (FFmpeg est inclus). Une version de test peut
aussi être produite à la demande : onglet **Actions** → **Build** → **Run workflow** ; ses fichiers restent un jour
dans la page du build.

**Windows 10/11**

- `Rayonite-x.y.z-Setup.exe` : au choix « Installer pour moi uniquement » (par défaut, sans droits administrateur,
  dans `AppData\Local\Programs`) ou « Installer pour tous les utilisateurs » (dans Program Files, demande les droits
  administrateur). Options : lancement à l'ouverture de session, entrée « Ouvrir avec Rayonite » dans le clic droit et « Envoyer vers ».
  Sous Windows 11, l'entrée du clic droit se trouve dans « Afficher plus d'options » ; « Envoyer vers » gère la
  sélection multiple en une fois.
- `Rayonite-x.y.z-windows-portable.zip` : version portable.
- Le programme n'est pas signé : au premier lancement, SmartScreen peut afficher « Windows a protégé votre
  ordinateur » → **Informations complémentaires** → **Exécuter quand même**.

**Linux (x86-64)**

- `Rayonite-x.y.z-x86_64.AppImage` : `chmod +x Rayonite-*.AppImage` puis lancez-le. Dans **Réglages → Intégration**,
  « Installer » ajoute Rayonite à « Ouvrir avec » et aux menus de Nautilus, Nemo, Caja et Dolphin.
- `Rayonite-x.y.z-linux-x86_64.tar.gz` : le même programme en dossier.

**Session X11 ou Wayland ?** Sous X11 (et sous Windows), Rayonite détecte le glisser + touche partout. Wayland
interdit par conception aux applications d'observer le clavier et la souris globalement : utilisez alors la bulle
flottante, la fenêtre principale, le clic droit ou le raccourci clavier depuis une application X11. Rayonite tourne
via XWayland pour pouvoir placer la roue sous le curseur. Sous GNOME, l'icône de la zone de notification nécessite
l'extension AppIndicator (sinon, la fenêtre principale fait le même travail).

**Programmes optionnels**, détectés automatiquement (Réglages → Intégration) :

- [LibreOffice](https://www.libreoffice.org) : conversions bureautiques fidèles (DOCX/PPTX/XLSX → PDF, ODT, RTF, DOC).
  Sans lui, les documents passent par un moteur intégré (texte, titres, listes, tableaux, images).
- [7-Zip](https://www.7-zip.org) : archives 7Z et RAR.
- [Tesseract](https://github.com/tesseract-ocr/tesseract) : reconnaissance de texte (image → TXT).

## Réglages

Langue (français/anglais), lancement au démarrage, dossier de sortie, touches des roues, raccourci clavier, qualité
JPG/WEBP/AVIF/HEIC, résolution PDF → image, qualité vidéo (CRF) et vitesse d'encodage, débit audio, GIF, six thèmes
(Abricot, Pamplemousse, Citron vert, Myrtille, Raisin, Minuit), taille de la roue, vitesse des animations et
réduction des animations.

## Contribuer

Les contributions sont les bienvenues, en français ou en anglais. Lisez [CONTRIBUTING.md](CONTRIBUTING.md) pour commencer,
et cherchez les issues marquées [**good first issue**](../../issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22).

## Développement

```bash
python -m venv .venv
source .venv/bin/activate          # Windows : .venv\Scripts\activate
pip install -r requirements.txt pytest pyflakes
python -m rayonite                 # lance l'application (FFmpeg du système, sinon imageio-ffmpeg)
QT_QPA_PLATFORM=offscreen pytest   # tests du moteur de conversion et de l'interface
```

Construire les paquets (comme la CI) :

```bash
pip install pyinstaller
# déposer un ffmpeg statique dans packaging/ffmpeg/bin/
pyinstaller packaging/rayonite.spec --noconfirm --clean     # → dist/Rayonite/
packaging/linux/build_appimage.sh 1.0.0                    # Linux : AppImage + tar.gz
iscc /DAppVersion=1.0.0 packaging\windows\rayonite.iss      # Windows : installateur Inno Setup
```

Pousser une étiquette `v1.0.0`, ou lancer le workflow **Build** à la main (onglet Actions → Run workflow) en cochant
« release », publie une release avec les fichiers Windows et Linux.

Organisation du code :

| Dossier | Rôle |
| --- | --- |
| `rayonite/engine/` | conversions et outils (Pillow, pillow-heif, FFmpeg, PyMuPDF, pdf2docx, python-docx…), sans interface |
| `rayonite/engine/registry.py` | quelles opérations la roue propose pour quels fichiers |
| `rayonite/ui/wheel.py` | la roue radiale (états, glisser-déposer, clavier, animations à ressorts) |
| `rayonite/ui/dialogs/` | fenêtres des outils, dont l'éditeur de découpe `cutter.py` |
| `rayonite/trigger.py` | détection globale glisser + touche (pynput : hooks Windows, extension RECORD sous X11) |
| `rayonite/app.py` | contrôleur : roue, tâches, notifications, bulle, zone de notification, instance unique |
| `rayonite/locales/fr.py` | traduction française (`scripts/extract_strings.py --missing` liste ce qui manque) |

## Licences

Rayonite est un logiciel libre distribué sous licence **GNU Affero General Public License v3.0 ou ultérieure**
(AGPL-3.0-or-later), voir le fichier [`LICENSE`](LICENSE). Cette licence est celle qu'imposent deux composants inclus
dans les versions empaquetées : [PyMuPDF](https://pymupdf.readthedocs.io) (AGPL-3.0) et FFmpeg compilé avec x264/x265
(GPL). Quiconque reçoit les programmes peut les utiliser, les modifier et les partager, à condition de fournir aussi le
code source (y compris de ses modifications) sous la même licence.

Autres composants : Qt/PySide6 (LGPL-3.0), pynput (LGPL-3.0), Pillow (MIT-CMU), pdf2docx, python-docx, python-pptx,
openpyxl (MIT), mammoth (BSD), police [Inter](https://rsms.me/inter/) (SIL OFL 1.1, voir
`rayonite/assets/fonts/OFL.txt`), icônes adaptées de [Lucide](https://lucide.dev) (ISC).

« Tangerine » est le nom de l'application originale de @th2049 ; Rayonite n'y est pas affilié.
