import re
import secrets
from datetime import datetime, timezone
from fastapi import HTTPException, Request
from psycopg2.extras import RealDictCursor

from services.auth.mail_templates import (
    VERIFICATION_CODE_TTL,
    _verification_code_error_message,
)

PASSWORD_PATTERN = r"^(?=.*[A-Za-z])(?=.*\d)(?=.*[^A-Za-z0-9])(?=\S+$).{8,32}$"


def _generate_verification_code() -> str:
    return f"{secrets.randbelow(900000) + 100000}"


def _validate_password_strength(password: str) -> None:
    if not re.match(PASSWORD_PATTERN, password or ""):
        raise HTTPException(status_code=400, detail="Password too weak")


def resolve_login_provider(password_hash: str) -> str:
    if password_hash == "GOOGLE_USER":
        return "google"
    if password_hash == "APPLE_USER":
        return "apple"
    return "password"


def extract_client_ip(request: Request) -> str:
    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        first_ip = forwarded_for.split(",")[0].strip()
        if first_ip:
            return first_ip
    true_client_ip = request.headers.get("true-client-ip")
    if true_client_ip:
        return true_client_ip.strip()
    cf_connecting_ip = request.headers.get("cf-connecting-ip")
    if cf_connecting_ip:
        return cf_connecting_ip.strip()
    if request.client and request.client.host:
        return request.client.host
    return ""


def build_device_info(user_agent: str) -> str:
    ua = (user_agent or "").lower()
    if not ua:
        return "Unknown device"
    platform = "Unknown device"
    browser = "Unknown browser"

    if "iphone" in ua:
        platform = "iPhone"
    elif "ipad" in ua:
        platform = "iPad"
    elif "android" in ua:
        platform = "Android"
    elif "windows" in ua:
        platform = "Windows"
    elif "mac os x" in ua or "macintosh" in ua:
        platform = "macOS"
    elif "linux" in ua:
        platform = "Linux"

    if "edg/" in ua:
        browser = "Edge"
    elif "opr/" in ua or "opera" in ua:
        browser = "Opera"
    elif "chrome/" in ua and "edg/" not in ua:
        browser = "Chrome"
    elif "firefox/" in ua:
        browser = "Firefox"
    elif "safari/" in ua and "chrome/" not in ua and "chromium/" not in ua:
        browser = "Safari"

    if platform == "Unknown device" and browser == "Unknown browser":
        return "Browser device"
    if browser == "Unknown browser":
        return platform
    if platform == "Unknown device":
        return browser
    return f"{platform} · {browser}"


def build_login_context(request: Request) -> dict:
    user_agent = request.headers.get("user-agent", "")
    return {
        "ip_address": extract_client_ip(request),
        "user_agent": user_agent,
        "device_info": build_device_info(user_agent),
    }


def record_login_event(db, user_id: str, provider: str, login_context: dict):
    cur = db.cursor()
    cur.execute(
        """
        INSERT INTO login_logs (user_id, login_provider, ip_address, user_agent, device_info, status)
        VALUES (%s::uuid, %s, %s, %s, %s, 'success')
        """,
        (
            user_id,
            provider,
            login_context.get("ip_address", ""),
            login_context.get("user_agent", ""),
            login_context.get("device_info", "Unknown device"),
        ),
    )


def _verification_code_expired(created_at) -> bool:
    if created_at is None:
        return True
    if isinstance(created_at, datetime):
        created_dt = created_at
    else:
        return True
    if created_dt.tzinfo is None:
        created_dt = created_dt.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - created_dt > VERIFICATION_CODE_TTL


def _delete_verification_code(db, email: str):
    cur = db.cursor()
    cur.execute("DELETE FROM verification_codes WHERE email = %s", (email,))


def _delete_expired_verification_code(db, email: str):
    _delete_verification_code(db, email)


def _raise_if_verification_code_invalid(db, email: str, row, submitted_code: str, lang: str):
    if not row or not secrets.compare_digest(str(row[0]), str(submitted_code or "")):
        raise HTTPException(status_code=400, detail=_verification_code_error_message("invalid", lang))
    created_at = row[1] if len(row) > 1 else None
    if _verification_code_expired(created_at):
        _delete_expired_verification_code(db, email)
        db.commit()
        raise HTTPException(status_code=400, detail=_verification_code_error_message("expired", lang))


def get_recent_successful_login_logs(db, user_id: str, limit: int = 10):
    cur = db.cursor(cursor_factory=RealDictCursor)
    cur.execute(
        """
        SELECT ip_address, user_agent, device_info, login_provider, login_time
        FROM login_logs
        WHERE user_id::text = %s AND status = 'success'
        ORDER BY login_time DESC
        LIMIT %s
        """,
        (user_id, limit),
    )
    return cur.fetchall() or []


def is_unusual_login(recent_logs, login_context: dict) -> bool:
    current_ip = (login_context.get("ip_address") or "").strip()
    current_device = (login_context.get("device_info") or "").strip()
    if not recent_logs or not current_ip or not current_device or current_device == "Unknown device":
        return False

    seen_ips = {
        (row.get("ip_address") or "").strip()
        for row in recent_logs
        if isinstance(row, dict) and (row.get("ip_address") or "").strip()
    }
    seen_devices = {
        (row.get("device_info") or "").strip()
        for row in recent_logs
        if isinstance(row, dict) and (row.get("device_info") or "").strip()
    }
    return current_ip not in seen_ips and current_device not in seen_devices
