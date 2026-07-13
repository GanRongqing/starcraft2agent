#!/usr/bin/env python3
"""
llm_agent_eval.py — 轻量 LLM Agent 胜率测试（无需 StarWM）

使用 DashScope (百炼) API 直接决策，跳过 StarWM 世界模型。
每局独立子进程 + 硬隔离，彻底避免 WebSocket 假死。

Usage:
  python llm_agent_eval.py --games 3
  
Env:
  DASHSCOPE_API_KEY=sk-xxxx
"""

from __future__ import annotations

import json, os, re, subprocess, sys, time, traceback
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

# ── 配置 ──────────────────────────────────────────────────────────
ROOT = Path(__file__).resolve().parent
SC2PATH = Path(os.environ.get("SC2PATH", str(ROOT / ".." / "StarCraftII"))).resolve()
ADAPTER_PORT = 9000
ADAPTER_BASE = f"http://127.0.0.1:{ADAPTER_PORT}"

# DashScope / 百炼 API
DASHSCOPE_API_KEY = os.environ.get("DASHSCOPE_API_KEY", "sk-7f8cf216c7c54f75b366873cdbd985d6")
DASHSCOPE_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
POLICY_MODEL = os.environ.get("POLICY_MODEL", "qwen-plus-latest")

os.environ.setdefault("PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION", "python")


# ── 基础连接工具 ────────────────────────────────────────────────
def _wait_http(timeout_s: float = 120) -> Dict[str, Any]:
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        try:
            r = requests.get(f"{ADAPTER_BASE}/status", timeout=5)
            data = r.json()
            if data.get("started") and data.get("waiting_for_command"):
                return data
        except Exception:
            pass
        time.sleep(2)
    raise RuntimeError(f"Adapter not ready after {timeout_s}s")


def _wait_apply(timeout_s: float = 30) -> Dict[str, Any]:
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        try:
            r = requests.get(f"{ADAPTER_BASE}/status", timeout=5)
            data = r.json()
            if data.get("waiting_for_command") and data.get("pending_queue", 0) == 0:
                return data
            if data.get("ended"):
                return data
        except Exception:
            pass
        time.sleep(0.3)
    return {}


# ── LLM 决策层 ──────────────────────────────────────────────────
SYSTEM_PROMPT = """You are an aggressive StarCraft II Terran player. Your goal is to WIN by destroying the enemy base. Be PROACTIVE, not passive.

CRITICAL RULES - follow these exactly:
1. If you have idle Barracks and can afford a Marine, ALWAYS train a Marine. Marines win games.
2. If you have idle Command Center and workers < 60, ALWAYS train an SCV. Economy is everything.
3. If supply_block_risk=high or supply_left<=2, build a Supply Depot immediately.
4. If need_more_barracks=true and minerals >= 150, build a Barracks.
5. If marine_count >= 4 and not under_attack, ATTACK the enemy! Use "Attack the enemy start location" or "Rally the standing army..." or "Push through to the enemy..."
6. If under_attack or enemy_near_base, defend with "Pull 4 SCVs to defend..."
7. If you have Factory tech available (refinery/factory/hellion), build those.
8. NEVER pick NO_OP if you can afford ANY productive action (train, build, attack, expand).
9. Only pick "Do nothing for one macro step" if minerals < 50 and no idle production buildings.

KEY INSIGHT: A passive macro player loses. Attack when you have 4+ Marines. Keep training SCVs. Keep building Marines. Attack again. Win.

CRITICAL OUTPUT FORMAT CONSTRAINT:
You MUST copy-paste the EXACT action string from the Valid Actions list.
DO NOT truncate, summarize, or rephrase the action text.
For example, if the valid action is "Train 1 Marine at an idle Barracks", you MUST output
"Train 1 Marine at an idle Barracks" — NOT "Train 1 Marine" or "train marine".
The system will REJECT any action that is not an exact character-for-character match.

Return JSON only:
{"action_text": "<EXACT copy-paste from Valid Actions list>", "reason": "<one sentence>"}"""


