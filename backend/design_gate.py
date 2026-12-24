from __future__ import annotations

import json
import re
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import data, food, literature, query_text

_GATE_DIR = data.RUNTIME_DIR / "design_gates"
_LOCK = threading.Lock()

# 领域关键词词表
FOOD_EXTRA = (
    "食品", "食物", "膳食", "营养", "配方", "饮料", "饮品", "乳饮", "酸奶", "奶酪", "面包", "蛋糕",
    "饼干", "香肠", "火腿", "肉饼", "植物肉", "素肉", "果冻", "软糖", "巧克力", "冰淇淋", "雪糕",
    "果汁", "果酱", "番茄酱", "辣椒酱", "沙拉酱", "蛋黄酱", "泡菜", "酸菜", "谷物棒", "能量棒",
    "蛋白棒", "零食", "薯片", "膨化", "可食膜", "涂层", "固体饮料", "冲剂", "粉剂", "益生菌",
    "乳清蛋白", "大豆蛋白", "豌豆蛋白", "酪蛋白", "明胶", "果胶", "卡拉胶", "黄原胶", "海藻酸钠",
    "food", "beverage", "drink", "yogurt", "yoghurt", "milk", "bread", "cake", "cookie", "sausage",
    "ham", "patty", "burger", "plant-based", "gummy", "candy", "chocolate", "ice cream", "juice",
    "jam", "ketchup", "sauce", "mayonnaise", "mayo", "kimchi", "sauerkraut", "cereal bar",
    "protein bar", "snack", "chip", "extruded", "edible film", "coating", "powder drink",
    "probiotic", "whey", "casein", "gelatin", "pectin", "carrageenan", "xanthan", "alginate",
)
FOOD_GENERIC = ("食品", "食物", "配方", "产品", "饮料", "吃的", "喝的", "formulation", "food product", "product")
BIO_STRONG = (
    "荧光蛋白", "绿色荧光蛋白", "gfp", "egfp", "sfgfp", "mneongreen", "酶", "enzyme", "抗体",
    "antibody", "受体", "receptor", "配体", "ligand", "基因", "gene", "dna", "rna", "细胞", "cell",
    "菌株", "strain", "微生物", "microbe", "蛋白设计", "protein design", "定向进化",
    "directed evolution", "突变", "mutation", "表达", "expression", "纯化", "purification",
    "对接", "docking", "分子动力学", "molecular dynamics", "抑制剂", "inhibitor", "激动剂",
    "agonist", "靶点", "target", "多肽", "peptide", "蛋白结构", "protein structure",
    "热稳定性", "thermostability", "荧光", "fluorescence", "结合亲和力", "binding affinity",
)
BIO_GENERIC = ("蛋白", "蛋白质", "protein", "肽")
OFF_DOMAIN = (
    "汽车", "车辆", "发动机", "轮胎", "刹车", "手机", "电脑", "笔记本", "服务器", "芯片", "电池",
    "股票", "基金", "投资", "房价", "房地产", "天气", "气候", "游戏", "电影", "音乐", "旅游",
    "航班", "建筑", "桥梁", "火箭", "卫星", "太阳能", "算法", "编程", "代码", "数学题", "作业",
    "翻译", "简历", "法律", "合同", "汽车设计", "机械设计", "建筑设计", "电路", "半导体",
    "car", "vehicle", "engine", "tire", "phone", "laptop", "server", "chip", "battery", "stock",
    "fund", "investment", "weather", "game", "movie", "music", "travel", "flight", "building",
    "bridge", "rocket", "satellite", "solar", "algorithm", "programming", "code", "homework",
    "translation", "resume", "legal", "contract", "mechanical design", "architecture",
)
CLINICAL = ("诊断", "治疗", "用药", "处方", "病人", "患者", "临床试验", "疾病", "diagnosis", "treatment", "prescription", "patient", "clinical trial")
DESIGN_INTENT = ("设计", "开发", "优化", "改良", "筛选", "推荐", "配方", "做一个", "做一款", "design", "develop", "optimize", "screen", "formulate")
VAGUE = ("更好", "最好", "厉害", "高端", "万能", "随便", "看着办", "better", "best", "premium", "whatever")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _lower(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())[:6000]


