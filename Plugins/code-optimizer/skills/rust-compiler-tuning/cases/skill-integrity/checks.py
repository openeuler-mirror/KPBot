#!/usr/bin/env python3
"""rust-compiler-tuning 技能的 tier-A 完整性检查。

验证技能卡在演进中保持良构与自洽（七类检查 + fail-closed 三件套）：
  1. frontmatter：name 与技能目录一致（rust-compiler-tuning）；description
     存在（`>` 折叠块，续行去缩进拼接后计长）且不超 1024 字符
  2. links：SKILL.md 的 markdown 链接与相对路径引用在磁盘上存在——
     references/flag-matrix.md 必须被引用；cases/skill-integrity/ 用例三件
     与 evals/ 两 JSON 必须在
  3. anchors：方法论不变量锚点仍在语料（SKILL.md + references/*.md）中——
     release 默认值论断 / 鲲鹏映射与 RUSTC_CPU_MAP 一致性 / LTO 与 panic
     只走 profile 字段 / 实测验证纪律 / std 与分发边界，共 15 条
  4. forbidden：禁止反形态缺席——内部代号 hip09~hip12 绝不写入
     -C target-cpu、LTO 绝不经 RUSTFLAGS / config.toml rustflags 传
     -C lto（单双引号、非首位、数组拆元素三种拼写族，正则覆盖）；
     语料不含 cases/ 下文件（检查器自身携带这些形态用于负向自检，属预期）
  5. numeric：flag-matrix.md 的 cargo profile 默认值总表与鲲鹏 Part ID
     决策表逐行解析复算，对照内置基准（与被检文件独立成源，防自证）；
     决策表按单元格精确比对决策列（行级子串会被依据列同名字样自证）；
     SKILL.md 决策表行交叉核对；解析前逐行长度上限（超限判 fail 不崩溃）
  6. sensitive：敏感内容看护（私网 IP 含回环 / 凭据形态 / 个人家目录路径
     Linux、macOS、Windows 双斜杠形态）；扫描 SKILL.md、references/*.md
     与 cases/ 下全部脚本（含本文件自身）——提交前脱敏防线
  7. negative：六项负向自检——frontmatter 改名 / 锚点删除 / forbidden
     注入（hip 正典 + lto 三种拼写变体）/ 表格单元格变异（三种各测一次，
     0xd01 与 0xd06 对称方向）/ 链接断裂 / 敏感串注入；
     变异必须全部被捕获，漏检即检查空洞

fail-closed（R15 判定链三件套）：
  - main 开头先重置旧 results/result.json（预置判定文件即刻失效）；
  - 全部检查包在 catch-all 里，任何异常写 success=false + reason +
    traceback 摘要（仅帧名，无绝对路径）后 exit 1；
  - 退出码门：正向全过且负向全捕获才 exit 0，否则 exit 1。

result.json 为确定性输出：无时间戳、无绝对路径，只含相对路径与内容派生值；
唯一写入路径为 cases/skill-integrity/results/result.json。
纯 python3 标准库，无网络，无第三方依赖，aarch64 容器可跑。
"""

import json
import os
import re
import sys
import traceback
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[2]
SKILL_MD = SKILL_DIR / "SKILL.md"
REFS_DIR = SKILL_DIR / "references"
FLAG_MATRIX = REFS_DIR / "flag-matrix.md"
CASES_ROOT = SKILL_DIR / "cases"
RESULTS = Path(__file__).resolve().parent / "results" / "result.json"

MAX_DESCRIPTION = 1024  # 技能 description 拼接后字符上限
MAX_LINE = 5000         # 解析前行长上限（R15：对不可信输入先限长再解析）

