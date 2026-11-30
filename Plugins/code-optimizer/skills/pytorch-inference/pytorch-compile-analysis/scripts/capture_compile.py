"""Collect compiler logs and a post-warmup CPU trace for a caller-provided workload."""
import argparse
import importlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys


def describe(value, tensor_type=None):
    if tensor_type is not None and isinstance(value, tensor_type):
        return dict(
            shape=list(value.shape),
            stride=list(value.stride()) if str(value.layout) == "torch.strided" else None,
            dtype=str(value.dtype),
            device=str(value.device),
            layout=str(value.layout),
        )
    if isinstance(value, (list, tuple)):
        return [describe(item, tensor_type) for item in value]
    if isinstance(value, dict):
        if all(isinstance(key, str) for key in value):
            return {key: describe(item, tensor_type) for key, item in value.items()}
        return [{"key": describe(key, tensor_type), "value": describe(item, tensor_type)}
                for key, item in value.items()]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return type(value).__name__


def parse_factory_result(payload):
    if not isinstance(payload, tuple) or len(payload) not in (2, 3):
        raise ValueError("factory must return (model, args, kwargs) or (model, [(args, kwargs), ...])")
    if len(payload) == 3:
        model, args, kwargs = payload
        return model, [(args, kwargs)], False
    model, sequence = payload
    calls = list(sequence)
    if not calls or not all(isinstance(item, tuple) and len(item) == 2 for item in calls):
        raise ValueError("call sequence must be a non-empty list of (args, kwargs) pairs")
    return model, calls, True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--factory", help="module:function returning (callable, args, kwargs) or (callable, [(args, kwargs), ...])")
    parser.add_argument("--backend", default="inductor")
    parser.add_argument("--output", required=True, type=Path, help="new directory")
    parser.add_argument("--warmup", type=int, default=2)
    options = parser.parse_args()
    if options.warmup < 0:
        parser.error("--warmup must be nonnegative")
    module_name = func_name = None
    if options.factory:
        module_name, sep, func_name = options.factory.partition(":")
        if not sep or not module_name or not func_name:
            parser.error("--factory must be module:function")
        sys.path.insert(0, str(Path.cwd()))
        try:
            spec = importlib.util.find_spec(module_name)
        except (ImportError, ValueError) as exc:
            parser.error(f"cannot locate factory module {module_name}: {exc}")
        if spec is None:
            parser.error(f"factory module not found: {module_name}")

    output = options.output.resolve()
    try:
        output.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        parser.error(f"--output directory already exists: {output}")

    started_run = False
    try:
        os.environ.update(
            TORCH_LOGS="graph_code,aot_graphs,output_code,graph_breaks,recompiles",
            TORCH_LOGS_OUT=str(output / "compiler.log"),
            TORCH_COMPILE_DEBUG="1",
            TORCH_COMPILE_DEBUG_DIR=str(output / "debug"),
            TORCHINDUCTOR_CACHE_DIR=str(output / "cache"),
        )
        import torch

        if module_name:
            factory_mod = importlib.import_module(module_name)
            factory_fn = getattr(factory_mod, func_name)
            model, calls, is_sequence = parse_factory_result(factory_fn())
        else:
            model = torch.nn.Sequential(torch.nn.Linear(16, 8), torch.nn.ReLU()).eval()
            calls, is_sequence = [((torch.randn(4, 16),), {})], False

        started_run = True
        first_args, first_kwargs = calls[0]
        profiled_args, profiled_kwargs = calls[-1]
        metadata = dict(
            torch_version=str(torch.__version__),
            backend=options.backend,
            warmup=options.warmup,
            sequence_mode=is_sequence,
            profiled_call_index=len(calls) - 1 if is_sequence else options.warmup + 1,
            args=describe(first_args, torch.Tensor),
            kwargs=describe(first_kwargs, torch.Tensor),
            calls=[{"args": describe(a, torch.Tensor), "kwargs": describe(kw, torch.Tensor)}
                   for a, kw in calls],
        )
        with torch.no_grad():
            compiled = torch.compile(model, backend=options.backend)
            if is_sequence:
                for args, kwargs in calls[:-1]:
                    compiled(*args, **kwargs)
            else:
                compiled(*first_args, **first_kwargs)
                for _ in range(options.warmup):
                    compiled(*first_args, **first_kwargs)
            with torch.profiler.profile(activities=[torch.profiler.ProfilerActivity.CPU], record_shapes=True) as trace:
                result = compiled(*profiled_args, **profiled_kwargs)
            metadata["output"] = describe(result, torch.Tensor)
        trace.export_chrome_trace(str(output / "cpu-trace.json"))
        (output / "operators.txt").write_text(trace.key_averages().table(sort_by="self_cpu_time_total"))
        (output / "run.json").write_text(json.dumps(metadata, indent=2))
    except Exception:
        if not started_run:
            shutil.rmtree(output, ignore_errors=True)
        raise


if __name__ == "__main__":
    main()
