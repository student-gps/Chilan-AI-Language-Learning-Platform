import sys
import time
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from psycopg2.extras import RealDictCursor

sys.path.append(str(Path(__file__).resolve().parent.parent))
from database.connection import get_connection
from dependencies.auth import (
    require_current_user_id,
    require_dev_endpoints_enabled,
    require_matching_user_id,
)
from services.billing.billing_service import assert_active_study_access
from services.course_registry import is_course_enabled
from services.speech import ASRService
from services.storage.media_storage import get_media_storage
from services.study.access_service import (
    assert_active_course_enrollment,
    assert_course_enabled,
    assert_lesson_belongs_to_course,
    get_item_course_context,
    get_lesson_audio_asset,
)
from services.study.init_flow_service import (
    init_study_flow as init_study_flow_service,
    load_lesson_practice_items,
)
from services.study.knowledge_service import build_vocabulary_knowledge_payload
from services.study.lesson_progress_service import (
    complete_lesson as complete_lesson_service,
    mark_lesson_content_viewed as mark_lesson_content_viewed_service,
    save_practice_progress as save_practice_progress_service,
)
from services.study.media_hydration import (
    _normalize_explanation_video_urls,
    _normalize_lesson_audio_assets,
    _normalize_teaching_video,
    _normalize_video_render_plan,
    _to_optional_float,
    _to_optional_int,
    hydrate_explanation_video_urls,
    hydrate_lesson_audio_urls,
)
from services.study.scheduler import FSRSScheduler
from services.study.schema_migrations import (
    ensure_language_item_progress_item_key,
    ensure_lesson_progress_columns,
    ensure_review_logs_item_columns,
    ensure_vocabulary_knowledge_table,
    run_startup_migrations,
)
from services.study.tts_service import TTS_CACHE_DIR, generate_cached_tts_file
from services.utils.monitor import PerformanceMonitor

router = APIRouter(tags=["Study Flow"])

# --- Global singletons ---
engine = None
llm_tools = None
scheduler = FSRSScheduler()
evaluator_service = None
asr_service = ASRService()
cos_media_storage = get_media_storage(optional=True)
_VOCAB_KNOWLEDGE_SCHEMA_READY = False


def _get_llm_tools():
    from services.llm.base_engine import LLMEngine
    from services.llm.tools import LanguageTools

    global engine, llm_tools
    if llm_tools is None:
        engine = LLMEngine.from_env()
        llm_tools = LanguageTools(engine=engine)
    return llm_tools


def _get_evaluator_service():
    from services.study.evaluator_service import StudyEvaluator

    global evaluator_service
    if evaluator_service is None:
        evaluator_service = StudyEvaluator(tools=_get_llm_tools())
    return evaluator_service


def _hydrate_explanation_video_urls(payload: Any) -> Dict[str, Any]:
    return hydrate_explanation_video_urls(payload, cos_media_storage)


def _hydrate_lesson_audio_urls(payload: Dict[str, Any]) -> Dict[str, Any]:
    return hydrate_lesson_audio_urls(payload, cos_media_storage)


def _run_startup_migrations():
    global _VOCAB_KNOWLEDGE_SCHEMA_READY
    if run_startup_migrations(get_connection):
        _VOCAB_KNOWLEDGE_SCHEMA_READY = True


_run_startup_migrations()


# --- Request schemas ---
class EvaluateRequest(BaseModel):
    user_id: str | None = None
    item_id: Optional[int] = None
    course_id: Optional[int] = None
    lesson_id: int = 0
    question_id: int = 0
    question_type: str = ""
    original_text: str = ""
    original_pinyin: str = ""
    standard_answers: List[str] = Field(default_factory=list)
    user_answer: str = ""
    input_mode: str = "text"
    asr_text: str = ""
    audio_meta: Dict[str, Any] = Field(default_factory=dict)
    forfeit: bool = False


