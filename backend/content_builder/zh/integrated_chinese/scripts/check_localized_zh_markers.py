import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any


BACKEND_DIR = Path(__file__).resolve().parents[4]
CONTENT_BUILDER_DIR = BACKEND_DIR / "content_builder"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from content_builder.core.narration_beats import extract_beats
from content_builder.core.paths import default_paths
from content_builder.core.pipeline import get_pipeline


ZH_MARKER_RE = re.compile(r"\[zh:[^\]]*\]")


def markers(value: Any) -> list[str]:
    return ZH_MARKER_RE.findall(value) if isinstance(value, str) else []


SKIP_PATH_PARTS = {"teaching_slide_deck", "caption_cues", "sentence_texts", "narration_beats", "beats"}


def iter_strings(value: Any, path: str = ""):
    if any(part in SKIP_PATH_PARTS for part in path.split(".")):
        return
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from iter_strings(item, f"{path}.{index}" if path else str(index))
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from iter_strings(item, f"{path}.{key}" if path else str(key))


def get_path(value: Any, path: str):
    current = value
    for part in path.split("."):
        if isinstance(current, list):
            index = int(part)
            if index >= len(current):
                return None
            current = current[index]
        elif isinstance(current, dict):
            current = current.get(part)
        else:
            return None
    return current


def localized_filename(lesson_id: str, lang: str) -> str:
    return f"lesson{lesson_id}_data.json" if lang == "en" else f"lesson{lesson_id}_data_{lang}.json"


def lesson_digits(path: Path) -> str:
    match = re.search(r"lesson(\d+)", path.stem)
    if not match:
        raise ValueError(f"Cannot parse lesson id from {path.name}")
    return str(int(match.group(1)))


def check_beats_alignment(source: dict, target: dict, label: str) -> int:
    """Verify narration_beats count, kind sequence, and target beats match English source verbatim."""
    src_segs = (source.get("video_render_plan") or {}).get("explanation", {}).get("segments") or []
    tgt_segs = (target.get("video_render_plan") or {}).get("explanation", {}).get("segments") or []
    if not any(extract_beats(seg) for seg in src_segs if isinstance(seg, dict)):
        return 0

    problems = 0
    if len(src_segs) != len(tgt_segs):
        print(f"{label}: segment count mismatch (expected {len(src_segs)}, got {len(tgt_segs)})")
        return 1

    for s_idx, (src_seg, tgt_seg) in enumerate(zip(src_segs, tgt_segs)):
        src_beats = extract_beats(src_seg)
        if not src_beats:
            continue
        tgt_beats = extract_beats(tgt_seg)
        if len(src_beats) != len(tgt_beats):
            print(f"{label}: segment {s_idx} narration_beats count mismatch (expected {len(src_beats)}, got {len(tgt_beats)})")
            problems += 1
            continue
        for b_idx, (sb, tb) in enumerate(zip(src_beats, tgt_beats)):
            if not isinstance(sb, dict) or not isinstance(tb, dict):
                print(f"{label}: segment {s_idx} beat {b_idx} invalid shape")
                problems += 1
                continue
            if sb.get("kind") != tb.get("kind"):
                print(f"{label}: segment {s_idx} beat {b_idx} kind mismatch ({sb.get('kind')!r} vs {tb.get('kind')!r})")
                problems += 1
                continue
            if sb.get("kind") == "target":
                for field in ("text", "lang", "rate"):
                    if sb.get(field) != tb.get(field):
                        print(f"{label}: segment {s_idx} target beat {b_idx}.{field} mismatch ({sb.get(field)!r} vs {tb.get(field)!r})")
                        problems += 1
            elif not str(tb.get("text") or "").strip():
                print(f"{label}: segment {s_idx} beat {b_idx} translated text is empty")
                problems += 1
    return problems


def check_language(source_dir: Path, target_dir: Path, lang: str, lesson_filter: set[str] | None = None) -> int:
    problems = 0
    for source_path in sorted(source_dir.glob("*_data*.json")):
        lesson_id = lesson_digits(source_path)
        if lesson_filter and lesson_id not in lesson_filter:
            continue
        target_path = target_dir / localized_filename(lesson_id, lang)
        if not target_path.exists():
            print(f"{lang}: missing {target_path.name}")
            problems += 1
            continue

        source = json.loads(source_path.read_text(encoding="utf-8"))
        target = json.loads(target_path.read_text(encoding="utf-8"))
        label = f"{lang}/{target_path.name}"
        problems += check_beats_alignment(source, target, label)
        for path, source_value in iter_strings(source):
            expected = markers(source_value)
            if not expected:
                continue
            actual = markers(get_path(target, path))
            if expected != actual:
                print(f"{label}: {path}")
                print(f"  expected: {expected}")
                print(f"  actual:   {actual}")
                problems += 1
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Check that localized JSON preserves narration_beats target beats and [zh:...] markers exactly."
    )
    parser.add_argument("--pipeline", default="integrated_chinese")
    parser.add_argument("--langs", nargs="+", default=["fr", "de", "ja", "vi", "ko", "ar", "hi"])
    parser.add_argument("--lessons", nargs="*", help="Optional lesson ID filter (e.g. 101 102)")
    args = parser.parse_args()

    paths = default_paths()
    pipeline = get_pipeline(args.pipeline)
    artifact_root = pipeline.artifact_root(paths)
    source_dir = artifact_root / "output_json" / "en"
    if not list(source_dir.glob("*_data*.json")):
        synced_en = artifact_root / "synced_json" / "en"
        if synced_en.exists():
            source_dir = synced_en

    lesson_filter = {str(int(x)) for x in args.lessons} if args.lessons else None

    total = 0
    for lang in args.langs:
        target_dir = artifact_root / "output_json" / lang
        if not target_dir.exists():
            print(f"{lang}: missing directory {target_dir}")
            total += 1
            continue
        count = check_language(source_dir, target_dir, lang, lesson_filter=lesson_filter)
        print(f"{lang}: {count} mismatch(es)")
        total += count
    return 1 if total else 0


if __name__ == "__main__":
    raise SystemExit(main())
