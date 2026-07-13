#!/usr/bin/env python3
"""SC2 Agent — Win Rate focused charts."""

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import Patch, FancyBboxPatch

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
# Chart 1 — Win Rate: Strategy Comparison (Main)
# ═══════════════════════════════════════════════════════════════
fig1, ax1 = plt.subplots(figsize=(12, 6.5))

strategies = [
    "48 Marine\n(hard_marine_flood_v1)",
    "46 Marine",
    "56 Marine",
    "48M + Hellion",
    "48M + EBay/IW1",
    "48M + Marauder",
    "Regroup Mode",
]
winrates = [50, 20, 0, 0, 0, 0, 0]
episodes   = [20,  5, 3, 3, 3, 3, 3]
wins       = [10,  1, 0, 0, 0, 0, 0]
losses     = [ 8,  4, 3, 3, 3, 3, 3]
ties       = [ 2,  0, 0, 0, 0, 0, 0]

colors = ["#27ae60" if w >= 50 else "#e67e22" if w > 0 else "#c0392b"
          for w in winrates]

bars = ax1.bar(np.arange(len(strategies)), winrates, color=colors,
               edgecolor="white", linewidth=1.2, width=0.6)

# Annotate with detailed W/L/T
for i, (bar, wr, w, l, t, ep) in enumerate(zip(bars, winrates, wins, losses, ties, episodes)):
    y = bar.get_height()
    detail = f"{wr}%\n{w}W / {l}L"
    if t > 0:
        detail += f" / {t}T"
    detail += f"\n({ep} games)"
    ax1.text(bar.get_x() + bar.get_width() / 2, y + 1.8,
             detail, ha="center", va="bottom", fontsize=10, fontweight="bold")

ax1.set_xticks(np.arange(len(strategies)))
ax1.set_xticklabels(strategies, fontsize=10)
ax1.set_ylabel("Win Rate (%)", fontsize=12)
ax1.set_title("SC2 Agent — Win Rate by Strategy  (vs Hard Zerg)", fontsize=15, fontweight="bold")
ax1.set_ylim(0, 68)

# 50% reference line
ax1.axhline(y=50, color="#27ae60", linestyle="--", linewidth=1.5, alpha=0.6)
ax1.text(len(strategies) - 0.6, 51, "50% benchmark", fontsize=9, color="#27ae60", ha="right")

# Legend
legend_elements = [
    Patch(facecolor="#27ae60", label="50% — current best"),
    Patch(facecolor="#e67e22", label="20% — army too thin"),
    Patch(facecolor="#c0392b", label="0%  — timing lost / tech cost too high"),
]
ax1.legend(handles=legend_elements, loc="upper right", fontsize=9)

fig1.tight_layout()
path1 = OUT + "winrate_comparison.png"
fig1.savefig(path1)
print(f"[1/4] {path1}")

# ═══════════════════════════════════════════════════════════════
# Chart 2 — W/L/T Stacked Bar  (shows 20 games breakdown)
# ═══════════════════════════════════════════════════════════════
fig2, ax2 = plt.subplots(figsize=(12, 6))

strategies2 = [
    "48 Marine\n(hard_marine_flood_v1)",
    "46 Marine",
    "56 Marine",
    "48M+Hellion",
    "48M+EBay",
    "48M+Marauder",
    "Regroup",
]
wins2   = [10, 1, 0, 0, 0, 0, 0]
losses2 = [8,  4, 3, 3, 3, 3, 3]
ties2   = [2,  0, 0, 0, 0, 0, 0]
total2  = [20, 5, 3, 3, 3, 3, 3]

x = np.arange(len(strategies2))
w_bar = 0.55

bars_w = ax2.bar(x, wins2, w_bar, color="#27ae60", edgecolor="white", label="Win")
bars_l = ax2.bar(x, losses2, w_bar, bottom=wins2, color="#c0392b", edgecolor="white", label="Loss")
# ties go on top of wins+losses
wins_losses = [a + b for a, b in zip(wins2, losses2)]
bars_t = ax2.bar(x, ties2, w_bar, bottom=wins_losses, color="#7f8c8d", edgecolor="white", label="Tie")

# Show total labels
for i, (w, l, t, tot) in enumerate(zip(wins2, losses2, ties2, total2)):
    ax2.text(i, w + l + t + 0.8, f"{tot}g", ha="center", fontsize=10, fontweight="bold")
    # Show winrate inside or above
    wr_val = round(w / tot * 100) if tot > 0 else 0
    ax2.text(i, w / 2, f"{wr_val}%", ha="center", va="center", fontsize=11,
             fontweight="bold", color="white" if w > 2 else "#333")

