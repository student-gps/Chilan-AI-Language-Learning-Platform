from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from dependencies.auth import require_current_user_id, require_matching_user_id
from dependencies.db import get_db
from services.course_enrollment_service import (
    ACTIVE_COURSE_STATUS,
    COMPLETED_COURSE_STATUS,
    MAX_ACTIVE_COURSES,
    PAUSED_COURSE_STATUS,
)
from services.course_registry import is_course_family_enabled, public_course_definition
from services.study.access_service import assert_course_enabled

router = APIRouter(tags=["Courses"])


class EnrollReq(BaseModel):
    user_id: str | None = None
    course_id: int
    action: str = "pause"


def get_lesson_id_bounds(cur, course_id: int) -> tuple[int, int] | None:
    cur.execute(
        "SELECT MIN(lesson_id), MAX(lesson_id) FROM lessons WHERE course_id = %s",
        (course_id,),
    )
    first_lesson_id, last_lesson_id = cur.fetchone()
    if first_lesson_id is None or last_lesson_id is None:
        return None
    return int(first_lesson_id), int(last_lesson_id)


def _serialize_course(row) -> dict:
    definition = public_course_definition(
        course_id=row[0],
        category=row[2],
        target_language=row[3],
        source_language=row[4],
    )
    return {
        "id": row[0],
        "name": row[1],
        "category": row[2],
        "target_language": row[3],
        "source_language": row[4],
        "lesson_total": row[5],
        "total_items": row[6],
        **definition,
    }


_COURSE_CATALOG_QUERY = """
    WITH lesson_counts AS (
        SELECT course_id, COUNT(DISTINCT lesson_id) AS lesson_total
        FROM lessons
        GROUP BY course_id
    ),
    item_counts AS (
        SELECT course_id, COUNT(*) AS total_items
        FROM language_items
        GROUP BY course_id
    )
    SELECT
        c.course_id,
        c.name,
        c.category,
        c.target_language,
        c.source_language,
        COALESCE(lc.lesson_total, 0) AS lesson_total,
        COALESCE(ic.total_items, 0) AS total_items
    FROM courses c
    LEFT JOIN lesson_counts lc ON lc.course_id = c.course_id
    LEFT JOIN item_counts ic ON ic.course_id = c.course_id
"""

_COURSE_DETAIL_QUERY = """
    SELECT
        c.course_id,
        c.name,
        c.category,
        c.target_language,
        c.source_language,
        COALESCE(lc.lesson_total, 0) AS lesson_total,
        COALESCE(ic.total_items, 0) AS total_items
    FROM courses c
    LEFT JOIN LATERAL (
        SELECT COUNT(DISTINCT l.lesson_id) AS lesson_total
        FROM lessons l
        WHERE l.course_id = c.course_id
    ) lc ON TRUE
    LEFT JOIN LATERAL (
        SELECT COUNT(*) AS total_items
        FROM language_items li
        WHERE li.course_id = c.course_id
    ) ic ON TRUE
    WHERE c.course_id = %s
"""


@router.get("/courses")
async def list_all_courses(db=Depends(get_db)):
    cur = db.cursor()
    cur.execute(_COURSE_CATALOG_QUERY + " ORDER BY c.course_id")
    courses = [_serialize_course(r) for r in cur.fetchall()]
    return [course for course in courses if is_course_family_enabled(course["course_family"])]


@router.get("/courses/by-slug/{course_slug}")
async def get_course_by_slug(course_slug: str, db=Depends(get_db)):
    cur = db.cursor()
    cur.execute(_COURSE_CATALOG_QUERY + " ORDER BY c.course_id")
    for row in cur.fetchall():
        course = _serialize_course(row)
        if course["slug"] == course_slug and is_course_family_enabled(course["course_family"]):
            return course
    raise HTTPException(status_code=404, detail="Course not found")


@router.get("/courses/by-slug/{course_slug}/foundations")
async def get_course_foundations_by_slug(course_slug: str, db=Depends(get_db)):
    course = await get_course_by_slug(course_slug, db)
    return course["foundations"]


@router.get("/courses/by-slug/{course_slug}/foundations/{module_key}")
async def get_course_foundation_by_slug(course_slug: str, module_key: str, db=Depends(get_db)):
    course = await get_course_by_slug(course_slug, db)
    module = next((item for item in course["foundations"] if item["key"] == module_key), None)
    if module is None:
        raise HTTPException(status_code=404, detail="Foundation module not found")
    return module


@router.get("/courses/{course_id}")
async def get_course(course_id: int, db=Depends(get_db)):
    cur = db.cursor()
    cur.execute(_COURSE_DETAIL_QUERY, (course_id,))
    row = cur.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Course not found")
    course = _serialize_course(row)
    if not is_course_family_enabled(course["course_family"]):
        raise HTTPException(status_code=404, detail="Course not found")
    return course


