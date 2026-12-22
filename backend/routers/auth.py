import re
import httpx
import jwt
from fastapi import APIRouter, Depends, HTTPException, Request
from jwt import PyJWKClient
from psycopg2.extras import RealDictCursor
from pydantic import BaseModel, EmailStr

from config.env import get_env
from database.connection import get_connection
from database.utils import create_access_token, get_password_hash, verify_password
from dependencies.auth import require_current_user_id, require_matching_user_id
from services.billing.billing_service import (
    grant_initial_trial,
    record_trial_redemption_before_delete,
)
from services.auth.login_audit import (
    PASSWORD_PATTERN,
    _delete_expired_verification_code,
    _delete_verification_code,
    _generate_verification_code,
    _raise_if_verification_code_invalid,
    _validate_password_strength,
    _verification_code_expired,
    build_device_info,
    build_login_context,
    extract_client_ip,
    get_recent_successful_login_logs,
    is_unusual_login,
    record_login_event,
    resolve_login_provider,
)
from services.auth.mail_service import (
    _get_mail_provider,
    _send_email_via_resend,
    _send_email_via_smtp,
    send_auth_email,
    try_send_auth_email as _try_send_auth_email,
    try_send_password_changed_email as _try_send_password_changed_email,
    try_send_unusual_login_email as _try_send_unusual_login_email,
)
from services.auth.mail_templates import (
    AUTH_EMAIL_COPY,
    AUTH_EMAIL_DEFAULT_LANG,
    AUTH_EMAIL_LANG_ALIASES,
    AUTH_EMAIL_TEMPLATES,
    AUTH_EMAIL_UNSUPPORTED_FALLBACK_LANG,
    AUTH_SUPPORTED_EMAIL_LANGS,
    INTERFACE_LANGUAGE_HEADER,
    VERIFICATION_CODE_TTL,
    VERIFICATION_CODE_TTL_MINUTES,
    _build_auth_mail_html,
    _verification_code_error_message,
    infer_mail_lang_from_request,
    normalize_auth_email_lang,
    resolve_auth_email_lang,
)

router = APIRouter(prefix="/auth", tags=["Authentication"])


class SignupReq(BaseModel):
    email: EmailStr
    password: str
    lang: str | None = None


class VerifyReq(BaseModel):
    email: EmailStr
    code: str


class LoginReq(BaseModel):
    email: EmailStr
    password: str


class ForgotReq(BaseModel):
    email: EmailStr


class ResetReq(BaseModel):
    email: EmailStr
    code: str
    new_password: str


class GoogleAuthReq(BaseModel):
    access_token: str


class AppleAuthReq(BaseModel):
    token: str
    firstName: str = None
    lastName: str = None


class UpdateProfileReq(BaseModel):
    username: str


class ChangePasswordReq(BaseModel):
    current_password: str
    new_password: str


class DeleteAccountReq(BaseModel):
    confirm_text: str
    current_password: str | None = None


def get_db():
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()


def try_send_auth_email(*args, **kwargs):
    return _try_send_auth_email(*args, sender=send_auth_email, **kwargs)


def try_send_unusual_login_email(
    to_email: str,
    provider: str,
    login_context: dict,
    lang: str = AUTH_EMAIL_DEFAULT_LANG,
):
    return _try_send_unusual_login_email(
        to_email,
        provider=provider,
        login_context=login_context,
        lang=lang,
        sender=send_auth_email,
    )


def try_send_password_changed_email(
    to_email: str,
    lang: str = AUTH_EMAIL_DEFAULT_LANG,
    change_source: str = "change",
    login_context: dict | None = None,
):
    return _try_send_password_changed_email(
        to_email,
        lang=lang,
        change_source=change_source,
        login_context=login_context,
        sender=send_auth_email,
    )


@router.get("/login-history/{user_id}")
async def get_login_history(
    user_id: str,
    current_user_id: str = Depends(require_current_user_id),
    db=Depends(get_db),
):
    require_matching_user_id(user_id, current_user_id)
    cur = db.cursor(cursor_factory=RealDictCursor)
    cur.execute(
        """
        SELECT log_id, login_provider, login_time, ip_address, user_agent, device_info, status
        FROM login_logs
        WHERE user_id::text = %s
        ORDER BY login_time DESC
        LIMIT 10
        """,
        (user_id,),
    )
    return {"logs": cur.fetchall()}


