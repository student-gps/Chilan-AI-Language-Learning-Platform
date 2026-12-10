import asyncio
import os
import sys
import types
from pathlib import Path


CURRENT_DIR = Path(__file__).resolve().parent
BACKEND_DIR = CURRENT_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.append(str(BACKEND_DIR))

if "google.generativeai" not in sys.modules:
    google_pkg = sys.modules.get("google") or types.ModuleType("google")
    if not hasattr(google_pkg, "__path__"):
        google_pkg.__path__ = []
    google_genai_mod = types.ModuleType("google.generativeai")
    google_modern_genai = sys.modules.get("google.genai") or types.ModuleType("google.genai")
    google_modern_genai_types = sys.modules.get("google.genai.types") or types.ModuleType("google.genai.types")

    def _embed_content(*args, **kwargs):  # noqa: ARG001, ARG002
        return {"embedding": [0.0]}

    class _DummyClient:
        def __init__(self, *args, **kwargs):  # noqa: ARG002
            pass

        class models:
            @staticmethod
            def generate_content_stream(*args, **kwargs):  # noqa: ARG001, ARG002
                return []

            @staticmethod
            def embed_content(*args, **kwargs):  # noqa: ARG001, ARG002
                return types.SimpleNamespace(embeddings=[types.SimpleNamespace(values=[0.0])])

    class _DummyGenerateContentConfig:
        def __init__(self, *args, **kwargs):  # noqa: ARG002
            pass

    google_genai_mod.configure = lambda *args, **kwargs: None  # noqa: E731
    google_genai_mod.embed_content = _embed_content
    google_modern_genai.Client = _DummyClient
    google_modern_genai.types = google_modern_genai_types
    google_modern_genai_types.GenerateContentConfig = _DummyGenerateContentConfig
    google_pkg.generativeai = google_genai_mod
    google_pkg.genai = google_modern_genai
    sys.modules["google"] = google_pkg
    sys.modules["google.generativeai"] = google_genai_mod
    sys.modules.setdefault("google.genai", google_modern_genai)
    sys.modules.setdefault("google.genai.types", google_modern_genai_types)

from services.speech.asr_service import ASRService  # noqa: E402
from services.study.evaluator_service import StudyEvaluator  # noqa: E402
from services.utils.monitor import PerformanceMonitor  # noqa: E402


PerformanceMonitor.ENABLED = False


class FakeTools:
    def __init__(self, response):
        self.response = response
        self.calls = 0

    async def judge_with_ai(self, q_type, question, user_ans, standards, pm=None, metadata=None):  # noqa: ARG002
        self.calls += 1
        return self.response


class DummyASRService(ASRService):
    def _transcribe_with_openai(self, audio_bytes, filename, language, prompt):  # noqa: ARG002
        return {
            "transcript": "你好",
            "confidence": 0.91,
            "provider": "openai",
            "model": self.openai_model,
        }


def test_asr_service():
    os.environ["ASR_PROVIDER"] = "openai"
    os.environ["ASR_MAX_AUDIO_BYTES"] = "1024"

    service = DummyASRService()
    result = service.transcribe(
        audio_bytes=b"1234",
        filename="sample.webm",
        content_type="audio/webm",
        language="zh",
        prompt=None,
    )
    assert result["transcript"] == "你好"
    assert result["confidence"] == 0.91
    assert result["provider"] == "openai"

    try:
        service.transcribe(audio_bytes=b"x" * 2048)
        raise AssertionError("Expected oversize audio to fail")
    except ValueError as exc:
        assert "too large" in str(exc)

    os.environ["ASR_PROVIDER"] = "mock_provider"
    bad_provider = ASRService()
    try:
        bad_provider.transcribe(audio_bytes=b"123")
        raise AssertionError("Expected unsupported provider to fail")
    except RuntimeError as exc:
        assert "Unsupported ASR provider" in str(exc)


async def test_evaluator_service():
    tools = FakeTools({"level": 4, "is_correct": True, "explanation": "unused"})
    evaluator = StudyEvaluator(tools=tools)
    speech_cfg = {"min_asr_confidence": 0.60}

    assert evaluator.check_exact("我喜欢学习中文！", ["我喜欢学习中文"]) is True
    assert tools.calls == 0

    retry_res = evaluator.check_speech_readiness(
        asr_text="我喜欢学习中文",
        asr_confidence=0.45,
        speech_eval_config=speech_cfg,
    )
    assert retry_res is not None
    assert retry_res["shouldRetry"] is True

    llm_tools = FakeTools({"level": 4, "is_correct": True, "explanation": "语义准确"})
    evaluator_llm = StudyEvaluator(tools=llm_tools)
    mid_res = await evaluator_llm.process_judge(
        q_type="SPEAK",
        user_ans="我平时会看书",
        origin="I usually read books.",
        std_answers=["我平时看书"],
        input_mode="speech",
        asr_confidence=0.90,
        speech_eval_config=speech_cfg,
    )
    assert llm_tools.calls == 1
    assert mid_res["judgedBy"] == "LLM Mentor"
    assert mid_res["isCorrect"] is True

    wrong_tools = FakeTools({"level": 1, "is_correct": False, "explanation": "意思不符"})
    evaluator_wrong = StudyEvaluator(tools=wrong_tools)
    wrong_res = await evaluator_wrong.process_judge(
        q_type="SPEAK",
        user_ans="noise",
        origin="I usually read books.",
        std_answers=["correct answer"],
        input_mode="speech",
        asr_confidence=0.90,
        speech_eval_config=speech_cfg,
    )
    assert wrong_res["isCorrect"] is False
    assert wrong_res["judgedBy"] == "LLM Mentor"
    assert wrong_tools.calls == 1


def main():
    test_asr_service()
    asyncio.run(test_evaluator_service())
    print("SMOKE TEST PASS: voice MVP core logic is working.")


if __name__ == "__main__":
    main()
