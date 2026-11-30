# -*- coding: utf-8 -*-
"""kptools-kvc-structure-analyzer 合成数据生成器（演示 / 回归测试 / 口径演示用）。

按锚例量级生成结构打点日志 prefill.log（v0 推断格式，详见 references/input-format.md）：

    4 个长度档（名义 1K/4K/16K/32K，实测 tokens 均低于名义）× R 个 rank
    传输档 key = 128 token × 87,750 B/token = 11,232,000 B（口径 A，传输栈）
    元数据档 key_bytes = 95,232 B/token（口径 B，两栈口径差 ~8.5%）
    本地分配粒度档 key_tokens=32（4:1 聚合到传输档，不是传输变体）
    每 get 最大 49 keys（众数 49 / 均值 ~34.7，锚例形态）

模式与违规注入（负样本测试）：
  --mode replication         # 每 rank 拉全量（need 相同，MLA 复制形态）——默认
  --mode sharding            # 各 rank 互补分片（Σ rank need = 实测 prompt，TP 形态）
  --break-closure 0.2        # rank 0 丢弃 20% 的 get 行 → Σnkeys 闭环失败
  --break-blocks 3           # 最后 3 条 Delaying free blocks +1 → block 对账失败
  --jitter-caliber            # LOOKUP key_bytes ±10% 抖动 → 口径 B 恒定性失败
"""
import argparse
import math
import os
import random
import sys

MIB = 1024.0 * 1024.0
MARKER_TMPL = {
    "get": "[KVC][M_STORE_GET] ts={ts:.6f} rank={rank} req={req} keys={keys} "
           "size_mb={size_mb:.2f} cost_ms={cost_ms:.3f}",
    "lookup": "[KVC][LOOKUP] ts={ts:.6f} rank={rank} req={req} key_tokens={kt} "
              "key_bytes={kb} nkeys={nkeys}",
    "need": "[KVC][NEED_TO_LOAD] ts={ts:.6f} rank={rank} req={req} tokens={tokens}",
    "gtl": "[KVC][GET_TOKEN_LEN] ts={ts:.6f} rank={rank} req={req} "
           "token_len_chunk={chunk} get_token_len={gtl}",
    "dfree": "[KVC][DELAYING_FREE] ts={ts:.6f} req={req} blocks={blocks} tokens={tokens}",
}


def parse_buckets(spec):
    """'1024:800:8,4096:3500:16' -> [(1024, 800, 8), ...]（nominal:tokens:count）"""
    out = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            nominal, tokens, count = (int(x) for x in part.split(":"))
        except ValueError:
            raise SystemExit(f"bucket 规格非法（nominal:tokens:count）: {part}")
        out.append((nominal, tokens, count))
    if not out:
        raise SystemExit("buckets 为空")
    return out


def shard_tokens(full, n_ranks):
    """把 full tokens 均分成 n_ranks 份互补 shard（Σ 精确等于 full）。"""
    base, rem = divmod(full, n_ranks)
    return [base + (1 if i < rem else 0) for i in range(n_ranks)]


