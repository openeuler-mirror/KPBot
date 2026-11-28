#!/usr/bin/env python3
"""查询鲲鹏 PMU 事件修正映射。

输入型号（或 CPU part）与标准事件名，输出修正后的 perf 事件串、
原始编码与修正公式；无映射或未收录型号时显式返回状态，不编造映射。

退出码：
  0  ok             已收录（含 status=reliable 的可信口径）
  3  no_mapping     型号已收录，但该事件无修正记录
  4  unknown_model  型号未收录
  2  输入错误或映射表缺失/损坏
"""

import argparse
import json
import re
import sys
from pathlib import Path

MAP_PATH = Path(__file__).resolve().parent.parent / "references" / "event-map.json"

REQUIRED_EVENT_FIELDS = ("status", "issue", "remap", "formula", "verification")
VALID_STATUS = ("unreliable", "reliable")


class MapError(Exception):
    pass


def _nonempty_string(value):
    return isinstance(value, str) and bool(value.strip())


def validate_map(data):
    """在查询前验证完整映射表，损坏输入统一由调用方报告为退出码 2。"""
    if not isinstance(data, dict):
        raise MapError("映射表根节点必须是 JSON 对象")
    models = data.get("models")
    if not isinstance(models, list):
        raise MapError("映射表缺少 models 数组")
    for index, entry in enumerate(models):
        where = "models[%d]" % index
        if not isinstance(entry, dict):
            raise MapError("%s 必须是对象" % where)
        if not _nonempty_string(entry.get("model")):
            raise MapError("%s 缺少有效 model" % where)
        aliases = entry.get("aliases", [])
        if not isinstance(aliases, list) or any(not isinstance(n, str) for n in aliases):
            raise MapError("%s.aliases 必须是字符串数组" % where)
        match = entry.get("match")
        if not isinstance(match, dict) or "cpu_part" not in match:
            raise MapError("%s.match 必须包含 cpu_part" % where)
        events = entry.get("events")
        if not isinstance(events, dict):
            raise MapError("%s.events 必须是对象" % where)
        for event, record in events.items():
            loc = "%s.events[%s]" % (where, event)
            if not isinstance(record, dict):
                raise MapError("%s 必须是对象" % loc)
            for field in REQUIRED_EVENT_FIELDS:
                if field not in record:
                    raise MapError("%s 缺少字段 %s" % (loc, field))
            if record["status"] not in VALID_STATUS:
                raise MapError("%s.status 非法" % loc)
            if not isinstance(record["issue"], str):
                raise MapError("%s.issue 必须是字符串" % loc)
            if "source" in record and not isinstance(record["source"], str):
                raise MapError("%s.source 可选，但填写时必须是字符串" % loc)
            if not _nonempty_string(record["verification"]):
                raise MapError("%s.verification 不能为空" % loc)
            remap = record["remap"]
            formula = record["formula"]
            if not isinstance(remap, dict):
                raise MapError("%s.remap 必须是对象" % loc)
            if not isinstance(formula, dict):
                raise MapError("%s.formula 必须是对象" % loc)
            if any(not _nonempty_string(name) or not _nonempty_string(expr)
                   for name, expr in formula.items()):
                raise MapError("%s.formula 含空指标名或公式" % loc)
            if record["status"] == "unreliable":
                if not _nonempty_string(remap.get("perf_event")):
                    raise MapError("%s 缺少修正 perf_event" % loc)
                if not _nonempty_string(remap.get("perf_command")):
                    raise MapError("%s 缺少成组采集 perf_command" % loc)
                if not formula:
                    raise MapError("%s 缺少修正公式" % loc)
    return data


def load_map(path=MAP_PATH):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        raise MapError("映射表不存在：%s" % path)
    except json.JSONDecodeError as exc:
        raise MapError("映射表 JSON 损坏：%s" % exc)
    except (OSError, UnicodeError) as exc:
        raise MapError("映射表读取失败：%s" % exc)
    return validate_map(data)


def _normalize(text):
    """型号名规范化：小写、去除空格/连字符/下划线，用于相等匹配。"""
    return "".join(c for c in text.lower() if c not in " -_")


