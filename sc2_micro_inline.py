"""Inline stutter-step micro for pysc2 — zero external dependencies."""
MARINE = 48; HELLION = 56; MARAUDER = 49; HELLBAT = 57
ZERGLING = 104; QUEEN = 106; ROACH = 110; BANELING = 111; ULTRALISK = 115
HYDRALISK = 108; SPINE = 136; SPORE = 137; DRONE = 103
_KITE = {HELLION: 5.0, HELLBAT: 4.0, MARINE: 3.0, MARAUDER: 3.5}
_DK = 4.0; _RET = 3.0
_MELEE = {ZERGLING, BANELING, ULTRALISK, ROACH, DRONE}

def _dist(a, b):
    return ((a.pos.x - b.pos.x)**2 + (a.pos.y - b.pos.y)**2)**0.5

def execute(obs, army, enemies, structs):
    """Stutter-step kite: attack when weapon ready, retreat when melee near."""
    all_e = list(enemies) + list(structs)
    if not army or not all_e:
        return obs
    from pysc2.lib import actions as A
    for u in army:
        safe = _KITE.get(u.unit_type, _DK)
        ready = getattr(u, "weapon_cooldown", 0) <= 0
        near = None; nd = float("inf")
        for e in enemies:
            if e.unit_type in _MELEE:
                d = _dist(u, e)
                if d < nd: nd = d; near = e
        if ready:
            tgt = None
            for pri in ([QUEEN], [ZERGLING, ROACH, HYDRALISK, BANELING, ULTRALISK], [SPINE, SPORE]):
                f = [e for e in all_e if e.unit_type in pri]
                if f: tgt = min(f, key=lambda e: _dist(u, e)); break
            if not tgt: tgt = min(all_e, key=lambda e: _dist(u, e))
            obs = obs.raw_step(A.RAW_FUNCTIONS.Attack_unit("now", tgt.tag))
        elif near and nd < safe:
            dx = u.pos.x - near.pos.x; dy = u.pos.y - near.pos.y
            d = max((dx*dx+dy*dy)**0.5, 0.01)
            nx = int(u.pos.x + dx/d * _RET)
            ny = int(u.pos.y + dy/d * _RET)
            obs = obs.raw_step(A.RAW_FUNCTIONS.Move_pt("now", (nx, ny)))
    return obs
