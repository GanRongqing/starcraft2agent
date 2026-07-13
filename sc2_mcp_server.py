from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

from mcp.server.fastmcp import FastMCP

from sc2_skills import (
    ADAPTER_BASE,
    STARWM_BASE,
    STARWM_MODEL,
    apply_action,
    get_strategy_retrieval,
    get_derived_signals,
    get_env_score,
    get_legal_actions,
    get_obs_runtime,
    get_obs_verbose,
    get_recent_events,
    get_resource_snapshot,
    get_status,
    reset_game,
    rerank_candidate_predictions,
    score_future_state,
    simulate_candidates,
    validate_action,
    wait_for_macro_step,
)

mcp = FastMCP("sc2-agent-enhanced")


# =========================
# Models
# =========================

class MacroAction(BaseModel):
    op: Optional[str] = Field(default=None, description="Canonical adapter op, e.g. train_scv / build_supply_depot / scout_with_scv / no_op")
    action_type: Optional[str] = Field(default=None, description="Optional high-level action type")
    action_text: Optional[str] = Field(default=None, description="Human-readable action text")
    target: Optional[str] = Field(default=None, description="Optional action target")


class ObservationRequest(BaseModel):
    profile: Literal["runtime", "verbose"] = Field(default="runtime")


class ValidateActionRequest(BaseModel):
    action_text: str = Field(description="Action text to check against the current legal action set")


class WaitRequest(BaseModel):
    timeout_s: float = Field(default=20.0, ge=0.1, le=300.0)
    poll_interval_s: float = Field(default=0.2, ge=0.05, le=10.0)


class CandidateSimulationRequest(BaseModel):
    obs_text: Optional[str] = Field(default=None, description="If omitted, the server fetches the current observation.")
    actions: List[str] = Field(default_factory=list, description="Candidate action texts to simulate")
    obs_profile: Literal["runtime", "verbose"] = Field(default="runtime")


class CandidateScoringRequest(BaseModel):
    predicted_observations: List[str] = Field(default_factory=list, description="Predicted future observations to score")


class ExecuteStepRequest(BaseModel):
    action: MacroAction
    wait: bool = Field(default=True, description="Whether to wait for one macro step after queueing the action")
    timeout_s: float = Field(default=20.0, ge=0.1, le=300.0)
    poll_interval_s: float = Field(default=0.2, ge=0.05, le=10.0)


class RankCandidatesRequest(BaseModel):
    actions: List[str] = Field(default_factory=list, description="Candidate action texts")
    obs_profile: Literal["runtime", "verbose"] = Field(default="runtime")
    return_predictions: bool = Field(default=True)


class ToolCatalogItem(BaseModel):
    name: str
    category: str
    summary: str


# =========================
# Internal helpers
# =========================

TOOL_CATALOG: List[ToolCatalogItem] = [
    ToolCatalogItem(name="skill_healthcheck", category="infra", summary="Ping adapter and expose configured endpoints"),
    ToolCatalogItem(name="skill_get_status", category="env", summary="Current SC2 adapter status"),
    ToolCatalogItem(name="skill_get_observation", category="env", summary="Fetch runtime or verbose observation"),
    ToolCatalogItem(name="skill_get_legal_actions", category="env", summary="Fetch current legal macro actions"),
    ToolCatalogItem(name="skill_validate_action", category="env", summary="Validate one action text against current legal actions"),
    ToolCatalogItem(name="skill_get_resource_snapshot", category="env", summary="Fetch compact resource snapshot"),
    ToolCatalogItem(name="skill_get_derived_signals", category="env", summary="Fetch compact derived state signals"),
    ToolCatalogItem(name="skill_get_recent_events", category="env", summary="Fetch recent environment events"),
    ToolCatalogItem(name="skill_get_strategy_retrieval", category="strategy", summary="Retrieve relevant strategic memory snippets from the local vector DB"),
    ToolCatalogItem(name="skill_get_env_score", category="env", summary="Fetch environment score summary"),
    ToolCatalogItem(name="skill_apply_action", category="env", summary="Queue one macro action"),
    ToolCatalogItem(name="skill_reset_game", category="env", summary="Request a fresh SC2 episode without restarting the service"),
    ToolCatalogItem(name="skill_wait_for_macro_step", category="env", summary="Wait until current macro step finishes"),
    ToolCatalogItem(name="skill_execute_macro_step", category="env", summary="Queue one action and optionally wait"),
    ToolCatalogItem(name="skill_simulate_candidates", category="world_model", summary="Use StarWM to simulate candidate actions"),
    ToolCatalogItem(name="skill_score_future_state", category="world_model", summary="Score one predicted future observation"),
    ToolCatalogItem(name="skill_score_candidate_batch", category="world_model", summary="Score a batch of predicted futures"),
    ToolCatalogItem(name="skill_rank_candidates", category="decision", summary="Simulate + score + rank candidate actions"),
]


