# Rayonite

**English** · [Français](README.fr.md)

**Drag a file, hold a key, drop it on a format.**

Rayonite is a file converter and toolbox for **Windows and Linux**, driven by an animated radial wheel that appears
under the cursor while you drag a file. It is an independent reinterpretation of
[Tangerine](https://tangerineformac.com) (Mac, by [@th2049](https://x.com/th2049)), with a **video and audio cutter**
on top.

<p align="center">
  <img src="docs/screenshots/wheel-convert.webp" width="380" alt="Convert wheel">
  <img src="docs/screenshots/wheel-tools.webp" width="380" alt="Tools wheel">
</p>

Everything happens on your computer: no file is ever uploaded.

> The screenshots currently show the French interface. The app itself starts in English (or in your system
> language) and can be switched in Settings.

## How it works

| Gesture | Wheel |
| --- | --- |
| Drag a file while holding **Shift (⇧)** | **Convert**: the formats offered depend on the file |
| Drag while holding **Ctrl** | **Tools**: compress, crop, cut, annotate… |
| Drag while holding **Alt** | **Actions**: float, copy, path, move, terminal, zip… |

- The key can be pressed **before or during** the drag, and changed midway to switch from one wheel to another (or
  hover the tabs under the wheel).
- Drop the file on a segment: the conversion starts and a progress card appears in the bottom-right corner. Click it
  to show the result.
- Dropping in the centre cancels. Hovering “More” for half a second shows the next page.
- The original file is **never modified or moved**: the result is created next to it (`Photo.png`,
  `Photo Cropped.jpg`, `Clip Cut.mp4`…), or in a folder of your choice.

Other ways to open the wheel:

- **Keyboard shortcut** (**Ctrl + Alt + Space** by default): select files in Explorer, Nautilus, Dolphin… then press
  the shortcut. Choose with the arrow keys, **Enter** to confirm, **Tab** to switch wheels, **1-9** to pick directly,
  **Esc** to cancel. The shortcut only copies the selection from a file manager or the desktop: elsewhere (a terminal,
  for example) it just shows a reminder.
- **Right-click → Open with Rayonite** (and “Send to” on Windows).
- **The floating orb**: drop your files on it (shown automatically under Wayland).
- **The main window**: drop zone, shortcuts and recent files.
- **From the command line**, without any interface: `rayonite --convert png *.heic`

## Formats

| Type | Conversions |
| --- | --- |
| Images | JPG, PNG, WEBP, HEIC, AVIF, PDF, TIFF, BMP, GIF, ICO, DOCX (+ SVG, PSD, JFIF… as input, animated GIF/WEBP preserved, GIF → MP4/WEBM, OCR → TXT if Tesseract is installed) |
| Video | MP4, MOV, MKV, WEBM, GIF, AVI, WMV, and audio extraction to MP3, M4A, WAV, FLAC (lossless stream copy when possible) |
| Audio | MP3, M4A, WAV, FLAC, OGG, OPUS, AIFF, WMA, AAC |
| PDF | DOCX, JPG, PNG, WEBP, TIFF (300 DPI), TXT, Markdown, PPTX, HTML, EPUB, XLSX (tables) |
| Documents | DOCX, PDF, Markdown, TXT, HTML, EPUB (+ ODT, RTF with LibreOffice; DOC/RTF/ODT as input) |
| Presentations | PPTX/PPT/ODP → PDF, JPG, PNG, TXT, MD (LibreOffice for rendering) |
| Spreadsheets | XLSX, CSV, TSV, ODS, JSON, HTML, Markdown, PDF (+ XLS as input) |
| Subtitles | SRT, VTT, TXT (+ ASS/SSA as input) |
| Archives | ZIP, TAR, TAR.GZ, TAR.XZ, extraction (7Z/RAR with 7-Zip) |
| Data | JSON, YAML, CSV, XLSX (+ TOML, XML as input) |

## Tools (Ctrl wheel)

- **Images**: Compress (live size estimate), Metadata (EXIF, GPS, lossless removal), Edit (filters and adjustments),
  Annotate (arrows, shapes, text, highlighter, numbers, pixelate, blur), Add background (gradients, padding, corners,
  shadow, aspect ratio), Crop, Redact, Resize, Rotate, Read a QR code; with several images: Combine into a PDF,
  animated GIF.
- **Video**: **Cut** (see below), Compress, Crop, Speed, Mute, Resize, Rotate, Save a frame, Normalize audio,
  Metadata; with several videos: Merge.
- **Audio**: Cut, Compress, Normalize, Speed, Tags (title, artist, album…), Merge.
- **PDF**: Compress, Split, Organize pages (drag to reorder, rotate, delete, extract), Merge, Rotate, **true
  redaction** (the content is removed, not just covered), Metadata, Protect / Unlock with a password (AES-256).
- **Documents**: word count. **Archives**: extract.

### Cutting a video

![Cutter](docs/screenshots/cutter.webp)

- Playback with preview, a thumbnail filmstrip and a waveform.
- **S** splits at the playhead, **Delete** removes (or restores) the selected part, **I / O** set the start and end,
  the orange handles can be dragged to trim, boundaries can be moved and snap to the playhead.
- **← / →** frame by frame (Shift: one second), **Space** play/pause, **+ / −** zoom, **Ctrl+Z** undo.
- Playback skips the removed parts so you can preview the result.
- **Precise** export (re-encoding, frame-accurate cuts) or **Fast** export (no re-encoding, instant and lossless, cuts
  on keyframes), as a single file or as separate files.

<p align="center">
  <img src="docs/screenshots/add-background.webp" width="370" alt="Add background">
  <img src="docs/screenshots/crop.webp" width="370" alt="Crop">
</p>
<p align="center">
  <img src="docs/screenshots/organize.webp" width="440" alt="Organize PDF pages">
  <img src="docs/screenshots/edit.webp" width="300" alt="Edit">
</p>

## Installation

Ready-to-use builds are on the [**Releases**](../../releases) page (FFmpeg included). A test build can also be
produced on demand: **Actions** tab → **Build** → **Run workflow**; its files stay on the build page for one day.

**Windows 10/11**

- `Rayonite-x.y.z-Setup.exe`: choose “Install for me only” (default, no administrator rights needed, in
  `AppData\Local\Programs`) or “Install for all users” (in Program Files, asks for admin). Options: launch at
  sign-in, an “Open with Rayonite” right-click entry and “Send to”. On Windows 11, the right-click entry is under “Show more
  options”; “Send to” handles a multiple selection at once.
- `Rayonite-x.y.z-windows-portable.zip`: portable version.
- The program is not signed: on first launch, SmartScreen may show “Windows protected your PC” → **More info** →
  **Run anyway**.

**Linux (x86-64)**

- `Rayonite-x.y.z-x86_64.AppImage`: `chmod +x Rayonite-*.AppImage`, then run it. In **Settings → Integration**,
  “Install” adds Rayonite to “Open with” and to the Nautilus, Nemo, Caja and Dolphin menus.
- `Rayonite-x.y.z-linux-x86_64.tar.gz`: the same program as a folder.

**X11 or Wayland session?** Under X11 (and on Windows), Rayonite detects drag + key anywhere. Wayland, by design,
does not let applications watch the keyboard and mouse globally: use the floating orb, the main window, the
right-click menu, or the keyboard shortcut from an X11 application instead. Rayonite runs through XWayland so it can
place the wheel under the cursor. On GNOME, the tray icon needs the AppIndicator extension (otherwise the main window
does the same job).

**Optional programs**, detected automatically (Settings → Integration):

- [LibreOffice](https://www.libreoffice.org): faithful office conversions (DOCX/PPTX/XLSX → PDF, ODT, RTF, DOC).
  Without it, documents go through a built-in engine (text, headings, lists, tables, images).
- [7-Zip](https://www.7-zip.org): 7Z and RAR archives.
- [Tesseract](https://github.com/tesseract-ocr/tesseract): text recognition (image → TXT).

## Settings

Language (English/French), launch at startup, output folder, wheel keys, keyboard shortcut, JPG/WEBP/AVIF/HEIC
quality, PDF → image resolution, video quality (CRF) and encoding speed, audio bitrate, GIF, six themes (Apricot,
Grapefruit, Lime, Blueberry, Grape, Midnight), wheel size, animation speed and reduced motion.

## Contributing

Contributions are welcome, in English or French. Read [CONTRIBUTING.md](CONTRIBUTING.md) to get started, and look
for issues labelled [**good first issue**](../../issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22).

## Development

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt pytest pyflakes
python -m rayonite                 # runs the app (system FFmpeg, otherwise imageio-ffmpeg)
QT_QPA_PLATFORM=offscreen pytest   # conversion engine and interface tests
```

Building the packages (as CI does):

```bash
pip install pyinstaller
# put a static ffmpeg in packaging/ffmpeg/bin/
pyinstaller packaging/rayonite.spec --noconfirm --clean     # → dist/Rayonite/
packaging/linux/build_appimage.sh 1.0.0                    # Linux: AppImage + tar.gz
iscc /DAppVersion=1.0.0 packaging\windows\rayonite.iss      # Windows: Inno Setup installer
```

Pushing a `v1.0.0` tag, or running the **Build** workflow by hand (Actions tab → Run workflow) with “release”
ticked, publishes a release with the Windows and Linux files.

Code layout:

| Folder | Role |
| --- | --- |
| `rayonite/engine/` | conversions and tools (Pillow, pillow-heif, FFmpeg, PyMuPDF, pdf2docx, python-docx…), no UI |
| `rayonite/engine/registry.py` | which operations the wheel offers for which files |
| `rayonite/ui/wheel.py` | the radial wheel (states, drag and drop, keyboard, spring animations) |
| `rayonite/ui/dialogs/` | tool windows, including the cutter `cutter.py` |
| `rayonite/trigger.py` | global drag + key detection (pynput: Windows hooks, RECORD extension on X11) |
| `rayonite/app.py` | controller: wheel, jobs, notifications, orb, tray, single instance |
| `rayonite/locales/fr.py` | French translation (`scripts/extract_strings.py --missing` lists what is missing) |

## Licenses

Rayonite is free software distributed under the **GNU Affero General Public License v3.0 or later**
(AGPL-3.0-or-later), see the [`LICENSE`](LICENSE) file. This license is the one required by two components bundled
in the packaged builds: [PyMuPDF](https://pymupdf.readthedocs.io) (AGPL-3.0) and FFmpeg built with x264/x265 (GPL).
Anyone who receives the programs may use, modify and share them, provided they also supply the source code
(including their changes) under the same license.

Other components: Qt/PySide6 (LGPL-3.0), pynput (LGPL-3.0), Pillow (MIT-CMU), pdf2docx, python-docx, python-pptx,
openpyxl (MIT), mammoth (BSD), the [Inter](https://rsms.me/inter/) font (SIL OFL 1.1, see
`rayonite/assets/fonts/OFL.txt`), icons adapted from [Lucide](https://lucide.dev) (ISC).

“Tangerine” is the name of the original app by @th2049; Rayonite is not affiliated with it.
