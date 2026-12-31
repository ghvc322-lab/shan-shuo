# -*- coding: utf-8 -*-
"""闪说语音 —— 即点即用、说完自动把文字输入到当前对话框的本地离线语音输入工具。"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtGui import QAction, QFont, QIcon
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

import engine
import win_utils
from dialogs import HistoryDialog, SettingsDialog, get_dark_style
from ui import FloatingPill, make_app_icon, save_ico

APP_NAME = "闪说语音"
APP_VERSION = "1.1.5"
DATA_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / "ShanShuo"
CONFIG_PATH = DATA_DIR / "config.json"
HISTORY_PATH = DATA_DIR / "history.json"

DEFAULT_CFG = {
    "hotkey": "Alt+V",
    "auto_stop": True,
    "silence_ms": 800,
    "continuous": False,
    "input_method": "sendinput",
    "auto_enter": False,
    "strip_punct": False,
    "strip_emoji": True,
    "strip_end_punct": True,
    "mic_name": "",
    "always_on_top": True,
    "widget_pos": None,
}


def load_config() -> dict:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    cfg = dict(DEFAULT_CFG)
    try:
        if CONFIG_PATH.exists():
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for k in cfg:
                    if k in data:
                        cfg[k] = data[k]
    except Exception:
        pass
    return cfg


def save_config(cfg: dict) -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def load_history() -> list[dict]:
    try:
        if HISTORY_PATH.exists():
            data = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data[-100:]
    except Exception:
        pass
    return []


def save_history(items: list[dict]) -> None:
    try:
        # 紧凑写入，少占磁盘 IO
        HISTORY_PATH.write_text(
            json.dumps(items[-100:], ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
        )
    except Exception:
        pass


def trim_working_set() -> None:
    """把进程工作集交还给系统（任务管理器里看到的内存占用大幅下降）。
    模型数据仍留在系统内存缓存里，下次识别时自动换回，实测几乎不影响速度。"""
    try:
        import ctypes
        from ctypes import wintypes
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        psapi.EmptyWorkingSet.argtypes = [wintypes.HANDLE]
        psapi.EmptyWorkingSet.restype = wintypes.BOOL
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.EmptyWorkingSet(kernel32.GetCurrentProcess())
    except Exception:
        pass


class VoiceController(QObject):
    def __init__(self, app: QApplication):
        super().__init__()
        self.app = app
        self.cfg = load_config()
        self.history = load_history()
        self.model_ready = False
        self._start_when_ready = False
        self._pending: dict[int, int] = {}
        self._cancelled_sids: set[int] = set()
        self._last_level = 0.0
        self._rec_start_ts = 0.0
        self._ui_token = 0
        self._pill_auto_shown = False
        self._last_title_text = ""

        # 悬浮胶囊
        self.pill = FloatingPill(self.cfg["hotkey"], bool(self.cfg["always_on_top"]))
        self.pill.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.pill.micClicked.connect(self.toggle_recording)
        self.pill.settingsClicked.connect(self.open_settings)
        self.pill.historyClicked.connect(self.open_history)
        self.pill.hideToTrayRequested.connect(self.hide_pill)
        self.pill.quitRequested.connect(self.quit_app)
        self.pill.toggleContinuousRequested.connect(self._on_context_continuous)
        self.pill.toggleTopRequested.connect(self._on_context_top)

        self._place_pill_initial()

        # 弹窗按需创建（首次打开设置/历史时才构建，减少启动耗时与常驻内存）
        self.settings_dlg = None
        self.history_dlg = None

        # 识别引擎与录音器
        model_dir = engine.find_model_dir()
        self.recognizer = engine.RecognizerWorker(model_dir, lambda: self.cfg)
        self.recognizer.ready.connect(self._on_model_ready)
        self.recognizer.loadFailed.connect(self._on_model_failed)
        self.recognizer.recognized.connect(self._on_recognized)
        self.recognizer.emptyResult.connect(self._on_empty_result)
        self.recognizer.statusText.connect(lambda s: self.pill.set_state("error", "识别提示", s))

        self.recorder = engine.AudioRecorder(model_dir, lambda: self.cfg)
        self.recorder.levelChanged.connect(self._on_level)
        self.recorder.segmentReady.connect(self._on_segment)
        self.recorder.finishedSession.connect(self._on_session_finished)
        self.recorder.errorOccurred.connect(self._on_record_error)

        # 热键
        self.hotkeys = win_utils.HotkeyManager(self.cfg["hotkey"], secondary_f8=True)
        self.hotkeys.triggered.connect(self.toggle_recording)
        self.hotkeys.escTriggered.connect(self.cancel_recording)
        self.hotkeys.error.connect(self._on_hotkey_error)

        # 定时器：只在录音期间驱动录音计时与律动条（约 30 帧/秒），空闲时完全停止，后台不唤醒 CPU
        self.ui_timer = QTimer(self)
        self.ui_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.ui_timer.setInterval(33)
        self.ui_timer.timeout.connect(self._tick_ui)

        # 位置保存定时检查（开销极小，仅在悬浮条被拖动后写入一次配置）
        self._last_saved_pos = self.pill.pos()
        self.pos_timer = QTimer(self)
        self.pos_timer.setInterval(1500)
        self.pos_timer.timeout.connect(self._check_save_pos)
        self.pos_timer.start()

        # 空闲内存整理：一段时间不说话就把工作集还给系统，任务管理器里常驻内存大幅下降
        self.mem_timer = QTimer(self)
        self.mem_timer.setSingleShot(True)
        self.mem_timer.timeout.connect(self._trim_memory_if_idle)

        # 托盘图标
        self.tray = QSystemTrayIcon(make_app_icon(), self.app)
        self.tray.setToolTip(f"{APP_NAME} v{APP_VERSION} - 按 Alt+V 或 F8 说话")
        self._build_tray_menu()
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

        self.pill.set_state("loading")
        self.pill.show()
        QTimer.singleShot(50, self._fix_pill_win32)
        self.app.aboutToQuit.connect(self._cleanup)

    # ---------------- 基础辅助 ----------------
    def _place_pill_initial(self):
        screen = QApplication.primaryScreen().availableGeometry()
        pos = self.cfg.get("widget_pos")
        if isinstance(pos, (list, tuple)) and len(pos) == 2:
            x, y = int(pos[0]), int(pos[1])
            # 确保在可视屏幕范围内
            x = max(screen.left(), min(x, screen.right() - self.pill.width()))
            y = max(screen.top(), min(y, screen.bottom() - self.pill.height()))
            self.pill.move(x, y)
        else:
            x = screen.center().x() - self.pill.width() // 2
            y = screen.bottom() - self.pill.height() - 32
            self.pill.move(x, y)

    def _fix_pill_win32(self):
        try:
            hwnd = int(self.pill.winId())
            win_utils.apply_noactivate(hwnd)
        except Exception:
            pass

    def _ensure_pill_visible_for_session(self):
        """悬浮条已收起时被唤起使用：临时显示悬浮条作为“正在使用”的提示。"""
        if not self.pill.isVisible():
            self._pill_auto_shown = True
            self.pill.show()
            self._fix_pill_win32()
            self.pill.raise_()
            self._refresh_tray_state()

    def _auto_hide_pill_later(self, delay_ms: int = 2400):
        if self._pill_auto_shown:
            QTimer.singleShot(delay_ms, self._auto_hide_pill_now)

    def _auto_hide_pill_now(self):
        if not self._pill_auto_shown or self.recorder.is_recording:
            return
        if any(v > 0 for v in self._pending.values()):
            return
        self._pill_auto_shown = False
        if self.pill.isVisible():
            self.pill.hide()
            self._refresh_tray_state()

    def _arm_mem_trim(self, delay_ms: int = 90000):
        """空闲 1.5 分钟后整理一次工作集；每次说话/识别完成后重新计时。"""
        try:
            self.mem_timer.start(delay_ms)
        except Exception:
            pass

    def _trim_memory_if_idle(self):
        if self.recorder.is_recording or any(v > 0 for v in self._pending.values()):
            self.mem_timer.start(30000)
            return
        try:
            for dlg in (self.settings_dlg, self.history_dlg):
                if dlg is not None and dlg.isVisible():
                    self.mem_timer.start(30000)
                    return
        except Exception:
            pass
        trim_working_set()

    def _check_save_pos(self):
        if self.pill.isVisible():
            p = self.pill.pos()
            if abs(p.x() - self._last_saved_pos.x()) + abs(p.y() - self._last_saved_pos.y()) > 4:
                self._last_saved_pos = p
                self.cfg["widget_pos"] = [p.x(), p.y()]
                save_config(self.cfg)

    def _build_tray_menu(self):
        m = QMenu()
        m.setStyleSheet(get_dark_style())
        self.act_rec = QAction("开始说话", m)
        self.act_rec.triggered.connect(self.toggle_recording)
        m.addAction(self.act_rec)

        self.act_cont = QAction("连续听写模式", m)
        self.act_cont.setCheckable(True)
        self.act_cont.setChecked(bool(self.cfg.get("continuous")))
        self.act_cont.triggered.connect(self._on_context_continuous)
        m.addAction(self.act_cont)

        self.act_top = QAction("悬浮窗始终置顶", m)
        self.act_top.setCheckable(True)
        self.act_top.setChecked(bool(self.cfg.get("always_on_top", True)))
        self.act_top.triggered.connect(self._on_context_top)
        m.addAction(self.act_top)

        m.addSeparator()
        m.addAction("设置…", self.open_settings)
        m.addAction("识别历史", self.open_history)
        self.act_show_pill = QAction("显示悬浮条", m)
        self.act_show_pill.triggered.connect(self.toggle_pill_visibility)
        m.addAction(self.act_show_pill)
        m.addSeparator()
        self.act_version = QAction(f"闪说语音 v{APP_VERSION}", m)
        self.act_version.setEnabled(False)
        m.addAction(self.act_version)
        m.addAction("退出闪说", self.quit_app)
        self.tray.setContextMenu(m)

    # ---------------- 窗口与菜单交互 ----------------
    def hide_pill(self):
        self._pill_auto_shown = False
        self.pill.hide()
        self._refresh_tray_state()
        self.tray.showMessage(APP_NAME, f"悬浮条已收起，后台仍在运行。\n随时按 {self.cfg['hotkey']} 或 F8 说话，文字自动输入到光标处。", QSystemTrayIcon.MessageIcon.Information, 3500)

    def toggle_pill_visibility(self):
        self._pill_auto_shown = False
        if self.pill.isVisible():
            self.pill.hide()
        else:
            self.pill.show()
            self._fix_pill_win32()
            self.pill.raise_()
        self._refresh_tray_state()

    def _on_tray_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self._pill_auto_shown = False
            if not self.pill.isVisible():
                self.pill.show()
                self._fix_pill_win32()
            self.pill.raise_()
            self._refresh_tray_state()

    def _on_context_continuous(self, checked: bool):
        self.cfg["continuous"] = bool(checked)
        self.pill.set_continuous_state(bool(checked))
        self.act_cont.setChecked(bool(checked))
        save_config(self.cfg)
        if self.recorder.is_recording:
            self.recorder.stop_and_finish()

    def _on_context_top(self, checked: bool):
        self.cfg["always_on_top"] = bool(checked)
        self.pill.set_always_on_top(bool(checked))
        self.act_top.setChecked(bool(checked))
        save_config(self.cfg)
        self._fix_pill_win32()

    def _refresh_tray_state(self):
        self.act_rec.setText("停止说话" if self.recorder.is_recording else "开始说话")
        self.act_show_pill.setText("隐藏悬浮条" if self.pill.isVisible() else "显示悬浮条")
        self.pill.set_continuous_state(bool(self.cfg.get("continuous")))

    def open_settings(self):
        if self.settings_dlg is None:
            dlg = SettingsDialog(APP_VERSION)
            dlg.setWindowIcon(make_app_icon())
            dlg.saved.connect(self.apply_config)
            dlg.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
            self.settings_dlg = dlg
        self.settings_dlg.open_for(self.cfg)

    def open_history(self):
        self.history_dlg = HistoryDialog(self.history)
        self.history_dlg.setWindowIcon(make_app_icon())
        self.history_dlg.show()

    def apply_config(self, new_cfg: dict):
        old_hotkey = self.cfg.get("hotkey")
        self.cfg.update(new_cfg)
        save_config(self.cfg)
        self.pill.set_always_on_top(bool(self.cfg["always_on_top"]))
        self.pill.set_hotkey_hint(self.cfg["hotkey"])
        self.pill.set_continuous_state(bool(self.cfg.get("continuous")))
        self.act_top.setChecked(bool(self.cfg["always_on_top"]))
        self.act_cont.setChecked(bool(self.cfg.get("continuous")))
        self._fix_pill_win32()
        if new_cfg.get("hotkey") and new_cfg["hotkey"] != old_hotkey:
            self.hotkeys.rebind(new_cfg["hotkey"])
        self.tray.setToolTip(f"{APP_NAME} v{APP_VERSION} - 按 {self.cfg['hotkey']} 或 F8 说话")

    # ---------------- 录音状态控制 ----------------
    def toggle_recording(self):
        if self.recorder.is_recording:
            self._ui_token += 1
            self.recorder.stop_and_finish()
            self.pill.set_state("busy", "正在结束并识别…", "马上把文字送到输入框")
            return
        if not self.model_ready:
            self._start_when_ready = True
            self._ensure_pill_visible_for_session()
            self.pill.set_state("loading", "正在唤醒语音引擎…", "模型加载好后自动开始录音")
            return
        self.start_recording()

    def start_recording(self):
        if self.recorder.is_recording:
            return
        self._ui_token += 1
        self._pending.clear()
        self._cancelled_sids.clear()
        self._rec_start_ts = time.time()
        self._last_level = 0.0
        ok = self.recorder.start()
        if not ok:
            return
        self.hotkeys.set_esc_cancel(True)
        self._ensure_pill_visible_for_session()
        self._last_title_text = ""
        self.ui_timer.start()
        self.tray.setToolTip(f"{APP_NAME} v{APP_VERSION}（正在聆听）- 按 {self.cfg['hotkey']} 或 F8 结束")
        if self.cfg.get("continuous"):
            self.pill.set_state("recording", "连续听写中", "逐句上屏 · 再按热键停")
        elif self.cfg.get("auto_stop"):
            self.pill.set_state("recording", "正在聆听", "停顿自动结束 · Esc取消")
        else:
            self.pill.set_state("recording", "正在录音", "说完再点一下结束")
        self._refresh_tray_state()

    def cancel_recording(self):
        if not self.recorder.is_recording:
            return
        sid = self.recorder.session_id
        self._cancelled_sids.add(sid)
        self.recorder.cancel()
        self.recognizer.clear_queue()
        self._pending.clear()
        self.hotkeys.set_esc_cancel(False)
        self._ui_token += 1
        self._stop_rec_ui()
        self.pill.set_state("idle", "已取消本次语音", f"快捷键 {self.cfg['hotkey']} 或 F8 重新开始")
        QTimer.singleShot(1800, lambda: self.pill.set_state("idle") if not self.recorder.is_recording else None)
        self._auto_hide_pill_later(2000)
        self.tray.setToolTip(f"{APP_NAME} v{APP_VERSION} - 按 {self.cfg['hotkey']} 或 F8 说话")

    # ---------------- 回调 ----------------
    def _on_model_ready(self):
        self.model_ready = True
        self.tray.setToolTip(f"{APP_NAME} v{APP_VERSION}（就绪）- 按 {self.cfg['hotkey']} 或 F8 说话")
        if self._start_when_ready:
            self._start_when_ready = False
            self.start_recording()
        elif not self.recorder.is_recording:
            self.pill.set_state("idle")
        self._arm_mem_trim()

    def _on_model_failed(self, msg: str):
        self.pill.set_state("error", "引擎加载失败", msg[:30])
        self.tray.showMessage(APP_NAME, msg, QSystemTrayIcon.MessageIcon.Critical, 8000)

    def _on_level(self, level: float):
        self._last_level = level

    def _stop_rec_ui(self):
        """录音结束：停掉界面刷新定时器，律动条恢复静止灰色，空闲时后台零唤醒。"""
        self.ui_timer.stop()
        self.pill.wave.tick(0.0, False)

    def _tick_ui(self):
        if not self.recorder.is_recording:
            self.ui_timer.stop()
            return
        if self.pill.isVisible():
            self.pill.wave.tick(self._last_level, True)
        sec = time.time() - self._rec_start_ts
        mode_label = "连续听写中" if self.cfg.get("continuous") else "正在聆听"
        txt = f"{mode_label}  {sec:.1f}s"
        if txt != self._last_title_text:
            self._last_title_text = txt
            self.pill.title_label.setText(txt)

    def _on_segment(self, sid: int, audio):
        self._pending[sid] = self._pending.get(sid, 0) + 1
        self.recognizer.submit(sid, audio)
        if not self.recorder.is_recording:
            self.pill.set_state("busy")

    def _on_session_finished(self, sid: int, reason: str):
        self.hotkeys.set_esc_cancel(False)
        self._last_level = 0.0
        self._stop_rec_ui()
        self._refresh_tray_state()
        self._arm_mem_trim()
        if reason == "cancel" or sid in self._cancelled_sids:
            return
        pend = self._pending.get(sid, 0)
        if pend > 0:
            self.pill.set_state("busy")
        elif reason == "no_speech":
            self.pill.set_state("idle", "没听到说话声", "去设置里切换麦克风，或检查耳机麦克风静音开关")
            QTimer.singleShot(3000, lambda: self.pill.set_state("idle") if not self.recorder.is_recording else None)
            self._auto_hide_pill_later(3200)
        else:
            self.pill.set_state("idle", "未识别到文字", "请再试一次")
            self._auto_hide_pill_later(2200)
        self.tray.setToolTip(f"{APP_NAME} v{APP_VERSION} - 按 {self.cfg['hotkey']} 或 F8 说话")

    def _on_recognized(self, sid: int, text: str, ms: float, dur: float):
        self._pending[sid] = max(0, self._pending.get(sid, 1) - 1)
        if sid in self._cancelled_sids:
            return

        # 先把文字注入当前前台输入框，界面提示与历史记录稍后再更新，体感更快
        ok, tip = win_utils.inject_text(
            text,
            method=self.cfg.get("input_method", "sendinput"),
            auto_enter=bool(self.cfg.get("auto_enter", False)),
        )

        if self.recorder.is_recording:
            # 连续模式下仍在听下一句，只更新副标题不打断录音提示
            self.pill.sub_label.setText(f"已输入上一句（{ms / 1000:.2f}s）：{text[:16]}")
        elif ok:
            short = text if len(text) <= 12 else text[:12] + "…"
            self.pill.set_state("done", short, f"{ms / 1000:.2f}s 极速识别 · 已自动输入")
            self._ui_token += 1
            token = self._ui_token
            QTimer.singleShot(2200, lambda: self._restore_idle_if(token))
            self._auto_hide_pill_later(2400)
        else:
            self.pill.set_state("idle", "文字已复制到剪贴板", tip or "按 Ctrl+V 粘贴")
            self._auto_hide_pill_later(3000)

        entry = {
            "time": datetime.now().strftime("%H:%M:%S"),
            "text": text,
            "ms": round(ms, 1),
            "audio_s": round(dur, 2),
        }
        self.history.append(entry)
        self.history = self.history[-100:]
        save_history(self.history)
        self._arm_mem_trim()

    def _on_empty_result(self, sid: int):
        self._pending[sid] = max(0, self._pending.get(sid, 1) - 1)
        if self.recorder.is_recording or sid in self._cancelled_sids:
            return
        if self._pending.get(sid, 0) == 0:
            self.pill.set_state("idle", "没听清内容", "靠近麦克风再试一次")
            self._ui_token += 1
            token = self._ui_token
            QTimer.singleShot(2200, lambda: self._restore_idle_if(token))
            self._auto_hide_pill_later(2400)
        self._arm_mem_trim()

    def _restore_idle_if(self, token: int):
        if token == self._ui_token and not self.recorder.is_recording:
            self.pill.set_state("idle")

    def _on_record_error(self, msg: str):
        self._stop_rec_ui()
        self.pill.set_state("error", "录音异常", msg[:26])
        self.tray.showMessage(APP_NAME, msg, QSystemTrayIcon.MessageIcon.Warning, 6000)
        self._auto_hide_pill_later(3200)

    def _on_hotkey_error(self, msg: str):
        self.tray.showMessage(APP_NAME, msg, QSystemTrayIcon.MessageIcon.Warning, 6000)
        if not self.recorder.is_recording:
            self.pill.set_state("idle", "快捷键被占用", "点右上角设置图标可更换快捷键")

    def quit_app(self):
        self._cleanup()
        self.app.quit()

    def _cleanup(self):
        if getattr(self, "_cleaned", False):
            return
        self._cleaned = True
        try:
            self.ui_timer.stop()
            self.pos_timer.stop()
            self.mem_timer.stop()
        except Exception:
            pass
        try:
            self.recorder.cancel()
            self.recorder.join(2.5)
            self.hotkeys.shutdown()
            self.recognizer.shutdown()
            self.recognizer.join(2.5)
            self.tray.hide()
        except Exception:
            pass


def main():
    if not win_utils.acquire_single_instance():
        # 已在运行时再次双击：尝试把悬浮条唤到前台
        hwnd = win_utils.user32.FindWindowW(None, "ShanShuoFloating")
        if hwnd:
            win_utils.user32.ShowWindow(hwnd, 5)  # SW_SHOW
        return

    QApplication.setApplicationName(APP_NAME)
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setFont(QFont("Microsoft YaHei UI", 9))
    icon = make_app_icon()
    app.setWindowIcon(icon)
    save_ico(icon, DATA_DIR / "app.ico")

    ctrl = VoiceController(app)
    code = app.exec()
    ctrl._cleanup()
    # 避免第三方 C++ 运行时（ONNX/PortAudio）在解释器退出析构阶段崩溃
    os._exit(code if code is not None else 0)


if __name__ == "__main__":
    main()
