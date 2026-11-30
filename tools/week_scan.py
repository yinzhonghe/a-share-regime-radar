"""全市场板块周扫描：把东财全部行业 + 概念板块按同一套「相对沪深300」口径跑一遍。

用途不是替代核心 16 条赛道，而是补上「核心雷达看不到全市场」的盲区：
- 每周扫描全部行业/概念板块，按阶段、60/20 周超额、资金扩散打分
- 输出本周「未在核心雷达」的新候选，以及全市场阶段榜
- 每个板块带市值前几的 A 股，点开可继续跳个股行情
- 只做量价初筛，新闻验证仍由 theme.py 的 S0-S4 负责

运行：python tools\\week_scan.py
产物：data/week_scan.json、dashboard/scan_data.js、dashboard/scan_top.js、reports/周扫描_*.md
"""
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.stdout.reconfigure(encoding="utf-8")
import arb_lib as A
import theme as T

BASE = A.BASE
DATA_DIR = os.path.join(BASE, "data")
DASH_DIR = os.path.join(BASE, "dashboard")
REPORT_DIR = os.path.join(BASE, "reports")
BOARD_CACHE = os.path.join(DATA_DIR, "boards_scan.json")
OUT = os.path.join(DATA_DIR, "week_scan.json")
TOP_JSON = os.path.join(DATA_DIR, "week_scan_top.json")
SCAN_JS = os.path.join(DASH_DIR, "scan_data.js")
TOP_JS = os.path.join(DASH_DIR, "scan_top.js")

KLINE_TTL = 3600 * 24 * 7       # 周扫描按周刷新
BOARD_TTL = 3600 * 24 * 7       # 板块清单按周刷新
WORKERS = 8
STOCK_WORKERS = 4
STOCK_LIMIT = 90                # 只给最值得看的 90 个板块展开成分股，避免触发东财限流
STOCK_TOP = 4

PH_BASE = {"早期": 62, "蓄势": 56, "启动": 52, "回调中": 45,
           "主升": 31, "过热": 18, "退潮": 6, "无信号": 4}
PH_ORDER = {"早期": 0, "蓄势": 1, "启动": 2, "回调中": 3,
            "主升": 4, "过热": 5, "退潮": 6, "无信号": 7}
NOISE = ("涨停", "连板", "炸板", "跌停", "融资融券", "沪股通", "深股通",
         "MSCI", "富时", "标普", "转债", "B股", "ST", "次新", "做市",
         "昨日", "破净", "高股息", "预盈预增", "预亏预减", "风格",
         "报预", "报扭", "报首亏", "金股", "回购", "减持", "增持",
         "增发", "定增", "市盈率", "市净率", "成长股", "价值股",
         "重仓", "新进", "加仓", "减仓", "调研", "持股", "摘帽",
         "新高", "破发", "破增", "超跌", "中盘", "小盘", "大盘",
         "微盘", "权重", "龙头", "题材股", "反转股", "趋势股",
         "风险提示", "股权分散", "股权集中", "外资背景", "打板",
         "换手", "成交额", "量比", "指数", "样本", "成份", "ETF",
         "基金", "上证50", "央视50", "中特估", "举牌",
         "上证", "央视", "中证", "深证", "沪深", "国证",
         "北交所", "科创板", "创业板")

CLIST_HOSTS = ("33.push2.eastmoney.com", "push2delay.eastmoney.com",
               "82.push2.eastmoney.com", "push2.eastmoney.com")


def clist_json(path, timeout=20):
    """东财 clist 接口有单域名限流，按域名轮询；path 以 /api/... 开头。"""
    last = None
    for host in CLIST_HOSTS:
        for _ in range(3):
            try:
                return A._get("https://" + host + path, retry=2, timeout=timeout)
            except Exception as e:
                last = e
                time.sleep(1.0)
    raise last


def fnum(v, default=0.0):
    try:
        return float(v)
    except Exception:
        return default


def _clean_boards(out):
    uniq = {}
    for x in out:
        uniq[x["kind"] + ":" + x["code"]] = x
    return list(uniq.values())