def _hits(text: str, words: tuple[str, ...] | list[str]) -> list[str]:
    found: list[str] = []
    for word in words:
        word = str(word)
        if word and word.lower() in text and word not in found:
            found.append(word)
    return sorted(found, key=len, reverse=True)


def _ingredient_hits(text: str, limit: int = 8) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    for item in data.ingredients():
        names = [str(item.get("id") or ""), str(item.get("name") or ""), str(item.get("cn_name") or "")]
        matched = next((name for name in names if len(name) >= 2 and name.lower() in text), None)
        if matched:
            hits.append({
                "id": item.get("id"),
                "name": item.get("cn_name") or item.get("name"),
                "category": item.get("category"),
                "matched": matched,
                "source": "curated_ingredients",
            })
        if len(hits) >= limit:
            break
    return hits


def _protein_hits(text: str, limit: int = 6) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    tokens = [token for token in re.findall(r"[a-z0-9][a-z0-9_-]{2,}", text) if token not in {"design", "protein", "the", "and", "with"}]
    for item in data.proteins():
        names = [str(item.get("id") or ""), str(item.get("name") or ""), str(item.get("cn_name") or "")]
        matched = next((name for name in names if len(name) >= 2 and name.lower() in text), None)
        if not matched:
            matched = next((token for token in tokens if any(token in name.lower() for name in names if len(name) >= 3)), None)
        if not matched and "荧光蛋白" in text and "fluorescent_protein" in (item.get("type") or ""):
            matched = "荧光蛋白"
        if matched:
            hits.append({"id": item.get("id"), "name": item.get("cn_name") or item.get("name"), "matched": matched, "source": "curated_proteins"})
        if len(hits) >= limit:
            break
    return hits


def _compound_hits(text: str, limit: int = 6) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    for item in data.compounds():
        names = [str(item.get("id") or ""), str(item.get("name") or ""), str(item.get("cn_name") or "")]
        matched = next((name for name in names if len(name) >= 2 and name.lower() in text), None)
        if matched:
            hits.append({"id": item.get("id"), "name": item.get("cn_name") or item.get("name"), "matched": matched, "source": "curated_compounds"})
        if len(hits) >= limit:
            break
    return hits


def _system_hits(category_hits: list[str]) -> list[dict[str, Any]]:
    output = []
    for system_id in category_hits:
        system = data.get_food_system(system_id)
        output.append({"id": system_id, "name": system.get("cn_name") or system.get("name") or system_id, "source": "curated_food_system"})
    return output


def _case_hits(text: str, limit: int = 4) -> list[dict[str, Any]]:
    terms = [term.lower() for term in query_text.terms(text) if len(term) >= 3]
    hits: list[dict[str, Any]] = []
    for item in data.cases():
        blob = " ".join(str(item.get(key) or "") for key in ("title", "title_en", "query", "query_en", "expected", "expected_en")).lower()
        score = sum(1 for term in terms if term in blob)
        if score:
            hits.append({"id": item.get("id"), "title": item.get("title") or item.get("title_en"), "score": score, "source": "curated_cases"})
    hits.sort(key=lambda row: -row["score"])
    return hits[:limit]


