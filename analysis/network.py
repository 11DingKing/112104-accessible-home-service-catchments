"""按情景过滤的有向路网与最短路计算。

一条边只在以下条件同时满足时对某个班期/通行方式可用：

1. 生效日期区间包含情景日期（含端点）；
2. 边登记的 band 包含情景 band；
3. 边不在情景封闭桥梁清单内；
4. 边允许该通行方式。

路网有方向：去程沿 ``origin -> target``，返程沿反向图计算，
任何方向都不能由单边推断，必须存在对应方向的有效边。
"""
from __future__ import annotations

import heapq
from dataclasses import dataclass

from .tables import parse_date, split_multi


@dataclass(frozen=True)
class Edge:
    edge: str
    origin: str
    target: str
    minutes: int
    modes: frozenset[str]
    bands: frozenset[str]
    valid_from: object
    valid_to: object
    bridge: str

    def usable(self, on_date, band: str, mode: str, closed_bridges: frozenset[str]) -> bool:
        if self.bridge in closed_bridges:
            return False
        if band not in self.bands:
            return False
        if mode not in self.modes:
            return False
        if self.valid_from and on_date < self.valid_from:
            return False
        if self.valid_to and on_date > self.valid_to:
            return False
        return True


class Network:
    def __init__(self, rows: list[dict]):
        self.edges: list[Edge] = []
        for row in rows:
            self.edges.append(
                Edge(
                    edge=row["edge"],
                    origin=row["origin"],
                    target=row["target"],
                    minutes=int(row["minutes"]),
                    modes=frozenset(split_multi(row["mode"])),
                    bands=frozenset(split_multi(row["band"])),
                    valid_from=parse_date(row["from"]),
                    valid_to=parse_date(row["to"]),
                    bridge=(row.get("bridge") or "none").strip() or "none",
                )
            )
        self.nodes = sorted({e.origin for e in self.edges} | {e.target for e in self.edges})

    def build_graph(
        self,
        on_date,
        band: str,
        mode: str,
        closed_bridges: frozenset[str],
    ) -> dict[str, list[tuple[str, int, str]]]:
        """构造 ``node -> [(下游节点, 分钟, edge)]`` 的邻接表。"""
        graph: dict[str, list[tuple[str, int, str]]] = {node: [] for node in self.nodes}
        for edge in self.edges:
            if edge.usable(on_date, band, mode, closed_bridges):
                graph[edge.origin].append((edge.target, edge.minutes, edge.edge))
        return graph

    @staticmethod
    def dijkstra(
        graph: dict[str, list[tuple[str, int, str]]],
        source: str,
    ) -> dict[str, tuple[int, list[str]]]:
        """返回 ``node -> (最短分钟, 经过的 edge 列表)``；不可达节点不出现。"""
        if source not in graph:
            return {}
        best: dict[str, tuple[int, list[str]]] = {source: (0, [])}
        heap: list[tuple[int, str]] = [(0, source)]
        while heap:
            dist, node = heapq.heappop(heap)
            if dist != best[node][0]:
                continue
            for nxt, minutes, edge_id in graph[node]:
                candidate = dist + minutes
                if nxt not in best or candidate < best[nxt][0]:
                    best[nxt] = (candidate, best[node][1] + [edge_id])
                    heapq.heappush(heap, (candidate, nxt))
        return best

    def shortest_pairs(
        self,
        on_date,
        band: str,
        mode: str,
        closed_bridges: frozenset[str],
        sources: list[str],
        targets: list[str],
    ) -> dict[tuple[str, str], tuple[int, list[str]]]:
        """批量计算 ``(源, 目的) -> (分钟, 去程边序列)``。

        去程用正向图；返程以家庭候选点为源在反向图上计算，
        调用方通过 ``reverse=True`` 复用本方法。
        """
        graph = self.build_graph(on_date, band, mode, closed_bridges)
        target_set = set(targets)
        result: dict[tuple[str, str], tuple[int, list[str]]] = {}
        for source in sorted(set(sources)):
            reached = self.dijkstra(graph, source)
            for target in target_set:
                if target in reached:
                    result[(source, target)] = reached[target]
        return result
