"""板块代理 + 相关性 —— 补齐"未接入"驱动，并给出可解释的相关性读数

三层参照物：
1) DRV_OVERRIDE：原来 driver=none 的股票，手工指定最贴近的东财行业/概念板块
2) DRV_BOARD：dram / panel / semi 这类没有公开现货指数的，用概念板块代替
3) 自身行业板块：由东财 f100 字段自动取，作为"该股与所在行业同步度"的基线

相关性口径：周收益率 Pearson，默认 52 周窗口；同时给出前 52 周作为对照，
用 corr_now - corr_prev 判断"相关性是在走强还是走弱"。
"""
import json
import math
import os
import time

import arb_lib as A

BOARD_CACHE = os.path.join(A.BASE, "data", "boards")
BMAP_PATH = os.path.join(A.BASE, "data", "industry_map.json")

# 概念板块（用于替代没有公开现货指数的产业变量）
DRV_BOARD = {
    "dram": ("BK1137", "存储芯片"),
    "panel": ("BK1335", "面板"),
    "semi": ("BK1036", "半导体"),
    "freight": ("BK1482", "航运"),
    "coal": ("BK1494", "焦煤"),
}

# 原来 driver=none 的票，按主营归到最贴近的细分行业/概念板块
DRV_OVERRIDE = {
    # 稀土
    "600111": ("BK1626", "稀土"),
    "000831": ("BK1626", "稀土"),
    # 磷化工 / 钾肥
    "600096": ("BK1435", "磷肥及磷化工"),
    "600141": ("BK1435", "磷肥及磷化工"),
    "000893": ("BK1434", "钾肥"),
    # 维生素
    "002001": ("BK0895", "维生素"),
    # MDI（无对应板块，用化学制品代理）
    "600309": ("BK0538", "化学制品"),
    # 钛白粉
    "002601": ("BK1421", "钛白粉"),
    # 白羽鸡
    "002299": ("BK1511", "肉鸡养殖"),
    "002234": ("BK1511", "肉鸡养殖"),
    # 粮价
    "600598": ("BK0538", "化学制品"),
    # 航运运价
    "601919": ("BK1482", "航运"),
    "601872": ("BK1482", "航运"),
    "600026": ("BK1482", "航运"),
    # 整车
    "002594": ("BK1029", "汽车整车"),
    "601633": ("BK1029", "汽车整车"),
    "600104": ("BK1029", "汽车整车"),
    "000625": ("BK1029", "汽车整车"),
    "601127": ("BK1029", "汽车整车"),
    # 果链 / 消费电子
    "002475": ("BK1338", "消费电子零部件及组装"),
    "002241": ("BK1338", "消费电子零部件及组装"),
    "300433": ("BK1334", "光学元件"),
    # 光模块
    "300308": ("BK1136", "光通信模块"),
    "300502": ("BK1136", "光通信模块"),
    # 算力 / 服务器
    "000977": ("BK1134", "算力概念"),
    "601138": ("BK1134", "算力概念"),
    "000938": ("BK1591", "通信网络设备及器件"),
    "600745": ("BK1036", "半导体"),
    # 安防
    "002236": ("BK1037", "消费电子"),
    "002415": ("BK1037", "消费电子"),
    # 工控 / 工程机械
    "300124": ("BK1408", "机器人"),
    "601100": ("BK1472", "基建市政工程"),
    "000157": ("BK1472", "基建市政工程"),
    "600031": ("BK1472", "基建市政工程"),
    # 军工
    "600760": ("BK0490", "军工"),
    "002179": ("BK0490", "军工"),
    "600893": ("BK0490", "军工"),
    "002025": ("BK0490", "军工"),
    # 建材
    "600585": ("BK1464", "水泥制造"),
    "002271": ("BK1428", "其他化学制品"),
    "601668": ("BK1472", "基建市政工程"),
}


