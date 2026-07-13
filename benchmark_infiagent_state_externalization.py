#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import shutil
import statistics
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

try:
    from openai import OpenAI
except Exception:  # pragma: no cover - optional runtime dependency
    OpenAI = None  # type: ignore[assignment]

from sc2_controller import build_controller_summary, make_controller_state
from sc2_hierarchy import (
    heuristic_opponent_belief,
    heuristic_strategy_directive,
    render_opponent_belief,
    render_strategy_directive,
)
from sc2_state_workspace import StateWorkspace
from sc2_strategy import build_prompt_strategy_brief, extract_strategy_context, retrieve_strategy_docs
from run_agent_multiturn_bailian import build_policy_prompt, format_history


ROOT = Path(__file__).resolve().parent
SAMPLE_OBS_PATH = ROOT / "sample_obs.txt"
SAMPLE_LEGAL_PATH = ROOT / "sample_legal_actions.json"
TRACE_PATH = ROOT / "real_eval" / "enhanced_local_trace_v3.json"
OUT_DIR = ROOT / "benchmark_reports"
OUT_JSON = OUT_DIR / "infiagent_state_benchmark.json"
OUT_MD = OUT_DIR / "infiagent_state_benchmark.md"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api-key", type=str, default="")
    parser.add_argument("--base-url", type=str, default="https://dashscope.aliyuncs.com/compatible-mode/v1")
    parser.add_argument("--model", type=str, default="qwen-plus")
    parser.add_argument("--online-repeats", type=int, default=1)
    parser.add_argument("--online-max-tokens", type=int, default=160)
    parser.add_argument("--online-timeout", type=float, default=120.0)
    return parser.parse_args()


def approx_token_count(text: str) -> int:
    try:
        import tiktoken  # type: ignore

        enc = tiktoken.get_encoding("cl100k_base")
        return len(enc.encode(text))
    except Exception:
        # Coarse fallback for English-heavy prompts.
        return max(1, len(re.findall(r"\w+|[^\w\s]", text, re.UNICODE)))


def load_inputs() -> tuple[str, List[str], List[Dict[str, Any]]]:
    obs_text = SAMPLE_OBS_PATH.read_text(encoding="utf-8")
    legal_actions = json.loads(SAMPLE_LEGAL_PATH.read_text(encoding="utf-8"))
    trace_blob = json.loads(TRACE_PATH.read_text(encoding="utf-8"))
    trace = list(trace_blob.get("trace") or [])
    history: List[Dict[str, Any]] = []
    for idx, step in enumerate(trace, start=1):
        decision = dict(step.get("decision") or {})
        action_text = str(decision.get("action_text", "")).strip()
        if not action_text:
            continue
        history.append(
            {
                "action_text": action_text,
                "score": step.get("decision", {}).get("score", ""),
                "apply_response": step.get("apply_response", {}),
                "step_idx": idx,
            }
        )
    if not history:
        raise RuntimeError(f"No action history extracted from {TRACE_PATH}")
    return obs_text, [str(x) for x in legal_actions], history


def build_full_history_prompt(
    *,
    obs_text: str,
    legal_actions: List[str],
    history: Sequence[Dict[str, Any]],
    strategy_brief: str,
    strategy_directive_text: str,
    opponent_belief_text: str,
    topk: int = 3,
) -> str:
    history_text = format_history(list(history), keep_last=max(1, len(history)))
    legal_lines = [f"{i}. {x}" for i, x in enumerate(legal_actions or [], start=1)]
    legal_text = "\n".join(legal_lines) if legal_lines else "None"
    return f"""
You are a StarCraft II macro policy assistant.

Choose exactly {topk} candidate actions.

Hard rules:
1. You must choose ONLY from the provided legal action list.
2. Do not invent new actions.
3. Do not paraphrase legal actions.
4. action_text must exactly match one legal action string.
5. If there are fewer than {topk} distinct legal actions, repeat the safest legal action.

Return JSON only:
{{
  "candidates": [
    {{
      "action_type": "NO_OP|TRAIN|BUILD|SCOUT|ATTACK|DEFEND|EXPAND|RESEARCH|ECONOMY",
      "action_text": "must exactly match one legal action string",
      "target": "optional",
      "priority": 1,
      "reason": "brief reason"
    }}
  ]
}}

Long history:
{history_text}

Retrieved strategic memory:
{strategy_brief or "None"}

Active strategy directive:
{strategy_directive_text or "None"}

Opponent belief:
{opponent_belief_text or "None"}

Current observation:
{obs_text}

Legal actions:
{legal_text}
""".strip()