def _constraints(text: str) -> list[dict[str, Any]]:
    constraints: list[dict[str, Any]] = []
    patterns = [
        ("pH", r"ph\s*[=:：]?\s*([0-9]+(?:\.[0-9]+)?)"),
        ("temperature_c", r"(-?[0-9]+(?:\.[0-9]+)?)\s*(?:°c|℃|摄氏度)"),
        ("protein_pct", r"(?:蛋白(?:质)?|protein)[^0-9]{0,16}([0-9]+(?:\.[0-9]+)?)\s*%"),
        ("sugar_pct", r"(?:糖|sugar)[^0-9]{0,16}([0-9]+(?:\.[0-9]+)?)\s*%"),
        ("sodium_mg", r"(?:钠|sodium)[^0-9]{0,16}([0-9]+(?:\.[0-9]+)?)\s*(?:mg|毫克)"),
        ("shelf_days", r"([0-9]+(?:\.[0-9]+)?)\s*(?:天|日|days?)"),
        ("fat_pct", r"(?:脂肪|fat)[^0-9]{0,16}([0-9]+(?:\.[0-9]+)?)\s*%"),
        ("fiber_pct", r"(?:纤维|fiber|fibre)[^0-9]{0,16}([0-9]+(?:\.[0-9]+)?)\s*%"),
    ]
    for name, pattern in patterns:
        for match in re.finditer(pattern, text, flags=re.IGNORECASE):
            value = match.group(1)
            if name == "pH" and not (0 <= float(value) <= 14):
                continue
            constraints.append({"name": name, "value": float(value), "unit": {"pH": "", "temperature_c": "°C", "protein_pct": "%", "sugar_pct": "%", "sodium_mg": "mg", "shelf_days": "day", "fat_pct": "%", "fiber_pct": "%"}[name], "text": match.group(0)})
    flags = [
        ("low_sugar", ("低糖", "减糖", "无糖", "low sugar", "sugar-free", "no sugar")),
        ("high_protein", ("高蛋白", "protein-rich", "high protein")),
        ("low_sodium", ("低钠", "减盐", "low sodium", "reduced salt")),
        ("low_fat", ("低脂", "low fat")),
        ("high_fiber", ("高纤", "fiber", "fibre")),
        ("clean_label", ("清洁标签", "无添加", "clean label", "no additives")),
        ("gluten_free", ("无麸质", "gluten-free", "gluten free")),
        ("dairy_free", ("无乳", "无奶", "dairy-free", "dairy free")),
        ("vegan", ("纯素", "植物基", "vegan", "plant-based")),
        ("cost_sensitive", ("低成本", "便宜", "成本敏感", "low cost", "cheap")),
        ("long_shelf", ("长保质期", "长货架", "long shelf", "12 months", "18 months")),
    ]
    for name, words in flags:
        if _hits(text, words):
            constraints.append({"name": name, "value": True, "unit": "", "text": " / ".join(_hits(text, words)[:3])})
    return constraints


def _top_literature(query: str, limit: int = 5) -> list[dict[str, Any]]:
    try:
        rows = literature.search(query, limit)
    except Exception:
        return []
    output = []
    for item in rows[:limit]:
        output.append({
            "id": item.get("id"),
            "title": item.get("title"),
            "year": item.get("year"),
            "doi": item.get("doi"),
            "url": item.get("url"),
            "relevance": item.get("relevance"),
            "rank_score": item.get("rank_score"),
            "evidence_count": item.get("evidence_count"),
        })
    return output


def _domain(text: str) -> dict[str, Any]:
    category_hits: list[str] = []
    for system_id, words in food.CATEGORY_WORDS.items():
        matched = _hits(text, words)
        if matched:
            category_hits.append(system_id)
    food_generic = _hits(text, FOOD_GENERIC)
    food_specific = [word for word in _hits(text, FOOD_EXTRA) if word not in food_generic]
    ingredients = _ingredient_hits(text)
    if ingredients:
        food_specific.extend(item.get("matched") for item in ingredients)
    food_specific = sorted(set(food_specific), key=len, reverse=True)
    food_concrete = bool(category_hits or ingredients or food_specific)
    bio_strong = _hits(text, BIO_STRONG)
    bio_generic = _hits(text, BIO_GENERIC)
    off = _hits(text, OFF_DOMAIN)
    if food_concrete and bio_strong:
        kind = "mixed"
    elif food_concrete or food_generic:
        kind = "food"
    elif bio_strong or bio_generic:
        kind = "biologic"
    else:
        kind = "unknown"
    return {
        "kind": kind,
        "food_specific": food_specific,
        "food_generic": food_generic,
        "food_concrete": food_concrete,
        "category_hits": category_hits,
        "bio_strong": bio_strong,
        "bio_generic": bio_generic,
        "off_domain": off,
        "clinical": _hits(text, CLINICAL),
        "design_intent": _hits(text, DESIGN_INTENT),
        "vague": _hits(text, VAGUE),
    }


