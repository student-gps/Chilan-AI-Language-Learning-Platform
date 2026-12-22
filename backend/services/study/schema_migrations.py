def ensure_lesson_progress_columns(cur):
    cur.execute("""
        ALTER TABLE user_progress_of_lessons
        ADD COLUMN IF NOT EXISTS practice_question_index INTEGER DEFAULT 0;
    """)
    cur.execute("""
        ALTER TABLE user_progress_of_lessons
        ADD COLUMN IF NOT EXISTS practice_question_updated_at TIMESTAMP;
    """)


def ensure_vocabulary_knowledge_table(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS vocabulary_knowledge (
            course_id INTEGER NOT NULL,
            lesson_id INTEGER NOT NULL,
            word TEXT NOT NULL,
            pinyin TEXT,
            part_of_speech TEXT,
            definition TEXT NOT NULL,
            example JSONB DEFAULT '{}'::jsonb,
            PRIMARY KEY (course_id, lesson_id, word, definition)
        );
    """)


def ensure_language_item_progress_item_key(cur):
    cur.execute("""
        DO $$
        DECLARE
            constraint_record record;
        BEGIN
            FOR constraint_record IN
                SELECT conname
                FROM pg_constraint
                WHERE conrelid = 'user_progress_of_language_items'::regclass
                  AND contype IN ('p', 'u')
                  AND pg_get_constraintdef(oid) LIKE '%(user_id, question_id)%'
            LOOP
                EXECUTE format(
                    'ALTER TABLE user_progress_of_language_items DROP CONSTRAINT %I',
                    constraint_record.conname
                );
            END LOOP;
        END $$;
    """)
    cur.execute("""
        DO $$
        DECLARE
            index_record record;
        BEGIN
            FOR index_record IN
                SELECT indexname
                FROM pg_indexes
                WHERE schemaname = current_schema()
                  AND tablename = 'user_progress_of_language_items'
                  AND indexdef LIKE '%(user_id, question_id)%'
            LOOP
                EXECUTE format('DROP INDEX IF EXISTS %I', index_record.indexname);
            END LOOP;
        END $$;
    """)
    cur.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS user_progress_language_items_user_item_uidx
        ON user_progress_of_language_items (user_id, item_id);
    """)


def ensure_review_logs_item_columns(cur):
    cur.execute("""
        ALTER TABLE review_logs
        ADD COLUMN IF NOT EXISTS item_id INTEGER;
    """)
    cur.execute("""
        ALTER TABLE review_logs
        ADD COLUMN IF NOT EXISTS course_id INTEGER;
    """)
    cur.execute("""
        ALTER TABLE review_logs
        ADD COLUMN IF NOT EXISTS lesson_id INTEGER;
    """)
    cur.execute("""
        ALTER TABLE review_logs
        ADD COLUMN IF NOT EXISTS forfeited BOOLEAN NOT NULL DEFAULT FALSE;
    """)
    cur.execute("""
        UPDATE review_logs rl
        SET
            course_id = COALESCE(rl.course_id, li.course_id),
            lesson_id = COALESCE(rl.lesson_id, li.lesson_id),
            item_id = COALESCE(rl.item_id, li.item_id)
        FROM language_items li
        WHERE rl.item_id = li.item_id
          AND (rl.course_id IS NULL OR rl.lesson_id IS NULL)
    """)
    cur.execute("""
        CREATE INDEX IF NOT EXISTS review_logs_user_item_time_idx
        ON review_logs (user_id, item_id, review_time DESC);
    """)
    cur.execute("""
        CREATE INDEX IF NOT EXISTS review_logs_user_course_lesson_time_idx
        ON review_logs (user_id, course_id, lesson_id, review_time DESC);
    """)


from services.billing.billing_service import ensure_billing_schema


def run_startup_migrations(connection_factory) -> bool:
    """Apply idempotent startup schema migrations once at boot."""
    try:
        conn = connection_factory()
        cur = conn.cursor()
        ensure_lesson_progress_columns(cur)
        ensure_vocabulary_knowledge_table(cur)
        ensure_language_item_progress_item_key(cur)
        ensure_review_logs_item_columns(cur)
        ensure_billing_schema(cur)
        conn.commit()
        cur.close()
        conn.close()
        print("[startup] schema migrations applied.")
        return True
    except Exception as e:
        print(f"[startup] schema migration failed (non-fatal): {e}")
        return False
