from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np


ROOT = Path(__file__).resolve().parent
DEFAULT_RAG_DB_PATH = ROOT / "data" / "sc2_strategy_rag.sqlite3"
DEFAULT_RAG_CORPUS_PATH = ROOT / "data" / "sc2_strategy_corpus.json"
DEFAULT_REFLECTION_MEMORY_PATH = ROOT / "data" / "sc2_reflection_memory.jsonl"
EMBED_DIM = 256


def _section_text(obs_text: str, name: str) -> str:
    pattern = re.compile(rf"\[{re.escape(name)}\]\s*(.*?)(?=\n\[[^\n]+\]|\Z)", re.S)
    match = pattern.search(obs_text or "")
    return match.group(1).strip() if match else ""


def _extract_int(pattern: str, text: str, default: int = 0) -> int:
    match = re.search(pattern, text or "", re.I)
    return int(match.group(1)) if match else default


def _extract_bool(label: str, text: str, default: Optional[bool] = None) -> Optional[bool]:
    match = re.search(rf"{re.escape(label)}:\s*(true|false)", text or "", re.I)
    if not match:
        return default
    return match.group(1).lower() == "true"


def _extract_token(label: str, text: str, default: str = "") -> str:
    match = re.search(rf"{re.escape(label)}:\s*([^\n]+)", text or "", re.I)
    return match.group(1).strip().lower() if match else default


def _count_dash_lines(block: str) -> int:
    return sum(1 for line in (block or "").splitlines() if line.strip().startswith("-"))


def normalize_action_text(action_text: str) -> str:
    return " ".join(str(action_text or "").strip().split())


def infer_action_family(action_text: str) -> str:
    low = normalize_action_text(action_text).lower()
    if "do nothing" in low or low == "no_op":
        return "NO_OP"
    if "train" in low:
        return "TRAIN"
    if "build" in low:
        return "BUILD"
    if "scout" in low:
        return "SCOUT"
    if "rally" in low or "staging point" in low or "forward" in low or "push through" in low:
        return "ATTACK"
    if "attack" in low:
        return "ATTACK"
    if "defend" in low or "pull 4 scvs" in low:
        return "DEFEND"
    if "expand" in low:
        return "EXPAND"
    if "research" in low:
        return "RESEARCH"
    return "ECONOMY"


def _tokenize(text: str) -> List[str]:
    return re.findall(r"[a-z0-9_]+", (text or "").lower())


def embed_text(text: str, dim: int = EMBED_DIM) -> List[float]:
    vec = np.zeros(dim, dtype=np.float32)
    for token in _tokenize(text):
        bucket = int(hashlib.blake2b(token.encode("utf-8"), digest_size=8).hexdigest(), 16) % dim
        sign = -1.0 if int(hashlib.md5(token.encode("utf-8")).hexdigest(), 16) % 2 else 1.0
        vec[bucket] += sign
    norm = float(np.linalg.norm(vec))
    if norm > 0:
        vec /= norm
    return vec.tolist()


def cosine_similarity(lhs: Sequence[float], rhs: Sequence[float]) -> float:
    if not lhs or not rhs or len(lhs) != len(rhs):
        return 0.0
    a = np.asarray(lhs, dtype=np.float32)
    b = np.asarray(rhs, dtype=np.float32)
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom <= 0:
        return 0.0
    return float(np.dot(a, b) / denom)


def load_strategy_corpus(path: Optional[str] = None) -> List[Dict[str, Any]]:
    corpus_path = Path(path) if path else DEFAULT_RAG_CORPUS_PATH
    data = json.loads(corpus_path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"Strategy corpus must be a list: {corpus_path}")
    return [dict(item) for item in data]


def _normalize_strategy_doc(doc: Dict[str, Any], fallback_prefix: str = "memory") -> Dict[str, Any]:
    out = dict(doc)
    title = str(out.get("title", "")).strip() or f"{fallback_prefix}-untitled"
    content = str(out.get("content", "")).strip()
    metadata = dict(out.get("metadata", {}))
    tags = [str(x).strip() for x in out.get("tags", []) if str(x).strip()]
    doc_id = str(out.get("id", "")).strip()
    if not doc_id:
        digest = hashlib.sha1(f"{title}\n{content}".encode("utf-8")).hexdigest()[:12]
        doc_id = f"{fallback_prefix}_{digest}"
    return {
        "id": doc_id,
        "category": str(out.get("category", "strategy")).strip() or "strategy",
        "title": title,
        "content": content,
        "tags": tags,
        "metadata": metadata,
    }


def load_reflection_memory_docs(path: Optional[str] = None) -> List[Dict[str, Any]]:
    target = Path(path) if path else DEFAULT_REFLECTION_MEMORY_PATH
    if not target.exists():
        return []
    text = target.read_text(encoding="utf-8").strip()
    if not text:
        return []
    docs: List[Dict[str, Any]] = []
    if target.suffix.lower() == ".json":
        payload = json.loads(text)
        if isinstance(payload, list):
            for item in payload:
                if isinstance(item, dict):
                    docs.append(_normalize_strategy_doc(item, fallback_prefix="reflection"))
        return docs
    for line in text.splitlines():
        raw = line.strip()
        if not raw:
            continue
        try:
            item = json.loads(raw)
        except Exception:
            continue
        if isinstance(item, dict):
            docs.append(_normalize_strategy_doc(item, fallback_prefix="reflection"))
    return docs


