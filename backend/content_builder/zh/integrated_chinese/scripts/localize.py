#!/usr/bin/env python3
"""
localize.py — Translate Integrated Chinese lesson JSON from English to another learner language.

Supports narration_beats v2 (translating only explain/prompt beats and keeping target
Chinese beats untouched), static system_prompt prefix caching, cross-field/cross-lesson
persistent translation memory deduplication, missing on-screen slide fields, and
Japanese script preservation (skipping zhconv).

Usage:
    python localize.py --lang fr --lesson 101          # translate lesson101
    python localize.py --lang fr lesson101_data.json   # explicit file
    python localize.py --lang fr                       # translate all EN lessons
"""

from __future__ import annotations

import argparse
import copy
import inspect
import json
import re
import sys
from contextlib import nullcontext
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(BACKEND_DIR))

from dotenv import load_dotenv
load_dotenv(dotenv_path=BACKEND_DIR / ".env")

from content_builder.core.artifacts import atomic_write_json
from content_builder.core.narration_beats import compile_beats_to_subtitle
from content_builder.core.paths import default_paths
from content_builder.core.pipeline import get_pipeline

LANG_META = {
    "fr": {"name": "French", "native": "Français"},
    "de": {"name": "German", "native": "Deutsch"},
    "es": {"name": "Spanish", "native": "Español"},
    "ja": {"name": "Japanese", "native": "日本語"},
    "ko": {"name": "Korean", "native": "한국어"},
    "vi": {"name": "Vietnamese", "native": "Tiếng Việt"},
    "ar": {"name": "Modern Standard Arabic", "native": "العربية الفصحى"},
    "th": {"name": "Thai", "native": "ภาษาไทย"},
    "pt": {"name": "Portuguese", "native": "Português"},
    "ru": {"name": "Russian", "native": "Русский"},
    "id": {"name": "Indonesian", "native": "Bahasa Indonesia"},
    "ms": {"name": "Malay", "native": "Bahasa Melayu"},
    "it": {"name": "Italian", "native": "Italiano"},
    "hi": {"name": "Hindi", "native": "हिन्दी"},
}

VALID_MODES = ("pos", "general", "narration_beat", "narration")

POS_BATCH_SIZE = 80
SHORT_BATCH_SIZE = 35      # strings per call for general fields
BEAT_BATCH_SIZE = 25       # atomic explain/prompt beats per call (safe under max_tokens=8192)
NARRATION_BATCH_SIZE = 3   # legacy subtitle_en segments per call
MEMORY_SAVE_EVERY = 200    # persist translation memory every N newly translated unique entries

# question_type remap per target language (EN-based types -> language-specific types)
_TYPE_REMAP: dict[str, dict[str, str]] = {
    "fr": {"CN_TO_EN": "CN_TO_FR", "EN_TO_CN": "FR_TO_CN", "EN_TO_CN_SPEAK": "FR_TO_CN_SPEAK"},
    "de": {"CN_TO_EN": "CN_TO_DE", "EN_TO_CN": "DE_TO_CN", "EN_TO_CN_SPEAK": "DE_TO_CN_SPEAK"},
    "es": {"CN_TO_EN": "CN_TO_ES", "EN_TO_CN": "ES_TO_CN", "EN_TO_CN_SPEAK": "ES_TO_CN_SPEAK"},
    "ja": {"CN_TO_EN": "CN_TO_JA", "EN_TO_CN": "JA_TO_CN", "EN_TO_CN_SPEAK": "JA_TO_CN_SPEAK"},
    "ko": {"CN_TO_EN": "CN_TO_KO", "EN_TO_CN": "KO_TO_CN", "EN_TO_CN_SPEAK": "KO_TO_CN_SPEAK"},
    "vi": {"CN_TO_EN": "CN_TO_VI", "EN_TO_CN": "VI_TO_CN", "EN_TO_CN_SPEAK": "VI_TO_CN_SPEAK"},
    "ar": {"CN_TO_EN": "CN_TO_AR", "EN_TO_CN": "AR_TO_CN", "EN_TO_CN_SPEAK": "AR_TO_CN_SPEAK"},
    "th": {"CN_TO_EN": "CN_TO_TH", "EN_TO_CN": "TH_TO_CN", "EN_TO_CN_SPEAK": "TH_TO_CN_SPEAK"},
    "pt": {"CN_TO_EN": "CN_TO_PT", "EN_TO_CN": "PT_TO_CN", "EN_TO_CN_SPEAK": "PT_TO_CN_SPEAK"},
    "ru": {"CN_TO_EN": "CN_TO_RU", "EN_TO_CN": "RU_TO_CN", "EN_TO_CN_SPEAK": "RU_TO_CN_SPEAK"},
    "id": {"CN_TO_EN": "CN_TO_ID", "EN_TO_CN": "ID_TO_CN", "EN_TO_CN_SPEAK": "ID_TO_CN_SPEAK"},
    "ms": {"CN_TO_EN": "CN_TO_MS", "EN_TO_CN": "MS_TO_CN", "EN_TO_CN_SPEAK": "MS_TO_CN_SPEAK"},
    "it": {"CN_TO_EN": "CN_TO_IT", "EN_TO_CN": "IT_TO_CN", "EN_TO_CN_SPEAK": "IT_TO_CN_SPEAK"},
    "hi": {"CN_TO_EN": "CN_TO_HI", "EN_TO_CN": "HI_TO_CN", "EN_TO_CN_SPEAK": "HI_TO_CN_SPEAK"},
}

# Verbose / high-token-expansion scripts use smaller default beat batches to avoid truncation.
_VERBOSE_LANGS = {"ar", "th", "ru", "ja", "ko", "de", "hi"}


# ── Static System Prompt (100% invariant for prefix caching) ──────────────────