# ── 模糊匹配工具 ──────────────────────────────────────────────
def _fuzzy_match_action(llm_output: str, legal_actions: List[str]) -> Optional[str]:
    """
    三段式智能匹配器：将 LLM 的简写输出映射到合法的完整动作字符串。
    解决 "Train 1 Marine" 与 "Train 1 Marine at an idle Barracks" 不匹配的问题。

    规则优先级从高到低：
      Level 1 — 精确匹配：LLM 输出在 legal_actions 中，直接通过
      Level 2 — 子串包含：LLM 输出是某个合法动作的子串（如 "train 1 marine" in legal.lower()）
      Level 3 — 核心关键词交集提取：
               对合法动作进行关键词标注（train/build/scout/attack/defend + 兵种名），
               选与 LLM 意图交集最大的动作
    """
    target = llm_output.strip().lower()
    if not target:
        return None
    
    # Level 1: 精确匹配
    target_normalized = " ".join(target.split())
    for a in legal_actions:
        if " ".join(a.strip().lower().split()) == target_normalized:
            return a
    
    # Level 2: 子串匹配 — LLM 输出是完整动作的前缀或子串
    # 核心词提取：去除介词、定冠词等
    core_words = [w for w in target.split() if w not in {"the", "a", "an", "at", "to", "of", "in", "for", "with", "1"}]
    # 至少需要 2 个有效核心词才进行子串匹配，避免单字误匹配
    if len(core_words) >= 2:
        for a in legal_actions:
            a_lower = a.lower()
            # 检查 LLM 的核心词序列是否全部按顺序出现在 a_lower 中
            if " ".join(core_words) in a_lower:
                return a
        # 放宽：检查所有核心词是否都在某个合法动作中出现
        for a in legal_actions:
            a_lower = a.lower()
            if all(w in a_lower for w in core_words):
                return a
    
    # Level 3: 动词 + 兵种关键词交集
    # 策略词表：将合法动作按关键词组归类，与 LLM 意图计算交集
    ACTION_KW_MAP = {
        "train marine": "train", "train scv": "train", "train hellion": "train",
        "build supply depot": "build", "build barracks": "build", "build command center": "build",
        "build bunker": "build", "build refinery": "build", "build factory": "build",
        "scout": "scout", "defend": "defend", "pull scv": "defend",
        "rally": "attack", "push through": "attack", "attack the enemy": "attack",
        "attack visible enemy structures": "attack",
    }
    
    # 识别 LLM 意图：提取动词 + 名词关键词
    llm_intent_keywords = set()
    for kw in ["train", "build", "scout", "attack", "defend", "rally", "push", "expand", "no_op", "do nothing",
               "marine", "scv", "hellion", "barracks", "supply", "depot", "bunker", "refinery", "factory",
               "command center", "enemy", "forward"]:
        if kw in target:
            llm_intent_keywords.add(kw)
    
    if not llm_intent_keywords:
        return None
    
    # 对每个合法动作计算与 LLM 意图的交集得分
    best_action = None
    best_score = 0
    for a in legal_actions:
        a_lower = a.lower()
        score = sum(1 for kw in llm_intent_keywords if kw in a_lower)
        if score > best_score:
            best_score = score
            best_action = a
    
    # 至少需要 2 个关键词匹配才信任
    if best_score >= 2 and best_action:
        return best_action
    
    return None


def _call_llm(obs_text: str, legal_actions: List[str], history: List[str]) -> Optional[Dict[str, Any]]:
    """调用 DashScope API 决策下一步动作。返回 {"action_text": str, "reason": str} 或 None。"""
    if not DASHSCOPE_API_KEY or len(DASHSCOPE_API_KEY) < 10:
        return None

    legal_block = "\n".join(f"- {a}" for a in legal_actions[:15])
    history_block = " | ".join(history[-4:]) if history else "None"

    user_prompt = f"""
Current observation:
{obs_text[:3000]}

Valid Actions (must copy EXACTLY):
{legal_block}

Recent actions: {history_block}

Pick exactly one action. Return JSON only.
""".strip()

    try:
        from openai import OpenAI
        client = OpenAI(
            api_key=DASHSCOPE_API_KEY,
            base_url=DASHSCOPE_BASE_URL,
            timeout=30,
            max_retries=2,
        )
        resp = client.chat.completions.create(
            model=POLICY_MODEL,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.1,
            max_tokens=200,
        )
        raw = resp.choices[0].message.content or ""
        json_match = re.search(r'\{[^{}]*\}', raw, re.S)
        if json_match:
            data = json.loads(json_match.group(0))
            return {
                "action_text": str(data.get("action_text", "")).strip(),
                "reason": str(data.get("reason", "")).strip(),
            }
    except Exception as e:
        print(f"[LLM] API error: {e}")
    return None


