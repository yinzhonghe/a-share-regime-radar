"""每日规律监测 v2：位置 + 商品驱动 + 一致预期 -> 分级 -> 日报 + 看板数据

用法：
  python monitor_v2.py close   # 收盘版（15:00 定时任务）
  python monitor_v2.py pre     # 盘前版（08:00 定时任务）

分级口径（基于 2023-24 拟合 / 2025-26 样本外验证的结论）：
  陷阱   价格 52 周低分位(<25%) 且 驱动仍向下   —— 样本外平均跑输自身基准 2.2pp
  观察   价格低分位 且 驱动向上/未知            —— 跑平基准，不构成买入理由
  预警   中轴年漂移 < -30%，或高位(>80%) 且驱动向下
  高位   价格 > 80% 分位，驱动未转弱
  正常   其余
"""
import json
import os
import sys
import time
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import arb_lib as A
import lead as L
from pool150 import POOL150, TYPE_META

BASE = A.BASE
REPORT_DIR = os.path.join(BASE, "reports")
DASH_DIR = os.path.join(BASE, "dashboard")
DASH_JSON = os.path.join(DASH_DIR, "dashboard.json")
DASH_JS = os.path.join(DASH_DIR, "dashboard_data.js")
SNAP = os.path.join(BASE, "data", "snapshot150.json")

LEVEL_ORDER = ["破位", "陷阱", "预警", "观察", "高位", "正常"]


def driver_info(key):
    """商品驱动状态"""
    if key in A.COMMODITIES:
        m = A.commodity_metrics(key)
        if not m:
            return {"name": A.COMMODITIES[key][0], "state": "取数失败", "dir": None}
        r20 = m.get("ret20")
        d = 0
        if r20 is not None:
            if r20 > 0.02:
                d = 1
            elif r20 < -0.02:
                d = -1
        return {"name": m["name"], "price": m["price"], "unit": m["unit"],
                "ret20": r20, "ret60": m.get("ret60"), "pos250": m.get("pos250"),
                "last": m.get("last"), "dir": d,
                "state": "上行" if d > 0 else ("下行" if d < 0 else "横盘")}
    if isinstance(key, str) and key.startswith("BK"):
        m = L.board_metrics(key)
        if not m:
            return {"name": key, "state": "取数失败", "dir": None, "kind": "board"}
        r20 = m.get("ret20")
        d = 0
        if r20 is not None:
            if r20 > 0.02:
                d = 1
            elif r20 < -0.02:
                d = -1
        return {"name": m["name"], "price": m["price"], "unit": "点",
                "ret20": r20, "ret60": m.get("ret60"), "pos250": m.get("pos250"),
                "last": m.get("last"), "dir": d, "kind": "board",
                "state": "上行" if d > 0 else ("下行" if d < 0 else "横盘")}
    if key in ("dram", "panel", "coal", "freight"):
        return {"name": {"dram": "存储现货", "panel": "面板价格", "coal": "动力煤价",
                         "freight": "集运运价"}[key], "state": "未接入", "dir": None}
    return {"name": "—", "state": "无对应商品", "dir": None}


def cons_info(c):
    if not c:
        return {"state": "无覆盖", "dir": None}
    g = c.get("eps_growth")
    jump = None
    ys = c.get("years") or []
    a = next((x for x in ys if not x["est"]), None)
    if a and c.get("eps_cur") and a["eps"] > 0:
        jump = c["eps_cur"] / a["eps"] - 1
    # 当年 EPS 相对上年实际跳增 50% 以上，说明含大额非经常损益，次年"回落"是基数效应
    distorted = bool(jump and jump > 0.5)
    d = 0
    if g is not None and not distorted:
        if g > 0.15:
            d = 1
        elif g < 0:
            d = -1
    return {"state": ("预期失真" if distorted else ("上修空间" if d > 0 else ("预期下行" if d < 0 else "平稳"))),
            "dir": d, "eps_growth": g, "eps_cur": c.get("eps_cur"),
            "eps_next": c.get("eps_next"), "org": c.get("org_num"),
            "buy_ratio": c.get("buy_ratio"), "jump": round(jump, 3) if jump else None,
            "distorted": distorted}


def level_of(r, drv, cons):
    rg, tr = r["range52"], r["trend52"]
    if not rg:
        return "正常"
    pos = rg["pos_now"]
    drift = tr["mid_drift_1y"] if tr else 0.0
    width_ratio = (rg["width_now"] / rg["width_median"]) if rg["width_median"] else 1.0
    d = drv.get("dir") if drv.get("dir") is not None else (cons.get("dir") if cons else None)
    if pos <= 0.25:
        # 区间显著扩张 = 在跌破箱体，属趋势下跌，与"箱体下沿"是两回事
        if width_ratio > 1.6 and drift > 0.15:
            return "破位"
        if d == -1:
            return "陷阱"
        return "观察"
    if pos >= 0.80:
        if d == -1 or drift < -0.30:
            return "预警"
        return "高位"
    if drift < -0.30:
        return "预警"
    return "正常"


def rets_of(rows):
    out = {}
    for i in range(1, len(rows)):
        p0, p1 = rows[i - 1]["close"], rows[i]["close"]
        if p0 > 0 and p1 > 0:
            out[rows[i]["date"]] = p1 / p0 - 1
    return out


