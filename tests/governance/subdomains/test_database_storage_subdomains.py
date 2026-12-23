"""database-storage is split into subdomain plugins (docs/governance/repo-structure.md section 1.2)."""

from __future__ import annotations

import copy
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.governance.subdomains._base import REPO, SubdomainSplitMixin, catalog_select, validate_catalog

EXPECTED = {
    "mysql": "kpbot-db-mysql",
    "mariadb": "kpbot-db-mariadb",
    "oceanbase": "kpbot-db-oceanbase",
    "postgresql": "kpbot-db-postgresql",
    "pggraph": "kpbot-db-pggraph",
    "nebula": "kpbot-db-nebula",
    "rocksdb": "kpbot-db-rocksdb",
    "redis": "kpbot-db-redis",
    "ceph": "kpbot-storage-ceph",
    "parallel-fs": "kpbot-storage-parallel-fs",
    "olap": "kpbot-db-olap",
}
INTERNAL = {"ceph-optimization", "database-workload-analysis"}
MOVED_TO_AGENT_MEMORY = {
    "graph-server-flamegraph",
    "graph-store-readpath-patch",
    "bolt-decode-offload",
    "temporal-hydration-offload",
}
REDIS_REQUIRES = {
    "rpc-request-batching",
    "cross-thread-completion-handoff",
    "arm-spe-analysis",
    "go-cacheline-optimization",
    "kptools-proc-collector",
    "kptools-network-collector",
}


class DatabaseStorageSubdomainSplit(SubdomainSplitMixin, unittest.TestCase):
    DOMAIN = "database-storage"
    BUNDLE = "kpbot-database-storage"
    EXPECTED_SUBDOMAINS = EXPECTED
    EXPECTED_CLOSURES = {
        "kpbot-db-redis": {"kpbot-db-redis", "kpbot-tools-async", "kpbot-tools-profiling"},
        **{p: {p} for p in EXPECTED.values() if p != "kpbot-db-redis"},
    }
    BUNDLE_FULL_TOOLS = ("claude", "opencode")

    def test_every_skill_lives_in_its_declared_subdomain_and_package(self) -> None:
        db_skills = [s for s in self.skills if s.get("domain") == self.DOMAIN]
        self.assertEqual(len(db_skills), 72)
        for s in db_skills:
            self.assertIn(s.get("subdomain"), EXPECTED, s["id"])
            self.assertEqual(s["source"], f"skills/domains/database-storage/{s['subdomain']}/{s['id']}/", s["id"])
            if s["id"] in INTERNAL:
                self.assertEqual(
                    (s.get("visibility"), s.get("parent"), s["package"]),
                    ("internal", "kpbot-app-tuner", "app-tuner"),
                    s["id"],
                )
            else:
                self.assertEqual(s["package"], EXPECTED[s["subdomain"]], s["id"])

    def test_graph_read_path_levers_moved_to_agent_memory_and_pggraph_doc(self) -> None:
        for sid in MOVED_TO_AGENT_MEMORY:
            entry = self.skills_by_id[sid]
            self.assertEqual(entry["domain"], "agent-memory", sid)
            self.assertEqual(entry["source"], f"skills/domains/agent-memory/graph-memory/{sid}/", sid)
            self.assertEqual(entry["subdomain"], "graph-memory", sid)
            self.assertEqual(entry["package"], "kpbot-memory-graph", sid)
        self.assertNotIn("Apache AGE", (self.domain_dir / "pggraph" / "DOMAIN.md").read_text(encoding="utf-8"))

    def test_redis_dependencies_and_marketplace_details(self) -> None:
        for sub, plugin in EXPECTED.items():
            self.assertEqual(self.packages[plugin]["source"], f"skills/domains/database-storage/{sub}/", plugin)

        rows = catalog_select.load("claude", plugins=["kpbot-db-redis"])
        extra = sorted(r[0] for r in rows if r[3] != "kpbot-db-redis")
        self.assertEqual(extra, sorted(REDIS_REQUIRES))
        required = {r for s in self.skills if s.get("subdomain") == "redis" for r in s.get("requires") or []}
        self.assertEqual(required, REDIS_REQUIRES)

        reachable: set[str] = set()
        for core in ("app-tuner", "code-optimizer"):
            reachable |= {r[0] for r in catalog_select.load("claude", plugins=[core])}
        self.assertTrue(REDIS_REQUIRES <= reachable, REDIS_REQUIRES - reachable)

        for plugin in (*EXPECTED.values(), self.BUNDLE):
            entry = self.marketplace_by_name[plugin]
            self.assertEqual(entry["source"], "./", plugin)
            self.assertIs(entry["strict"], False, plugin)
            self.assertEqual(entry.get("dependencies", []), self.packages[plugin].get("dependencies", []), plugin)
        self.assertEqual(self.marketplace_by_name[self.BUNDLE]["skills"], [])
        mysql = self.marketplace_by_name["kpbot-db-mysql"]["skills"]
        self.assertEqual(len(mysql), 10)
        self.assertTrue(all(p.startswith("./skills/domains/database-storage/mysql/") for p in mysql))

        mysql_ids = {row[0] for row in catalog_select.load("claude", plugins=["kpbot-db-mysql"])}
        self.assertEqual(len(mysql_ids), 10)
        self.assertTrue(all(s.startswith("mysql-") for s in mysql_ids), mysql_ids)


