from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

from . import query_text

DB_PATH = Path(os.environ.get(
    "BIOFORGE_LITERATURE_DB",
    "/data/bioforge-literature/bioforge_literature.db",
))

# stats() scans millions of graph edges; cache it so page loads stay instant.
_STATS_CACHE: dict[str, Any] = {"at": 0.0, "data": None}
_STATS_TTL = 300.0
_STATS_FILE = Path(__file__).resolve().parents[1] / "runtime" / "literature_stats.json"
_STATS_FILE_TTL = 7 * 24 * 3600.0


def _db_mtime() -> float:
    try:
        return DB_PATH.stat().st_mtime
    except OSError:
        return 0.0


def _read_stats_file() -> dict[str, Any] | None:
    try:
        payload = json.loads(_STATS_FILE.read_text(encoding="utf-8"))
        if time.time() - float(payload.get("at", 0)) > _STATS_FILE_TTL:
            return None
        if float(payload.get("db_mtime", -1)) != _db_mtime():
            return None
        data = payload.get("data")
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def _write_stats_file(data: dict[str, Any]) -> None:
    try:
        _STATS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = _STATS_FILE.with_suffix(".tmp")
        tmp.write_text(
            json.dumps({"at": time.time(), "db_mtime": _db_mtime(), "data": data}, ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(tmp, _STATS_FILE)
    except OSError:
        pass


def _connect() -> sqlite3.Connection | None:
    if not DB_PATH.exists():
        return None
    try:
        conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=5)
        conn.row_factory = sqlite3.Row
        return conn
    except sqlite3.Error:
        return None


def stats(force: bool = False) -> dict[str, Any]:
    now = time.time()
    cached = _STATS_CACHE.get("data")
    if not force and cached is not None and now - _STATS_CACHE.get("at", 0.0) < _STATS_TTL:
        return cached
    if not force:
        file_cached = _read_stats_file()
        if file_cached is not None:
            _STATS_CACHE.update(at=now, data=file_cached)
            return file_cached
    conn = _connect()
    if conn is None:
        result = {"available": False, "papers": 0, "notice": "本地文献库尚未建立。"}
        _STATS_CACHE.update(at=time.time(), data=result)
        return result
    try:
        one = lambda sql: conn.execute(sql).fetchone()[0]
        concepts = conn.execute("""
            SELECT en.label, COUNT(*) AS n
            FROM edges e JOIN entities en ON en.id = e.dst
            WHERE e.predicate = 'mentions'
            GROUP BY e.dst ORDER BY n DESC LIMIT 8
        """).fetchall()
        result = {
            "available": True,
            "papers": one("SELECT COUNT(*) FROM papers"),
            "open_access": one("SELECT COUNT(*) FROM papers WHERE is_oa = 1"),
            "with_fulltext": one("SELECT COUNT(*) FROM papers WHERE fulltext_path IS NOT NULL"),
            "chunks": one("SELECT COUNT(*) FROM chunks"),
            "entities": one("SELECT COUNT(*) FROM entities"),
            "edges": one("SELECT COUNT(*) FROM edges"),
            "top_concepts": [{"concept": row[0], "papers": row[1]} for row in concepts],
            "notice": "Europe PMC OA 元数据与本地 BM25 索引；不是系统综述。",
        }
        _STATS_CACHE.update(at=time.time(), data=result)
        _write_stats_file(result)
        return result
    except sqlite3.Error as exc:
        result = {"available": False, "papers": 0, "notice": f"文献库读取失败：{exc}"}
        _STATS_CACHE.update(at=time.time(), data=result)
        _write_stats_file(result)
        return result
    finally:
        conn.close()


def _terms(query: str) -> list[str]:
    return query_text.terms(query)


def search(query: str, limit: int = 8) -> list[dict[str, Any]]:
    expansion = query_text.expand_query(query)
    terms = query_text.terms(query)
    if not terms:
        return []
    conn = _connect()
    if conn is None:
        return []
    fts_query = " OR ".join(f'"{word}"' for word in terms)
    try:
        rows = conn.execute("""
            SELECT p.id, p.title, p.year, p.doi, p.pmcid, p.license, p.category,
                   p.tags, p.mesh, p.keywords, p.chemicals, p.abstract,
                   bm25(chunks_fts) AS bm25_rank,
                   snippet(chunks_fts, 0, '<mark>', '</mark>', '…', 20) AS snippet
            FROM chunks_fts
            JOIN chunks c ON c.rowid = chunks_fts.rowid
            JOIN papers p ON p.id = c.paper_id
            WHERE chunks_fts MATCH ?
            ORDER BY bm25(chunks_fts)
            LIMIT ?
        """, (fts_query, max(1, min(60, int(limit) * 3)))).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    results = []
    for row in rows:
        item = dict(row)
        for key in ("tags", "mesh", "keywords", "chemicals"):
            raw = item.pop(key, "[]")
            try:
                item[key] = json.loads(raw or "[]")
            except ValueError:
                item[key] = []
        abstract = item.pop("abstract", "") or ""
        bm25_rank = float(item.pop("bm25_rank", 0) or 0)
        item["abstract"] = abstract[:420]
        score, matched = query_text.relevance(query, f"{item.get('title', '')} {abstract} {item.get('snippet', '')}")
        item["relevance"] = score
        item["strength"] = query_text.strength(score)
        item["match_terms"] = matched
        item["bm25"] = round(bm25_rank, 4)
        item["query_expanded"] = expansion["expanded"]
        item["url"] = (
            f"https://europepmc.org/article/PMC/{item['pmcid']}" if item.get("pmcid")
            else f"https://doi.org/{item['doi']}" if item.get("doi")
            else "https://europepmc.org/"
        )
        results.append(item)
    results.sort(key=lambda item: (item.get("relevance", 0), -float(item.get("bm25", 0))), reverse=True)
    return results[:max(1, min(30, int(limit)))]


def topic_map() -> dict[str, Any]:
    return {
        "version": "3.2",
        "rule": "title + abstract 关键词映射；MeSH/作者关键词作为附加标签。",
        "topics": {
            "docking": ["docking", "ligand binding", "binding affinity", "virtual screening"],
            "molecular-dynamics": ["molecular dynamics", "md simulation", "gromacs", "force field"],
            "protein-structure": ["protein structure", "alphafold", "crystal structure", "homology model"],
            "formulation": ["formulation", "encapsulation", "delivery system", "emulsion", "hydrogel"],
            "food-protein": ["food protein", "whey", "lactoglobulin", "casein", "soy protein", "gelatin"],
            "bioactive": ["quercetin", "curcumin", "polyphenol", "flavonoid", "bioactive peptide"],
            "maillard": ["maillard", "glycation", "browning", "advanced glycation"],
            "analytics": ["spectroscopy", "mass spectrometry", "chromatography", "nmr", "ftir"],
            "machine-learning": ["machine learning", "deep learning", "neural network", "random forest"],
            "knowledge-graph": ["knowledge graph", "ontology", "semantic web", "text mining"],
            "safety": ["toxicity", "allergen", "food safety", "risk assessment"],
        },
    }
