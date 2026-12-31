# -*- coding: utf-8 -*-
"""离线语音识别引擎（SenseVoice + Silero VAD）与麦克风录音分段。"""
from __future__ import annotations

import os
import queue
import re
import threading
import time
from pathlib import Path

import numpy as np
import sounddevice as sd
import sherpa_onnx
from PySide6.QtCore import QObject, Signal

SAMPLE_RATE = 16000

# 输入设备枚举缓存：避免每次开始录音都重新枚举 PortAudio 设备（省掉每次启动的耗时）
_DEV_CACHE: dict = {"ts": 0.0, "list": []}
_DEV_TTL = 8.0

# Silero VAD 模型缓存：模型只创建一次，之后每次说话复用并 reset，省掉每次录音重新加载的开销
_VAD_CACHE: dict = {}
_VAD_LOCK = threading.Lock()


def find_model_dir() -> Path:
    candidates = []
    if getattr(__import__("sys"), "frozen", False):
        exe_dir = Path(os.sys.executable).resolve().parent
        candidates.append(exe_dir / "models")
        if hasattr(__import__("sys"), "_MEIPASS"):
            candidates.append(Path(getattr(__import__("sys"), "_MEIPASS")) / "models")
    candidates.append(Path(__file__).resolve().parent.parent / "models")
    for d in candidates:
        if (d / "sense-voice" / "model.int8.onnx").exists():
            return d
    return candidates[-1]


def list_input_devices(force: bool = False) -> list[dict]:
    now = time.monotonic()
    if not force and _DEV_CACHE["list"] and (now - _DEV_CACHE["ts"]) < _DEV_TTL:
        return list(_DEV_CACHE["list"])
    out = []
    seen_names = set()
    skip_keywords = ("映射器", "主声音捕获驱动程序", "Microsoft Sound Mapper")
    try:
        # 默认按 PortAudio 枚举顺序（优先 MME/DirectSound，兼容直接以 16kHz 打开并去重名称）
        for idx, info in enumerate(sd.query_devices()):
            if info.get("max_input_channels", 0) <= 0:
                continue
            name = info.get("name", f"设备 {idx}").strip()
            if name in seen_names or any(k in name for k in skip_keywords):
                continue
            seen_names.add(name)
            out.append({
                "index": idx,
                "name": name,
                "sr": info.get("default_samplerate", 16000),
            })
    except Exception:
        pass
    _DEV_CACHE["list"] = out
    _DEV_CACHE["ts"] = now
    return list(out)


def resolve_input_device(mic_name: str) -> int | None:
    devices = list_input_devices()
    if mic_name:
        for d in devices:
            if d["name"] == mic_name:
                return d["index"]
        # 名称前缀宽松匹配（部分系统会附加后缀）
        for d in devices:
            if mic_name[:12] and mic_name[:12] in d["name"]:
                return d["index"]
    return None  # None 代表跟随系统默认输入设备


def _resample_linear(audio: np.ndarray, src_sr: int, dst_sr: int = SAMPLE_RATE) -> np.ndarray:
    if src_sr == dst_sr or len(audio) == 0:
        return audio.astype(np.float32, copy=False)
    n_out = max(1, int(round(len(audio) * dst_sr / src_sr)))
    x_old = np.arange(len(audio), dtype=np.float64)
    x_new = np.linspace(0, len(audio) - 1, n_out)
    return np.interp(x_new, x_old, audio).astype(np.float32)


def clean_text(text: str, strip_punct: bool = False, strip_emoji: bool = True, strip_end_punct: bool = False) -> str:
    text = re.sub(r"<\|[^|>]+\|>", "", text or "")
    text = text.strip()
    # 中文汉字之间多余空格去掉，中文标点前的空格去掉
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", text)
    text = re.sub(r"\s+([，。！？、；：）】》”])", r"\1", text)
    text = re.sub(r"([（【《“])\s+", r"\1", text)
    text = re.sub(r"[ \t]{2,}", " ", text).strip()
    if strip_punct:
        text = re.sub(r"[，。！？、；：,.!?;:…—~～\-“”\"'（）()\[\]【】《》〈〉]+", "", text)
        text = re.sub(r"\s{2,}", " ", text).strip()
    if strip_emoji:
        text = re.sub(
            r"[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF]+",
            "",
            text,
        ).strip()
    if strip_end_punct:
        # 只去掉句子末尾的标点/符号，保留句中逗号等
        text = re.sub(r"[\s，。！？、；：,.!?;:…—–~～\-\"'“”‘’（）()\[\]【】《》〈〉]+", "", text).strip()
    return text


