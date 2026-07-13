#!/usr/bin/env python3
"""
SC2 Agent Performance Report - English version
"""
import json
import matplotlib.pyplot as plt
import numpy as np
from pathlib import Path

# Load benchmark reports
reports_dir = Path('/root/sc2agent/benchmark_reports')
marine_rush = json.loads((reports_dir / 'marine_rush_winrate_20260421.json').read_text())
forced_transit = json.loads((reports_dir / 'forced_transit_winrate_20260421.json').read_text())

mr = marine_rush['runs'][0]
ft = forced_transit['runs'][0]

# Create comprehensive visualization
fig = plt.figure(figsize=(16, 10))
gs = fig.add_gridspec(3, 3, hspace=0.35, wspace=0.3)

# Title
fig.suptitle('SC2 Agent Benchmark Results - April 21, 2026', 
             fontsize=18, fontweight='bold', y=0.98)

# Color palette
colors = ['#FF6B6B', '#4ECDC4']
scenarios = ['Marine Rush', 'Forced Transit']

# --- Row 1: Main Metrics ---
# Win Rate
ax1 = fig.add_subplot(gs[0, 0])
win_rates = [mr['win_rate'], ft['win_rate']]
bars = ax1.bar(scenarios, win_rates, color=colors, alpha=0.8, edgecolor='black', linewidth=1.5)
ax1.set_ylabel('Win Rate', fontweight='bold', fontsize=11)
ax1.set_ylim(0, 1.0)
ax1.axhline(y=0.5, color='red', linestyle='--', alpha=0.4, linewidth=2, label='50% target')
for bar, val in zip(bars, win_rates):
    height = bar.get_height()
    ax1.text(bar.get_x() + bar.get_width()/2., height + 0.02,
            f'{val:.0%}', ha='center', va='bottom', fontweight='bold', fontsize=11)
ax1.set_title('Win Rate Comparison', fontweight='bold', fontsize=12)
ax1.grid(axis='y', alpha=0.3)
ax1.legend()

# Average Score
ax2 = fig.add_subplot(gs[0, 1])
scores = [mr['average_score'], ft['average_score']]
bars = ax2.bar(scenarios, scores, color=colors, alpha=0.8, edgecolor='black', linewidth=1.5)
ax2.set_ylabel('Score', fontweight='bold', fontsize=11)
for bar, val in zip(bars, scores):
    height = bar.get_height()
    ax2.text(bar.get_x() + bar.get_width()/2., height + 50,
            f'{val:.0f}', ha='center', va='bottom', fontweight='bold', fontsize=11)
ax2.set_title('Average Score', fontweight='bold', fontsize=12)
ax2.grid(axis='y', alpha=0.3)

# Killed Value
ax3 = fig.add_subplot(gs[0, 2])
killed = [mr['average_killed_value_units'], ft['average_killed_value_units']]
bars = ax3.bar(scenarios, killed, color=colors, alpha=0.8, edgecolor='black', linewidth=1.5)
ax3.set_ylabel('Value (Minerals)', fontweight='bold', fontsize=11)
for bar, val in zip(bars, killed):
    height = bar.get_height()
    ax3.text(bar.get_x() + bar.get_width()/2., height + 10,
            f'{val:.0f}', ha='center', va='bottom', fontweight='bold', fontsize=11)
ax3.set_title('Avg Enemy Units Killed', fontweight='bold', fontsize=12)
ax3.grid(axis='y', alpha=0.3)

# --- Row 2: Attack Metrics ---
# Attack Positive Rate
ax4 = fig.add_subplot(gs[1, 0])
attack_pos = [mr['attack_positive_rate'], ft['attack_positive_rate']]
bars = ax4.bar(scenarios, attack_pos, color=colors, alpha=0.8, edgecolor='black', linewidth=1.5)
ax4.set_ylabel('Positive Attack Rate', fontweight='bold', fontsize=11)
ax4.set_ylim(0, 1.0)
for bar, val in zip(bars, attack_pos):
    height = bar.get_height()
    ax4.text(bar.get_x() + bar.get_width()/2., height + 0.02,
            f'{val:.0%}', ha='center', va='bottom', fontweight='bold', fontsize=11)
