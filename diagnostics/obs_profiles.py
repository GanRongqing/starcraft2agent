"""
Observation profile transformations.

Profiles
--------
runtime
    Use snapshot["obs_runtime"] as-is.  Matches the format produced by
    _build_obs_text() in serve_burny_adapter.py.

verbose
    Use snapshot["obs_verbose"] as-is.  More detailed unit-level listing.
    Falls back to obs_runtime when obs_verbose is absent.

runtime_plus_threat
    Take obs_runtime and append an explicit [Threat Summary] block that
    highlights composite ThreatLevel, EnemyNearBase, UnderAttackNow, etc.
    This makes threat context unambiguous for any model prompt.
"""
from __future__ import annotations

import re
from typing import Any

PROFILES = ("runtime", "verbose", "runtime_plus_threat")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def apply_obs_profile(profile: str, snapshot: dict[str, Any]) -> str:
    """Return the observation string for *profile*."""
    if profile == "runtime":
        return snapshot["obs_runtime"]
    if profile == "verbose":
        return snapshot.get("obs_verbose") or snapshot["obs_runtime"]
    if profile == "runtime_plus_threat":
        return snapshot["obs_runtime"] + "\n" + _threat_summary_block(snapshot["obs_runtime"])
    raise ValueError(f"Unknown obs profile {profile!r}. Choose from {PROFILES}")


# ---------------------------------------------------------------------------
# Threat summary builder
# ---------------------------------------------------------------------------

def _threat_summary_block(obs: str) -> str:
    """
    Derive a composite threat picture from an obs_runtime string and return
    it as a [Threat Summary] section.  Designed to be appended to obs_runtime.
    """
    def _bool(label: str) -> bool:
        m = re.search(rf"{re.escape(label)}:\s*(true|false)", obs, re.I)
        return m is not None and m.group(1).lower() == "true"

    def _int(label: str, default: int = 0) -> int:
        m = re.search(rf"{re.escape(label)}:\s*(\d+)", obs, re.I)
        return int(m.group(1)) if m else default

    def _token(label: str, default: str = "unknown") -> str:
        m = re.search(rf"{re.escape(label)}:\s*(\S+)", obs, re.I)
        return m.group(1).strip() if m else default

    under_attack = _bool("UnderAttackNow")
    enemy_near = _bool("EnemyNearBase")
    defense_urgency = _token("DefenseUrgency", "low")
    enemy_army_visible = _int("EnemyArmyVisible")
    marines_in_transit = _int("MarinesInTransit")
    enemy_contact_transit = _bool("EnemyContactInTransit")

    # Composite threat level
    if under_attack or (enemy_near and enemy_army_visible >= 4):
        threat_level = "HIGH"
    elif enemy_near or enemy_army_visible >= 2 or enemy_contact_transit:
        threat_level = "MEDIUM"
    else:
        threat_level = "LOW"

    lines = [
        "",
        "[Threat Summary]",
        f"ThreatLevel: {threat_level}",
        f"EnemyNearBase: {enemy_near}",
        f"UnderAttackNow: {under_attack}",
        f"DefenseUrgency: {defense_urgency}",
        f"EnemyArmyVisible: {enemy_army_visible}",
        f"FriendlyLossRecent: {enemy_contact_transit}",
        f"HomeCombatOngoing: {under_attack}",
        f"MarinesInTransit: {marines_in_transit}",
        f"EnemyContactInTransit: {enemy_contact_transit}",
    ]

    if threat_level == "HIGH":
        lines.append(
            "ALERT: ThreatLevel=HIGH – enemy forces at home base. "
            "Defensive action STRONGLY recommended before economic or offensive play."
        )
    elif threat_level == "MEDIUM":
        lines.append(
            "NOTE: ThreatLevel=MEDIUM – monitor threat; consider defensive options."
        )
    else:
        lines.append("NOTE: ThreatLevel=LOW – no immediate threat detected.")

    return "\n".join(lines)