TRANSLATE_SYSTEM_PROMPT = """You are a professional translator for Chinese language learning materials.
You will receive a JSON object of English strings to translate, preceded by `Mode:` and `Target language:` in the user message.

Core rules (apply to all modes):
1. Output ONLY valid JSON with the exact same keys as the input. No markdown fences, no commentary, no extra keys, and no missing keys.
2. Write as a native speaker of the target language would naturally say it. Prioritize idiomatic clarity over stiff word-for-word translation.
3. Never leave untranslated English words or expressions in the output. When the source cites an English phrase as an example (such as "and you?" in English), replace it with the natural equivalent in the target language and drop any reference to English.
4. Because the output is machine-parsed as JSON, never put raw ASCII double quotes (") inside translated string values. Use the target language's standard quotation marks instead: French « … »; German „…“; Spanish « … »; Italian « … »; Arabic « … »; Russian « … »; Japanese 「…」; Korean “…”; Vietnamese “…”; Portuguese « … » or “…” consistently; otherwise the most natural quotation style for the target language.
5. For Modern Standard Arabic, always use formal MSA suitable for education and narration. Never use Egyptian, Levantine, Gulf, Maghrebi, or other regional colloquial dialects.
6. For Japanese, use natural polite/educational style (です/ます for spoken narration beats) and standard modern Japanese kanji/kana orthography; do not convert Japanese shinjitai kanji to Simplified Chinese.
7. For Korean, use natural polite educational style (해요체/하십시오체 consistently) suitable for a language course.
8. For Hindi (Devanagari script), use clear, natural Modern Standard Hindi suitable for education (polite "आप" register) in Devanagari script, NOT Hinglish/Romanized Hindi; end complete declarative sentences with the Devanagari purna viram (`।`), or `?` / `!` where appropriate.

Mode-specific rules:
- Mode `pos`: Translate each grammatical part-of-speech label into the standard concise grammatical term in the target language (e.g., "Noun" -> "Nom", "Verb" -> "Verbe", "Pronoun" -> "Pronom").
- Mode `general`: For short UI labels, vocabulary definitions, grammar notes, quiz answers, examples, table titles/labels, and character insights: stay concise, learner-friendly, and faithful to the source meaning. If an input is a single word or short phrase, return a single word or short phrase. Keep any Chinese characters (Hanzi), pinyin, or formula placeholders (such as `[Action 1]` translated naturally, Chinese left verbatim) intact — for example, translate "寒 (cold) + 假 (vacation)" by keeping 寒 and 假 and translating only the glosses inside parentheses.
- Mode `narration_beat`: Each string is a single atomic spoken beat (`explain` or `prompt`) played by TTS between separate Chinese audio beats.
  a. Keep it conversational, concise, and natural to read aloud. Split long sentences into two crisp sentences (prefer <= 18–24 words in space-separated languages).
  b. NEVER include Chinese characters (Hanzi), tone-marked pinyin, or inline `[zh:...]` / `[ja:...]` tags in the output (unless the target language itself uses kanji such as Japanese, in which case never insert the Chinese target word being demonstrated — keep it referenced cleanly via phrasing).
  c. Avoid parentheses ( ), brackets [ ], long dash asides (—, –), semicolon chains, and ellipses (... / …) because they interrupt TTS rhythm. Fold any clarifying detail into natural spoken prose.
  d. End each complete beat with natural sentence-ending punctuation for the target language (e.g., `.`, `?`, `!`, `。`, `？`, `！`, `।`).
- Mode `narration` (legacy inline-tagged scripts):
  a. Apply all spoken-style rules from `narration_beat` (no parentheses, dash asides, ellipses, or multi-sentence quoted spans).
  b. Preserve every opaque marker token (matching `__ZH_...__`) byte-for-byte verbatim. Never translate, transliterate, reorder, delete, duplicate, or alter punctuation inside any marker token.
  c. Never invent new marker tokens. If a source string has plain Chinese text, leave that Chinese text as plain text.
  d. Verify every marker token matches the input before outputting."""


def build_translate_user_prompt(
    lang_name: str,
    strings_dict: dict,
    mode: str = "general",
    marker_glossary: dict[str, dict[str, str]] | None = None,
) -> str:
    """Build the dynamic user prompt paired with the static TRANSLATE_SYSTEM_PROMPT."""
    payload = json.dumps(strings_dict, ensure_ascii=False, indent=2)
    parts = [
        f"Mode: {mode}",
        f"Target language: {lang_name}",
    ]
    glossary_lines = []
    for key, token_map in (marker_glossary or {}).items():
        if token_map:
            entries = "; ".join(f"{token} = {marker}" for token, marker in token_map.items())
            glossary_lines.append(f"- {key}: {entries}")
    if glossary_lines:
        parts.append("Marker glossary (for understanding only; keep tokens verbatim in output):")
        parts.append("\n".join(glossary_lines))
    parts.append("Input:")
    parts.append(payload)
    return "\n".join(parts)


# Backward-compatible helper name for legacy callers.
def _build_translate_prompt(
    lang_name: str,
    strings_dict: dict,
    mode: str = "general",
    marker_glossary: dict[str, dict[str, str]] | None = None,
) -> str:
    return TRANSLATE_SYSTEM_PROMPT + "\n\n" + build_translate_user_prompt(
        lang_name, strings_dict, mode=mode, marker_glossary=marker_glossary
    )


# ── Persistent Translation Memory ─────────────────────────────────────────────

