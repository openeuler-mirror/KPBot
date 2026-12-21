#!/usr/bin/env python3
"""Tier-A unit tests for the lustre-deployment skill (stdlib only).

Guards the frontmatter (name/license/metadata), the two reference documents
(source annotation + document version 01 + verbatim command spot checks against
the Kunpeng Lustre deployment guide), the safety rules (read-only preflight,
kernel replacement with rollback, by-id approved disks instead of bare /dev/sdX,
pinned Lustre commit and TLS kept on, fsname/MGS NID consistency, documented
version deviations, rollback sections, client mount marked as a supplement),
the boundary table (sibling routing + external LNet guide) and the evals
contract. Run via run.sh, or directly:

    py -3 test_skill_contract.py
"""

import json
import re
import unittest
from pathlib import Path

CASE_DIR = Path(__file__).resolve().parent
SKILL_DIR = CASE_DIR.parents[1]      # .../skills/storage/lustre-deployment

REFERENCES = ("server-deployment.md", "client-deployment.md")


def read(path):
    return Path(path).read_text(encoding="utf-8")


def frontmatter(text):
    assert text.startswith("---\n"), "SKILL.md must start with frontmatter"
    end = text.index("\n---\n", 4)
    return text[:end]


class FrontmatterTests(unittest.TestCase):
    def setUp(self):
        self.fm = frontmatter(read(SKILL_DIR / "SKILL.md"))

    def test_name_matches_directory(self):
        self.assertIn("name: lustre-deployment\n", self.fm[:800])

    def test_license_and_metadata_fields(self):
        self.assertIn("license: MulanPSL-2.0", self.fm)
        self.assertIn("compatibility:", self.fm)
        for field in ("skill_type: tool_assisted", "category: deployment",
                      'version: "1.0.0"'):
            self.assertIn(field, self.fm, field)

    def test_domain_comes_from_skill_yaml(self):
        # docs/governance/repo-structure.md hard rule 5: the domain lives in skill.yaml, not in frontmatter
        manifest = (SKILL_DIR / "skill.yaml").read_text(encoding="utf-8")
        self.assertIn("domain: database-storage", manifest)
        self.assertNotRegex(self.fm, r"(?m)^\s+domain:")

    def test_description_describes_trigger_and_role(self):
        self.assertIn("description: >", self.fm)
        self.assertIn("Lustre", self.fm)
        self.assertTrue(("触发" in self.fm) or ("使用" in self.fm), self.fm[:500])


class ReferenceTests(unittest.TestCase):
    def test_reference_files_exist(self):
        for name in REFERENCES:
            self.assertTrue((SKILL_DIR / "references" / name).is_file(), name)

    def test_reference_has_source_annotation(self):
        for name in REFERENCES:
            text = read(SKILL_DIR / "references" / name)
            self.assertIn("来源", text, name)
            self.assertIn("鲲鹏 BoostKit 分布式存储使能套件 Lustre 部署指南", text, name)
            self.assertIn("文档版本 01", text, name)

    def test_reference_key_facts(self):
        server = read(SKILL_DIR / "references" / "server-deployment.md")
        client = read(SKILL_DIR / "references" / "client-deployment.md")
        for token in ("mkfs.lustre", "--mgs --mdt", "--ost --index=0", "--ost --index=1",
                      "mount -t lustre", "make rpms", "uname -r"):
            self.assertIn(token, server, token)
        for token in ("lustre-client-dkms", "kmod-lustre-client", "lctl list_nids",
                      "LNet"):
            self.assertIn(token, client, token)


