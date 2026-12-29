# -*- coding: utf-8 -*-
"""界面：暗黑极简毛玻璃悬浮胶囊 + 设置面板 + 历史记录。"""
from __future__ import annotations

import math
import time
from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt, QPoint, QSize, Signal, QBuffer, QByteArray, QTimer
from PySide6.QtGui import (
    QAction, QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
)
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMenu, QMessageBox, QProgressBar, QPushButton, QRadioButton,
    QSlider, QToolButton, QVBoxLayout, QWidget,
)

import engine


# ---------------- 图标绘制（纯矢量，不依赖外部图片/字体符号） ----------------
def make_mic_pixmap(color: QColor, size: int = 24) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(color, max(1.6, size * 0.085))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    # 麦克风头胶囊
    w = size * 0.30
    h = size * 0.48
    x = (size - w) / 2
    y = size * 0.12
    p.drawRoundedRect(x, y, w, h, w / 2, w / 2)
    # 支架弧
    r = size * 0.27
    cx = size / 2
    p.drawArc(int(cx - r), int(y + h * 0.18), int(r * 2), int(r * 2), 180 * 16, -180 * 16)
    # 底部立杆与底座
    y_arc_bottom = y + h * 0.18 + r
    p.drawLine(int(cx), int(y_arc_bottom), int(cx), int(size * 0.86))
    p.drawLine(int(cx - size * 0.13), int(size * 0.86), int(cx + size * 0.13), int(size * 0.86))
    p.end()
    return pm


def make_app_icon() -> QIcon:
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
    # 内部高光细边
    p.setPen(QPen(QColor(255, 255, 255, 55), 3))
    p.drawPath(path)
    p.end()
    # 叠加白色麦克风
    mic = make_mic_pixmap(QColor("#FFFFFF"), 150)
    p = QPainter(pm)
    p.drawPixmap(53, 48, mic)
    p.end()
    return QIcon(pm)


def save_ico(icon: QIcon, path: Path) -> bool:
    try:
        pm = icon.pixmap(256, 256)
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QBuffer.OpenModeFlag.WriteOnly)
        pm.save(buf, "PNG")
        png = bytes(ba)
        header = b"\x00\x00\x01\x00\x01\x00"
        entry = bytes([0, 0, 0, 0]) + (1).to_bytes(2, "little") + (32).to_bytes(2, "little") + \
            len(png).to_bytes(4, "little") + (22).to_bytes(4, "little")
        Path(path).write_bytes(header + entry + png)
        return True
    except Exception:
        return False


def _draw_simple_icon(kind: str, color: QColor, size: int = 18) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(color, 1.7)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    if kind == "sliders":
        for y in (4, 9, 14):
            p.drawLine(2, y, 16, y)
        p.setBrush(color)
        for y, knob in [(4, 11), (9, 5), (14, 12)]:
            p.drawEllipse(knob - 2, y - 2, 4, 4)
    elif kind == "close":
        p.drawLine(4, 4, 14, 14)
        p.drawLine(14, 4, 4, 14)
    elif kind == "clock":
        p.drawEllipse(2, 2, 14, 14)
        p.drawLine(9, 9, 9, 5)
        p.drawLine(9, 9, 12, 10)
    p.end()
    return QIcon(pm)


