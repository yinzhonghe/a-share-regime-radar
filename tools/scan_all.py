"""全市场扫描：用规律性评分找出「未入池但结构明显」的标的，检验 150 只是否完整

评分不看行业，只看价格结构：
  1) 周线回归 |t| —— 有明确趋势或明确回归
  2) 52 周区间触碰次数 —— 反复打到上下沿，说明区间成立
  3) 区间内位置 —— 当前是否在可操作位置
"""
import json
import math
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.stdout.reconfigure(encoding="utf-8")
import arb_lib as A
import lead as L
from pool150 import POOL150

OUT = os.path.join(A.BASE, "data", "scan_all.json")
MIN_CAP = 5e9  # 50 亿


def fnum(v):
    try:
        return float(v)
    except Exception:
        return 0.0


def all_a():
    rows = []
    seen = set()
    for pn in range(1, 70):
        url = ("https://push2.eastmoney.com/api/qt/clist/get?pn=%d&pz=100&po=1&np=1&fltt=2&invt=2"
               "&fid=f20&fs=m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23&fields=f12,f14,f20,f2,f100" % pn)
        try:
            d = A._get(url)
        except Exception:
            break
        data = d.get("data") or {}
        diff = data.get("diff") or []
        if isinstance(diff, dict):
            diff = list(diff.values())
        if not diff:
            break
        for x in diff:
            c = x.get("f12")
            if c and c not in seen:
                seen.add(c)
                rows.append({"code": c, "name": x.get("f14"), "cap": fnum(x.get("f20")),
                             "price": fnum(x.get("f2")), "ind": x.get("f100")})
        if len(rows) >= (data.get("total") or 0):
            break
        time.sleep(0.15)
    return rows


def mscore(row):
    code = row["code"]
    try:
        d = A.get_kline(code, 102, 1, beg="20190101", ttl=3600 * 24)
    except Exception:
        return None
    if not d or len(d.get("rows", [])) < 80:
        return None
    rows = [r for r in d["rows"] if r["close"] > 1.0]
    if len(rows) < 80:
        return None
    closes = [r["close"] for r in rows]
    n = min(104, len(closes))
    ys = [math.log(c) for c in closes[-n:]]
    b, t, r2 = A.ols_slope(list(range(n)), ys)
    win = closes[-52:]
    lo, hi = min(win), max(win)
    pos = (closes[-1] - lo) / (hi - lo) if hi > lo else 0.5
    # 触碰：最近 104 周里，有多少周落在区间上下 20% 内
    idx = closes[-104:]
    l2, h2 = min(idx), max(idx)
    rng = (h2 - l2) or 1
    low_hit = sum(1 for c in idx if (c - l2) / rng <= 0.2)
    high_hit = sum(1 for c in idx if (c - l2) / rng >= 0.8)
    wid = (hi - lo) / (sum(win) / len(win)) if sum(win) else 0
    score = 0.50 * min(r2, 1.0) + 0.30 * min((low_hit + high_hit) / 20.0, 1.0) \
        + 0.20 * min(wid / 1.2, 1.0)
    return {"code": code, "name": row["name"], "cap": row["cap"], "ind": row["ind"],
            "t": round(t, 2), "r2": round(r2, 3), "n": n, "pos": round(pos, 3),
            "low_hit": low_hit, "high_hit": high_hit, "width": round(wid, 3),
            "score": round(score * 100, 1), "last": round(closes[-1], 2)}


def main():
    t0 = time.time()
    allrows = all_a()
    print("全 A 抓取:", len(allrows), "只")
    cand = [x for x in allrows if x["cap"] >= MIN_CAP and x["code"] not in POOL150
            and x["price"] and x["price"] > 0]
    cand.sort(key=lambda x: -x["cap"])
    print("市值≥50亿且未入池:", len(cand), "只，开始算周线结构")
    res = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(mscore, r): r for r in cand}
        done = 0
        for f in as_completed(futs):
            done += 1
            r = f.result()
            if r:
                res.append(r)
            if done % 300 == 0:
                print("  进度", done, "/", len(cand), "命中", len(res))
    print("有效样本:", len(res), "耗时 %.1fs" % (time.time() - t0))
    res.sort(key=lambda x: -x["score"])
    json.dump(res, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    print("\n=== 未入池、结构评分最高 30 只 ===")
    print("%-8s %-10s %6s %6s %5s %5s %6s %6s %6s" % ("代码", "名称", "评分", "t", "r2", "位置", "低触", "高触", "市值亿"))
    for r in res[:30]:
        print("%-8s %-10s %6.1f %6.2f %5.2f %5.0f%% %6d %6d %6.0f" % (
            r["code"], r["name"], r["score"], r["t"], r["r2"], r["pos"] * 100,
            r["low_hit"], r["high_hit"], r["cap"] / 1e8))


if __name__ == "__main__":
    main()
