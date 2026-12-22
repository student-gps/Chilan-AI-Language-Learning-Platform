"""Shared delivery audio encoding & compliance helpers for all Chilan TTS pipelines.

Single source of truth for final MP3 delivery format:
- Codec: MP3 (`libmp3lame`)
- Channels: mono (1)
- Sample rate: 24 kHz (24000)
- Bitrate: 40 kbps (`40k`, CBR)

Intermediate pipeline steps (stitching, padding, silence trimming, loudness
normalization) should stay in lossless PCM WAV (`pcm_s16le`) whenever possible,
and encode to delivery MP3 exactly once at output time.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

try:
    from config.env import get_env, get_env_int
except ImportError:
    import os

    def get_env(key: str, default: str | None = None):
        return os.environ.get(key, default)

    def get_env_int(key: str, default: int = 0) -> int:
        raw = os.environ.get(key)
        try:
            return int(raw) if raw is not None and str(raw).strip() != "" else default
        except ValueError:
            return default


def parse_bitrate_bps(value: str | int) -> int:
    """Parse ffmpeg bitrate strings like '40k', '40K', '40000' into bits/sec."""
    if isinstance(value, int):
        return value
    raw = str(value or "").strip().lower()
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(k|m)?", raw)
    if not m:
        raise ValueError(f"Unsupported bitrate specification: {value!r}")
    num = float(m.group(1))
    unit = m.group(2)
    if unit == "k":
        return int(round(num * 1000))
    if unit == "m":
        return int(round(num * 1_000_000))
    return int(round(num))


def get_delivery_audio_settings() -> dict[str, Any]:
    """Return active delivery MP3 settings resolved from env (with defaults)."""
    bitrate = (
        get_env("DELIVERY_AUDIO_MP3_BITRATE")
        or get_env("SLIDE_AUDIO_MP3_BITRATE")
        or "40k"
    ).strip()
    sample_rate = get_env_int(
        "DELIVERY_AUDIO_SAMPLE_RATE",
        default=get_env_int("SLIDE_AUDIO_SAMPLE_RATE", default=24000),
    )
    channels = get_env_int(
        "DELIVERY_AUDIO_CHANNELS",
        default=get_env_int("SLIDE_AUDIO_CHANNELS", default=1),
    )
    target_bps = parse_bitrate_bps(bitrate)
    max_bps = target_bps + 2000
    return {
        "bitrate": bitrate,
        "sample_rate": sample_rate,
        "channels": channels,
        "target_bitrate_bps": target_bps,
        "max_bitrate_bps": max_bps,
    }


DELIVERY_AUDIO_BITRATE: str = get_delivery_audio_settings()["bitrate"]
DELIVERY_AUDIO_SAMPLE_RATE: int = get_delivery_audio_settings()["sample_rate"]
DELIVERY_AUDIO_CHANNELS: int = get_delivery_audio_settings()["channels"]
DELIVERY_AUDIO_MAX_BITRATE_BPS: int = get_delivery_audio_settings()["max_bitrate_bps"]


def ffmpeg_mp3_args(
    *,
    bitrate: str | None = None,
    sample_rate: int | None = None,
    channels: int | None = None,
) -> list[str]:
    """Return standard ffmpeg arguments for delivery-compliant MP3 output."""
    settings = get_delivery_audio_settings()
    return [
        "-vn",
        "-c:a",
        "libmp3lame",
        "-ac",
        str(channels if channels is not None else settings["channels"]),
        "-ar",
        str(sample_rate if sample_rate is not None else settings["sample_rate"]),
        "-b:a",
        str(bitrate if bitrate is not None else settings["bitrate"]),
    ]


def ffmpeg_wav_args(
    *,
    sample_rate: int | None = None,
    channels: int | None = None,
) -> list[str]:
    """Return standard ffmpeg arguments for lossless PCM WAV intermediates."""
    settings = get_delivery_audio_settings()
    return [
        "-vn",
        "-c:a",
        "pcm_s16le",
        "-ac",
        str(channels if channels is not None else settings["channels"]),
        "-ar",
        str(sample_rate if sample_rate is not None else settings["sample_rate"]),
    ]


def probe_audio_info(path: Path | str) -> dict[str, Any]:
    """Inspect an audio file via ffprobe and return duration + stream metadata."""
    p = Path(path)
    if not p.is_file() or p.stat().st_size == 0:
        return {
            "duration": 0.0,
            "codec_name": "",
            "sample_rate": 0,
            "channels": 0,
            "bit_rate": 0,
            "size_bytes": 0,
        }
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration,bit_rate:stream=codec_type,codec_name,channels,sample_rate,bit_rate",
            "-of",
            "json",
            str(p),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    data = json.loads(proc.stdout or "{}")
    fmt = data.get("format") or {}
    streams = data.get("streams") or []
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), {})
    duration = float(fmt.get("duration") or 0.0)
    bit_rate_raw = audio_stream.get("bit_rate") or fmt.get("bit_rate") or 0
    return {
        "duration": duration,
        "codec_name": str(audio_stream.get("codec_name") or "").lower(),
        "sample_rate": int(audio_stream.get("sample_rate") or 0),
        "channels": int(audio_stream.get("channels") or 0),
        "bit_rate": int(float(bit_rate_raw or 0)),
        "size_bytes": p.stat().st_size,
    }


def is_delivery_mp3_compliant(
    path: Path | str,
    *,
    sample_rate: int | None = None,
    channels: int | None = None,
    max_bitrate_bps: int | None = None,
) -> tuple[bool, dict[str, Any]]:
    """Return (compliant, info) checking mono 24 kHz <= 40k (+2k tolerance) MP3."""
    settings = get_delivery_audio_settings()
    exp_sr = sample_rate if sample_rate is not None else settings["sample_rate"]
    exp_ch = channels if channels is not None else settings["channels"]
    max_br = max_bitrate_bps if max_bitrate_bps is not None else settings["max_bitrate_bps"]
    try:
        info = probe_audio_info(path)
    except Exception:
        return False, {
            "duration": 0.0,
            "codec_name": "",
            "sample_rate": 0,
            "channels": 0,
            "bit_rate": 0,
            "size_bytes": 0,
        }
    ok = (
        info["duration"] > 0
        and info["codec_name"] == "mp3"
        and info["channels"] == exp_ch
        and info["sample_rate"] == exp_sr
        and 0 < info["bit_rate"] <= max_br
    )
    return ok, info


def transcode_to_delivery_mp3(
    input_path: Path | str,
    output_path: Path | str,
    *,
    bitrate: str | None = None,
    sample_rate: int | None = None,
    channels: int | None = None,
    start_seconds: float | None = None,
    duration_seconds: float | None = None,
    audio_filters: list[str] | None = None,
    duration_tolerance_seconds: float | None = None,
) -> dict[str, Any]:
    """Atomically transcode an audio file to delivery-compliant MP3."""
    src = Path(input_path)
    dst = Path(output_path)
    if not src.is_file() or src.stat().st_size == 0:
        raise FileNotFoundError(f"Audio input missing or empty: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.stem}.enc_tmp.mp3")

    cmd: list[str] = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
    if start_seconds is not None:
        cmd.extend(["-ss", f"{max(0.0, float(start_seconds)):.3f}"])
    if duration_seconds is not None:
        cmd.extend(["-t", f"{max(0.05, float(duration_seconds)):.3f}"])
    cmd.extend(["-i", str(src)])
    if audio_filters:
        cmd.extend(["-af", ",".join(audio_filters)])
    cmd.extend(
        ffmpeg_mp3_args(
            bitrate=bitrate,
            sample_rate=sample_rate,
            channels=channels,
        )
    )
    cmd.extend(["-f", "mp3", str(tmp)])

    try:
        subprocess.run(cmd, check=True)
        info = probe_audio_info(tmp)
        if info["duration"] <= 0:
            raise ValueError(f"Transcoded MP3 is unreadable: {dst.name}")
        if (
            duration_tolerance_seconds is not None
            and duration_seconds is not None
            and abs(info["duration"] - float(duration_seconds)) > float(duration_tolerance_seconds)
        ):
            raise ValueError(
                f"Transcoded MP3 duration mismatch for {dst.name}: "
                f"expected {float(duration_seconds):.3f}s, got {info['duration']:.3f}s"
            )
        tmp.replace(dst)
        return info
    finally:
        tmp.unlink(missing_ok=True)


def ensure_delivery_mp3(
    path: Path | str,
    *,
    bitrate: str | None = None,
    sample_rate: int | None = None,
    channels: int | None = None,
) -> bool:
    """Transcode `path` in-place to delivery MP3 only if it is not yet compliant.

    Returns True if the file was transcoded, False if it already met requirements.
    """
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Audio file not found: {p}")
    settings = get_delivery_audio_settings()
    exp_br = bitrate if bitrate is not None else settings["bitrate"]
    exp_sr = sample_rate if sample_rate is not None else settings["sample_rate"]
    exp_ch = channels if channels is not None else settings["channels"]
    max_bps = parse_bitrate_bps(exp_br) + 2000
    compliant, _ = is_delivery_mp3_compliant(
        p,
        sample_rate=exp_sr,
        channels=exp_ch,
        max_bitrate_bps=max_bps,
    )
    if compliant:
        return False
    transcode_to_delivery_mp3(
        p,
        p,
        bitrate=exp_br,
        sample_rate=exp_sr,
        channels=exp_ch,
    )
    return True
