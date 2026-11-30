"""样本外验证：用 2023-2024 定判据，在 2025-2026 检验是否真有效

判据（只用到当周及之前的数据，无未来函数）：
  pos   = 当前价在滚动 52 周高低区间的位置
  drift = 52 周中轴相对一年前中轴的变化率

规则 A（仅位置）：pos 首次跌破 0.25
规则 B（位置+箱体）：pos 首次跌破 0.25 且 |drift| < 0.25
基准：样本外所有周等权"随机买入"的同期收益，以及相对沪深300 的超额

输出 data/oos_result.json，用于淘汰无效标的
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import arb_lib as A
from pool150 import POOL150

OUT = os.path.join(A.BASE, "data", "oos_result.json")
HS300_SID = "1.000300"
OOS_START = "2025-01-01"
IS_START = "2023-01-01"
IS_END = "2024-12-31"


def weekly_map(code):
    d = A.get_kline(code, klt=102, fqt=1, beg="20170101")
    if not d:
        return None
    rows = [r for r in d["rows"] if r["close"] >= 1.0 and r["open"] >= 1.0]
    if len(rows) < 150:
        return None
    return {r["date"]: r["close"] for r in rows}, rows


def bench_map():
    d = A.get_kline_sid(HS300_SID, klt=102, beg="20170101")
    if not d:
        return {}
    return {r["date"]: r["close"] for r in d["rows"]}


def series_stats(dates, closes, bench, start, end, horizon=8, pos_thr=0.25, need_drift=False):
    """统计区间内的触发事件与未来收益"""
    events, base = [], []
    prev_in = False
    for i in range(len(dates)):
        dt = dates[i]
        if not (start <= dt <= end):
            prev_in = False
            continue
        if i < 105 or i + horizon >= len(dates):
            continue
        win = closes[i - 51:i + 1]
        lo, hi = min(win), max(win)
        if hi <= lo:
            continue
        pos = (closes[i] - lo) / (hi - lo)
        mid_now = (hi + lo) / 2
        win_prev = closes[i - 103:i - 51]
        mid_prev = (max(win_prev) + min(win_prev)) / 2
        drift = (mid_now / mid_prev - 1) if mid_prev > 0 else 0.0

        # 基准样本：该区间内所有可计算时点
        r = closes[i + horizon] / closes[i] - 1
        b = None
        if dt in bench and dates[i + horizon] in bench and bench[dt] > 0:
            b = bench[dates[i + horizon]] / bench[dt] - 1
        base.append((r, b))

        hit = pos <= pos_thr
        if need_drift and abs(drift) >= 0.25:
            hit = False
        if hit and not prev_in:
            events.append((dt, pos, drift, r, b))
        prev_in = hit

    if not events:
        return {"n": 0}
    rets = [e[3] for e in events]
    exc = [(e[3] - e[4]) for e in events if e[4] is not None]
    base_r = [x[0] for x in base]
    base_e = [(x[0] - x[1]) for x in base if x[1] is not None]
    return {
        "n": len(events),
        "avg_ret": round(A.mean(rets), 4),
        "win": round(sum(1 for x in rets if x > 0) / len(rets), 3),
        "avg_exc": round(A.mean(exc), 4) if exc else None,
        "win_exc": round(sum(1 for x in exc if x > 0) / len(exc), 3) if exc else None,
        "base_ret": round(A.mean(base_r), 4) if base_r else None,
        "base_exc": round(A.mean(base_e), 4) if base_e else None,
        "lift": round(A.mean(rets) - A.mean(base_r), 4) if base_r else None,
        "events": [{"date": e[0], "pos": round(e[1], 3), "drift": round(e[2], 3),
                    "ret": round(e[3], 4), "exc": round(e[4], 4) if e[4] is not None else None}
                   for e in events],
    }


def verdict_of(oos_b, oos_a):
    if not oos_b or oos_b.get("n", 0) == 0:
        return "无信号", "样本外未出现触发"
    n = oos_b["n"]
    if n < 2:
        return "样本不足", f"样本外仅 {n} 次触发"
    exc = oos_b.get("avg_exc")
    if exc is None:
        return "无法判定", "缺少基准"
    if exc > 0.01 and oos_b["win_exc"] >= 0.5:
        return "有效", f"超额 {exc*100:+.1f}%/8周，胜率 {oos_b['win_exc']*100:.0f}%"
    if exc > 0.01:
        return "弱有效", f"超额 {exc*100:+.1f}% 但胜率仅 {oos_b['win_exc']*100:.0f}%，靠少数大赚"
    if exc > -0.005:
        return "中性", f"超额 {exc*100:+.1f}%，与随机无差别"
    return "无效", f"超额 {exc*100:+.1f}%，跑输随机"


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    bench = bench_map()
    results, failed = [], []
    for i, (code, meta) in enumerate(POOL150.items(), 1):
        name, t, drv, note = meta
        try:
            wm = weekly_map(code)
            if not wm:
                failed.append(f"{name} 数据不足")
                continue
            cmap, rows = wm
            dates = [r["date"] for r in rows]
            closes = [r["close"] for r in rows]
            is_b = series_stats(dates, closes, bench, IS_START, IS_END, need_drift=True)
            oos_b = series_stats(dates, closes, bench, OOS_START, "2026-12-31", need_drift=True)
            oos_a = series_stats(dates, closes, bench, OOS_START, "2026-12-31", need_drift=False)
            v, why = verdict_of(oos_b, oos_a)
            results.append({
                "code": code, "name": name, "type": t, "drv": drv,
                "is_box": is_b, "oos_box": oos_b, "oos_pos_only": oos_a,
                "verdict": v, "verdict_note": why,
            })
            print(f"[{i:3d}/{len(POOL150)}] {name:8s} {t} 样本内{is_b.get('n',0):2d}次 "
                  f"样本外{oos_b.get('n',0):2d}次 超额{oos_b.get('avg_exc')} -> {v}")
        except Exception as e:
            failed.append(f"{name}({e})")
            print(f"[{i:3d}/{len(POOL150)}] {name} 失败 {e}")

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=1)

    from collections import Counter
    c = Counter(r["verdict"] for r in results)
    print("\n=== 结论分布 ===")
    for k, v in c.most_common():
        print(f"  {k}: {v}")
    print("\n=== 有效清单 ===")
    for r in results:
        if r["verdict"] in ("有效", "弱有效"):
            o = r["oos_box"]
            print(f"  {r['name']}({r['code']}) {r['type']} n={o['n']} "
                  f"超额{o['avg_exc']*100:+.1f}% 胜率{o['win_exc']*100:.0f}% {r['verdict']}")
    print("\n=== 无效/无信号 ===")
    for r in results:
        if r["verdict"] in ("无效", "无信号"):
            print(f"  {r['name']}({r['code']}) {r['type']} {r['verdict_note']}")
    print(f"\n[已保存] {OUT}")
    if failed:
        print("[失败]", failed[:10], f"共{len(failed)}")


if __name__ == "__main__":
    main()