def _fetch_observation(profile: str) -> str:
    if profile == "verbose":
        return get_obs_verbose()
    return get_obs_runtime()


def _rank_predictions(actions: List[str], predictions: List[str]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for action_text, pred in zip(actions, predictions):
        score = score_future_state(pred)
        rows.append({
            "action_text": action_text,
            "predicted_obs": pred,
            "score": score.get("total_score", 0.0),
            "score_detail": score,
        })
    rows.sort(key=lambda x: x["score"], reverse=True)
    return rows


# =========================
# Tools
# =========================

@mcp.tool()
def skill_healthcheck() -> Dict[str, Any]:
    """Return configured endpoints and a live status ping."""
    status = get_status()
    return {
        "ok": True,
        "adapter_base": ADAPTER_BASE,
        "starwm_base": STARWM_BASE,
        "starwm_model": STARWM_MODEL,
        "adapter_live": True,
        "status": status,
    }


@mcp.tool()
def skill_list_tools() -> List[Dict[str, Any]]:
    """Return a simple catalog of the SC2 MCP tools."""
    return [item.model_dump() for item in TOOL_CATALOG]


@mcp.tool()
def skill_get_status() -> Dict[str, Any]:
    """Return current SC2 adapter status."""
    return get_status()


@mcp.tool()
def skill_get_observation(req: ObservationRequest) -> str:
    """Fetch runtime or verbose observation text."""
    return _fetch_observation(req.profile)


@mcp.tool()
def skill_get_legal_actions() -> List[str]:
    """Return current legal macro actions."""
    return get_legal_actions()


@mcp.tool()
def skill_validate_action(req: ValidateActionRequest) -> Dict[str, Any]:
    """Validate one action text against the current legal action list."""
    return validate_action(req.action_text)


@mcp.tool()
def skill_get_resource_snapshot() -> Dict[str, Any]:
    """Return compact resource snapshot."""
    return get_resource_snapshot()


@mcp.tool()
def skill_get_derived_signals() -> Dict[str, Any]:
    """Return compact derived state signals."""
    return get_derived_signals()


@mcp.tool()
def skill_get_recent_events() -> List[str]:
    """Return recent environment events."""
    return get_recent_events()


@mcp.tool()
def skill_get_strategy_retrieval(req: CandidateSimulationRequest) -> Dict[str, Any]:
    """Retrieve RAG strategy memory for the current observation and action set."""
    obs_text = req.obs_text or _fetch_observation(req.obs_profile)
    return get_strategy_retrieval(obs_text, legal_actions=req.actions)


@mcp.tool()
def skill_get_env_score() -> Dict[str, Any]:
    """Return environment score summary and flat metrics."""
    return get_env_score()


@mcp.tool()
def skill_apply_action(action: MacroAction) -> Dict[str, Any]:
    """Queue one macro action into the adapter."""
    return apply_action(action.model_dump(exclude_none=True))


@mcp.tool()
def skill_reset_game() -> Dict[str, Any]:
    """Request that the adapter end the current episode and start a fresh one."""
    return reset_game()


@mcp.tool()
def skill_wait_for_macro_step(req: WaitRequest) -> Dict[str, Any]:
    """Wait until one macro step finishes or timeout is reached."""
    return wait_for_macro_step(timeout_s=req.timeout_s, poll_interval_s=req.poll_interval_s)


@mcp.tool()
def skill_execute_macro_step(req: ExecuteStepRequest) -> Dict[str, Any]:
    """
    Queue one action and optionally wait for the macro step to complete.
    This is a convenient composite environment skill.
    """
    queued = apply_action(req.action.model_dump(exclude_none=True))
    out: Dict[str, Any] = {
        "queued_result": queued,
        "waited": False,
    }
    if req.wait:
        waited = wait_for_macro_step(timeout_s=req.timeout_s, poll_interval_s=req.poll_interval_s)
        out["waited"] = True
        out["wait_result"] = waited
    return out


@mcp.tool()
def skill_simulate_candidates(req: CandidateSimulationRequest) -> Dict[str, Any]:
    """
    Use StarWM to predict future observations for candidate actions.
    """
    obs_text = req.obs_text or _fetch_observation(req.obs_profile)
    return simulate_candidates(obs_text, req.actions)


@mcp.tool()
def skill_score_future_state(pred_obs: str) -> Dict[str, Any]:
    """Score one predicted future observation."""
    return score_future_state(pred_obs)


@mcp.tool()
def skill_score_candidate_batch(req: CandidateScoringRequest) -> Dict[str, Any]:
    """
    Score a batch of predicted future observations.
    """
    rows = []
    for idx, pred in enumerate(req.predicted_observations):
        score = score_future_state(pred)
        rows.append({
            "index": idx,
            "score": score.get("total_score", 0.0),
            "score_detail": score,
        })
    rows.sort(key=lambda x: x["score"], reverse=True)
    return {
        "count": len(rows),
        "ranked_scores": rows,
    }


@mcp.tool()
def skill_rank_candidates(req: RankCandidatesRequest) -> Dict[str, Any]:
    """
    Composite decision helper:
    - fetch obs (runtime/verbose)
    - simulate candidate actions with StarWM
    - score each predicted future
    - return a ranked candidate list
    """
    obs_text = _fetch_observation(req.obs_profile)
    sim = simulate_candidates(obs_text, req.actions)
    reranked = rerank_candidate_predictions(
        obs_text,
        sim.get("predictions", []),
        legal_actions=req.actions,
    )
    ranked = reranked.get("ranked_candidates", [])

    out: Dict[str, Any] = {
        "obs_profile": req.obs_profile,
        "candidate_count": len(req.actions),
        "strategy_context": reranked.get("context", {}),
        "strategy_retrieved": reranked.get("retrieved", {}),
        "ranked_candidates": [
            {
                "action_text": row["action_text"],
                "score": row["composite_score"],
                "base_score": row.get("base_score", row.get("score", 0.0)),
                "strategy_bonus": row.get("strategy_bonus", 0.0),
                "strategy_reasons": row.get("strategy_reasons", []),
                "score_detail": row["score_detail"],
            }
            for row in ranked
        ],
    }
    if req.return_predictions:
        out["predictions"] = ranked
    return out


# =========================
# Resources
# =========================

@mcp.resource("sc2://status")
def resource_status() -> str:
    return str(get_status())


@mcp.resource("sc2://obs/runtime")
def resource_obs_runtime() -> str:
    return get_obs_runtime()


@mcp.resource("sc2://obs/verbose")
def resource_obs_verbose() -> str:
    return get_obs_verbose()


@mcp.resource("sc2://legal-actions")
def resource_legal_actions() -> str:
    return "\n".join(get_legal_actions())


@mcp.resource("sc2://reset-help")
def resource_reset_help() -> str:
    return "Call skill_reset_game to request a fresh episode. The adapter will end the current game if needed and start a new one without restarting the service."


@mcp.resource("sc2://resources")
def resource_resources() -> str:
    return str(get_resource_snapshot())


@mcp.resource("sc2://derived-signals")
def resource_derived_signals() -> str:
    return str(get_derived_signals())


@mcp.resource("sc2://recent-events")
def resource_recent_events() -> str:
    return "\n".join(get_recent_events())


@mcp.resource("sc2://env-score")
def resource_env_score() -> str:
    return str(get_env_score())


@mcp.resource("sc2://tool-catalog")
def resource_tool_catalog() -> str:
    return "\n".join([f"{x.name} [{x.category}] - {x.summary}" for x in TOOL_CATALOG])


if __name__ == "__main__":
    mcp.run()
