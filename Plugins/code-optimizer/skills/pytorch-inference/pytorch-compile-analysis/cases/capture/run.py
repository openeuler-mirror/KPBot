"""Exercise the built-in Linear + ReLU workload with the real CPU compiler."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

case = Path(__file__).resolve().parent
results = case / "results"
results.mkdir(exist_ok=True)
receipt = results / "result.json"
receipt.unlink(missing_ok=True)
command = [sys.executable, str(case.parents[1] / "scripts/capture_compile.py")]
with TemporaryDirectory() as temp:
    capture = Path(temp) / "capture"
    subprocess.run(command + ["--output", str(capture)], check=True)
    meta = json.loads((capture / "run.json").read_text())
    events = json.loads((capture / "cpu-trace.json").read_text())["traceEvents"]
    log = (capture / "compiler.log").read_text()
    checks = {
        "input_layout": (meta["args"][0]["shape"], meta["args"][0]["stride"]) == ([4, 16], [16, 1]),
        "output_layout": (meta["output"]["shape"], meta["output"]["stride"]) == ([4, 8], [8, 1]),
        "graph_logged": bool(log.strip()) and any(
            marker in log for marker in ("__graph_code", "TRACED GRAPH", "def forward")
        ) and "relu" in log.lower(),
        "generated_code": any(
            marker in log for marker in ("__output_code", "async_compile", "cpp_fused", "def call(")
        ),
        "execution_recorded": any(event.get("ph") == "X" and event.get("dur", 0) > 0 for event in events),
    }
    invalid = Path(temp) / "invalid"
    proc = subprocess.run(command + ["--output", str(invalid), "--factory", "invalid_factory"],
                          capture_output=True, text=True)
    checks["invalid_factory_rejected"] = proc.returncode == 2 and "module:function" in proc.stderr and not invalid.exists()
    existing_proc = subprocess.run(command + ["--output", str(capture)], capture_output=True, text=True)
    checks["existing_output_rejected"] = existing_proc.returncode == 2 and "already exists" in existing_proc.stderr
checks["success"] = all(checks.values())
receipt.write_text(json.dumps(checks, indent=2) + "\n")
if not checks["success"]:
    sys.exit(str(checks))
