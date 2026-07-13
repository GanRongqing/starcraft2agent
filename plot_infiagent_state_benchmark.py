#!/usr/bin/env python3
from __future__ import annotations

import json
from pathlib import Path

import matplotlib.pyplot as plt


ROOT = Path(__file__).resolve().parent
BENCHMARK_JSON = ROOT / "benchmark_reports" / "infiagent_state_benchmark.json"
OUT_PNG = ROOT / "benchmark_reports" / "infiagent_state_benchmark.png"
OUT_SVG = ROOT / "benchmark_reports" / "infiagent_state_benchmark.svg"


def main() -> None:
    payload = json.loads(BENCHMARK_JSON.read_text(encoding="utf-8"))

    before_tokens = int(payload.get("actual_runner_prompt_before_tokens_est", 0))
    after_tokens = int(payload.get("actual_runner_prompt_after_tokens_est", 0))
    delta_ratio = float(payload.get("actual_runner_prompt_delta_ratio", 0.0))

    paired = list(((payload.get("online_latency_benchmark") or {}).get("paired_summary") or []))
    history_steps = [int(row["history_steps"]) for row in paired]
    full_latency = [float(row["full_history_elapsed_ms_mean"]) for row in paired]
    state_latency = [float(row["state_snapshot_elapsed_ms_mean"]) for row in paired]
    improvement = [float(row["latency_improvement_ratio"]) * 100.0 for row in paired]

    plt.style.use("seaborn-v0_8-whitegrid")
    fig = plt.figure(figsize=(15, 8), dpi=160)
    gs = fig.add_gridspec(2, 2, height_ratios=[1.0, 1.05], hspace=0.32, wspace=0.24)

    ax1 = fig.add_subplot(gs[0, 0])
    bars = ax1.bar(
        ["Before", "After"],
        [before_tokens, after_tokens],
        color=["#d97706", "#0f766e"],
        width=0.58,
    )
    ax1.set_title("Actual Runner Prompt Size")
    ax1.set_ylabel("Estimated Tokens")
    ax1.set_ylim(0, max(before_tokens, after_tokens) * 1.28 if max(before_tokens, after_tokens) else 1)
    for bar, value in zip(bars, [before_tokens, after_tokens]):
        ax1.text(
            bar.get_x() + bar.get_width() / 2.0,
            bar.get_height() + max(before_tokens, after_tokens) * 0.03,
            f"{value}",
            ha="center",
            va="bottom",
            fontsize=10,
            fontweight="bold",
        )
    ax1.text(
        0.5,
        max(before_tokens, after_tokens) * 1.12,
        f"Snapshot-first prompt: -{delta_ratio * 100.0:.1f}%",
        ha="center",
        va="center",
        fontsize=11,
        color="#0f766e",
        fontweight="bold",
    )

    ax2 = fig.add_subplot(gs[0, 1])
    ax2.plot(history_steps, full_latency, marker="o", linewidth=2.2, color="#b91c1c", label="Full history")
    ax2.plot(history_steps, state_latency, marker="o", linewidth=2.2, color="#0f766e", label="State snapshot")
    ax2.set_title("Online Latency vs. History Length")
    ax2.set_xlabel("History Steps")
    ax2.set_ylabel("Latency (ms)")
    ax2.legend(frameon=True)
    for x, y in zip(history_steps, state_latency):
        ax2.text(x, y - 55, f"{y:.0f}", ha="center", va="top", fontsize=9, color="#0f766e")

    ax3 = fig.add_subplot(gs[1, :])
    bars3 = ax3.bar(
        [str(x) for x in history_steps],
        improvement,
        color=["#0f766e" if val >= 10 else "#2563eb" for val in improvement],
        width=0.55,
    )
    ax3.set_title("Latency Improvement from State-Centric Prompt")
    ax3.set_xlabel("History Steps")
    ax3.set_ylabel("Improvement (%)")
    ax3.axhline(0.0, color="#64748b", linewidth=1.0)
    ax3.set_ylim(0, max(improvement) * 1.3 if improvement else 1)
    for bar, value in zip(bars3, improvement):
        ax3.text(
            bar.get_x() + bar.get_width() / 2.0,
            bar.get_height() + max(improvement) * 0.04,
            f"{value:.1f}%",
            ha="center",
            va="bottom",
            fontsize=10,
            fontweight="bold",
        )

    fig.suptitle("InfiAgent-Style State Externalization Benchmark", fontsize=16, fontweight="bold", y=0.98)
    fig.text(
        0.5,
        0.015,
        "Source: benchmark_reports/infiagent_state_benchmark.json | Model: qwen-plus | Endpoint: DashScope Intl (Singapore)",
        ha="center",
        va="bottom",
        fontsize=9,
        color="#475569",
    )

    OUT_PNG.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT_PNG, bbox_inches="tight")
    fig.savefig(OUT_SVG, bbox_inches="tight")
    plt.close(fig)
    print(OUT_PNG)
    print(OUT_SVG)


if __name__ == "__main__":
    main()