def _confidence(domain: dict[str, Any], lit_count: int, curated_count: int, decision: str) -> float:
    base = 0.35
    if domain["food_specific"] or domain["bio_strong"]:
        base += 0.3
    if domain["category_hits"]:
        base += 0.12
    if lit_count:
        base += 0.12
    if curated_count:
        base += 0.08
    if domain["off_domain"] and decision == "out_of_scope":
        base += 0.25
    if decision == "needs_clarification":
        base = min(base, 0.72)
    if decision == "insufficient_data":
        base = min(base, 0.68)
    return round(max(0.2, min(0.97, base)), 2)


def _questions(domain: dict[str, Any], constraints: list[dict[str, Any]], curated: dict[str, Any], decision: str, mode: str) -> list[str]:
    questions: list[str] = []
    if decision == "out_of_scope":
        questions.append("请把问题改成食品配方或生物设计对象，例如“低钠番茄酱配方”或“耐热荧光蛋白设计”。")
        return questions
    if domain["kind"] == "mixed":
        questions.append("问题同时包含食品/生物对象和非本领域对象，请明确最终要设计哪一个。")
    if domain["kind"] == "food" and not domain["category_hits"] and not curated.get("ingredients"):
        questions.append("请说明具体食品类型或目标配料（如酸奶、面包、饮料、番茄酱）。")
    if domain["kind"] == "biologic" and not curated.get("proteins") and not curated.get("compounds"):
        questions.append("请给出目标蛋白/酶/受体名称、UniProt/PDB ID，或从已收录的荧光蛋白/食品蛋白中选择。")
    if domain["kind"] == "unknown":
        questions.append("请说明要设计的对象：食品配方（品类/配料）还是生物分子（蛋白/酶/菌株）。")
    if mode == "food" and domain["kind"] == "biologic":
        questions.append("当前选择的是食品模式，但问题更像生物设计；请确认模式或改写问题。")
    if mode == "biologic" and domain["kind"] == "food":
        questions.append("当前选择的是生物设计模式，但问题更像食品配方；请确认模式或改写问题。")
    if not constraints:
        questions.append("请至少补充一个可验证约束，例如 pH、糖/蛋白含量、钠含量、保质期、温度或成本上限。")
    if domain["vague"]:
        questions.append("“更好/高端/随便”不是可验证目标，请给出具体指标或阈值。")
    if domain["clinical"]:
        questions.append("本系统不提供诊断/治疗/处方建议；如做研究用分子设计，请说明研究目标和安全边界。")
    return questions[:5]


def _literature_signal(items: list[dict[str, Any]]) -> float:
    if not items:
        return 0.0
    best = max(float(item.get("relevance") or 0) for item in items)
    return min(1.0, max(0.35 if len(items) >= 3 else 0.2, best))


