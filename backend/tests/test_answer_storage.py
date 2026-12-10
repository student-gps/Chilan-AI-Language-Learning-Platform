import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from .test_helpers import FakeConnection
from database import remove_answer_embeddings as cleanup
from database import sync_to_db


class TextAnswerSyncTests(unittest.TestCase):
    def test_insert_and_update_need_only_text_answers(self):
        for existing in (False, True):
            with self.subTest(existing=existing), tempfile.TemporaryDirectory() as temp_dir:
                def handler(query, params):
                    if params is not None:
                        self.assertEqual(query.count("%s"), len(params))
                    if "pg_get_constraintdef" in query:
                        return {"fetchone": ("PRIMARY KEY (course_id, lesson_id)",)}
                    if "SELECT 1 FROM lessons" in query or "SELECT 1 FROM language_items" in query:
                        return {"fetchone": (1,) if existing else None}
                    return {}

                db = FakeConnection(handler)
                path = Path(temp_dir) / "lesson.json"
                path.write_text(json.dumps({
                    "lesson_metadata": {"course_id": 1, "lesson_id": 101, "title": "Test"},
                    "database_items": [{
                        "question_id": 1001, "question_type": "CN_TO_EN",
                        "original_text": "你好", "standard_answers": ["Hello", "Hi"],
                    }],
                }), encoding="utf-8")
                with patch.object(sync_to_db, "get_connection", return_value=db):
                    self.assertTrue(sync_to_db.sync_lesson_data(str(path)), sync_to_db.LAST_SYNC_ERROR)
                self.assertEqual(db.commit_calls, 1)
                self.assertTrue(db.closed)
                writes = [
                    (query, params) for query, params in db.executed_queries
                    if "INSERT INTO language_items" in query or "UPDATE language_items" in query
                ]
                self.assertEqual(len(writes), 1)
                self.assertIn(["Hello", "Hi"], writes[0][1])
                self.assertNotIn("embedding", writes[0][0])
                self.assertFalse(any("CREATE EXTENSION" in query or "answer_embeddings" in query for query, _ in db.executed_queries))


class AnswerVectorCleanupTests(unittest.TestCase):
    def _db(self, *, fail_cleanup=False):
        def handler(query, params):
            if fail_cleanup and query == cleanup.CLEANUP_STATEMENTS[-1]:
                raise RuntimeError("unexpected dependent object")
            if "pg_database_size" in query:
                return {"fetchone": ("100 MB",)}
            if "to_regclass" in query:
                return {"fetchone": (None,)}
            return {}
        return FakeConnection(handler)

    def test_default_preview_is_read_only(self):
        db = self._db()
        with patch.object(cleanup, "get_connection", return_value=db), contextlib.redirect_stdout(io.StringIO()):
            cleanup.remove_answer_embeddings()
        self.assertTrue(all(query.lstrip().startswith("SELECT") for query, _ in db.executed_queries))
        self.assertEqual(db.commit_calls, 0)
        self.assertTrue(db.closed)

    def test_cleanup_is_repeatable_on_an_already_clean_schema(self):
        for _ in range(2):
            db = self._db()
            with patch.object(cleanup, "get_connection", return_value=db), contextlib.redirect_stdout(io.StringIO()):
                cleanup.remove_answer_embeddings(apply=True)
            statements = [query for query, _ in db.executed_queries]
            self.assertTrue(all(statement in statements for statement in cleanup.CLEANUP_STATEMENTS))
            self.assertFalse(any("CASCADE" in query or "DROP EXTENSION" in query for query in statements))
            self.assertEqual(db.commit_calls, 1)

    def test_dependency_failure_rolls_back_entire_cleanup(self):
        db = self._db(fail_cleanup=True)
        with patch.object(cleanup, "get_connection", return_value=db), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(RuntimeError):
                cleanup.remove_answer_embeddings(apply=True)
        self.assertEqual(db.commit_calls, 0)
        self.assertEqual(db.rollback_calls, 1)
        self.assertTrue(db.closed)


if __name__ == "__main__":
    unittest.main()
