#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List

import matplotlib.pyplot as plt

from evaluate_local_modes import derive_reset_url, reset_and_wait
from run_local_strategy_eval import run_episode


ABLATION_CONFIGS: List[Dict[str, Any]] = [
    {
        "name": "threshold_6",
        "threshold_marines": 6,
        "timing_override_step": 320,
        "timing_override_min": 4,
    },
    {
        "name": "threshold_8",
        "threshold_marines": 8,
        "timing_override_step": 340,
        "timing_override_min": 5,
    },
    {
        "name": "threshold_10",
        "threshold_marines": 10,
        "timing_override_step": 360,
        "timing_override_min": 6,
    },
]


def summarize_config(config: Dict[str, Any], episodes: List[Dict[str, Any]]) -> Dict[str, Any]:
    wins = sum(1 for ep in episodes if bool(ep.get("win")))
    attack_positive = sum(1 for ep in episodes if float(ep.get("attack_action_count", 0.0) or 0.0) > 0.0)
    return {
        "name": config["name"],
        "threshold_marines": config["threshold_marines"],
        "timing_override_step": config["timing_override_step"],
        "timing_override_min": config["timing_override_min"],
        "episodes": len(episodes),
        "win_rate": wins / len(episodes) if episodes else 0.0,
        "attack_positive_rate": attack_positive / len(episodes) if episodes else 0.0,
        "average_attack_action_count": sum(float(ep.get("attack_action_count", 0.0) or 0.0) for ep in episodes) / len(episodes) if episodes else 0.0,
        "results": [
            {
                "episode_id": ep.get("episode_id"),
                "result": ep.get("result"),
                "win": ep.get("win"),
                "attack_action_count": ep.get("attack_action_count"),
                "attack_target_type_counts": ep.get("attack_target_type_counts", {}),
                "attack_fsm_stage_counts": ep.get("attack_fsm_stage_counts", {}),
                "score": ep.get("env_score_flat", {}).get("score"),
                "killed_value_units": ep.get("env_score_flat", {}).get("killed_value_units"),
            }
            for ep in episodes
        ],
    }


def render_chart(report: Dict[str, Any], out_png: Path) -> None:
    runs = list(report.get("runs") or [])
    if not runs:
        return
    labels = [str(run["name"]) for run in runs]
    x = list(range(len(labels)))
    width = 0.36
    win_rates = [float(run.get("win_rate", 0.0) or 0.0) for run in runs]
    attack_rates = [float(run.get("attack_positive_rate", 0.0) or 0.0) for run in runs]

    fig, ax = plt.subplots(figsize=(9, 5))
    ax.bar([idx - width / 2 for idx in x], win_rates, width=width, label="Win Rate", color="#4c78a8")
    ax.bar([idx + width / 2 for idx in x], attack_rates, width=width, label="Attack>0 Episode Rate", color="#f58518")
    ax.set_xticks(x)
    ax.set_xticklabels(labels)
    ax.set_ylim(0.0, 1.0)
    ax.set_ylabel("Rate")
    ax.set_title("Attack Threshold Ablation")
    ax.legend()
    fig.tight_layout()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=180)
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--episodes-per-config", type=int, default=3)
    parser.add_argument("--obs-url", type=str, default="http://127.0.0.1:9000/obs")
    parser.add_argument("--legal-actions-url", type=str, default="http://127.0.0.1:9000/legal_actions")
    parser.add_argument("--status-url", type=str, default="http://127.0.0.1:9000/status")
    parser.add_argument("--apply-url", type=str, default="http://127.0.0.1:9000/apply")
    parser.add_argument("--reset-url", type=str, default=None)
    parser.add_argument("--max-steps", type=int, default=60)
    parser.add_argument("--rag-db-path", type=str, default="")
    parser.add_argument("--rag-topk", type=int, default=3)
    parser.add_argument("--out-json", type=str, default=str(Path(__file__).resolve().parent / "benchmark_reports" / "attack_threshold_ablation.json"))
    parser.add_argument("--out-png", type=str, default=str(Path(__file__).resolve().parent / "benchmark_reports" / "attack_threshold_ablation.png"))
    args = parser.parse_args()

    reset_url = derive_reset_url(args.status_url, args.reset_url)
    report: Dict[str, Any] = {
        "episodes_per_config": args.episodes_per_config,
        "max_steps": args.max_steps,
        "runs": [],
    }

    for config in ABLATION_CONFIGS:
        episodes: List[Dict[str, Any]] = []
        for _ in range(args.episodes_per_config):
            reset_and_wait(reset_url, args.status_url)
            episodes.append(
                run_episode(
                    mode="attack_package_local",
                    obs_url=args.obs_url,
                    legal_actions_url=args.legal_actions_url,
                    status_url=args.status_url,
                    apply_url=args.apply_url,
                    max_steps=args.max_steps,
                    rag_db_path=args.rag_db_path or None,
                    rag_topk=args.rag_topk,
                    out_trace=None,
                    use_controller_gate=True,
                    attack_threshold_marines=config["threshold_marines"],
                    attack_timing_override_step=config["timing_override_step"],
                    attack_timing_override_min=config["timing_override_min"],
                )
            )
        report["runs"].append(summarize_config(config, episodes))

    out_json = Path(args.out_json)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    out_png = Path(args.out_png)
    render_chart(report, out_png)

    for run in report["runs"]:
        print(
            json.dumps(
                {
                    "name": run["name"],
                    "win_rate": run["win_rate"],
                    "attack_positive_rate": run["attack_positive_rate"],
                    "average_attack_action_count": run["average_attack_action_count"],
                },
                ensure_ascii=False,
            )
        )
    print(str(out_json))
    print(str(out_png))


if __name__ == "__main__":
    main()