class ContentViewedRequest(BaseModel):
    user_id: str | None = None
    course_id: int = 1
    lesson_id: int


class CompleteLessonRequest(BaseModel):
    user_id: str | None = None
    course_id: int
    lesson_id: int


class PracticeProgressRequest(BaseModel):
    user_id: str | None = None
    course_id: int
    lesson_id: int
    current_index: int


class AudioUrlRequest(BaseModel):
    course_id: int
    lesson_id: int
    asset_ref: str


def _record_review_progress(
    cur,
    *,
    user_id: str,
    question_id: int,
    item_pk: int,
    course_id: int,
    lesson_id: int,
    level: int,
    current_state: int,
    stability: float | None,
    difficulty: float | None,
    history: list | None,
    input_mode: str,
    forfeited: bool,
    asr_text: str | None,
    asr_confidence: float | None,
    audio_duration_ms: int | None,
) -> None:
    new_s, new_d, next_r = scheduler.calc_next_review(stability or 0.5, difficulty or 5.0, level)
    new_hist = ((history or []) + [level])[-5:]
    cur.execute("""
        INSERT INTO user_progress_of_language_items
            (user_id, question_id, item_id, stability, difficulty, state, recent_history, is_mastered, last_review, next_review)
        VALUES (%s::uuid, %s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP, %s)
        ON CONFLICT (user_id, item_id)
        DO UPDATE SET
            question_id = EXCLUDED.question_id,
            stability = EXCLUDED.stability,
            difficulty = EXCLUDED.difficulty,
            state = EXCLUDED.state,
            recent_history = EXCLUDED.recent_history,
            is_mastered = EXCLUDED.is_mastered,
            last_review = CURRENT_TIMESTAMP,
            next_review = EXCLUDED.next_review;
    """, (
        user_id, question_id, item_pk,
        new_s, new_d, current_state, new_hist,
        scheduler.check_mastery(new_hist), next_r,
    ))
    cur.execute("""
        INSERT INTO review_logs
            (
                user_id, question_id, item_id, course_id, lesson_id, rating, state, review_time, stability, difficulty,
                input_mode, forfeited, asr_text, asr_confidence, vector_score, audio_duration_ms
            )
        VALUES (%s::uuid, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP, %s, %s, %s, %s, %s, %s, %s, %s)
    """, (
        user_id, question_id, item_pk,
        course_id, lesson_id, level, current_state, new_s, new_d,
        input_mode, forfeited, asr_text, asr_confidence, None, audio_duration_ms,
    ))


# --- Routes ---
@router.get("/study/init")
async def init_study_flow(
    course_id: int = 1,
    lesson_id: int = None,
    browse: bool = False,
    defer_practice: bool = False,
    user_id: str | None = None,
    current_user_id: str = Depends(require_current_user_id),
):
    require_matching_user_id(user_id, current_user_id)
    try:
        return init_study_flow_service(
            user_id=current_user_id,
            course_id=course_id,
            cos_media_storage=cos_media_storage,
            lesson_id=lesson_id,
            prefer_local_content=browse,
            defer_practice_items=defer_practice,
        )
    except HTTPException:
        raise
    except Exception as e:
        print(f"❌ Init Flow Error: {e}")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail="加载学习流失败，请检查后端日志")


@router.get("/study/practice_items")
async def get_lesson_practice_items(
    course_id: int,
    lesson_id: int,
    user_id: str | None = None,
    current_user_id: str = Depends(require_current_user_id),
):
    require_matching_user_id(user_id, current_user_id)
    try:
        return load_lesson_practice_items(
            user_id=current_user_id,
            course_id=course_id,
            lesson_id=lesson_id,
        )
    except HTTPException:
        raise
    except Exception as e:
        print(f"❌ Practice Items Error: {e}")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail="加载练习题失败，请检查后端日志")