# ---- 3. 方法论锚点（字节探针，全部从 SKILL.md / references/flag-matrix.md
# ---- 实取；必须整体出现在语料中。宁精勿滥：15 条覆盖五组不变量。
ANCHORS = [
    # release 默认值论断（profile patch 形态）
    "opt-level=3",               # release 默认优化级（cargo 1.85 探针实证）
    "strip=debuginfo",           # cargo ≥1.77 release 隐式 strip 的实际行为
    "codegen-units = 1",         # 发布建议的 [profile.release] patch 形态
    # 鲲鹏映射与一致性声明
    "tsv110",                    # 0xd01（鲲鹏 920 / TSV110）的 target-cpu 决策值
    "RUSTC_CPU_MAP",             # 与 llvm-mca-analysis 决策表的一致性声明
    "--print target-cpus",       # CPU 名现场核对探针（tsv110 在列，代号不在列）
    # LTO / panic 纪律（只走 profile 字段）
    'lto = "thin"',
    'panic = "abort"',
    # 实测验证纪律
    "cargo build --release -v",  # 「当前配置」结论只认真实 rustc 命令行
    "一次一变量",                # A/B 纪律
    "无实测不给",                # 诚实报告纪律（不给无实测依据的数字）
    # 边界
    "line-tables-only",          # profiling 构建的调试信息折中（rustc 1.71+）
    "build-std",                 # std 预编译边界的全量提升通道（nightly 慎用）
    "SIGILL",                    # 提级 target-cpu 的分发风险
    "llvm-profdata",             # PGO 两阶段的 profile 合并工具
]

# ---- 4. 禁止反形态。内部代号条目为纯子串（代号形态无引号/位置变体面）；
# ---- 「经 RUSTFLAGS / config.toml rustflags 传 -C lto」在现实配置里有多种
# ---- 等价拼写（单引号、非首位、数组拆元素），单字面量会漏——按家族先例
# ---- （go-protobuf-fixed-slice-bulk-copy）以正则按拼写族覆盖，与负向自检
# ---- N3 的变体集一一对应。语料 = SKILL.md + references/*.md，不含 cases/
# ---- 下文件（检查器自身携带这些形态用于负向自检，属预期而非违例）。
FORBIDDEN = [
    ("-C target-cpu=hip09", "内部代号 hip09 当 CPU 名写入 target-cpu"),
    ("-C target-cpu=hip10", "内部代号 hip10 当 CPU 名写入 target-cpu"),
    ("-C target-cpu=hip11", "内部代号 hip11 当 CPU 名写入 target-cpu"),
    ("-C target-cpu=hip12", "内部代号 hip12 当 CPU 名写入 target-cpu"),
    (re.compile(r"RUSTFLAGS\s*=\s*[\"'][^\"']*-C\s+lto\b"),
     "经 RUSTFLAGS 传 -C lto（绕过 cargo 的 bitcode 协调）"),
    (re.compile(r"(?i:rustflags)\s*=\s*\[[^\]]*?-C[\s,\"']*lto\b"),
     "经 config.toml rustflags 数组传 -C lto（绕过 cargo 的 bitcode 协调）"),
]

# ---- 5a. cargo profile 默认值总表内置基准（cargo 1.85 探针实证值；与被检
# ---- 文件独立成源，防止被检文件改坏后自证通过）。codegen-units 的 dev=256
# ---- 是 rustc 级默认（dev 系增量编译；cargo 不显式传该旗标）。
PROFILE_BASELINE = {
    "opt-level":        {"dev": 0,     "release": 3,       "bench": 3},
    "lto":              {"dev": False, "release": False,   "bench": False},
    "codegen-units":    {"dev": 256,   "release": 16,      "bench": 16},
    "panic":            {"dev": "unwind", "release": "unwind", "bench": "unwind"},
    "overflow-checks":  {"dev": True,  "release": False,   "bench": False},
    "debug-assertions": {"dev": True,  "release": False,   "bench": False},
}

# 5b. 鲲鹏 Part ID 决策基准：flag-matrix.md 决策表相应行必须含的 target-cpu 值
DECISION_BASELINE = [("0xd01", "tsv110"), ("0xd03", "native"), ("0xd06", "native")]

