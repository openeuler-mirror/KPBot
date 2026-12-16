"""Compare a broadcast addmm against an independent scalar FP64 reference."""
import json
import math
from pathlib import Path

import torch


def compare(actual, expected):
    if actual.shape != expected.shape or actual.dtype != torch.float32:
        raise ValueError("unexpected shape or dtype")
    for row in range(expected.size(0)):
        for col in range(expected.size(1)):
            a, e = float(actual[row, col]), float(expected[row, col])
            if math.isnan(e):
                if not math.isnan(a):
                    return [row, col]
            elif math.isnan(a) or a != e:
                return [row, col]
    return None


def scalar_addmm_ref(bias, left, right, alpha, beta):
    return torch.tensor([
        [alpha * sum(float(left[row, inner]) * float(right[inner, col])
                     for inner in range(left.size(1))) + beta * float(bias[col])
         for col in range(right.size(1))] for row in range(left.size(0))
    ], dtype=torch.float64)


def main():
    left = torch.tensor([[1., -2., 3.], [-1., 2., 1.]], dtype=torch.float32)
    right = torch.tensor([[2., 1.], [3., -2.], [-1., 4.]], dtype=torch.float32)
    bias = torch.tensor([0., 4.], dtype=torch.float32)
    alpha, beta = 0.5, -2.
    expected = scalar_addmm_ref(bias, left, right, alpha, beta)
    correct = torch.addmm(bias, left, right, alpha=alpha, beta=beta)
    # bias[0] == 0.0 so [0, 0] is unaffected by wrong beta; first divergence is at [0, 1].
    wrong = torch.addmm(bias, left, right, alpha=alpha, beta=1.)
    good_coord, bad_coord = compare(correct, expected), compare(wrong, expected)

    # Non-contiguous transposed layout should match the same independent FP64 reference.
    left_noncontig = left.t().contiguous().t()
    assert not left_noncontig.is_contiguous()
    noncontig_coord = compare(torch.addmm(bias, left_noncontig, right, alpha=alpha, beta=beta), expected)

    # NaN matching policy: NaN matches NaN, while finite vs NaN is flagged.
    nan_bias = torch.tensor([0., float("nan")], dtype=torch.float32)
    nan_expected = scalar_addmm_ref(nan_bias, left, right, alpha, beta)
    nan_actual = torch.addmm(nan_bias, left, right, alpha=alpha, beta=beta)
    nan_match_coord = compare(nan_actual, nan_expected)
    nan_mismatch_coord = compare(correct, nan_expected)

    return dict(
        success=(good_coord is None and bad_coord == [0, 1] and noncontig_coord is None
                 and nan_match_coord is None and nan_mismatch_coord == [0, 1]),
        correct_first_error=good_coord,
        incorrect_beta_first_error=bad_coord,
        noncontig_first_error=noncontig_coord,
        nan_match_first_error=nan_match_coord,
        nan_mismatch_first_error=nan_mismatch_coord,
    )


if __name__ == "__main__":
    output = Path(__file__).parent / "results/result.json"
    output.parent.mkdir(exist_ok=True)
    output.unlink(missing_ok=True)
    report = main()
    output.write_text(json.dumps(report, indent=2) + "\n")
    raise SystemExit(0 if report["success"] else 1)
