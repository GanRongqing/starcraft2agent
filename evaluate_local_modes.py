#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import statistics
import time
from pathlib import Path
from typing import Any, Dict, List

import matplotlib.pyplot as plt
import requests

from run_local_strategy_eval import run_episode, wait_until_ready


def post_json(url: str, payload: Dict[str, Any] | None = None, timeout: float = 30.0) -> Dict[str, Any]:
    r = requests.post(url, json=payload or {}, timeout=timeout)
    r.raise_for_status()
    data = r.json()
    if not isinstance(data, dict):
        raise ValueError(f"Expected dict from {url}, got {type(data)}")
    return data


def derive_reset_url(status_url: str, explicit_reset_url: str | None) -> str:
    if explicit_reset_url:
        return explicit_reset_url
    if status_url.endswith("/status"):
        return status_url[:-7] + "/reset"
    return status_url.rstrip("/") + "/reset"


def reset_and_wait(reset_url: str, status_url: str, timeout_s: float = 180.0) -> Dict[str, Any]:
    post_json(reset_url, {})
    start = time.time()
    last: Dict[str, Any] = {}
    while time.time() - start < timeout_s:
        last = wait_until_ready(status_url, timeout_s=30.0)
        if last.get("started") and not last.get("ended"):
            return last
        time.sleep(0.2)
    raise TimeoutError(f"Timed out waiting for reset on {reset_url}. Last status: {json.dumps(last, ensure_ascii=False)[:500]}")