def _name_pattern(name):
    """允许名称内部及描述前后缀有分隔符，但型号两侧不得邻接字母或数字。"""
    parts = re.split(r"[ _-]+", name.strip())
    body = r"[ _-]*".join(re.escape(part) for part in parts)
    return re.compile(r"(?<![A-Za-z0-9])" + body + r"(?![A-Za-z0-9])", re.IGNORECASE)


def find_model(data, model=None, cpu_part=None):
    if cpu_part is not None:
        for entry in data["models"]:
            part = entry.get("match", {}).get("cpu_part")
            if part is not None and part == cpu_part:
                return entry
        return None
    if model is None:
        return None
    # 1) 精确匹配（model 或 aliases 全等）
    for entry in data["models"]:
        names = [entry.get("model", "")] + entry.get("aliases", [])
        if model in names:
            return entry
    # 2) 规范化相等（大小写/空格/连字符差异）
    query_norm = _normalize(model)
    for entry in data["models"]:
        names = [entry.get("model", "")] + entry.get("aliases", [])
        if any(query_norm == _normalize(n) for n in names if n):
            return entry
    # 3) 带完整型号边界的包含匹配：支持 lscpu 的厂商前缀与描述后缀，
    #    但 Kunpeng-920B2 / 920BX 等相邻字母数字后缀不得命中 920B。
    #    取最长命中（最具体），并列多个则 fail-closed 返回 None。
    hits = []
    for entry in data["models"]:
        names = [entry.get("model", "")] + entry.get("aliases", [])
        cand = [n for n in names
                if len(_normalize(n)) >= 4 and _name_pattern(n).search(model)]
        if cand:
            hits.append((max(len(_normalize(n)) for n in cand), entry))
    if not hits:
        return None
    longest = max(h[0] for h in hits)
    best = [e for length, e in hits if length == longest]
    return best[0] if len(best) == 1 else None


def query(data, model=None, cpu_part=None, event=None):
    entry = find_model(data, model=model, cpu_part=cpu_part)
    if entry is None:
        return {"status": "unknown_model",
                "hint": "型号未收录，不编造映射；按 SKILL.md 第 4 步降级（限制声明 / 适用口径的独立证据 / 回填实测记录）。"}
    record = entry.get("events", {}).get(event)
    if record is None:
        return {"status": "no_mapping", "model": entry.get("model"), "event": event,
                "hint": "该事件无已收录修正记录；不等于标准事件可信，按 SKILL.md 第 4 步降级。"}
    result = {"status": "ok", "model": entry.get("model"), "event": event,
              "event_status": record.get("status")}
    if record.get("status") == "reliable":
        result["message"] = "该型号此事件标准口径可信，无需修正。"
    else:
        result.update({
            "issue": record.get("issue"),
            "perf_event": record.get("remap", {}).get("perf_event"),
            "perf_command": record.get("remap", {}).get("perf_command"),
            "raw_encoding": record.get("remap", {}).get("raw_encoding"),
            "formula": record.get("formula"),
            "verification": record.get("verification"),
        })
    if record.get("source"):
        result["source"] = record["source"]
    return result


def render_text(result):
    lines = ["status: %s" % result["status"]]
    for key in ("model", "event", "event_status", "message", "issue",
                "perf_event", "perf_command", "raw_encoding", "source", "verification", "hint"):
        if key in result:
            lines.append("%s: %s" % (key, result[key]))
    if "formula" in result:
        lines.append("formula:")
        for name, expr in result["formula"].items():
            lines.append("  %s = %s" % (name, expr))
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    ident = parser.add_mutually_exclusive_group(required=True)
    ident.add_argument("--model", help="CPU 型号，与映射表 model 字段一致")
    ident.add_argument("--cpu-part", help="CPU part 编码，如 0xd01")
    parser.add_argument("--event", required=True, help="标准 perf 事件名，如 cache-misses")
    parser.add_argument("--map", dest="map_path", default=str(MAP_PATH), help="映射表路径（测试可覆盖）")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)

    try:
        data = load_map(args.map_path)
    except MapError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2

    result = query(data, model=args.model, cpu_part=args.cpu_part, event=args.event)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(render_text(result))
    return {"ok": 0, "no_mapping": 3, "unknown_model": 4}[result["status"]]


if __name__ == "__main__":
    sys.exit(main())
