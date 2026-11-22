"""交换表读取与字段解析。只依赖标准库。"""
from __future__ import annotations

import csv
from datetime import date
from pathlib import Path


def split_multi(value: str) -> list[str]:
    """解析 ``|``（及容错逗号）分隔的多值字段，空值返回空列表。"""
    if value is None:
        return []
    parts = [item.strip() for item in value.replace(",", "|").split("|")]
    return [item for item in parts if item]


def parse_date(value: str) -> date | None:
    value = (value or "").strip()
    if not value:
        return None
    return date.fromisoformat(value)


def as_int(value: str) -> int:
    value = (value or "").strip()
    return int(value) if value else 0


def load_tables(data_dir: str | Path) -> dict[str, list[dict]]:
    """读取数据目录下全部已登记 CSV，返回表名到记录列表的映射。"""
    data_dir = Path(data_dir)
    names = [
        "network",
        "households",
        "service_access",
        "service_sites",
        "base_commitments",
        "agreements",
        "planning_floors",
        "scenarios",
    ]
    tables: dict[str, list[dict]] = {}
    for name in names:
        with (data_dir / f"{name}.csv").open(encoding="utf-8", newline="") as handle:
            tables[name] = list(csv.DictReader(handle))
    return tables