# ---- 6. 敏感内容看护。
# ---- 豁免面取舍：go-protobuf 模板只拦 192.168 / 10.x 两段；本技能语料
# ---- （SKILL.md / references / cases 脚本）没有任何合法的网络端点出现理由
# ---- （既无本地回派示例也无服务地址），因此四段私网地址（含回环 127.x）
# ---- 一律全拦——回环在本语料中同样是泄漏信号而非文档惯用法。
# ---- 凭据形态要求「赋值符后跟长串」，避免误伤正文中「token（非 HWCAP
# ---- 名）」这类普通名词提及；家目录路径覆盖 Linux /home、macOS /Users
# ---- 与 Windows 反斜杠 / 正斜杠两种形态。模式均按「前缀 + 紧随的用户名
# ---- 段」书写，检查器源码中的模式文本自身不会命中（前缀后是正则元字符
# ---- 而非用户名字符）。
SENSITIVE = [
    (re.compile(r"\b192\.168\.\d+\.\d+\b"), "私网 IP"),
    (re.compile(r"\b10\.\d+\.\d+\.\d+\b"), "私网 IP"),
    (re.compile(r"\b172\.(1[6-9]|2\d|3[01])\.\d+\.\d+\b"), "私网 IP"),
    (re.compile(r"\b127\.\d+\.\d+\.\d+\b"), "回环 IP"),
    (re.compile(r"(?i)(password|passwd|secret|token|api[_-]?key)\s*[=:]\s*['\"]?[A-Za-z0-9_\-./+]{16,}"), "凭据形态"),
    (re.compile(r"/home/[a-z][a-z0-9_-]*/"), "个人家目录路径 (Linux)"),
    (re.compile(r"(?i)/users/[a-z][a-z0-9_.-]*/"), "个人家目录路径 (macOS)"),
    (re.compile(r"[Cc]:\\Users\\[a-z][a-z0-9_.-]*\\"), "个人家目录路径 (Windows)"),
    (re.compile(r"(?i)c:/users/[a-z][a-z0-9_.-]*/"), "个人家目录路径 (Windows 正斜杠)"),
]


def _extract_description(fm):
    """从 frontmatter 文本中提取 description 折叠块并拼接。

    形态为 `description: >` 折叠块：去掉 > 标记行，续行去缩进后按序拼接
    （近似 YAML 折叠语义）返回拼接串；无法提取时返回 None。
    """
    m = re.search(r"^description:\s*(.+?)(?=\n\w+:|\Z)", fm, re.MULTILINE | re.DOTALL)
    if not m:
        return None
    lines = [ln.strip() for ln in m.group(1).splitlines() if ln.strip()]
    if lines and lines[0] == ">":
        lines = lines[1:]
    return "".join(lines) if lines else None


def check_frontmatter(text, dir_name):
    """frontmatter 检查：name 与目录一致、description 存在且不超上限。"""
    problems = []
    fm_match = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
    if not fm_match:
        return ["SKILL.md 没有 frontmatter 块"]
    fm = fm_match.group(1)
    name_match = re.search(r"^name:\s*(\S+)", fm, re.MULTILINE)
    if not name_match:
        problems.append("frontmatter: 缺 name 字段")
    elif name_match.group(1) != dir_name:
        problems.append(f"frontmatter: name {name_match.group(1)!r} != 目录名 {dir_name!r}")
    desc = _extract_description(fm)
    if not desc:
        problems.append("frontmatter: description 缺失或为空")
    elif len(desc) > MAX_DESCRIPTION:
        problems.append(f"frontmatter: description 拼接后 {len(desc)} 字符，超出 {MAX_DESCRIPTION} 上限")
    return problems


def corpus_of(text, refs_dir):
    """语料 = SKILL.md 全文 + references/*.md 全文（按文件名排序）。"""
    parts = [text]
    for p in sorted(refs_dir.glob("*.md")):
        parts.append(p.read_text(encoding="utf-8"))
    return "\n".join(parts)


def check_anchors(corpus, anchors):
    """锚点字节探针：每条必须整体出现在语料中。"""
    return [f"方法论锚点缺失: {a!r}" for a in anchors if a not in corpus]