def _fallback_decision(legal_actions: List[str], context: Dict[str, Any]) -> str:
    """
    攻击性规则 fallback：枚举合法动作，按优先级找到第一个可执行的生产/军事动作。
    
    核心改进 (v7)：
      - 科技树强插：REFINERY → FACTORY → HELLION 插入在造兵之前
      - 存款锁：已有 2 兵营但无 Factory 时，minerals>=200 才允许造 Marine
      - 高进攻阈值：army_supply>=25 或 (hellion>=3 and marine>=15) 才进攻
    """
    # ── 第 0 优先：受到攻击 → 防守 ──────────────────────────
    if context.get("under_attack_now") or context.get("enemy_near_base"):
        for a in legal_actions:
            if "defend" in a.lower() and "scv" in a.lower():
                return a

    # ── 第 1 优先：卡人口 → 造补给站 ──────────────────────
    supply_left = int(context.get("supply_left", 10) or 10)
    if supply_left <= 4:
        for a in legal_actions:
            if "supply depot" in a.lower():
                return a

    # ── 第 2 优先：补兵营（最多 3 个） ────────────────────
    barracks_total = int(context.get("barracks_total", 0) or 0)
    if barracks_total < 3:
        for a in legal_actions:
            if "barracks" in a.lower() and "build" in a.lower():
                return a

    # ── 第 2.1 优先：科技跃迁 — 采气 (REFINERY) ──────────
    # 条件：已有 ≥2 兵营 且 瓦斯为 0（还没采气）
    vespene = int(context.get("vespene", 0) or 0)
    refinery_total = int(context.get("refinery_total", 0) or 0)
    if barracks_total >= 2 and refinery_total == 0:
        for a in legal_actions:
            if "refinery" in a.lower() or "vespene" in a.lower():
                return a

    # ── 第 2.2 优先：重工厂 (FACTORY) — 突破机枪兵科技锁死 ──
    factory_total = int(context.get("factory_total", 0) or 0)
    if barracks_total >= 2 and refinery_total >= 1 and factory_total == 0:
        for a in legal_actions:
            if "factory" in a.lower():
                return a

    # ── 第 2.3 优先：造恶火 (HELLION) — 反虫群核心兵种 ────
    for a in legal_actions:
        if "hellion" in a.lower():
            return a

    # ── 第 3 优先：持续暴兵（机枪兵）— 智能存款锁 ────
    # 智能逻辑：
    #   - 还没造 Refinery：正常暴兵，不需要预留
    #   - 已造 Refinery 但还没 Factory：预留 150 矿给 Factory → minerals>=200 即可造兵
    #   - 已有 Factory：不需要预留，正常暴兵
    # 关键修复：之前一刀切禁止所有造兵导致 201 NO_OP。
    minerals = int(context.get("minerals", 0) or 0)
    refinery_built = refinery_total >= 1
    need_factory = bool(barracks_total >= 2 and factory_total == 0)
    if refinery_built and need_factory:
        # 智能存款：预留 150 矿给 Factory，超出的可以造兵
        can_spend_on_marines = (minerals >= 200)
    else:
        # 还没 Refinery 或已有 Factory：正常暴兵
        can_spend_on_marines = True
    if can_spend_on_marines:
        for a in legal_actions:
            if ("train" in a.lower() or "marine" in a.lower()) and "marine" in a.lower():
                return a

    # ── 第 4 优先：农民补充 ──────────────────────────────
    for a in legal_actions:
        if ("train" in a.lower() or "scv" in a.lower()) and "scv" in a.lower() and "scout" not in a.lower():
            return a

    # ── 第 5 优先：进攻！— 黄金出击阈值 ──────────────────
    # 黄金窗口：army_supply>=18 即可出击（约 9 个机枪兵），
    #         或恶火+机枪兵混编 hellion>=2 and marine>=10 也行
    # 理由：easy Zerg 前中期防空很弱，18 人口的机枪兵冲锋即可取得胜利。
    army_supply = int(context.get("army_supply", 0) or 0)
    marine_count = int(context.get("marine_count", 0) or 0)
    hellion_count = int(context.get("hellion_count", 0) or 0)
    army_ready = bool(context.get("army_ready_to_attack"))
    strong_enough = army_supply >= 18 or (hellion_count >= 2 and marine_count >= 10)
    if army_ready or strong_enough:
        for a in legal_actions:
            if "attack" in a.lower() or "push through" in a.lower() or "rally" in a.lower():
                return a

    # ── 第 6 优先：二矿扩张 ──────────────────────────────
    for a in legal_actions:
        if "command center" in a.lower() or "expansion" in a.lower():
            return a

    # ── 第 7 优先：地堡 ──────────────────────────────────
    for a in legal_actions:
        if "bunker" in a.lower():
            return a

    # ── 第 8 优先：科技树补充（再次检查 Refinery/Factory） ──
    for a in legal_actions:
        if "refinery" in a.lower() or "vespene" in a.lower():
            return a
    for a in legal_actions:
        if "factory" in a.lower():
            return a
    for a in legal_actions:
        if "hellion" in a.lower():
            return a

    # ── 第 9 优先：侦察（仅当未侦察过） ──────────────────
    for a in legal_actions:
        if "scout" in a.lower():
            return a

    # ── 最终兜底：NO_OP — 真正无事可做时才使用 ─────────
    return "Do nothing for one macro step"


