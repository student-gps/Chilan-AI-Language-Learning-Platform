import json
import re
from typing import List
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from dependencies.auth import require_dev_endpoints_enabled
from routers.media import (
    attach_lesson_audio_preview_urls,
    resolve_backend_dir,
    resolve_media_pipeline,
    resolve_media_pipelines,
    safe_lesson_digits,
)
from services.maintenance.dev_logs import make_dev_log_path, stream_events_with_log

router = APIRouter(
    prefix="/dev",
    tags=["Dev Tools"],
    dependencies=[Depends(require_dev_endpoints_enabled)],
)


class DevCourseResetRequest(BaseModel):
    pipeline: str = "minna_no_nihongo"
    course_id: int = 303
    lang: str = "zh"
    actions: List[str]
    lesson_start: int | None = None
    lesson_end: int | None = None
    dry_run: bool = True
    confirm: bool = False
    confirm_code: str = ""


class DevCourseSyncRequest(BaseModel):
    pipeline: str = "minna_no_nihongo"
    course_id: int = 303
    lang: str = "zh"
    lesson_start: int | None = None
    lesson_end: int | None = None
    dry_run: bool = True
    confirm: bool = False
    confirm_code: str = ""
    include_synced: bool = True
    upload_assets: bool = True
    render_lesson_audio: bool = True


class DevContentBuilderRequest(BaseModel):
    pipeline: str = "minna_no_nihongo"
    lang: str = "zh"
    lesson_start: int | None = 1
    lesson_end: int | None = 1
    run_stage1: bool = True
    run_stage2: bool = True
    stage2_mode: str = "full"
    force_stage1: bool = False
    force_narration: bool = False
    force_slides: bool = False
    refresh_render_plan: bool = False
    lesson_audio_metadata_only: bool = False
    only_slide: int | None = None
    confirm: bool = False
    confirm_code: str = ""


def _dev_tool_unavailable(exc: Exception):
    raise HTTPException(
        status_code=503,
        detail=f"Dev content-builder tooling is not available in this environment: {exc}",
    ) from exc


def _load_course_reset_tools():
    try:
        from services.maintenance.course_reset import build_request, execute_reset, preview_reset
    except ModuleNotFoundError as exc:
        _dev_tool_unavailable(exc)
    return build_request, execute_reset, preview_reset


def _load_course_sync_tools():
    try:
        from services.maintenance.course_sync import (
            build_sync_request,
            execute_sync,
            iter_sync_progress,
            preview_sync,
            validate_sync_execute_request,
        )
    except ModuleNotFoundError as exc:
        _dev_tool_unavailable(exc)
    return build_sync_request, execute_sync, iter_sync_progress, preview_sync, validate_sync_execute_request


def _load_content_builder_tools():
    try:
        from services.maintenance.content_builder_runner import (
            build_content_builder_request,
            iter_content_builder_progress,
            preview_content_builder,
            validate_content_builder_execution,
        )
    except ModuleNotFoundError as exc:
        _dev_tool_unavailable(exc)
    return (
        build_content_builder_request,
        iter_content_builder_progress,
        preview_content_builder,
        validate_content_builder_execution,
    )


