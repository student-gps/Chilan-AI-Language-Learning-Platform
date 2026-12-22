from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from content_builder.core.artifacts import narration_fingerprint
from content_builder.core.narration_beats import (
    compile_beats_to_subtitle,
    estimate_beats_duration,
    has_blocking_lint_errors,
    lint_beats,
    normalize_beats,
)
from content_builder.zh.integrated_chinese.quality import audit_lesson
from content_builder.zh.integrated_chinese.tasks.narration_audio import Task4DExplanationNarrator
from content_builder.zh.integrated_chinese.tasks.render_planner import Task4CExplanationComposer


def _write_wav(path: Path, duration: float = 0.6) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(24000)
        handle.writeframes(b"\x00\x00" * int(24000 * duration))


class NarrationBeatsCoreTests(unittest.TestCase):
    def test_normalize_and_compile_beats(self):
        beats = normalize_beats([
            {"kind": "explain", "text": "  Before asking someone's name, start politely.  ", "pause_after_ms": 260},
            {"kind": "target", "text": "[zh:请问，你贵姓？]", "rate": "slow", "pause_after_ms": 9999},
            {"kind": "prompt", "text": "Try saying it once.", "pause_after_ms": -10},
        ])
        self.assertEqual(len(beats), 3)
        self.assertEqual(beats[1]["text"], "请问，你贵姓？")
        self.assertEqual(beats[1]["lang"], "zh")
        self.assertEqual(beats[1]["pause_after_ms"], 1500)
        self.assertEqual(beats[2]["pause_after_ms"], 0)
        self.assertEqual(
            compile_beats_to_subtitle(beats, tagged=True),
            "Before asking someone's name, start politely. [zh:请问，你贵姓？] Try saying it once.",
        )
        self.assertEqual(
            compile_beats_to_subtitle(beats, tagged=False),
            "Before asking someone's name, start politely. 请问，你贵姓？ Try saying it once.",
        )

    def test_lint_catches_bare_hanzi_pinyin_and_inline_markers(self):
        bad = [
            {"kind": "explain", "text": "Say 你好 to greet people."},
            {"kind": "explain", "text": "Use nǐ hǎo in polite speech."},
            {"kind": "explain", "text": "Start with [zh:请问] here."},
            {"kind": "target", "lang": "zh", "text": "nǐ hǎo"},
        ]
        codes = {item["code"] for item in lint_beats(bad, base_lang="en", target_lang="zh")}
        self.assertTrue({"bare_hanzi", "tts_pinyin", "inline_marker_in_explain", "target_pinyin"}.issubset(codes))
        self.assertTrue(has_blocking_lint_errors(lint_beats(bad)))

    def test_lint_clean_thorough_segment_has_no_errors(self):
        good = [
            {"kind": "explain", "text": "When meeting someone new, speakers open politely with this short question.", "pause_after_ms": 260},
            {"kind": "target", "lang": "zh", "text": "请问，你贵姓？", "rate": "slow", "pause_after_ms": 380},
            {"kind": "explain", "text": "The respectful phrasing warms up the conversation right away.", "pause_after_ms": 260},
            {"kind": "explain", "text": "You can also borrow the opening phrase anytime you ask a stranger for help.", "pause_after_ms": 260},
            {"kind": "target", "lang": "zh", "text": "请问", "rate": "normal", "pause_after_ms": 360},
            {"kind": "prompt", "text": "Try saying the full polite question out loud once.", "pause_after_ms": 620},
            {"kind": "target", "lang": "zh", "text": "请问，你贵姓？", "rate": "normal", "pause_after_ms": 300},
        ]
        findings = lint_beats(good, base_lang="en", target_lang="zh", segment_type="line_walkthrough")
        self.assertEqual([f for f in findings if f["severity"] == "error"], [])
        est = estimate_beats_duration(good, base_lang="en")
        self.assertGreaterEqual(est, 18.0)
        self.assertLessEqual(est, 34.0)


