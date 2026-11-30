"""A股规律研究公共库：零依赖取数 + 规律特征计算 + 商品/一致预期/指数

数据源（全部为东财公开接口，无需第三方库）：
  股票K线   push2his.eastmoney.com  klt=101/102/103  fqt=1
  商品主连  push2his.eastmoney.com  secid=<市场>.<品种小写/大写>M
  一致预期  datacenter-web.eastmoney.com  reportName=RPT_WEB_RESPREDICT
  批量行情  push2.eastmoney.com/api/qt/ulist.np/get
"""
import json
import math
import os
import re
import time
import urllib.request
from datetime import datetime

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
TENCENT_HEADERS = {"User-Agent": UA["User-Agent"], "Referer": "https://gu.qq.com/"}
SINA_HEADERS = {"User-Agent": UA["User-Agent"], "Referer": "https://finance.sina.com.cn/"}
_EM_KLINE_DOWN = 0.0
BASE = os.environ.get("ARB_BASE") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(BASE, "data", "kline")
CMDT_CACHE = os.path.join(BASE, "data", "commodity")
CONS_PATH = os.path.join(BASE, "data", "consensus.json")

# ---------------- 商品品种 ----------------
COMMODITIES = {
    "cu": ("沪铜", "113.cuM", "元/吨"), "al": ("沪铝", "113.alM", "元/吨"),
    "zn": ("沪锌", "113.znM", "元/吨"), "pb": ("沪铅", "113.pbM", "元/吨"),
    "ni": ("沪镍", "113.niM", "元/吨"), "sn": ("沪锡", "113.snM", "元/吨"),
    "rb": ("螺纹钢", "113.rbM", "元/吨"), "hc": ("热卷", "113.hcM", "元/吨"),
    "i": ("铁矿石", "114.iM", "元/吨"), "jm": ("焦煤", "114.jmM", "元/吨"),
    "j": ("焦炭", "114.jM", "元/吨"), "ao": ("氧化铝", "113.aoM", "元/吨"),
    "SA": ("纯碱", "115.SAM", "元/吨"), "FG": ("玻璃", "115.FGM", "元/吨"),
    "TA": ("PTA", "115.TAM", "元/吨"), "MA": ("甲醇", "115.MAM", "元/吨"),
    "UR": ("尿素", "115.URM", "元/吨"), "SR": ("白糖", "115.SRM", "元/吨"),
    "CF": ("棉花", "115.CFM", "元/吨"), "SH": ("烧碱", "115.SHM", "元/吨"),
    "V": ("PVC", "114.vM", "元/吨"), "PF": ("短纤", "115.PFM", "元/吨"),
    "m": ("豆粕", "114.mM", "元/吨"), "p": ("棕榈油", "114.pM", "元/吨"),
    "y": ("豆油", "114.yM", "元/吨"), "lh": ("生猪", "114.lhM", "元/公斤"),
    "eg": ("乙二醇", "114.egM", "元/吨"), "pp": ("聚丙烯", "114.ppM", "元/吨"),
    "l": ("聚乙烯", "114.lM", "元/吨"), "bz": ("纯苯", "114.bzM", "元/吨"),
    "jd": ("鸡蛋", "114.jdM", "元/500kg"),
    "lc": ("碳酸锂", "225.lcM", "元/吨"), "si": ("工业硅", "225.siM", "元/吨"),
    "ps": ("多晶硅", "225.psM", "元/吨"),
    "au": ("沪金", "113.auM", "元/克"), "ag": ("沪银", "113.agM", "元/千克"),
    "sc": ("原油", "142.scM", "元/桶"),
}


def secid(code):
    code = str(code).strip()
    if code.startswith(("60", "68", "90", "50", "51", "58", "11")):
        return "1." + code
    if code.startswith(("00", "30", "20", "15", "16", "12", "18")):
        return "0." + code
    if code.startswith(("8", "4", "92")):
        return "0." + code
    return "1." + code


def _get(url, retry=3, timeout=25, headers=None):
    last = None
    hdr = headers or UA
    for i in range(retry):
        try:
            req = urllib.request.Request(url, headers=hdr)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8", "ignore"))
        except Exception as e:
            last = e
            time.sleep(0.6 * (i + 1))
    raise last


