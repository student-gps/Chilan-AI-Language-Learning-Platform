import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from content_builder.core.llm_providers import BaseLLMProvider
from content_builder.zh.integrated_chinese.scripts import (
    build_teaching_slide_deck as deck_script,
    check_localized_zh_markers as marker_check,
    localize,
    localize_vocab_memory,
)


class FakeLLM(BaseLLMProvider):
    """Records system_prompt, user_prompt, and preserve_script flag for assertions."""

    def __init__(self, transform=None, drop_first_batch_key: bool = False):
        super().__init__()
        self.calls: list[dict] = []
        self.transform = transform or (lambda key, text, mode, lang_name: f"[{lang_name}:{mode}] {text}")
        self.drop_first_batch_key = drop_first_batch_key
        self._dropped_once = False

    def generate_structured_json(self, prompt: str, file_path: str = None, file_obj=None, system_prompt: str = None) -> dict:
        lines = prompt.splitlines()
        mode = next(line.split(":", 1)[1].strip() for line in lines if line.startswith("Mode:"))
        lang_name = next(line.split(":", 1)[1].strip() for line in lines if line.startswith("Target language:"))
        payload_text = prompt.split("Input:\n", 1)[1]
        payload = json.loads(payload_text)

        self.calls.append({
            "system_prompt": system_prompt,
            "prompt": prompt,
            "mode": mode,
            "lang_name": lang_name,
            "keys": list(payload.keys()),
            "preserve_script": getattr(self, "_preserve_target_script", False),
        })

        out = {}
        for idx, (k, v) in enumerate(payload.items()):
            if self.drop_first_batch_key and not self._dropped_once and idx == 0 and len(payload) > 1:
                self._dropped_once = True
                continue
            out[k] = self.transform(k, v, mode, lang_name)
        return self._safe_parse_json(json.dumps(out, ensure_ascii=False))


