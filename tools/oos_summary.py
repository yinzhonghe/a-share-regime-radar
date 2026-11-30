"""汇总样本外验证结果：判据是否有效、箱体过滤器是否有用"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import arb_lib as A

R = json.load(open(os.path.join(A.BASE, "data", "oos_result.json"), encoding="utf-8"))
sys.stdout.reconfigure(encoding="utf-8")

from collections import Counter, defaultdict

print("样本:", len(R))
print("\n=== 判定分布 ===")
for k, v in Counter(r["verdict"] for r in R).most_common():
    print(f"  {k}: {v} ({v/len(R)*100:.0f}%)")

print("\n=== 按类型 ===")
by_t = defaultdict(lambda: Counter())
for r in R:
    by_t[r["type"]][r["verdict"]] += 1
for t in sorted(by_t):
    print(f"  {t}: {dict(by_t[t])}")

# 有样本的标的：比较规则A（仅位置）与规则B（位置+箱体）
have = [r for r in R if r["oos_box"].get("n", 0) >= 2]
print(f"\n=== 样本外触发≥2次的标的：{len(have)} 只 ===")
if have:
    a_exc = [r["oos_pos_only"].get("avg_exc") for r in have if r["oos_pos_only"].get("avg_exc") is not None]
    b_exc = [r["oos_box"].get("avg_exc") for r in have if r["oos_box"].get("avg_exc") is not None]
    a_ret = [r["oos_pos_only"].get("avg_ret") for r in have if r["oos_pos_only"].get("avg_ret") is not None]
    b_ret = [r["oos_box"].get("avg_ret") for r in have if r["oos_box"].get("avg_ret") is not None]

    def s(x):
        return f"均值{sum(x)/len(x)*100:+.2f}% 中位{sorted(x)[len(x)//2]*100:+.2f}% 为正{sum(1 for i in x if i>0)/len(x)*100:.0f}%"
    print(f"  规则A 仅位置<25%：收益 {s(a_ret)} | 超额 {s(a_exc)}")
    print(f"  规则B 位置+中轴平稳：收益 {s(b_ret)} | 超额 {s(b_exc)}")

    # 基准（随机时点）
    base_exc = [r["oos_box"].get("base_exc") for r in have if r["oos_box"].get("base_exc") is not None]
    base_ret = [r["oos_box"].get("base_ret") for r in have if r["oos_box"].get("base_ret") is not None]
    print(f"  随机基准：收益 {s(base_ret)} | 超额 {s(base_exc)}")

print("\n=== 样本内 vs 样本外（有样本的标的） ===")
is_ok = [r for r in have if r["is_box"].get("n", 0) >= 2]
print(f"  样本内也触发≥2次：{len(is_ok)} 只")
if is_ok:
    ie = [r["is_box"]["avg_exc"] for r in is_ok if r["is_box"].get("avg_exc") is not None]
    oe = [r["oos_box"]["avg_exc"] for r in is_ok if r["oos_box"].get("avg_exc") is not None]
    print(f"  样本内超额均值 {sum(ie)/len(ie)*100:+.2f}% → 样本外 {sum(oe)/len(oe)*100:+.2f}%")
    decay = sum(1 for a, b in zip(ie, oe) if a > 0 and b <= 0)
    print(f"  样本内为正但样本外转负：{decay}/{len(oe)} 只")

print("\n=== 样本外表现最好的 10 只（按超额） ===")
allr = [r for r in have if r["oos_box"].get("avg_exc") is not None]
best = sorted(allr, key=lambda r: -r["oos_box"]["avg_exc"])[:10]
for r in best:
    o = r["oos_box"]
    print(f"  {r['name']}({r['code']}) {r['type']} n={o['n']} 超额{o['avg_exc']*100:+.1f}% 胜率{o['win_exc']*100:.0f}%")

print("\n=== 样本外最差 10 只 ===")
worst = sorted(allr, key=lambda r: r["oos_box"]["avg_exc"])[:10]
for r in worst:
    o = r["oos_box"]
    print(f"  {r['name']}({r['code']}) {r['type']} n={o['n']} 超额{o['avg_exc']*100:+.1f}% 胜率{o['win_exc']*100:.0f}%")
