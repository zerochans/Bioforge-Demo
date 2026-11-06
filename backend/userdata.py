from __future__ import annotations

import json
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import auth, data

_LOCK = threading.Lock()
_REDACT = re.compile(r"pass(word)?|secret|token|cookie|验证码|密码", re.IGNORECASE)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def user_root(username: str) -> Path:
    root = data.RUNTIME_DIR / "users" / auth.user_slug(username)
    for sub in ("assistant", "feedback", "inputs", "simulations", "training"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    try:
        root.chmod(0o700)
    except OSError:
        pass
    return root


def _safe(value: Any, depth: int = 0) -> Any:
    if depth > 4:
        return "[truncated]"
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if _REDACT.search(str(key)):
                result[str(key)] = "[redacted]"
            else:
                result[str(key)] = _safe(item, depth + 1)
        return result
    if isinstance(value, (list, tuple)):
        return [_safe(item, depth + 1) for item in value[:200]]
    if isinstance(value, str):
        return value[:4000]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:1000]


def append_feedback(username: str, payload: dict[str, Any]) -> dict[str, Any]:
    root = user_root(username)
    now = datetime.now(timezone.utc)
    text = str(payload.get("text") or "").strip()
    if not text:
        raise ValueError("feedback text must not be empty")
    if len(text) > 8000:
        raise ValueError("feedback is too long (max 8000 characters)")
    record = {
        "id": "F" + now.strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8],
        "ts": now.isoformat(timespec="seconds"),
        "user": username,
        "page": str(payload.get("page") or "")[:120],
        "kind": str(payload.get("kind") or "general")[:40],
        "contact": str(payload.get("contact") or "")[:200],
        "text": text,
    }
    path = root / "feedback" / f"{now.strftime('%Y-%m')}.md"
    block = (
        f"\n## {record['ts']} · {record['id']}\n\n"
        f"- 用户：{username}\n- 页面：{record['page'] or '—'}\n"
        f"- 类型：{record['kind']}\n- 联系方式：{record['contact'] or '—'}\n\n"
        f"{text}\n"
    )
    with _LOCK:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(block)
        (root / "feedback" / "all.jsonl").open("a", encoding="utf-8").write(
            json.dumps(record, ensure_ascii=False) + "\n"
        )
    return {**record, "saved_to": str(path)}


def list_feedback(username: str, limit: int = 50) -> list[dict[str, Any]]:
    path = user_root(username) / "feedback" / "all.jsonl"
    if not path.exists():
        return []
    items = []
    try:
        for line in reversed(path.read_text(encoding="utf-8", errors="ignore").splitlines()):
            if not line.strip():
                continue
            try:
                items.append(json.loads(line))
            except json.JSONDecodeError:
                continue
            if len(items) >= max(1, min(200, limit)):
                break
    except OSError:
        return []
    return items


def log_input(username: str, payload: dict[str, Any]) -> dict[str, Any]:
    root = user_root(username)
    now = datetime.now(timezone.utc)
    page = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(payload.get("page") or "unknown"))[:48] or "unknown"
    conversation = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(payload.get("conversation") or "default"))[:64] or "default"
    record = {
        "id": "I" + now.strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8],
        "ts": now.isoformat(timespec="seconds"),
        "user": username,
        "page": str(payload.get("page") or "")[:120],
        "conversation": str(payload.get("conversation") or "default")[:80],
        "action": str(payload.get("action") or "submit")[:80],
        "fields": _safe(payload.get("fields") or {}),
    }
    folder = root / "inputs" / now.strftime("%Y-%m-%d")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{page}-{conversation}.jsonl"
    with _LOCK:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return {**record, "saved_to": str(path)}


def recent_inputs(username: str, limit: int = 100) -> list[dict[str, Any]]:
    folder = user_root(username) / "inputs"
    paths = sorted(folder.glob("*/*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:20]
    items: list[dict[str, Any]] = []
    for path in paths:
        try:
            for line in reversed(path.read_text(encoding="utf-8", errors="ignore").splitlines()):
                if not line.strip():
                    continue
                try:
                    items.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
                if len(items) >= max(1, min(500, limit)):
                    return items
        except OSError:
            continue
    return items