ax4.set_title('Attack Positive Rate', fontweight='bold', fontsize=12)
ax4.grid(axis='y', alpha=0.3)

# Push Through Selected (key metric)
ax5 = fig.add_subplot(gs[1, 1])
push_through = [mr['avg_push_through_selected_steps'], ft['avg_push_through_selected_steps']]
bars = ax5.bar(scenarios, push_through, color=colors, alpha=0.8, edgecolor='black', linewidth=1.5)
ax5.set_ylabel('Steps Selected', fontweight='bold', fontsize=11)
for bar, val in zip(bars, push_through):
    height = bar.get_height()
    ax5.text(bar.get_x() + bar.get_width()/2., height + 0.5,
            f'{val:.1f}', ha='center', va='bottom', fontweight='bold', fontsize=11)
ax5.set_title('Avg Push-Through Selected Steps', fontweight='bold', fontsize=12)
ax5.grid(axis='y', alpha=0.3)

# Army Reached Enemy Base Rate
ax6 = fig.add_subplot(gs[1, 2])
reach_base = [mr['army_reached_enemy_base_rate'], ft['army_reached_enemy_base_rate']]
bars = ax6.bar(scenarios, reach_base, color=colors, alpha=0.8, edgecolor='black', linewidth=1.5)
ax6.set_ylabel('Reach Rate', fontweight='bold', fontsize=11)
ax6.set_ylim(0, 1.0)
for bar, val in zip(bars, reach_base):
    height = bar.get_height()
    ax6.text(bar.get_x() + bar.get_width()/2., height + 0.02,
            f'{val:.0%}', ha='center', va='bottom', fontweight='bold', fontsize=11)
ax6.set_title('Army Reached Enemy Base Rate', fontweight='bold', fontsize=12)
ax6.grid(axis='y', alpha=0.3)

# --- Row 3: Transit Metrics (only for Forced Transit) ---
ax7 = fig.add_subplot(gs[2, :])

transit_metrics = {
    'Transit\nMarch Rate': [0, ft['transit_march_episode_rate']],
    'Avg Transit\nMarch Steps': [0, ft['avg_transit_march_steps']],
    'Avg Transit\nRegroup Count': [0, ft['avg_transit_regroup_count']],
    'Avg Transit\nDetour Count': [0, ft['avg_transit_detour_count']],
    'Transit Base\nContact Rate': [0, ft['transit_base_contact_rate']],
    'Avg Transit\nEnemy Contact': [0, ft['avg_transit_enemy_contact_steps']],
}

x = np.arange(len(transit_metrics))
width = 0.35

mr_vals = [transit_metrics[k][0] for k in transit_metrics]
ft_vals = [transit_metrics[k][1] for k in transit_metrics]

bars1 = ax7.bar(x - width/2, mr_vals, width, label='Marine Rush', 
                color='#FF6B6B', alpha=0.8, edgecolor='black', linewidth=1.2)
bars2 = ax7.bar(x + width/2, ft_vals, width, label='Forced Transit', 
                color='#4ECDC4', alpha=0.8, edgecolor='black', linewidth=1.2)

ax7.set_ylabel('Value', fontweight='bold', fontsize=11)
ax7.set_title('Transit Controller Metrics (Forced Transit has active controller)', 
              fontweight='bold', fontsize=12)
ax7.set_xticks(x)
ax7.set_xticklabels(transit_metrics.keys(), fontsize=10)
ax7.legend(loc='upper right', fontsize=10)
ax7.grid(axis='y', alpha=0.3)

# Add value labels on bars
for bars in [bars1, bars2]:
    for bar in bars:
        height = bar.get_height()
        if height > 0:
            ax7.text(bar.get_x() + bar.get_width()/2., height,
                    f'{height:.1f}', ha='center', va='bottom', fontsize=9)

plt.savefig('/root/sc2agent/benchmark_reports/report_comprehensive_20260421.png', 
            dpi=150, bbox_inches='tight', facecolor='white')
