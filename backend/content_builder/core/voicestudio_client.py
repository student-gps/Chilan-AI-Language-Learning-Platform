"""Unified VoiceStudio / OmniVoice TTS client for all offline Chilan pipelines.

Supports two execution modes under the exact same profile registry
(`voice_profiles.json`):

1. `http` (default): Calls a running VoiceStudio 0.5.x server over its
   OpenAI-compatible `POST /v1/audio/speech` endpoint (default
   `http://127.0.0.1:3900/v1`). Ideal for local Windows development and
   interactive voice design/cloning with VoiceStudio Desktop.
2. `inprocess`: Loads `k2-fsa/OmniVoice` directly in Python GPU memory with
   cached `VoiceClonePrompt` tensors. Ideal for high-throughput batch
   production on Google Colab (L4 24 GB / T4 16 GB) where Docker is unavailable.

Both modes share:
- Declarative voice profiles (`voice_profiles.json` + optional local WAV clips)
- OmniVoice instruct tag sanitization (prevents 400 errors from freeform prose)
- Duration-ratio QA guard with automatic seed-increment retry & flagged logging
- Optional ffmpeg `loudnorm` loudness normalization
- Optional static single-kana audio dictionary lookup for MNN Japanese teaching
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import requests

from content_builder.core.audio_encoding import ensure_delivery_mp3, ffmpeg_mp3_args, ffmpeg_wav_args

try:
    from config.env import get_env
except ImportError:
    def get_env(key: str, default: str | None = None):
        return os.environ.get(key, default)


CORE_DIR = Path(__file__).resolve().parent
DEFAULT_PROFILES_CONFIG = CORE_DIR / "voice_profiles.json"
DEFAULT_PROFILES_DIR = CORE_DIR / "voice_profiles"
DEFAULT_JA_KANA_DICT_DIR = DEFAULT_PROFILES_DIR / "ja_kana_dict"

_TRUE_VALUES = {"1", "true", "yes", "on"}
_FALSE_VALUES = {"0", "false", "no", "off"}

# Mirrors VoiceStudio 0.5.8 `omnivoice/utils/voice_design.py` whitelist so
# requests never trigger HTTP 400 on OmniVoice tag validation.
_OMNIVOICE_INSTRUCT_GROUPS: tuple[set[str], ...] = (
    {"male", "female", "男", "女"},
    {"child", "teenager", "young adult", "middle-aged", "elderly", "儿童", "少年", "青年", "中年", "老年"},
    {
        "very low pitch", "low pitch", "moderate pitch", "high pitch", "very high pitch",
        "极低音调", "低音调", "中音调", "高音调", "极高音调",
    },
    {"whisper", "耳语"},
    {
        "american accent", "british accent", "australian accent", "chinese accent",
        "canadian accent", "indian accent", "korean accent", "portuguese accent",
        "russian accent", "japanese accent",
    },
    {
        "河南话", "陕西话", "四川话", "贵州话", "云南话", "桂林话",
        "济南话", "石家庄话", "甘肃话", "宁夏话", "青岛话", "东北话",
    },
)
_OMNIVOICE_VALID_TAGS = frozenset().union(*_OMNIVOICE_INSTRUCT_GROUPS)

# Approximate speaking rates (characters per second) for duration QA guard.
_CHARS_PER_SEC_BY_LANG: dict[str, tuple[float, float]] = {
    "zh": (1.5, 9.5),
    "ja": (1.8, 11.5),
    "ko": (2.0, 12.5),
    "th": (3.5, 22.0),
    "ar": (3.5, 22.0),
    "default": (4.5, 26.0),
}

_INPROCESS_LOCK = threading.Lock()
_INPROCESS_MODELS: dict[tuple[str, str, str], Any] = {}
_CLONE_PROMPT_CACHE: dict[tuple[str, str, str, bool], Any] = {}


def _env_bool(name: str, default: bool) -> bool:
    raw = str(get_env(name, default="") or "").strip().lower()
    if raw in _TRUE_VALUES:
        return True
    if raw in _FALSE_VALUES:
        return False
    return default


def _env_float(name: str, default: float) -> float:
    raw = str(get_env(name, default="") or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
        return value if value > 0 else default
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    raw = str(get_env(name, default="") or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def sanitize_omnivoice_instruct(raw: str | None) -> str:
    """Keep only valid OmniVoice voice-design tags, one per category."""
    if not raw:
        return ""
    seen_groups: set[int] = set()
    kept: list[str] = []
    for item in re.split(r"[,，]", str(raw).strip()):
        tag = item.strip().lower()
        if not tag or tag not in _OMNIVOICE_VALID_TAGS:
            continue
        group_idx = next(
            (idx for idx, group in enumerate(_OMNIVOICE_INSTRUCT_GROUPS) if tag in group),
            -1,
        )
        if group_idx in seen_groups:
            continue
        seen_groups.add(group_idx)
        kept.append(tag)
    return ", ".join(kept)


def normalize_lang_code(lang: str | None) -> str | None:
    if not lang:
        return None
    code = str(lang).strip().lower().replace("_", "-")
    if code == "jp":
        return "ja"
    if "-" in code:
        code = code.split("-", 1)[0]
    return code or None


def azure_rate_to_speed(rate: str | float | None, default: float = 1.0) -> float:
    """Convert Azure prosody rate (e.g. '-10%', '+5%') to a speed multiplier."""
    if rate is None:
        return default
    if isinstance(rate, (int, float)):
        return max(0.25, min(4.0, float(rate)))
    raw = str(rate).strip()
    if not raw:
        return default
    if raw.endswith("%"):
        try:
            pct = float(raw[:-1])
            return max(0.25, min(4.0, round(1.0 + pct / 100.0, 3)))
        except ValueError:
            return default
    try:
        return max(0.25, min(4.0, float(raw)))
    except ValueError:
        return default


def tencent_speed_to_speed(speed: float | None, default: float = 0.94) -> float:
    """Convert Tencent TTS Speed (-2..6, 0=1.0x) into VoiceStudio speed."""
    if speed is None:
        return default
    try:
        val = float(speed)
    except (TypeError, ValueError):
        return default
    # Tencent -0.2 ≈ 0.94x, -1 ≈ 0.8x, +1 ≈ 1.2x
    return max(0.5, min(2.0, round(1.0 + val * 0.2, 3)))


def _probe_audio_duration(audio_path: Path) -> float:
    if not audio_path.exists() or audio_path.stat().st_size < 100:
        return 0.0
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(audio_path),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        return max(0.0, float((result.stdout or "").strip() or 0.0))
    except Exception:
        return 0.0


def estimate_duration_bounds(text: str, language: str | None = None, speed: float = 1.0) -> tuple[float, float]:
    """Return conservative (min_seconds, max_seconds) bounds to catch severe TTS glitches."""
    cleaned = re.sub(r"\s+", "", text or "")
    alnum_chars = len(re.findall(r"[\w\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af\u0600-\u06ff\u0e00-\u0e7f]", cleaned))
    if alnum_chars <= 0:
        return (0.15, 10.0)
    lang = normalize_lang_code(language) or "default"
    min_cps, max_cps = _CHARS_PER_SEC_BY_LANG.get(lang, _CHARS_PER_SEC_BY_LANG["default"])
    eff_speed = max(0.5, min(2.0, float(speed or 1.0)))
    # Very short tokens (1-4 chars) have extra padding tolerance.
    if alnum_chars <= 4:
        return (0.15, max(4.5, (alnum_chars / min_cps) / eff_speed + 3.0))
    min_s = max(0.25, (alnum_chars / max_cps) / eff_speed * 0.65)
    max_s = max(min_s + 4.0, (alnum_chars / min_cps) / eff_speed * 1.9 + 2.5)
    return (round(min_s, 3), round(max_s, 3))


@dataclass
class VoiceProfileSpec:
    profile_key: str
    voice: str
    language: str | None = None
    instruct: str = ""
    ref_audio: str = ""
    ref_text: str = ""
    speed: float = 1.0
    seed: int | None = None
    model: str | None = None
    notes: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def resolved_ref_audio_path(self, profiles_dir: Path) -> Path | None:
        if not self.ref_audio:
            return None
        candidate = Path(self.ref_audio)
        if not candidate.is_absolute():
            candidate = profiles_dir / candidate
        return candidate if candidate.is_file() else None


class VoiceProfileRegistry:
    """Loads `voice_profiles.json` and resolves Chilan voices/roles consistently."""

    def __init__(
        self,
        config_path: Path | str | None = None,
        profiles_dir: Path | str | None = None,
    ):
        env_config = (get_env("TTS_VOICESTUDIO_PROFILES_CONFIG", default="") or "").strip()
        env_dir = (get_env("TTS_VOICESTUDIO_PROFILES_DIR", default="") or "").strip()
        self.config_path = Path(config_path or env_config or DEFAULT_PROFILES_CONFIG)
        self.profiles_dir = Path(profiles_dir or env_dir or DEFAULT_PROFILES_DIR)
        self._data = self._load()

    def _load(self) -> dict[str, Any]:
        if not self.config_path.is_file():
            return {"defaults": {}, "profiles": {}, "narration_by_lang": {}}
        return json.loads(self.config_path.read_text(encoding="utf-8"))

    @property
    def defaults(self) -> dict[str, Any]:
        return dict(self._data.get("defaults") or {})

    def list_profiles(self) -> dict[str, VoiceProfileSpec]:
        out: dict[str, VoiceProfileSpec] = {}
        for key, raw in (self._data.get("profiles") or {}).items():
            if isinstance(raw, dict):
                out[key] = self._build_spec(key, raw)
        return out

    def _build_spec(self, key: str, raw: dict[str, Any]) -> VoiceProfileSpec:
        defaults = self.defaults
        ref_audio = str(raw.get("ref_audio") or "").strip()
        if not ref_audio:
            # Auto-discover convention: voice_profiles/<profile_key>.wav or .mp3
            for ext in (".wav", ".flac", ".mp3"):
                auto_file = self.profiles_dir / f"{key}{ext}"
                if auto_file.is_file():
                    ref_audio = str(auto_file)
                    break
        ref_text = str(raw.get("ref_text") or "").strip()
        if not ref_text and ref_audio:
            txt_sidecar = Path(ref_audio if Path(ref_audio).is_absolute() else self.profiles_dir / ref_audio).with_suffix(".txt")
            if txt_sidecar.is_file():
                ref_text = txt_sidecar.read_text(encoding="utf-8").strip()
        return VoiceProfileSpec(
            profile_key=key,
            voice=str(raw.get("voice") or key).strip(),
            language=normalize_lang_code(raw.get("language")),
            instruct=str(raw.get("instruct") or "").strip(),
            ref_audio=ref_audio,
            ref_text=ref_text,
            speed=float(raw.get("speed") if raw.get("speed") is not None else defaults.get("speed", 1.0)),
            seed=int(raw["seed"]) if raw.get("seed") is not None else (int(defaults["seed"]) if defaults.get("seed") is not None else None),
            model=str(raw.get("model") or "").strip() or None,
            notes=str(raw.get("notes") or "").strip(),
        )

    def resolve(self, voice_or_key: str | None, *, language: str | None = None) -> VoiceProfileSpec:
        """Resolve a profile key, VoiceStudio profile name/ID, Azure voice, or Tencent ID."""
        profiles = self._data.get("profiles") or {}
        raw_key = str(voice_or_key or "").strip()

        if raw_key in profiles and isinstance(profiles[raw_key], dict):
            spec = self._build_spec(raw_key, profiles[raw_key])
            if language and not spec.language:
                spec.language = normalize_lang_code(language)
            return spec

        # Map Azure MNN voice names or Tencent IDs automatically if passed through
        mnn_map = self._data.get("mnn_azure_voice_to_profile") or {}
        if raw_key in mnn_map and mnn_map[raw_key] in profiles:
            return self._build_spec(mnn_map[raw_key], profiles[mnn_map[raw_key]])

        ic_map = self._data.get("ic_tencent_voice_to_profile") or {}
        if raw_key in ic_map and ic_map[raw_key] in profiles:
            return self._build_spec(ic_map[raw_key], profiles[ic_map[raw_key]])

        lang_norm = normalize_lang_code(language)
        if not raw_key and lang_norm:
            narration_key = (self._data.get("narration_by_lang") or {}).get(lang_norm)
            if narration_key and narration_key in profiles:
                return self._build_spec(narration_key, profiles[narration_key])

        defaults = self.defaults
        return VoiceProfileSpec(
            profile_key=raw_key or (f"lang_{lang_norm}" if lang_norm else "default"),
            voice=raw_key or "default",
            language=lang_norm,
            speed=float(defaults.get("speed", 1.0)),
            seed=int(defaults["seed"]) if defaults.get("seed") is not None else None,
        )

    def narration_profile_for_lang(self, lang: str) -> VoiceProfileSpec:
        lang_norm = normalize_lang_code(lang) or "en"
        narration_map = self._data.get("narration_by_lang") or {}
        key = narration_map.get(lang_norm)
        return self.resolve(key, language=lang_norm)

    def mnn_profile_for_azure_voice(self, azure_voice: str) -> VoiceProfileSpec:
        return self.resolve(azure_voice, language="ja")

    def ic_profile_for_tencent_voice(self, voice_type: int | str) -> VoiceProfileSpec:
        key = str(voice_type)
        ic_map = self._data.get("ic_tencent_voice_to_profile") or {}
        profile_key = ic_map.get(key) or "chilan_zh_default"
        return self.resolve(profile_key, language="zh")


def resolve_static_kana_clip(kana: str, kana_dict_dir: Path | str | None = None) -> Path | None:
    """Look up an optional human-verified static audio clip for a single Japanese kana."""
    cleaned = str(kana or "").strip()
    if len(cleaned) != 1:
        return None
    env_dir = (get_env("TTS_VOICESTUDIO_JA_KANA_DICT_DIR", default="") or "").strip()
    root = Path(kana_dict_dir or env_dir or DEFAULT_JA_KANA_DICT_DIR)
    if not root.is_dir():
        return None
    for ext in (".mp3", ".wav", ".flac"):
        candidate = root / f"{cleaned}{ext}"
        if candidate.is_file() and candidate.stat().st_size >= 100:
            return candidate
    return None


class VoiceStudioClient:
    """Unified TTS synthesis client for VoiceStudio HTTP API & Colab in-process OmniVoice."""

    def __init__(
        self,
        *,
        mode: str | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        registry: VoiceProfileRegistry | None = None,
        timeout_seconds: float | None = None,
        num_step: int | None = None,
        guidance_scale: float | None = None,
        denoise: bool | None = None,
        preprocess_prompt: bool | None = None,
        qa_guard: bool | None = None,
        max_qa_retries: int | None = None,
        loudnorm: bool | None = None,
    ):
        self.registry = registry or VoiceProfileRegistry()
        defaults = self.registry.defaults

        self.mode = (
            mode
            or get_env("TTS_VOICESTUDIO_MODE", default="http")
            or "http"
        ).strip().lower()
        raw_base = (
            base_url
            or get_env("TTS_VOICESTUDIO_BASE_URL", default="http://127.0.0.1:3900")
            or "http://127.0.0.1:3900"
        ).strip().rstrip("/")
        if raw_base.endswith("/v1"):
            raw_base = raw_base[:-3].rstrip("/")
        self.base_url = raw_base
        self.api_key = (
            api_key
            if api_key is not None
            else (get_env("TTS_VOICESTUDIO_API_KEY") or get_env("OMNIVOICE_API_KEY") or "")
        ).strip()
        self.model = (
            model
            or get_env("TTS_VOICESTUDIO_MODEL")
            or str(defaults.get("model") or "omnivoice")
        ).strip()
        self.timeout_seconds = float(
            timeout_seconds
            if timeout_seconds is not None
            else _env_float("TTS_VOICESTUDIO_TIMEOUT_SECONDS", 180.0)
        )
        self.num_step = int(
            num_step
            if num_step is not None
            else _env_int("TTS_VOICESTUDIO_NUM_STEP", int(defaults.get("num_step", 32)))
        )
        self.guidance_scale = float(
            guidance_scale
            if guidance_scale is not None
            else _env_float("TTS_VOICESTUDIO_GUIDANCE_SCALE", float(defaults.get("guidance_scale", 2.0)))
        )
        self.denoise = (
            bool(denoise)
            if denoise is not None
            else _env_bool("TTS_VOICESTUDIO_DENOISE", bool(defaults.get("denoise", True)))
        )
        # Keep preprocess_prompt=False by default for pre-padded studio WAV anchors:
        # OmniVoice's built-in silence trimmer cuts right up to the end of the prompt,
        # which can induce a loud leading pop/click at token 0 on short teaching phrases.
        self.preprocess_prompt = (
            bool(preprocess_prompt)
            if preprocess_prompt is not None
            else _env_bool("TTS_VOICESTUDIO_PREPROCESS_PROMPT", bool(defaults.get("preprocess_prompt", False)))
        )
        self.qa_guard = (
            bool(qa_guard)
            if qa_guard is not None
            else _env_bool("TTS_VOICESTUDIO_QA_GUARD", True)
        )
        self.max_qa_retries = int(
            max_qa_retries
            if max_qa_retries is not None
            else _env_int("TTS_VOICESTUDIO_QA_MAX_RETRIES", 2)
        )
        self.loudnorm = (
            bool(loudnorm)
            if loudnorm is not None
            else _env_bool("TTS_VOICESTUDIO_LOUDNORM", self.mode == "inprocess")
        )
        self.trim_silence = _env_bool("TTS_VOICESTUDIO_TRIM_SILENCE", self.mode == "inprocess")
        self.auto_sync_profiles = _env_bool("TTS_VOICESTUDIO_AUTO_SYNC_PROFILES", False)
        qa_log_raw = (get_env("TTS_VOICESTUDIO_QA_LOG_PATH", default="") or "").strip()
        self.qa_log_path = Path(qa_log_raw) if qa_log_raw else None

        self._session = requests.Session()
        self._remote_profiles_cache: dict[str, dict[str, Any]] | None = None

    def recipe_metadata(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "model": self.model,
            "num_step": self.num_step,
            "guidance_scale": self.guidance_scale,
            "denoise": self.denoise,
            "preprocess_prompt": self.preprocess_prompt,
            "loudnorm": self.loudnorm,
            "trim_silence": self.trim_silence,
        }

    def _headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    # ── VoiceStudio HTTP profile inspection & sync ───────────────────────────

    def health_check(self) -> dict[str, Any]:
        if self.mode == "inprocess":
            return {"status": "ok", "mode": "inprocess", "model": self.model}
        resp = self._session.get(
            f"{self.base_url}/v1/models",
            headers=self._headers(),
            timeout=10.0,
        )
        resp.raise_for_status()
        return {"status": "ok", "mode": "http", "base_url": self.base_url, "models": resp.json()}

    def list_remote_profiles(self, *, refresh: bool = False) -> dict[str, dict[str, Any]]:
        if self._remote_profiles_cache is not None and not refresh:
            return self._remote_profiles_cache
        mapping: dict[str, dict[str, Any]] = {}
        try:
            resp = self._session.get(
                f"{self.base_url}/profiles",
                headers=self._headers(),
                timeout=15.0,
            )
            if resp.ok:
                for row in resp.json() or []:
                    if not isinstance(row, dict):
                        continue
                    pid = str(row.get("id") or "").strip()
                    name = str(row.get("name") or "").strip()
                    if pid:
                        mapping[pid] = row
                    if name:
                        mapping[name.casefold()] = row
        except Exception:
            return {}
        self._remote_profiles_cache = mapping
        return mapping

    def sync_profile_to_server(self, spec: VoiceProfileSpec) -> str | None:
        """Upload a local reference WAV profile to VoiceStudio `/profiles` if absent."""
        remote = self.list_remote_profiles()
        existing = remote.get(spec.voice) or remote.get(spec.voice.casefold())
        if existing:
            return str(existing.get("id") or spec.voice)
        ref_path = spec.resolved_ref_audio_path(self.registry.profiles_dir)
        if not ref_path:
            return None
        with ref_path.open("rb") as handle:
            files = {"ref_audio": (ref_path.name, handle, "audio/wav")}
            data = {
                "name": spec.voice,
                "kind": "clone",
                "ref_text": spec.ref_text or "",
                "language": spec.language or "Auto",
                "instruct": sanitize_omnivoice_instruct(spec.instruct),
            }
            resp = self._session.post(
                f"{self.base_url}/profiles",
                headers=self._headers(),
                data=data,
                files=files,
                timeout=max(60.0, self.timeout_seconds),
            )
            resp.raise_for_status()
            created = resp.json()
        self.list_remote_profiles(refresh=True)
        return str(created.get("id") or spec.voice)

    def _resolve_http_voice(self, spec: VoiceProfileSpec) -> tuple[str, str]:
        """Return (voice_param, instruct_param) safe for VoiceStudio `/v1/audio/speech`."""
        remote = self.list_remote_profiles()
        matched = remote.get(spec.voice) or remote.get(spec.voice.casefold())
        if matched:
            return (str(matched.get("id") or spec.voice), "")

        if self.auto_sync_profiles and spec.resolved_ref_audio_path(self.registry.profiles_dir):
            synced_id = self.sync_profile_to_server(spec)
            if synced_id:
                return (synced_id, "")

        # Fall back to VoiceStudio default voice + valid OmniVoice design tags
        # so requests succeed out of the box even before user cloning.
        instruct = sanitize_omnivoice_instruct(spec.instruct)
        return ("default", instruct)

    # ── Core synthesis with QA guard ─────────────────────────────────────────

    def synthesize(
        self,
        text: str,
        output_path: Path | str,
        *,
        voice: str | VoiceProfileSpec | None = None,
        language: str | None = None,
        speed: float | None = None,
        seed: int | None = None,
        model: str | None = None,
        response_format: str = "mp3",
        sample_rate: int = 24000,
    ) -> dict[str, Any]:
        cleaned_text = str(text or "").strip()
        if not cleaned_text:
            raise ValueError("Cannot synthesize empty text")

        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        spec = (
            voice
            if isinstance(voice, VoiceProfileSpec)
            else self.registry.resolve(voice, language=None if str(language or "").strip().lower() == "auto" else language)
        )
        if str(language or "").strip().lower() == "auto":
            eff_lang = None
        else:
            eff_lang = normalize_lang_code(language) or spec.language
        eff_speed = float(speed if speed is not None else spec.speed or 1.0)
        eff_speed = max(0.25, min(4.0, eff_speed))
        eff_model = (model or spec.model or self.model).strip()
        base_seed = seed if seed is not None else (spec.seed if spec.seed is not None else 42)

        min_s, max_s = estimate_duration_bounds(cleaned_text, eff_lang, eff_speed)
        max_attempts = (1 + max(0, self.max_qa_retries)) if self.qa_guard else 1

        best_tmp: Path | None = None
        best_distance = float("inf")
        best_duration = 0.0
        best_seed = base_seed
        qa_passed = False

        tmp_paths: list[Path] = []
        try:
            for attempt in range(max_attempts):
                attempt_seed = base_seed + attempt if base_seed is not None else None
                candidate = output_path.with_name(
                    f".{output_path.stem}.vs_try{attempt}.{response_format}"
                )
                tmp_paths.append(candidate)

                if self.mode == "inprocess":
                    self._synthesize_inprocess(
                        text=cleaned_text,
                        output_path=candidate,
                        spec=spec,
                        language=eff_lang,
                        speed=eff_speed,
                        seed=attempt_seed,
                        model=eff_model,
                        response_format=response_format,
                        sample_rate=sample_rate,
                        apply_postprocess=bool(self.loudnorm or self.trim_silence),
                    )
                else:
                    self._synthesize_http(
                        text=cleaned_text,
                        output_path=candidate,
                        spec=spec,
                        language=eff_lang,
                        speed=eff_speed,
                        seed=attempt_seed,
                        model=eff_model,
                        response_format=response_format,
                    )
                    if self.loudnorm or self.trim_silence:
                        self._apply_postprocess(candidate, response_format=response_format, sample_rate=sample_rate)
                    elif response_format == "mp3":
                        ensure_delivery_mp3(candidate, sample_rate=sample_rate, channels=1)

                duration = _probe_audio_duration(candidate)
                if duration <= 0:
                    raise RuntimeError(f"VoiceStudio produced unreadable audio ({candidate.name})")

                if not self.qa_guard or (min_s <= duration <= max_s):
                    best_tmp = candidate
                    best_duration = duration
                    best_seed = attempt_seed
                    qa_passed = True
                    break

                # Measure how far outside [min_s, max_s] this take landed.
                dist = (min_s - duration) if duration < min_s else (duration - max_s)
                if dist < best_distance:
                    best_distance = dist
                    best_tmp = candidate
                    best_duration = duration
                    best_seed = attempt_seed

                if attempt + 1 < max_attempts:
                    print(
                        f"  ⚠️ [VoiceStudio QA] duration={duration:.2f}s outside "
                        f"[{min_s:.2f}s, {max_s:.2f}s]; retrying with seed={base_seed + attempt + 1}"
                    )

            if best_tmp is None or not best_tmp.is_file():
                raise RuntimeError("VoiceStudio synthesis did not produce a valid audio file")

            best_tmp.replace(output_path)
            if self.qa_guard and not qa_passed:
                self._log_qa_flag(
                    output_path=output_path,
                    text=cleaned_text,
                    profile=spec.profile_key,
                    language=eff_lang,
                    duration=best_duration,
                    bounds=(min_s, max_s),
                    seed=best_seed,
                )

            return {
                "provider": "voicestudio",
                "mode": self.mode,
                "model": eff_model,
                "profile": spec.profile_key,
                "language": eff_lang,
                "speed": eff_speed,
                "seed": best_seed,
                "duration_seconds": round(best_duration, 3),
                "qa_passed": qa_passed,
            }
        finally:
            for tmp in tmp_paths:
                if tmp.exists():
                    try:
                        tmp.unlink()
                    except OSError:
                        pass

    def _synthesize_http(
        self,
        *,
        text: str,
        output_path: Path,
        spec: VoiceProfileSpec,
        language: str | None,
        speed: float,
        seed: int | None,
        model: str,
        response_format: str,
    ) -> None:
        voice_param, fallback_instruct = self._resolve_http_voice(spec)
        payload: dict[str, Any] = {
            "model": model,
            "input": text,
            "voice": voice_param,
            "response_format": response_format,
            "speed": speed,
            "denoise": self.denoise,
            "preprocess_prompt": self.preprocess_prompt,
            "num_step": self.num_step,
            "guidance_scale": self.guidance_scale,
        }
        if language:
            payload["language"] = language
        if seed is not None:
            payload["seed"] = int(seed)
        if fallback_instruct:
            payload["instruct"] = fallback_instruct

        url = f"{self.base_url}/v1/audio/speech"
        headers = {**self._headers(), "Content-Type": "application/json"}

        last_err: Exception | None = None
        for attempt in range(1, 4):
            resp = self._session.post(
                url,
                headers=headers,
                json=payload,
                timeout=self.timeout_seconds,
            )
            if resp.ok and len(resp.content) >= 100:
                output_path.write_bytes(resp.content)
                return

            retryable = resp.status_code in {429, 503} or resp.headers.get("X-OmniVoice-Retryable", "").lower() == "true"
            last_err = RuntimeError(
                f"VoiceStudio HTTP {resp.status_code} ({url}): {resp.text[:400]}"
            )
            if retryable and attempt < 3:
                retry_after = float(resp.headers.get("Retry-After") or (attempt * 3))
                time.sleep(min(30.0, max(1.0, retry_after)))
                continue
            raise last_err
        raise last_err or RuntimeError("VoiceStudio HTTP request failed")

    # ── Direct in-process OmniVoice backend (Google Colab L4/T4) ─────────────

    def _get_inprocess_omnivoice(self, model_name: str):
        # Reuse VoiceStudio Desktop's Windows short HF cache if present so local inprocess runs avoid re-downloading.
        if os.name == "nt" and not os.environ.get("HF_HOME") and not os.environ.get("HF_HUB_CACHE"):
            vs_hf_cache = Path(os.environ.get("LOCALAPPDATA", "")) / "OmniVoice" / "hf_cache"
            if (vs_hf_cache / "models--k2-fsa--OmniVoice").is_dir():
                os.environ["HF_HOME"] = str(vs_hf_cache)
                os.environ["HF_HUB_CACHE"] = str(vs_hf_cache)

        import torch
        from omnivoice import OmniVoice

        repo_id = (
            get_env("TTS_VOICESTUDIO_OMNIVOICE_REPO", default="k2-fsa/OmniVoice")
            or "k2-fsa/OmniVoice"
        ).strip()
        device = (
            get_env("TTS_VOICESTUDIO_DEVICE", default="")
            or ("cuda:0" if torch.cuda.is_available() else "cpu")
        ).strip()
        dtype_name = (
            get_env("TTS_VOICESTUDIO_DTYPE", default="bfloat16" if device.startswith("cuda") else "float32")
            or "float32"
        ).strip().lower()
        dtype_map = {
            "bf16": torch.bfloat16,
            "bfloat16": torch.bfloat16,
            "fp16": torch.float16,
            "float16": torch.float16,
            "fp32": torch.float32,
            "float32": torch.float32,
        }
        torch_dtype = dtype_map.get(dtype_name, torch.bfloat16 if device.startswith("cuda") else torch.float32)
        local_only = _env_bool("TTS_VOICESTUDIO_LOCAL_FILES_ONLY", False)
        cache_key = (repo_id, device, str(torch_dtype), local_only)
        with _INPROCESS_LOCK:
            cached = _INPROCESS_MODELS.get(cache_key)
            if cached is None:
                print(f"  🚀 [OmniVoice inprocess] Loading {repo_id} on {device} ({dtype_name})...")
                load_kwargs: dict[str, Any] = {
                    "device_map": device,
                    "dtype": torch_dtype,
                    "load_asr": False,
                }
                if local_only:
                    load_kwargs["local_files_only"] = True
                cached = OmniVoice.from_pretrained(repo_id, **load_kwargs)
                _INPROCESS_MODELS[cache_key] = cached
            return cached

    def _get_clone_prompt(self, model_obj: Any, ref_path: Path, ref_text: str):
        key = (str(id(model_obj)), str(ref_path.resolve()), ref_text, self.preprocess_prompt)
        with _INPROCESS_LOCK:
            prompt = _CLONE_PROMPT_CACHE.get(key)
            if prompt is None:
                prompt = model_obj.create_voice_clone_prompt(
                    ref_audio=str(ref_path),
                    ref_text=ref_text or None,
                    preprocess_prompt=self.preprocess_prompt,
                )
                _CLONE_PROMPT_CACHE[key] = prompt
            return prompt

    def _postprocess_filters(self) -> list[str]:
        filters: list[str] = []
        if self.trim_silence:
            filters.append(
                "silenceremove=start_periods=1:start_silence=0.03:start_threshold=-45dB,"
                "areverse,silenceremove=start_periods=1:start_silence=0.05:start_threshold=-45dB,areverse,"
                "afade=t=in:st=0:d=0.015"
            )
        if self.loudnorm:
            filters.append("loudnorm=I=-16:TP=-1.5:LRA=11")
        return filters

    def _synthesize_inprocess(
        self,
        *,
        text: str,
        output_path: Path,
        spec: VoiceProfileSpec,
        language: str | None,
        speed: float,
        seed: int | None,
        model: str,
        response_format: str,
        sample_rate: int,
        apply_postprocess: bool = False,
    ) -> None:
        import soundfile as sf

        model_obj = self._get_inprocess_omnivoice(model)
        kwargs: dict[str, Any] = {
            "text": text,
            "language": language,
            "speed": speed,
            "seed": seed,
            "denoise": self.denoise,
            "num_step": self.num_step,
            "guidance_scale": self.guidance_scale,
            "postprocess_output": True,
        }
        ref_path = spec.resolved_ref_audio_path(self.registry.profiles_dir)
        if ref_path:
            kwargs["voice_clone_prompt"] = self._get_clone_prompt(model_obj, ref_path, spec.ref_text)
        else:
            instruct = sanitize_omnivoice_instruct(spec.instruct)
            if instruct:
                kwargs["instruct"] = instruct

        audios = model_obj.generate(**kwargs)
        if not audios:
            raise RuntimeError("OmniVoice returned empty audio list")
        wav_tensor = audios[0]
        if hasattr(wav_tensor, "detach"):
            wav_np = wav_tensor.detach().cpu().float().numpy()
        else:
            wav_np = wav_tensor
        if getattr(wav_np, "ndim", 1) == 2:
            wav_np = wav_np.squeeze(0)

        model_sr = int(getattr(model_obj, "sample_rate", 24000) or 24000)
        filters = self._postprocess_filters() if apply_postprocess else []
        if response_format == "wav" and not filters and model_sr == sample_rate:
            sf.write(str(output_path), wav_np, model_sr)
            return

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            tmp_wav = Path(tmp.name)
        try:
            sf.write(str(tmp_wav), wav_np, model_sr)
            if response_format == "mp3":
                codec_args = ffmpeg_mp3_args(sample_rate=sample_rate, channels=1)
            elif response_format == "wav":
                codec_args = ffmpeg_wav_args(sample_rate=sample_rate, channels=1)
            elif response_format == "flac":
                codec_args = ["-vn", "-c:a", "flac", "-ac", "1", "-ar", str(sample_rate)]
            else:
                codec_args = ["-vn", "-ac", "1", "-ar", str(sample_rate)]
            cmd = [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(tmp_wav),
            ]
            if filters:
                cmd.extend(["-af", ",".join(filters)])
            cmd.extend(codec_args)
            cmd.append(str(output_path))
            subprocess.run(cmd, check=True)
        finally:
            tmp_wav.unlink(missing_ok=True)

    def _apply_postprocess(self, audio_path: Path, *, response_format: str, sample_rate: int) -> None:
        filters = self._postprocess_filters()
        if not filters:
            return
        normalized = audio_path.with_name(f".{audio_path.stem}.norm.{response_format}")
        if response_format == "mp3":
            codec_args = ffmpeg_mp3_args(sample_rate=sample_rate, channels=1)
        elif response_format == "wav":
            codec_args = ffmpeg_wav_args(sample_rate=sample_rate, channels=1)
        else:
            codec_args = ["-vn", "-ac", "1", "-ar", str(sample_rate)]
        try:
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    str(audio_path),
                    "-af",
                    ",".join(filters),
                    *codec_args,
                    str(normalized),
                ],
                check=True,
            )
            if normalized.is_file() and normalized.stat().st_size >= 100:
                normalized.replace(audio_path)
        finally:
            normalized.unlink(missing_ok=True)

    def _log_qa_flag(
        self,
        *,
        output_path: Path,
        text: str,
        profile: str,
        language: str | None,
        duration: float,
        bounds: tuple[float, float],
        seed: int | None,
    ) -> None:
        if not self.qa_log_path:
            return
        self.qa_log_path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "file": str(output_path),
            "profile": profile,
            "language": language,
            "duration_seconds": round(duration, 3),
            "expected_min_seconds": bounds[0],
            "expected_max_seconds": bounds[1],
            "seed": seed,
            "text": text,
        }
        with self.qa_log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
