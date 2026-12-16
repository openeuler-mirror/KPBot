#!/usr/bin/env python3
"""Locate vLLM / vllm_ascend source trees WITHOUT hardcoding any path.

Everything is resolved against the *running interpreter* (the same one that
will launch vLLM) and by importing the packages, so the skill works with any
site-packages / venv / conda install layout.

Usage:
    python3 discover_paths.py [--python PY] [--json] [-v]

Key is found by importing the package (module name only, never a filesystem
path).  The engine-core file is found by scanning the vllm package for the
file that defines ``_process_engine_step`` so it survives refactors that move
the class between modules.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

DEFAULT_ENGINE_ANCHOR = "def _process_engine_step"


def _import_pkg_dir(python: str, modname: str) -> str | None:
    code = (
        "import importlib, os, sys\n"
        f"m = importlib.import_module({modname!r})\n"
        "print(os.path.dirname(os.path.abspath(m.__file__)))\n"
    )
    try:
        out = subprocess.check_output(
            [python, "-c", code], stderr=subprocess.DEVNULL, text=True
        ).strip()
    except Exception:
        return None
    return out or None


def _scan_for_anchor(root: str, anchor: str) -> list[str]:
    hits: list[str] = []
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            if not name.endswith(".py"):
                continue
            path = os.path.join(dirpath, name)
            try:
                with open(path, encoding="utf-8", errors="ignore") as fh:
                    if anchor in fh.read():
                        hits.append(path)
            except OSError:
                continue
    hits.sort()
    return hits


def _first_existing(*paths: str) -> str | None:
    for p in paths:
        if p and os.path.exists(p):
            return p
    return None


def discover(python: str, vllm_dir: str | None = None,
             vllm_ascend_dir: str | None = None, anchor: str = DEFAULT_ENGINE_ANCHOR) -> dict:
    info: dict = {"python": python}

    imported = _import_pkg_dir(python, "vllm")
    info["vllm_dir"] = vllm_dir or imported
    info["vllm_importable"] = imported is not None

    # The directory that must be on PYTHONPATH for `import vllm` to resolve to
    # this tree AND for the top-level `dr_capture_hook` module to be importable.
    if info["vllm_dir"]:
        info["pythonpath_root"] = os.path.dirname(os.path.abspath(info["vllm_dir"]))
    else:
        info["pythonpath_root"] = None

    info["engine_core_files"] = (
        _scan_for_anchor(info["vllm_dir"], anchor) if info["vllm_dir"] else []
    )

    info["vllm_ascend_dir"] = vllm_ascend_dir or _import_pkg_dir(python, "vllm_ascend")
    info["vllm_ascend_importable"] = info["vllm_ascend_dir"] is not None

    # vLLM's EngineCore lives in vllm.v1.engine.core in current releases; expose
    # it only as a convenience hint, resolved via import rather than a path.
    info["engine_core_module_file"] = _import_pkg_dir(python, "vllm.v1.engine.core")
    info["acl_site_packages"] = _guess_acl_site(python)
    return info


def _guess_acl_site(python: str) -> str | None:
    code = (
        "import importlib.util, os\n"
        "s = importlib.util.find_spec('acl')\n"
        "print(os.path.dirname(os.path.abspath(s.origin)) if s and s.origin else '')\n"
    )
    try:
        out = subprocess.check_output(
            [python, "-c", code], stderr=subprocess.DEVNULL, text=True
        ).strip()
    except Exception:
        return None
    return out or None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--python", default=sys.executable,
                    help="interpreter that imports vllm (default: current)")
    ap.add_argument("--vllm-dir", default=None,
                    help="override: explicit vllm package dir (skips import)")
    ap.add_argument("--vllm-ascend-dir", default=None,
                    help="override: explicit vllm_ascend package dir")
    ap.add_argument("--anchor", default=DEFAULT_ENGINE_ANCHOR,
                    help="source anchor used to locate the engine-core file")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    info = discover(args.python, args.vllm_dir, args.vllm_ascend_dir, args.anchor)

    if args.json:
        print(json.dumps(info, indent=2, ensure_ascii=False))
    else:
        print(f"python            : {info['python']}")
        print(f"vllm importable   : {info['vllm_importable']}")
        print(f"vllm dir          : {info['vllm_dir']}")
        print(f"PYTHONPATH root   : {info['pythonpath_root']}")
        print(f"engine-core files :")
        for f in info["engine_core_files"]:
            print(f"    - {f}")
        if not info["engine_core_files"]:
            print("    (none located; set --anchor or --vllm-dir)")
        print(f"vllm_ascend dir   : {info['vllm_ascend_dir']}")
        print(f"acl site-packages : {info['acl_site_packages']}")

    if not info["vllm_dir"]:
        print("ERROR: could not import vllm with this interpreter; "
              "pass the correct --python.", file=sys.stderr)
        return 2
    if not info["engine_core_files"]:
        print("ERROR: no engine-core file found; verify the interpreter.", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