def chunk_keys(keys, max_keys):
    """keys 按 max_keys 切块（锚例形态：109 → [49, 49, 11]）。"""
    out = []
    while keys > 0:
        out.append(min(keys, max_keys))
        keys -= out[-1]
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                  formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", help="输出 prefill.log 路径")
    ap.add_argument("--mode", choices=["replication", "sharding"],
                    default="replication")
    ap.add_argument("--ranks", type=int, default=32)
    ap.add_argument("--buckets", default="1024:800:8,4096:3500:16,"
                                         "16384:13946:12,32768:27871:6",
                    help="名义:实测tokens:请求数，逗号分隔")
    ap.add_argument("--block-tokens", type=int, default=128)
    ap.add_argument("--local-tokens", type=int, default=32)
    ap.add_argument("--max-keys-per-get", type=int, default=49)
    ap.add_argument("--per-tok-a", type=float, default=87750.0,
                    help="口径 A 每 token 字节（传输栈，锚例 87.75KB 十进制）")
    ap.add_argument("--per-tok-b", type=float, default=95232.0,
                    help="口径 B 每 token 字节（元数据栈）")
    ap.add_argument("--break-closure", type=float, default=0.0,
                    help="rank 0 丢弃 get 行的比例（闭环破坏注入）")
    ap.add_argument("--break-blocks", type=int, default=0,
                    help="最后 N 条 Delaying free blocks+1（block 对账破坏注入）")
    ap.add_argument("--jitter-caliber", action="store_true",
                    help="LOOKUP key_bytes ±10%% 抖动（口径 B 恒定性破坏注入）")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    # chunk_keys 以 keys>0 为循环终止条件：max-keys-per-get<=0 时剩余 key 数
    # 不减反增，列表持续扩展直至内存耗尽——进生成循环前必须校验（检视意见）
    if args.max_keys_per_get < 1:
        raise SystemExit("--max-keys-per-get 必须为正整数（>=1）：0 使 chunk_keys "
                         "死循环、负数使剩余 key 数不减反增")
    if args.block_tokens < 1 or args.local_tokens < 1:
        raise SystemExit("--block-tokens/--local-tokens 必须为正整数（>=1，除零防护）")
    if args.ranks < 1:
        raise SystemExit("--ranks 必须为正整数（>=1）")

    rng = random.Random(args.seed)
    bt = args.block_tokens
    per_key_a = args.per_tok_a * bt           # 口径 A 每 key 字节
    per_key_b = args.per_tok_b * bt           # 口径 B 每 key 字节（传输档）
    per_key_b_local = args.per_tok_b * args.local_tokens  # 口径 B 本地档

    buckets = parse_buckets(args.buckets)
    reqs = []  # (req_id, tokens)
    for nominal, tokens, count in buckets:
        for _ in range(count):
            reqs.append((len(reqs) + 1, tokens))

    lines = []
    ts = 0.001

    def emit(fmt_key, **kw):
        nonlocal ts
        kw["ts"] = ts
        ts += 0.0007
        lines.append(MARKER_TMPL[fmt_key].format(**kw))

    dfree_lines = []
    for req, full_tokens in reqs:
        # 每 rank 的 need：复制 = 各 rank 全量相同；分片 = 互补（Σ = full）
        if args.mode == "replication":
            need_by_rank = {r: full_tokens for r in range(args.ranks)}
        else:
            shards = shard_tokens(full_tokens, args.ranks)
            need_by_rank = {r: shards[r] for r in range(args.ranks)}
        for r in range(args.ranks):
            emit("need", rank=r, req=req, tokens=need_by_rank[r])
        for r in range(args.ranks):
            need = need_by_rank[r]
            keys_total = math.ceil(need / bt)
            # 传输档 lookup（口径 B）+ 本地分配粒度档
            kb_t = per_key_b
            kb_l = per_key_b_local
            if args.jitter_caliber:
                kb_t = per_key_b * rng.uniform(0.90, 1.10)
                kb_l = per_key_b_local * rng.uniform(0.90, 1.10)
            emit("lookup", rank=r, req=req, kt=bt, kb=int(round(kb_t)),
                 nkeys=keys_total)
            emit("lookup", rank=r, req=req, kt=args.local_tokens,
                 kb=int(round(kb_l)), nkeys=math.ceil(need / args.local_tokens))
            # gets（按 max-keys-per-get 切块；break-closure 只砸 rank 0）
            chunks = chunk_keys(keys_total, args.max_keys_per_get)
            for ch in chunks:
                if args.break_closure > 0 and r == 0 \
                        and rng.random() < args.break_closure:
                    continue  # 该 get 行连同 gtl 一起丢弃 → 闭环差值
                size_mb = ch * per_key_a / MIB
                cost_ms = size_mb / 13.5 * 1000.0 + 5.7
                emit("gtl", rank=r, req=req, chunk=ch * bt, gtl=ch * bt)
                emit("get", rank=r, req=req, keys=ch, size_mb=size_mb,
                     cost_ms=cost_ms)
        blocks = math.ceil(full_tokens / bt)
        dfree_lines.append(MARKER_TMPL["dfree"].format(
            ts=ts, req=req, blocks=blocks, tokens=full_tokens))
        ts += 0.0007

    # block 对账破坏注入：最后 N 条 blocks+1
    if args.break_blocks > 0:
        for i in range(1, min(args.break_blocks, len(dfree_lines)) + 1):
            parts = dfree_lines[-i].split(" blocks=")
            head, rest = parts[0], parts[1]
            blocks_val = int(rest.split(" ", 1)[0])
            dfree_lines[-i] = f"{head} blocks={blocks_val + 1} tokens={rest.split('tokens=')[1]}"

    lines.extend(dfree_lines)

    out_dir = os.path.dirname(os.path.abspath(args.out))
    os.makedirs(out_dir, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    n_gets = sum(1 for x in lines if "[KVC][M_STORE_GET]" in x)
    sum_keys = sum(int(x.split("keys=")[1].split(" ")[0]) for x in lines
                   if "[KVC][M_STORE_GET]" in x)
    print(f"mode={args.mode} ranks={args.ranks} reqs={len(reqs)} "
          f"gets={n_gets} sum_keys={sum_keys}")
    print(f"输出: {os.path.abspath(args.out)}")


if __name__ == "__main__":
    main()
