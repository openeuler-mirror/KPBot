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
                    "remap": {
                        "perf_event": "test_pmu/event=0xff/",
                        "perf_command": "perf stat -e 'test_pmu/event=0xff/' -- <target>",
                        "raw_encoding": "0xff",
                    },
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
        self.assertIn("perf stat -e 'test_pmu/event=0xff/' -- <target>", out)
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

    def test_alias_normalized_case_and_space(self):
        for variant in ("test-alias", "TEST ALIAS", "Test_Alias"):
            with self.subTest(variant=variant):
                rc, out = self.run_main(["--model", variant, "--event", "cache-misses",
                                         "--map", str(self.map_path), "--json"])
                self.assertEqual(rc, 0)
                self.assertEqual(json.loads(out)["model"], "TEST-0xFFF")

    def test_lscpu_style_affixes_containment_hit(self):
        rc, out = self.run_main(["--model", "HiSilicon TEST-0xFFF rev 2",
                                 "--event", "cache-misses",
                                 "--map", str(self.map_path), "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["model"], "TEST-0xFFF")

    def test_adjacent_alnum_suffix_does_not_hit(self):
        for variant in ("TEST-0xFFF2", "TEST-0xFFFX", "HiSilicon TEST-0xFFF2 rev 2"):
            with self.subTest(variant=variant):
                rc, out = self.run_main(["--model", variant, "--event", "cache-misses",
                                         "--map", str(self.map_path), "--json"])
                self.assertEqual(rc, 4)
                self.assertEqual(json.loads(out)["status"], "unknown_model")

    def test_prefix_only_query_does_not_hit(self):
        # 查询串信息不足（仅为条目名前缀），不允许反向包含命中
        rc, out = self.run_main(["--model", "TEST-0xFF", "--event", "cache-misses",
                                 "--map", str(self.map_path), "--json"])
        self.assertEqual(rc, 4)
        self.assertEqual(json.loads(out)["status"], "unknown_model")

    def test_null_cpu_part_never_matches(self):
        data = json.loads(self.map_path.read_text(encoding="utf-8"))
        data["models"][0]["match"]["cpu_part"] = None
        self.map_path.write_text(json.dumps(data), encoding="utf-8")
        rc, out = self.run_main(["--cpu-part", "0xfff", "--event", "cache-misses",
                                 "--map", str(self.map_path), "--json"])
        self.assertEqual(rc, 4)
        self.assertEqual(json.loads(out)["status"], "unknown_model")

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

    def test_non_object_root_is_input_error(self):
        self.map_path.write_text("[]", encoding="utf-8")
        rc, _ = self.run_main(["--model", "TEST-0xFFF", "--event", "cache-misses",
                               "--map", str(self.map_path)])
        self.assertEqual(rc, 2)

    def test_malformed_model_and_event_records_are_input_error(self):
        cases = []

        bad_model = json.loads(json.dumps(MOCK_MAP))
        bad_model["models"][0] = []
        cases.append(("model_not_object", bad_model))

        bad_events = json.loads(json.dumps(MOCK_MAP))
        bad_events["models"][0]["events"] = []
        cases.append(("events_not_object", bad_events))

        missing_status = json.loads(json.dumps(MOCK_MAP))
        del missing_status["models"][0]["events"]["cache-misses"]["status"]
        cases.append(("missing_status", missing_status))

        missing_remap = json.loads(json.dumps(MOCK_MAP))
        missing_remap["models"][0]["events"]["cache-misses"]["remap"] = {}
        cases.append(("missing_remap_fields", missing_remap))

        empty_formula = json.loads(json.dumps(MOCK_MAP))
        empty_formula["models"][0]["events"]["cache-misses"]["formula"] = {}
        cases.append(("empty_formula", empty_formula))

        bad_status = json.loads(json.dumps(MOCK_MAP))
        bad_status["models"][0]["events"]["cache-misses"]["status"] = "unknown"
        cases.append(("bad_status", bad_status))

        for label, data in cases:
            with self.subTest(case=label):
                self.map_path.write_text(json.dumps(data), encoding="utf-8")
                rc, out = self.run_main(["--model", "TEST-0xFFF", "--event", "cache-misses",
                                         "--map", str(self.map_path), "--json"])
                self.assertEqual(rc, 2)
                self.assertEqual(out, "")


# source 可定位判据（与仓库信息来源规范及既有 skill 先例对齐）：
# 仓内文档路径 / 《文档名》 / URL / 仓库@commit / 编号类关键词 /
# 具体实测产物或方法锚点（输出、对拍、画像）。
# "采集"、"实测记录"等泛化词本身不是锚点；仅"团队名＋日期"或
# "团队名＋实测记录＋日期"的空泛描述均判为不可定位。
LOCATABLE_MARKERS = (
    "references/", "docs/", ".md", "《", "http://", "https://", "@",
    "编号", "单号", "条目", "文档版本",
    "输出", "对拍", "画像",
)


def is_locatable_source(source):
    if not source or "TODO" in source:
        return False
    return any(marker in source for marker in LOCATABLE_MARKERS)


class TestSourceLocatability(unittest.TestCase):
    def test_vague_team_only_source_rejected(self):
        self.assertFalse(is_locatable_source("CPU 性能团队鲲鹏 920B 推荐采集口径（2026-11）"))
        self.assertFalse(is_locatable_source("CPU 性能团队鲲鹏 920B 实测记录（2026-11）"))

    def test_empty_and_todo_rejected(self):
        self.assertFalse(is_locatable_source(""))
        self.assertFalse(is_locatable_source(None))
        self.assertFalse(is_locatable_source("TODO"))

    def test_repository_precedent_forms_accepted(self):
        # 仓内既有 skill 的 source 先例形式均应通过
        self.assertTrue(is_locatable_source(
            "os-collector --governor 输出（E-A 真机，2026-11-02 A/B 对拍）"))
        self.assertTrue(is_locatable_source(
            "torchtitan-dsv4-hostbound 训练线程画像（threads_snapshot + perf 软件事件，2026-11-17）"))
        self.assertTrue(is_locatable_source(
            "agent-workload-benchmark-suite@673be52 artifacts/traces/agbench/import-manifest.json"))
        self.assertTrue(is_locatable_source(
            "《鲲鹏 Ceph 官方指南》（2025-06-30，系统调优与 Ceph 调优部分）"))

    def test_shipped_source_form_accepted(self):
        self.assertTrue(is_locatable_source(
            "CPU 性能团队鲲鹏 920B 实测记录（2026-11；采集与对照方法见 references/pmu-event-map.md 验证状态段）"))


class TestShippedMap(unittest.TestCase):
    """随包映射表结构完整性：字段、枚举、类型，不校验数值真伪。"""

    def setUp(self):
        self.data = q.load_map(SHIPPED_MAP)
        self.human_doc = (SKILL_DIR / "references" / "pmu-event-map.md").read_text(encoding="utf-8")
        self.skill_doc = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")

    @staticmethod
    def _squash(text):
        return "".join(text.split())

    def test_cross_document_consistency(self):
        """公式三副本零漂移：JSON 中的 formula 与事件编码必须字面出现在
        人读版 pmu-event-map.md 与 SKILL.md 当前收录表中（空白归一化后）。"""
        human = self._squash(self.human_doc)
        skill = self._squash(self.skill_doc)
        for entry in self.data["models"]:
            for event, record in entry.get("events", {}).items():
                with self.subTest(model=entry["model"], event=event):
                    for name, expr in record.get("formula", {}).items():
                        self.assertIn(self._squash(expr), human,
                                      "formula %s 未同步到 pmu-event-map.md" % name)
                        self.assertIn(self._squash(expr), skill,
                                      "formula %s 未同步到 SKILL.md 当前收录表" % name)
                    command = record.get("remap", {}).get("perf_command")
                    if command:
                        self.assertIn(command, self.human_doc,
                                      "perf_command 未同步到 pmu-event-map.md")
                    for field in ("perf_event", "raw_encoding"):
                        value = record.get("remap", {}).get(field)
                        if not value:
                            continue
                        for token in str(value).split(","):
                            token = token.strip()
                            self.assertIn(token, self.human_doc,
                                          "%s 的 %s 未出现在 pmu-event-map.md" % (field, token))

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
                        self.assertTrue(record["remap"].get("perf_command"),
                                        "unreliable 事件必须给出成组采集 perf_command")

    def test_shipped_l1i_uses_perf_group(self):
        record = self.data["models"][0]["events"]["L1-icache-load-misses"]
        remap = record["remap"]
        self.assertEqual(remap["perf_event"], "{r0001,r102f,r0014}")
        self.assertEqual(remap["perf_command"],
                         "perf stat -e '{r0001,r102f,r0014}' -- <目标命令>")
        self.assertIn("分母为零", self.skill_doc)
        self.assertIn("<not counted>", self.skill_doc)
        self.assertIn("<not supported>", self.skill_doc)
        result = q.query(self.data, model="Kunpeng-920B",
                         event="L1-icache-load-misses")
        self.assertEqual(result["perf_command"], remap["perf_command"])
        result = q.query(self.data, model="Kunpeng-920B2",
                         event="L1-icache-load-misses")
        self.assertEqual(result["status"], "unknown_model")

    def test_source_is_locatable(self):
        """发布门禁级断言：每条收录事件的 source 必须含可定位锚点，
        不允许"团队名＋日期"的空泛口径描述。"""
        for entry in self.data["models"]:
            for event, record in entry.get("events", {}).items():
                with self.subTest(model=entry["model"], event=event):
                    self.assertTrue(is_locatable_source(record.get("source")),
                                    "source 不可定位：%s" % record.get("source"))

    @unittest.skipUnless(os.environ.get("KPBOT_RELEASE_GATE") == "1",
                         "发布门禁：KPBOT_RELEASE_GATE=1 时启用")
    def test_no_placeholder_remaining(self):
        raw = SHIPPED_MAP.read_text(encoding="utf-8")
        self.assertNotIn("TODO", raw, "映射表仍有 TODO 占位，提 PR 前必须填齐")
        self.assertNotIn('"pending"', raw, "verification 仍为 pending，需补真机验证记录")


if __name__ == "__main__":
    unittest.main(verbosity=2)
