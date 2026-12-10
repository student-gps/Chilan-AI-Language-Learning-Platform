# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Chilan is an AI-powered language learning platform (Integrated Chinese, New Concept English, Minna no Nihongo). Its core answer evaluator uses a **two-tier evaluation system**:
1. **Tier 1 (Regex)**: Fast exact/pattern matching
2. **Tier 2 (LLM)**: Meaning-based analysis with detailed feedback for every unmatched answer

This solves the problem where semantically equivalent answers (e.g., "What do you usually do?" vs "What do you normally do?") are wrongly marked incorrect by traditional systems.

## Commands

### Backend (FastAPI, Python 3.11+)
```bash
cd backend

# Install dependencies
pip install -r requirements.txt   # or: pipenv install

# Run development server (auto-reload on port 8000)
python main.py

# Fixed Integrated Chinese workflow (pre-split PDFs in its artifacts/raw_materials/)
python -m content_builder.zh.integrated_chinese.workflow plan --lesson 101
python -m content_builder.zh.integrated_chinese.workflow run --lesson 101
python -m content_builder.zh.integrated_chinese.workflow check --all
python -m content_builder.zh.integrated_chinese.workflow run --lesson 101 --from-stage slides --images-only
```

### Frontend (React + Vite)
```bash
cd frontend

npm install
npm run dev        # Dev server on http://localhost:5173
npm run build      # Production build → dist/
npm run lint       # ESLint
npm run video:render 101   # Render a Remotion explanation video by lesson ID
```

### Database Sync
```bash
cd backend
python database/sync_to_db.py   # Sync lesson JSON files to PostgreSQL
```

## Architecture

### Request Flow
```
React SPA (port 5173) → FastAPI (port 8000) → PostgreSQL (Neon Cloud)
                                            → Cloudflare R2 (media storage)
                                            → LLM APIs
                                            → Speech APIs (Whisper ASR, Edge TTS)
```

### Backend Structure (`backend/`)
- **main.py** — FastAPI app, CORS config, route registration, media file serving (`/media/*`), dev endpoints (loopback / `ENABLE_DEV_ENDPOINTS` gated)
- **routers/auth.py** — JWT + refresh token auth, Google/Apple OAuth, email verification, password reset
- **routers/study.py** — Core study flow: two-tier evaluation (`/study/evaluate`), speech transcription, lesson completion, FSRS progress recording
- **services/study/evaluator_service.py** — The two-tier evaluation engine
- **services/study/scheduler.py** — FSRS (Free Spaced Repetition Scheduler) for review interval calculation
- **services/llm/** — LLM judge engine (DeepSeek V4 Flash or Gemini) and schema-v2 evaluation prompts
- **services/speech/asr_service.py** — Whisper-based speech recognition with noise filtering
- **services/storage/r2_storage.py** — Cloudflare R2 media storage with presigned URLs
- **services/storage/media_storage.py** — Factory: `get_media_storage()` returns R2Storage instance
- **database/connection.py** — PostgreSQL connection (Neon Cloud / local via `DB_MODE`)
- **database/sync_to_db.py** — Syncs lesson JSON → database with text reference answers (no embeddings)
- **database/remove_answer_embeddings.py** — Optional preview/apply cleanup script to drop retired `answer_embeddings` table and legacy vector columns
- **config/env.py** — Environment variable helpers (`get_env()`, `get_env_int()`, etc.)
- **content_builder/** — Automated offline pipeline (gitignored): PDF → LLM extraction → lesson JSON → static WebP slides → DB

### Frontend Structure (`frontend/src/`)
- **App.jsx** — React Router config; protected routes require valid JWT in localStorage
- **pages/studyPage/index.jsx** — Study session orchestrator (teaching → practice → completion)
- **pages/studyPage/TeachingSection.jsx** — Vocabulary display, Remotion slide deck player, audio playback
- **pages/studyPage/PracticeSection.jsx** — Q&A flow, speech recording, two-tier feedback display
- **pages/Classroom.jsx** — Course dashboard, enrollment, progress overview
- **api/apiClient.js** — Axios client; base URL switches between `localhost:8000` (dev) and production via `.env.development` / `.env.production`
- **i18n.js** — 10+ language UI translations (Chinese, English, Japanese, French, German, Korean, Russian, Spanish, Portuguese, Vietnamese, Thai)
- **videoTemplates/** — Remotion React components for explanation slides and intro videos

### Key Data Flow: Answer Evaluation
`PracticeSection` → `POST /study/evaluate` → `evaluator_service.py`:
1. Check Tier 1 (regex exact match) → if pass, done
2. Call LLM for every unmatched answer with answer + context → parse judgment + explanation → return to frontend

Speech transcription confidence checks precede both stages. LLM failures request a retry without recording progress. Answer vectors are no longer generated or stored.

### Content Builder Pipeline
The canonical Integrated Chinese stages and commands are defined in `backend/content_builder/zh/integrated_chinese/WORKFLOW.md`. Use that workflow for new content, localizations, visual-only rebuilds, validation, and explicit publishing (`sync_to_db.py --strict`).

### FSRS Scheduler
Tracks `stability`, `difficulty`, and `next_review` per user per question. After 5+ consecutive correct answers, marks item as mastered. State stored in `user_progress_of_language_items` table.

## Environment Configuration

- **Backend**: `backend/.env` — DB URL, LLM API keys (Gemini, Claude, Doubao, Voyage, DeepSeek, Ali, Zhipu), Whisper ASR, TTS (Tencent/Edge), Cloudflare R2 (`STORAGE_R2_*`), email (Resend/SMTP), Google OAuth, JWT secret
- **Frontend dev**: `frontend/.env.development` — sets `VITE_APP_API_BASE_URL=http://localhost:8000`
- **Frontend prod**: `frontend/.env.production` — production API URL

## LLM Judge Providers

Tier 2 answer evaluation uses `LLM_JUDGE_PROVIDER`:

- `deepseek` — DeepSeek V4 Flash through its OpenAI-compatible API. It explicitly disables thinking, requests JSON mode, and records `prompt_cache_hit_tokens`, `prompt_cache_miss_tokens`, TTFT, and total latency from the streamed response.
- `gemini` — Gemini Developer API or Vertex AI, retained as a primary or configured fallback option.

For DeepSeek, keep `LLM_JUDGE_DEEPSEEK_USER_ID` stable and opaque (never a learner ID): DeepSeek isolates KVCaches by `user_id`, so a shared non-sensitive value lets identical judge prompt prefixes reuse cache state. Cache hits are best-effort and must be confirmed through telemetry.

## Multi-Provider LLM Strategy

Content generation supports multiple LLM providers via `content_builder/core/llm_providers.py`. Online judging uses `LLM_JUDGE_*` configuration; `LLM_EMBED_*` settings are no longer used by judging or course sync.

## Database Schema (PostgreSQL)

Key tables: `users`, `courses`, `language_items`, `user_courses`, `user_progress_of_language_items` (FSRS state), `user_progress_of_lessons`, `review_logs`, `vocabulary_knowledge` (cached embeddings), `user_login_history`.
