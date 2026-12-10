import sys
from pathlib import Path
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, RedirectResponse

from services.media_pipeline_registry import (
    get_media_pipeline as _default_get_media_pipeline,
    list_media_pipelines as _default_list_media_pipelines,
)
from services.storage.media_storage import get_media_storage as _get_media_storage

router = APIRouter(prefix="/media", tags=["Media"])

_DEFAULT_BACKEND_DIR = Path(__file__).resolve().parent.parent
_DEFAULT_STORAGE = _get_media_storage(optional=True)
_PINYIN_LOCAL_DIR = _DEFAULT_BACKEND_DIR / "pinyin_audio"
_INTRO_LOCAL_DIR = _DEFAULT_BACKEND_DIR.parent / "frontend" / "public" / "audio" / "intro"
_JAPANESE_FOUNDATION_AUDIO_LOCAL_DIR = (
    _DEFAULT_BACKEND_DIR.parent / "frontend" / "public" / "audio" / "japanese-foundations"
)


def resolve_backend_dir() -> Path:
    main_mod = sys.modules.get("main")
    if main_mod is not None and hasattr(main_mod, "_BACKEND_DIR"):
        return main_mod._BACKEND_DIR
    return _DEFAULT_BACKEND_DIR


def resolve_media_storage():
    main_mod = sys.modules.get("main")
    if main_mod is not None and hasattr(main_mod, "_pinyin_storage"):
        return main_mod._pinyin_storage
    return _DEFAULT_STORAGE


def resolve_media_pipeline(pipeline_id: str):
    main_mod = sys.modules.get("main")
    if main_mod is not None and hasattr(main_mod, "get_media_pipeline"):
        return main_mod.get_media_pipeline(pipeline_id)
    return _default_get_media_pipeline(pipeline_id)


def resolve_media_pipelines():
    main_mod = sys.modules.get("main")
    if main_mod is not None and hasattr(main_mod, "list_media_pipelines"):
        return main_mod.list_media_pipelines()
    return _default_list_media_pipelines()


def safe_asset_filename(filename: str, allowed_suffixes: set[str]) -> str:
    name = Path(filename).name
    suffix = Path(name).suffix.lower()
    if not name or name != filename or suffix not in allowed_suffixes:
        raise HTTPException(status_code=400, detail="Invalid asset filename")
    return name


def safe_lesson_digits(lesson_id: str) -> str:
    digits = "".join(ch for ch in str(lesson_id or "") if ch.isdigit())
    if not digits:
        raise HTTPException(status_code=400, detail="Invalid lesson id")
    return str(int(digits))


def safe_lesson_slug(lesson_id: str) -> str:
    return f"lesson{safe_lesson_digits(lesson_id).zfill(3)}"


def attach_lesson_audio_preview_urls(
    lesson_data: dict,
    *,
    pipeline_id: str,
    lesson_slug: str,
    artifact_root: Path,
) -> None:
    """Attach local media URLs for generated lesson sentence audio in dev preview."""
    assets = lesson_data.get("lesson_audio_assets")
    if not isinstance(assets, dict):
        return

    local_audio_dir = artifact_root / "output_audio" / lesson_slug
    allowed_suffixes = {".mp3", ".wav", ".m4a"}

    def patch_asset(asset: dict) -> None:
        if not isinstance(asset, dict):
            return
        filename = Path(str(asset.get("local_audio_file") or "")).name
        if not filename:
            return
        try:
            safe_filename = safe_asset_filename(filename, allowed_suffixes)
        except HTTPException:
            return
        if not (local_audio_dir / safe_filename).exists():
            return

        media_path = f"/media/lesson-audio/{pipeline_id}/{lesson_slug}/{safe_filename}"
        asset["media_path"] = media_path
        if not asset.get("audio_url"):
            asset["audio_url"] = media_path

    patch_asset(assets.get("full_audio"))
    for item in assets.get("items") or []:
        patch_asset(item)


@router.get("/pinyin/{filename}")
async def get_pinyin_audio(filename: str):
    """Serve pinyin audio: local file first (dev), then R2 presigned URL (prod)."""
    local_file = _PINYIN_LOCAL_DIR / filename
    if local_file.exists():
        return FileResponse(str(local_file), media_type="audio/wav")
    storage = resolve_media_storage()
    if not storage:
        raise HTTPException(status_code=404, detail=f"{filename} not found locally and storage not configured")
    object_key = f"zh/audio/pinyin/{filename}"
    try:
        return RedirectResponse(url=storage.resolve_url(object_key), status_code=302)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/intro/{filename}")