class SafetyGuardTests(unittest.TestCase):
    """Guards the deployment safety rules: preflight, kernel rollback, by-id disk
    approval, pinned source, fsname/NID consistency, version deviations,
    rollback sections and the marked client-mount supplement."""

    def setUp(self):
        self.server = read(SKILL_DIR / "references" / "server-deployment.md")
        self.client = read(SKILL_DIR / "references" / "client-deployment.md")
        self.skill = read(SKILL_DIR / "SKILL.md")
        self.evals_raw = read(SKILL_DIR / "evals" / "evals.json")

    def test_preflight_and_kernel_rollback(self):
        # 铁律 1/3：只读探测先行；内核替换保留旧内核并可 grubby 回退
        self.assertIn("只读探测先行", self.skill)
        self.assertIn("内核替换窗口与可回退", self.skill)
        self.assertIn("uname -r", self.server)
        self.assertIn("4.18.0-80.11.2.el8_lustre.aarch64", self.server)
        self.assertIn("旧内核仍在", self.server)
        self.assertIn("grubby --default-kernel", self.server)
        self.assertIn("grubby --set-default", self.server)
        self.assertIn("不得删除任一套内核 RPM", self.skill)
        self.assertNotIn("rm -rf /boot", self.server)

    def test_disk_write_uses_by_id_approval(self):
        # 铁律 6：mkfs.lustre 前逐机核准 by-id，排除根盘/挂载盘/已有文件系统，
        # 原文 /dev/sdbN 只是示例
        self.assertIn("磁盘操作二重核对", self.skill)
        self.assertIn("/dev/disk/by-id", self.server)
        self.assertIn("lsblk -o NAME,SIZE,TYPE,MOUNTPOINT", self.server)
        self.assertIn("df -l /", self.server)
        self.assertIn("findmnt", self.server)
        self.assertIn("blkid", self.server)
        self.assertIn("禁止直接使用", self.server)
        self.assertIn("原文示例盘符", self.server)
        self.assertIn("--reformat", self.server)
        # 示例盘符必须带核准提示，不得给出“直接执行”的措辞
        self.assertNotIn("直接照抄执行", self.server)

    def test_source_pinned_and_tls_on(self):
        # 铁律 5：Lustre 源固定 commit，不关闭 TLS 校验
        commit = "4e05f3b70b73de54690ec08a4638d80e8f8c6e4e"
        self.assertIn(commit, self.server)
        self.assertIn("h=" + commit, self.server)
        self.assertIn("grep -i lustre", self.server)
        for text in (self.server, self.client):
            self.assertNotIn("sslverify=false", text)
            self.assertNotIn("--no-check-certificate", text)
            self.assertNotIn("http.sslVerify", text)
        self.assertIn("可追溯", self.skill)
        self.assertIn("不得为联网构建关闭 TLS 校验", self.skill)

    def test_fsname_and_mgsnode_consistent(self):
        # 铁律 7：fsname 全集群一致，MGS NID 写 @tcp1
        self.assertIn("--fsname=lustre", self.server)
        self.assertIn("--mgsnode=192.0.2.10@tcp1", self.server)
        self.assertIn("tcp1", self.skill)
        self.assertIn("名为 temp", self.server)
        self.assertIn("命名与 NID 全集群一致", self.skill)

    def test_kernel_patch_steps_complete(self):
        # §3：补丁序列、SPEC 三处插入、deadline 调度、aarch64 目标与 buildid
        for token in ("4.18-rhel8.series", "Patch99995",
                      "ApplyOptionalPatch patch-%{version}-lustre.patch",
                      "cp -a fs/ext4/* $RPM_BUILD_ROOT/lib/modules/$KernelVer/build/fs/ext4",
                      "CONFIG_IOSCHED_DEADLINE=y", 'CONFIG_DEFAULT_IOSCHED="deadline"',
                      'buildid="_lustre"', "--target aarch64", "--without kabichk",
                      "--with baseonly"):
            self.assertIn(token, self.server, token)
        self.assertIn("kernel-4.18.0-80.11.2.el8_0.src.rpm", self.server)

    def test_version_deviation_documented(self):
        # 表 1-2 的 2.14.53 与正文 2.13.0 / 产物 2.13.57 的口径偏差必须写明
        self.assertIn("2.14.53", self.server)
        self.assertIn("2.13.57", self.server)
        self.assertIn("## 9. 偏差与说明", self.server)
        self.assertIn("## 6. 偏差与说明", self.client)
        self.assertIn("2.12.9", self.client)
        self.assertIn("2.12.7", self.client)

    def test_rollback_sections(self):
        self.assertIn("## 8. 回退与清理", self.server)
        self.assertIn("## 5. 回退与清理", self.client)
        self.assertIn("yum remove", self.server)
        self.assertIn("umount /mnt/lustre", self.client)
        self.assertIn("/etc/fstab", self.client)
        self.assertIn("二次确认", self.skill)

    def test_client_mount_marked_as_supplement(self):
        # 客户端挂载不在原文中，必须标注为本仓补充，不得冒充文档原文
        self.assertIn("本仓补充，非原文", self.client)
        self.assertIn("《LNet 路由器配置指南》", self.client)
        self.assertIn("mount -t lustre 192.0.2.10@tcp1:/lustre /mnt/lustre", self.client)
        self.assertIn("lfs df -h", self.client)

    def test_commit_hash_is_full_40_chars(self):
        # 评审 F-2：39 位哈希（第 9 位缺 0）与下载 URL、契约测试不一致，统一 40 位并反向断言
        good = "4e05f3b70b73de54690ec08a4638d80e8f8c6e4e"
        bad = "4e05f3b7b73de54690ec08a4638d80e8f8c6e4e"
        self.assertIn(good, self.skill)
        self.assertIn(good, self.server)
        self.assertIn(good, self.evals_raw)
        for text in (self.skill, self.server, self.client, self.evals_raw):
            self.assertNotIn(bad, text)

    def test_kernel_packages_split_install(self):
        # 评审：一条 rpm -Uvh 会替换同名内核包，旧内核被移除则无法回退
        self.assertIn("rpm -ivh kernel-core-4.18.0-80.11.2.el8_lustre", self.server)
        self.assertIn("rpm -Uvh kernel-headers-4.18.0-80.11.2.el8_lustre", self.server)
        self.assertIn("旧内核仍在", self.server)
        self.assertNotIn("rpm -Uvh kernel-core-", self.server)
        self.assertIn("rpm -ivh` 并行安装", self.skill)

    def test_selinux_state_backed_up_and_restored(self):
        # 评审：SELinux 为持久配置，改前备份、回退恢复并验证 getenforce
        self.assertIn("/etc/selinux/config.bak", self.server)
        self.assertIn("getenforce", self.server)
        self.assertIn("恢复 SELinux", self.server)
        self.assertIn("恢复 SELinux", self.skill)

    def test_source_tree_path_unified(self):
        # 评审：解压目录 lustre-release-<hash> 与后续 ~/lustre-release 不一致
        self.assertIn("ln -sfn", self.server)
        self.assertIn("cd ~/lustre-release", self.server)

    def test_mount_points_created_before_mkfs(self):
        # 评审：先建挂载点再 mkfs/mount
        self.assertIn("mkdir -p /mnt/mdt /mnt/ost0 /mnt/ost1", self.server)
        self.assertLess(self.server.index("mkdir -p /mnt/mdt"),
                        self.server.index("mkfs.lustre --fsname=lustre --mgs --mdt"))

    def test_server_acceptance_precedes_client_capacity(self):
        # 评审：服务端无客户端挂载，lfs df -h 不能作为服务端验收；容量核对后移
        self.assertIn("findmnt -t lustre", self.server)
        self.assertIn("本仓修正（验收顺序）", self.server)
        self.assertIn("targets 容量核对在本步完成", self.client)

    def test_lnet_precondition_documented(self):
        # 评审：LNet 配置未给出可执行步骤，须显式写成前置条件并给核对命令
        for text in (self.server, self.client):
            self.assertIn("前置条件", text)
            self.assertIn("lctl ping", text)
        self.assertIn("LNet", self.skill)

    def test_client_source_provenance_and_archive(self):
        # 评审：源码包无来源/摘要，且 2.12.9 包名与 2.12.7 解压命令矛盾
        self.assertIn("sha256sum", self.client)
        self.assertIn("lustre-*.tar.gz", self.client)
        self.assertIn("原文固定写", self.client)
        self.assertNotIn("cd lustre-2.12.7\n./configure", self.client)