@router.post("/study/speech/transcribe")
async def transcribe_speech(
    audio: UploadFile = File(...),
    item_id: int = Form(...),
    language: str = Form("zh"),
    prompt: str = Form(""),
    current_user_id: str = Depends(require_current_user_id),
):
    conn = None
    try:
        conn = get_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        item = get_item_course_context(cur, item_id=item_id)
        assert_course_enabled(cur, course_id=item["course_id"])
        assert_active_course_enrollment(cur, user_id=current_user_id, course_id=item["course_id"])
        assert_active_study_access(cur, user_id=current_user_id)
    finally:
        if conn:
            conn.close()

    try:
        if not audio:
            raise HTTPException(status_code=400, detail="Audio file is required.")

        audio_bytes = await audio.read()
        if not audio_bytes:
            raise HTTPException(status_code=400, detail="Audio file is empty.")

        if len(audio_bytes) > asr_service.max_audio_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"Audio file too large. Max {asr_service.max_audio_bytes} bytes.",
            )

        result = asr_service.transcribe(
            audio_bytes=audio_bytes,
            filename=audio.filename or "speech.webm",
            content_type=audio.content_type or "",
            language=(language or "").strip() or None,
            prompt=(prompt or "").strip() or None,
        )
        return {"status": "success", "data": result}
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e))
    except Exception as e:
        print(f"ASR Error: {e}")
        raise HTTPException(status_code=500, detail="ASR service failed.")


