from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from content_builder.core.voicestudio_client import (
    VoiceProfileRegistry,
    VoiceStudioClient,
    azure_rate_to_speed,
    resolve_static_kana_clip,
    sanitize_omnivoice_instruct,
    tencent_speed_to_speed,
)


class VoiceStudioClientTests(unittest.TestCase):
    def test_sanitize_omnivoice_instruct_filters_prose_and_deduplicates(self):
        self.assertEqual(
            sanitize_omnivoice_instruct("warm friendly teacher, male, female, young adult, moderate pitch, high pitch"),
            "male, young adult, moderate pitch",
        )
        self.assertEqual(sanitize_omnivoice_instruct("freeform prose only"), "")

    def test_rate_and_speed_conversions(self):
        self.assertEqual(azure_rate_to_speed("-10%"), 0.9)
        self.assertEqual(azure_rate_to_speed("+15%"), 1.15)
        self.assertEqual(tencent_speed_to_speed(-0.2), 0.96)
        self.assertEqual(tencent_speed_to_speed(0.0), 1.0)

    def test_registry_resolves_all_15_langs_and_role_maps(self):
        registry = VoiceProfileRegistry()
        expected_langs = ["en", "zh", "ja", "ko", "fr", "de", "es", "it", "pt", "ru", "ar", "th", "vi", "id", "ms", "hi"]
        for lang in expected_langs:
            spec = registry.narration_profile_for_lang(lang)
            self.assertEqual(spec.profile_key, f"chilan_narrator_{lang}")
            self.assertEqual(spec.language, lang)
            # Every default instruct must pass OmniVoice whitelist cleanly.
            self.assertEqual(spec.instruct, sanitize_omnivoice_instruct(spec.instruct))

        self.assertEqual(registry.mnn_profile_for_azure_voice("ja-JP-KeitaNeural").profile_key, "chilan_ja_keita")
        self.assertEqual(registry.mnn_profile_for_azure_voice("ja-JP-NanamiNeural").profile_key, "chilan_ja_nanami")
        self.assertEqual(registry.ic_profile_for_tencent_voice(601011).profile_key, "chilan_zh_wangpeng")
        self.assertEqual(registry.ic_profile_for_tencent_voice(601009).profile_key, "chilan_zh_liyou")

    def test_registry_auto_discovers_wav_and_txt_sidecar(self):
        with tempfile.TemporaryDirectory() as tmp:
            profiles_dir = Path(tmp)
            (profiles_dir / "chilan_narrator_zh.wav").write_bytes(b"RIFF" + b"\x00" * 200)
            (profiles_dir / "chilan_narrator_zh.txt").write_text("大家好，欢迎学习中文。", encoding="utf-8")
            registry = VoiceProfileRegistry(profiles_dir=profiles_dir)
            spec = registry.narration_profile_for_lang("zh")
            self.assertTrue(spec.resolved_ref_audio_path(profiles_dir).is_file())
            self.assertEqual(spec.ref_text, "大家好，欢迎学习中文。")

    def test_http_synthesis_and_qa_guard_seed_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "clip.mp3"
            qa_log = Path(tmp) / "qa.jsonl"
            client = VoiceStudioClient(
                mode="http",
                base_url="http://127.0.0.1:3900",
                qa_guard=True,
                max_qa_retries=2,
                loudnorm=False,
            )
            client.qa_log_path = qa_log

            fake_resp = MagicMock()
            fake_resp.ok = True
            fake_resp.status_code = 200
            fake_resp.content = b"ID3" + b"\x01" * 500
            fake_resp.headers = {}

            payloads: list[dict] = []

            def fake_post(url, headers=None, json=None, timeout=None):
                payloads.append(dict(json))
                return fake_resp

            # First attempt returns abnormally long hallucinated duration (45s), second returns normal (2.5s).
            durations = iter([45.0, 2.5])
            with patch.object(client, "list_remote_profiles", return_value={"chilan_narrator_zh": {"id": "p123"}}), \
                 patch.object(client._session, "post", side_effect=fake_post), \
                 patch("content_builder.core.voicestudio_client.ensure_delivery_mp3", return_value=False), \
                 patch("content_builder.core.voicestudio_client._probe_audio_duration", side_effect=lambda _: next(durations)):
                meta = client.synthesize("你好，欢迎来到今天的新课。", out_path, voice="chilan_narrator_zh", language="zh", seed=100)

            self.assertTrue(out_path.is_file())
            self.assertTrue(meta["qa_passed"])
            self.assertEqual(meta["seed"], 101)
            self.assertEqual(len(payloads), 2)
            self.assertEqual(payloads[0]["voice"], "p123")
            self.assertFalse(payloads[0]["preprocess_prompt"])
            self.assertEqual(payloads[0]["seed"], 100)
            self.assertEqual(payloads[1]["seed"], 101)
            self.assertFalse(qa_log.exists())


