"""服务准入规则：把服务方式、到户时限和返程要求应用到一次行程上。"""
from __future__ import annotations

from dataclasses import dataclass


# 无证据可达的原因码（按同一候选点的判定优先级排序）。
REASON_NO_ROUTE = "no_route"            # 该通行方式下无可用道路
REASON_OUTBOUND_TIMEOUT = "outbound_timeout"   # 去程明确超过到户时限
REASON_RETURN_MISSING = "return_missing"       # 能去不能回：无返程路线
REASON_ROUND_TRIP_TIMEOUT = "round_trip_timeout"  # 往返合计明确超过时限


@dataclass(frozen=True)
class AccessRule:
    service: str
    client_group: str
    mode: str
    max_outbound: int
    max_round_trip: int
    return_required: bool


def load_rules(rows: list[dict]) -> dict[tuple[str, str], AccessRule]:
    rules: dict[tuple[str, str], AccessRule] = {}
    for row in rows:
        rule = AccessRule(
            service=row["service"],
            client_group=row["client_group"],
            mode=row["mode"],
            max_outbound=int(row["max_outbound"]),
            max_round_trip=int(row["max_round_trip"]),
            return_required=row["return_required"].strip() == "1",
        )
        rules[(rule.service, rule.client_group)] = rule
    return rules


def evaluate_candidate(
    rule: AccessRule,
    outbound: tuple[int, list[str]] | None,
    returning: tuple[int, list[str]] | None,
) -> dict:
    """评估单个候选地址点，返回结构化判定。

    ``outbound`` / ``returning`` 为 ``None`` 表示该方向无可用路线。
    返程要求按服务规则判断；不强制返程的服务仍显式记录返程状态，
    以便报告“能去却回不来”的条件性风险。
    """
    if outbound is None:
        return {
            "reachable": False,
            "outbound_minutes": None,
            "return_minutes": None,
            "round_trip_minutes": None,
            "return_possible": False,
            "reason": REASON_NO_ROUTE,
            "outbound_edges": [],
            "return_edges": [],
        }
    out_minutes, out_edges = outbound
    ret_minutes: int | None = None
    ret_edges: list[str] = []
    round_trip: int | None = None
    if returning is not None:
        ret_minutes, ret_edges = returning
        round_trip = out_minutes + ret_minutes

    if out_minutes > rule.max_outbound:
        reason = REASON_OUTBOUND_TIMEOUT
        reachable = False
    elif rule.return_required and returning is None:
        reason = REASON_RETURN_MISSING
        reachable = False
    elif rule.return_required and round_trip > rule.max_round_trip:
        reason = REASON_ROUND_TRIP_TIMEOUT
        reachable = False
    else:
        reason = None
        reachable = True

    return {
        "reachable": reachable,
        "outbound_minutes": out_minutes,
        "return_minutes": ret_minutes,
        "round_trip_minutes": round_trip,
        "return_possible": returning is not None,
        "reason": reason,
        "outbound_edges": list(out_edges),
        "return_edges": list(ret_edges),
    }