def _get_vad(vad_path: str):
    """获取（并缓存）Silero VAD 模型实例；多次使用之间只需 reset 即可复用。"""
    with _VAD_LOCK:
        vad = _VAD_CACHE.get(vad_path)
        if vad is None:
            cfg = sherpa_onnx.VadModelConfig()
            cfg.silero_vad.model = str(vad_path)
            cfg.silero_vad.threshold = 0.5
            cfg.silero_vad.min_silence_duration = 0.18
            cfg.silero_vad.min_speech_duration = 0.12
            cfg.silero_vad.max_speech_duration = 20.0
            cfg.sample_rate = SAMPLE_RATE
            cfg.num_threads = 1
            vad = sherpa_onnx.VadModel.create(cfg)
            _VAD_CACHE[vad_path] = vad
        return vad


class Segmenter:
    """基于 Silero VAD 的语音分段器：停顿自动断句 / 单句自动结束 / 手动结束裁剪静音。"""

    def __init__(self, vad_path: str, mode: str = "single", auto_stop: bool = True,
                 silence_sec: float = 0.8, max_segment_sec: float = 40.0):
        # 复用常驻的 VAD 实例，每次开始说话不再重新加载模型
        self.vad = _get_vad(str(vad_path))
        try:
            self.vad.reset()
        except Exception:
            pass
        self.ws = int(self.vad.window_size()) or 512
        self.mode = mode  # "single" 或 "continuous"
        self.auto_stop = auto_stop
        self.silence_samples = int(silence_sec * SAMPLE_RATE)
        self.max_segment_samples = int(max_segment_sec * SAMPLE_RATE)

        self._pending = np.zeros(0, dtype=np.float32)
        self._pre_buf: list[np.ndarray] = []
        self._pre_len = 0
        self._pre_max = int(0.35 * SAMPLE_RATE)
        self._seg: list[np.ndarray] = []
        self._seg_len = 0
        self._last_voice_len = 0
        self.had_speech = False
        self.voiced_windows = 0
        self.max_rms = 0.0
        self.total_samples = 0

    def reset(self) -> None:
        try:
            self.vad.reset()
        except Exception:
            pass
        self._pending = np.zeros(0, dtype=np.float32)
        self._clear_seg(clear_pre=True)

    def _clear_seg(self, clear_pre: bool = True) -> None:
        self._seg = []
        self._seg_len = 0
        self._last_voice_len = 0
        self.had_speech = False
        self.voiced_windows = 0
        if clear_pre:
            self._pre_buf = []
            self._pre_len = 0

    def feed(self, audio: np.ndarray) -> tuple[list[np.ndarray], bool, float]:
        """
        返回 (完成的音频段列表, 单句模式是否已因停顿自动结束, 当前音量 0..1)。
        """
        audio = np.asarray(audio, dtype=np.float32).reshape(-1)
        if len(audio):
            self._pending = np.concatenate([self._pending, audio])
            self.total_samples += len(audio)

        completed: list[np.ndarray] = []
        finished = False
        level = 0.0
        ws = self.ws

        while len(self._pending) >= ws:
            win = self._pending[:ws]
            self._pending = self._pending[ws:]
            rms = float(np.sqrt(np.mean(win * win)))
            level = max(level, rms)
            self.max_rms = max(self.max_rms, rms)
            try:
                is_sp = bool(self.vad.is_speech(win.tolist()))
            except Exception:
                is_sp = rms > 0.012

            if not self.had_speech:
                self._pre_buf.append(win.copy())
                self._pre_len += ws
                while self._pre_len > self._pre_max and self._pre_buf:
                    self._pre_len -= len(self._pre_buf.pop(0))
                if is_sp:
                    self.had_speech = True
                    self._seg = list(self._pre_buf)
                    self._seg_len = sum(len(x) for x in self._seg)
                    self._pre_buf = []
                    self._pre_len = 0
                    self._last_voice_len = self._seg_len
                    self.voiced_windows = 1
            else:
                self._seg.append(win.copy())
                self._seg_len += ws
                if is_sp:
                    self._last_voice_len = self._seg_len
                    self.voiced_windows += 1

                trail_silence = self._seg_len - self._last_voice_len
                seg_full_sec = self._seg_len / SAMPLE_RATE
                use_silence_cut = (self.mode == "continuous") or self.auto_stop

                if use_silence_cut and trail_silence >= self.silence_samples and self.voiced_windows >= 3:
                    completed.append(self._take_segment())
                    if self.mode == "single" and self.auto_stop:
                        finished = True
                        break
                    continue

                if seg_full_sec >= self.max_segment_samples / SAMPLE_RATE and self.voiced_windows >= 3:
                    completed.append(self._take_segment())
                    if self.mode == "single":
                        finished = True
                        break
                    continue

        return completed, finished, min(1.0, level * 9.0)

    def _take_segment(self) -> np.ndarray:
        end = min(self._seg_len, self._last_voice_len + int(0.18 * SAMPLE_RATE))
        arr = np.concatenate(self._seg)[:end] if self._seg else np.zeros(0, dtype=np.float32)
        self.vad.reset()
        self._clear_seg(clear_pre=True)
        return arr

    def flush_manual(self) -> np.ndarray | None:
        """用户手动结束：若检测到语音则裁剪首尾静音返回；若音量足够大但 VAD 漏检也兜底返回。"""
        if self.had_speech and self.voiced_windows >= 2:
            return self._take_segment()
        # 兜底：把所有暂存拼起来检查最大音量
        all_data = list(self._pre_buf)
        if self._seg:
            all_data = self._seg + all_data
        if all_data:
            arr = np.concatenate(all_data)
            if float(np.max(np.abs(arr))) > 0.035:
                self._clear_seg(clear_pre=True)
                return arr
        self.reset()
        return None


