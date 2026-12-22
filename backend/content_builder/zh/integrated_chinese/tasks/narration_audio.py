"""
Task 4D — Explanation Narration Audio Generator

For each segment in the explanation render plan:
  1. Split narration text into sentences
  2. Generate TTS per sentence, record actual audio duration
  3. Pad the concatenated clip to match segment.duration_seconds
  4. Concatenate all padded clips into one narration track

Output:
  lesson{id}_narration.mp3          (full narration, same length as silent video)
  segment_timings: {seg_id: [t0, t1, t2, ...]}  (sentence start times in seconds)

.env switches:
  TTS_EXPLANATION_PROVIDER = openai        # openai (default) | azure | voicestudio | edge | ali | siliconflow
  TTS_EXPLANATION_VOICE    = nova          # openai: alloy/echo/fable/onyx/nova/shimmer
                                           # azure:  fr-FR-DeniseNeural / ja-JP-NanamiNeural / etc.
                                           # voicestudio: chilan_narrator_en / profile name or ID
                                           # edge:   en-US-JennyNeural / fr-FR-DeniseNeural / etc.
  TTS_EXPLANATION_MODEL    = tts-1         # openai: tts-1 | tts-1-hd; voicestudio: omnivoice | voxcpm2
  TTS_EDGE_RATE            = +0%           # edge only

  VoiceStudio / OmniVoice (local desktop or Colab GPU):
  TTS_VOICESTUDIO_MODE       = http        # http (local VoiceStudio) | inprocess (Colab GPU)
  TTS_VOICESTUDIO_BASE_URL   = http://127.0.0.1:3900
  TTS_VOICESTUDIO_MODEL      = omnivoice   # omnivoice | voxcpm2 | cosyvoice | omnivoice-gguf
  TTS_VOICESTUDIO_MIXED_MODE = chunk_concat # chunk_concat | single_pass
  TTS_VOICESTUDIO_NUM_STEP   = 32          # 16 (fast) | 32 (quality)

  Azure TTS (recommended for non-English with Chinese code-switching):
  TTS_AZURE_KEY            = <key>         # Azure Cognitive Services key
  TTS_AZURE_KEYS           = <key1>,<key2> # optional failover keys
  TTS_AZURE_REGION         = eastus        # Azure region
  TTS_AZURE_CONNECT_TIMEOUT_SECONDS = 30   # optional REST connection timeout
  TTS_AZURE_READ_TIMEOUT_SECONDS    = 180  # optional REST read timeout

  Per-language overrides (take precedence over the global settings above):
  TTS_EXPLANATION_PROVIDER_FR = azure      # use Azure TTS for French (SSML Chinese switching)
  TTS_EXPLANATION_VOICE_FR    = fr-FR-VivienneMultilingualNeural  # MUST be a *Multilingual* voice for <lang> switching
  TTS_EXPLANATION_PROVIDER_JA = azure
  TTS_EXPLANATION_VOICE_JA    = ja-JP-MasaruMultilingualNeural
  TTS_EXPLANATION_PROVIDER_KO = azure
  TTS_EXPLANATION_VOICE_KO    = ko-KR-HyunsuMultilingualNeural
  TTS_EXPLANATION_PROVIDER_DE = azure
  TTS_EXPLANATION_VOICE_DE    = de-DE-FlorianMultilingualNeural
  TTS_EXPLANATION_PROVIDER_ES = azure
  TTS_EXPLANATION_VOICE_ES    = es-ES-ArabellaMultilingualNeural
  # NOTE: Azure <lang xml:lang="zh-CN"> switching ONLY works with *MultilingualNeural voices.
  #       Standard voices (e.g. fr-FR-DeniseNeural) will return HTTP 400.
  # ... add more languages as needed

  LLM_OPENAI_API_KEY       = <key>
"""

import asyncio
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[4]
if str(BACKEND_DIR) not in sys.path:
    sys.path.append(str(BACKEND_DIR))

from config.env import get_env
from content_builder.core.artifacts import fingerprint, narration_fingerprint
from content_builder.core.audio_encoding import ensure_delivery_mp3, ffmpeg_mp3_args, ffmpeg_wav_args


_PINYIN_TONE_CHARS = set('āáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜĀÁǍÀĒÉĚÈĪÍǏÌŌÓǑÒŪÚǓÙǕǗǙǛ')
_TRUE_ENV_VALUES = {"1", "true", "yes", "on"}
_LANG_MARKER_RE = re.compile(r'\[(zh|ja):([^\]]+)\]')
_JAPANESE_KANA_RE = re.compile(r'([\u3040-\u30ff\u31f0-\u31ffー]+)')
_SHORT_JA_TEACHING_RE = re.compile(r'^[\u3040-\u30ff\u31f0-\u31ff]$')


def _truthy_env(name: str) -> bool:
    return str(get_env(name, default="")).strip().lower() in _TRUE_ENV_VALUES


def _split_secret_list(value: str | None) -> list[str]:
    if not value:
        return []
    return [part.strip() for part in re.split(r"[,;\s]+", value) if part.strip()]


def _azure_tts_keys() -> list[str]:
    keys: list[str] = []
    seen: set[str] = set()
    for value in (
        get_env("TTS_AZURE_KEY"),
        get_env("TTS_AZURE_KEYS"),
        get_env("TTS_AZURE_KEY_1"),
        get_env("TTS_AZURE_KEY_2"),
    ):
        for key in _split_secret_list(value):
            if key not in seen:
                seen.add(key)
                keys.append(key)
    return keys


def _float_env(name: str, default: float) -> float:
    try:
        value = float(str(get_env(name, default=str(default))).strip())
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _azure_tts_timeout() -> tuple[float, float]:
    connect_timeout = _float_env("TTS_AZURE_CONNECT_TIMEOUT_SECONDS", 30.0)
    read_timeout = _float_env("TTS_AZURE_READ_TIMEOUT_SECONDS", 180.0)
    return (connect_timeout, read_timeout)


def _strip_zh_markers(text: str) -> str:
    return _LANG_MARKER_RE.sub(lambda m: m.group(2).strip(), text)

def _process_zh_markers(text: str) -> str:
    """
    Convert [zh:...] / [ja:...] markers to plain text plus a comma for TTS input.
    The comma produces a natural pause after the marked word pronunciation.
    """
    return _LANG_MARKER_RE.sub(lambda m: m.group(2).strip() + ',', text)


def _strip_pinyin_parens(text: str) -> str:
    """
    Remove pinyin from TTS input to avoid garbled reading of tone-marked syllables.
    Handles:
      - （全角括号）containing pinyin → removed
      - (half-width brackets) containing pinyin → removed
      - 'single-quoted' text containing pinyin → removed (LLM sometimes writes incorrect
        forms as pinyin in quotes, e.g. "not 'wǒ guì xìng Wáng'")
    """
    def _is_pinyin(s: str) -> bool:
        return any(c in _PINYIN_TONE_CHARS for c in s)

    # Full-width brackets （…）
    text = re.sub(r'（([^）]*)）', lambda m: '' if _is_pinyin(m.group(1)) else m.group(0), text)
    # Half-width brackets (…)
    text = re.sub(r'\(([^)]*)\)', lambda m: '' if _is_pinyin(m.group(1)) else m.group(0), text)
    # Single-quoted text 'like this' that contains tone marks
    text = re.sub(r"'([^']*)'", lambda m: '' if _is_pinyin(m.group(1)) else m.group(0), text)
    # Clean up orphaned "not" / "instead of" etc. before removed pinyin, and double spaces
    text = re.sub(r',?\s*(not|instead of|rather than)\s*[,.]?\s*([,.])', r'\2', text, flags=re.IGNORECASE)
    text = re.sub(r'\s+(not|instead of|rather than)\s*$', '', text, flags=re.IGNORECASE)
    text = re.sub(r'  +', ' ', text).strip()
    return text


_ABBREV_RE = re.compile(
    r'\b(Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|vs|etc|e\.g|i\.e|approx|dept|fig|govt|ca|cf|vol|no)\.',
    re.IGNORECASE,
)
_PLACEHOLDER = '\x00'


def _ensure_tts_terminal_punctuation(text: str) -> str:
    text = text.strip()
    if text and text[-1] not in '.!?,:;。！？，：；»”」』)]':
        return text + '.'
    return text

def _smooth_inline_quotes_for_tts(text: str) -> str:
    """
    Remove quote marks that Azure often reads as a noticeable pause.

    This is TTS-only normalization: subtitles and source JSON keep the original
    punctuation. Keep book/title brackets such as 《...》 because those convey
    visible text semantics and are less likely to appear mid-sentence.
    """
    if not text:
        return text
    text = re.sub(r'[“”„‟＂"「」『』‘’]', '', text)
    text = re.sub(r'(?<=[\u3400-\u9fff])\s*[·・]\s*(?=[\u3400-\u9fff])', '', text)
    text = re.sub(r'\s+([，。！？、；：,.!?;:।॥])', r'\1', text)
    text = re.sub(r'([，。！？、；：,.!?;:।॥]){2,}', lambda m: m.group(0)[0], text)
    return text.strip()

