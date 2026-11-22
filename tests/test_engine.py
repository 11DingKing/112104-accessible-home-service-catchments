"""可达性引擎的业务规则回归测试。

运行：python3 -I -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from analysis.engine import (  # noqa: E402
    CONFIRMED,
    NO_EVIDENCE,
    POSSIBLE,
    Engine,
)
from analysis.network import Network  # noqa: E402
from analysis.rules import (  # noqa: E402
    REASON_NO_ROUTE,
    REASON_OUTBOUND_TIMEOUT,
    REASON_RETURN_MISSING,
    REASON_ROUND_TRIP_TIMEOUT,
    load_rules,
)
from analysis.tables import load_tables, parse_date  # noqa: E402


class EngineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = load_tables(ROOT / "data")
        cls.engine = Engine(cls.tables)
        cls.runs = cls.engine.run_all()

    def test_network_is_directional(self):
        net = Network(self.tables["network"])
        on = parse_date("2026-10-01")
        # bridge1 的 van 方向不对称：G31->G41 允许 van，反向 G41->G31 不允许。
        graph = net.build_graph(on, "weekday", "van", frozenset())
        self.assertIn("G41", net.dijkstra(graph, "G31"))
        self.assertNotIn("G31", net.dijkstra(graph, "G41"))

    def test_bridge_band_restriction(self):
        net = Network(self.tables["network"])
        # K029/K034 仅 weekday：周末不能借 bridge1 直达，G31->G41 只能绕 bridge2（34 分钟）。
        graph = net.build_graph(parse_date("2026-10-01"), "weekend", "walk", frozenset())
        reached = net.dijkstra(graph, "G31")
        direct = next(
            (minutes for node, (minutes, edges) in reached.items() if node == "G41"),
            None,
        )
        self.assertEqual(direct, 34)
        # 直达边 K029 在周末图中不存在。
        edge_ids = {edge_id for edges in graph.values() for _, _, edge_id in edges}
        self.assertNotIn("K029", edge_ids)

    def test_closed_bridge_disconnects(self):
        net = Network(self.tables["network"])
        for mode in ("walk", "step_free"):
            graph = net.build_graph(
                parse_date("2026-10-01"), "weekend", mode, frozenset({"bridge2"})
            )
            reached = net.dijkstra(graph, "G33")
            self.assertNotIn("G43", reached)
            self.assertNotIn("G53", reached)

    def test_mode_filter_excludes_van_from_step_free_edges(self):
        net = Network(self.tables["network"])
        on = parse_date("2026-09-20")
        graph = net.build_graph(on, "weekday", "van", frozenset())
        # K034（G41->G31）只允许 walk|step_free，van 图里不得出现。
        edges = {edge_id for edges in graph.values() for _, _, edge_id in edges}
        self.assertNotIn("K034", edges)
        self.assertIn("K029", edges)

    def test_round_trip_timeout_detected(self):
        run = self.runs["NOW"]
        rec = next(
            item
            for item in run["reach"]["H013"].by_slot.values()
            if item.slot == "W1"
        )
        verdict = rec.candidates[0]
        self.assertEqual(verdict.reason, REASON_ROUND_TRIP_TIMEOUT)
        self.assertFalse(verdict.reachable)

    def test_return_required_blocks_one_way_service(self):
        # 所有 mobility 服务都要求回站交接；构造一个去程可达但返程不可达的判定。
        rules = load_rules(self.tables["service_access"])
        rule = rules[("equipment", "general")]
        self.assertTrue(rule.return_required)
        from analysis.rules import evaluate_candidate

        verdict = evaluate_candidate(rule, (20, ["K1"]), None)
        self.assertFalse(verdict["reachable"])
        self.assertEqual(verdict["reason"], REASON_RETURN_MISSING)

    def test_three_level_location_classification(self):
        run = self.runs["NOW"]
        # 单候选点无路/超时只能是无证据，不得误判为“可能”。
        self.assertEqual(
            run["reach"]["H040"].by_slot["W1"].label, NO_EVIDENCE
        )
        # 双候选点其一可达 -> 可能可达；全部可达 -> 确实可达。
        self.assertEqual(
            run["reach"]["H010"].by_slot["W1"].label, POSSIBLE
        )
        self.assertEqual(
            run["reach"]["H015"].by_slot["W1"].label, CONFIRMED
        )
        self.assertEqual(
            run["reach"]["H008"].by_slot["W1"].label, CONFIRMED
        )

    def test_service_label_ignores_unreachable_other_sites(self):
        run = self.runs["NOW"]
        # H012 在 W1 与 S1 确实可达，即使 E1 无路，整体服务标签仍是确实可达。
        self.assertEqual(self.engine.service_label(run["reach"]["H012"], "visit"), CONFIRMED)

    def test_shared_location_group_joint_enumeration(self):
        run = self.runs["WEEKEND"]
        detail = self.runs["WEEKEND"]["ranges"][("路东", "equipment")]
        group = next(
            item for item in detail["uncertain_groups"] if item["location_group"] == "shared-east"
        )
        # 两个家庭共享同一不确定地址：解释 1 覆盖 2 人、解释 2 覆盖 5 人。
        self.assertEqual(group["covered_pop_by_interpretation"], [2, 5])
        self.assertEqual(group["households"], ["H025", "H026"])

    def test_population_range_worst_le_best(self):
        for run in self.runs.values():
            for detail in run["ranges"].values():
                self.assertLessEqual(detail["worst_pop"], detail["best_pop"])

    def test_base_units_are_hard_reserved(self):
        run = self.runs["OPEN"]
        w1 = run["ledgers"]["W1"]
        # 容量 16、保底 5：最多借出 11；A1(8) 兑现后 A2(8) 必须被拒。
        grants = {grant.offer: grant for grant in w1.grants}
        self.assertEqual(grants["A1"].granted, 8)
        self.assertEqual(grants["A2"].status, "capacity_shortfall")
        self.assertEqual(grants["A2"].granted, 0)
        self.assertEqual(w1.owner_available, 8)  # 5 保底 + 3 自由

    def test_no_double_counting_of_capacity(self):
        run = self.runs["OPEN"]
        for ledger in run["ledgers"].values():
            self.assertEqual(
                ledger.owner_available + ledger.granted_out,
                ledger.slot.capacity,
            )

    def test_household_allocated_once(self):
        for name, run in self.runs.items():
            households = [item.household for item in run["allocation"].assignments]
            self.assertEqual(len(households), len(set(households)), name)

    def test_floor_only_accepts_worst_case(self):
        run = self.runs["OPEN"]
        west = next(
            item
            for item in run["floors"]
            if item["floor"].street == "西坡" and item["floor"].client_group == "priority"
        )
        # A1 借出后西坡 priority 最坏落实只有 1 户（3 人/33 人≈9.1%），保底失败。
        self.assertEqual(west["status"], "failed")
        self.assertLess(west["worst_fraction"], west["floor"].min_fraction)

    def test_confirmed_offer_still_reviewed(self):
        findings = self.engine.evaluate_confirmed_offers(self.runs)
        a1 = next(item for item in findings if item["offer"] == "A1")
        self.assertTrue(a1["capacity_ok"])
        self.assertTrue(any(alert["status"] == "failed" for alert in a1["floor_alerts"]))

    def test_gap_categories_are_disjoint_and_explicit(self):
        run = self.runs["NOW"]
        gaps = run["gaps"]
        # 位置不确定、道路未覆盖、服务超时三类互斥。
        first_three = (
            {item["household"] for item in gaps["location_uncertain"]}
            | {item["household"] for item in gaps["road_uncovered"]}
            | {item["household"] for item in gaps["service_timeout"]}
        )
        self.assertEqual(
            len(first_three),
            sum(len(gaps[key]) for key in ("location_uncertain", "road_uncovered", "service_timeout")),
        )
        # H040 是明确的服务超时家庭。
        self.assertIn("H040", {item["household"] for item in gaps["service_timeout"]})

    def test_proposed_slots_only_active_when_listed(self):
        self.assertNotIn("P1", {slot.slot for slot in self.runs["NOW"]["slots"]})
        self.assertIn("P1", {slot.slot for slot in self.runs["OPEN"]["slots"]})
        self.assertIn("P2", {slot.slot for slot in self.runs["WEEKEND"]["slots"]})

    def test_offer_effective_date_gating(self):
        # NOW 在 2026-09-20，A1 2026-10-01 才生效，不得计入。
        self.assertEqual(self.runs["NOW"]["active_offers"], [])
        self.assertIn(
            "A1", {offer.offer for offer in self.runs["OPEN"]["active_offers"]}
        )


if __name__ == "__main__":
    unittest.main()