class RenderPlannerAndQualityBeatsTests(unittest.TestCase):
    def test_render_planner_preserves_beats_and_compiles_subtitle(self):
        composer = Task4CExplanationComposer()
        explanation = {
            "global_config": {"teaching_style": "thorough_classroom"},
            "segments": [
                {
                    "segment_id": 1,
                    "segment_type": "line_walkthrough",
                    "source_line_refs": [1],
                    "segment_title": "Greeting",
                    "teaching_goal": "Teach hello.",
                    "narration_beats": [
                        {"kind": "explain", "text": "Start every conversation with a warm greeting.", "pause_after_ms": 260},
                        {"kind": "target", "lang": "zh", "text": "你好！", "rate": "slow", "pause_after_ms": 380},
                    ],
                    "on_screen_text": {"focus_text": "你好！", "focus_pinyin": "Nǐ hǎo!", "focus_gloss_en": "Hello!"},
                    "estimated_duration_seconds": 12,
                }
            ],
        }
        plan = composer.run({"lesson_id": 101, "course_id": 1, "title": "问候"}, explanation)
        seg = plan["segments"][0]
        self.assertEqual(len(seg["narration_beats"]), 2)
        self.assertEqual(len(seg["narration_track"]["beats"]), 2)
        self.assertEqual(seg["narration_track"]["subtitle_en"], "Start every conversation with a warm greeting. [zh:你好！]")

    def test_quality_audit_and_fingerprint_support_beats(self):
        data = {
            "workflow_version": "1.0",
            "lesson_metadata": {"lesson_id": 101, "course_id": 1, "title": "问候"},
            "course_content": {
                "dialogues": [{"role": "李友", "chinese": "你好！", "pinyin": "nǐ hǎo", "translation": "Hello!"}],
                "vocabulary": [{"word": "你好", "pinyin": "nǐ hǎo", "definition": "hello", "example_sentence": {"cn": "你好！", "py": "nǐ hǎo", "translation": "Hello!"}}],
            },
            "teaching_materials": {"grammar_sections": [{"grammar_id": "G-1", "title": "Greeting", "explanation_en": "Use this greeting.", "examples": [{"hanzi": "你好！"}]}]},
            "database_items": [{"question_id": 1, "question_type": "CN_LISTEN_WRITE", "lesson_id": 101, "course_id": 1, "original_text": "Hello!", "standard_answers": ["你好！"], "metadata": {"line_ref": 1}}],
            "video_render_plan": {"explanation": {"lesson_id": 101, "segments": [{
                "segment_id": 1, "segment_type": "line_walkthrough", "template_name": "line_focus",
                "source_line_refs": [1], "source_grammar_ids": ["G-1"], "duration_seconds": 12.0,
                "narration_beats": [
                    {"kind": "explain", "text": "Here is the standard greeting.", "pause_after_ms": 260},
                    {"kind": "target", "lang": "zh", "text": "你好！", "rate": "slow", "pause_after_ms": 380},
                ],
                "narration_track": {
                    "subtitle_en": "Here is the standard greeting. [zh:你好！]",
                    "beats": [
                        {"kind": "explain", "text": "Here is the standard greeting.", "pause_after_ms": 260},
                        {"kind": "target", "lang": "zh", "text": "你好！", "rate": "slow", "pause_after_ms": 380},
                    ],
                },
                "visual_blocks": [{"block_type": "hero_line", "content": {"focus_text": "你好！", "focus_pinyin": "nǐ hǎo", "focus_gloss_en": "Hello!"}}],
            }]}},
        }
        report = audit_lesson(data, artifact_root=Path("unused"))
        self.assertTrue(report["ok"], report["issues"])
        fp1 = narration_fingerprint(data, "en")
        data["video_render_plan"]["explanation"]["segments"][0]["narration_beats"][0]["pause_after_ms"] = 600
        fp2 = narration_fingerprint(data, "en")
        self.assertNotEqual(fp1, fp2)


