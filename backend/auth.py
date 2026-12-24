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
    if item.get("shared"):
        raise ValueError("公共共享账号不允许修改密码，请由管理员管理。")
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
            "shared": False,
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
        "shared": bool(item.get("shared")),
        "password_file": None,
        "session_ttl_seconds": SESSION_TTL,
    }


# ========== v3.8 新增：忘记密码、密保、头像、下载授权 ==========

FORGOT_TTL = 600  # 10 分钟
AVATAR_MAX_BYTES = 10 * 1024 * 1024  # 10MB
AVATAR_SIZE = (512, 512)


def _forgot_path() -> Path:
    return AUTH_PATH.parent / "forgot" / "challenges.json"


def _avatar_dir(username: str) -> Path:
    slug = user_slug(username)
    return _users_dir() / slug / "avatar"


def _avatar_path(username: str) -> Path:
    return _avatar_dir(username) / "avatar.png"


def send_forgot_code(username: str, phone: str | None = None) -> dict[str, Any]:
    """发送忘记密码验证码（复用 SMS 机制）"""
    account = ensure_account()
    users = _load_users()
    target = username or account["username"]

    if target == account["username"]:
        # admin 账户不支持忘记密码（需联系管理员）
        return {"ok": False, "message": "管理员账户不支持此功能，请联系系统管理员。"}
    item = users["users"].get(target)
    if not item:
        return {"ok": False, "message": "用户不存在"}
    if item.get("shared"):
        return {"ok": False, "message": "公共共享账号不支持自助找回密码，请联系管理员。"}

    # 如果没提供手机号，使用绑定的手机号
    if phone is None or not phone.strip():
        if not item.get("phone"):
            return {"ok": False, "message": "该用户未绑定手机号，无法重置密码"}
        phone = item["phone"]

    # 发送验证码（复用现有 SMS 机制）
    sms_result = send_sms_code(phone)
    if not sms_result.get("delivery") in ("webhook", "local_outbox"):
        return {"ok": False, "message": "验证码发送失败"}

    # 记录忘记密码挑战
    path = _forgot_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        challenges = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    except Exception:
        challenges = []

    now = int(time.time())
    challenges = [c for c in challenges if c.get("expires", 0) > now]
    challenges.append({
        "username": target,
        "phone": normalize_phone(phone),
        "created": now,
        "expires": now + FORGOT_TTL,
        "verified": False,
    })
    _write_private(path, json.dumps(challenges[-100:], ensure_ascii=False, indent=2) + "\n")

    return {
        "ok": True,
        "phone": mask_phone(phone),
        "expires_in": FORGOT_TTL,
        "message": sms_result["message"],
    }


def verify_forgot_code(username: str, code: str, new_password: str, security_answer: str | None = None) -> dict[str, Any]:
    """验证忘记密码验证码 + 密保答案，重置密码"""
    users = _load_users()
    item = users["users"].get(username)
    if not item:
        return {"ok": False, "message": "用户不存在"}
    if item.get("shared"):
        return {"ok": False, "message": "公共共享账号不支持自助重置密码，请联系管理员。"}

    # 验证短信码
    phone = item.get("phone")
    if not phone:
        return {"ok": False, "message": "该用户未绑定手机号"}
    if not verify_sms_code(phone, code):
        return {"ok": False, "message": "验证码错误或已过期"}

    # 验证密保答案（如果设置了密保）
    if item.get("security_question") and item.get("security_answer_hash"):
        if not security_answer:
            return {"ok": False, "message": "请提供密保答案", "need_security_answer": True, "question": item["security_question"]}
        answer_hash = _hash(security_answer.strip(), item.get("security_salt", "00" * 16))
        if not hmac.compare_digest(answer_hash, item["security_answer_hash"]):
            return {"ok": False, "message": "密保答案错误"}

    # 验证新密码强度
    if len(new_password) < 8:
        return {"ok": False, "message": "新密码至少 8 位"}
    if new_password == item.get("hash", ""):
        return {"ok": False, "message": "新密码不能与旧密码相同"}

    # 重置密码
    salt = secrets.token_hex(16)
    item.update({"salt": salt, "hash": _hash(new_password, salt), "iterations": 240_000})
    _save_users(users)

    # 标记挑战已完成
    path = _forgot_path()
    if path.exists():
        try:
            challenges = json.loads(path.read_text(encoding="utf-8"))
            for c in challenges:
                if c.get("username") == username:
                    c["verified"] = True
            _write_private(path, json.dumps(challenges, ensure_ascii=False, indent=2) + "\n")
        except Exception:
            pass

    return {"ok": True, "username": username, "message": "密码重置成功，请使用新密码登录"}


