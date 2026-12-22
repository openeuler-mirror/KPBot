"""database-storage is split into subdomain plugins (docs/governance/repo-structure.md section 1.2).

Pins the outcome of the split: every skill sits in a registered subdomain and
ships in that subdomain's plugin (internal skills with their parent), the
plugins and the bundle are published with their dependencies, --plugins
installs exactly a subdomain, and the validator rules R10-R12 catch the
mistakes the layout invites.
"""

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "tools"))

import catalog_select  # noqa: E402
import platform_yaml  # noqa: E402
import validate_catalog  # noqa: E402

DOMAIN_DIR = REPO / "skills" / "domains" / "database-storage"
EXPECTED = {
    "mysql": "kpbot-db-mysql", "mariadb": "kpbot-db-mariadb", "oceanbase": "kpbot-db-oceanbase",
    "postgresql": "kpbot-db-postgresql", "pggraph": "kpbot-db-pggraph", "nebula": "kpbot-db-nebula",
    "rocksdb": "kpbot-db-rocksdb", "redis": "kpbot-db-redis", "ceph": "kpbot-storage-ceph",
    "parallel-fs": "kpbot-storage-parallel-fs", "olap": "kpbot-db-olap",
}
BUNDLE = "kpbot-database-storage"
INTERNAL = {"ceph-optimization", "database-workload-analysis"}
MOVED_TO_AGENT_MEMORY = {"graph-server-flamegraph", "graph-store-readpath-patch", "bolt-decode-offload",
                         "temporal-hydration-offload"}
REDIS_REQUIRES = {"rpc-request-batching", "cross-thread-completion-handoff", "arm-spe-analysis",
                  "go-cacheline-optimization", "kptools-proc-collector", "kptools-network-collector"}


def catalog(name):
    if str(REPO / "tools") not in sys.path:
        sys.path.insert(0, str(REPO / "tools"))
    import catalog_select
    return catalog_select.read_catalog_doc(name, REPO)


class Layout(unittest.TestCase):
    def setUp(self):
        self.skills = [s for s in catalog("skills")["skills"] if s.get("domain") == "database-storage"]
        self.registry = platform_yaml.parse((DOMAIN_DIR / "domain.yaml").read_text(encoding="utf-8"))

    def test_registry_lists_the_eleven_subdomains(self):
        subs = {k: v["plugin"] for k, v in self.registry["subdomains"].items()}
        self.assertEqual(subs, EXPECTED)
        self.assertEqual(self.registry["bundle"]["plugin"], BUNDLE)

    def test_every_skill_lives_in_its_declared_subdomain(self):
        self.assertEqual(len(self.skills), 72)
        for s in self.skills:
            self.assertIn(s.get("subdomain"), EXPECTED, s["id"])
            self.assertEqual(s["source"], f"skills/domains/database-storage/{s['subdomain']}/{s['id']}/", s["id"])

    def test_skills_ship_in_their_subdomain_plugin_except_internal_ones(self):
        for s in self.skills:
            if s["id"] in INTERNAL:
                self.assertEqual((s.get("visibility"), s.get("parent"), s["package"]),
                                 ("internal", "kpbot-app-tuner", "app-tuner"), s["id"])
            else:
                self.assertEqual(s["package"], EXPECTED[s["subdomain"]], s["id"])

    def test_graph_read_path_levers_moved_to_agent_memory(self):
        by_id = {s["id"]: s for s in catalog("skills")["skills"]}
        for sid in MOVED_TO_AGENT_MEMORY:
            self.assertEqual(by_id[sid]["domain"], "agent-memory", sid)
            self.assertEqual(by_id[sid]["source"], f"skills/domains/agent-memory/graph-memory/{sid}/", sid)
            self.assertEqual(by_id[sid]["subdomain"], "graph-memory", sid)
            self.assertEqual(by_id[sid]["package"], "kpbot-memory-graph", sid)

    def test_domain_root_holds_only_registry_docs_and_subdomains(self):
        names = {p.name for p in DOMAIN_DIR.iterdir() if not p.name.startswith(".")}
        self.assertEqual(names, {"domain.yaml", "DOMAIN.md"} | set(EXPECTED))

    def test_pggraph_is_not_described_as_apache_age(self):
        self.assertNotIn("Apache AGE", (DOMAIN_DIR / "pggraph" / "DOMAIN.md").read_text(encoding="utf-8"))