@router.get("/my-courses/{user_id}")
async def get_my_courses(
    user_id: str,
    current_user_id: str = Depends(require_current_user_id),
    db=Depends(get_db),
):
    require_matching_user_id(user_id, current_user_id)
    cur = db.cursor()
    query = """
        WITH active_courses AS (
            SELECT DISTINCT uc.course_id
            FROM user_courses uc
            WHERE uc.user_id::text = %s
              AND uc.status = %s
        ),
        item_progress AS (
            SELECT
                li.course_id,
                COUNT(DISTINCT li.item_id) AS total_item_count,
                COUNT(DISTINCT p.item_id) FILTER (WHERE p.is_mastered = TRUE) AS mastered_count
            FROM language_items li
            JOIN active_courses ac ON ac.course_id = li.course_id
            LEFT JOIN user_progress_of_language_items p
              ON p.item_id = li.item_id
             AND p.user_id::text = %s
            GROUP BY li.course_id
        ),
        lesson_rollup AS (
            SELECT
                l.course_id,
                COUNT(DISTINCT l.lesson_id) AS lesson_total,
                COUNT(DISTINCT l.lesson_id) FILTER (
                    WHERE l.lesson_id <= COALESCE(progress.last_completed_lesson_id, 0)
                ) AS completed_lesson_count
            FROM lessons l
            JOIN active_courses ac ON ac.course_id = l.course_id
            LEFT JOIN LATERAL (
                SELECT last_completed_lesson_id
                FROM user_progress_of_lessons lp
                WHERE lp.course_id = l.course_id
                  AND lp.user_id::text = %s
                ORDER BY lp.last_completed_lesson_id DESC
                LIMIT 1
            ) progress ON TRUE
            GROUP BY l.course_id
        )
        SELECT c.course_id, c.name, c.category,
               c.target_language, c.source_language,
               COALESCE(ip.mastered_count, 0) AS mastered_count,
               COALESCE(ip.total_item_count, 0) AS total_item_count,
               COALESCE(lr.lesson_total, 0) AS lesson_total,
               COALESCE(lr.completed_lesson_count, 0) AS completed_lesson_count,
               COALESCE(lp.last_completed_lesson_id, 0) AS last_completed_lesson_id,
               COALESCE(lp.viewed_lesson_id, 0) AS viewed_lesson_id,
               COALESCE(lp.practice_question_index, 0) AS practice_question_index,
               next_lesson.lesson_id AS next_lesson_id,
               next_lesson.title AS next_lesson_title,
               next_lesson.title_localized AS next_lesson_title_localized
        FROM active_courses ac
        JOIN courses c ON c.course_id = ac.course_id
        LEFT JOIN LATERAL (
            SELECT
                lp.last_completed_lesson_id,
                lp.viewed_lesson_id,
                lp.practice_question_index
            FROM user_progress_of_lessons lp
            WHERE lp.course_id = c.course_id
              AND lp.user_id::text = %s
            ORDER BY lp.last_completed_lesson_id DESC
            LIMIT 1
        ) lp ON TRUE
        LEFT JOIN item_progress ip ON ip.course_id = c.course_id
        LEFT JOIN lesson_rollup lr ON lr.course_id = c.course_id
        LEFT JOIN LATERAL (
            SELECT
                l.lesson_id,
                l.title,
                l.lesson_metadata->>'title_localized' AS title_localized
            FROM lessons l
            WHERE l.course_id = c.course_id
              AND l.lesson_id > COALESCE(lp.last_completed_lesson_id, 0)
            ORDER BY l.lesson_id ASC
            LIMIT 1
        ) next_lesson ON TRUE;
    """
    cur.execute(query, (user_id, ACTIVE_COURSE_STATUS, user_id, user_id, user_id))
    courses = []
    for r in cur.fetchall():
        definition = public_course_definition(
            course_id=r[0],
            category=r[2],
            target_language=r[3],
            source_language=r[4],
        )
        if not is_course_family_enabled(definition["course_family"]):
            continue
        courses.append({
            "id": r[0],
            "name": r[1],
            "category": r[2],
            "target_language": r[3],
            "source_language": r[4],
            "mastered": r[5],
            "total_items": r[6],
            "lesson_total": r[7],
            "completed_lesson_count": r[8],
            "last_completed_lesson_id": r[9],
            "viewed_lesson_id": r[10],
            "practice_question_index": r[11],
            "next_lesson_id": r[12],
            "next_lesson_title": r[13],
            "next_lesson_title_localized": r[14],
            **definition,
        })
    return courses


