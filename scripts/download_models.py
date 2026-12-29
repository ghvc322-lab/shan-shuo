# -*- coding: utf-8 -*-
"""自动下载闪说语音所需的离线模型到项目根目录的 models/ 下。

用法：
    python scripts/download_models.py
    python scripts/download_models.py --base-url https://huggingface.co
"""
from __future__ import annotations

import argparse
import shutil
import sys
import urllib.request
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
MODELS_DIR = ROOT_DIR / "models"

# (目标相对路径, 仓库内下载路径, 最小字节数校验)
FILES = [
    (
        "sense-voice/model.int8.onnx",
        "/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main/model.int8.onnx",
        200_000_000,
    ),
    (
        "sense-voice/tokens.txt",
        "/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main/tokens.txt",
        100_000,
    ),
    (
        "silero_vad.onnx",
        "/mgonzs13/silero-vad-onnx/resolve/main/silero_vad.onnx",
        1_000_000,
    ),
]

MIRRORS = [
    "https://hf-mirror.com",
    "https://huggingface.co",
]


def download_one(rel_path: str, url_suffix: str, min_bytes: int, base_urls: list[str]) -> None:
    target = MODELS_DIR / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and target.stat().st_size >= min_bytes:
        print(f"[跳过] 已存在：{target.name} ({target.stat().st_size / 1e6:.1f} MB)")
        return

    last_err: Exception | None = None
    for base in base_urls:
        url = base.rstrip("/") + url_suffix
        part = target.with_suffix(target.suffix + ".part")
        print(f"[下载] {url}")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "ShanShuo-Downloader/1.0"})
            with urllib.request.urlopen(req, timeout=60) as resp, open(part, "wb") as out:
                total = int(resp.headers.get("Content-Length") or 0)
                downloaded = 0
                last_pct = -5
                while True:
                    chunk = resp.read(1024 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
                    downloaded += len(chunk)
                    if total:
                        pct = int(downloaded * 100 / total)
                        if pct >= last_pct + 10:
                            last_pct = pct
                            print(f"  ... {pct}% ({downloaded / 1e6:.1f}/{total / 1e6:.1f} MB)")
            if part.stat().st_size < min_bytes:
                raise RuntimeError(f"文件体积异常（{part.stat().st_size} 字节），疑似下载不完整")
            part.replace(target)
            print(f"[完成] {target.name} ({target.stat().st_size / 1e6:.1f} MB)")
            return
        except Exception as e:
            last_err = e
            print(f"[警告] 源 {base} 下载失败：{e}，尝试备用源…")
            if part.exists():
                try:
                    part.unlink()
                except OSError:
                    pass
    raise RuntimeError(f"所有镜像源均下载失败：{rel_path}，最后错误：{last_err}")


def main() -> int:
    parser = argparse.ArgumentParser(description="下载闪说语音离线模型")
    parser.add_argument("--base-url", help="指定自定义 HuggingFace 镜像地址（不指定则自动尝试镜像源）")
    args = parser.parse_args()

    base_urls = [args.base_url] if args.base_url else MIRRORS
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    try:
        for rel_path, suffix, min_bytes in FILES:
            download_one(rel_path, suffix, min_bytes, base_urls)
    except Exception as e:
        print(f"下载失败：{e}", file=sys.stderr)
        return 1
    print("\n全部模型已就绪，目录：", MODELS_DIR)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
