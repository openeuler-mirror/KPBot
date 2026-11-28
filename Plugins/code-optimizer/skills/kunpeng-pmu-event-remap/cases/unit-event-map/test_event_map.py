#!/usr/bin/env python3
"""kunpeng-pmu-event-remap tier-A 契约用例。

仅依赖 Python 3 标准库，从任意目录可运行：
  python3 cases/unit-event-map/test_event_map.py

发布门禁（提 PR 前）：随包映射表不允许残留 TODO / pending 占位。
  KPBOT_RELEASE_GATE=1 python3 cases/unit-event-map/test_event_map.py
"""

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(SKILL_DIR / "scripts"))

import query_pmu_event as q  # noqa: E402

SHIPPED_MAP = SKILL_DIR / "references" / "event-map.json"

# 虚构映射表：仅用于驱动查询逻辑，不代表任何真实型号或事件。
MOCK_MAP = {
    "schema_version": "1.0",
    "skill": "kunpeng-pmu-event-remap",
    "models": [
        {
            "model": "TEST-0xFFF",
            "aliases": ["TEST-ALIAS"],
            "match": {"cpu_implementer": "0x48", "cpu_part": "0xfff"},
            "events": {
                "cache-misses": {
                    "status": "unreliable",
                    "issue": "synthetic issue for contract test",
                    "remap": {"perf_event": "test_pmu/event=0xff/", "raw_encoding": "0xff"},
                    "formula": {"cache_miss_rate": "test_miss / test_access"},
                    "source": "synthetic-test-entry",
                    "verification": "synthetic-verified",
                },
                "LLC-load-misses": {
                    "status": "reliable",
                    "issue": "",
                    "remap": {"perf_event": None, "raw_encoding": None},
                    "formula": {},
                    "source": "synthetic-test-entry",
                    "verification": "synthetic-verified",
                },
            },
        }
    ],
}


class QueryTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.map_path = Path(self.tmp.name) / "map.json"
        self.map_path.write_text(json.dumps(MOCK_MAP), encoding="utf-8")

    def run_main(self, argv):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = q.main(argv)
        return rc, buf.getvalue()


class TestQueryLogic(QueryTestBase):
    def test_unreliable_hit_returns_remap_and_formula(self):
        rc, out = self.run_main(["--model", "TEST-0xFFF", "--event", "cache-misses",
                                 "--map", str(self.map_path)])
        self.assertEqual(rc, 0)
        self.assertIn("test_pmu/event=0xff/", out)
        self.assertIn("cache_miss_rate = test_miss / test_access", out)
        self.assertIn("synthetic-test-entry", out)

    def test_alias_lookup_matches_same_model(self):
        rc, out = self.run_main(["--model", "TEST-ALIAS", "--event", "cache-misses",
                                 "--map", str(self.map_path), "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["model"], "TEST-0xFFF")

    def test_cpu_part_lookup_matches_same_model(self):
        rc, out = self.run_main(["--cpu-part", "0xfff", "--event", "cache-misses",
                                 "--map", str(self.map_path), "--json"])
        self.assertEqual(rc, 0)
        result = json.loads(out)
        self.assertEqual(result["model"], "TEST-0xFFF")
        self.assertEqual(result["raw_encoding"], "0xff")

    def test_reliable_event_needs_no_remap(self):
        rc, out = self.run_main(["--model", "TEST-0xFFF", "--event", "LLC-load-misses",
                                 "--map", str(self.map_path), "--json"])
        self.assertEqual(rc, 0)
        result = json.loads(out)
        self.assertEqual(result["event_status"], "reliable")
        self.assertNotIn("perf_event", result)

    def test_known_model_unknown_event_is_no_mapping(self):
        rc, out = self.run_main(["--model", "TEST-0xFFF", "--event", "branch-misses",
                                 "--map", str(self.map_path), "--json"])
        self.assertEqual(rc, 3)
        self.assertEqual(json.loads(out)["status"], "no_mapping")

    def test_unknown_model_does_not_fabricate(self):
        rc, out = self.run_main(["--model", "TEST-NOPE", "--event", "cache-misses",
                                 "--map", str(self.map_path), "--json"])
        self.assertEqual(rc, 4)
        result = json.loads(out)
        self.assertEqual(result["status"], "unknown_model")
        self.assertNotIn("perf_event", result)

    def test_missing_map_file_is_input_error(self):
        rc, _ = self.run_main(["--model", "TEST-0xFFF", "--event", "cache-misses",
                               "--map", str(Path(self.tmp.name) / "absent.json")])
        self.assertEqual(rc, 2)

    def test_corrupt_map_file_is_input_error(self):
        bad = Path(self.tmp.name) / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        rc, _ = self.run_main(["--model", "TEST-0xFFF", "--event", "cache-misses",
                               "--map", str(bad)])
        self.assertEqual(rc, 2)


class TestShippedMap(unittest.TestCase):
    """随包映射表结构完整性：字段、枚举、类型，不校验数值真伪。"""

    def setUp(self):
        self.data = q.load_map(SHIPPED_MAP)

    def test_models_present(self):
        self.assertTrue(self.data["models"], "models 不能为空")

    def test_event_records_schema(self):
        for entry in self.data["models"]:
            self.assertTrue(entry.get("model"))
            self.assertIn("cpu_part", entry.get("match", {}))
            for event, record in entry.get("events", {}).items():
                with self.subTest(model=entry["model"], event=event):
                    for field in q.REQUIRED_EVENT_FIELDS:
                        self.assertIn(field, record, "缺少字段 %s" % field)
                    self.assertIn(record["status"], q.VALID_STATUS)
                    self.assertIsInstance(record["formula"], dict)
                    self.assertTrue(record["source"])
                    if record["status"] == "unreliable":
                        self.assertTrue(record["remap"].get("perf_event"),
                                        "unreliable 事件必须给出修正 perf_event")

    @unittest.skipUnless(os.environ.get("KPBOT_RELEASE_GATE") == "1",
                         "发布门禁：KPBOT_RELEASE_GATE=1 时启用")
    def test_no_placeholder_remaining(self):
        raw = SHIPPED_MAP.read_text(encoding="utf-8")
        self.assertNotIn("TODO", raw, "映射表仍有 TODO 占位，提 PR 前必须填齐")
        self.assertNotIn('"pending"', raw, "verification 仍为 pending，需补真机验证记录")


if __name__ == "__main__":
    unittest.main(verbosity=2)