@router.post("/courses/enroll")
async def enroll_course(
    req: EnrollReq,
    current_user_id: str = Depends(require_current_user_id),
    db=Depends(get_db),
):
    if req.user_id is not None:
        require_matching_user_id(req.user_id, current_user_id)
    user_id = current_user_id
    cur = db.cursor()
    try:
        assert_course_enabled(cur, course_id=req.course_id)
        cur.execute(
            "SELECT status FROM user_courses WHERE user_id::text = %s AND course_id = %s",
            (user_id, req.course_id),
        )
        existing = cur.fetchone()
        if existing and existing[0] == ACTIVE_COURSE_STATUS:
            db.commit()
            return {"status": "success", "already_enrolled": True}

        cur.execute(
            "SELECT COUNT(*) FROM user_courses WHERE user_id::text = %s AND status = %s",
            (user_id, ACTIVE_COURSE_STATUS),
        )
        if cur.fetchone()[0] >= MAX_ACTIVE_COURSES:
            raise HTTPException(
                status_code=409,
                detail=f"你当前最多可学习 {MAX_ACTIVE_COURSES} 门课程，请先完成或暂停一门。",
            )

        if existing:
            cur.execute(
                """
                UPDATE user_courses
                SET status = %s
                WHERE user_id::text = %s AND course_id = %s
                """,
                (ACTIVE_COURSE_STATUS, user_id, req.course_id),
            )
        else:
            cur.execute(
                "INSERT INTO user_courses (user_id, course_id, status) VALUES (%s, %s, %s)",
                (user_id, req.course_id, ACTIVE_COURSE_STATUS),
            )

        lesson_bounds = get_lesson_id_bounds(cur, req.course_id)
        initial_completed_lesson_id = 0
        last_lesson_id = None
        if lesson_bounds:
            first_lesson_id, last_lesson_id = lesson_bounds
            initial_completed_lesson_id = max(first_lesson_id - 1, 0)

        cur.execute("""
            INSERT INTO user_progress_of_lessons (user_id, course_id, last_completed_lesson_id)
            VALUES (%s, %s, %s) ON CONFLICT DO NOTHING
        """, (user_id, req.course_id, initial_completed_lesson_id))

        if last_lesson_id is not None:
            cur.execute(
                """
                UPDATE user_progress_of_lessons
                SET last_completed_lesson_id = %s,
                    practice_question_index = 0,
                    practice_question_updated_at = NULL
                WHERE user_id::text = %s
                  AND course_id = %s
                  AND COALESCE(last_completed_lesson_id, 0) > %s
                """,
                (initial_completed_lesson_id, user_id, req.course_id, last_lesson_id),
            )

        db.commit()
        return {"status": "success"}
    except Exception as e:
        db.rollback()
        if isinstance(e, HTTPException):
            raise e
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/courses/enroll")
async def unenroll_course(
    req: EnrollReq,
    current_user_id: str = Depends(require_current_user_id),
    db=Depends(get_db),
):
    if req.user_id is not None:
        require_matching_user_id(req.user_id, current_user_id)
    user_id = current_user_id
    cur = db.cursor()
    try:
        action = (req.action or "pause").strip().lower()
        if action == "clear":
            cur.execute(
                """
                DELETE FROM user_progress_of_language_items p
                USING language_items li
                WHERE p.item_id = li.item_id
                  AND p.user_id::text = %s
                  AND li.course_id = %s
                """,
                (user_id, req.course_id),
            )
            cur.execute(
                "DELETE FROM review_logs WHERE user_id::text = %s AND course_id = %s",
                (user_id, req.course_id),
            )
            cur.execute(
                "DELETE FROM user_progress_of_lessons WHERE user_id::text = %s AND course_id = %s",
                (user_id, req.course_id),
            )
            cur.execute(
                "DELETE FROM user_courses WHERE user_id::text = %s AND course_id = %s",
                (user_id, req.course_id),
            )
        else:
            cur.execute(
                """
                UPDATE user_courses
                SET status = %s
                WHERE user_id::text = %s
                  AND course_id = %s
                  AND status <> %s
                """,
                (PAUSED_COURSE_STATUS, user_id, req.course_id, COMPLETED_COURSE_STATUS),
            )
        db.commit()
        return {"status": "success"}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/courses/{course_id}/lessons")
async def get_course_lessons(course_id: int, db=Depends(get_db)):
    cur = db.cursor()
    assert_course_enabled(cur, course_id=course_id)
    cur.execute(
        """
        SELECT
            lesson_id,
            title,
            lesson_metadata->>'title_localized' AS title_localized,
            lesson_metadata->>'topic_title' AS topic_title,
            lesson_metadata->>'topic_title_localized' AS topic_title_localized
        FROM lessons
        WHERE course_id = %s
        ORDER BY lesson_id ASC
        """,
        (course_id,),
    )
    return [
        {
            "lesson_id": r[0],
            "title": r[1],
            "title_localized": r[2],
            "topic_title": r[3],
            "topic_title_localized": r[4],
        }
        for r in cur.fetchall()
    ]