def check_forbidden(corpus, forbidden):
    """禁止反形态扫描：任一命中即记 finding。

    条目两种形态：纯子串（内部代号）或已编译正则（多拼写族，家族先例
    go-protobuf-fixed-slice-bulk-copy）；正则条目以 search 首个命中为准。
    """
    findings = []
    for pattern, kind in forbidden:
        if isinstance(pattern, re.Pattern):
            m = pattern.search(corpus)
            if m:
                findings.append(f"禁止反形态（{kind}）: {m.group(0)!r}")
        elif pattern in corpus:
            findings.append(f"禁止反形态（{kind}）: {pattern!r}")
    return findings


def check_links(text, skill_dir):
    """链接与相对路径引用核对。

    - SKILL.md 的 markdown 链接 [x](y)：相对路径目标必须在磁盘上存在
      （http(s) 外链与纯锚点不查）；
    - references/flag-matrix.md 必须被引用（深度参考契约）；
    - 相对路径引用到的文件必须在：cases/skill-integrity/ 用例三件与
      evals/ 两 JSON（SKILL.md 参考资料节引用了这些路径）。
    返回 (problems, checked)。
    """
    problems = []
    checked = 0
    targets = []
    for target in re.findall(r"\]\(([^)]+)\)", text):
        if target.startswith(("http://", "https://", "#", "mailto:")):
            continue
        path = target.split("#", 1)[0]
        if not path:
            continue
        checked += 1
        targets.append(path)
        if not (skill_dir / path).is_file():
            problems.append(f"断裂的引用链接: {target}")
    if "references/flag-matrix.md" not in targets:
        problems.append("SKILL.md 未引用 references/flag-matrix.md")
    for needed in ("case.yaml", "run.sh", "checks.py"):
        if not (skill_dir / "cases" / "skill-integrity" / needed).is_file():
            problems.append(f"用例文件缺失: cases/skill-integrity/{needed}")
    for needed in ("evals.json", "eval_queries.json"):
        if not (skill_dir / "evals" / needed).is_file():
            problems.append(f"评估文件缺失: evals/{needed}")
    return problems, checked


def _section_lines(text, title):
    """取「## <title>」小节正文行（到下一个以 # 开头的行为止）。"""
    lines = text.split("\n")
    start = None
    for i, ln in enumerate(lines):
        if ln.startswith("## ") and ln[3:].strip() == title:
            start = i + 1
            break
    if start is None:
        return None
    out = []
    for ln in lines[start:]:
        if ln.startswith("#"):
            break
        out.append(ln)
    return out


def _table_rows(lines):
    """抽出 markdown 表格行，返回每行去壳后的单元格列表。"""
    rows = []
    for ln in lines:
        s = ln.strip()
        if s.startswith("|"):
            rows.append([c.strip() for c in s.strip("|").split("|")])
    return rows


def _cell_matches(cell, expected):
    """按期望值类型判定单元格与基准是否一致。

    bool 期望：单元格去反引号/引号后须恰为 true/false（bool 判在前，
    因为 Python 里 bool 是 int 的子类）；int 期望：取单元格内首个整数
    （兼容「256（注记）」「3（继承 release）」带括号注记形态）；str 期望：
    单元格去引号后须恰为该字符串（如 panic 列的 "unwind"）。
    """
    if isinstance(expected, bool):
        return cell.strip().strip('`"') == ("true" if expected else "false")
    if isinstance(expected, int):
        m = re.search(r"\d+", cell)
        return m is not None and int(m.group(0)) == expected
    return cell.strip().strip('`"') == expected