def analyze(query: str, mode: str = "auto", system_id: str | None = None, username: str = "") -> dict[str, Any]:
    text = _lower(query)
    if not text:
        report = _empty_report("请输入要设计的问题。", "needs_clarification")
        _save(report)
        return report
    domain = _domain(text)
    constraints = _constraints(text)
    ingredients = _ingredient_hits(text)
    proteins = _protein_hits(text)
    compounds = _compound_hits(text)
    systems = _system_hits(domain["category_hits"])
    cases = _case_hits(text)
    top_literature = _top_literature(query, 5)
    lit_signal = _literature_signal(top_literature)
    curated = {
        "ingredients": ingredients,
        "proteins": proteins,
        "compounds": compounds,
        "systems": systems,
        "cases": cases,
    }
    curated_count = sum(len(value) for value in curated.values())
    curated_signal = min(1.0, curated_count / 3.0)
    domain_signal = 1.0 if (domain["food_specific"] or domain["bio_strong"]) else (0.55 if domain["bio_generic"] else 0.0)
    support_score = round(min(1.0, 0.45 * lit_signal + 0.35 * curated_signal + 0.20 * domain_signal), 3)

    if domain["off_domain"] and not (domain["food_concrete"] or domain["bio_strong"]):
        decision = "out_of_scope"
        reason = f"识别到非本领域对象：{'、'.join(domain['off_domain'][:4])}；没有食品/生物设计对象。"
    elif domain["off_domain"] and (domain["food_concrete"] or domain["bio_strong"]):
        decision = "needs_clarification"
        reason = "问题混合了非本领域对象与食品/生物对象，无法判断最终设计目标。"
    elif domain["kind"] == "unknown":
        decision = "needs_clarification" if domain["food_generic"] or domain["design_intent"] else "out_of_scope"
        reason = "没有识别到食品品类/配料或蛋白/酶/菌株等生物对象。" if decision == "needs_clarification" else "问题不属于食品配方或生物设计范围。"
    elif domain["kind"] == "food" and not domain["food_concrete"] and not ingredients:
        decision = "needs_clarification"
        reason = "只识别到“食品/配方/产品”等泛化词，缺少具体品类、配料或体系。"
    elif domain["kind"] == "biologic" and not (proteins or compounds):
        decision = "needs_clarification" if domain["bio_generic"] and not domain["bio_strong"] else "insufficient_data"
        reason = "没有匹配到本地策展蛋白/小分子；不能负责任地生成具体候选。"
    elif not constraints and not domain["food_concrete"] and not proteins and not compounds:
        decision = "needs_clarification"
        reason = "缺少具体对象和可验证约束，无法形成可检验的设计任务。"
    elif domain["kind"] == "mixed" and not constraints:
        decision = "needs_clarification"
        reason = "同时包含食品和生物对象，且没有足够约束来区分设计目标。"
    else:
        decision = "accepted"
        reason = "已识别领域对象，并有本地策展规则或文献题录可作为设计起点。"

    questions = _questions(domain, constraints, curated, decision, mode)
    confidence = _confidence(domain, len(top_literature), curated_count, decision)
    allowed = decision == "accepted"

    steps = [
        {"step": "意图识别", "status": "pass" if domain["design_intent"] else "warn", "detail": f"设计意图词：{'、'.join(domain['design_intent'][:5]) or '未明确'}"},
        {"step": "领域边界", "status": "fail" if decision == "out_of_scope" else ("warn" if decision == "needs_clarification" else "pass"), "detail": reason},
        {"step": "对象拆解", "status": "pass" if (domain["food_specific"] or proteins or compounds or systems) else "warn", "detail": f"食品/生物对象：{'、'.join((domain['food_specific'] + [p['name'] for p in proteins] + [c['name'] for c in compounds])[:8]) or '未识别'}"},
        {"step": "约束提取", "status": "pass" if constraints else "warn", "detail": f"可验证约束：{'、'.join(c['name'] for c in constraints[:8]) or '未提供'}"},
        {"step": "数据匹配", "status": "pass" if (top_literature or curated_count) else "fail", "detail": f"本地文献 {len(top_literature)} 条；策展命中 {curated_count} 项；支持度 {support_score}"},
        {"step": "可否生成", "status": "pass" if allowed else "fail", "detail": "可进入候选生成，结果仍需实验验证。" if allowed else "不生成方案；先补充信息或改问范围。"},
    ]
    checks = [
        {"name": "领域", "status": "fail" if decision == "out_of_scope" else "pass", "detail": domain["kind"]},
        {"name": "数据支撑", "status": "pass" if (top_literature or curated_count) else "fail", "detail": f"文献 {len(top_literature)} / 策展 {curated_count}"},
        {"name": "约束", "status": "pass" if constraints else "warn", "detail": f"{len(constraints)} 项"},
        {"name": "范围安全", "status": "warn" if domain["clinical"] else "pass", "detail": "不提供临床诊断/治疗建议" if domain["clinical"] else "无临床越界"},
    ]
    verification_status = "pass" if allowed and not domain["clinical"] else ("warn" if allowed else "fail")

    if decision == "accepted":
        answer = (
            f"可以进入设计。系统把问题归为{'食品配方' if domain['kind'] == 'food' else '生物设计' if domain['kind'] == 'biologic' else '食品/生物交叉设计'}；"
            f"识别到对象：{'、'.join((domain['food_specific'] + [p['name'] for p in proteins] + [c['name'] for c in compounds])[:6]) or '已识别的领域对象'}；"
            f"提取约束 {len(constraints)} 项，本地文献命中 {len(top_literature)} 条，策展库命中 {curated_count} 项。"
            "下面生成的是可检验候选和验证计划，不是实验结论。"
        )
        if not top_literature:
            answer += " 具体组合没有文献题录命中，本次主要依赖本地策展规则；结果必须标注为规则推演。"
    elif decision == "needs_clarification":
        answer = f"目前还不能直接生成方案。{reason} 请先补充：{'；'.join(questions[:3]) or '具体对象和可验证约束'}。"
    elif decision == "insufficient_data":
        answer = f"属于食品/生物设计范围，但{reason} 为避免编造，本系统暂不生成具体配方或候选。"
    else:
        answer = f"不能按食品配方或生物设计处理。{reason} 强行生成会得到与问题无关的模板答案；请改成具体的食品/生物对象再试。"

    data_match = {
        "local_library": (lambda stats: {"papers": stats.get("papers"), "evidence": stats.get("evidence"), "language": stats.get("by_language")})(literature.stats()),
        "literature": {"count": len(top_literature), "top": top_literature, "signal": round(lit_signal, 3)},
        "curated": curated,
        "counts": {"literature": len(top_literature), "ingredients": len(ingredients), "proteins": len(proteins), "compounds": len(compounds), "systems": len(systems), "cases": len(cases)},
        "support_score": support_score,
        "evidence_rule": "文献题录必须可定位到 DOI/PMCID；策展规则不是实验结果。",
    }
    report = {
        "gate_id": f"dg_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}_{secrets.token_hex(4)}",
        "created_utc": _now(),
        "query": query.strip(),
        "username": username,
        "available": True,
        "decision": decision,
        "domain": domain["kind"],
        "domain_signals": domain,
        "confidence": confidence,
        "answer": answer,
        "reasoning": steps,
        "decomposition": {
            "intent": " / ".join(domain["design_intent"][:5]) or "未明确",
            "objects": (domain["food_specific"] + [p["name"] for p in proteins] + [c["name"] for c in compounds])[:10],
            "constraints": constraints,
            "missing": questions,
        },
        "data_match": data_match,
        "verification": {"status": verification_status, "checks": checks},
        "questions": questions,
        "next_action": {
            "allowed": allowed,
            "label": "继续生成方案" if allowed else "返回修改问题",
            "endpoint": "/api/v3/design/gated" if allowed else "",
            "mode": "food" if domain["kind"] == "food" else "biologic" if domain["kind"] == "biologic" else "auto",
            "system_id": (systems[0]["id"] if len(systems) == 1 else None) or system_id,
            "requires": questions,
        },
        "training": {"recorded": True, "notice": "本次判断会加入本地训练语料；不会自动把模型输出当真值。"},
        "notice": "判断基于本地策展数据与文献题录；不能替代实验、法规审核或临床判断。",
    }
    _save(report)
    return report


