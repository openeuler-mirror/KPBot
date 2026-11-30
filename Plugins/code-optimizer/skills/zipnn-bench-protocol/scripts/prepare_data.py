#!/usr/bin/env python3
"""ZipNN 负载画像：dtype → 实际 Huffman 输入流 → 每流熵 → 压缩率上界。

回答两个必须在优化前回答的问题：
  1. 这份数据在 zipnn 的 dtype 分派下会被拆成几条流、每条流长什么样？
  2. 理论上能压到多少？—— 用于区分"数据本身不可压"与"代码慢"。

流构造严格复刻 C 侧实现（csrc/data_manipulation_dtype16.c / dtype32.c）：
  BF16  bits_mode=1 → reorder_all_floats_dtype16（按 4 字节字重排符号位）→ bytes_mode=10 偶/奇字节两流
  FP16  bits_mode=0 → 不重排 → 偶/奇字节两流
  FP32  bytes_mode=220 → reorder_all_floats_dtype32 → 四路字节分流
  FP8   bytes_mode=10 → 恒等（单流，无重排）

安全前置：`.pt` 是 pickle 格式，固定以 `torch.load(..., weights_only=True)` 加载
（只反序列化纯张量，拒绝任意对象）；torch < 2.6 直接报错退出（旧版默认
weights_only=False，安全性随机器上的 torch 版本漂移）。即便如此，输入 `.pt`
仍只能来自本机可信产出或已校验哈希的来源。

用法：
  python3 prepare_data.py kv_e4m3.pt                      # 画像 + 8MB 切片
  python3 prepare_data.py kv_bf16.pt --no-slice --json p.json
  python3 prepare_data.py kv.bin --dtype bf16 --slice-mb 32

产出：<stem>.bin（可选全量）、<stem>_<N>MB.bin（切片）、stdout 画像表、--json 结果。
"""
import argparse
import json
import os
import sys

try:
    import numpy as np
except ImportError:                      # pragma: no cover - 环境缺失时的友好退出
    print("[prepare_data] ERROR: 需要 numpy（pip install numpy）", file=sys.stderr)
    raise SystemExit(2)

MIN_TORCH = (2, 6)
CHUNK = 1 << 25          # 32MB：限制重排/直方图的临时副本

# dtype → (zipnn num_buf, byte_reorder, bit_reorder, element_size)
DISPATCH = {
    "float8_e4m3fn": (1, 10, 1, 1),
    "float8_e5m2": (1, 10, 1, 1),
    "bfloat16": (2, 10, 1, 2),
    "float16": (2, 10, 0, 2),
    "half": (2, 10, 0, 2),
    "float32": (4, 220, 1, 4),
    "float": (4, 220, 1, 4),
}
# 注意：不含 uint8/int8 等整型。ZipNN v0.5.4 的 compress_torch_numpy_byte
# （zipnn/zipnn.py:816-835）对非浮点 dtype 一律 raise ValueError（唯一有分支的
# uint32+numpy 自身也先 raise），整型是运行时死路径，列入分派表会误导使用者。
ALIASES = {
    "bf16": "bfloat16", "fp16": "float16", "fp32": "float32",
    "e4m3": "float8_e4m3fn", "fp8_e4m3": "float8_e4m3fn",
    "e5m2": "float8_e5m2", "fp8_e5m2": "float8_e5m2",
}
TORCH_DTYPE = {
    "bfloat16": "torch.bfloat16", "float16": "torch.float16", "half": "torch.float16",
    "float32": "torch.float32", "float": "torch.float32",
    "float8_e4m3fn": "torch.float8_e4m3fn", "float8_e5m2": "torch.float8_e5m2",
}