ax2.set_xticks(x)
ax2.set_xticklabels(strategies2, fontsize=10)
ax2.set_ylabel("Games", fontsize=12)
ax2.set_title("SC2 Agent — Win / Loss / Tie Breakdown  (vs Hard Zerg)", fontsize=15, fontweight="bold")
ax2.legend(loc="upper right", fontsize=9)

fig2.tight_layout()
path2 = OUT + "winrate_wlt_breakdown.png"
fig2.savefig(path2)
print(f"[2/4] {path2}")

# ═══════════════════════════════════════════════════════════════
# Chart 3 — Root Cause Analysis for each rejected strategy
# ═══════════════════════════════════════════════════════════════
fig3, ax3 = plt.subplots(figsize=(12, 6.5))

reasons_text = [
    ("46 Marine\n(20% WR)", "Too thin — below Zerg kill threshold\nArmy dies before reaching critical mass", "#e67e22"),
    ("56 Marine\n(0% WR)", "Commit delayed to step 368+\nTiming window lost — Zerg out-expands", "#c0392b"),
    ("48M + Hellion\n(0% WR)", "Refinery + Factory tech cost\ndelays Marine flood timing fatally", "#c0392b"),
    ("48M + EBay/IW1\n(0% WR)", "Gas diversion for upgrades\nmarginal DPS gain < timing loss", "#c0392b"),
    ("48M + Marauder\n(0% WR)", "Tech Lab + gas cost\nmakes 48 Marines unreachable", "#c0392b"),
    ("Regroup Mode\n(0% WR)", "4-barracks production insufficient\ncollapses in reinforcement window", "#c0392b"),
]

# Create a horizontal bar-style visualization with text
y_positions = list(range(len(reasons_text), 0, -1))

for i, (title, detail, color) in enumerate(reasons_text):
    y = y_positions[i]
    ax3.barh(y, 100, height=0.7, color=color, alpha=0.15, edgecolor=color, linewidth=1.2)
    ax3.barh(y, 0, height=0.7, color=color, alpha=0)  # invisible, for spacing
    ax3.text(2, y, title, va="center", fontsize=12, fontweight="bold", color=color)
    ax3.text(2, y - 0.3, detail, va="top", fontsize=9.5, color="#555555")

# Best result at top
ax3.barh(len(reasons_text) + 1, 100, height=0.8, color="#27ae60", alpha=0.12, edgecolor="#27ae60", linewidth=2)
ax3.text(2, len(reasons_text) + 1, "48 Marine (hard_marine_flood_v1) — 50% WR", va="center",
         fontsize=13, fontweight="bold", color="#27ae60")
ax3.text(2, len(reasons_text) + 1 - 0.3,
         "Pure Marine, 6 Barracks, 2 Bunkers, commit at step ~300-340.  Local optimum in current shallow tech tree.",
         va="top", fontsize=9.5, color="#555555")

ax3.set_xlim(0, 105)
ax3.set_ylim(0.5, len(reasons_text) + 2.2)
ax3.set_yticks([])
ax3.set_xticks([])
ax3.set_title("SC2 Agent — Why Each Strategy Failed (Root Cause Analysis)", fontsize=15, fontweight="bold")
ax3.spines["left"].set_visible(False)
ax3.spines["bottom"].set_visible(False)

fig3.tight_layout()
path3 = OUT + "winrate_root_cause.png"
fig3.savefig(path3)
print(f"[3/4] {path3}")

# ═══════════════════════════════════════════════════════════════
# Chart 4 — Comprehensive Dashboard
# ═══════════════════════════════════════════════════════════════
fig4 = plt.figure(figsize=(16, 10))

# --- A: Win Rate bar (top-left, spans 2 rows) ---
ax_a = fig4.add_subplot(2, 3, (1, 4))
strategies_a = ["48M", "46M", "56M", "48M+\nHell", "48M+\nEBay", "48M+\nMau", "Regroup"]
wr_a = [50, 20, 0, 0, 0, 0, 0]
colors_a = ["#27ae60", "#e67e22", "#c0392b", "#c0392b", "#c0392b", "#c0392b", "#c0392b"]
ep_a = [20, 5, 3, 3, 3, 3, 3]
bars_a = ax_a.barh(strategies_a, wr_a, color=colors_a, edgecolor="white", linewidth=0.8, height=0.7)
for bar, w, g in zip(bars_a, wr_a, ep_a):
    lbl = f"{w}% ({g}g)"
    ax_a.text(bar.get_width() + 1.5, bar.get_y() + bar.get_height() / 2,
              lbl, va="center", fontsize=10, fontweight="bold")
ax_a.set_xlim(0, 68)
ax_a.set_title("Win Rate by Strategy (vs Hard Zerg)", fontweight="bold", fontsize=12)
ax_a.axvline(x=50, color="#27ae60", linestyle="--", alpha=0.5)

