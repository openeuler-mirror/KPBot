# -*- coding: utf-8 -*-
"""kvc-packet-size-analyzer 合成 chip CSV 生成器（锚例量级对齐，演示/测试用）。

默认生成一次"干净"采集（16 芯片、窗口 s1b 1811s）：
  - TX：合计 21,783,862 包 ≈ 83.2 GiB，合计均值 4,101 B（chip0 = 4,107）
  - RX：合计 18,000,000 包，均值 ≈ 2,822 B（67% 满 4,101 B 帧 + 33% 225 B 小帧）
  - PFC：RX 2,300 帧 / TX 0；错包全 0
  - 窗口外（前后段）有增量 + 大初始累计偏移 —— 防两条陷阱：
    ① 累计值直除（偏移的 octets/packets 比 ≈ 2,500 B，≠ 4,101）
    ② 窗口边界污染（窗口外增量不得进窗口差分）

负样本注入：
  --err-chip 3        chip3 的 rx_err 窗口内 +5（错包非零 → 结论降级）
  --reset-chip 5      chip5 的 rx_octets 窗口中途复位 −1,000,000（负增量 → 芯片剔除）
  --reset-regrow-chip 7  chip7 的 rx_octets 窗口中途复位 −50,000 后加速回长，
                      末行回基线之上（端点差值为正，只能靠逐行递减扫描检出）
  --no-window-markers 去掉 # WINDOW 行（→ 整文件降级窗口）
"""
import argparse
import json
import os
from datetime import datetime, timedelta

COLS = ("tx_octets", "tx_packets", "rx_octets", "rx_packets",
        "tx_err", "rx_err", "pfc_tx_frames", "pfc_rx_frames")

TX_TOTAL_PKTS = 21783862
RX_TOTAL_PKTS = 18000000
PFC_RX_TOTAL = 2300


def _distribute(total, buckets):
    q, r = divmod(total, buckets)
    return [q + (1 if i < r else 0) for i in range(buckets)]


def _preflight_outputs(out, chips):
    """检视意见：--out 指向已有采集目录时会用合成数据覆盖同名 chipN.csv 和
    summary.json——写第一份文件前检查全部输出路径，发现冲突即停止。"""
    targets = [os.path.join(out, f"chip{c}.csv") for c in range(chips)]
    targets.append(os.path.join(out, "summary.json"))
    existing = [t for t in targets if os.path.exists(t)]
    if existing:
        raise SystemExit(
            "错误：输出目录已存在同名文件（拒绝覆盖，防误毁真实采集数据）：\n  "
            + "\n  ".join(existing)
            + "\n请使用新的输出目录（--out 指向空目录）")


