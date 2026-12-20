"""
Unit tests for StudyEvaluator — pure logic, no DB or network.
Cover normalized matching, legacy config compatibility, and Regex-to-LLM judging.
"""
import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services.study.evaluator_service import StudyEvaluator


def _make_evaluator(ai_result=None):
    """返回一个 tools.judge_with_ai 被 mock 的 evaluator。"""
    tools = MagicMock()
    tools.judge_with_ai = AsyncMock(return_value=ai_result or {
        "level": 3,
        "is_correct": True,
        "explanation": "Good answer.",
    })
    return StudyEvaluator(tools=tools)


def run(coro):
    return asyncio.run(coro)


# ─────────────────────────────────────────────
# check_exact
# ─────────────────────────────────────────────
class TestCheckExact(unittest.TestCase):
    def setUp(self):
        self.ev = _make_evaluator()

    def test_exact_match(self):
        self.assertTrue(self.ev.check_exact("hello", ["hello"]))

    def test_case_insensitive(self):
        self.assertTrue(self.ev.check_exact("Hello", ["hello"]))

    def test_punctuation_stripped(self):
        # 标点符号应被忽略
        self.assertTrue(self.ev.check_exact("hello!", ["hello"]))
        self.assertTrue(self.ev.check_exact("hello", ["hello!"]))

    def test_multiple_standards_any_match(self):
        self.assertTrue(self.ev.check_exact("hi", ["hello", "hi", "hey"]))

    def test_no_match(self):
        self.assertFalse(self.ev.check_exact("bye", ["hello", "hi"]))

    def test_empty_answer(self):
        self.assertFalse(self.ev.check_exact("", ["hello"]))

    def test_empty_standards(self):
        self.assertFalse(self.ev.check_exact("hello", []))

    def test_chinese_match(self):
        self.assertTrue(self.ev.check_exact("你好", ["你好"]))

    def test_chinese_punctuation_stripped(self):
        self.assertTrue(self.ev.check_exact("你好！", ["你好"]))

    def test_expand_exact_standards_splits_vocab_glosses(self):
        expanded = StudyEvaluator.expand_exact_standards(
            ["bien, bon, agréable, d'accord, c'est convenu"],
            origin="好",
            q_type="CN_TO_FR",
        )
        self.assertTrue(self.ev.check_exact("Bien", expanded))
        self.assertTrue(self.ev.check_exact("d’accord", expanded))
        self.assertTrue(self.ev.check_exact("c'est convenu", expanded))

    def test_expand_exact_standards_respects_parentheses_and_semicolons(self):
        expanded = StudyEvaluator.expand_exact_standards(
            ["Li (un nom de famille) ; prune"],
            origin="李",
            q_type="CN_TO_FR",
        )
        self.assertIn("prune", expanded)
        self.assertTrue(self.ev.check_exact("prune", expanded))

        paren_only = StudyEvaluator.expand_exact_standards(
            ["(measure word for bus stops, train stops, etc.)"],
            origin="站",
            q_type="TRANSLATE",
        )
        self.assertEqual(paren_only, ["(measure word for bus stops, train stops, etc.)"])

    def test_expand_exact_standards_does_not_split_sentences_or_listen_write(self):
        sentence = StudyEvaluator.expand_exact_standards(
            ["请问, 你贵姓?"],
            origin="Puis-je vous demander votre nom de famille ?",
            q_type="FR_TO_CN",
        )
        self.assertEqual(sentence, ["请问, 你贵姓?"])

        listen_write = StudyEvaluator.expand_exact_standards(
            ["是,我是北京人。"],
            origin="是",
            q_type="LISTEN_WRITE",
        )
        self.assertEqual(listen_write, ["是,我是北京人。"])

        ellipsis = StudyEvaluator.expand_exact_standards(
            ["non seulement ..., mais aussi ..."],
            origin="不但…，而且…",
            q_type="CN_TO_FR",
        )
        self.assertEqual(ellipsis, ["non seulement ..., mais aussi ..."])


# ─────────────────────────────────────────────
# get_speech_eval_config
# ─────────────────────────────────────────────
class TestGetSpeechEvalConfig(unittest.TestCase):
    def setUp(self):
        self.ev = _make_evaluator()

    def test_defaults_when_none(self):
        cfg = self.ev.get_speech_eval_config(None)
        self.assertEqual(cfg["pass_threshold"], 0.88)
        self.assertEqual(cfg["review_threshold"], 0.78)
        self.assertEqual(cfg["min_asr_confidence"], 0.60)
        self.assertTrue(cfg["allow_paraphrase"])

    def test_custom_values_applied(self):
        cfg = self.ev.get_speech_eval_config({"pass_threshold": 0.9, "review_threshold": 0.8})
        self.assertAlmostEqual(cfg["pass_threshold"], 0.9)
        self.assertAlmostEqual(cfg["review_threshold"], 0.8)

    def test_review_threshold_clamped_to_pass_threshold(self):
        # review_threshold 不能超过 pass_threshold
        cfg = self.ev.get_speech_eval_config({"pass_threshold": 0.7, "review_threshold": 0.9})
        self.assertLessEqual(cfg["review_threshold"], cfg["pass_threshold"])

    def test_thresholds_clamped_to_01(self):
        cfg = self.ev.get_speech_eval_config({"pass_threshold": 1.5, "min_asr_confidence": -0.1})
        self.assertEqual(cfg["pass_threshold"], 1.0)
        self.assertEqual(cfg["min_asr_confidence"], 0.0)

    def test_allow_paraphrase_false(self):
        cfg = self.ev.get_speech_eval_config({"allow_paraphrase": False})
        self.assertFalse(cfg["allow_paraphrase"])

    def test_allow_paraphrase_string_false(self):
        cfg = self.ev.get_speech_eval_config({"allow_paraphrase": "false"})
        self.assertFalse(cfg["allow_paraphrase"])

    def test_non_dict_returns_defaults(self):
        cfg = self.ev.get_speech_eval_config("invalid")
        self.assertEqual(cfg["pass_threshold"], 0.88)


