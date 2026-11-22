"""把情景运行结果整理为规划会议可用的报告与机器可读 JSON。"""
from __future__ import annotations

import json
from pathlib import Path

from .engine import (
    CONFIRMED,
    GROUP_LABELS,
    NO_EVIDENCE,
    POSSIBLE,
    Engine,
)
from .rules import (
    REASON_NO_ROUTE,
    REASON_OUTBOUND_TIMEOUT,
    REASON_RETURN_MISSING,
    REASON_ROUND_TRIP_TIMEOUT,
)

REASON_TEXT = {
    REASON_NO_ROUTE: "无可用道路（该通行方式下路网未覆盖）",
    REASON_OUTBOUND_TIMEOUT: "去程超过到户时限",
    REASON_RETURN_MISSING: "需回站交接但无返程路线（能去不能回）",
    REASON_ROUND_TRIP_TIMEOUT: "往返合计超过服务时限",
}
LABEL_TEXT = {
    CONFIRMED: "确实可达",
    POSSIBLE: "可能可达（位置不确定）",
    NO_EVIDENCE: "无证据可达",
}
FLOOR_STATUS_TEXT = {
    "met": "达标",
    "conditional": "仅有利解释下达标（不可作为签约保障）",
    "failed": "未达标",
}


# ---------------------------------------------------------------------- #
# JSON 序列化
# ---------------------------------------------------------------------- #
def _verdict_dict(verdict) -> dict:
    return {
        "node": verdict.node,
        "reachable": verdict.reachable,
        "outbound_minutes": verdict.outbound_minutes,
        "return_minutes": verdict.return_minutes,
        "round_trip_minutes": verdict.round_trip_minutes,
        "return_possible": verdict.return_possible,
        "reason": verdict.reason,
        "reason_text": REASON_TEXT.get(verdict.reason) if verdict.reason else None,
        "outbound_edges": verdict.outbound_edges,
        "return_edges": verdict.return_edges,
    }


def serialize_run(run: dict) -> dict:
    scenario = run["scenario"]
    return {
        "scenario": {
            "scenario": scenario.scenario,
            "on_date": scenario.on_date.isoformat(),
            "band": scenario.band,
            "closed_bridges": sorted(scenario.closed_bridges),
            "active_proposed": sorted(scenario.active_proposed),
            "considered_offers": sorted(scenario.considered_offers),
        },
        "active_slots": [
            {
                "slot": slot.slot,
                "site": slot.site,
                "node": slot.node,
                "owner": slot.owner,
                "service": slot.service,
                "capacity": slot.capacity,
                "duration": slot.duration,
                "state": slot.state,
            }
            for slot in run["slots"]
        ],
        "active_offers": [
            {
                "offer": offer.offer,
                "slot": offer.slot,
                "from_street": offer.from_street,
                "to_street": offer.to_street,
                "units": offer.units,
                "status": offer.status,
            }
            for offer in run["active_offers"]
        ],
        "ledgers": [_ledger_dict(ledger) for ledger in run["ledgers"].values()],
        "household_reach": [
            _reach_dict(household_id, reach)
            for household_id, reach in sorted(run["reach"].items())
        ],
        "geographic_ranges": [
            {
                "street": street,
                "service": service,
                "worst_case_covered_pop": detail["worst_pop"],
                "best_case_covered_pop": detail["best_pop"],
                "household_labels": detail["labels"],
                "uncertain_groups": detail["uncertain_groups"],
            }
            for (street, service), detail in sorted(run["ranges"].items())
        ],
        "allocations": [
            {
                "household": item.household,
                "street": item.street,
                "client_group": item.client_group,
                "population": item.population,
                "slot": item.slot,
                "service": item.service,
                "offer": item.offer,
                "certainty": item.certainty,
                "outbound_minutes": item.outbound_minutes,
            }
            for item in run["allocation"].assignments
        ],
        "unallocated_households": run["allocation"].unallocated,
        "floors": [
            {
                "street": item["floor"].street,
                "service": item["floor"].service,
                "band": item["floor"].band,
                "client_group": item["floor"].client_group,
                "min_fraction": item["floor"].min_fraction,
                "total_pop": item["total_pop"],
                "worst_covered_pop": item["worst_covered_pop"],
                "conditional_extra_pop": item["conditional_extra_pop"],
                "worst_fraction": item["worst_fraction"],
                "best_fraction": item["best_fraction"],
                "status": item["status"],
                "gap_pop_at_floor": item["gap_pop_at_floor"],
            }
            for item in run["floors"]
        ],
        "gaps": {
            key: [_gap_entry(entry) for entry in entries]
            for key, entries in run["gaps"].items()
        },
        "service_barriers": run["service_barriers"],
        "duration_checks": run["duration_checks"],
    }


