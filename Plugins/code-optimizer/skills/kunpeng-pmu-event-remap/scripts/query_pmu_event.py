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
import sys
from pathlib import Path

MAP_PATH = Path(__file__).resolve().parent.parent / "references" / "event-map.json"

REQUIRED_EVENT_FIELDS = ("status", "issue", "remap", "formula", "source", "verification")
VALID_STATUS = ("unreliable", "reliable")


class MapError(Exception):
    pass


def load_map(path=MAP_PATH):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        raise MapError("映射表不存在：%s" % path)
    except json.JSONDecodeError as exc:
        raise MapError("映射表 JSON 损坏：%s" % exc)
    if not isinstance(data.get("models"), list):
        raise MapError("映射表缺少 models 数组")
    return data


def find_model(data, model=None, cpu_part=None):
    for entry in data["models"]:
        if model is not None:
            if entry.get("model") == model or model in entry.get("aliases", []):
                return entry
        if cpu_part is not None and entry.get("match", {}).get("cpu_part") == cpu_part:
            return entry
    return None


def query(data, model=None, cpu_part=None, event=None):
    entry = find_model(data, model=model, cpu_part=cpu_part)
    if entry is None:
        return {"status": "unknown_model",
                "hint": "型号未收录，不编造映射；按 SKILL.md 第 4 步降级（限制声明 / SPE 独立证据 / 回填实测记录）。"}
    record = entry.get("events", {}).get(event)
    if record is None:
        return {"status": "no_mapping", "model": entry.get("model"), "event": event,
                "hint": "该事件无已收录修正记录；不等于标准事件可信，按 SKILL.md 第 4 步降级。"}
    result = {"status": "ok", "model": entry.get("model"), "event": event,
              "event_status": record.get("status")}
    if record.get("status") == "reliable":
        result["message"] = "该型号此事件标准口径可信，无需修正。"
        result["source"] = record.get("source")
    else:
        result.update({
            "issue": record.get("issue"),
            "perf_event": record.get("remap", {}).get("perf_event"),
            "raw_encoding": record.get("remap", {}).get("raw_encoding"),
            "formula": record.get("formula"),
            "source": record.get("source"),
            "verification": record.get("verification"),
        })
    return result


def render_text(result):
    lines = ["status: %s" % result["status"]]
    for key in ("model", "event", "event_status", "message", "issue",
                "perf_event", "raw_encoding", "source", "verification", "hint"):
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
