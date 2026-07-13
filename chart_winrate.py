#!/usr/bin/env python3
"""Generate SC2 Agent win rate and benchmark charts (English labels)."""

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import Patch

# ── Style ──────────────────────────────────────────────────
plt.rcParams.update({
    "font.family": "sans-serif",
    "font.size": 11,
    "axes.titlesize": 13,
    "axes.labelsize": 11,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.grid": True,
    "grid.alpha": 0.3,
    "figure.dpi": 150,
})

OUT = "/home/coder/sc2agent/benchmark_reports/"

# ═══════════════════════════════════════════════════════════════
# Chart 1 — Win Rate by Strategy  (Bar)
# ═══════════════════════════════════════════════════════════════
fig1, ax1 = plt.subplots(figsize=(10, 5.5))

strategies = [
    "48 Marine\n(hard_marine_flood_v1)",
    "46 Marine",
    "56 Marine",
    "48M +\nHellion",
    "48M +\nEBay/IW1",
    "48M +\nMarauder",
    "Regroup\nMode",
]
winrates = [50, 20, 0, 0, 0, 0, 0]
games = [20, 5, 3, 3, 3, 3, 3]
colors = ["#2ecc71" if w >= 50 else "#e74c3c" if w == 0 else "#f39c12"
          for w in winrates]

bars = ax1.bar(strategies, winrates, color=colors, edgecolor="white", linewidth=0.8)
for bar, wr, gm in zip(bars, winrates, games):
    y = bar.get_height()
    ax1.text(bar.get_x() + bar.get_width() / 2, y + 1.5,
             f"{wr}%  ({gm} games)", ha="center", va="bottom", fontsize=10, fontweight="bold")

ax1.set_ylabel("Win Rate (%)")
ax1.set_title("SC2 Agent — Win Rate by Strategy  (vs Hard Zerg)", fontweight="bold")
ax1.set_ylim(0, 65)

legend_elements = [
    Patch(facecolor="#2ecc71", label="Best (50%)"),
    Patch(facecolor="#f39c12", label="20% (army too thin)"),
    Patch(facecolor="#e74c3c", label="0%  (timing lost / tech cost)"),
]
ax1.legend(handles=legend_elements, loc="upper right", fontsize=9)

fig1.tight_layout()
path1 = OUT + "chart_winrate_by_strategy.png"
fig1.savefig(path1)
print(f"Saved: {path1}")

# ═══════════════════════════════════════════════════════════════
# Chart 2 — Decision Accuracy by Layer
# ═══════════════════════════════════════════════════════════════
fig2, ax2 = plt.subplots(figsize=(7, 5))

layers = ["Working Memory\n(wm_accuracy)", "Strategy\n(strategy_accuracy)",
          "Hierarchy\n(hierarchy_accuracy)"]
acc = [50, 83.3, 83.3]
colors2 = ["#e74c3c", "#3498db", "#2ecc71"]

bars2 = ax2.bar(layers, acc, color=colors2, edgecolor="white", linewidth=0.8, width=0.5)
for bar, a in zip(bars2, acc):
    ax2.text(bar.get_x() + bar.get_width() / 2, a + 1.5, f"{a}%",
             ha="center", va="bottom", fontsize=13, fontweight="bold")

ax2.set_ylabel("Accuracy (%)")
ax2.set_title("SC2 Agent — Offline Decision Accuracy by Layer", fontweight="bold")
ax2.set_ylim(0, 100)
ax2.axhline(y=50, color="gray", linestyle="--", linewidth=0.8, alpha=0.5, label="Random baseline")
ax2.legend(fontsize=9)

fig2.tight_layout()
path2 = OUT + "chart_decision_accuracy.png"
fig2.savefig(path2)
print(f"Saved: {path2}")

# ═══════════════════════════════════════════════════════════════
# Chart 3 — Attack Package Benchmark: Score Progression (v2 -> v11)
# ═══════════════════════════════════════════════════════════════
fig3, ax3 = plt.subplots(figsize=(10, 5))

versions = list(range(2, 12))
labels_v = [f"v{v}" for v in versions]
avg_scores = [6535, 6762, 6535, 5762, 4807, 5923, 4685, 4803, 5281, 5333]
median_scores = [6220, 6435, 6220, 5790, 4695, 6345, 4415, 4640, 5400, 5190]
max_scores = [7450, 7650, 7450, 5885, 5175, 6495, 5290, 5650, 5810, 5950]
min_scores = [5935, 6200, 5935, 5610, 4550, 4930, 4350, 4120, 4810, 4860]