def _empty_report(answer: str, decision: str) -> dict[str, Any]:
    return {
        "gate_id": f"dg_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}_{secrets.token_hex(4)}",
        "created_utc": _now(),
        "query": "",
        "available": True,
        "decision": decision,
        "domain": "unknown",
        "confidence": 0.2,
        "answer": answer,
        "reasoning": [],
        "decomposition": {"intent": "", "objects": [], "constraints": [], "missing": []},
        "data_match": {"counts": {}},
        "verification": {"status": "fail", "checks": []},
        "questions": [],
        "next_action": {"allowed": False, "label": "返回修改问题", "endpoint": "", "mode": "auto"},
        "notice": "空问题不能进入设计。",
    }


def _save(report: dict[str, Any]) -> None:
    _GATE_DIR.mkdir(parents=True, exist_ok=True)
    path = _GATE_DIR / f"{report['gate_id']}.json"
    with _LOCK:
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def load(gate_id: str) -> dict[str, Any] | None:
    gate_id = re.sub(r"[^a-zA-Z0-9_-]", "", gate_id or "")
    if not gate_id:
        return None
    path = _GATE_DIR / f"{gate_id}.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def record_feedback(gate_id: str, verdict: str, note: str = "", username: str = "") -> dict[str, Any]:
    from . import training_data
    gate = load(gate_id) or {}
    training_data.record_feedback(gate_id, verdict, username=username, query=gate.get("query", ""), note=note)
    return {"ok": True, "gate_id": gate_id, "verdict": verdict}