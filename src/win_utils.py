# -*- coding: utf-8 -*-
"""Windows 原生工具：文字注入、剪贴板、全局热键、窗口焦点保护、开机自启、单实例。"""
from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes
from pathlib import Path
import threading

from PySide6.QtCore import QObject, Signal

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

# ---------------- 常量 ----------------
INPUT_KEYBOARD = 1
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
VK_CONTROL = 0x11
VK_RETURN = 0x0D
VK_ESCAPE = 0x1B
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
WM_APP = 0x8000
WM_REBIND = WM_APP + 10
WM_ESC_ON = WM_APP + 11
WM_ESC_OFF = WM_APP + 12
GWL_EXSTYLE = -20
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002


# ---------------- INPUT 结构（x64 下 sizeof(INPUT) 必须为 40） ----------------
class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", _INPUT_UNION)]


assert ctypes.sizeof(INPUT) in (28, 40), f"Unexpected INPUT size {ctypes.sizeof(INPUT)}"

user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = ctypes.c_long


def apply_noactivate(hwnd: int) -> None:
    """让悬浮窗点击时不抢占当前输入框的焦点。"""
    try:
        style = user32.GetWindowLongW(wintypes.HWND(hwnd), GWL_EXSTYLE)
        user32.SetWindowLongW(wintypes.HWND(hwnd), GWL_EXSTYLE, style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
    except Exception:
        pass


def enable_round_corners(hwnd: int) -> None:
    try:
        # DWMWA_WINDOW_CORNER_PREFERENCE = 33, DWMWCP_ROUND = 2
        val = ctypes.c_int(2)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), 33, ctypes.byref(val), 4)
    except Exception:
        pass


def foreground_pid(hwnd=None) -> int:
    if hwnd is None:
        hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return 0
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _key_input(vk=0, scan=0, flags=0) -> INPUT:
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.union.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
    return inp


def send_vk(vk: int) -> None:
    arr = (INPUT * 2)(_key_input(vk=vk, flags=0), _key_input(vk=vk, flags=KEYEVENTF_KEYUP))
    user32.SendInput(2, arr, ctypes.sizeof(INPUT))


def send_ctrl_v() -> None:
    seq = [
        _key_input(vk=VK_CONTROL, flags=0),
        _key_input(vk=ord("V"), flags=0),
        _key_input(vk=ord("V"), flags=KEYEVENTF_KEYUP),
        _key_input(vk=VK_CONTROL, flags=KEYEVENTF_KEYUP),
    ]
    arr = (INPUT * 4)(*seq)
    user32.SendInput(4, arr, ctypes.sizeof(INPUT))


def send_text_unicode(text: str) -> bool:
    """通过 SendInput(KEYEVENTF_UNICODE) 直接把文字送到当前输入框，不动剪贴板。"""
    if not text:
        return False
    items: list[INPUT] = []
    raw = text.encode("utf-16-le")
    for i in range(0, len(raw), 2):
        code_unit = raw[i] | (raw[i + 1] << 8)
        ch = chr(code_unit)
        if ch == "\r":
            continue
        if ch == "\n":
            items.append(_key_input(vk=VK_RETURN, flags=0))
            items.append(_key_input(vk=VK_RETURN, flags=KEYEVENTF_KEYUP))
        else:
            items.append(_key_input(scan=code_unit, flags=KEYEVENTF_UNICODE))
            items.append(_key_input(scan=code_unit, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))

    # 分批发送，每批最多 60 个字符
    step = 120
    sent_total = 0
    for start in range(0, len(items), step):
        chunk = items[start:start + step]
        arr = (INPUT * len(chunk))(*chunk)
        n = user32.SendInput(len(chunk), arr, ctypes.sizeof(INPUT))
        sent_total += int(n)
        if n != len(chunk):
            time.sleep(0.03)
            # 失败时稍作停顿重试一次当前批剩余
            arr2 = (INPUT * (len(chunk) - n))(*chunk[n:])
            if len(arr2):
                n2 = user32.SendInput(len(arr2), arr2, ctypes.sizeof(INPUT))
                sent_total += int(n2)
        time.sleep(0.002)
    return sent_total >= len(items) * 0.9


# ---------------- 原生 Unicode 剪贴板 ----------------
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HANDLE
kernel32.GlobalLock.argtypes = [wintypes.HANDLE]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [wintypes.HANDLE]
kernel32.GlobalFree.argtypes = [wintypes.HANDLE]
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = wintypes.HANDLE


def get_clipboard_text() -> str | None:
    for _ in range(8):
        if user32.OpenClipboard(None):
            try:
                if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
                    return None
                h = user32.GetClipboardData(CF_UNICODETEXT)
                if not h:
                    return None
                p = kernel32.GlobalLock(h)
                if not p:
                    return None
                try:
                    return ctypes.wstring_at(p)
                finally:
                    kernel32.GlobalUnlock(h)
            finally:
                user32.CloseClipboard()
        time.sleep(0.02)
    return None


