#!/usr/bin/env python3
"""Safely configure htop's two multi-column all-CPU meters."""

import argparse
import difflib
import os
from pathlib import Path
import re
import stat
import sys
import tempfile

MANAGED_SETTINGS = (
    ("column_meters_0", "LeftCPUs4 CPU Memory Swap"),
    ("column_meter_modes_0", "1 1 1 1"),
    ("column_meters_1", "RightCPUs4 Tasks LoadAverage Uptime"),
    ("column_meter_modes_1", "1 2 2 2"),
)
MANAGED_KEYS = frozenset(key for key, _ in MANAGED_SETTINGS)
EXPECTED = dict(MANAGED_SETTINGS)
DEFAULT_CONFIG = "~/.config/htop/htoprc"


class ConfigError(Exception):
    """A safe, actionable configuration failure."""


def decode(data):
    return data.decode("utf-8", errors="surrogateescape")


def encode(text):
    return text.encode("utf-8", errors="surrogateescape")


def managed_key(line):
    body = line.rstrip("\r\n")
    if "=" not in body:
        return None
    key = body.split("=", 1)[0]
    return key if key in MANAGED_KEYS else None


def line_ending(line):
    if line.endswith("\r\n"):
        return "\r\n"
    if line.endswith("\n"):
        return "\n"
    if line.endswith("\r"):
        return "\r"
    return ""


def preferred_newline(text):
    return "\r\n" if "\r\n" in text else "\n"


def render_config(original):
    """Change only managed keys, collapse duplicates, and append missing keys."""
    output = []
    seen = set()
    for line in original.splitlines(keepends=True):
        key = managed_key(line)
        if key is None:
            output.append(line)
            continue
        if key in seen:
            continue
        output.append(key + "=" + EXPECTED[key] + line_ending(line))
        seen.add(key)

    missing = [key for key, _ in MANAGED_SETTINGS if key not in seen]
    if missing:
        if output and not output[-1].endswith(("\n", "\r")):
            output[-1] += preferred_newline(original)
        newline = preferred_newline(original)
        for key, _ in MANAGED_SETTINGS:
            if key in missing:
                output.append(key + "=" + EXPECTED[key] + newline)
    return "".join(output)


def managed_values(text):
    found = {key: [] for key in MANAGED_KEYS}
    for line in text.splitlines():
        key = managed_key(line)
        if key is not None:
            found[key].append(line.split("=", 1)[1])
    return found


def compliance_errors(text):
    found = managed_values(text)
    errors = []
    for key, expected in MANAGED_SETTINGS:
        values = found[key]
        if values != [expected]:
            current = values[0] if len(values) == 1 else repr(values)
            errors.append("{}: current={!r}, expected={!r}".format(key, current, expected))
    return errors


def read_config(path):
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return "", None
    if stat.S_ISLNK(metadata.st_mode):
        raise ConfigError("拒绝写入符号链接配置：{}".format(path))
    if not stat.S_ISREG(metadata.st_mode):
        raise ConfigError("配置路径不是普通文件：{}".format(path))
    data = path.read_bytes()
    return decode(data), metadata


def running_htop_pids(proc_root=Path("/proc")):
    """Return same-euid htop processes; never signal or terminate them."""
    try:
        entries = list(proc_root.iterdir())
    except OSError as error:
        raise ConfigError("无法检查运行中的 htop：{}".format(error)) from error
    pids = []
    for entry in entries:
        if not re.fullmatch(r"[0-9]+", entry.name):
            continue
        try:
            if entry.stat().st_uid != os.geteuid():
                continue
            if (entry / "comm").read_text(encoding="utf-8").strip() == "htop":
                pids.append(int(entry.name))
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            continue
    return sorted(pids)


def set_owner(path, metadata):
    if metadata is not None and os.geteuid() == 0:
        os.chown(path, metadata.st_uid, metadata.st_gid)


def write_temporary(directory, prefix, data, mode, metadata=None):
    descriptor, name = tempfile.mkstemp(prefix=prefix, dir=directory)
    path = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(path, mode)
        set_owner(path, metadata)
        return path
    except Exception:
        path.unlink(missing_ok=True)
        raise