def hist_events(srows, drows, limit=7, min_date="20210101"):
    """历史上波动最大的几周，附同期驱动变化，用于解释涨跌

    只取 2021 年以后：更早的前复权价格会被压缩到 1 元以下，产生假涨跌幅；
    商品周线从 2020 年起，再往前也没有驱动数据可比。
    """
    if not srows:
        return []
    sr = rets_of(srows)
    dr = rets_of(drows) if drows else {}
    dates = [r["date"] for r in srows if r["date"] >= min_date and r["close"] >= 1.0]
    if dr:
        dates = [d for d in dates if d in dr]
    if not dates:
        return []
    items = []
    px = {r["date"]: r["close"] for r in srows}
    poss = rolling_pos([r0["close"] for r0 in srows])
    pdate = {srows[i]["date"]: poss[i] for i in range(len(srows))}
    for dt in dates:
        r = sr.get(dt)
        if r is None:
            continue
        dv = dr.get(dt)
        if dv is None:
            note = "同期无驱动数据"
        elif abs(dv) >= 0.012 and abs(dv) >= abs(r) * 0.45 and (dv > 0) == (r > 0):
            note = "驱动主导，同向且幅度接近"
        elif abs(dv) >= 0.012 and (dv > 0) != (r > 0):
            note = "与驱动背离，属个股自身因素"
        else:
            note = "驱动几乎没动，属个股或板块事件"
        items.append({"d": dt, "pct": round(r, 4), "px": round(px[dt], 2),
                      "drv": round(dv, 4) if dv is not None else None, "note": note,
                      "pos": round(pdate[dt], 3) if pdate.get(dt) is not None else None})
    items.sort(key=lambda x: -abs(x["pct"]))
    picked = items[:limit]
    picked.sort(key=lambda x: x["d"])
    return picked


def verdict_of(s):
    """把位置、驱动、相关性合成一个可执行的结论"""
    pos = s.get("pos")
    drift = s.get("drift") or 0.0
    drv = s.get("driver") or {}
    cons = s.get("cons") or {}
    c = (s.get("corr") or {}).get("corr") if s.get("corr") else None
    w, wm = s.get("width"), s.get("width_med")
    wr = (w / wm) if (w and wm and wm > 0) else 1.0
    d = drv.get("dir")
    if d is None:
        d = cons.get("dir")
    if pos is None:
        return {"tag": "无数据", "sub": "样本不足", "tone": "norm",
                "why": "历史样本不足以判断区间位置。"}
    weak = c is not None and c < 0.30
    if pos <= 0.25:
        if wr > 1.6 and drift > 0.15:
            return {"tag": "回避", "sub": "破位下跌", "tone": "brk",
                    "why": "区间在扩张、中轴仍在高位，这是趋势下跌的新低而不是箱体下沿，接下去多半还有一段。"}
        if d == -1:
            return {"tag": "回避", "sub": "价值陷阱", "tone": "trap",
                    "why": "低位但驱动仍在恶化。样本外这类形态 8 周相对该股自身基准平均跑输 2.2pp，是亏钱的主要来源。"}
        if d == 1 and c is not None and c >= 0.50:
            return {"tag": "可试探", "sub": "低位+驱动向上", "tone": "buy",
                    "why": "位置便宜、驱动向上、相关性够强，三个条件同时成立。但样本外这类只跑平基准，只能小仓位试探，别当重仓依据。"}
        if weak:
            return {"tag": "观望", "sub": "驱动解释力弱", "tone": "obs",
                    "why": f"相关性只有 {c:.2f}，驱动读数基本解释不了它的走势，这一档只能按位置信号看，不加仓。"}
        return {"tag": "观望", "sub": "驱动未确认", "tone": "obs",
                "why": "位置便宜但驱动没给出方向，样本外这一档只是跑平基准，等驱动确认再动。"}
    if pos >= 0.80:
        if d == -1 or drift < -0.30:
            return {"tag": "减仓", "sub": "高位+驱动转弱", "tone": "high",
                    "why": "已经在区间上沿，同时驱动转弱或中轴下移，回撤风险大于继续上行空间。"}
        return {"tag": "勿追高", "sub": "区间上沿", "tone": "high",
                "why": "位置在 52 周高位，驱动还没转弱，但继续追的赔率不好，等回落。"}
    if drift < -0.30:
        return {"tag": "减仓", "sub": "中轴下移", "tone": "warn",
                "why": "中轴一年下移超过 30%，整个价格中枢在下台阶，不属于正常波动。"}
    return {"tag": "无信号", "sub": "区间中部", "tone": "norm",
            "why": "位置在区间中部，驱动也没有明确方向，不构成操作窗口。"}


def rolling_pos(closes, win=52):
    out = []
    for i in range(len(closes)):
        if i < win - 1:
            out.append(None)
            continue
        w = closes[i - win + 1:i + 1]
        lo, hi = min(w), max(w)
        out.append((closes[i] - lo) / (hi - lo) if hi > lo else 0.5)
    return out


