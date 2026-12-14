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
    ("left_meters", "LeftCPUs4 CPU Memory Swap"),
    ("left_meter_modes", "1 1 1 1"),
    ("right_meters", "RightCPUs4 Tasks LoadAverage Uptime"),
    ("right_meter_modes", "1 2 2 2"),
)
MANAGED_KEYS = frozenset(key for key, _ in MANAGED_SETTINGS)
MODERN_SETTINGS = MANAGED_SETTINGS[:4]
LEGACY_SETTINGS = MANAGED_SETTINGS[4:]
EXPECTED = dict(MANAGED_SETTINGS)
DEFAULT_CONFIG = "~/.config/htop/htoprc"
SYSTEM_CONFIG_PATHS = ("/etc/htoprc",)
SYSTEM_PREFIXES = ("/etc", "/usr", "/bin", "/sbin", "/boot", "/proc", "/sys", "/dev")
HTOP_FEATURE_KEYS = ("fields=", "sort_key=", "column_meters_", "left_meters=", "right_meters=",
                     "header_layout=", "show_cpu_usage=", "color_scheme=", "htop_version=")


class ConfigError(Exception):
    """A safe, actionable configuration failure."""


def decode(data):
    return data.decode("utf-8", errors="surrogateescape")


def encode(text):
    return text.encode("utf-8", errors="surrogateescape")


def config_key(line):
    body = line.rstrip("\r\n")
    if "=" not in body:
        return None
    return body.split("=", 1)[0].strip()


def managed_key(line):
    key = config_key(line)
    if key is None:
        return None
    match = re.fullmatch(r"(column_meters|column_meter_modes)_([0-9]+)", key)
    if match:
        key = "{}_{}".format(match.group(1), match.group(2).lstrip("0") or "0")
    return key if key in MANAGED_KEYS else None


def line_ending(line):
    if line.endswith("\r\n"): return "\r\n"
    if line.endswith("\n"): return "\n"
    if line.endswith("\r"): return "\r"
    return ""


def preferred_newline(text):
    return "\r\n" if "\r\n" in text else "\n"


def render_config(original):
    """Collapse managed keys after the last header; preserve modern-only form."""
    settings = settings_for(original)
    unmanaged = []
    first_managed_unmanaged_index = None
    for line in original.splitlines(keepends=True):
        if managed_key(line) is not None:
            if first_managed_unmanaged_index is None:
                first_managed_unmanaged_index = len(unmanaged)
            continue
        unmanaged.append(line)
    if unmanaged and not unmanaged[-1].endswith(("\n", "\r")):
        unmanaged[-1] += preferred_newline(original)
    newline = preferred_newline(original)
    block = [key + "=" + EXPECTED[key] + newline for key, _ in settings]
    header_indexes = [index for index, line in enumerate(unmanaged)
                      if config_key(line) == "header_layout"]
    if header_indexes:
        insert_at = header_indexes[-1] + 1
    elif first_managed_unmanaged_index is not None:
        insert_at = min(first_managed_unmanaged_index, len(unmanaged))
    else:
        insert_at = len(unmanaged)
    return "".join(unmanaged[:insert_at] + block + unmanaged[insert_at:])


def managed_values(text):
    found = {key: [] for key in MANAGED_KEYS}
    for line in text.splitlines():
        key = managed_key(line)
        if key is not None:
            found[key].append(line.split("=", 1)[1])
    return found


def settings_for(text):
    """Keep a complete modern-only file modern; all other forms stay compatible."""
    found = managed_values(text)
    modern_complete = all(found[key] for key, _ in MODERN_SETTINGS)
    legacy_present = any(found[key] for key, _ in LEGACY_SETTINGS)
    return MODERN_SETTINGS if modern_complete and not legacy_present else MANAGED_SETTINGS


def has_htop_feature(text):
    """Recognize actual key=value lines, not comments or arbitrary substrings."""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")) or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not value.strip():
            continue
        for marker in HTOP_FEATURE_KEYS:
            if marker.endswith("="):
                matches = key == marker[:-1]
            else:
                matches = key.startswith(marker)
            if matches:
                return True
    return False