print("✓ Comprehensive visualization saved: report_comprehensive_20260421.png")

# Create a summary table image
fig, ax = plt.subplots(figsize=(14, 8), tight_layout=True)
ax.axis('tight')
ax.axis('off')

summary_data = [
    ['Metric', 'Marine Rush', 'Forced Transit', 'Delta'],
    ['Win Rate', f'{mr["win_rate"]:.1%}', f'{ft["win_rate"]:.1%}', '—'],
    ['Attack Positive Rate', f'{mr["attack_positive_rate"]:.1%}', f'{ft["attack_positive_rate"]:.1%}', 
     f'{ft["attack_positive_rate"] - mr["attack_positive_rate"]:.1%}'],
    ['Avg Score', f'{mr["average_score"]:.0f}', f'{ft["average_score"]:.0f}', 
     f'{ft["average_score"] - mr["average_score"]:.0f}'],
    ['Median Score', f'{mr["median_score"]:.0f}', f'{ft["median_score"]:.0f}', 
     f'{ft["median_score"] - mr["median_score"]:.0f}'],
    ['Avg Killed Units Value', f'{mr["average_killed_value_units"]:.0f}', 
     f'{ft["average_killed_value_units"]:.0f}', 
     f'{ft["average_killed_value_units"] - mr["average_killed_value_units"]:.0f}'],
    ['Avg Spent Minerals', f'{mr["average_spent_minerals"]:.0f}', 
     f'{ft["average_spent_minerals"]:.0f}',
     f'{ft["average_spent_minerals"] - mr["average_spent_minerals"]:.0f}'],
    ['Army Reached Base Rate', f'{mr["army_reached_enemy_base_rate"]:.1%}', 
     f'{ft["army_reached_enemy_base_rate"]:.1%}', '—'],
    ['Avg Attack Lock Steps', f'{mr["avg_attack_lock_active_steps"]:.0f}', 
     f'{ft["avg_attack_lock_active_steps"]:.0f}',
     f'{ft["avg_attack_lock_active_steps"] - mr["avg_attack_lock_active_steps"]:.0f}'],
    ['Push-Through Selected', f'{mr["avg_push_through_selected_steps"]:.1f}', 
     f'{ft["avg_push_through_selected_steps"]:.1f}', '—'],
    ['', '', '', ''],
    ['Transit March Rate', '—', f'{ft["transit_march_episode_rate"]:.1%}', '—'],
    ['Avg March Steps', '—', f'{ft["avg_transit_march_steps"]:.1f}', '—'],
    ['Avg Regroup Count', '—', f'{ft["avg_transit_regroup_count"]:.1f}', '—'],
    ['Avg Detour Count', '—', f'{ft["avg_transit_detour_count"]:.1f}', '—'],
]

table = ax.table(cellText=summary_data, cellLoc='center', loc='center',
                colWidths=[0.35, 0.2, 0.2, 0.2])

table.auto_set_font_size(False)
table.set_fontsize(10)
table.scale(1, 2.2)

# Style header row
for i in range(4):
    table[(0, i)].set_facecolor('#34495E')
    table[(0, i)].set_text_props(weight='bold', color='white')

# Style separator row
for i in range(4):
    table[(10, i)].set_facecolor('#ECF0F1')

# Alternate row colors
for i in range(1, len(summary_data)):
    if i == 10:
        continue
    for j in range(4):
        if i % 2 == 0:
            table[(i, j)].set_facecolor('#F8F9FA')
        else:
            table[(i, j)].set_facecolor('#FFFFFF')
        
        # Highlight transit metrics
        if i > 10:
            table[(i, j)].set_facecolor('#E8F8F5')

ax.text(0.5, 0.98, 'SC2 Agent Performance Summary - April 21, 2026', 
        ha='center', va='top', fontsize=14, fontweight='bold', transform=ax.transAxes)

plt.savefig('/root/sc2agent/benchmark_reports/report_summary_table_20260421.png',
            dpi=150, bbox_inches='tight', facecolor='white')
print("✓ Summary table saved: report_summary_table_20260421.png")
print("\nAll visualizations ready for presentation!")