class Packaging(unittest.TestCase):
    def setUp(self):
        self.packages = catalog("packages")["packages"]
        self.marketplace = {p["name"]: p for p in json.loads(
            (REPO / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))["plugins"]}

    def test_plugins_and_bundle_are_packages(self):
        for sub, plugin in EXPECTED.items():
            self.assertEqual(self.packages[plugin]["source"], f"skills/domains/database-storage/{sub}/", plugin)
        bundle = self.packages[BUNDLE]
        self.assertEqual(bundle["kind"], "bundle")
        self.assertEqual(sorted(bundle["dependencies"]), sorted(EXPECTED.values()))

    def test_only_hard_requires_create_plugin_dependencies(self):
        deps = {p: self.packages[p].get("dependencies", []) for p in EXPECTED.values()}
        # kv-service-* and redis-optimize require six skills, which ship in two small
        # shared plugins instead of the two core packages
        self.assertEqual(deps.pop("kpbot-db-redis"), ["kpbot-tools-async", "kpbot-tools-profiling"])
        self.assertTrue(all(not d for d in deps.values()), deps)

    def test_redis_pulls_exactly_the_six_required_skills(self):
        rows = catalog_select.load("claude", plugins=["kpbot-db-redis"])
        extra = sorted(r[0] for r in rows if r[3] != "kpbot-db-redis")
        self.assertEqual(extra, sorted(REDIS_REQUIRES))
        required = {r for s in catalog("skills")["skills"] if s.get("subdomain") == "redis"
                    for r in s.get("requires") or []}
        self.assertEqual(required, REDIS_REQUIRES)

    def test_core_packages_keep_the_skills_moved_to_shared_plugins(self):
        # app-tuner / code-optimizer users must still receive the six skills
        reachable = set()
        for core in ("app-tuner", "code-optimizer"):
            reachable |= {r[0] for r in catalog_select.load("claude", plugins=[core])}
        self.assertTrue(REDIS_REQUIRES <= reachable, REDIS_REQUIRES - reachable)

    def test_marketplace_publishes_every_plugin_with_its_dependencies(self):
        for plugin in list(EXPECTED.values()) + [BUNDLE]:
            entry = self.marketplace[plugin]
            self.assertEqual(entry["source"], "./", plugin)
            self.assertIs(entry["strict"], False, plugin)
            self.assertEqual(entry.get("dependencies", []), self.packages[plugin].get("dependencies", []), plugin)
        self.assertEqual(self.marketplace[BUNDLE]["skills"], [])
        mysql = self.marketplace["kpbot-db-mysql"]["skills"]
        self.assertEqual(len(mysql), 10)
        self.assertTrue(all(p.startswith("./skills/domains/database-storage/mysql/") for p in mysql))

    def test_selector_closure_for_a_subdomain_and_the_bundle(self):
        mysql = {row[0] for row in catalog_select.load("claude", plugins=["kpbot-db-mysql"])}
        self.assertEqual(len(mysql), 10)
        self.assertTrue(all(s.startswith("mysql-") for s in mysql), mysql)
        redis = {row[3] for row in catalog_select.load("claude", plugins=["kpbot-db-redis"])}
        self.assertEqual(redis, {"kpbot-db-redis", "kpbot-tools-async", "kpbot-tools-profiling"})
        bundle = {row[3] for row in catalog_select.load("opencode", plugins=[BUNDLE])}
        self.assertTrue(set(EXPECTED.values()) <= bundle)


class ValidatorCatchesLayoutMistakes(unittest.TestCase):
    def errors(self, mutate):
        skills = copy.deepcopy(catalog("skills")["skills"])
        packages = catalog("packages")["packages"]
        by_id = {s["id"]: s for s in skills}
        mutate(by_id)
        rep = validate_catalog.Report()
        validate_catalog.check_split_domains(rep, skills, packages)
        return rep.errors

    def test_real_tree_is_clean(self):
        self.assertEqual(self.errors(lambda by_id: None), [])

    def test_missing_subdomain_is_r10(self):
        errors = self.errors(lambda by_id: by_id["mysql-architecture"].pop("subdomain"))
        self.assertTrue(any(e.startswith("[R10] mysql-architecture") for e in errors), errors)

    def test_subdomain_not_matching_the_directory_is_r10(self):
        errors = self.errors(lambda by_id: by_id["mysql-architecture"].update(subdomain="mariadb"))
        self.assertTrue(any(e.startswith("[R10] mysql-architecture") for e in errors), errors)

    def test_wrong_package_is_r11(self):
        errors = self.errors(lambda by_id: by_id["mysql-architecture"].update(package="app-tuner"))
        self.assertTrue(any(e.startswith("[R11] mysql-architecture") for e in errors), errors)

    def test_internal_skill_leaving_its_parent_package_is_r11(self):
        errors = self.errors(lambda by_id: by_id["ceph-optimization"].update(package="kpbot-storage-ceph"))
        self.assertTrue(any(e.startswith("[R11] ceph-optimization") for e in errors), errors)

    def test_undeclared_cross_plugin_reference_is_r12(self):
        errors = self.errors(lambda by_id: by_id["mariadb-architecture"].update(suggests=[]))
        self.assertTrue(any(e.startswith("[R12] mariadb-architecture") and "rocksdb-perf-diagnostics" in e
                            for e in errors), errors)


@unittest.skipIf(shutil.which("bash") is None, "bash not available")
class InstallSubdomain(unittest.TestCase):
    def test_install_sh_installs_exactly_one_subdomain(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            env = dict(os.environ, HOME=str(tmp / "home"))
            proc = subprocess.run(["bash", str(REPO / "install.sh"), "project", "opencode", str(tmp / "proj"),
                                   "--plugins", "kpbot-db-olap"], capture_output=True, text=True, env=env,
                                  cwd=str(tmp))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            installed = sorted(p.name for p in (tmp / "proj" / ".opencode" / "skills").iterdir())
            self.assertEqual(installed, sorted(s["id"] for s in catalog("skills")["skills"]
                                               if s.get("subdomain") == "olap"))
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