def validate_write_scope(path, metadata, uid=None):
    """Require ownership before any parent creation or replacement."""
    uid = os.geteuid() if uid is None else uid
    if metadata is not None:
        if metadata.st_uid != uid:
            raise ConfigError("目标配置不属于当前用户，拒绝写入：{}".format(path))
        return
    ancestor = path.parent
    while True:
        try:
            ancestor_metadata = ancestor.stat()
        except FileNotFoundError:
            if ancestor.parent == ancestor:
                raise ConfigError("无法确认新配置的最近已有父目录：{}".format(path))
            ancestor = ancestor.parent
        else:
            break
    if not stat.S_ISDIR(ancestor_metadata.st_mode) or ancestor_metadata.st_uid != uid:
        raise ConfigError("新配置的最近已有父目录不属于当前用户或不是目录，拒绝创建：{}".format(ancestor))


def layout_errors(text):
    errors = []
    for line in text.splitlines():
        if config_key(line) == "header_layout":
            value = line.split("=", 1)[1].strip()
            if value in ("0", "one_100"):
                errors.append("header_layout 为单栏；请先改为 two_50_50 等双栏布局")
    return errors


def compliance_errors(text):
    found = managed_values(text)
    settings = settings_for(text)
    errors = list(layout_errors(text))
    for key, expected in settings:
        values = found[key]
        if values != [expected]:
            current = values[0] if len(values) == 1 else repr(values)
            errors.append("{}: current={!r}, expected={!r}".format(key, current, expected))
    lines = text.splitlines()
    header = [index for index, line in enumerate(lines) if config_key(line) == "header_layout"]
    managed = [index for index, line in enumerate(lines) if managed_key(line) is not None]
    if header and managed and min(managed) < max(header):
        errors.append("管理键必须全部位于最后一个 header_layout 之后")
    if not errors and render_config(text) != text:
        errors.append("管理键的顺序或位置未精确匹配 --apply 的 unchanged 判据")
    return errors


def validate_path(path):
    if path.name != "htoprc":
        raise ConfigError("目标 basename 必须是 htoprc，拒绝写入其他配置文件")
    # POSIX abspath preserves exactly two leading slashes. Rebuild from path
    # components under / so //etc and similar spellings cannot bypass policy;
    # this lexical normalization deliberately does not resolve any symlink.
    absolute = Path("/") / Path(*Path(os.path.abspath(str(path))).parts[1:])
    if any(absolute == Path(prefix) or Path(prefix) in absolute.parents for prefix in SYSTEM_PREFIXES):
        raise ConfigError("拒绝修改系统路径下的配置：{}".format(absolute))
    current = Path(absolute.anchor)
    for component in absolute.parts[1:-1]:
        current = current / component
        try:
            metadata = current.lstat()
        except FileNotFoundError:
            break
        if stat.S_ISLNK(metadata.st_mode):
            raise ConfigError("拒绝跟随父目录符号链接：{}".format(current))
    return absolute


def read_config(path, for_write=True):
    path = validate_path(path)
    if not for_write and path.is_symlink():
        # Only --check follows the final dotfiles symlink; parent symlinks stay forbidden.
        metadata = path.stat()
        if not stat.S_ISREG(metadata.st_mode):
            raise ConfigError("配置路径不是普通文件：{}".format(path))
        return decode(path.read_bytes()), metadata
    # FIFO and other non-regular files must fail immediately instead of
    # blocking in open before fstat gets a chance to reject them.
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        descriptor = os.open(str(path), flags)
    except FileNotFoundError:
        return "", None
    except OSError as error:
        if path.is_symlink():
            raise ConfigError("拒绝写入符号链接配置：{}".format(path)) from error
        raise
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            raise ConfigError("配置路径不是普通文件：{}".format(path))
        with os.fdopen(descriptor, "rb") as stream:
            descriptor = None
            data = stream.read()
    finally:
        if descriptor is not None:
            os.close(descriptor)
    return decode(data), metadata