def _parse_klines(lines):
    rows = []
    for line in lines:
        p = line.split(",")
        rows.append({
            "date": p[0], "open": float(p[1]), "close": float(p[2]),
            "high": float(p[3]), "low": float(p[4]),
            "vol": float(p[5]), "amt": float(p[6]),
            "amp": float(p[7]) if len(p) > 7 else 0.0,
            "pct": float(p[8]) if len(p) > 8 else 0.0,
        })
    return rows


def _tencent_sym(code):
    code = str(code).strip()
    return ("sh" if code.startswith(("6", "68", "5", "9")) else "sz") + code


def _tencent_rows(code, klt=102, fqt=1, count=320):
    """腾讯行情备用源：A 股/指数周线，东财 push2his 断连时使用。"""
    if klt not in (101, 102):
        return None
    sym = _tencent_sym(code)
    period = "day" if klt == 101 else "week"
    url = ("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?"
           f"param={sym},{period},,,{count},qfq")
    try:
        d = _get(url, retry=2, timeout=20, headers=TENCENT_HEADERS)
        node = (d.get("data") or {}).get(sym) or {}
        arr = node.get("qfq" + period) or node.get(period) or []
    except Exception:
        return None
    if not arr:
        return None
    rows, prev = [], None
    for p in arr:
        try:
            close = float(p[2])
            if close <= 0:
                continue
            vol = float(p[5]) if len(p) > 5 else 0.0
            rows.append({
                "date": p[0], "open": float(p[1]), "close": close,
                "high": float(p[3]), "low": float(p[4]),
                "vol": vol, "amt": float(p[6]) if len(p) > 6 else round(vol * close, 2),
                "amp": round((float(p[3]) - float(p[4])) / prev * 100, 2) if prev else 0.0,
                "pct": round((close / prev - 1) * 100, 2) if prev else 0.0,
            })
            prev = close
        except Exception:
            continue
    return rows or None


def _tencent_sid_rows(sid, klt=102, count=320):
    """指数/ETF secid 备用源；BK 板块没有腾讯对应代码，仍返回 None。"""
    sid = str(sid)
    if "." not in sid:
        return None
    mk, code = sid.split(".", 1)
    if mk == "1":
        sym = "sh" + code
    elif mk == "0":
        sym = "sz" + code
    else:
        return None
    period = "day" if klt == 101 else "week"
    url = ("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?"
           f"param={sym},{period},,,{count},qfq")
    try:
        d = _get(url, retry=2, timeout=20, headers=TENCENT_HEADERS)
        node = (d.get("data") or {}).get(sym) or {}
        arr = node.get("qfq" + period) or node.get(period) or []
    except Exception:
        return None
    if not arr:
        return None
    rows, prev = [], None
    for p in arr:
        try:
            close = float(p[2])
            if close <= 0:
                continue
            vol = float(p[5]) if len(p) > 5 else 0.0
            rows.append({
                "date": p[0], "open": float(p[1]), "close": close,
                "high": float(p[3]), "low": float(p[4]),
                "vol": vol, "amt": float(p[6]) if len(p) > 6 else round(vol * close, 2),
                "amp": round((float(p[3]) - float(p[4])) / prev * 100, 2) if prev else 0.0,
                "pct": round((close / prev - 1) * 100, 2) if prev else 0.0,
            })
            prev = close
        except Exception:
            continue
    return rows or None


def _sina_symbol(key):
    return str(key).upper() + "0"


