"""
sc2_enemy_tracker.py — 敌方单位追踪器（战争迷雾记忆）
解决"战争迷雾失忆"问题：敌方单位离开视野后，LLM 不再认为它消失了，
而是基于"最后看见的位置 + 存活判断"维护一个全局记忆。

使用方式：
    tracker = EnemyTracker()
    tracker.update(adapter_status)
    summary = tracker.get_battlefield_summary()
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

# ── 单位类型名称映射（供 LLM 阅读使用） ────────────────────────
_UNIT_NAME_MAP: Dict[int, str] = {
    48: "Larva", 103: "Drone", 104: "Zergling", 105: "Overlord",
    106: "Queen", 108: "Hydralisk", 109: "Mutalisk", 110: "Roach",
    111: "Baneling", 112: "Infestor", 113: "Corruptor",
    114: "Broodlord", 115: "Ultralisk", 116: "SwarmHost", 117: "Viper",
    118: "Ravager", 119: "Lurker",
    # Zerg 建筑
    131: "Hatchery", 132: "Lair", 133: "Hive",
    134: "SpawningPool", 135: "RoachWarren", 136: "SpineCrawler",
    137: "SporeCrawler", 138: "BanelingNest", 139: "InfestationPit",
    140: "HydraliskDen", 141: "EvolutionChamber", 142: "Extractor",
    143: "NydusNetwork", 144: "UltraliskCavern",
}

# ── 兵种克制关系（供 LLM 提示词使用） ──────────────────────────
# 轻甲近战 → Hellion 碾压；重甲 → Marauder 穿透
_COUNTER_KNOWLEDGE: Dict[str, str] = {
    "Zergling": "恶火 (Hellion) — 蓝火秒杀轻甲，是 Zergling 的绝对 counter",
    "Baneling": "恶火 (Hellion) 或远程枪兵风筝 — 不要让毒爆虫近身",
    "Roach": "掠夺者 (Marauder) — 重甲穿透；或纯枪兵数量碾压",
    "Hydralisk": "枪兵 + 医疗运输机 (Medivac) 或攻城坦克 (Siege Tank)",
    "Mutalisk": "机枪兵 (Marine) 或雷神 (Thor) — 枪兵克制飞龙",
    "Ultralisk": "掠夺者 (Marauder) + 枪兵混合 — 重型压制",
    "Queen": "大量枪兵集火 — Queen 血厚但没有对地 AOE",
}

def _unit_name(type_id: int) -> str:
    return _UNIT_NAME_MAP.get(type_id, f"Unit_{type_id}")


def _is_structure(type_id: int) -> bool:
    # Zerg 建筑 type_id 范围
    return 130 <= type_id < 200


class EnemyTracker:
    """
    维护敌方单位的全生命周期记忆。

    Key: unit.tag (str), Value: {type_id, position, last_seen_loop, is_structure}
    """

    def __init__(self) -> None:
        self.memory: Dict[str, Dict[str, Any]] = {}
        self._last_loop: int = 0

    # ── 主更新入口 ────────────────────────────────────────────
    def update(self, status: Dict[str, Any]) -> None:
        """
        在每个 macro step 后调用，传入适配器的 /status 返回值。
        要求 status 包含:
          - derived_signals (含 current_game_loop)
          - enemy_units_raw (新增字段，见 _patch_adapter_status)
          - dead_units_raw (新增字段，见 _patch_adapter_status)
        """
        # ── 提取 current_game_loop ─────────────────────────────
        derived = status.get("derived_signals") or {}
        game_loop = derived.get("current_game_loop", self._last_loop + 1)
        self._last_loop = max(self._last_loop, game_loop)

        # ── 更新 visible units ─────────────────────────────────
        raw_units = status.get("enemy_units_raw") or []
        if not isinstance(raw_units, list):
            raw_units = []
        visible_tags: set = set()
        for entry in raw_units:
            if not isinstance(entry, dict):
                continue
            tag = str(entry.get("tag", ""))
            if not tag:
                continue
            visible_tags.add(tag)
            self.memory[tag] = {
                "type_id": int(entry.get("type_id", 0) or 0),
                "position": list(entry.get("position") or [0.0, 0.0]),
                "last_seen_loop": self._last_loop,
                "is_structure": bool(entry.get("is_structure", False)),
            }

        # ── 消化死亡单位 ───────────────────────────────────────
        dead_tags = set(str(t) for t in (status.get("dead_units_raw") or []))
        to_remove: List[str] = []
        for tag in self.memory:
            if tag in dead_tags:
                to_remove.append(tag)
        for tag in to_remove:
            self.memory.pop(tag, None)

        # ── 推测性擦除（建筑已被摧毁/取消） ─────────────────
        # 对于记忆中的建筑，如果它在当前视野内，但不在可见列表中，说明已被摧毁
        visible_positions = {
            (round(entry.get("position", [0, 0])[0], 1),
             round(entry.get("position", [0, 0])[1], 1))
            for entry in raw_units
        }
        to_remove_buildings: List[str] = []
        for tag, mem in self.memory.items():
            if not mem.get("is_structure"):
                continue
            pos = mem.get("position") or [0.0, 0.0]
            px, py = round(pos[0], 1), round(pos[1], 1)
            if tag not in visible_tags:
                for vx, vy in visible_positions:
                    if abs(vx - px) < 2 and abs(vy - py) < 2:
                        to_remove_buildings.append(tag)
                        break
        for tag in to_remove_buildings:
            self.memory.pop(tag, None)

    # ── 战场态势摘要 ──────────────────────────────────────────
    def get_battlefield_summary(self) -> Dict[str, Any]:
        visible_units: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        memory_units: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

        current = self._last_loop

        for tag, mem in self.memory.items():
            name = _unit_name(mem["type_id"])
            pos = mem.get("position") or [0.0, 0.0]
            age_loops = max(0, current - mem["last_seen_loop"])
            age_sec = age_loops / 22.4

            entry = {"tag": tag, "position": pos, "age_sec": age_sec}
            if age_loops <= 22:
                visible_units[name].append(entry)
            else:
                memory_units[name].append(entry)

        def _summarize(group: Dict[str, List[Dict[str, Any]]]) -> str:
            lines: List[str] = []
            for name, entries in sorted(group.items()):
                count = len(entries)
                if count == 1:
                    p = entries[0]["position"]
                    lines.append(f"  - 1x {name} @ ({p[0]:.0f},{p[1]:.0f})")
                else:
                    avg_x = sum(e["position"][0] for e in entries) / count
                    avg_y = sum(e["position"][1] for e in entries) / count
                    lines.append(f"  - {count}x {name} near ({avg_x:.0f},{avg_y:.0f})")
            return "\n".join(lines) if lines else "  None"

        visible_text = _summarize(visible_units)
        memory_text = _summarize(memory_units)

        visible_count = sum(len(v) for v in visible_units.values())
        memory_count = sum(len(v) for v in memory_units.values())
        total_count = visible_count + memory_count

        if total_count == 0:
            threat = "No enemies detected."
        elif total_count <= 3:
            threat = f"Minimal threat: {total_count} enemy units (visible={visible_count}, memory={memory_count})."
        elif total_count <= 10:
            threat = f"Moderate threat: {total_count} enemy units (visible={visible_count}, memory={memory_count})."
        else:
            threat = f"HEAVY threat: {total_count} enemy units (visible={visible_count}, memory={memory_count}). Consider defensive posture."

        return {
            "total_tracked": total_count,
            "visible_units_summary": visible_text,
            "remembered_units_summary": memory_text,
            "threat_assessment": threat,
        }

    def get_battlefield_composition_brief(self) -> str:
        """
        生成《敌军兵力构成简报》（中文），供 LLM 场景注入。
        示例输出：
        过去 3 分钟内累计侦察到：Zergling 25只, Roach 0只, Baneling 0只, Hydralisk 2只
        """
        current = self._last_loop
        # 统计最近 22 * 180 = ~3960 loops（约3分钟）内出现的单位
        recent_cutoff = max(0, current - 3960)

        type_counts: Dict[str, int] = {}
        for tag, mem in self.memory.items():
            if mem["last_seen_loop"] < recent_cutoff:
                continue
            if mem.get("is_structure"):
                continue  # 建筑不算兵力
            name = _unit_name(mem["type_id"])
            type_counts[name] = type_counts.get(name, 0) + 1

        if not type_counts:
            return "尚未侦察到任何敌方战斗单位。"

        parts = [f"{name} {count}只" for name, count in sorted(type_counts.items(), key=lambda x: -x[1])]
        return "敌军兵力构成：" + ", ".join(parts)

    def inject_battlefield_context(self, obs_text: str) -> str:
        """
        将战场态势摘要注入到观察文本中，供 LLM 使用。
        在 obs_text 的末尾附加 [Enemy Memory] 区块。
        """
        summary = self.get_battlefield_summary()
        return (
            obs_text
            + "\n\n[Enemy Memory]\n"
            + f"Total Tracked: {summary['total_tracked']}\n"
            + f"Currently Visible:\n{summary['visible_units_summary']}\n"
            + f"Previously Seen (outside vision):\n{summary['remembered_units_summary']}\n"
            + f"Threat: {summary['threat_assessment']}\n"
        )


# ── 适配器 Status 增强：提取单单位敌情数据 ──────────────────────
def extract_enemy_units_raw(bot) -> List[Dict[str, Any]]:
    """从 bot 实例中提取敌方单位/建筑的详细数据。"""
    result: List[Dict[str, Any]] = []
    try:
        for unit in bot.enemy_units:
            pos = unit.position
            result.append({
                "tag": int(unit.tag),
                "type_id": int(unit.type_id.value),
                "type_name": unit.name,
                "position": [float(pos.x), float(pos.y)],
                "is_army": True,
                "is_structure": False,
                "health": float(unit.health),
            })
        for structure in bot.enemy_structures:
            pos = structure.position
            result.append({
                "tag": int(structure.tag),
                "type_id": int(structure.type_id.value),
                "type_name": structure.name,
                "position": [float(pos.x), float(pos.y)],
                "is_army": False,
                "is_structure": True,
                "health": float(structure.health),
            })
    except Exception:
        pass
    return result


def extract_dead_units_raw(bot) -> List[int]:
    """从 bot.state.dead_units 提取已死亡单位 tag 列表。"""
    try:
        return [int(u.tag) for u in (bot.state.dead_units or [])]
    except Exception:
        return []


def build_enemy_composition_report(enemy_units_raw: List[Dict[str, Any]]) -> str:
    """
    直接从 adapter 的 enemy_units_raw 字段生成敌军兵力构成简报（无状态版本）。
    可在 prompt 构建时调用，不需要 EnemyTracker 实例。
    """
    if not enemy_units_raw:
        return "尚未侦察到任何敌方战斗单位。"

    type_counts: Dict[str, int] = {}
    for unit in enemy_units_raw:
        if not isinstance(unit, dict):
            continue
        type_id = unit.get("type_id", 0)
        name = _UNIT_NAME_MAP.get(type_id, f"Unit_{type_id}")
        if _is_structure(type_id):
            continue
        type_counts[name] = type_counts.get(name, 0) + 1

    if not type_counts:
        return "视野内无敌方战斗单位。"

    parts = [f"{name} {count}只" for name, count in sorted(type_counts.items(), key=lambda x: -x[1])]
    return "视野内敌军兵力构成：" + ", ".join(parts)