def _fetch_board_list():
    out = []
    for kind, fs in (("行业", "m:90+t:2"), ("概念", "m:90+t:3")):
        pn, got, total = 1, [], None
        while pn <= 20:
            path = ("/api/qt/clist/get?"
                    f"pn={pn}&pz=100&po=1&np=1&fltt=2&invt=2&fid=f12&fs={fs}"
                    "&fields=f12,f14,f20,f3,f6,f104,f105")
            d = clist_json(path, timeout=25)
            data = d.get("data") or {}
            diff = data.get("diff") or []
            if isinstance(diff, dict):
                diff = list(diff.values())
            if total is None:
                total = int(data.get("total") or 0)
            if not diff:
                break
            got.extend(diff)
            if total and len(got) >= total:
                break
            pn += 1
            time.sleep(0.4)
        for x in got:
            code = str(x.get("f12") or "").strip()
            name = str(x.get("f14") or "").strip()
            if not code or not name:
                continue
            if kind == "概念" and any(w in name for w in NOISE):
                continue
            n = int(fnum(x.get("f104")) + fnum(x.get("f105")))
            if n < 5:
                continue
            out.append({"code": code, "name": name, "kind": kind,
                        "cap": fnum(x.get("f20")), "pct": fnum(x.get("f3")),
                        "amt": fnum(x.get("f6")), "n": n})
    return _clean_boards(out)


def _legacy_board_list():
    path = os.path.join(DATA_DIR, "boards.json")
    if not os.path.exists(path):
        return []
    b = json.load(open(path, encoding="utf-8"))
    out = []
    for kind, key in (("行业", "industry"), ("概念", "concept")):
        for code, name in (b.get(key) or []):
            if not code or not name:
                continue
            if kind == "概念" and any(w in name for w in NOISE):
                continue
            out.append({"code": code, "name": name, "kind": kind,
                        "cap": 0, "pct": 0, "amt": 0, "n": 0})
    return _clean_boards(out)


def board_list(force=False):
    """拉全市场行业/概念板块清单。缓存一周；接口限流时退回本地 boards.json。"""
    if not force and os.path.exists(BOARD_CACHE) and time.time() - os.path.getmtime(BOARD_CACHE) < BOARD_TTL:
        try:
            cached = json.load(open(BOARD_CACHE, encoding="utf-8"))
            return [x for x in cached
                    if (x.get("n", 0) >= 5 or not x.get("cap"))
                    and (x.get("kind") == "行业" or not any(w in x.get("name", "") for w in NOISE))]
        except Exception:
            pass

    out = []
    try:
        out = _fetch_board_list()
    except Exception as e:
        print("板块清单拉取失败，退回本地 boards.json：", str(e)[:70])
        out = _legacy_board_list()

    if not out:
        raise RuntimeError("没有可用的板块清单")
    os.makedirs(DATA_DIR, exist_ok=True)
    # 退回的旧清单没有市值/成分数字段，不写缓存，下周继续尝试在线拉新
    if any(x.get("cap") for x in out):
        json.dump(out, open(BOARD_CACHE, "w", encoding="utf-8"), ensure_ascii=False)
    print("板块清单:", len(out), "（行业 %d / 概念 %d）" % (
        sum(1 for x in out if x["kind"] == "行业"),
        sum(1 for x in out if x["kind"] == "概念")))
    return out


def scan_one(b, idx):
    """单个板块：取周线，复用 theme._calc_stats，保证阈值和核心雷达一致。"""
    code = b["code"]
    try:
        r = A.get_kline_sid("90." + code, 102, beg="20190101", ttl=KLINE_TTL)
    except Exception as e:
        return {"code": code, "name": b["name"], "kind": b["kind"], "err": "取数失败:" + str(e)[:40]}
    rows = (r or {}).get("rows") or []
    if len(rows) < 70:
        return {"code": code, "name": b["name"], "kind": b["kind"], "err": "历史不足%d周" % len(rows)}
    st = T._calc_stats(rows, idx)
    if not st:
        return {"code": code, "name": b["name"], "kind": b["kind"], "err": "与沪深300重合不足70周"}
    x = {**b, **st, "err": ""}
    return x


