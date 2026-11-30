"""Select one of two mm nodes, then execute the rewritten graph with CPU Inductor."""
import json
from pathlib import Path

import torch
from torch._inductor.compile_fx import compile_fx


def main():
    calls = []
    graphs = []
    library = torch.library.Library("mixed_graph_example", "DEF")
    library.define("strict_mm(Tensor left, Tensor right) -> Tensor")

    def strict_mm(left, right):
        if left.shape[1] != 4:
            raise RuntimeError("unsupported contraction")
        calls.append(list(left.shape))
        return torch.mm(left, right)

    library.impl("strict_mm", strict_mm, "CPU")
    library.impl("strict_mm", lambda left, right: left.new_empty((left.shape[0], right.shape[1])), "Meta")
    strict = torch.ops.mixed_graph_example.strict_mm.default

    def backend(graph, inputs):
        for node in graph.graph.nodes:
            if node.op == "call_function" and node.target == torch.mm:
                left = node.args[0].meta["example_value"]
                if left.shape[1] == 4:
                    node.target = strict
        targets = [node.target for node in graph.graph.nodes if node.op == "call_function"]
        graphs.append({"selected": targets.count(strict), "retained": targets.count(torch.mm)})
        graph.graph.lint()
        graph.recompile()
        return compile_fx(graph, inputs)

    def model(left, first, second):
        return torch.mm(torch.mm(left, first), second)

    with torch.no_grad():
        inputs = tuple(torch.arange(rows * cols, dtype=torch.float32).reshape(rows, cols)
                       for rows, cols in [(2, 4), (4, 3), (3, 2)])
        expected = model(*inputs)
        compiled = torch.compile(model, backend=backend, dynamic=False, fullgraph=True)
        for _ in range(2):
            torch.testing.assert_close(compiled(*inputs), expected)
        # Verify Meta implementation preserves shape, dtype, device, and contiguous layout.
        meta_out = strict(torch.empty((2, 4), dtype=torch.float32, device="meta"),
                          torch.empty((4, 3), dtype=torch.float32, device="meta"))
        meta_ok = (tuple(meta_out.shape) == (2, 3) and meta_out.dtype == torch.float32
                   and meta_out.device.type == "meta" and meta_out.is_contiguous())
        # Verify strict entry rejects unsupported contraction directly.
        try:
            strict(torch.zeros((2, 3), dtype=torch.float32), torch.zeros((3, 2), dtype=torch.float32))
        except RuntimeError as error:
            strict_rejected = "unsupported contraction" in str(error)
        else:
            strict_rejected = False
    graphs_ok = len(graphs) >= 1 and all(g == {"selected": 1, "retained": 1} for g in graphs)
    return dict(success=graphs_ok and calls == [[2, 4], [2, 4]] and meta_ok and strict_rejected,
                graphs=graphs, strict_runtime_inputs=calls, meta_ok=meta_ok,
                strict_unsupported_rejected=strict_rejected)


if __name__ == "__main__":
    output = Path(__file__).parent / "results/result.json"
    output.parent.mkdir(exist_ok=True)
    output.unlink(missing_ok=True)
    report = main()
    output.write_text(json.dumps(report, indent=2) + "\n")
    raise SystemExit(0 if report["success"] else 1)