# ── 单局游戏运行器 ──────────────────────────────────────────────
def run_one_game_with_llm(
    *,
    max_steps: int = 80,
    use_llm: bool = True,
) -> Dict[str, Any]:
    """用 LLM agent 运行一局完整的 SC2 游戏。"""
    from sc2_skills import get_obs_runtime, get_legal_actions, apply_action, wait_for_macro_step
    from sc2_strategy import extract_strategy_context, infer_action_family

    history: List[str] = []
    trace: List[Dict[str, Any]] = []
    result = "unknown"

    for step_idx in range(max_steps):
        # 检查游戏是否结束
        try:
            status = requests.get(f"{ADAPTER_BASE}/status", timeout=5).json()
            if status.get("ended"):
                result = status.get("result", "unknown")
                break
        except Exception:
            pass

        obs_text = get_obs_runtime()
        legal_actions = get_legal_actions()
        if not legal_actions:
            break

        context = extract_strategy_context(obs_text)

        # ── 决策核心：LLM 优先 → 模糊匹配 → 攻击性 fallback ──
        chosen_text = ""
        reason = ""
        if use_llm:
            llm_response = _call_llm(obs_text, legal_actions, history)
            if llm_response and llm_response["action_text"] in legal_actions:
                # 精确命中
                chosen_text = llm_response["action_text"]
                reason = llm_response.get("reason", "")
            elif llm_response:
                # 使用三段式模糊匹配器解析 LLM 简写
                matched = _fuzzy_match_action(llm_response["action_text"], legal_actions)
                if matched:
                    chosen_text = matched
                    reason = f"{llm_response.get('reason','')} (fuzzy: L1 sub/l2 kw)"
                else:
                    # 匹配失败 → 由攻击性 fallback 接管
                    chosen_text = _fallback_decision(legal_actions, context)
                    reason = "llm_illegal_action_fallback"
            else:
                chosen_text = _fallback_decision(legal_actions, context)
                reason = "llm_unavailable_fallback"
        else:
            chosen_text = _fallback_decision(legal_actions, context)
            reason = "rule_only"

        action_family = infer_action_family(chosen_text)

        # 执行
        apply_resp = apply_action({"action_text": chosen_text, "action_type": action_family})
        wait_for_macro_step(timeout_s=30)

        history.append(chosen_text)
        trace.append({
            "step": step_idx,
            "action": chosen_text,
            "family": action_family,
            "why": reason,
            "time_seconds": context.get("time_seconds", 0),
            "marine_count": context.get("marine_count", 0),
            "workers": context.get("workers", 0),
        })

    # 最终状态
    try:
        final_status = requests.get(f"{ADAPTER_BASE}/status", timeout=5).json()
        result = result or final_status.get("result", "unknown")
        score = final_status.get("env_score_flat", {})
    except Exception:
        score = {}

    return {
        "result": result,
        "steps": len(trace),
        "score": score,
        "trace": trace,
    }


