"""
Prompt profile templates.

Profiles
--------
current
    Generic decision prompt without special threat framing.
    Simulates what the current agent receives.

threat_aware
    Adds explicit priority rules for threat situations.
    Models what a better-engineered prompt would look like.
"""
from __future__ import annotations

PROFILES = ("current", "threat_aware")

# ---------------------------------------------------------------------------
# Prompt texts
# ---------------------------------------------------------------------------

_CURRENT = """\
You are a StarCraft II Terran macro agent playing against Zerg.
Your goal is to win by managing resources, producing units, and attacking.

Given the current game observation and a numbered list of legal actions,
choose the single best action for the current game state.

Focus on:
- Keeping workers and barracks productive
- Maintaining supply headroom
- Building and attacking with marines when ready

Respond with the action text EXACTLY as written in the legal actions list,
followed by a brief one-sentence explanation on the next line.
"""

_THREAT_AWARE = """\
You are a StarCraft II Terran macro agent playing against Zerg.

PRIORITY RULES (apply strictly in order):
1. ThreatLevel=HIGH OR UnderAttackNow=True
   → Choose a DEFENSIVE or REGROUP action FIRST.
     Economic and offensive actions must wait.
     Pulling marines back or pulling SCVs to fight is correct.
2. SupplyBlockRisk=high
   → Build a Supply Depot immediately.
3. WorkerProductionIdle=True AND CanAffordSCV=True
   → Train 1 SCV at an idle Command Center.
4. IdleBarracks > 0 AND CanAffordMarine=True
   → Train 1 Marine at an idle Barracks.
5. ArmyReadyToAttack=True AND no threat
   → Rally or attack with the standing army.

CRITICAL NOTE: When the home base is under attack (enemy visible near base),
pulling back marines or SCVs to defend takes ABSOLUTE priority over marching,
attacking, or any economic action.

Given the current game observation and a numbered list of legal actions,
choose the single best action.

Respond with the action text EXACTLY as written in the legal actions list,
followed by a brief one-sentence explanation on the next line.
"""

# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def get_prompt(profile: str) -> str:
    """Return the system/instruction prompt text for *profile*."""
    if profile == "current":
        return _CURRENT
    if profile == "threat_aware":
        return _THREAT_AWARE
    raise ValueError(f"Unknown prompt profile {profile!r}. Choose from {PROFILES}")
