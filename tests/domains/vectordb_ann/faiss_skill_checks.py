"""Shared contract checks for skills under the Faiss subdomain."""

import re
import unittest
from pathlib import Path

# The Faiss skills moved from the vectordb/faiss group to the vectordb-ann domain
# directory, where they lie flat next to the other skills of that domain; the
# Faiss sub-domain's text is a section of the domain document.
FAISS = Path(__file__).resolve().parents[3] / "skills/domains/vectordb-ann/faiss"
SKILLS = FAISS
DOMAIN = FAISS / "DOMAIN.md"

REQUIRED_SECTIONS = ("## 输入", "## 执行步骤", "## 输出", "## 约束")
SKILL_REF_RE = re.compile(r"`(faiss-[a-z0-9-]+)`")


def skill_dir(name):
    return FAISS / name


def skill_text(name):
    return (skill_dir(name) / "SKILL.md").read_text(encoding="utf-8")


def frontmatter(name):
    text = skill_text(name)
    match = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
    if not match:
        return {}
    data = {}
    for line in match.group(1).splitlines():
        key, sep, value = line.partition(":")
        if sep:
            data[key.strip()] = value.strip()
    return data


def domain_text():
    return DOMAIN.read_text(encoding="utf-8")


def faiss_text():
    """The Faiss sub-domain's part of the domain document.

    The registry the checks below are about is the Faiss sub-domain's: its member
    table and its pending list. The domain-level member table at the top lists
    every skill of the domain, pending ones included, and must not be read as
    Faiss registrations.
    """
    text = domain_text()
    start = text.find("## 子域：Faiss 性能优化")
    if start == -1:
        raise AssertionError("DOMAIN.md missing the Faiss sub-domain section")
    return text[start:]


def domain_section(title):
    # The sub-domain's sections sit one level down in the domain document, so
    # match the heading at any level and stop at the next heading of that level or above.
    text = faiss_text()
    match = re.search(rf"^(#{{2,4}}) {re.escape(title)}\s*$", text, re.MULTILINE)
    if not match:
        raise AssertionError(f"DOMAIN.md missing section: {title}")
    start = match.end()
    following = re.search(rf"^#{{1,{len(match.group(1))}}} ", text[start:], re.MULTILINE)
    end = start + following.start() if following else len(text)
    return text[start:end]


def domain_members():
    return set(re.findall(r"\| \[`(faiss-[a-z0-9-]+)`\]\(", faiss_text()))


def domain_pending_skills():
    text = faiss_text()
    marker = "#### 待并入"
    if marker not in text:
        return set()
    section = text.split(marker, 1)[1]
    end = section.find("\n###")
    if end != -1:
        section = section[:end]
    return set(SKILL_REF_RE.findall(section))


def domain_known_skills():
    return domain_members() | domain_pending_skills()


def assert_skill_contract(case: unittest.TestCase, name):
    directory = skill_dir(name)
    case.assertTrue((directory / "SKILL.md").is_file(), f"missing SKILL.md: {name}")

    meta = frontmatter(name)
    case.assertEqual(name, meta.get("name"), f"frontmatter name mismatch: {name}")
    case.assertTrue(meta.get("description"), f"empty description: {name}")

    text = skill_text(name)
    for section in REQUIRED_SECTIONS:
        case.assertIn(section, text, f"{name} missing {section}")

    known = domain_known_skills()
    for ref in sorted(set(SKILL_REF_RE.findall(text))):
        case.assertIn(ref, known, f"{name} references unregistered skill: {ref}")

    for md in sorted(skill_dir(name).rglob("*.md")):
        if "尚未并入" in md.read_text(encoding="utf-8"):
            case.assertTrue(
                domain_pending_skills(),
                f"{name}: 待并入清单为空但 {md.name} 仍残留「尚未并入」回退口径",
            )
            break

    # 域成员表由域维护者统一后置登记：已登记技能须有路由行，
    # 未登记技能必须出现在待并入清单（两种状态都可发布）。
    if name in domain_members():
        case.assertIn(
            f"`{name}`",
            domain_section("路由"),
            f"{name} has no DOMAIN routing entry",
        )
    else:
        case.assertIn(
            name,
            domain_pending_skills(),
            f"{name} neither registered in DOMAIN members nor listed in 待并入",
        )