class AudioRecorder(QObject):
    """在独立 Python 线程中采集麦克风并按 VAD 产出待识别语音段。"""

    levelChanged = Signal(float)
    statusHint = Signal(str)
    finishedSession = Signal(int, str)  # session_id, 结束原因
    errorOccurred = Signal(str)
    segmentReady = Signal(int, object)  # session_id, np.ndarray

    def __init__(self, model_dir: Path, settings_getter):
        super().__init__()
        self._model_dir = Path(model_dir)
        self._settings_getter = settings_getter
        self._thread: threading.Thread | None = None
        self._stop_ev = threading.Event()
        self._cancel_ev = threading.Event()
        self._running = False
        self._lock = threading.Lock()
        self.session_id = 0
        self._active_sid = 0

    @property
    def is_recording(self) -> bool:
        return self._running

    def start(self) -> bool:
        with self._lock:
            if self._running:
                return False
            self._running = True
            self.session_id += 1
            self._active_sid = self.session_id
            self._stop_ev.clear()
            self._cancel_ev.clear()
            cfg = dict(self._settings_getter())
            self._thread = threading.Thread(target=self._run, args=(self._active_sid, cfg), daemon=True)
            self._thread.start()
            return True

    def stop_and_finish(self) -> None:
        self._stop_ev.set()

    def cancel(self) -> None:
        self._cancel_ev.set()
        self._stop_ev.set()

    def join(self, timeout: float = 3.0) -> None:
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=timeout)

    def _safe_emit(self, sig, *args) -> None:
        try:
            sig.emit(*args)
        except RuntimeError:
            pass

    def _run(self, sid: int, cfg: dict) -> None:
        reason = "manual"
        stream = None
        try:
            mode = "continuous" if cfg.get("continuous") else "single"
            auto_stop = bool(cfg.get("auto_stop", True))
            silence_sec = float(cfg.get("silence_ms", 800)) / 1000.0
            seg = Segmenter(
                str(self._model_dir / "silero_vad.onnx"),
                mode=mode,
                auto_stop=auto_stop,
                silence_sec=silence_sec,
                max_segment_sec=40.0 if mode == "continuous" else 90.0,
            )
            dev = resolve_input_device(cfg.get("mic_name", ""))
            src_sr = SAMPLE_RATE
            try:
                # 32ms 一块，停顿检测和自动结束更跟手
                stream = sd.InputStream(device=dev, samplerate=SAMPLE_RATE, channels=1,
                                        dtype="float32", blocksize=512)
                stream.start()
            except Exception:
                info = sd.query_devices(dev if dev is not None else sd.default.device[0], "input")
                src_sr = int(info.get("default_samplerate", 44100))
                stream = sd.InputStream(device=dev, samplerate=src_sr, channels=1,
                                        dtype="float32", blocksize=max(512, int(src_sr * 0.032)))
                stream.start()

            last_level_ts = 0.0
            t_start = time.time()
            while not self._stop_ev.is_set():
                try:
                    data, _overflow = stream.read(stream.blocksize)
                except Exception:
                    if self._stop_ev.is_set() or self._cancel_ev.is_set():
                        break
                    raise
                chunk = data[:, 0]
                if src_sr != SAMPLE_RATE:
                    chunk = _resample_linear(chunk, src_sr, SAMPLE_RATE)
                segments, finished, level = seg.feed(chunk)

                now = time.time()
                if now - last_level_ts >= 0.04:
                    last_level_ts = now
                    self.levelChanged.emit(level)

                for s in segments:
                    if len(s) >= int(0.2 * SAMPLE_RATE):
                        self._safe_emit(self.segmentReady, sid, s)

                # 点击开始后 15 秒一直没说话 -> 自动取消，避免一直挂着
                if not seg.had_speech and seg.total_samples < 16000 and (now - t_start) > 15.0:
                    reason = "no_speech"
                    break
                if finished:
                    reason = "auto_silence"
                    break

            if reason != "no_speech" and not self._cancel_ev.is_set():
                tail = seg.flush_manual()
                if tail is not None and len(tail) >= int(0.2 * SAMPLE_RATE):
                    self._safe_emit(self.segmentReady, sid, tail)
                elif not seg.had_speech and seg.max_rms < 0.008 and reason == "auto_silence":
                    reason = "no_speech"
            else:
                reason = "cancel"
        except Exception as e:
            reason = "error"
            self._safe_emit(self.errorOccurred, f"录音出错：{e}（可在设置里重新选择麦克风）")
        finally:
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass
            self._running = False
            self._safe_emit(self.levelChanged, 0.0)
            self._safe_emit(self.finishedSession, sid, reason)