@router.post("/study/evaluate")
async def evaluate_answer(
    req: EvaluateRequest,
    current_user_id: str = Depends(require_current_user_id),
):
    require_matching_user_id(req.user_id, current_user_id)
    if not req.item_id:
        raise HTTPException(status_code=400, detail="item_id is required")

    pm = PerformanceMonitor()
    conn = None
    try:
        conn = get_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)

        input_mode = (req.input_mode or "text").strip().lower()
        if input_mode not in {"text", "speech"}:
            raise HTTPException(status_code=400, detail="Invalid input_mode. Use 'text' or 'speech'.")

        if req.forfeit:
            effective_answer = ""
        elif input_mode == "speech":
            effective_answer = (req.asr_text or "").strip()
            if not effective_answer:
                raise HTTPException(status_code=400, detail="asr_text is required when input_mode is 'speech'.")
        else:
            effective_answer = (req.user_answer or "").strip()
            if not effective_answer:
                raise HTTPException(status_code=400, detail="user_answer is empty.")

        audio_meta = req.audio_meta or {}
        asr_text_for_log = effective_answer if input_mode == "speech" else None
        asr_confidence = _to_optional_float(audio_meta.get("confidence")) if input_mode == "speech" else None
        audio_duration_ms = _to_optional_int(audio_meta.get("duration_ms")) if input_mode == "speech" else None

        cur.execute("""
            SELECT q.item_id as item_pk, q.question_id, q.course_id, q.lesson_id,
                   q.question_type, q.original_text, q.standard_answers,
                   q.metadata as item_metadata,
                   c.category as course_category,
                   c.target_language as course_target_language,
                   c.source_language as course_support_language,
                   p.stability, p.difficulty, p.recent_history, p.state
            FROM language_items q
            JOIN courses c ON c.course_id = q.course_id
            LEFT JOIN user_progress_of_language_items p
                   ON q.item_id = p.item_id AND p.user_id::text = %s
            WHERE q.item_id = %s;
        """, (current_user_id, req.item_id))
        base_info = cur.fetchone()
        if not base_info:
            raise HTTPException(status_code=404, detail="题目不存在")
        if not is_course_enabled(
            course_id=base_info["course_id"],
            category=base_info.get("course_category") or "",
            target_language=base_info.get("course_target_language") or "",
            source_language=base_info.get("course_support_language") or "",
        ):
            raise HTTPException(status_code=404, detail="Course not found")
        assert_active_course_enrollment(cur, user_id=current_user_id, course_id=base_info["course_id"])
        assert_active_study_access(cur, user_id=current_user_id)

        item_pk = base_info["item_pk"]
        resolved_question_id = base_info["question_id"]
        resolved_course_id = base_info["course_id"]
        resolved_lesson_id = base_info["lesson_id"]
        resolved_question_type = base_info["question_type"]
        resolved_original_text = base_info["original_text"]
        normalized_answers = [str(ans).strip() for ans in (base_info.get("standard_answers") or []) if str(ans).strip()]
        if not normalized_answers:
            raise HTTPException(status_code=400, detail="standard_answers is empty.")

        raw_metadata = base_info.get("item_metadata")
        item_metadata = dict(raw_metadata) if isinstance(raw_metadata, dict) else {}
        course_feedback_language = str(base_info.get("course_support_language") or "").strip()
        if course_feedback_language:
            item_metadata["feedback_language"] = course_feedback_language

        stability = base_info["stability"]
        difficulty = base_info["difficulty"]
        history = base_info["recent_history"]
        current_state = 0 if not history else 1
        evaluator = _get_evaluator_service()
        speech_eval_config = evaluator.get_speech_eval_config(item_metadata.get("speech_eval_config"))

        if req.forfeit:
            res = {"level": 1, "isCorrect": False, "message": "", "judgedBy": "Forfeit", "forfeited": True}
            _record_review_progress(
                cur,
                user_id=current_user_id,
                question_id=resolved_question_id,
                item_pk=item_pk,
                course_id=resolved_course_id,
                lesson_id=resolved_lesson_id,
                level=1,
                current_state=current_state,
                stability=stability,
                difficulty=difficulty,
                history=history,
                input_mode=input_mode,
                forfeited=True,
                asr_text=None,
                asr_confidence=None,
                audio_duration_ms=None,
            )
            conn.commit()
            return {
                "status": "success",
                "data": {
                    **res,
                    "expected_answers": normalized_answers,
                    "inputMode": input_mode,
                    "recognizedText": None,
                    "vectorScore": None,
                },
            }

        if input_mode == "speech":
            retry_res = evaluator.check_speech_readiness(
                asr_text=effective_answer,
                asr_confidence=asr_confidence,
                speech_eval_config=speech_eval_config,
            )
            if retry_res:
                return {
                    "status": "success",
                    "data": {
                        **retry_res,
                        "inputMode": input_mode,
                        "recognizedText": asr_text_for_log,
                        "expected_answers": normalized_answers,
                        "vectorScore": None,
                    },
                }

        t1_start = time.perf_counter()
        from services.study.evaluator_service import StudyEvaluator
        exact_standards = StudyEvaluator.expand_exact_standards(
            normalized_answers,
            origin=resolved_original_text,
            q_type=resolved_question_type,
        )
        is_exact = evaluator.check_exact(effective_answer, exact_standards)
        pm.record("Tier 1 (Regex)", time.perf_counter() - t1_start)

        if is_exact:
            res = {
                "level": 4,
                "isCorrect": True,
                "message": "Perfect match! Your expression is very natural.",
                "judgedBy": "Regex",
            }
            pm.report()
        else:
            try:
                res = await evaluator.process_judge(
                    q_type=resolved_question_type,
                    user_ans=effective_answer,
                    origin=resolved_original_text,
                    std_answers=normalized_answers,
                    pm=pm,
                    input_mode=input_mode,
                    asr_confidence=asr_confidence,
                    speech_eval_config=speech_eval_config,
                    item_metadata=item_metadata,
                )
            except Exception as judge_error:
                print(f"⚠️ Evaluate degraded: {judge_error}")
                return {
                    "status": "success",
                    "data": {
                        "level": 1,
                        "isCorrect": False,
                        "message": "Evaluation service is temporarily unavailable. Please retry in a moment.",
                        "judgedBy": "Service Degraded",
                        "shouldRetry": True,
                        "inputMode": input_mode,
                        "recognizedText": asr_text_for_log if input_mode == "speech" else None,
                        "expected_answers": normalized_answers,
                        "vectorScore": None,
                    },
                }

        _record_review_progress(
            cur,
            user_id=current_user_id,
            question_id=resolved_question_id,
            item_pk=item_pk,
            course_id=resolved_course_id,
            lesson_id=resolved_lesson_id,
            level=res["level"],
            current_state=current_state,
            stability=stability,
            difficulty=difficulty,
            history=history,
            input_mode=input_mode,
            forfeited=False,
            asr_text=asr_text_for_log,
            asr_confidence=asr_confidence,
            audio_duration_ms=audio_duration_ms,
        )
        conn.commit()
        return {
            "status": "success",
            "data": {
                **res,
                "inputMode": input_mode,
                "recognizedText": asr_text_for_log if input_mode == "speech" else None,
                "expected_answers": normalized_answers,
                "vectorScore": None,
            },
        }
    except HTTPException:
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        print(f"❌ Evaluate Error: {e}")
        raise HTTPException(status_code=500, detail="Evaluation failed. Please retry later.")
    finally:
        if conn:
            conn.close()