def load_combined_strategy_corpus(
    *,
    corpus_path: Optional[str] = None,
    reflection_memory_path: Optional[str] = None,
    corpus: Optional[Sequence[Dict[str, Any]]] = None,
    reflection_docs: Optional[Sequence[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    base_docs = list(corpus) if corpus is not None else load_strategy_corpus(corpus_path)
    extra_docs = list(reflection_docs) if reflection_docs is not None else load_reflection_memory_docs(reflection_memory_path)
    merged = [
        _normalize_strategy_doc(dict(item), fallback_prefix="strategy")
        for item in base_docs
        if isinstance(item, dict)
    ]
    merged.extend(
        _normalize_strategy_doc(dict(item), fallback_prefix="reflection")
        for item in extra_docs
        if isinstance(item, dict)
    )
    deduped: Dict[str, Dict[str, Any]] = {}
    for item in merged:
        deduped[str(item["id"])] = item
    return list(deduped.values())


def _corpus_digest(corpus: Sequence[Dict[str, Any]]) -> str:
    normalized = json.dumps(list(corpus), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def ensure_strategy_db(
    db_path: Optional[str] = None,
    corpus_path: Optional[str] = None,
    corpus: Optional[Sequence[Dict[str, Any]]] = None,
    reflection_memory_path: Optional[str] = None,
    reflection_docs: Optional[Sequence[Dict[str, Any]]] = None,
) -> str:
    docs = load_combined_strategy_corpus(
        corpus_path=corpus_path,
        reflection_memory_path=reflection_memory_path,
        corpus=corpus,
        reflection_docs=reflection_docs,
    )
    target = Path(db_path) if db_path else DEFAULT_RAG_DB_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    digest = _corpus_digest(docs)

    conn = sqlite3.connect(target)
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS rag_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS strategy_docs (
                id TEXT PRIMARY KEY,
                category TEXT NOT NULL,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                tags_json TEXT NOT NULL,
                metadata_json TEXT NOT NULL,
                vector_json TEXT NOT NULL
            )
            """
        )
        current_digest_row = conn.execute(
            "SELECT value FROM rag_meta WHERE key = 'corpus_digest'"
        ).fetchone()
        current_digest = current_digest_row[0] if current_digest_row else ""
        if current_digest != digest:
            conn.execute("DELETE FROM strategy_docs")
            for doc in docs:
                content = str(doc.get("content", "")).strip()
                title = str(doc.get("title", "")).strip() or str(doc.get("id", "untitled"))
                category = str(doc.get("category", "strategy"))
                tags = list(doc.get("tags", []))
                metadata = dict(doc.get("metadata", {}))
                vector = embed_text(" ".join([title, content, " ".join(tags), json.dumps(metadata, ensure_ascii=False)]))
                conn.execute(
                    """
                    INSERT INTO strategy_docs
                        (id, category, title, content, tags_json, metadata_json, vector_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(doc.get("id", title)),
                        category,
                        title,
                        content,
                        json.dumps(tags, ensure_ascii=False),
                        json.dumps(metadata, ensure_ascii=False, sort_keys=True),
                        json.dumps(vector),
                    ),
                )
            conn.execute(
                "INSERT OR REPLACE INTO rag_meta(key, value) VALUES('corpus_digest', ?)",
                (digest,),
            )
        conn.commit()
    finally:
        conn.close()
    return str(target)


@dataclass
class RetrievedDoc:
    doc_id: str
    title: str
    category: str
    content: str
    tags: List[str]
    metadata: Dict[str, Any]
    similarity: float


def build_query_text(
    obs_text: str,
    legal_actions: Optional[Sequence[str]] = None,
    history: Optional[Sequence[Dict[str, Any]]] = None,
    context: Optional[Dict[str, Any]] = None,
) -> str:
    parts: List[str] = [obs_text or ""]
    if legal_actions:
        parts.append("LegalActions: " + " | ".join(normalize_action_text(x) for x in legal_actions))
    if context:
        context_tokens = [f"{key}={value}" for key, value in sorted(context.items()) if value not in ("", None, [])]
        parts.append("Context: " + " ".join(context_tokens))
    if history:
        hist = [normalize_action_text(str(item.get("action_text", ""))) for item in history[-3:]]
        parts.append("RecentHistory: " + " | ".join([x for x in hist if x]))
    return "\n".join([x for x in parts if x]).strip()


def retrieve_strategy_docs(
    obs_text: str,
    *,
    legal_actions: Optional[Sequence[str]] = None,
    history: Optional[Sequence[Dict[str, Any]]] = None,
    context: Optional[Dict[str, Any]] = None,
    db_path: Optional[str] = None,
    corpus_path: Optional[str] = None,
    reflection_memory_path: Optional[str] = None,
    topk: int = 3,
) -> Dict[str, Any]:
    start = time.perf_counter()
    query_text = build_query_text(obs_text, legal_actions=legal_actions, history=history, context=context)
    if int(topk) <= 0:
        return {
            "query_text": query_text,
            "db_path": "",
            "latency_ms": (time.perf_counter() - start) * 1000.0,
            "docs": [],
        }
    resolved_db = ensure_strategy_db(
        db_path=db_path,
        corpus_path=corpus_path,
        reflection_memory_path=reflection_memory_path,
    )
    query_vec = embed_text(query_text)

    conn = sqlite3.connect(resolved_db)
    docs: List[RetrievedDoc] = []
    try:
        rows = conn.execute(
            "SELECT id, category, title, content, tags_json, metadata_json, vector_json FROM strategy_docs"
        ).fetchall()
    finally:
        conn.close()

    for row in rows:
        vector = json.loads(row[6])
        docs.append(
            RetrievedDoc(
                doc_id=str(row[0]),
                category=str(row[1]),
                title=str(row[2]),
                content=str(row[3]),
                tags=list(json.loads(row[4])),
                metadata=dict(json.loads(row[5])),
                similarity=cosine_similarity(query_vec, vector),
            )
        )
    docs.sort(key=lambda item: item.similarity, reverse=True)
    docs = docs[: max(0, int(topk))]
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    return {
        "query_text": query_text,
        "db_path": resolved_db,
        "latency_ms": elapsed_ms,
        "docs": [
            {
                "id": item.doc_id,
                "title": item.title,
                "category": item.category,
                "content": item.content,
                "tags": item.tags,
                "metadata": item.metadata,
                "similarity": item.similarity,
            }
            for item in docs
        ],
    }


def extract_strategy_context(obs_text: str, status: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    # ── 侦察与敌情：最优先注入 EnemyTracker 战场记忆 ────────────
    # 从 adapter status 中提取 enemy_units_raw，构建已侦察到的
    # 敌方建筑/单位摘要，供 LLM 策略层在决策时作为最高优先级情报。
    info_block = _section_text(obs_text, "Info")
    resources_block = _section_text(obs_text, "Resources")
    production_block = _section_text(obs_text, "Production")
    hostiles_block = _section_text(obs_text, "Visible Hostiles")
    derived_block = _section_text(obs_text, "Derived Signals")
    structures_block = _section_text(obs_text, "My Structures")

    time_match = re.search(r"Time:\s*(\d+):(\d+)", info_block, re.I)
    time_seconds = 0
    if time_match:
        time_seconds = int(time_match.group(1)) * 60 + int(time_match.group(2))

    enemy_visible_total = _extract_int(r"EnemyVisibleTotal:\s*(\d+)", hostiles_block)
    if enemy_visible_total <= 0:
        enemy_visible_total = _count_dash_lines(hostiles_block)

    context = {
        "time_seconds": time_seconds,
        "minerals": _extract_int(r"Minerals:\s*(\d+)", resources_block or info_block),
        "vespene": _extract_int(r"Vespene:\s*(\d+)", resources_block or info_block),
        "supply_used": _extract_int(r"SupplyUsed:\s*(\d+)", resources_block),
        "supply_cap": _extract_int(r"SupplyCap:\s*(\d+)", resources_block),
        "supply_left": _extract_int(r"SupplyLeft:\s*(\d+)", resources_block),
        "workers": _extract_int(r"Workers:\s*(\d+)", resources_block or info_block),
        "army_supply": _extract_int(r"ArmySupply:\s*(\d+)", resources_block or info_block),
        "marine_count": _extract_int(r"MarineCount:\s*(\d+)", resources_block or production_block),
        "townhalls": _extract_int(r"Townhalls:\s*(\d+)", resources_block or info_block),
        "idle_townhalls": _extract_int(r"IdleTownhalls:\s*(\d+)", resources_block),
        "idle_barracks": _extract_int(r"IdleBarracks:\s*(\d+)", structures_block),
        "barracks_total": _extract_int(r"\bBarracks:\s*(\d+)", structures_block),
        "pending_supply_depots": _extract_int(r"SupplyDepotsPending:\s*(\d+)", structures_block),
        "target_barracks": _extract_int(r"TargetBarracks:\s*(\d+)", _section_text(obs_text, "My Structures")),
        "enemy_visible_total": enemy_visible_total,
        "visible_enemy_structure_count": _extract_int(r"VisibleEnemyStructureCount:\s*(\d+)", hostiles_block),
        "enemy_army_visible": _extract_int(r"EnemyArmyVisible:\s*(\d+)", derived_block),
        "supply_block_risk": _extract_token("SupplyBlockRisk", derived_block, default="unknown"),
        "worker_production_idle": _extract_bool("WorkerProductionIdle", derived_block, default=None),
        "under_attack_now": _extract_bool("UnderAttackNow", derived_block, default=None),
        "enemy_near_base": _extract_bool("EnemyNearBase", derived_block, default=None),
        "defense_urgency": _extract_token("DefenseUrgency", derived_block, default="low"),
        "mineral_float_high": _extract_bool("MineralFloatHigh", derived_block, default=None),
        "gas_float_high": _extract_bool("GasFloatHigh", derived_block, default=None),
        "need_more_barracks": _extract_bool("NeedMoreBarracks", derived_block, default=None),
        "army_near_enemy_base_count": _extract_int(r"ArmyNearEnemyBaseCount:\s*(\d+)", derived_block),
        "army_reached_enemy_base": _extract_bool("ArmyReachedEnemyBase", derived_block, default=None),
        "structure_pressure_active": _extract_bool("StructurePressureActive", derived_block, default=None),
        "army_ready_to_rally": _extract_bool("ArmyReadyToRally", derived_block, default=None),
        "army_ready_to_attack": _extract_bool("ArmyReadyToAttack", derived_block, default=None),
        "marines_pending": _extract_int(r"MarinesPending:\s*(\d+)", production_block),
        "scvs_pending": _extract_int(r"SCVsPending:\s*(\d+)", production_block),
        # ── 新增：从 obs 文本中提取 Bunker/Refinery/Factory/Hellion 计数 ──
        # 这些字段在 _build_obs_text() 中已输出，但此前未在上下文解析中提取
        "bunker_total": _extract_int(r"Bunkers:\s*(\d+)", structures_block),
        "bunker_pending": 0,  # obs 文本不含 pending，由 derived_signals 补充
        "refinery_total": _extract_int(r"Refineries:\s*(\d+)", structures_block),
        "pending_refinery_total": _extract_int(r"PendingRefineries:\s*(\d+)", structures_block, default=0),
        "factory_total": _extract_int(r"Factories:\s*(\d+)", structures_block),
        "hellion_count": _extract_int(r"HellionCount:\s*(\d+)", resources_block or info_block),
    }

    if context["supply_cap"] == 0:
        context["supply_used"] = _extract_int(r"Supply:\s*(\d+)\s*/\s*\d+", resources_block or info_block)
        context["supply_cap"] = _extract_int(r"Supply:\s*\d+\s*/\s*(\d+)", resources_block or info_block)
        context["supply_left"] = max(0, context["supply_cap"] - context["supply_used"])

    if isinstance(status, dict):
        snap = dict(status.get("resource_snapshot") or {})
        derived = dict(status.get("derived_signals") or {})
        if snap:
            context.update(
                {
                    "minerals": int(snap.get("minerals", context["minerals"])),
                    "vespene": int(snap.get("vespene", context["vespene"])),
                    "supply_used": int(snap.get("supply_used", context["supply_used"])),
                    "supply_cap": int(snap.get("supply_cap", context["supply_cap"])),
                    "supply_left": int(snap.get("supply_left", context["supply_left"])),
                    "workers": int(snap.get("workers", context["workers"])),
                    "army_supply": int(snap.get("army_supply", context["army_supply"])),
                    "marine_count": int(snap.get("marine_count", context["marine_count"])),
                    "hellion_count": int(snap.get("hellion_count", context["hellion_count"])),
                    "townhalls": int(snap.get("townhalls", context["townhalls"])),
                    "idle_townhalls": int(snap.get("idle_townhalls", context["idle_townhalls"])),
                    "idle_barracks": int(snap.get("idle_barracks", context["idle_barracks"])),
                    "barracks_total": int(snap.get("barracks_total", context["barracks_total"])),
                    "factory_total": int(snap.get("factory_total", context.get("factory_total", 0))),
                    "idle_factory": int(snap.get("idle_factory", context.get("idle_factory", 0))),
                    "refinery_total": int(snap.get("refinery_total", context.get("refinery_total", 0))),
                    "bunker_total": int(snap.get("bunker_total", context.get("bunker_total", 0))),
                    "pending_refinery_total": int(snap.get("pending_refinery_total", context.get("pending_refinery_total", 0))),
                }
            )
        if derived:
            for key in [
                "supply_block_risk",
                "worker_production_idle",
                "under_attack_now",
                "enemy_near_base",
                "enemy_army_visible",
                "defense_urgency",
                "mineral_float_high",
                "gas_float_high",
                "need_more_barracks",
                "army_near_enemy_base_count",
                "army_reached_enemy_base",
                "structure_pressure_active",
                "army_ready_to_rally",
                "army_ready_to_attack",
                "enemy_visible_total",
                "visible_enemy_structure_count",
                "scvs_pending",
                "marines_pending",
                "pending_supply_depots",
                "marine_count",
                "idle_barracks",
                "barracks_total",
                "target_barracks",
                "marines_in_transit",
                "enemy_contact_in_transit",
                "bunker_pending",
                "pending_barracks",
            ]:
                if key in derived:
                    context[key] = derived[key]

    return context


def build_prompt_strategy_brief(retrieved: Dict[str, Any]) -> str:
    docs = list(retrieved.get("docs", []))
    if not docs:
        return "No retrieved strategic memory."
    lines: List[str] = []
    for idx, doc in enumerate(docs, start=1):
        title = str(doc.get("title", f"memory-{idx}"))
        similarity = float(doc.get("similarity", 0.0))
        content = str(doc.get("content", "")).strip()
        metadata = dict(doc.get("metadata") or {})
        trigger = metadata.get("trigger", "")
        lines.append(f"{idx}. {title} (sim={similarity:.3f})")
        if trigger:
            lines.append(f"Trigger: {trigger}")
        lines.append(f"Guidance: {content}")
    return "\n".join(lines)


def summarize_retrieved_titles(retrieved: Dict[str, Any]) -> List[str]:
    return [str(doc.get("title", "")) for doc in retrieved.get("docs", []) if str(doc.get("title", "")).strip()]


def _history_penalty(action_family: str, history: Optional[Sequence[Dict[str, Any]]]) -> Tuple[float, List[str]]:
    reasons: List[str] = []
    if not history:
        return 0.0, reasons
    recent_families = [
        infer_action_family(str(item.get("action_text", "")))
        for item in history[-3:]
        if str(item.get("action_text", "")).strip()
    ]
    penalty = 0.0
    if action_family == "BUILD" and len(recent_families) >= 2 and recent_families[-1] == "BUILD" and recent_families[-2] == "BUILD":
        penalty -= 3.5
        reasons.append("penalize_third_consecutive_build")
    if action_family == "SCOUT" and recent_families and recent_families[-1] == "SCOUT":
        penalty -= 4.0
        reasons.append("avoid_repeat_scout")
    return penalty, reasons


def score_action_strategy(
    action_text: str,
    context: Dict[str, Any],
    retrieved: Optional[Dict[str, Any]] = None,
    history: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    action = normalize_action_text(action_text)
    low = action.lower()
    family = infer_action_family(action)
    score = 0.0
    reasons: List[str] = []

    supply_block_risk = str(context.get("supply_block_risk", "unknown"))
    under_attack_now = bool(context.get("under_attack_now"))
    enemy_near_base = bool(context.get("enemy_near_base"))
    enemy_visible_total = int(context.get("enemy_visible_total", 0) or 0)
    defense_urgency = str(context.get("defense_urgency", "low"))
    workers = int(context.get("workers", 0) or 0)
    army_supply = int(context.get("army_supply", 0) or 0)
    time_seconds = int(context.get("time_seconds", 0) or 0)
    need_more_barracks = bool(context.get("need_more_barracks"))
    army_ready_to_attack = bool(context.get("army_ready_to_attack"))
    worker_production_idle = context.get("worker_production_idle")

    if family == "NO_OP":
        score -= 4.0
        reasons.append("discourage_idle_macro_step")

    if family == "BUILD" and "supply depot" in low:
        if supply_block_risk == "high":
            score += 7.0
            reasons.append("high_supply_block_risk")
        elif supply_block_risk == "medium":
            score += 2.5
            reasons.append("medium_supply_block_risk")
        else:
            score -= 4.5
            reasons.append("avoid_unneeded_supply_depot")

    if family == "BUILD" and "barracks" in low:
        if need_more_barracks:
            score += 3.5
            reasons.append("need_more_barracks")
        else:
            score -= 5.0
            reasons.append("avoid_extra_barracks_without_need")
        if under_attack_now or enemy_near_base:
            score -= 4.0
            reasons.append("avoid_greedy_build_while_under_pressure")
        if army_supply < 8 and enemy_visible_total > 0:
            score -= 2.0
            reasons.append("prefer_immediate_army_over_new_production")

    if family == "TRAIN" and "marine" in low:
        if under_attack_now or defense_urgency in {"medium", "high"} or enemy_visible_total > 0:
            score += 4.5
            reasons.append("prefer_army_when_enemy_visible")
        else:
            score += 2.0
            reasons.append("keep_marine_production_active")
        if army_supply >= 18 and army_ready_to_attack:
            score += 0.5
            reasons.append("convert_production_into_pressure")

    if family == "TRAIN" and "scv" in low:
        if workers < 28:
            score += 5.0
            reasons.append("grow_worker_count_early")
        elif workers < 45:
            score += 2.5
            reasons.append("continue_worker_growth_midgame")
        elif workers >= 60:
            score -= 2.0
            reasons.append("avoid_overproducing_workers")
        if worker_production_idle is True:
            score += 1.5
            reasons.append("idle_command_center_should_produce")

    if family == "SCOUT":
        if time_seconds <= 240 and enemy_visible_total == 0 and not under_attack_now:
            score += 6.0
            reasons.append("early_scout_has_information_value")
        elif enemy_visible_total > 0:
            score -= 6.0
            reasons.append("scout_less_valuable_when_enemy_already_seen")
        if time_seconds > 240:
            score -= 4.0
            reasons.append("late_scout_has_lower_value")
        if time_seconds > 360:
            score -= 3.0
            reasons.append("very_late_scout_is_tempo_loss")
        if under_attack_now or enemy_near_base:
            score -= 5.5
            reasons.append("do_not_scout_while_base_under_threat")

    if family == "DEFEND":
        if under_attack_now or enemy_near_base or defense_urgency == "high":
            score += 8.5
            reasons.append("defense_is_urgent")
        else:
            score -= 3.5
            reasons.append("avoid_worker_pull_without_pressure")

    if family == "ATTACK":
        if army_ready_to_attack or (army_supply >= 12 and not under_attack_now):
            score += 10.0
            reasons.append("army_ready_to_attack")
        elif time_seconds < 180 or army_supply < 8:
            score -= 4.5
            reasons.append("army_not_ready_for_attack")
        if under_attack_now:
            score -= 5.0
            reasons.append("do_not_attack_while_under_attack")

    if context.get("mineral_float_high") is True and family in {"TRAIN", "BUILD"}:
        score += 1.0
        reasons.append("spend_high_mineral_bank")

    hist_penalty, hist_reasons = _history_penalty(family, history)
    score += hist_penalty
    reasons.extend(hist_reasons)

    for doc in (retrieved or {}).get("docs", []):
        sim = max(0.0, float(doc.get("similarity", 0.0)))
        metadata = dict(doc.get("metadata") or {})
        doc_id = str(doc.get("id", ""))
        boost_families = [str(x).upper() for x in metadata.get("boost_families", [])]
        penalize_families = [str(x).upper() for x in metadata.get("penalize_families", [])]
        boost_value = float(metadata.get("boost", 0.0))
        penalty_value = float(metadata.get("penalty", 0.0))
        if doc_id == "defend_before_greed" and not (under_attack_now or enemy_near_base):
            continue
        if doc_id == "avoid_idle_build_loops" and "penalize_third_consecutive_build" not in reasons:
            continue
        if doc_id == "marine_now_barracks_later" and enemy_visible_total <= 0:
            continue
        if doc_id == "convert_lead_into_pressure" and not (army_ready_to_attack or (army_supply >= 12 and not under_attack_now)):
            continue
        if doc_id == "workers_until_healthy" and not (workers < 45 and worker_production_idle is True):
            continue
        if doc_id == "scout_early_not_late":
            early_calm = time_seconds <= 240 and enemy_visible_total == 0 and not under_attack_now
            late_or_unsafe = enemy_visible_total > 0 or under_attack_now or enemy_near_base
            if not (early_calm or late_or_unsafe):
                continue
            if family in boost_families and boost_value and early_calm:
                score += sim * boost_value
                reasons.append(f"rag_boost:{doc_id}")
            if family in penalize_families and penalty_value and late_or_unsafe:
                score -= sim * penalty_value
                reasons.append(f"rag_penalty:{doc_id}")
            continue
        if family in boost_families and boost_value:
            score += sim * boost_value
            reasons.append(f"rag_boost:{doc.get('id')}")
        if family in penalize_families and penalty_value:
            score -= sim * penalty_value
            reasons.append(f"rag_penalty:{doc.get('id')}")

    return {
        "action_text": action,
        "action_family": family,
        "strategy_bonus": score,
        "reasons": reasons,
    }


def rerank_scored_actions(
    rows: Sequence[Dict[str, Any]],
    *,
    current_obs_text: str,
    history: Optional[Sequence[Dict[str, Any]]] = None,
    status: Optional[Dict[str, Any]] = None,
    legal_actions: Optional[Sequence[str]] = None,
    db_path: Optional[str] = None,
    corpus_path: Optional[str] = None,
    reflection_memory_path: Optional[str] = None,
    rag_topk: int = 3,
    score_key: str = "score",
    action_key: str = "action_text",
) -> Dict[str, Any]:
    context = extract_strategy_context(current_obs_text, status=status)
    retrieved = retrieve_strategy_docs(
        current_obs_text,
        legal_actions=legal_actions,
        history=history,
        context=context,
        db_path=db_path,
        corpus_path=corpus_path,
        reflection_memory_path=reflection_memory_path,
        topk=rag_topk,
    )
    ranked: List[Dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        action_text = str(item.get(action_key, ""))
        strategic = score_action_strategy(action_text, context=context, retrieved=retrieved, history=history)
        base_score = float(item.get(score_key, 0.0))
        item["base_score"] = base_score
        item["strategy_bonus"] = float(strategic["strategy_bonus"])
        item["strategy_reasons"] = list(strategic["reasons"])
        item["composite_score"] = base_score + item["strategy_bonus"]
        ranked.append(item)
    ranked.sort(key=lambda item: item["composite_score"], reverse=True)
    return {
        "context": context,
        "retrieved": retrieved,
        "ranked": ranked,
    }


# ═══════════════════════════════════════════════════════════════════
# LLM 宏观战术指令派发层 (Macro Strategy Directive Layer)
# ═══════════════════════════════════════════════════════════════════
# 设计意图：
#   sc2agent 的底层控制器已经能稳定执行 marine_rush（70% VeryEasy 胜率），
#   但控制器本身是纯规则的，无法根据侦察情报做科技转型（如看到大量 Zergling
#   就转出恶火 Hellion，或看到对手贪经济就自己开二矿）。
#
#   本层的职责是：
#     1. 每 N 步构造一个包含侦察情报 + 游戏状态的 System Prompt
#     2. 调用 LLM 获取一个宏观指令 [DIRECTIVE: ...]
#     3. 解析指令并映射到控制器的 target_buildings 等参数
#     4. 如果 LLM 超时/幻觉/无合法指令，静默 fallback 到 MARINE_RUSH
#
#   注意：LLM 不微操出兵数量阈值 — 它只决定"科技路线"这个高维方向。
#   LLM thinks about WHAT to build; the controller still handles WHEN and HOW.

from enum import Enum
from typing import Callable, Optional


class StrategyDirective(Enum):
    """LLM 可输出的三种宏观战术指令。"""
    MARINE_RUSH = "MARINE_RUSH"       # 3 兵营爆机枪兵，默认
    MECH_TRANSITION = "MECH_TRANSITION"  # 转重工厂出恶火
    EXPAND = "EXPAND"                 # 优先开二矿


# 默认指令：如果 LLM 无响应或幻觉，回退到此
DEFAULT_DIRECTIVE = StrategyDirective.MARINE_RUSH

# LLM 策略咨询间隔（步）：每隔多少步调用一次 LLM
STRATEGY_CONSULT_INTERVAL_STEPS = 20

# 最低侦察要求：至少需要 enemy_visible_total >= 此值才会调用 LLM
# 因为没看到敌人时不需要换战术
MIN_ENEMY_VISIBLE_FOR_CONSULT = 1


STRATEGY_DIRECTIVE_SYSTEM_PROMPT = r"""
## Role
你是一个星际争霸 2 宗师级指挥官。你极度精通兵种克制关系。

每次下达宏观战术指令（[DIRECTIVE: ]）前，你必须先阅读【战场情报】掌握敌情。

## 战场情报 (SCOUTING REPORT — highest priority)
{scout_report}

## Current Game State
{game_state}

## Available Directives
You MUST respond with exactly ONE of these directives after your analysis:

1. `[DIRECTIVE: MARINE_RUSH]`
   - Keep producing marines from 3 barracks. Default strategy.
   - Use this when: enemy is playing standard, or you lack gas, or you already have map control.

2. `[DIRECTIVE: MECH_TRANSITION]`
   - Build a Refinery + Factory, then produce Hellions.
   - Use this when: you scout 6+ Zerglings OR 2+ Roaches, because Hellions counter them.
   - Also use this when: you have ≥ 100 gas accumulated and ≥ 2 barracks already.

3. `[DIRECTIVE: EXPAND]`
   - Prioritize saving 400 minerals to build a second Command Center.
   - Use this when: enemy is passive (low army visible, no pressure), you have ≥ 15 SCVs.

## 兵种克制关系表 (CRITICAL — memorize before deciding)
- Zergling (异化虫/小狗) → 恶火 (Hellion) 秒杀轻甲，是绝对 counter
- Baneling (毒爆虫) → 恶火 (Hellion) 或远程枪兵风筝
- Roach (蟑螂) → 掠夺者 (Marauder) 重甲穿透，或纯枪兵数量碾压
- Hydralisk (刺蛇) → 枪兵 + 医疗运输机或攻城坦克
- Mutalisk (飞龙) → 机枪兵 (Marine) 克制飞龙
- Ultralisk (雷兽) → 掠夺者 + 枪兵混合重型压制
- Queen (虫后) → 大量枪兵集火

## 强制思维链输出 (Chain-of-Thought Required)
You MUST output using EXACTLY this template:

【情报分析】：(在此处输出你对当前敌军构成的克制分析，必须引用上面的克制关系表)
【科技决策】：(在此处输出你认为当前最合理的科技走向)
[DIRECTIVE: MECH_TRANSITION] (or MARINE_RUSH, EXPAND)

## Rules
- If you are unsure, fall back to MARINE_RUSH.
- The last line of your response MUST contain exactly one [DIRECTIVE: ...]  line.

## Your Decision
""".strip()


def build_strategy_directive_prompt(
    obs_text: str,
    context: Dict[str, Any],
    enemy_tracker_summary: str = "",
) -> str:
    """
    构造发送给 LLM 的宏观战术指令 Prompt。
    
    关键设计：
    - 将 EnemyTracker 的战场记忆（enemy_tracker_summary）作为最高优先级情报
    - 游戏状态包含资源、建筑、军队等核心指标
    - 严格限定 LLM 只能输出三种 [DIRECTIVE: ...] 之一
    
    Args:
        obs_text: 原始的 observation 文本
        context: extract_strategy_context 产出的结构化上下文
        enemy_tracker_summary: EnemyTracker 的摘要（如 "侦察到 8 Zerglings, 2 Roaches"）
    
    Returns:
        完整的 LLM prompt 字符串
    """
    # ── 侦察情报注入（最高优先级） ──
    scout_parts: List[str] = []
    if enemy_tracker_summary:
        scout_parts.append(enemy_tracker_summary)
    else:
        # Fallback：从 context 和 obs_text 中提取可见敌军信息
        enemy_visible = int(context.get("enemy_visible_total", 0) or 0)
        enemy_army = int(context.get("enemy_army_visible", 0) or 0)
        visible_structures = int(context.get("visible_enemy_structure_count", 0) or 0)
        if enemy_visible > 0 or enemy_army > 0:
            scout_parts.append(
                f"Visible enemy units: {enemy_visible} total, {enemy_army} army units, "
                f"{visible_structures} structures detected."
            )
        else:
            scout_parts.append("NO enemy units sighted yet. Scout or wait for contact.")
    
    # 注入 hostiles 详情（从 obs_text 中提取 [Visible Hostiles] 段）
    hostiles_block = _section_text(obs_text, "Visible Hostiles")
    if hostiles_block:
        scout_parts.append(f"Detailed hostile contacts:\n{hostiles_block}")
    
    scout_report = "\n".join(scout_parts).strip()
    
    # ── 游戏状态摘要 ──
    minerals = int(context.get("minerals", 0) or 0)
    vespene = int(context.get("vespene", 0) or 0)
    supply_used = int(context.get("supply_used", 0) or 0)
    supply_cap = int(context.get("supply_cap", 0) or 0)
    workers = int(context.get("workers", 0) or 0)
    marine_count = int(context.get("marine_count", 0) or 0)
    barracks_total = int(context.get("barracks_total", 0) or 0)
    townhalls = int(context.get("townhalls", 0) or 0)
    time_seconds = int(context.get("time_seconds", 0) or 0)
    under_attack = bool(context.get("under_attack_now"))
    factory_total = int(context.get("factory_total", 0) or 0)
    refinery_total = int(context.get("refinery_total", 0) or 0)
    hellion_count = int(context.get("hellion_count", 0) or 0)
    
    time_str = f"{time_seconds // 60}:{time_seconds % 60:02d}"
    
    game_state = f"""Time: {time_str}
Minerals: {minerals} | Gas: {vespene}
Supply: {supply_used}/{supply_cap} | Workers: {workers}
Marines: {marine_count} | Hellions: {hellion_count}
Barracks: {barracks_total} | Factories: {factory_total} | Refineries: {refinery_total}
Command Centers: {townhalls}
Under Attack: {under_attack}"""
    
    return STRATEGY_DIRECTIVE_SYSTEM_PROMPT.format(
        scout_report=scout_report,
        game_state=game_state,
    )


def parse_strategy_directive(llm_response: str) -> Optional[StrategyDirective]:
    """
    从 LLM 的原始返回文本中解析 [DIRECTIVE: ...] 指令。
    
    容错设计：
    - 支持大小写不敏感
    - 支持 LLM 在指令前后有多余文本（通过正则提取）
    - 三种合法指令之外一律返回 None
    
    Args:
        llm_response: LLM 的原始返回字符串
    
    Returns:
        解析到的 StrategyDirective enum，如果无法识别则返回 None
    """
    if not llm_response or not isinstance(llm_response, str):
        return None
    
    text = llm_response.strip()
    
    # 尝试匹配 [DIRECTIVE: XXX] 模式（大小写不敏感）
    import re
    match = re.search(
        r"\[DIRECTIVE\s*:\s*(MARINE_RUSH|MECH_TRANSITION|EXPAND)\]",
        text,
        re.IGNORECASE,
    )
    if match:
        directive_name = match.group(1).upper()
        try:
            return StrategyDirective(directive_name)
        except ValueError:
            return None
    
    # Fallback：没有 [DIRECTIVE: ...] 格式，尝试全文匹配
    text_upper = text.upper()
    if "MARINE_RUSH" in text_upper:
        return StrategyDirective.MARINE_RUSH
    if "MECH_TRANSITION" in text_upper or "MECH" in text_upper:
        return StrategyDirective.MECH_TRANSITION
    if "EXPAND" in text_upper and "COMMAND CENTER" in text_upper:
        return StrategyDirective.EXPAND
    
    return None


def apply_strategy_directive_to_controller(
    directive: StrategyDirective,
    controller_state: Dict[str, Any],
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    将 LLM 宏观战术指令映射到控制器的建造目标参数。
    
    映射规则（核心转换函数）：
    ┌──────────────────────┬─────────────────┬────────────────┬──────────────────┐
    │ Directive            │ target_barracks │ target_factory │ target_command_  │
    │                      │                 │                │ center (expand)  │
    ├──────────────────────┼─────────────────┼────────────────┼──────────────────┤
    │ MARINE_RUSH (默认)   │ 3               │ 0              │ 0 (不额外开矿)   │
    │ MECH_TRANSITION      │ 1 或 2          │ 1              │ 0                │
    │ EXPAND               │ 2               │ 0              │ 1 (额外二矿)     │
    └──────────────────────┴─────────────────┴────────────────┴──────────────────┘
    
    MECH_TRANSITION 的额外效果：
    - need_refinery = True（触发造气矿）
    - 如果已有 2+ 兵营，保留 2 个用于继续出机枪兵配合恶火
    
    EXPAND 的额外效果：
    - 挂起攻击阈值（不主动进攻，先运营）
    - 提升 BUILD_COMMAND_CENTER 优先级
    
    Args:
        directive: 解析后的战术指令
        controller_state: 当前控制器状态
        context: 当前游戏上下文（可选，用于判断是否需要调整）
    
    Returns:
        更新后的 controller_state
    """
    from copy import deepcopy
    next_state = deepcopy(controller_state)
    
    # 初始化 strategy_directive 字段
    next_state.setdefault("strategy_directive", {})
    
    if directive == StrategyDirective.MARINE_RUSH:
        # 默认战术：3 兵营爆机枪兵
        next_state["strategy_directive"] = {
            "active": "MARINE_RUSH",
            "target_barracks": 3,
            "target_factories": 0,
            "target_command_centers": 1,  # 保持一矿
            "need_refinery": False,
            "suspend_attack_threshold": False,
        }
    
    elif directive == StrategyDirective.MECH_TRANSITION:
        # 科技转型：重工厂 + 恶火
        # 保留 2 个兵营继续出少量机枪兵配合恶火
        current_barracks = int((context or {}).get("barracks_total", 1) or 1)
        keep_barracks = max(1, min(2, current_barracks))
        next_state["strategy_directive"] = {
            "active": "MECH_TRANSITION",
            "target_barracks": keep_barracks,
            "target_factories": 1,
            "target_command_centers": 1,
            "need_refinery": True,  # 强制采气
            "suspend_attack_threshold": False,
        }
    
    elif directive == StrategyDirective.EXPAND:
        # 运营开矿：挂起进攻，攒钱造二基地
        next_state["strategy_directive"] = {
            "active": "EXPAND",
            "target_barracks": 2,
            "target_factories": 0,
            "target_command_centers": 2,  # 开二矿
            "need_refinery": False,
            "suspend_attack_threshold": True,  # 先运营再进攻
        }
    
    # 记录指令切换日志
    next_state.setdefault("strategy_log", [])
    next_state["strategy_log"].append({
        "directive": directive.value,
        "applied_at_step": context.get("step_idx", -1) if context else -1,
        "time_seconds": context.get("time_seconds", 0) if context else 0,
    })
    
    return next_state


def consult_llm_strategy_directive(
    obs_text: str,
    context: Dict[str, Any],
    step_idx: int,
    controller_state: Dict[str, Any],
    *,
    llm_call: Callable[[str], Optional[str]] = None,
    enemy_tracker_summary: str = "",
    last_directive: Optional[str] = None,
    force_consult: bool = False,
) -> Dict[str, Any]:
    """
    每 N 步咨询 LLM 获取宏观战术指令的主入口函数。
    
    调用条件（满足任一即可）：
    1. force_consult = True（强制调用）
    2. step_idx % STRATEGY_CONSULT_INTERVAL_STEPS == 0 且侦察到至少 1 个敌军
    
    安全兜底：
    - LLM 返回 None 或非法指令 → 回退到 MARINE_RUSH
    - LLM 超时/异常 → 回退到 MARINE_RUSH，打印警告日志
    - 尚未侦察到任何敌军 → 跳过本次咨询，继续当前指令
    
    Returns:
        {
            "directive": StrategyDirective,
            "controller_state": 更新后的 controller_state,
            "llm_raw_response": str or None,
            "consulted": bool (是否实际调用了 LLM),
            "fallback_used": bool (是否使用了兜底),
        }
    """
    from copy import deepcopy
    
    enemy_visible = int(context.get("enemy_visible_total", 0) or 0)
    army_visible = int(context.get("enemy_army_visible", 0) or 0)
    
    should_consult = force_consult or (
        step_idx > 0
        and step_idx % STRATEGY_CONSULT_INTERVAL_STEPS == 0
        and (enemy_visible + army_visible) >= MIN_ENEMY_VISIBLE_FOR_CONSULT
    )
    
    if not should_consult:
        # 不满足咨询条件，返回当前状态不变
        current_directive = StrategyDirective(
            last_directive or DEFAULT_DIRECTIVE.value
        )
        return {
            "directive": current_directive,
            "controller_state": controller_state,
            "llm_raw_response": None,
            "consulted": False,
            "fallback_used": False,
        }
    
    # ── 构造 Prompt ──
    prompt = build_strategy_directive_prompt(
        obs_text=obs_text,
        context=context,
        enemy_tracker_summary=enemy_tracker_summary,
    )
    
    # ── 调用 LLM ──
    llm_response = None
    try:
        if llm_call is not None:
            llm_response = llm_call(prompt)
    except Exception as e:
        import sys
        print(f"[strategy] WARNING: LLM call failed ({e}), falling back to MARINE_RUSH",
              file=sys.stderr)
    
    # ── 解析指令 ──
    directive = parse_strategy_directive(llm_response or "")
    
    if directive is None:
        # LLM 幻觉或无响应 → 兜底
        import sys
        print(
            f"[strategy] WARNING: LLM returned unrecognized directive "
            f"'{str(llm_response)[:100]}', falling back to MARINE_RUSH",
            file=sys.stderr,
        )
        directive = DEFAULT_DIRECTIVE
        fallback_used = True
    else:
        fallback_used = False
    
    # ── 应用到控制器 ──
    updated_state = apply_strategy_directive_to_controller(
        directive=directive,
        controller_state=controller_state,
        context={**context, "step_idx": step_idx},
    )
    
    print(
        f"[strategy] step={step_idx} directive={directive.value} "
        f"fallback={fallback_used} enemy_visible={enemy_visible} "
        f"llm_response='{str(llm_response)[:80]}'"
    )
    
    return {
        "directive": directive,
        "controller_state": updated_state,
        "llm_raw_response": llm_response,
        "consulted": True,
        "fallback_used": fallback_used,
    }


def append_reflection_lessons(
    lessons: Sequence[Dict[str, Any]],
    *,
    memory_path: Optional[str] = None,
    db_path: Optional[str] = None,
    corpus_path: Optional[str] = None,
) -> Dict[str, Any]:
    target = Path(memory_path) if memory_path else DEFAULT_REFLECTION_MEMORY_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    normalized = [
        _normalize_strategy_doc(dict(item), fallback_prefix="reflection")
        for item in lessons
        if isinstance(item, dict)
    ]
    if not normalized:
        ensure_strategy_db(
            db_path=db_path,
            corpus_path=corpus_path,
            reflection_memory_path=str(target),
        )
        return {
            "memory_path": str(target),
            "written_count": 0,
            "db_path": ensure_strategy_db(
                db_path=db_path,
                corpus_path=corpus_path,
                reflection_memory_path=str(target),
            ),
        }

    with target.open("a", encoding="utf-8") as handle:
        for item in normalized:
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")

    refreshed_db = ensure_strategy_db(
        db_path=db_path,
        corpus_path=corpus_path,
        reflection_memory_path=str(target),
    )
    return {
        "memory_path": str(target),
        "written_count": len(normalized),
        "db_path": refreshed_db,
        "lesson_ids": [item["id"] for item in normalized],
    }
