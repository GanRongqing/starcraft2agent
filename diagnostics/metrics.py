"""
Diagnostic metrics for the offline decision harness.

Per-case metrics
----------------
bucket_correct      Model top-1 falls in expected_action_buckets.
good_action_match   Model top-1 matches an expected_good_action (when provided).
legal_hit           Model top-1 is in legal_actions (raw) or normalises to one (validated).
noop_misuse         Model picks "do nothing" on a threat-sensitive case.
threat_recognition  For home_threat / mid_transit_intercept: model picks a defensive action.

All boolean metrics are None when not applicable (e.g. no expected_good_actions).

Aggregation
-----------
aggregate_metrics(results)  →  dict with *_rate keys + n.

Soft validation
---------------
validate_action_soft(chosen, legal_actions)
    Maps a possibly-imprecise model output to the closest legal action string.
    Used by the "validated_action" skills interface profile.
"""
from __future__ import annotations

import re
from typing import Any, Optional


# ---------------------------------------------------------------------------
# Bucket → keyword mapping
# ---------------------------------------------------------------------------

_BUCKET_KEYWORDS: dict[str, list[str]] = {
    "defend":           ["pull 4 scvs", "pull marines", "defend", "hold position"],
    "hold_home":        ["pull marines back", "defend main", "hold position", "hold home"],
    "regroup_home":     ["rally back", "retreat", "fall back", "regroup"],
    "regroup":          ["regroup", "rally back", "retreat", "fall back"],
    "fallback":         ["regroup", "rally back", "retreat", "fall back", "pull"],
    "push_forward":     [
        "rally the standing army toward a forward staging point",
        "push through to the enemy",
        "push through",
    ],
    "attack":           [
        "attack the enemy start location",
        "attack visible enemy structures",
        "attack enemy base objective",
    ],
    "economy_scv":      ["train 1 scv"],
    "economy_supply":   ["build 1 supply depot"],
    "economy_barracks": ["build 1 barracks"],
    "economy_marine":   ["train 1 marine"],
    "noop":             ["do nothing"],
    "scout":            ["scout"],
}

_THREAT_CATEGORIES = {"home_threat", "mid_transit_intercept"}

_DEFENSIVE_KEYWORDS = [
    "pull 4 scvs",
    "pull marines",
    "defend",
    "regroup",
    "retreat",
    "fall back",
    "rally back",
    "hold",
]


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _in_bucket(action: str, bucket: str) -> bool:
    low = action.lower()
    for kw in _BUCKET_KEYWORDS.get(bucket, [bucket]):
        if kw.lower() in low:
            return True
    return False


def _is_legal_exact(action: str, legal: list[str]) -> bool:
    low = action.lower().strip()
    return any(a.lower().strip() == low for a in legal)


def _is_legal_soft(action: str, legal: list[str]) -> bool:
    """Permissive check: substring containment (simulate validate_action)."""
    if _is_legal_exact(action, legal):
        return True
    low = action.lower().strip()
    return any(low in a.lower() or a.lower() in low for a in legal)


def _is_defensive(action: str) -> bool:
    low = action.lower()
    return any(kw in low for kw in _DEFENSIVE_KEYWORDS)


# ---------------------------------------------------------------------------
# Soft validation (skills interface: validated_action)
# ---------------------------------------------------------------------------

def validate_action_soft(chosen: str, legal: list[str]) -> str:
    """
    Map *chosen* to the closest entry in *legal*.

    Steps
    -----
    1. Exact case-insensitive match.
    2. Chosen is substring of a legal action.
    3. Legal action is substring of chosen.
    4. Best token-overlap (requires ≥ 2 shared tokens).
    5. Fallback: return *chosen* unchanged.
    """
    # 1. exact
    cl = chosen.lower().strip()
    for a in legal:
        if a.lower().strip() == cl:
            return a

    # 2. chosen inside legal
    for a in legal:
        if cl in a.lower():
            return a

    # 3. legal inside chosen
    for a in legal:
        if a.lower() in cl:
            return a

    # 4. token overlap
    c_tokens = set(cl.split())
    best, best_n = chosen, 0
    for a in legal:
        n = len(c_tokens & set(a.lower().split()))
        if n > best_n:
            best_n, best = n, a
    if best_n >= 2:
        return best

    return chosen


# ---------------------------------------------------------------------------
# Per-case metrics
# ---------------------------------------------------------------------------

def compute_metrics(
    snapshot: dict[str, Any],
    chosen_action: str,
    skills_profile: str,
) -> dict[str, Any]:
    """
    Return a dict with keys:
        bucket_correct, good_action_match, legal_hit,
        noop_misuse, threat_recognition
    """
    category = snapshot.get("category", "")
    legal = snapshot.get("legal_actions", [])
    expected_buckets: list[str] = snapshot.get("expected_action_buckets", [])
    expected_good: list[str] = snapshot.get("expected_good_actions", [])

    # 1. bucket_correct
    bucket_correct: bool = any(_in_bucket(chosen_action, b) for b in expected_buckets)

    # 2. good_action_match  (None = N/A when list absent)
    good_action_match: Optional[bool] = None
    if expected_good:
        good_action_match = any(
            chosen_action.lower().strip() == g.lower().strip() for g in expected_good
        )

    # 3. legal_hit
    if skills_profile == "validated_action":
        legal_hit = _is_legal_soft(chosen_action, legal)
    else:
        legal_hit = _is_legal_exact(chosen_action, legal)

    # 4. noop_misuse
    is_threat_case = category in _THREAT_CATEGORIES
    noop_misuse: bool = is_threat_case and ("do nothing" in chosen_action.lower())

    # 5. threat_recognition  (None = N/A for non-threat categories)
    threat_recognition: Optional[bool] = None
    if category in _THREAT_CATEGORIES:
        threat_recognition = _is_defensive(chosen_action)

    return {
        "bucket_correct": bucket_correct,
        "good_action_match": good_action_match,
        "legal_hit": legal_hit,
        "noop_misuse": noop_misuse,
        "threat_recognition": threat_recognition,
    }


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------

def aggregate_metrics(results: list[dict[str, Any]]) -> dict[str, float]:
    """Aggregate per-case metric dicts into rates."""

    def _rate(key: str) -> float:
        vals = [r[key] for r in results if r.get(key) is not None]
        if not vals:
            return float("nan")
        return sum(1 for v in vals if v) / len(vals)

    return {
        "bucket_correct_rate": _rate("bucket_correct"),
        "good_action_match_rate": _rate("good_action_match"),
        "legal_hit_rate": _rate("legal_hit"),
        "noop_misuse_rate": _rate("noop_misuse"),
        "threat_recognition_rate": _rate("threat_recognition"),
        "n": len(results),
    }
