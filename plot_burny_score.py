import argparse
import csv
import json
import time
from pathlib import Path
from typing import Any, Dict, List

import matplotlib.pyplot as plt
import requests


DEFAULT_FIELDS = [
    "score",
    "collected_minerals",
    "collected_vespene",
    "collection_rate_minerals",
    "collection_rate_vespene",
    "spent_minerals",
    "spent_vespene",
    "idle_worker_time",
    "idle_production_time",
    "total_value_units",
    "total_value_structures",
    "killed_value_units",
    "killed_value_structures",
]


def fetch_status(url: str) -> Dict[str, Any]:
    r = requests.get(url, timeout=10)
    r.raise_for_status()
    return r.json()


def to_float(x: Any):
    try:
        return float(x)
    except Exception:
        return None


def record(status_url: str, out_csv: str, interval: float, max_points: int):
    out_path = Path(out_csv)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    rows: List[Dict[str, Any]] = []
    print(f"Recording from {status_url} -> {out_csv}")
    print("Press Ctrl+C to stop.")

    try:
        while max_points <= 0 or len(rows) < max_points:
            status = fetch_status(status_url)
            flat = status.get("env_score_flat", {}) or {}

            row: Dict[str, Any] = {
                "wall_time": time.time(),
                "iteration": status.get("iteration"),
                "game_time": status.get("game_time"),
                "started": status.get("started"),
                "ended": status.get("ended"),
                "waiting_for_command": status.get("waiting_for_command"),
                "pending_queue": status.get("pending_queue"),
            }

            for k, v in flat.items():
                row[k] = v

            rows.append(row)
            print(
                f"[{len(rows)}] game_time={row.get('game_time')} "
                f"iter={row.get('iteration')} ended={row.get('ended')} "
                f"score={row.get('score')}"
            )

            if status.get("ended"):
                print("Game ended; stopping recording.")
                break

            time.sleep(interval)
    except KeyboardInterrupt:
        print("\nStopped by user.")

    if not rows:
        print("No rows collected.")
        return

    fieldnames = []
    seen = set()
    for row in rows:
        for k in row.keys():
            if k not in seen:
                seen.add(k)
                fieldnames.append(k)

    with out_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    print(f"Saved {len(rows)} rows to {out_csv}")


def read_csv(path: str) -> List[Dict[str, Any]]:
    with open(path, "r", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def plot(csv_path: str, fields: List[str], x_axis: str, out_png: str):
    rows = read_csv(csv_path)
    if not rows:
        raise RuntimeError("CSV is empty")

    if x_axis not in rows[0]:
        raise RuntimeError(f"x-axis field '{x_axis}' not found in CSV")

    x_vals = []
    for r in rows:
        if x_axis == "iteration":
            x_vals.append(to_float(r.get("iteration")))
        elif x_axis == "wall_time":
            x_vals.append(to_float(r.get("wall_time")))
        else:
            x_vals.append(r.get(x_axis))

    plt.figure(figsize=(12, 7))

    plotted = 0
    for field in fields:
        if field not in rows[0]:
            print(f"Skip missing field: {field}")
            continue
        y_vals = [to_float(r.get(field)) for r in rows]
        if all(v is None for v in y_vals):
            print(f"Skip non-numeric field: {field}")
            continue
        plt.plot(x_vals, y_vals, label=field)
        plotted += 1

    if plotted == 0:
        raise RuntimeError("No plottable numeric fields found.")

    plt.xlabel(x_axis)
    plt.ylabel("value")
    plt.title("BurnySC2 environment score metrics")
    plt.legend()
    plt.tight_layout()

    if out_png:
        plt.savefig(out_png, dpi=160)
        print(f"Saved plot to {out_png}")
    else:
        plt.show()


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="mode", required=True)

    p_record = sub.add_parser("record")
    p_record.add_argument("--status-url", type=str, default="http://127.0.0.1:9000/status")
    p_record.add_argument("--out-csv", type=str, default="score_trace.csv")
    p_record.add_argument("--interval", type=float, default=1.0)
    p_record.add_argument("--max-points", type=int, default=0)

    p_plot = sub.add_parser("plot")
    p_plot.add_argument("--csv", type=str, required=True)
    p_plot.add_argument("--fields", nargs="+", default=DEFAULT_FIELDS[:4])
    p_plot.add_argument("--x-axis", type=str, default="iteration")
    p_plot.add_argument("--out-png", type=str, default="score_plot.png")

    args = parser.parse_args()

    if args.mode == "record":
        record(args.status_url, args.out_csv, args.interval, args.max_points)
    elif args.mode == "plot":
        plot(args.csv, args.fields, args.x_axis, args.out_png)


if __name__ == "__main__":
    main()
