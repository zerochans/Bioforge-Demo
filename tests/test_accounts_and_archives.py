from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend import auth, compute, data, knowledge_candidates, simulations


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("BIOFORGE_ADMIN_USER", "tester")
    monkeypatch.setenv("BIOFORGE_ADMIN_PASSWORD", "testpass123")
    monkeypatch.delenv("BIOFORGE_SMS_WEBHOOK", raising=False)
    monkeypatch.setattr(auth, "AUTH_PATH", tmp_path / "auth.json")
    monkeypatch.setattr(auth, "SECRET_PATH", tmp_path / ".session_secret")
    monkeypatch.setattr(auth, "LOGIN_PATH", tmp_path / "login.txt")
    monkeypatch.setattr(data, "RUNTIME_DIR", tmp_path / "runtime")
    monkeypatch.setattr(data, "COMPUTE_DIR", tmp_path / "runtime" / "compute")
    (tmp_path / "runtime" / "compute").mkdir(parents=True)
    from backend import app_v3

    with TestClient(app_v3.app) as test_client:
        yield test_client


def login(client, username="tester", password="testpass123"):
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return response


def sms_code(tmp_path: Path, phone: str) -> str:
    path = tmp_path / "sms" / "outbox.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    matches = [row for row in rows if row["phone"] == phone]
    assert matches
    return matches[-1]["code"]


def test_registration_feedback_inputs_password_and_disable(client, tmp_path):
    login(client)
    phone = "+8613800138000"
    assert client.post("/api/auth/sms-code", json={"phone": phone}).status_code == 200
    code = sms_code(tmp_path, phone)
    response = client.post(
        "/api/auth/register",
        json={"username": "analyst", "password": "Analyst-123", "phone": phone, "code": code},
    )
    assert response.status_code == 200, response.text
    assert response.json()["user"]["role"] == "user"

    me = client.get("/api/auth/me").json()
    assert me["user"]["username"] == "analyst"

    feedback = client.post(
        "/api/v3/feedback",
        json={"text": "希望增加文献导入。", "page": "resources", "kind": "feature"},
    )
    assert feedback.status_code == 200, feedback.text
    assert feedback.json()["saved_to"] == "server-local (private)"
    assert list((tmp_path / "runtime" / "users").glob("*/feedback/*.md"))

    logged = client.post(
        "/api/v3/input-log",
        json={
            "page": "design",
            "conversation": "c1",
            "fields": {"query": "pH 4.0", "password": "never-store-this", "api_token": "secret"},
        },
    )
    assert logged.status_code == 200, logged.text
    saved = client.get("/api/v3/input-log?limit=5").json()["items"]
    assert saved[0]["fields"]["query"] == "pH 4.0"
    assert saved[0]["fields"]["password"] == "[redacted]"
    assert saved[0]["fields"]["api_token"] == "[redacted]"
    assert "never-store-this" not in json.dumps(saved, ensure_ascii=False)

    changed = client.post(
        "/api/auth/password",
        json={"current_password": "Analyst-123", "new_password": "Analyst-456"},
    )
    assert changed.status_code == 200, changed.text
    client.post("/api/auth/logout")
    assert client.post("/api/auth/login", json={"username": "analyst", "password": "Analyst-123"}).status_code == 401
    login(client, "analyst", "Analyst-456")

    client.post("/api/auth/logout")
    login(client)
    users = client.get("/api/auth/users").json()["items"]
    assert any(user["username"] == "analyst" for user in users)
    disabled = client.post("/api/auth/users/analyst/disable?disabled=true")
    assert disabled.status_code == 200
    assert disabled.json()["disabled"] is True

    client.post("/api/auth/logout")
    assert client.post("/api/auth/login", json={"username": "analyst", "password": "Analyst-456"}).status_code == 401