def score_of(x):
    s = PH_BASE.get(x.get("phase"), 0)
    s += max(0, min(0.8, x.get("rel60") or 0)) * 18
    s += max(0, min(0.4, x.get("rel20") or 0)) * 20
    ar = x.get("amt_ratio")
    if ar:
        s += max(0, min(1.0, ar - 0.8)) * 10
    if x.get("phase") in ("早期", "蓄势"):
        s += (1 - x.get("pos", 0.5)) * 6
    return round(min(100, s), 1)


def board_stocks(code, topn=STOCK_TOP):
    """板块成分股，按市值取前 topn，带代码/名称/市值/涨幅。"""
    path = ("/api/qt/clist/get?"
            f"pn=1&pz={topn}&po=1&np=1&fltt=2&invt=2&fid=f20&fs=b:{code}+f:!50"
            "&fields=f12,f14,f20,f2,f3")
    d = clist_json(path, timeout=18)
    diff = (d.get("data") or {}).get("diff") or []
    if isinstance(diff, dict):
        diff = list(diff.values())
    return [{"code": str(x.get("f12") or ""), "name": str(x.get("f14") or ""),
             "cap": fnum(x.get("f20")), "px": x.get("f2"), "pct": fnum(x.get("f3"))}
            for x in diff[:topn] if x.get("f12")]


def dedupe_top(items, ids, limit):
    out, seen = [], set()
    by_id = {x["id"]: x for x in items}
    for i in ids:
        x = by_id.get(i)
        if not x:
            continue
        nm = re.sub(r"(概念|产业|指数|Ⅲ|Ⅱ|II|IIⅠ)$", "", x["name"]).strip()
        if nm in seen:
            continue
        seen.add(nm)
        out.append(i)
        if len(out) >= limit:
            break
    return out