class TranslationMemory:
    """Cross-field and cross-lesson exact-string translation cache keyed by (mode, source_text)."""

    def __init__(self, lang: str, path: Path | None = None):
        self.lang = lang
        self.path = path
        self.entries: dict[str, dict[str, str]] = {m: {} for m in VALID_MODES}
        self.hits = 0
        self.misses = 0
        self._dirty_count = 0

    @classmethod
    def load(cls, lang: str, path: Path) -> "TranslationMemory":
        mem = cls(lang=lang, path=path)
        if path.is_file():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                raw_entries = raw.get("entries") if isinstance(raw, dict) else None
                if isinstance(raw_entries, dict):
                    for mode in VALID_MODES:
                        bucket = raw_entries.get(mode)
                        if isinstance(bucket, dict):
                            mem.entries[mode] = {
                                str(k): str(v)
                                for k, v in bucket.items()
                                if isinstance(k, str) and isinstance(v, str) and v.strip()
                            }
            except (OSError, ValueError) as exc:
                print(f"  ⚠️  Could not load translation memory {path.name}: {exc}")
        return mem

    def get(self, mode: str, text: str) -> str | None:
        key = text.strip()
        value = self.entries.setdefault(mode, {}).get(key)
        if value and value.strip():
            self.hits += 1
            return value
        self.misses += 1
        return None

    def set(self, mode: str, text: str, translated: str) -> None:
        if not isinstance(translated, str) or not translated.strip():
            return
        key = text.strip()
        bucket = self.entries.setdefault(mode, {})
        if bucket.get(key) != translated:
            bucket[key] = translated
            self._dirty_count += 1

    def save(self, force: bool = False) -> None:
        if self.path is None:
            return
        if not force and self._dirty_count == 0:
            return
        payload = {
            "version": 1,
            "lang": self.lang,
            "counts": {m: len(self.entries.get(m, {})) for m in VALID_MODES},
            "entries": self.entries,
        }
        atomic_write_json(self.path, payload)
        self._dirty_count = 0

    def maybe_save(self, every: int = MEMORY_SAVE_EVERY) -> None:
        if self._dirty_count >= every:
            self.save()

    @property
    def dirty_count(self) -> int:
        return self._dirty_count

    @property
    def total_entries(self) -> int:
        return sum(len(v) for v in self.entries.values())


def default_memory_path(artifact_root: Path, lang: str) -> Path:
    return artifact_root / "translation_memory" / f"translation_memory_{lang}.json"


# ── JSON walker ───────────────────────────────────────────────────────────────

def _collect_highlight_words(items: list, base_prefix: str, out: list[tuple[str, str, str]]) -> None:
    for w_idx, w in enumerate(items or []):
        if not isinstance(w, dict):
            continue
        wb = f"{base_prefix}.{w_idx}"
        for field in ("translation", "explanation_en", "english", "character_insight_en"):
            val = w.get(field)
            if isinstance(val, str) and val.strip():
                out.append((f"{wb}.{field}", val, "general"))


