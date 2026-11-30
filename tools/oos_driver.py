"""验证"商品驱动确认"是否给位置信号带来增量

对比三组（同一批 T1/T2 标的，样本外 2025-01 起）：
  A 位置<25% 且 商品 20 周动量为正   —— 价格到低位 + 驱动已转向
  B 位置<25% 且 商品 20 周动量为负   —— 价格到低位 + 驱动仍在恶化
  C 该标的全样本随机时点            —— 基准

如果 A 显著优于 B/C，说明商品驱动层是有价值的，不是摆设。
"""
import bisect
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import arb_lib as A
from pool150 import POOL150

OUT = os.path.join(A.BASE, "data", "oos_driver.json")
HS300_SID = "1.000300"
OOS_START = "2025-01-01"
HORIZON = 8


def build_cmd(key):
    d = A.commodity_kline(key, klt=102, beg="20200101")
    if not d or len(d["rows"]) < 60:
        return None
    dates = [r["date"] for r in d["rows"]]
    closes = [r["close"] for r in d["rows"]]
    return dates, closes


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    bench = {}
    bd = A.get_kline_sid(HS300_SID, klt=102, beg="20170101")
    if bd:
        bench = {r["date"]: r["close"] for r in bd["rows"]}

    cmd_cache = {}
    groups = {"A": [], "B": [], "C": []}
    per_stock = []

    for code, meta in POOL150.items():
        name, t, drv, note = meta
        if drv in ("none", "cons", "event", "value", "dram", "panel"):
            continue
        if drv not in cmd_cache:
            cmd_cache[drv] = build_cmd(drv)
        cm = cmd_cache[drv]
        if not cm:
            continue
        cd, cc = cm

        d = A.get_kline(code, klt=102, fqt=1, beg="20170101")
        if not d:
            continue
        rows = [r for r in d["rows"] if r["close"] >= 1.0 and r["open"] >= 1.0]
        if len(rows) < 150:
            continue
        dates = [r["date"] for r in rows]
        closes = [r["close"] for r in rows]

        prev_in = False
        stock_base = []
        ev_local = []
        for i in range(len(dates)):
            dt = dates[i]
            if not (OOS_START <= dt <= "2026-12-31"):
                prev_in = False
                continue
            if i < 105 or i + HORIZON >= len(dates):
                continue
            win = closes[i - 51:i + 1]
            lo, hi = min(win), max(win)
            if hi <= lo:
                continue
            pos = (closes[i] - lo) / (hi - lo)
            r = closes[i + HORIZON] / closes[i] - 1
            b = None
            if dt in bench and dates[i + HORIZON] in bench and bench[dt] > 0:
                b = bench[dates[i + HORIZON]] / bench[dt] - 1
            stock_base.append((r, b))

            j = bisect.bisect_right(cd, dt) - 1
            mom = None
            if j >= 20 and cc[j - 20] > 0:
                mom = cc[j] / cc[j - 20] - 1

            hit = pos <= 0.25
            if hit and not prev_in and mom is not None and b is not None:
                ev_local.append(("A" if mom > 0 else "B", dt, r, b))
            prev_in = hit

        if stock_base:
            be = [(x[0] - x[1]) for x in stock_base if x[1] is not None]
            br = [x[0] for x in stock_base]
            base_ret = A.mean(br) if br else None
            base_exc = A.mean(be) if be else None
            per_stock.append({"code": code, "name": name, "drv": drv, "nA": 0, "nB": 0,
                              "base_ret": round(base_ret, 4) if base_ret is not None else None,
                              "base_exc": round(base_exc, 4) if base_exc is not None else None})
            for g, dt, r, b in ev_local:
                groups[g].append((r, b, r - b, name, dt, code, base_ret, base_exc))
                per_stock[-1]["nA" if g == "A" else "nB"] += 1

    def stat(g):
        if not g:
            return "无样本"
        rets = [x[0] for x in g]
        exc = [x[2] for x in g]
        # 事件对"同一只票自身随机时点"的差，这是干净的增量口径
        dr = [x[0] - x[6] for x in g if x[6] is not None]
        de = [x[2] - x[7] for x in g if x[7] is not None]
        return (f"n={len(g):3d}  绝对收益{A.mean(rets)*100:+.2f}%(中位{sorted(rets)[len(rets)//2]*100:+.2f}%)  "
                f"为正{sum(1 for x in rets if x>0)/len(rets)*100:.0f}%  "
                f"| 相对自身基准 {A.mean(dr)*100:+.2f}pp(中位{sorted(dr)[len(dr)//2]*100:+.2f})  "
                f"为正{sum(1 for x in dr if x>0)/len(dr)*100:.0f}%")

    all_base = [(x["base_ret"], x["base_exc"]) for x in per_stock if x["base_ret"]]
    br = [x[0] for x in all_base]
    be = [x[1] for x in all_base if x[1] is not None]

    print("=== 商品驱动确认的分组对比（样本外，8 周持有，相对自身基准）===")
    print("A 低位+驱动向上：", stat(groups["A"]))
    print("B 低位+驱动向下：", stat(groups["B"]))
    print(f"C 同批标的整体基准：{len(per_stock)} 只  收益均值{A.mean(br)*100:+.2f}%  "
          f"超额均值{A.mean(be)*100:+.2f}%")

    if groups["A"] and groups["B"]:
        da = A.mean([x[0] - x[6] for x in groups["A"] if x[6] is not None])
        db = A.mean([x[0] - x[6] for x in groups["B"] if x[6] is not None])
        print(f"\nA 相对基准 {da*100:+.2f}pp vs B 相对基准 {db*100:+.2f}pp → 净差 {(da-db)*100:+.2f}pp")

    print("\n=== A 组最差 12 条（低位+驱动向上仍大跌）===")
    for x in sorted(groups["A"], key=lambda y: y[2])[:12]:
        print(f"  {x[3]} {x[4]} 收益{x[0]*100:+.1f}% 超额{x[2]*100:+.1f}%")

    print("\n=== A 组最好 8 条 ===")
    for x in sorted(groups["A"], key=lambda y: -y[2])[:8]:
        print(f"  {x[3]} {x[4]} 收益{x[0]*100:+.1f}% 超额{x[2]*100:+.1f}%")

    json.dump({"A": [{"name": x[3], "code": x[5], "date": x[4], "ret": round(x[0], 4), "exc": round(x[2], 4)}
                     for x in groups["A"]],
               "B": [{"name": x[3], "code": x[5], "date": x[4], "ret": round(x[0], 4), "exc": round(x[2], 4)}
                     for x in groups["B"]],
               "per_stock": per_stock},
              open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"\n[已保存] {OUT}")


if __name__ == "__main__":
    main()