def main():
    t0 = time.time()
    force = "--refresh" in sys.argv or "--refresh-boards" in sys.argv
    boards = board_list(force=force)
    idx = A.get_kline_sid("1.000300", 102, beg="20190101", ttl=KLINE_TTL)
    if not idx or len(idx.get("rows") or []) < 70:
        print("沪深300周线不足，无法扫描")
        return 2

    # 核心雷达当前使用的板块代码：命中即视为已覆盖
    radar_bk = {}
    for t in T.THEMES:
        for bk in t["bk"]:
            radar_bk[bk] = (t["k"], t["n"])

    print("开始扫描", len(boards), "个板块 ...")
    valid, failed = [], []
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = {ex.submit(scan_one, b, idx["rows"]): b for b in boards}
        done = 0
        for f in as_completed(futs):
            done += 1
            x = f.result()
            if x.get("err"):
                failed.append(x)
            elif x.get("phase"):
                valid.append(x)
            if done % 200 == 0:
                print("  进度", done, "/", len(boards), "有效", len(valid))

    # 标记是否已在核心雷达里
    for x in valid:
        x["id"] = ("ind:" if x["kind"] == "行业" else "con:") + x["code"]
        hit = radar_bk.get(x["code"])
        x["in_radar"] = bool(hit)
        x["radar_key"] = hit[0] if hit else ""
        x["radar_name"] = hit[1] if hit else ""
        x["score"] = score_of(x)
        x["new"] = bool(not x["in_radar"] and x["phase"] in ("早期", "蓄势", "启动")
                        and (x.get("rel60") or 0) > 0.03)
        x["watch"] = bool(not x["in_radar"] and x["phase"] == "回调中"
                          and (x.get("rel60") or 0) > 0.03)
        x["stocks"] = []

    valid.sort(key=lambda x: (-x["score"], PH_ORDER.get(x["phase"], 9), -(x.get("rel60") or 0)))

    top_new_ind = dedupe_top(valid, [x["id"] for x in valid if x["new"] and x["kind"] == "行业"], 20)
    top_new_con = dedupe_top(valid, [x["id"] for x in valid if x["new"] and x["kind"] == "概念"], 20)
    top_watch_ind = dedupe_top(valid, [x["id"] for x in valid if x["watch"] and x["kind"] == "行业"], 12)
    top_watch_con = dedupe_top(valid, [x["id"] for x in valid if x["watch"] and x["kind"] == "概念"], 10)
    top_trend_ids = dedupe_top(valid, [x["id"] for x in valid if x["phase"] in ("主升", "过热")], 12)
    # 兼容旧字段：行业、概念各取前 12 条交替排列，避免单一类型刷屏
    top_new_ids = []
    for a, b in zip(top_new_ind[:12], top_new_con[:12]):
        top_new_ids.extend([a, b])
    top_new_ids += top_new_ind[12:14] + top_new_con[12:14]
    top_watch_ids = (top_watch_ind[:6] + top_watch_con[:6])

    # 只给最值得看的板块展开成分股，避免 1000 次请求触发东财限流
    need = []
    seen = set()
    for i in top_new_ids + top_watch_ids + top_trend_ids + [x["id"] for x in valid[:40]]:
        if i not in seen:
            seen.add(i)
            need.append(i)
    need = need[:STOCK_LIMIT]
    print("展开成分股:", len(need), "个板块")
    by_id = {x["id"]: x for x in valid}
    with ThreadPoolExecutor(max_workers=STOCK_WORKERS) as ex:
        futs = {ex.submit(board_stocks, by_id[i]["code"]): i for i in need if i in by_id}
        done = 0
        for f in as_completed(futs):
            done += 1
            i = futs[f]
            try:
                by_id[i]["stocks"] = f.result()
            except Exception:
                by_id[i]["stocks"] = []
            if done % 20 == 0:
                print("  成分股进度", done, "/", len(need))
            time.sleep(0.18)

    # 重点板块如果仍缺成分股，串行补一次，保证点进去不是空白
    for i in top_new_ids + top_watch_ids + top_trend_ids:
        if i in by_id and not by_id[i]["stocks"]:
            try:
                by_id[i]["stocks"] = board_stocks(by_id[i]["code"])
            except Exception:
                pass
            time.sleep(0.4)

    ph_count = {}
    for x in valid:
        ph_count[x["phase"]] = ph_count.get(x["phase"], 0) + 1

    summary = {
        "boards_total": len(boards),
        "scanned": len(boards),
        "valid": len(valid),
        "failed": len(failed),
        "industry": sum(1 for x in valid if x["kind"] == "行业"),
        "concept": sum(1 for x in valid if x["kind"] == "概念"),
        "new": sum(1 for x in valid if x["new"]),
        "new_industry": sum(1 for x in valid if x["new"] and x["kind"] == "行业"),
        "new_concept": sum(1 for x in valid if x["new"] and x["kind"] == "概念"),
        "watch": sum(1 for x in valid if x["watch"]),
        "phases": dict(sorted(ph_count.items(), key=lambda kv: PH_ORDER.get(kv[0], 9))),
        "elapsed": round(time.time() - t0, 1),
    }
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    full = {"ts": ts, "week": time.strftime("%Y-W%W"), "summary": summary,
            "items": valid, "top_new": top_new_ids,
            "top_new_industry": top_new_ind[:16], "top_new_concept": top_new_con[:16],
            "top_watch": top_watch_ids,
            "top_watch_industry": top_watch_ind[:10], "top_watch_concept": top_watch_con[:8],
            "top_trend": top_trend_ids,
            "note": "全市场行业+概念板块，量价初筛；新闻验证看 theme.py 的 S0-S4。未在核心雷达的只作候选，不自动改核心 16 条。"}

    os.makedirs(DATA_DIR, exist_ok=True)
    json.dump(full, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
    top_items = [by_id[i] for i in top_new_ids[:20] if i in by_id]
    top = {"ts": ts, "week": full["week"], "summary": summary, "items": top_items,
           "top_new": top_new_ids[:20],
           "top_new_industry": top_new_ind[:12], "top_new_concept": top_new_con[:12],
           "top_watch": top_watch_ids[:12],
           "top_watch_industry": top_watch_ind[:8], "top_watch_concept": top_watch_con[:6],
           "top_trend": top_trend_ids[:8],
           "note": full["note"]}
    json.dump(top, open(TOP_JSON, "w", encoding="utf-8"), ensure_ascii=False)

    os.makedirs(DASH_DIR, exist_ok=True)
    with open(SCAN_JS, "w", encoding="utf-8") as f:
        f.write("window.SCAN_DATA=")
        json.dump(full, f, ensure_ascii=False)
        f.write(";\n")
    with open(TOP_JS, "w", encoding="utf-8") as f:
        f.write("window.SCAN_TOP=")
        json.dump(top, f, ensure_ascii=False)
        f.write(";\n")

    write_report(full, by_id, top_new_ids, top_watch_ids)
    print("\n=== 本周新候选（未在核心雷达，量价初筛） ===")
    for i in top_new_ids[:20]:
        x = by_id[i]
        print("  %-12s %-5s %-4s 超额%+5.0f%% 动量%+5.0f%% 位置%3.0f%% 分%5.1f %s" % (
            x["name"], x["kind"], x["phase"], x["rel60"] * 100, x["rel20"] * 100,
            x["pos"] * 100, x["score"], ",".join(s["name"] for s in x.get("stocks", [])[:3])))
    print("\n有效", len(valid), "失败", len(failed), "耗时 %.1fs" % (time.time() - t0))
    print("written", OUT, SCAN_JS, TOP_JS)
    return 0


def write_report(full, by_id, new_ids, watch_ids):
    os.makedirs(REPORT_DIR, exist_ok=True)
    d = time.strftime("%Y-%m-%d")
    path = os.path.join(REPORT_DIR, "周扫描_%s.md" % d)
    L = ["# 全市场板块周扫描 %s" % full["ts"], "",
         "覆盖 **%d** 个板块（行业 %d / 概念 %d），有效 **%d**，失败 %d；量价初筛，未做新闻 S0-S4 验证。" % (
             full["summary"]["boards_total"], full["summary"]["industry"],
             full["summary"]["concept"], full["summary"]["valid"], full["summary"]["failed"]),
         "", "## 本周新候选（不在核心雷达）", "",
         "| 板块 | 类型 | 阶段 | 60周超额 | 20周动量 | 位置 | 资金比 | 分 | 代表股 |",
         "|---|---|---|---|---|---|---|---|---|"]
    for i in new_ids:
        x = by_id[i]
        L.append("| %s | %s | %s | %+.1f%% | %+.1f%% | %.0f%% | %s | %.1f | %s |" % (
            x["name"], x["kind"], x["phase"], x["rel60"] * 100, x["rel20"] * 100,
            x["pos"] * 100, x.get("amt_ratio") if x.get("amt_ratio") is not None else "—",
            x["score"], "、".join(s["name"] for s in x.get("stocks", [])[:3]) or "—"))
    L += ["", "## 回调中观察（不在核心雷达）", "",
          "| 板块 | 类型 | 60周超额 | 20周动量 | 位置 | 分 | 代表股 |", "|---|---|---|---|---|---|---|"]
    for i in watch_ids:
        x = by_id[i]
        L.append("| %s | %s | %+.1f%% | %+.1f%% | %.0f%% | %.1f | %s |" % (
            x["name"], x["kind"], x["rel60"] * 100, x["rel20"] * 100, x["pos"] * 100,
            x["score"], "、".join(s["name"] for s in x.get("stocks", [])[:3]) or "—"))
    L += ["", "> 说明：周扫描是找「还没进核心雷达的板块」，不等于买入信号。新候选必须再用新闻 S3/S4 与产业链瓶颈验证；核心 16 条仍以 theme.py 为准。"]
    open(path, "w", encoding="utf-8").write("\n".join(L) + "\n")


if __name__ == "__main__":
    sys.exit(main())