def board_kline(code, klt=101, beg="20220101", ttl=3600 * 12):
    os.makedirs(BOARD_CACHE, exist_ok=True)
    path = os.path.join(BOARD_CACHE, "%s_%d.json" % (code, klt))
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < ttl:
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    url = ("https://push2his.eastmoney.com/api/qt/stock/kline/get?"
           "secid=90.%s&fields1=f1,f2,f3,f4,f5,f6"
           "&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59"
           "&klt=%d&fqt=0&beg=%s&end=20500101" % (code, klt, beg))
    try:
        d = A._get(url)
    except Exception:
        return None
    dat = d.get("data")
    if not dat or not dat.get("klines"):
        return None
    out = {"code": code, "name": dat.get("name"), "rows": A._parse_klines(dat["klines"])}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    return out


def board_metrics(code, bars=250):
    d = board_kline(code, klt=101)
    if not d or len(d["rows"]) < 40:
        return None
    rows = [r for r in d["rows"] if r["close"] > 0]
    closes = [r["close"] for r in rows]
    cur = closes[-1]
    n = len(closes)

    def ret(k):
        return round(closes[-1] / closes[-1 - k] - 1, 3) if n > k else None

    win = closes[-bars:] if n > bars else closes
    return {
        "key": code, "name": d["name"] or code, "unit": "点",
        "price": round(cur, 2), "last": rows[-1]["date"],
        "ret5": ret(5), "ret20": ret(20), "ret60": ret(60), "ret250": ret(250),
        "pos250": round(A.percentile_rank(sorted(win), cur), 3),
    }


# 横切驱动维度：汇率与利率。这两个不是独立标的类型，而是叠加在六类之上的解释维度
MACRO = {
    "fx": ("133.USDCNH", "美元离岸人民币"),
    "rate": ("1.511090", "30年国债ETF"),
}


def macro_rows(key, klt=102, beg="20220101"):
    if key not in MACRO:
        return None
    sid, _nm = MACRO[key]
    try:
        d = A.get_kline_sid(sid, klt=klt, beg=beg)
    except Exception:
        return None
    return d["rows"] if d and d.get("rows") else None


def drv_weekly(eff):
    """驱动资产的周线行数组"""
    d = None
    if eff in A.COMMODITIES:
        d = A.commodity_kline(eff, klt=102)
    elif isinstance(eff, str) and eff.startswith("BK"):
        d = board_kline(eff, klt=102)
    return d["rows"] if d and d.get("rows") else None


def _rets(rows):
    out = {}
    for i in range(1, len(rows)):
        p0, p1 = rows[i - 1]["close"], rows[i]["close"]
        if p0 > 0 and p1 > 0:
            out[rows[i]["date"]] = p1 / p0 - 1
    return out


def pair_stats(srows, drows, win=52):
    """个股 vs 驱动：近 win 周相关、前 win 周相关、beta、t"""
    if not srows or not drows:
        return None
    sr, dr = _rets(srows), _rets(drows)
    keys = sorted(set(sr) & set(dr))
    if len(keys) < 24:
        return None
    xs = [dr[k] for k in keys]
    ys = [sr[k] for k in keys]
    n = len(keys)
    w = min(win, n)
    r_now = A.corr(xs[-w:], ys[-w:])
    if n >= w * 2:
        r_prev = A.corr(xs[-2 * w:-w], ys[-2 * w:-w])
    elif n >= 40:
        half = n // 2
        r_prev = A.corr(xs[:half], ys[:half])
    else:
        r_prev = None
    b, t, r2 = A.ols_slope(xs[-w:], ys[-w:])
    return {"corr": round(r_now, 3),
            "corr_prev": round(r_prev, 3) if r_prev is not None else None,
            "d_corr": round(r_now - r_prev, 3) if r_prev is not None else None,
            "beta": round(b, 3), "t": round(t, 2), "r2": round(r2, 3), "n": w}