class BeatNarratorSharedCacheTests(unittest.TestCase):
    def test_voicestudio_beats_share_target_cache_across_languages(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "artifacts"
            out_en = root / "output_audio" / "en" / "lesson101_narration"
            out_fr = root / "output_audio" / "fr" / "lesson101_narration"
            calls: list[tuple[str, str, str, float]] = []

            class FakeVSClient:
                model = "omnivoice"
                def recipe_metadata(self):
                    return {"model": "omnivoice", "mode": "fake"}
                def synthesize(self, text, output_path, *, voice, language, speed=0.9, model=None, response_format="mp3"):
                    calls.append((text, voice, language, speed))
                    _write_wav(Path(output_path), duration=0.5)

            env = {"TTS_FORCE_PROVIDER": "voicestudio", "TTS_VOICESTUDIO_MODEL": "omnivoice"}
            with patch.dict(os.environ, env, clear=False):
                narrator = Task4DExplanationNarrator()
                narrator._voicestudio_client = FakeVSClient()
                narrator.duration_mode = "actual"

                plan_en = {
                    "lesson_id": 101,
                    "segments": [{
                        "segment_id": 1,
                        "duration_seconds": 5.0,
                        "narration_beats": [
                            {"kind": "explain", "text": "Listen to this greeting.", "pause_after_ms": 250},
                            {"kind": "target", "lang": "zh", "text": "你好", "rate": "slow", "pause_after_ms": 350},
                        ],
                    }],
                }
                plan_fr = {
                    "lesson_id": 101,
                    "segments": [{
                        "segment_id": 1,
                        "duration_seconds": 5.0,
                        "narration_beats": [
                            {"kind": "explain", "text": "Écoutez cette salutation.", "pause_after_ms": 250},
                            {"kind": "target", "lang": "zh", "text": "你好", "rate": "slow", "pause_after_ms": 350},
                        ],
                    }],
                }

                with patch.object(narrator, "_get_audio_duration", return_value=0.5), \
                     patch.object(narrator, "_concat_audio_with_gaps", side_effect=lambda files, out, gaps_ms: _write_wav(out, 1.25)), \
                     patch.object(narrator, "_pad_to_duration", side_effect=lambda src, dst, dur: _write_wav(dst, dur)), \
                     patch.object(narrator, "_concat_audio", side_effect=lambda files, out: _write_wav(out, 1.75)):
                    res_en = narrator.run(plan_en, out_en, lang="en")
                    res_fr = narrator.run(plan_fr, out_fr, lang="fr")

                self.assertEqual(res_en["status"], "ok", res_en)
                self.assertEqual(res_fr["status"], "ok", res_fr)
                # English call: 1 explain + 1 target. French call: 1 explain ONLY (target hits shared cache!).
                zh_calls = [c for c in calls if c[2] == "zh"]
                self.assertEqual(len(zh_calls), 1, f"Expected 1 cached zh target call, got {calls}")
                self.assertEqual(res_en["segment_sentences"]["1"], ["Listen to this greeting.", "你好"])
                self.assertEqual(res_en["segment_timings"]["1"], [0.0, 0.75])
                self.assertTrue((root / "tts_target_cache" / "zh").is_dir())


class SlimQuizGeneratorTests(unittest.TestCase):
    def test_quiz_generator_skips_grammar_and_speech_and_adds_dialogue_key_lines(self):
        from content_builder.zh.integrated_chinese.tasks.quiz_generator import Task2QuizGenerator

        class FakeLLM:
            def generate_structured_json(self, prompt, file_path=None, file_obj=None, system_prompt=None):
                combined = f"{system_prompt or ''}\n{prompt}"
                if "dialogue_key_line" in combined:
                    return {
                        "database_items": [
                            {
                                "question_type": "CN_TO_EN",
                                "lesson_id": 101,
                                "course_id": 1,
                                "original_text": "请问，你贵姓？",
                                "original_pinyin": "Qǐngwèn, nǐ guìxìng?",
                                "standard_answers": ["Excuse me, what is your honorable surname?"],
                                "metadata": {"source": "dialogue_key_line"},
                            },
                            {
                                "question_type": "EN_TO_CN",
                                "lesson_id": 101,
                                "course_id": 1,
                                "original_text": "Excuse me, what is your honorable surname?",
                                "standard_answers": ["请问，你贵姓？"],
                                "metadata": {"source": "dialogue_key_line"},
                            },
                        ]
                    }
                if "CN_LISTEN_WRITE" in prompt:
                    return {
                        "database_items": [
                            {
                                "question_type": "CN_LISTEN_WRITE",
                                "lesson_id": 101,
                                "course_id": 1,
                                "original_text": "Excuse me, what is your surname?",
                                "standard_answers": ["请问，你贵姓？"],
                                "metadata": {"line_ref": 1},
                            }
                        ]
                    }
                if "database_items" in prompt:
                    return {
                        "database_items": [
                            {"question_type": "CN_TO_EN", "lesson_id": 101, "course_id": 1, "original_text": "你好", "standard_answers": ["hello"]},
                            {"question_type": "EN_TO_CN", "lesson_id": 101, "course_id": 1, "original_text": "(one's) family name is...", "standard_answers": ["姓"]},
                        ]
                    }
                return {
                    "vocabulary": [
                        {
                            "word": "你好",
                            "pinyin": "nǐ hǎo",
                            "definition": "hello",
                            "part_of_speech": "int.",
                            "example_sentence": {"cn": "你好！", "py": "nǐ hǎo", "translation": "Hello!"},
                        },
                        {
                            "word": "姓",
                            "pinyin": "xìng",
                            "definition": "(one's) family name is...",
                            "part_of_speech": "v.",
                            "example_sentence": {"cn": "我姓王。", "py": "wǒ xìng wáng", "translation": "My surname is Wang."},
                        },
                    ]
                }

        with tempfile.TemporaryDirectory() as tmp:
            gen = Task2QuizGenerator(FakeLLM(), Path(tmp))
            gen._build_grammar_extract_prompt = lambda: (_ for _ in ()).throw(AssertionError("Grammar extract must not be called"))
            gen._build_sentence_quiz_prompt = lambda *a, **kw: (_ for _ in ()).throw(AssertionError("Grammar sentence quiz must not be called"))
            gen._build_speech_quiz_prompt = lambda *a, **kw: (_ for _ in ()).throw(AssertionError("Speech quiz must not be called"))
            with patch("content_builder.zh.integrated_chinese.tasks.quiz_generator.time.sleep"):
                res = gen.run(
                    lesson_id=101,
                    course_id=1,
                    source_dialogues=[{"chinese": "请问，你贵姓？", "pinyin": "qǐngwèn, nǐ guìxìng?", "translation": "Excuse me, what is your surname?"}],
                    raw_dialogues=[{"lines": [{"words": [{"cn": "请问，", "py": "qǐngwèn"}, {"cn": "你贵姓？", "py": "nǐ guìxìng"}], "translation": "Excuse me, what is your surname?"}]}],
                )

            qtypes = {item["question_type"] for item in res["database_items"]}
            self.assertEqual(qtypes, {"CN_TO_EN", "EN_TO_CN", "CN_LISTEN_WRITE"})
            self.assertEqual(res["grammar_practice"], [])
            # Verify dialogue key lines tagged and present in both directions
            dk_types = {i["question_type"] for i in res["database_items"] if (i.get("metadata") or {}).get("source") == "dialogue_key_line"}
            self.assertEqual(dk_types, {"CN_TO_EN", "EN_TO_CN"})
            # Verify EN_TO_CN vocab prompt does NOT get pinyin prepended
            en_vocab = next(i for i in res["database_items"] if i["question_type"] == "EN_TO_CN" and i["standard_answers"] == ["姓"])
            self.assertEqual(en_vocab["original_text"], "(one's) family name is...")


class PromptCacheLayoutTests(unittest.TestCase):
    def test_deepseek_provider_sends_system_message_and_records_cache_miss(self):
        import types
        from content_builder.core.llm_providers import DeepSeekProvider

        fake_openai_mod = types.ModuleType("openai")
        captured = {}

        class FakeCompletions:
            def create(self, **kwargs):
                captured.update(kwargs)
                usage = types.SimpleNamespace(
                    prompt_tokens=1000,
                    completion_tokens=200,
                    total_tokens=1200,
                    prompt_cache_hit_tokens=640,
                    prompt_cache_miss_tokens=360,
                )
                msg = types.SimpleNamespace(content='{"ok": true}')
                return types.SimpleNamespace(usage=usage, choices=[types.SimpleNamespace(message=msg)])

        class FakeOpenAI:
            def __init__(self, **kwargs):
                self.chat = types.SimpleNamespace(completions=FakeCompletions())

        fake_openai_mod.OpenAI = FakeOpenAI
        with patch.dict(sys.modules, {"openai": fake_openai_mod}):
            provider = DeepSeekProvider(api_key="test-key", model_id="deepseek-chat")

        res = provider.generate_structured_json("user payload", system_prompt="static system")
        self.assertEqual(res, {"ok": True})
        self.assertEqual(
            captured["messages"],
            [
                {"role": "system", "content": "static system"},
                {"role": "user", "content": "user payload"},
            ],
        )
        meta = provider.get_usage_summary()["items"][0]["meta"]
        self.assertEqual(meta["prompt_cache_hit_tokens"], 640)
        self.assertEqual(meta["prompt_cache_miss_tokens"], 360)

        captured.clear()
        provider.generate_structured_json("only user")
        self.assertEqual(captured["messages"], [{"role": "user", "content": "only user"}])

    def test_explanation_writer_prefixes_are_byte_stable_across_lessons_and_batches(self):
        from content_builder.zh.integrated_chinese.tasks._explanation_writer import Task3ExplanationGenerator

        calls = []

        class RecordingLLM:
            def generate_structured_json(self, prompt, file_path=None, file_obj=None, system_prompt=None):
                calls.append({"system": system_prompt, "user": prompt})
                if "Lesson Data:" in prompt:
                    return {
                        "lesson_arc": "test arc",
                        "new_words": ["你好"],
                        "recycled_words": [],
                        "line_owners": [],
                        "grammar_owners": [],
                        "cultural_hooks": [],
                        "glossary": [],
                    }
                if "Slides to rewrite" in prompt:
                    return {
                        "slides": [
                            {
                                "segment_id": 1,
                                "explained_summary": "intro",
                                "narration_beats": [
                                    {"kind": "explain", "text": "Here is a polite greeting used everywhere.", "pause_after_ms": 250},
                                    {"kind": "target", "lang": "zh", "text": "你好", "rate": "slow", "pause_after_ms": 350},
                                ],
                            }
                        ]
                    }
                return {"narration_beats": [{"kind": "explain", "text": "Fixed.", "pause_after_ms": 250}]}

        writer = Task3ExplanationGenerator(RecordingLLM())

        def make_lesson(lid, title, n_segs):
            return {
                "lesson_metadata": {"lesson_id": lid, "title": title},
                "course_content": {
                    "dialogues": [{"chinese": "你好！", "pinyin": "Nǐ hǎo!", "translation": "Hello!"}],
                    "vocabulary": [{"word": "你好", "pinyin": "nǐ hǎo", "definition": "hello"}],
                },
                "teaching_materials": {"language_notes": [], "grammar_sections": []},
                "video_render_plan": {
                    "explanation": {
                        "segments": [
                            {
                                "segment_id": i,
                                "segment_type": "line_walkthrough",
                                "template_name": "line_focus",
                                "segment_title": f"Slide {i}",
                                "visual_blocks": [],
                                "highlight_words": [],
                                "grammar_points": [],
                                "narration_track": {"subtitle_en": f"Legacy line {i}"},
                            }
                            for i in range(1, n_segs + 1)
                        ]
                    }
                },
            }

        writer.rewrite_existing_segments(make_lesson(101, "Greetings", 8), batch_size=6)
        lesson1_calls = list(calls)
        calls.clear()
        writer.rewrite_existing_segments(make_lesson(202, "Family", 3), batch_size=6)
        lesson2_calls = list(calls)

        # Brief system prompts are byte-identical across lessons
        self.assertIsNotNone(lesson1_calls[0]["system"])
        self.assertEqual(lesson1_calls[0]["system"], lesson2_calls[0]["system"])
        self.assertNotIn("Greetings", lesson1_calls[0]["system"])
        self.assertNotIn("101", lesson1_calls[0]["system"])

        # Rewrite system prompts are byte-identical across lessons AND batch sizes (6 vs 2 vs 3)
        self.assertEqual(lesson1_calls[1]["system"], lesson1_calls[2]["system"])
        self.assertEqual(lesson1_calls[1]["system"], lesson2_calls[1]["system"])
        self.assertNotIn("Greetings", lesson1_calls[1]["system"])
        self.assertNotIn("Family", lesson2_calls[1]["system"])
        self.assertNotIn("101", lesson1_calls[1]["system"])

        # Within the same lesson, batch 1 and batch 2 share the exact same Lesson+Brief user prefix
        b1_prefix = lesson1_calls[1]["user"].split("\n\nAlready explained")[0]
        b2_prefix = lesson1_calls[2]["user"].split("\n\nAlready explained")[0]
        self.assertEqual(b1_prefix, b2_prefix)

        # Full writer system prompt is static & dynamic lesson data stays in user prompt
        self.assertEqual(
            writer._build_full_writer_system_prompt(),
            writer._build_full_writer_system_prompt(),
        )
        p1 = writer._build_prompt({"lesson_id": 1}, [], {}, [], [], "foundation", {}, ["a"])
        p2 = writer._build_prompt({"lesson_id": 1}, [], {}, [], [], "grammar", {}, ["a", "b"])
        self.assertEqual(p1.split("\n\n本批次状态与对话数据：")[0], p2.split("\n\n本批次状态与对话数据：")[0])

    def test_dialogue_key_quiz_system_prompt_is_static(self):
        from content_builder.zh.integrated_chinese.tasks.quiz_generator import Task2QuizGenerator

        with tempfile.TemporaryDirectory() as tmp:
            gen = Task2QuizGenerator(object(), Path(tmp))
            sys_prompt = gen._build_dialogue_key_quiz_system_prompt()
            p1 = gen._build_dialogue_key_quiz_prompt(101, 1, [{"chinese": "你好"}], ["你好"])
            p2 = gen._build_dialogue_key_quiz_prompt(902, 2, [{"chinese": "再见"}], ["再见"])
            self.assertIn("dialogue_key_line", sys_prompt)
            self.assertNotIn("902", sys_prompt)
            self.assertIn("lesson_id: 101", p1)
            self.assertIn("lesson_id: 902", p2)
            self.assertIn("course_id: 2", p2)


if __name__ == "__main__":
    unittest.main()
