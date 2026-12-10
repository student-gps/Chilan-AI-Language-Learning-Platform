import json
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch


CURRENT_DIR = Path(__file__).resolve().parent
BACKEND_DIR = CURRENT_DIR.parent
for path in (BACKEND_DIR, BACKEND_DIR / "content_builder"):
    path_str = str(path)
    if path_str not in sys.path:
        sys.path.append(path_str)

# Minimal shims so importing the Stage 2 scripts does not require optional runtime deps.
if "google" not in sys.modules:
    google_pkg = types.ModuleType("google")
    google_pkg.__path__ = []
    sys.modules["google"] = google_pkg

if "google.genai" not in sys.modules:
    google_genai_mod = types.ModuleType("google.genai")
    google_genai_types_mod = types.ModuleType("google.genai.types")

    class _FakeGenerateContentConfig:
        def __init__(self, *args, **kwargs):  # noqa: ARG002
            pass

    class _FakeGenAIClient:
        def __init__(self, *args, **kwargs):  # noqa: ARG002
            self.models = types.SimpleNamespace(
                generate_content_stream=lambda *a, **k: [],
                embed_content=lambda *a, **k: types.SimpleNamespace(
                    embeddings=[types.SimpleNamespace(values=[0.0])]
                ),
            )

    google_genai_mod.Client = _FakeGenAIClient
    google_genai_mod.types = google_genai_types_mod
    google_genai_types_mod.GenerateContentConfig = _FakeGenerateContentConfig
    sys.modules["google.genai"] = google_genai_mod

if "google.generativeai" not in sys.modules:
    google_generativeai_mod = types.ModuleType("google.generativeai")
    google_generativeai_mod.configure = lambda *args, **kwargs: None
    google_generativeai_mod.embed_content = lambda *args, **kwargs: {"embedding": [0.0]}
    sys.modules["google.generativeai"] = google_generativeai_mod

if "openai" not in sys.modules:
    openai_mod = types.ModuleType("openai")

    class _FakeOpenAI:
        def __init__(self, *args, **kwargs):  # noqa: ARG002
            self.audio = types.SimpleNamespace(
                transcriptions=types.SimpleNamespace(
                    create=lambda **kw: types.SimpleNamespace(text="test transcript")
                )
            )

    openai_mod.OpenAI = _FakeOpenAI
    sys.modules["openai"] = openai_mod

if "json_repair" not in sys.modules:
    json_repair_mod = types.ModuleType("json_repair")
    json_repair_mod.repair_json = lambda text, **kwargs: text  # noqa: ARG005
    sys.modules["json_repair"] = json_repair_mod

if "psycopg2" not in sys.modules:
    psycopg2_pkg = types.ModuleType("psycopg2")
    psycopg2_extras = types.ModuleType("psycopg2.extras")
    psycopg2_pool = types.ModuleType("psycopg2.pool")
    psycopg2_extras.RealDictCursor = object
    psycopg2_pkg.connect = lambda *args, **kwargs: None

    class _FakeThreadedConnectionPool:
        def __init__(self, *args, **kwargs):  # noqa: ARG002
            pass

        def getconn(self):
            return None

        def putconn(self, conn):  # noqa: ARG002
            return None

    psycopg2_pool.ThreadedConnectionPool = _FakeThreadedConnectionPool
    psycopg2_pkg.extras = psycopg2_extras
    psycopg2_pkg.pool = psycopg2_pool
    sys.modules["psycopg2"] = psycopg2_pkg
    sys.modules["psycopg2.extras"] = psycopg2_extras
    sys.modules["psycopg2.pool"] = psycopg2_pool

if "edge_tts" not in sys.modules:
    sys.modules["edge_tts"] = types.ModuleType("edge_tts")

from content_builder.zh.integrated_chinese.scripts import build_teaching_slide_deck as deck_script  # noqa: E402
from content_builder.zh.integrated_chinese.scripts import render_narration as narration_script  # noqa: E402