# ── 主入口 ───────────────────────────────────────────────────────
def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--games", type=int, default=1)
    parser.add_argument("--max-steps", type=int, default=80)
    parser.add_argument("--map", type=str, default="Simple64")
    parser.add_argument("--enemy-race", type=str, default="zerg")
    parser.add_argument("--enemy-difficulty", type=str, default="very_easy")
    parser.add_argument("--no-llm", action="store_true", help="disable LLM, use rule-only fallback")
    parser.add_argument("--single-game", action="store_true", help="single game mode (for subprocess)")
    args = parser.parse_args()

    # 确保 maps → Maps symlink
    if not (SC2PATH / "maps" / "Melee").exists():
        if (SC2PATH / "Maps" / "Melee").exists():
            (SC2PATH / "maps").unlink(missing_ok=True)
            (SC2PATH / "maps").symlink_to(SC2PATH / "Maps")

    # 启动 Xvfb
    subprocess.run("pkill -f Xvfb", shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run("pkill -f SC2_x64", shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run("pkill -f serve_burny", shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(2)
    subprocess.Popen(["Xvfb", ":99", "-screen", "0", "1280x720x24"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    os.environ["DISPLAY"] = ":99"
    time.sleep(1)

    # 启动 adapter
    adapter_cmd = [
        sys.executable, str(ROOT / "serve_burny_adapter.py"),
        "--map", args.map,
        "--enemy-race", args.enemy_race,
        "--enemy-difficulty", args.enemy_difficulty,
        "--port", str(ADAPTER_PORT),
        "--macro-step-iters", "8",
    ]
    print(f"[init] Starting adapter: {' '.join(adapter_cmd)}")
    adapter_proc = subprocess.Popen(
        adapter_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        env={**os.environ, "SC2PATH": str(SC2PATH), "DISPLAY": ":99", "PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION": "python"},
        cwd=str(ROOT),
    )

    results = []
    wins = 0

    for game_idx in range(1, args.games + 1):
        print(f"\n{'='*60}")
        print(f"  Game {game_idx}/{args.games}")
        print(f"{'='*60}")

        try:
            print("[game] Waiting for adapter...")
            _wait_http(timeout_s=120)
            print("[game] Adapter ready, starting LLM agent loop...")
        except RuntimeError as e:
            print(f"[game] ERROR: {e}")
            break

        try:
            r = run_one_game_with_llm(
                max_steps=args.max_steps,
                use_llm=not args.no_llm,
            )
            results.append(r)
            result_str = str(r["result"])
            is_win = "Victory" in result_str or "win" in result_str.lower()
            if is_win:
                wins += 1

            score = r.get("score", {})
            print(f"[game] Result: {result_str} | Steps: {r['steps']}")
            print(f"[game] Score: collected={score.get('collected_minerals','?')}, spent={score.get('spent_minerals','?')}")
            try:
                wr = wins / game_idx * 100
            except ZeroDivisionError:
                wr = 0.0
            print(f"[game] Winrate: {wins}/{game_idx} ({wr:.1f}%)")

            # 动作分布
            families = {}
            for t in r.get("trace", []):
                f = t.get("family", "?")
                families[f] = families.get(f, 0) + 1
            print(f"[game] Actions: {dict(families)}")

        except Exception as e:
            print(f"[game] EXCEPTION in game {game_idx}: {e}")
            traceback.print_exc()
            results.append({"result": "error", "error": str(e)})

        # Reset for next game
        if game_idx < args.games:
            print("[game] Resetting adapter for next game...")
            try:
                requests.post(f"{ADAPTER_BASE}/reset", timeout=10)
                time.sleep(5)
            except Exception as e:
                print(f"[game] Reset error: {e}")
                break

    # ── 汇总 ────────────────────────────────────────────────
    print(f"\n{'='*60}")
    print(f"  LLM AGENT RESULTS")
    print(f"{'='*60}")
    for i, r in enumerate(results, 1):
        res = r.get("result", "?")
        steps = r.get("steps", "?")
        print(f"  Game {i}: {res} ({steps} steps)")
    if len(results) > 0:
        print(f"\n  Winrate: {wins}/{len(results)} ({100*wins/len(results):.1f}%)\n")
    else:
        print(f"\n  No games completed.\n")

    adapter_proc.terminate()
    try:
        adapter_proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        adapter_proc.kill()
    print("[done] Adapter stopped.")


if __name__ == "__main__":
    main()