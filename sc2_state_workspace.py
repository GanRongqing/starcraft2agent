from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence


def _write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _append_jsonl(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False) + "\n")


def _tail_jsonl(path: Path, limit: int) -> List[Dict[str, Any]]:
    if limit <= 0 or not path.exists():
        return []
    rows: List[Dict[str, Any]] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except Exception:
            continue
        if isinstance(item, dict):
            rows.append(item)
    return rows[-limit:]


def _directive_brief(directive: Optional[Dict[str, Any]]) -> str:
    if not directive:
        return "None"
    return " | ".join(
        [
            f"primary={directive.get('primary_goal', '')}",
            f"secondary={directive.get('secondary_goal', '')}",
            f"phase={directive.get('phase_anchor', '')}",
            f"refresh_after={directive.get('refresh_after_step', '')}",
        ]
    )


def _belief_brief(belief: Optional[Dict[str, Any]]) -> str:
    if not belief:
        return "None"
    return " | ".join(
        [
            f"likely={belief.get('likely_strategy', '')}",
            f"confidence={float(belief.get('confidence', 0.0)):.2f}",
            f"threat={belief.get('threat_window', '')}",
        ]
    )


def _controller_brief(controller_summary: Optional[Dict[str, Any]]) -> str:
    summary = dict(controller_summary or {})
    tactical = dict(summary.get("tactical_lock") or {})
    return " | ".join(
        [
            f"phase={summary.get('phase', '')}",
            f"locked_skill={tactical.get('locked_skill', '')}",
            f"stage={tactical.get('stage', '')}",
            f"owner={tactical.get('owner', '')}",
        ]
    )


def _format_recent_history(history: Sequence[Dict[str, Any]]) -> List[str]:
    lines: List[str] = []
    for item in history:
        action_text = str(item.get("action_text", "")).strip()
        if not action_text:
            continue
        score = item.get("score")
        if score is None:
            lines.append(action_text)
        else:
            try:
                lines.append(f"{action_text} (score={float(score):.3f})")
            except Exception:
                lines.append(f"{action_text} (score={score})")
    return lines


