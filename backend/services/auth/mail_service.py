import smtplib
import traceback
from email.mime.text import MIMEText
import httpx
from fastapi import HTTPException

from config.env import get_env, get_env_bool, get_env_int
from services.auth.mail_templates import (
    AUTH_EMAIL_DEFAULT_LANG,
    AUTH_EMAIL_TEMPLATES,
    AUTH_EMAIL_UNSUPPORTED_FALLBACK_LANG,
    _build_auth_mail_html,
    _display_device_info,
    _display_value,
    _get_auth_email_copy,
    _now_utc_label,
    _translate_login_provider,
    _translate_password_change_source,
    normalize_auth_email_lang,
)


def _get_mail_provider() -> str:
    provider = (get_env("MAIL_PROVIDER", default="smtp") or "smtp").strip().lower()
    if provider in {"gmail", "smtp"}:
        return "smtp"
    if provider == "resend":
        return "resend"
    raise HTTPException(status_code=500, detail="Unsupported mail provider")


def _send_email_via_smtp(to_email: str, subject: str, html_content: str):
    msg = MIMEText(html_content, "html", "utf-8")
    msg["Subject"] = subject
    msg["From"] = get_env("MAIL_SMTP_FROM", default="")
    msg["To"] = to_email

    host = get_env("MAIL_SMTP_SERVER")
    port = get_env_int("MAIL_SMTP_PORT", default=587)
    username = get_env("MAIL_SMTP_USERNAME")
    password = get_env("MAIL_SMTP_PASSWORD")
    mail_from = get_env("MAIL_SMTP_FROM")
    use_ssl = get_env_bool("MAIL_SMTP_USE_SSL", default=False)
    use_tls = get_env_bool("MAIL_SMTP_USE_TLS", default=True)

    if not host or not username or not password or not mail_from:
        raise HTTPException(status_code=500, detail="SMTP mail config missing")

    try:
        print(f"[auth-mail][smtp] sending to={to_email} host={host} port={port} from={mail_from}")
        smtp_cls = smtplib.SMTP_SSL if use_ssl else smtplib.SMTP
        with smtp_cls(host, port) as server:
            if use_tls and not use_ssl:
                server.starttls()
            server.login(username, password)
            server.send_message(msg)
        print(f"[auth-mail][smtp] sent to={to_email}")
    except Exception as e:
        print(f"[auth-mail][smtp] failed to={to_email}: {repr(e)}")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Mail failed (SMTP): {type(e).__name__}")


def _send_email_via_resend(to_email: str, subject: str, html_content: str):
    api_key = get_env("MAIL_RESEND_API_KEY")
    from_email = get_env("MAIL_RESEND_FROM")
    audience = get_env("MAIL_RESEND_AUDIENCE")

    if not api_key or not from_email:
        raise HTTPException(status_code=500, detail="Resend mail config missing")

    payload = {
        "from": from_email,
        "to": [to_email],
        "subject": subject,
        "html": html_content,
    }
    if audience:
        payload["audience"] = audience

    try:
        print(
            f"[auth-mail][resend] sending to={to_email} from={from_email} "
            f"provider=resend audience={audience or 'none'}"
        )
        response = httpx.post(
            "https://api.resend.com/emails",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=20.0,
        )
        response.raise_for_status()
        print(f"[auth-mail][resend] sent to={to_email} response={response.text}")
    except httpx.HTTPStatusError as e:
        response_text = e.response.text if e.response is not None else ""
        status_code = e.response.status_code if e.response is not None else "unknown"
        print(
            f"[auth-mail][resend] http-error to={to_email} status={status_code} "
            f"body={response_text}"
        )
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Mail failed (Resend HTTP {status_code})")
    except Exception as e:
        print(f"[auth-mail][resend] failed to={to_email}: {repr(e)}")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Mail failed (Resend): {type(e).__name__}")


def send_auth_email(
    to_email: str,
    highlight_value: str,
    email_type: str = "signup",
    lang: str = AUTH_EMAIL_DEFAULT_LANG,
    details=None,
    highlight_is_code: bool | None = None,
):
    lang_key = normalize_auth_email_lang(lang) or AUTH_EMAIL_UNSUPPORTED_FALLBACK_LANG
    template_group = AUTH_EMAIL_TEMPLATES.get(email_type)
    if not template_group:
        raise ValueError(f"Unsupported auth email type: {email_type}")
    template = template_group.get(lang_key) or template_group.get(AUTH_EMAIL_UNSUPPORTED_FALLBACK_LANG)
    if highlight_is_code is None:
        highlight_is_code = email_type in {"signup", "reset"}

    content = _build_auth_mail_html(
        template,
        highlight_value=highlight_value,
        details=details,
        highlight_is_code=highlight_is_code,
    )
    provider = _get_mail_provider()
    print(
        f"[auth-mail] provider={provider} email_type={email_type} "
        f"lang={lang_key} to={to_email}"
    )
    if provider == "resend":
        _send_email_via_resend(to_email, template["subject"], content)
    else:
        _send_email_via_smtp(to_email, template["subject"], content)


def try_send_auth_email(*args, sender=None, **kwargs):
    mail_sender = sender or send_auth_email
    try:
        mail_sender(*args, **kwargs)
    except Exception as e:
        email_type = kwargs.get("email_type") or (args[2] if len(args) > 2 else "unknown")
        print(
            f"[auth-mail] non-blocking send failed "
            f"type={email_type} error={type(e).__name__}: {e}"
        )


def try_send_unusual_login_email(
    to_email: str,
    provider: str,
    login_context: dict,
    lang: str = AUTH_EMAIL_DEFAULT_LANG,
    *,
    sender=None,
):
    copy = _get_auth_email_copy(lang)
    details = [
        (copy["login_method"], _translate_login_provider(provider, lang)),
        (copy["device"], _display_device_info(login_context.get("device_info"), lang)),
        (copy["ip"], _display_value(login_context.get("ip_address"), lang)),
        (copy["time"], _now_utc_label()),
    ]
    highlight_value = _display_device_info(login_context.get("device_info"), lang)
    if highlight_value == copy["unknown_device"]:
        highlight_value = copy["unusual_login_highlight"]

    try_send_auth_email(
        to_email,
        highlight_value,
        email_type="unusual_login",
        lang=lang,
        details=details,
        highlight_is_code=False,
        sender=sender,
    )


def try_send_password_changed_email(
    to_email: str,
    lang: str = AUTH_EMAIL_DEFAULT_LANG,
    change_source: str = "change",
    login_context: dict | None = None,
    *,
    sender=None,
):
    login_context = login_context or {}
    copy = _get_auth_email_copy(lang)
    details = [
        (copy["change_source"], _translate_password_change_source(change_source, lang)),
        (copy["time"], _now_utc_label()),
    ]
    if login_context.get("device_info"):
        details.append((copy["device"], _display_device_info(login_context.get("device_info"), lang)))
    if login_context.get("ip_address"):
        details.append((copy["ip"], _display_value(login_context.get("ip_address"), lang)))

    try_send_auth_email(
        to_email,
        copy["password_changed_highlight"],
        email_type="password_changed_success",
        lang=lang,
        details=details,
        highlight_is_code=False,
        sender=sender,
    )
