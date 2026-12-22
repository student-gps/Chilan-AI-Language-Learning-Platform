import json
import os
import tempfile
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from config.env import get_env
from database.connection import get_connection
from dependencies.db import get_db
from routers import auth, billing, courses, dashboard, dev_tools, media, study
from services.media_pipeline_registry import get_media_pipeline, list_media_pipelines
from services.storage.media_storage import get_media_storage as _get_media_storage

# ── Vertex AI Service Account：支持部署环境通过 JSON 内容写临时文件 ──────────
_sa_json = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS_JSON", "").strip()
if _sa_json and not os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"):
    try:
        _tmp = tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False, encoding="utf-8"
        )
        _tmp.write(_sa_json)
        _tmp.flush()
        _tmp.close()
        os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = _tmp.name
        print(f"[startup] Vertex SA key written to {_tmp.name}")
    except Exception as _e:
        print(f"[startup] Failed to write Vertex SA key: {_e}")

# Backward-compatible runtime attributes read by media/dev routers & tests
_BACKEND_DIR = Path(__file__).resolve().parent
_pinyin_storage = _get_media_storage(optional=True)
_JAPANESE_FOUNDATION_AUDIO_LOCAL_DIR = (
    _BACKEND_DIR.parent / "frontend" / "public" / "audio" / "japanese-foundations"
)

app = FastAPI(title="Chilan LRS - Core Service")


@app.get("/health")
async def health_check():
    try:
        conn = get_connection()
        cur = conn.cursor()
        cur.execute("SELECT 1")
        cur.close()
        conn.close()
        return {"status": "ok", "db": "ok"}
    except Exception:
        return {"status": "ok", "db": "unavailable"}


cors_origins_str = get_env("APP_CORS_ORIGINS", default="")
origins = [o.strip() for o in cors_origins_str.split(",") if o.strip()]

production_origins = [
    "https://www.chilanlearning.com",
    "https://chilanlearning.com",
]
local_origins = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]

for origin in production_origins + local_origins:
    if origin not in origins:
        origins.append(origin)

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount domain routers
app.include_router(auth.router)
app.include_router(billing.router)
app.include_router(study.router)
app.include_router(media.router)
app.include_router(dev_tools.router)
app.include_router(courses.router)
app.include_router(dashboard.router)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
