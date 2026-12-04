# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification for SENSYS FGM3D Magnetic Field Analyzer.

Build via `build_exe.ps1` or directly:
    pyinstaller --clean sensys_analyzer.spec
"""

import os

block_cipher = None

# Exclude unused heavy libraries to keep the distribution lean
EXCLUDES = [
    "tkinter",
    "matplotlib",
    "PIL",
    "IPython",
    "jupyter",
    "notebook",
    "pytest",
    "PyQt5",
    "PySide6",
    "PySide2",
]

HIDDEN_IMPORTS = [
    "serial.tools.list_ports_windows",
]

DATAS = [
    (os.path.join("img", "icon.ico"), "img"),
]

a = Analysis(
    ["main.py"],
    pathex=["."],
    binaries=[],
    datas=DATAS,
    hiddenimports=HIDDEN_IMPORTS,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="SensysAnalyzer",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    icon=os.path.join("img", "icon.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="SensysAnalyzer",
)