def _collect_translatable(
    data: dict,
    *,
    include_internal_notes: bool = False,
) -> list[tuple[str, str, str]]:
    """Return list of (dotted_path, english_text, mode) for all translatable fields."""
    items: list[tuple[str, str, str]] = []

    # 0. Lesson title (keep Chinese `lesson_metadata.title` intact)
    title_loc = (data.get("lesson_metadata") or {}).get("title_localized")
    if isinstance(title_loc, str) and title_loc.strip():
        items.append(("lesson_metadata.title_localized", title_loc, "general"))

    # 1. Dialogue line translations
    for d_idx, dialogue in enumerate((data.get("course_content") or {}).get("dialogues", []) or []):
        for l_idx, line in enumerate(dialogue.get("lines", []) or []):
            tr = line.get("translation")
            if isinstance(tr, str) and tr.strip():
                items.append((f"course_content.dialogues.{d_idx}.lines.{l_idx}.translation", tr, "general"))

    # 1b. Vocabulary list
    for v_idx, vocab in enumerate((data.get("course_content") or {}).get("vocabulary", []) or []):
        base = f"course_content.vocabulary.{v_idx}"
        if isinstance(vocab.get("definition"), str) and vocab["definition"].strip():
            items.append((f"{base}.definition", vocab["definition"], "general"))
        if isinstance(vocab.get("part_of_speech"), str) and vocab["part_of_speech"].strip():
            items.append((f"{base}.part_of_speech", vocab["part_of_speech"], "pos"))
        es = vocab.get("example_sentence", {})
        if isinstance(es, dict):
            es_field = "translation" if "translation" in es else "en"
            es_text = es.get("translation") or es.get("en", "")
            if isinstance(es_text, str) and es_text.strip():
                items.append((f"{base}.example_sentence.{es_field}", es_text, "general"))
        for hu_idx, hu in enumerate(vocab.get("historical_usages", []) or []):
            if not isinstance(hu, dict):
                continue
            hu_base = f"{base}.historical_usages.{hu_idx}"
            if isinstance(hu.get("definition"), str) and hu["definition"].strip():
                items.append((f"{hu_base}.definition", hu["definition"], "general"))
            if isinstance(hu.get("part_of_speech"), str) and hu["part_of_speech"].strip():
                items.append((f"{hu_base}.part_of_speech", hu["part_of_speech"], "pos"))
            for ex_key in ("representative_example", "example"):
                ex = hu.get(ex_key)
                if not isinstance(ex, dict):
                    continue
                ex_field = "translation" if "translation" in ex else "en"
                ex_text = ex.get("translation") or ex.get("en", "")
                if isinstance(ex_text, str) and ex_text.strip():
                    items.append((f"{hu_base}.{ex_key}.{ex_field}", ex_text, "general"))

    # 2. Language notes
    for n_idx, note in enumerate((data.get("teaching_materials") or {}).get("language_notes", []) or []):
        exp_en = note.get("explanation_en")
        if isinstance(exp_en, str) and exp_en.strip():
            items.append((f"teaching_materials.language_notes.{n_idx}.explanation_en", exp_en, "general"))

    # 3. Grammar sections
    for g_idx, gs in enumerate((data.get("teaching_materials") or {}).get("grammar_sections", []) or []):
        base = f"teaching_materials.grammar_sections.{g_idx}"
        if isinstance(gs.get("title"), str) and gs["title"].strip() and not gs["title"].startswith("G-"):
            items.append((f"{base}.title", gs["title"], "general"))
        if isinstance(gs.get("explanation_en"), str) and gs["explanation_en"].strip():
            items.append((f"{base}.explanation_en", gs["explanation_en"], "general"))
        for p_idx, p in enumerate(gs.get("patterns", []) or []):
            if isinstance(p.get("meaning_en"), str) and p["meaning_en"].strip():
                items.append((f"{base}.patterns.{p_idx}.meaning_en", p["meaning_en"], "general"))
        for e_idx, e in enumerate(gs.get("examples", []) or []):
            if isinstance(e.get("translation"), str) and e["translation"].strip():
                items.append((f"{base}.examples.{e_idx}.translation", e["translation"], "general"))
        for u_idx, u in enumerate(gs.get("usage_notes", []) or []):
            if isinstance(u, str) and u.strip():
                items.append((f"{base}.usage_notes.{u_idx}", u, "general"))
        for c_idx, c in enumerate(gs.get("common_errors", []) or []):
            if isinstance(c.get("explanation_en"), str) and c["explanation_en"].strip():
                items.append((f"{base}.common_errors.{c_idx}.explanation_en", c["explanation_en"], "general"))

    # 4. Database items
    for i_idx, item in enumerate(data.get("database_items", []) or []):
        qtype = item.get("question_type", "")
        base = f"database_items.{i_idx}"
        for cx_idx, cx in enumerate(item.get("context_examples", []) or []):
            if not isinstance(cx, dict):
                continue
            cx_text = cx.get("translation") or cx.get("en", "")
            if isinstance(cx_text, str) and cx_text.strip():
                items.append((f"{base}.context_examples.{cx_idx}.translation", cx_text, "general"))
        if qtype == "CN_TO_EN":
            for a_idx, ans in enumerate(item.get("standard_answers", []) or []):
                if isinstance(ans, str) and ans.strip():
                    items.append((f"{base}.standard_answers.{a_idx}", ans, "general"))
        elif qtype in ("EN_TO_CN", "EN_TO_CN_SPEAK", "CN_LISTEN_WRITE"):
            ot = item.get("original_text")
            if isinstance(ot, str) and ot.strip():
                items.append((f"{base}.original_text", ot, "general"))

    # 5. Explanation render plan
    exp = (data.get("video_render_plan") or {}).get("explanation") or {}
    if isinstance(exp.get("target_audience"), str) and exp["target_audience"].strip():
        items.append(("video_render_plan.explanation.target_audience", exp["target_audience"], "general"))

    for s_idx, seg in enumerate(exp.get("segments", []) or []):
        if not isinstance(seg, dict):
            continue
        base = f"video_render_plan.explanation.segments.{s_idx}"
        if isinstance(seg.get("segment_title"), str) and seg["segment_title"].strip():
            items.append((f"{base}.segment_title", seg["segment_title"], "general"))
        if include_internal_notes:
            if isinstance(seg.get("teaching_goal"), str) and seg["teaching_goal"].strip():
                items.append((f"{base}.teaching_goal", seg["teaching_goal"], "general"))
            if isinstance(seg.get("visual_notes"), str) and seg["visual_notes"].strip():
                items.append((f"{base}.visual_notes", seg["visual_notes"], "general"))

        # v2 narration_beats: translate ONLY explain/prompt beats; keep target beats untouched.
        beats_path = None
        beats = None
        if isinstance(seg.get("narration_beats"), list) and seg["narration_beats"]:
            beats_path = f"{base}.narration_beats"
            beats = seg["narration_beats"]
        elif isinstance((seg.get("narration_track") or {}).get("beats"), list) and seg["narration_track"]["beats"]:
            beats_path = f"{base}.narration_track.beats"
            beats = seg["narration_track"]["beats"]

        if beats_path and beats:
            for b_idx, beat in enumerate(beats):
                if not isinstance(beat, dict):
                    continue
                kind = str(beat.get("kind") or "").strip().lower()
                text = beat.get("text")
                if kind in ("explain", "prompt") and isinstance(text, str) and text.strip():
                    items.append((f"{beats_path}.{b_idx}.text", text, "narration_beat"))
        else:
            # Legacy fallback when a segment has no narration_beats yet.
            subtitle = (seg.get("narration_track") or {}).get("subtitle_en", "")
            if isinstance(subtitle, str) and subtitle.strip():
                items.append((f"{base}.narration_track.subtitle_en", subtitle, "narration"))

        _collect_highlight_words(seg.get("highlight_words") or [], f"{base}.highlight_words", items)

        for vb_idx, vb in enumerate(seg.get("visual_blocks", []) or []):
            if not isinstance(vb, dict):
                continue
            block_type = vb.get("block_type", "")
            vb_base = f"{base}.visual_blocks.{vb_idx}.content"
            content = vb.get("content") or {}
            if not isinstance(content, dict):
                continue
            if isinstance(content.get("focus_gloss_en"), str) and content["focus_gloss_en"].strip():
                items.append((f"{vb_base}.focus_gloss_en", content["focus_gloss_en"], "general"))
            if isinstance(content.get("notes"), str) and content["notes"].strip():
                items.append((f"{vb_base}.notes", content["notes"], "general"))
            if block_type in ("char_grid", "pattern_table"):
                if isinstance(content.get("title"), str) and content["title"].strip():
                    items.append((f"{vb_base}.title", content["title"], "general"))
                if isinstance(content.get("note"), str) and content["note"].strip():
                    items.append((f"{vb_base}.note", content["note"], "general"))
            if block_type == "char_grid":
                for it_idx, it in enumerate(content.get("items") or []):
                    if isinstance(it, dict) and isinstance(it.get("translation"), str) and it["translation"].strip():
                        items.append((f"{vb_base}.items.{it_idx}.translation", it["translation"], "general"))
            if block_type == "pattern_table":
                for r_idx, row in enumerate(content.get("rows") or []):
                    if not isinstance(row, dict):
                        continue
                    for rfield in ("range", "example_english"):
                        val = row.get(rfield)
                        if isinstance(val, str) and val.strip():
                            items.append((f"{vb_base}.rows.{r_idx}.{rfield}", val, "general"))
            _collect_highlight_words(content.get("highlight_words") or [], f"{vb_base}.highlight_words", items)
            for gp_idx, gp in enumerate(content.get("grammar_points") or []):
                if isinstance(gp, dict) and isinstance(gp.get("explanation_en"), str) and gp["explanation_en"].strip():
                    items.append((f"{vb_base}.grammar_points.{gp_idx}.explanation_en", gp["explanation_en"], "general"))

        for gp_idx, gp in enumerate(seg.get("grammar_points") or []):
            if isinstance(gp, dict) and isinstance(gp.get("explanation_en"), str) and gp["explanation_en"].strip():
                items.append((f"{base}.grammar_points.{gp_idx}.explanation_en", gp["explanation_en"], "general"))

    return items