def _sina_fut_rows(key, klt=102, beg="20200101"):
    """新浪商品主力连续日线，按周聚合；东财商品接口断连时使用。"""
    sym = _sina_symbol(key)
    url = ("https://stock2.finance.sina.com.cn/futures/api/jsonp.php/"
           f"var%20_{sym}=/InnerFuturesNewService.getDailyKLine?symbol={sym}")
    try:
        req = urllib.request.Request(url, headers=SINA_HEADERS)
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read().decode("utf-8", "ignore")
        m = re.search(r"=\((\[.*\])\)", raw, re.S)
        arr = json.loads(m.group(1)) if m else []
    except Exception:
        return None
    d0 = f"{beg[:4]}-{beg[4:6]}-{beg[6:]}" if len(beg) >= 8 else ""
    rows = []
    for x in arr:
        try:
            dt = x.get("d") or ""
            if d0 and dt < d0:
                continue
            close = float(x.get("c") or 0)
            if close <= 0:
                continue
            rows.append({
                "date": dt, "open": float(x.get("o") or close),
                "close": close, "high": float(x.get("h") or close),
                "low": float(x.get("l") or close), "vol": float(x.get("v") or 0),
                "amt": round(float(x.get("v") or 0) * close, 2), "amp": 0.0, "pct": 0.0,
            })
        except Exception:
            continue
    if not rows:
        return None
    if klt == 101:
        return rows
    weekly = {}
    for r in rows:
        try:
            y, w, _ = datetime.strptime(r["date"], "%Y-%m-%d").isocalendar()
        except Exception:
            continue
        k = (y, w)
        if k not in weekly:
            weekly[k] = {"date": r["date"], "open": r["open"], "close": r["close"],
                         "high": r["high"], "low": r["low"], "vol": r["vol"], "amt": r["amt"]}
        else:
            x = weekly[k]
            x["date"] = r["date"]
            x["close"] = r["close"]
            x["high"] = max(x["high"], r["high"])
            x["low"] = min(x["low"], r["low"])
            x["vol"] += r["vol"]
            x["amt"] += r["amt"]
    out, prev = [], None
    for r in sorted(weekly.values(), key=lambda x: x["date"]):
        r["amp"] = round((r["high"] - r["low"]) / prev * 100, 2) if prev else 0.0
        r["pct"] = round((r["close"] / prev - 1) * 100, 2) if prev else 0.0
        prev = r["close"]
        out.append(r)
    return out or None


def _sina_stock_rows(code, klt=102, beg="20170101", count=1023):
    """新浪 A 股日线，按周聚合；腾讯限流时兜底。"""
    sym = _tencent_sym(code)
    url = ("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
           f"CN_MarketData.getKLineData?symbol={sym}&scale=240&ma=no&datalen={count}")
    try:
        req = urllib.request.Request(url, headers=SINA_HEADERS)
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read().decode("utf-8", "ignore")
        arr = json.loads(raw)
    except Exception:
        return None
    d0 = f"{beg[:4]}-{beg[4:6]}-{beg[6:]}" if len(beg) >= 8 else ""
    rows = []
    for x in arr:
        try:
            dt = x.get("day") or ""
            if d0 and dt < d0:
                continue
            close = float(x.get("close") or 0)
            if close <= 0:
                continue
            rows.append({
                "date": dt, "open": float(x.get("open") or close),
                "close": close, "high": float(x.get("high") or close),
                "low": float(x.get("low") or close), "vol": float(x.get("volume") or 0),
                "amt": round(float(x.get("volume") or 0) * close, 2), "amp": 0.0, "pct": 0.0,
            })
        except Exception:
            continue
    if not rows:
        return None
    if klt == 101:
        return rows
    weekly = {}
    for r in rows:
        try:
            y, w, _ = datetime.strptime(r["date"], "%Y-%m-%d").isocalendar()
        except Exception:
            continue
        k = (y, w)
        if k not in weekly:
            weekly[k] = {"date": r["date"], "open": r["open"], "close": r["close"],
                         "high": r["high"], "low": r["low"], "vol": r["vol"], "amt": r["amt"]}
        else:
            x = weekly[k]
            x["date"] = r["date"]
            x["close"] = r["close"]
            x["high"] = max(x["high"], r["high"])
            x["low"] = min(x["low"], r["low"])
            x["vol"] += r["vol"]
            x["amt"] += r["amt"]
    out, prev = [], None
    for r in sorted(weekly.values(), key=lambda x: x["date"]):
        r["amp"] = round((r["high"] - r["low"]) / prev * 100, 2) if prev else 0.0
        r["pct"] = round((r["close"] / prev - 1) * 100, 2) if prev else 0.0
        prev = r["close"]
        out.append(r)
    return out or None


def _write_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