def test_compute_jobs_are_isolated_by_owner(client, tmp_path, monkeypatch):
    compute_dir = data.COMPUTE_DIR
    own_job = compute_dir / "J20260101T000000Z-owner001"
    own_job.mkdir()
    (own_job / "job.json").write_text(json.dumps({
        "id": own_job.name, "status": "complete", "owner": "tester", "query": "owned",
    }), encoding="utf-8")
    legacy_job = compute_dir / "J20260101T000001Z-legacy01"
    legacy_job.mkdir()
    (legacy_job / "job.json").write_text(json.dumps({
        "id": legacy_job.name, "status": "complete", "owner": None, "query": "legacy",
    }), encoding="utf-8")

    trajectory = tmp_path / "trajectory.pdb"
    trajectory.write_text("ATOM\nEND\n", encoding="utf-8")
    monkeypatch.setattr(compute, "trajectory_pdb", lambda job_id, artifact: trajectory)

    login(client)
    admin_ids = {job["id"] for job in client.get("/api/v2/compute/jobs").json()["items"]}
    assert {own_job.name, legacy_job.name} <= admin_ids
    assert client.get(f"/api/v3/structure/trajectory/{own_job.name}/traj.xtc").status_code == 200

    client.post("/api/auth/logout")
    client.post("/api/auth/login", json={"username": "tester", "password": "testpass123"})
    client.post(
        "/api/auth/sms-code",
        json={"phone": "+8613800138001"},
    )
    code = sms_code(tmp_path, "+8613800138001")
    registered = client.post(
        "/api/auth/register",
        json={"username": "viewer", "password": "Viewer-123", "phone": "+8613800138001", "code": code},
    )
    assert registered.status_code == 200, registered.text

    visible = client.get("/api/v2/compute/jobs").json()["items"]
    assert visible == []
    assert client.get(f"/api/v2/compute/jobs/{own_job.name}").status_code == 404
    assert client.get(f"/api/v2/compute/jobs/{legacy_job.name}").status_code == 404
    assert client.get(f"/api/v3/structure/trajectory/{own_job.name}/traj.xtc").status_code == 404


def test_simulation_archive_is_idempotent_and_queues_training(tmp_path):
    simulator = tmp_path / "simulations"
    trainer = tmp_path / "training"
    compute_dir = tmp_path / "compute"
    job_dir = compute_dir / "J20260101T000000Z-sim0001"
    job_dir.mkdir(parents=True)
    (job_dir / "result.pdb").write_text("ATOM\n", encoding="utf-8")
    (job_dir / "package.zip").write_text("large", encoding="utf-8")
    job = {
        "id": job_dir.name,
        "status": "complete",
        "owner": "tester",
        "created_utc": "2026-01-01T00:00:00+00:00",
        "target": {"ligand": "quercetin"},
        "result": {"docking": {"best_affinity": -8.2}},
    }
    old_compute = data.COMPUTE_DIR
    old_runtime = data.RUNTIME_DIR
    old_sim = simulations.SIM_DIR
    old_train = simulations.TRAIN_DIR
    try:
        data.COMPUTE_DIR = compute_dir
        data.RUNTIME_DIR = tmp_path / "runtime"
        simulations.SIM_DIR = simulator
        simulations.TRAIN_DIR = trainer
        first = simulations.archive_job(job)
        second = simulations.archive_job(job)
        assert simulations.list_archives(owner="someone-else") == []
        assert simulations.list_archives(owner="tester")
        assert simulations.training_iterations(owner="someone-else") == []
        assert simulations.training_iterations(owner="tester")[0]["status"] == "queued_for_review"
    finally:
        data.COMPUTE_DIR = old_compute
        data.RUNTIME_DIR = old_runtime
        simulations.SIM_DIR = old_sim
        simulations.TRAIN_DIR = old_train

    assert first and second
    assert first["archive_dir"] == second["archive_dir"]
    archive_dir = Path(first["archive_dir"])
    assert (archive_dir / "archive.json").exists()
    assert (archive_dir / "result.pdb").exists()
    assert not (archive_dir / "package.zip").exists()
    assert first["training_status"] == "queued_for_review"
    records = [json.loads(line) for line in (trainer / "iterations.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(records) == 1
    assert records[0]["status"] == "queued_for_review"
    assert "不是实验标签" in records[0]["reason"]


def test_approved_rag_review_becomes_candidate_not_training_label(tmp_path, monkeypatch):
    monkeypatch.setattr(knowledge_candidates, "CANDIDATE_DIR", tmp_path / "candidates")
    record = {
        "id": "R20260101T000000Z-deadbeef",
        "question": "What protects phycocyanin at pH 4?",
        "answer": "Evidence is limited; verify primary sources.",
        "quality": {"label": "weak", "score": 0.3},
        "verification": {"status": "unverified"},
        "warnings": ["insufficient evidence"],
        "evidence": [{"title": "A paper", "doi": "10.1/example", "url": "https://example.org"}],
    }
    candidate = knowledge_candidates.capture_review(record, "analyst", "approve", "checked")
    assert candidate["status"] == "approved_for_retrieval_review"
    assert candidate["training_use"] == "not_training_data"
    assert Path(candidate["saved_to"]).exists()
    text = Path(candidate["saved_to"]).read_text(encoding="utf-8")
    assert "不是同行评审" in text
    assert "10.1/example" in text
    assert knowledge_candidates.list_candidates()[0]["run_id"] == record["id"]
    with pytest.raises(ValueError):
        knowledge_candidates.capture_review(record, "analyst", "reject", "no")