class RecognizerWorker(QObject):
    ready = Signal()
    loadFailed = Signal(str)
    busyChanged = Signal(bool)
    recognized = Signal(int, str, float, float)  # session_id, text, 识别耗时ms, 音频时长s
    emptyResult = Signal(int)
    statusText = Signal(str)

    def __init__(self, model_dir: Path, settings_getter):
        super().__init__()
        self._model_dir = Path(model_dir)
        self._settings_getter = settings_getter
        self._q: queue.Queue = queue.Queue()
        self._rec = None
        self._thread = threading.Thread(target=self._loop, daemon=True, name="SenseVoiceWorker")
        self._thread.start()

    def submit(self, sid: int, audio: np.ndarray) -> None:
        self._q.put((sid, audio))

    def clear_queue(self) -> None:
        while True:
            try:
                self._q.get_nowait()
            except queue.Empty:
                break

    def shutdown(self) -> None:
        self._q.put(None)

    def join(self, timeout: float = 2.0) -> None:
        if self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def _load(self):
        model_dir = self._model_dir
        # 线程数按 CPU 核心数自适应，避免小机器上线程过多反而更慢/更占资源
        cpu = os.cpu_count() or 4
        threads = max(2, min(4, cpu))
        rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=str(model_dir / "sense-voice" / "model.int8.onnx"),
            tokens=str(model_dir / "sense-voice" / "tokens.txt"),
            num_threads=threads,
            provider="cpu",
            language="auto",
            use_itn=True,
            debug=False,
        )
        # 预热一次，避免第一句话首次推理开销
        dummy = np.zeros(int(0.4 * SAMPLE_RATE), dtype=np.float32)
        s = rec.create_stream()
        s.accept_waveform(SAMPLE_RATE, dummy)
        rec.decode_stream(s)
        return rec

    def _loop(self) -> None:
        try:
            self._rec = self._load()
            self.ready.emit()
        except Exception as e:
            self.loadFailed.emit(f"识别模型加载失败：{e}")
            return

        while True:
            item = self._q.get()
            if item is None:
                break
            sid, audio = item
            cfg = self._settings_getter()
            try:
                self.busyChanged.emit(True)
                t0 = time.perf_counter()
                s = self._rec.create_stream()
                s.accept_waveform(SAMPLE_RATE, audio)
                self._rec.decode_stream(s)
                dt_ms = (time.perf_counter() - t0) * 1000.0
                raw = s.result.text if s.result else ""
                text = clean_text(
                    raw,
                    bool(cfg.get("strip_punct", False)),
                    bool(cfg.get("strip_emoji", True)),
                    bool(cfg.get("strip_end_punct", True)),
                )
                dur = len(audio) / SAMPLE_RATE
                if text:
                    try:
                        self.recognized.emit(sid, text, dt_ms, dur)
                    except RuntimeError:
                        break
                else:
                    try:
                        self.emptyResult.emit(sid)
                    except RuntimeError:
                        break
            except RuntimeError:
                break
            except Exception as e:
                try:
                    self.statusText.emit(f"识别出错：{e}")
                except RuntimeError:
                    break
            finally:
                try:
                    self.busyChanged.emit(False)
                except RuntimeError:
                    pass
