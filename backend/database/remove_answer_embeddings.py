"""Remove obsolete answer vectors after deploying the Regex -> LLM evaluator.

Run from backend/: python database/remove_answer_embeddings.py
The default is a read-only preview. Pass --apply to execute the cleanup.
"""

import argparse
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from database.connection import get_connection


CLEANUP_STATEMENTS = (
    "ALTER TABLE IF EXISTS public.language_items DROP COLUMN IF EXISTS primary_embedding",
    "ALTER TABLE IF EXISTS public.language_items DROP COLUMN IF EXISTS answer_embedding_id",
    "DROP TABLE IF EXISTS public.answer_embeddings",
)


def remove_answer_embeddings(*, apply: bool = False) -> None:
    conn = get_connection()
    cur = None
    try:
        cur = conn.cursor()
        cur.execute("SELECT pg_size_pretty(pg_database_size(current_database()))")
        print(f"database_size: {cur.fetchone()[0]}")
        cur.execute("SELECT to_regclass('public.answer_embeddings')")
        if cur.fetchone()[0] is not None:
            cur.execute("SELECT pg_size_pretty(pg_total_relation_size('public.answer_embeddings'))")
            print(f"answer_embeddings (including indexes): {cur.fetchone()[0]}")
        cur.execute("""
            SELECT column_name FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'language_items'
              AND column_name IN ('primary_embedding', 'answer_embedding_id')
            ORDER BY column_name
        """)
        print(f"legacy columns: {[row[0] for row in cur.fetchall()]}")
        print("Cleanup plan:")
        for statement in CLEANUP_STATEMENTS:
            print(f"  {statement};")
        if not apply:
            print("Preview only. Deploy the updated backend before running with --apply.")
            conn.rollback()
            return

        # Keep the operation atomic; fail instead of waiting on a busy deployment.
        cur.execute("SET LOCAL lock_timeout = '5s'")
        cur.execute("SET LOCAL statement_timeout = '60s'")
        for statement in CLEANUP_STATEMENTS:
            cur.execute(statement)
        conn.commit()
        print("Removed answer vectors. Text answers and study progress are preserved.")
        print("The vector extension and historical review scores are retained.")
        print("Dropping legacy columns does not rewrite language_items or immediately reclaim its space.")
        print("A table rewrite (such as VACUUM FULL) can reclaim it, but requires a maintenance window.")
    except Exception:
        conn.rollback()
        raise
    finally:
        if cur is not None:
            cur.close()
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Delete obsolete answer vectors and vector columns.")
    args = parser.parse_args()
    remove_answer_embeddings(apply=args.apply)


if __name__ == "__main__":
    main()