def _ledger_dict(ledger) -> dict:
    return {
        "slot": ledger.slot.slot,
        "site": ledger.slot.site,
        "owner": ledger.slot.owner,
        "service": ledger.slot.service,
        "band": ledger.slot.band,
        "capacity": ledger.slot.capacity,
        "base_commitments": list(ledger.base_commitments),
        "base_units": ledger.base_units,
        "granted_out": ledger.granted_out,
        "owner_available": ledger.owner_available,
        "grants": [
            {
                "offer": grant.offer,
                "to_street": grant.to_street,
                "requested_units": grant.units,
                "granted_units": grant.granted,
                "status": grant.status,
            }
            for grant in ledger.grants
        ],
        "warning": ledger.warning,
    }


def _reach_dict(household_id: str, reach) -> dict:
    hh = reach.household
    return {
        "household": household_id,
        "street": hh.street,
        "client_group": hh.client_group,
        "population": hh.population,
        "candidate_nodes": list(hh.candidates),
        "location_group": hh.location_group,
        "by_slot": [
            {
                "slot": slot_reach.slot,
                "service": slot_reach.service,
                "label": slot_reach.label,
                "label_text": LABEL_TEXT[slot_reach.label],
                "best_outbound_minutes": slot_reach.best_outbound,
                "one_way_only": slot_reach.one_way,
                "candidates": [_verdict_dict(verdict) for verdict in slot_reach.candidates],
            }
            for slot_reach in reach.by_slot.values()
        ],
    }


def _gap_entry(entry: dict) -> dict:
    return {
        "household": entry["household"],
        "street": entry["street"],
        "client_group": entry["client_group"],
        "population": entry["population"],
        "candidate_nodes": entry["candidates"],
        "location_group": entry["location_group"],
        "services": [
            {
                "service": item["service"],
                "label": item["label"],
                "reasons": item["reasons"],
                "reason_texts": [REASON_TEXT.get(code, code) for code in item["reasons"]],
            }
            for item in entry["services"]
        ],
    }


def write_json(runs: dict[str, dict], path: str | Path) -> None:
    payload = {name: serialize_run(run) for name, run in sorted(runs.items())}
    Path(path).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )


# ---------------------------------------------------------------------- #
# Markdown 报告
# ---------------------------------------------------------------------- #
def _population_totals(engine: Engine, run: dict) -> dict[tuple[str, str, str], int]:
    services = {slot.service for slot in run["slots"]}
    totals: dict[tuple[str, str, str], int] = {}
    for hh in engine.households:
        for service in services:
            key = (hh.street, service, hh.client_group)
            totals[key] = totals.get(key, 0) + hh.population
    return totals


