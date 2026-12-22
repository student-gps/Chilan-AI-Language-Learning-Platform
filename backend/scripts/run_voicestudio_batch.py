#!/usr/bin/env python3
"""Unified VoiceStudio / OmniVoice runner for local Windows & Google Colab Pro.

Examples:
  # 1. Inspect local VoiceStudio health and voice profile status
  python backend/scripts/run_voicestudio_batch.py --check

  # 2. Generate the 6 teaching stress-test probe clips for AB listening
  python backend/scripts/run_voicestudio_batch.py --probe

  # 3. Upload local WAVs from voice_profiles/ into local VoiceStudio Desktop
  python backend/scripts/run_voicestudio_batch.py --sync-profiles

  # 4. Re-render 15-language Intro narration (local HTTP or Colab inprocess)
  python backend/scripts/run_voicestudio_batch.py --task intro --lang all --force

  # 5. Re-render MNN Japanese 6-role lesson audio + Chinese-explaining-Japanese narration
  python backend/scripts/run_voicestudio_batch.py --task mnn-dialogue --start 1 --end 74 --force
  python backend/scripts/run_voicestudio_batch.py --task mnn-narration --start 1 --end 74 --force

  # 6. Re-render Integrated Chinese multi-role Chinese dialogue + 14-language narration
  python backend/scripts/run_voicestudio_batch.py --task ic-dialogue --include-synced --force
  python backend/scripts/run_voicestudio_batch.py --task ic-narration --lang fr --include-synced --force
  python backend/scripts/run_voicestudio_batch.py --task ic-narration --lang all --include-synced --force

  # 7. Render New Concept English narration (Chinese explaining English)
  python backend/scripts/run_voicestudio_batch.py --task nce-narration --force
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

load_dotenv(BACKEND_DIR / ".env")

from content_builder.core.artifacts import apply_narration_timings, atomic_write_json, narration_fingerprint
from content_builder.core.paths import default_paths
from content_builder.core.voicestudio_client import VoiceProfileRegistry, VoiceStudioClient

IC_ALL_LANGS = ("en", "ar", "de", "es", "fr", "hi", "id", "it", "ja", "ko", "ms", "pt", "ru", "th", "vi")

ANCHOR_DERIVATION_SCRIPTS: dict[str, str] = {
    "en": "Welcome back to today's lesson. We will break down the key dialogue line by line and practice natural pronunciation.",
    "fr": "Bonjour et bienvenue dans cette nouvelle leçon. Nous allons étudier ensemble les expressions clés de ce dialogue.",
    "de": "Willkommen zurück zu unserer heutigen Lektion. Wir gehen den Dialog Schritt für Schritt durch und üben die Aussprache.",
    "es": "Bienvenido de nuevo a la lección de hoy. Vamos a analizar el diálogo paso a paso y practicar una pronunciación natural.",
    "ja": "こんにちは。今日のレッスンへようこそ。大切な文型と自然な発音を一緒に練習しましょう。",
    "ko": "안녕하세요. 오늘 수업에 오신 것을 환영합니다. 핵심 표현과 자연스러운 발음을 차근차근 연습해 보겠습니다.",
    "it": "Bentornato alla lezione di oggi. Analizzeremo insieme il dialogo passo dopo passo e faremo pratica con la pronuncia.",
    "pt": "Bem-vindo de volta à aula de hoje. Vamos analisar o diálogo passo a passo e praticar uma pronúncia natural.",
    "ru": "Добро пожаловать на сегодняшний урок. Мы шаг за шагом разберём диалог и потренируем естественное произношение.",
    "ar": "مرحباً بكم في درس اليوم، سنتعلم معاً المفردات الأساسية والجمل المهمة بطريقة واضحة وبسيطة.",
    "th": "สวัสดีครับ ยินดีต้อนรับสู่บทเรียนวันนี้ เราจะมาเรียนรู้คำศัพท์และประโยคสำคัญไปทีละขั้นตอนครับ",
    "vi": "Chào mừng bạn đến với bài học hôm nay. Chúng ta sẽ cùng phân tích từng câu thoại và luyện phát âm thật tự nhiên.",
    "id": "Selamat datang kembali di pelajaran hari ini. Kita akan mempelajari dialog langkah demi langkah dan berlatih pelafalan alami.",
    "ms": "Selamat kembali ke pelajaran hari ini. Kita akan meneliti dialog langkah demi langkah dan melatih sebutan yang semula jadi.",
    "hi": "आज के पाठ में आपका फिर से स्वागत है। हम संवाद को एक-एक वाक्य करके समझेंगे और स्वाभाविक उच्चारण का अभ्यास करेंगे।",
}

PROBE_CASES = [
    {
        "id": "01_nce_zh_en_mixed",
        "kind": "narration",
        "lang": "zh",
        "mixed_mode": "single_pass",
        "text": "这一课的场景很简单：有人捡到一个手提包，想礼貌地询问是不是对方的。英语里先用 Excuse me 来引起注意，比直接问问题更自然。",
    },
    {
        "id": "02_mnn_zh_ja_single_kana",
        "kind": "narration",
        "lang": "zh",
        "mixed_mode": "chunk_concat",
        "text": "结构是‘名词1 [ja:は] 名词2 [ja:です]’。助词 [ja:は] 在这里提示主语，发音是 [ja:わ]。",
    },
    {
        "id": "03_mnn_zh_ja_kanji",
        "kind": "narration",
        "lang": "zh",
        "mixed_mode": "chunk_concat",
        "text": "我们用动词的辞书形加上 [ja:こと]，所以 [ja:留学すること] 就等于‘留学这件事’。",
    },
    {
        "id": "04_ic_en_zh_single_char",
        "kind": "narration",
        "lang": "en",
        "mixed_mode": "chunk_concat",
        "text": "Let's look closer at the word [zh:寒假]. The first character [zh:寒] means cold, and the second character [zh:假] means vacation or holiday.",
    },
    {
        "id": "05_ic_th_zh_mixed",
        "kind": "narration",
        "lang": "th",
        "mixed_mode": "chunk_concat",
        "text": "มาเริ่มบทเรียนใหม่ของเราเกี่ยวกับเรื่องการเดินทางกันครับ หวังเผิงถามว่า [zh:李友，寒假你回家吗？]",
    },
    {
        "id": "06_ic_ar_zh_mixed",
        "kind": "narration",
        "lang": "ar",
        "mixed_mode": "chunk_concat",
        "text": "لنبدأ درسنا الجديد عن المواصلات. يسأل وانغ بنغ: [zh:李友，寒假你回家吗？]",
    },
    {
        "id": "07_mnn_dialogue_ja_keita",
        "kind": "direct",
        "voice": "chilan_ja_keita",
        "lang": "ja",
        "speed": 0.9,
        "text": "はじめまして。マイク・ミラーです。アメリカから来ました。どうぞよろしく。",
    },
    {
        "id": "08_ic_dialogue_zh_wangpeng",
        "kind": "direct",
        "voice": "chilan_zh_wangpeng",
        "lang": "zh",
        "speed": 0.94,
        "text": "李友，寒假你回家吗？我打算坐飞机回北京看我父母。",
    },
]


def _extract_lesson_num(path: Path) -> int:
    nums = re.findall(r"\d+", path.stem)
    return int(nums[0]) if nums else 0


def _apply_runtime_env(args: argparse.Namespace) -> None:
    os.environ["TTS_FORCE_PROVIDER"] = "voicestudio"
    os.environ["TTS_EXPLANATION_PROVIDER"] = "voicestudio"
    os.environ["TTS_LESSON_AUDIO_PROVIDER"] = "voicestudio"
    os.environ["TTS_DIALOGUE_PROVIDER"] = "voicestudio"
    os.environ["TTS_VOICESTUDIO_MODE"] = args.mode
    if args.base_url:
        os.environ["TTS_VOICESTUDIO_BASE_URL"] = args.base_url
    if args.model:
        os.environ["TTS_VOICESTUDIO_MODEL"] = args.model
    if args.num_step:
        os.environ["TTS_VOICESTUDIO_NUM_STEP"] = str(args.num_step)
    if args.mixed_mode:
        os.environ["TTS_VOICESTUDIO_MIXED_MODE"] = args.mixed_mode
    if args.base_speed is not None:
        os.environ["TTS_VOICESTUDIO_BASE_SPEED"] = str(args.base_speed)
    if args.target_speed_zh is not None:
        os.environ["TTS_VOICESTUDIO_TARGET_SPEED_ZH"] = str(args.target_speed_zh)
    if args.target_speed_ja is not None:
        os.environ["TTS_VOICESTUDIO_TARGET_SPEED_JA"] = str(args.target_speed_ja)
    if args.qa_log:
        os.environ["TTS_VOICESTUDIO_QA_LOG_PATH"] = str(args.qa_log)


def cmd_derive_from_anchor(anchor_profile: str, force: bool) -> None:
    """Derive same-timbre reference WAV + TXT for all 14 non-zh learner languages from one Mandarin anchor."""
    registry = VoiceProfileRegistry()
    client = VoiceStudioClient(registry=registry)
    anchor_spec = registry.resolve(anchor_profile, language="zh")
    ref_wav = anchor_spec.resolved_ref_audio_path(registry.profiles_dir)
    if client.mode == "inprocess" and not ref_wav:
        raise SystemExit(
            f"Anchor WAV not found for '{anchor_profile}'. Place {anchor_profile}.wav + .txt in {registry.profiles_dir}"
        )
    registry.profiles_dir.mkdir(parents=True, exist_ok=True)
    print(f"Deriving same-timbre learner-language reference clips from anchor '{anchor_spec.profile_key}'...")
    for idx, (lang, script) in enumerate(ANCHOR_DERIVATION_SCRIPTS.items(), start=1):
        target_key = f"chilan_narrator_{lang}"
        out_wav = registry.profiles_dir / f"{target_key}.wav"
        out_txt = registry.profiles_dir / f"{target_key}.txt"
        if out_wav.is_file() and out_txt.is_file() and not force:
            print(f"  [SKIP] {out_wav.name} already exists (use --force to overwrite)")
            continue
        meta = client.synthesize(
            script,
            out_wav,
            voice=anchor_spec,
            language=lang,
            speed=0.90,
            seed=300 + idx,
            response_format="wav",
        )
        # Pad 150ms lead + 250ms trail silence with soft fades so preprocess_prompt=False stays pop-free.
        import subprocess as _sp
        tmp_pad = out_wav.with_name(f".{out_wav.stem}.pad.wav")
        _sp.run(
            [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(out_wav),
                "-af", "afade=t=in:st=0:d=0.015,adelay=150:all=1,apad=pad_dur=0.25",
                "-ar", "24000", "-ac", "1", str(tmp_pad),
            ],
            check=True,
        )
        tmp_pad.replace(out_wav)
        out_txt.write_text(script, encoding="utf-8")
        print(f"  [OK] {out_wav.name:28s} | lang={lang} | dur={meta['duration_seconds']:.2f}s")
    print(f"\nDone! Same-timbre reference clips saved in: {registry.profiles_dir}")


def cmd_check() -> None:
    registry = VoiceProfileRegistry()
    client = VoiceStudioClient(registry=registry)
    print(f"VoiceStudio mode:   {client.mode}")
    print(f"VoiceStudio model:  {client.model}")
    print(f"Profiles config:    {registry.config_path}")
    print(f"Profiles wav dir:   {registry.profiles_dir}")
    try:
        health = client.health_check()
        print(f"Backend health:     OK ({health.get('base_url') or health.get('mode')})")
    except Exception as exc:
        print(f"Backend health:     UNREACHABLE ({exc})")
        if client.mode == "http":
            print("  Tip: Launch VoiceStudio Desktop (or run `voicestudio`) so http://127.0.0.1:3900 is active.")

    profiles = registry.list_profiles()
    cloned = 0
    for key, spec in sorted(profiles.items()):
        ref = spec.resolved_ref_audio_path(registry.profiles_dir)
        kind = f"CLONE ({ref.name})" if ref else f"DESIGN ({spec.instruct or 'default'})"
        if ref:
            cloned += 1
        print(f"  - {key:24s} | lang={spec.language or 'auto':4s} | speed={spec.speed:.2f} | {kind}")
    print(f"\nTotal profiles: {len(profiles)} ({cloned} with local WAV clone refs, {len(profiles) - cloned} using Voice Design tags).")


def cmd_sync_profiles() -> None:
    registry = VoiceProfileRegistry()
    client = VoiceStudioClient(registry=registry)
    if client.mode != "http":
        print("In-process mode reads WAV files directly from voice_profiles/; no server upload needed.")
        return
    synced = 0
    for key, spec in sorted(registry.list_profiles().items()):
        if not spec.resolved_ref_audio_path(registry.profiles_dir):
            continue
        pid = client.sync_profile_to_server(spec)
        print(f"  Synced {key} -> profile_id={pid}")
        synced += 1
    print(f"Done. Synced {synced} local WAV profile(s) to {client.base_url}.")


def cmd_probe(output_dir: Path) -> None:
    from content_builder.zh.integrated_chinese.tasks.narration_audio import Task4DExplanationNarrator

    output_dir.mkdir(parents=True, exist_ok=True)
    client = VoiceStudioClient()
    narrator = Task4DExplanationNarrator()
    narrator._voicestudio_client = client
    print(f"Running {len(PROBE_CASES)} VoiceStudio stress-test probes -> {output_dir}\n")
    for case in PROBE_CASES:
        out_path = output_dir / f"{case['id']}.mp3"
        started = time.monotonic()
        if case["kind"] == "direct":
            meta = client.synthesize(
                case["text"],
                out_path,
                voice=case["voice"],
                language=case["lang"],
                speed=case["speed"],
            )
            dur = meta["duration_seconds"]
        else:
            narrator._configure_for_lang(case["lang"])
            narrator._lang = case["lang"]
            narrator.voicestudio_mixed_mode = case["mixed_mode"]
            narrator._synthesize(case["text"], out_path)
            dur = narrator._get_audio_duration(out_path)
        elapsed = time.monotonic() - started
        print(f"  [OK] {out_path.name:34s} | audio={dur:5.2f}s | gen={elapsed:5.2f}s")
    print(f"\nProbe complete. Listen to files in: {output_dir}")


def _collect_json_files(
    artifact_root: Path,
    lang: str,
    *,
    include_synced: bool,
    start: int | None,
    end: int | None,
) -> list[Path]:
    by_name: dict[str, Path] = {}
    if include_synced:
        synced_dir = artifact_root / "synced_json" / lang
        if synced_dir.is_dir():
            for p in sorted(synced_dir.glob("lesson*_data*.json"), key=_extract_lesson_num):
                by_name[p.name] = p
    out_dir = artifact_root / "output_json" / lang
    if out_dir.is_dir():
        for p in sorted(out_dir.glob("lesson*_data*.json"), key=_extract_lesson_num):
            by_name[p.name] = p
    files = sorted(by_name.values(), key=_extract_lesson_num)
    if start is not None:
        files = [p for p in files if _extract_lesson_num(p) >= start]
    if end is not None:
        files = [p for p in files if _extract_lesson_num(p) <= end]
    return files


def cmd_intro(lang: str, force: bool) -> None:
    import generate_intro_narration as intro

    langs = list(intro.SUPPORTED_UI_LANGS) if lang == "all" else [lang]
    total = len(langs) * len(intro.SLIDE_IDS)
    done = 0
    for ui_lang in langs:
        intro.generate_language(
            ui_lang,
            overwrite=force,
            delay=0.0,
            max_retries=3,
            progress_start=done,
            progress_total=total,
        )
        done += len(intro.SLIDE_IDS)


def _render_narration_files(
    files: list[Path],
    *,
    artifact_root: Path,
    lang: str,
    duration_mode: str,
    duration_buffer: float,
    force: bool,
    zero_pad_lesson: bool = False,
) -> tuple[int, int]:
    from content_builder.zh.integrated_chinese.tasks.narration_audio import Task4DExplanationNarrator

    narrator = Task4DExplanationNarrator()
    narrator.duration_mode = duration_mode
    narrator.duration_buffer_seconds = duration_buffer

    ok, failed = 0, 0
    for idx, json_path in enumerate(files, start=1):
        lesson_id = _extract_lesson_num(json_path)
        lesson_slug = f"lesson{lesson_id:03d}" if zero_pad_lesson else f"lesson{lesson_id}"
        print(f"\n[{idx}/{len(files)}] Narration ({lang}) -> {json_path.name}")
        data = json.loads(json_path.read_text(encoding="utf-8-sig"))
        plan = (data.get("video_render_plan") or {}).get("explanation") or {}
        if not plan.get("segments"):
            print("  Skipping: no explanation segments.")
            continue
        signature = narration_fingerprint(data, lang)
        existing = data.get("explanation_narration_audio") or {}
        if not force and existing.get("status") == "ok" and existing.get("input_fingerprint") == signature and Path(existing.get("audio_file") or "").is_file():
            print("  Reusing up-to-date VoiceStudio narration.")
            ok += 1
            continue

        out_dir = artifact_root / "output_audio" / lang / f"{lesson_slug}_narration"
        result = narrator.run(plan, output_dir=out_dir, lang=lang)
        data["explanation_narration_audio"] = result
        if result.get("status") != "ok":
            print(f"  FAIL: {result.get('reason')}")
            atomic_write_json(json_path, data)
            failed += 1
            continue
        apply_narration_timings(data, result)
        result["input_fingerprint"] = signature
        atomic_write_json(json_path, data)
        print(f"  OK -> {result.get('audio_file')}")
        ok += 1
    return ok, failed


def cmd_ic_narration(args: argparse.Namespace) -> None:
    paths = default_paths()
    artifact_root = paths.backend_dir / "content_builder/zh/integrated_chinese/artifacts"
    langs = list(IC_ALL_LANGS) if args.lang == "all" else [args.lang]
    total_ok, total_fail = 0, 0
    for lang in langs:
        files = _collect_json_files(
            artifact_root,
            lang,
            include_synced=args.include_synced,
            start=args.start,
            end=args.end,
        )
        print(f"\n=== Integrated Chinese Narration [lang={lang}] ({len(files)} files) ===")
        ok, fail = _render_narration_files(
            files,
            artifact_root=artifact_root,
            lang=lang,
            duration_mode="actual",
            duration_buffer=0.5,
            force=args.force,
        )
        total_ok += ok
        total_fail += fail
    print(f"\nIC Narration finished: {total_ok} ok, {total_fail} failed.")


def cmd_ic_dialogue(args: argparse.Namespace) -> None:
    from content_builder.zh.integrated_chinese.tasks.dialogue_audio import Task4BLessonAudioRenderer

    paths = default_paths()
    artifact_root = paths.backend_dir / "content_builder/zh/integrated_chinese/artifacts"
    files = _collect_json_files(
        artifact_root,
        "en",
        include_synced=args.include_synced,
        start=args.start,
        end=args.end,
    )
    renderer = Task4BLessonAudioRenderer(provider="voicestudio")
    print(f"\n=== Integrated Chinese Dialogue Audio ({len(files)} lessons) ===")
    for idx, json_path in enumerate(files, start=1):
        lesson_id = _extract_lesson_num(json_path)
        print(f"\n[{idx}/{len(files)}] IC Dialogue -> {json_path.name}")
        data = json.loads(json_path.read_text(encoding="utf-8-sig"))
        out_dir = artifact_root / "output_audio" / f"lesson{lesson_id}"
        assets = renderer.render_sentence_audio_assets(data, output_dir=out_dir)["lesson_audio_assets"]
        data["lesson_audio_assets"] = assets
        atomic_write_json(json_path, data)
        print(f"  OK -> {len(assets.get('items', []))} lines")


def cmd_mnn_narration(args: argparse.Namespace) -> None:
    paths = default_paths()
    artifact_root = paths.backend_dir / "content_builder/ja/minna_no_nihongo/artifacts"
    lang = args.lang if args.lang != "all" else "zh"
    files = _collect_json_files(
        artifact_root,
        lang,
        include_synced=args.include_synced,
        start=args.start,
        end=args.end,
    )
    print(f"\n=== Minna no Nihongo Narration [lang={lang}] ({len(files)} lessons) ===")
    ok, fail = _render_narration_files(
        files,
        artifact_root=artifact_root,
        lang=lang,
        duration_mode="actual",
        duration_buffer=0.8,
        force=args.force,
        zero_pad_lesson=True,
    )
    print(f"\nMNN Narration finished: {ok} ok, {fail} failed.")


def cmd_mnn_dialogue(args: argparse.Namespace) -> None:
    from content_builder.ja.minna_no_nihongo.tasks.lesson_audio import MinnaNoNihongoLessonAudioRenderer

    paths = default_paths()
    artifact_root = paths.backend_dir / "content_builder/ja/minna_no_nihongo/artifacts"
    lang = args.lang if args.lang != "all" else "zh"
    files = _collect_json_files(
        artifact_root,
        lang,
        include_synced=args.include_synced,
        start=args.start,
        end=args.end,
    )
    renderer = MinnaNoNihongoLessonAudioRenderer(provider="voicestudio")
    print(f"\n=== Minna no Nihongo 6-Role Lesson Audio ({len(files)} lessons) ===")
    for idx, json_path in enumerate(files, start=1):
        lesson_id = _extract_lesson_num(json_path)
        print(f"\n[{idx}/{len(files)}] MNN Lesson Audio -> {json_path.name}")
        data = json.loads(json_path.read_text(encoding="utf-8-sig"))
        existing = data.get("lesson_audio_assets") if isinstance(data.get("lesson_audio_assets"), dict) else {}
        out_dir = artifact_root / "output_audio" / f"lesson{lesson_id:03d}"
        assets = renderer.render_sentence_audio_assets(
            data,
            output_dir=out_dir,
            dry_run=False,
            existing_assets=existing,
            reuse_existing=not args.force,
            force=args.force,
        )["lesson_audio_assets"]
        data["lesson_audio_assets"] = assets
        atomic_write_json(json_path, data)
        print(f"  OK -> {len(assets.get('items', []))} items")


def cmd_nce_narration(args: argparse.Namespace) -> None:
    paths = default_paths()
    artifact_root = paths.backend_dir / "content_builder/en/new_concept_english/artifacts"
    lang = args.lang if args.lang != "all" else "zh"
    files = _collect_json_files(
        artifact_root,
        lang,
        include_synced=args.include_synced,
        start=args.start,
        end=args.end,
    )
    print(f"\n=== New Concept English Narration [lang={lang}] ({len(files)} lessons) ===")
    ok, fail = _render_narration_files(
        files,
        artifact_root=artifact_root,
        lang=lang,
        duration_mode="actual",
        duration_buffer=0.5,
        force=args.force,
        zero_pad_lesson=True,
    )
    print(f"\nNCE Narration finished: {ok} ok, {fail} failed.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Chilan VoiceStudio / OmniVoice batch runner (local & Google Colab).")
    parser.add_argument("--check", action="store_true", help="Check VoiceStudio health and list voice profiles.")
    parser.add_argument("--sync-profiles", action="store_true", help="Upload local WAV profiles to VoiceStudio server.")
    parser.add_argument("--derive-from-anchor", default="", metavar="PROFILE", help="Derive same-timbre WAV refs for all 14 learner languages from a Mandarin anchor profile (e.g. chilan_narrator_zh).")
    parser.add_argument("--probe", action="store_true", help="Generate 8 teaching stress-test clips for AB listening.")
    parser.add_argument("--probe-dir", default=str(BACKEND_DIR.parent / "tmp" / "voicestudio_probe"))
    parser.add_argument(
        "--task",
        choices=["intro", "ic-narration", "ic-dialogue", "mnn-narration", "mnn-dialogue", "nce-narration"],
        help="Batch task to execute.",
    )
    parser.add_argument("--lang", default="zh", help="Language code or 'all'.")
    parser.add_argument("--start", type=int, default=None, help="Minimum lesson number (inclusive).")
    parser.add_argument("--end", type=int, default=None, help="Maximum lesson number (inclusive).")
    parser.add_argument("--include-synced", action="store_true", help="Also include JSONs from synced_json/.")
    parser.add_argument("--force", action="store_true", help="Regenerate even when matching audio exists.")
    parser.add_argument("--mode", choices=["http", "inprocess"], default=os.environ.get("TTS_VOICESTUDIO_MODE", "http"))
    parser.add_argument("--base-url", default=os.environ.get("TTS_VOICESTUDIO_BASE_URL", "http://127.0.0.1:3900"))
    parser.add_argument("--model", default=os.environ.get("TTS_VOICESTUDIO_MODEL", "omnivoice"))
    parser.add_argument("--num-step", type=int, default=int(os.environ.get("TTS_VOICESTUDIO_NUM_STEP", "32")))
    parser.add_argument("--mixed-mode", choices=["chunk_concat", "single_pass", ""], default="")
    parser.add_argument("--base-speed", type=float, default=None, help="Learner explanation speed multiplier (default 0.90).")
    parser.add_argument("--target-speed-zh", type=float, default=None, help="Embedded [zh:...] teaching speed multiplier on slow anchor chilan_narrator_zh_slow (default 0.90 -> ~0.72x effective).")
    parser.add_argument("--target-speed-ja", type=float, default=None, help="Embedded [ja:...] teaching speed multiplier (default 0.80).")
    parser.add_argument("--qa-log", default=os.environ.get("TTS_VOICESTUDIO_QA_LOG_PATH", ""))
    args = parser.parse_args()

    _apply_runtime_env(args)

    if args.check:
        cmd_check()
        return
    if args.derive_from_anchor:
        cmd_derive_from_anchor(args.derive_from_anchor, args.force)
        return
    if args.sync_profiles:
        cmd_sync_profiles()
        return
    if args.probe:
        cmd_probe(Path(args.probe_dir))
        return
    if not args.task:
        parser.print_help()
        return

    dispatch = {
        "intro": lambda: cmd_intro(args.lang, args.force),
        "ic-narration": lambda: cmd_ic_narration(args),
        "ic-dialogue": lambda: cmd_ic_dialogue(args),
        "mnn-narration": lambda: cmd_mnn_narration(args),
        "mnn-dialogue": lambda: cmd_mnn_dialogue(args),
        "nce-narration": lambda: cmd_nce_narration(args),
    }
    dispatch[args.task]()


if __name__ == "__main__":
    main()
