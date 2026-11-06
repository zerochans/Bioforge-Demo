from __future__ import annotations

import json
import re
import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import auth, data

SIM_DIR = data.RUNTIME_DIR / "模拟"
TRAIN_DIR = data.RUNTIME_DIR / "训练"
_LOCK = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_name(value: str, fallback: str = "simulation") -> str:
    text = re.sub(r"[^\w.\-\u4e00-\u9fff]+", "_", str(value or "")).strip("._-")
    return (text or fallback)[:80]


def _molecule(job: dict[str, Any]) -> str:
    target = job.get("target") or job.get("haddock_target") or {}
    candidates = [
        target.get("ligand"), target.get("partner"), target.get("pdb_id"),
        job.get("query"), job.get("id"),
    ]
    for value in candidates:
        if value:
            return _safe_name(str(value))
    return "simulation"


def _owner(job: dict[str, Any]) -> str:
    return str(job.get("owner") or auth.ensure_account()["username"])


def _job_dir(job_id: str) -> Path:
    return data.COMPUTE_DIR / job_id


def _archive_path(job: dict[str, Any]) -> Path:
    stamp = str(job.get("created_utc") or _now()).replace("-", "").replace(":", "").replace("+00:00", "Z")
    stamp = re.sub(r"[^0-9TZ]", "", stamp)[:16] or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    return SIM_DIR / f"{stamp}_{_molecule(job)}_{_safe_name(job.get('id'), 'job')[-8:]}"


def _training_features(job: dict[str, Any]) -> dict[str, Any]:
    result = job.get("result") or {}
    haddock = result.get("haddock") or (result if result.get("engine") == "haddock" else {})
    return {
        "vina_best_affinity_kcal_mol": (result.get("docking") or {}).get("best_affinity"),
        "md_time_ps": (result.get("gromacs") or {}).get("time_ps"),
        "em_potential_kj_mol": (result.get("gromacs") or {}).get("em_potential_kj_mol"),
        "cp2k_energy_hartree": (result.get("cp2k") or {}).get("energy_hartree"),
        "haddock_score_au": haddock.get("score"),
        "status": job.get("status"),
    }


def _append_training(job: dict[str, Any], archive: Path) -> dict[str, Any]:
    TRAIN_DIR.mkdir(parents=True, exist_ok=True)
    log_path = TRAIN_DIR / "iterations.jsonl"
    with _LOCK:
        existing = 0
        if log_path.exists():
            try:
                existing = sum(1 for line in log_path.read_text(encoding="utf-8", errors="ignore").splitlines() if line.strip())
            except OSError:
                existing = 0
        record = {
            "iteration": existing + 1,
            "ts": _now(),
            "job_id": job.get("id"),
            "owner": _owner(job),
            "simulation_dir": str(archive),
            "features": _training_features(job),
            "status": "queued_for_review",
            "reason": "模拟结果不是实验标签；已归档并排队，需实测反馈后才能用于监督训练/微调。",
        }
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        user_root = data.RUNTIME_DIR / "users" / auth.user_slug(_owner(job)) / "training"
        user_root.mkdir(parents=True, exist_ok=True)
        with (user_root / "iterations.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def archive_job(job: dict[str, Any]) -> dict[str, Any] | None:
    if job.get("status") != "complete":
        return None
    job_id = str(job.get("id") or "")
    if not job_id:
        return None
    source = _job_dir(job_id)
    if not source.exists():
        return None
    target = _archive_path(job)
    metadata_path = target / "archive.json"
    if metadata_path.exists():
        try:
            return json.loads(metadata_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    SIM_DIR.mkdir(parents=True, exist_ok=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target = target.with_name(target.name + "_" + re.sub(r"[^A-Za-z0-9]", "", job_id)[-4:])
    if target.exists():
        return None
    shutil.copytree(source, target, ignore=shutil.ignore_patterns("package.zip", "*.tmp"))
    training = _append_training(job, target)
    metadata = {
        "job_id": job_id,
        "owner": _owner(job),
        "created_utc": job.get("created_utc"),
        "archived_utc": _now(),
        "molecule": _molecule(job),
        "query": job.get("query"),
        "engine": job.get("engine") or (job.get("result") or {}).get("engine"),
        "status": job.get("status"),
        "source_dir": str(source),
        "archive_dir": str(target),
        "training_iteration": training.get("iteration"),
        "training_status": training.get("status"),
        "training_log": str(TRAIN_DIR / "iterations.jsonl"),
        "note": "模拟结果原样归档；训练队列不会把模拟值当作实验真值。",
    }
    (target / "archive.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return metadata


def sync_completed(limit: int = 500) -> dict[str, Any]:
    created = []
    skipped = 0
    if not data.COMPUTE_DIR.exists():
        return {"archived": [], "skipped": 0}
    paths = sorted(data.COMPUTE_DIR.glob("*/job.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:max(1, min(2000, limit))]
    for path in paths:
        try:
            job = json.loads(path.read_text(encoding="utf-8"))
            result = archive_job(job)
        except Exception:
            result = None
        if result:
            created.append(result)
        else:
            skipped += 1
    return {"archived": created, "skipped": skipped, "root": str(SIM_DIR)}


def list_archives(limit: int = 200, owner: str | None = None) -> list[dict[str, Any]]:
    if not SIM_DIR.exists():
        return []
    items = []
    for meta in sorted(SIM_DIR.glob("*/archive.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            item = json.loads(meta.read_text(encoding="utf-8"))
        except Exception:
            continue
        if owner and item.get("owner") != owner:
            continue
        items.append(item)
        if len(items) >= max(1, min(1000, limit)):
            break
    return items


def training_iterations(limit: int = 200, owner: str | None = None) -> list[dict[str, Any]]:
    path = TRAIN_DIR / "iterations.jsonl"
    if not path.exists():
        return []
    items = []
    for line in reversed(path.read_text(encoding="utf-8", errors="ignore").splitlines()):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if owner and item.get("owner") != owner:
            continue
        items.append(item)
        if len(items) >= max(1, min(500, limit)):
            break
    return items
