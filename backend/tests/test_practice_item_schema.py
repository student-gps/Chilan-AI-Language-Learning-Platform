import sys
import unittest
from pathlib import Path


BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.append(str(BACKEND_DIR))

from services.llm.prompts import get_eval_prompt
from services.study.practice_item_schema import (
    PracticeItemSchemaError,
    canonicalize_practice_item,
    normalize_language_code,
)


class PracticeItemSchemaTests(unittest.TestCase):
    def test_canonical_translate_requires_explicit_languages(self):
        question_type, metadata = canonicalize_practice_item(
            "TRANSLATE",
            {
                "prompt_language": "ja",
                "answer_language": "zh",
                "feedback_language": "zh",
            },
        )

        self.assertEqual(question_type, "TRANSLATE")
        self.assertEqual(metadata["practice_schema_version"], 2)
        self.assertEqual(metadata["prompt_language"], "ja")
        self.assertEqual(metadata["answer_language"], "zh")
        self.assertEqual(metadata["feedback_language"], "zh")
        self.assertEqual(metadata["answer_mode"], "text")

    def test_canonical_speak_requires_matching_speech_language(self):
        with self.assertRaisesRegex(PracticeItemSchemaError, "speech_language"):
            canonicalize_practice_item(
                "SPEAK",
                {
                    "prompt_language": "zh",
                    "answer_language": "ja",
                    "feedback_language": "zh",
                    "speech_language": "zh",
                },
            )

    def test_legacy_direction_becomes_translate_with_retired_fields_removed(self):
        question_type, metadata = canonicalize_practice_item(
            "JA_TO_CN",
            {"target_language": "ja", "support_language": "zh"},
            defaults={"feedback_language": "zh"},
            retire_legacy_fields=True,
        )

        self.assertEqual(question_type, "TRANSLATE")
        self.assertEqual(metadata["prompt_language"], "ja")
        self.assertEqual(metadata["answer_language"], "zh")
        self.assertEqual(metadata["feedback_language"], "zh")
        self.assertNotIn("target_language", metadata)
        self.assertNotIn("support_language", metadata)

    def test_legacy_pattern_drill_uses_course_language_defaults(self):
        question_type, metadata = canonicalize_practice_item(
            "SUPPORT_TO_TARGET",
            {},
            defaults={
                "course_target_language": "en",
                "course_support_language": "zh",
                "feedback_language": "zh",
            },
        )

        self.assertEqual(question_type, "PATTERN_DRILL")
        self.assertEqual(metadata["prompt_language"], "zh")
        self.assertEqual(metadata["answer_language"], "en")
        self.assertEqual(metadata["feedback_language"], "zh")

    def test_legacy_type_without_language_context_fails(self):
        with self.assertRaisesRegex(PracticeItemSchemaError, "Cannot canonicalize"):
            canonicalize_practice_item("TARGET_TO_SUPPORT", {})

    def test_existing_skill_type_keeps_its_activity_identity(self):
        question_type, metadata = canonicalize_practice_item(
            "TONE_MARKING",
            {
                "prompt_language": "en",
                "answer_language": "zh",
                "feedback_language": "en",
            },
        )

        self.assertEqual(question_type, "TONE_MARKING")
        self.assertEqual(metadata["answer_mode"], "text")

    def test_native_course_language_names_normalize_to_iso_codes(self):
        cases = {
            "english": "en",
            "chinese": "zh",
            "中文": "zh",
            "français": "fr",
            "francais": "fr",
            "日本語": "ja",
            "한국어": "ko",
            "español": "es",
            "espanol": "es",
            "tiếng việt": "vi",
            "português": "pt",
            "portugues": "pt",
            "deutsch": "de",
            "عربية": "ar",
            "ภาษาไทย": "th",
            "русский": "ru",
            "bahasa indonesia": "id",
            "bahasa melayu": "ms",
            "italiano": "it",
            "हिन्दी": "hi",
            "हिंदी": "hi",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(normalize_language_code(raw), expected)

    def test_nfd_french_feedback_language_builds_eval_prompt(self):
        import unicodedata

        nfd_french = unicodedata.normalize("NFD", "français")
        prompt = get_eval_prompt(
            "CN_TO_FR",
            metadata={"feedback_language": nfd_french},
        )
        self.assertIn("French Speakers", prompt)
        self.assertIn("French", prompt)

    def test_hindi_feedback_language_builds_eval_prompt(self):
        prompt = get_eval_prompt(
            "CN_TO_HI",
            metadata={"feedback_language": "हिन्दी"},
        )
        self.assertIn("Hindi Speakers", prompt)
        self.assertIn("Hindi", prompt)


if __name__ == "__main__":
    unittest.main()