def build_state_snapshot_prompt(
    *,
    obs_text: str,
    legal_actions: List[str],
    recent_history: Sequence[Dict[str, Any]],
    state_snapshot_text: str,
    strategy_brief: str,
    strategy_directive_text: str,
    opponent_belief_text: str,
    topk: int = 3,
) -> str:
    recent_history_text = format_history(list(recent_history), keep_last=max(1, len(recent_history)))
    legal_lines = [f"{i}. {x}" for i, x in enumerate(legal_actions or [], start=1)]
    legal_text = "\n".join(legal_lines) if legal_lines else "None"
    return f"""
You are a StarCraft II macro policy assistant.

Choose exactly {topk} candidate actions.

Hard rules:
1. You must choose ONLY from the provided legal action list.
2. Do not invent new actions.
3. Do not paraphrase legal actions.
4. action_text must exactly match one legal action string.
5. If there are fewer than {topk} distinct legal actions, repeat the safest legal action.

Return JSON only:
{{
  "candidates": [
    {{
      "action_type": "NO_OP|TRAIN|BUILD|SCOUT|ATTACK|DEFEND|EXPAND|RESEARCH|ECONOMY",
      "action_text": "must exactly match one legal action string",
      "target": "optional",
      "priority": 1,
      "reason": "brief reason"
    }}
  ]
}}

Authoritative task state snapshot:
{state_snapshot_text}

Recent history window:
{recent_history_text}

Retrieved strategic memory:
{strategy_brief or "None"}

Active strategy directive:
{strategy_directive_text or "None"}

Opponent belief:
{opponent_belief_text or "None"}

Current observation:
{obs_text}

Legal actions:
{legal_text}
""".strip()


def time_prompt_build(fn, repeats: int = 120) -> float:
    samples: List[float] = []
    for _ in range(repeats):
        t0 = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - t0) * 1000.0)
    return statistics.mean(samples)


def make_workspace_snapshot(
    *,
    obs_text: str,
    legal_actions: List[str],
    context: Dict[str, Any],
    controller_summary: Dict[str, Any],
    strategy_directive: Dict[str, Any],
    opponent_belief: Dict[str, Any],
    recent_history: Sequence[Dict[str, Any]],
) -> str:
    temp_root = ROOT / ".tmp_infiagent_bench"
    if temp_root.exists():
        shutil.rmtree(temp_root)
    workspace = StateWorkspace.create(
        temp_root,
        runner_name="bench",
        mode="state",
        metadata={"source": "benchmark"},
    )
    workspace.persist_pre_step(
        step_idx=0,
        obs_text=obs_text,
        status={},
        legal_actions=legal_actions,
        context=context,
        controller_summary=controller_summary,
        strategy_directive=strategy_directive,
        opponent_belief=opponent_belief,
        recent_history=recent_history,
    )
    snapshot_text = (workspace.root / "current_state.md").read_text(encoding="utf-8")
    shutil.rmtree(temp_root, ignore_errors=True)
    return snapshot_text


def _invoke_model(
    client: Any,
    *,
    model: str,
    prompt: str,
    max_tokens: int,
) -> Dict[str, Any]:
    started = time.perf_counter()
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": "You are a StarCraft II macro policy assistant."},
            {"role": "user", "content": prompt},
        ],
        temperature=0.0,
        max_tokens=max_tokens,
    )
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    usage = getattr(resp, "usage", None)
    usage_dict: Dict[str, Any] = {}
    if usage is not None:
        for key in ["prompt_tokens", "completion_tokens", "total_tokens"]:
            value = getattr(usage, key, None)
            if value is not None:
                usage_dict[key] = value
    content = ""
    try:
        content = resp.choices[0].message.content or ""
    except Exception:
        content = ""
    return {
        "elapsed_ms": elapsed_ms,
        "usage": usage_dict,
        "content_preview": content[:200],
    }