def own_ledger(srows, drows=None, lo_th=0.25, hold=8):
    """它自己的账本：历史上每次跌到这个低位后，8 周到底涨了还是跌了"""
    if not srows or len(srows) < 80:
        return None
    closes = [r["close"] for r in srows]
    dates = [r["date"] for r in srows]
    poss = rolling_pos(closes)
    dmap = {}
    if drows:
        dc = [x["close"] for x in drows]
        dd = [x["date"] for x in drows]
        for i in range(20, len(dc)):
            if dc[i - 20] > 0:
                dmap[dd[i]] = dc[i] / dc[i - 20] - 1
    segs, prev = [], False
    for i, p in enumerate(poss):
        low = p is not None and p <= lo_th
        if low and not prev:
            segs.append(i)
        prev = low
    recs = []
    for i in segs:
        if i + hold >= len(closes) or closes[i] < 1.0:
            continue
        recs.append({"d": dates[i], "ret": closes[i + hold] / closes[i] - 1,
                     "dv": dmap.get(dates[i]) if dmap else None})
    if not recs:
        return None
    rets = sorted(r["ret"] for r in recs)
    n = len(rets)
    med = rets[n // 2] if n % 2 == 1 else (rets[n // 2 - 1] + rets[n // 2]) / 2
    up = [r for r in recs if r["dv"] is not None and r["dv"] > 0]
    dn = [r for r in recs if r["dv"] is not None and r["dv"] <= 0]

    def agg(rs):
        if not rs:
            return None
        return {"n": len(rs),
                "avg": round(sum(x["ret"] for x in rs) / len(rs), 4),
                "win": round(sum(1 for x in rs if x["ret"] > 0) / len(rs), 2)}

    best = max(recs, key=lambda x: x["ret"])
    worst = min(recs, key=lambda x: x["ret"])
    return {"n": n, "win": round(sum(1 for x in recs if x["ret"] > 0) / n, 2),
            "avg": round(sum(x["ret"] for x in recs) / n, 4), "med": round(med, 4),
            "best": {"d": best["d"], "ret": round(best["ret"], 4)},
            "worst": {"d": worst["d"], "ret": round(worst["ret"], 4)},
            "drv_up": agg(up), "drv_dn": agg(dn), "hold": hold, "lo_th": lo_th}


def path_of(s):
    """按这只票自己的价位，给出 if-then 操作路径"""
    lo, hi, px = s.get("lo52"), s.get("hi52"), s.get("price")
    if not lo or not hi or lo <= 0:
        return []
    rng = hi - lo
    p25 = lo + 0.25 * rng
    mid = lo + 0.50 * rng
    p80 = lo + 0.80 * rng
    stop = lo * 0.97
    wm = s.get("width_med")
    tag = (s.get("verdict") or {}).get("tag")
    sub = (s.get("verdict") or {}).get("sub")
    if tag == "可试探":
        wv = (s.get("vol") or 0.40) / 7.21
        sp = max(0.06, min(0.18, 1.6 * wv))
        struct_stop = lo * 0.97
        vol_stop = px * (1 - sp)
        if struct_stop >= vol_stop:
            stop_px, stop_txt = struct_stop, "52 周低点下方 3%，箱底失守"
        else:
            stop_px, stop_txt = vol_stop, f"约 -{sp * 100:.0f}%，按它自身波动率定的止损"
        return [
            {"k": f"现价 {px:.2f} 到 {p25:.2f} 元之间", "v": "分批建首仓，单只不超过总仓位 5%——这类样本外只是跑平基准，不是重仓依据"},
            {"k": f"跌破 {stop_px:.2f} 元（{stop_txt}）", "v": "清掉，别扛"},
            {"k": f"反弹到 {mid:.2f} 元（区间中轴）", "v": "到了先减一半，这是目标位不是止损位"},
            {"k": "驱动 20 日转为 -2% 以下", "v": "先减一半，并把止损上移到成本价，保本优先"},
        ]
    if tag == "观望" and sub == "驱动解释力弱":
        return [
            {"k": f"价格跌到 {p25:.2f} 元以下", "v": "仍然只能看不能买，驱动解释不了它，位置信号本身不成立"},
            {"k": f"相关回到 0.50 以上、同时驱动 20 日转正", "v": "这时才升级为可试探，才建首仓"},
            {"k": f"跌破 {stop:.2f} 元", "v": "移出观察池，那是破位不是箱底"},
        ]
    if tag == "观望":
        return [
            {"k": f"驱动 20 日涨跌幅转正（超过 +2%）", "v": "升级为可试探，在 {:.2f} 元以下建首仓".format(p25)},
            {"k": "驱动继续为负或没方向", "v": "不动，便宜不是买入理由"},
            {"k": f"跌破 {stop:.2f} 元", "v": "移出观察池，等区间重新收窄"},
        ]
    if tag == "回避" and sub == "价值陷阱":
        return [
            {"k": "现在", "v": "不接。历史上这类低位+驱动向下的形态，8 周平均跑输它自己的长期收益 2.2pp"},
            {"k": f"已经持有：反弹到 {mid:.2f} 元（中轴）", "v": "减掉，别等回到成本"},
            {"k": f"重新看的条件：驱动 20 日转正、且价格站上 {mid:.2f} 元", "v": "两个同时成立才重新评估，只满足一个不算"},
        ]
    if tag == "回避" and sub == "破位下跌":
        ww = f"周振幅回到 {wm:.2f} 元附近" if wm else "区间重新收窄"
        return [
            {"k": "现在", "v": "不接。区间仍在扩张，这是趋势下跌的新低，不是箱体下沿"},
            {"k": f"等{ww}、并且价格不再创新低", "v": "才具备重新观察的资格"},
            {"k": f"重新看的条件：站上 {mid:.2f} 元、且驱动转正", "v": "在此之前任何反弹都只是反抽"},
        ]
    if tag == "减仓" and sub == "高位+驱动转弱":
        return [
            {"k": f"现价 {px:.2f} 元附近", "v": "减到三成以下，高位叠加驱动转弱是回撤高发区"},
            {"k": f"跌破 {mid:.2f} 元（中轴）", "v": "清掉剩余，中轴失守说明中枢下移"},
            {"k": f"驱动重新转正、且价格回到 {p80:.2f} 元以上", "v": "才考虑加回"},
        ]
    if tag == "减仓":
        return [
            {"k": f"反弹到 {mid:.2f} 元（中轴）", "v": "借反弹减仓，中轴一年下移超三成，属于下台阶"},
            {"k": f"跌破 {lo:.2f} 元（52 周低点）", "v": "清掉，别在下台阶里补仓"},
            {"k": "中轴漂移回到 0 以上", "v": "再重新评估，那才是趋势修复"},
        ]
    if tag == "勿追高":
        return [
            {"k": f"现价 {px:.2f} 元（区间上沿 {p80:.2f} 元以上）", "v": "不追，方向没错但赔率差"},
            {"k": f"回落到 {mid:.2f} 元以下", "v": "再考虑接，回到中轴才有安全边际"},
            {"k": f"持有者：{hi:.2f} 元附近（前高）", "v": "减一部分，把仓位降到可承受回撤的水平"},
        ]
    return [
            {"k": f"现在（区间 {lo:.2f}–{hi:.2f} 元的中部）", "v": "不动，中部既不是买点也不是卖点"},
            {"k": f"跌到 {p25:.2f} 元以下、且驱动转正", "v": "才进入可试探区间"},
            {"k": f"涨到 {p80:.2f} 元以上、且驱动转弱", "v": "才进入减仓区间"},
        ]


def explain_of(s, led):
    """把上位规律、它自己的历史、操作路径拼成一段只属于这只票的解释"""
    typ = s.get("type")
    tn = s.get("type_name") or typ
    drvn = (s.get("driver") or {}).get("name") or "驱动"
    kind = (s.get("driver") or {}).get("kind")
    co = s.get("corr") or {}
    c = co.get("corr")
    lag = co.get("lag")
    lagl = co.get("lag_label")
    ref = s.get("corr_ref") or {}
    stt = (s.get("cons") or {}).get("state") or "未知"
    if typ == "T4":
        fit = (f"它的驱动是业绩预期本身：分析师上修 EPS 时股价先动，财报只是结算日。"
               f"一致预期只有当期快照、没有历史序列，所以算不出相关性，这一栏对它本来就是空的；"
               f"判断依据是预期方向（当前{stt}）+ 位置。")
        if ref.get("corr") is not None:
            fit += f" 背景参考：它与{ref.get('nm') or '所属行业'}板块的相关是 {ref['corr']:.2f}，这只是行业共振，不代表业绩。"
    elif typ == "T5":
        fit = ("这类是事件驱动（分红、政策、指数纳入、牌照、重组），事件本身不可预测，也没有连续的驱动序列，"
               "所以不计算相关性；对它来说位置和估值分位比产业变量更重要。")
    elif typ == "T6":
        fit = ("这类是估值锚和筹码主导，业绩弹性小，没有可用的连续驱动序列；"
               "它的位置信号（估值分位、股息率、筹码）比任何驱动力都可靠。")
    elif kind == "none" or c is None:
        fit = f"它没有可用的上位驱动，{tn}那套机制在它身上无从验证，只能按位置和它自己的节奏看。"
    elif c >= 0.60:
        fit = f"这段时间它基本跟着{drvn}走（相关 {c:.2f}），{tn}这套机制在它身上成立，驱动给的方向可以当作它的方向。"
    elif c >= 0.30:
        fit = f"贴合度中等（相关 {c:.2f}），{drvn}只能解释它一部分走势，另一半取决于公司经营和筹码，驱动向上不等于它一定涨。"
    else:
        fit = f"贴合度很弱（相关 {c:.2f}），{tn}这套规律在它身上基本失效——它的涨跌更多由自身因素决定，别用{drvn}给它定方向。"
    if lag and lag != 0 and lagl:
        fit += f" 领先滞后是 {lagl}，它属于这一类里的少数例外。"
    if led and led["n"] >= 4:
        bk = int(round(led["win"] * led["n"]))
        own = (f"它自己历史上跌到 25% 分位以下共 {led['n']} 次，8 周后 {bk} 次上涨，"
               f"平均 {led['avg'] * 100:+.1f}%、中位 {led['med'] * 100:+.1f}%；"
               f"最好的一次是 {led['best']['d']} 之后 {led['best']['ret'] * 100:+.0f}%，"
               f"最差是 {led['worst']['d']} 之后 {led['worst']['ret'] * 100:+.0f}%。")
        u, dn = led.get("drv_up"), led.get("drv_dn")
        if u and dn:
            own += (f" 分层看：低位且驱动向上 {u['n']} 次，平均 {u['avg'] * 100:+.1f}%；"
                    f"低位但驱动向下 {dn['n']} 次，平均 {dn['avg'] * 100:+.1f}%。")
            if u["n"] >= 2 and dn["n"] >= 2:
                gap = u["avg"] - dn["avg"]
                if gap >= 0.05:
                    own += f" 两组差 {gap * 100:.0f}pp，说明“低位+驱动向上”这个组合在它身上确实更好。"
                elif gap <= -0.05:
                    own += (" 但在它身上驱动向下时反而涨得更多（多为跌深反弹），"
                            "说明驱动方向对它低位后的涨幅没有预测力，这个组合信号对它无效。")
                else:
                    own += " 两组差距不大，驱动方向对它低位后的表现没有明显区分力。"
        if led["win"] < 0.5 and led["avg"] < 0:
            if u and dn and u["n"] >= 2 and dn["n"] >= 2 and (u["avg"] - dn["avg"]) >= 0.05:
                own += " 单看位置不够（它自己的低位胜率不到一半），必须叠加“驱动向上”这一条才成立。"
            else:
                own += " 它自己的低位胜率不到一半、平均还是负的，别只看位置就买。"
    elif led:
        own = f"它历史上跌到这个低位的次数只有 {led['n']} 次，样本太少，不能当统计结论用，只能当参考。"
    else:
        own = "它的周线历史不足以做低位统计。"
    hs = s.get("hist") or []
    rhythm = ""
    if hs:
        nd = sum(1 for h in hs if h["note"].startswith("驱动主导"))
        ni = sum(1 for h in hs if ("背离" in h["note"] or "个股" in h["note"]))
        big = max(hs, key=lambda x: abs(x["pct"]))
        if all(h["note"] == "同期无驱动数据" for h in hs):
            rhythm = (f"它最近 {len(hs)} 次大波动都没有可比的驱动序列（这类驱动只有当期快照、没有历史K线），"
                      f"所以只能结合当时的位置和公司自身事件理解；幅度最大的一次是 {big['d']} 的 {big['pct'] * 100:+.0f}%。")
        else:
            rhythm = (f"最近 {len(hs)} 次大波动里，{nd} 次由{drvn}推动、{ni} 次是个股自身事件；"
                      f"幅度最大的一次是 {big['d']} 的 {big['pct'] * 100:+.0f}%。")
            if nd == 0 and c is not None and c >= 0.30:
                rhythm += f" 也就是说极端周由它自己的事触发，但中期方向仍与{drvn}同向。"
    return {"fit": fit, "own": own, "rhythm": rhythm, "path": path_of(s)}


def collect(mode="close"):
    t0 = time.time()
    idx = A.index_quote()
    bond_med, bond_n = get_bond_median()

    # 商品面板展示全部品种（池内用到的排在说明里即可）
    used = sorted(A.COMMODITIES.keys())
    cmds = {}
    for k in used:
        try:
            m = A.commodity_metrics(k)
        except Exception as e:
            print("[commodity] 跳过", k, e)
            m = None
        if m:
            cmds[k] = m

    # 一致预期只对需要预期的类型取
    need_cons = [c for c, v in POOL150.items() if v[2] in ("cons",) or v[1] in ("T4", "T6")]
    cons_all, cons_snap = A.consensus_batch(need_cons)

    indmap, indnames = L.industry_map(POOL150.keys())
    fxr = L.macro_rows("fx")
    rtr = L.macro_rows("rate")

    stocks, failed = [], []
    for code, meta in POOL150.items():
        name, typ, drvkey, note = meta
        try:
            r = A.analyze(code, name)
            if not r:
                failed.append(name)
                continue
            kind, eff, label = L.resolve(code, drvkey, indmap)
            if kind == "none":
                drv = {"name": "—", "state": "无连续驱动", "dir": None}
            elif kind == "cons":
                drv = {"name": "一致预期", "state": "业绩预期", "dir": None, "price": None}
            else:
                drv = driver_info(eff)
            drv["kind"], drv["label"] = kind, label
            ps = None
            drows = None
            if kind in ("commodity", "board"):
                drows = L.drv_weekly(eff)
                if drows:
                    srows = (A.get_kline(code, 102, 1) or {}).get("rows")
                    if srows:
                        ps = L.pair_stats(srows, drows)
                        ll = L.lead_lag(srows, drows)
                        if ps and ll:
                            ps["lag"] = ll["lag"]
                            ps["lag_corr"] = ll["lag_corr"]
                            ps["lag_label"] = ll["label"]
            cons = cons_info(cons_all.get(code)) if (drvkey == "cons" or typ in ("T4", "T6")) else {"state": "—", "dir": None}
            if kind == "cons":
                drv["state"] = cons.get("state") or "业绩预期"
                drv["dir"] = cons.get("dir")
            lv = level_of(r, drv, cons)
            rg, tr = r["range52"], r["trend52"]
            srows = (A.get_kline(code, 102, 1) or {}).get("rows")
            ref = None
            if kind == "cons" and srows:
                bk = indmap.get(code)
                if bk:
                    drows2 = L.drv_weekly(bk)
                    if drows2:
                        st = L.pair_stats(srows, drows2)
                        if st:
                            ref = {"corr": st["corr"], "nm": indnames.get(code) or "所属行业"}
            mac = {}
            if srows:
                for mk, mrows in (("fx", fxr), ("rate", rtr)):
                    if mrows:
                        st = L.pair_stats(srows, mrows)
                        if st:
                            mac[mk] = {"corr": st["corr"], "d": st.get("d_corr")}
            s = {
                "code": code, "name": name, "type": typ, "type_name": TYPE_META[typ][0],
                "note": note, "price": r["price"], "pos": rg["pos_now"] if rg else None,
                "lo52": rg["lo52"] if rg else None, "hi52": rg["hi52"] if rg else None,
                "width": rg["width_now"] if rg else None,
                "width_med": rg["width_median"] if rg else None,
                "drift": tr["mid_drift_1y"] if tr else None,
                "t": r["mr12"]["t"], "vr": r["vr5"], "vol": r["ann_vol"],
                "level": lv, "driver": drv, "cons": cons, "corr": ps,
                "corr_ref": ref,
                "last": r["last"], "closes": r["closes"][-60:],
                "drv_closes": [round(x["close"], 2) for x in drows[-60:]] if drows else None,
                "hist": hist_events(srows, drows, 7) if srows else [],
                "macro": mac,
            }
            s["verdict"] = verdict_of(s)
            s["explain"] = explain_of(s, own_ledger(srows, drows) if srows else None)
            stocks.append(s)
        except Exception as e:
            failed.append(f"{name}({e})")

    stats = Counter(s["level"] for s in stocks)
    low_n = sum(1 for s in stocks if s["pos"] is not None and s["pos"] <= 0.25)
    cors = [s["corr"] for s in stocks if s.get("corr")]
    corr_summary = {
        "n": len(cors),
        "avg": round(sum(c["corr"] for c in cors) / len(cors), 3) if cors else None,
        "strong": sum(1 for c in cors if c["corr"] >= 0.6),
        "weak": sum(1 for c in cors if c["corr"] < 0.3),
        "rising": sum(1 for c in cors if (c.get("d_corr") or 0) >= 0.1),
        "fading": sum(1 for c in cors if (c.get("d_corr") or 0) <= -0.1),
    }
    by_type = {}
    for t in TYPE_META:
        sub = [s for s in stocks if s["type"] == t]
        by_type[t] = {"name": TYPE_META[t][0], "n": len(sub),
                      "levels": dict(Counter(x["level"] for x in sub))}

    prev = {}
    if os.path.exists(SNAP):
        try:
            with open(SNAP, encoding="utf-8") as f:
                prev = {x["code"]: x for x in json.load(f)}
        except Exception:
            prev = {}
    changes = []
    for s in stocks:
        o = prev.get(s["code"])
        if o and o.get("level") != s["level"]:
            changes.append({"name": s["name"], "code": s["code"],
                            "from": o.get("level"), "to": s["level"], "type": s["type"]})

    try:
        import chain as CH
        for s in stocks:
            s["ch"] = CH.for_stock(s["name"])
        chn = CH.export()
    except Exception as e:
        print("[chain] 跳过：", e)
        chn = None

    data = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "date": time.strftime("%Y-%m-%d"),
        "mode": mode,
        "market": {"indices": idx, "bond_median": bond_med, "bond_n": bond_n},
        "stats": {k: stats.get(k, 0) for k in LEVEL_ORDER},
        "total": len(stocks), "failed": failed,
        "low_share": round(low_n / len(stocks), 3) if stocks else None,
        "corr_summary": corr_summary,
        "by_type": by_type,
        "stocks": stocks,
        "chain": chn,
        "commodities": [{"key": k, **v} for k, v in sorted(cmds.items(),
                        key=lambda x: (x[1].get("ret20") is None, -(x[1].get("ret20") or 0)))],
        "consensus": [{"code": c, "name": POOL150[c][0], **cons_info(cons_all.get(c))}
                      for c in need_cons if cons_all.get(c)],
        "changes": changes,
        "themes": (lambda: (json.load(open(os.path.join(A.BASE, "data", "theme.json"), encoding="utf-8")).get("themes", [])
                            if os.path.exists(os.path.join(A.BASE, "data", "theme.json")) else []))(),
        "news": (lambda: (json.load(open(os.path.join(A.BASE, "data", "news.json"), encoding="utf-8"))
                          if os.path.exists(os.path.join(A.BASE, "data", "news.json")) else {}))(),
        "elapsed": round(time.time() - t0, 1),
    }

    with open(SNAP, "w", encoding="utf-8") as f:
        json.dump([{k: s[k] for k in ("code", "name", "level", "type", "price", "pos", "drift")}
                   for s in stocks], f, ensure_ascii=False)
    return data