def set_clipboard_text(text: str) -> bool:
    data = (text + "\0").encode("utf-16-le")
    for _ in range(8):
        if user32.OpenClipboard(None):
            try:
                user32.EmptyClipboard()
                h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
                if not h:
                    return False
                p = kernel32.GlobalLock(h)
                ctypes.memmove(p, data, len(data))
                kernel32.GlobalUnlock(h)
                if not user32.SetClipboardData(CF_UNICODETEXT, h):
                    kernel32.GlobalFree(h)
                    return False
                return True
            finally:
                user32.CloseClipboard()
        time.sleep(0.02)
    return False


def _restore_clipboard_later(expected_text: str, old_text: str | None, delay: float = 0.9) -> None:
    def _job():
        time.sleep(delay)
        cur = get_clipboard_text()
        if cur == expected_text:
            if old_text is not None:
                set_clipboard_text(old_text)
            else:
                if user32.OpenClipboard(None):
                    try:
                        user32.EmptyClipboard()
                    finally:
                        user32.CloseClipboard()
    threading.Thread(target=_job, daemon=True).start()


def inject_text(text: str, method: str = "sendinput", auto_enter: bool = False, own_pid: int | None = None) -> tuple[bool, str]:
    """
    把文字输入到当前前台窗口。若前台是软件自身窗口，则复制到剪贴板避免误入设置页。
    返回 (是否已直接上屏, 提示信息)。
    """
    my_pid = own_pid if own_pid is not None else os.getpid()
    fg = user32.GetForegroundWindow()
    if fg and foreground_pid(fg) == my_pid:
        set_clipboard_text(text)
        return False, "当前在本软件窗口内，文字已复制到剪贴板（Ctrl+V 粘贴）"

    ok = False
    if method == "clipboard":
        old = get_clipboard_text()
        if set_clipboard_text(text):
            time.sleep(0.03)
            send_ctrl_v()
            ok = True
            _restore_clipboard_later(text, old)
    else:
        ok = send_text_unicode(text)
        if not ok:
            # 某些高权限窗口拦截 SendInput，自动退回剪贴板粘贴再试
            old = get_clipboard_text()
            if set_clipboard_text(text):
                time.sleep(0.03)
                send_ctrl_v()
                ok = True
                _restore_clipboard_later(text, old)

    if ok and auto_enter:
        time.sleep(0.05)
        send_vk(VK_RETURN)
    return ok, "" if ok else "上屏失败：请检查目标窗口，文字已尝试复制到剪贴板"