class ValidatorCatchesLayoutMistakes(unittest.TestCase):
    def errors(self, mutate):
        skills = copy.deepcopy(catalog_select.read_catalog_doc("skills", REPO)["skills"])
        packages = catalog_select.read_catalog_doc("packages", REPO)["packages"]
        by_id = {s["id"]: s for s in skills}
        mutate(by_id)
        rep = validate_catalog.Report()
        validate_catalog.check_split_domains(rep, skills, packages)
        return rep.errors

    def test_real_tree_is_clean(self) -> None:
        self.assertEqual(self.errors(lambda by_id: None), [])

    def test_missing_subdomain_is_r10(self) -> None:
        errors = self.errors(lambda by_id: by_id["mysql-architecture"].pop("subdomain"))
        self.assertTrue(any(e.startswith("[R10] mysql-architecture") for e in errors), errors)

    def test_subdomain_not_matching_the_directory_is_r10(self) -> None:
        errors = self.errors(lambda by_id: by_id["mysql-architecture"].update(subdomain="mariadb"))
        self.assertTrue(any(e.startswith("[R10] mysql-architecture") for e in errors), errors)

    def test_wrong_package_is_r11(self) -> None:
        errors = self.errors(lambda by_id: by_id["mysql-architecture"].update(package="app-tuner"))
        self.assertTrue(any(e.startswith("[R11] mysql-architecture") for e in errors), errors)

    def test_internal_skill_leaving_its_parent_package_is_r11(self) -> None:
        errors = self.errors(lambda by_id: by_id["ceph-optimization"].update(package="kpbot-storage-ceph"))
        self.assertTrue(any(e.startswith("[R11] ceph-optimization") for e in errors), errors)

    def test_undeclared_cross_plugin_reference_is_r12(self) -> None:
        errors = self.errors(lambda by_id: by_id["mariadb-architecture"].update(suggests=[]))
        self.assertTrue(
            any(e.startswith("[R12] mariadb-architecture") and "rocksdb-perf-diagnostics" in e for e in errors),
            errors,
        )


@unittest.skipIf(shutil.which("bash") is None, "bash not available")
class InstallSubdomain(unittest.TestCase):
    def test_install_sh_installs_exactly_one_subdomain(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        try:
            env = dict(os.environ, HOME=str(tmp / "home"))
            proc = subprocess.run(
                ["bash", str(REPO / "install.sh"), "project", "opencode", str(tmp / "proj"), "--plugins", "kpbot-db-olap"],
                capture_output=True,
                text=True,
                env=env,
                cwd=str(tmp),
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            installed = sorted(p.name for p in (tmp / "proj" / ".opencode" / "skills").iterdir())
            self.assertEqual(
                installed,
                sorted(s["id"] for s in catalog_select.read_catalog_doc("skills", REPO)["skills"] if s.get("subdomain") == "olap"),
            )
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