def check_numeric(skill_text, ref_text):
    """复算 flag-matrix.md 两张表并交叉核对 SKILL.md 决策表行。

    - 行长门（R15）：两文件逐行限长 MAX_LINE，超限直接判 fail、不做解析
      （不崩溃）；
    - profile 总表：6 个基准字段（opt-level / lto / codegen-units / panic /
      overflow-checks / debug-assertions）的 dev/release/bench 三列逐一对照；
    - 鲲鹏决策表：0xd01 行决策列落 tsv110、0xd03/0xd06 行决策列落 native
      （单元格级比对，行级子串会被依据列同名字样自证）；
    - SKILL.md 交叉核对：0xd01 与 tsv110 同现于表格行、0xd03/0xd06 与
      native 同现，且凡提及这些 Part ID 的表格行必须落在对应决策值上。
    返回 (problems, details)。
    """
    problems = []
    details = {"profile_fields": 0, "profile_rows": 0, "decision_rows": 0,
               "skill_table_rows": 0}

    # R15 行长门：先于一切解析
    for name, text in (("SKILL.md", skill_text), ("references/flag-matrix.md", ref_text)):
        for ln in text.split("\n"):
            if len(ln) > MAX_LINE:
                problems.append(f"numeric: {name} 存在超长行（{len(ln)} > {MAX_LINE} 字符），拒绝解析")
    if problems:
        return problems, details

    # 1) cargo profile 默认值总表
    sec = _section_lines(ref_text, "cargo profile 默认值总表")
    if sec is None:
        problems.append("numeric: flag-matrix.md 缺「## cargo profile 默认值总表」小节")
    else:
        rows = _table_rows(sec)
        details["profile_rows"] = len(rows)
        by_field = {}
        for cells in rows:
            if cells and cells[0] and cells[0] != "字段" and not set(cells[0]) <= set("-"):
                by_field[cells[0]] = cells
        details["profile_fields"] = len(PROFILE_BASELINE)
        for field, expect in PROFILE_BASELINE.items():
            if field not in by_field:
                problems.append(f"numeric: profile 总表缺「{field}」行")
                continue
            cells = by_field[field]
            if len(cells) < 4:
                problems.append(f"numeric: profile 总表「{field}」行列数不足: {cells}")
                continue
            for col, prof in ((1, "dev"), (2, "release"), (3, "bench")):
                if not _cell_matches(cells[col], expect[prof]):
                    problems.append(
                        f"numeric: profile 总表 {field} 的 {prof} 列应为 "
                        f"{expect[prof]!r}，实得 {cells[col]!r}")

    # 2) 鲲鹏 Part ID → target-cpu 决策表（单元格级：只认决策列的
    #    target-cpu 值。行级子串会被依据列的同名字样自证——0xd01 行的
    #    依据列本身含 tsv110，决策列改坏时行级检查仍命中依据列而放行）
    sec2 = _section_lines(ref_text, "鲲鹏 Part ID → target-cpu 决策表")
    if sec2 is None:
        problems.append("numeric: flag-matrix.md 缺「## 鲲鹏 Part ID → target-cpu 决策表」小节")
    else:
        drows = _table_rows(sec2)
        details["decision_rows"] = len(drows)
        for part, needle in DECISION_BASELINE:
            prows = [cells for cells in drows if cells and cells[0] == part]
            if not prows:
                problems.append(f"numeric: 鲲鹏决策表缺「{part}」行")
                continue
            for cells in prows:
                if len(cells) < 3:
                    problems.append(f"numeric: 鲲鹏决策表「{part}」行列数不足: {cells}")
                    continue
                if f"target-cpu={needle}" not in cells[2]:
                    problems.append(
                        f"numeric: 鲲鹏决策表「{part}」行决策列应为 "
                        f"target-cpu={needle}，实得 {cells[2]!r}")

    # 3) SKILL.md 决策表行交叉核对
    table_lines = [ln for ln in skill_text.split("\n") if ln.strip().startswith("|")]
    details["skill_table_rows"] = len(table_lines)
    if not any("0xd01" in ln and "tsv110" in ln for ln in table_lines):
        problems.append("numeric: SKILL.md 表格行未同现 0xd01 与 tsv110")
    if not any(("0xd03" in ln or "0xd06" in ln) and "native" in ln for ln in table_lines):
        problems.append("numeric: SKILL.md 表格行未同现 0xd03/0xd06 与 native")
    for ln in table_lines:
        if "0xd01" in ln and "tsv110" not in ln:
            problems.append("numeric: SKILL.md 表格行提及 0xd01 但未落在 tsv110")
        if ("0xd03" in ln or "0xd06" in ln) and "native" not in ln:
            problems.append("numeric: SKILL.md 表格行提及 0xd03/0xd06 但未落在 native")

    return problems, details