def die(msg, code=2):
    print(f"[prepare_data] ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


def normalize(name):
    if name is None:
        return None
    key = str(name).lower().replace("torch.", "")
    key = ALIASES.get(key, key)
    if key not in DISPATCH:
        die(f"未知/不支持的 dtype {name!r}；支持：{', '.join(sorted(DISPATCH))}")
    return key


def load_bytes(path, dtype_hint):
    """返回 (raw_bytes_view_as_uint8_numpy, dtype_str, source_kind)。

    返回值**必须是一维**：后续按 `u8[i:i+chunk_bytes]` 做逐 chunk 切片，若 u8
    保持多维，切的是第 0 维而不是扁平字节流——KV Cache 形态的多维张量
    （如 [4096,4096]）会让第一片吞下整份数据、其余全为空，而块数仍按
    size/chunk 递增，画像静默退化成单块全局统计（且 hist256 对多维输入直接
    抛 ValueError）。因此这里统一 reshape(-1) 展平。
    """
    if path.endswith(".pt"):
        import torch
        ver = tuple(int(x) for x in torch.__version__.split(".")[:2])
        if ver < MIN_TORCH:
            die(f"torch {torch.__version__} < 2.6：torch.load 默认 weights_only=False"
                "（pickle 任意对象反序列化风险）。升级 torch，或改用 .bin 输入。")
        t = torch.load(path, map_location="cpu", weights_only=True)
        if not hasattr(t, "dtype"):
            die(".pt 内容不是张量")
        dtype_str = normalize(dtype_hint) or normalize(str(t.dtype))
        if dtype_str is None:
            die(f"无法从张量 dtype {t.dtype} 推断 zipnn 分派，请显式 --dtype")
        u8 = t.contiguous().view(torch.uint8).reshape(-1).numpy()
        return u8, dtype_str, "pt"
    if not dtype_hint:
        die(".bin 输入必须显式 --dtype（无法从字节流推断）")
    dtype_str = normalize(dtype_hint)
    with open(path, "rb") as f:
        raw = f.read()
    return np.frombuffer(raw, dtype=np.uint8), dtype_str, "bin"


def entropy_from_counts(counts):
    total = float(counts.sum())
    if total <= 0:
        return 0.0
    nz = counts[counts > 0].astype(float)
    p = nz / total
    return float(-(p * np.log2(p)).sum())


def hist256(arr):
    out = np.zeros(256, dtype=np.int64)
    for i in range(0, arr.size, CHUNK):
        out += np.bincount(arr[i:i + CHUNK], minlength=256)
    return out


def reorder16(u):
    """复刻 reorder_float_bits_dtype16：按 4 字节字处理两个 16-bit 元素。"""
    sign = (u >> 8) & 0x800080
    exp = (u << 1) & 0xFF00FF00
    mant = u & 0x7F007F
    return exp | sign | mant


def reorder32(u):
    """复刻 reorder_float_bits_dtype32。"""
    sign = (u >> 8) & 0x800000
    exp = (u << 1) & 0xFF000000
    mant = u & 0x7FFFFF
    return exp | sign | mant


def split_chunk(b, num_buf, bit_reorder, elem):
    """对一个原始 chunk 复刻 zipnn 的重排 + 分流，返回每条流的字节数组。"""
    if num_buf == 1:
        return [b]
    if bit_reorder:
        trim = b.size - (b.size % 4)
        words = b[:trim].view("<u4")
        words = reorder16(words) if elem == 2 else reorder32(words)
        out = words.view(np.uint8)
        if trim < b.size:                  # 尾部不足 4 字节：不重排
            out = np.concatenate([out, b[trim:]])
    else:
        out = b
    return [out[s::num_buf] for s in range(num_buf)]


def stream_stats(u8, dtype_str, chunk_bytes, threshold, topk):
    """按 zipnn 的真实分块与分流粒度统计每条 Huffman 输入流。

    zipnn 对每个 chunk 独立建 Huffman 表，且**按 (流, 块) 粒度**决定回退：
    `compChunksType[b][current_chunk]`，判据是该流压缩后 >= 该流原始大小 ×
    compression_threshold 时保留原始字节。因此：

    * 估算必须逐 chunk（数据非平稳时逐 chunk 表优于全局表，全局熵会被实测超过）；
    * 回退判定必须逐**流**逐块，不能按整块合计——BF16 一条流接近随机、另一条
      高度可压时，合计可能通过阈值，而随机流实际会单独回退为原样存储；
    * 回退流的成本按原始大小计（不是熵估算），否则压缩率会被高估。
    """
    if u8.ndim != 1:
        raise ValueError(
            f"stream_stats 要求一维字节数组，收到 ndim={u8.ndim} shape={u8.shape}；"
            "多维输入会让 u8[i:i+chunk] 切到第 0 维而不是扁平字节流，"
            "画像会静默退化成单块全局统计。请先 reshape(-1)。")
    num_buf, _byte_reorder, bit_reorder, elem = DISPATCH[dtype_str]
    g_hists = [np.zeros(256, dtype=np.int64) for _ in range(num_buf)]
    g_sizes = [0] * num_buf
    est_per_stream = [0.0] * num_buf
    fb_per_stream = [0] * num_buf
    est_total = 0.0
    n_chunks = 0
    n_chunks_with_fallback = 0
    n_stream_blocks = 0
    for i in range(0, u8.size, chunk_bytes):
        chunk = u8[i:i + chunk_bytes]
        streams = split_chunk(chunk, num_buf, bit_reorder, elem)
        n_chunks += 1
        any_fb = False
        for s, arr in enumerate(streams):
            counts = hist256(arr)
            g_hists[s] += counts
            g_sizes[s] += arr.size
            n_stream_blocks += 1
            e = arr.size * entropy_from_counts(counts) / 8.0
            # 逐流回退判定：与 C 侧 compChunksType[b][chunk] 同粒度
            if e >= arr.size * threshold:
                fb_per_stream[s] += 1
                e = float(arr.size)      # 回退后按原始大小存储
                any_fb = True
            est_per_stream[s] += e
            est_total += e
        if any_fb:
            n_chunks_with_fallback += 1
    names = [f"byte{s}" for s in range(num_buf)] if num_buf > 1 else ["whole"]
    rows = []
    for s in range(num_buf):
        rows.append({
            "stream": names[s], "bytes": int(g_sizes[s]),
            "global_entropy_bits": round(entropy_from_counts(g_hists[s]), 4),
            "topk_coverage_pct": round(topk_coverage(g_hists[s], topk), 3),
            "distinct_symbols": int((g_hists[s] > 0).sum()),
            "chunked_est_bytes": int(est_per_stream[s]),
            "type0_fallback_blocks": fb_per_stream[s],
        })
    stats = {
        "chunks": n_chunks,
        "stream_blocks": n_stream_blocks,
        "fallback_stream_blocks": sum(fb_per_stream),
        "chunks_with_any_fallback": n_chunks_with_fallback,
    }
    return rows, est_total, stats


def topk_coverage(counts, k=16):
    total = float(counts.sum())
    if total <= 0:
        return 0.0
    top = -np.sort(-counts)[:k]
    return float(top.sum() / total * 100)


def main():
    ap = argparse.ArgumentParser(
        description="ZipNN 负载画像：实际 Huffman 输入流、每流熵与压缩率估算",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    ap.add_argument("input", help=".pt 张量或 .bin 原始字节流")
    ap.add_argument("--dtype", help="bf16/fp16/fp32/e4m3/e5m2（.bin 必填）")
    ap.add_argument("--out-dir", default=".", help="切片输出目录")
    ap.add_argument("--slice-mb", type=int, default=8, help="快速验证切片大小（MB）")
    ap.add_argument("--no-slice", action="store_true", help="不输出切片")
    ap.add_argument("--full-bin", action="store_true", help="额外输出全量 .bin")
    ap.add_argument("--top-k", type=int, default=16, help="top-k 符号覆盖率")
    ap.add_argument("--threshold", type=float, default=0.95,
                    help="zipnn compression_threshold：估算 type=0 整块回退率")
    ap.add_argument("--json", metavar="PATH", help="画像结果写入 JSON")
    args = ap.parse_args()

    if not os.path.isfile(args.input):
        die(f"输入文件不存在：{args.input}")

    u8, dtype_str, src_kind = load_bytes(args.input, args.dtype)
    num_buf, byte_reorder, bit_reorder, elem = DISPATCH[dtype_str]
    nbytes = u8.size
    chunk_cap = min(128 * 1024, 256 * 1024) if num_buf == 1 else 256 * 1024

    print("=" * 78)
    print(f"ZipNN 负载画像 | {os.path.basename(args.input)} | {nbytes / (1024 * 1024):.1f} MB")
    print(f"  dtype={dtype_str} ({TORCH_DTYPE[dtype_str]})  element={elem}B  source={src_kind}")
    print(f"  zipnn 分派：num_buf={num_buf}  byte_reorder={byte_reorder}  "
          f"bit_reorder={bit_reorder}  chunk<={chunk_cap // 1024}KB"
          + ("  (FP8：Huffman 缓冲上限收紧到 128KB)" if num_buf == 1 and elem == 1 and dtype_str.startswith("float8") else ""))
    print("=" * 78)

    rows, est_total, stats = stream_stats(
        u8, dtype_str, chunk_cap, args.threshold, args.top_k)
    print(f"  {'stream':<8}{'bytes':>13}{'global H(bit)':>15}{'top%d%%' % args.top_k:>9}"
          f"{'symbols':>9}{'chunked est B':>15}{'type=0 块':>11}")
    for r in rows:
        print(f"  {r['stream']:<8}{r['bytes']:>13,}{r['global_entropy_bits']:>15.4f}"
              f"{r['topk_coverage_pct']:>8.2f}%{r['distinct_symbols']:>9}"
              f"{r['chunked_est_bytes']:>15,}{r['type0_fallback_blocks']:>11}")

    est_ratio = nbytes / est_total if est_total > 0 else float("inf")
    global_bytes = sum(r["bytes"] * r["global_entropy_bits"] / 8.0 for r in rows)
    global_ratio = nbytes / global_bytes if global_bytes > 0 else float("inf")
    print("-" * 78)
    print(f"  逐 chunk order-0 估算压缩率 ≈ {est_ratio:.3f}x"
          f"（chunk={chunk_cap // 1024}KB，块数={stats['chunks']}，"
          f"流×块={stats['stream_blocks']}）")
    print(f"  type=0 回退：{stats['fallback_stream_blocks']}/{stats['stream_blocks']} 个"
          f"「流×块」单元（{stats['fallback_stream_blocks'] / max(stats['stream_blocks'], 1) * 100:.1f}%），"
          f"涉及 {stats['chunks_with_any_fallback']}/{stats['chunks']} 个块"
          f"（{stats['chunks_with_any_fallback'] / max(stats['chunks'], 1) * 100:.1f}%）")
    print(f"  全局 order-0 参照          ≈ {global_ratio:.3f}x（单表压全量，通常低于逐 chunk）")
    print("  判读（与 bench_zipnn.py 的实测 ratio 对照）：")
    print("    * 实测 ≈ 逐 chunk 估算 → 编码侧已接近该数据的 order-0 极限，"
          "继续优化编码无收益，杠杆在拷贝/建表/调用边界；")
    print("    * 实测明显低于估算 → 编码路径有问题（码长分配、chunk 切分、type=0 回退过多）；")
    print("    * 实测高于全局参照但接近逐 chunk 估算 → 数据非平稳，per-chunk 自适应表在起作用，"
          "不要把\"超过全局熵\"误判为实现错误；")
    print("    * 估算本身接近 1.0 → 数据接近不可压，\"提升压缩率\"要换 dtype 分组策略或换 codec，"
          "不是热路径优化；")
    print(f"    * type=0 回退按「流×块」粒度判定（C 侧 compChunksType[b][chunk]），"
          f"多流 dtype 下某一条流回退不代表整块回退；回退流的成本已按原始大小计入估算。")
    print(f"    * 回退率高 → 这些流块不走 Huffman，解压侧直接指向压缩流，"
          f"调 --threshold（当前 {args.threshold}）会同时改变压缩率与输出位流。")
    if num_buf > 1 and bit_reorder:
        print(f"  注：{dtype_str} 的流已按 C 侧 reorder_all_floats_dtype{elem * 8} 重排后统计，"
              "与 HUF 实际输入一致。")

    stem = os.path.splitext(os.path.basename(args.input))[0]
    outputs = []
    if not args.no_slice and args.slice_mb > 0:
        os.makedirs(args.out_dir, exist_ok=True)
        cut = min(nbytes, args.slice_mb * 1024 * 1024)
        cut -= cut % elem
        slice_path = os.path.join(args.out_dir, f"{stem}_{args.slice_mb}MB.bin")
        u8[:cut].tofile(slice_path)
        outputs.append(slice_path)
        print(f"  切片：{slice_path} ({cut / (1024 * 1024):.1f} MB)")
    if args.full_bin and src_kind == "pt":
        os.makedirs(args.out_dir, exist_ok=True)
        full_path = os.path.join(args.out_dir, f"{stem}.bin")
        u8.tofile(full_path)
        outputs.append(full_path)
        print(f"  全量：{full_path} ({nbytes / (1024 * 1024):.1f} MB)")

    result = {
        "input": os.path.abspath(args.input), "source_kind": src_kind,
        "dtype": dtype_str, "element_size": elem, "size_bytes": int(nbytes),
        "dispatch": {"num_buf": num_buf, "byte_reorder": byte_reorder,
                     "bit_reorder": bit_reorder, "chunk_cap_bytes": chunk_cap},
        "streams": rows,
        "threshold": args.threshold,
        "chunks": stats["chunks"],
        "stream_blocks": stats["stream_blocks"],
        "type0_fallback_stream_blocks": stats["fallback_stream_blocks"],
        "type0_fallback_chunks": stats["chunks_with_any_fallback"],
        "ratio_est_chunked": round(est_ratio, 4),
        "ratio_est_global": round(global_ratio, 4),
        "outputs": outputs,
    }
    if args.json:
        with open(args.json, "w") as f:
            json.dump(result, f, indent=2, ensure_ascii=False)
        print(f"  json：{args.json}")
    return result


if __name__ == "__main__":
    main()