def get_kline(code, klt=102, fqt=1, use_cache=True, beg="20170101", ttl=3600 * 12):
    """klt: 101=日 102=周 103=月; fqt: 1=前复权 0=不复权
    beg 默认限制在 2017 年后：更早的前复权价格会被压缩到 0.0x 元，产生精度失真跳变
    """
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, f"{code}_{klt}_{fqt}.json")
    if use_cache and os.path.exists(path) and time.time() - os.path.getmtime(path) < ttl:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    url = (f"https://push2his.eastmoney.com/api/qt/stock/kline/get?"
           f"secid={secid(code)}&fields1=f1,f2,f3,f4,f5,f6"
           f"&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61"
           f"&klt={klt}&fqt={fqt}&beg={beg}&end=20500101")
    last = None
    rows, name = [], code
    global _EM_KLINE_DOWN
    if time.time() >= _EM_KLINE_DOWN:
        try:
            d = _get(url)
            data = d.get("data")
            if not data or not data.get("klines"):
                raise ValueError("EastMoney empty kline")
            rows, name = _parse_klines(data["klines"]), data.get("name") or code
        except Exception as e:
            last = e
            _EM_KLINE_DOWN = time.time() + 1800
    if not rows:
        rows = _tencent_rows(code, klt, fqt, 500 if klt == 101 else 320)
    if not rows:
        rows = _sina_stock_rows(code, klt, beg, 1023)
    if not rows:
        if last:
            raise last
        return None
    out = {"code": code, "name": name, "rows": rows}
    _write_json(path, out)
    return out


def commodity_kline(key, klt=101, beg="20200101", ttl=3600 * 6):
    """商品主力连续K线。返回 {key, name, secid, rows}"""
    if key not in COMMODITIES:
        return None
    name, sid, unit = COMMODITIES[key]
    os.makedirs(CMDT_CACHE, exist_ok=True)
    path = os.path.join(CMDT_CACHE, f"{key}_{klt}.json")
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < ttl:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    url = ("https://push2his.eastmoney.com/api/qt/stock/kline/get?"
           f"secid={sid}&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59"
           f"&klt={klt}&fqt=0&beg={beg}&end=20500101")
    last = None
    rows = []
    global _EM_KLINE_DOWN
    if time.time() >= _EM_KLINE_DOWN:
        try:
            d = _get(url)
            data = d.get("data")
            if not data or not data.get("klines"):
                raise ValueError("EastMoney empty commodity kline")
            rows = _parse_klines(data["klines"])
        except Exception as e:
            last = e
            _EM_KLINE_DOWN = time.time() + 1800
    if not rows:
        rows = _sina_fut_rows(key, klt, beg)
    if not rows:
        if last:
            raise last
        return None
    out = {"key": key, "name": name, "secid": sid, "unit": unit,
           "rows": rows}
    _write_json(path, out)
    return out


def get_kline_sid(sid, klt=102, beg="20170101", ttl=3600 * 12):
    """按原始 secid 取K线（用于指数等非个股标的）"""
    os.makedirs(CACHE, exist_ok=True)
    tag = sid.replace(".", "_")
    path = os.path.join(CACHE, f"{tag}_{klt}.json")
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < ttl:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    url = ("https://push2his.eastmoney.com/api/qt/stock/kline/get?"
           f"secid={sid}&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59"
           f"&klt={klt}&fqt=0&beg={beg}&end=20500101")
    last = None
    rows, name = [], sid
    global _EM_KLINE_DOWN
    if time.time() >= _EM_KLINE_DOWN:
        try:
            d = _get(url)
            data = d.get("data")
            if not data or not data.get("klines"):
                raise ValueError("EastMoney empty kline")
            rows, name = _parse_klines(data["klines"]), data.get("name") or sid
        except Exception as e:
            last = e
            _EM_KLINE_DOWN = time.time() + 1800
    if not rows:
        rows = _tencent_sid_rows(sid, klt, 500 if klt == 101 else 320)
    if not rows:
        if last:
            raise last
        return None
    out = {"code": sid, "name": name, "rows": rows}
    _write_json(path, out)
    return out


def spot_all():
    """全A快照：代码、名称、价格、涨幅、市值、流通市值、PE、PB、行业"""
    fields = "f2,f3,f6,f9,f12,f14,f20,f21,f23,f100,f8,f10"
    out, pn = [], 1
    while True:
        url = ("https://push2.eastmoney.com/api/qt/clist/get?"
               f"pn={pn}&pz=200&po=1&np=1&fltt=2&invt=2&fid=f3"
               "&fs=m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23"
               f"&fields={fields}")
        d = _get(url)
        data = d.get("data")
        if not data or not data.get("diff"):
            break
        out.extend(data["diff"])
        if len(out) >= data["total"]:
            break
        pn += 1
        time.sleep(0.15)
    return out