def _sample_lesson() -> dict:
    return {
        "lesson_metadata": {
            "lesson_id": 101,
            "course_id": 1,
            "title": "第一课 问好",
            "title_localized": "Greetings",
        },
        "course_content": {
            "dialogues": [
                {
                    "lines": [
                        {"chinese": "你好！", "pinyin": "Nǐ hǎo!", "translation": "Hello!"},
                    ]
                }
            ],
            "vocabulary": [
                {
                    "word": "你",
                    "pinyin": "nǐ",
                    "definition": "you",
                    "part_of_speech": "Pronoun",
                    "example_sentence": {"cn": "你好。", "py": "Nǐ hǎo.", "translation": "Hello."},
                },
                {
                    "word": "我",
                    "pinyin": "wǒ",
                    "definition": "I; me",
                    "part_of_speech": "Pronoun",
                    "example_sentence": {"cn": "我很好。", "py": "Wǒ hěn hǎo.", "translation": "I am fine."},
                },
            ],
        },
        "teaching_materials": {
            "language_notes": [{"note_id": "LN-1", "explanation_en": "Common greeting."}],
            "grammar_sections": [
                {
                    "grammar_id": "G-1",
                    "title": "Pronouns",
                    "explanation_en": "Basic pronouns.",
                    "patterns": [{"pattern": "S + V", "meaning_en": "Subject does verb"}],
                    "examples": [{"cn": "你好", "translation": "Hello!"}],
                    "usage_notes": ["Polite usage."],
                    "common_errors": [{"explanation_en": "Do not omit the verb."}],
                }
            ],
        },
        "database_items": [
            {
                "question_id": 1,
                "lesson_id": 101,
                "course_id": 1,
                "question_type": "CN_TO_EN",
                "original_text": "你好！",
                "standard_answers": ["Hello!"],
                "context_examples": [{"cn": "你好！", "translation": "Hello!"}],
            },
            {
                "question_id": 2,
                "lesson_id": 101,
                "course_id": 1,
                "question_type": "EN_TO_CN",
                "original_text": "Hello!",
                "standard_answers": ["你好！"],
            },
            {
                "question_id": 3,
                "lesson_id": 101,
                "course_id": 1,
                "question_type": "CN_LISTEN_WRITE",
                "original_text": "Listen and write the greeting.",
                "standard_answers": ["你好！"],
            },
        ],
        "explanation_video_urls": {"legacy": True},
        "explanation_narration_audio": {"status": "ok"},
        "teaching_slide_deck": {"slide_count": 1},
        "video_render_plan": {
            "explanation": {
                "segments": [
                    {
                        "segment_id": 1,
                        "segment_title": "Greeting",
                        "teaching_goal": "INTERNAL GOAL DO NOT TRANSLATE",
                        "visual_notes": "INTERNAL NOTE DO NOT TRANSLATE",
                        "template_name": "vocab_spotlight",
                        "narration_beats": [
                            {"kind": "explain", "text": "Start with a warm greeting.", "pause_after_ms": 240},
                            {"kind": "target", "lang": "zh", "text": "你好！", "rate": "slow", "pause_after_ms": 360},
                            {"kind": "prompt", "text": "Say it aloud once.", "pause_after_ms": 600},
                        ],
                        "narration_track": {
                            "mode": "beats",
                            "subtitle_en": "Start with a warm greeting. [zh:你好！] Say it aloud once.",
                            "beats": [
                                {"kind": "explain", "text": "Start with a warm greeting.", "pause_after_ms": 240},
                                {"kind": "target", "lang": "zh", "text": "你好！", "rate": "slow", "pause_after_ms": 360},
                                {"kind": "prompt", "text": "Say it aloud once.", "pause_after_ms": 600},
                            ],
                        },
                        "highlight_words": [
                            {
                                "word": "寒假",
                                "pinyin": "hánjià",
                                "english": "winter break",
                                "character_insight_en": "寒 (cold) + 假 (vacation)",
                            }
                        ],
                        "visual_blocks": [
                            {
                                "block_type": "teaching_points",
                                "content": {
                                    "highlight_words": [
                                        {
                                            "word": "寒假",
                                            "pinyin": "hánjià",
                                            "english": "winter break",
                                            "character_insight_en": "寒 (cold) + 假 (vacation)",
                                        }
                                    ]
                                },
                            },
                            {
                                "block_type": "char_grid",
                                "content": {
                                    "title": "Common Directions",
                                    "note": "Basic location words.",
                                    "items": [{"char": "上", "pinyin": "shàng", "translation": "top"}],
                                },
                            },
                            {
                                "block_type": "pattern_table",
                                "content": {
                                    "title": "Action Sequence",
                                    "note": "Order matters.",
                                    "rows": [
                                        {
                                            "pattern": "先 + V",
                                            "range": "First step",
                                            "example": "先走",
                                            "example_english": "Leave first",
                                        }
                                    ],
                                },
                            },
                        ],
                        "sentence_texts": ["old"],
                        "sentence_timings_seconds": [0.0],
                    }
                ]
            }
        },
    }