class StateWorkspace:
    def __init__(self, root: Path):
        self.root = root
        self.state_dir = root / "state"
        self.steps_dir = self.state_dir / "steps"
        self.journal_dir = root / "journals"
        self.action_history_path = self.journal_dir / "action_history.jsonl"
        self.step_events_path = self.journal_dir / "step_events.jsonl"

    @classmethod
    def create(
        cls,
        base_dir: str | Path,
        *,
        runner_name: str,
        mode: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> "StateWorkspace":
        ts = time.strftime("%Y%m%d_%H%M%S", time.gmtime())
        root = Path(base_dir) / f"{runner_name}_{mode}_{ts}"
        root.mkdir(parents=True, exist_ok=True)
        workspace = cls(root)
        workspace.state_dir.mkdir(parents=True, exist_ok=True)
        workspace.steps_dir.mkdir(parents=True, exist_ok=True)
        workspace.journal_dir.mkdir(parents=True, exist_ok=True)
        _write_json(
            root / "metadata.json",
            {
                "runner_name": runner_name,
                "mode": mode,
                "created_at_utc": ts,
                "metadata": dict(metadata or {}),
            },
        )
        return workspace

    def load_recent_history(self, limit: int) -> List[Dict[str, Any]]:
        return _tail_jsonl(self.action_history_path, limit)

    def load_current_state_text(self) -> str:
        path = self.root / "current_state.md"
        if not path.exists():
            return ""
        return path.read_text(encoding="utf-8")

    def load_current_state_payload(self) -> Dict[str, Any]:
        path = self.root / "current_state.json"
        if not path.exists():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def persist_pre_step(
        self,
        *,
        step_idx: int,
        obs_text: str,
        status: Dict[str, Any],
        legal_actions: Sequence[str],
        context: Dict[str, Any],
        controller_summary: Dict[str, Any],
        strategy_directive: Optional[Dict[str, Any]],
        opponent_belief: Optional[Dict[str, Any]],
        recent_history: Sequence[Dict[str, Any]],
    ) -> None:
        payload = {
            "phase": "pre",
            "step_idx": int(step_idx),
            "obs_text": obs_text,
            "status": dict(status or {}),
            "legal_actions": list(legal_actions or []),
            "context": dict(context or {}),
            "controller_summary": dict(controller_summary or {}),
            "strategy_directive": dict(strategy_directive or {}),
            "opponent_belief": dict(opponent_belief or {}),
            "recent_history": list(recent_history or []),
            "recorded_at_unix": time.time(),
        }
        _write_json(self.steps_dir / f"step_{step_idx:04d}_pre.json", payload)
        self._write_current_state(
            step_idx=step_idx,
            context=context,
            controller_summary=controller_summary,
            strategy_directive=strategy_directive,
            opponent_belief=opponent_belief,
            legal_actions=legal_actions,
            recent_history=recent_history,
            chosen_action=None,
            status=status,
        )
        _append_jsonl(
            self.step_events_path,
            {
                "phase": "pre",
                "step_idx": int(step_idx),
                "controller_phase": controller_summary.get("phase", ""),
                "recorded_at_unix": time.time(),
            },
        )

    def append_action(
        self,
        *,
        step_idx: int,
        action: Dict[str, Any],
        score: float,
        apply_response: Optional[Dict[str, Any]],
    ) -> None:
        payload = {
            "step_idx": int(step_idx),
            "action_text": str(action.get("action_text", "")).strip(),
            "action_type": str(action.get("action_type", "")).strip(),
            "score": float(score),
            "apply_response": dict(apply_response or {}),
            "recorded_at_unix": time.time(),
        }
        _append_jsonl(self.action_history_path, payload)

    def persist_post_step(
        self,
        *,
        step_idx: int,
        chosen_action: Dict[str, Any],
        chosen_score: float,
        apply_response: Optional[Dict[str, Any]],
        next_obs_text: Optional[str],
        status_after: Optional[Dict[str, Any]],
        context_after: Optional[Dict[str, Any]],
        controller_after: Optional[Dict[str, Any]],
        strategy_directive: Optional[Dict[str, Any]],
        opponent_belief: Optional[Dict[str, Any]],
        trace_record: Dict[str, Any],
        recent_history_limit: int,
    ) -> None:
        payload = {
            "phase": "post",
            "step_idx": int(step_idx),
            "chosen_action": dict(chosen_action or {}),
            "chosen_score": float(chosen_score),
            "apply_response": dict(apply_response or {}),
            "next_obs_text": next_obs_text,
            "status_after": dict(status_after or {}),
            "context_after": dict(context_after or {}),
            "controller_after": dict(controller_after or {}),
            "strategy_directive": dict(strategy_directive or {}),
            "opponent_belief": dict(opponent_belief or {}),
            "trace_record": dict(trace_record or {}),
            "recorded_at_unix": time.time(),
        }
        _write_json(self.steps_dir / f"step_{step_idx:04d}_post.json", payload)
        recent_history = self.load_recent_history(recent_history_limit)
        self._write_current_state(
            step_idx=step_idx,
            context=context_after or {},
            controller_summary=controller_after or {},
            strategy_directive=strategy_directive,
            opponent_belief=opponent_belief,
            legal_actions=[],
            recent_history=recent_history,
            chosen_action=chosen_action,
            status=status_after or {},
        )
        _append_jsonl(
            self.step_events_path,
            {
                "phase": "post",
                "step_idx": int(step_idx),
                "chosen_action_text": str(chosen_action.get("action_text", "")).strip(),
                "chosen_score": float(chosen_score),
                "recorded_at_unix": time.time(),
            },
        )

    def finalize(
        self,
        *,
        trace: Sequence[Dict[str, Any]],
        strategy_history: Sequence[Dict[str, Any]],
        opponent_history: Sequence[Dict[str, Any]],
        reflection_result: Optional[Dict[str, Any]],
        reflection_write: Optional[Dict[str, Any]],
        final_status: Dict[str, Any],
    ) -> None:
        _write_json(
            self.root / "final_summary.json",
            {
                "trace_len": len(trace),
                "strategy_history": list(strategy_history),
                "opponent_history": list(opponent_history),
                "reflection_result": dict(reflection_result or {}),
                "reflection_write": dict(reflection_write or {}),
                "final_status": dict(final_status or {}),
            },
        )

    def _write_current_state(
        self,
        *,
        step_idx: int,
        context: Dict[str, Any],
        controller_summary: Dict[str, Any],
        strategy_directive: Optional[Dict[str, Any]],
        opponent_belief: Optional[Dict[str, Any]],
        legal_actions: Sequence[str],
        recent_history: Sequence[Dict[str, Any]],
        chosen_action: Optional[Dict[str, Any]],
        status: Dict[str, Any],
    ) -> None:
        payload = {
            "step_idx": int(step_idx),
            "context": dict(context or {}),
            "controller_summary": dict(controller_summary or {}),
            "strategy_directive": dict(strategy_directive or {}),
            "opponent_belief": dict(opponent_belief or {}),
            "legal_actions": list(legal_actions or []),
            "recent_history": list(recent_history or []),
            "chosen_action": dict(chosen_action or {}),
            "status": dict(status or {}),
            "updated_at_unix": time.time(),
        }
        _write_json(self.root / "current_state.json", payload)

        md_lines = [
            f"# SC2 Agent State Snapshot",
            "",
            f"- step_idx: {step_idx}",
            f"- controller: {_controller_brief(controller_summary)}",
            f"- strategy_directive: {_directive_brief(strategy_directive)}",
            f"- opponent_belief: {_belief_brief(opponent_belief)}",
            f"- chosen_action: {dict(chosen_action or {}).get('action_text', 'None')}",
            "",
            "## Context",
            "```json",
            json.dumps(dict(context or {}), ensure_ascii=False, indent=2),
            "```",
            "",
            "## Recent Actions",
        ]
        recent_lines = _format_recent_history(recent_history)
        if recent_lines:
            for line in recent_lines:
                md_lines.append(f"- {line}")
        else:
            md_lines.append("- None")
        if legal_actions:
            md_lines.extend(
                [
                    "",
                    "## Current Legal Actions",
                ]
            )
            for action in list(legal_actions)[:12]:
                md_lines.append(f"- {action}")
        (self.root / "current_state.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
