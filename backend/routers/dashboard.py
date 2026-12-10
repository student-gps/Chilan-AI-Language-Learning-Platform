from fastapi import APIRouter, Depends

from dependencies.auth import require_current_user_id, require_matching_user_id
from dependencies.db import get_db
from services.course_enrollment_service import ACTIVE_COURSE_STATUS

router = APIRouter(tags=["Dashboard"])


@router.get("/classroom/stats/{user_id}")
async def get_classroom_stats(
    user_id: str,
    current_user_id: str = Depends(require_current_user_id),
    db=Depends(get_db),
):
    require_matching_user_id(user_id, current_user_id)
    cur = db.cursor()
    try:
        cur.execute("""
            SELECT
                due.total_remaining AS total_remaining,
                reviewed.total_reviewed AS total_reviewed,
                newly_learned.total_new_learned AS total_new_learned
            FROM (VALUES (1)) AS one(dummy)
            CROSS JOIN LATERAL (
                SELECT COUNT(*) AS total_remaining
                FROM user_progress_of_language_items p
                JOIN language_items q ON q.item_id = p.item_id
                JOIN user_courses uc
                  ON uc.course_id = q.course_id
                 AND uc.user_id::text = p.user_id::text
                 AND uc.status = %s
                WHERE p.user_id::text = %s
                  AND p.next_review <= CURRENT_TIMESTAMP
            ) due
            CROSS JOIN LATERAL (
                SELECT COUNT(DISTINCT rl.item_id) AS total_reviewed
                FROM review_logs rl
                JOIN user_courses uc
                  ON uc.course_id = rl.course_id
                 AND uc.user_id::text = rl.user_id::text
                 AND uc.status = %s
                WHERE rl.user_id::text = %s
                  AND rl.review_time >= CURRENT_DATE
            ) reviewed
            CROSS JOIN LATERAL (
                SELECT COUNT(*) AS total_new_learned
                FROM review_logs rl
                JOIN user_courses uc
                  ON uc.course_id = rl.course_id
                 AND uc.user_id::text = rl.user_id::text
                 AND uc.status = %s
                WHERE rl.user_id::text = %s
                  AND rl.state = 0
                  AND rl.review_time >= CURRENT_DATE
            ) newly_learned;
        """, (
            ACTIVE_COURSE_STATUS, user_id,
            ACTIVE_COURSE_STATUS, user_id,
            ACTIVE_COURSE_STATUS, user_id,
        ))
        row = cur.fetchone() or (0, 0, 0)
        return {
            "totalRemaining": row[0],
            "totalReviewed": row[1],
            "totalNewLearned": row[2],
        }
    finally:
        cur.close()


@router.get("/daily_tasks/{user_id}")
async def get_daily_tasks(
    user_id: str,
    current_user_id: str = Depends(require_current_user_id),
    db=Depends(get_db),
):
    require_matching_user_id(user_id, current_user_id)
    cur = db.cursor()
    try:
        query = """
            SELECT q.item_id, q.question_type, q.original_text FROM language_items q
            JOIN user_progress_of_language_items p ON q.item_id = p.item_id
            JOIN user_courses uc
              ON uc.course_id = q.course_id
             AND uc.user_id::text = p.user_id::text
             AND uc.status = %s
            WHERE p.user_id::text = %s AND p.next_review <= CURRENT_TIMESTAMP
            ORDER BY p.next_review ASC LIMIT 20;
        """
        cur.execute(query, (ACTIVE_COURSE_STATUS, user_id))
        return [{"id": r[0], "type": r[1], "text": r[2]} for r in cur.fetchall()]
    finally:
        cur.close()


@router.get("/overview/stats/{user_id}")
async def get_overview_stats(
    user_id: str,
    current_user_id: str = Depends(require_current_user_id),
    db=Depends(get_db),
):
    """学习概览统计：待复习数、平均稳定性、已掌握数与学习阶段（L1-L5）。"""
    require_matching_user_id(user_id, current_user_id)
    cur = db.cursor()
    try:
        cur.execute("""
            SELECT COUNT(*)
            FROM user_progress_of_language_items p
            JOIN language_items li ON li.item_id = p.item_id
            JOIN user_courses uc
              ON uc.course_id = li.course_id
             AND uc.user_id::text = p.user_id::text
             AND uc.status = %s
            WHERE p.user_id::text = %s
              AND p.next_review <= CURRENT_TIMESTAMP
        """, (ACTIVE_COURSE_STATUS, user_id))
        due_count = cur.fetchone()[0]

        cur.execute("""
            SELECT
                COALESCE(AVG(p.stability), 0) AS avg_stability,
                COUNT(*) FILTER (WHERE p.is_mastered = TRUE) AS mastered_count
            FROM user_progress_of_language_items p
            JOIN language_items li ON li.item_id = p.item_id
            JOIN user_courses uc
              ON uc.course_id = li.course_id
             AND uc.user_id::text = p.user_id::text
             AND uc.status = %s
            WHERE p.user_id::text = %s
        """, (ACTIVE_COURSE_STATUS, user_id))
        row = cur.fetchone()
        avg_stability = round(float(row[0]), 2) if row else 0.0
        mastered_count = int(row[1]) if row else 0

        if mastered_count >= 2000:
            level = "L5"
        elif mastered_count >= 800:
            level = "L4"
        elif mastered_count >= 300:
            level = "L3"
        elif mastered_count >= 80:
            level = "L2"
        else:
            level = "L1"

        return {
            "due_count": due_count,
            "avg_stability": avg_stability,
            "mastered_count": mastered_count,
            "level": level,
        }
    finally:
        cur.close()