@router.post("/study/media/audio-url")
async def renew_lesson_audio_url(
    req: AudioUrlRequest,
    current_user_id: str = Depends(require_current_user_id),
):
    conn = None
    try:
        conn = get_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        assert_course_enabled(cur, course_id=req.course_id)
        assert_active_course_enrollment(cur, user_id=current_user_id, course_id=req.course_id)
        assert_active_study_access(cur, user_id=current_user_id)
        asset = get_lesson_audio_asset(
            cur,
            course_id=req.course_id,
            lesson_id=req.lesson_id,
            asset_ref=req.asset_ref,
        )
        url = cos_media_storage.resolve_url(asset["object_key"]) if cos_media_storage else ""
        if not url:
            raise HTTPException(status_code=404, detail="Lesson audio storage is unavailable")
        return {"asset_ref": asset["asset_ref"], "audio_url": url}
    except HTTPException:
        raise
    except Exception as e:
        print(f"❌ Lesson audio URL renewal error: {e}")
        raise HTTPException(status_code=500, detail="Unable to renew lesson audio URL")
    finally:
        if conn:
            conn.close()


@router.post("/study/content_viewed")
async def mark_lesson_content_viewed(
    req: ContentViewedRequest,
    current_user_id: str = Depends(require_current_user_id),
):
    require_matching_user_id(req.user_id, current_user_id)
    conn = None
    try:
        conn = get_connection()
        cur = conn.cursor()
        assert_course_enabled(cur, course_id=req.course_id)
        assert_lesson_belongs_to_course(cur, course_id=req.course_id, lesson_id=req.lesson_id)
        assert_active_course_enrollment(cur, user_id=current_user_id, course_id=req.course_id)
        assert_active_study_access(cur, user_id=current_user_id)
        return mark_lesson_content_viewed_service(
            user_id=current_user_id,
            course_id=req.course_id,
            lesson_id=req.lesson_id,
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if conn:
            conn.close()


@router.post("/study/practice_progress")
async def save_practice_progress(
    req: PracticeProgressRequest,
    current_user_id: str = Depends(require_current_user_id),
):
    require_matching_user_id(req.user_id, current_user_id)
    conn = None
    try:
        conn = get_connection()
        cur = conn.cursor()
        assert_course_enabled(cur, course_id=req.course_id)
        assert_lesson_belongs_to_course(cur, course_id=req.course_id, lesson_id=req.lesson_id)
        assert_active_course_enrollment(cur, user_id=current_user_id, course_id=req.course_id)
        assert_active_study_access(cur, user_id=current_user_id)
        return save_practice_progress_service(
            user_id=current_user_id,
            course_id=req.course_id,
            lesson_id=req.lesson_id,
            current_index=req.current_index,
        )
    except HTTPException:
        raise
    except Exception as e:
        print(f"❌ Save Practice Progress Error: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if conn:
            conn.close()


@router.get("/study/knowledge")
async def get_knowledge_details(
    item_id: int,
    current_user_id: str = Depends(require_current_user_id),
):
    global _VOCAB_KNOWLEDGE_SCHEMA_READY
    conn = None
    try:
        conn = get_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        if not _VOCAB_KNOWLEDGE_SCHEMA_READY:
            ensure_vocabulary_knowledge_table(cur)
            conn.commit()
            _VOCAB_KNOWLEDGE_SCHEMA_READY = True

        cur.execute("""
            SELECT item_id, course_id, lesson_id, question_type, original_text, standard_answers, metadata
            FROM language_items
            WHERE item_id = %s
        """, (item_id,))
        item = cur.fetchone()
        if not item:
            raise HTTPException(status_code=404, detail="题目不存在")
        assert_course_enabled(cur, course_id=item["course_id"])
        assert_active_course_enrollment(cur, user_id=current_user_id, course_id=item["course_id"])

        metadata = item.get("metadata") or {}
        knowledge_meta = metadata.get("knowledge") or {}
        vocabulary_word = (metadata.get("vocabulary_word") or knowledge_meta.get("word") or "").strip()
        standard_answers = item.get("standard_answers") or []
        word = vocabulary_word or (standard_answers[0] if standard_answers else "").strip()
        if not word:
            return {"status": "success", "data": None}

        cur.execute("""
            SELECT course_id, lesson_id, word, pinyin, part_of_speech, definition, example
            FROM vocabulary_knowledge
            WHERE course_id = %s AND word = %s
            ORDER BY
                CASE WHEN lesson_id = %s THEN 0 ELSE 1 END,
                lesson_id ASC
        """, (item.get("course_id"), word, item.get("lesson_id")))
        payload = build_vocabulary_knowledge_payload(
            item=item,
            word=word,
            knowledge_meta=knowledge_meta,
            rows=cur.fetchall(),
        )
        return {"status": "success", "data": payload}
    except HTTPException:
        raise
    except Exception as e:
        print(f"❌ Knowledge Detail Error: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if conn:
            conn.close()


@router.get("/study/tts")
async def generate_tts(text: str, language: str = Query("zh")):
    cache_path = await generate_cached_tts_file(text, language, cache_root=TTS_CACHE_DIR)
    return FileResponse(str(cache_path), media_type="audio/mpeg")


@router.get("/study/lesson_preview", dependencies=[Depends(require_dev_endpoints_enabled)])
async def lesson_preview(course_id: int, lesson_id: int):
    """Dev-only: fetch a specific lesson's render plan by lesson_id."""
    conn = None
    try:
        conn = get_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            "SELECT title, video_render_plan FROM lessons WHERE course_id = %s AND lesson_id = %s",
            (course_id, lesson_id),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Lesson {lesson_id} not found.")
        return {
            "lesson_id": lesson_id,
            "course_id": course_id,
            "title": row["title"],
            "video_render_plan": _normalize_video_render_plan(row.get("video_render_plan")),
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if conn:
            conn.close()


@router.post("/study/complete_lesson")
async def complete_lesson(
    req: CompleteLessonRequest,
    current_user_id: str = Depends(require_current_user_id),
):
    require_matching_user_id(req.user_id, current_user_id)
    conn = None
    try:
        conn = get_connection()
        cur = conn.cursor()
        assert_course_enabled(cur, course_id=req.course_id)
        assert_lesson_belongs_to_course(cur, course_id=req.course_id, lesson_id=req.lesson_id)
        assert_active_course_enrollment(cur, user_id=current_user_id, course_id=req.course_id)
        assert_active_study_access(cur, user_id=current_user_id)
        return complete_lesson_service(
            user_id=current_user_id,
            course_id=req.course_id,
            lesson_id=req.lesson_id,
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if conn:
            conn.close()
