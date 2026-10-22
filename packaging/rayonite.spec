# PyInstaller spec for Rayonite (Windows & Linux).
#
#   pyinstaller packaging/rayonite.spec --noconfirm --clean
#
# A shared FFmpeg build placed in packaging/ffmpeg/{bin,lib} is bundled as ffmpeg/.

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).parent
WINDOWS = sys.platform == "win32"

datas = [(str(ROOT / "rayonite" / "assets"), "rayonite/assets"), (str(ROOT / "LICENSE"), ".")]

binaries = []
ffmpeg_dir = ROOT / "packaging" / "ffmpeg"
if ffmpeg_dir.is_dir():
    for sub in ("bin", "lib"):
        folder = ffmpeg_dir / sub
        if folder.is_dir():
            for item in folder.iterdir():
                if item.is_file():
                    binaries.append((str(item), f"ffmpeg/{sub}"))

hiddenimports = [
    "pillow_heif",
    "zxingcpp",
    "PySide6.QtSvg",
    "PySide6.QtNetwork",
    "PySide6.QtMultimedia",
    "yaml",
    "xlrd",
    "odf.opendocument",
    "striprtf.striprtf",
    "markdownify",
    "bs4",
]
hiddenimports += collect_submodules("rayonite")
if WINDOWS:
    hiddenimports += ["pynput.keyboard._win32", "pynput.mouse._win32", "pynput._util.win32"]
else:
    hiddenimports += ["pynput.keyboard._xorg", "pynput.mouse._xorg", "pynput._util.xorg"]
    hiddenimports += collect_submodules("Xlib")

excludes = [
    # OpenCV is replaced by rayonite.engine.cv2_shim; imageio-ffmpeg is only a dev fallback.
    "cv2", "imageio_ffmpeg",
    "tkinter", "matplotlib", "IPython", "pytest", "PyQt5", "PyQt6",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick", "PySide6.QtWebChannel",
    "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.Qt3DExtras", "PySide6.Qt3DInput", "PySide6.Qt3DLogic",
    "PySide6.Qt3DAnimation", "PySide6.QtQuick3D", "PySide6.QtCharts", "PySide6.QtDataVisualization",
    "PySide6.QtGraphs", "PySide6.QtBluetooth", "PySide6.QtNfc", "PySide6.QtPositioning", "PySide6.QtLocation",
    "PySide6.QtSensors", "PySide6.QtSerialPort", "PySide6.QtSerialBus", "PySide6.QtRemoteObjects",
    "PySide6.QtScxml", "PySide6.QtTextToSpeech", "PySide6.QtWebSockets", "PySide6.QtHttpServer",
    "PySide6.QtDesigner", "PySide6.QtHelp", "PySide6.QtUiTools", "PySide6.QtSql", "PySide6.QtTest",
    "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtSpatialAudio",
]

a = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Rayonite" if WINDOWS else "rayonite",
    icon=str(ROOT / "rayonite" / "assets" / "rayonite.ico"),
    console=False,
    disable_windowed_traceback=False,
    upx=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="Rayonite",
)