def _set_by_path(obj, path: str, value) -> None:
    """Set a value in a nested dict/list by dotted string path."""
    parts = path.split(".")
    for part in parts[:-1]:
        obj = obj[int(part)] if part.isdigit() else obj[part]
    last = parts[-1]
    if last.isdigit():
        obj[int(last)] = value
    else:
        obj[last] = value


# ── Legacy [zh:...] marker protection ─────────────────────────────────────────

_ZH_MARKER_RE = re.compile(r"\[zh:[^\]]*\]")
_ZH_TOKEN_RE = re.compile(r"__ZH_[A-Z0-9]+_\d{4}__")


def _zh_markers(text: object) -> list[str]:
    return _ZH_MARKER_RE.findall(text) if isinstance(text, str) else []


def _protect_zh_markers(text: object, key: str) -> tuple[object, dict[str, str]]:
    if not isinstance(text, str):
        return text, {}

    marker_map: dict[str, str] = {}
    token_key = re.sub(r"[^A-Za-z0-9]", "", key).upper() or "T0000"

    def replace(match: re.Match) -> str:
        token = f"__ZH_{token_key}_{len(marker_map):04d}__"
        marker_map[token] = match.group(0)
        return token

    return _ZH_MARKER_RE.sub(replace, text), marker_map


def _restore_zh_markers(text: object, marker_map: dict[str, str]) -> object:
    if not isinstance(text, str):
        return text
    restored = text
    for token, marker in marker_map.items():
        restored = restored.replace(token, marker)
    return restored


def _marker_inner(marker: str) -> str:
    return marker[4:-1] if marker.startswith("[zh:") and marker.endswith("]") else marker


def _downgrade_unexpected_tokens(
    text: object,
    allowed_tokens: set[str],
    all_marker_maps: dict[str, dict[str, str]],
) -> object:
    if not isinstance(text, str):
        return text
    global_markers = {
        token: marker
        for marker_map in all_marker_maps.values()
        for token, marker in marker_map.items()
    }

    def replace(match: re.Match) -> str:
        token = match.group(0)
        if token in allowed_tokens:
            return token
        marker = global_markers.get(token)
        return _marker_inner(marker) if marker else token

    return _ZH_TOKEN_RE.sub(replace, text)


def _token_mismatches(source: dict, result: dict) -> list[str]:
    problems = []
    for key, source_text in source.items():
        if key not in result:
            continue
        expected = _ZH_TOKEN_RE.findall(source_text) if isinstance(source_text, str) else []
        actual = _ZH_TOKEN_RE.findall(result[key]) if isinstance(result.get(key), str) else []
        missing = [token for token in expected if actual.count(token) < expected.count(token)]
        unexpected = [token for token in actual if token not in expected]
        if missing or unexpected:
            detail = f"expected marker tokens present: {expected}, got {actual}"
            if missing:
                detail += f", missing tokens: {missing}"
            if unexpected:
                detail += f", unexpected tokens: {unexpected}"
            problems.append(f"{key}: {detail}")
    return problems


# ── LLM calling & batch translation ──────────────────────────────────────────

def _supports_system_prompt(llm) -> bool:
    try:
        params = inspect.signature(llm.generate_structured_json).parameters
    except (TypeError, ValueError):
        return False
    return "system_prompt" in params or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
    )


def _call_llm_json(llm, user_prompt: str, *, system_prompt: str = TRANSLATE_SYSTEM_PROMPT, preserve_script: bool = False):
    ctx = llm.preserve_script(True) if (preserve_script and hasattr(llm, "preserve_script")) else nullcontext()
    with ctx:
        if _supports_system_prompt(llm):
            return llm.generate_structured_json(user_prompt, file_path=None, system_prompt=system_prompt)
        return llm.generate_structured_json(f"{system_prompt}\n\n{user_prompt}", file_path=None)


