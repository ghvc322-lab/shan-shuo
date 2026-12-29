# -*- coding: utf-8 -*-
"""用代码绘制应用图标并导出 app.ico（PNG 内嵌 ICO 格式，Windows Vista+ 原生支持）。"""
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, Qt
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QApplication

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT_DIR = Path(__file__).resolve().parent.parent


def make_mic_pixmap(color: QColor, size: int = 150) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(color, max(1.6, size * 0.085))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    w, h = size * 0.30, size * 0.48
    x, y = (size - w) / 2, size * 0.12
    p.drawRoundedRect(x, y, w, h, w / 2, w / 2)
    r = size * 0.27
    cx = size / 2
    p.drawArc(int(cx - r), int(y + h * 0.18), int(r * 2), int(r * 2), 180 * 16, -180 * 16)
    y_arc_bottom = y + h * 0.18 + r
    p.drawLine(int(cx), int(y_arc_bottom), int(cx), int(size * 0.86))
    p.drawLine(int(cx - size * 0.13), int(size * 0.86), int(cx + size * 0.13), int(size * 0.86))
    p.end()
    return pm


def build_ico(out_path: Path = ROOT_DIR / "app.ico") -> Path:
    pm = QPixmap(256, 256)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(14, 14, 228, 228, 56, 56)
    grad = QLinearGradient(14, 14, 242, 242)
    grad.setColorAt(0.0, QColor("#3B82F6"))
    grad.setColorAt(1.0, QColor("#6366F1"))
    p.fillPath(path, grad)
    p.setPen(QPen(QColor(255, 255, 255, 55), 3))
    p.drawPath(path)
    p.end()

    p = QPainter(pm)
    p.drawPixmap(53, 48, make_mic_pixmap(QColor("#FFFFFF"), 150))
    p.end()

    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QBuffer.OpenModeFlag.WriteOnly)
    pm.save(buf, "PNG")
    png = bytes(ba)
    header = b"\x00\x00\x01\x00\x01\x00"
    entry = (
        bytes([0, 0, 0, 0])
        + (1).to_bytes(2, "little")
        + (32).to_bytes(2, "little")
        + len(png).to_bytes(4, "little")
        + (22).to_bytes(4, "little")
    )
    out_path.write_bytes(header + entry + png)
    return out_path


if __name__ == "__main__":
    app = QApplication([])
    ico = build_ico()
    print("已生成图标：", ico)