ax3.fill_between(range(len(versions)), min_scores, max_scores, alpha=0.15, color="#3498db")
ax3.plot(versions, avg_scores, "o-", color="#3498db", linewidth=2, markersize=8, label="avg score")
ax3.plot(versions, median_scores, "s--", color="#e74c3c", linewidth=1.5, markersize=6, label="median score")
ax3.set_xticks(versions)
ax3.set_xticklabels(labels_v)
ax3.set_ylabel("Score")
ax3.set_title("SC2 Agent — Attack Package Benchmark Scores (v2 -> v11)", fontweight="bold")
ax3.legend(fontsize=9)
ax3.set_ylim(3500, 8500)

# Annotate dip & recovery
ax3.annotate("Dip: low point", xy=(6, 4807), xytext=(5, 4100),
            arrowprops=dict(arrowstyle="->", color="gray"), fontsize=9, color="#e74c3c")
ax3.annotate("Recovery", xy=(10, 5333), xytext=(8.5, 5650),
            arrowprops=dict(arrowstyle="->", color="gray"), fontsize=9, color="#2ecc71")

fig3.tight_layout()
path3 = OUT + "chart_attack_package_scores.png"
fig3.savefig(path3)
print(f"Saved: {path3}")

# ═══════════════════════════════════════════════════════════════
# Chart 4 — Threshold Ablation
# ═══════════════════════════════════════════════════════════════
fig4, ax4 = plt.subplots(figsize=(8, 5))

thr_labels = ["6 Marines\n(step 320, min 4)", "8 Marines\n(step 340, min 5)", "10 Marines\n(step 360, min 6)"]
avg_scores_abl = [6038, 6095, 5870]
colors_abl = ["#e74c3c", "#f39c12", "#3498db"]

x = np.arange(len(thr_labels))
bars4 = ax4.bar(x, avg_scores_abl, color=colors_abl, edgecolor="white", linewidth=0.8, width=0.45)
for bar, s in zip(bars4, avg_scores_abl):
    ax4.text(bar.get_x() + bar.get_width() / 2, s + 50, str(s),
             ha="center", fontsize=12, fontweight="bold")
ax4.set_xticks(x)
ax4.set_xticklabels(thr_labels, fontsize=10)
ax4.set_ylabel("Average Score")
ax4.set_title("SC2 Agent — Attack Threshold Ablation", fontweight="bold")
ax4.set_ylim(5000, 6800)

ax4.annotate("attack_action_count = 0\n(never attacked)",
             xy=(0, 6038), xytext=(0.7, 6550),
             arrowprops=dict(arrowstyle="->", color="gray"),
             fontsize=9, color="#e74c3c", ha="center")

fig4.tight_layout()
path4 = OUT + "chart_threshold_ablation.png"
fig4.savefig(path4)
print(f"Saved: {path4}")

# ═══════════════════════════════════════════════════════════════
# Chart 5 — Comprehensive Dashboard  (6 panels)
# ═══════════════════════════════════════════════════════════════
fig5 = plt.figure(figsize=(15, 10))

# A: Win Rate (spanning left column)
ax_a = fig5.add_subplot(2, 3, (1, 4))
strategies_short = ["48M", "46M", "56M", "48M+\nHell", "48M+\nEBay", "48M+\nMau", "Regroup"]
wr = [50, 20, 0, 0, 0, 0, 0]
colors_a = ["#2ecc71", "#f39c12", "#e74c3c", "#e74c3c", "#e74c3c", "#e74c3c", "#e74c3c"]
bars_a = ax_a.barh(strategies_short, wr, color=colors_a, edgecolor="white", linewidth=0.8)
for bar, w, g in zip(bars_a, wr, games):
    ax_a.text(bar.get_width() + 1.5, bar.get_y() + bar.get_height() / 2,
              f"{w}% ({g}g)", va="center", fontsize=9, fontweight="bold")
ax_a.set_xlim(0, 68)
ax_a.set_title("A. Win Rate by Strategy (vs Hard Zerg)", fontweight="bold")
ax_a.axvline(x=50, color="gray", linestyle="--", alpha=0.4)