def _split_sentences(text: str) -> list[str]:
    """
    Split narration text on sentence boundaries while protecting paired
    quotation spans. This keeps quoted examples such as
    « Le temps passe vite. Nous allons bientôt être en vacances. » aligned
    with the single TTS clip/subtitle sentence that should contain them.
    """
    if not text:
        return []

    ellipsis_placeholder = '\x01'
    protected = text.strip().replace('…', ellipsis_placeholder)
    protected = re.sub(r'\.{2,}', ellipsis_placeholder, protected)
    protected = _ABBREV_RE.sub(lambda m: m.group(0)[:-1] + _PLACEHOLDER, protected)

    terminators = '.!?。！？।॥'
    trailing_closers = '"”\')]}」』'
    sentences: list[str] = []
    start = 0
    quote_stack: list[str] = []
    quote_pairs = {
        '«': '»',
        '»': '«',
        '„': '“',
        '“': '”',
        '‘': '’',
        '「': '」',
        '『': '』',
    }
    i = 0

    def restore(value: str) -> str:
        return value.replace(_PLACEHOLDER, '.').replace(ellipsis_placeholder, '...').strip()

    def prev_non_space(index: int) -> str:
        j = index
        while j >= 0 and protected[j].isspace():
            j -= 1
        return protected[j] if j >= 0 else ''

    def is_boundary(next_index: int, terminator: str) -> bool:
        return (
            next_index == len(protected)
            or protected[next_index].isspace()
            or terminator in '。！？।॥'
        )

    while i < len(protected):
        ch = protected[i]

        marker = _LANG_MARKER_RE.match(protected, i)
        if marker:
            i = marker.end()
            continue

        if quote_stack and ch == quote_stack[-1]:
            quote_stack.pop()
            if not quote_stack and prev_non_space(i - 1) in terminators:
                j = i + 1
                while j < len(protected) and protected[j] in trailing_closers:
                    j += 1
                if j == len(protected) or protected[j].isspace():
                    sentence = restore(protected[start:j])
                    if sentence:
                        sentences.append(sentence)
                    while j < len(protected) and protected[j].isspace():
                        j += 1
                    start = j
                    i = j
                    continue
        elif ch in quote_pairs:
            quote_stack.append(quote_pairs[ch])
        elif ch in terminators and not quote_stack:
            j = i + 1
            while j < len(protected) and protected[j] in trailing_closers:
                j += 1
            if is_boundary(j, ch):
                sentence = restore(protected[start:j])
                if sentence:
                    sentences.append(sentence)
                while j < len(protected) and protected[j].isspace():
                    j += 1
                start = j
                i = j
                continue

        i += 1

    tail = restore(protected[start:])
    if tail:
        sentences.append(tail)
    return sentences