def _dev_reset_request(payload: DevCourseResetRequest, *, dry_run: bool):
    build_request, _, _ = _load_course_reset_tools()
    try:
        return build_request(
            pipeline=payload.pipeline,
            course_id=payload.course_id,
            lang=payload.lang,
            actions=payload.actions,
            lesson_start=payload.lesson_start,
            lesson_end=payload.lesson_end,
            dry_run=dry_run,
            confirm=payload.confirm,
            confirm_code=payload.confirm_code,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


def _dev_sync_request(payload: DevCourseSyncRequest, *, dry_run: bool):
    build_sync_request, _, _, _, _ = _load_course_sync_tools()
    try:
        return build_sync_request(
            pipeline=payload.pipeline,
            course_id=payload.course_id,
            lang=payload.lang,
            lesson_start=payload.lesson_start,
            lesson_end=payload.lesson_end,
            dry_run=dry_run,
            confirm=payload.confirm,
            confirm_code=payload.confirm_code,
            include_synced=payload.include_synced,
            upload_assets=payload.upload_assets,
            render_lesson_audio=payload.render_lesson_audio,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


def _dev_content_builder_request(payload: DevContentBuilderRequest):
    build_content_builder_request, _, _, _ = _load_content_builder_tools()
    try:
        return build_content_builder_request(
            pipeline=payload.pipeline,
            lang=payload.lang,
            lesson_start=payload.lesson_start,
            lesson_end=payload.lesson_end,
            run_stage1=payload.run_stage1,
            run_stage2=payload.run_stage2,
            stage2_mode=payload.stage2_mode,
            force_stage1=payload.force_stage1,
            force_narration=payload.force_narration,
            force_slides=payload.force_slides,
            refresh_render_plan=payload.refresh_render_plan,
            lesson_audio_metadata_only=payload.lesson_audio_metadata_only,
            only_slide=payload.only_slide,
            confirm=payload.confirm,
            confirm_code=payload.confirm_code,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.get("/lesson-artifact-options")
async def get_lesson_artifact_options():
    """Dev-only: list generated lesson artifacts available for local preview."""
    backend_dir = resolve_backend_dir()
    pipeline_options = []

    for pipeline in resolve_media_pipelines():
        artifact_root = pipeline.artifact_root(backend_dir)
        lessons_by_lang: dict[str, set[int]] = {}

        for stage in ("output_json", "synced_json"):
            stage_dir = artifact_root / stage
            if not stage_dir.is_dir():
                continue
            for lang_dir in stage_dir.iterdir():
                if not lang_dir.is_dir():
                    continue
                lesson_ids = lessons_by_lang.setdefault(lang_dir.name, set())
                for artifact_path in lang_dir.glob("lesson*_data*.json"):
                    match = re.fullmatch(r"lesson(\d+)_data(?:_[A-Za-z0-9-]+)?\.json", artifact_path.name)
                    if match:
                        lesson_ids.add(int(match.group(1)))

        languages = [
            {
                "lang": lang,
                "lessons": [str(lesson_id).zfill(3) for lesson_id in sorted(lesson_ids)],
            }
            for lang, lesson_ids in sorted(lessons_by_lang.items())
            if lesson_ids
        ]
        pipeline_options.append(
            {
                "pipeline_id": pipeline.pipeline_id,
                "display_name": pipeline.display_name,
                "target_language": pipeline.target_language,
                "languages": languages,
            }
        )

    return {"pipelines": pipeline_options}


@router.get("/lesson-artifact-preview")
async def get_lesson_artifact_preview(
    pipeline_id: str = "minna_no_nihongo",
    lang: str = "zh",
    lesson_id: str = "001",
):
    """Dev-only: read a generated lesson artifact without syncing it to DB/R2."""
    backend_dir = resolve_backend_dir()
    pipeline = resolve_media_pipeline(pipeline_id)
    safe_lesson_id = safe_lesson_digits(lesson_id)
    lesson_slug = f"lesson{safe_lesson_id.zfill(3)}"
    safe_lang = "".join(ch for ch in str(lang or "") if ch.isalnum() or ch in {"-", "_"})
    if not safe_lang:
        raise HTTPException(status_code=400, detail="Invalid lang")

    artifact_root = pipeline.artifact_root(backend_dir)
    candidates = [
        artifact_root / "output_json" / safe_lang / f"{lesson_slug}_data_{safe_lang}.json",
        artifact_root / "synced_json" / safe_lang / f"{lesson_slug}_data_{safe_lang}.json",
        artifact_root / "output_json" / safe_lang / f"lesson{safe_lesson_id}_data_{safe_lang}.json",
        artifact_root / "synced_json" / safe_lang / f"lesson{safe_lesson_id}_data_{safe_lang}.json",
        artifact_root / "output_json" / safe_lang / f"{lesson_slug}_data.json",
        artifact_root / "synced_json" / safe_lang / f"{lesson_slug}_data.json",
        artifact_root / "output_json" / safe_lang / f"lesson{safe_lesson_id}_data.json",
        artifact_root / "synced_json" / safe_lang / f"lesson{safe_lesson_id}_data.json",
    ]
    artifact_path = next((path for path in candidates if path.exists()), None)
    if not artifact_path:
        searched = [str(path.relative_to(backend_dir)) for path in candidates]
        raise HTTPException(
            status_code=404,
            detail={"message": "Lesson artifact not found", "searched": searched},
        )

    try:
        with artifact_path.open(encoding="utf-8") as f:
            lesson_data = json.load(f)
    except json.JSONDecodeError as e:
        raise HTTPException(status_code=500, detail=f"Invalid JSON artifact: {e}") from e

    attach_lesson_audio_preview_urls(
        lesson_data,
        pipeline_id=pipeline.pipeline_id,
        lesson_slug=lesson_slug,
        artifact_root=artifact_root,
    )

    deck = lesson_data.get("teaching_slide_deck")
    if not isinstance(deck, dict):
        render_plan = lesson_data.get("video_render_plan")
        if isinstance(render_plan, dict):
            deck = render_plan.get("teaching_slide_deck")
    if not isinstance(deck, dict):
        explanation = lesson_data.get("video_render_plan", {}).get("explanation")
        if isinstance(explanation, dict):
            deck = explanation.get("teaching_slide_deck")

    return {
        "pipeline_id": pipeline.pipeline_id,
        "lang": safe_lang,
        "lesson_id": int(safe_lesson_id),
        "lesson_slug": lesson_slug,
        "artifact_path": str(artifact_path.relative_to(backend_dir)),
        "lesson_content": lesson_data,
        "teaching_slide_deck": deck if isinstance(deck, dict) else None,
    }


@router.post("/content-builder/preview")
async def dev_content_builder_preview(payload: DevContentBuilderRequest):
    """Dev-only: preview the content-builder commands that would run."""
    req = _dev_content_builder_request(payload)
    _, _, preview_content_builder, _ = _load_content_builder_tools()
    try:
        return preview_content_builder(req)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post("/content-builder/run-stream")
async def dev_content_builder_run_stream(payload: DevContentBuilderRequest):
    """Dev-only: run selected content-builder stages and stream logs as NDJSON."""
    req = _dev_content_builder_request(payload)
    _, iter_content_builder_progress, _, validate_content_builder_execution = _load_content_builder_tools()
    try:
        validate_content_builder_execution(req)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    def event_stream():
        log_path = make_dev_log_path(
            kind="content_builder",
            pipeline=req.pipeline,
            lang=req.lang,
            lesson_start=req.lesson_start,
            lesson_end=req.lesson_end,
        )

        def events():
            try:
                for event in iter_content_builder_progress(req):
                    yield event
            except Exception as e:
                yield {"type": "fatal", "message": str(e)}

        try:
            for event in stream_events_with_log(
                events(),
                log_path=log_path,
                start_message=f"日志文件: {log_path}",
            ):
                yield json.dumps(event, ensure_ascii=False) + "\n"
        except Exception as e:
            yield json.dumps({"type": "fatal", "message": str(e)}, ensure_ascii=False) + "\n"

    return StreamingResponse(event_stream(), media_type="application/x-ndjson")


@router.post("/course-reset/preview")
async def dev_course_reset_preview(payload: DevCourseResetRequest):
    """Dev-only: preview course-scoped reset impact without mutating DB/R2/local files."""
    req = _dev_reset_request(payload, dry_run=True)
    _, _, preview_reset = _load_course_reset_tools()
    try:
        report = preview_reset(req)
        log_path = make_dev_log_path(
            kind="course_reset_preview",
            pipeline=req.pipeline,
            lang=req.lang,
            course_id=req.course_id,
            lesson_start=req.lesson_start,
            lesson_end=req.lesson_end,
        )
        list(stream_events_with_log(
            [{"type": "report", "message": "删除 / 回退预览完成。"}],
            log_path=log_path,
            start_message=f"日志文件: {log_path}",
        ))
        report["_dev_log"] = {"log_path": str(log_path), "log_dir": str(log_path.parent)}
        return report
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post("/course-sync/preview")
async def dev_course_sync_preview(payload: DevCourseSyncRequest):
    """Dev-only: preview generated lesson JSON sync impact without DB/R2 mutation."""
    req = _dev_sync_request(payload, dry_run=True)
    _, _, _, preview_sync, _ = _load_course_sync_tools()
    try:
        return preview_sync(req)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post("/course-sync/execute")
async def dev_course_sync_execute(payload: DevCourseSyncRequest):
    """Dev-only: execute a confirmed course sync."""
    req = _dev_sync_request(payload, dry_run=False)
    _, execute_sync, _, _, _ = _load_course_sync_tools()
    try:
        return execute_sync(req)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post("/course-sync/execute-stream")
async def dev_course_sync_execute_stream(payload: DevCourseSyncRequest):
    """Dev-only: execute a confirmed course sync and stream progress events as NDJSON."""
    req = _dev_sync_request(payload, dry_run=False)
    _, _, iter_sync_progress, _, validate_sync_execute_request = _load_course_sync_tools()
    try:
        validate_sync_execute_request(req)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    def event_stream():
        log_path = make_dev_log_path(
            kind="course_sync",
            pipeline=req.pipeline,
            lang=req.lang,
            course_id=req.course_id,
            lesson_start=req.lesson_start,
            lesson_end=req.lesson_end,
        )

        def events():
            try:
                for event in iter_sync_progress(req):
                    yield event
            except Exception as e:
                yield {"type": "fatal", "message": str(e)}

        try:
            for event in stream_events_with_log(
                events(),
                log_path=log_path,
                start_message=f"日志文件: {log_path}",
            ):
                yield json.dumps(event, ensure_ascii=False) + "\n"
        except Exception as e:
            yield json.dumps({"type": "fatal", "message": str(e)}, ensure_ascii=False) + "\n"

    return StreamingResponse(event_stream(), media_type="application/x-ndjson")


@router.post("/course-reset/execute")
async def dev_course_reset_execute(payload: DevCourseResetRequest):
    """Dev-only: execute a confirmed course-scoped reset action."""
    req = _dev_reset_request(payload, dry_run=False)
    _, execute_reset, _ = _load_course_reset_tools()
    log_path = make_dev_log_path(
        kind="course_reset",
        pipeline=req.pipeline,
        lang=req.lang,
        course_id=req.course_id,
        lesson_start=req.lesson_start,
        lesson_end=req.lesson_end,
    )
    try:
        report = execute_reset(req)
        list(stream_events_with_log(
            [{"type": "complete", "message": "删除 / 回退执行完成。"}],
            log_path=log_path,
            start_message=f"日志文件: {log_path}",
        ))
        report["_dev_log"] = {"log_path": str(log_path), "log_dir": str(log_path.parent)}
        return report
    except ValueError as e:
        list(stream_events_with_log(
            [{"type": "fatal", "message": str(e)}],
            log_path=log_path,
            start_message=f"日志文件: {log_path}",
        ))
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        list(stream_events_with_log(
            [{"type": "fatal", "message": str(e)}],
            log_path=log_path,
            start_message=f"日志文件: {log_path}",
        ))
        raise HTTPException(status_code=500, detail=str(e)) from e
