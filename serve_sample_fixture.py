#!/usr/bin/env python3

import json
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import PlainTextResponse


ROOT = Path(__file__).resolve().parent
OBS_TEXT = (ROOT / "sample_obs.txt").read_text(encoding="utf-8")
LEGAL_ACTIONS = [
    "Do nothing for one macro step",
    "Train 1 SCV at an idle Command Center",
    "Build 1 Supply Depot near the main base",
    "Build 1 Barracks near the main base",
    "Train 1 Marine at an idle Barracks",
    "Attack the enemy start location with the standing army",
    "Send 1 SCV to scout the enemy start location",
]
STATUS = {
    "resource_snapshot": {
        "minerals": 380,
        "vespene": 128,
        "supply_used": 54,
        "supply_cap": 62,
        "supply_left": 8,
        "workers": 36,
        "army_supply": 18,
        "townhalls": 1,
        "idle_townhalls": 1,
    },
    "derived_signals": {
        "supply_block_risk": "low",
        "worker_production_idle": True,
        "can_afford_scv": True,
        "can_afford_supply_depot": True,
        "enemy_visible_total": 1,
        "enemy_army_visible": 1,
        "enemy_near_base": False,
        "under_attack_now": False,
        "defense_urgency": "medium",
        "pending_supply_depots": 0,
        "pending_barracks": 0,
        "scvs_pending": 0,
        "marines_pending": 1,
        "mineral_float_high": False,
        "gas_float_high": False,
        "need_more_barracks": True,
        "army_ready_to_attack": True,
    },
    "recent_events": [
        "iter=120 t=8:50 | sample_fixture_loaded",
        "iter=120 t=8:50 | one_enemy_zergling_visible",
    ],
}

app = FastAPI()


@app.get("/obs", response_class=PlainTextResponse)
def obs() -> str:
    return OBS_TEXT


@app.get("/legal_actions")
def legal_actions():
    return LEGAL_ACTIONS


@app.get("/status")
def status():
    return STATUS


@app.post("/apply")
def apply(payload: dict):
    action = payload.get("action", {})
    return {
        "ok": True,
        "accepted": True,
        "action": action,
        "obs_text": OBS_TEXT,
        "note": "sample fixture does not advance state",
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=9100)