def set_security(username: str, current_password: str, question: str, answer: str) -> dict[str, Any]:
    """设置/更新密保问题和答案"""
    users = _load_users()
    item = users["users"].get(username)
    if not item:
        return {"ok": False, "message": "用户不存在"}
    if item.get("shared"):
        return {"ok": False, "message": "公共共享账号不允许修改密保设置。"}

    if not verify(username, current_password):
        return {"ok": False, "message": "当前密码错误"}

    if not question.strip() or not answer.strip():
        return {"ok": False, "message": "问题和答案不能为空"}

    salt = secrets.token_hex(16)
    answer_hash = _hash(answer.strip(), salt)
    item.update({
        "security_question": question.strip(),
        "security_answer_hash": answer_hash,
        "security_salt": salt,
    })
    _save_users(users)

    return {"ok": True, "message": "密保设置成功"}


def upload_avatar(username: str, image_bytes: bytes) -> dict[str, Any]:
    """上传并处理头像（≤10MB，转 512x512 PNG）"""
    if len(image_bytes) > AVATAR_MAX_BYTES:
        return {"ok": False, "message": f"头像文件过大，最大 {AVATAR_MAX_BYTES // (1024*1024)}MB"}

    try:
        from PIL import Image
        import io
        with Image.open(io.BytesIO(image_bytes)) as source:
            if source.width <= 0 or source.height <= 0 or source.width * source.height > 25_000_000:
                return {"ok": False, "message": "图片尺寸过大（最大 2500 万像素）"}
            img = source.convert("RGBA")
        img.thumbnail(AVATAR_SIZE, Image.LANCZOS)
        # 居中裁剪为正方形
        size = min(img.size)
        left = (img.width - size) // 2
        top = (img.height - size) // 2
        img = img.crop((left, top, left + size, top + size))
        img = img.resize(AVATAR_SIZE, Image.LANCZOS)

        out = io.BytesIO()
        img.save(out, format="PNG", optimize=True)
        png_bytes = out.getvalue()
    except Exception as e:
        return {"ok": False, "message": f"图片处理失败: {e}"}

    avatar_dir = _avatar_dir(username)
    avatar_dir.mkdir(parents=True, exist_ok=True)
    path = _avatar_path(username)
    path.write_bytes(png_bytes)
    try:
        os.chmod(path, 0o644)
    except OSError:
        pass

    return {"ok": True, "message": "头像上传成功", "url": f"/api/auth/avatar?username={username}"}


def get_avatar(username: str) -> bytes | None:
    """获取头像二进制数据"""
    path = _avatar_path(username)
    if path.exists():
        return path.read_bytes()
    return None


def _download_secret() -> bytes:
    """下载授权 HMAC 密钥（从会话密钥派生）"""
    return _secret()


def issue_download_token(username: str, path: str, ttl: int = 900) -> tuple[str, int]:
    """生成下载授权 token（HMAC 签名，单路径，TTL 秒）"""
    expires = int(time.time()) + ttl
    payload = f"{username}|{path}|{expires}".encode("utf-8")
    signature = hmac.new(_download_secret(), payload, hashlib.sha256).hexdigest()
    token = base64.urlsafe_b64encode(payload + b"|" + signature.encode("ascii")).decode("ascii").rstrip("=")
    return token, expires


def verify_download_token(token: str, expected_path: str) -> str | None:
    """验证下载 token，返回用户名"""
    try:
        padded = token + "=" * (-len(token) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
        payload, signature = decoded.rsplit(b"|", 1)
        expected_sig = hmac.new(_download_secret(), payload, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature.decode("ascii"), expected_sig):
            return None
        username, path, exp_str = payload.decode("utf-8").split("|", 2)
        if int(exp_str) < int(time.time()):
            return None
        if path != expected_path:
            return None
        return username
    except Exception:
        return None