def translate_batch_with_retry(
    llm,
    lang_name: str,
    batch_dict: dict[str, str],
    *,
    mode: str = "general",
    fallback_llm=None,
    preserve_script: bool = False,
    max_attempts: int = 3,
    _allow_split: bool = True,
) -> dict[str, str]:
    """Translate a dict of strings using static system_prompt caching, marker protection, and retry/split."""
    if not batch_dict:
        return {}

    protected_batch: dict[str, str] = {}
    marker_maps: dict[str, dict[str, str]] = {}
    has_markers = False
    for key, value in batch_dict.items():
        protected, marker_map = _protect_zh_markers(value, key)
        protected_batch[key] = protected
        marker_maps[key] = marker_map
        if marker_map:
            has_markers = True

    user_prompt = build_translate_user_prompt(
        lang_name,
        protected_batch,
        mode=mode,
        marker_glossary=marker_maps if has_markers else None,
    )

    accepted: dict[str, str] = {}
    last_raw: dict = {}
    for attempt in range(1, max_attempts + 1):
        current_llm = fallback_llm if (attempt > 1 and fallback_llm is not None) else llm
        if attempt == 2 and fallback_llm is not None:
            print(f"  🔼 升级到备用模型重试: {getattr(current_llm, 'model_id', type(current_llm).__name__)}")
        try:
            result = _call_llm_json(
                current_llm,
                user_prompt,
                system_prompt=TRANSLATE_SYSTEM_PROMPT,
                preserve_script=preserve_script,
            )
        except Exception as exc:
            print(f"  ⚠️  LLM 调用失败 ({attempt}/{max_attempts}): {exc}")
            continue

        if not isinstance(result, dict):
            print(f"  ⚠️  Unexpected translation result type: {type(result)}, retrying ({attempt}/{max_attempts}).")
            continue

        last_raw = result
        mismatches = _token_mismatches(protected_batch, result) if has_markers else []
        if mismatches:
            # Keep valid keys without marker mismatches; retry mismatched/missing below if final fallback needed.
            preview = "; ".join(mismatches[:3])
            print(f"  ⚠️  [zh:] placeholder 被改写，重试 batch ({attempt}/{max_attempts}): {preview}")
            continue

        for key in batch_dict:
            candidate = result.get(key)
            if isinstance(candidate, str) and candidate.strip():
                accepted[key] = _restore_zh_markers(candidate, marker_maps.get(key, {}))

        missing_keys = [key for key in batch_dict if key not in accepted]
        if not missing_keys:
            return accepted

        # Only retry the missing subset (and split in half if large, to recover from max_tokens truncation).
        if _allow_split and len(missing_keys) > 0 and len(missing_keys) < len(batch_dict):
            print(f"  ⚠️  Batch 缺失 {len(missing_keys)}/{len(batch_dict)} 个键，仅补译缺失项...")
            sub_items = [(k, batch_dict[k]) for k in missing_keys]
            if len(sub_items) > 10:
                mid = len(sub_items) // 2
                parts = [dict(sub_items[:mid]), dict(sub_items[mid:])]
            else:
                parts = [dict(sub_items)]
            for part in parts:
                accepted.update(
                    translate_batch_with_retry(
                        fallback_llm or llm,
                        lang_name,
                        part,
                        mode=mode,
                        fallback_llm=fallback_llm,
                        preserve_script=preserve_script,
                        max_attempts=2,
                        _allow_split=False,
                    )
                )
            return accepted

        print(f"  ⚠️  Batch 返回不完整 ({len(accepted)}/{len(batch_dict)})，重试 ({attempt}/{max_attempts})...")

    # If marker mismatches persisted across retries, downgrade spurious tokens and salvage valid keys.
    if isinstance(last_raw, dict) and last_raw and has_markers:
        for key in batch_dict:
            if key in accepted:
                continue
            candidate = last_raw.get(key)
            if not isinstance(candidate, str) or not candidate.strip():
                continue
            expected_tokens = set(_ZH_TOKEN_RE.findall(protected_batch.get(key, "")))
            candidate = _downgrade_unexpected_tokens(candidate, expected_tokens, marker_maps)
            if not _token_mismatches({key: protected_batch[key]}, {key: candidate}):
                accepted[key] = _restore_zh_markers(candidate, marker_maps.get(key, {}))

    if accepted:
        return accepted

    # Split large failed batch once as a last resort (helps recover from truncation or one bad string).
    if _allow_split and len(batch_dict) > 6:
        print(f"  🪓 拆分失败 batch ({len(batch_dict)} 项) 逐半重试...")
        entries = list(batch_dict.items())
        mid = len(entries) // 2
        out: dict[str, str] = {}
        for chunk in (dict(entries[:mid]), dict(entries[mid:])):
            out.update(
                translate_batch_with_retry(
                    llm,
                    lang_name,
                    chunk,
                    mode=mode,
                    fallback_llm=fallback_llm,
                    preserve_script=preserve_script,
                    max_attempts=2,
                    _allow_split=False,
                )
            )
        return out

    return {}


def _batch_size_for(mode: str, lang: str) -> int:
    if mode == "pos":
        return POS_BATCH_SIZE
    if mode == "narration_beat":
        return 18 if lang in _VERBOSE_LANGS else BEAT_BATCH_SIZE
    if mode == "narration":
        return NARRATION_BATCH_SIZE
    return 25 if lang in _VERBOSE_LANGS else SHORT_BATCH_SIZE


def _run_translation(
    llm,
    lang: str,
    items: list[tuple[str, str, str]],
    *,
    fallback_llm=None,
    memory: TranslationMemory | None = None,
) -> dict[str, str]:
    """Translate all collected (path, text, mode) items using deduplication + translation memory."""
    lang_name = LANG_META[lang]["name"]
    preserve_script = lang == "ja"
    mem = memory if memory is not None else TranslationMemory(lang=lang)

    # Group unique uncached strings by mode in deterministic order: pos -> general -> narration_beat -> narration
    pending_by_mode: dict[str, list[str]] = {m: [] for m in VALID_MODES}
    seen_pending: dict[str, set[str]] = {m: set() for m in VALID_MODES}
    resolved_count = 0
    dedup_count = 0

    for _, text, mode in items:
        norm = text.strip()
        if not norm:
            continue
        if norm in seen_pending[mode]:
            dedup_count += 1
            continue
        cached = mem.get(mode, norm)
        if cached is not None:
            resolved_count += 1
            continue
        seen_pending[mode].add(norm)
        pending_by_mode[mode].append(norm)

    total_unique_pending = sum(len(v) for v in pending_by_mode.values())
    print(
        f"  🧠 缓存/去重统计: 记忆命中 {resolved_count}/{len(items)} 条，批内去重 {dedup_count} 条，"
        f"需调用 LLM 的唯一新串 {total_unique_pending} 条 "
        f"(pos={len(pending_by_mode['pos'])}, general={len(pending_by_mode['general'])}, "
        f"beat={len(pending_by_mode['narration_beat'])}, legacy_narration={len(pending_by_mode['narration'])})"
    )

    mode_prefix = {"pos": "p", "general": "t", "narration_beat": "b", "narration": "n"}
    mode_icon = {"pos": "🏷️ ", "general": "🌐", "narration_beat": "🎙️ ", "narration": "📜"}

    for mode in VALID_MODES:
        unique_texts = pending_by_mode[mode]
        if not unique_texts:
            continue
        batch_size = _batch_size_for(mode, lang)
        total_batches = (len(unique_texts) + batch_size - 1) // batch_size
        prefix = mode_prefix[mode]
        icon = mode_icon[mode]
        for start in range(0, len(unique_texts), batch_size):
            chunk = unique_texts[start:start + batch_size]
            batch_dict = {f"{prefix}{start + i:04d}": text for i, text in enumerate(chunk)}
            batch_num = start // batch_size + 1
            print(f"  {icon} [{mode}] Batch {batch_num}/{total_batches}: translating {len(chunk)} unique string(s)...")
            result = translate_batch_with_retry(
                llm,
                lang_name,
                batch_dict,
                mode=mode,
                fallback_llm=fallback_llm,
                preserve_script=preserve_script,
            )
            for i, src_text in enumerate(chunk):
                key = f"{prefix}{start + i:04d}"
                if key in result and str(result[key]).strip():
                    mem.set(mode, src_text, result[key])
            mem.maybe_save()

    translated_map: dict[str, str] = {}
    for path, text, mode in items:
        norm = text.strip()
        val = mem.entries.get(mode, {}).get(norm)
        if isinstance(val, str) and val.strip():
            translated_map[path] = val

    return translated_map