def case_files(cases_root):
    """cases/ 下的用例脚本（case.yaml、run.sh、*.py 等）——最可能内嵌
    IP/账号/端点的文件，因此纳入敏感扫描面（含本检查器自身）。"""
    suffixes = {".yaml", ".yml", ".sh", ".py"}
    return sorted(p for p in cases_root.rglob("*")
                  if p.is_file() and p.suffix in suffixes)


def scan_sensitive_body(rel_name, body):
    """对一段文本跑敏感模式扫描，返回 finding 列表（相对路径署名）。"""
    findings = []
    for pattern, kind in SENSITIVE:
        for m in pattern.finditer(body):
            findings.append(f"{rel_name}: {kind}: {m.group(0)!r}")
    return findings


def check_sensitive(paths, skill_dir):
    """敏感内容看护：逐文件读入并扫描（署名用相对技能根的路径）。"""
    findings = []
    for src in paths:
        body = src.read_text(encoding="utf-8")
        rel = src.relative_to(skill_dir).as_posix()
        findings += scan_sensitive_body(rel, body)
    return findings


def _mutate_table_row(text, row_prefix, old, new):
    """在以 row_prefix 开头的第一条表格行内做首次子串替换。

    返回 (新文本, 是否命中)——样本行漂移时返回未命中，负向自检据此判
    漏检而不是静默跳过。
    """
    lines = text.split("\n")
    for i, ln in enumerate(lines):
        s = ln.strip()
        if s.startswith("|") and s.startswith(row_prefix):
            if old not in ln:
                return text, False
            lines[i] = ln.replace(old, new, 1)
            return "\n".join(lines), True
    return text, False