def generate(out, chips=16, interval=5,
             start="2026-11-27 10:00:00", win_name="s1b", win_duration=1811,
             pre_seconds=10, tail_seconds=40,
             tx_total_packets=TX_TOTAL_PKTS, chip0_tx_mean=4107.0,
             other_tx_mean=4100.6,
             rx_total_packets=RX_TOTAL_PKTS, rx_full_frac=0.67,
             rx_small=225, rx_full_frame=4101,
              pfc_rx_total=PFC_RX_TOTAL,
              err_chip=None, err_count=5, reset_chip=None,
              reset_regrow_chip=None, no_window_markers=False):
    os.makedirs(out, exist_ok=True)
    _preflight_outputs(out, chips)
    t0 = datetime.strptime(start, "%Y-%m-%d %H:%M:%S")
    win_start_t = pre_seconds
    win_end_t = pre_seconds + win_duration
    span = win_end_t + tail_seconds
    grid = list(range(0, span + 1, interval))
    win_rows = [t for t in grid if win_start_t < t <= win_end_t]
    win_idx = {t: k for k, t in enumerate(win_rows)}
    post_set = set(t for t in grid if t > win_end_t)

    tx_pkts = _distribute(tx_total_packets, chips)
    rx_pkts = _distribute(rx_total_packets, chips)
    pfc_rx = _distribute(pfc_rx_total, chips)

    win_start_str = (t0 + timedelta(seconds=win_start_t)).strftime("%F %T")
    win_end_str = (t0 + timedelta(seconds=win_end_t)).strftime("%F %T")

    tx_bytes_sum = 0
    rx_bytes_sum = 0
    for c in range(chips):
        # 大初始累计偏移：octets/packets 比 ≈ 2,500 B，专防"累计值直除"陷阱
        tx_o, tx_p = 1_500_000_000 + c * 3_000_000, 600_000 + c * 1_200
        rx_o, rx_p = 2_200_000_000 + c * 2_700_000, 900_000 + c * 1_500
        pfc_o, err_o = 500 + c * 7, 0
        mean_c = chip0_tx_mean if c == 0 else other_tx_mean
        q, r = divmod(tx_pkts[c], len(win_rows))
        qp, rp = divmod(rx_pkts[c], len(win_rows))
        qf, rf = divmod(pfc_rx[c], len(win_rows))
        regrow = (reset_regrow_chip is not None and c == reset_regrow_chip)
        regrow_started = False
        lines = [f"# roce_chip start {start} chip={c} interval={interval}"]
        if not no_window_markers:
            lines.append(f"# WINDOW {win_name} start={win_start_str} end={win_end_str}")
        lines.append("ts," + ",".join(COLS))
        for t in grid:
            if t in win_idx:  # 窗口内增量（基线行=窗口起点行，不含增量）
                k = win_idx[t]
                pk = q + (1 if k < r else 0)
                oct_ = pk * mean_c if mean_c == int(mean_c) else round(pk * mean_c)
                tx_o, tx_p = tx_o + int(oct_), tx_p + pk
                tx_bytes_sum += int(oct_)
                rpk = qp + (1 if k < rp else 0)
                full = round(rpk * rx_full_frac)
                rx_o += full * rx_full_frame + (rpk - full) * rx_small
                rx_p += rpk
                rx_bytes_sum += full * rx_full_frame + (rpk - full) * rx_small
                pfc_o += qf + (1 if k < rf else 0)
                if err_chip is not None and c == err_chip and k == len(win_rows) // 2:
                    err_o += err_count
                if reset_chip is not None and c == reset_chip and k == len(win_rows) // 2:
                    rx_o, rx_p = 0, 0  # 计数器复位：清零重累计 → 后续累计低于基线
                if regrow and k == len(win_rows) // 2:
                    # 复位后回长形态：窗口中途 −1G octets/−400k packets（远大于
                    # 每行正常增量 ~8.7M，行间呈明显递减），其后每行额外回长，
                    # 使末行回到基线之上（端点差值为正，只有逐行递减扫描能检出）
                    rx_o -= 1_000_000_000
                    rx_p -= 400_000
                    regrow_started = True
                elif regrow_started:
                    rx_o += 60000
                    rx_p += 15
            elif t in post_set:  # 窗口外增量：不得进窗口差分
                tx_o, tx_p = tx_o + 4096, tx_p + 8
                rx_o, rx_p = rx_o + 132, rx_p + 2
            ts_str = (t0 + timedelta(seconds=t)).strftime("%F %T")
            lines.append(f"{ts_str},{tx_o},{tx_p},{rx_o},{rx_p},0,{err_o},0,{pfc_o}")
        with open(os.path.join(out, f"chip{c}.csv"), "w",
                  encoding="utf-8", newline="\n") as f:
            f.write("\n".join(lines) + "\n")

    with open(os.path.join(out, "summary.json"), "w", encoding="utf-8") as f:
        json.dump({"windows": {win_name: {
            "tx_bytes": tx_bytes_sum, "rx_bytes": rx_bytes_sum,
            "duration_s": win_duration}}}, f, indent=2)
    return out


def main():
    p = argparse.ArgumentParser(description="生成 kvc-packet-size-analyzer 合成 chip CSV")
    p.add_argument("--out", required=True)
    p.add_argument("--chips", type=int, default=16)
    p.add_argument("--err-chip", type=int, default=None)
    p.add_argument("--err-count", type=int, default=5)
    p.add_argument("--reset-chip", type=int, default=None)
    p.add_argument("--reset-regrow-chip", type=int, default=None)
    p.add_argument("--no-window-markers", action="store_true")
    args = p.parse_args()
    generate(args.out, chips=args.chips, err_chip=args.err_chip,
             err_count=args.err_count, reset_chip=args.reset_chip,
             reset_regrow_chip=args.reset_regrow_chip,
             no_window_markers=args.no_window_markers)
    print(f"generated: {args.out}")


if __name__ == "__main__":
    main()
