from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path


BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.append(str(BACKEND_DIR))

from content_builder.ja.minna_no_nihongo.tasks.practice_generator import MinnaNoNihongoPracticeGenerator
from content_builder.ja.minna_no_nihongo.tasks.vocab_memory import MinnaNoNihongoVocabMemory


class MnnVocabExampleBackfillTests(unittest.TestCase):
    def _payload(self, vocabulary, *, dialogue=None):
        return {
            "lesson_metadata": {"lesson_id": 1, "lesson_slug": "lesson001", "course_id": 303},
            "course_content": {
                "sentence_patterns": [],
                "example_sentences": [],
                "dialogue": {"lines": dialogue or []},
                "vocabulary": vocabulary,
            },
        }

    def test_exact_matching_hydrates_dialogue_example_and_tracks_provenance(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            memory = MinnaNoNihongoVocabMemory(Path(tmpdir))
            payload = self._payload(
                [{"term": "おはようございます", "reading": "おはようございます", "translation": "早上好"}],
                dialogue=[{
                    "line_ref": 1,
                    "text": "おはようございます。",
                    "reading": "おはようございます。",
                    "translation": "早上好。",
                }],
            )

            annotated = memory.annotate_lesson(payload)
            example = annotated["course_content"]["vocabulary"][0]["example_sentence"]

            self.assertEqual(example["text"], "おはようございます。")
            self.assertEqual(example["source_section"], "dialogue")
            self.assertEqual(example["source_ref"], 1)

    def test_save_lesson_vocabulary_handles_entries_without_example(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            memory = MinnaNoNihongoVocabMemory(Path(tmpdir))
            payload = self._payload([
                {"term": "補充語", "reading": "ほじゅうご", "translation": "补充词"},
            ])

            memory.save_lesson_vocabulary(payload)
            stored = json.loads(memory.memory_file.read_text(encoding="utf-8"))

            self.assertEqual(stored["補充語"][0]["example"]["text"], "")

    def test_vocabulary_context_deduplicates_visible_current_and_historical_example(self):
        generator = MinnaNoNihongoPracticeGenerator()
        examples = generator._context_examples_for_vocab({
            "example_sentence": {
                "text": "どうも。",
                "reading": "どうも。",
                "translation": "谢谢。",
                "source_section": "dialogue",
                "source_ref": 2,
            },
            "historical_examples": [{
                "text": "どうも。",
                "reading": "どうも。",
                "translation": "谢谢。",
                "source_section": "sentence_patterns",
                "source_ref": 1,
            }],
        })

        self.assertEqual(len(examples), 1)
        self.assertEqual(examples[0]["source_section"], "dialogue")

    def test_vocabulary_context_keeps_distinct_history_after_current_example(self):
        generator = MinnaNoNihongoPracticeGenerator()
        examples = generator._context_examples_for_vocab({
            "example_sentence": {"text": "どうも。", "reading": "どうも。", "translation": "谢谢。"},
            "historical_examples": [
                {"text": "どうも すみません。", "reading": "どうも すみません。", "translation": "实在抱歉。"},
            ],
        })

        self.assertEqual([item["text"] for item in examples], ["どうも。", "どうも すみません。"])


if __name__ == "__main__":
    unittest.main()
