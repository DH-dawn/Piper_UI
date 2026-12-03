# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
import sys
from PyInstaller.utils.hooks import collect_submodules, copy_metadata
from PyQt5.QtCore import QLibraryInfo

root = Path(SPECPATH).parent
qt_translation = Path(QLibraryInfo.location(QLibraryInfo.TranslationsPath)) / 'qtbase_zh_CN.qm'
datas = [(str(root / name), '.') for name in ('find_all_can_port.sh', 'can_activate.sh')]
datas += [(str(qt_translation), 'translations')]
# A venv over Conda does not trigger PyInstaller's Conda dependency resolver.
# Match pyexpat to the Expat that this Python was built against.
expat = Path(sys.base_prefix) / 'lib/libexpat.so.1'
binaries = [(str(expat), '.')] if expat.exists() else []
for package in ('piper_sdk', 'python-can', 'PyQt5', 'wrapt', 'typing_extensions', 'packaging'):
    datas += copy_metadata(package)

a = Analysis(
    [str(root / 'piper_ui.py')], pathex=[str(root)], binaries=binaries, datas=datas,
    hiddenimports=collect_submodules('can.interfaces.socketcan'),
    hookspath=[], hooksconfig={}, runtime_hooks=[],
    excludes=['tkinter', 'matplotlib', 'numpy', 'scipy', 'pandas', 'PySide2', 'PySide6',
              'PyQt6', 'IPython', 'pytest', 'unittest'],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='PiperControl',
          debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
          console=True, disable_windowed_traceback=False)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='PiperControl')
