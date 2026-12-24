from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import data

_TRAIN_DIR = data.RUNTIME_DIR / "training"
_LOCK = threading.Lock()

GATES_PATH = _TRAIN_DIR / "design_gates.jsonl"
DESIGNS_PATH = _TRAIN_DIR / "design_results.jsonl"
QA_PATH = _TRAIN_DIR / "qa_turns.jsonl"
FEEDBACK_PATH = _TRAIN_DIR / "feedback.jsonl"


def _ensure() -> None:
    _TRAIN_DIR.mkdir(parents=True, exist_ok=True)
    for path in (GATES_PATH, DESIGNS_PATH, QA_PATH, FEEDBACK_PATH):
        if not path.exists():
            path.write_text("", encoding="utf-8")


def _append(path: Path, record: dict[str, Any]) -> None:
    _ensure()
    record["recorded_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with _LOCK:
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")


def record_gate(gate_report: dict[str, Any], username: str = "") -> None:
    """记录设计前置判断报告"""
    _append(GATES_PATH, {
        "type": "design_gate",
        "gate_id": gate_report.get("gate_id"),
        "query": gate_report.get("query"),
        "decision": gate_report.get("decision"),
        "domain": gate_report.get("domain"),
        "confidence": gate_report.get("confidence"),
        "support_score": gate_report.get("data_match", {}).get("support_score"),
        "counts": gate_report.get("data_match", {}).get("counts"),
        "questions": gate_report.get("questions"),
        "username": username,
    })


def record_design(gate_report: dict[str, Any], design_result: dict[str, Any], username: str = "") -> None:
    """记录生成的设计方案"""
    _append(DESIGNS_PATH, {
        "type": "design_result",
        "gate_id": gate_report.get("gate_id"),
        "design_id": design_result.get("design_id"),
        "query": gate_report.get("query"),
        "mode": design_result.get("mode"),
        "system_id": design_result.get("brief", {}).get("system_id"),
        "candidates_count": len(design_result.get("portfolio", [])) if isinstance(design_result.get("portfolio"), list) else 0,
        "username": username,
    })


def record_qa(question: str, answer: str, username: str = "", run_id: str | None = None, external: bool = False) -> None:
    """记录问答轮次"""
    _append(QA_PATH, {
        "type": "qa_turn",
        "question": question,
        "answer": answer[:500] if len(answer) > 500 else answer,
        "run_id": run_id,
        "external": external,
        "username": username,
    })


def record_feedback(gate_id: str, verdict: str, username: str = "", query: str = "", note: str = "") -> None:
    """记录用户对生成方案的反馈"""
    _append(FEEDBACK_PATH, {
        "type": "feedback",
        "gate_id": gate_id,
        "verdict": verdict,
        "query": query,
        "note": note,
        "username": username,
    })


def summary(days: int = 30) -> dict[str, Any]:
    """汇总最近 N 天的训练语料统计"""
    _ensure()
    cutoff = int((datetime.now(timezone.utc).timestamp()) - days * 86400)
    stats = {
        "gates": 0,
        "designs": 0,
        "qa_turns": 0,
        "feedback": 0,
        "decisions": {},
        "domains": {},
        "top_queries": [],
        "feedback_verdicts": {},
    }
    queries = {}

    def parse_ts(line: dict[str, Any]) -> int:
        try:
            return int(datetime.fromisoformat(line.get("recorded_utc", "").replace("Z", "+00:00")).timestamp())
        except Exception:
            return 0

    for path, key in [(GATES_PATH, "gates"), (DESIGNS_PATH, "designs"), (QA_PATH, "qa_turns"), (FEEDBACK_PATH, "feedback")]:
        if not path.exists():
            continue
        with path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except Exception:
                    continue
                if parse_ts(record) < cutoff:
                    continue
                stats[key] += 1
                if key == "gates":
                    dec = record.get("decision")
                    if dec:
                        stats["decisions"][dec] = stats["decisions"].get(dec, 0) + 1
                    dom = record.get("domain")
                    if dom:
                        stats["domains"][dom] = stats["domains"].get(dom, 0) + 1
                    q = record.get("query", "")
                    if q:
                        queries[q] = queries.get(q, 0) + 1
                elif key == "feedback":
                    v = record.get("verdict")
                    if v:
                        stats["feedback_verdicts"][v] = stats["feedback_verdicts"].get(v, 0) + 1

    stats["top_queries"] = sorted(queries.items(), key=lambda x: -x[1])[:10]
    stats["available"] = True
    stats["days"] = days
    return stats


def export_rows(kind: str, limit: int = 500) -> list[dict[str, Any]]:
    """导出指定类型的训练记录"""
    _ensure()
    path_map = {
        "gates": GATES_PATH,
        "designs": DESIGNS_PATH,
        "qa": QA_PATH,
        "feedback": FEEDBACK_PATH,
    }
    path = path_map.get(kind)
    if not path or not path.exists():
        raise KeyError(f"unknown kind: {kind}")
    rows = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except Exception:
                pass
            if len(rows) >= limit:
                break
    return rows