def summarize_runs(mode: str, episodes: List[Dict[str, Any]]) -> Dict[str, Any]:
    scores = [float(ep.get("env_score_flat", {}).get("score", 0.0) or 0.0) for ep in episodes]
    spent = [float(ep.get("env_score_flat", {}).get("spent_minerals", 0.0) or 0.0) for ep in episodes]
    killed = [float(ep.get("env_score_flat", {}).get("killed_value_units", 0.0) or 0.0) for ep in episodes]
    killed_structures = [float(ep.get("killed_value_structures", 0.0) or 0.0) for ep in episodes]
    structure_pressure_steps = [float(ep.get("structure_pressure_steps", 0.0) or 0.0) for ep in episodes]
    repeated = [float(ep.get("repeated_action_rate_window3", 0.0) or 0.0) for ep in episodes]
    attacks = [float(ep.get("attack_action_count", 0.0) or 0.0) for ep in episodes]
    reached_enemy_base = sum(1 for ep in episodes if bool(ep.get("army_reached_enemy_base")))
    wins = sum(1 for ep in episodes if bool(ep.get("win")))
    finished = sum(1 for ep in episodes if bool(ep.get("ended")))
    attack_positive = sum(1 for ep in episodes if float(ep.get("attack_action_count", 0.0) or 0.0) > 0.0)

    def _avg_diag(key: str) -> float:
        vals = [float((ep.get("selection_diagnostics") or {}).get(key, 0.0) or 0.0) for ep in episodes]
        return sum(vals) / len(vals) if vals else 0.0

    def _avg_transit(key: str) -> float:
        vals = [float((ep.get("transit_diagnostics") or {}).get(key, 0.0) or 0.0) for ep in episodes]
        return sum(vals) / len(vals) if vals else 0.0

    transit_episodes = [ep for ep in episodes if bool((ep.get("transit_diagnostics") or {}).get("was_marching_this_episode"))]

    return {
        "mode": mode,
        "episodes": len(episodes),
        "win_rate": wins / len(episodes) if episodes else 0.0,
        "attack_positive_rate": attack_positive / len(episodes) if episodes else 0.0,
        "finished_rate": finished / len(episodes) if episodes else 0.0,
        "average_score": sum(scores) / len(scores) if scores else 0.0,
        "median_score": statistics.median(scores) if scores else 0.0,
        "average_spent_minerals": sum(spent) / len(spent) if spent else 0.0,
        "average_killed_value_units": sum(killed) / len(killed) if killed else 0.0,
        "average_killed_value_structures": sum(killed_structures) / len(killed_structures) if killed_structures else 0.0,
        "average_structure_pressure_steps": sum(structure_pressure_steps) / len(structure_pressure_steps) if structure_pressure_steps else 0.0,
        "army_reached_enemy_base_rate": reached_enemy_base / len(episodes) if episodes else 0.0,
        "average_repeated_action_rate_window3": sum(repeated) / len(repeated) if repeated else 0.0,
        "average_attack_action_count": sum(attacks) / len(attacks) if attacks else 0.0,
        # Negative trace aggregates: answers WHERE the pipeline broke
        "avg_push_through_eligible_steps": _avg_diag("push_through_eligible_steps"),
        "avg_push_through_selected_steps": _avg_diag("push_through_selected_steps"),
        "avg_push_through_not_in_adapter_steps": _avg_diag("push_through_not_in_adapter_steps"),
        "avg_push_through_controller_blocked_steps": _avg_diag("push_through_controller_blocked_steps"),
        "avg_attack_base_eligible_steps": _avg_diag("attack_base_eligible_steps"),
        "avg_attack_base_selected_steps": _avg_diag("attack_base_selected_steps"),
        "avg_attack_lock_active_steps": _avg_diag("attack_lock_active_steps"),
        "avg_defend_interrupt_during_commit_count": _avg_diag("defend_interrupt_during_commit_count"),
        # Transit controller aggregates (non-zero only when --forced-transit-control used)
        "transit_controller_episodes": len(transit_episodes),
        "transit_march_episode_rate": len(transit_episodes) / len(episodes) if episodes else 0.0,
        "avg_transit_march_steps": _avg_transit("march_steps"),
        "avg_transit_regroup_count": _avg_transit("regroup_count"),
        "avg_transit_detour_count": _avg_transit("detour_count"),
        "avg_transit_orderly_retreat_count": _avg_transit("orderly_retreat_count"),
        "avg_transit_enemy_contact_steps": _avg_transit("enemy_contact_during_transit_steps"),
        "avg_transit_base_siege_count": _avg_transit("base_siege_during_transit_count"),
        "avg_transit_survivors_on_base_contact": _avg_transit("survivors_on_base_contact"),
        "transit_base_contact_rate": (
            sum(1 for ep in episodes if int((ep.get("transit_diagnostics") or {}).get("survivors_on_base_contact", 0) or 0) > 0)
            / len(episodes)
        ) if episodes else 0.0,
        "transit_base_contact_after_regroup_rate": (
            sum(1 for ep in episodes if bool((ep.get("transit_diagnostics") or {}).get("base_contact_after_regroup")))
            / len(episodes)
        ) if episodes else 0.0,
        "results": [
            {
                "episode_id": ep.get("episode_id"),
                "result": ep.get("result"),
                "win": ep.get("win"),
                "ended": ep.get("ended"),
                "steps_executed": ep.get("steps_executed"),
                "last_game_time": ep.get("last_game_time"),
                "score": ep.get("env_score_flat", {}).get("score"),
                "spent_minerals": ep.get("env_score_flat", {}).get("spent_minerals"),
                "killed_value_units": ep.get("env_score_flat", {}).get("killed_value_units"),
                "killed_value_structures": ep.get("killed_value_structures"),
                "army_reached_enemy_base": ep.get("army_reached_enemy_base"),
                "first_enemy_base_contact_step": ep.get("first_enemy_base_contact_step"),
                "structure_pressure_steps": ep.get("structure_pressure_steps"),
                "attack_action_count": ep.get("attack_action_count"),
                "repeated_action_rate_window3": ep.get("repeated_action_rate_window3"),
                "push_through_eligible_steps": (ep.get("selection_diagnostics") or {}).get("push_through_eligible_steps"),
                "push_through_selected_steps": (ep.get("selection_diagnostics") or {}).get("push_through_selected_steps"),
                "push_through_not_in_adapter_steps": (ep.get("selection_diagnostics") or {}).get("push_through_not_in_adapter_steps"),
                "push_through_not_in_adapter_reasons": (ep.get("selection_diagnostics") or {}).get("push_through_not_in_adapter_reasons"),
                "attack_lock_active_steps": (ep.get("selection_diagnostics") or {}).get("attack_lock_active_steps"),
                # Transit per-episode summary
                "transit_stage_final": (ep.get("transit_diagnostics") or {}).get("current_transit_stage"),
                "transit_march_steps": (ep.get("transit_diagnostics") or {}).get("march_steps"),
                "transit_regroup_count": (ep.get("transit_diagnostics") or {}).get("regroup_count"),
                "transit_survivors_on_base_contact": (ep.get("transit_diagnostics") or {}).get("survivors_on_base_contact"),
                "transit_abort_reason": (ep.get("transit_diagnostics") or {}).get("transit_abort_reason"),
            }
            for ep in episodes
        ],
    }


