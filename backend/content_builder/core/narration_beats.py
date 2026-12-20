"""Structured beat-based narration primitives for VoiceStudio / OmniVoice.

Each teaching slide's narration is represented as an ordered list of atomic
speech beats instead of a single inline-tagged paragraph:

    [
        {"kind": "explain", "text": "Before asking someone's name...", "pause_after_ms": 260},
        {"kind": "target",  "lang": "zh", "text": "请问，你贵姓？", "rate": "slow", "pause_after_ms": 380},
        {"kind": "prompt",  "text": "Try saying it aloud once.", "pause_after_ms": 650},
    ]

Keeping every learner-language clause (`explain` / `prompt`) and target-language
utterance (`target`) in separate beats eliminates mid-clause code-switching,
prevents forced terminal periods inside broken fragments during VoiceStudio
`chunk_concat`, enables cross-language / cross-lesson caching of `target` clips,
and lets localization translate only `explain` / `prompt` beats cleanly.
"""
from __future__ import annotations

import re

VALID_BEAT_KINDS = ("explain", "target", "prompt")
VALID_TARGET_RATES = ("slow", "normal")

DEFAULT_PAUSE_AFTER_MS = {
    "explain": 260,
    "target": 360,
    "prompt": 650,
}

# Language-neutral / script-level detectors
_HANZI_RE = re.compile(r"[\u3400-\u9fff]")
_KANA_RE = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff]")
# Tone-marked pinyin vowels (excluding standard ASCII/French/German accented letters where unambiguous)
_PINYIN_TONE_RE = re.compile(r"[āǎēéěèīǐōǒūǔǖǘǚǜĀǍĒĚĪǏŌǑŪǓǕǗǙǛ]")
_PINYIN_UNIQUE_RE = re.compile(r"[āǎēěīǐōǒūǔǖǘǚǜĀǍĒĚĪǏŌǑŪǓǕǗǙǛ]")
_PAREN_RE = re.compile(r"[()（）]")
_EM_DASH_RE = re.compile(r"—|–|--")
_ELLIPSIS_RE = re.compile(r"\.{3,}|…")
_INLINE_TAG_RE = re.compile(r"\[(zh|ja):([^\]]+)\]")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?。！？])\s+")

_BANNED_PHRASES_EN = (
    "let's look at",
    "let's break it down",
    "great job! let's",
    "great work! let's",
    "very common and polite",
    "key phrase for",
    "we begin with",
    "now, let's focus on",
    "our final grammar point",
    "this is a very useful",
    "this is a very common",
)

# Typical target durations (seconds) by segment_type under the "thorough_classroom" profile
THOROUGH_DURATION_TARGETS = {
    "line_walkthrough": (18.0, 32.0),
    "vocabulary_focus": (18.0, 32.0),
    "usage_focus": (20.0, 34.0),
    "grammar_focus": (22.0, 36.0),
    "recap": (16.0, 28.0),
}


def _clamp_pause_ms(value, default: int) -> int:
    try:
        parsed = int(round(float(value)))
    except (TypeError, ValueError):
        return default
    return max(0, min(parsed, 1500))


def _clean_text(value) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def normalize_beats(
    raw_beats: object,
    *,
    default_target_lang: str = "zh",
) -> list[dict]:
    """Validate and normalize a raw list of beat dicts into canonical form."""
    if not isinstance(raw_beats, list):
        return []
    normalized: list[dict] = []
    for raw in raw_beats:
        if not isinstance(raw, dict):
            continue
        kind = str(raw.get("kind") or "explain").strip().lower()
        if kind not in VALID_BEAT_KINDS:
            kind = "explain"
        text = _clean_text(raw.get("text"))
        if not text:
            continue
        pause_default = DEFAULT_PAUSE_AFTER_MS[kind]
        beat: dict = {
            "kind": kind,
            "text": text,
            "pause_after_ms": _clamp_pause_ms(raw.get("pause_after_ms"), pause_default),
        }
        if kind == "target":
            lang = str(raw.get("lang") or default_target_lang).strip().lower() or default_target_lang
            rate = str(raw.get("rate") or "slow").strip().lower()
            if rate not in VALID_TARGET_RATES:
                rate = "slow"
            # Strip accidental [zh:...] wrapper inside an already-typed target beat.
            match = _INLINE_TAG_RE.fullmatch(text)
            if match:
                lang = match.group(1)
                text = _clean_text(match.group(2))
                beat["text"] = text
            beat["lang"] = lang
            beat["rate"] = rate
        else:
            # Remove accidental surrounding inline markers from explain/prompt if empty
            if not text:
                continue
        if isinstance(raw.get("display_text"), str) and raw["display_text"].strip():
            beat["display_text"] = _clean_text(raw["display_text"])
        normalized.append(beat)
    return normalized


def extract_beats(segment: dict) -> list[dict]:
    """Read narration beats from a segment regardless of nesting location."""
    if not isinstance(segment, dict):
        return []
    if isinstance(segment.get("narration_beats"), list) and segment["narration_beats"]:
        return segment["narration_beats"]
    track = segment.get("narration_track")
    if isinstance(track, dict) and isinstance(track.get("beats"), list) and track["beats"]:
        return track["beats"]
    narration = segment.get("narration")
    if isinstance(narration, dict) and isinstance(narration.get("beats"), list) and narration["beats"]:
        return narration["beats"]
    return []


