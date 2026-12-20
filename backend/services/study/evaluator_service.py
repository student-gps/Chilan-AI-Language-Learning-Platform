import re
from typing import Any, Dict, List, Optional

from services.llm.tools import LanguageTools
from services.utils.monitor import PerformanceMonitor


class StudyEvaluator:
    _SENTENCE_PUNCT_RE = re.compile(r"[.!?。？！…]")
    _NON_GLOSS_QUESTION_TYPES = frozenset({
        "LISTEN_WRITE",
        "SPEAK",
        "PATTERN_DRILL",
        "PARTICLE_FILL",
        "CONJUGATION",
        "TONE_MARKING",
        "MEASURE_WORD_FILL",
        "SENTENCE_SOURCE_TO_TARGET",
        "SENTENCE_TARGET_TO_SOURCE",
        "TARGET_LISTEN_WRITE",
        "TARGET_SPEAK",
        "CN_LISTEN_WRITE",
        "JA_LISTEN_WRITE",
        "JA_SPEAK",
        "SUPPORT_TO_TARGET",
    })
    SPEECH_DEFAULT_CONFIG = {
        "pass_threshold": 0.88,
        "review_threshold": 0.78,
        "min_asr_confidence": 0.60,
        "max_attempts": 3,
        "max_duration_sec": 15,
        "allow_paraphrase": True,
    }

    def __init__(self, tools: LanguageTools):
        self.tools = tools

    def _clean(self, text: str) -> str:
        if not text:
            return ""
        return re.sub(r"[^\w\u4e00-\u9fa5]", "", text).lower()

    @staticmethod
    def _to_optional_float(value: Any) -> Optional[float]:
        try:
            if value is None or value == "":
                return None
            return float(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _clamp(value: float, min_value: float, max_value: float) -> float:
        return max(min_value, min(max_value, value))

    @staticmethod
    def _to_bool(value: Any, default: bool = True) -> bool:
        if value is None:
            return default
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"1", "true", "yes", "y", "on"}:
                return True
            if normalized in {"0", "false", "no", "n", "off"}:
                return False
        return default

    @classmethod
    def expand_exact_standards(
        cls,
        standards: List[str],
        *,
        origin: str = "",
        q_type: str = "",
    ) -> List[str]:
        """Expand comma/semicolon-separated vocab gloss lists while preserving sentence answers intact."""
        expanded: List[str] = []
        seen = set()

        def _add(val: str) -> None:
            cleaned = (val or "").strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                expanded.append(cleaned)

        normalized_type = (q_type or "").strip().upper()
        origin_text = (origin or "").strip()
        can_split_gloss = (
            normalized_type not in cls._NON_GLOSS_QUESTION_TYPES
            and not normalized_type.endswith("_SPEAK")
            and bool(origin_text)
            and len(origin_text) <= 8
            and not cls._SENTENCE_PUNCT_RE.search(origin_text)
            and "..." not in origin_text
        )

        for std in standards or []:
            text = str(std or "").strip()
            if not text:
                continue
            _add(text)
            if not can_split_gloss:
                continue
            if cls._SENTENCE_PUNCT_RE.search(text) or "..." in text:
                continue
            parts: List[str] = []
            buf: List[str] = []
            depth = 0
            for ch in text:
                if ch in "(（":
                    depth += 1
                elif ch in ")）" and depth > 0:
                    depth -= 1
                elif ch in ",;；" and depth == 0:
                    seg = "".join(buf).strip()
                    if seg:
                        parts.append(seg)
                    buf = []
                    continue
                buf.append(ch)
            tail = "".join(buf).strip()
            if tail:
                parts.append(tail)
            if len(parts) >= 2 and all(len(p.split()) <= 5 for p in parts):
                for part in parts:
                    _add(part)

        return expanded

    def check_exact(self, user_ans: str, standards: List[str]) -> bool:
        cleaned_user = self._clean(user_ans)
        return any(cleaned_user == self._clean(s) for s in standards)

    def get_speech_eval_config(self, raw_config: Any = None) -> Dict[str, Any]:
        cfg = dict(self.SPEECH_DEFAULT_CONFIG)
        if not isinstance(raw_config, dict):
            return cfg

        pass_threshold = self._to_optional_float(raw_config.get("pass_threshold"))
        review_threshold = self._to_optional_float(raw_config.get("review_threshold"))
        min_asr_confidence = self._to_optional_float(raw_config.get("min_asr_confidence"))

        if pass_threshold is not None:
            cfg["pass_threshold"] = self._clamp(pass_threshold, 0.0, 1.0)
        if review_threshold is not None:
            cfg["review_threshold"] = self._clamp(review_threshold, 0.0, 1.0)
        if min_asr_confidence is not None:
            cfg["min_asr_confidence"] = self._clamp(min_asr_confidence, 0.0, 1.0)

        if cfg["review_threshold"] > cfg["pass_threshold"]:
            cfg["review_threshold"] = cfg["pass_threshold"]

        try:
            max_attempts = int(raw_config.get("max_attempts"))
            if max_attempts > 0:
                cfg["max_attempts"] = max_attempts
        except (TypeError, ValueError):
            pass

        try:
            max_duration_sec = int(raw_config.get("max_duration_sec"))
            if max_duration_sec > 0:
                cfg["max_duration_sec"] = max_duration_sec
        except (TypeError, ValueError):
            pass

        if "allow_paraphrase" in raw_config:
            cfg["allow_paraphrase"] = self._to_bool(raw_config.get("allow_paraphrase"), default=True)

        return cfg

    def check_speech_readiness(
        self,
        asr_text: str,
        asr_confidence: Optional[float],
        speech_eval_config: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        cfg = self.get_speech_eval_config(speech_eval_config)
        transcript = (asr_text or "").strip()
        if not transcript:
            return {
                "level": 1,
                "isCorrect": False,
                "message": "Speech transcript is empty. Please record again.",
                "judgedBy": "ASR Guard",
                "shouldRetry": True,
            }

        confidence = self._to_optional_float(asr_confidence)
        if confidence is None:
            return None
        if confidence < cfg["min_asr_confidence"]:
            return {
                "level": 1,
                "isCorrect": False,
                "message": f"ASR confidence is low ({confidence:.2f} < {cfg['min_asr_confidence']:.2f}). Please record again.",
                "judgedBy": "ASR Guard",
                "shouldRetry": True,
            }
        return None

    @staticmethod
    def _normalize_ai_result(raw_res: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(raw_res, dict):
            return {
                "level": 2,
                "isCorrect": False,
                "message": "Evaluation complete. Please improve and try again.",
                "judgedBy": "LLM Mentor",
            }

        try:
            level = int(raw_res.get("level", 2))
        except (TypeError, ValueError):
            level = 2
        level = max(1, min(4, level))

        is_correct_raw = raw_res.get("is_correct")
        if isinstance(is_correct_raw, bool):
            is_correct = is_correct_raw
        else:
            is_correct = level >= 3

        message = str(raw_res.get("explanation", "Evaluation complete."))

        if is_correct and level < 3:
            level = 3
        if not is_correct and level > 2:
            level = 2

        return {
            "level": level,
            "isCorrect": is_correct,
            "message": message,
            "judgedBy": "LLM Mentor",
        }

    async def process_judge(
        self,
        q_type,
        user_ans,
        origin,
        std_answers,
        pm=None,
        input_mode: str = "text",
        asr_confidence: Optional[float] = None,
        speech_eval_config: Optional[Dict[str, Any]] = None,
        item_metadata: Optional[Dict[str, Any]] = None,
    ):
        if pm is None:
            pm = PerformanceMonitor()

        if (input_mode or "").strip().lower() == "speech":
            retry_res = self.check_speech_readiness(
                asr_text=user_ans,
                asr_confidence=asr_confidence,
                speech_eval_config=speech_eval_config,
            )
            if retry_res:
                pm.report()
                return retry_res

        raw_res = await self.tools.judge_with_ai(
            q_type, origin, user_ans, std_answers, pm=pm, metadata=item_metadata,
        )
        final_res = self._normalize_ai_result(raw_res)
        pm.report()
        return final_res
