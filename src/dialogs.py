# -*- coding: utf-8 -*-
"""设置窗口与识别历史窗口。"""
from __future__ import annotations

import time
from pathlib import Path

import sounddevice as sd
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QFont, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFormLayout, QFrame, QHBoxLayout, QLabel,
    QListWidget, QListWidgetItem, QMessageBox, QProgressBar, QPushButton, QRadioButton,
    QScrollArea, QSlider, QVBoxLayout, QWidget,
)

import engine
import win_utils

DARK_STYLE = """
QDialog { background: #181A21; color: #E5E7EB; font-family: "Microsoft YaHei UI"; font-size: 13px; }
QFrame#card { background: #22252F; border: 1px solid rgba(255,255,255,18); border-radius: 12px; }
QLabel { color: #E5E7EB; background: transparent; }
QLabel#cardTitle { color: #FFFFFF; font-weight: bold; font-size: 14px; }
QLabel#muted { color: #9CA3AF; font-size: 12px; }
QCheckBox, QRadioButton { color: #E5E7EB; spacing: 8px; padding: 3px 0; }
QCheckBox:disabled, QRadioButton:disabled { color: #6B7280; }
QCheckBox::indicator { width: 16px; height: 16px; border-radius: 4px; border: 1.5px solid #59627A; background: #181A22; }
QCheckBox::indicator:hover { border-color: #4F86FF; }
QCheckBox::indicator:checked { background: #2E6BFF; border: 1.5px solid #2E6BFF; image: url("__CHECK_PNG__"); }
QCheckBox::indicator:disabled { background: #252834; border-color: #363B4D; }
QRadioButton::indicator { width: 16px; height: 16px; border-radius: 9px; border: 1.5px solid #59627A; background: #181A22; }
QRadioButton::indicator:hover { border-color: #4F86FF; }
QRadioButton::indicator:checked { background: #2E6BFF; border: 1.5px solid #2E6BFF; }
QPushButton {
    background: #2E3342; color: #F3F4F6; border: 1px solid #3B4154;
    border-radius: 8px; padding: 7px 14px;
}
QPushButton:hover { background: #394056; }
QPushButton#primary { background: #2E6BFF; border: none; font-weight: bold; padding: 9px 22px; }
QPushButton#primary:hover { background: #4580FF; }
QPushButton#capturing { background: #1D4ED8; border: 1px solid #60A5FA; color: #FFFFFF; }
QComboBox {
    background: #191B23; color: #F3F4F6; border: 1px solid #3B4154; border-radius: 7px; padding: 6px 10px;
}
QComboBox QAbstractItemView { background: #23252E; color: #F3F4F6; selection-background-color: #2E6BFF; }
QSlider::groove:horizontal { height: 5px; background: #353949; border-radius: 3px; }
QSlider::handle:horizontal { width: 16px; height: 16px; margin: -6px 0; border-radius: 8px; background: #2E6BFF; }
QSlider::sub-page:horizontal { background: #2E6BFF; border-radius: 3px; }
QProgressBar { background: #191B23; border: 1px solid #343849; border-radius: 5px; height: 12px; text-align: center; }
QProgressBar::chunk { background: #10B981; border-radius: 4px; }
QListWidget { background: #1D1F28; border: 1px solid #323644; border-radius: 8px; color: #F3F4F6; padding: 4px; }
QListWidget::item { padding: 8px 10px; border-bottom: 1px solid rgba(255,255,255,10); }
QListWidget::item:selected { background: #2E6BFF; border-radius: 5px; }
"""


_cached_style = None


