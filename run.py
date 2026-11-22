"""可达性试算命令行入口。

用法（建议以隔离模式运行，避免数据目录中的同名模块干扰）：

    python3 -I run.py run                # 跑全部情景，写出 JSON 与 Markdown 报告
    python3 -I run.py compare            # 只打印情景比较汇总
    python3 -I run.py street 西坡        # 按街区查询未落实原因与逐家庭证据
    python3 -I run.py household H025     # 逐家庭、逐班次、逐候选点的行程证据
    python3 -I run.py agreements         # 跨区名额可签约性评估
    python3 -I run.py decision           # 规划决策摘要（签约建议与保底缺口）

道路施工方案、家庭候选位置或班期调整后，直接重跑 run 即可；
报告同时保留每个情景的原始判定 JSON，便于核对变化前后的依据。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from analysis.engine import GROUP_LABELS, Engine
from analysis.report import (
    LABEL_TEXT,
    REASON_TEXT,
    build_agreement_review,
    build_comparison_report,
    build_decision_summary,
    build_scenario_report,
    explain_household,
    write_json,
)
from analysis.tables import load_tables

DATA_DIR = ROOT / "data"
REPORT_DIR = ROOT / "reports"


def build_engine() -> Engine:
    return Engine(load_tables(DATA_DIR))


def cmd_run(_args) -> None:
    engine = build_engine()
    runs = engine.run_all()
    REPORT_DIR.mkdir(exist_ok=True)
    write_json(runs, REPORT_DIR / "scenario_results.json")
    (REPORT_DIR / "comparison.md").write_text(
        build_comparison_report(engine, runs), encoding="utf-8"
    )
    for name, run in runs.items():
        (REPORT_DIR / f"scenario_{name}.md").write_text(
            build_scenario_report(engine, run), encoding="utf-8"
        )
    (REPORT_DIR / "agreement_review.md").write_text(
        build_agreement_review(engine, runs), encoding="utf-8"
    )
    (REPORT_DIR / "decision_summary.md").write_text(
        build_decision_summary(engine, runs), encoding="utf-8"
    )
    print(f"已写出 {len(runs)} 个情景的报告到 {REPORT_DIR.relative_to(ROOT)}/")
    for path in sorted(REPORT_DIR.iterdir()):
        print(f" - {path.relative_to(ROOT)}")


def cmd_compare(_args) -> None:
    engine = build_engine()
    print(build_comparison_report(engine, engine.run_all()))


def cmd_street(args) -> None:
    engine = build_engine()
    runs = engine.run_all()
    street = args.street
    households = [hh for hh in engine.households if hh.street == street]
    if not households:
        print(f"未找到街区 {street}；可选：{sorted({hh.street for hh in engine.households})}")
        return
    print(f"# 街区 {street} 逐情景查询（{len(households)} 户）")
    print()
    for name, run in sorted(runs.items()):
        print(f"## 情景 {name}（{run['scenario'].band}，封闭：{', '.join(sorted(run['scenario'].closed_bridges)) or '无'}）")
        print()
        for item in run["floors"]:
            if item["floor"].street != street:
                continue
            floor = item["floor"]
            print(
                f"- 保底 {floor.service}/{GROUP_LABELS[floor.client_group]}："
                f"要求 {floor.min_fraction:.0%}，最坏 {item['worst_fraction']:.1%}，"
                f"最好 {item['best_fraction']:.1%}，状态 {item['status']}，"
                f"保底缺口 {item['gap_pop_at_floor']} 人"
            )
        print()
        print("| 家庭 | 人群 | 候选点 | 服务判定 | 落实班次/名额 |")
        print("| --- | --- | --- | --- | --- |")
        allocated = {item.household: item for item in run["allocation"].assignments}
        for hh in households:
            reach = run["reach"][hh.household]
            services = []
            for slot_reach in reach.by_slot.values():
                reasons = sorted({
                    REASON_TEXT.get(v.reason, v.reason)
                    for v in slot_reach.candidates if v.reason
                })
                services.append(
                    f"{slot_reach.service}@{slot_reach.slot}:{LABEL_TEXT[slot_reach.label]}"
                    + (f"（{'；'.join(reasons)}）" if reasons else "")
                )
            assignment = allocated.get(hh.household)
            if assignment is None:
                placement = "未落实"
            else:
                placement = (
                    f"{assignment.slot}（自有）"
                    if assignment.offer is None
                    else f"{assignment.slot}（名额 {assignment.offer}）"
                )
            print(
                f"| {hh.household} | {GROUP_LABELS[hh.client_group]} | {'/'.join(hh.candidates)} | "
                f"{'；'.join(services)} | {placement} |"
            )
        print()


def cmd_household(args) -> None:
    engine = build_engine()
    print(explain_household(engine, engine.run_all(), args.household))


def cmd_agreements(_args) -> None:
    engine = build_engine()
    print(build_agreement_review(engine, engine.run_all()))


def cmd_decision(_args) -> None:
    engine = build_engine()
    print(build_decision_summary(engine, engine.run_all()))


def main() -> None:
    parser = argparse.ArgumentParser(description="上门服务可达性与跨区共用时段试算")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("run", help="运行全部情景并写出报告").set_defaults(func=cmd_run)
    sub.add_parser("compare", help="打印情景比较汇总").set_defaults(func=cmd_compare)
    street_parser = sub.add_parser("street", help="按街区查询可达差距与家庭证据")
    street_parser.add_argument("street")
    street_parser.set_defaults(func=cmd_street)
    household_parser = sub.add_parser("household", help="逐家庭打印行程证据")
    household_parser.add_argument("household")
    household_parser.set_defaults(func=cmd_household)
    sub.add_parser("agreements", help="跨区名额可签约性评估").set_defaults(func=cmd_agreements)
    sub.add_parser("decision", help="规划决策摘要（签约建议与保底缺口）").set_defaults(func=cmd_decision)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