def derive_png_path(out_json: str, explicit_png: str | None) -> Path:
    if explicit_png:
        return Path(explicit_png)
    target = Path(out_json)
    return target.with_suffix(".png")


def render_report_chart(report: Dict[str, Any], out_png: Path) -> None:
    runs = list(report.get("runs") or [])
    if not runs:
        return
    labels = [str(row.get("mode", "")) for row in runs]
    x = list(range(len(labels)))
    avg_scores = [float(row.get("average_score", 0.0) or 0.0) for row in runs]
    win_rates = [float(row.get("win_rate", 0.0) or 0.0) for row in runs]
    killed = [float(row.get("average_killed_value_units", 0.0) or 0.0) for row in runs]
    repeated = [float(row.get("average_repeated_action_rate_window3", 0.0) or 0.0) for row in runs]
    attack_counts = [float(row.get("average_attack_action_count", 0.0) or 0.0) for row in runs]

    colors = plt.get_cmap("tab10").colors
    fig, axes = plt.subplots(2, 2, figsize=(12, 8))
    fig.suptitle("SC2 Local Evaluation: Attack Package Comparison", fontsize=14)

    axes[0, 0].bar(x, avg_scores, color=[colors[idx % len(colors)] for idx in x])
    axes[0, 0].set_title("Average Score")
    axes[0, 0].set_xticks(x)
    axes[0, 0].set_xticklabels(labels, rotation=10)
    axes[0, 0].set_ylabel("Score")

    axes[0, 1].bar(x, win_rates, color=[colors[(idx + 2) % len(colors)] for idx in x])
    axes[0, 1].set_title("Win Rate")
    axes[0, 1].set_xticks(x)
    axes[0, 1].set_xticklabels(labels, rotation=10)
    axes[0, 1].set_ylim(0.0, 1.0)
    axes[0, 1].set_ylabel("Rate")

    width = 0.36
    axes[1, 0].bar([v - width / 2 for v in x], killed, width=width, label="Avg killed value", color="#eeca3b")
    axes[1, 0].bar([v + width / 2 for v in x], attack_counts, width=width, label="Avg attack count", color="#b279a2")
    axes[1, 0].set_title("Combat Output")
    axes[1, 0].set_xticks(x)
    axes[1, 0].set_xticklabels(labels, rotation=10)
    axes[1, 0].legend()

    axes[1, 1].bar(x, repeated, color=[colors[(idx + 5) % len(colors)] for idx in x])
    axes[1, 1].set_title("Repeated Action Rate (window=3)")
    axes[1, 1].set_xticks(x)
    axes[1, 1].set_xticklabels(labels, rotation=10)
    axes[1, 1].set_ylim(0.0, max(1.0, max(repeated) + 0.1 if repeated else 1.0))
    axes[1, 1].set_ylabel("Rate")

    fig.tight_layout(rect=(0, 0, 1, 0.96))
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=180)
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--modes",
        type=str,
        default="naive_local,naive_rag_local",
        help="Comma-separated list. Also accepts: forced_objective_diagnostic, attack_package_local.",
    )
    parser.add_argument("--episodes-per-mode", type=int, default=2)
    parser.add_argument("--obs-url", type=str, default="http://127.0.0.1:9000/obs")
    parser.add_argument("--legal-actions-url", type=str, default="http://127.0.0.1:9000/legal_actions")
    parser.add_argument("--status-url", type=str, default="http://127.0.0.1:9000/status")
    parser.add_argument("--apply-url", type=str, default="http://127.0.0.1:9000/apply")
    parser.add_argument("--reset-url", type=str, default=None)
    parser.add_argument("--max-steps", type=int, default=80)
    parser.add_argument("--rag-db-path", type=str, default="")
    parser.add_argument("--rag-topk", type=int, default=3)
    parser.add_argument("--disable-controller-gate", action="store_true")
    parser.add_argument("--attack-threshold-marines", type=int, default=6)
    parser.add_argument("--attack-timing-override-step", type=int, default=320)
    parser.add_argument("--attack-timing-override-min", type=int, default=4)
    # forced_objective_diagnostic: army threshold before forcing attack commitment
    parser.add_argument("--forced-commit-threshold", type=int, default=3)
    parser.add_argument(
        "--out-json",
        type=str,
        default=str(Path(__file__).resolve().parent / "benchmark_reports" / "naive_vs_rag_local_eval.json"),
    )
    parser.add_argument("--out-png", type=str, default=None)
    args = parser.parse_args()

    reset_url = derive_reset_url(args.status_url, args.reset_url)
    modes = [item.strip() for item in args.modes.split(",") if item.strip()]
    report: Dict[str, Any] = {
        "modes": modes,
        "episodes_per_mode": args.episodes_per_mode,
        "max_steps": args.max_steps,
        "controller_gate_enabled": not args.disable_controller_gate,
        "runs": [],
    }

    for mode in modes:
        mode_runs: List[Dict[str, Any]] = []
        for _ in range(args.episodes_per_mode):
            reset_and_wait(reset_url, args.status_url)
            summary = run_episode(
                mode=mode,
                obs_url=args.obs_url,
                legal_actions_url=args.legal_actions_url,
                status_url=args.status_url,
                apply_url=args.apply_url,
                max_steps=args.max_steps,
                rag_db_path=args.rag_db_path or None,
                rag_topk=args.rag_topk,
                out_trace=None,
                use_controller_gate=not args.disable_controller_gate,
                attack_threshold_marines=args.attack_threshold_marines,
                attack_timing_override_step=args.attack_timing_override_step,
                attack_timing_override_min=args.attack_timing_override_min,
                forced_commit_threshold=args.forced_commit_threshold,
            )
            mode_runs.append(summary)
        report["runs"].append(summarize_runs(mode, mode_runs))

    target = Path(args.out_json)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    png_target = derive_png_path(args.out_json, args.out_png)
    render_report_chart(report, png_target)

    for row in report["runs"]:
        print(
            json.dumps(
                {
                    "mode": row["mode"],
                    "episodes": row["episodes"],
                    "win_rate": row["win_rate"],
                    "attack_positive_rate": row["attack_positive_rate"],
                    "finished_rate": row["finished_rate"],
                    "average_score": row["average_score"],
                    "average_spent_minerals": row["average_spent_minerals"],
                    "average_killed_value_units": row["average_killed_value_units"],
                    "average_killed_value_structures": row["average_killed_value_structures"],
                    "average_structure_pressure_steps": row["average_structure_pressure_steps"],
                    "army_reached_enemy_base_rate": row["army_reached_enemy_base_rate"],
                    "average_attack_action_count": row["average_attack_action_count"],
                    "average_repeated_action_rate_window3": row["average_repeated_action_rate_window3"],
                    # Negative trace summary
                    "avg_push_through_eligible_steps": row.get("avg_push_through_eligible_steps"),
                    "avg_push_through_selected_steps": row.get("avg_push_through_selected_steps"),
                    "avg_push_through_not_in_adapter_steps": row.get("avg_push_through_not_in_adapter_steps"),
                    "avg_attack_lock_active_steps": row.get("avg_attack_lock_active_steps"),
                    "avg_defend_interrupt_during_commit_count": row.get("avg_defend_interrupt_during_commit_count"),
                },
                ensure_ascii=False,
            )
        )
    print(str(target))
    print(str(png_target))


if __name__ == "__main__":
    main()
