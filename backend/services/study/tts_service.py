import hashlib
import os
import re
import time
from pathlib import Path
import edge_tts

from config.env import get_env

TTS_CACHE_DIR = Path(__file__).resolve().parents[2] / "tts_cache"


async def generate_cached_tts_file(
    text: str,
    language: str = "zh",
    *,
    cache_root: Path | None = None,
) -> Path:
    lang = (language or "zh").strip().lower()
    if lang.startswith("en"):
        voice = get_env("TTS_EDGE_VOICE_EN", default="en-US-AriaNeural")
        rate = get_env("TTS_EDGE_RATE_EN", default="+0%")
    elif lang.startswith("ja") or lang.startswith("jp"):
        voice = get_env("TTS_EDGE_VOICE_JA", default="ja-JP-NanamiNeural")
        rate = get_env("TTS_EDGE_RATE_JA", default="-5%")
    else:
        voice = get_env("TTS_EDGE_VOICE", default="zh-CN-XiaoxiaoNeural")
        rate = get_env("TTS_EDGE_RATE", default="-12%")

    cache_input = f"{lang}|{voice}|{rate}|{text}".encode("utf-8")
    cache_key = hashlib.sha256(cache_input).hexdigest()
    root = cache_root or TTS_CACHE_DIR
    cache_dir = root / re.sub(r"[^a-z0-9_-]+", "_", lang)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_path = cache_dir / f"{cache_key}.mp3"
    if cache_path.exists() and cache_path.stat().st_size > 0:
        return cache_path

    tmp_path = cache_path.with_name(f"{cache_key}.{os.getpid()}.{int(time.time() * 1000)}.tmp")
    try:
        communicate = edge_tts.Communicate(text, voice, rate=rate)
        await communicate.save(str(tmp_path))
        tmp_path.replace(cache_path)
        return cache_path
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
