"""Weight identity and versioning example: reuse, in-place mutation, shared-storage view, and object replacement."""
import json
from pathlib import Path
import weakref

import torch


class Linear:
    def __init__(self):
        self.weight_ref = None
        self.key = None
        self.packed = None
        self.pack_count = 0

    def __call__(self, inputs, weight):
        current_key = (weight.storage_offset(), tuple(weight.shape), tuple(weight.stride()), weight._version)
        alive = self.weight_ref() if self.weight_ref is not None else None
        if alive is not weight or self.key != current_key:
            self.packed = weight.T.contiguous()
            self.weight_ref = weakref.ref(weight)
            self.key = current_key
            self.pack_count += 1
        return inputs @ self.packed


def main():
    inputs = torch.tensor([[1., 2.]])
    weight = torch.tensor([[1., 2.], [3., 4.]])
    linear = Linear()
    counts, values = [], []
    # Step 0: initial pack; Step 1: reuse; Step 2: in-place mutation bumps _version.
    for step in range(3):
        if step == 2:
            weight[0, 0].add_(10.)
        values.append(linear(inputs, weight).tolist()[0])
        counts.append(linear.pack_count)

    # Step 3: shared-storage view with non-zero storage_offset must not reuse base packed buffer.
    base = torch.tensor([[1., 2., 0.], [3., 4., 5.], [6., 7., 8.]])
    view = base[1:, 1:]  # [[4., 5.], [7., 8.]], storage_offset != 0
    view_out = linear(inputs, view).tolist()[0]
    view_count = linear.pack_count

    # Step 4: after deleting previous tensor, a newly allocated tensor of same shape must repack.
    del weight
    replacement = torch.tensor([[2., 0.], [0., 3.]])
    repl_out = linear(inputs, replacement).tolist()[0]
    repl_count = linear.pack_count

    success = (
        counts == [1, 1, 2]
        and values == [[5., 11.], [5., 11.], [15., 11.]]
        and view_out == [14., 23.]
        and view_count == 3
        and repl_out == [2., 6.]
        and repl_count == 4
    )
    return dict(
        success=success,
        pack_counts=counts + [view_count, repl_count],
        outputs=values + [view_out, repl_out],
    )


if __name__ == "__main__":
    output = Path(__file__).parent / "results/result.json"
    output.parent.mkdir(exist_ok=True)
    output.unlink(missing_ok=True)
    report = main()
    output.write_text(json.dumps(report, indent=2) + "\n")
    raise SystemExit(0 if report["success"] else 1)