# ---------------- 热键解析与全局热键线程 ----------------
_KEY_MAP = {
    "space": 0x20, "tab": 0x09, "enter": 0x0D, "esc": 0x1B, "escape": 0x1B,
    "backspace": 0x08, "insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "`": 0xC0, "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD, "\\": 0xDC,
    ";": 0xBA, "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF,
}
for i in range(1, 13):
    _KEY_MAP[f"f{i}"] = 0x6F + i


def parse_hotkey(text: str) -> tuple[int, int]:
    """返回 (modifiers, vk)。支持 'Alt+V'、'Ctrl+Shift+K'、'F8' 等。"""
    parts = [p.strip() for p in text.replace("＋", "+").split("+") if p.strip()]
    mod = MOD_NOREPEAT
    vk = 0
    for p in parts:
        low = p.lower()
        if low == "ctrl" or low == "control":
            mod |= MOD_CONTROL
        elif low == "alt":
            mod |= MOD_ALT
        elif low == "shift":
            mod |= MOD_SHIFT
        elif low in ("win", "super"):
            mod |= MOD_WIN
        elif len(p) == 1 and p.isalnum():
            vk = ord(p.upper())
        elif low in _KEY_MAP:
            vk = _KEY_MAP[low]
        else:
            raise ValueError(f"不支持的按键: {p}")
    if not vk:
        raise ValueError("缺少主按键")
    return mod, vk


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt_x", wintypes.LONG),
        ("pt_y", wintypes.LONG),
    ]


user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.PeekMessageW.argtypes = [ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]

HOTKEY_MAIN = 1
HOTKEY_SECONDARY = 3
HOTKEY_ESC = 2


class HotkeyManager(QObject):
    triggered = Signal()
    escTriggered = Signal()
    error = Signal(str)

    def __init__(self, hotkey_str: str, secondary_f8: bool = True):
        super().__init__()
        self._hotkey_str = hotkey_str
        self._secondary_f8 = secondary_f8
        self._tid = 0
        self._ready = threading.Event()
        self._esc_on = False
        self._pending_rebind = None
        self._thread = threading.Thread(target=self._loop, daemon=True, name="HotkeyLoop")
        self._thread.start()
        self._ready.wait(timeout=3)

    def _register_main(self) -> None:
        try:
            mod, vk = parse_hotkey(self._hotkey_str)
            user32.UnregisterHotKey(None, HOTKEY_MAIN)
            ok = user32.RegisterHotKey(None, HOTKEY_MAIN, mod, vk)
            if not ok:
                self.error.emit(f"快捷键 {self._hotkey_str} 已被其他软件占用，请在设置中更换")
        except Exception as e:
            self.error.emit(f"快捷键设置无效：{e}")

    def _loop(self) -> None:
        self._tid = kernel32.GetCurrentThreadId()
        self._register_main()
        if self._secondary_f8:
            user32.RegisterHotKey(None, HOTKEY_SECONDARY, MOD_NOREPEAT, 0x77)  # F8 备用键
        self._ready.set()
        msg = MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY:
                wid = int(msg.wParam)
                if wid in (HOTKEY_MAIN, HOTKEY_SECONDARY):
                    self.triggered.emit()
                elif wid == HOTKEY_ESC:
                    self.escTriggered.emit()
            elif msg.message == WM_REBIND:
                self._register_main()
            elif msg.message == WM_ESC_ON:
                user32.RegisterHotKey(None, HOTKEY_ESC, MOD_NOREPEAT, VK_ESCAPE)
            elif msg.message == WM_ESC_OFF:
                user32.UnregisterHotKey(None, HOTKEY_ESC)
        user32.UnregisterHotKey(None, HOTKEY_MAIN)
        user32.UnregisterHotKey(None, HOTKEY_SECONDARY)
        user32.UnregisterHotKey(None, HOTKEY_ESC)

    def rebind(self, hotkey_str: str) -> None:
        self._hotkey_str = hotkey_str
        if self._tid:
            user32.PostThreadMessageW(self._tid, WM_REBIND, 0, 0)

    def set_esc_cancel(self, enabled: bool) -> None:
        if self._tid and enabled != self._esc_on:
            self._esc_on = enabled
            user32.PostThreadMessageW(self._tid, WM_ESC_ON if enabled else WM_ESC_OFF, 0, 0)

    def shutdown(self) -> None:
        if self._tid:
            user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)


# ---------------- 单实例与开机自启 ----------------
_MUTEX_NAME = "Local\\ShanShuoVoiceInput_Mutex_2026"
_mutex_handle = None


def acquire_single_instance() -> bool:
    global _mutex_handle
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    _mutex_handle = kernel32.CreateMutexW(None, True, _MUTEX_NAME)
    ERROR_ALREADY_EXISTS = 183
    return kernel32.GetLastError() != ERROR_ALREADY_EXISTS


_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_AUTOSTART_TASK = "ShanShuoVoiceAutoStart"


def _run_hidden(cmd: list[str], timeout: float = 25.0) -> int:
    import subprocess
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0
        proc = subprocess.run(cmd, startupinfo=si, creationflags=flags, capture_output=True, timeout=timeout)
        return int(proc.returncode)
    except Exception:
        return -1


def _sync_autostart_task(enabled: bool, target: str | None = None) -> bool:
    """同时维护“任务计划程序”里的登录启动任务（比 Run 注册表更稳，不怕资源管理器启动项排队被跳过）。"""
    schtasks = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "schtasks.exe")
    if enabled:
        if not target:
            return False
        rc = _run_hidden([
            schtasks, "/Create", "/TN", _AUTOSTART_TASK, "/TR", f'"{target}"',
            "/SC", "ONLOGON", "/RL", "LIMITED", "/F",
        ])
        return rc == 0
    _run_hidden([schtasks, "/Delete", "/TN", _AUTOSTART_TASK, "/F"])
    return True


def _autostart_task_exists() -> bool:
    schtasks = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "schtasks.exe")
    return _run_hidden([schtasks, "/Query", "/TN", _AUTOSTART_TASK]) == 0


def set_autostart(enabled: bool, exe_path: str | None = None) -> bool:
    import winreg
    target = exe_path or (str(Path(__import__("sys").executable).resolve()) if getattr(__import__("sys"), "frozen", False) else "")
    if enabled and not target:
        return False
    ok_run = False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, "ShanShuoVoice", 0, winreg.REG_SZ, f'"{target}"')
            else:
                try:
                    winreg.DeleteValue(key, "ShanShuoVoice")
                except FileNotFoundError:
                    pass
        ok_run = True
    except Exception:
        ok_run = False
    _sync_autostart_task(enabled, target)
    return ok_run


def is_autostart_enabled() -> bool:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_READ) as key:
            winreg.QueryValueEx(key, "ShanShuoVoice")
            return True
    except Exception:
        pass
    return _autostart_task_exists()