def industry_map(codes, ttl=3600 * 24 * 7):
    """东财 f100 行业名 → 板块代码；结果落盘缓存"""
    if os.path.exists(BMAP_PATH) and time.time() - os.path.getmtime(BMAP_PATH) < ttl:
        try:
            with open(BMAP_PATH, encoding="utf-8") as f:
                cached = json.load(f)
            if all(c in cached.get("map", {}) for c in codes):
                return cached["map"], cached.get("names", {})
        except Exception:
            pass
    boards_path = os.path.join(A.BASE, "data", "boards.json")
    name2code = {}
    if os.path.exists(boards_path):
        with open(boards_path, encoding="utf-8") as f:
            bd = json.load(f)
        for c, nm in bd.get("industry", []):
            if nm and nm not in name2code:
                name2code[nm] = c
    names = {}
    codes = list(codes)
    for i in range(0, len(codes), 60):
        batch = codes[i:i + 60]
        secids = ",".join(A.secid(c) for c in batch)
        url = ("https://push2.eastmoney.com/api/qt/ulist.np/get?secids=%s"
               "&fields=f12,f14,f100&fltt=2&invt=2" % secids)
        try:
            d = A._get(url)
        except Exception:
            continue
        for x in (d.get("data") or {}).get("diff", []):
            code = x.get("f12")
            ind = x.get("f100")
            if code:
                names[code] = ind
        time.sleep(0.2)
    m = {c: name2code.get(names.get(c)) for c in codes if names.get(c)}
    try:
        with open(BMAP_PATH, "w", encoding="utf-8") as f:
            json.dump({"map": m, "names": names, "ts": time.time()}, f, ensure_ascii=False)
    except Exception:
        pass
    return m, names


def lead_lag(srows, drows, max_lag=12, win=104):
    """互相关扫描：正 lag 表示驱动先动、股票后动

    周频实测结论（150 只里绝大多数）是 lag≈0，即商品价格与股价同步反应，
    不存在"商品先涨几周、股票后涨"的可交易时滞。这里把结果显式输出，
    免得把"同步共振"误读成"领先指标"。
    """
    if not srows or not drows:
        return None
    sr, dr = _rets(srows), _rets(drows)
    keys = sorted(set(sr) & set(dr))
    if len(keys) < 40:
        return None
    xs = [dr[k] for k in keys][-win:]
    ys = [sr[k] for k in keys][-win:]
    curve, best = [], None
    for lag in range(-max_lag, max_lag + 1):
        if lag > 0:
            a, b = xs[:-lag], ys[lag:]
        elif lag < 0:
            a, b = xs[-lag:], ys[:lag]
        else:
            a, b = xs, ys
        if len(a) < 30:
            continue
        c = round(A.corr(a, b), 3)
        curve.append([lag, c])
        if best is None or abs(c) > abs(best[1]):
            best = [lag, c]
    if not best:
        return None
    lag = best[0]
    if lag >= 2:
        label = "驱动领先 %d 周" % lag
    elif lag <= -2:
        label = "股价领先 %d 周" % (-lag)
    else:
        label = "同步"
    return {"lag": lag, "lag_corr": best[1], "label": label,
            "lag0": dict((l, c) for l, c in curve).get(0, 0), "curve": curve}


def resolve(code, drvkey, indmap):
    """返回 (kind, eff, label)：kind 决定怎么取数"""
    if drvkey == "cons":
        return "cons", None, "一致预期"
    if drvkey in ("event", "value"):
        return "none", None, "无连续驱动"
    if code in DRV_OVERRIDE:
        bk, nm = DRV_OVERRIDE[code]
        return "board", bk, nm
    if drvkey in A.COMMODITIES:
        return "commodity", drvkey, A.COMMODITIES[drvkey][0]
    if drvkey in DRV_BOARD:
        bk, nm = DRV_BOARD[drvkey]
        return "board", bk, nm
    bk = indmap.get(code)
    if bk:
        return "board", bk, "所属行业"
    return "none", None, "—"