class ChineseStage2RegressionTests(unittest.TestCase):
    def test_merge_legacy_duplicate_segments_merges_and_rebuilds_timeline(self):
        lesson_data = {
            "video_render_plan": {
                "explanation": {
                    "segments": [
                        {
                            "segment_id": 1,
                            "segment_order": 1,
                            "duration_seconds": 5,
                            "narration_track": {"subtitle_en": "Hello there."},
                            "visual_blocks": [
                                {
                                    "block_type": "hero_line",
                                    "content": {
                                        "focus_text": "你好",
                                        "focus_pinyin": "nǐ hǎo",
                                        "focus_gloss_en": "hello",
                                    },
                                }
                            ],
                        },
                        {
                            "segment_id": 1,
                            "segment_order": 1,
                            "duration_seconds": 7,
                            "narration_track": {"subtitle_en": "Hello there."},
                            "visual_blocks": [
                                {
                                    "block_type": "hero_line",
                                    "content": {
                                        "focus_text": "！",
                                        "focus_pinyin": "",
                                        "focus_gloss_en": "!",
                                    },
                                }
                            ],
                        },
                    ],
                    "timeline": {},
                }
            }
        }

        merged = narration_script._merge_legacy_duplicate_segments(lesson_data)

        self.assertEqual(merged, 1)
        segments = lesson_data["video_render_plan"]["explanation"]["segments"]
        self.assertEqual(len(segments), 1)
        hero = segments[0]["visual_blocks"][0]["content"]
        self.assertEqual(hero["focus_text"], "你好！")
        self.assertEqual(hero["focus_gloss_en"], "hello !")
        self.assertEqual(segments[0]["duration_seconds"], 7)
        self.assertEqual(segments[0]["start_time_seconds"], 0.0)
        self.assertEqual(segments[0]["end_time_seconds"], 7.0)
        self.assertEqual(
            lesson_data["video_render_plan"]["explanation"]["timeline"]["total_duration_seconds"],
            7.0,
        )

    def test_process_file_reuses_existing_narration_and_updates_json_before_building_deck(self):
        tmpdir = Path(self._make_tempdir())
        artifact_root = tmpdir / "artifacts"
        expected_narration = artifact_root / "output_audio" / "en" / "lesson101_narration" / "lesson101_narration.mp3"
        expected_narration.parent.mkdir(parents=True, exist_ok=True)
        expected_narration.write_bytes(b"ID3")

        payload = {
            "video_render_plan": {
                "explanation": {
                    "segments": [
                        {
                            "segment_id": 1,
                            "segment_order": 1,
                            "duration_seconds": 4,
                            "narration_track": {"subtitle_en": "Hello."},
                        }
                    ],
                    "timeline": {},
                }
            },
        }
        payload["explanation_narration_audio"] = {
            "status": "ok",
            "audio_file": str(expected_narration),
            "segment_count": 1,
            "segment_actual_durations": {"1": 4.0},
            "segment_sentences": {"1": ["Hello."]},
            "segment_timings": {"1": [0.0]},
            "input_fingerprint": narration_script.narration_fingerprint(payload, "en"),
        }
        json_path = tmpdir / "lesson101_data.json"
        json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

        class _FakeAgent:
            def __init__(self):
                self.calls = 0

            def render_narration(self, lesson_data, lesson_id, lang="en"):  # noqa: ARG002
                self.calls += 1
                lesson_data["explanation_narration_audio"] = {"status": "error"}

        fake_agent = _FakeAgent()
        captured = {}

        def fake_build_deck(path, pipeline_id, lang, force=False):
            captured["path"] = Path(path)
            captured["pipeline_id"] = pipeline_id
            captured["lang"] = lang
            captured["force"] = force
            captured["payload"] = json.loads(Path(path).read_text(encoding="utf-8"))
            return {"slide_count": 1}

        with patch.object(narration_script, "ARTIFACTS_DIR", artifact_root), patch.object(
            narration_script, "build_deck", side_effect=fake_build_deck
        ):
            ok = narration_script.process_file(
                fake_agent,
                json_path,
                lang="en",
                pipeline_id="integrated_chinese",
                force_narration=False,
                force_slides=True,
            )

        self.assertTrue(ok)
        self.assertEqual(fake_agent.calls, 0)
        self.assertEqual(captured["pipeline_id"], "integrated_chinese")
        self.assertEqual(captured["lang"], "en")
        self.assertTrue(captured["force"])
        self.assertEqual(
            Path(captured["payload"]["explanation_narration_audio"]["audio_file"]).resolve(),
            expected_narration.resolve(),
        )
        self.assertEqual(
            captured["payload"]["video_render_plan"]["explanation"]["timeline"]["total_duration_seconds"],
            4.0,
        )

    def test_process_file_skips_deck_when_narration_fails(self):
        tmpdir = Path(self._make_tempdir())
        json_path = tmpdir / "lesson101_data.json"
        json_path.write_text(
            json.dumps(
                {
                    "video_render_plan": {
                        "explanation": {
                            "segments": [
                                {
                                    "segment_id": 1,
                                    "duration_seconds": 4,
                                    "narration_track": {"subtitle_en": "Hello."},
                                }
                            ],
                            "timeline": {},
                        }
                    }
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

        class _FailingAgent:
            def render_narration(self, lesson_data, lesson_id, lang="en"):  # noqa: ARG002
                lesson_data["explanation_narration_audio"] = {"status": "error", "reason": "tts failed"}

        with patch.object(narration_script, "build_deck") as build_deck_mock:
            ok = narration_script.process_file(
                _FailingAgent(),
                json_path,
                lang="en",
                pipeline_id="integrated_chinese",
                force_narration=True,
                force_slides=False,
            )

        self.assertFalse(ok)
        build_deck_mock.assert_not_called()

    def test_build_deck_reuses_existing_webp_without_remotion(self):
        tmpdir = Path(self._make_tempdir())
        artifact_root = tmpdir / "artifacts"
        json_path = tmpdir / "lesson101_data.json"
        narration_dir = artifact_root / "output_audio" / "en" / "lesson101_narration"
        narration_dir.mkdir(parents=True, exist_ok=True)
        narration_mp3 = narration_dir / "lesson101_narration.mp3"
        slide_mp3 = narration_dir / "lesson101_slide_001.mp3"
        narration_mp3.write_bytes(b"ID3")
        slide_mp3.write_bytes(b"ID3-SLIDE")

        payload = {
            "lesson_metadata": {"lesson_id": 101, "title": "Lesson 101"},
            "video_render_plan": {
                "explanation": {
                    "segments": [
                        {
                            "segment_id": 1,
                            "segment_title": "Intro",
                            "duration_seconds": 4,
                            "start_time_seconds": 0,
                            "narration_track": {"subtitle_en": "Hello there."},
                            "visual_blocks": [],
                        }
                    ],
                    "timeline": {"total_duration_seconds": 4, "segment_count": 1},
                }
            },
            "explanation_narration_audio": {
                "status": "ok",
                "audio_file": str(narration_mp3),
            },
        }
        json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

        class _FakePipeline:
            pipeline_id = "integrated_chinese"
            target_language = "zh"

            def artifact_root(self, paths):  # noqa: ARG002
                return artifact_root

        def fake_render(**kwargs):
            out_dir = Path(kwargs["output_dir"])
            (out_dir / "slide_001.png").write_bytes(b"PNG")
            return out_dir, ".png"

        def fake_convert(rendered_dir, count):
            self.assertEqual(count, 1)
            (Path(rendered_dir) / "slide_001.webp").write_bytes(b"WEBP")

        with patch.object(deck_script, "default_paths", return_value=types.SimpleNamespace(backend_dir=tmpdir, project_root=tmpdir)), patch.object(
            deck_script, "get_pipeline", return_value=_FakePipeline()
        ), patch.object(deck_script, "load_dotenv", return_value=None), patch.object(
            deck_script, "_render_remotion_slides", side_effect=fake_render
        ) as render_mock, patch.object(deck_script, "_convert_pngs_to_webp", side_effect=fake_convert) as convert_mock, patch.object(
            deck_script, "_split_narration_audio", return_value=slide_mp3
        ):
            first_deck = deck_script.build_deck(json_path, "integrated_chinese", "en", force=False, renderer="remotion")
            self.assertEqual(render_mock.call_count, 1)
            self.assertEqual(convert_mock.call_count, 1)

            second_deck = deck_script.build_deck(json_path, "integrated_chinese", "en", force=False, renderer="remotion")

        # Second build with identical teaching data reuses the fingerprinted WebP without re-rendering.
        self.assertEqual(render_mock.call_count, 1)
        self.assertEqual(convert_mock.call_count, 1)
        self.assertEqual(second_deck["slide_count"], 1)
        self.assertEqual(second_deck["render_recipe"]["version"], 3)
        self.assertEqual(second_deck["render_recipe"]["fingerprint"], first_deck["render_recipe"]["fingerprint"])
        self.assertTrue(second_deck["slides"][0]["image"]["local_path"].endswith(".webp"))
        self.assertTrue(second_deck["slides"][0]["image"]["object_key"].startswith("zh/slides/en/lesson101/slide_001_"))
        persisted = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(persisted["teaching_slide_deck"]["slide_count"], 1)
        self.assertEqual(persisted["teaching_slide_deck"]["render_recipe"]["version"], 3)

    def test_images_only_refresh_preserves_slide_audio_and_cues(self):
        tmpdir = Path(self._make_tempdir())
        artifact_root = tmpdir / "artifacts"
        slide_dir = artifact_root / "output_slides" / "en" / "lesson101"
        audio_dir = artifact_root / "output_audio" / "en" / "lesson101_narration"
        slide_dir.mkdir(parents=True)
        audio_dir.mkdir(parents=True)
        old_image = slide_dir / "slide_001.webp"
        slide_audio = audio_dir / "lesson101_slide_001.mp3"
        old_image.write_bytes(b"old-captioned-image")
        slide_audio.write_bytes(b"existing-slide-audio")
        json_path = artifact_root / "output_json" / "en" / "lesson101_data.json"
        json_path.parent.mkdir(parents=True)
        original_cues = [{"start_ms": 0, "end_ms": 4000, "text": "Existing cue."}]
        payload = {
            "lesson_metadata": {"lesson_id": 101, "title": "Lesson 101"},
            "video_render_plan": {
                "explanation": {
                    "segments": [
                        {
                            "segment_id": 1,
                            "segment_title": "Greeting",
                            "duration_seconds": 4,
                            "narration_track": {"subtitle_en": "Existing cue."},
                            "sentence_texts": ["Existing cue."],
                            "sentence_timings_seconds": [0.0],
                            "visual_blocks": [],
                        }
                    ]
                }
            },
            "teaching_slide_deck": {
                "version": "1.0",
                "lang": "en",
                "slide_count": 1,
                "slides": [
                    {
                        "id": "seg_001",
                        "segment_id": 1,
                        "title": "Greeting",
                        "duration_ms": 4000,
                        "image": {"local_path": str(old_image)},
                        "audio": {
                            "local_path": str(slide_audio),
                            "object_key": "zh/audio/narration/en/lesson101/lesson101_slide_001.mp3",
                            "media_path": "/media/teaching-audio/integrated_chinese/en/101/lesson101_slide_001.mp3",
                            "media_url": "",
                            "start_ms": 0,
                            "end_ms": 4000,
                        },
                        "caption_cues": original_cues,
                    }
                ],
            },
        }
        json_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

        class _FakePipeline:
            pipeline_id = "integrated_chinese"
            target_language = "zh"

            def artifact_root(self, paths):  # noqa: ARG002
                return artifact_root

        def fake_render(**kwargs):
            out_dir = Path(kwargs["output_dir"])
            (out_dir / "slide_001.png").write_bytes(b"new-png")
            return out_dir, ".png"

        def fake_convert(rendered_dir, count):
            self.assertEqual(count, 1)
            (Path(rendered_dir) / "slide_001.png").unlink()
            (Path(rendered_dir) / "slide_001.webp").write_bytes(b"new-un-captioned-image")

        with patch.object(
            deck_script,
            "default_paths",
            return_value=types.SimpleNamespace(backend_dir=tmpdir, project_root=tmpdir),
        ), patch.object(deck_script, "get_pipeline", return_value=_FakePipeline()), patch.object(
            deck_script, "load_dotenv", return_value=None
        ), patch.object(deck_script, "_render_remotion_slides", side_effect=fake_render), patch.object(
            deck_script, "_convert_pngs_to_webp", side_effect=fake_convert
        ), patch.object(deck_script, "_split_narration_audio") as split_mock:
            deck = deck_script.build_deck(
                json_path,
                "integrated_chinese",
                "en",
                force=True,
                images_only=True,
            )

        split_mock.assert_not_called()
        self.assertEqual(deck["render_recipe"]["version"], 3)
        self.assertEqual(Path(deck["slides"][0]["audio"]["local_path"]).resolve(), slide_audio.resolve())
        self.assertEqual(deck["slides"][0]["caption_cues"], original_cues)
        self.assertEqual(Path(deck["slides"][0]["image"]["local_path"]).read_bytes(), b"new-un-captioned-image")
        persisted = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(persisted["teaching_slide_deck"]["render_recipe"]["version"], 3)

    def _make_tempdir(self) -> str:
        import tempfile

        return tempfile.mkdtemp(prefix="zh-stage2-")


if __name__ == "__main__":
    unittest.main()
