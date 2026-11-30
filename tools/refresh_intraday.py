"""盘中看板刷新：只更新实时价格与位置，不重算周K规律

非交易时段直接退出（避免定时任务空跑写坏数据）
用法：python refresh_intraday.py [--force]
"""
import json
import os
import sys
import time
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import arb_lib as A
from pool150 import POOL150
import monitor_v2 as M

DASH_DIR = os.path.join(A.BASE, "dashboard")
DASH_JSON = os.path.join(DASH_DIR, "dashboard.json")
DASH_JS = os.path.join(DASH_DIR, "dashboard_data.js")
LOG = os.path.join(A.BASE, "data", "intraday.log")


def log(msg):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S") + " " + msg + "\n")
    except Exception:
        pass


def in_session(now=None, force=False):
    if force:
        return True
    t = now or time.localtime()
    if t.tm_wday >= 5:
        return False
    hm = t.tm_hour * 100 + t.tm_min
    return (930 <= hm <= 1135) or (1300 <= hm <= 1505)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    force = "--force" in sys.argv
    if not in_session(force=force):
        log("跳过：非交易时段")
        print("[跳过] 非交易时段")
        return
    if not os.path.exists(DASH_JSON):
        log("跳过：尚无看板数据")
        print("[跳过] 尚无看板数据，先跑 monitor_v2.py close")
        return

    with open(DASH_JSON, encoding="utf-8") as f:
        data = json.load(f)

    # 批量实时
    rt = A.realtime(list(POOL150.keys()))
    hit = 0
    for s in data["stocks"]:
        r = rt.get(s["code"])
        if not r:
            continue
        p = r.get("price")
        if not isinstance(p, (int, float)) or p <= 0:
            continue
        lo, hi = s.get("lo52"), s.get("hi52")
        if hi and lo and hi > lo:
            s["pos"] = round(max(0.0, min(1.0, (p - lo) / (hi - lo))), 3)
            if p > hi:
                s["hi52"] = round(p, 2)
            if p < lo:
                s["lo52"] = round(p, 2)
        s["price"] = p
        s["pct"] = r.get("pct")
        # 价格变了，位置与分级要跟着变，否则盘中看板的分级是滞后的
        try:
            fake = {"range52": {"pos_now": s.get("pos"),
                                "width_now": s.get("width"),
                                "width_median": s.get("width_med")},
                    "trend52": {"mid_drift_1y": s.get("drift")}}
            s["level"] = M.level_of(fake, s.get("driver") or {}, s.get("cons") or {})
        except Exception:
            pass
        hit += 1

    stocks = data["stocks"]
    stats = Counter(x["level"] for x in stocks)
    data["stats"] = {k: stats.get(k, 0) for k in M.LEVEL_ORDER}
    low = sum(1 for x in stocks if x.get("pos") is not None and x["pos"] <= 0.25)
    data["low_share"] = round(low / len(stocks), 3) if stocks else None

    idx = A.index_quote()
    if idx:
        data["market"]["indices"] = idx
    data["ts"] = time.strftime("%Y-%m-%d %H:%M:%S")
    data["mode"] = "intra"
    data["intra_hit"] = hit

    with open(DASH_JSON, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    with open(DASH_JS, "w", encoding="utf-8") as f:
        f.write("window.DASH_DATA=")
        json.dump(data, f, ensure_ascii=False)
        f.write(";\n")
    print(f"[盘中刷新] {data['ts']} 成功 {hit}/{len(data['stocks'])} 只")
    log(f"刷新成功 {hit}/{len(data['stocks'])} 只")


if __name__ == "__main__":
    main()