def apply_config(path, original, updated, metadata):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.parent.is_dir():
        raise ConfigError("配置父路径不是目录：{}".format(path.parent))

    backup = None
    mode = stat.S_IMODE(metadata.st_mode) if metadata is not None else 0o600
    if metadata is not None:
        backup = write_temporary(
            path.parent,
            path.name + ".kpbot-backup-",
            encode(original),
            mode,
            metadata,
        )
    temporary = write_temporary(
        path.parent,
        "." + path.name + ".kpbot-new-",
        encode(updated),
        mode,
        metadata,
    )
    try:
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return backup


def printable(text):
    return text.encode("utf-8", errors="backslashreplace").decode("utf-8")


def build_parser():
    parser = argparse.ArgumentParser(
        description="Preview or apply the four htop column meter settings; no sudo required.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Managed settings:\n"
            "  column_meters_0=LeftCPUs4 CPU Memory Swap\n"
            "  column_meter_modes_0=1 1 1 1\n"
            "  column_meters_1=RightCPUs4 Tasks LoadAverage Uptime\n"
            "  column_meter_modes_1=1 2 2 2\n\n"
            "Exit codes:\n"
            "  0: ok, unchanged, would_change, or updated\n"
            "  1: noncompliance, running htop, unsafe path, I/O, or verification failure\n"
            "  2: invalid arguments"
        ),
    )
    parser.add_argument("--config", default=DEFAULT_CONFIG, help="target htoprc (default: %(default)s)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="atomically update and verify; create a backup first")
    mode.add_argument("--check", action="store_true", help="read-only exact compliance check; noncompliance returns 1")
    return parser


def main(argv=None):
    arguments = build_parser().parse_args(argv)
    path = Path(arguments.config).expanduser()
    try:
        original, metadata = read_config(path)
        errors = compliance_errors(original)
        if arguments.check:
            if metadata is None:
                print("状态：noncompliant\n目标：{}\n错误：配置文件不存在。".format(path), file=sys.stderr)
                return 1
            if errors:
                print("状态：noncompliant\n目标：{}".format(path), file=sys.stderr)
                for error in errors:
                    print(printable(error), file=sys.stderr)
                return 1
            print("状态：ok\n目标：{}\n四个 htop 配置项均精确符合要求。".format(path))
            return 0

        updated = render_config(original)
        if updated == original:
            print("状态：unchanged\n目标：{}\n四个配置项已符合要求；未写入，未创建备份。".format(path))
            return 0

        if not arguments.apply:
            diff = "".join(difflib.unified_diff(
                original.splitlines(keepends=True),
                updated.splitlines(keepends=True),
                fromfile=str(path),
                tofile=str(path) + " (proposed)",
            ))
            print("状态：would_change\n目标：{}\n未写入任何文件。".format(path))
            if diff:
                print(printable(diff), end="" if diff.endswith("\n") else "\n")
            print("如需应用，请先正常关闭当前用户的 htop，再使用 --apply。")
            return 0

        pids = running_htop_pids()
        if pids:
            raise ConfigError(
                "检测到当前用户的 htop 正在运行（PID：{}）。htop 正常退出时会重写 htoprc；"
                "请先正常关闭这些实例，再重新执行 --apply。未写入任何文件。".format(
                    ", ".join(map(str, pids))
                )
            )
        backup = apply_config(path, original, updated, metadata)
        verified, _ = read_config(path)
        verification_errors = compliance_errors(verified)
        if verification_errors:
            raise ConfigError(
                "写入后校验失败：{}。原文件备份为：{}".format(
                    "; ".join(verification_errors), backup or "无"
                )
            )
        print("状态：updated\n目标：{}\n备份：{}\n四个配置项已写入并通过回读校验。".format(
            path, backup if backup is not None else "无（原文件不存在）"
        ))
        print("请重新启动 htop，并在足够大的终端中核对各逻辑 CPU 的仪表和百分比。")
        return 0
    except (ConfigError, OSError, UnicodeError) as error:
        print("错误：{}".format(printable(str(error))), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
