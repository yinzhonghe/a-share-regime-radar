"""事件研究：财报公布后股价的真实反应，检验"业绩好->股价涨"及滞后性"""
import json
import os
import sys
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import arb_lib as A

UA = A.UA


def get_fin(code, size=14):
    params = {
        "reportName": "RPT_LICO_FN_CPD",
        "columns": "ALL",
        "filter": f'(SECURITY_CODE="{code}")',
        "pageNumber": "1", "pageSize": str(size),
        "sortColumns": "REPORTDATE", "sortTypes": "-1",
    }
    url = "https://datacenter-web.eastmoney.com/api/data/v1/get?" + urllib.parse.urlencode(params)
    d = A._get(url)
    return ((d.get("result") or {}).get("data")) or []


def fwd_price_ret(rows, date_str, n):
    """公告日之后第 n 个交易日的收益"""
    dates = [r["date"] for r in rows]
    idx = None
    for i, dt in enumerate(dates):
        if dt >= date_str:
            idx = i
            break
    if idx is None or idx + n >= len(rows):
        return None, None
    return (rows[idx + n]["close"] / rows[idx]["close"] - 1,
            rows[idx]["date"])


def pre_price_ret(rows, date_str, n):
    """公告日之前 n 个交易日的收益（判断是否已被提前定价）"""
    dates = [r["date"] for r in rows]
    idx = None
    for i, dt in enumerate(dates):
        if dt >= date_str:
            idx = i
            break
    if idx is None or idx - n < 0:
        return None
    return rows[idx]["close"] / rows[idx - n]["close"] - 1


CASES = [("688111", "金山办公"), ("603986", "兆易创新"), ("601012", "隆基绿能"),
         ("601899", "紫金矿业"), ("002714", "牧原股份"), ("002371", "北方华创")]

out = []
for code, name in CASES:
    k = A.get_kline(code, klt=101, fqt=1)
    if not k:
        print(f"{name} 无行情")
        continue
    rows = [r for r in k["rows"] if r["close"] > 0]
    print(f"\n=== {name}({code}) 财报公布后表现 ===")
    print(f"{'报告期':<12}{'净利同比%':>10}{'公告日':>13}{'前60日':>9}{'T+5':>9}{'T+20':>9}{'T+60':>9}")
    for f in get_fin(code, 10):
        rd = (f.get("REPORTDATE") or "")[:10]
        nd = (f.get("NOTICE_DATE") or "")[:10]
        if not nd:
            continue
        yoy = f.get("SJLTZ")
        r5, d0 = fwd_price_ret(rows, nd, 5)
        r20, _ = fwd_price_ret(rows, nd, 20)
        r60, _ = fwd_price_ret(rows, nd, 60)
        pre60 = pre_price_ret(rows, nd, 60)
        def fmt(x):
            return f"{x*100:+.1f}%" if x is not None else "-"
        print(f"{rd:<12}{(yoy if yoy is not None else 0):>10.1f}{nd:>13}{fmt(pre60):>9}"
              f"{fmt(r5):>9}{fmt(r20):>9}{fmt(r60):>9}")
        out.append({"code": code, "name": name, "report": rd, "notice": nd,
                    "yoy": yoy, "pre60": pre60, "r5": r5, "r20": r20, "r60": r60})

p = os.path.join(A.BASE, "data", "event_study.json")
with open(p, "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, indent=1)

# 汇总：按同比分组看 T+20
good = [o["r20"] for o in out if o["yoy"] is not None and o["yoy"] > 50 and o["r20"] is not None]
bad = [o["r20"] for o in out if o["yoy"] is not None and o["yoy"] < 0 and o["r20"] is not None]
from statistics import mean, median
print("\n=== 汇总：财报公布后20个交易日收益 ===")
if good:
    print(f"  净利同比>+50%  样本{len(good)}  平均{mean(good)*100:+.1f}%  中位{median(good)*100:+.1f}%  为正比例{sum(1 for x in good if x>0)/len(good)*100:.0f}%")
if bad:
    print(f"  净利同比<0     样本{len(bad)}  平均{mean(bad)*100:+.1f}%  中位{median(bad)*100:+.1f}%  为正比例{sum(1 for x in bad if x>0)/len(bad)*100:.0f}%")

pre_good = [o["pre60"] for o in out if o["yoy"] is not None and o["yoy"] > 50 and o["pre60"] is not None]
pre_bad = [o["pre60"] for o in out if o["yoy"] is not None and o["yoy"] < 0 and o["pre60"] is not None]
print("\n=== 汇总：财报公布前60个交易日收益（是否已被提前定价） ===")
if pre_good:
    print(f"  净利同比>+50%  样本{len(pre_good)}  平均{mean(pre_good)*100:+.1f}%  中位{median(pre_good)*100:+.1f}%  为正比例{sum(1 for x in pre_good if x>0)/len(pre_good)*100:.0f}%")
if pre_bad:
    print(f"  净利同比<0     样本{len(pre_bad)}  平均{mean(pre_bad)*100:+.1f}%  中位{median(pre_bad)*100:+.1f}%  为正比例{sum(1 for x in pre_bad if x>0)/len(pre_bad)*100:.0f}%")