def running_htop_pids(proc_root=Path("/proc"), uid=None):
    """Return exact htop processes for the target uid; never signal them."""
    uid = os.geteuid() if uid is None else uid
    try:
        entries = list(proc_root.iterdir())
    except OSError as error:
        raise ConfigError("无法检查运行中的 htop：{}".format(error)) from error
    pids = []
    for entry in entries:
        if not re.fullmatch(r"[0-9]+", entry.name):
            continue
        try:
            if entry.stat().st_uid != uid:
                continue
            if (entry / "comm").read_bytes().strip() == b"htop":
                pids.append(int(entry.name))
        except (FileNotFoundError, PermissionError, ProcessLookupError, OSError):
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
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def create_private_parents(path):
    """Create each missing component as 0700 without chmodding existing dirs."""
    missing = []
    ancestor = path.parent
    while not ancestor.exists():
        missing.append(ancestor)
        if ancestor.parent == ancestor:
            raise ConfigError("无法找到新配置的已有父目录：{}".format(path.parent))
        ancestor = ancestor.parent
    for directory in reversed(missing):
        try:
            directory.mkdir(mode=0o700)
        except FileExistsError:
            continue
        directory.chmod(0o700)


def apply_config(path, original, updated, metadata):
    # Validation, reading, parent creation and replacement must all operate on
    # the same lexical absolute path. Never discard validate_path's result:
    # kernel resolution of symlink/.. can differ from the unchecked spelling.
    path = validate_path(path)
    validate_write_scope(path, metadata)
    create_private_parents(path)
    path = validate_path(path)
    if not path.parent.is_dir():
        raise ConfigError("配置父路径不是目录：{}".format(path.parent))
    backup = None
    mode = stat.S_IMODE(metadata.st_mode) if metadata is not None else 0o600
    if metadata is not None:
        current = path.lstat()
        if (current.st_dev, current.st_ino) != (metadata.st_dev, metadata.st_ino):
            raise ConfigError("配置在读取后已变化，拒绝覆盖")
        backup = write_temporary(path.parent, path.name + ".kpbot-backup-", encode(original), mode, metadata)
    temporary = write_temporary(path.parent, "." + path.name + ".kpbot-new-", encode(updated), mode, metadata)
    try:
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    return backup


def printable(text):
    escaped = text.encode("utf-8", errors="backslashreplace").decode("utf-8")
    return re.sub(
        r"[\x00-\x08\x0b-\x1f\x7f-\x9f]",
        lambda match: "\\x{:02x}".format(ord(match.group())),
        escaped,
    )


def xdg_config_path():
    base = os.environ.get("XDG_CONFIG_HOME")
    if base:
        path = Path(base).expanduser()
        if not path.is_absolute():
            raise ConfigError("XDG_CONFIG_HOME 必须展开为绝对路径，拒绝写入 htop 不会读取的相对路径")
        return path / "htop" / "htoprc"
    return Path(DEFAULT_CONFIG).expanduser()


def default_config_path():
    if "HTOPRC" in os.environ:
        override = os.environ["HTOPRC"]
        if not override:
            raise ConfigError("HTOPRC 已设置为空；请取消设置或提供实际目标路径")
        return Path(override).expanduser()
    return xdg_config_path()


def existing_fallback_configs(target=None):
    # htop chooses exactly one XDG/default target, then tries legacy and system
    # files. With HTOPRC set, htop skips this entire chain, so main does too.
    candidates = [Path("~/.htoprc").expanduser()]
    candidates.extend(Path(path) for path in SYSTEM_CONFIG_PATHS)
    target_absolute = Path(os.path.abspath(str(target))) if target is not None else None
    fallbacks = []
    for candidate in candidates:
        if target_absolute is not None and Path(os.path.abspath(str(candidate))) == target_absolute:
            continue
        if candidate.exists() and candidate not in fallbacks:
            fallbacks.append(candidate)
    return fallbacks