class PipelineIntegrationTests(unittest.TestCase):
    def test_narrator_force_voicestudio_overrides_legacy_azure_env(self):
        from content_builder.zh.integrated_chinese.tasks.narration_audio import Task4DExplanationNarrator

        env = {
            "TTS_FORCE_PROVIDER": "voicestudio",
            "TTS_EXPLANATION_PROVIDER_FR": "azure",
            "TTS_EXPLANATION_VOICE_FR": "fr-FR-ClaudeNeural",
            "TTS_VOICESTUDIO_MODEL": "omnivoice",
        }
        with patch.dict(os.environ, env, clear=False):
            narrator = Task4DExplanationNarrator()
            narrator._configure_for_lang("fr")
            self.assertEqual(narrator.provider, "voicestudio")
            self.assertEqual(narrator.voice, "chilan_narrator_fr")
            self.assertEqual(narrator.model, "omnivoice")
            self.assertEqual(narrator.voicestudio_base_speed, 0.90)
            self.assertEqual(narrator.voicestudio_target_speed_zh, 0.90)

    def test_narrator_default_cross_language_gap_is_280ms(self):
        from content_builder.zh.integrated_chinese.tasks.narration_audio import Task4DExplanationNarrator

        env = {k: v for k, v in os.environ.items() if k != "TTS_VOICESTUDIO_CHUNK_GAP_MS"}
        env["TTS_FORCE_PROVIDER"] = "voicestudio"
        with patch.dict(os.environ, env, clear=True), \
             patch("content_builder.zh.integrated_chinese.tasks.narration_audio.get_env",
                   side_effect=lambda name, default=None: env.get(name, default)):
            narrator = Task4DExplanationNarrator()
            narrator._configure_for_lang("en")
            self.assertEqual(narrator.voicestudio_chunk_gap_ms, 280)

    def test_narrator_span_splitting_preserves_japanese_kanji_for_ja_learners(self):
        from content_builder.zh.integrated_chinese.tasks.narration_audio import Task4DExplanationNarrator

        narrator = Task4DExplanationNarrator()
        spans = narrator._split_voicestudio_spans(
            "文は名前の[zh:李友]で始まり、冬休みを意味する[zh:寒假]が続きます。",
            base_lang="ja",
            base_voice="chilan_narrator_ja",
            zh_voice="chilan_narrator_zh",
            ja_voice="chilan_narrator_ja",
        )
        self.assertEqual(
            spans,
            [
                ("chilan_narrator_ja", "ja", "文は名前の"),
                ("chilan_narrator_zh", "zh", "李友"),
                ("chilan_narrator_ja", "ja", "で始まり、冬休みを意味する"),
                ("chilan_narrator_zh", "zh", "寒假"),
                ("chilan_narrator_ja", "ja", "が続きます。"),
            ],
        )

    def test_narrator_applies_independent_target_language_speed_in_chunk_mode(self):
        from content_builder.zh.integrated_chinese.tasks.narration_audio import Task4DExplanationNarrator

        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "out.mp3"
            mock_client = MagicMock()

            def fake_synth(text, target, **kwargs):
                Path(target).write_bytes(b"ID3" + b"\x03" * 400)
                return {"duration_seconds": 1.0}

            mock_client.synthesize.side_effect = fake_synth
            env = {
                "TTS_FORCE_PROVIDER": "voicestudio",
                "TTS_VOICESTUDIO_MIXED_MODE": "chunk_concat",
                "TTS_VOICESTUDIO_BASE_SPEED": "1.0",
                "TTS_VOICESTUDIO_TARGET_SPEED_ZH": "0.75",
                "TTS_VOICESTUDIO_CHUNK_GAP_MS": "70",
            }
            with patch.dict(os.environ, env, clear=False):
                narrator = Task4DExplanationNarrator()
                narrator._configure_for_lang("fr")
                narrator._lang = "fr"
                narrator._voicestudio_client = mock_client
                with patch.object(narrator, "_concat_audio", side_effect=lambda files, out: Path(out).write_bytes(b"RIFF" + b"\x04" * 400)), \
                     patch.object(narrator, "_concat_audio_with_gap", side_effect=lambda files, out, gap_ms=70: Path(out).write_bytes(b"ID3" + b"\x04" * 800)) as concat_mock:
                    narrator._synthesize_voicestudio("Wang Peng demande : [zh:寒假你回家吗？]. Cela signifie...", out_path)

            calls = mock_client.synthesize.call_args_list
            self.assertEqual(len(calls), 3)
            self.assertEqual(calls[0].kwargs["language"], "fr")
            self.assertEqual(calls[0].kwargs["speed"], 1.0)
            self.assertEqual(calls[1].kwargs["voice"], "chilan_narrator_zh")
            self.assertEqual(calls[1].kwargs["language"], "zh")
            self.assertEqual(calls[1].kwargs["speed"], 0.75)
            # Leading orphan period must be stripped so OmniVoice never reads "dot".
            self.assertFalse(calls[2].args[0].startswith("."))
            self.assertEqual(calls[2].kwargs["language"], "fr")
            self.assertEqual(calls[2].kwargs["speed"], 1.0)
            self.assertEqual(concat_mock.call_args.kwargs["gap_ms"], 70)

    def test_narrator_uses_static_kana_dictionary_clip_when_present(self):
        from content_builder.zh.integrated_chinese.tasks.narration_audio import Task4DExplanationNarrator

        with tempfile.TemporaryDirectory() as tmp:
            kana_dir = Path(tmp) / "kana"
            kana_dir.mkdir()
            wa_clip = kana_dir / "は.mp3"
            wa_clip.write_bytes(b"ID3" + b"\x02" * 400)
            self.assertEqual(resolve_static_kana_clip("は", kana_dict_dir=kana_dir), wa_clip)

            out_path = Path(tmp) / "out.mp3"
            mock_client = MagicMock()

            def fake_synth(text, target, **kwargs):
                Path(target).write_bytes(b"ID3" + b"\x03" * 400)
                return {"duration_seconds": 1.0}

            mock_client.synthesize.side_effect = fake_synth

            env = {
                "TTS_FORCE_PROVIDER": "voicestudio",
                "TTS_VOICESTUDIO_JA_KANA_DICT_DIR": str(kana_dir),
                "TTS_VOICESTUDIO_MIXED_MODE": "chunk_concat",
            }
            with patch.dict(os.environ, env, clear=False):
                narrator = Task4DExplanationNarrator()
                narrator._configure_for_lang("zh")
                narrator._lang = "zh"
                narrator._voicestudio_client = mock_client
                with patch.object(narrator, "_concat_audio", side_effect=lambda files, out: Path(out).write_bytes(b"RIFF" + b"\x04" * 400)), \
                     patch.object(narrator, "_concat_audio_with_gap", side_effect=lambda files, out, gap_ms=70: Path(out).write_bytes(b"ID3" + b"\x04" * 800)) as concat_mock:
                    narrator._synthesize_voicestudio("助词[ja:は]提示主题。", out_path)

            # Only the 2 Chinese spans should hit TTS; [ja:は] comes straight from static kana dict!
            synth_texts = [call.args[0] for call in mock_client.synthesize.call_args_list]
            self.assertEqual(len(synth_texts), 2)
            self.assertNotIn("は", synth_texts)
            self.assertEqual(concat_mock.call_count, 1)
            self.assertEqual(len(concat_mock.call_args.args[0]), 3)

    def test_mnn_lesson_audio_voicestudio_role_mapping_and_render(self):
        from content_builder.ja.minna_no_nihongo.tasks.lesson_audio import MinnaNoNihongoLessonAudioRenderer

        renderer = MinnaNoNihongoLessonAudioRenderer(provider="voicestudio")
        self.assertEqual(renderer.provider, "voicestudio")
        self.assertEqual(renderer.resolve_voice("マイク・ミラー", source_section="dialogue"), "chilan_ja_keita")
        self.assertEqual(renderer.resolve_voice("佐藤けい子", source_section="dialogue"), "chilan_ja_nanami")

        lesson_data = {
            "lesson_metadata": {"lesson_id": 1, "course_id": 303, "title": "Lesson 1"},
            "course_content": {
                "dialogue": {
                    "lines": [
                        {"line_ref": 1, "speaker": "マイク・ミラー", "text": "はじめまして。"},
                    ]
                }
            },
        }
        mock_client = MagicMock()

        def fake_synth(text, target, **kwargs):
            Path(target).write_bytes(b"ID3" + b"\x05" * 600)
            return {"duration_seconds": 1.2}

        mock_client.synthesize.side_effect = fake_synth
        renderer._voicestudio_client = mock_client

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(renderer, "_probe_audio_duration_seconds", return_value=1.2), \
                 patch.object(renderer, "_compose_full_audio", side_effect=lambda files, out: (Path(out).write_bytes(b"ID3" * 200), Path(out))[1]):
                result = renderer.render_sentence_audio_assets(lesson_data, output_dir=Path(tmp), dry_run=False)

        assets = result["lesson_audio_assets"]
        self.assertEqual(assets["provider"], "voicestudio")
        self.assertEqual(assets["items"][0]["provider"], "voicestudio")
        self.assertEqual(assets["items"][0]["voice"], "chilan_ja_keita")
        self.assertEqual(mock_client.synthesize.call_args.kwargs["language"], "ja")
        self.assertEqual(mock_client.synthesize.call_args.kwargs["speed"], 0.9)

    def test_ic_dialogue_audio_voicestudio_role_mapping_and_render(self):
        from content_builder.zh.integrated_chinese.tasks.dialogue_audio import Task4BLessonAudioRenderer

        renderer = Task4BLessonAudioRenderer(provider="voicestudio")
        self.assertEqual(renderer.provider, "voicestudio")
        self.assertEqual(renderer.sample_rate, 24000)

        lesson_data = {
            "lesson_metadata": {"lesson_id": 101, "course_id": 1, "title": "Greetings"},
            "course_content": {
                "dialogues": [
                    {
                        "lines": [
                            {"role": "王朋", "words": [{"cn": "你好！"}]},
                            {"role": "李友", "words": [{"cn": "你好！"}]},
                        ]
                    }
                ]
            },
        }
        mock_client = MagicMock()
        mock_client.recipe_metadata.return_value = {"mode": "http", "model": "omnivoice"}

        def fake_synth(text, target, **kwargs):
            Path(target).write_bytes(b"ID3" + b"\x06" * 600)
            return {"duration_seconds": 1.1}

        mock_client.synthesize.side_effect = fake_synth
        renderer._voicestudio_client = mock_client

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(renderer, "_probe_audio_duration_seconds", return_value=1.1), \
                 patch.object(renderer, "_compose_full_lesson_audio", side_effect=lambda files, out: (Path(out).write_bytes(b"ID3" * 200), Path(out))[1]):
                result = renderer.render_sentence_audio_assets(lesson_data, output_dir=Path(tmp))

        assets = result["lesson_audio_assets"]
        self.assertEqual(assets["provider"], "voicestudio")
        self.assertEqual([item["voice_profile"] for item in assets["items"]], ["chilan_zh_wangpeng", "chilan_zh_liyou"])
        self.assertEqual(mock_client.synthesize.call_count, 2)

    def test_intro_and_language_pipeline_respect_voicestudio_force_switch(self):
        import generate_intro_narration as intro
        from content_builder.zh.integrated_chinese.scripts.run_language_pipeline import _ensure_tts_env

        env = {"TTS_FORCE_PROVIDER": "voicestudio"}
        with patch.dict(os.environ, env, clear=False):
            os.environ.pop("TTS_EXPLANATION_PROVIDER_EN", None)
            intro.configure_intro_tts_defaults("en")
            self.assertNotIn("TTS_EXPLANATION_PROVIDER_EN", os.environ)

            args = MagicMock(lang="fr", dry_run=True)
            _ensure_tts_env(args)  # Must not raise even without Azure keys


if __name__ == "__main__":
    unittest.main()