# ---------------- 音量律动小部件 ----------------
class WaveBars(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(36, 22)
        self.level = 0.0
        self.active = False
        self._phase = 0.0

    def tick(self, level: float, active: bool):
        self.level = self.level * 0.65 + level * 0.35
        self.active = active
        self._phase += 0.45
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = QColor("#FF4D5E") if self.active else QColor("#4B5563")
        p.setBrush(color)
        p.setPen(Qt.PenStyle.NoPen)
        base = 0.14 if not self.active else max(0.28, self.level)
        for i in range(5):
            wave = abs(math.sin(self._phase + i * 1.1)) * 0.45
            h = max(3.0, min(20.0, (base * (0.8 + wave)) * 24.0))
            x = 2 + i * 7
            y = (22 - h) / 2
            p.drawRoundedRect(x, y, 3.2, h, 1.6, 1.6)
        p.end()


# ---------------- 悬浮胶囊 ----------------
class FloatingPill(QWidget):
    micClicked = Signal()
    settingsClicked = Signal()
    historyClicked = Signal()
    hideToTrayRequested = Signal()
    quitRequested = Signal()
    toggleContinuousRequested = Signal(bool)
    toggleTopRequested = Signal(bool)
    contextActionTriggered = Signal(str)

    def __init__(self, hotkey_hint: str = "Alt+V", always_on_top: bool = True):
        super().__init__()
        self._always_on_top = always_on_top
        self._state = "idle"
        self._drag_pos = QPoint()
        self._pressing = False
        self._hotkey_hint = hotkey_hint
        self._continuous_mode = False

        self._apply_flags(always_on_top)
        self.setWindowTitle("ShanShuoFloating")
        self.setWindowIcon(make_app_icon())
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFixedSize(384, 68)
        self.setToolTip("点击麦克风或按快捷键开始/停止语音输入；拖动背景可移动位置")

        root = QHBoxLayout(self)
        root.setContentsMargins(14, 12, 12, 12)
        root.setSpacing(10)

        self.mic_btn = QPushButton()
        self.mic_btn.setObjectName("micBtn")
        self.mic_btn.setFixedSize(44, 44)
        self.mic_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.mic_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mic_btn.clicked.connect(self.micClicked)
        root.addWidget(self.mic_btn)

        text_box = QVBoxLayout()
        text_box.setSpacing(2)
        text_box.setContentsMargins(0, 0, 0, 0)
        self.title_label = QLabel("点击说话")
        self.title_label.setObjectName("titleLabel")
        self.title_label.setFont(QFont("Microsoft YaHei UI", 11, QFont.Weight.Bold))
        self.sub_label = QLabel(f"快捷键 {hotkey_hint} 或 F8")
        self.sub_label.setObjectName("subLabel")
        self.sub_label.setFont(QFont("Microsoft YaHei UI", 8))
        text_box.addWidget(self.title_label)
        text_box.addWidget(self.sub_label)
        root.addLayout(text_box, 1)

        self.wave = WaveBars()
        root.addWidget(self.wave)

        btn_style = """
            QToolButton { background: transparent; border: none; border-radius: 14px; }
            QToolButton:hover { background: rgba(255,255,255,26); }
            QToolButton:pressed { background: rgba(255,255,255,45); }
        """
        self.history_btn = self._make_tool(_draw_simple_icon("clock", QColor("#B9C0CE")), btn_style, "最近识别记录")
        self.history_btn.clicked.connect(self.historyClicked)
        root.addWidget(self.history_btn)

        self.settings_btn = self._make_tool(_draw_simple_icon("sliders", QColor("#B9C0CE")), btn_style, "设置")
        self.settings_btn.clicked.connect(self.settingsClicked)
        root.addWidget(self.settings_btn)

        self.close_btn = self._make_tool(_draw_simple_icon("close", QColor("#8E96A6")), btn_style, "收起悬浮条（后台继续按快捷键可用，彻底退出请右键托盘图标）")
        self.close_btn.clicked.connect(self.hideToTrayRequested)
        root.addWidget(self.close_btn)

        self.set_state("idle")

    def _make_tool(self, icon: QIcon, style: str, tip: str) -> QToolButton:
        b = QToolButton()
        b.setIcon(icon)
        b.setIconSize(QSize(18, 18))
        b.setFixedSize(28, 28)
        b.setStyleSheet(style)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setToolTip(tip)
        return b

    def _apply_flags(self, top: bool) -> None:
        flags = (Qt.WindowType.FramelessWindowHint |
                 Qt.WindowType.WindowDoesNotAcceptFocus |
                 Qt.WindowType.Tool)
        if top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self._always_on_top = top

    def set_always_on_top(self, top: bool) -> None:
        visible = self.isVisible()
        self._apply_flags(top)
        if visible:
            self.show()

    def set_continuous_state(self, checked: bool) -> None:
        self._continuous_mode = checked

    def set_hotkey_hint(self, hint: str) -> None:
        self._hotkey_hint = hint
        if self._state == "idle":
            self.sub_label.setText(f"快捷键 {hint} 或 F8")

    def set_state(self, state: str, title: str = "", sub: str = "") -> None:
        self._state = state
        style = """
            #titleLabel { color: #F3F4F6; background: transparent; }
            #subLabel { color: #9CA3AF; background: transparent; }
        """
        if state == "idle":
            title = title or "点击说话"
            sub = sub or f"快捷键 {self._hotkey_hint} 或 F8"
            bg = "#2E6BFF"
            mic_col = QColor("#FFFFFF")
        elif state == "recording":
            title = title or "正在聆听"
            sub = sub or "停顿自动结束 · Esc取消"
            bg = "#EF4444"
            mic_col = QColor("#FFFFFF")
        elif state == "busy":
            title = title or "正在极速识别…"
            sub = sub or "本地模型运算中"
            bg = "#F59E0B"
            mic_col = QColor("#FFFFFF")
        elif state == "loading":
            title = title or "正在唤醒语音引擎…"
            sub = sub or "首次约 2 秒，之后常驻秒出字"
            bg = "#374151"
            mic_col = QColor("#D1D5DB")
        elif state == "done":
            title = title or "已输入"
            sub = sub or ""
            bg = "#10B981"
            mic_col = QColor("#FFFFFF")
        elif state == "error":
            title = title or "出错了"
            sub = sub or ""
            bg = "#B91C1C"
            mic_col = QColor("#FFFFFF")
        else:
            bg = "#2E6BFF"
            mic_col = QColor("#FFFFFF")

        self.mic_btn.setStyleSheet(
            f"#micBtn {{ background: {bg}; border: none; border-radius: 22px; }}"
            f"#micBtn:hover {{ background: {bg}; border: 1px solid rgba(255,255,255,90); }}"
        )
        self.mic_btn.setIcon(QIcon(make_mic_pixmap(mic_col, 26)))
        self.mic_btn.setIconSize(QSize(26, 26))
        self.title_label.setText(title)
        self.sub_label.setText(sub)
        self.title_label.setToolTip(sub if sub else title)
        self.setStyleSheet(style)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        # 柔和外阴影
        for i, alpha in [(4, 18), (3, 26), (2, 34)]:
            p.setBrush(QColor(0, 0, 0, alpha))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(self.rect().adjusted(6 - i, 6 - i + 2, -6 + i, -6 + i + 2), 24, 24)
        # 主背景（半透明深色毛玻璃质感）
        bg = QLinearGradient(0, 6, 0, self.height() - 6)
        bg.setColorAt(0, QColor(38, 40, 50, 242))
        bg.setColorAt(1, QColor(24, 26, 33, 244))
        p.setBrush(bg)
        p.setPen(QPen(QColor(255, 255, 255, 28), 1))
        p.drawRoundedRect(self.rect().adjusted(6, 6, -6, -6), 24, 24)
        p.end()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressing = True
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event):
        if self._pressing and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()

    def mouseReleaseEvent(self, event):
        self._pressing = False

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.micClicked.emit()

    def contextMenuEvent(self, event):
        m = QMenu(self)
        m.setStyleSheet("""
            QMenu { background: #23252E; color: #E5E7EB; border: 1px solid #3A3D4B; border-radius: 8px; padding: 6px; }
            QMenu::item { padding: 6px 20px; border-radius: 5px; }
            QMenu::item:selected { background: #2E6BFF; }
            QMenu::indicator { width: 14px; height: 14px; }
        """)
        act_toggle = m.addAction("停止说话" if self._state == "recording" else "开始说话")
        act_toggle.triggered.connect(lambda: self.micClicked.emit())

        act_cont = QAction("连续听写模式（逐句自动上屏）", m)
        act_cont.setCheckable(True)
        act_cont.setChecked(self._continuous_mode)
        m.addAction(act_cont)

        act_top = QAction("悬浮窗始终置顶", m)
        act_top.setCheckable(True)
        act_top.setChecked(self._always_on_top)
        m.addAction(act_top)

        m.addSeparator()
        m.addAction("设置…", self.settingsClicked.emit)
        m.addAction("识别历史", self.historyClicked.emit)
        m.addSeparator()
        m.addAction("隐藏悬浮条", self.hideToTrayRequested.emit)
        m.addAction("退出闪说", self.quitRequested.emit)

        chosen = m.exec(event.globalPos())
        if chosen is act_top:
            self.toggleTopRequested.emit(act_top.isChecked())
        elif chosen is act_cont:
            self.toggleContinuousRequested.emit(act_cont.isChecked())