@router.get("/profile/{user_id}")
async def get_profile(
    user_id: str,
    current_user_id: str = Depends(require_current_user_id),
    db=Depends(get_db),
):
    require_matching_user_id(user_id, current_user_id)
    cur = db.cursor()
    cur.execute(
        "SELECT user_id, username, email, password_hash FROM users WHERE user_id::text = %s",
        (user_id,),
    )
    user = cur.fetchone()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return {
        "user_id": str(user[0]),
        "username": user[1] or "",
        "email": user[2],
        "login_provider": resolve_login_provider(user[3]),
    }


@router.put("/profile/{user_id}")
async def update_profile(
    user_id: str,
    req: UpdateProfileReq,
    current_user_id: str = Depends(require_current_user_id),
    db=Depends(get_db),
):
    require_matching_user_id(user_id, current_user_id)
    username = (req.username or "").strip()
    if len(username) < 2 or len(username) > 24:
        raise HTTPException(status_code=400, detail="Username must be 2-24 characters")
    if not re.fullmatch(r"[A-Za-z0-9_\-.一-鿿 ]+", username):
        raise HTTPException(status_code=400, detail="Username contains unsupported characters")

    cur = db.cursor()
    cur.execute(
        "SELECT user_id FROM users WHERE lower(username) = lower(%s) AND user_id::text <> %s",
        (username, user_id),
    )
    if cur.fetchone():
        raise HTTPException(status_code=400, detail="Username already taken")

    cur.execute(
        "UPDATE users SET username = %s WHERE user_id::text = %s RETURNING user_id, username, email",
        (username, user_id),
    )
    user = cur.fetchone()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    db.commit()
    return {
        "user_id": str(user[0]),
        "username": user[1] or "",
        "email": user[2],
    }


@router.put("/change-password/{user_id}")
async def change_password(
    user_id: str,
    req: ChangePasswordReq,
    request: Request,
    current_user_id: str = Depends(require_current_user_id),
    db=Depends(get_db),
):
    require_matching_user_id(user_id, current_user_id)
    _validate_password_strength(req.new_password)

    cur = db.cursor()
    cur.execute(
        "SELECT password_hash, email FROM users WHERE user_id::text = %s",
        (user_id,),
    )
    user = cur.fetchone()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if resolve_login_provider(user[0]) != "password":
        raise HTTPException(status_code=400, detail="Password change is not available for social login accounts")
    if not verify_password(req.current_password, user[0]):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    if req.current_password == req.new_password:
        raise HTTPException(status_code=400, detail="New password must be different")

    cur.execute(
        "UPDATE users SET password_hash = %s WHERE user_id::text = %s",
        (get_password_hash(req.new_password), user_id),
    )
    db.commit()
    try_send_password_changed_email(
        user[1],
        lang=resolve_auth_email_lang(request=request),
        change_source="change",
        login_context=build_login_context(request),
    )
    return {"status": "success"}


@router.delete("/account/{user_id}")
async def delete_account(
    user_id: str,
    req: DeleteAccountReq,
    current_user_id: str = Depends(require_current_user_id),
    db=Depends(get_db),
):
    require_matching_user_id(user_id, current_user_id)
    if (req.confirm_text or "").strip().upper() != "DELETE":
        raise HTTPException(status_code=400, detail="Please type DELETE to confirm")

    cur = db.cursor()
    cur.execute(
        "SELECT email, password_hash FROM users WHERE user_id::text = %s",
        (user_id,),
    )
    user = cur.fetchone()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    email, password_hash = user
    if resolve_login_provider(password_hash) == "password":
        if not req.current_password:
            raise HTTPException(status_code=400, detail="Current password is required")
        if not verify_password(req.current_password, password_hash):
            raise HTTPException(status_code=400, detail="Current password is incorrect")

    record_trial_redemption_before_delete(cur, user_id=user_id, email=email)
    cur.execute("DELETE FROM verification_codes WHERE email = %s", (email,))
    cur.execute("DELETE FROM users WHERE user_id::text = %s", (user_id,))
    db.commit()
    return {"status": "success"}