def realtime(codes):
    """批量实时行情：一次最多约 100 个 secid"""
    out = {}
    parts = [codes[i:i + 80] for i in range(0, len(codes), 80)]
    for part in parts:
        ids = ",".join(secid(c) for c in part)
        url = ("https://push2.eastmoney.com/api/qt/ulist.np/get?"
               f"secids={ids}&fields=f2,f3,f12,f14,f15,f16,f18,f10,f8,f20,f21&fltt=2&invt=2")
        try:
            d = _get(url, retry=2, timeout=15)
            for x in ((d.get("data") or {}).get("diff") or []):
                code = str(x.get("f12", ""))
                if code:
                    out[code] = {
                        "price": x.get("f2"), "pct": x.get("f3"), "name": x.get("f14"),
                        "high": x.get("f15"), "low": x.get("f16"),
                        "pe": x.get("f9") if "f9" in x else x.get("f10"),
                        "vol_ratio": x.get("f10"), "turn": x.get("f8"),
                    }
        except Exception:
            pass
        time.sleep(0.1)
    return out


def index_quote(codes=("1.000001", "0.399001", "0.399006", "1.000300", "1.000688")):
    """指数快照"""
    url = ("https://push2.eastmoney.com/api/qt/ulist.np/get?"
           f"secids={','.join(codes)}&fields=f2,f3,f12,f14,f6&fltt=2&invt=2")
    try:
        d = _get(url, retry=2, timeout=15)
        return [{"code": x.get("f12"), "name": x.get("f14"), "price": x.get("f2"),
                 "pct": x.get("f3"), "amt": x.get("f6")}
                for x in ((d.get("data") or {}).get("diff") or [])]
    except Exception:
        return []


# ---------------- 一致预期 -------------------------

def consensus(code):
    """机构一致预期：评级机构数、评级分布、未来 EPS 预测"""
    url = ("https://datacenter-web.eastmoney.com/api/data/v1/get?"
           "reportName=RPT_WEB_RESPREDICT&columns=ALL"
           f"&filter=(SECURITY_CODE%3D%22{code}%22)&pageSize=1&pageNumber=1")
    try:
        d = _get(url, retry=2, timeout=20)
        rows = ((d.get("result") or {}).get("data")) or []
        if not rows:
            return None
        r = rows[0]
        years, eps = [], []
        for i in range(1, 5):
            y, e, mk = r.get(f"YEAR{i}"), r.get(f"EPS{i}"), r.get(f"YEAR_MARK{i}")
            if y and e not in (None, ""):
                years.append({"year": int(y), "eps": float(e), "est": (mk == "E")})
        est = [x for x in years if x["est"]]
        cur = est[0] if est else None
        nxt = est[1] if len(est) > 1 else None
        g = (nxt["eps"] / cur["eps"] - 1) if (cur and nxt and cur["eps"] > 0) else None
        org = r.get("RATING_ORG_NUM") or 0
        buy = (r.get("RATING_BUY_NUM") or 0)
        add = (r.get("RATING_ADD_NUM") or 0)
        neu = (r.get("RATING_NEUTRAL_NUM") or 0)
        red = (r.get("RATING_REDUCE_NUM") or 0)
        sale = (r.get("RATING_SALE_NUM") or 0)
        return {
            "code": code, "name": r.get("SECURITY_NAME_ABBR"),
            "org_num": org, "buy": buy, "add": add, "neutral": neu,
            "reduce": red, "sale": sale,
            "buy_ratio": round((buy + add) / org, 3) if org else None,
            "eps_cur": round(cur["eps"], 3) if cur else None,
            "eps_cur_year": cur["year"] if cur else None,
            "eps_next": round(nxt["eps"], 3) if nxt else None,
            "eps_next_year": nxt["year"] if nxt else None,
            "eps_growth": round(g, 3) if g is not None else None,
            "years": years,
        }
    except Exception:
        return None