# B: Decision Accuracy
ax_b = fig5.add_subplot(2, 3, 2)
layers_b = ["WM", "Strategy", "Hierarchy"]
acc_b = [50, 83.3, 83.3]
colors_b = ["#e74c3c", "#3498db", "#2ecc71"]
bars_b = ax_b.bar(layers_b, acc_b, color=colors_b, edgecolor="white", width=0.5)
for bar, a in zip(bars_b, acc_b):
    ax_b.text(bar.get_x() + bar.get_width() / 2, a + 1.5, f"{a}%",
              ha="center", fontsize=12, fontweight="bold")
ax_b.set_ylim(0, 100)
ax_b.set_title("B. Decision Accuracy by Layer", fontweight="bold")
ax_b.axhline(y=50, color="gray", linestyle="--", alpha=0.4)

# C: Score Progression v2->v11
ax_c = fig5.add_subplot(2, 3, 3)
ax_c.fill_between(range(len(versions)), min_scores, max_scores, alpha=0.15, color="#3498db")
ax_c.plot(versions, avg_scores, "o-", color="#3498db", linewidth=2, markersize=6, label="avg")
ax_c.plot(versions, median_scores, "s--", color="#e74c3c", linewidth=1, markersize=4, label="median")
ax_c.set_xticks(versions)
ax_c.set_xticklabels(labels_v, fontsize=8)
ax_c.set_title("C. Attack Package Scores (v2->v11)", fontweight="bold")
ax_c.legend(fontsize=7)

# D: Threshold Ablation
ax_d = fig5.add_subplot(2, 3, 5)
thr_labels_d = ["t=6", "t=8", "t=10"]
bars_d = ax_d.bar(thr_labels_d, avg_scores_abl, color=["#e74c3c", "#f39c12", "#3498db"],
                  edgecolor="white", width=0.4)
for bar, s in zip(bars_d, avg_scores_abl):
    ax_d.text(bar.get_x() + bar.get_width() / 2, s + 40, str(s),
              ha="center", fontweight="bold", fontsize=11)
ax_d.set_title("D. Threshold Ablation Scores", fontweight="bold")
ax_d.set_ylabel("Avg Score")

# E: Killed Value comparison across attack_package versions
ax_e = fig5.add_subplot(2, 3, 6)
killed_v = [
    50,    # v2 (from attack_package_v4_real_eval — actually v4 is the "first" with attack_package_local)
    16.7,  # v3
    50,    # v4
    66.7,  # v5
    33.3,  # v6
    58.3,  # v7
    66.7,  # v8
    58.3,  # v9
    90,    # v10
    66.7,  # v11
]
attack_rate = [
    0,       # v2: 0% attack
    33.3,    # v3
    0,       # v4
    33.3,    # v5
    0,       # v6
    100,     # v7
    100,     # v8
    100,     # v9
    100,     # v10
    100,     # v11
]
# v2 data is from attack_package_v4_real_eval (attack_action_count=0 avg)
# Let me use accurate data from what I read:
killed_v = [50, 16.7, 50, 66.7, 33.3, 58.3, 66.7, 58.3, 90, 66.7]
attack_rate = [0, 33, 0, 33, 0, 100, 100, 100, 100, 100]

ax2_e = ax_e.twinx()
bars_e = ax_e.bar(np.array(versions) - 0.15, killed_v, 0.3, color="#3498db", edgecolor="white", label="killed value units")
bars_e2 = ax_e.bar(np.array(versions) + 0.15, attack_rate, 0.3, color="#e74c3c", edgecolor="white", label="attack rate (%)")
ax_e.set_xticks(versions)
ax_e.set_xticklabels(labels_v, fontsize=8)
ax_e.set_title("E. Killed Value & Attack Rate (v2->v11)", fontweight="bold")
ax_e.legend(loc="upper left", fontsize=7)
ax2_e.set_visible(False)

fig5.suptitle("SC2 Agent — Benchmark Dashboard", fontsize=16, fontweight="bold", y=1.01)
fig5.tight_layout()
path5 = OUT + "chart_dashboard.png"
fig5.savefig(path5, bbox_inches="tight")
print(f"Saved: {path5}")

print("\nAll 5 charts generated successfully!")
