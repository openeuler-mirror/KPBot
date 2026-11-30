from pathlib import Path
import runpy

package = Path(__file__).resolve().parents[1]
case = package / "cases/chrome-trace-contract/run.py"
if not case.is_file():
    case = package.parent / "kptools-agentenv-tuning" / "cases/chrome-trace-contract/run.py"
if not case.is_file():
    raise SystemExit(f"Chrome Trace contract case not found: {case}")
runpy.run_path(str(case), run_name="__main__")