@router.post("/signup")
async def signup(req: SignupReq, request: Request, db=Depends(get_db)):
    _validate_password_strength(req.password)
    cur = db.cursor()
    cur.execute("SELECT is_active FROM users WHERE email = %s", (req.email,))
    existing = cur.fetchone()
    if existing and existing[0]:
        raise HTTPException(status_code=409, detail="Email already registered")

    code = _generate_verification_code()
    cur.execute(
        """
        INSERT INTO users (username, email, password_hash, is_active)
        VALUES (%s, %s, %s, FALSE)
        ON CONFLICT (email)
        DO UPDATE SET password_hash = EXCLUDED.password_hash
        WHERE users.is_active = FALSE
        RETURNING user_id;
        """,
        (req.email.split("@")[0], req.email, get_password_hash(req.password)),
    )
    if not cur.fetchone():
        db.rollback()
        raise HTTPException(status_code=409, detail="Email already registered")
    cur.execute(
        "INSERT INTO verification_codes (email, code, created_at) VALUES (%s, %s, CURRENT_TIMESTAMP) ON CONFLICT (email) DO UPDATE SET code = EXCLUDED.code, created_at = CURRENT_TIMESTAMP;",
        (req.email, code),
    )
    send_auth_email(req.email, code, "signup", resolve_auth_email_lang(request=request, explicit_lang=req.lang))
    db.commit()
    return {"status": "success"}


@router.post("/verify")
async def verify(req: VerifyReq, request: Request, db=Depends(get_db)):
    cur = db.cursor()
    cur.execute("SELECT code, created_at FROM verification_codes WHERE email = %s", (req.email,))
    row = cur.fetchone()
    _raise_if_verification_code_invalid(db, req.email, row, req.code, resolve_auth_email_lang(request=request))
    cur.execute("UPDATE users SET is_active = TRUE WHERE email = %s RETURNING user_id", (req.email,))
    activated = cur.fetchone()
    if activated:
        grant_initial_trial(cur, user_id=str(activated[0]), email=req.email)
    _delete_verification_code(db, req.email)
    db.commit()
    return {"status": "success"}


@router.post("/login")
async def login(req: LoginReq, request: Request, db=Depends(get_db)):
    cur = db.cursor()
    cur.execute("SELECT user_id, username, email, password_hash, is_active FROM users WHERE email = %s", (req.email,))
    user = cur.fetchone()
    if not user or not verify_password(req.password, user[3]):
        raise HTTPException(status_code=400, detail="Invalid credentials")
    if not user[4]:
        raise HTTPException(status_code=403, detail="Not activated")

    user_id = str(user[0])
    provider = resolve_login_provider(user[3])
    login_context = build_login_context(request)
    recent_logs = get_recent_successful_login_logs(db, user_id)
    should_alert = is_unusual_login(recent_logs, login_context)

    record_login_event(db, user_id, provider, login_context)
    grant_initial_trial(cur, user_id=user_id, email=user[2])
    db.commit()

    if should_alert:
        try_send_unusual_login_email(
            user[2],
            provider=provider,
            login_context=login_context,
            lang=resolve_auth_email_lang(request=request),
        )

    return {
        "status": "success",
        "access_token": create_access_token({"sub": user_id}),
        "user_id": user_id,
        "username": user[1] or "",
        "email": user[2],
        "login_provider": provider,
    }


@router.post("/forgot-password")
async def forgot_password(req: ForgotReq, request: Request, db=Depends(get_db)):
    cur = db.cursor()
    cur.execute("SELECT user_id FROM users WHERE email = %s AND is_active = TRUE", (req.email,))
    if not cur.fetchone():
        raise HTTPException(status_code=404, detail="Email not found")
    code = _generate_verification_code()
    cur.execute(
        "INSERT INTO verification_codes (email, code, created_at) VALUES (%s, %s, CURRENT_TIMESTAMP) ON CONFLICT (email) DO UPDATE SET code = EXCLUDED.code, created_at = CURRENT_TIMESTAMP;",
        (req.email, code),
    )
    send_auth_email(req.email, code, "reset", resolve_auth_email_lang(request=request))
    db.commit()
    return {"status": "success"}