def compile_beats_to_subtitle(
    beats: list[dict],
    *,
    target_lang: str = "zh",
    tagged: bool = True,
) -> str:
    """Compile typed beats into a single backward-compatible subtitle string.

    When `tagged=True`, target beats are wrapped with `[zh:...]` / `[ja:...]` so
    legacy checks and fallback TTS paths stay compatible. When `tagged=False`,
    clean display text is emitted without markup tags.
    """
    parts: list[str] = []
    for beat in beats or []:
        if not isinstance(beat, dict):
            continue
        text = _clean_text(beat.get("text"))
        if not text:
            continue
        if beat.get("kind") == "target":
            lang = str(beat.get("lang") or target_lang).strip().lower() or target_lang
            if tagged:
                parts.append(f"[{lang}:{text}]")
            else:
                parts.append(_clean_text(beat.get("display_text")) or text)
        else:
            parts.append(text)
    return " ".join(parts).strip()


def beat_display_text(beat: dict) -> str:
    """Return clean learner-facing caption text for a single beat (no [zh:] markup)."""
    if not isinstance(beat, dict):
        return ""
    if isinstance(beat.get("display_text"), str) and beat["display_text"].strip():
        return _clean_text(beat["display_text"])
    return _clean_text(beat.get("text"))


def estimate_beat_duration_seconds(beat: dict, *, base_lang: str = "en") -> float:
    """Estimate spoken duration of one beat under VoiceStudio speeds."""
    if not isinstance(beat, dict):
        return 0.0
    text = _clean_text(beat.get("text"))
    if not text:
        return 0.0
    kind = str(beat.get("kind") or "explain").strip().lower()
    if kind == "target":
        lang = str(beat.get("lang") or "zh").strip().lower()
        rate = str(beat.get("rate") or "slow").strip().lower()
        cjk_chars = len(_HANZI_RE.findall(text)) + len(_KANA_RE.findall(text))
        if lang in {"zh", "ja"} and cjk_chars:
            # Calibrated against real VoiceStudio / OmniVoice output on IC lesson101 (chilan_narrator_zh).
            cps = 3.8 if rate == "slow" else 4.4
            spoken = max(0.55, cjk_chars / cps)
        else:
            words = max(1, len(text.split()))
            wps = 2.6 if rate == "slow" else 3.2
            spoken = max(0.6, words / wps)
    else:
        if base_lang == "zh":
            chars = len(re.sub(r"\s+", "", text))
            spoken = max(0.6, chars / 4.2)
        else:
            words = max(1, len(text.split()))
            # Calibrated against real VoiceStudio / OmniVoice output on IC lesson101 (3.20 words/sec).
            spoken = max(0.6, words / 3.20)
    return spoken


def estimate_beats_duration(
    beats: list[dict],
    *,
    base_lang: str = "en",
    tail_buffer_seconds: float = 0.5,
) -> float:
    """Estimate total segment duration including per-beat semantic pauses."""
    if not beats:
        return 0.0
    total = 0.0
    for idx, beat in enumerate(beats):
        total += estimate_beat_duration_seconds(beat, base_lang=base_lang)
        if idx < len(beats) - 1:
            pause_ms = _clamp_pause_ms(
                beat.get("pause_after_ms"),
                DEFAULT_PAUSE_AFTER_MS.get(str(beat.get("kind") or "explain"), 260),
            )
            total += pause_ms / 1000.0
    return round(total + max(0.0, tail_buffer_seconds), 2)


