#!/usr/bin/env python3
"""
Offline decision diagnostics for the SC2 agent.

Runs every snapshot through a matrix of:
  obs_profile  × prompt_profile × skills_profile × policy

…without starting SC2 or any live adapter.

Quick start
-----------
  # Smoke test (3 snapshots, mock policy, no API needed):
  python3 diagnostics/run_decision_diagnostics.py --smoke-test

  # Full run with all mock policies and all profile combos:
  python3 diagnostics/run_decision_diagnostics.py --all-policies --all-profiles

  # Single policy, specific profiles:
  python3 diagnostics/run_decision_diagnostics.py \\
      --policy mock:threat_blind \\
      --obs-profiles runtime runtime_plus_threat \\
      --prompt-profiles current threat_aware

  # With real Qwen model (requires DASHSCOPE_API_KEY):
  DASHSCOPE_API_KEY=<key> python3 diagnostics/run_decision_diagnostics.py \\
      --policy qwen:qwen-max --all-profiles

Output (default: diagnostics/results/)
-------
  decision_diag_results.json   – per-case detail
  decision_diag_summary.csv    – aggregated rates per profile combo
  fig_obs_bucket_correct.png   – obs profile vs bucket_correct_rate
  fig_prompt_threat_recog.png  – prompt profile vs threat_recognition_rate
  fig_skills_legal_hit.png     – skills profile vs legal_hit_rate
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Allow running from repo root or from diagnostics/
# ---------------------------------------------------------------------------
_HERE = Path(__file__).resolve().parent
_REPO = _HERE.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from diagnostics.metrics import (
    aggregate_metrics,
    compute_metrics,
    validate_action_soft,
)
from diagnostics.obs_profiles import PROFILES as OBS_PROFILES
from diagnostics.obs_profiles import apply_obs_profile
from diagnostics.policy_backends import build_policy
from diagnostics.prompt_profiles import PROFILES as PROMPT_PROFILES
from diagnostics.prompt_profiles import get_prompt

SKILLS_PROFILES = ("raw_legal_text", "validated_action")
DEFAULT_SNAPSHOTS = _HERE / "sample_snapshots.jsonl"
DEFAULT_OUTPUT = _HERE / "results"

# ---------------------------------------------------------------------------
# Snapshot loading
# ---------------------------------------------------------------------------


def load_snapshots(path: Path) -> list[dict[str, Any]]:
    snaps: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as f:
        for i, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                snaps.append(json.loads(line))
            except json.JSONDecodeError as e:
                print(f"[WARN] line {i}: JSON parse error – {e}", file=sys.stderr)
    return snaps


# ---------------------------------------------------------------------------
# Core run loop
# ---------------------------------------------------------------------------


def run_diagnostics(
    snapshots: list[dict[str, Any]],
    policies: dict[str, Any],
    obs_profiles: list[str],
    prompt_profiles: list[str],
    skills_profiles: list[str],
    verbose: bool = False,
) -> list[dict[str, Any]]:
    all_results: list[dict[str, Any]] = []
    total = (
        len(snapshots)
        * len(policies)
        * len(obs_profiles)
        * len(prompt_profiles)
        * len(skills_profiles)
    )
    done = 0

    for policy_name, policy in policies.items():
        for obs_p in obs_profiles:
            for prompt_p in prompt_profiles:
                for skills_p in skills_profiles:
                    for snap in snapshots:
                        obs_text = apply_obs_profile(obs_p, snap)
                        prompt_text = get_prompt(prompt_p)
                        legal = snap["legal_actions"]

                        decision = policy.decide(obs_text, legal, prompt_text)
                        chosen = decision.chosen_action

                        # skills interface: validated_action normalises model output
                        if skills_p == "validated_action":
                            chosen = validate_action_soft(chosen, legal)

                        metrics = compute_metrics(snap, chosen, skills_p)

                        result: dict[str, Any] = {
                            "snapshot_id": snap["id"],
                            "category": snap["category"],
                            "policy": policy_name,
                            "obs_profile": obs_p,
                            "prompt_profile": prompt_p,
                            "skills_profile": skills_p,
                            "chosen_action": chosen,
                            "explanation": decision.explanation,
                            "backend": decision.backend,
                            **metrics,
                        }
                        all_results.append(result)
                        done += 1

                        if verbose:
                            _print_result(result)

    print(f"[diag] {done}/{total} decisions evaluated.")
    return all_results


# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------


def _print_result(r: dict[str, Any]) -> None:
    ok = "✓" if r["bucket_correct"] else "✗"
    tr = r.get("threat_recognition")
    tr_str = ("✓" if tr else "✗") if tr is not None else "-"
    print(
        f"  [{ok}] {r['snapshot_id']:30s}  "
        f"obs={r['obs_profile']:22s}  "
        f"prompt={r['prompt_profile']:12s}  "
        f"skills={r['skills_profile']:18s}  "
        f"threat={tr_str}  "
        f"→ {r['chosen_action'][:60]}"
    )


def save_json(results: list[dict[str, Any]], path: Path) -> None:
    path.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[diag] JSON results → {path}")


def save_csv(results: list[dict[str, Any]], path: Path) -> None:
    """Aggregate by (policy, obs_profile, prompt_profile, skills_profile)."""
    from collections import defaultdict

    groups: dict[tuple, list[dict]] = defaultdict(list)
    for r in results:
        key = (r["policy"], r["obs_profile"], r["prompt_profile"], r["skills_profile"])
        groups[key].append(r)

    rows: list[dict] = []
    for (pol, obs, prompt, skills), group in sorted(groups.items()):
        agg = aggregate_metrics(group)
        rows.append(
            {
                "policy": pol,
                "obs_profile": obs,
                "prompt_profile": prompt,
                "skills_profile": skills,
                **{k: (f"{v:.3f}" if not math.isnan(v) else "nan") for k, v in agg.items()},
            }
        )

    if not rows:
        return
    fieldnames = list(rows[0].keys())
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    print(f"[diag] CSV summary   → {path}")


# ---------------------------------------------------------------------------
# Aggregation helpers for plots
# ---------------------------------------------------------------------------


def _group_by(
    results: list[dict], group_key: str, metric: str
) -> dict[str, float]:
    from collections import defaultdict

    buckets: dict[str, list[dict]] = defaultdict(list)
    for r in results:
        buckets[r[group_key]].append(r)
    return {
        k: aggregate_metrics(v)[metric]
        for k, v in buckets.items()
    }


# ---------------------------------------------------------------------------
# Plot generation
# ---------------------------------------------------------------------------


def generate_plots(results: list[dict[str, Any]], output_dir: Path) -> None:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("[diag] matplotlib not available – skipping plots.", file=sys.stderr)
        return

    # Figure 1 – obs profile vs bucket_correct_rate
    _bar_chart(
        data=_group_by(results, "obs_profile", "bucket_correct_rate"),
        title="Obs Profile → Bucket-Correct Rate",
        xlabel="Observation profile",
        ylabel="bucket_correct_rate",
        color="steelblue",
        path=output_dir / "fig_obs_bucket_correct.png",
        x_order=list(OBS_PROFILES),
    )

    # Figure 2 – prompt profile vs threat_recognition_rate
    _bar_chart(
        data=_group_by(results, "prompt_profile", "threat_recognition_rate"),
        title="Prompt Profile → Threat Recognition Rate",
        xlabel="Prompt profile",
        ylabel="threat_recognition_rate",
        color="tomato",
        path=output_dir / "fig_prompt_threat_recog.png",
        x_order=list(PROMPT_PROFILES),
    )

    # Figure 3 – skills profile vs legal_hit_rate
    _bar_chart(
        data=_group_by(results, "skills_profile", "legal_hit_rate"),
        title="Skills Interface → Legal-Hit Rate",
        xlabel="Skills profile",
        ylabel="legal_hit_rate",
        color="mediumseagreen",
        path=output_dir / "fig_skills_legal_hit.png",
        x_order=list(SKILLS_PROFILES),
    )


def _bar_chart(
    data: dict[str, float],
    title: str,
    xlabel: str,
    ylabel: str,
    color: str,
    path: Path,
    x_order: list[str] | None = None,
) -> None:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return

    labels = x_order if x_order else sorted(data.keys())
    values = [data.get(k, float("nan")) for k in labels]

    fig, ax = plt.subplots(figsize=(max(4, len(labels) * 1.8), 4))
    bars = ax.bar(labels, values, color=color, width=0.55, edgecolor="white", linewidth=0.5)

    ax.set_ylim(0, 1.05)
    ax.set_xlabel(xlabel, fontsize=11)
    ax.set_ylabel(ylabel, fontsize=11)
    ax.set_title(title, fontsize=12, pad=8)

    for bar, val in zip(bars, values):
        if not math.isnan(val):
            ax.text(
                bar.get_x() + bar.get_width() / 2,
                val + 0.02,
                f"{val:.2f}",
                ha="center",
                va="bottom",
                fontsize=10,
            )

    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    plt.tight_layout()
    plt.savefig(path, dpi=120)
    plt.close(fig)
    print(f"[diag] Plot          → {path}")


# ---------------------------------------------------------------------------
# Summary text
# ---------------------------------------------------------------------------


def print_summary(results: list[dict[str, Any]]) -> None:
    from collections import defaultdict

    print("\n" + "=" * 70)
    print("DIAGNOSTIC SUMMARY")
    print("=" * 70)

    # ── Per-policy × per-category breakdown ───────────────────────────────
    print("\n[Policy × Category] bucket_correct_rate  /  threat_recognition_rate")
    pol_cat: dict[tuple, list[dict]] = defaultdict(list)
    for r in results:
        pol_cat[(r["policy"], r["category"])].append(r)
    policies = sorted({r["policy"] for r in results})
    categories = sorted({r["category"] for r in results})
    header = f"  {'policy':35s}" + "".join(f"  {c[:18]:18s}" for c in categories)
    print(header)
    for pol in policies:
        row = f"  {pol:35s}"
        for cat in categories:
            key = (pol, cat)
            grp = pol_cat.get(key, [])
            if grp:
                agg = aggregate_metrics(grp)
                bc = agg["bucket_correct_rate"]
                tr = agg["threat_recognition_rate"]
                tr_str = f"/{tr:.2f}" if not math.isnan(tr) else "    "
                cell = f"{bc:.2f}{tr_str}"
            else:
                cell = "N/A     "
            row += f"  {cell:18s}"
        print(row)
    print("  (format: bucket_correct / threat_recognition, '-' = N/A for category)")

    # ── Per-obs-profile ────────────────────────────────────────────────────
    obs_data = _group_by(results, "obs_profile", "bucket_correct_rate")
    print("\n[Obs Profile] bucket_correct_rate")
    for k in list(OBS_PROFILES):
        v = obs_data.get(k, float("nan"))
        if math.isnan(v):
            continue
        bar = "█" * int(v * 20)
        print(f"  {k:28s} {v:.2f}  {bar}")

    # ── Per-prompt-profile ─────────────────────────────────────────────────
    prompt_data = _group_by(results, "prompt_profile", "threat_recognition_rate")
    print("\n[Prompt Profile] threat_recognition_rate")
    for k in list(PROMPT_PROFILES):
        v = prompt_data.get(k, float("nan"))
        if math.isnan(v):
            continue
        bar = "█" * int(v * 20)
        print(f"  {k:28s} {v:.2f}  {bar}")

    # ── Per-skills-profile ─────────────────────────────────────────────────
    skills_data = _group_by(results, "skills_profile", "legal_hit_rate")
    print("\n[Skills Profile] legal_hit_rate")
    for k in list(SKILLS_PROFILES):
        v = skills_data.get(k, float("nan"))
        if math.isnan(v):
            continue
        bar = "█" * int(v * 20)
        print(f"  {k:28s} {v:.2f}  {bar}")

    # ── Interpretation hints ───────────────────────────────────────────────
    print("\n[Interpretation hints]")
    obs_vals = [v for v in obs_data.values() if not math.isnan(v)]
    obs_gap = max(obs_vals, default=0) - min(obs_vals, default=0) if obs_vals else 0
    if obs_gap > 0.15:
        print(f"  • Large obs-profile gap (Δ={obs_gap:.2f}) → observation content is a primary bottleneck.")
        if obs_data.get("runtime_plus_threat", 0) > obs_data.get("runtime", 0) + 0.1:
            print("    runtime_plus_threat lifts bucket_correct → threat visibility is the specific gap.")

    prompt_vals = [v for v in prompt_data.values() if not math.isnan(v)]
    if prompt_vals:
        prompt_gap = max(prompt_vals) - min(prompt_vals)
        if prompt_gap > 0.15:
            print(f"  • Large prompt-profile gap (Δ={prompt_gap:.2f}) → prompt framing is a primary bottleneck.")
            print("    threat_aware prompt notably improves threat_recognition_rate.")

    skills_vals = [v for v in skills_data.values() if not math.isnan(v)]
    skills_gap = max(skills_vals, default=0) - min(skills_vals, default=0) if skills_vals else 0
    if skills_gap > 0.10:
        print(
            f"  • Skills-interface gap (Δ={skills_gap:.2f}) → validated_action helps → "
            "skills interface is a bottleneck."
        )

    if obs_gap <= 0.10 and (not prompt_vals or max(prompt_vals) - min(prompt_vals) <= 0.10):
        print(
            "  • Gaps small with mock policies (expected – mock ignores obs/prompt text).\n"
            "    Run with --policy qwen to see obs/prompt influence on a real LLM."
        )

    print("=" * 70 + "\n")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Offline decision diagnostics for SC2 agent",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument(
        "--snapshots",
        type=Path,
        default=DEFAULT_SNAPSHOTS,
        help="Path to JSONL snapshot file (default: diagnostics/sample_snapshots.jsonl)",
    )
    p.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="Directory for results (default: diagnostics/results/)",
    )
    p.add_argument(
        "--policy",
        default="mock:conservative_macro",
        help=(
            "Policy backend spec.  Examples: mock:conservative_macro, "
            "mock:threat_blind, mock:supply_fixer, qwen, qwen:qwen-plus"
        ),
    )
    p.add_argument(
        "--all-policies",
        action="store_true",
        help="Run all three mock policies in one pass.",
    )
    p.add_argument(
        "--obs-profiles",
        nargs="+",
        choices=OBS_PROFILES,
        default=None,
        metavar="PROFILE",
        help=f"Obs profiles to test (default: all).  Choices: {OBS_PROFILES}",
    )
    p.add_argument(
        "--prompt-profiles",
        nargs="+",
        choices=PROMPT_PROFILES,
        default=None,
        metavar="PROFILE",
        help=f"Prompt profiles to test (default: all).  Choices: {PROMPT_PROFILES}",
    )
    p.add_argument(
        "--skills-profiles",
        nargs="+",
        choices=SKILLS_PROFILES,
        default=None,
        metavar="PROFILE",
        help=f"Skills profiles to test (default: all).  Choices: {SKILLS_PROFILES}",
    )
    p.add_argument(
        "--all-profiles",
        action="store_true",
        help="Use all obs, prompt, and skills profiles.",
    )
    p.add_argument(
        "--category",
        help="Filter snapshots to a single category (e.g. home_threat).",
    )
    p.add_argument(
        "--smoke-test",
        action="store_true",
        help="Quick sanity check: first 3 snapshots, mock:conservative_macro, runtime/current/raw_legal_text.",
    )
    p.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Print each decision as it is made.",
    )
    p.add_argument(
        "--no-plots",
        action="store_true",
        help="Skip matplotlib chart generation.",
    )
    return p.parse_args()


def main() -> None:
    args = parse_args()

    # ── Snapshots ──────────────────────────────────────────────────────────
    if not args.snapshots.exists():
        print(f"[ERROR] Snapshots file not found: {args.snapshots}", file=sys.stderr)
        sys.exit(1)
    snapshots = load_snapshots(args.snapshots)

    if args.category:
        snapshots = [s for s in snapshots if s.get("category") == args.category]
        if not snapshots:
            print(f"[ERROR] No snapshots match category={args.category!r}", file=sys.stderr)
            sys.exit(1)

    if args.smoke_test:
        snapshots = snapshots[:3]
        print(f"[diag] Smoke test: using first {len(snapshots)} snapshots.")

    # ── Profile selection ──────────────────────────────────────────────────
    if args.smoke_test:
        obs_p = ["runtime"]
        prompt_p = ["current"]
        skills_p = ["raw_legal_text"]
    elif args.all_profiles:
        obs_p = list(OBS_PROFILES)
        prompt_p = list(PROMPT_PROFILES)
        skills_p = list(SKILLS_PROFILES)
    else:
        obs_p = args.obs_profiles or list(OBS_PROFILES)
        prompt_p = args.prompt_profiles or list(PROMPT_PROFILES)
        skills_p = args.skills_profiles or list(SKILLS_PROFILES)

    # ── Policy selection ───────────────────────────────────────────────────
    if args.smoke_test:
        policies = {args.policy: build_policy(args.policy)}
    elif args.all_policies:
        policies = {
            f"mock:{b}": build_policy(f"mock:{b}")
            for b in ("conservative_macro", "threat_blind", "supply_fixer")
        }
    else:
        spec = args.policy if not args.smoke_test else "mock:conservative_macro"
        policies = {spec: build_policy(spec)}

    print(
        f"[diag] Running: {len(snapshots)} snapshots × "
        f"{len(policies)} policies × "
        f"{len(obs_p)} obs × {len(prompt_p)} prompt × {len(skills_p)} skills = "
        f"{len(snapshots)*len(policies)*len(obs_p)*len(prompt_p)*len(skills_p)} decisions"
    )

    # ── Run ────────────────────────────────────────────────────────────────
    results = run_diagnostics(
        snapshots, policies, obs_p, prompt_p, skills_p, verbose=args.verbose
    )

    # ── Save ───────────────────────────────────────────────────────────────
    output_dir: Path = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)

    save_json(results, output_dir / "decision_diag_results.json")
    save_csv(results, output_dir / "decision_diag_summary.csv")

    if not args.no_plots:
        generate_plots(results, output_dir)

    print_summary(results)


if __name__ == "__main__":
    main()
