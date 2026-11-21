"""检查交换资料的结构和记录间引用。"""
import json
import subprocess
import sys
from pathlib import Path
import unittest

from catalog import read_table

ROOT = Path(__file__).resolve().parents[1]
TABLE_KEYS = {'network': ['edge'], 'households': ['household'], 'service_access': ['service', 'client_group'], 'service_sites': ['slot'], 'base_commitments': ['commitment'], 'agreements': ['offer'], 'planning_floors': ['street', 'service', 'band', 'client_group'], 'scenarios': ['scenario']}


class MaterialsTest(unittest.TestCase):
    def rows(self, name):
        return list(read_table(name))

    def assert_subset(self, left, reference, right, key):
        self.assertLessEqual({r[reference] for r in self.rows(left)},
                             {r[key] for r in self.rows(right)})

    def test_structure(self):
        for name, columns in TABLE_KEYS.items():
            with self.subTest(name=name):
                rows = self.rows(name)
                self.assertTrue(rows)
                keys = []
                for row in rows:
                    self.assertNotIn(None, row)
                    self.assertNotIn(None, row.values())
                    value = tuple(row[field] for field in columns)
                    self.assertTrue(all(value))
                    keys.append(value)
                self.assertEqual(len(keys), len(set(keys)))

    def test_catalog_reports_input_counts(self):
        result = subprocess.check_output([sys.executable, "catalog.py"], cwd=ROOT, text=True)
        self.assertEqual(json.loads(result), {name: len(self.rows(name)) for name in TABLE_KEYS})

    def test_business_references(self):
        self.assert_subset("agreements", "slot", "service_sites", "slot")
        self.assertEqual({r["status"] for r in self.rows("agreements") if r["slot"] == "W1"}, {"confirmed", "proposed"})
        self.assertTrue(any(r["bridge"] == "bridge1" and r["mode"] == "walk|step_free" for r in self.rows("network")))
        self.assertEqual(len([r for r in self.rows("households") if r["location_group"] == "shared-east"]), 2)