def run_negative_selftest():
    """六项负向自检：变异必须全部被捕获，漏检即检查空洞。

    N1 frontmatter 改名（rust-compiler-tuning → rust-compiler-tune）
    N2 锚点删除（把 strip=debuginfo 从语料副本中移除）
    N3 forbidden 注入（hip09 正典 + lto 三种拼写变体，全部须被捕获）
    N4 表格单元格变异 ×3（profile 总表 release opt-level 3→2；鲲鹏决策表
       0xd06 行 native→tsv110、0xd01 行 tsv110→native 对称方向）——
       三种各测一次，均须被捕获
    N5 链接断裂（flag-matrix.md 链接改指不存在路径）
    N6 敏感串注入（私网 IP 字面量——拼装构造，避免检查器源码自触发）
    返回 (items, caught, total)。
    """
    good_text = SKILL_MD.read_text(encoding="utf-8")
    good_ref = FLAG_MATRIX.read_text(encoding="utf-8")
    corpus = corpus_of(good_text, REFS_DIR)
    items = []

    # N1：frontmatter 改名
    mutated = re.sub(r"^name: rust-compiler-tuning$", "name: rust-compiler-tune",
                     good_text, count=1, flags=re.MULTILINE)
    ok = ("name: rust-compiler-tune" in mutated
          and bool(check_frontmatter(mutated, SKILL_DIR.name)))
    items.append({"name": "N1 frontmatter 改名", "caught": ok})

    # N2：删一条锚点（strip=debuginfo）
    if "strip=debuginfo" in corpus:
        ok = bool(check_anchors(corpus.replace("strip=debuginfo", "strip=已移除"), ANCHORS))
    else:
        ok = False
    items.append({"name": "N2 锚点删除（strip=debuginfo）", "caught": ok})

    # N3：注入 forbidden 形态——hip 正典形态 + lto 三种等价拼写变体
    #（单引号 / 非首位 / config.toml 数组拆元素），全部必须被捕获
    injected = corpus + '\nRUSTFLAGS="-C target-cpu=hip09" cargo build --release\n'
    n3_lto_variants = [
        "RUSTFLAGS='-C lto=thin' cargo build --release",
        'RUSTFLAGS="--edition 2021 -C lto=thin" cargo build --release',
        '[build]\nrustflags = ["-C", "lto=thin"]',
    ]
    n3_misses = [v for v in n3_lto_variants
                 if not check_forbidden(corpus + "\n" + v + "\n", FORBIDDEN)]
    ok = bool(check_forbidden(injected, FORBIDDEN)) and not n3_misses
    items.append({"name": "N3 forbidden 注入（hip09 + lto 三变体）",
                  "caught": ok, "lto_variant_misses": len(n3_misses)})

    # N4：表格单元格变异（三种各测一次；0xd01 与 0xd06 互为对称方向）
    mut_details = {}
    m1, hit1 = _mutate_table_row(good_ref, "| opt-level", "| 3 |", "| 2 |")
    ok1 = hit1 and bool(check_numeric(good_text, m1)[0])
    mut_details["profile 总表 release opt-level 3→2"] = ok1
    m2, hit2 = _mutate_table_row(good_ref, "| 0xd06", "native", "tsv110")
    ok2 = hit2 and bool(check_numeric(good_text, m2)[0])
    mut_details["鲲鹏决策表 0xd06 行 native→tsv110"] = ok2
    m3, hit3 = _mutate_table_row(good_ref, "| 0xd01", "target-cpu=tsv110", "target-cpu=native")
    ok3 = hit3 and bool(check_numeric(good_text, m3)[0])
    mut_details["鲲鹏决策表 0xd01 行 tsv110→native"] = ok3
    items.append({"name": "N4 表格单元格变异（三种各测一次）",
                  "caught": ok1 and ok2 and ok3, "mutations": mut_details})

    # N5：链接断裂
    bad_text = good_text.replace("](references/flag-matrix.md)",
                                 "](references/flag-matrix-missing.md)")
    ok = (bad_text != good_text) and bool(check_links(bad_text, SKILL_DIR)[0])
    items.append({"name": "N5 链接断裂（flag-matrix.md → 不存在路径）", "caught": ok})

    # N6：敏感串注入（私网 IP 字面量拼装构造，避免检查器源码自触发）
    injected_ip = ".".join(["10", "20", "30", "40"])
    ok = bool(scan_sensitive_body("SKILL.md", good_text + "\n" + injected_ip + "\n"))
    items.append({"name": "N6 敏感串注入（私网 IP）", "caught": ok})

    caught = sum(1 for it in items if it["caught"])
    return items, caught, len(items)


def _write_result(report):
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    # 显式 newline="\n"：Windows 上文本模式默认按 os.linesep 把 \n 翻译成
    # CRLF；判定文件必须跨平台字节一致（确定性输出），这里强制纯 LF。
    with open(RESULTS, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(report, ensure_ascii=False, indent=2))


