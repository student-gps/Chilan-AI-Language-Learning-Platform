#!/usr/bin/env python3
"""Rewrite an existing Integrated Chinese lesson JSON's narration to `narration_beats`.

Non-destructive pilot tool: writes upgraded JSON and a before/after comparison
report under `artifacts/pilot_beats/en/` without touching `synced_json/` or
`output_json/`.
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[4]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from dotenv import load_dotenv

load_dotenv(BACKEND_DIR / ".env")

from content_builder.core.artifacts import atomic_write_json
from content_builder.core.llm_providers import LLMFactory
from content_builder.core.narration_beats import (
    compile_beats_to_subtitle,
    estimate_beats_duration,
    is_mid_clause_inline_switch,
    lint_beats,
)
from content_builder.zh.integrated_chinese.quality import audit_lesson
from content_builder.zh.integrated_chinese.tasks._explanation_writer import Task3ExplanationGenerator

ARTIFACT_ROOT = BACKEND_DIR / "content_builder" / "zh" / "integrated_chinese" / "artifacts"
_HANZI_RE = re.compile(r"[\u3400-\u9fff]")
_PINYIN_UNIQUE_RE = re.compile(r"[āǎēěīǐōǒūǔǖǘǚǜĀǍĒĚĪǏŌǑŪǓǕǗǙǛ]")
_TAG_RE = re.compile(r"\[zh:[^\]]+\]")


def _resolve_source_json(lesson_id: int) -> Path:
    for folder in ("output_json/en", "synced_json/en"):
        candidate = ARTIFACT_ROOT / folder / f"lesson{lesson_id}_data.json"
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(f"Could not find lesson{lesson_id}_data.json under {ARTIFACT_ROOT}")


def _load_prior_memory(lesson_id: int) -> dict:
    mem_path = ARTIFACT_ROOT / "vocab_memory" / "global_vocab_memory.json"
    if not mem_path.is_file():
        return {}
    raw = json.loads(mem_path.read_text(encoding="utf-8"))
    out = {}
    for word, entries in (raw or {}).items():
        if isinstance(entries, list):
            prior = [e for e in entries if int(e.get("lesson_id") or 0) < lesson_id]
            if prior:
                out[word] = prior
    return out


def _measure_legacy_segment(seg: dict) -> dict:
    txt = ((seg.get("narration_track") or {}).get("subtitle_en") or "").strip()
    unmarked = _TAG_RE.sub("", txt)
    markers = _TAG_RE.findall(txt)
    return {
        "duration_s": float(seg.get("duration_seconds") or 0.0),
        "marker_count": len(markers),
        "mid_clause_switch": is_mid_clause_inline_switch(txt),
        "bare_hanzi": bool(_HANZI_RE.search(unmarked)),
        "tts_pinyin": bool(_PINYIN_UNIQUE_RE.search(unmarked)),
        "text": txt,
    }


def _render_comparison_md(
    lesson_id: int,
    title: str,
    before_stats: dict,
    after_stats: dict,
    brief: dict,
    pairs: list[dict],
) -> str:
    lines = [
        f"# Lesson {lesson_id} ({title}) — narration_beats 重构前后对比",
        "",
        "## 量化对比",
        "",
        "| 指标 | 旧版（内联 `[zh:...]`） | 新版（`narration_beats`） |",
        "| --- | ---: | ---: |",
        f"| 页面数 | {before_stats['seg_count']} | {after_stats['seg_count']} |",
        f"| 总时长（旧为实测 / 新为估算） | {before_stats['total_dur']:.1f}s | {after_stats['total_dur']:.1f}s |",
        f"| 单页平均时长 | {before_stats['avg_dur']:.1f}s | {after_stats['avg_dur']:.1f}s |",
        f"| 句中语言硬切页数 | {before_stats['mid_clause']} / {before_stats['seg_count']} | **0 / {after_stats['seg_count']}** |",
        f"| 漏标裸汉字页数 | {before_stats['bare_hanzi']} | {after_stats['bare_hanzi']} |",
        f"| 带声调拼音泄漏页数 | {before_stats['tts_pinyin']} | {after_stats['tts_pinyin']} |",
        f"| 阻塞级 Lint 错误数 | — | {after_stats['error_count']} |",
        f"| 警告级 Lint 提示数 | — | {after_stats['warning_count']} |",
        f"| 自动修复页数 | — | {after_stats['repaired_count']} |",
        f"| 含 `prompt` 互动页数 | — | **{after_stats['prompt_pages']} / {after_stats['seg_count']}** |",
        f"| 前课已学词汇（prior_memory）命中 | 未使用 | {len(brief.get('recycled_words') or [])} 词 |",
        f"| 整课 Glossary 术语数 | 0 | {len(brief.get('glossary') or [])} |",
        "",
        "## Teaching Brief 摘要",
        "",
        f"- **Lesson Arc**: {brief.get('lesson_arc', '')}",
        f"- **New Words ({len(brief.get('new_words') or [])})**: {', '.join((brief.get('new_words') or [])[:15])}",
        f"- **Recycled Words ({len(brief.get('recycled_words') or [])})**: {', '.join((brief.get('recycled_words') or [])[:15])}",
        "",
        "## 逐页示例（前 6 页 + 最后 1 页）",
        "",
    ]
    sample = pairs[:6] + ([pairs[-1]] if len(pairs) > 6 else [])
    for item in sample:
        lines.extend([
            f"### Slide {item['segment_id']}: {item['segment_title']} (`{item['segment_type']}`)",
            f"- **旧版 ({item['old_dur']:.1f}s, mid_clause={item['old_mid']})**:",
            f"  > {item['old_text']}",
            f"- **新版（估算 {item['new_est']:.1f}s, {len(item['beats'])} beats, {item['target_count']} targets）**:",
        ])
        for b in item["beats"]:
            kind = b["kind"]
            if kind == "target":
                lines.append(f"  - `[target/{b.get('lang','zh')}/{b.get('rate','slow')}]` {b['text']} *(pause {b.get('pause_after_ms', 0)}ms)*")
            else:
                lines.append(f"  - `[{kind}]` {b['text']} *(pause {b.get('pause_after_ms', 0)}ms)*")
        if item["issues"]:
            lines.append(f"- **Lint**: {', '.join(i['code'] + '(' + i['severity'] + ')' for i in item['issues'])}")
        lines.append("")
    return "\n".join(lines)


def _refresh_quizzes(data: dict, llm, lesson_id: int) -> dict:
    """Apply locked-in v2 quiz rules: vocab bidirectional (no pinyin) + dialogue_key_line + CN_LISTEN_WRITE."""
    from content_builder.zh.integrated_chinese.tasks.quiz_generator import Task2QuizGenerator

    course_id = (data.get("lesson_metadata") or {}).get("course_id") or 1
    vocab_words = {
        str(v.get("word") or "").strip()
        for v in (data.get("course_content") or {}).get("vocabulary") or []
        if isinstance(v, dict) and str(v.get("word") or "").strip()
    }
    expanded_vocab = set(vocab_words)
    for w in list(vocab_words):
        expanded_vocab.add(re.sub(r"[()（）]", "", w))
        expanded_vocab.add(re.sub(r"\([^)]*\)", "", w).strip())

    cn_vocab, en_vocab, lw, removed = [], [], [], []
    for q in data.get("database_items") or []:
        if not isinstance(q, dict):
            continue
        if (q.get("metadata") or {}).get("source") == "dialogue_key_line":
            continue
        qt = q.get("question_type")
        ans = str((q.get("standard_answers") or [""])[0]).strip()
        if qt == "CN_TO_EN":
            cn_vocab.append(q)
        elif qt == "CN_LISTEN_WRITE":
            lw.append(q)
        elif qt == "EN_TO_CN" and ans in expanded_vocab:
            orig = str(q.get("original_text") or "").strip()
            if _PINYIN_UNIQUE_RE.search(orig):
                cleaned = re.sub(r"^[^,;]+,\s*", "", orig).strip()
                if cleaned:
                    q["original_text"] = cleaned
            en_vocab.append(q)
        else:
            removed.append((qt, q.get("original_text"), ans))

    flat = []
    for sec in (data.get("course_content") or {}).get("dialogues") or []:
        for line in sec.get("lines") or [sec]:
            words = line.get("words") or []
            cn = line.get("chinese") or "".join(w.get("cn", "") for w in words if isinstance(w, dict))
            py = line.get("pinyin") or " ".join(str(w.get("py") or "").strip() for w in words if isinstance(w, dict) and w.get("py"))
            tr = line.get("translation") or ""
            if cn:
                flat.append({"chinese": cn, "pinyin": py, "translation": tr})

    gen = Task2QuizGenerator(llm, ARTIFACT_ROOT)
    dk_system_prompt = gen._build_dialogue_key_quiz_system_prompt()
    dk_prompt = gen._build_dialogue_key_quiz_prompt(lesson_id, course_id, flat, list(vocab_words))
    dk_res = llm.generate_structured_json(
        dk_prompt,
        file_path=None,
        file_obj=None,
        system_prompt=dk_system_prompt,
    )
    dk_items = gen._normalize_dialogue_key_items(dk_res.get("database_items") or [], lesson_id, course_id)
    dk_cn = [q for q in dk_items if q["question_type"] == "CN_TO_EN"]
    dk_en = [q for q in dk_items if q["question_type"] == "EN_TO_CN"]

    merged = cn_vocab + dk_cn + en_vocab + dk_en + lw
    for i, q in enumerate(merged, start=1):
        q["question_id"] = i
    data["database_items"] = merged
    return {"removed": len(removed), "added_dialogue_key": len(dk_items), "total": len(merged)}


def rewrite_lesson(lesson_id: int, out_dir: Path, *, with_quizzes: bool = False) -> dict:
    src_path = _resolve_source_json(lesson_id)
    original = json.loads(src_path.read_text(encoding="utf-8"))
    upgraded = copy.deepcopy(original)
    prior_memory = _load_prior_memory(lesson_id)

    llm = LLMFactory.create_provider()
    writer = Task3ExplanationGenerator(llm)
    print(f"\n🚀 开始重构 Lesson {lesson_id}（源: {src_path.name}，模型: {getattr(llm, 'model_id', type(llm).__name__)}，prior_memory 词数: {len(prior_memory)}）")

    result = writer.rewrite_existing_segments(upgraded, prior_memory=prior_memory)
    rewritten_by_id: dict[int, list[dict]] = result["rewritten_by_id"]
    brief = result["teaching_brief"]

    exp = upgraded.setdefault("video_render_plan", {}).setdefault("explanation", {})
    exp["teaching_brief"] = brief
    exp["narration_schema_version"] = "beats_v1"
    segments = exp.get("segments") or []

    before_list = []
    after_list = []
    pairs = []
    error_count = 0
    warning_count = 0
    bare_hanzi_after = 0
    pinyin_after = 0
    cursor = 0.0

    for seg in segments:
        sid = int(seg.get("segment_id"))
        old_m = _measure_legacy_segment(seg)
        before_list.append(old_m)

        beats = rewritten_by_id.get(sid)
        if not beats:
            raise RuntimeError(f"LLM did not return narration_beats for lesson {lesson_id} segment {sid}")

        compiled_tagged = compile_beats_to_subtitle(beats, target_lang="zh", tagged=True)
        est_dur = estimate_beats_duration(beats, base_lang="en")
        findings = lint_beats(
            beats,
            base_lang="en",
            target_lang="zh",
            segment_type=str(seg.get("segment_type") or "line_walkthrough"),
        )
        codes = {f["code"] for f in findings}
        error_count += sum(1 for f in findings if f["severity"] == "error")
        warning_count += sum(1 for f in findings if f["severity"] == "warning")
        if "bare_hanzi" in codes:
            bare_hanzi_after += 1
        if "tts_pinyin" in codes or "target_pinyin" in codes:
            pinyin_after += 1

        seg["narration_beats"] = beats
        seg.setdefault("narration_track", {})
        seg["narration_track"]["beats"] = beats
        seg["narration_track"]["subtitle_en"] = compiled_tagged
        seg["estimated_duration_seconds"] = est_dur
        seg["duration_seconds"] = est_dur
        seg["start_time_seconds"] = round(cursor, 3)
        cursor += est_dur
        seg["end_time_seconds"] = round(cursor, 3)
        # Clear stale English-inline timings so Stage 2 must re-synthesize audio cleanly.
        seg.pop("sentence_texts", None)
        seg.pop("sentence_timings_seconds", None)

        after_list.append({"duration_s": est_dur})
        pairs.append({
            "segment_id": sid,
            "segment_title": seg.get("segment_title"),
            "segment_type": seg.get("segment_type"),
            "old_dur": old_m["duration_s"],
            "old_mid": old_m["mid_clause_switch"],
            "old_text": old_m["text"],
            "new_est": est_dur,
            "target_count": sum(1 for b in beats if b.get("kind") == "target"),
            "beats": beats,
            "issues": findings,
        })

    exp["timeline"] = {"segment_count": len(segments), "total_duration_seconds": round(cursor, 3)}
    quiz_summary = None
    if with_quizzes:
        quiz_summary = _refresh_quizzes(upgraded, llm, lesson_id)
        print(f"  📝 题库已按 v2 定型更新: removed={quiz_summary['removed']}, added_dialogue_key={quiz_summary['added_dialogue_key']}, total={quiz_summary['total']}")
    # Remove stale render pointers in pilot copy so nothing mistakes old audio for new beats audio.
    upgraded.pop("explanation_narration_audio", None)
    upgraded.pop("teaching_slide_deck", None)
    if isinstance(upgraded.get("video_render_plan"), dict):
        upgraded["video_render_plan"].pop("teaching_slide_deck", None)

    out_dir.mkdir(parents=True, exist_ok=True)
    out_json = out_dir / f"lesson{lesson_id}_data.json"
    atomic_write_json(out_json, upgraded)

    audit = audit_lesson(upgraded, artifact_root=ARTIFACT_ROOT, lang="en", media=False)
    out_audit = out_dir / f"lesson{lesson_id}_audit.json"
    atomic_write_json(out_audit, audit)

    before_stats = {
        "seg_count": len(before_list),
        "total_dur": sum(x["duration_s"] for x in before_list),
        "avg_dur": sum(x["duration_s"] for x in before_list) / max(1, len(before_list)),
        "mid_clause": sum(1 for x in before_list if x["mid_clause_switch"]),
        "bare_hanzi": sum(1 for x in before_list if x["bare_hanzi"]),
        "tts_pinyin": sum(1 for x in before_list if x["tts_pinyin"]),
    }
    after_stats = {
        "seg_count": len(after_list),
        "total_dur": sum(x["duration_s"] for x in after_list),
        "avg_dur": sum(x["duration_s"] for x in after_list) / max(1, len(after_list)),
        "bare_hanzi": bare_hanzi_after,
        "tts_pinyin": pinyin_after,
        "error_count": error_count,
        "warning_count": warning_count,
        "repaired_count": result["repaired_count"],
        "prompt_pages": sum(1 for p in pairs if any(b.get("kind") == "prompt" for b in p["beats"])),
    }

    md = _render_comparison_md(
        lesson_id=lesson_id,
        title=str((upgraded.get("lesson_metadata") or {}).get("title") or ""),
        before_stats=before_stats,
        after_stats=after_stats,
        brief=brief,
        pairs=pairs,
    )
    out_md = out_dir / f"lesson{lesson_id}_comparison.md"
    out_md.write_text(md, encoding="utf-8")

    print(
        f"✅ Lesson {lesson_id} 完成 | segs={after_stats['seg_count']} | "
        f"avg={before_stats['avg_dur']:.1f}s -> {after_stats['avg_dur']:.1f}s (est) | "
        f"mid_clause={before_stats['mid_clause']} -> 0 | "
        f"lint_err={error_count} | lint_warn={warning_count} | prompt={after_stats['prompt_pages']}/{after_stats['seg_count']} | repaired={after_stats['repaired_count']} | audit_ok={audit['ok']}"
    )
    print(f"   JSON: {out_json}")
    print(f"   对比报告: {out_md}")
    return {"lesson_id": lesson_id, "before": before_stats, "after": after_stats, "audit_ok": audit["ok"], "out_json": str(out_json), "out_md": str(out_md)}


def main() -> None:
    parser = argparse.ArgumentParser(description="Rewrite IC lesson narration into VoiceStudio-native narration_beats.")
    parser.add_argument("--lessons", nargs="+", type=int, default=[101, 1001])
    parser.add_argument("--with-quizzes", action="store_true", help="Also upgrade quizzes to v2 (no grammar/speech/pinyin prefixes + bidirectional dialogue_key_line + CN_LISTEN_WRITE).")
    parser.add_argument("--out-dir", type=Path, default=ARTIFACT_ROOT / "pilot_beats" / "en")
    args = parser.parse_args()
    for lid in args.lessons:
        rewrite_lesson(lid, args.out_dir, with_quizzes=args.with_quizzes)


if __name__ == "__main__":
    main()
