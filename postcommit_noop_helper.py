"""Post-commit NOOP replacement policy for committed executor."""
from typing import Any, Dict, List, Optional, Tuple


def choose_postcommit_noop_replacement(
    context: Dict[str, Any],
    legal_actions: List[str],
    raw_legal_actions: Optional[List[str]] = None,
    profile: Optional[Dict[str, Any]] = None,
) -> Optional[Tuple[str, str]]:
    """Replace a post-commit NOOP with a better action.

    Priority:
    1. Attack refresh / pressure fallback
    2. Train Marine
    3. Critical supply
    4. Train SCV
    5. Scout / rally refresh
    Returns (action_text, why) or None if no replacement found.
    """
    from sc2_strategy import infer_action_family

    # Use raw legal list for broader search (controller gate may filter too aggressively)
    actions = list(raw_legal_actions or legal_actions)
    if not actions:
        return None

    def _find(predicate) -> Optional[str]:
        for a in actions:
            if predicate(a):
                return a
        return None

    # 1. Attack refresh / pressure fallback (highest priority for committed phase)
    attack_action = _find(
        lambda a: ("attack" in a.lower() or "push through" in a.lower()
                   or "rally" in a.lower() or "enemy base" in a.lower()
                   or "visible enemy structures" in a.lower())
        and infer_action_family(a) == "ATTACK"
    )
    if attack_action is not None:
        return attack_action, "committed:noop_replaced_by_attack_refresh"

    # 2. Train Marine
    train_marine = _find(
        lambda a: "marine" in a.lower() and infer_action_family(a) == "TRAIN"
    )
    if train_marine is not None:
        return train_marine, "committed:noop_replaced_by_train_marine"

    # 3. Critical supply
    supply_left = int(context.get("supply_left", 0) or 0)
    pending_supply = int(context.get("pending_supply_depots", 0) or 0)
    committed_threshold = 4
    if profile and isinstance(profile, dict):
        committed_threshold = profile.get("supply", {}).get("committed_supply_left_threshold", 4)
    supply_action = _find(
        lambda a: "supply depot" in a.lower() and infer_action_family(a) == "BUILD"
    )
    if supply_left <= committed_threshold and pending_supply < 2 and supply_action is not None:
        return supply_action, "committed:noop_replaced_by_supply"

    # 4. Train SCV
    train_scv = _find(
        lambda a: "scv" in a.lower() and infer_action_family(a) == "TRAIN" and "scout" not in a.lower()
    )
    if train_scv is not None:
        return train_scv, "committed:noop_replaced_by_train_scv"

    # 5. Scout / rally refresh if available
    scout_action = _find(
        lambda a: ("scout" in a.lower() or "rally" in a.lower())
        and infer_action_family(a) in ("SCOUT", "ATTACK")
    )
    if scout_action is not None:
        return scout_action, "committed:noop_replaced_by_scout_refresh"

    return None