class Task4DExplanationNarrator:
    _EDGE_DEFAULT_VOICE   = "en-US-JennyNeural"
    _OPENAI_DEFAULT_VOICE = "nova"
    _OPENAI_DEFAULT_MODEL = "tts-1"
    _ALI_DEFAULT_VOICE    = "longanyang"
    _ALI_DEFAULT_MODEL    = "cosyvoice-v3-plus"
    _ALI_ENDPOINT         = "https://dashscope.aliyuncs.com/api/v1/services/audio/tts/SpeechSynthesizer"
    _AZURE_DEFAULT_VOICES = {
        "ar": "ar-SA-HamedNeural",
        "de": "de-DE-ConradNeural",
        "es": "es-ES-AlvaroNeural",
        "fr": "fr-FR-ClaudeNeural",
        "hi": "hi-IN-MadhurNeural",
        "id": "id-ID-ArdiNeural",
        "it": "it-IT-DiegoNeural",
        "ja": "ja-JP-KeitaNeural",
        "ko": "ko-KR-BongJinNeural",
        "ms": "ms-MY-OsmanNeural",
        "pt": "pt-BR-AntonioNeural",
        "ru": "ru-RU-DmitryNeural",
        "th": "th-TH-NiwatNeural",
        "vi": "vi-VN-NamMinhNeural",
    }

    def __init__(self):
        self.rate = get_env("TTS_EDGE_RATE", default="+0%")
        self.duration_mode = "planned_floor"
        self.duration_buffer_seconds = 0.5
        # Set initial state using global defaults; run() calls _configure_for_lang(lang)
        self._configure_for_lang("en")

    def _configure_for_lang(self, lang: str) -> None:
        """
        Resolve provider and voice for the given language code.
        Per-language env vars (TTS_EXPLANATION_PROVIDER_FR, TTS_EXPLANATION_VOICE_FR, etc.)
        take precedence over the global TTS_EXPLANATION_PROVIDER / TTS_EXPLANATION_VOICE.
        """
        lang_low = lang.lower()
        lang_up = lang.upper()
        default_azure_voice = self._AZURE_DEFAULT_VOICES.get(lang_low)
        force_provider = (get_env("TTS_FORCE_PROVIDER") or "").strip().lower()
        lang_provider = (get_env(f"TTS_EXPLANATION_PROVIDER_{lang_up}") or "").strip().lower()
        global_provider = (get_env("TTS_EXPLANATION_PROVIDER") or "").strip().lower()
        if force_provider == "omnivoice":
            force_provider = "voicestudio"
        if lang_provider == "omnivoice":
            lang_provider = "voicestudio"
        if global_provider == "omnivoice":
            global_provider = "voicestudio"

        if force_provider:
            self.provider = force_provider
        elif lang_provider:
            self.provider = lang_provider
        elif global_provider == "voicestudio":
            # Global VoiceStudio switch takes precedence over legacy Azure defaults
            # so a single env toggle migrates all 15 explanation languages cleanly.
            self.provider = "voicestudio"
        else:
            self.provider = (
                ("azure" if default_azure_voice else None)
                or global_provider
                or "openai"
            )

        _provider_default_voices = {
            "edge":        self._EDGE_DEFAULT_VOICE,
            "ali":         self._ALI_DEFAULT_VOICE,
            "siliconflow": "FunAudioLLM/CosyVoice2-0.5B:bella",
            "voicestudio": f"chilan_narrator_{'ja' if lang_low == 'jp' else lang_low}",
        }
        if self.provider == "voicestudio":
            from content_builder.core.voicestudio_client import VoiceProfileRegistry
            registry = VoiceProfileRegistry()
            default_vs_voice = registry.narration_profile_for_lang(lang_low).profile_key
            raw_lang_voice = (get_env(f"TTS_EXPLANATION_VOICE_{lang_up}") or "").strip()
            # Ignore legacy Azure Neural voice names when forced into VoiceStudio mode.
            if raw_lang_voice.endswith("Neural"):
                raw_lang_voice = ""
            raw_vs_voice = (get_env(f"TTS_VOICESTUDIO_VOICE_{lang_up}") or "").strip()
            self.voice = (
                raw_vs_voice
                or raw_lang_voice
                or default_vs_voice
                or get_env("TTS_VOICESTUDIO_VOICE")
                or _provider_default_voices["voicestudio"]
            ).strip()
            self.model = (
                get_env("TTS_VOICESTUDIO_MODEL")
                or get_env("TTS_EXPLANATION_MODEL")
                or str(registry.defaults.get("model") or "omnivoice")
            ).strip()
            self.voicestudio_mixed_mode = (
                get_env(f"TTS_VOICESTUDIO_MIXED_MODE_{lang_up}")
                or get_env("TTS_VOICESTUDIO_MIXED_MODE")
                or "chunk_concat"
            ).strip().lower()
            self.voicestudio_base_speed = _float_env(
                f"TTS_VOICESTUDIO_BASE_SPEED_{lang_up}",
                _float_env("TTS_VOICESTUDIO_BASE_SPEED", 0.90),
            )
            # Embedded [zh:...] teaching spans use the native 0.78x slow Mandarin anchor
            # (`chilan_narrator_zh_slow`), so speed=0.90 gives an effective ~0.72x pace
            # with natural Chinese syntactic phrasing (no over-stretched pause distortion).
            self.voicestudio_target_speed_zh = _float_env("TTS_VOICESTUDIO_TARGET_SPEED_ZH", 0.90)
            self.voicestudio_target_speed_ja = _float_env("TTS_VOICESTUDIO_TARGET_SPEED_JA", 0.80)
            try:
                # Short breath (280ms, user-approved) at every learner-language <-> Chinese switch.
                raw_gap = str(get_env("TTS_VOICESTUDIO_CHUNK_GAP_MS", default="280") or "280").strip()
                self.voicestudio_chunk_gap_ms = max(0, int(raw_gap))
            except ValueError:
                self.voicestudio_chunk_gap_ms = 280
        else:
            self.voice = (
                get_env(f"TTS_EXPLANATION_VOICE_{lang_up}")
                or default_azure_voice
                or get_env("TTS_EXPLANATION_VOICE")
                or _provider_default_voices.get(self.provider, self._OPENAI_DEFAULT_VOICE)
            ).strip()
            self.voicestudio_mixed_mode = "chunk_concat"
            self.voicestudio_base_speed = 0.90
            self.voicestudio_target_speed_zh = 0.90
            self.voicestudio_target_speed_ja = 0.80
            self.voicestudio_chunk_gap_ms = 280

            if self.provider == "siliconflow":
                self.model = get_env("TTS_EXPLANATION_MODEL") or "FunAudioLLM/CosyVoice2-0.5B"
            elif self.provider == "ali":
                self.model = get_env("TTS_ALI_TTS_MODEL") or self._ALI_DEFAULT_MODEL
            else:
                self.model = get_env("TTS_EXPLANATION_MODEL") or self._OPENAI_DEFAULT_MODEL


    # ── Public entry point ────────────────────────────────────────────────────

    def run(self, render_plan: dict, output_dir: Path, lang: str = "en") -> dict:
        """
        Generate a single narration audio file from the explanation render plan.

        Returns:
            {
                "status": "ok" | "skipped" | "error",
                "audio_file": "<absolute path>",
                "segment_count": int,
                "segment_timings": {"1": [0.0, 2.3, 5.1], "2": [0.0, 3.4], ...},
                "reason": "..."   # only when status != "ok"
            }
        """
        self._configure_for_lang(lang)
        self._lang = lang  # used by _synthesize_ali for language_hints and voice selection

        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)

        segments = render_plan.get("segments", [])
        if not segments:
            return {"status": "skipped", "reason": "no segments in render plan"}

        lesson_id = render_plan.get("lesson_id", "unknown")
        lang_suffix = f"_{lang}" if lang != "en" else ""
        output_file = output_dir / f"lesson{lesson_id}_narration{lang_suffix}.mp3"
        temporary_output = output_file.with_suffix(".building.mp3")
        sentence_cache = output_dir / ".sentence_cache"
        sentence_cache.mkdir(exist_ok=True)
        tts_recipe = narration_fingerprint({"video_render_plan": {"explanation": {"segments": []}}}, lang)
        voice_recipe = {key: getattr(self, key, None) for key in ("provider", "model", "voice", "rate")}
        if self.provider == "voicestudio":
            voice_recipe["mixed_mode"] = getattr(self, "voicestudio_mixed_mode", "chunk_concat")
            voice_recipe["base_speed"] = getattr(self, "voicestudio_base_speed", 0.90)
            voice_recipe["target_speed_zh"] = getattr(self, "voicestudio_target_speed_zh", 0.72)
            voice_recipe["target_speed_ja"] = getattr(self, "voicestudio_target_speed_ja", 0.80)
            voice_recipe["chunk_gap_ms"] = getattr(self, "voicestudio_chunk_gap_ms", 280)
            voice_recipe["voicestudio"] = self._get_voicestudio_client().recipe_metadata()
        requested_audio = False

        tmp_dir = output_dir / "_tmp_narration"
        tmp_dir.mkdir(exist_ok=True)
        try:
            padded_files = []
            segment_timings: dict[str, list[float]] = {}
            segment_actual_durations: dict[str, float] = {}
            segment_sentences: dict[str, list[str]] = {}

            for seg in segments:
                seg_id = seg.get("segment_id") or seg.get("segment_order") or len(padded_files)
                seg_key = str(seg_id)
                narration_track = seg.get("narration_track") if isinstance(seg.get("narration_track"), dict) else {}
                from content_builder.core.narration_beats import extract_beats as _extract_beats
                beats = _extract_beats(seg)
                text = (
                    narration_track.get(f"subtitle_{lang}")
                    or narration_track.get("script")
                    or narration_track.get("subtitle_en")
                    or narration_track.get("subtitle_zh")
                    or ""
                ).strip()
                planned_duration = max(1.0, float(seg.get("duration_seconds") or 10.0))
                padded_file = tmp_dir / f"padded_{seg_id:03d}.wav"

                if beats:
                    print(f"  🔊 [TTS-Beats] segment {seg_id}: {len(beats)} beat(s)")
                    timings, sentence_files, beat_texts, beat_gaps_ms, cumulative, requested_audio = self._render_segment_beats(
                        seg_id=seg_id,
                        beats=beats,
                        lang=lang,
                        tmp_dir=tmp_dir,
                        sentence_cache=sentence_cache,
                        output_dir=output_dir,
                        tts_recipe=tts_recipe,
                        voice_recipe=voice_recipe,
                        requested_audio=requested_audio,
                    )
                    segment_sentences[seg_key] = beat_texts
                    segment_timings[seg_key] = timings
                    duration_buffer = max(0.0, float(getattr(self, "duration_buffer_seconds", 0.5) or 0.0))
                    if getattr(self, "duration_mode", "planned_floor") == "actual":
                        actual_duration = round(max(1.0, cumulative + duration_buffer), 3)
                    else:
                        actual_duration = round(max(planned_duration, cumulative + duration_buffer), 3)
                    segment_actual_durations[seg_key] = actual_duration
                    if not sentence_files:
                        self._generate_silence(padded_file, planned_duration)
                    elif len(sentence_files) == 1:
                        self._pad_to_duration(sentence_files[0], padded_file, actual_duration)
                    else:
                        raw_file = tmp_dir / f"raw_{seg_id:03d}.wav"
                        self._concat_audio_with_gaps(sentence_files, raw_file, gaps_ms=beat_gaps_ms)
                        self._pad_to_duration(raw_file, padded_file, actual_duration)
                elif text:
                    print(f"  🔊 [TTS] segment {seg_id}: {text[:60]}{'...' if len(text) > 60 else ''}")
                    sentences = _split_sentences(text)
                    if not sentences:
                        sentences = [text]
                    segment_sentences[seg_key] = sentences

                    # Generate TTS per sentence and record actual durations
                    timings: list[float] = []
                    sentence_files: list[Path] = []
                    cumulative = 0.0

                    for si, sentence in enumerate(sentences):
                        sent_file = tmp_dir / f"raw_{seg_id:03d}_{si:02d}.mp3"
                        # Edge / Azure / VoiceStudio: keep [zh:] / [ja:] markers intact for bilingual synthesis
                        if self.provider in ("edge", "azure", "voicestudio"):
                            tts_text = sentence
                        else:
                            tts_text = _process_zh_markers(sentence)
                        if lang == "en":
                            tts_text = _strip_pinyin_parens(tts_text)
                        tts_text = tts_text.strip()
                        if not tts_text or not any(c.isalpha() or c.isdigit() for c in tts_text):
                            continue  # skip empty or punctuation-only fragments
                        try:
                            cache_file = sentence_cache / f"{fingerprint({'recipe': tts_recipe, 'voice': voice_recipe, 'text': tts_text})}.mp3"
                            cache_hit = cache_file.is_file() and self._get_audio_duration(cache_file) > 0
                            if cache_hit:
                                shutil.copyfile(cache_file, sent_file)
                            else:
                                if requested_audio and self.provider != "voicestudio":
                                    time.sleep(0.5 if si > 0 else 1.5)
                                requested_audio = True
                                self._synthesize(tts_text, sent_file)
                        except Exception as e:
                            preview = tts_text.replace("\n", " ")[:240]
                            raise RuntimeError(
                                f"TTS failed at segment {seg_id}, sentence {si}, "
                                f"provider={self.provider}, voice={self.voice}: {e}. "
                                f"Text preview: {preview}"
                            ) from e
                        sent_dur = self._get_audio_duration(sent_file)
                        if sent_dur <= 0:
                            raise ValueError(f"Unreadable narration at segment {seg_id}, sentence {si}")
                        if not cache_hit:
                            cache_tmp = cache_file.with_suffix(".tmp.mp3")
                            shutil.copyfile(sent_file, cache_tmp)
                            cache_tmp.replace(cache_file)
                        timings.append(round(cumulative, 3))
                        cumulative += sent_dur
                        sentence_files.append(sent_file)

                    segment_timings[seg_key] = timings

                    duration_buffer = max(0.0, float(getattr(self, "duration_buffer_seconds", 0.5) or 0.0))
                    if getattr(self, "duration_mode", "planned_floor") == "actual":
                        actual_duration = round(max(1.0, cumulative + duration_buffer), 3)
                    else:
                        # Legacy behavior: preserve planned video duration unless TTS overruns it.
                        actual_duration = round(max(planned_duration, cumulative + duration_buffer), 3)
                    segment_actual_durations[seg_key] = actual_duration

                    # Merge all sentence clips into one raw clip for this segment
                    if len(sentence_files) == 1:
                        raw_file = sentence_files[0]
                    else:
                        raw_file = tmp_dir / f"raw_{seg_id:03d}.wav"
                        self._concat_audio(sentence_files, raw_file)

                    # Pad to actual duration (never trim)
                    self._pad_to_duration(raw_file, padded_file, actual_duration)
                else:
                    self._generate_silence(padded_file, planned_duration)
                    segment_timings[seg_key] = []
                    segment_actual_durations[seg_key] = planned_duration
                    segment_sentences[seg_key] = []

                padded_files.append(padded_file)

            self._concat_audio(padded_files, temporary_output)
            if self._get_audio_duration(temporary_output) <= 0:
                raise ValueError("Narration master is unreadable")
            temporary_output.replace(output_file)

        except Exception as e:
            return {"status": "error", "reason": str(e)}
        finally:
            temporary_output.unlink(missing_ok=True)
            for f in tmp_dir.iterdir():
                try:
                    f.unlink()
                except Exception:
                    pass
            try:
                tmp_dir.rmdir()
            except Exception:
                pass

        return {
            "status": "ok",
            "audio_file": str(output_file),
            "segment_count": len(padded_files),
            "segment_timings": segment_timings,
            "segment_actual_durations": segment_actual_durations,
            "segment_sentences": segment_sentences,
        }

    # ── TTS ──────────────────────────────────────────────────────────────────

    def _synthesize(self, text: str, output_path: Path, max_retries: int = 5):
        """Call TTS with retry logic. Raises on final failure."""
        # connection-reset errors need longer cool-down; other errors use shorter waits
        _waits = [5, 10, 20, 40]
        last_err = None
        for attempt in range(1, max_retries + 1):
            try:
                if self.provider == "voicestudio":
                    self._synthesize_voicestudio(text, output_path)
                elif self.provider == "azure":
                    self._synthesize_azure(text, output_path)
                elif self.provider == "edge":
                    self._synthesize_edge(text, output_path)
                elif self.provider == "siliconflow":
                    self._synthesize_siliconflow(text, output_path)
                elif self.provider == "ali":
                    self._synthesize_ali(text, output_path)
                else:
                    self._synthesize_openai(text, output_path)

                # Validate output — must be a non-trivial audio file
                if not output_path.exists() or output_path.stat().st_size < 100:
                    raise RuntimeError(f"TTS returned empty/corrupt file (attempt {attempt})")
                return  # success

            except Exception as e:
                last_err = e
                if attempt < max_retries:
                    is_conn_err = "ConnectionReset" in type(e).__name__ or "10054" in str(e)
                    wait = _waits[min(attempt - 1, len(_waits) - 1)] if is_conn_err else attempt * 2
                    print(f"  ⚠️ TTS attempt {attempt} failed ({e}), retrying in {wait}s...")
                    time.sleep(wait)

        raise RuntimeError(f"TTS failed after {max_retries} attempts: {last_err}")

    def _get_voicestudio_client(self):
        client = getattr(self, "_voicestudio_client", None)
        if client is None:
            from content_builder.core.voicestudio_client import VoiceStudioClient
            client = VoiceStudioClient(model=self.model)
            self._voicestudio_client = client
        return client

    def _split_voicestudio_spans(self, text: str, base_lang: str, base_voice: str, zh_voice: str, ja_voice: str) -> list[tuple[str, str, str]]:
        """Split narration text into (voice, lang, chunk_text) tuples without misclassifying Japanese kanji as Chinese."""
        spans: list[tuple[str, str, str]] = []

        def _append(voice: str, lang_code: str, piece: str) -> None:
            # Strip leading orphan punctuation left behind after a [zh:]/[ja:] marker
            # (e.g. "word [zh:寒假]. The first..." -> ". The first..." would otherwise be read as "dot").
            cleaned = piece.strip().lstrip(".,;:!?。，；：！？、 ")
            if not cleaned or not any(
                c.isalpha() or c.isdigit() or "\u3400" <= c <= "\u9fff" or "\u3040" <= c <= "\u30ff"
                for c in cleaned
            ):
                return
            if spans and spans[-1][0] == voice and spans[-1][1] == lang_code:
                joiner = "" if lang_code in {"zh", "ja"} else " "
                spans[-1] = (voice, lang_code, f"{spans[-1][2]}{joiner}{cleaned}")
            else:
                spans.append((voice, lang_code, cleaned))

        def _append_unmarked(piece: str) -> None:
            if not piece:
                return
            if base_lang == "ja":
                # In Japanese learner narrations, kanji is native Japanese; only explicit [zh:] switches to Chinese.
                _append(base_voice, base_lang, piece)
                return
            if base_lang == "zh":
                # In Chinese learner narrations (e.g. MNN), split only unmarked Japanese kana; keep CJK in Chinese.
                for part in _JAPANESE_KANA_RE.split(piece):
                    if not part:
                        continue
                    if _JAPANESE_KANA_RE.fullmatch(part):
                        _append(ja_voice, "ja", part)
                    else:
                        _append(base_voice, base_lang, part)
                return
            # Non-CJK learner languages: split unmarked CJK and Japanese kana safely.
            for part in re.split(r"([\u3400-\u9fff]+|[\u3040-\u30ff\u31f0-\u31ffー]+)", piece):
                if not part:
                    continue
                if re.fullmatch(r"[\u3400-\u9fff]+", part):
                    _append(zh_voice, "zh", part)
                elif re.fullmatch(r"[\u3040-\u30ff\u31f0-\u31ffー]+", part):
                    _append(ja_voice, "ja", part)
                else:
                    _append(base_voice, base_lang, part)

        pos = 0
        for marker in _LANG_MARKER_RE.finditer(text):
            _append_unmarked(text[pos:marker.start()])
            marker_lang = marker.group(1)
            marker_text = marker.group(2).strip()
            if marker_lang == "ja":
                _append(ja_voice, "ja", marker_text)
            else:
                _append(zh_voice, "zh", marker_text)
            pos = marker.end()
        _append_unmarked(text[pos:])
        return spans

    def _synthesize_voicestudio(self, text: str, output_path: Path):
        """Synthesize explanation narration via VoiceStudio (local HTTP or Colab in-process OmniVoice)."""
        from content_builder.core.voicestudio_client import normalize_lang_code, resolve_static_kana_clip

        client = self._get_voicestudio_client()
        base_lang = normalize_lang_code(getattr(self, "_lang", "en")) or "en"

        if _truthy_env("TTS_EXPLANATION_SINGLE_VOICE"):
            clean = _ensure_tts_terminal_punctuation(_smooth_inline_quotes_for_tts(_strip_zh_markers(text)))
            client.synthesize(clean, output_path, voice=self.voice, language=base_lang, model=self.model)
            return

        cleaned = _ensure_tts_terminal_punctuation(_smooth_inline_quotes_for_tts(text))
        mixed_mode = getattr(self, "voicestudio_mixed_mode", "chunk_concat")
        raw_zh_voice = (
            get_env("TTS_VOICESTUDIO_TARGET_ZH_VOICE")
            or get_env("TTS_VOICESTUDIO_ZH_VOICE")
            or get_env("TTS_EXPLANATION_VOICE_ZH")
            or ""
        ).strip()
        if raw_zh_voice.endswith("Neural"):
            raw_zh_voice = ""
        # Use calm, natural everyday Mandarin voice (avoid booming slow-announcer cadence).
        zh_voice = raw_zh_voice or "chilan_narrator_zh"
        raw_ja_voice = (get_env("TTS_VOICESTUDIO_JA_VOICE") or get_env("TTS_EXPLANATION_VOICE_JA") or "").strip()
        if raw_ja_voice.endswith("Neural"):
            raw_ja_voice = ""
        ja_voice = raw_ja_voice or "chilan_narrator_ja"

        spans = self._split_voicestudio_spans(cleaned, base_lang, self.voice, zh_voice, ja_voice)
        if not spans:
            raise RuntimeError("No VoiceStudio narration spans generated")

        base_speed = float(getattr(self, "voicestudio_base_speed", 0.90) or 0.90)
        target_speed_zh = float(getattr(self, "voicestudio_target_speed_zh", 0.90) or 0.90)
        target_speed_ja = float(getattr(self, "voicestudio_target_speed_ja", 0.80) or 0.80)
        chunk_gap_ms = int(getattr(self, "voicestudio_chunk_gap_ms", 280) or 0)

        if mixed_mode == "single_pass" or (len(spans) == 1 and spans[0][0] == self.voice and spans[0][1] == base_lang):
            is_multilingual = len(spans) > 1 or bool(_LANG_MARKER_RE.search(text))
            single_text = _ensure_tts_terminal_punctuation(_smooth_inline_quotes_for_tts(_process_zh_markers(text)))
            client.synthesize(
                single_text,
                output_path,
                voice=self.voice,
                language="auto" if is_multilingual else base_lang,
                speed=base_speed,
                model=self.model,
            )
            return

        tmp_dir = output_path.parent / f"_tmp_vs_{output_path.stem}"
        tmp_dir.mkdir(exist_ok=True)
        segment_files: list[Path] = []
        try:
            for ci, (span_voice, span_lang, span_text) in enumerate(spans):
                chunk_file = tmp_dir / f"chunk_{ci:03d}.wav"
                is_target_span = span_lang != base_lang
                if is_target_span and span_lang == "zh":
                    span_speed = target_speed_zh
                elif is_target_span and span_lang == "ja":
                    span_speed = target_speed_ja
                else:
                    span_speed = base_speed

                if span_lang == "ja" and _SHORT_JA_TEACHING_RE.fullmatch(span_text):
                    static_clip = resolve_static_kana_clip(span_text)
                    if static_clip is not None:
                        if static_clip.suffix.lower() == chunk_file.suffix.lower():
                            shutil.copyfile(static_clip, chunk_file)
                        else:
                            self._concat_audio([static_clip], chunk_file)
                        if chunk_file.exists() and chunk_file.stat().st_size > 100:
                            segment_files.append(chunk_file)
                            continue
                    # Slower articulation for isolated single kana when no static dict clip exists.
                    client.synthesize(
                        span_text,
                        chunk_file,
                        voice=span_voice,
                        language="ja",
                        speed=min(span_speed, 0.78),
                        model=self.model,
                        response_format="wav",
                    )
                else:
                    # Avoid appending an ASCII period to short Chinese/Japanese teaching words
                    # (e.g. "寒假." at 0.72x causes an unnatural mid-word pause).
                    if span_lang in {"zh", "ja"}:
                        synth_text = span_text if len(span_text) <= 4 else (
                            span_text if span_text[-1] in "。！？，；：.!?" else span_text + "。"
                        )
                    else:
                        synth_text = _ensure_tts_terminal_punctuation(span_text)
                    client.synthesize(
                        synth_text,
                        chunk_file,
                        voice=span_voice,
                        language=span_lang,
                        speed=span_speed,
                        model=self.model,
                        response_format="wav",
                    )
                if chunk_file.exists() and chunk_file.stat().st_size > 100:
                    segment_files.append(chunk_file)

            if not segment_files:
                raise RuntimeError("No VoiceStudio audio segments generated")
            if len(segment_files) == 1 and segment_files[0].suffix.lower() == output_path.suffix.lower():
                shutil.copyfile(segment_files[0], output_path)
            elif chunk_gap_ms > 0:
                self._concat_audio_with_gap(segment_files, output_path, gap_ms=chunk_gap_ms)
            else:
                self._concat_audio(segment_files, output_path)
        finally:
            for f in tmp_dir.iterdir():
                try:
                    f.unlink()
                except Exception:
                    pass
            try:
                tmp_dir.rmdir()
            except Exception:
                pass

    def _synthesize_azure(self, text: str, output_path: Path):
        """
        Azure Cognitive Services TTS via REST API.
        If [zh:text] / [ja:text] markers are present, splits the text into chunks and synthesizes
        each with the appropriate voice (learner-language voice vs. language-specific voices),
        then concatenates. If no markers, synthesizes with the learner-language voice only.
        Set TTS_EXPLANATION_SINGLE_VOICE=1 to keep the whole clip in self.voice.
        """
        import requests as _requests

        api_keys = _azure_tts_keys()
        region  = get_env("TTS_AZURE_REGION", default="eastus")
        if not api_keys:
            raise ValueError("TTS_AZURE_KEY/TTS_AZURE_KEYS 未配置，无法使用 Azure TTS。")

        endpoint = f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1"
        request_timeout = _azure_tts_timeout()

        def _request_ssml(ssml: str) -> bytes:
            last_error: RuntimeError | None = None
            for key_index, api_key in enumerate(api_keys, start=1):
                headers = {
                    "Ocp-Apim-Subscription-Key": api_key,
                    "Content-Type": "application/ssml+xml",
                    "X-Microsoft-OutputFormat": "audio-24khz-96kbitrate-mono-mp3",
                }
                resp = _requests.post(endpoint, headers=headers, data=ssml.encode("utf-8"), timeout=request_timeout)
                if resp.ok and len(resp.content) >= 100:
                    return resp.content

                if resp.ok:
                    content_type = resp.headers.get("Content-Type", "")
                    raise RuntimeError(
                        f"Azure returned empty/corrupt audio "
                        f"(bytes={len(resp.content)}, content-type={content_type}, body={resp.text[:200]!r})"
                    )

                last_error = RuntimeError(f"Azure TTS error {resp.status_code}: {resp.text[:500]}")
                retry_with_next_key = resp.status_code in {401, 403, 429} or resp.status_code >= 500
                if retry_with_next_key and key_index < len(api_keys):
                    print(f"  ⚠️ Azure TTS key #{key_index} failed ({resp.status_code}); trying next key.")
                    continue
                raise last_error
            raise last_error or RuntimeError("Azure TTS failed: no key attempted")

        def _call(voice: str, content: str) -> bytes:
            lang_code = "-".join(voice.split("-")[:2]) if "-" in voice else "en-US"
            import xml.sax.saxutils as _sx
            content = _smooth_inline_quotes_for_tts(content)
            content = _ensure_tts_terminal_punctuation(content)
            ssml = (
                f'<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
                f'xml:lang="{lang_code}">'
                f'<voice name="{voice}">{_sx.escape(content)}</voice>'
                f'</speak>'
            )
            return _request_ssml(ssml)

        def _call_mixed_ssml(content: str, default_voice: str, zh_voice_name: str, ja_voice_name: str) -> bytes:
            import xml.sax.saxutils as _sx

            def _voice_lang(voice: str) -> str:
                return "-".join(voice.split("-")[:2]) if "-" in voice else "en-US"

            spans: list[tuple[str, str]] = []

            def _append(voice: str, piece: str) -> None:
                if not piece:
                    return
                if spans and spans[-1][0] == voice:
                    spans[-1] = (voice, spans[-1][1] + piece)
                else:
                    spans.append((voice, piece))

            def _append_unmarked(piece: str) -> None:
                for part in _JAPANESE_KANA_RE.split(piece):
                    if not part:
                        continue
                    if _JAPANESE_KANA_RE.fullmatch(part):
                        _append(ja_voice_name, part)
                    else:
                        _append(default_voice, part)

            pos = 0
            for marker in _LANG_MARKER_RE.finditer(content):
                _append_unmarked(content[pos:marker.start()])
                marker_lang = marker.group(1)
                marker_text = marker.group(2).strip()
                _append(ja_voice_name if marker_lang == "ja" else zh_voice_name, marker_text)
                pos = marker.end()
            _append_unmarked(content[pos:])

            spans = [(voice, text) for voice, text in spans if text and text.strip()]
            if not spans:
                raise RuntimeError("No mixed SSML spans generated")

            primary_lang = _voice_lang(default_voice)
            def _voice_span(voice: str, piece: str) -> str:
                escaped_voice = _sx.escape(voice)
                if voice == ja_voice_name and _SHORT_JA_TEACHING_RE.fullmatch(piece.strip()):
                    short_piece = piece.strip()
                    escaped_piece = _sx.escape(f"{short_piece}ー")
                    return (
                        f'<voice name="{escaped_voice}">'
                        f'<break time="110ms"/>'
                        f'<prosody rate="-34%" volume="x-loud">{escaped_piece}</prosody>'
                        f'<break time="110ms"/>'
                        f'</voice>'
                    )
                escaped_piece = _sx.escape(piece)
                return f'<voice name="{escaped_voice}">{escaped_piece}</voice>'

            body = "".join(_voice_span(voice, piece) for voice, piece in spans)
            ssml = (
                f'<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
                f'xml:lang="{primary_lang}">{body}</speak>'
            )
            return _request_ssml(ssml)

        if _truthy_env("TTS_EXPLANATION_SINGLE_VOICE"):
            output_path.write_bytes(_call(self.voice, _strip_zh_markers(text)))
            return

        text = _smooth_inline_quotes_for_tts(text)
        text = _ensure_tts_terminal_punctuation(text)
        has_lang_marker = bool(_LANG_MARKER_RE.search(text))
        has_cjk = bool(re.search(r'[\u3400-\u9fff]', text))
        has_japanese = bool(re.search(r'[\u3040-\u30ff\u31f0-\u31ff]', text))
        if not has_lang_marker and not has_cjk and not has_japanese:
            output_path.write_bytes(_call(self.voice, text))
            return

        zh_voice = (
            get_env("TTS_AZURE_ZH_VOICE")
            or get_env("TTS_EXPLANATION_VOICE_ZH")
            or get_env("TTS_CHINESE_VOICE", default="zh-CN-XiaoxiaoNeural")
        )
        ja_voice = (
            get_env("TTS_AZURE_JA_VOICE")
            or get_env("TTS_EXPLANATION_VOICE_JA")
            or get_env("TTS_JAPANESE_VOICE", default="ja-JP-KeitaNeural")
        )
        if _truthy_env("TTS_AZURE_MIXED_SINGLE_SSML") or not get_env("TTS_AZURE_MIXED_SINGLE_SSML", default="").strip():
            try:
                output_path.write_bytes(_call_mixed_ssml(text, self.voice, zh_voice, ja_voice))
                return
            except Exception as exc:
                if "429" in str(exc) or "Throttled" in str(exc) or "RESOURCE_EXHAUSTED" in str(exc):
                    raise
                print(f"  ⚠️ Azure mixed single-SSML failed ({exc}); falling back to chunk concat.")

        chunks = re.split(r'(\[(?:zh|ja):[^\]]+\]|[\u3400-\u9fff]+|[\u3040-\u30ff\u31f0-\u31ffー]+)', text)

        tmp_dir = output_path.parent / f"_tmp_azure_{output_path.stem}"
        tmp_dir.mkdir(exist_ok=True)
        segment_files = []
        try:
            for ci, chunk in enumerate(chunks):
                m = re.match(r'\[(zh|ja):([^\]]+)\]', chunk)
                if m:
                    content = m.group(2).strip()
                    voice = ja_voice if m.group(1) == "ja" else zh_voice
                elif re.fullmatch(r'[\u3400-\u9fff]+', chunk.strip()):
                    content, voice = chunk.strip(), zh_voice
                elif re.fullmatch(r'[\u3040-\u30ff\u31f0-\u31ffー]+', chunk.strip()):
                    content, voice = chunk.strip(), ja_voice
                else:
                    content = chunk.strip()
                    if not content or not any(c.isalpha() or '一' <= c <= '鿿' or '\u3040' <= c <= '\u30ff' for c in content):
                        continue
                    voice = self.voice
                chunk_file = tmp_dir / f"chunk_{ci:03d}.mp3"
                chunk_file.write_bytes(_call(voice, content))
                if chunk_file.stat().st_size > 100:
                    segment_files.append(chunk_file)

            if not segment_files:
                raise RuntimeError("No audio segments generated")
            if len(segment_files) == 1:
                import shutil
                shutil.copy(str(segment_files[0]), str(output_path))
            else:
                self._concat_audio(segment_files, output_path)
        finally:
            for f in tmp_dir.iterdir():
                try: f.unlink()
                except Exception: pass
            try: tmp_dir.rmdir()
            except Exception: pass

    def _synthesize_ali(self, text: str, output_path: Path):
        import requests as _requests
        api_key = get_env("LLM_ALI_API_KEY")
        if not api_key:
            raise ValueError("LLM_ALI_API_KEY 未配置，无法使用 CosyVoice TTS。")
        lang = getattr(self, "_lang", "en")
        lang_voice_key = f"TTS_EXPLANATION_VOICE_{lang.upper()}"
        voice = get_env(lang_voice_key, default=None) or self.voice
        # CosyVoice clips the last word when the sentence lacks a terminal punctuation mark.
        if text and text[-1] not in '.!?,。！？，':
            text = text + '.'
        resp = _requests.post(
            self._ALI_ENDPOINT,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": self.model,
                "input": {
                    "text": text,
                    "voice": voice,
                    "format": "mp3",
                    "sample_rate": 24000,
                    "language_hints": [lang],
                },
            },
            timeout=60,
        )
        if not resp.ok:
            print(f"  ❌ CosyVoice API error {resp.status_code}: {resp.text[:500]}")
        resp.raise_for_status()
        data = resp.json()
        audio_url = (data.get("output") or {}).get("audio", {}).get("url", "")
        if not audio_url:
            raise RuntimeError(f"CosyVoice 未返回音频 URL，响应: {data}")
        audio_resp = _requests.get(audio_url, timeout=30)
        audio_resp.raise_for_status()
        output_path.write_bytes(audio_resp.content)

    def _synthesize_edge(self, text: str, output_path: Path):
        if os.name == "nt":
            asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

        if '[zh:' not in text:
            async def _simple():
                import edge_tts
                communicate = edge_tts.Communicate(text, self.voice, rate=self.rate)
                await asyncio.wait_for(communicate.save(str(output_path)), timeout=30)
            asyncio.run(_simple())
            return

        # Mixed content: split on [zh:...] markers, synthesize each chunk with the
        # appropriate voice (learner-language voice vs. Chinese voice), then concatenate.
        zh_voice = get_env("TTS_CHINESE_VOICE", default="zh-CN-XiaoxiaoNeural")
        zh_rate  = get_env("TTS_CHINESE_RATE",  default="-15%")
        chunks = re.split(r'(\[zh:[^\]]+\])', text)

        tmp_dir = output_path.parent / f"_tmp_edge_{output_path.stem}"
        tmp_dir.mkdir(exist_ok=True)
        segment_files = []

        async def _synthesize_chunks():
            import edge_tts
            for ci, chunk in enumerate(chunks):
                m = re.match(r'\[zh:([^\]]+)\]', chunk)
                if m:
                    content, voice, rate = m.group(1).strip(), zh_voice, zh_rate
                else:
                    content = chunk.strip()
                    if not content or not any(c.isalpha() or '一' <= c <= '鿿' for c in content):
                        continue
                    voice, rate = self.voice, self.rate
                chunk_file = tmp_dir / f"chunk_{ci:03d}.mp3"
                communicate = edge_tts.Communicate(content, voice, rate=rate)
                await asyncio.wait_for(communicate.save(str(chunk_file)), timeout=30)
                if chunk_file.exists() and chunk_file.stat().st_size > 100:
                    segment_files.append(chunk_file)

        try:
            asyncio.run(_synthesize_chunks())
            if not segment_files:
                raise RuntimeError("No audio segments generated")
            if len(segment_files) == 1:
                import shutil
                shutil.copy(str(segment_files[0]), str(output_path))
            else:
                self._concat_audio(segment_files, output_path)
        finally:
            for f in tmp_dir.iterdir():
                try:
                    f.unlink()
                except Exception:
                    pass
            try:
                tmp_dir.rmdir()
            except Exception:
                pass

    def _synthesize_siliconflow(self, text: str, output_path: Path):
        from openai import OpenAI
        api_key = get_env("LLM_SILICONFLOW_API_KEY")
        if not api_key:
            raise ValueError("LLM_SILICONFLOW_API_KEY 未配置，无法使用硅基流动 TTS。")
        client = OpenAI(
            api_key=api_key,
            base_url="https://api.siliconflow.cn/v1",
        )
        response = client.audio.speech.create(
            model=self.model,
            voice=self.voice,
            input=text,
            response_format="mp3",
        )
        output_path.write_bytes(response.content)

    def _synthesize_openai(self, text: str, output_path: Path):
        from openai import OpenAI
        api_key = get_env("LLM_OPENAI_API_KEY") or get_env("OPENAI_API_KEY")
        if not api_key:
            raise ValueError("LLM_OPENAI_API_KEY 未配置，无法使用 OpenAI TTS。")
        client = OpenAI(api_key=api_key, timeout=60.0)
        response = client.audio.speech.create(
            model=self.model,
            voice=self.voice,
            input=text,
            response_format="mp3",
        )
        output_path.write_bytes(response.content)

    # ── ffmpeg / ffprobe helpers ──────────────────────────────────────────────

    def _get_audio_duration(self, audio_file: Path) -> float:
        """Return the duration of an audio file in seconds using ffprobe.
        Returns 0.0 if the file is missing, empty, or unreadable."""
        try:
            if not audio_file.exists() or audio_file.stat().st_size < 100:
                return 0.0
            result = subprocess.run(
                [
                    "ffprobe", "-v", "quiet",
                    "-show_entries", "format=duration",
                    "-of", "default=noprint_wrappers=1:nokey=1",
                    str(audio_file),
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            return float(result.stdout.strip())
        except (subprocess.CalledProcessError, ValueError, OSError):
            return 0.0

    def _pad_to_duration(self, input_file: Path, output_file: Path, duration: float):
        """Extend with silence to reach target duration; trim if TTS ran longer.

        Outputs lossless 24 kHz mono PCM WAV for `.wav` intermediates and
        delivery-compliant MP3 for `.mp3` targets.
        """
        codec_args = ffmpeg_wav_args(sample_rate=24000, channels=1) if output_file.suffix.lower() == ".wav" else ffmpeg_mp3_args(sample_rate=24000, channels=1)
        subprocess.run(
            [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(input_file),
                "-af", f"apad=pad_dur={duration}",
                "-t", str(duration),
                *codec_args,
                str(output_file),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def _generate_silence(self, output_file: Path, duration: float):
        codec_args = ffmpeg_wav_args(sample_rate=24000, channels=1) if output_file.suffix.lower() == ".wav" else ffmpeg_mp3_args(sample_rate=24000, channels=1)
        subprocess.run(
            [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
                "-t", str(duration),
                *codec_args,
                str(output_file),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def _resolve_target_cache_dir(self, output_dir: Path, sentence_cache: Path, target_lang: str) -> Path:
        """Share synthesized target-language clips across all learner languages and lessons."""
        parts = output_dir.resolve().parts
        if "artifacts" in parts:
            idx = len(parts) - 1 - parts[::-1].index("artifacts")
            shared = Path(*parts[: idx + 1]) / "tts_target_cache" / target_lang
            shared.mkdir(parents=True, exist_ok=True)
            return shared
        return sentence_cache

    @staticmethod
    def _is_likely_drone_wav(
        audio_file: Path,
        *,
        min_duration_s: float = 0.8,
        max_zcr: float = 0.025,
        min_rms_db: float = -28.0,
        high_zcr: float = 0.27,
        high_zcr_max_rms_db: float = -21.0,
    ) -> tuple[bool, dict]:
        """Detect VoiceStudio/OmniVoice failure artifacts: low-freq drone OR high-freq crackling static."""
        if audio_file.suffix.lower() != ".wav" or not audio_file.is_file():
            return False, {}
        try:
            import math
            import struct
            import wave

            with wave.open(str(audio_file), "rb") as w:
                sr = w.getframerate()
                sw = w.getsampwidth()
                ch = w.getnchannels()
                n = w.getnframes()
                raw = w.readframes(n)
            if sr <= 0 or sw != 2 or ch < 1 or n <= 0:
                return False, {}
            dur = n / sr
            if dur < min_duration_s:
                return False, {"dur": round(dur, 2)}
            samples = struct.unpack("<" + "h" * (len(raw) // 2), raw)
            if ch > 1:
                samples = samples[::ch]
            if len(samples) < 2:
                return False, {}
            rms = math.sqrt(sum(s * s for s in samples) / len(samples)) / 32768.0
            rms_db = 20.0 * math.log10(max(rms, 1e-6))
            zcr = sum(1 for a, b in zip(samples, samples[1:]) if (a >= 0) != (b >= 0)) / (len(samples) - 1)
            is_drone = rms_db > min_rms_db and zcr < max_zcr
            is_static = zcr >= high_zcr and rms_db <= high_zcr_max_rms_db
            suspect = is_drone or is_static
            info = {"dur": round(dur, 2), "rms_db": round(rms_db, 1), "zcr": round(zcr, 4)}
            if is_drone:
                info["artifact"] = "low_freq_drone"
            elif is_static:
                info["artifact"] = "high_freq_static"
            return suspect, info
        except (OSError, ValueError, EOFError):
            return False, {}

    def _synthesize_single_beat(
        self,
        *,
        beat: dict,
        base_lang: str,
        output_path: Path,
        max_retries: int = 5,
        seed_offset: int = 0,
    ) -> None:
        """Synthesize one typed beat with explicit voice and speed routing."""
        kind = str(beat.get("kind") or "explain").strip().lower()
        text = str(beat.get("text") or "").strip()
        if self.provider != "voicestudio":
            # Non-VoiceStudio providers keep existing fallback handling.
            tts_text = f"[{beat.get('lang', 'zh')}:{text}]" if kind == "target" else text
            if self.provider not in ("edge", "azure"):
                tts_text = _process_zh_markers(tts_text)
            self._synthesize(tts_text, output_path, max_retries=max_retries)
            return

        from content_builder.core.voicestudio_client import normalize_lang_code, resolve_static_kana_clip
        client = self._get_voicestudio_client()
        norm_base = normalize_lang_code(base_lang) or "en"
        base_speed = float(getattr(self, "voicestudio_base_speed", 0.90) or 0.90)
        target_speed_zh = float(getattr(self, "voicestudio_target_speed_zh", 0.90) or 0.90)
        target_speed_ja = float(getattr(self, "voicestudio_target_speed_ja", 0.80) or 0.80)

        if kind == "target":
            span_lang = normalize_lang_code(str(beat.get("lang") or "zh")) or "zh"
            rate = str(beat.get("rate") or "slow").strip().lower()
            if span_lang == "ja":
                raw_ja_voice = (get_env("TTS_VOICESTUDIO_JA_VOICE") or get_env("TTS_EXPLANATION_VOICE_JA") or "").strip()
                if raw_ja_voice.endswith("Neural"):
                    raw_ja_voice = ""
                voice = raw_ja_voice or "chilan_narrator_ja"
                speed = target_speed_ja if rate == "slow" else min(1.0, round(target_speed_ja + 0.14, 2))
                if _SHORT_JA_TEACHING_RE.fullmatch(text):
                    static_clip = resolve_static_kana_clip(text)
                    if static_clip is not None:
                        if static_clip.suffix.lower() == ".mp3":
                            shutil.copyfile(static_clip, output_path)
                        else:
                            self._concat_audio([static_clip], output_path)
                        if output_path.exists() and output_path.stat().st_size > 100:
                            return
            else:
                raw_zh_voice = (
                    get_env("TTS_VOICESTUDIO_TARGET_ZH_VOICE")
                    or get_env("TTS_VOICESTUDIO_ZH_VOICE")
                    or get_env("TTS_EXPLANATION_VOICE_ZH")
                    or ""
                ).strip()
                if raw_zh_voice.endswith("Neural"):
                    raw_zh_voice = ""
                voice = raw_zh_voice or "chilan_narrator_zh"
                # Natural calm pace: slightly unhurried for slow model reading, everyday speed for normal.
                speed = min(target_speed_zh, 0.88) if rate == "slow" else min(1.0, max(0.92, round(target_speed_zh + 0.06, 2)))
            synth_text = text if len(text) <= 4 else (text if text[-1] in "。！？，；：.!?" else text + "。")
            self._call_voicestudio_with_retry(
                client, synth_text, output_path, voice=voice, language=span_lang, speed=speed, model=self.model, max_retries=max_retries, seed_offset=seed_offset
            )
        else:
            synth_text = _ensure_tts_terminal_punctuation(_smooth_inline_quotes_for_tts(text))
            self._call_voicestudio_with_retry(
                client, synth_text, output_path, voice=self.voice, language=norm_base, speed=base_speed, model=self.model, max_retries=max_retries, seed_offset=seed_offset
            )

    def _call_voicestudio_with_retry(self, client, text: str, output_path: Path, *, voice: str, language: str, speed: float, model: str, max_retries: int = 5, seed_offset: int = 0) -> None:
        """Retry transient HTTP/connection resets (e.g. WinError 10054) during long VoiceStudio batches."""
        waits = [3, 8, 15, 30]
        last_err = None
        response_format = "wav" if output_path.suffix.lower() == ".wav" else "mp3"
        seed = None
        if seed_offset:
            spec = client.registry.resolve(voice, language=language) if hasattr(client, "registry") else None
            base_seed = spec.seed if (spec is not None and spec.seed is not None) else 42
            seed = base_seed + int(seed_offset)
        for attempt in range(1, max_retries + 1):
            try:
                synth_kwargs = {
                    "voice": voice,
                    "language": language,
                    "speed": speed,
                    "model": model,
                    "response_format": response_format,
                }
                if seed is not None:
                    synth_kwargs["seed"] = seed
                client.synthesize(
                    text,
                    output_path,
                    **synth_kwargs,
                )
                if not output_path.exists() or output_path.stat().st_size < 100:
                    raise RuntimeError(f"VoiceStudio returned empty/corrupt file (attempt {attempt})")
                return
            except Exception as exc:
                last_err = exc
                if attempt < max_retries:
                    is_conn = "ConnectionReset" in type(exc).__name__ or "10054" in str(exc) or "Connection" in type(exc).__name__
                    wait = waits[min(attempt - 1, len(waits) - 1)] if is_conn else attempt * 2
                    print(f"  ⚠️ VoiceStudio beat attempt {attempt} failed ({exc}), retrying in {wait}s...")
                    time.sleep(wait)
        raise RuntimeError(f"VoiceStudio beat failed after {max_retries} attempts: {last_err}")

    def _render_segment_beats(
        self,
        *,
        seg_id,
        beats: list[dict],
        lang: str,
        tmp_dir: Path,
        sentence_cache: Path,
        output_dir: Path,
        tts_recipe: str,
        voice_recipe: dict,
        requested_audio: bool,
    ) -> tuple[list[float], list[Path], list[str], list[int], float, bool]:
        from content_builder.core.narration_beats import DEFAULT_PAUSE_AFTER_MS, beat_display_text, normalize_beats

        normalized = normalize_beats(beats, default_target_lang="zh")
        timings: list[float] = []
        sentence_files: list[Path] = []
        beat_texts: list[str] = []
        beat_gaps_ms: list[int] = []
        cumulative = 0.0
        pending_gap_ms: int | None = None

        for bi, beat in enumerate(normalized):
            text = str(beat.get("text") or "").strip()
            if not text or not any(c.isalpha() or c.isdigit() or "\u3400" <= c <= "\u9fff" or "\u3040" <= c <= "\u30ff" for c in text):
                continue
            kind = str(beat.get("kind") or "explain")
            beat_lang = str(beat.get("lang") or "zh") if kind == "target" else lang
            beat_rate = str(beat.get("rate") or "slow") if kind == "target" else "base"
            pause_ms = int(beat.get("pause_after_ms", DEFAULT_PAUSE_AFTER_MS.get(kind, 260)))

            if pending_gap_ms is not None:
                beat_gaps_ms.append(max(0, pending_gap_ms))
                cumulative += max(0, pending_gap_ms) / 1000.0

            # Target beats share cache across all learner languages & lessons.
            if kind == "target" and self.provider == "voicestudio":
                cache_dir = self._resolve_target_cache_dir(output_dir, sentence_cache, beat_lang)
                if beat_lang == "ja":
                    target_voice_key = (get_env("TTS_VOICESTUDIO_JA_VOICE") or get_env("TTS_EXPLANATION_VOICE_JA") or "chilan_narrator_ja").strip()
                else:
                    target_voice_key = (
                        get_env("TTS_VOICESTUDIO_TARGET_ZH_VOICE")
                        or get_env("TTS_VOICESTUDIO_ZH_VOICE")
                        or get_env("TTS_EXPLANATION_VOICE_ZH")
                        or "chilan_narrator_zh"
                    ).strip()
                cache_key_payload = {
                    "kind": "target",
                    "voice": target_voice_key,
                    "lang": beat_lang,
                    "rate": beat_rate,
                    "text": text,
                    "model": getattr(self, "model", None),
                    "target_speed_zh": getattr(self, "voicestudio_target_speed_zh", 0.90),
                    "target_speed_ja": getattr(self, "voicestudio_target_speed_ja", 0.80),
                    "voicestudio": self._get_voicestudio_client().recipe_metadata(),
                }
            else:
                cache_dir = sentence_cache
                cache_key_payload = {
                    "kind": kind,
                    "recipe": tts_recipe,
                    "voice": voice_recipe,
                    "text": text,
                }
            cache_stem = fingerprint(cache_key_payload)
            cache_wav = cache_dir / f"{cache_stem}.wav"
            cache_mp3 = cache_dir / f"{cache_stem}.mp3"
            if self.provider == "voicestudio":
                if cache_wav.is_file() and self._get_audio_duration(cache_wav) > 0:
                    cache_file = cache_wav
                    cache_hit = True
                    sent_file = tmp_dir / f"beat_{seg_id:03d}_{bi:02d}.wav"
                elif cache_mp3.is_file() and self._get_audio_duration(cache_mp3) > 0:
                    cache_file = cache_mp3
                    cache_hit = True
                    sent_file = tmp_dir / f"beat_{seg_id:03d}_{bi:02d}.mp3"
                else:
                    cache_file = cache_wav
                    cache_hit = False
                    sent_file = tmp_dir / f"beat_{seg_id:03d}_{bi:02d}.wav"
            else:
                cache_file = cache_mp3
                cache_hit = cache_file.is_file() and self._get_audio_duration(cache_file) > 0
                sent_file = tmp_dir / f"beat_{seg_id:03d}_{bi:02d}.mp3"

            if cache_hit:
                shutil.copyfile(cache_file, sent_file)
                if self.provider == "voicestudio":
                    suspect, stats = self._is_likely_drone_wav(sent_file)
                    if suspect:
                        print(f"  ⚠️ 检测到缓存音频疑似冷启动杂音/低频嗡鸣 ({stats})，跳过缓存并重合成 segment {seg_id} beat {bi}")
                        cache_hit = False

            if not cache_hit:
                if requested_audio and self.provider != "voicestudio":
                    time.sleep(0.5 if bi > 0 else 1.5)
                requested_audio = True
                max_quality_attempts = 4 if self.provider == "voicestudio" else 1
                for q_attempt in range(1, max_quality_attempts + 1):
                    seed_offset = (q_attempt - 1) * 17
                    self._synthesize_single_beat(beat=beat, base_lang=lang, output_path=sent_file, seed_offset=seed_offset)
                    if self.provider != "voicestudio":
                        break
                    suspect, stats = self._is_likely_drone_wav(sent_file)
                    if not suspect:
                        if q_attempt > 1:
                            print(f"  ✅ 更换 seed (+{seed_offset}) 后合成恢复正常 ({stats})")
                        break
                    print(f"  ⚠️ VoiceStudio 合成音频疑似杂音/低频嗡鸣 ({stats})，更换 seed (+{q_attempt * 17}) 重试 ({q_attempt}/{max_quality_attempts})...")
                    if q_attempt < max_quality_attempts:
                        time.sleep(0.5)
                else:
                    raise RuntimeError(f"VoiceStudio beat at segment {seg_id}, beat {bi} still sounded like drone/noise after {max_quality_attempts} attempts")

            sent_dur = self._get_audio_duration(sent_file)
            if sent_dur <= 0:
                raise ValueError(f"Unreadable beat audio at segment {seg_id}, beat {bi}")
            if not cache_hit:
                cache_tmp = cache_file.with_suffix(f".tmp{cache_file.suffix}")
                shutil.copyfile(sent_file, cache_tmp)
                cache_tmp.replace(cache_file)

            timings.append(round(cumulative, 3))
            beat_texts.append(beat_display_text(beat))
            sentence_files.append(sent_file)
            cumulative += sent_dur
            pending_gap_ms = max(0, pause_ms)

        return timings, sentence_files, beat_texts, beat_gaps_ms, cumulative, requested_audio

    def _measure_mean_volume_db(self, audio_file: Path) -> float | None:
        """Measure clip mean RMS volume in dB via ffmpeg volumedetect (reliable even on <1s words)."""
        try:
            proc = subprocess.run(
                ["ffmpeg", "-hide_banner", "-i", str(audio_file), "-af", "volumedetect", "-f", "null", "-"],
                capture_output=True,
                text=True,
                timeout=15,
            )
            for line in proc.stderr.splitlines():
                if "mean_volume:" in line:
                    raw = line.split("mean_volume:", 1)[1].replace("dB", "").strip()
                    val = float(raw)
                    if -60.0 < val < 0.0:
                        return val
        except (subprocess.SubprocessError, ValueError, OSError):
            pass
        return None

    def _concat_audio_with_gaps(self, audio_files: list[Path], output_file: Path, *, gaps_ms: list[int], target_mean_db: float = -20.0):
        """Concatenate audio clips with per-boundary semantic pauses, loudness matching, and gentle edge fades."""
        codec_args = ffmpeg_wav_args(sample_rate=24000, channels=1) if output_file.suffix.lower() == ".wav" else ffmpeg_mp3_args(sample_rate=24000, channels=1)
        if len(audio_files) <= 1:
            if audio_files:
                if audio_files[0].suffix.lower() == output_file.suffix.lower():
                    shutil.copyfile(audio_files[0], output_file)
                else:
                    self._concat_audio(audio_files, output_file)
            return
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
        filter_parts: list[str] = []
        concat_inputs: list[str] = []
        in_idx = 0
        for i, af in enumerate(audio_files):
            cmd.extend(["-i", str(af)])
            dur = self._get_audio_duration(af)
            mean_db = self._measure_mean_volume_db(af)
            gain_filter = ""
            if mean_db is not None:
                gain_db = max(-12.0, min(8.0, round(target_mean_db - mean_db, 2)))
                if abs(gain_db) >= 0.4:
                    gain_filter = f"volume={gain_db:+.2f}dB,alimiter=limit=0.84:level=disabled,"
            if dur > 0.06:
                fade_out_start = max(0.0, dur - 0.015)
                filter_parts.append(
                    f"[{in_idx}:a]aresample=24000,aformat=channel_layouts=mono,{gain_filter}"
                    f"afade=t=in:st=0:d=0.012,afade=t=out:st={fade_out_start:.3f}:d=0.015[a{i}];"
                )
                concat_inputs.append(f"[a{i}]")
            else:
                filter_parts.append(
                    f"[{in_idx}:a]aresample=24000,aformat=channel_layouts=mono,{gain_filter.rstrip(',') or 'anull'}[a{i}];"
                )
                concat_inputs.append(f"[a{i}]")
            in_idx += 1
            if i < len(audio_files) - 1:
                gap = gaps_ms[i] if i < len(gaps_ms) else 280
                if gap > 0:
                    cmd.extend(["-f", "lavfi", "-t", f"{gap / 1000.0:.3f}", "-i", "anullsrc=r=24000:cl=mono"])
                    concat_inputs.append(f"[{in_idx}:a]")
                    in_idx += 1
        filter_complex = "".join(filter_parts) + "".join(concat_inputs) + f"concat=n={len(concat_inputs)}:v=0:a=1[aout]"
        cmd.extend([
            "-filter_complex", filter_complex,
            "-map", "[aout]",
            *codec_args,
            str(output_file),
        ])
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _concat_audio_with_gap(self, audio_files: list[Path], output_file: Path, *, gap_ms: int = 280):
        """Concatenate chunk files with a clean short silence gap between language switches."""
        if len(audio_files) <= 1 or gap_ms <= 0:
            self._concat_audio(audio_files, output_file)
            return
        codec_args = ffmpeg_wav_args(sample_rate=24000, channels=1) if output_file.suffix.lower() == ".wav" else ffmpeg_mp3_args(sample_rate=24000, channels=1)
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
        parts: list[str] = []
        idx = 0
        for i, af in enumerate(audio_files):
            cmd.extend(["-i", str(af)])
            parts.append(f"[{idx}:a]")
            idx += 1
            if i < len(audio_files) - 1:
                cmd.extend(["-f", "lavfi", "-t", f"{gap_ms / 1000.0:.3f}", "-i", "anullsrc=r=24000:cl=mono"])
                parts.append(f"[{idx}:a]")
                idx += 1
        cmd.extend([
            "-filter_complex", "".join(parts) + f"concat=n={len(parts)}:v=0:a=1[aout]",
            "-map", "[aout]",
            *codec_args,
            str(output_file),
        ])
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _concat_audio(self, audio_files: list, output_file: Path):
        codec_args = ffmpeg_wav_args(sample_rate=24000, channels=1) if output_file.suffix.lower() == ".wav" else ffmpeg_mp3_args(sample_rate=24000, channels=1)
        concat_list = output_file.with_suffix(".concat.txt")
        try:
            with open(concat_list, "w", encoding="utf-8") as f:
                for af in audio_files:
                    f.write(f"file '{str(af).replace(chr(92), '/')}'\n")
            subprocess.run(
                [
                    "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "concat", "-safe", "0",
                    "-i", str(concat_list),
                    *codec_args,
                    str(output_file),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        finally:
            try:
                concat_list.unlink()
            except Exception:
                pass
