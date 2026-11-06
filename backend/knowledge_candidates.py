from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import data

CANDIDATE_DIR = data.RUNTIME_DIR / "knowledge_candidates"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe(value: Any, limit: int = 4000) -> str:
    return str(value or "").replace("\x00", "").strip()[:limit]


def _filename(run_id: str) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", run_id)[:80] or "rag-run"
    return f"{stamp}-{safe}.md"


def capture_review(record: dict[str, Any], reviewer: str, action: str, note: str = "") -> dict[str, Any]:
    if action != "approve":
        raise ValueError("only approved runs become knowledge candidates")
    run_id = _safe(record.get("id"), 120)
    if not run_id:
        raise ValueError("run id is required")
    root = CANDIDATE_DIR.resolve()
    root.mkdir(parents=True, exist_ok=True)
    filename = _filename(run_id)
    path = (root / filename).resolve()
    if root not in path.parents:
        raise ValueError("candidate path escapes knowledge directory")
    citations = []
    for item in (record.get("evidence") or [])[:24]:
        citations.append({
            "title": _safe(item.get("title"), 300),
            "year": item.get("year"),
            "doi": _safe(item.get("doi"), 160),
            "pmcid": _safe(item.get("pmcid"), 60),
            "url": _safe(item.get("url"), 500),
            "provenance": _safe(item.get("provenance"), 80),
        })
    candidate = {
        "run_id": run_id,
        "created_at": _now(),
        "reviewer": _safe(reviewer, 120) or "local-human-reviewer",
        "review_note": _safe(note, 2000),
        "question": _safe(record.get("question"), 2000),
        "answer": _safe(record.get("answer"), 12000),
        "quality": record.get("quality") or {},
        "verification": record.get("verification") or {},
        "citations": citations,
        "warnings": list(record.get("warnings") or [])[:20],
        "status": "approved_for_retrieval_review",
        "training_use": "not_training_data",
        "note": "人工审核仅表示可进入检索复核队列；不是同行评审、监管批准，也不是监督学习标签。",
    }
    lines = [
        f"# RAG 审核候选 · {run_id}",
        "",
        f"- 问题：{candidate['question']}",
        f"- 审核人：{candidate['reviewer']}",
        f"- 审核时间：{candidate['created_at']}",
        f"- 状态：{candidate['status']}",
        f"- 用途：{candidate['training_use']}",
        f"- 边界：{candidate['note']}",
        "",
        "## 回答",
        "",
        candidate["answer"] or "（空）",
        "",
        "## 证据",
        "",
    ]
    for index, item in enumerate(citations, start=1):
        title = item.get("title") or "Untitled"
        suffix = f" DOI: {item['doi']}" if item.get("doi") else ""
        url = f" {item['url']}" if item.get("url") else ""
        lines.append(f"{index}. {title}{suffix}{url}")
    if candidate["warnings"]:
        lines.extend(["", "## 警告", ""] + [f"- {item}" for item in candidate["warnings"]])
    lines.extend(["", "## 审核备注", "", candidate["review_note"] or "—", ""])
    path.write_text("\n".join(lines), encoding="utf-8")
    candidate["saved_to"] = str(path)
    log = root / "index.jsonl"
    with log.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(candidate, ensure_ascii=False) + "\n")
    return candidate


def list_candidates(limit: int = 100) -> list[dict[str, Any]]:
    path = CANDIDATE_DIR / "index.jsonl"
    if not path.exists():
        return []
    items = []
    for line in reversed(path.read_text(encoding="utf-8", errors="ignore").splitlines()):
        if not line.strip():
            continue
        try:
            items.append(json.loads(line))
        except json.JSONDecodeError:
            continue
        if len(items) >= max(1, min(500, limit)):
            break
    return items
