#!/usr/bin/env python3
"""
localize_vocab_memory.py — Translate global_vocab_memory.json to a target language.

Incremental: if a target-language file already exists, only newly added words
(or words with more senses than previously translated) are processed.
Shares the static system_prompt, retry/fallback logic, Japanese script preservation,
and persistent translation_memory_<lang>.json cache with localize.py.

Usage:
    python localize_vocab_memory.py --lang fr              # translate to French
    python localize_vocab_memory.py --lang fr --dry-run    # show what would be translated
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(BACKEND_DIR))

from dotenv import load_dotenv
load_dotenv(dotenv_path=BACKEND_DIR / ".env")

from content_builder.core.artifacts import atomic_write_json
from content_builder.core.llm_providers import LLMFactory
from content_builder.zh.integrated_chinese.scripts.localize import (
    LANG_META,
    TranslationMemory,
    _print_usage_report,
    default_memory_path,
    translate_batch_with_retry,
)

BATCH_SIZE = 50
SAVE_EVERY = 200   # persist to disk every N translated strings


def _translate_batch(
    llm,
    lang: str,
    batch: dict[str, str],
    *,
    mode: str = "general",
    fallback_llm=None,
) -> dict[str, str]:
    lang_name = LANG_META[lang]["name"]
    return translate_batch_with_retry(
        llm,
        lang_name,
        batch,
        mode=mode,
        fallback_llm=fallback_llm,
        preserve_script=(lang == "ja"),
    )


def _translate_unique_strings(
    llm,
    lang: str,
    unique_texts: list[str],
    *,
    mode: str,
    prefix: str,
    fallback_llm=None,
    memory: TranslationMemory | None = None,
    batch_size: int = BATCH_SIZE,
) -> dict[str, str]:
    mem = memory if memory is not None else TranslationMemory(lang=lang)
    lookup: dict[str, str] = {}
    pending: list[str] = []
    seen: set[str] = set()

    for raw in unique_texts:
        norm = raw.strip()
        if not norm:
            continue
        cached = mem.get(mode, norm)
        if cached is not None:
            lookup[norm] = cached
        elif norm not in seen:
            seen.add(norm)
            pending.append(norm)

    if pending:
        total_batches = (len(pending) + batch_size - 1) // batch_size
        for start in range(0, len(pending), batch_size):
            chunk = pending[start:start + batch_size]
            batch_dict = {f"{prefix}{start + i:05d}": text for i, text in enumerate(chunk)}
            batch_num = start // batch_size + 1
            print(f"  🌐 [{mode}] Batch {batch_num}/{total_batches}: {len(chunk)} unique string(s)...")
            result = _translate_batch(llm, lang, batch_dict, mode=mode, fallback_llm=fallback_llm)
            for i, text in enumerate(chunk):
                key = f"{prefix}{start + i:05d}"
                if key in result and str(result[key]).strip():
                    lookup[text] = result[key]
                    mem.set(mode, text, result[key])
            mem.maybe_save()

    return lookup


def _build_pos_lookup(
    llm,
    lang: str,
    pending: list[tuple[str, str]],
    *,
    fallback_llm=None,
    memory: TranslationMemory | None = None,
) -> dict[str, str]:
    unique_pos = sorted({text.strip() for key, text in pending if key.endswith("|||part_of_speech") and text.strip()})
    if not unique_pos:
        return {}

    print(f"  📚 Translating {len(unique_pos)} unique part-of-speech label(s)...")
    lookup = _translate_unique_strings(
        llm,
        lang,
        unique_pos,
        mode="pos",
        prefix="p",
        fallback_llm=fallback_llm,
        memory=memory,
        batch_size=80,
    )
    untranslated = [p for p in unique_pos if p not in lookup]
    if untranslated:
        print(f"  ⚠️  {len(untranslated)} POS label(s) not returned by LLM, will keep English: {untranslated}")
        for p in untranslated:
            lookup[p] = p
    return lookup


def _translated_field_missing(target_sense: dict, field: str) -> bool:
    if field == "example.translation":
        return not ((target_sense.get("example") or {}).get("translation") or "").strip()
    return not (target_sense.get(field) or "").strip()


def _copy_source_sense(source_sense: dict) -> dict:
    target_sense = copy.deepcopy(source_sense)
    target_sense["source_definition"] = source_sense.get("definition", "")
    target_sense["source_part_of_speech"] = source_sense.get("part_of_speech", "")
    return target_sense


def _ensure_source_fields(en_data: dict, target_data: dict) -> bool:
    changed = False
    for word, senses in target_data.items():
        if not isinstance(senses, list):
            continue
        source_senses = en_data.get(word, [])
        if not isinstance(source_senses, list):
            continue
        for idx, sense in enumerate(senses):
            if not isinstance(sense, dict) or idx >= len(source_senses):
                continue
            source_sense = source_senses[idx]
            source_definition = source_sense.get("definition", "")
            source_pos = source_sense.get("part_of_speech", "")
            if sense.get("source_definition") != source_definition:
                sense["source_definition"] = source_definition
                changed = True
            if sense.get("source_part_of_speech") != source_pos:
                sense["source_part_of_speech"] = source_pos
                changed = True
    return changed


def _collect_pending(en_data: dict, target_data: dict) -> list[tuple[str, str]]:
    """
    Return list of (flat_key, english_text) for all entries not yet translated.
    flat_key format: "word|||sense_idx|||field"
    """
    items: list[tuple[str, str]] = []
    for word, senses in en_data.items():
        if not isinstance(senses, list):
            continue
        target_senses = target_data.get(word, [])
        for s_idx, sense in enumerate(senses):
            if not isinstance(sense, dict):
                continue
            target_sense = (
                target_senses[s_idx]
                if isinstance(target_senses, list) and s_idx < len(target_senses) and isinstance(target_senses[s_idx], dict)
                else {}
            )
            base = f"{word}|||{s_idx}"
            if sense.get("definition") and _translated_field_missing(target_sense, "definition"):
                items.append((f"{base}|||definition", sense["definition"]))
            if sense.get("part_of_speech") and _translated_field_missing(target_sense, "part_of_speech"):
                items.append((f"{base}|||part_of_speech", sense["part_of_speech"]))
            if (sense.get("example") or {}).get("translation") and _translated_field_missing(target_sense, "example.translation"):
                items.append((f"{base}|||example.translation", sense["example"]["translation"]))
    return items


def _apply_translations(en_data: dict, target_data: dict, translated_map: dict[str, str]) -> dict:
    """Merge translated fields back into target_data (modifies in place, returns target_data)."""
    for flat_key, value in translated_map.items():
        word, s_idx_str, field = flat_key.split("|||")
        s_idx = int(s_idx_str)

        if word not in target_data:
            target_data[word] = []

        while len(target_data[word]) <= s_idx:
            src_sense = _copy_source_sense(en_data[word][len(target_data[word])])
            target_data[word].append(src_sense)

        sense = target_data[word][s_idx]
        source_sense = en_data[word][s_idx]
        sense["source_definition"] = source_sense.get("definition", "")
        sense["source_part_of_speech"] = source_sense.get("part_of_speech", "")
        if field == "example.translation":
            sense.setdefault("example", {})["translation"] = value
        else:
            sense[field] = value

    return target_data


def translate_vocab_memory(
    lang: str,
    llm,
    dry_run: bool = False,
    *,
    fallback_llm=None,
    memory: TranslationMemory | None = None,
) -> None:
    artifact_root = Path(__file__).resolve().parents[1] / "artifacts"
    vocab_dir = artifact_root / "vocab_memory"
    src_path = vocab_dir / "global_vocab_memory.json"
    dst_path = vocab_dir / f"global_vocab_memory_{lang}.json"

    if not src_path.exists():
        print(f"❌ Source file not found: {src_path}")
        sys.exit(1)

    with open(src_path, encoding="utf-8") as f:
        en_data = json.load(f)

    target_data: dict = {}
    if dst_path.exists():
        with open(dst_path, encoding="utf-8") as f:
            target_data = json.load(f)
        print(f"📂 Loaded existing {dst_path.name} ({len(target_data)} words already translated)")
        if _ensure_source_fields(en_data, target_data) and not dry_run:
            atomic_write_json(dst_path, target_data)
            print("  🔖 Added missing source_definition/source_part_of_speech fields.")
    else:
        print(f"🆕 No existing {lang} file — full translation run")

    pending = _collect_pending(en_data, target_data)
    total = len(pending)

    if total == 0:
        print(f"✅ Nothing to translate — {dst_path.name} is up to date.")
        return

    pos_count = sum(1 for k, _ in pending if k.endswith("|||part_of_speech"))
    other_count = total - pos_count
    print(
        f"🔍 {total} string(s) to translate: {other_count} definitions/examples, "
        f"{pos_count} part-of-speech (will deduplicate)\n"
    )

    if dry_run:
        for key, text in pending[:20]:
            word, s_idx, field = key.split("|||")
            print(f"  [{word}][{s_idx}][{field}] {text!r}")
        if total > 20:
            print(f"  ... and {total - 20} more")
        unique_pos = {text for key, text in pending if key.endswith("|||part_of_speech")}
        unique_other = {text.strip() for key, text in pending if not key.endswith("|||part_of_speech") and text.strip()}
        print(
            f"\n[dry-run] {len(unique_other)} unique definitions/examples (from {other_count}) + "
            f"{len(unique_pos)} unique POS labels (≈{(len(unique_other) + BATCH_SIZE - 1) // BATCH_SIZE + 1} calls total)."
        )
        print("[dry-run] File not modified.")
        return

    mem = memory if memory is not None else TranslationMemory.load(lang, default_memory_path(artifact_root, lang))

    # Step 1: translate unique POS labels once
    pos_lookup = _build_pos_lookup(llm, lang, pending, fallback_llm=fallback_llm, memory=mem)
    pos_map = {
        key: pos_lookup[text.strip()]
        for key, text in pending
        if key.endswith("|||part_of_speech") and text.strip() in pos_lookup
    }
    if pos_map:
        _apply_translations(en_data, target_data, pos_map)

    # Step 2: translate unique definitions and example sentences (reusing memory from lesson JSONs!)
    other_items = [(key, text) for key, text in pending if not key.endswith("|||part_of_speech")]
    unique_other_texts = [text for _, text in other_items]
    other_lookup = _translate_unique_strings(
        llm,
        lang,
        unique_other_texts,
        mode="general",
        prefix="t",
        fallback_llm=fallback_llm,
        memory=mem,
        batch_size=BATCH_SIZE,
    )

    translated_map: dict[str, str] = {}
    for flat_key, raw_text in other_items:
        norm = raw_text.strip()
        if norm in other_lookup:
            translated_map[flat_key] = other_lookup[norm]
        if len(translated_map) >= SAVE_EVERY:
            _apply_translations(en_data, target_data, translated_map)
            translated_map = {}
            atomic_write_json(dst_path, target_data)
            saved_count = sum(len(v) for v in target_data.values())
            print(f"  💾 Saved ({saved_count} total word-senses in file)")

    if translated_map or pos_map:
        _apply_translations(en_data, target_data, translated_map)
        atomic_write_json(dst_path, target_data)
    mem.save()

    final_count = sum(len(v) for v in target_data.values())
    print(f"\n✨ Done — {final_count} word-senses in {dst_path.name}")


def main():
    parser = argparse.ArgumentParser(description="Translate global_vocab_memory.json to a target language")
    parser.add_argument("--lang", required=True, help=f"Target language code: {', '.join(sorted(LANG_META))}")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be translated without writing")
    args = parser.parse_args()

    if args.lang not in LANG_META:
        print(f"❌ Unknown language '{args.lang}'. Supported: {', '.join(LANG_META.keys())}")
        sys.exit(1)

    llm = None if args.dry_run else LLMFactory.create_provider()
    fallback_llm = None if args.dry_run else LLMFactory.create_fallback_provider()
    translate_vocab_memory(args.lang, llm, dry_run=args.dry_run, fallback_llm=fallback_llm)
    if llm is not None:
        _print_usage_report(f"Primary LLM [{args.lang}]", llm)
    if fallback_llm is not None:
        _print_usage_report(f"Fallback LLM [{args.lang}]", fallback_llm)


if __name__ == "__main__":
    main()