def consensus_batch(codes):
    """批量一致预期，带本地历史快照（用于计算上修/下修方向）"""
    hist = {}
    if os.path.exists(CONS_PATH):
        try:
            with open(CONS_PATH, encoding="utf-8") as f:
                hist = json.load(f)
        except Exception:
            hist = {}
    out, today = {}, time.strftime("%Y-%m-%d")
    for c in codes:
        d = consensus(c)
        if d:
            out[c] = d
        time.sleep(0.08)
    # 追加今日快照
    snap = hist.get("_snapshots", {})
    snap[today] = {c: {"eps_cur": d.get("eps_cur"), "eps_next": d.get("eps_next"),
                       "org_num": d.get("org_num"), "buy_ratio": d.get("buy_ratio")}
                   for c, d in out.items()}
    # 只保留最近 60 天
    keys = sorted(snap.keys())[-60:]
    hist["_snapshots"] = {k: snap[k] for k in keys}
    with open(CONS_PATH, "w", encoding="utf-8") as f:
        json.dump(hist, f, ensure_ascii=False)
    return out, hist.get("_snapshots", {})


# ---------------- 特征计算 ----------------

def mean(xs):
    return sum(xs) / len(xs) if xs else 0.0


def std(xs):
    if len(xs) < 2:
        return 0.0
    m = mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def percentile_rank(series, v):
    if not series:
        return 0.5
    return sum(1 for x in series if x <= v) / len(series)


def ols_slope(xs, ys):
    """返回 (slope, t值, r2)"""
    n = len(xs)
    if n < 3:
        return 0.0, 0.0, 0.0
    mx, my = mean(xs), mean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    if sxx == 0:
        return 0.0, 0.0, 0.0
    b = sxy / sxx
    a = my - b * mx
    resid = [y - (a + b * x) for x, y in zip(xs, ys)]
    sse = sum(r * r for r in resid)
    sst = sum((y - my) ** 2 for y in ys)
    r2 = 1 - sse / sst if sst else 0.0
    se = math.sqrt(sse / (n - 2) / sxx) if n > 2 and sxx else 0.0
    t = b / se if se else 0.0
    return b, t, r2


def fwd_ret(closes, i, h):
    if i + h >= len(closes):
        return None
    return closes[i + h] / closes[i] - 1


def mean_reversion(closes, win=20, horizon=4):
    zs, rs = [], []
    for i in range(win, len(closes) - horizon):
        seg = closes[i - win:i]
        m, s = mean(seg), std(seg)
        if s <= 0:
            continue
        z = (closes[i] - m) / s
        r = fwd_ret(closes, i, horizon)
        if r is None:
            continue
        zs.append(z)
        rs.append(r)
    b, t, r2 = ols_slope(zs, rs)
    return {"beta": round(b, 4), "t": round(t, 2), "r2": round(r2, 3), "n": len(zs)}


def variance_ratio(closes, q=5):
    rets = []
    for i in range(1, len(closes)):
        a, b = closes[i - 1], closes[i]
        if a > 0 and b > 0:
            rets.append(math.log(b / a))
    if len(rets) < q * 3:
        return None
    v1 = std(rets) ** 2
    if v1 <= 0:
        return None
    agg = [sum(rets[i:i + q]) for i in range(0, len(rets) - q + 1, q)]
    vq = std(agg) ** 2
    vr = vq / (q * v1) if v1 else None
    return round(vr, 3) if vr else None


