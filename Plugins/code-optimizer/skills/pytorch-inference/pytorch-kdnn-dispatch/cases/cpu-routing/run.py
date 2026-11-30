"""Exercise CPU dispatch without replacing any process-wide ATen kernels."""
import json
from pathlib import Path

import torch


def main():
    counts = {"native": 0, "backend": 0}
    enabled, fail = True, False

    def native(value):
        counts["native"] += 1
        return value + 1

    def strict(value):
        if value.dtype != torch.float32:
            raise ValueError("unsupported dtype")
        counts["backend"] += 1
        if fail:
            raise RuntimeError("backend execution failed")
        return value + 1

    def route(value):
        if enabled and value.dtype == torch.float32:
            return strict(value)
        return native(value)

    library = torch.library.Library("routing_example", "DEF")
    library.define("increment(Tensor value) -> Tensor")
    library.impl("increment", native, "CompositeExplicitAutograd")
    call = torch.ops.routing_example.increment.default
    value = torch.tensor([1.])
    torch.testing.assert_close(call(value), value + 1)
    library.impl("increment", route, "CPU")
    counts["native"] = 0
    history = []
    for enabled, argument in [(True, value), (False, value), (True, value.long())]:
        torch.testing.assert_close(call(argument), argument + 1)
        history.append(counts.copy())
    fail = True
    try:
        call(value)
    except RuntimeError as error:
        propagated = "backend execution failed" in str(error)
    else:
        propagated = False
    history.append(counts.copy())
    # Verify strict entry rejects unsupported dtype directly without incrementing counters.
    fail = False
    try:
        strict(value.long())
    except ValueError as error:
        strict_rejected = "unsupported dtype" in str(error)
    else:
        strict_rejected = False
    history.append(counts.copy())
    observed = [(entry["native"], entry["backend"]) for entry in history]
    return dict(success=propagated and strict_rejected and observed == [(0, 1), (1, 1), (2, 1), (2, 2), (2, 2)],
                calls=history, backend_error_propagated=propagated, strict_unsupported_rejected=strict_rejected)


if __name__ == "__main__":
    output = Path(__file__).parent / "results/result.json"
    output.parent.mkdir(exist_ok=True)
    output.unlink(missing_ok=True)
    report = main()
    output.write_text(json.dumps(report, indent=2) + "\n")
    raise SystemExit(0 if report["success"] else 1)