def main():
    # R15 fail-closed 第一件：先重置旧判定文件，预置结果即刻失效
    try:
        os.remove(RESULTS)
    except FileNotFoundError:
        pass
    except OSError:
        pass

    try:
        failures = []

        text = SKILL_MD.read_text(encoding="utf-8")
        ref_text = FLAG_MATRIX.read_text(encoding="utf-8")

        fm_problems = check_frontmatter(text, SKILL_DIR.name)
        failures += fm_problems

        link_problems, links_checked = check_links(text, SKILL_DIR)
        failures += link_problems

        corpus = corpus_of(text, REFS_DIR)
        anchor_missing = check_anchors(corpus, ANCHORS)
        anchors_found = len(ANCHORS) - len(anchor_missing)
        failures += anchor_missing

        forbidden_findings = check_forbidden(corpus, FORBIDDEN)
        failures += forbidden_findings

        numeric_problems, numeric_details = check_numeric(text, ref_text)
        failures += numeric_problems

        sensitive_paths = [SKILL_MD, *sorted(REFS_DIR.glob("*.md")),
                           *case_files(CASES_ROOT)]
        sensitive_findings = check_sensitive(sensitive_paths, SKILL_DIR)
        if sensitive_findings:
            failures.append(f"发现敏感内容（{len(sensitive_findings)} 处）")

        neg_items, neg_caught, neg_total = run_negative_selftest()
        if neg_caught < neg_total:
            missed = [it["name"] for it in neg_items if not it["caught"]]
            failures.append(f"负向自检: {neg_caught}/{neg_total} 被捕获，漏检: {missed}")

        fm_match = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
        desc = _extract_description(fm_match.group(1)) if fm_match else None

        if not failures:
            reason = (f"正向 {6} 类检查全过，负向 {neg_total} 项全捕获"
                      if neg_total else "正向检查全过")
        else:
            reason = f"{len(failures)} 项未过: " + "; ".join(failures[:10])

        report = {
            "skill": SKILL_DIR.name,
            "success": not failures,
            "checks": {
                "frontmatter": {
                    "status": "pass" if not fm_problems else "fail",
                    "description_chars": len(desc) if desc else 0,
                    "problems": fm_problems,
                },
                "links": {
                    "status": "pass" if not link_problems else "fail",
                    "checked": links_checked,
                    "problems": link_problems,
                },
                "anchors": {
                    "status": "pass" if not anchor_missing else "fail",
                    "found": anchors_found,
                    "total": len(ANCHORS),
                    "missing": anchor_missing,
                    "list": ANCHORS,
                },
                "forbidden": {
                    "status": "pass" if not forbidden_findings else "fail",
                    "hits": len(forbidden_findings),
                    "findings": forbidden_findings,
                },
                "numeric": {
                    "status": "pass" if not numeric_problems else "fail",
                    "problems": numeric_problems,
                    **numeric_details,
                },
                "sensitive": {
                    "status": "pass" if not sensitive_findings else "fail",
                    "scanned_files": len(sensitive_paths),
                    "hits": len(sensitive_findings),
                    "findings": sensitive_findings,
                },
            },
            "negative_selftest": {
                "items": neg_items,
                "caught": neg_caught,
                "total": neg_total,
            },
            "reason": reason,
        }
        _write_result(report)

        print(json.dumps(report["checks"], ensure_ascii=False, indent=2))
        if failures:
            print(f"FAILED: {len(failures)} issue(s)", file=sys.stderr)
            for f in failures:
                print(f"  - {f}", file=sys.stderr)
            sys.exit(1)
        print("skill-integrity: all checks passed")
        sys.exit(0)
    except Exception as e:  # R15 catch-all：任何异常 fail-closed
        tb_names = [fr.name for fr in traceback.extract_tb(e.__traceback__)]
        # 异常消息可能内嵌绝对路径（如 FileNotFoundError 的文件名）——判定
        # 文件的确定性要求无绝对路径，这里统一抹除（Windows 盘符与 POSIX 根
        # 路径两种形态；相对路径与普通文本保留）。
        msg = re.sub(r"[A-Za-z]:[\\/][^'\"\r\n]*", "<路径已省略>", str(e))
        msg = re.sub(r"(?<![\w.\-])/(?:[\w.\-]+/)+[\w.\-]+", "<路径已省略>", msg)
        reason = (f"检查器异常: {type(e).__name__}: {msg}"
                  f" @ {' -> '.join(tb_names) if tb_names else '<无帧>'}")
        try:
            _write_result({
                "skill": SKILL_DIR.name,
                "success": False,
                "checks": {},
                "negative_selftest": {"items": [], "caught": 0, "total": 0},
                "reason": reason,
            })
        except Exception as write_err:
            print(f"result.json 写入失败: {write_err}", file=sys.stderr)
        print(reason, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