class BoundaryTests(unittest.TestCase):
    def test_boundary_routes_to_siblings(self):
        text = read(SKILL_DIR / "SKILL.md")
        for sibling in ("ceph-block-storage-deployment", "ceph-file-storage-deployment",
                        "ceph-object-storage-deployment", "ceph-parameter-tuning"):
            self.assertIn(sibling, text, sibling)
        self.assertIn("LNet 路由器配置指南", text)
        self.assertIn("暂无对应 skill", text)
        self.assertIn("## 边界表", text)

    def test_table_pipe_balance(self):
        lines = read(SKILL_DIR / "SKILL.md").splitlines()
        cols = None
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("|") and stripped.endswith("|"):
                n = len(re.findall(r"(?<!\\)\|", stripped))
                if cols is None:
                    cols = n
                else:
                    self.assertEqual(n, cols, f"unbalanced table row: {stripped[:80]}")
            else:
                cols = None

    def test_output_contract_sections(self):
        text = read(SKILL_DIR / "SKILL.md")
        for section in ("## 简介", "## 关键动作表", "## 输出契约", "## Dependencies"):
            self.assertIn(section, text, section)


class EvalsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.evals = json.loads(read(SKILL_DIR / "evals" / "evals.json"))
        cls.queries = json.loads(read(SKILL_DIR / "evals" / "eval_queries.json"))

    def test_skill_name_and_entries(self):
        self.assertEqual(self.evals["skill_name"], "lustre-deployment")
        self.assertEqual(self.queries["skill_name"], "lustre-deployment")
        evals = self.evals["evals"]
        self.assertGreaterEqual(len(evals), 2)
        self.assertLessEqual(len(evals), 3)
        ids = [e["id"] for e in evals]
        self.assertEqual(len(ids), len(set(ids)))
        for entry in evals:
            self.assertTrue(entry["id"].startswith("LTE-E"), entry["id"])
            self.assertTrue(entry["prompt"].strip(), entry["id"])
            self.assertTrue(entry["expected_output"].strip(), entry["id"])
            self.assertIsInstance(entry["files"], list, entry["id"])
            self.assertGreaterEqual(len(entry["expectations"]), 4, entry["id"])

    def test_queries_trigger_matrix(self):
        queries = self.queries["queries"]
        self.assertGreaterEqual(len(queries), 4)
        self.assertLessEqual(len(queries), 6)
        ids = [q["id"] for q in queries]
        self.assertEqual(len(ids), len(set(ids)))
        positives = [q for q in queries if q["should_trigger"]]
        negatives = [q for q in queries if not q["should_trigger"]]
        self.assertGreaterEqual(len(positives), 2)
        self.assertGreaterEqual(len(negatives), 2)
        for q in negatives:
            self.assertIn("routes to", q["note"], q["id"])

    def test_evals_expectations_cjk_clean(self):
        for entry in self.evals["evals"]:
            for item in entry["expectations"]:
                self.assertTrue(item.strip(), entry["id"])
                self.assertRegex(item, r"[\u4e00-\u9fff]", msg=entry["id"])
            for text in [entry.get("expected_output", "")] + list(entry.get("expectations", [])):
                self.assertNotIn("?" * 2, text, msg=entry["id"])
                self.assertNotIn("\ufffd", text, msg=entry["id"])

    def test_evals_expectations_no_command_injection(self):
        # expectations 为声明式断言，不得内嵌可执行命令（命令注入模式禁入）
        forbidden = (r"--setra \d", r">\s*/sys/", r"sysctl -w")
        for entry in self.evals["evals"]:
            for text in [entry.get("expected_output", "")] + list(entry.get("expectations", [])):
                for pat in forbidden:
                    self.assertIsNone(re.search(pat, text),
                                      "%s: %s" % (entry["id"], pat))


if __name__ == "__main__":
    unittest.main()