def maybe_run_online_latency_benchmark(
    *,
    api_key: str,
    base_url: str,
    model: str,
    repeats: int,
    max_tokens: int,
    prompts: Sequence[Dict[str, Any]],
    timeout: float,
) -> Optional[Dict[str, Any]]:
    if not api_key:
        return None
    if OpenAI is None:
        raise RuntimeError("openai package is not installed; cannot run online benchmark")
    client = OpenAI(api_key=api_key, base_url=base_url, timeout=timeout, max_retries=1)
    rows: List[Dict[str, Any]] = []
    for item in prompts:
        latencies: List[float] = []
        prompt_usages: List[int] = []
        completion_usages: List[int] = []
        total_usages: List[int] = []
        for _ in range(max(1, repeats)):
            result = _invoke_model(client, model=model, prompt=str(item["prompt"]), max_tokens=max_tokens)
            latencies.append(float(result["elapsed_ms"]))
            usage = dict(result.get("usage") or {})
            if "prompt_tokens" in usage:
                prompt_usages.append(int(usage["prompt_tokens"]))
            if "completion_tokens" in usage:
                completion_usages.append(int(usage["completion_tokens"]))
            if "total_tokens" in usage:
                total_usages.append(int(usage["total_tokens"]))
        rows.append(
            {
                "label": str(item["label"]),
                "history_steps": int(item["history_steps"]),
                "prompt_type": str(item["prompt_type"]),
                "elapsed_ms_mean": statistics.mean(latencies),
                "elapsed_ms_min": min(latencies),
                "elapsed_ms_max": max(latencies),
                "latency_samples_ms": latencies,
                "prompt_tokens_mean": statistics.mean(prompt_usages) if prompt_usages else None,
                "completion_tokens_mean": statistics.mean(completion_usages) if completion_usages else None,
                "total_tokens_mean": statistics.mean(total_usages) if total_usages else None,
            }
        )
    paired: List[Dict[str, Any]] = []
    by_history: Dict[int, Dict[str, Dict[str, Any]]] = {}
    for row in rows:
        by_history.setdefault(int(row["history_steps"]), {})[str(row["prompt_type"])] = row
    for history_steps, group in sorted(by_history.items()):
        full_row = group.get("full_history")
        state_row = group.get("state_snapshot")
        if not full_row or not state_row:
            continue
        full_latency = float(full_row["elapsed_ms_mean"])
        state_latency = float(state_row["elapsed_ms_mean"])
        paired.append(
            {
                "history_steps": history_steps,
                "full_history_elapsed_ms_mean": full_latency,
                "state_snapshot_elapsed_ms_mean": state_latency,
                "latency_improvement_ratio": (full_latency - state_latency) / full_latency if full_latency > 0 else 0.0,
            }
        )
    return {
        "provider_base_url": base_url,
        "model": model,
        "repeats": max(1, repeats),
        "rows": rows,
        "paired_summary": paired,
    }


