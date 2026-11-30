#!/usr/bin/env python3
"""Idempotently apply the two vLLM EngineCore patches + install the capture hook.

Nothing here hardcodes a vllm / vllm_ascend source path:
  * the vllm package is located by importing it with the target interpreter
    (or via an explicit --vllm-dir pointing at *your* backup tree);
  * the file to patch is found by scanning for ``def _process_engine_step``;
  * the hook is installed next to the package root so
    ``from dr_capture_hook import ...`` resolves on that interpreter's sys.path.

Patches (anchor-based, idempotent):
  A. early setup  -> after ``maybe_register_config_serialize_by_value()``
  B. roi4 window  -> before ``# Step the engine core.`` / ``self.step_fn()``

Backups: every modified file is saved once as ``<file>.dr_bak`` and restored
by ``--restore``.  Re-running is a no-op.

Examples:
    python3 deploy.py --python "$PY"            # apply
    python3 deploy.py --python "$PY" --dry-run  # show what would change
    python3 deploy.py --python "$PY" --restore  # undo everything
    python3 deploy.py --vllm-dir /my/backup/vllm # patch your own copy
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import discover_paths  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
HOOK_SRC = os.path.join(HERE, "dr_capture_hook.py")
BAK_SUFFIX = ".dr_bak"
PATCHED_SUFFIX = ".dr_patched"

MARK_A = "# --- DynamoRIO early setup"
MARK_B = "# --- DynamoRIO roi4:"

PATCH_A = r'''        # --- DynamoRIO early setup (app mode; env-gated, single-threaded) ---
        # dr_app_setup() BEFORE CANN/device init spawns threads: DR is loaded
        # but dormant (no signal handlers, no instrumentation), so device init
        # runs at native speed. dr_app_start fires later at the capture step.
        try:
            import os as _os
            if _os.environ.get("VLLM_DR_CAPTURE_AFTER", "-1") != "-1" and \
                    _os.environ.get("VLLM_DR_MODE", "") == "app":
                from dr_capture_hook import setup_engine_core
                setup_engine_core()
        except Exception:  # never break engine startup
            pass'''

PATCH_B = r'''        # --- DynamoRIO roi4: window = this entry -> NEXT entry ---
        # The capture window spans one full EngineCore busy-loop iteration:
        # step_fn() (scheduler + forward + sync) + output queue + post_step
        # + the next iteration's _process_input_queue(). Therefore finish()
        # fires HERE if the previous call opened a window (no-op otherwise),
        # then begin() counts/opens this step. Hook resolution runs BEFORE
        # the orr-x4/orr-x5 markers, so it stays outside the measured window.
        # No-op without VLLM_DR_CAPTURE_AFTER.
        global _dr4_hook
        if "_dr4_hook" not in globals():
            try:
                import os as _os
                if _os.environ.get("VLLM_DR_CAPTURE_AFTER", "-1") != "-1":
                    from dr_capture_hook import (
                        begin_step as _dr4_begin,
                        finish_step as _dr4_finish,
                    )
                    _dr4_hook = (_dr4_begin, _dr4_finish)
                else:
                    _dr4_hook = None
            except Exception:
                _dr4_hook = None
        if _dr4_hook is not None:
            _dr4_hook[1]()  # roi4: close previous window at this entry
            _dr4_hook[0]()  # roi4: open window / count this engine step

'''


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _write(path: str, text: str) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _backup_once(path: str) -> None:
    bak = path + BAK_SUFFIX
    if not os.path.exists(bak):
        shutil.copy2(path, bak)


def _insert_after(text: str, predicate, block: str, marker: str) -> tuple[str, str]:
    """Insert ``block`` after the first line matching ``predicate``."""
    if marker in text:
        return text, "already"
    lines = text.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if predicate(line):
            lines.insert(i + 1, block if block.endswith("\n") else block + "\n")
            return "".join(lines), "applied"
    return text, "anchor-missing"


def _insert_before(text: str, predicates, block: str, marker: str) -> tuple[str, str]:
    if marker in text:
        return text, "already"
    lines = text.splitlines(keepends=True)
    for pred in predicates:
        for i, line in enumerate(lines):
            if pred(line):
                lines.insert(i, block if block.endswith("\n") else block + "\n")
                return "".join(lines), "applied"
    return text, "anchor-missing"


def _apply(path: str, dry_run: bool) -> dict:
    text = _read(path)
    orig = text
    status: dict = {}

    text, status["A"] = _insert_after(
        text,
        lambda ln: ln.strip() == "maybe_register_config_serialize_by_value()",
        PATCH_A, MARK_A,
    )
    text, status["B"] = _insert_before(
        text,
        [lambda ln: ln.strip() == "# Step the engine core.",
         lambda ln: "self.step_fn()" in ln],
        PATCH_B, MARK_B,
    )

    changed = text != orig
    if changed and not dry_run:
        _backup_once(path)
        _write(path, text)
        # 记录“补丁后”快照：--restore 先比对当前文件是否仍等于它，
        # 从而区分“未被人改过（可安全回滚）”与“部署后人工改动（默认保留）”。
        shutil.copy2(path, path + PATCHED_SUFFIX)
    status["changed"] = changed
    return status


def _restore(path: str, dry_run: bool, force: bool = False) -> str:
    bak = path + BAK_SUFFIX
    patched = path + PATCHED_SUFFIX
    if not os.path.exists(bak):
        return "no-backup"
    # 有补丁后快照且当前文件已被人工改动：默认跳过，避免静默丢弃手工补丁。
    if os.path.exists(patched) and os.path.exists(path):
        if _sha256(path) != _sha256(patched) and not force:
            return "skipped-modified"
    if not dry_run:
        shutil.copy2(bak, path)
        os.remove(bak)
        if os.path.exists(patched):
            os.remove(patched)
    return "restored"


def _hook_status(pkg_root: str, hook_src: str, dry_run: bool) -> str:
    dst = os.path.join(pkg_root, "dr_capture_hook.py")
    if not os.path.exists(dst):
        if not dry_run:
            shutil.copy2(hook_src, dst)
            # 记录“本次新建”的 hook 指纹；--restore 只在内容仍一致时删除它。
            with open(dst + ".dr_created", "w", encoding="utf-8") as fh:
                fh.write(_sha256(dst))
        return "installed" if not dry_run else "would-install"
    if _read(dst) == _read(hook_src):
        return "present"
    # hook differs (e.g. older version): back up and replace
    if not dry_run:
        shutil.copy2(dst, dst + BAK_SUFFIX)
        shutil.copy2(hook_src, dst)
    return "updated"


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--vllm-dir", default=None,
                    help="explicit vllm package dir (your backup tree); skips import")
    ap.add_argument("--hook", default=HOOK_SRC, help="path to dr_capture_hook.py")
    ap.add_argument("--restore", action="store_true", help="restore from .dr_bak")
    ap.add_argument("--force", action="store_true",
                    help="with --restore: also roll back files modified by hand after deploy")
    ap.add_argument("--dry-run", action="store_true", help="report, change nothing")
    args = ap.parse_args()

    info = discover_paths.discover(args.python, vllm_dir=args.vllm_dir)
    vllm_dir = info["vllm_dir"]
    if not vllm_dir:
        print(f"ERROR: cannot import vllm with {args.python}; pass --python or "
              "--vllm-dir.", file=sys.stderr)
        return 2
    files = info["engine_core_files"]
    if not files:
        print(f"ERROR: no file under {vllm_dir} defines _process_engine_step.",
              file=sys.stderr)
        return 3
    pkg_root = info["pythonpath_root"]

    print(f"vllm dir        : {vllm_dir}")
    print(f"pythonpath root : {pkg_root}")
    print(f"engine-core file: {files}")
    if args.vllm_dir:
        print("NOTE: patching the explicit --vllm-dir tree (not the import default).")

    target = [f for f in files if "engine/core.py" in f] or files
    if len(target) > 1:
        print(f"NOTE: patching all {len(target)} engine-core files found.")
    rc = 0
    for path in target:
        if args.restore:
            st = _restore(path, args.dry_run, args.force)
            print(f"  {path}: restore={st}")
        else:
            st = _apply(path, args.dry_run)
            print(f"  {path}: A={st['A']} B={st['B']} changed={st['changed']}")
            if "anchor-missing" in (st["A"], st["B"]):
                rc = 4

    if args.restore:
        # 只撤销本次 deploy 真正做过的改动：
        #  - 覆盖过旧 hook：从 .dr_bak 恢复；
        #  - 首次部署新建 hook：内容仍与安装时一致才删除，人工改过的保留。
        dst = os.path.join(pkg_root, "dr_capture_hook.py")
        created = dst + ".dr_created"
        if os.path.exists(dst + BAK_SUFFIX):
            if not args.dry_run:
                os.replace(dst + BAK_SUFFIX, dst)
            print(f"  hook: restored from backup")
        elif os.path.exists(created):
            expected = _read(created).strip()
            if os.path.exists(dst) and _sha256(dst) == expected:
                if not args.dry_run:
                    os.remove(dst)
                    os.remove(created)
                print(f"  hook: removed (created by this deploy, unchanged)")
            else:
                print(f"  hook: left in place at {dst} (modified after install)")
        elif os.path.exists(dst):
            print(f"  hook: left in place at {dst} (no backup; remove manually if desired)")
    else:
        print(f"  hook: {_hook_status(pkg_root, args.hook, args.dry_run)} -> "
              f"{os.path.join(pkg_root, 'dr_capture_hook.py')}")

    if rc == 4:
        print("ERROR: an anchor was not found — inspect the file and patch by hand.",
              file=sys.stderr)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