def lint_beats(
    beats: list[dict],
    *,
    base_lang: str = "en",
    target_lang: str = "zh",
    segment_type: str = "line_walkthrough",
    duration_range: tuple[float, float] | None = None,
    max_duration_seconds: float = 38.0,
    max_target_beats: int = 6,
    is_short_reply: bool = False,
) -> list[dict]:
    """Return structured lint findings (`severity`: `error` | `warning`) for a beat list."""
    findings: list[dict] = []

    def add(severity: str, code: str, message: str, beat_index: int | None = None) -> None:
        item = {"severity": severity, "code": code, "message": message}
        if beat_index is not None:
            item["beat_index"] = beat_index
        findings.append(item)

    if not isinstance(beats, list) or not beats:
        add("error", "empty_beats", "Segment must contain at least one narration beat.")
        return findings

    target_count = 0
    for idx, beat in enumerate(beats):
        if not isinstance(beat, dict):
            add("error", "beat_shape", "Each beat must be an object.", idx)
            continue
        kind = str(beat.get("kind") or "").strip().lower()
        text = _clean_text(beat.get("text"))
        if kind not in VALID_BEAT_KINDS:
            add("error", "beat_kind", f"Invalid beat kind {kind!r}.", idx)
            continue
        if not text:
            add("error", "beat_empty", "Beat text cannot be empty.", idx)
            continue

        if kind == "target":
            target_count += 1
            lang = str(beat.get("lang") or target_lang).strip().lower()
            if lang == "zh" and _PINYIN_UNIQUE_RE.search(text):
                add("error", "target_pinyin", "Target beat must contain Chinese characters, not tone-marked pinyin.", idx)
            if _INLINE_TAG_RE.search(text):
                add("error", "nested_tag", "Target beat must not contain inline [zh:]/[ja:] markup.", idx)
            continue

        # Checks for explain / prompt beats
        if _INLINE_TAG_RE.search(text):
            add("error", "inline_marker_in_explain", "Do not embed [zh:]/[ja:] inside explain/prompt beats; emit a separate target beat.", idx)
        if base_lang not in {"zh", "ja"} and _HANZI_RE.search(text):
            add("error", "bare_hanzi", "Explain/prompt beat contains unmarked Chinese characters; move them to a target beat.", idx)
        if base_lang not in {"zh", "ja"} and _KANA_RE.search(text):
            add("error", "bare_kana", "Explain/prompt beat contains unmarked Japanese kana; move them to a target beat.", idx)
        if target_lang == "zh" and _PINYIN_UNIQUE_RE.search(text):
            add("error", "tts_pinyin", "Explain/prompt beat contains tone-marked pinyin; keep pinyin on the slide board and use a target beat for pronunciation.", idx)
        if _PAREN_RE.search(text):
            add("warning", "parentheses", "Avoid parentheses in spoken beats; fold clarifications into natural clauses.", idx)
        if _EM_DASH_RE.search(text):
            add("warning", "em_dash", "Avoid em-dashes in spoken beats; split into two crisp sentences.", idx)
        if _ELLIPSIS_RE.search(text):
            add("warning", "ellipsis", "Avoid ellipses in spoken beats.", idx)

        lowered = text.lower()
        for phrase in _BANNED_PHRASES_EN:
            if phrase in lowered:
                add("warning", "boilerplate_phrase", f"Avoid repetitive template phrase {phrase!r}.", idx)

        if base_lang == "en":
            for sent in _SENTENCE_SPLIT_RE.split(text):
                words = len(sent.split())
                if words > 26:
                    add("warning", "long_sentence", f"Sentence has {words} words (>26); split for natural TTS & captions.", idx)

    if target_count > max_target_beats:
        add("warning", "too_many_targets", f"Segment has {target_count} target beats (recommended <= {max_target_beats}).")

    # Detect repeated target beats that aren't preceded by a prompt (e.g., weird orphan trailing repeats).
    seen_targets: set[str] = set()
    for idx, beat in enumerate(beats):
        if str(beat.get("kind") or "").strip().lower() != "target":
            continue
        norm_t = re.sub(r"[\s，。！？、,.!?；;：:]+", "", _clean_text(beat.get("text")))
        prev_kind = str(beats[idx - 1].get("kind") or "").strip().lower() if idx > 0 else ""
        if norm_t and norm_t in seen_targets and prev_kind != "prompt":
            add("warning", "duplicate_target_without_prompt", f"Target beat {beat.get('text')!r} repeats an earlier target without a preceding prompt beat.", idx)
        if norm_t:
            seen_targets.add(norm_t)

    # Flag a final target beat that just repeats an earlier target without a prompt lead-in.
    if len(beats) >= 2 and str(beats[-1].get("kind") or "").strip().lower() == "target":
        prev_kind = str(beats[-2].get("kind") or "").strip().lower()
        last_norm = re.sub(r"[\s，。！？、,.!?；;：:]+", "", _clean_text(beats[-1].get("text")))
        earlier_norms = [
            re.sub(r"[\s，。！？、,.!?；;：:]+", "", _clean_text(b.get("text")))
            for b in beats[:-1]
            if str(b.get("kind") or "").strip().lower() == "target"
        ]
        if prev_kind != "prompt" and last_norm and any(last_norm == e or last_norm in e for e in earlier_norms):
            add("warning", "trailing_orphan_target", "Avoid ending a slide with an unintroduced repeated target beat; finish with a natural closing explain sentence instead.", len(beats) - 1)

    est = estimate_beats_duration(beats, base_lang=base_lang)
    if est > max_duration_seconds:
        add("warning", "too_long", f"Estimated duration {est:.1f}s exceeds {max_duration_seconds:.1f}s budget.")
    low, high = duration_range or THOROUGH_DURATION_TARGETS.get(segment_type, (18.0, 34.0))
    if not is_short_reply and est < max(8.0, low - 7.0):
        add("warning", "too_short", f"Estimated duration {est:.1f}s is notably shorter than target range {low:.0f}-{high:.0f}s.")

    return findings


def has_blocking_lint_errors(findings: list[dict]) -> bool:
    return any(item.get("severity") == "error" for item in findings or [])


def is_mid_clause_inline_switch(text: str) -> bool:
    """Diagnostic helper for legacy inline `[zh:...]` strings."""
    return bool(re.search(r"\[zh:[^\]]+\]\s+[a-zàâäéèêëïîôùûüç]", str(text or "")))
