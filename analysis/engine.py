"""情景装配、可达判定、容量台账与家庭分配。

一次情景运行的顺序固定，保证可重复：

1. 按情景日期/班期/封闭桥梁/拟议站点清单确定可用站点与共用名额；
2. 按通行方式建正反向图，分别计算去程与返程最短路；
3. 逐家庭、逐候选地址点应用服务准入规则，汇总为
   确实可达 / 可能可达 / 无证据可达三级；
4. 共享 ``location_group`` 联合枚举候选解释，得到人口覆盖的最坏/最好区间；
5. 容量先保底、再确认借出、再拟议借出；本区净容量 = 班次容量 - 实际借出，
   保底单位是本区净容量中已有承诺的部分，不与借出名额重复计算；
6. 同一批家庭只分配一次，两个站看到同一家庭不重复计人口。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .network import Network
from .rules import (
    AccessRule,
    REASON_OUTBOUND_TIMEOUT,
    REASON_RETURN_MISSING,
    REASON_ROUND_TRIP_TIMEOUT,
    evaluate_candidate,
    load_rules,
)
from .tables import as_int, parse_date, split_multi

# 重点人群的分配与展示优先序。
GROUP_PRIORITY = {"mobility": 0, "priority": 1, "general": 2}
GROUP_LABELS = {"mobility": "无障碍家庭", "priority": "重点保障家庭", "general": "一般家庭"}

CONFIRMED = "confirmed"      # 所有候选地址点均可达
POSSIBLE = "possible"        # 仅部分候选地址点可达
NO_EVIDENCE = "no_evidence"  # 没有任何候选地址点可达

TIMEOUT_REASONS = {
    REASON_OUTBOUND_TIMEOUT,
    REASON_RETURN_MISSING,
    REASON_ROUND_TRIP_TIMEOUT,
}


@dataclass(frozen=True)
class Household:
    household: str
    street: str
    client_group: str
    candidates: tuple[str, ...]
    location_group: str
    population: int


@dataclass(frozen=True)
class Slot:
    slot: str
    site: str
    node: str
    owner: str
    band: str
    duration: int
    capacity: int
    service: str
    state: str


@dataclass(frozen=True)
class Offer:
    offer: str
    slot: str
    from_street: str
    to_street: str
    units: int
    starts: object
    status: str


@dataclass(frozen=True)
class Commitment:
    commitment: str
    slot: str
    street: str
    units: int
    effective: object
    ends: object


@dataclass(frozen=True)
class Scenario:
    scenario: str
    on_date: object
    band: str
    closed_bridges: frozenset[str]
    active_proposed: frozenset[str]
    considered_offers: frozenset[str]


@dataclass(frozen=True)
class Floor:
    street: str
    service: str
    band: str
    client_group: str
    min_fraction: float


@dataclass(frozen=True)
class CandidateVerdict:
    node: str
    reachable: bool
    outbound_minutes: int | None
    return_minutes: int | None
    round_trip_minutes: int | None
    return_possible: bool
    reason: str | None
    outbound_edges: list[str]
    return_edges: list[str]


@dataclass(frozen=True)
class SlotReach:
    slot: str
    service: str
    label: str                     # confirmed / possible / no_evidence
    candidates: tuple[CandidateVerdict, ...]
    best_outbound: int | None      # 可达候选点中的最小去程分钟
    one_way: bool                  # 有可达候选点但都无返程路线（能去不能回）


@dataclass
class HouseholdReach:
    household: Household
    by_slot: dict[str, SlotReach] = field(default_factory=dict)


@dataclass(frozen=True)
class Grant:
    offer: str
    slot: str
    to_street: str
    units: int
    status: str                    # confirmed / proposed / capacity_shortfall
    granted: int


@dataclass(frozen=True)
class SlotLedger:
    slot: Slot
    base_units: int
    base_commitments: tuple[str, ...]
    grants: tuple[Grant, ...]
    granted_out: int               # 实际跨区借出的单位数
    owner_available: int           # 留给本区的净容量（含保底单位）
    warning: str | None


@dataclass(frozen=True)
class Assignment:
    household: str
    street: str
    client_group: str
    population: int
    slot: str
    service: str
    offer: str | None              # None 表示使用本区自有班次
    certainty: str                 # confirmed / possible
    outbound_minutes: int | None


@dataclass
class AllocationResult:
    assignments: list[Assignment]
    unallocated: list[str]
    assigned_pop_confirmed: dict[tuple[str, str, str], int]
    assigned_pop_possible: dict[tuple[str, str, str], int]


class Engine:
    def __init__(self, tables: dict[str, list[dict]]):
        self.tables = tables
        self.network = Network(tables["network"])
        self.rules: dict[tuple[str, str], AccessRule] = load_rules(tables["service_access"])
        self.households = [
            Household(
                household=row["household"],
                street=row["street"],
                client_group=row["client_group"],
                candidates=tuple(split_multi(row["possible_nodes"])),
                location_group=row["location_group"],
                population=as_int(row["population"]),
            )
            for row in tables["households"]
        ]
        self.slots = [
            Slot(
                slot=row["slot"],
                site=row["site"],
                node=row["node"],
                owner=row["owner"],
                band=row["band"],
                duration=as_int(row["duration"]),
                capacity=as_int(row["capacity"]),
                service=row["service"],
                state=row["state"],
            )
            for row in tables["service_sites"]
        ]
        self.offers = [
            Offer(
                offer=row["offer"],
                slot=row["slot"],
                from_street=row["from_street"],
                to_street=row["to_street"],
                units=as_int(row["units"]),
                starts=parse_date(row["starts"]),
                status=row["status"],
            )
            for row in tables["agreements"]
        ]
        self.commitments = [
            Commitment(
                commitment=row["commitment"],
                slot=row["slot"],
                street=row["street"],
                units=as_int(row["units"]),
                effective=parse_date(row["effective"]),
                ends=parse_date(row["ends"]),
            )
            for row in tables["base_commitments"]
        ]
        self.scenarios = [
            Scenario(
                scenario=row["scenario"],
                on_date=parse_date(row["on_date"]),
                band=row["band"],
                closed_bridges=frozenset(split_multi(row["closed_bridges"])),
                active_proposed=frozenset(split_multi(row["active_proposed"])),
                considered_offers=frozenset(split_multi(row["considered_offers"])),
            )
            for row in tables["scenarios"]
        ]
        self.floors = [
            Floor(
                street=row["street"],
                service=row["service"],
                band=row["band"],
                client_group=row["client_group"],
                min_fraction=float(row["min_fraction"]),
            )
            for row in tables["planning_floors"]
        ]

    # ------------------------------------------------------------------ #
    # 情景装配
    # ------------------------------------------------------------------ #
    def active_slots(self, scenario: Scenario) -> list[Slot]:
        result = []
        for slot in self.slots:
            if slot.band != scenario.band:
                continue
            if slot.state == "proposed" and slot.slot not in scenario.active_proposed:
                continue
            result.append(slot)
        return result

    def active_offers(self, scenario: Scenario) -> list[Offer]:
        result = []
        for offer in self.offers:
            if offer.offer not in scenario.considered_offers:
                continue
            if offer.starts and scenario.on_date < offer.starts:
                continue
            result.append(offer)
        return sorted(result, key=lambda item: item.offer)

    def active_commitments(self, scenario: Scenario) -> list[Commitment]:
        return [
            item
            for item in self.commitments
            if (item.effective is None or scenario.on_date >= item.effective)
            and (item.ends is None or scenario.on_date <= item.ends)
        ]

    # ------------------------------------------------------------------ #
    # 最短路（按方式缓存，正向去程、反向返程分开）
    # ------------------------------------------------------------------ #
    def _distance_maps(self, scenario: Scenario, slots: list[Slot]):
        modes = sorted({rule.mode for rule in self.rules.values()})
        candidate_nodes = sorted({node for hh in self.households for node in hh.candidates})
        slot_nodes = sorted({slot.node for slot in slots})
        forward_maps: dict[str, dict[tuple[str, str], tuple[int, list[str]]]] = {}
        return_maps: dict[str, dict[tuple[str, str], tuple[int, list[str]]]] = {}
        for mode in modes:
            graph = self.network.build_graph(
                scenario.on_date, scenario.band, mode, scenario.closed_bridges
            )
            reverse_graph: dict[str, list[tuple[str, int, str]]] = {node: [] for node in graph}
            for node, edges in graph.items():
                for nxt, minutes, edge_id in edges:
                    reverse_graph[nxt].append((node, minutes, edge_id))
            forward: dict[tuple[str, str], tuple[int, list[str]]] = {}
            returning: dict[tuple[str, str], tuple[int, list[str]]] = {}
            for source in slot_nodes:
                out = Network.dijkstra(graph, source)
                back = Network.dijkstra(reverse_graph, source)
                for node in candidate_nodes:
                    if node in out:
                        forward[(source, node)] = out[node]
                    if node in back:
                        returning[(source, node)] = back[node]
            forward_maps[mode] = forward
            return_maps[mode] = returning
        return forward_maps, return_maps

    # ------------------------------------------------------------------ #
    # 家庭可达判定
    # ------------------------------------------------------------------ #
    def compute_reach(
        self,
        scenario: Scenario,
        slots: list[Slot],
        forward_maps,
        return_maps,
    ) -> dict[str, HouseholdReach]:
        result: dict[str, HouseholdReach] = {}
        for hh in self.households:
            reach = HouseholdReach(household=hh)
            for slot in slots:
                rule = self.rules[(slot.service, hh.client_group)]
                forward = forward_maps[rule.mode]
                returning = return_maps[rule.mode]
                verdicts: list[CandidateVerdict] = []
                for node in hh.candidates:
                    verdict = evaluate_candidate(
                        rule,
                        forward.get((slot.node, node)),
                        returning.get((slot.node, node)),
                    )
                    verdicts.append(
                        CandidateVerdict(
                            node=node,
                            reachable=verdict["reachable"],
                            outbound_minutes=verdict["outbound_minutes"],
                            return_minutes=verdict["return_minutes"],
                            round_trip_minutes=verdict["round_trip_minutes"],
                            return_possible=verdict["return_possible"],
                            reason=verdict["reason"],
                            outbound_edges=verdict["outbound_edges"],
                            return_edges=verdict["return_edges"],
                        )
                    )
                reachable_nodes = [v for v in verdicts if v.reachable]
                if len(reachable_nodes) == len(verdicts):
                    label = CONFIRMED
                elif reachable_nodes:
                    label = POSSIBLE
                else:
                    label = NO_EVIDENCE
                best_outbound = (
                    min(v.outbound_minutes for v in reachable_nodes) if reachable_nodes else None
                )
                one_way = bool(reachable_nodes) and not any(
                    v.return_possible for v in reachable_nodes
                )
                reach.by_slot[slot.slot] = SlotReach(
                    slot=slot.slot,
                    service=slot.service,
                    label=label,
                    candidates=tuple(verdicts),
                    best_outbound=best_outbound,
                    one_way=one_way,
                )
            result[hh.household] = reach
        return result

    def service_label(self, reach: HouseholdReach, service: str) -> str:
        """家庭对某类服务（任一该服务站点）的三级标签。

        - 任一站点对全部候选点可达：确实可达；
        - 没有确实可达，但任一站点对部分候选点可达：可能可达（位置不确定）；
        - 所有站点对所有候选点均不可达：无证据可达。

        站点自身路网不覆盖（no_evidence 站点）不构成地址不确定性，
        不能把单候选点家庭降级为“可能可达”。
        """
        slot_labels = [
            slot_reach.label
            for slot_reach in reach.by_slot.values()
            if slot_reach.service == service
        ]
        if CONFIRMED in slot_labels:
            return CONFIRMED
        if POSSIBLE in slot_labels:
            return POSSIBLE
        return NO_EVIDENCE

    def covered_nodes_for_service(self, reach: HouseholdReach, service: str) -> frozenset[str]:
        """该家庭在某个候选点上可被该服务任一站点覆盖的候选点集合。"""
        covered: set[str] = set()
        hh = reach.household
        for slot_reach in reach.by_slot.values():
            if slot_reach.service != service:
                continue
            for node, verdict in zip(hh.candidates, slot_reach.candidates):
                if verdict.reachable:
                    covered.add(node)
        return frozenset(covered)

    # ------------------------------------------------------------------ #
    # 位置分组联合枚举：精确的最坏/最好覆盖人口区间
    # ------------------------------------------------------------------ #
    def geographic_ranges(
        self,
        reach_by_household: dict[str, HouseholdReach],
        services: list[str],
    ) -> dict[tuple[str, str], dict]:
        """返回 ``(街区, 服务) -> {worst_pop, best_pop, labels, groups}``。"""
        groups: dict[str, list[Household]] = {}
        for hh in self.households:
            groups.setdefault(hh.location_group, []).append(hh)

        ranges: dict[tuple[str, str], dict] = {}
        streets = sorted({hh.street for hh in self.households})
        for street in streets:
            for service in services:
                worst_pop = 0
                best_pop = 0
                labels: dict[str, str] = {}
                group_details = []
                for location_group, members in sorted(groups.items()):
                    members = [hh for hh in members if hh.street == street]
                    if not members:
                        continue
                    width = max(len(hh.candidates) for hh in members)
                    options = []
                    for hh in members:
                        covered = self.covered_nodes_for_service(
                            reach_by_household[hh.household], service
                        )
                        options.append((hh, covered))
                        labels[hh.household] = self.service_label(
                            reach_by_household[hh.household], service
                        )
                    combo_pops = []
                    for index in range(width):
                        pop = 0
                        for hh, covered in options:
                            node = (
                                hh.candidates[index]
                                if index < len(hh.candidates)
                                else hh.candidates[-1]
                            )
                            if node in covered:
                                pop += hh.population
                        combo_pops.append(pop)
                    worst_pop += min(combo_pops)
                    best_pop += max(combo_pops)
                    if width > 1 or len(members) > 1:
                        group_details.append(
                            {
                                "location_group": location_group,
                                "households": [hh.household for hh in members],
                                "candidate_count": width,
                                "covered_pop_by_interpretation": combo_pops,
                            }
                        )
                ranges[(street, service)] = {
                    "worst_pop": worst_pop,
                    "best_pop": best_pop,
                    "labels": labels,
                    "uncertain_groups": group_details,
                }
        return ranges

    # ------------------------------------------------------------------ #
    # 容量台账：保底 -> 确认借出 -> 拟议借出 -> 本区净容量
    # ------------------------------------------------------------------ #
    def build_ledgers(
        self,
        scenario: Scenario,
        slots: list[Slot],
        include_proposed_offers: bool,
    ) -> dict[str, SlotLedger]:
        commitments = self.active_commitments(scenario)
        offers = self.active_offers(scenario)
        if not include_proposed_offers:
            offers = [offer for offer in offers if offer.status == "confirmed"]
        ledgers: dict[str, SlotLedger] = {}
        for slot in slots:
            warning = None
            base_units = sum(item.units for item in commitments if item.slot == slot.slot)
            base_ids = tuple(
                sorted(item.commitment for item in commitments if item.slot == slot.slot)
            )
            if base_units > slot.capacity:
                warning = "保底占用超过班次容量"
            # 保底单位是硬预留：任何跨区借出（含已确认名额）都只能在保底之外扣减，
            # 已承诺区的保底覆盖必须先守住，不能被借出名额挤出。
            remaining = slot.capacity - min(base_units, slot.capacity)
            grants: list[Grant] = []
            # 确认名额先于拟议名额，同状态按凭证编号确定顺序。
            ordered = sorted(
                [offer for offer in offers if offer.slot == slot.slot],
                key=lambda item: (0 if item.status == "confirmed" else 1, item.offer),
            )
            for offer in ordered:
                if remaining >= offer.units:
                    grants.append(
                        Grant(
                            offer=offer.offer,
                            slot=slot.slot,
                            to_street=offer.to_street,
                            units=offer.units,
                            status=offer.status,
                            granted=offer.units,
                        )
                    )
                    remaining -= offer.units
                else:
                    # 容量不足以全额兑现：不部分承诺，直接标记不可执行，
                    # 避免把原班次与借出班次当成两份供给。
                    grants.append(
                        Grant(
                            offer=offer.offer,
                            slot=slot.slot,
                            to_street=offer.to_street,
                            units=offer.units,
                            status="capacity_shortfall",
                            granted=0,
                        )
                    )
            granted_out = (slot.capacity - min(base_units, slot.capacity)) - remaining
            ledgers[slot.slot] = SlotLedger(
                slot=slot,
                base_units=base_units,
                base_commitments=base_ids,
                grants=tuple(grants),
                granted_out=granted_out,
                # 留给本区的净容量 = 保底硬预留 + 未借出的自由容量。
                owner_available=base_units + remaining,
                warning=warning,
            )
        return ledgers

    # ------------------------------------------------------------------ #
    # 家庭分配：同一家庭只占一个名额，先自有班次后借入名额
    # ------------------------------------------------------------------ #
    def allocate(
        self,
        slots: list[Slot],
        ledgers: dict[str, SlotLedger],
        reach_by_household: dict[str, HouseholdReach],
    ) -> AllocationResult:
        services = sorted({slot.service for slot in slots})

        # 本区自有桶：(街区, 服务) -> {slot: 剩余净容量}
        own_buckets: dict[tuple[str, str], dict[str, int]] = {}
        for slot in slots:
            own_buckets.setdefault((slot.owner, slot.service), {})[
                slot.slot
            ] = ledgers[slot.slot].owner_available

        # 借入桶：(街区, 服务) -> [{offer, slot, remaining, status}]
        loan_buckets: dict[tuple[str, str], list[dict]] = {}
        for ledger in ledgers.values():
            for grant in ledger.grants:
                if grant.granted <= 0:
                    continue
                loan_buckets.setdefault((grant.to_street, ledger.slot.service), []).append(
                    {
                        "offer": grant.offer,
                        "slot": grant.slot,
                        "remaining": grant.granted,
                        "status": grant.status,
                    }
                )

        assignments: list[Assignment] = []
        allocated: set[str] = set()
        ordered_households = sorted(
            self.households,
            key=lambda item: (GROUP_PRIORITY[item.client_group], item.household),
        )

        for certainty in (CONFIRMED, POSSIBLE):
            # 确实轮只接受确实可达；可能轮接受确实与可能（此时仍未分配的家庭）。
            accepted_labels = (
                (CONFIRMED,) if certainty == CONFIRMED else (CONFIRMED, POSSIBLE)
            )
            for hh in ordered_households:
                if hh.household in allocated:
                    continue
                chosen: Assignment | None = None

                # 第一选择：本区自有班次，按去程分钟、班次编号择优。
                own_choices = []
                for service in services:
                    if (service, hh.client_group) not in self.rules:
                        continue
                    for slot_id, remaining in own_buckets.get((hh.street, service), {}).items():
                        if remaining <= 0:
                            continue
                        slot_reach = reach_by_household[hh.household].by_slot[slot_id]
                        if slot_reach.label not in accepted_labels:
                            continue
                        minutes = slot_reach.best_outbound
                        own_choices.append(
                            (
                                minutes if minutes is not None else 10**9,
                                slot_id,
                                service,
                            )
                        )
                if own_choices:
                    own_choices.sort()
                    _, slot_id, service = own_choices[0]
                    own_buckets[(hh.street, service)][slot_id] -= 1
                    chosen = Assignment(
                        household=hh.household,
                        street=hh.street,
                        client_group=hh.client_group,
                        population=hh.population,
                        slot=slot_id,
                        service=service,
                        offer=None,
                        certainty=certainty,
                        outbound_minutes=reach_by_household[hh.household]
                        .by_slot[slot_id]
                        .best_outbound,
                    )
                else:
                    # 第二选择：借入名额，按凭证编号、去程分钟择优。
                    loan_choices = []
                    for service in services:
                        if (service, hh.client_group) not in self.rules:
                            continue
                        for bucket in loan_buckets.get((hh.street, service), []):
                            if bucket["remaining"] <= 0:
                                continue
                            slot_reach = reach_by_household[hh.household].by_slot[bucket["slot"]]
                            if slot_reach.label not in accepted_labels:
                                continue
                            minutes = slot_reach.best_outbound
                            loan_choices.append(
                                (
                                    bucket["offer"],
                                    minutes if minutes is not None else 10**9,
                                    service,
                                    bucket,
                                )
                            )
                    if loan_choices:
                        loan_choices.sort(key=lambda item: (item[0], item[1]))
                        offer_id, _minutes, service, bucket = loan_choices[0]
                        bucket["remaining"] -= 1
                        chosen = Assignment(
                            household=hh.household,
                            street=hh.street,
                            client_group=hh.client_group,
                            population=hh.population,
                            slot=bucket["slot"],
                            service=service,
                            offer=offer_id,
                            certainty=certainty,
                            outbound_minutes=reach_by_household[hh.household]
                            .by_slot[bucket["slot"]]
                            .best_outbound,
                        )

                if chosen is not None:
                    assignments.append(chosen)
                    allocated.add(hh.household)

        confirmed_pop: dict[tuple[str, str, str], int] = {}
        possible_pop: dict[tuple[str, str, str], int] = {}
        for item in assignments:
            key = (item.street, item.service, item.client_group)
            if item.certainty == CONFIRMED:
                confirmed_pop[key] = confirmed_pop.get(key, 0) + item.population
            else:
                possible_pop[key] = possible_pop.get(key, 0) + item.population

        return AllocationResult(
            assignments=assignments,
            unallocated=[
                hh.household for hh in ordered_households if hh.household not in allocated
            ],
            assigned_pop_confirmed=confirmed_pop,
            assigned_pop_possible=possible_pop,
        )

    # ------------------------------------------------------------------ #
    # 保底核对（只认最坏解释下的落实人口）
    # ------------------------------------------------------------------ #
    def _evaluate_floors(
        self,
        scenario: Scenario,
        slots: list[Slot],
        allocation: AllocationResult,
    ) -> list[dict]:
        services = {slot.service for slot in slots}
        pop_totals: dict[tuple[str, str, str], int] = {}
        for hh in self.households:
            for service in services:
                key = (hh.street, service, hh.client_group)
                pop_totals[key] = pop_totals.get(key, 0) + hh.population

        evaluations = []
        for floor in self.floors:
            if floor.band != scenario.band or floor.service not in services:
                continue
            total = pop_totals.get((floor.street, floor.service, floor.client_group), 0)
            if total == 0:
                continue
            worst = allocation.assigned_pop_confirmed.get(
                (floor.street, floor.service, floor.client_group), 0
            )
            conditional = allocation.assigned_pop_possible.get(
                (floor.street, floor.service, floor.client_group), 0
            )
            worst_fraction = worst / total
            best_fraction = (worst + conditional) / total
            if worst_fraction + 1e-9 >= floor.min_fraction:
                status = "met"
            elif best_fraction + 1e-9 >= floor.min_fraction:
                status = "conditional"
            else:
                status = "failed"
            required = floor.min_fraction * total
            evaluations.append(
                {
                    "floor": floor,
                    "total_pop": total,
                    "worst_covered_pop": worst,
                    "conditional_extra_pop": conditional,
                    "worst_fraction": round(worst_fraction, 4),
                    "best_fraction": round(best_fraction, 4),
                    "status": status,
                    "required_pop": round(required, 2),
                    "gap_pop_at_floor": max(0, round(required) - worst),
                }
            )
        return evaluations

    # ------------------------------------------------------------------ #
    # 缺口分析：位置不确定 / 道路未覆盖 / 服务明确超时 分开列示
    # ------------------------------------------------------------------ #
    def _gap_analysis(
        self,
        slots: list[Slot],
        reach_by_household: dict[str, HouseholdReach],
        allocation: AllocationResult,
    ) -> dict[str, list[dict]]:
        allocated = {item.household for item in allocation.assignments}
        buckets: dict[str, list[dict]] = {
            "location_uncertain": [],
            "road_uncovered": [],
            "service_timeout": [],
            "capacity_shortage": [],
            "one_way_only": [],
        }
        services = sorted({slot.service for slot in slots})
        for hh in self.households:
            if hh.household in allocated:
                continue
            reach = reach_by_household[hh.household]
            service_summaries = []
            labels: list[str] = []
            all_reasons: set[str] = set()
            one_way = False
            for service in services:
                label = self.service_label(reach, service)
                labels.append(label)
                slot_reasons: set[str] = set()
                for slot_reach in reach.by_slot.values():
                    if slot_reach.service != service:
                        continue
                    if slot_reach.one_way:
                        one_way = True
                    # 确实可达的服务不展示其他站点的超时原因；
                    # 可能/无证据服务保留全部候选点原因，供会议追溯。
                    if label == CONFIRMED:
                        continue
                    for verdict in slot_reach.candidates:
                        if verdict.reason:
                            slot_reasons.add(verdict.reason)
                all_reasons |= slot_reasons
                service_summaries.append(
                    {"service": service, "label": label, "reasons": sorted(slot_reasons)}
                )
            entry = {
                "household": hh.household,
                "street": hh.street,
                "client_group": hh.client_group,
                "population": hh.population,
                "candidates": list(hh.candidates),
                "location_group": hh.location_group,
                "services": service_summaries,
            }
            if POSSIBLE in labels:
                # 任一服务仅部分候选地址可达：地址解释不确定是首要障碍。
                buckets["location_uncertain"].append(entry)
            elif CONFIRMED in labels:
                # 至少一类服务确实可达却未落实：剩余容量不足。
                buckets["capacity_shortage"].append(entry)
            elif all_reasons and not (all_reasons & TIMEOUT_REASONS):
                # 所有服务都只有“无可用道路”原因。
                buckets["road_uncovered"].append(entry)
            else:
                # 含明确超时/返程缺失（可能同时伴随无路候选点）。
                buckets["service_timeout"].append(entry)
            if one_way:
                buckets["one_way_only"].append(entry)
        return buckets

    def _service_barriers(
        self,
        slots: list[Slot],
        reach_by_household: dict[str, HouseholdReach],
    ) -> list[dict]:
        """按（街区×服务×人群）汇总地理障碍，与容量分配完全独立。

        每个家庭在每个服务上恰好归入一类：

        - reachable_confirmed：全部候选点可达；
        - location_uncertain ：仅部分候选点可达；
        - road_uncovered     ：不可达且原因只有无可用道路；
        - service_timeout    ：不可达且含超时/返程缺失原因；
        - one_way_risk       ：可达候选点存在能去不能回的条件性风险。
        """
        services = sorted({slot.service for slot in slots})
        tally: dict[tuple[str, str, str], dict] = {}
        for hh in self.households:
            reach = reach_by_household[hh.household]
            for service in services:
                if (service, hh.client_group) not in self.rules:
                    continue
                key = (hh.street, service, hh.client_group)
                bucket = tally.setdefault(
                    key,
                    {
                        "reachable_confirmed": [],
                        "location_uncertain": [],
                        "road_uncovered": [],
                        "service_timeout": [],
                        "one_way_risk": [],
                    },
                )
                label = self.service_label(reach, service)
                reasons = set()
                one_way = False
                for slot_reach in reach.by_slot.values():
                    if slot_reach.service != service or label == CONFIRMED:
                        if slot_reach.service == service and slot_reach.one_way:
                            one_way = True
                        continue
                    if slot_reach.one_way:
                        one_way = True
                    for verdict in slot_reach.candidates:
                        if verdict.reason:
                            reasons.add(verdict.reason)
                if label == CONFIRMED:
                    bucket["reachable_confirmed"].append(hh.household)
                elif label == POSSIBLE:
                    bucket["location_uncertain"].append(hh.household)
                elif not (reasons & TIMEOUT_REASONS):
                    bucket["road_uncovered"].append(hh.household)
                else:
                    bucket["service_timeout"].append(hh.household)
                if one_way:
                    bucket["one_way_risk"].append(hh.household)
        rows = []
        pop_lookup = {hh.household: hh.population for hh in self.households}
        for (street, service, group), bucket in sorted(tally.items()):
            rows.append(
                {
                    "street": street,
                    "service": service,
                    "client_group": group,
                    "counts": {key: len(value) for key, value in bucket.items()},
                    "population": {
                        key: sum(pop_lookup[h] for h in value)
                        for key, value in bucket.items()
                    },
                    "households": bucket,
                }
            )
        return rows

    def _duration_checks(self, slots: list[Slot]) -> list[dict]:
        checks = []
        for slot in slots:
            limits = [
                (rule.client_group, rule.max_round_trip)
                for (_service, _group), rule in sorted(self.rules.items())
                if _service == slot.service
            ]
            tightest_group, tightest = min(limits, key=lambda item: item[1])
            checks.append(
                {
                    "slot": slot.slot,
                    "duration": slot.duration,
                    "tightest_round_trip_limit": tightest,
                    "binding_group": tightest_group,
                    "fits": tightest <= slot.duration,
                }
            )
        return checks

    # ------------------------------------------------------------------ #
    # 整情景运行
    # ------------------------------------------------------------------ #
    def run_scenario(self, scenario: Scenario) -> dict:
        slots = self.active_slots(scenario)
        forward_maps, return_maps = self._distance_maps(scenario, slots)
        reach_by_household = self.compute_reach(scenario, slots, forward_maps, return_maps)
        services = sorted({slot.service for slot in slots})
        ranges = self.geographic_ranges(reach_by_household, services)

        ledgers_with = self.build_ledgers(scenario, slots, include_proposed_offers=True)
        ledgers_no_offer = self.build_ledgers(scenario, slots, include_proposed_offers=False)
        alloc_with = self.allocate(slots, ledgers_with, reach_by_household)
        alloc_no_offer = self.allocate(slots, ledgers_no_offer, reach_by_household)

        return {
            "scenario": scenario,
            "slots": slots,
            "active_offers": self.active_offers(scenario),
            "active_commitments": self.active_commitments(scenario),
            "reach": reach_by_household,
            "ranges": ranges,
            "ledgers": ledgers_with,
            "ledgers_no_proposed": ledgers_no_offer,
            "allocation": alloc_with,
            "allocation_no_proposed": alloc_no_offer,
            "duration_checks": self._duration_checks(slots),
            "floors": self._evaluate_floors(scenario, slots, alloc_with),
            "gaps": self._gap_analysis(slots, reach_by_household, alloc_with),
            "service_barriers": self._service_barriers(slots, reach_by_household),
        }

    def run_all(self) -> dict[str, dict]:
        return {scenario.scenario: self.run_scenario(scenario) for scenario in self.scenarios}

    def evaluate_confirmed_offers(self, runs: dict[str, dict]) -> list[dict]:
        """核对已确认名额在生效情景下是否仍可兑现。

        已确认名额不是“免审”：生效日期到达后，若保底硬预留之外容量不足，
        或借出区自身保底被侵蚀，必须显式列出缺口并在生效前调整约定。
        """
        findings = []
        for offer in self.offers:
            if offer.status != "confirmed":
                continue
            for name, run in sorted(runs.items()):
                if offer.offer not in run["scenario"].considered_offers:
                    continue
                ledger = run["ledgers"].get(offer.slot)
                if ledger is None:
                    continue
                grant = next((item for item in ledger.grants if item.offer == offer.offer), None)
                baseline_floors = self._evaluate_floors(
                    run["scenario"], run["slots"], run["allocation_no_proposed"]
                )
                floor_alerts = []
                for after in run["floors"]:
                    if after["floor"].street != offer.from_street:
                        continue
                    before = next(
                        item for item in baseline_floors if item["floor"] == after["floor"]
                    )
                    if after["status"] == "failed" or (
                        before["status"] == "met" and after["status"] != "met"
                    ):
                        floor_alerts.append(
                            {
                                "service": after["floor"].service,
                                "client_group": after["floor"].client_group,
                                "baseline_fraction": before["worst_fraction"],
                                "effective_fraction": after["worst_fraction"],
                                "status": after["status"],
                                "gap_pop": after["gap_pop_at_floor"],
                            }
                        )
                findings.append(
                    {
                        "offer": offer.offer,
                        "slot": offer.slot,
                        "from_street": offer.from_street,
                        "to_street": offer.to_street,
                        "units": offer.units,
                        "scenario": name,
                        "capacity_granted": grant.granted if grant else 0,
                        "capacity_ok": grant is not None and grant.granted == offer.units,
                        "floor_alerts": floor_alerts,
                    }
                )
        return findings
