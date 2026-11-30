"""批量扫描候选池，输出规律特征与统计分类"""
import csv
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import arb_lib as A

POOL = {
    # 软件/白马（用户点名）
    "688111": "金山办公", "600519": "贵州茅台", "000858": "五粮液", "000568": "泸州老窖",
    "600809": "山西汾酒", "600887": "伊利股份", "603288": "海天味业", "600276": "恒瑞医药",
    "300760": "迈瑞医疗", "603259": "药明康德", "000333": "美的集团", "000651": "格力电器",
    "600690": "海尔智家", "601318": "中国平安", "600036": "招商银行", "601398": "工商银行",
    "600900": "长江电力", "600030": "中信证券",
    # 商品/资源
    "601899": "紫金矿业", "603993": "洛阳钼业", "600362": "江西铜业", "601600": "中国铝业",
    "600547": "山东黄金", "002466": "天齐锂业", "002460": "赣锋锂业", "603799": "华友钴业",
    "600111": "北方稀土", "601225": "陕西煤业", "601088": "中国神华", "600188": "兖矿能源",
    "601919": "中远海控", "601872": "招商轮船", "600028": "中国石化", "601857": "中国石油",
    # 化工周期
    "600309": "万华化学", "600426": "华鲁恒升", "002601": "龙佰集团", "603260": "合盛硅业",
    "600409": "三友化工", "002001": "新和成", "000739": "普洛药业",
    # 养殖
    "002714": "牧原股份", "300498": "温氏股份", "000876": "新希望", "002299": "圣农发展",
    # 存储/半导体
    "603986": "兆易创新", "688008": "澜起科技", "300223": "北京君正", "301308": "江波龙",
    "688525": "佰维存储", "001309": "德明利", "000021": "深科技", "600584": "长电科技",
    "002371": "北方华创", "688981": "中芯国际", "603501": "韦尔股份",
    # 光伏
    "601012": "隆基绿能", "600438": "通威股份", "002129": "TCL中环", "300274": "阳光电源",
    "002459": "晶澳科技", "688303": "大全能源", "600732": "爱旭股份",
    # 面板
    "000725": "京东方A", "000100": "TCL科技",
    # 消费电子/AI算力
    "002475": "立讯精密", "002241": "歌尔股份", "300433": "蓝思科技",
    "300308": "中际旭创", "300502": "新易盛", "000977": "浪潮信息", "601138": "工业富联",
    # 汽车/电池
    "002594": "比亚迪", "601633": "长城汽车", "300750": "宁德时代",
    # 军工
    "600760": "中航沈飞", "002179": "中航光电",
    # 糖/其他
    "600737": "中粮糖业",
}


def classify(r):
    tags = []
    mr = r["mr12"]
    vr = r["vr5"]
    tr = r["trend52"]
    rg = r["range52"]
    drift = tr["mid_drift_1y"] if tr else 0.0

    # 价格行为层：箱体中轴是否漂移
    if drift > 0.25:
        tags.append("中轴上移")
    elif drift < -0.20:
        tags.append("中轴下移")
    else:
        tags.append("中轴平稳")

    if rg:
        ratio = rg["width_now"] / rg["width_median"] if rg["width_median"] else 0
        if 0.7 <= ratio <= 1.5 and abs(drift) <= 0.18:
            tags.append("箱体")
        elif ratio < 0.7:
            tags.append("区间收窄")
        elif ratio > 1.5:
            tags.append("区间扩张")

    # 统计属性层
    if mr["beta"] < 0 and mr["t"] <= -1.5:
        tags.append("回归显著")
    elif mr["beta"] < 0 and mr["t"] <= -1.0:
        tags.append("弱回归")
    if vr and vr < 0.95:
        tags.append("回归态")
    elif vr and vr > 1.15:
        tags.append("延续态")
    if r["ann_vol"] > 0.55:
        tags.append("高波动")
    return tags


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    os.makedirs(os.path.join(A.BASE, "data"), exist_ok=True)
    results = []
    for i, (code, name) in enumerate(POOL.items(), 1):
        try:
            r = A.analyze(code, name)
            if not r:
                print(f"  跳过 {code} {name}")
                continue
            r["tags"] = classify(r)
            results.append(r)
            print(f"[{i}/{len(POOL)}] {name} {r['price']} 回归t={r['mr12']['t']} "
                  f"VR={r['vr5']} 趋势t={r['trend52']['t'] if r['trend52'] else None} "
                  f"振幅={r['range52']['width_now'] if r['range52'] else None}")
        except Exception as e:
            print(f"  失败 {code} {name}: {e}")
        time.sleep(0.12)

    out = os.path.join(A.BASE, "data", f"scan_{time.strftime('%Y%m%d')}.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=1)

    # CSV
    csv_path = os.path.join(A.BASE, "data", f"scan_{time.strftime('%Y%m%d')}.csv")
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["代码", "名称", "现价", "年化波动", "历史分位", "回归beta12", "回归t12",
                    "VR5", "52周下沿", "52周上沿", "52周振幅", "当前区间位置",
                    "中轴斜率每周", "中轴年漂移", "分类标签"])
        for r in results:
            w.writerow([r["code"], r["name"], r["price"], r["ann_vol"], r["pos_all"],
                        r["mr12"]["beta"], r["mr12"]["t"], r["vr5"],
                        r["range52"]["lo52"], r["range52"]["hi52"], r["range52"]["width_now"],
                        r["range52"]["pos_now"],
                        r["trend52"]["mid_slope_per_week"], r["trend52"]["mid_drift_1y"],
                        "/".join(r["tags"])])

    # 汇总
    from collections import Counter
    c = Counter(t for r in results for t in r["tags"])
    print("\n=== 样本数 ===", len(results))
    print("=== 标签频次 ===")
    for k, v in c.most_common():
        print(f"  {k}: {v}")
    print("\n=== 回归显著(均值回归型候选) ===")
    for r in results:
        if "回归显著" in r["tags"]:
            print(f"  {r['name']}({r['code']}) t={r['mr12']['t']} beta={r['mr12']['beta']} 波动={r['ann_vol']}")
    print("\n=== 箱体候选(中轴平稳+振幅未扩张) ===")
    for r in results:
        if "箱体" in r["tags"]:
            print(f"  {r['name']}({r['code']}) 位置={r['range52']['pos_now']} "
                  f"振幅={r['range52']['width_now']} 年漂移={r['trend52']['mid_drift_1y']}")
    print("\n输出:", out)


if __name__ == "__main__":
    main()