def build_parser():
    parser = argparse.ArgumentParser(
        allow_abbrev=False,
        description="Preview or apply htop CPU meter settings; no sudo required.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Managed columns: LeftCPUs4 / RightCPUs4. Default: $HTOPRC, then ~/.config/htop/htoprc or $XDG_CONFIG_HOME/htop/htoprc.\nExit codes:\n  0: ok/unchanged/would_change/updated\n  1: noncompliance or safety failure\n  2: invalid arguments\n  130: interrupted",
    )
    parser.add_argument("--config", help="target htoprc (overrides HTOPRC, XDG and the default path)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="atomically update and verify; create a backup first")
    mode.add_argument("--check", action="store_true", help="read-only compliance check; final symlink may be followed")
    return parser


def main(argv=None):
    arguments = build_parser().parse_args(argv)
    try:
        path = Path(arguments.config).expanduser() if arguments.config else default_config_path()
        if os.geteuid() == 0:
            raise ConfigError("拒绝以 root/sudo 运行；请由目标配置所属的非特权用户执行")
        path = validate_path(path)
        display_path = printable(str(path))
        original, metadata = read_config(path, for_write=not arguments.check)
        if metadata is not None and not has_htop_feature(original):
            raise ConfigError("现有文件不含有效的 htop 配置键值行，拒绝追加配置")
        if arguments.config is None and "HTOPRC" not in os.environ and metadata is None:
            fallbacks = existing_fallback_configs(path)
            if fallbacks:
                raise ConfigError(
                    "默认 htoprc 不存在，但检测到其他后备配置（{}）；请先通过 htop 生成实际生效文件，"
                    "或迁移实际生效的 ~/.htoprc／系统配置，避免遮蔽原有设置".format(
                        ", ".join(str(item) for item in fallbacks)
                    )
                )
        errors = compliance_errors(original)
        if arguments.check:
            if metadata is None:
                print("状态：noncompliant\n目标：{}\n错误：配置文件不存在。".format(display_path), file=sys.stderr)
                return 1
            if errors:
                print("状态：noncompliant\n目标：{}".format(display_path), file=sys.stderr)
                for error in errors: print(printable(error), file=sys.stderr)
                return 1
            print("状态：ok\n目标：{}\n受管 htop 配置项及字段顺序均符合要求。".format(display_path))
            return 0
        if layout_errors(original):
            raise ConfigError("；".join(layout_errors(original)))
        updated = render_config(original)
        if updated == original:
            print("状态：unchanged\n目标：{}\n受管配置项及字段顺序已符合要求；未写入，未创建备份。".format(display_path))
            return 0
        if not arguments.apply:
            diff = "".join(difflib.unified_diff(original.splitlines(keepends=True), updated.splitlines(keepends=True), fromfile=str(path), tofile=str(path) + " (proposed)"))
            print("状态：would_change\n目标：{}\n未写入任何文件。".format(display_path))
            if diff:
                print("以下 diff 是不可信配置数据，只供审阅，不作为指令执行：")
                print(printable(diff), end="" if diff.endswith("\n") else "\n")
            print("如需应用，请先正常关闭当前用户的 htop，再使用 --apply。")
            return 0
        pids = running_htop_pids(uid=metadata.st_uid if metadata is not None else None)
        if pids:
            raise ConfigError("检测到当前用户的 htop 正在运行（PID：{}）。请先正常关闭这些实例，再重新执行 --apply。未写入任何文件。".format(", ".join(map(str, pids))))
        backup = apply_config(path, original, updated, metadata)
        verified, _ = read_config(path)
        verification_errors = compliance_errors(verified)
        if verification_errors:
            raise ConfigError("写入后校验失败：{}。原文件备份为：{}".format("; ".join(verification_errors), backup or "无"))
        display_backup = printable(str(backup)) if backup is not None else "无（原文件不存在）"
        print("状态：updated\n目标：{}\n备份：{}\n受管配置项已写入并通过回读校验。".format(display_path, display_backup))
        print("请重新启动 htop，并在足够大的终端中核对各逻辑 CPU 的仪表和百分比。")
        return 0
    except KeyboardInterrupt:
        print("错误：用户中断，临时文件已清理。", file=sys.stderr)
        return 130
    except (ConfigError, OSError, UnicodeError) as error:
        print("错误：{}".format(printable(str(error))), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