def get_bond_median():
    try:
        prices = []
        for pn in range(1, 12):
            url = ("https://push2.eastmoney.com/api/qt/clist/get?"
                   f"pn={pn}&pz=100&po=1&np=1&fltt=2&invt=2&fid=f3&fs=b:MK0354"
                   "&fields=f2,f12,f14")
            d = A._get(url)
            data = d.get("data") or {}
            diff = data.get("diff") or []
            if not diff:
                break
            prices += [x["f2"] for x in diff if isinstance(x.get("f2"), (int, float)) and x["f2"] > 0]
            if len(prices) >= data.get("total", 0):
                break
        prices.sort()
        if not prices:
            return None, 0
        return round(prices[len(prices) // 2], 2), len(prices)
    except Exception:
        return None, 0


def write_dashboard_files(data):
    os.makedirs(DASH_DIR, exist_ok=True)
    with open(DASH_JSON, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    # 供 file:// 页面动态加载（绕过 CORS）
    with open(DASH_JS, "w", encoding="utf-8") as f:
        f.write("window.DASH_DATA=")
        json.dump(data, f, ensure_ascii=False)
        f.write(";\n")


def write_report(data, mode):
    os.makedirs(REPORT_DIR, exist_ok=True)
    d, st = data["date"], data["stats"]
    pre = mode == "pre"
    title = f"# 盘前简报 {d}" if pre else f"# 规律监测日报 {d}"
    L = [title, ""]
    L.append(f"样本 {data['total']} 只（{len(TYPE_META)} 类规律），失败 {len(data['failed'])} 只，"
             f"耗时 {data['elapsed']}s。数据截至最新周K。")
    L.append(f"分级：破位 {st['破位']}、陷阱 {st['陷阱']}、预警 {st['预警']}、"
             f"观察 {st['观察']}、高位 {st['高位']}、正常 {st['正常']}。")
    L.append("")

    if data["changes"]:
        L.append("## 状态变化（对比上一交易日）")
        L.append("| 名称 | 代码 | 类型 | 变化 |")
        L.append("|---|---|---|---|")
        for c in data["changes"]:
            L.append(f"| {c['name']} | {c['code']} | {c['type']} | {c['from']} → **{c['to']}** |")
        L.append("")

    brk = [s for s in data["stocks"] if s["level"] == "破位"]
    L.append("## 〇、破位区（跌破箱体 + 区间扩张 + 中轴仍在高位）")
    if brk:
        L.append("这一组不是箱体下沿，而是趋势下跌途中的新低；中轴尚未下移，说明下跌才刚开始。")
        L.append("")
        L.append("| 名称 | 代码 | 类型 | 现价 | 区间位置 | 区间扩张 | 中轴年漂移 | 驱动 |")
        L.append("|---|---|---|---|---|---|---|---|")
        for s in sorted(brk, key=lambda x: -(x["drift"] or 0))[:15]:
            wr = (s["width"] / s["width_med"]) if (s.get("width") and s.get("width_med")) else None
            wrs = f"{wr*100:.0f}%" if wr else "—"
            L.append(f"| {s['name']} | {s['code']} | {s['type']} | {s['price']} | "
                     f"{s['pos']*100:.0f}% | {wrs} | {s['drift']*100:+.0f}% | {s['driver'].get('state','—')} |")
    else:
        L.append("今日无。")
    L.append("")
    trap = [s for s in data["stocks"] if s["level"] == "陷阱"]
    L.append("## 一、陷阱区（低位 + 驱动仍在恶化）")
    if trap:
        L.append("样本外统计：这类形态未来 8 周相对该股自身基准平均跑输 2.2pp，是主要亏损来源。")
        L.append("")
        L.append("| 名称 | 代码 | 类型 | 现价 | 区间位置 | 中轴年漂移 | 驱动 | 驱动值 |")
        L.append("|---|---|---|---|---|---|---|---|")
        for s in sorted(trap, key=lambda x: x["pos"]):
            dr = s["driver"]
            dv = ""
            if dr.get("price"):
                dv = f"{dr['price']} ({dr['ret20']*100:+.1f}% 20日)" if dr.get("ret20") is not None else str(dr["price"])
            elif s["cons"].get("eps_growth"):
                dv = f"EPS增速 {s['cons']['eps_growth']*100:+.0f}%"
            L.append(f"| {s['name']} | {s['code']} | {s['type']} | {s['price']} | "
                     f"{s['pos']*100:.0f}% | {s['drift']*100:+.0f}% | {dr.get('name','—')} | {dv} |")
    else:
        L.append("今日无。")
    L.append("")

    obs = [s for s in data["stocks"] if s["level"] == "观察"]
    L.append("## 二、观察区（低位，驱动已转向或不适用）")
    if obs:
        L.append("注意：样本外检验显示这一组只跑平基准，**不构成买入理由**，需等驱动持续确认。")
        L.append("")
        L.append("| 名称 | 代码 | 类型 | 现价 | 区间位置 | 中轴年漂移 | 回归t | 驱动 |")
        L.append("|---|---|---|---|---|---|---|---|")
        for s in sorted(obs, key=lambda x: x["pos"])[:20]:
            L.append(f"| {s['name']} | {s['code']} | {s['type']} | {s['price']} | "
                     f"{s['pos']*100:.0f}% | {s['drift']*100:+.0f}% | {s['t']} | {s['driver'].get('state','—')} |")
        if len(obs) > 20:
            L.append(f"\n（共 {len(obs)} 只，仅列前 20）")
    else:
        L.append("今日无。")
    L.append("")

    warn = [s for s in data["stocks"] if s["level"] == "预警"]
    L.append("## 三、预警区（原区间可能已破坏）")
    if warn:
        L.append("| 名称 | 代码 | 类型 | 区间位置 | 中轴年漂移 | 驱动 |")
        L.append("|---|---|---|---|---|---|")
        for s in sorted(warn, key=lambda x: x["drift"])[:15]:
            L.append(f"| {s['name']} | {s['code']} | {s['type']} | {s['pos']*100:.0f}% | "
                     f"{s['drift']*100:+.0f}% | {s['driver'].get('state','—')} |")
        if len(warn) > 15:
            L.append(f"\n（共 {len(warn)} 只，仅列前 15）")
    else:
        L.append("今日无。")
    L.append("")

    L.append("## 四、商品驱动面板（20 日动量排序）")
    L.append("| 品种 | 最新价 | 20日 | 60日 | 年内分位 | 状态 |")
    L.append("|---|---|---|---|---|---|")
    for c in data["commodities"][:18]:
        L.append(f"| {c['name']} | {c['price']} | {(c.get('ret20') or 0)*100:+.1f}% | "
                 f"{(c.get('ret60') or 0)*100:+.1f}% | {(c.get('pos250') or 0)*100:.0f}% | "
                 f"{'↑' if (c.get('ret20') or 0) > 0.02 else ('↓' if (c.get('ret20') or 0) < -0.02 else '—')} |")
    L.append("")

    if data["consensus"]:
        L.append("## 五、一致预期（未来年度 EPS 增速）")
        L.append("| 名称 | 代码 | 机构数 | EPS(当年) | EPS(次年) | 增速 | 跳变标记 |")
        L.append("|---|---|---|---|---|---|---|")
        cs = sorted([c for c in data["consensus"] if c.get("eps_growth") is not None],
                    key=lambda x: -(x["eps_growth"] or 0))
        for c in cs[:10]:
            flag = "⚠含非经常损益" if (c.get("jump") or 0) > 0.5 else ""
            L.append(f"| {c['name']} | {c['code']} | {c.get('org')} | {c.get('eps_cur')} | "
                     f"{c.get('eps_next')} | {c['eps_growth']*100:+.0f}% | {flag} |")
        L.append("")
        L.append("> 增速最靠前的几只不必然是机会：若 EPS 跳变标记为真，说明当年预期含大额非经常损益，"
                 "次年回落是基数效应，不是预期恶化。")
        L.append("")

    cors = [s for s in data["stocks"] if s.get("corr")]
    if cors:
        summary = data.get("corr_summary") or {}
        L.append("## 六、驱动相关性（52 周，对照前 52 周）")
        L.append(f"全池 {summary.get('n', 0)} 只有参照物，平均相关 {summary.get('avg')}；"
                 f"强相关（≥0.60）{summary.get('strong', 0)} 只，弱相关（<0.30）{summary.get('weak', 0)} 只；"
                 f"相关性走强 {summary.get('rising', 0)} 只、走弱 {summary.get('fading', 0)} 只。")
        L.append("")
        L.append("相关性低不代表标的不行，而是说驱动解释不了它——这类票的驱动读数只能当背景，分级要按位置信号单独看。")
        L.append("")
        L.append("| 名称 | 驱动参照 | 相关性 | 前52周 | 变化 | beta | t |")
        L.append("|---|---|---|---|---|---|---|")
        for s in sorted(cors, key=lambda x: -x["corr"]["corr"])[:8]:
            c = s["corr"]
            dd = c.get("d_corr")
            L.append(f"| {s['name']} | {s['driver'].get('name', '—')} | {c['corr']:.2f} | "
                     f"{c['corr_prev'] if c['corr_prev'] is not None else '—'} | "
                     f"{('%+.2f' % dd) if dd is not None else '—'} | {c['beta']} | {c['t']} |")
        L.append("")
        fade = [s for s in cors if (s["corr"].get("d_corr") or 0) <= -0.10]
        if fade:
            L.append("相关性明显走弱（驱动开始解释不了股价，规律可能正在失效）：")
            L.append("")
            L.append("| 名称 | 驱动参照 | 现在 | 前52周 | 变化 |")
            L.append("|---|---|---|---|---|")
            for s in sorted(fade, key=lambda x: x["corr"]["d_corr"])[:8]:
                c = s["corr"]
                L.append(f"| {s['name']} | {s['driver'].get('name', '—')} | {c['corr']:.2f} | "
                         f"{c['corr_prev'] if c['corr_prev'] is not None else '—'} | {c['d_corr']:+.2f} |")
            L.append("")

    th = data.get("themes") or []
    if th:
        L.append("## 七、赛道雷达（产业爆发期）")
        stale = [t for t in th if t.get("stale")]
        if stale:
            L.append(f"> 数据说明：{len(stale)} 条赛道因东财板块周线取数失败，沿用上一交易日快照（{', '.join(t['name'] for t in stale[:5])}{' 等' if len(stale) > 5 else ''}）。")
        by = {}
        for t in th:
            by.setdefault(t["phase"], []).append(t)
        for ph in ("早期", "蓄势", "启动", "主升", "过热", "回调中", "退潮", "无信号"):
            g = by.get(ph) or []
            if not g:
                continue
            L.append(f"- **{ph}**（{len(g)} 条）：" + "；".join(
                f"{t['name']}〔{t.get('action','')}〕{('·'+t['news']['label']) if t.get('news') and t['news'].get('sig',0)>=2 else ''}"
                f" 超额{t['rel60']*100:.0f}%｜动量{t['rel20']*100:.0f}%｜位置{t['pos']*100:.0f}%" for t in g))
        early = by.get("早期") or []
        L.append("- 判读：" + ("有赛道处于早期，具备提前布局条件。" if early
                             else "没有赛道处于早期或启动，当下不是布局新主线的时点；优先等「回调中」那几条动量转正再做二次上车。"))
        al = [t for t in th if t.get("alert")]
        if al:
            L.append("- ⚡ 触发：" + "；".join(
                f"{t['name']}（{t['news']['label']}，{t.get('alert_why','')}）" for t in al))
            for t in al[:3]:
                L.append(f"  - {t['name']} → {t.get('action','')}：{t.get('action_why','')}")
        bt = ([t for t in th if t.get("alert")] or th)[:4]
        if bt:
            L.append("- 向上追溯（哪一环最紧/可交易）：" + "；".join(
                f"{t['name']}→{t['top_bottle']['n']} {t['top_bottle']['score']}分"
                f"（{(t['top_bottle'].get('who') or ['—'])[0]}）" for t in bt if t.get("top_bottle")))
        nt = (data.get("news") or {}).get("items") or []
        if nt:
            L.append("- 新闻面：" + "；".join(
                f"{x['name']} {x.get('sig', 0) and 'S'+str(x.get('sig')) or x.get('signal','')}"
                f"（{x.get('what','')[:60]}）" for x in nt))
        L.append("")

    m = data["market"]
    L.append("## 八、低风险窗口")
    if m["bond_median"]:
        L.append(f"- 转债：{m['bond_n']} 只可交易，价格中位数 {m['bond_median']} 元"
                 f"（低于 110 元才进入双低有效区间）。")
    idx = m.get("indices") or []
    if idx:
        L.append("- 指数：" + "；".join(f"{x['name']} {x['pct']:+.2f}%" for x in idx if x.get("pct") is not None))
    L.append("- 新股破发率、股指基差：仍需人工或付费源，当前不输出。")
    L.append("")

    chn = data.get("chain") or {}
    top = chn.get("top") or []
    if top:
        L.append("## 九、全链瓶颈榜（跨赛道，谁在变紧）")
        L.append("- 口径：集中度 35% + 扩产周期 25% + 缺口 25% + 已涨价 15%，过剩扣 20 分。分越高，越容易涨价、弹性越大。")
        for x in top[:10]:
            tagx = ("可买：" + "、".join(x["who"][:4])) if x["tradable"] else ("买不到：" + "、".join(x["who"][:3]))
            L.append(f"  - {x['score']} 分 · {x['n']}（{x['theme']}）｜{tagx}")
        bind = [s for s in data["stocks"] if (s.get("ch") or {}).get("kind") == "chain"
                and ((s["ch"].get("bind") or {}).get("sc") or 0) >= 60]
        if bind:
            L.append("- 池内受益标的（它上游有 ≥60 分的紧环）：")
            for s in sorted(bind, key=lambda z: -(z["ch"]["bind"]["sc"]))[:6]:
                b = s["ch"]["bind"]
                L.append(f"  - {s['name']}（{s['code']}）在 {s['ch']['n']}，上游最紧 {b['n']} {b['sc']} 分 → {('、'.join(b['who'][:3]))}")
        nodes = chn.get("nodes") or []
        movers = [x for x in nodes if x.get("d30") is not None]
        if movers:
            movers.sort(key=lambda x: -abs(x["d30"]))
            L.append("- 30 天分数变化最大：" + "；".join(
                f"{x['n']} {x['score']}分（{x['d30']:+d}）" for x in movers[:5]))
        elif nodes:
            L.append(f"- 分数变化：第 {nodes[0].get('tn') or 1} 天建档，Δ30 从满 30 天后开始输出；"
                     "每日 15:00 与盘中刷新各记一次，同日覆盖。")
        L.append("")

    L.append("> 口径：区间位置=现价在滚动 52 周高低区间的分位；中轴年漂移=52 周中轴相对一年前的变化率；"
             "驱动方向=关联商品 20 日涨跌幅超 ±2%；相关性=个股周收益与驱动资产周收益的 52 周 Pearson。"
             "分级基于 2023-2024 拟合、2025-2026 样本外验证，本报告为规律识别与风险提示，不构成投资建议。")

    text = "\n".join(L)
    tag = "盘前" if pre else "日报"
    path = os.path.join(REPORT_DIR, f"{tag}_{d}.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path, text


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    mode = sys.argv[1] if len(sys.argv) > 1 else "close"
    data = collect(mode)
    write_dashboard_files(data)
    path, text = write_report(data, mode)
    print(text)
    print(f"\n[已保存] {path}")
    print(f"[看板数据] {DASH_JSON}")
    if data["failed"]:
        print("[失败]", data["failed"])


if __name__ == "__main__":
    main()