@router.post("/reset-password")
async def reset_password(req: ResetReq, request: Request, db=Depends(get_db)):
    _validate_password_strength(req.new_password)
    cur = db.cursor()
    cur.execute("SELECT code, created_at FROM verification_codes WHERE email = %s", (req.email,))
    row = cur.fetchone()
    _raise_if_verification_code_invalid(db, req.email, row, req.code, resolve_auth_email_lang(request=request))
    cur.execute(
        "UPDATE users SET password_hash = %s WHERE email = %s AND is_active = TRUE RETURNING user_id",
        (get_password_hash(req.new_password), req.email),
    )
    if not cur.fetchone():
        db.rollback()
        raise HTTPException(status_code=404, detail="Active account not found")
    _delete_verification_code(db, req.email)
    db.commit()
    try_send_password_changed_email(
        req.email,
        lang=resolve_auth_email_lang(request=request),
        change_source="reset",
        login_context=build_login_context(request),
    )
    return {"status": "success"}


@router.post("/google")
async def google_auth(req: GoogleAuthReq, request: Request, db=Depends(get_db)):
    async with httpx.AsyncClient() as client:
        resp = await client.get(
            "https://www.googleapis.com/oauth2/v3/userinfo",
            headers={"Authorization": f"Bearer {req.access_token}"},
        )
        if resp.status_code != 200:
            raise HTTPException(status_code=400, detail="Google token invalid")
        data = resp.json()

    cur = db.cursor()
    cur.execute("SELECT user_id FROM users WHERE email = %s", (data["email"],))
    user = cur.fetchone()
    if not user:
        cur.execute(
            "INSERT INTO users (username, email, password_hash, is_active) VALUES (%s, %s, 'GOOGLE_USER', TRUE) RETURNING user_id",
            (data.get("name", data["email"]), data["email"]),
        )
        user_id = str(cur.fetchone()[0])
        username = data.get("name", data["email"])
        grant_initial_trial(cur, user_id=user_id, email=data["email"])
    else:
        user_id = str(user[0])
        username = data.get("name", data["email"])
        grant_initial_trial(cur, user_id=user_id, email=data["email"])

    login_context = build_login_context(request)
    recent_logs = get_recent_successful_login_logs(db, user_id)
    should_alert = is_unusual_login(recent_logs, login_context)

    record_login_event(db, user_id, "google", login_context)
    db.commit()

    if should_alert:
        try_send_unusual_login_email(
            data["email"],
            provider="google",
            login_context=login_context,
            lang=resolve_auth_email_lang(request=request),
        )

    return {
        "status": "success",
        "access_token": create_access_token({"sub": user_id}),
        "user_id": user_id,
        "username": username or "",
        "email": data["email"],
        "login_provider": "google",
    }


@router.post("/apple")
async def apple_auth(req: AppleAuthReq, request: Request, db=Depends(get_db)):
    jwks_client = PyJWKClient("https://appleid.apple.com/auth/keys")
    try:
        idinfo = jwt.decode(
            req.token,
            jwks_client.get_signing_key_from_jwt(req.token).key,
            algorithms=["RS256"],
            audience=get_env("AUTH_APPLE_CLIENT_ID"),
            issuer="https://appleid.apple.com",
        )
        email = idinfo.get("email") or f"{idinfo['sub']}@apple.chilan"
        cur = db.cursor()
        cur.execute("SELECT user_id FROM users WHERE email = %s", (email,))
        user = cur.fetchone()
        if not user:
            username = f"{req.firstName or ''} {req.lastName or ''}".strip() or email.split("@")[0]
            cur.execute(
                "INSERT INTO users (username, email, password_hash, is_active) VALUES (%s, %s, 'APPLE_USER', TRUE) RETURNING user_id",
                (username, email),
            )
            user_id = str(cur.fetchone()[0])
            grant_initial_trial(cur, user_id=user_id, email=email)
        else:
            user_id = str(user[0])
            username = f"{req.firstName or ''} {req.lastName or ''}".strip() or email.split("@")[0]
            grant_initial_trial(cur, user_id=user_id, email=email)

        login_context = build_login_context(request)
        recent_logs = get_recent_successful_login_logs(db, user_id)
        should_alert = is_unusual_login(recent_logs, login_context)

        record_login_event(db, user_id, "apple", login_context)
        db.commit()

        if should_alert:
            try_send_unusual_login_email(
                email,
                provider="apple",
                login_context=login_context,
                lang=resolve_auth_email_lang(request=request),
            )

        return {
            "status": "success",
            "access_token": create_access_token({"sub": user_id}),
            "user_id": user_id,
            "username": username or "",
            "email": email,
            "login_provider": "apple",
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))