# --- B: W/L/T pie (top-center) ---
ax_b = fig4.add_subplot(2, 3, 2)
wl_labels = ["Win (10)", "Loss (8)", "Tie (2)"]
wl_sizes = [10, 8, 2]
wl_colors = ["#27ae60", "#c0392b", "#7f8c8d"]
explode = (0.05, 0, 0)
wedges, texts, autotexts = ax_b.pie(
    wl_sizes, explode=explode, labels=wl_labels, colors=wl_colors,
    autopct="%1.0f%%", startangle=90, textprops={"fontsize": 10}
)
for at in autotexts:
    at.set_fontweight("bold")
    at.set_fontsize(11)
ax_b.set_title("hard_marine_flood_v1: 20 Games\nW/L/T Distribution", fontweight="bold", fontsize=11)

# --- C: Decision Accuracy (top-right) ---
ax_c = fig4.add_subplot(2, 3, 3)
layers_c = ["Working Memory", "Strategy", "Hierarchy"]
acc_c = [50, 83.3, 83.3]
colors_c = ["#c0392b", "#3498db", "#27ae60"]
bars_c = ax_c.bar(layers_c, acc_c, color=colors_c, edgecolor="white", width=0.5)
for bar, a in zip(bars_c, acc_c):
    ax_c.text(bar.get_x() + bar.get_width() / 2, a + 1.5, f"{a}%",
              ha="center", fontsize=13, fontweight="bold")
ax_c.set_ylim(0, 100)
ax_c.set_title("Offline Decision Accuracy by Layer", fontweight="bold", fontsize=11)
ax_c.axhline(y=50, color="gray", linestyle="--", alpha=0.4, label="random baseline")
ax_c.legend(fontsize=8)

# --- D: Attack Package Score Progression (bottom-center) ---
ax_d = fig4.add_subplot(2, 3, 5)
versions = list(range(2, 12))
avg_scores = [6535, 6762, 6535, 5762, 4807, 5923, 4685, 4803, 5281, 5333]
median_scores = [6220, 6435, 6220, 5790, 4695, 6345, 4415, 4640, 5400, 5190]
max_scores = [7450, 7650, 7450, 5885, 5175, 6495, 5290, 5650, 5810, 5950]
min_scores = [5935, 6200, 5935, 5610, 4550, 4930, 4350, 4120, 4810, 4860]
ax_d.fill_between(range(len(versions)), min_scores, max_scores, alpha=0.12, color="#3498db")
ax_d.plot(versions, avg_scores, "o-", color="#3498db", linewidth=2, markersize=7, label="avg score")
ax_d.plot(versions, median_scores, "s--", color="#c0392b", linewidth=1.2, markersize=5, label="median")
ax_d.set_xticks(versions)
ax_d.set_xticklabels([f"v{v}" for v in versions], fontsize=8)
ax_d.set_title("Attack Package Benchmark Scores (v2 -> v11)", fontweight="bold", fontsize=11)
ax_d.legend(fontsize=7)
ax_d.set_ylabel("Score")

# --- E: Threshold Ablation (bottom-right) ---
ax_e = fig4.add_subplot(2, 3, 6)
thr_labels_e = ["6 Marines\n(step 320)", "8 Marines\n(step 340)", "10 Marines\n(step 360)"]
scores_e = [6038, 6095, 5870]
colors_e = ["#c0392b", "#e67e22", "#3498db"]
bars_e = ax_e.bar(np.arange(3), scores_e, color=colors_e, edgecolor="white", width=0.45)
for bar, s in zip(bars_e, scores_e):
    ax_e.text(bar.get_x() + bar.get_width() / 2, s + 40, str(s),
              ha="center", fontweight="bold", fontsize=12)
ax_e.set_xticks(np.arange(3))
ax_e.set_xticklabels(thr_labels_e, fontsize=8)
ax_e.set_title("Attack Threshold Ablation", fontweight="bold", fontsize=11)
ax_e.set_ylabel("Avg Score")

# --- F: Conclusion box ---
# Adding a text box above all panels
fig4.text(0.5, 0.98,
          "SC2 Agent — Comprehensive Win Rate & Benchmark Report",
          ha="center", fontsize=16, fontweight="bold", transform=fig4.transFigure)
fig4.text(0.5, 0.96,
          "Best: hard_marine_flood_v1 — 50% WR (10W/8L/2T over 20 games vs Hard Zerg)  |  "
          "Local optimum at 48 Marines  |  Beyond 50% requires deeper tech tree (Stim / Combat Shield / Tank)",
          ha="center", fontsize=10, color="#555555", transform=fig4.transFigure)

fig4.tight_layout(rect=[0, 0, 1, 0.95])
path4 = OUT + "winrate_full_dashboard.png"
fig4.savefig(path4)
print(f"[4/4] {path4}")

print(f"\nAll 4 charts saved to: {OUT}")