def rolling_range(closes, win=52):
    if len(closes) < win:
        return None
    widths, pos = [], []
    for i in range(win, len(closes) + 1):
        seg = closes[i - win:i]
        lo, hi = min(seg), max(seg)
        if lo <= 0:
            continue
        widths.append((hi - lo) / lo)
        pos.append((closes[i - 1] - lo) / (hi - lo) if hi > lo else 0.5)
    if not widths:
        return None
    return {
        "width_median": round(sorted(widths)[len(widths) // 2], 3),
        "width_now": round(widths[-1], 3),
        "pos_now": round(pos[-1], 3),
        "hi52": round(max(closes[-win:]), 2),
        "lo52": round(min(closes[-win:]), 2),
    }


def trend_strength(closes, win=52):
    mids = []
    for i in range(win, len(closes) + 1):
        seg = closes[i - win:i]
        mids.append((max(seg) + min(seg)) / 2)
    if len(mids) < 12:
        return None
    base = mids[-53] if len(mids) >= 53 else mids[0]
    drift_1y = (mids[-1] / base - 1) if base > 0 else 0.0
    b, t, _ = ols_slope(list(range(len(mids))), mids)
    return {"mid_drift_1y": round(drift_1y, 3), "mid_slope_per_week": round(b, 2),
            "t": round(t, 2), "mid_now": round(mids[-1], 2)}


def analyze(code, name=None, beg="20170101", ttl=3600 * 12):
    d = get_kline(code, klt=102, fqt=1, beg=beg, ttl=ttl)
    if not d or len(d["rows"]) < 60:
        return None
    rows = [r for r in d["rows"] if r["close"] >= 1.0 and r["open"] >= 1.0]
    if len(rows) < 60:
        return None
    closes = [r["close"] for r in rows]
    rets = []
    for i in range(1, len(closes)):
        ch = closes[i] / closes[i - 1] - 1
        rets.append(max(-0.55, min(0.55, ch)))
    ann_vol = std(rets) * math.sqrt(52)
    cur = closes[-1]
    return {
        "code": code, "name": name or d.get("name"),
        "bars": len(rows), "start": rows[0]["date"], "last": rows[-1]["date"],
        "price": round(cur, 2), "ann_vol": round(ann_vol, 3),
        "pos_all": round(percentile_rank(sorted(closes), cur), 3),
        "mr4": mean_reversion(closes, 20, 4),
        "mr12": mean_reversion(closes, 20, 12),
        "vr5": variance_ratio(closes, 5),
        "range52": rolling_range(closes, 52),
        "trend52": trend_strength(closes, 52),
        "high_all": round(max(closes), 2), "low_all": round(min(closes), 2),
        "closes": [round(x, 2) for x in closes[-120:]],  # 供图表用
    }


def commodity_metrics(key, bars=250):
    """商品主力连续：价格、动量、分位、波动"""
    d = commodity_kline(key)
    if not d or len(d["rows"]) < 40:
        return None
    rows = [r for r in d["rows"] if r["close"] > 0]
    closes = [r["close"] for r in rows]
    cur = closes[-1]
    n = len(closes)
    def ret(k):
        return round(closes[-1] / closes[-1 - k] - 1, 3) if n > k else None
    win = closes[-bars:] if n > bars else closes
    rets = [closes[i] / closes[i - 1] - 1 for i in range(max(1, n - 120), n)]
    return {
        "key": key, "name": d["name"], "unit": d["unit"],
        "price": round(cur, 2), "last": rows[-1]["date"],
        "ret5": ret(5), "ret20": ret(20), "ret60": ret(60), "ret250": ret(250),
        "pos250": round(percentile_rank(sorted(win), cur), 3),
        "ann_vol": round(std(rets) * math.sqrt(250), 3) if rets else None,
        "ma20_gap": round(cur / mean(closes[-20:]) - 1, 3) if n >= 20 else None,
        "ma60_gap": round(cur / mean(closes[-60:]) - 1, 3) if n >= 60 else None,
    }


def corr(xs, ys):
    n = min(len(xs), len(ys))
    if n < 5:
        return 0.0
    xs, ys = xs[-n:], ys[-n:]
    mx, my = mean(xs), mean(ys)
    sx, sy = std(xs), std(ys)
    if sx == 0 or sy == 0:
        return 0.0
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / ((n - 1) * sx * sy)


def beta_vs(code, drv_key, win=52):
    """个股周收益对商品周收益的 beta 与相关"""
    d = get_kline(code, klt=102, fqt=1)
    c = commodity_kline(drv_key, klt=102, beg="20200101")
    if not d or not c:
        return None
    sret, cret = {}, {}
    sr = d["rows"]
    for i in range(1, len(sr)):
        if sr[i - 1]["close"] >= 1.0 and sr[i]["close"] >= 1.0:
            sret[sr[i]["date"]] = sr[i]["close"] / sr[i - 1]["close"] - 1
    cr = c["rows"]
    for i in range(1, len(cr)):
        if cr[i - 1]["close"] > 0 and cr[i]["close"] > 0:
            cret[cr[i]["date"]] = cr[i]["close"] / cr[i - 1]["close"] - 1
    keys = sorted(set(sret) & set(cret))[-win:]
    if len(keys) < 20:
        return None
    xs = [cret[k] for k in keys]
    ys = [sret[k] for k in keys]
    b, t, r2 = ols_slope(xs, ys)
    return {"beta": round(b, 3), "t": round(t, 2), "r2": round(r2, 3),
            "corr": round(corr(xs, ys), 3), "n": len(keys)}


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(commodity_metrics("ps"), ensure_ascii=False, indent=1))
    print(json.dumps(consensus("688111"), ensure_ascii=False, indent=1))
