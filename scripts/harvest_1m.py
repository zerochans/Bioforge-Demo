#!/usr/bin/env python3
"""Resumable Europe PMC open-access harvester.

The original pipeline restarts every query from the first page and only keeps
20 pages per query. This driver keeps a cursorMark on disk so a long harvest
towards one million records survives restarts, timeouts and reboots.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from literature_pipeline import EPMC, USER_AGENT, Store  # noqa: E402


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_state(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except Exception:
        return {}


def save_state(path: Path, state: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2))
    tmp.replace(path)


def paper_count(conn) -> int:
    return conn.execute("SELECT count(*) FROM papers").fetchone()[0]


def fetch_page(client: httpx.Client, query: str, cursor: str, page_size: int) -> dict:
    params = {
        "query": query,
        "format": "json",
        "resultType": "core",
        "pageSize": str(page_size),
        "cursorMark": cursor,
    }
    last: Exception | None = None
    for attempt in range(1, 11):
        try:
            response = client.get(EPMC, params=params)
            if response.status_code == 429:
                wait = min(180, 15 * attempt)
                print(f"[retry] 429 rate limited, sleeping {wait}s", flush=True)
                time.sleep(wait)
                continue
            response.raise_for_status()
            return response.json()
        except Exception as exc:  # noqa: BLE001 - network errors are expected
            last = exc
            wait = min(120, 5 * attempt)
            print(f"[retry] attempt={attempt} {type(exc).__name__}: {exc} (sleep {wait}s)", flush=True)
            time.sleep(wait)
    raise RuntimeError(f"Europe PMC unavailable after retries: {last}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=os.environ.get("BIOFORGE_LITERATURE_ROOT", "/data/bioforge-literature"))
    parser.add_argument("--target", type=int, default=1_012_046)
    parser.add_argument("--query", default="OPEN_ACCESS:Y")
    parser.add_argument("--page-size", type=int, default=1000)
    parser.add_argument("--delay", type=float, default=0.5)
    parser.add_argument("--max-pages", type=int, default=0, help="stop after N pages (0 = until target)")
    args = parser.parse_args()

    root = Path(args.root)
    store = Store(root)
    state_path = root / "harvest_state.json"
    state = load_state(state_path)
    cursor = state.get("cursor") or "*"
    pages = int(state.get("pages") or 0)
    run_pages = 0
    started = state.get("started_at") or now()
    seen_total = int(state.get("seen_total") or 0)

    print(f"[start] root={root} target={args.target} cursor={cursor[:24]} pages={pages} papers={paper_count(store.conn)}", flush=True)
    with httpx.Client(timeout=180, trust_env=False, headers={"User-Agent": USER_AGENT}) as client:
        while True:
            count = paper_count(store.conn)
            if count >= args.target:
                print(f"[done] target reached: {count} papers", flush=True)
                break
            payload = fetch_page(client, args.query, cursor, args.page_size)
            records = (payload.get("resultList") or {}).get("result") or []
            if not records:
                print("[done] Europe PMC returned no more records", flush=True)
                break
            before = count
            for record in records:
                store.add_paper(record)
            store.commit()
            pages += 1
            run_pages += 1
            seen_total += len(records)
            next_cursor = payload.get("nextCursorMark") or cursor
            count = paper_count(store.conn)
            state.update(
                {
                    "cursor": next_cursor,
                    "pages": pages,
                    "seen_total": seen_total,
                    "query": args.query,
                    "started_at": started,
                    "updated_at": now(),
                    "papers": count,
                }
            )
            save_state(state_path, state)
            print(
                f"[page] {pages} fetched={len(records)} new={count - before} "
                f"papers={count}/{args.target} cursor={next_cursor[:24]}",
                flush=True,
            )
            if next_cursor == cursor:
                print("[done] cursor stopped advancing", flush=True)
                break
            cursor = next_cursor
            time.sleep(args.delay)
            if args.max_pages and run_pages >= args.max_pages:
                print(f"[stop] max pages reached: {run_pages}", flush=True)
                break
    print(json.dumps({"papers": paper_count(store.conn), "pages": pages, "seen": seen_total}, ensure_ascii=False))
    store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