async def get_intro_audio(filename: str):
    """Serve course-intro narration audio: local file first (dev), then R2 (prod)."""
    local_file = _INTRO_LOCAL_DIR / filename
    if local_file.exists():
        return FileResponse(str(local_file), media_type="audio/mpeg")
    storage = resolve_media_storage()
    if not storage:
        raise HTTPException(status_code=404, detail=f"{filename} not found locally and storage not configured")
    object_key = f"zh/audio/intro/{filename}"
    try:
        return RedirectResponse(url=storage.resolve_url(object_key), status_code=302)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def resolve_japanese_foundation_audio_dir() -> Path:
    main_mod = sys.modules.get("main")
    if main_mod is not None and hasattr(main_mod, "_JAPANESE_FOUNDATION_AUDIO_LOCAL_DIR"):
        return main_mod._JAPANESE_FOUNDATION_AUDIO_LOCAL_DIR
    return _JAPANESE_FOUNDATION_AUDIO_LOCAL_DIR


@router.get("/japanese-foundation/{filename}")
async def get_japanese_foundation_audio(filename: str):
    """Serve static Japanese foundation audio: local file first, then R2."""
    safe_filename = safe_asset_filename(filename, {".mp3"})
    local_file = resolve_japanese_foundation_audio_dir() / safe_filename
    if local_file.exists():
        return FileResponse(str(local_file), media_type="audio/mpeg")
    storage = resolve_media_storage()
    if not storage:
        raise HTTPException(
            status_code=404,
            detail=f"{safe_filename} not found locally and storage not configured",
        )
    object_key = f"ja/audio/foundations/{safe_filename}"
    try:
        return RedirectResponse(url=storage.resolve_url(object_key), status_code=302)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


_SLIDE_MEDIA_TYPES = {
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}


@router.get("/teaching-slide/{pipeline_id}/{lang}/{lesson_id}/{filename}")
async def get_teaching_slide(pipeline_id: str, lang: str, lesson_id: str, filename: str):
    """Serve static teaching slide images: local file first, then R2."""
    safe_filename = safe_asset_filename(filename, set(_SLIDE_MEDIA_TYPES))
    lesson_slug = safe_lesson_slug(lesson_id)
    pipeline = resolve_media_pipeline(pipeline_id)
    artifact_root = pipeline.artifact_root(resolve_backend_dir())
    local_file = artifact_root / "output_slides" / lang / lesson_slug / safe_filename
    if local_file.exists():
        media_type = _SLIDE_MEDIA_TYPES.get(local_file.suffix.lower())
        return FileResponse(str(local_file), media_type=media_type)
    storage = resolve_media_storage()
    if not storage:
        raise HTTPException(status_code=404, detail=f"{safe_filename} not found locally and storage not configured")
    object_key = f"{pipeline.target_language}/slides/{lang}/{lesson_slug}/{safe_filename}"
    try:
        return RedirectResponse(url=storage.resolve_url(object_key), status_code=302)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/teaching-audio/{pipeline_id}/{lang}/{lesson_id}/{filename}")
async def get_teaching_audio(pipeline_id: str, lang: str, lesson_id: str, filename: str):
    """Serve teaching narration audio used by static slide decks."""
    safe_filename = safe_asset_filename(filename, {".mp3", ".wav", ".m4a"})
    lesson_slug = safe_lesson_slug(lesson_id)
    pipeline = resolve_media_pipeline(pipeline_id)
    artifact_root = pipeline.artifact_root(resolve_backend_dir())
    suffix = f"_{lang}" if lang != "en" else ""
    local_candidates = [
        artifact_root / "output_audio" / lang / f"{lesson_slug}_narration" / safe_filename,
        artifact_root / "output_audio" / f"{lesson_slug}_narration{suffix}" / safe_filename,
    ]
    local_file = next((path for path in local_candidates if path.exists()), None)
    if local_file:
        return FileResponse(str(local_file), media_type="audio/mpeg")
    storage = resolve_media_storage()
    if not storage:
        raise HTTPException(status_code=404, detail=f"{safe_filename} not found locally and storage not configured")
    object_key = f"{pipeline.target_language}/audio/narration/{lang}/{lesson_slug}/{safe_filename}"
    try:
        return RedirectResponse(url=storage.resolve_url(object_key), status_code=302)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/lesson-audio/{pipeline_id}/{lesson_id}/{filename}")
async def get_lesson_audio(pipeline_id: str, lesson_id: str, filename: str):
    """Serve generated lesson sentence/dialogue audio for local artifact previews."""
    safe_filename = safe_asset_filename(filename, {".mp3", ".wav", ".m4a"})
    lesson_slug = safe_lesson_slug(lesson_id)
    pipeline = resolve_media_pipeline(pipeline_id)
    artifact_root = pipeline.artifact_root(resolve_backend_dir())
    local_file = artifact_root / "output_audio" / lesson_slug / safe_filename
    if local_file.exists():
        return FileResponse(str(local_file), media_type="audio/mpeg")
    storage = resolve_media_storage()
    if not storage:
        raise HTTPException(status_code=404, detail=f"{safe_filename} not found locally and storage not configured")
    bucket = "full" if "_full_" in safe_filename else "sentences"
    object_key = f"{pipeline.target_language}/audio/{lesson_slug}/{bucket}/{safe_filename}"
    try:
        return RedirectResponse(url=storage.resolve_url(object_key), status_code=302)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
