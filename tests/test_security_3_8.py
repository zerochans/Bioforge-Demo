from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend import auth  # noqa: E402


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("BIOFORGE_ADMIN_USER", "secadmin")
    monkeypatch.setenv("BIOFORGE_ADMIN_PASSWORD", "SecAdmin-Test-Password-123!")
    monkeypatch.setenv("BIOFORGE_REQUIRE_AUTH", "1")
    monkeypatch.delenv("BIOFORGE_SMS_WEBHOOK", raising=False)
    monkeypatch.setattr(auth, "AUTH_PATH", tmp_path / "auth.json")
    monkeypatch.setattr(auth, "SECRET_PATH", tmp_path / ".session_secret")
    monkeypatch.setattr(auth, "LOGIN_PATH", tmp_path / "login.txt")
    from backend import data as data_module

    monkeypatch.setattr(data_module, "RUNTIME_DIR", tmp_path / "runtime")
    from backend import app_v3

    with TestClient(app_v3.app) as test_client:
        yield test_client


def _login(client, username, password, headers=None):
    response = client.post(
        "/api/auth/login",
        json={"username": username, "password": password},
        headers=headers or {},
    )
    assert response.status_code == 200, response.text
    return response


def _make_user(username="plainuser", password="PlainUser-Pass-123"):
    auth.create_user(username, password, "+8613800000099")
    return username, password


def test_normal_user_is_blocked_from_admin_actions(client):
    _login(client, "secadmin", "SecAdmin-Test-Password-123!")
    admin_tools = client.get("/api/v3/tools")
    assert admin_tools.status_code == 200
    assert "paths" in admin_tools.json()
    client.post("/api/auth/logout")

    username, password = _make_user()
    _login(client, username, password)
    users = client.get("/api/auth/users")
    assert users.status_code == 403
    disable = client.post("/api/auth/users/secadmin/disable?disabled=true")
    assert disable.status_code == 403
    tools = client.get("/api/v3/tools")
    assert tools.status_code == 200
    body = tools.json()
    assert body["paths"] == {}
    assert body["read_only"] is True
    update = client.put("/api/v3/tools", json={"paths": {"gromacs": "/bin/sh"}})
    assert update.status_code == 403
    meta = client.get("/api/meta")
    assert meta.status_code == 200
    meta_text = meta.text
    assert "/home/" not in meta_text
    assert "/data/" not in meta_text
    assert "runtime/.token" not in meta_text
    assert "root" not in meta.json()["datasets"]
    simulations = client.get("/api/v3/simulations")
    assert simulations.status_code == 200
    assert "/home/" not in simulations.text
    assert "root" not in simulations.json()
    assert client.get("/api/v3/notes").status_code == 403
    assert client.get("/api/v3/rag/reviews").status_code == 403
    assert client.get("/api/v3/rag/weights").status_code == 403
    assert client.get("/api/v3/knowledge/candidates").status_code == 403
    assert client.post("/api/v3/rag/runs/R20260101T000000Z-deadbeef/review", json={"action": "approve"}).status_code == 403
    assert client.delete("/api/model/feedback?confirm=yes-delete-all").status_code == 403
    assert client.get("/api/model/feedback").status_code == 403
    assert client.get("/api/model/feedback.csv").status_code == 403
    assert client.post("/api/model/train", json={"include_synthetic": False}).status_code == 403
    assert client.post("/api/feedback", json={"candidate_id": "quercetin", "measured_retention": 0.5}).status_code == 403
    assert client.delete("/api/v3/lab/datasets/test-dataset?confirm=yes-delete-dataset").status_code == 403
    assistant_status = client.get("/api/v3/assistant/status")
    assert assistant_status.status_code == 200
    assert "history_path" not in assistant_status.json()
    assert "backup_dir" not in assistant_status.json()
    rag_status = client.get("/api/v3/rag/status")
    assert rag_status.status_code == 200
    assert "/home/" not in rag_status.text


def test_shared_public_account_cannot_change_credentials(client):
    username, password = _make_user("publictest", "Public-Test-Pass-123")
    users = auth._load_users()
    users["users"][username]["shared"] = True
    auth._save_users(users)
    _login(client, username, password)

    changed = client.post(
        "/api/auth/password",
        json={"current_password": password, "new_password": "Another-Pass-123"},
    )
    assert changed.status_code == 422
    security = client.post(
        "/api/auth/security",
        json={"current_password": password, "question": "q", "answer": "a"},
    )
    assert security.status_code == 200
    assert security.json()["ok"] is False
    forgot = client.post(
        "/api/auth/forgot-password",
        json={"username": username, "phone": "+8613800000099"},
    )
    assert forgot.status_code == 200
    assert forgot.json()["ok"] is False
    feedback = client.post(
        "/api/v3/feedback",
        json={"text": "shared visitor note", "page": "test", "kind": "general"},
    )
    assert feedback.status_code == 200
    assert feedback.json()["saved_to"] == "server-local (private)"
    assert client.get("/api/v3/feedback").json()["items"] == []
    assert client.get("/api/v3/input-log").json()["items"] == []


def test_https_cookie_and_security_headers(client):
    response = client.get("/api/health", headers={"X-Forwarded-Proto": "https"})
    assert response.headers["content-security-policy"].startswith("default-src 'self'")
    assert response.headers["strict-transport-security"].startswith("max-age=")
    assert response.headers["x-frame-options"] == "DENY"
    login = _login(
        client,
        "secadmin",
        "SecAdmin-Test-Password-123!",
        headers={"X-Forwarded-Proto": "https"},
    )
    cookie = login.headers["set-cookie"]
    assert "HttpOnly" in cookie
    assert "SameSite=lax" in cookie
    assert "Secure" in cookie