# ─────────────────────────────────────────────
# _normalize_ai_result
# ─────────────────────────────────────────────
class TestNormalizeAiResult(unittest.TestCase):
    def test_correct_answer_level3(self):
        res = StudyEvaluator._normalize_ai_result({"level": 3, "is_correct": True, "explanation": "Good"})
        self.assertTrue(res["isCorrect"])
        self.assertEqual(res["level"], 3)

    def test_correct_answer_level4(self):
        res = StudyEvaluator._normalize_ai_result({"level": 4, "is_correct": True, "explanation": "Excellent"})
        self.assertTrue(res["isCorrect"])
        self.assertEqual(res["level"], 4)

    def test_incorrect_answer_level1(self):
        res = StudyEvaluator._normalize_ai_result({"level": 1, "is_correct": False, "explanation": "Wrong"})
        self.assertFalse(res["isCorrect"])
        self.assertEqual(res["level"], 1)

    def test_is_correct_true_but_level_low_gets_bumped(self):
        # is_correct=True 但 level=2 → level 应提升到 3
        res = StudyEvaluator._normalize_ai_result({"level": 2, "is_correct": True, "explanation": "ok"})
        self.assertTrue(res["isCorrect"])
        self.assertGreaterEqual(res["level"], 3)

    def test_is_correct_false_but_level_high_gets_dropped(self):
        # is_correct=False 但 level=4 → level 应降到 ≤2
        res = StudyEvaluator._normalize_ai_result({"level": 4, "is_correct": False, "explanation": "wrong"})
        self.assertFalse(res["isCorrect"])
        self.assertLessEqual(res["level"], 2)

    def test_level_inferred_from_is_correct_when_missing(self):
        # 没有 is_correct 字段，从 level 推断
        res = StudyEvaluator._normalize_ai_result({"level": 3, "explanation": "ok"})
        self.assertTrue(res["isCorrect"])

    def test_non_dict_input_returns_safe_default(self):
        res = StudyEvaluator._normalize_ai_result("not a dict")
        self.assertFalse(res["isCorrect"])
        self.assertEqual(res["judgedBy"], "LLM Mentor")

    def test_level_clamped_to_1_4(self):
        res = StudyEvaluator._normalize_ai_result({"level": 99, "is_correct": True, "explanation": ""})
        self.assertLessEqual(res["level"], 4)
        res2 = StudyEvaluator._normalize_ai_result({"level": -5, "is_correct": False, "explanation": ""})
        self.assertGreaterEqual(res2["level"], 1)


# ─────────────────────────────────────────────
# process_judge — text mode
# ─────────────────────────────────────────────
class TestProcessJudgeTextMode(unittest.TestCase):
    def test_unmatched_text_calls_llm(self):
        ev = _make_evaluator()
        result = run(ev.process_judge(
            q_type="CN_TO_EN", user_ans="hi", origin="你好",
            std_answers=["hello"], input_mode="text",
        ))
        self.assertTrue(result["isCorrect"])
        self.assertEqual(result["judgedBy"], "LLM Mentor")
        ev.tools.judge_with_ai.assert_called_once()

    def test_incorrect_meaning_keeps_llm_grade(self):
        ev = _make_evaluator({"level": 2, "is_correct": False, "explanation": "Needs work"})
        result = run(ev.process_judge(
            q_type="CN_TO_EN", user_ans="bye", origin="你好",
            std_answers=["hello"], input_mode="text",
        ))
        ev.tools.judge_with_ai.assert_called_once()
        self.assertFalse(result["isCorrect"])


class TestProcessJudgeSpeechMode(unittest.TestCase):
    def test_empty_transcript_triggers_retry(self):
        ev = _make_evaluator()
        result = run(ev.process_judge(
            q_type="CN_TO_EN", user_ans="", origin="你好",
            std_answers=["hello"], input_mode="speech",
        ))
        self.assertTrue(result.get("shouldRetry"))
        ev.tools.judge_with_ai.assert_not_called()

    def test_low_asr_confidence_triggers_retry(self):
        ev = _make_evaluator()
        result = run(ev.process_judge(
            q_type="CN_TO_EN", user_ans="hello", origin="你好",
            std_answers=["hello"], input_mode="speech", asr_confidence=0.3,
        ))
        self.assertTrue(result.get("shouldRetry"))
        ev.tools.judge_with_ai.assert_not_called()

    def test_reliable_speech_uses_llm_instead_of_similarity_thresholds(self):
        ev = _make_evaluator()
        result = run(ev.process_judge(
            q_type="CN_TO_EN", user_ans="hi there", origin="你好",
            std_answers=["hello"], input_mode="speech", asr_confidence=0.9,
            speech_eval_config={"allow_paraphrase": False, "review_threshold": 1.0},
        ))
        self.assertTrue(result["isCorrect"])
        self.assertEqual(result["judgedBy"], "LLM Mentor")
        ev.tools.judge_with_ai.assert_called_once()


if __name__ == "__main__":
    unittest.main()
