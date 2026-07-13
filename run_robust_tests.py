#!/usr/bin/env python3
"""
run_robust_tests.py — 子进程硬隔离多局胜率测试脚本

核心设计思路 (Subprocess Hard Reset)：
  - quick_eval.py 的循环模式在 Game 2 时容易发生 WebSocket 假死 / 连接超时，
    因为 Soft Reset (/reset API) 在 burnysc2 无头客户端中无法保证完全清理状态。
  - 本脚本将每局游戏作为一个完全独立的子进程启动，子进程结束后由操作系统
    自动回收所有资源（SC2 客户端端口、Xvfb 内存、文件句柄），彻底消除
    循环模式下的资源泄漏和假死问题。
  - 每局之间自动暂停 3 秒，确保上一局的 SC2 进程完全退出。
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

os.environ.setdefault("PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION", "python")
os.environ.setdefault("SC2PATH", "/root/StarCraftII")

ROOT = Path(__file__).resolve().parent
SC2PATH = os.environ["SC2PATH"]


def run_single_game(
    game_index: int,
    *,
    map_name: str = "Simple64",
    enemy_race: str = "zerg",
    enemy_difficulty: str = "very_easy",
    max_steps: int = 80,
    attack_threshold: int = 4,
    timeout_minutes: int = 10,
) -> dict:
    """
    启动一个完全独立的子进程运行 quick_eval.py --games 1。
    父进程捕获其 stdout，解析关键结果字段后返回给调用方。
    
    返回: {"game": int, "exit_code": int, "result": str, "steps": int, "error": str|None, "elapsed_s": float}
    """
    cmd = [
        sys.executable, str(ROOT / "quick_eval.py"),
        "--games", "1",
        "--max-steps", str(max_steps),
        "--map", map_name,
        "--enemy-race", enemy_race,
        "--enemy-difficulty", enemy_difficulty,
        "--attack-threshold-marines", str(attack_threshold),
        "--attack-timing-override-step", "180",
    ]

    print(f"\n[Game {game_index}] Starting: {' '.join(cmd)}")
    t0 = time.time()

    # 子进程环境变量：显式传递 DISPLAY 和 SC2PATH，确保 Xvfb 连接正确
    env = os.environ.copy()
    env["DISPLAY"] = ":99"
    env["SC2PATH"] = SC2PATH
    env["PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION"] = "python"

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout_minutes * 60,
            cwd=str(ROOT),
            env=env,
        )
    except subprocess.TimeoutExpired:
        elapsed = time.time() - t0
        return {
            "game": game_index,
            "exit_code": -1,
            "result": "timeout",
            "steps": 0,
            "error": f"子进程超时 ({timeout_minutes} 分钟)",
            "elapsed_s": elapsed,
            "raw_output": "",
        }

    elapsed = time.time() - t0
    stdout = proc.stdout or ""
    stderr = proc.stderr or ""

    # 从子进程输出中解析游戏结果
    result_str = "unknown"
    steps = 0
    for line in stdout.splitlines():
        if "Result:" in line and "Steps:" in line:
            # 格式: [game] Result: Victory | Steps: 45
            parts = line.split("|")
            for part in parts:
                part = part.strip()
                if part.startswith("Result:"):
                    result_str = part.split(":", 1)[1].strip()
                if part.startswith("Steps:"):
                    try:
                        steps = int(part.split(":", 1)[1].strip())
                    except ValueError:
                        pass
        if "FINAL RESULTS" in line:
            # 跳过汇总行，取前面的单局结果
            pass

    return {
        "game": game_index,
        "exit_code": proc.returncode,
        "result": result_str,
        "steps": steps,
        "error": stderr.strip()[:500] if stderr.strip() else None,
        "elapsed_s": elapsed,
        "raw_output": stdout,
    }


def main():
    import argparse
    parser = argparse.ArgumentParser(description="子进程硬隔离多局胜率测试")
    parser.add_argument("--games", type=int, default=3, help="总局数 (默认 3)")
    parser.add_argument("--max-steps", type=int, default=80, help="每局最大步数 (默认 80)")
    parser.add_argument("--map", type=str, default="Simple64")
    parser.add_argument("--enemy-race", type=str, default="zerg")
    parser.add_argument("--enemy-difficulty", type=str, default="very_easy")
    parser.add_argument("--attack-threshold", type=int, default=4)
    parser.add_argument("--timeout", type=int, default=10, help="每局超时分钟数 (默认 10)")
    args = parser.parse_args()

    # ── 启动 Xvfb（所有子进程共用同一个 display） ──────────
    print("[init] Starting Xvfb on :99...")
    subprocess.run("pkill -f SC2_x64", shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run("pkill -f Xvfb", shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(2)
    subprocess.Popen(
        ["Xvfb", ":99", "-screen", "0", "1280x720x24"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    time.sleep(1)
    print("[init] Xvfb ready")

    results = []
    wins = 0
    total_completed = 0
    t_start = time.time()

    for game_idx in range(1, args.games + 1):
        # ── 硬隔离：每局启动新子进程 ──────────────────────
        outcome = run_single_game(
            game_idx,
            map_name=args.map,
            enemy_race=args.enemy_race,
            enemy_difficulty=args.enemy_difficulty,
            max_steps=args.max_steps,
            attack_threshold=args.attack_threshold,
            timeout_minutes=args.timeout,
        )
        results.append(outcome)

        # 判断胜负
        is_win = "Victory" in str(outcome["result"]) or "win" in str(outcome["result"]).lower()
        if outcome["exit_code"] == 0 and outcome["result"] not in ("unknown", "error", "timeout"):
            total_completed += 1
            if is_win:
                wins += 1

        # 打印单局摘要
        print(f"[Game {game_idx}] exit_code={outcome['exit_code']}, "
              f"result={outcome['result']}, steps={outcome['steps']}, "
              f"elapsed={outcome['elapsed_s']:.0f}s")
        if outcome["error"]:
            print(f"[Game {game_idx}] ERROR: {outcome['error'][:200]}")

        # ── 暂停释放系统资源（SC2 端口、Xvfb 缓冲） ─────
        if game_idx < args.games:
            print(f"[Game {game_idx}] Waiting 5s for system cleanup...")
            time.sleep(5)

    # ── 汇总 ──────────────────────────────────────────────
    total_elapsed = time.time() - t_start
    print(f"\n{'=' * 60}")
    print(f"  ROBUST TEST RESULTS")
    print(f"{'=' * 60}")
    for r in results:
        print(f"  Game {r['game']:2d}: exit={r['exit_code']:2d}  result={r['result']:20s}  steps={r['steps']:3d}  "
              f"elapsed={r['elapsed_s']:6.0f}s")

    if total_completed > 0:
        winrate = 100 * wins / total_completed
        print(f"\n  Winrate: {wins}/{total_completed} ({winrate:.1f}%)")
    else:
        print(f"\n  无完整对局。检查子进程输出排查原因。")

    print(f"  总耗时: {total_elapsed / 60:.1f} 分钟")

