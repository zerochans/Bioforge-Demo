from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from pathlib import Path
from typing import Any

from . import data

AUTH_PATH = data.RUNTIME_DIR / "auth.json"
SECRET_PATH = data.RUNTIME_DIR / ".session_secret"
LOGIN_PATH = data.RUNTIME_DIR / "login.txt"
DEFAULT_USER = "admin"
DEFAULT_PASSWORD = "bioforge-demo"
SESSION_TTL = 12 * 3600
COOKIE_NAME = "bioforge_session"
SMS_TTL = 300
LOGIN_NAME_RE = re.compile(r"^[\w.\-\u4e00-\u9fff]{2,32}$")


def _hash(password: str, salt: str, iterations: int = 240_000) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), iterations).hex()


def _users_path() -> Path:
    return AUTH_PATH.parent / "users.json"


def _users_dir() -> Path:
    return AUTH_PATH.parent / "users"


def user_slug(username: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", username).strip("._-")[:48]
    if not safe:
        safe = "user"
    return safe + "-" + hashlib.sha256(username.encode("utf-8")).hexdigest()[:8]


def _load_users() -> dict[str, Any]:
    path = _users_path()
    if not path.exists():
        return {"version": 1, "users": {}}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(payload, dict) and isinstance(payload.get("users"), dict):
            return payload
    except Exception:
        pass
    return {"version": 1, "users": {}}


def _save_users(payload: dict[str, Any]) -> None:
    _write_private(_users_path(), json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def _phone_digits(phone: str) -> str:
    return re.sub(r"\D+", "", phone or "")


def mask_phone(phone: str) -> str:
    digits = _phone_digits(phone)
    if len(digits) < 7:
        return "***"
    return digits[:3] + "*" * (len(digits) - 7) + digits[-4:]


def normalize_phone(phone: str) -> str:
    digits = _phone_digits(phone)
    if digits.startswith("00"):
        digits = digits[2:]
    if len(digits) == 11 and digits.startswith("1"):
        digits = "86" + digits
    if not 10 <= len(digits) <= 15:
        raise ValueError("phone must contain 10-15 digits")
    return "+" + digits


def create_user(username: str, password: str, phone: str) -> dict[str, Any]:
    data.ensure_dirs()
    name = (username or "").strip()
    if not LOGIN_NAME_RE.fullmatch(name):
        raise ValueError("username must be 2-32 letters, digits, Chinese characters, dot, dash or underscore")
    if name == DEFAULT_USER or name == ensure_account()["username"]:
        raise ValueError("username already exists")
    if len(password or "") < 8:
        raise ValueError("password must be at least 8 characters")
    normalized_phone = normalize_phone(phone)
    users = _load_users()
    if name in users["users"]:
        raise ValueError("username already exists")
    for item in users["users"].values():
        if item.get("phone") == normalized_phone:
            raise ValueError("phone is already registered")
    salt = secrets.token_hex(16)
    record = {
        "username": name,
        "salt": salt,
        "hash": _hash(password, salt),
        "iterations": 240_000,
        "created": int(time.time()),
        "phone": normalized_phone,
        "role": "user",
        "disabled": False,
    }
    users["users"][name] = record
    _save_users(users)
    user_dir = _users_dir() / user_slug(name)
    for sub in ("assistant", "feedback", "inputs", "simulations", "training"):
        (user_dir / sub).mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(user_dir, 0o700)
    except OSError:
        pass
    profile = {key: record[key] for key in ("username", "created", "phone", "role", "disabled")}
    _write_private(user_dir / "profile.json", json.dumps(profile, ensure_ascii=False, indent=2) + "\n")
    return public_account(name)


def list_users() -> list[dict[str, Any]]:
    users = _load_users()["users"]
    items = [{
        "username": item.get("username"),
        "phone": mask_phone(item.get("phone", "")),
        "role": item.get("role", "user"),
        "created": item.get("created"),
        "disabled": bool(item.get("disabled")),
    } for item in users.values()]
    items.append({
        "username": ensure_account()["username"],
        "phone": None,
        "role": "admin",
        "created": ensure_account().get("created"),
        "disabled": False,
    })
    return sorted(items, key=lambda item: item.get("created") or 0)


def set_user_disabled(username: str, disabled: bool) -> dict[str, Any]:
    users = _load_users()
    item = users["users"].get(username)
    if not item:
        raise ValueError("user not found")
    item["disabled"] = bool(disabled)
    _save_users(users)
    return {"username": username, "disabled": bool(disabled)}


def _sms_path() -> Path:
    return AUTH_PATH.parent / "sms" / "challenges.json"


def _sms_outbox() -> Path:
    return AUTH_PATH.parent / "sms" / "outbox.jsonl"


def send_sms_code(phone: str) -> dict[str, Any]:
    normalized = normalize_phone(phone)
    code = f"{secrets.randbelow(1_000_000):06d}"
    now = int(time.time())
    path = _sms_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        challenges = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    except Exception:
        challenges = []
    challenges = [item for item in challenges if int(item.get("expires", 0)) > now and not item.get("used")]
    challenges.append({
        "phone": normalized,
        "hash": hashlib.sha256((normalized + ":" + code).encode("utf-8")).hexdigest(),
        "created": now,
        "expires": now + SMS_TTL,
        "used": False,
    })
    _write_private(path, json.dumps(challenges[-200:], ensure_ascii=False, indent=2) + "\n")
    webhook = os.environ.get("BIOFORGE_SMS_WEBHOOK", "").strip()
    delivery = "local_outbox"
    if webhook:
        try:
            import httpx
            response = httpx.post(webhook, json={"phone": normalized, "code": code, "purpose": "register"}, timeout=10.0)
            response.raise_for_status()
            delivery = "webhook"
        except Exception as exc:
            raise RuntimeError(f"SMS provider failed: {exc}")
    if delivery == "local_outbox":
        _write_private(_sms_outbox(), json.dumps({"ts": now, "phone": normalized, "code": code}, ensure_ascii=False) + "\n")
    return {
        "phone": mask_phone(normalized),
        "expires_in": SMS_TTL,
        "delivery": delivery,
        "message": "验证码已发送。" if delivery == "webhook" else "本机尚未配置短信网关；验证码已写入服务器 runtime/sms/outbox.jsonl，请联系管理员读取。",
    }


def verify_sms_code(phone: str, code: str) -> bool:
    normalized = normalize_phone(phone)
    supplied = re.sub(r"\D+", "", code or "")
    if len(supplied) != 6:
        return False
    path = _sms_path()
    if not path.exists():
        return False
    try:
        challenges = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return False
    now = int(time.time())
    target = hashlib.sha256((normalized + ":" + supplied).encode("utf-8")).hexdigest()
    for item in reversed(challenges):
        if item.get("phone") != normalized or item.get("used"):
            continue
        if int(item.get("expires", 0)) < now:
            continue
        if hmac.compare_digest(str(item.get("hash")), target):
            item["used"] = True
            _write_private(path, json.dumps(challenges, ensure_ascii=False, indent=2) + "\n")
            return True
    return False


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def ensure_account() -> dict[str, Any]:
    data.ensure_dirs()
    env_password = os.environ.get("BIOFORGE_ADMIN_PASSWORD")
    if AUTH_PATH.exists():
        try:
            account = json.loads(AUTH_PATH.read_text(encoding="utf-8"))
            if account.get("username") and account.get("salt") and account.get("hash"):
                return account
        except Exception:
            pass
    username = os.environ.get("BIOFORGE_ADMIN_USER", DEFAULT_USER).strip() or DEFAULT_USER
    password = env_password or DEFAULT_PASSWORD
    salt = secrets.token_hex(16)
    account = {
        "username": username,
        "salt": salt,
        "hash": _hash(password, salt),
        "iterations": 240_000,
        "created": int(time.time()),
        "demo_default": not bool(env_password),
    }
    _write_private(AUTH_PATH, json.dumps(account, ensure_ascii=False, indent=2))
    _write_private(LOGIN_PATH, f"username: {username}\npassword: {password}\nnote: change this demo password before exposing the server.\n")
    return account


def change_password(current: str, new_password: str, username: str | None = None) -> dict[str, Any]:
    account = ensure_account()
    target = username or account["username"]
    if not verify(target, current):
        raise ValueError("current password is incorrect")
    if len(new_password) < 8:
        raise ValueError("new password must be at least 8 characters")
    salt = secrets.token_hex(16)
    if target == account["username"]:
        account.update({"salt": salt, "hash": _hash(new_password, salt), "iterations": 240_000, "demo_default": False})
        _write_private(AUTH_PATH, json.dumps(account, ensure_ascii=False, indent=2))
        _write_private(LOGIN_PATH, f"username: {account['username']}\npassword changed at {int(time.time())}\nnote: password is not stored in plaintext here.\n")
        return {"username": account["username"], "updated": True}
    users = _load_users()
    item = users["users"].get(target)
    if not item:
        raise ValueError("user not found")
    item.update({"salt": salt, "hash": _hash(new_password, salt), "iterations": 240_000})
    _save_users(users)
    return {"username": target, "updated": True}


def verify(username: str, password: str) -> bool:
    account = ensure_account()
    if hmac.compare_digest(str(username), str(account["username"])):
        candidate = _hash(str(password), account["salt"], int(account.get("iterations", 240_000)))
        return hmac.compare_digest(candidate, account["hash"])
    users = _load_users()
    item = users["users"].get(str(username))
    if not item or item.get("disabled"):
        _hash(str(password), "00" * 16)
        return False
    candidate = _hash(str(password), item["salt"], int(item.get("iterations", 240_000)))
    return hmac.compare_digest(candidate, item["hash"])


def _secret() -> bytes:
    data.ensure_dirs()
    if SECRET_PATH.exists():
        return SECRET_PATH.read_bytes()
    secret = secrets.token_bytes(32)
    SECRET_PATH.write_bytes(secret)
    try:
        os.chmod(SECRET_PATH, 0o600)
    except OSError:
        pass
    return secret


def issue_session(username: str) -> tuple[str, int]:
    expires = int(time.time()) + SESSION_TTL
    payload = json.dumps({"u": username, "exp": expires, "n": secrets.token_hex(8)}, separators=(",", ":")).encode("utf-8")
    body = base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")
    signature = hmac.new(_secret(), body.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{body}.{signature}", expires


def verify_session(token: str) -> dict[str, Any] | None:
    if not token or "." not in token:
        return None
    body, signature = token.rsplit(".", 1)
    expected = hmac.new(_secret(), body.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected):
        return None
    try:
        padded = body + "=" * (-len(body) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    except Exception:
        return None
    if int(payload.get("exp", 0)) < int(time.time()):
        return None
    account = ensure_account()
    subject = payload.get("u")
    if subject != account["username"]:
        item = _load_users()["users"].get(subject)
        if not item or item.get("disabled"):
            return None
    return payload


def public_account(username: str | None = None) -> dict[str, Any]:
    account = ensure_account()
    target = username or account["username"]
    if target == account["username"]:
        return {
            "username": account["username"],
            "role": "admin",
            "phone": None,
            "demo_default": bool(account.get("demo_default")),
            "password_file": str(LOGIN_PATH),
            "session_ttl_seconds": SESSION_TTL,
        }
    item = _load_users()["users"].get(target)
    if not item:
        raise ValueError("user not found")
    return {
        "username": item["username"],
        "role": item.get("role", "user"),
        "phone": mask_phone(item.get("phone", "")),
        "demo_default": False,
        "password_file": None,
        "session_ttl_seconds": SESSION_TTL,
    }