# ── Post-translation synchronization ──────────────────────────────────────────

def _sync_segment_beats_and_subtitles(data: dict) -> int:
    """Ensure narration_beats, narration_track.beats, and compiled subtitle_en stay synchronized."""
    segments = (
        (data.get("video_render_plan") or {})
        .get("explanation", {})
        .get("segments", [])
    )
    synced = 0
    for seg in segments if isinstance(segments, list) else []:
        if not isinstance(seg, dict):
            continue
        track = seg.get("narration_track")
        if not isinstance(track, dict):
            track = {}
            seg["narration_track"] = track
        beats = seg.get("narration_beats")
        if not (isinstance(beats, list) and beats):
            beats = track.get("beats")
        if not (isinstance(beats, list) and beats):
            continue
        seg["narration_beats"] = beats
        track["beats"] = copy.deepcopy(beats)
        track["subtitle_en"] = compile_beats_to_subtitle(beats, target_lang="zh", tagged=True)
        synced += 1
    return synced


# ── Main per-file logic ───────────────────────────────────────────────────────

def translate_lesson(
    source_path: Path,
    lang: str,
    llm,
    fallback_llm=None,
    *,
    memory: TranslationMemory | None = None,
    include_internal_notes: bool = False,
) -> dict:
    lang_name = LANG_META[lang]["name"]

    with open(source_path, encoding="utf-8") as f:
        data = json.load(f)

    translated = copy.deepcopy(data)
    items = _collect_translatable(data, include_internal_notes=include_internal_notes)
    beat_count = sum(1 for _, _, m in items if m == "narration_beat")
    legacy_count = sum(1 for _, _, m in items if m == "narration")
    print(
        f"  🔍 Found {len(items)} translatable field(s) "
        f"({beat_count} narration beat(s), {legacy_count} legacy narration segment(s))"
    )

    translated_map = _run_translation(
        llm,
        lang,
        items,
        fallback_llm=fallback_llm,
        memory=memory,
    )
    missing_paths = [
        path for path, _, _ in items
        if path not in translated_map or not str(translated_map[path]).strip()
    ]
    if missing_paths:
        raise ValueError(f"Localization incomplete: {len(missing_paths)} field(s), including {missing_paths[:5]}")
    print(f"  ✅ Translated {len(translated_map)}/{len(items)} field(s)")

    for path, value in translated_map.items():
        _set_by_path(translated, path, value)

    synced_segments = _sync_segment_beats_and_subtitles(translated)
    if synced_segments:
        print(f"  🔗 已同步 {synced_segments} 个 segment 的 narration_beats / narration_track.beats / subtitle_en")

    # Remap question_type for each database_item
    type_remap = _TYPE_REMAP.get(lang, {})
    if type_remap:
        for item in translated.get("database_items", []):
            if isinstance(item, dict) and item.get("question_type") in type_remap:
                item["question_type"] = type_remap[item["question_type"]]
        remapped = sum(
            1 for item in translated.get("database_items", [])
            if isinstance(item, dict) and item.get("question_type", "").startswith(lang.upper())
        )
        print(f"  🔁 question_type 已重命名（{remapped} 项 → {lang.upper()}_* 格式）")

    translated["localization"] = {
        "source_lang": "en",
        "target_lang": lang,
        "target_lang_name": lang_name,
        "target_lang_native": LANG_META[lang]["native"],
    }
    _reset_render_outputs(translated)

    return translated


def _reset_render_outputs(data: dict) -> None:
    """Remove generated render artifacts from a localized JSON draft."""
    data.pop("explanation_narration_audio", None)
    data.pop("explanation_video_urls", None)
    data.pop("teaching_slide_deck", None)

    video_render_plan = data.get("video_render_plan", {})
    if isinstance(video_render_plan, dict):
        video_render_plan.pop("teaching_slide_deck", None)
    explanation = video_render_plan.get("explanation", {}) if isinstance(video_render_plan, dict) else {}
    if isinstance(explanation, dict):
        explanation.pop("teaching_slide_deck", None)
    segments = explanation.get("segments", []) if isinstance(explanation, dict) else []
    for seg in segments if isinstance(segments, list) else []:
        if not isinstance(seg, dict):
            continue
        seg.pop("sentence_texts", None)
        seg.pop("sentence_timings_seconds", None)