class LocalizationV2Test(unittest.TestCase):
    def test_system_prompt_is_static_across_languages_and_modes(self):
        llm = FakeLLM()
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "lesson101_data.json"
            src.write_text(json.dumps(_sample_lesson(), ensure_ascii=False), encoding="utf-8")
            localize.translate_lesson(src, "fr", llm)
            localize.translate_lesson(src, "ja", llm)

        self.assertGreater(len(llm.calls), 0)
        system_prompts = {c["system_prompt"] for c in llm.calls}
        self.assertEqual(len(system_prompts), 1)
        static_prompt = next(iter(system_prompts))
        self.assertEqual(static_prompt, localize.TRANSLATE_SYSTEM_PROMPT)
        # No dynamic language placeholders or raw format braces inside static prompt.
        self.assertNotIn("{lang_name}", static_prompt)
        self.assertNotIn("{glossary", static_prompt)

    def test_translate_lesson_beats_missing_fields_and_skips_internal_notes(self):
        llm = FakeLLM()
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "lesson101_data.json"
            src.write_text(json.dumps(_sample_lesson(), ensure_ascii=False), encoding="utf-8")
            out = localize.translate_lesson(src, "fr", llm)

        # Chinese title stays Chinese; English title_localized translated.
        self.assertEqual(out["lesson_metadata"]["title"], "第一课 问好")
        self.assertTrue(out["lesson_metadata"]["title_localized"].startswith("[French:general]"))

        # Legacy render outputs cleared.
        self.assertNotIn("explanation_video_urls", out)
        self.assertNotIn("explanation_narration_audio", out)
        self.assertNotIn("teaching_slide_deck", out)

        # question_type remapped.
        qtypes = [it["question_type"] for it in out["database_items"]]
        self.assertEqual(qtypes, ["CN_TO_FR", "FR_TO_CN", "CN_LISTEN_WRITE"])

        seg = out["video_render_plan"]["explanation"]["segments"][0]
        # Internal production notes untouched by default.
        self.assertEqual(seg["teaching_goal"], "INTERNAL GOAL DO NOT TRANSLATE")
        self.assertEqual(seg["visual_notes"], "INTERNAL NOTE DO NOT TRANSLATE")

        # Beats: explain & prompt translated; target beat untouched; track synced & subtitle recompiled.
        beats = seg["narration_beats"]
        self.assertEqual(beats[0]["text"], "[French:narration_beat] Start with a warm greeting.")
        self.assertEqual(beats[1], {"kind": "target", "lang": "zh", "text": "你好！", "rate": "slow", "pause_after_ms": 360})
        self.assertEqual(beats[2]["text"], "[French:narration_beat] Say it aloud once.")
        self.assertEqual(seg["narration_track"]["beats"], beats)
        self.assertIn("[zh:你好！]", seg["narration_track"]["subtitle_en"])
        self.assertIn("[French:narration_beat] Start with a warm greeting.", seg["narration_track"]["subtitle_en"])
        self.assertNotIn("sentence_texts", seg)
        self.assertNotIn("sentence_timings_seconds", seg)

        # Previously missed on-screen fields translated.
        hw = seg["highlight_words"][0]
        self.assertTrue(hw["english"].startswith("[French:general]"))
        self.assertTrue(hw["character_insight_en"].startswith("[French:general]"))
        cg = seg["visual_blocks"][1]["content"]
        self.assertTrue(cg["title"].startswith("[French:general]"))
        self.assertTrue(cg["note"].startswith("[French:general]"))
        self.assertTrue(cg["items"][0]["translation"].startswith("[French:general]"))
        pt = seg["visual_blocks"][2]["content"]
        self.assertTrue(pt["title"].startswith("[French:general]"))
        self.assertTrue(pt["note"].startswith("[French:general]"))
        self.assertTrue(pt["rows"][0]["range"].startswith("[French:general]"))
        self.assertTrue(pt["rows"][0]["example_english"].startswith("[French:general]"))

        # Check alignment validator passes on valid output and catches target tampering.
        self.assertEqual(marker_check.check_beats_alignment(_sample_lesson(), out, "fr/test"), 0)
        out["video_render_plan"]["explanation"]["segments"][0]["narration_beats"][1]["text"] = "您好！"
        self.assertGreater(marker_check.check_beats_alignment(_sample_lesson(), out, "fr/test"), 0)

    def test_translation_memory_deduplicates_across_fields_and_lessons(self):
        llm1 = FakeLLM()
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "lesson101_data.json"
            mem_path = Path(tmp) / "translation_memory_fr.json"
            src.write_text(json.dumps(_sample_lesson(), ensure_ascii=False), encoding="utf-8")

            mem = localize.TranslationMemory.load("fr", mem_path)
            localize.translate_lesson(src, "fr", llm1, memory=mem)
            mem.save(force=True)
            self.assertTrue(mem_path.is_file())
            # "Pronoun" appears twice but only sent once; "Hello!" appears 4 times but sent once.
            pos_keys = [k for c in llm1.calls if c["mode"] == "pos" for k in c["keys"]]
            self.assertEqual(len(pos_keys), 1)
            sent_keys = sum(len(c["keys"]) for c in llm1.calls)
            self.assertEqual(sent_keys, 26)

            # Second run with reloaded memory makes ZERO LLM calls and hits memory on every unique string!
            llm2 = FakeLLM()
            mem2 = localize.TranslationMemory.load("fr", mem_path)
            localize.translate_lesson(src, "fr", llm2, memory=mem2)
            self.assertEqual(len(llm2.calls), 0)
            self.assertGreater(mem2.hits, 0)

    def test_missing_batch_key_retries_only_missing_subset(self):
        llm = FakeLLM(drop_first_batch_key=True)
        res = localize.translate_batch_with_retry(
            llm,
            "French",
            {"t0000": "one", "t0001": "two", "t0002": "three"},
            mode="general",
        )
        self.assertEqual(len(res), 3)
        self.assertEqual(len(llm.calls), 2)
        self.assertEqual(llm.calls[1]["keys"], ["t0000"])

    def test_japanese_kanji_only_batch_skips_zhconv(self):
        # Without kana, zhconv would convert shinjitai 員/駅/銀 -> 员/驿/银 if preserve_script is not set.
        llm = FakeLLM(transform=lambda k, v, m, l: "駅員・銀行・図書館")
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "lesson101_data.json"
            src.write_text(json.dumps(_sample_lesson(), ensure_ascii=False), encoding="utf-8")
            out = localize.translate_lesson(src, "ja", llm)

        self.assertTrue(all(c["preserve_script"] for c in llm.calls))
        self.assertEqual(out["lesson_metadata"]["title_localized"], "駅員・銀行・図書館")
        self.assertNotIn("驿", out["lesson_metadata"]["title_localized"])
        self.assertNotIn("员", out["lesson_metadata"]["title_localized"])

    def test_localize_vocab_memory_reuses_shared_prompt_and_memory(self):
        llm = FakeLLM()
        with tempfile.TemporaryDirectory() as tmp:
            mem_path = Path(tmp) / "tm_fr.json"
            mem = localize.TranslationMemory.load("fr", mem_path)
            mem.set("pos", "Pronoun", "Pronom")
            mem.set("general", "you", "tu")
            lookup = localize_vocab_memory._translate_unique_strings(
                llm,
                "fr",
                ["you", "water"],
                mode="general",
                prefix="t",
                memory=mem,
            )
            self.assertEqual(lookup["you"], "tu")
            self.assertEqual(lookup["water"], "[French:general] water")
            self.assertEqual(len(llm.calls), 1)
            self.assertEqual(llm.calls[0]["system_prompt"], localize.TRANSLATE_SYSTEM_PROMPT)

    def test_build_deck_static_signature_ignores_narration_beats(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            data = _sample_lesson()
            seg = data["video_render_plan"]["explanation"]["segments"][0]
            seg["duration_seconds"] = 3.0
            seg["sentence_texts"] = ["Start with a warm greeting.", "你好！", "Say it aloud once."]
            seg["sentence_timings_seconds"] = [0.0, 1.0, 2.0]
            json_path = tmp_path / "lesson101_data.json"
            json_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

            slide_dir = tmp_path / "output_slides" / "en" / "lesson101"
            slide_dir.mkdir(parents=True, exist_ok=True)
            audio_dir = tmp_path / "output_audio" / "en" / "lesson101_narration"
            audio_dir.mkdir(parents=True, exist_ok=True)
            dummy_audio = audio_dir / "lesson101_narration.mp3"
            dummy_audio.write_bytes(b"mp3")

            fake_paths = type("Paths", (), {"backend_dir": tmp_path, "project_root": BACKEND_DIR.parent})()
            fake_pipeline = type("Pipeline", (), {
                "pipeline_id": "integrated_chinese",
                "target_language": "zh",
                "artifact_root": lambda self, p: tmp_path,
            })()

            def fake_render(output_dir, **kwargs):
                out = output_dir / "slide_001.webp"
                out.write_bytes(b"webp")
                return [out]

            def fake_split(output_dir, slide_index, **kwargs):
                out = output_dir / f"slide_{slide_index:03d}.mp3"
                out.write_bytes(b"a")
                return out

            with (
                patch.object(deck_script, "default_paths", return_value=fake_paths),
                patch.object(deck_script, "get_pipeline", return_value=fake_pipeline),
                patch.object(deck_script, "_render_remotion_slides", side_effect=fake_render) as render_mock,
                patch.object(deck_script, "_convert_pngs_to_webp"),
                patch.object(deck_script, "_split_narration_audio", side_effect=fake_split),
            ):
                deck_script.build_deck(json_path, "integrated_chinese", "en")
                self.assertEqual(render_mock.call_count, 1)

                # Change ONLY narration_beats text and refresh --images-only style:
                # first update subtitle & timings? No, test that board fingerprint alone stays identical!
                data2 = json.loads(json_path.read_text(encoding="utf-8"))
                data2["video_render_plan"]["explanation"]["segments"][0]["narration_beats"][0]["text"] = "Completely new spoken beat."
                json_path.write_text(json.dumps(data2, ensure_ascii=False), encoding="utf-8")

                deck_script.build_deck(json_path, "integrated_chinese", "en")
                # Image cache reused -> Remotion not called a second time!
                self.assertEqual(render_mock.call_count, 1)


if __name__ == "__main__":
    unittest.main()
