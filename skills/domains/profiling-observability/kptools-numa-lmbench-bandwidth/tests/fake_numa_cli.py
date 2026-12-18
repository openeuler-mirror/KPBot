#!/usr/bin/env python3
import importlib.util
from pathlib import Path
script = Path(__file__).resolve().parents[1] / "scripts" / "run_numa_bandwidth.py"
spec = importlib.util.spec_from_file_location("numa_bandwidth_test_cli", script)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
module.ALLOW_SYNTHETIC_SYSFS_EXECUTE = True
raise SystemExit(module.main())
