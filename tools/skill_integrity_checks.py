#!/usr/bin/env python3
"""Shared Tier-A integrity checks for KPBot skills.

Validates that a skill stays well-formed and de-privatized as it evolves:
  1. SKILL.md frontmatter: name matches the skill directory, description present,
     no license:/metadata: keys (repo convention: frontmatter = name + description only)
  2. every references/*.md reference in SKILL.md resolves on disk
     (markdown-link form `](references/...)` or backtick form `` `references/...` ``)
  3. description carries a trigger + anti-trigger convention:
     leaf skills -> "适用" + "不适用"; hub skills -> "触发"
  4. no sensitive content (private IPs, credentials, personal home paths)
  5. every scripts/*.py reference in SKILL.md resolves on disk

Writes `<case_dir>/results/result.json` and returns 0 on success or 1 on failure.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

# 值侧形状：引号字符串，或不含空白/引号/括号/尖括号的 ASCII 字面量。
# 无引号分支要求首字符为字母数字、总长 >=3，且后随空白/行尾/分隔符，用来排除
# response[...] / config.get(...) / ${VAR} 这类索引与调用表达式；限定 ASCII 是为了
# 不把中文散文（`token: 用于认证的令牌`）误判成凭据；`access_key = obj.access_key`
# 这类属性链是代码而非字面量，用负向断言排除。
_VAL = r"""(?:['"][^'"\n]{1,}['"]|(?![A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+(?=\s|$|[,;}\]#]))[A-Za-z0-9][A-Za-z0-9._~+/=:@!#$%^&*\-]{2,}(?=\s|$|[,;}\]#]))"""
# 裸词（token/secret/pwd/Authorization）的误报面更大：无引号分支沿用 8 位下限。
_VAL_BARE = r"""(?:['"][^'"\n]{1,}['"]|(?![A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+(?=\s|$|[,;}\]#]))[A-Za-z0-9][A-Za-z0-9._~+/=:@!#$%^&*\-]{7,}(?=\s|$|[,;}\]#]))"""

SENSITIVE = [
    # (正则, 说明, 是否脱敏回显)：内部地址 / 个人路径 / 工具本身不是凭据，可原样回显
    # 便于修复；凭据类一律脱敏，避免原文落进 results/result.json 与 stdout/CI 日志。
    (r"\b(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b", "private IPv4", False),
    (r"\b(?:169\.254|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7]))\.\d{1,3}\.\d{1,3}\b", "link-local/CGNAT IPv4", False),
    (r"(?i)\b(?:f[cd][0-9a-f]{2}|fe80):[0-9a-f:]{2,}", "private IPv6", False),
    (r"/(?:home|Users)/(?!<|\$|\{)[A-Za-z0-9_.-]+/", "personal home path", False),
    (r"(?i)[A-Z]:\\Users\\[A-Za-z0-9_.-]+\\", "windows user path", False),
    (r"/root/(?!<|\$|\{)[A-Za-z0-9_.-]+/", "root home path", False),
    (r"\bsshpass\b", "ssh credential tool", False),
    (r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----", "private key block", False),
    # 1) 大写 ENV 风格：GITHUB_TOKEN / MEM0_API_TOKEN / AWS_SECRET_ACCESS_KEY ...
    (
        r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*_(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|PWD|PASSPHRASE|CREDENTIAL)['\"]?\s*[:=]\s*"
        + _VAL,
        "credential-like literal",
        True,
    ),
    # 2) 显式凭据键名（可带命名空间前缀与引号）：client_secret / access_key / db_password ...
    (
        r"(?i)(?<![A-Za-z0-9_])(?:[A-Za-z0-9]+[_-])*['\"]?(?:api[_-]?key|apikey|api[_-]?token|access[_-]?key|access[_-]?token|refresh[_-]?token|auth[_-]?token|id[_-]?token|bearer[_-]?token|session[_-]?token|private[_-]?token|github[_-]?token|secret[_-]?access[_-]?key|secret[_-]?key|client[_-]?secret|app[_-]?secret|password|passwd|passphrase|credential)['\"]?\s*[:=]\s*"
        + _VAL,
        "credential-like literal",
        True,
    ),
    # 3) 裸写 token / secret：值须为 8 位以上 ASCII 字面量
    (r"(?i)(?<![A-Za-z0-9_])['\"]?(?:token|secret)['\"]?\s*[:=]\s*" + _VAL_BARE, "credential-like literal", True),
    # 4) 裸写 pwd（值不能是 $(pwd) 这类命令替换）
    (r"(?i)(?<![A-Za-z0-9_])['\"]?pwd['\"]?\s*[:=]\s*" + _VAL_BARE, "credential-like literal", True),
    # 5) Authorization 头：允许 Bearer/Basic/Token 方案，值须为 8 位以上 ASCII 字面量
    (
        r"(?i)(?<![A-Za-z0-9_])['\"]?authorization['\"]?\s*[:=]\s*['\"]?(?:(?:bearer|basic|token)\s+)?[A-Za-z0-9._~+/=\-]{8,}",
        "authorization header",
        True,
    ),
    # 已知厂商前缀 / JWT 字面量
    (r"\bAKIA[0-9A-Z]{16}\b", "AWS access key id", True),
    (r"\bsk-[A-Za-z0-9_-]{20,}", "openai-style secret key", True),
    (r"\b(?:ghp|gho|ghs|ghu|ghr)_[A-Za-z0-9]{20,}\b", "github token literal", True),
    (r"\bgithub_pat_[A-Za-z0-9_]{20,}\b", "github fine-grained token", True),
    (r"\bglpat-[A-Za-z0-9_-]{20,}", "gitlab token literal", True),
    (r"\bxox[baprs]-[A-Za-z0-9-]{10,}", "slack token literal", True),
    (r"\bAIza[0-9A-Za-z_-]{30,}", "google api key literal", True),
    (r"\bhf_[A-Za-z0-9]{20,}\b", "huggingface token literal", True),
    (r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}", "JWT literal", True),
]

SELFTEST_POSITIVE = [
    "GITHUB_TOKEN=ghp_abcdefghijklmnopqrstuvwx1234",
    '{"HF_TOKEN": "genericsecretvalue123"}',
    '{"MY_PWD": "mypasswordvalue1"}',
    "HF_TOKEN=hf_abcdefghijklmnopqrstuvwxyz",
    "OPENAI_API_KEY=sk-abcdefghijklmnopqrstuvwxyz012345",
    'API_KEY="ak_live_abcdef"',
    '{"api_key": "ak_live_abcdef", "token": "eyJhbGciOiJIUzI1NiJ9"}',
    '"password": "s3cr3t-value"',
    "'secret': 'abc123'",
    "aws_secret_access_key=wJalrXUtnFEMIvGr5",
    "client_secret=abc123def456",
    'access_key = "mykeyvalue123"',
    '{"access_key": "mykeyvalue123"}',
    "token=abcdefgh1234",
    "password=hunter2",
    "pwd=abc12345",
    "Authorization: Bearer abcdef123456",
    "AKIAIOSFODNN7EXAMPLE",
    "github_pat_11ABCDEFG0123456789_abcdefghijklmnopqrstuvwxyz",
    "glpat-abcdefghij1234567890",
    "xoxb-1234567890-abcdefghij",
    "AIzaSyA1234567890abcdefghijklmnopqrstu",
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnop",
    ".".join(("10", "11", "12", "13")),
    ".".join(("169", "254", "1", "1")),
    ".".join(("100", "64", "3", "4")),
    "::".join(("fd00", "1")),
    "/home/alice/project",
    r"copy C:\Users\alice\secrets.txt .",
    "/root/.ssh/id_rsa",
    "-----BEGIN RSA PRIVATE KEY-----",
    "-----BEGIN PGP PRIVATE KEY BLOCK-----",
    "sshpass -p x ssh host",
]

SELFTEST_NEGATIVE = [
    "sort_key = lambda x: x",
    'next_page_token = response["nextPageToken"]',
    'primary_key = "name"',
    "cache_key = build_cache_key(item)",
    "key = cache_key(name, item, args, kwargs)",
    "keys=some_value",
    "sort_keys=True",
    'raise KeyError("missing")',
    "PWD=$(pwd)",
    "token = abc",
    "token: 用于认证的令牌",
    "password: 这里填写你的密码",
    "refresh token: 说明如何刷新",
    "Authorization: header 认证头字段",
    'token = response["nextPageToken"]',
    "access_key = obj.access_key",
    "password = cfg.password",
    'db_password = config.get("db_password")',
    'secret = os.environ.get("SECRET")',
    'return {"token": resp["token"]}',
    "kubectl get pods -n default",
    "1721.1.1.1",
    "step3: do it",
]

SELFTEST_MULTI = "password=hunter2pass token=abcdefgh1234"


def redact(matched: str, mask: bool) -> str:
    """Redact credential values while keeping key names and lengths."""
    if not mask:
        return matched
    m = re.match(r"\s*(.*?)\s*[:=]\s*(\S.*)$", matched, re.DOTALL)
    if not m:
        return "<redacted>"
    key = m.group(1).strip().strip("'\"")
    return f"{key}=<redacted len={len(m.group(2))}>"


def _scan_text(rel: str, body: str) -> list[str]:
    out: list[str] = []
    seen: set[tuple[str, int, int]] = set()
    for pattern, why, mask in SENSITIVE:
        for hit in re.finditer(pattern, body):
            line_no = body[: hit.start()].count("\n") + 1
            key = (rel, line_no, hit.start())
            if key in seen:
                continue
            seen.add(key)
            out.append(f"{rel}:{line_no}: {why}: {redact(hit.group(0), mask)}")
    return out


def _selftest_scan(sample: str) -> list[tuple[str, str, bool]]:
    return [
        (why, redact(hit.group(0), mask), mask)
        for pattern, why, mask in SENSITIVE
        for hit in re.finditer(pattern, sample)
    ]


def run_tier_a_checks(skill_dir: Path, case_dir: Path, *, write_results: bool = True, quiet: bool = False) -> int:
    """Execute Tier-A integrity checks for `skill_dir`, writing `case_dir/results/result.json`."""
    skill_md = skill_dir / "SKILL.md"
    refs_dir = skill_dir / "references"
    scripts_dir = skill_dir / "scripts"
    results_path = case_dir / "results" / "result.json"

    failures: list[str] = []
    links_checked = 0
    scripts_checked = 0
    sensitive_findings: list[str] = []

    def fail(msg: str) -> None:
        failures.append(msg)

    text = skill_md.read_text(encoding="utf-8").replace("\r\n", "\n")
    fm = ""

    fm_match = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
    if not fm_match:
        fail("SKILL.md has no frontmatter block")
    else:
        fm = fm_match.group(1)
        name_match = re.search(r"^name:\s*(\S+)", fm, re.MULTILINE)
        if not name_match:
            fail("frontmatter: missing name")
        elif name_match.group(1) != skill_dir.name:
            fail(f"frontmatter: name {name_match.group(1)!r} != dir {skill_dir.name!r}")
        if not re.search(r"^description:\s*\S", fm, re.MULTILINE | re.DOTALL):
            fail("frontmatter: missing/empty description")
        if re.search(r"^license:|^metadata:", fm, re.MULTILINE):
            fail("frontmatter: must not carry license:/metadata: keys")

    link_targets = re.findall(r"\]\((references/[^)]+\.md)\)", text)
    link_targets += re.findall(r"`(references/[A-Za-z0-9_.-]+\.md)`", text)
    for target in link_targets:
        links_checked += 1
        if not (skill_dir / target).is_file():
            fail(f"broken reference link: {target}")
    if links_checked < 1:
        fail("expected at least 1 references/*.md link in SKILL.md")

    script_targets = re.findall(r"\]\((scripts/[^)]+\.py)\)", text)
    script_targets += re.findall(r"`(scripts/[A-Za-z0-9_.-]+\.py)`", text)
    for target in script_targets:
        scripts_checked += 1
        if not (skill_dir / target).is_file():
            fail(f"broken script reference: {target}")

    leaf_style = ("适用" in fm) and ("不适用" in fm)
    hub_style = "触发" in fm
    if not (leaf_style or hub_style):
        fail("description lacks 适用/不适用反例 (leaf) or 触发 (hub) convention")

    scan_files = [skill_md] + (sorted(refs_dir.rglob("*.md")) if refs_dir.is_dir() else [])
    if scripts_dir.is_dir():
        for ext in ("*.py", "*.sh", "*.md", "*.yaml", "*.yml", "*.json", "*.toml"):
            scan_files.extend(scripts_dir.rglob(ext))
    scan_files = sorted(set(scan_files))

    for path in scan_files:
        body = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        rel = path.relative_to(skill_dir).as_posix()
        sensitive_findings.extend(_scan_text(rel, body))
    if sensitive_findings:
        fail(f"sensitive content found: {len(sensitive_findings)} hit(s)")

    selftest_positive_missed = 0
    selftest_negative_flagged = 0
    selftest_redaction_ok = True
    for sample in SELFTEST_POSITIVE:
        hits = _selftest_scan(sample)
        if not hits:
            selftest_positive_missed += 1
            fail(f"sensitive selftest: positive sample not caught: {sample!r}")
        for why, echo, mask in hits:
            if mask and "<redacted" not in echo:
                selftest_redaction_ok = False
                fail(f"sensitive selftest: credential echo not redacted: {why}: {echo!r}")
    for sample in SELFTEST_NEGATIVE:
        hits = _selftest_scan(sample)
        if hits:
            selftest_negative_flagged += 1
            fail(f"sensitive selftest: negative sample flagged: {sample!r} -> {hits[0][:2]}")
    selftest_multi_ok = len(_scan_text("<selftest>", SELFTEST_MULTI)) >= 2
    if not selftest_multi_ok:
        fail(f"sensitive selftest: same-line credentials collapsed: {SELFTEST_MULTI!r}")

    result = {
        "success": not failures,
        "failures": len(failures),
        "failure_details": failures,
        "links_checked": links_checked,
        "scripts_checked": scripts_checked,
        "sensitive_findings": len(sensitive_findings),
        "sensitive_details": sensitive_findings,
        "sensitive_selftest_positive_total": len(SELFTEST_POSITIVE),
        "sensitive_selftest_positive_missed": selftest_positive_missed,
        "sensitive_selftest_negative_total": len(SELFTEST_NEGATIVE),
        "sensitive_selftest_negative_flagged": selftest_negative_flagged,
        "sensitive_selftest_redaction_ok": selftest_redaction_ok,
        "sensitive_selftest_multi_ok": selftest_multi_ok,
    }
    if write_results:
        results_path.parent.mkdir(parents=True, exist_ok=True)
        results_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    if not quiet:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if not failures else 1


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("usage: skill_integrity_checks.py <skill_dir> <case_dir>", file=sys.stderr)
        sys.exit(2)
    sys.exit(run_tier_a_checks(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()))