def _print_usage_report(label: str, llm) -> None:
    if not hasattr(llm, "get_usage_summary"):
        return
    summary = llm.get_usage_summary()
    calls = summary.get("calls", 0)
    if not calls:
        return
    inp = summary.get("input_tokens", 0)
    out = summary.get("output_tokens", 0)
    hit = summary.get("prompt_cache_hit_tokens", 0)
    miss = summary.get("prompt_cache_miss_tokens", 0)
    hit_rate = (hit / (hit + miss) * 100.0) if (hit + miss) > 0 else 0.0
    print(
        f"📊 {label}: {calls} calls | in={inp:,} (cache_hit={hit:,}, cache_miss={miss:,}, hit_rate={hit_rate:.1f}%) | out={out:,}"
    )


# ── CLI ───────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Translate lesson JSON to a target language")
    parser.add_argument("--lang", required=True, help=f"Target language code: {', '.join(sorted(LANG_META))}")
    parser.add_argument("--lesson", help="Lesson ID (e.g. 101 -> lesson101_data.json)")
    parser.add_argument(
        "--pipeline",
        default="integrated_chinese",
        help="教材流水线 ID（默认: integrated_chinese）。",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing localized JSON files instead of skipping them.",
    )
    parser.add_argument(
        "--skip-vocab",
        action="store_true",
        help="Skip global_vocab_memory localization (default: auto-run after lesson translation).",
    )
    parser.add_argument(
        "--no-memory",
        action="store_true",
        help="Do not load/save persistent cross-lesson translation_memory_<lang>.json (still deduplicates within each lesson).",
    )
    parser.add_argument(
        "--include-internal-notes",
        action="store_true",
        help="Also translate internal teaching_goal and visual_notes (skipped by default for IC static slides).",
    )
    parser.add_argument("files", nargs="*", help="JSON file name(s) in output_json/ (default: all)")
    args = parser.parse_args()

    lang = args.lang
    if lang not in LANG_META:
        print(f"❌ Unknown language '{lang}'. Supported: {', '.join(LANG_META.keys())}")
        sys.exit(1)

    paths = default_paths()
    pipeline = get_pipeline(args.pipeline)
    artifact_root = pipeline.artifact_root(paths)
    json_dir = pipeline.output_json_dir(paths, "en")
    if not list(json_dir.glob("lesson*_data.json")):
        fallback_json_dir = pipeline.synced_json_dir(paths, "en")
        if fallback_json_dir.exists() and list(fallback_json_dir.glob("lesson*_data.json")):
            print(f"ℹ️ output_json/en 为空，改用 synced_json/en 作为英文源: {fallback_json_dir}")
            json_dir = fallback_json_dir
    out_dir = pipeline.output_json_dir(paths, lang)
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.lesson:
        files = [json_dir / f"lesson{args.lesson}_data.json"]
    elif args.files:
        files = [Path(f) if Path(f).is_absolute() else json_dir / f for f in args.files]
    else:
        files = sorted(json_dir.glob("lesson*_data.json"))

    if not files:
        print("❌ No input files found.")
        sys.exit(1)

    from content_builder.core.llm_providers import LLMFactory
    llm = pipeline.create_provider()
    fallback_llm = LLMFactory.create_fallback_provider()
    memory = None if args.no_memory else TranslationMemory.load(lang, default_memory_path(artifact_root, lang))

    lang_display = f"{LANG_META[lang]['name']} ({LANG_META[lang]['native']})"
    print(f"🧭 Pipeline: {pipeline.display_name} ({pipeline.pipeline_id})")
    print(f"🤖 主模型: {getattr(llm, 'model_id', type(llm).__name__)}", end="")
    if fallback_llm:
        print(f"  |  备用模型: {getattr(fallback_llm, 'model_id', type(fallback_llm).__name__)}")
    else:
        print("  |  备用模型: 未配置")
    if memory is not None:
        print(f"🧠 翻译记忆: {memory.path} ({memory.total_entries} 条已缓存)")
    print(f"\n🌐 Localizing {len(files)} file(s) → {lang_display}\n")

    for source_path in files:
        if not source_path.exists():
            print(f"⚠️  Not found: {source_path.name}, skipping.")
            continue
        stem = source_path.stem
        out_path = out_dir / f"{stem}_{lang}.json"
        if out_path.exists() and not args.force:
            print(f"⏭️  Already exists: {out_path.name}, skipping.")
            continue
        if out_path.exists() and args.force:
            print(f"♻️  Overwriting existing: {out_path.name}")

        print(f"📝 {source_path.name}  →  {out_path.name}")
        result = translate_lesson(
            source_path,
            lang,
            llm,
            fallback_llm=fallback_llm,
            memory=memory,
            include_internal_notes=args.include_internal_notes,
        )
        result["pipeline_id"] = pipeline.pipeline_id
        atomic_write_json(out_path, result)
        if memory is not None:
            memory.save(force=True)
        print(f"  💾 Saved → {out_path}\n")

    if not args.skip_vocab and args.pipeline in {"integrated_chinese", "integrated-chinese", "zh"}:
        print(f"\n{'─'*50}")
        print(f"📚 Running global_vocab_memory localization [{lang}]...")
        try:
            from content_builder.zh.integrated_chinese.scripts.localize_vocab_memory import translate_vocab_memory
            translate_vocab_memory(lang, llm, fallback_llm=fallback_llm, memory=memory)
        except Exception as e:
            print(f"⚠️  global_vocab_memory localization failed (lesson JSONs are fine): {e}")
    elif args.skip_vocab:
        print("\nℹ️  --skip-vocab: global_vocab_memory localization skipped.")

    if memory is not None:
        memory.save(force=True)
        total_lookups = memory.hits + memory.misses
        mem_rate = (memory.hits / total_lookups * 100.0) if total_lookups else 0.0
        print(
            f"\n🧠 Translation memory summary [{lang}]: "
            f"{memory.hits:,}/{total_lookups:,} hits ({mem_rate:.1f}%), {memory.total_entries:,} unique entries saved."
        )
    _print_usage_report(f"Primary LLM [{lang}]", llm)
    if fallback_llm is not None:
        _print_usage_report(f"Fallback LLM [{lang}]", fallback_llm)
    print("✨ Done.")


if __name__ == "__main__":
    main()