def build_scenario_report(engine: Engine, run: dict) -> str:
    scenario = run["scenario"]
    lines: list[str] = []
    lines.append(f"# 情景 {scenario.scenario} 可达性试算")
    lines.append("")
    lines.append(
        f"- 试算日期：{scenario.on_date.isoformat()}；班期：{scenario.band}；"
        f"封闭通道：{', '.join(sorted(scenario.closed_bridges)) or '无'}"
    )
    lines.append(
        f"- 启用拟议站点：{', '.join(sorted(scenario.active_proposed)) or '无'}；"
        f"评议名额：{', '.join(sorted(scenario.considered_offers)) or '无'}"
    )
    lines.append(
        "- 可达口径：道路通行分钟；去程与返程在有向路网上分别计算；"
        "地址不确定家庭按候选点分为确实/可能/无证据三级。"
    )
    lines.append("")

    # 班次与容量台账
    lines.append("## 班次容量与跨区台账")
    lines.append("")
    lines.append("| 班次 | 站点 | 服务 | 容量 | 保底占用 | 实际借出 | 本区净容量 | 借入方（名额/状态） | 提示 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for ledger in run["ledgers"].values():
        grant_text = ", ".join(
            f"{grant.offer}→{grant.to_street} {grant.granted}/{grant.units}（{grant.status}）"
            for grant in ledger.grants
        ) or "—"
        lines.append(
            f"| {ledger.slot.slot} | {ledger.slot.site} | {ledger.slot.service} | "
            f"{ledger.slot.capacity} | {ledger.base_units}（{', '.join(ledger.base_commitments) or '无'}） | "
            f"{ledger.granted_out} | {ledger.owner_available} | {grant_text} | "
            f"{ledger.warning or ''} |"
        )
    lines.append("")

    # 地理可达覆盖区间（按街区、服务）
    lines.append("## 地理可达覆盖（不含容量约束）")
    lines.append("")
    lines.append("| 街区 | 服务 | 最坏解释覆盖人口 | 最好解释覆盖人口 | 区间宽度 |")
    lines.append("| --- | --- | --- | --- | --- |")
    for (street, service), detail in sorted(run["ranges"].items()):
        lines.append(
            f"| {street} | {service} | {detail['worst_pop']} | {detail['best_pop']} | "
            f"{detail['best_pop'] - detail['worst_pop']} |"
        )
    lines.append("")
    lines.append(
        "区间宽度全部来自位置不确定的候选地址；共享 location_group 的家庭按同一候选解释联合枚举。"
    )
    lines.append("")

    # 容量约束下的落实覆盖与保底核对
    lines.append("## 容量落实与保底核对")
    lines.append("")
    totals = _population_totals(engine, run)
    lines.append(
        "| 街区 | 服务 | 人群 | 总人口 | 最坏落实人口 | 有条件追加 | 最坏比例 | 最好比例 | 保底要求 | 状态 |"
    )
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for item in run["floors"]:
        floor = item["floor"]
        lines.append(
            f"| {floor.street} | {floor.service} | {GROUP_LABELS[floor.client_group]} | "
            f"{item['total_pop']} | {item['worst_covered_pop']} | {item['conditional_extra_pop']} | "
            f"{item['worst_fraction']:.2%} | {item['best_fraction']:.2%} | "
            f"{floor.min_fraction:.0%} | {FLOOR_STATUS_TEXT[item['status']]} |"
        )
    lines.append("")
    # 没有登记保底的（街区×服务×人群）也展示落实情况，便于会议查询。
    lines.append("### 各街区各人群落实明细（含未登记保底项）")
    lines.append("")
    lines.append("| 街区 | 服务 | 人群 | 总人口 | 最坏落实 | 有条件追加 | 未落实家庭 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    alloc = run["allocation"]
    unallocated_set = set(alloc.unallocated)
    for (street, service, group), total in sorted(totals.items()):
        worst = alloc.assigned_pop_confirmed.get((street, service, group), 0)
        extra = alloc.assigned_pop_possible.get((street, service, group), 0)
        missing = [
            hh.household
            for hh in engine.households
            if hh.street == street and hh.client_group == group and hh.household in unallocated_set
            and any(
                sr.service == service for sr in run["reach"][hh.household].by_slot.values()
            )
        ]
        lines.append(
            f"| {street} | {service} | {GROUP_LABELS[group]} | {total} | {worst} | {extra} | "
            f"{', '.join(missing) or '—'} |"
        )
    lines.append("")

    # 服务级地理障碍（与容量分配独立，按同一批人口与同一条件分开列示）
    lines.append("## 服务级地理障碍（不含容量约束）")
    lines.append("")
    lines.append(
        "每个家庭在每个服务上恰好归入一类；道路未覆盖与服务明确超时在此完全分开，"
        "能去不能回的家庭另列条件性风险。"
    )
    lines.append("")
    lines.append("| 街区 | 服务 | 人群 | 确实可达(户/人) | 位置不确定 | 道路未覆盖 | 服务超时 | 能去不能回风险 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for row in run["service_barriers"]:
        counts = row["counts"]
        pops = row["population"]
        lines.append(
            f"| {row['street']} | {row['service']} | {GROUP_LABELS[row['client_group']]} | "
            f"{counts['reachable_confirmed']}/{pops['reachable_confirmed']} | "
            f"{counts['location_uncertain']}/{pops['location_uncertain']} | "
            f"{counts['road_uncovered']}/{pops['road_uncovered']} | "
            f"{counts['service_timeout']}/{pops['service_timeout']} | "
            f"{counts['one_way_risk']}/{pops['one_way_risk']} |"
        )
    lines.append("")

    # 缺口分类
    lines.append("## 未落实家庭的原因分类（容量分配后）")
    lines.append("")
    gap_titles = {
        "location_uncertain": "位置不确定（仅部分候选地址可达）",
        "road_uncovered": "道路未覆盖（该通行方式无可用路线）",
        "service_timeout": "服务明确超时/返程不成立",
        "capacity_shortage": "至少一类服务确实可达但未获名额（容量不足或该服务无班次）",
        "one_way_only": "附：能去不能回的家庭（返程无路线）",
    }
    for key, title in gap_titles.items():
        entries = run["gaps"][key]
        lines.append(f"### {title}：{len(entries)} 户")
        if not entries:
            lines.append("")
            lines.append("无。")
            lines.append("")
            continue
        lines.append("")
        lines.append("| 家庭 | 街区 | 人群 | 候选点 | 各服务判定 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for entry in entries:
            service_text = "；".join(
                f"{item['service']}:{LABEL_TEXT[item['label']]}"
                + (
                    "（" + "、".join(REASON_TEXT.get(code, code) for code in item["reasons"]) + "）"
                    if item["reasons"]
                    else ""
                )
                for item in entry["services"]
            )
            lines.append(
                f"| {entry['household']} | {entry['street']} | "
                f"{GROUP_LABELS[entry['client_group']]} | {'/'.join(entry['candidates'])} | "
                f"{service_text} |"
            )
        lines.append("")

    # 班期时长检查
    failing_duration = [item for item in run["duration_checks"] if not item["fits"]]
    lines.append("## 班段时长与服务时限核对")
    lines.append("")
    if failing_duration:
        for item in failing_duration:
            lines.append(
                f"- {item['slot']}：班段 {item['duration']} 分钟短于 "
                f"{GROUP_LABELS[item['binding_group']]} 往返时限 {item['tightest_round_trip_limit']} 分钟"
            )
    else:
        lines.append("- 全部启用班次的班段时长都不短于对应服务最严往返时限，本批数据下时长不构成额外约束。")
    lines.append("")
    return "\n".join(lines)


def build_decision_summary(engine: Engine, runs: dict[str, dict]) -> str:
    """会议决策摘要：逐名额给出可签/不可签结论与依据，逐保底给出缺口与责任情景。"""
    lines = ["# 规划决策摘要", ""]
    lines.append("## 跨区名额签约建议")
    lines.append("")
    lines.append("| 名额 | 班次 | 方向 | 数量 | 结论 | 依据 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for offer in engine.offers:
        related = [
            (name, run)
            for name, run in sorted(runs.items())
            if offer.offer in run["scenario"].considered_offers
        ]
        reasons = []
        signable = True
        for name, run in related:
            ledger = run["ledgers"].get(offer.slot)
            grant = next((item for item in ledger.grants if item.offer == offer.offer), None)
            if grant is None or grant.granted != offer.units:
                signable = False
                reasons.append(f"{name}：保底之外容量不足（capacity_shortfall）")
                continue
            baseline_floors = _counter_floors(engine, run)
            for after in run["floors"]:
                if after["floor"].street != offer.from_street:
                    continue
                before = next(item for item in baseline_floors if item["floor"] == after["floor"])
                if after["status"] == "failed" or (
                    before["status"] == "met" and after["status"] != "met"
                ):
                    signable = False
                    reasons.append(
                        f"{name}：借出区 {after['floor'].service}/"
                        f"{GROUP_LABELS[after['floor'].client_group]} 保底跌至 "
                        f"{after['worst_fraction']:.1%}（缺口 {after['gap_pop_at_floor']} 人）"
                    )
        if offer.status == "confirmed":
            conclusion = "已确认但需生效前调整" if not signable else "已确认，可继续执行"
        else:
            conclusion = "可写入约定" if signable else "不建议签约"
        lines.append(
            f"| {offer.offer} | {offer.slot} | {offer.from_street}→{offer.to_street} | "
            f"{offer.units} | {conclusion} | {'；'.join(reasons) or '容量可兑现且双方保底不受损'} |"
        )
    lines.append("")

    lines.append("## 保底缺口与责任情景")
    lines.append("")
    lines.append("| 街区 | 服务 | 人群 | 保底 | 未达标/条件达标的情景 |")
    lines.append("| --- | --- | --- | --- | --- |")
    floor_keys = sorted(
        {
            (item["floor"].street, item["floor"].service, item["floor"].client_group, item["floor"].min_fraction)
            for run in runs.values()
            for item in run["floors"]
        }
    )
    for street, service, group, fraction in floor_keys:
        problem_scenarios = []
        for name, run in sorted(runs.items()):
            match = next(
                (
                    item
                    for item in run["floors"]
                    if item["floor"].street == street
                    and item["floor"].service == service
                    and item["floor"].client_group == group
                ),
                None,
            )
            if match and match["status"] != "met":
                problem_scenarios.append(
                    f"{name}:{FLOOR_STATUS_TEXT[match['status']]}"
                    f"（最坏 {match['worst_fraction']:.1%}，缺口 {match['gap_pop_at_floor']} 人）"
                )
        if problem_scenarios:
            lines.append(
                f"| {street} | {service} | {GROUP_LABELS[group]} | {fraction:.0%} | "
                f"{'；'.join(problem_scenarios)} |"
            )
    lines.append("")
    lines.append(
        "注：所有结论基于最坏地址解释；标注“仅有利解释下达标”的改善需要等地址核实后才能转为签约保障。"
    )
    lines.append("")
    return "\n".join(lines)


def build_comparison_report(engine: Engine, runs: dict[str, dict]) -> str:
    lines = ["# 情景比较汇总", ""]
    lines.append(
        "对照当前（NOW）、拟议（OPEN/WEEKEND）与通道关闭（BRIDGE1/BRIDGE2）情景，"
        "按街区与保底人群展示可达差距、最不利范围与有条件改善范围。"
    )
    lines.append("")
    lines.append(
        "| 情景 | 班期 | 封闭通道 | 启用拟议站 | 评议名额 | 保底达标项 | 仅条件达标项 | 未达标项 | 未落实家庭数 |"
    )
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for name, run in sorted(runs.items()):
        scenario = run["scenario"]
        statuses = [item["status"] for item in run["floors"]]
        lines.append(
            f"| {name} | {scenario.band} | {', '.join(sorted(scenario.closed_bridges)) or '无'} | "
            f"{', '.join(sorted(scenario.active_proposed)) or '无'} | "
            f"{', '.join(sorted(scenario.considered_offers)) or '无'} | "
            f"{statuses.count('met')} | {statuses.count('conditional')} | "
            f"{statuses.count('failed')} | {len(run['allocation'].unallocated)} |"
        )
    lines.append("")

    lines.append("## 保底项逐情景对照")
    lines.append("")
    lines.append("| 街区 | 服务 | 人群 | 保底 | 各情景最坏比例（状态） |")
    lines.append("| --- | --- | --- | --- | --- |")
    floor_keys = sorted(
        {(item["floor"].street, item["floor"].service, item["floor"].client_group, item["floor"].min_fraction)
         for run in runs.values() for item in run["floors"]}
    )
    for street, service, group, fraction in floor_keys:
        cells = []
        for name, run in sorted(runs.items()):
            match = next(
                (
                    item
                    for item in run["floors"]
                    if item["floor"].street == street
                    and item["floor"].service == service
                    and item["floor"].client_group == group
                ),
                None,
            )
            if match is None:
                cells.append(f"{name}:本情景无该班次")
            else:
                cells.append(
                    f"{name}:{match['worst_fraction']:.1%}/{match['best_fraction']:.1%}（{FLOOR_STATUS_TEXT[match['status']]}）"
                )
        lines.append(
            f"| {street} | {service} | {GROUP_LABELS[group]} | {fraction:.0%} | "
            + "；".join(cells) + " |"
        )
    lines.append("")
    return "\n".join(lines)


def explain_household(engine: Engine, runs: dict[str, dict], household_id: str) -> str:
    lines = [f"# 家庭 {household_id} 逐情景证据", ""]
    hh = next((item for item in engine.households if item.household == household_id), None)
    if hh is None:
        return f"未找到家庭 {household_id}"
    lines.append(
        f"- 街区：{hh.street}；人群：{GROUP_LABELS[hh.client_group]}；人口：{hh.population}；"
        f"候选地址点：{'/'.join(hh.candidates)}；位置组：{hh.location_group}"
    )
    lines.append("")
    for name, run in sorted(runs.items()):
        reach = run["reach"][household_id]
        lines.append(f"## 情景 {name}（{run['scenario'].band}）")
        lines.append("")
        allocation = next(
            (item for item in run["allocation"].assignments if item.household == household_id),
            None,
        )
        if allocation is not None:
            source = (
                f"自有班次 {allocation.slot}"
                if allocation.offer is None
                else f"借入名额 {allocation.offer}（班次 {allocation.slot}）"
            )
            lines.append(
                f"- 落实情况：{source}，{LABEL_TEXT.get(allocation.certainty, allocation.certainty)}，"
                f"去程 {allocation.outbound_minutes} 分钟"
            )
        else:
            lines.append("- 落实情况：本情景未获得服务名额")
        lines.append("")
        lines.append("| 班次 | 服务 | 总判定 | 候选点 | 去程 | 返程 | 往返 | 判定原因 |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
        for slot_reach in reach.by_slot.values():
            for verdict in slot_reach.candidates:
                reason = REASON_TEXT.get(verdict.reason, "") if verdict.reason else "可达"
                lines.append(
                    f"| {slot_reach.slot} | {slot_reach.service} | {LABEL_TEXT[slot_reach.label]} | "
                    f"{verdict.node} | {verdict.outbound_minutes if verdict.outbound_minutes is not None else '—'} | "
                    f"{verdict.return_minutes if verdict.return_minutes is not None else '—'} | "
                    f"{verdict.round_trip_minutes if verdict.round_trip_minutes is not None else '—'} | {reason} |"
                )
        lines.append("")
    return "\n".join(lines)


GROUP_PRIORITY_SORT = {"mobility": 0, "priority": 1, "general": 2}


def _alloc_pop(allocation, street: str, service: str, group: str, confirmed: bool | None = None) -> int:
    if confirmed is None or confirmed:
        return allocation.assigned_pop_confirmed.get((street, service, group), 0)
    return allocation.assigned_pop_possible.get((street, service, group), 0)


def build_agreement_review(engine: Engine, runs: dict[str, dict]) -> str:
    """逐名额评估可签约性：容量可兑现 + 双方保底不被侵蚀 + 改善性质。

    对照口径固定为两套台账：

    - ``with``    ：情景内全部名额（含本名额）生效；
    - ``baseline``：仅确认名额生效、全部拟议名额关闭。

    拟议名额的影响 = with - baseline，已确认名额不会被错误算进增量。
    """
    lines = ["# 跨区共用名额可签约性评估", ""]
    lines.append(
        "判定规则：拟议名额必须在保底硬预留之外可全额兑现（capacity_shortfall 即不可签）；"
        "借出区在名额生效后的最坏解释落实不得跌破自身保底；"
        "借入方新增覆盖若只在有利地址解释下成立，标记为有条件改善，不得写成签约保障。"
        "对照基线只保留已确认名额，避免把确认名额误计为拟议增量。"
    )
    lines.append("")

    # 已确认名额的生效前核对：已经承诺的区也要显式处理缺口。
    confirmed_findings = engine.evaluate_confirmed_offers(runs)
    if confirmed_findings:
        lines.append("## 已确认名额的生效前核对（仍需可兑现）")
        lines.append("")
        for item in confirmed_findings:
            capacity_text = (
                "容量可全额兑现" if item["capacity_ok"] else "**容量无法全额兑现，需在生效前调整**"
            )
            lines.append(
                f"- {item['offer']}（{item['slot']}，{item['from_street']}→{item['to_street']}，"
                f"{item['units']} 个名额），情景 {item['scenario']}：{capacity_text}"
            )
            for alert in item["floor_alerts"]:
                lines.append(
                    f"    - 借出区 {alert['service']}/{GROUP_LABELS[alert['client_group']]} 保底："
                    f"基线 {alert['baseline_fraction']:.1%} → 生效后 {alert['effective_fraction']:.1%}"
                    f"（{FLOOR_STATUS_TEXT[alert['status']]}，保底缺口 {alert['gap_pop']} 人）；"
                    "已承诺区的该缺口必须在生效前显式处理"
                )
        lines.append("")

    for offer in engine.offers:
        if offer.status == "confirmed":
            continue
        lines.append(
            f"## {offer.offer}：{offer.slot} 拟借出 {offer.units} 个名额，"
            f"{offer.from_street}→{offer.to_street}（{offer.starts.isoformat()} 起）"
        )
        lines.append("")
        related = [
            (name, run)
            for name, run in sorted(runs.items())
            if offer.offer in run["scenario"].considered_offers
        ]
        if not related:
            lines.append("- 没有情景评议该名额。")
            lines.append("")
            continue
        for name, run in related:
            ledger = run["ledgers"].get(offer.slot)
            grant = next((item for item in ledger.grants if item.offer == offer.offer), None)
            capacity_ok = grant is not None and grant.granted == offer.units
            lines.append(
                f"- 情景 {name}：容量"
                + (
                    "可兑现（保底硬预留后仍有足够自由容量）"
                    if capacity_ok
                    else "不可兑现（保底之外容量不足，台账标记 capacity_shortfall）"
                )
            )
            baseline_floors = _counter_floors(engine, run)
            totals = _population_totals(engine, run)
            slot_service = ledger.slot.service

            # 借出区：保底是否被名额侵蚀（基线 -> 生效后）。
            for after in run["floors"]:
                if after["floor"].street != offer.from_street:
                    continue
                before = next(item for item in baseline_floors if item["floor"] == after["floor"])
                eroded = after["status"] == "failed" or (
                    before["status"] == "met" and after["status"] != "met"
                )
                lines.append(
                    f"    - 借出区保底 {after['floor'].service}/"
                    f"{GROUP_LABELS[after['floor'].client_group]}："
                    f"基线最坏 {before['worst_fraction']:.1%}（{FLOOR_STATUS_TEXT[before['status']]}）→ "
                    f"名额生效后 {after['worst_fraction']:.1%}（{FLOOR_STATUS_TEXT[after['status']]}）"
                    + ("；**保底被侵蚀，不可签**" if eroded else "")
                )

            # 借入方：只看名额实际承载的服务，给全人群的覆盖增量与条件性说明。
            for group in sorted(GROUP_LABELS, key=lambda value: GROUP_PRIORITY_SORT[value]):
                total = totals.get((offer.to_street, slot_service, group), 0)
                if total == 0:
                    continue
                after_floor = next(
                    (
                        item
                        for item in run["floors"]
                        if item["floor"].street == offer.to_street
                        and item["floor"].service == slot_service
                        and item["floor"].client_group == group
                    ),
                    None,
                )
                base = _alloc_pop(
                    run["allocation_no_proposed"], offer.to_street, slot_service, group
                )
                worst_now = _alloc_pop(
                    run["allocation"], offer.to_street, slot_service, group
                )
                best_now = worst_now + _alloc_pop(
                    run["allocation"], offer.to_street, slot_service, group, confirmed=False
                )
                worst_gain = worst_now - base
                cond_gain = max(0, best_now - worst_now)
                if worst_gain > 0:
                    nature = "最坏解释下也成立的改善，可写入约定"
                elif cond_gain > 0:
                    nature = "仅有利地址解释下成立，只能列为有条件改善，不能作为签约保障"
                else:
                    nature = "本情景下未带来新增落实（名额可能闲置或只改变名额来源）"
                floor_note = ""
                if after_floor is not None:
                    floor_note = (
                        f"；保底 {after_floor['floor'].min_fraction:.0%} 状态："
                        f"{FLOOR_STATUS_TEXT[after_floor['status']]}"
                    )
                lines.append(
                    f"    - 借入方 {slot_service}/{GROUP_LABELS[group]}（{total} 人）："
                    f"最坏落实 {base}→{worst_now}（增量 {worst_gain:+d}），"
                    f"有利解释上限 {best_now}（其中条件性 {cond_gain} 人）；{nature}{floor_note}"
                )
        lines.append("")
    return "\n".join(lines)


def _counter_floors(engine: Engine, run: dict):
    """用“不启用任何拟议名额”的分配重算保底，作为借出前对照。"""
    return engine._evaluate_floors(
        run["scenario"], run["slots"], run["allocation_no_proposed"]
    )