def get_dark_style() -> str:
    global _cached_style
    if _cached_style is not None:
        return _cached_style
    try:
        import os
        from PySide6.QtGui import QPainter, QPen, QColor, QPixmap
        p_dir = Path(os.environ.get("APPDATA", str(Path.home()))) / "ShanShuo"
        p_dir.mkdir(parents=True, exist_ok=True)
        png = p_dir / "check.png"
        if not png.exists():
            pm = QPixmap(32, 32)
            pm.fill(Qt.GlobalColor.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            pen = QPen(QColor("#FFFFFF"), 3.6)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.drawLine(8, 17, 14, 23)
            p.drawLine(14, 23, 25, 9)
            p.end()
            pm.save(str(png), "PNG")
        url = png.as_posix()
    except Exception:
        url = ""
    _cached_style = DARK_STYLE.replace("__CHECK_PNG__", url)
    return _cached_style


class HotkeyButton(QPushButton):
    captured = Signal(str)

    def __init__(self, hotkey: str, parent=None):
        super().__init__(hotkey, parent)
        self._hotkey = hotkey
        self._capturing = False
        self.clicked.connect(self.start_capture)

    def start_capture(self):
        self._capturing = True
        self.setObjectName("capturing")
        self.setStyleSheet("")
        self.setText("请按下新的快捷键…（Esc 取消）")
        self.setFocus()
        self.grabKeyboard()

    def cancel_capture(self):
        if self._capturing:
            self._capturing = False
            self.releaseKeyboard()
            self.setObjectName("")
            self.setText(self._hotkey)

    def keyPressEvent(self, event):
        if not self._capturing:
            super().keyPressEvent(event)
            return
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.cancel_capture()
            return
        if key in (Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt, Qt.Key.Key_Meta):
            return

        parts = []
        mods = event.modifiers()
        if mods & Qt.KeyboardModifier.ControlModifier:
            parts.append("Ctrl")
        if mods & Qt.KeyboardModifier.AltModifier:
            parts.append("Alt")
        if mods & Qt.KeyboardModifier.ShiftModifier:
            parts.append("Shift")
        if mods & Qt.KeyboardModifier.MetaModifier:
            parts.append("Win")

        if Qt.Key.Key_A <= key <= Qt.Key.Key_Z:
            key_name = chr(key)
        elif Qt.Key.Key_0 <= key <= Qt.Key.Key_9:
            key_name = chr(key)
        elif Qt.Key.Key_F1 <= key <= Qt.Key.Key_F12:
            key_name = f"F{key - Qt.Key.Key_F1 + 1}"
        elif key == Qt.Key.Key_Space:
            key_name = "Space"
        elif key == Qt.Key.Key_Tab:
            key_name = "Tab"
        else:
            key_name = QKeySequence(key).toString().strip()

        combo = "+".join(parts + ([key_name] if key_name else []))
        try:
            win_utils.parse_hotkey(combo)
        except Exception as e:
            QMessageBox.warning(self, "快捷键不可用", f"{e}\n请使用如 Alt+V、Ctrl+Shift+V、F8 这类组合。")
            return

        self._capturing = False
        self.releaseKeyboard()
        self._hotkey = combo
        self.setObjectName("")
        self.setText(combo)
        self.captured.emit(combo)


class Card(QFrame):
    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self.vbox = QVBoxLayout(self)
        self.vbox.setContentsMargins(16, 13, 16, 14)
        self.vbox.setSpacing(8)
        if title:
            lbl = QLabel(title)
            lbl.setObjectName("cardTitle")
            self.vbox.addWidget(lbl)


class SettingsDialog(QDialog):
    saved = Signal(dict)
    hotkeyChanged = Signal(str)

    def __init__(self, version: str = "", parent=None):
        super().__init__(parent)
        self._version = version
        self.setWindowTitle(f"闪说语音 v{version} · 设置" if version else "闪说语音 · 设置")
        self.setWindowFlags(Qt.WindowType.Window)
        self.setStyleSheet(get_dark_style())
        self.resize(620, 720)
        self.setMinimumSize(540, 500)
        self._pending_hotkey = "Alt+V"
        self._test_stream = None
        self._test_level = 0.0
        self._test_timer = QTimer(self)
        self._test_timer.setInterval(60)
        self._test_timer.timeout.connect(self._update_test_bar)

        root_lay = QVBoxLayout(self)
        root_lay.setContentsMargins(14, 12, 14, 14)
        root_lay.setSpacing(10)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; } QScrollBar:vertical { background: #1D2029; width: 8px; border-radius: 4px; } QScrollBar::handle:vertical { background: #3A4054; border-radius: 4px; min-height: 30px; }")
        content = QWidget()
        content.setStyleSheet("background: transparent;")
        vbox_content = QVBoxLayout(content)
        vbox_content.setContentsMargins(4, 4, 10, 6)
        vbox_content.setSpacing(10)
        scroll.setWidget(content)
        root_lay.addWidget(scroll, 1)

        tip = QLabel("提示：悬浮条点击不会抢走输入框光标。设置修改后点底部“保存并关闭”生效。")
        tip.setObjectName("muted")
        tip.setWordWrap(True)
        vbox_content.addWidget(tip)

        # 1 快捷键
        c1 = Card("全局快捷键")
        hk_row = QHBoxLayout()
        self.hk_btn = HotkeyButton("Alt+V")
        self.hk_btn.captured.connect(self._on_hotkey_captured)
        hk_row.addWidget(self.hk_btn)
        hk_note = QLabel("备用键 F8 始终可用；录音中按 Esc 取消本次识别")
        hk_note.setObjectName("muted")
        hk_row.addWidget(hk_note, 1)
        c1.vbox.addLayout(hk_row)
        vbox_content.addWidget(c1)

        # 2 录音与断句
        c2 = Card("说话方式与自动断句")
        self.auto_stop_cb = QCheckBox("停顿自动结束（说完话停一下自动识别上屏，不用再点第二次）")
        self.auto_stop_cb.stateChanged.connect(self._sync_mode_enabled)
        c2.vbox.addWidget(self.auto_stop_cb)

        sil_row = QHBoxLayout()
        sil_row.addWidget(QLabel("停顿判定时间："))
        self.sil_slider = QSlider(Qt.Orientation.Horizontal)
        self.sil_slider.setRange(4, 20)
        self.sil_slider.setSingleStep(1)
        self.sil_val = QLabel("0.8 秒")
        self.sil_val.setMinimumWidth(56)
        self.sil_slider.valueChanged.connect(lambda v: self.sil_val.setText(f"{v / 10:.1f} 秒"))
        sil_row.addWidget(self.sil_slider, 1)
        sil_row.addWidget(self.sil_val)
        c2.vbox.addLayout(sil_row)

        self.cont_cb = QCheckBox("连续听写模式（每说一句停顿就自动打一句，再按热键停止）")
        self.cont_cb.stateChanged.connect(self._sync_mode_enabled)
        c2.vbox.addWidget(self.cont_cb)
        vbox_content.addWidget(c2)

        # 3 上屏方式
        c3 = Card("文字输入到对话框的方式")
        self.rb_sendinput = QRadioButton("直接模拟键盘打字（推荐：速度快、不占用剪贴板）")
        self.rb_clipboard = QRadioButton("剪贴板粘贴（个别特殊输入框不识别模拟按键时用它）")
        c3.vbox.addWidget(self.rb_sendinput)
        c3.vbox.addWidget(self.rb_clipboard)
        self.enter_cb = QCheckBox("输入完成后自动按回车（聊天软件里会直接发送消息，默认关闭）")
        c3.vbox.addWidget(self.enter_cb)
        vbox_content.addWidget(c3)

        # 4 文本处理
        c4 = Card("识别文字细节")
        self.emoji_cb = QCheckBox("自动过滤语气表情符号（避免说话语气自动变成 😊 表情）")
        self.punct_cb = QCheckBox("去掉标点符号（只输出纯文字）")
        self.end_punct_cb = QCheckBox("去掉句末的标点符号（保留句中的逗号等，默认勾选）")
        c4.vbox.addWidget(self.emoji_cb)
        c4.vbox.addWidget(self.punct_cb)
        c4.vbox.addWidget(self.end_punct_cb)
        vbox_content.addWidget(c4)

        # 5 麦克风
        c5 = Card("麦克风")
        mic_row = QHBoxLayout()
        self.mic_combo = QComboBox()
        mic_row.addWidget(self.mic_combo, 1)
        self.mic_refresh_btn = QPushButton("刷新")
        self.mic_refresh_btn.clicked.connect(self._refresh_mics)
        mic_row.addWidget(self.mic_refresh_btn)
        self.mic_test_btn = QPushButton("测试麦克风")
        self.mic_test_btn.clicked.connect(self._toggle_mic_test)
        mic_row.addWidget(self.mic_test_btn)
        c5.vbox.addLayout(mic_row)
        self.mic_bar = QProgressBar()
        self.mic_bar.setRange(0, 100)
        self.mic_bar.setValue(0)
        self.mic_bar.setFormat("")
        self.mic_bar.setTextVisible(False)
        self.mic_bar.setMinimumHeight(14)
        c5.vbox.addWidget(self.mic_bar)
        mic_hint = QLabel("说话时绿色条会跳动；没反应就在这里切换到你的耳机/麦克风。")
        mic_hint.setObjectName("muted")
        c5.vbox.addWidget(mic_hint)
        vbox_content.addWidget(c5)

        # 6 系统
        c6 = Card("系统与悬浮窗")
        self.top_cb = QCheckBox("悬浮窗始终置顶（方便随时点击）")
        self.autostart_cb = QCheckBox("开机自动启动闪说（驻留后台，随时按快捷键说话）")
        c6.vbox.addWidget(self.top_cb)
        c6.vbox.addWidget(self.autostart_cb)
        vbox_content.addWidget(c6)

        vbox_content.addStretch(1)

        btn_row = QHBoxLayout()
        self.version_label = QLabel(f"当前版本 v{version}" if version else "")
        self.version_label.setObjectName("muted")
        btn_row.addWidget(self.version_label)
        btn_row.addStretch(1)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("保存并关闭")
        save_btn.setObjectName("primary")
        save_btn.clicked.connect(self._on_save)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(save_btn)
        root_lay.addLayout(btn_row)

    def _sync_mode_enabled(self):
        cont = self.cont_cb.isChecked()
        self.auto_stop_cb.setEnabled(not cont)
        self.sil_slider.setEnabled(not cont or True)

    def _on_hotkey_captured(self, combo: str):
        self._pending_hotkey = combo

    def _refresh_mics(self, select_name: str | None = None):
        cur = select_name if select_name is not None else self.mic_combo.currentData()
        self.mic_combo.clear()
        self.mic_combo.addItem("系统默认麦克风（跟随系统默认设备）", "")
        for d in engine.list_input_devices():
            self.mic_combo.addItem(d["name"], d["name"])
        idx = self.mic_combo.findData(cur or "")
        self.mic_combo.setCurrentIndex(idx if idx >= 0 else 0)

    def open_for(self, cfg: dict):
        self._pending_hotkey = cfg.get("hotkey", "Alt+V")
        self.hk_btn.cancel_capture()
        self.hk_btn._hotkey = self._pending_hotkey
        self.hk_btn.setText(self._pending_hotkey)
        self.auto_stop_cb.setChecked(bool(cfg.get("auto_stop", True)))
        self.sil_slider.setValue(int(round(cfg.get("silence_ms", 800) / 100)))
        self.cont_cb.setChecked(bool(cfg.get("continuous", False)))
        self._sync_mode_enabled()
        method = cfg.get("input_method", "sendinput")
        self.rb_clipboard.setChecked(method == "clipboard")
        self.rb_sendinput.setChecked(method != "clipboard")
        self.enter_cb.setChecked(bool(cfg.get("auto_enter", False)))
        self.emoji_cb.setChecked(bool(cfg.get("strip_emoji", True)))
        self.punct_cb.setChecked(bool(cfg.get("strip_punct", False)))
        self.end_punct_cb.setChecked(bool(cfg.get("strip_end_punct", True)))
        self._refresh_mics(cfg.get("mic_name", ""))
        self.top_cb.setChecked(bool(cfg.get("always_on_top", True)))
        self.autostart_cb.setChecked(win_utils.is_autostart_enabled())
        self.show()
        self.raise_()
        self.activateWindow()

    def _toggle_mic_test(self):
        if self._test_stream is not None:
            self._stop_mic_test()
            return
        mic_name = self.mic_combo.currentData() or ""
        dev = engine.resolve_input_device(mic_name)
        try:
            self._test_stream = sd.InputStream(
                device=dev, samplerate=16000, channels=1, dtype="float32", blocksize=512,
                callback=self._on_test_audio,
            )
            self._test_stream.start()
            self.mic_test_btn.setText("停止测试")
            self._test_timer.start()
        except Exception as e:
            self._test_stream = None
            QMessageBox.warning(self, "无法打开麦克风", f"打不开所选麦克风：\n{e}\n\n请换一个设备试试，或检查麦克风是否被其他程序独占。")

    def _on_test_audio(self, indata, frames, time_info, status):
        rms = float((indata[:, 0] ** 2).mean() ** 0.5)
        self._test_level = min(1.0, rms * 10.0)

    def _update_test_bar(self):
        self.mic_bar.setValue(int(self._test_level * 100))

    def _stop_mic_test(self):
        self._test_timer.stop()
        if self._test_stream is not None:
            try:
                self._test_stream.stop()
                self._test_stream.close()
            except Exception:
                pass
            self._test_stream = None
        self.mic_bar.setValue(0)
        self.mic_test_btn.setText("测试麦克风")

    def _on_save(self):
        if self.hk_btn._capturing:
            self.hk_btn.cancel_capture()
        autostart = self.autostart_cb.isChecked()
        win_utils.set_autostart(autostart)
        new_cfg = {
            "hotkey": self._pending_hotkey,
            "auto_stop": self.auto_stop_cb.isChecked(),
            "silence_ms": self.sil_slider.value() * 100,
            "continuous": self.cont_cb.isChecked(),
            "input_method": "clipboard" if self.rb_clipboard.isChecked() else "sendinput",
            "auto_enter": self.enter_cb.isChecked(),
            "strip_emoji": self.emoji_cb.isChecked(),
            "strip_punct": self.punct_cb.isChecked(),
            "strip_end_punct": self.end_punct_cb.isChecked(),
            "mic_name": self.mic_combo.currentData() or "",
            "always_on_top": self.top_cb.isChecked(),
        }
        self._stop_mic_test()
        self.saved.emit(new_cfg)
        self.accept()

    def reject(self):
        self.hk_btn.cancel_capture()
        self._stop_mic_test()
        super().reject()

    def closeEvent(self, event):
        self.hk_btn.cancel_capture()
        self._stop_mic_test()
        event.accept()


class HistoryDialog(QDialog):
    def __init__(self, items: list[dict], parent=None):
        super().__init__(parent)
        self._items = list(items)
        self.setWindowTitle("闪说语音 · 最近识别记录")
        self.setWindowFlags(Qt.WindowType.Window)
        self.setStyleSheet(get_dark_style())
        self.resize(580, 460)

        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 16)
        tip = QLabel("双击任意一条记录即可复制文字")
        tip.setObjectName("muted")
        v.addWidget(tip)

        self.listw = QListWidget()
        v.addWidget(self.listw, 1)
        self._reload()

        row = QHBoxLayout()
        row.addStretch(1)
        copy_btn = QPushButton("复制选中")
        copy_btn.clicked.connect(self._copy_selected)
        clear_btn = QPushButton("清空记录")
        clear_btn.clicked.connect(self._clear)
        close_btn = QPushButton("关闭")
        close_btn.setObjectName("primary")
        close_btn.clicked.connect(self.accept)
        row.addWidget(copy_btn)
        row.addWidget(clear_btn)
        row.addWidget(close_btn)
        v.addLayout(row)

        self.listw.itemDoubleClicked.connect(lambda _it: self._copy_selected())

    def _reload(self):
        self.listw.clear()
        for it in reversed(self._items[-100:]):
            label = f"[{it.get('time', '')}]  {it.get('text', '')}   （耗时 {it.get('ms', 0):.0f} ms）"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, it.get("text", ""))
            item.setToolTip(it.get("text", ""))
            self.listw.addItem(item)

    def _copy_selected(self):
        item = self.listw.currentItem()
        if item:
            QApplication.clipboard().setText(item.data(Qt.ItemDataRole.UserRole) or "")

    def _clear(self):
        self._items.clear()
        self.listw.clear()
