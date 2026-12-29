# -*- coding: utf-8 -*-
"""PyInstaller 一键打包脚本：生成图标 -> 检查模型 -> 打包目录版 exe -> 拷贝模型与说明。"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT_DIR = Path(__file__).resolve().parent.parent
DIST_APP_DIR = ROOT_DIR / "dist" / "闪说"

EXCLUDES = [
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick", "PySide6.QtWebChannel",
    "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuick3D", "PySide6.QtQuickWidgets",
    "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.Qt3DAnimation", "PySide6.Qt3DExtras", "PySide6.Qt3DInput", "PySide6.Qt3DLogic",
    "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets",
    "PySide6.QtBluetooth", "PySide6.QtNfc", "PySide6.QtPositioning", "PySide6.QtLocation", "PySide6.QtSensors",
    "PySide6.QtRemoteObjects", "PySide6.QtSerialPort", "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtDesigner", "PySide6.QtHelp",
]


def main() -> int:
    model_file = ROOT_DIR / "models" / "sense-voice" / "model.int8.onnx"
    if not model_file.exists():
        print("未检测到模型，先自动执行模型下载…")
        subprocess.check_call([sys.executable, str(ROOT_DIR / "scripts" / "download_models.py")])

    print("生成应用图标 app.ico…")
    subprocess.check_call([sys.executable, str(ROOT_DIR / "scripts" / "make_icon.py")])

    cmd = [
        sys.executable, "-X", "utf8", "-m", "PyInstaller",
        "--noconfirm", "--windowed", "--onedir",
        "--name", "闪说",
        "--icon", str(ROOT_DIR / "app.ico"),
        "--paths", str(ROOT_DIR / "src"),
        "--collect-binaries", "sherpa_onnx",
    ]
    for m in EXCLUDES:
        cmd.extend(["--exclude-module", m])
    cmd.extend([
        "--distpath", str(ROOT_DIR / "dist"),
        "--workpath", str(ROOT_DIR / "build"),
        "--specpath", str(ROOT_DIR),
        str(ROOT_DIR / "src" / "main.py"),
    ])
    print("执行 PyInstaller 打包…", flush=True)
    subprocess.check_call(cmd)

    print("复制模型与使用说明到输出目录…", flush=True)
    models_dst = DIST_APP_DIR / "models"
    if models_dst.exists():
        shutil.rmtree(models_dst)
    shutil.copytree(ROOT_DIR / "models", models_dst)
    shutil.copy2(ROOT_DIR / "使用说明.txt", DIST_APP_DIR / "使用说明.txt")

    print(f"\n打包完成：{DIST_APP_DIR / '闪说.exe'}" if False else f"\n打包完成：{DIST_APP_DIR / '闪说.exe'}")
    print(f"整个「{DIST_APP_DIR.name}」文件夹即可拷贝到任意 Windows 电脑直接运行。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