def main() -> None:
    args = parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    obs_text, legal_actions, full_history = load_inputs()
    context = extract_strategy_context(obs_text)
    controller_summary = build_controller_summary(make_controller_state(), 0, context)
    opponent_belief = heuristic_opponent_belief(obs_text, context=context, history=full_history[-4:], step_idx=0)
    strategy_directive = heuristic_strategy_directive(
        obs_text,
        context=context,
        current_phase=str(controller_summary.get("phase", "")),
        opponent_belief=opponent_belief,
        history=full_history[-4:],
        step_idx=0,
    )
    retrieval = retrieve_strategy_docs(
        obs_text,
        legal_actions=legal_actions,
        history=full_history[-4:],
        context=context,
        topk=3,
    )
    strategy_brief = build_prompt_strategy_brief(retrieval)
    strategy_directive_text = render_strategy_directive(strategy_directive)
    opponent_belief_text = render_opponent_belief(opponent_belief)
    actual_state_snapshot = make_workspace_snapshot(
        obs_text=obs_text,
        legal_actions=legal_actions,
        context=context,
        controller_summary=controller_summary,
        strategy_directive=strategy_directive,
        opponent_belief=opponent_belief,
        recent_history=full_history[-4:],
    )

    actual_before_prompt = build_policy_prompt(
        obs_text,
        3,
        legal_actions,
        full_history[-4:],
        strategy_brief=strategy_brief,
        strategy_directive_text=strategy_directive_text,
        opponent_belief_text=opponent_belief_text,
        state_snapshot_text=actual_state_snapshot,
    )
    actual_after_prompt = build_policy_prompt(
        obs_text,
        3,
        legal_actions,
        full_history[-4:],
        strategy_brief=strategy_brief,
        strategy_directive_text=strategy_directive_text,
        opponent_belief_text=opponent_belief_text,
    )

    history_lengths = [10, 20, 50, 100]
    rows: List[Dict[str, Any]] = []
    online_prompts: List[Dict[str, Any]] = []
    for n in history_lengths:
        hist = full_history[: min(n, len(full_history))]
        recent = hist[-4:]
        state_snapshot = make_workspace_snapshot(
            obs_text=obs_text,
            legal_actions=legal_actions,
            context=context,
            controller_summary=controller_summary,
            strategy_directive=strategy_directive,
            opponent_belief=opponent_belief,
            recent_history=recent,
        )
        full_prompt = build_full_history_prompt(
            obs_text=obs_text,
            legal_actions=legal_actions,
            history=hist,
            strategy_brief=strategy_brief,
            strategy_directive_text=strategy_directive_text,
            opponent_belief_text=opponent_belief_text,
        )
        state_prompt = build_state_snapshot_prompt(
            obs_text=obs_text,
            legal_actions=legal_actions,
            recent_history=recent,
            state_snapshot_text=state_snapshot,
            strategy_brief=strategy_brief,
            strategy_directive_text=strategy_directive_text,
            opponent_belief_text=opponent_belief_text,
        )
        online_prompts.append(
            {
                "label": f"full_history_{len(hist)}",
                "history_steps": len(hist),
                "prompt_type": "full_history",
                "prompt": full_prompt,
            }
        )
        online_prompts.append(
            {
                "label": f"state_snapshot_{len(hist)}",
                "history_steps": len(hist),
                "prompt_type": "state_snapshot",
                "prompt": state_prompt,
            }
        )

        full_tokens = approx_token_count(full_prompt)
        state_tokens = approx_token_count(state_prompt)
        full_chars = len(full_prompt)
        state_chars = len(state_prompt)
        reduction = 1.0 - (state_tokens / full_tokens)
        attention_proxy_reduction = 1.0 - ((state_tokens * state_tokens) / float(full_tokens * full_tokens))
        full_build_ms = time_prompt_build(lambda: build_full_history_prompt(
            obs_text=obs_text,
            legal_actions=legal_actions,
            history=hist,
            strategy_brief=strategy_brief,
            strategy_directive_text=strategy_directive_text,
            opponent_belief_text=opponent_belief_text,
        ))
        state_build_ms = time_prompt_build(lambda: build_state_snapshot_prompt(
            obs_text=obs_text,
            legal_actions=legal_actions,
            recent_history=recent,
            state_snapshot_text=state_snapshot,
            strategy_brief=strategy_brief,
            strategy_directive_text=strategy_directive_text,
            opponent_belief_text=opponent_belief_text,
        ))
        rows.append(
            {
                "history_steps": len(hist),
                "full_history_chars": full_chars,
                "state_snapshot_chars": state_chars,
                "full_history_tokens_est": full_tokens,
                "state_snapshot_tokens_est": state_tokens,
                "token_reduction_ratio": reduction,
                "attention_proxy_reduction_ratio": attention_proxy_reduction,
                "full_prompt_build_ms": full_build_ms,
                "state_prompt_build_ms": state_build_ms,
            }
        )

    online_benchmark: Optional[Dict[str, Any]] = None
    online_benchmark_error = ""
    try:
        online_benchmark = maybe_run_online_latency_benchmark(
            api_key=args.api_key,
            base_url=args.base_url,
            model=args.model,
            repeats=args.online_repeats,
            max_tokens=args.online_max_tokens,
            prompts=online_prompts,
            timeout=args.online_timeout,
        )
    except Exception as exc:
        online_benchmark_error = f"{type(exc).__name__}: {exc}"
    actual_before_tokens = approx_token_count(actual_before_prompt)
    actual_after_tokens = approx_token_count(actual_after_prompt)
    actual_delta_ratio = (
        (actual_before_tokens - actual_after_tokens) / actual_before_tokens
        if actual_before_tokens > 0
        else 0.0
    )
    result = {
        "source_trace": str(TRACE_PATH),
        "sample_obs": str(SAMPLE_OBS_PATH),
        "sample_legal_actions": str(SAMPLE_LEGAL_PATH),
        "actual_runner_prompt_before_tokens_est": actual_before_tokens,
        "actual_runner_prompt_after_tokens_est": actual_after_tokens,
        "actual_runner_prompt_delta_ratio": actual_delta_ratio,
        "benchmark_rows": rows,
        "online_latency_benchmark": online_benchmark,
        "online_latency_benchmark_error": online_benchmark_error,
        "note": (
            "The live runner now uses a workspace snapshot first. The actual policy prompt "
            "becomes smaller by replacing the raw observation block with the persisted state "
            "snapshot while keeping recent history, strategy retrieval, directive, and belief. "
            "The second benchmark still estimates the larger gain available when replacing a "
            "full-history context-centric prompt with an Infi-style state-centric prompt."
        ),
    }
    OUT_JSON.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "# InfiAgent State Externalization Benchmark",
        "",
        "## 结论",
        "",
        f"- 当前实际 runner 路径：prompt 估计 token 数从 `{result['actual_runner_prompt_before_tokens_est']}` 到 `{result['actual_runner_prompt_after_tokens_est']}`，**降幅约 {result['actual_runner_prompt_delta_ratio']:.1%}**。",
        "- 原因：当前实现已经改成 `workspace snapshot first`，真实 policy prompt 会优先读取 `current_state.md`，并在有快照时省略原始 observation 大段文本。",
        "- 额外构造的 Infi-style 对照基准显示：若把“完整历史塞进 prompt”改为“状态快照 + 最近 4 步”，上下文规模会显著下降。",
        "",
        "## 基准表",
        "",
        "| 历史步数 | Full-History Token 估计 | State-Snapshot Token 估计 | Token 降幅 | 理论注意力负载降幅 | Full Prompt 构造耗时(ms) | State Prompt 构造耗时(ms) |",
        "|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        lines.append(
            "| {history_steps} | {full_history_tokens_est} | {state_snapshot_tokens_est} | {token_reduction_ratio:.1%} | {attention_proxy_reduction_ratio:.1%} | {full_prompt_build_ms:.3f} | {state_prompt_build_ms:.3f} |".format(
                **row
            )
        )
    if online_benchmark:
        lines.extend(
            [
                "",
                "## 在线模型时延测试",
                "",
                f"- Provider Base URL: `{online_benchmark['provider_base_url']}`",
                f"- Model: `{online_benchmark['model']}`",
                f"- Repeats per prompt: `{online_benchmark['repeats']}`",
                "",
                "| 历史步数 | Full-History 平均时延(ms) | State-Snapshot 平均时延(ms) | 时延改善比例 |",
                "|---:|---:|---:|---:|",
            ]
        )
        for row in online_benchmark.get("paired_summary", []):
            lines.append(
                "| {history_steps} | {full_history_elapsed_ms_mean:.1f} | {state_snapshot_elapsed_ms_mean:.1f} | {latency_improvement_ratio:.1%} |".format(
                    **row
                )
            )
    elif online_benchmark_error:
        lines.extend(
            [
                "",
                "## 在线模型时延测试",
                "",
                f"- 在线测试未完成：`{online_benchmark_error}`",
            ]
        )
    lines.extend(
        [
            "",
            "## 方法说明",
            "",
            "- `Full-History`：将完整动作历史直接串进 policy prompt，模拟典型 context-centric 长期 Agent。",
            "- `State-Snapshot`：使用 `sc2_state_workspace.py` 生成的紧凑状态快照，加上最近 4 步历史，模拟 Infi-style state-centric 提示组织。",
            "- `Token` 为离线估计值；若环境可用 `tiktoken` 则使用 `cl100k_base`，否则使用规则化近似。",
            "- `理论注意力负载降幅` 采用 token 数平方近似，仅作为上下文负担代理指标，不等同于真实 API 延迟。",
            "",
            "## 结果解释",
            "",
            "- 对当前代码而言，`workspace` 既提供了“长期状态可审计、可回读、可裁剪”的能力，也已经开始缩短真实 policy prompt。",
            "- 更大幅度的收益仍然来自把更长的上下文历史替换成状态快照；历史越长，Infi-style 的优势越明显。",
        ]
    )
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print(f"\n[WROTE] {OUT_JSON}")
    print(f"[WROTE] {OUT_MD}")


if __name__ == "__main__":
    main()
