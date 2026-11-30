"""全局产业链图谱：把"向上追溯 + 瓶颈打分"从赛道雷达抽成公共引擎。

任何模块都可以问它三个问题：
  1. 这只票在哪一环？
  2. 它上游最紧的一环是谁、多少分、买不买得到？
  3. 如果它扩产，钱会落到谁身上？

节点字段：
  id    唯一标识
  n     环节名
  theme 所属赛道（用于赛道表）
  tier  层级（0=最终需求端，数字越大越上游）
  par   下游节点（可以有多个，比如服务器同时吃 PCB、GPU、HBM）
  cr3   前三家集中度
  cyc   扩产周期（月）
  gap   缺口率（需求/有效产能-1，负=过剩）
  up    是否已涨价
  who   全部代表公司（含海外、未上市）
  a     A 股可交易标的（空=买不到）
  note  一句话事实
  est   1=结构估算，未逐项核对公告

打分：集中度 35% + 扩产 25% + 缺口 25% + 已涨价 15%；缺口为负扣 20 分。
"""

import json
import os
from datetime import date, timedelta

THEME_LABEL = {
    "optics": "光模块/CPO", "pcb": "PCB/覆铜板", "memory": "存储", "semi_eq": "半导体设备",
    "robot": "机器人", "liquid": "液冷", "lithium": "锂电", "pv": "光伏", "storage": "储能",
    "grid": "电网", "rare": "稀土", "defense": "军工", "nuclear": "核电", "lowalt": "低空",
    "solid": "固态电池", "innov": "创新药", "ce": "消费电子", "panel": "面板",
    "appliance": "家电", "liquor": "白酒", "food": "食品", "machine": "工程机械",
    "steel": "钢铁", "ai": "AI 算力",
}

def _nd(**kw):
    d = dict(id="", n="", theme=None, tier=0, par=[], cr3=0.3, cyc=12, gap=0.1, up=0,
             who=[], a=[], note="", est=0)
    d.update(kw)
    return d


NODES = [
    # ── AI 算力 / 电子 ──────────────────────────────────────────
    _nd(id="ai_srv", n="AI 服务器", theme="pcb", tier=0, par=[], cr3=0.35, cyc=6, gap=0.10, up=0,
        who=["浪潮信息", "工业富联", "紫光股份", "闻泰科技"], a=["浪潮信息", "工业富联", "紫光股份", "闻泰科技"],
        note="整机组装，份额分散、6 个月能扩，涨价传不到它身上"),
    _nd(id="ai_chip", n="AI 算力芯片（GPU/ASIC）", theme="ai", tier=1, par=["ai_srv"], cr3=0.90, cyc=36, gap=0.40, up=1,
        who=["英伟达（不可交易）", "AMD（不可交易）", "海光信息", "寒武纪"], a=["海光信息", "寒武纪"],
        note="真正的紧是英伟达的产能与 CoWoS 配额；A 股买不到它，只能买国产替代和它的配套"),
    _nd(id="cowos", n="先进封装 CoWoS", theme="ai", tier=2, par=["ai_chip", "hbm"], cr3=0.70, cyc=36, gap=0.30, up=1,
        who=["台积电（不可交易）", "日月光（不可交易）", "安靠（不可交易）"], a=[],
        note="台积电一家占七成，扩产要 3 年，是英伟达交付量的真实天花板"),
    _nd(id="pcb_srv", n="服务器 PCB", theme="pcb", tier=1, par=["ai_srv"], cr3=0.30, cyc=6, gap=0.15, up=1,
        who=["沪电股份", "深南电路", "胜宏科技", "鹏鼎控股", "科翔股份"],
        a=["沪电股份", "深南电路", "胜宏科技", "鹏鼎控股", "科翔股份"],
        note="AI 服务器层数从 10 层升到 16-24 层，单台价值量是传统的 3-8 倍"),
    _nd(id="ccl", n="覆铜板", theme="pcb", tier=2, par=["pcb_srv"], cr3=0.35, cyc=6, gap=0.15, up=1,
        who=["生益科技", "南亚新材"], a=["生益科技", "南亚新材"],
        note="M6 以上高速料涨价 15%，订单排到 2027 年 1 月"),
    _nd(id="eglass", n="电子布（薄布）", theme="pcb", tier=3, par=["ccl"], cr3=0.60, cyc=18, gap=0.25, up=1,
        who=["宏和科技", "中国巨石", "国际复材", "中材科技"],
        a=["宏和科技", "中国巨石", "国际复材", "中材科技"],
        note="1080 薄布一年 5.0 涨到 20.8 元/米；宏和毛利率 59%、净利 +334%；客户已付产能保证金锁 2-3 年"),
    _nd(id="loom", n="高端织机", theme="pcb", tier=4, par=["eglass"], cr3=0.95, cyc=24, gap=0.50, up=0,
        who=["丰田自动织机（日本，不可交易）"], a=[],
        note="全球高端电子布喷气织机 90%+ 被丰田占据，1080 及以下超薄布市占近 95%，交期 18-24 个月——整条链最硬但买不到的一环"),
    _nd(id="esilk", n="电子纱 / 铂铑漏板", theme="pcb", tier=4, par=["eglass"], cr3=0.55, cyc=18, gap=0.20, up=1,
        who=["日东纺（日）", "AGY（美）", "中国巨石"], a=["中国巨石"],
        note="高端超细纱长期依赖日东纺、AGY；产线用铂铑合金漏板，贵金属涨价直接推高投资额"),
    _nd(id="hvlp", n="铜箔（HVLP）", theme="pcb", tier=3, par=["ccl"], cr3=0.50, cyc=12, gap=0.20, up=1,
        who=["铜冠铜箔"], a=["铜冠铜箔"], note="高频高速板要用 HVLP 低轮廓铜箔，认证周期长"),
    _nd(id="drill", n="PCB 钻针", theme="pcb", tier=3, par=["pcb_srv"], cr3=0.40, cyc=9, gap=0.15, up=0,
        who=["鼎泰高科"], a=["鼎泰高科"], note="微钻是耗材，层数越高用量越大"),
    _nd(id="opt_mod", n="光模块", theme="optics", tier=1, par=["ai_srv"], cr3=0.40, cyc=6, gap=0.10, up=0,
        who=["中际旭创", "新易盛", "天孚通信"], a=["中际旭创", "新易盛", "天孚通信"],
        note="组装环节，1.6T 放量但份额分散、6 个月能扩，涨价能力最弱"),
    _nd(id="eml", n="光芯片 EML/CW", theme="optics", tier=2, par=["opt_mod"], cr3=0.70, cyc=36, gap=0.30, up=1,
        who=["Lumentum（美，不可交易）", "博通（不可交易）", "源杰科技", "长光华芯", "仕佳光子", "东山精密"],
        a=["源杰科技", "仕佳光子", "东山精密"],
        note="Lumentum 一家占 50-60%，三家合计高端 70%+；自述新建产能从动工到有效供给要 3-5 年，产能排到 2029 初"),
    _nd(id="inp", n="磷化铟衬底", theme="optics", tier=3, par=["eml"], cr3=0.91, cyc=24, gap=0.70, up=1,
        who=["住友（日，不可交易）", "AXT/北京通美（不可交易）", "JX（日，不可交易）", "云南锗业"], a=["云南锗业"],
        note="CR3 超 90%、中国厂商不足 5%；2026 需求 260-300 万片对有效产能 75 万片，缺口超 70%；2 寸 800 涨到 2500 美元、6 寸 1400 涨到 5000 美元；认证 18-24 个月"),
    _nd(id="indium", n="高纯铟 7N", theme="optics", tier=4, par=["inp"], cr3=0.90, cyc=6, gap=0.30, up=1,
        who=["株洲科能（未上市）", "北京通美（AXT 子公司）"], a=[],
        note="中国精铟产量占全球七成，7N 稳定量产仅少数几家；精铟 2960 涨到 5400 元/公斤，涨 80%；铟是铅锌伴生，供给弹性几乎为零"),
    _nd(id="fiber", n="光纤光缆", theme="optics", tier=1, par=["ai_srv"], cr3=0.45, cyc=9, gap=0.10, up=0,
        who=["亨通光电", "长飞光纤"], a=["亨通光电", "长飞光纤"],
        note="数据中心互联拉动，但产能充足、价格弹性小"),
    _nd(id="mem_mod", n="存储模组", theme="memory", tier=0, par=[], cr3=0.30, cyc=3, gap=0.20, up=1,
        who=["江波龙", "佰维存储", "德明利", "兆易创新", "北京君正", "深科技"],
        a=["江波龙", "佰维存储", "德明利", "兆易创新", "北京君正", "深科技"],
        note="价格弹性最大但壁垒最低，赚的是库存差价"),
    _nd(id="dram_w", n="DRAM/NAND 晶圆", theme="memory", tier=1, par=["mem_mod", "ai_srv"], cr3=0.95, cyc=36, gap=0.25, up=1,
        who=["三星（不可交易）", "SK 海力士（不可交易）", "美光（不可交易）"], a=[],
        note="三大厂占 91%+，产能排到 2028-2029，长协锁定 2027/2028 产能 50%+——A 股买不到，只能买影子"),
    _nd(id="hbm", n="HBM 堆叠 / TSV 设备", theme="memory", tier=2, par=["dram_w"], cr3=0.60, cyc=24, gap=0.30, up=1,
        who=["SK 海力士（不可交易）", "华海清科", "中微公司", "赛腾股份"], a=["华海清科", "中微公司"],
        note="HBM 每比特消耗晶圆是标准 DRAM 的 3-4 倍，混合键合设备交期长"),
    _nd(id="dram_if", n="DRAM 接口芯片", theme="memory", tier=1, par=["mem_mod"], cr3=0.50, cyc=12, gap=0.15, up=0,
        who=["澜起科技", "Rambus（不可交易）", "瑞萨（不可交易）"], a=["澜起科技"],
        note="DDR5 接口芯片全球仅三家，格局好但需求跟着服务器走"),
    _nd(id="wafer", n="晶圆制造", theme="semi_eq", tier=0, par=[], cr3=0.60, cyc=24, gap=0.10, up=0,
        who=["中芯国际", "华虹宏力"], a=["中芯国际", "华虹宏力"], note="扩产受设备交期约束"),
    _nd(id="semi_eq", n="半导体设备", theme="semi_eq", tier=1, par=["wafer"], cr3=0.55, cyc=12, gap=0.20, up=1,
        who=["北方华创", "中微公司", "拓荆科技", "盛美上海", "华海清科", "中科飞测", "长川科技"],
        a=["北方华创", "中微公司", "拓荆科技", "盛美上海", "华海清科", "中科飞测", "长川科技"],
        note="卖铲子环节，国产替代率仍低，11 月招标密集但单笔金额小"),
    _nd(id="parts", n="精密零部件", theme="semi_eq", tier=2, par=["semi_eq"], cr3=0.40, cyc=18, gap=0.25, up=0,
        who=["富创精密", "新莱应材", "正帆科技"], a=[], note="设备扩产先拉动零部件，认证周期长"),
    _nd(id="valve", n="真空阀 / 泵", theme="semi_eq", tier=3, par=["parts"], cr3=0.65, cyc=12, gap=0.20, up=0,
        who=["爱德华（英）", "VAT（瑞士）"], a=[], note="高端真空阀仍被海外把持"),
    _nd(id="pkg", n="封测", theme="semi_eq", tier=1, par=["wafer"], cr3=0.40, cyc=12, gap=0.10, up=0,
        who=["长电科技", "通富微电", "华天科技"], a=["长电科技", "通富微电", "华天科技"],
        note="产能充足，先进封装才是增量"),
    _nd(id="csmc", n="化合物半导体", theme="semi_eq", tier=1, par=["eml"], cr3=0.45, cyc=24, gap=0.10, up=0,
        who=["三安光电"], a=["三安光电"], note="LED 转型化合物半导体，与光芯片同源"),
    _nd(id="liquid", n="液冷系统", theme="liquid", tier=1, par=["ai_srv"], cr3=0.40, cyc=9, gap=0.15, up=0,
        who=["英维克", "高澜股份"], a=[], note="系统集成，竞争格局未定"),
    _nd(id="coldplate", n="冷板 / 快接头", theme="liquid", tier=2, par=["liquid"], cr3=0.35, cyc=12, gap=0.20, up=0,
        who=["飞荣达", "中航光电", "三花智控"], a=["三花智控"],
        note="快接头仍有漏液风险，认证周期长"),
    _nd(id="cdu", n="CDU / 泵", theme="liquid", tier=3, par=["coldplate"], cr3=0.50, cyc=18, gap=0.20, up=0,
        who=["格兰富（丹麦）", "欧陆通"], a=[], note="高端泵与 CDU 仍依赖进口"),

    # ── 机器人 ──────────────────────────────────────────
    _nd(id="robot_bot", n="人形机器人整机", theme="robot", tier=0, par=[], cr3=0.35, cyc=9, gap=0.20, up=0,
        who=["宇树（未上市）", "优必选（港股）", "智元（未上市）"], a=[],
        note="整机价格战，优必选 U1 打到 11.98 万、宇树 2.99 万，毛利率被压"),
    _nd(id="screw", n="行星滚柱丝杠", theme="robot", tier=1, par=["robot_bot"], cr3=0.50, cyc=18, gap=0.30, up=0,
        who=["五洲新春", "贝斯特", "恒立液压", "双林股份"], a=["五洲新春", "贝斯特", "恒立液压", "双林股份"],
        note="单台 Optimus 用 14 根、Gen3 灵巧手后可能 30+ 根；国产良率 60-70% 对海外 85%，跨不过 80% 产能就是库存；五洲规划 210 万套实际周产 500 套，贝斯特半年丝杠营收仅 22.3 万"),
    _nd(id="harmo", n="谐波减速器", theme="robot", tier=1, par=["robot_bot"], cr3=0.80, cyc=12, gap=-0.50, up=0,
        who=["哈默纳科（日）", "绿的谐波", "双环传动", "中大力德"], a=[],
        note="哈默纳科全球 80%、绿的国内人形 60-80%——集中度看着最高，但全球产能 450-500 万台对需求 240 万台、利用率仅五成，已过剩；绿的均价年降 14.6%、毛利率 41→36→32.71%"),
    _nd(id="actuator", n="机电执行器", theme="robot", tier=1, par=["robot_bot"], cr3=0.50, cyc=12, gap=0.15, up=0,
        who=["三花智控", "拓普集团"], a=["三花智控"], note="总成环节，绑定特斯拉 T 链"),
    _nd(id="motor", n="无框力矩电机 / 空心杯", theme="robot", tier=2, par=["actuator"], cr3=0.40, cyc=12, gap=0.10, up=0,
        who=["汇川技术", "鸣志电器", "雷赛智能"], a=["汇川技术"],
        note="空心杯电机国产化率不足 20%，鸣志、鼎智在追 Faulhaber/Maxon"),
    _nd(id="force6", n="六维力传感器", theme="robot", tier=2, par=["robot_bot"], cr3=0.45, cyc=18, gap=0.20, up=0,
        who=["柯力传感", "宇立仪器", "ATI（美）"], a=[], note="精度 ±2% 对海外 ±0.5%，ATI/Kistler 仍主导"),

    # ── 锂电 / 车 ──────────────────────────────────────────
    _nd(id="ev", n="整车", theme="lithium", tier=0, par=[], cr3=0.45, cyc=12, gap=0.05, up=0,
        who=["比亚迪", "长城汽车", "上汽集团", "长安汽车", "赛力斯"],
        a=["比亚迪", "长城汽车", "上汽集团", "长安汽车", "赛力斯"], note="价格战，整车毛利率被压"),
    _nd(id="cell", n="动力电池", theme="lithium", tier=1, par=["ev", "storage_sys"], cr3=0.55, cyc=12, gap=-0.15, up=0,
        who=["宁德时代", "亿纬锂能", "国轩高科"], a=["宁德时代"], note="电芯产能过剩，2026 年仍在去库存"),
    _nd(id="cathode", n="正极材料", theme="lithium", tier=2, par=["cell"], cr3=0.40, cyc=9, gap=-0.10, up=0,
        who=["当升科技", "容百科技"], a=["当升科技", "容百科技"], note="加工费模式，赚加工费不赚价差"),
    _nd(id="electro", n="电解液 / 六氟", theme="lithium", tier=2, par=["cell"], cr3=0.45, cyc=18, gap=0.10, up=0,
        who=["天赐材料", "多氟多"], a=["天赐材料"],
        note="六氟 2020-09 从 7 万启动、2022-02 见顶 58 万，是上轮最早反应的环节（产能周期最长）"),
    _nd(id="sep", n="隔膜", theme="lithium", tier=2, par=["cell"], cr3=0.50, cyc=18, gap=0.05, up=0,
        who=["恩捷股份"], a=["恩捷股份"], note="格局最稳的一环，但产能利用率下行"),
    _nd(id="li_salt", n="锂盐 / 锂矿", theme="lithium", tier=3, par=["cathode", "electro"], cr3=0.35, cyc=36, gap=-0.40, up=0,
        who=["赣锋锂业", "天齐锂业", "中矿资源"], a=["赣锋锂业", "天齐锂业"],
        note="矿山建设 3-5 年，但当前全球过剩，2025 年锂价跌穿 6 万、击穿云母成本线"),

    # ── 光伏 / 储能 / 电网 ──────────────────────────────────────────
    _nd(id="mod", n="组件", theme="pv", tier=0, par=[], cr3=0.40, cyc=12, gap=-0.40, up=0,
        who=["隆基绿能", "晶澳科技", "天合光能", "协鑫集成"], a=["隆基绿能", "晶澳科技", "天合光能", "协鑫集成"],
        note="产能严重过剩，组件价格战"),
    _nd(id="cellpv", n="硅片 / 电池片", theme="pv", tier=1, par=["mod"], cr3=0.50, cyc=12, gap=-0.40, up=0,
        who=["TCL 中环", "爱旭股份", "通威股份"], a=["TCL中环", "爱旭股份", "通威股份"], note="同样过剩"),
    _nd(id="poly", n="硅料", theme="pv", tier=2, par=["cellpv"], cr3=0.55, cyc=18, gap=-0.30, up=0,
        who=["通威股份", "大全能源"], a=["通威股份", "大全能源"],
        note="2022 年 30 万/吨跌到 2026 年 4 万以下，全行业亏损"),
    _nd(id="inv", n="逆变器", theme="pv", tier=0, par=[], cr3=0.40, cyc=9, gap=0.10, up=0,
        who=["阳光电源"], a=["阳光电源"], note="出海决定弹性，海外毛利率高于国内"),
    _nd(id="storage_sys", n="储能系统 / PCS", theme="storage", tier=0, par=[], cr3=0.40, cyc=12, gap=0.10, up=0,
        who=["阳光电源", "科华数据"], a=["阳光电源"], note="集成商，海外订单是变量"),
    _nd(id="storage_cell", n="储能电芯", theme="storage", tier=1, par=["storage_sys"], cr3=0.45, cyc=12, gap=-0.20, up=0,
        who=["宁德时代", "亿纬锂能", "鹏辉能源"], a=["宁德时代"], note="电芯产能过剩，价格战"),
    _nd(id="grid_eq", n="变压器 / 开关", theme="grid", tier=0, par=[], cr3=0.35, cyc=12, gap=0.20, up=0,
        who=["特变电工", "思源电气", "许继电气"], a=["特变电工", "思源电气"],
        note="国网招标决定节奏，出海是增量"),
    _nd(id="si_steel", n="取向硅钢", theme="grid", tier=1, par=["grid_eq"], cr3=0.50, cyc=18, gap=0.15, up=0,
        who=["宝钢股份", "首钢股份"], a=["宝钢股份"], note="变压器核心材料，扩产周期长"),

    # ── 稀土 ──────────────────────────────────────────
    _nd(id="magnet", n="磁材", theme="rare", tier=1, par=["motor", "ev"], cr3=0.35, cyc=9, gap=0.05, up=1,
        who=["金力永磁", "正海磁材"], a=["金力永磁", "正海磁材"], note="磁材加工，赚加工费；上游是镨钕氧化物，下游是电机"),
    _nd(id="re_sep", n="稀土分离 / 氧化物", theme="rare", tier=2, par=["magnet"], cr3=0.70, cyc=18, gap=0.15, up=1,
        who=["北方稀土", "中国稀土"], a=["北方稀土", "中国稀土"], note="配额制，分离产能受指标约束"),
    _nd(id="re_mine", n="稀土矿", theme="rare", tier=3, par=["re_sep"], cr3=0.85, cyc=36, gap=0.10, up=1,
        who=["北方稀土（白云鄂博）", "中国稀土（离子型）"], a=["北方稀土", "中国稀土"],
        note="矿端集中度最高，但配额决定产量而非价格"),

    # ── 军工 / 核电 / 低空 ──────────────────────────────────────────
    _nd(id="def_air", n="军机 / 航发主机", theme="defense", tier=0, par=[], cr3=0.60, cyc=24, gap=0.05, up=0,
        who=["中航沈飞", "航发动力"], a=["中航沈飞", "航发动力"], note="订单制，看十五五规划"),
    _nd(id="def_elec", n="军工电子 / 连接器", theme="defense", tier=1, par=["def_air"], cr3=0.45, cyc=12, gap=0.10, up=0,
        who=["中航光电", "航天电器", "振华科技"], a=["中航光电", "航天电器"],
        note="上游元器件先受益于订单恢复"),
    _nd(id="nuc_op", n="核电运营", theme="nuclear", tier=0, par=[], cr3=0.90, cyc=60, gap=0.00, up=0,
        who=["中国核电", "中国广核"], a=["中国核电", "中国广核"], note="双寡头，看核准机组数"),
    _nd(id="nuc_eq", n="核岛设备", theme="nuclear", tier=1, par=["nuc_op"], cr3=0.50, cyc=36, gap=0.10, up=0,
        who=["东方电气", "上海电气", "江苏神通"], a=[], note="核级阀门与主泵认证周期极长"),
    _nd(id="evtol", n="eVTOL 整机", theme="lowalt", tier=0, par=[], cr3=0.30, cyc=18, gap=0.20, up=0,
        who=["万丰奥威", "亿航（美股）"], a=["万丰奥威"], note="适航取证是唯一门槛"),
    _nd(id="avmotor", n="航空电机 / 电控", theme="lowalt", tier=1, par=["evtol"], cr3=0.35, cyc=18, gap=0.15, up=0,
        who=["宗申动力", "卧龙电驱"], a=[], note="高功重比电机仍依赖进口"),

    # ── 固态 / 医药 ──────────────────────────────────────────
    _nd(id="ss_cell", n="固态电芯", theme="solid", tier=0, par=[], cr3=0.40, cyc=24, gap=0.10, up=0,
        who=["宁德时代", "国轩高科", "孚能科技"], a=["宁德时代"],
        note="全固态仍在工程化，中试线为主；规划 450GWh 对实际 25GWh"),
    _nd(id="sulfide", n="硫化锂 / 电解质", theme="solid", tier=1, par=["ss_cell"], cr3=0.30, cyc=24, gap=0.30, up=1,
        who=["赣锋锂业", "厦钨新能", "当升科技"], a=["赣锋锂业", "当升科技"],
        note="硫化锂 200 万元/吨，对应电芯成本 2.2 元/Wh 是液态的 7 倍；降到 50 万以下才可能商业化"),
    _nd(id="biotech", n="创新药", theme="innov", tier=0, par=[], cr3=0.20, cyc=60, gap=0.10, up=0,
        who=["恒瑞医药", "信达生物", "三生制药"], a=["恒瑞医药"], note="临床周期 5-10 年，BD 是现金流来源"),
    _nd(id="cxo", n="CXO", theme="innov", tier=1, par=["biotech"], cr3=0.30, cyc=12, gap=-0.10, up=0,
        who=["药明康德", "凯莱英", "泰格医药"], a=["药明康德", "凯莱英", "泰格医药"], note="产能充足，看订单恢复"),
    _nd(id="meddev", n="医疗器械", theme="innov", tier=0, par=[], cr3=0.25, cyc=24, gap=0.10, up=0,
        who=["迈瑞医疗"], a=["迈瑞医疗"], note="集采压制价格，看海外占比"),
    _nd(id="eyesvc", n="眼科服务", theme="innov", tier=0, par=[], cr3=0.30, cyc=24, gap=0.10, up=0,
        who=["爱尔眼科"], a=[], note="服务型，扩张靠开店不靠产能"),

    # ── 消费电子 / 面板 / 家电 / 白酒 / 食品 / 机械 / 钢铁 ──────────────────────────────────────────
    _nd(id="ce_asm", n="消费电子组装", theme="ce", tier=0, par=[], cr3=0.45, cyc=6, gap=0.10, up=0,
        who=["立讯精密", "歌尔股份", "蓝思科技", "闻泰科技"],
        a=["立讯精密", "歌尔股份", "蓝思科技", "闻泰科技"], note="组装环节，毛利薄，靠份额和良率"),
    _nd(id="lens", n="光学镜头", theme="ce", tier=1, par=["ce_asm", "sec_cam"], cr3=0.55, cyc=12, gap=0.15, up=0,
        who=["舜宇光学（港股）", "大立光（台股）", "玉晶光（台股）"], a=[],
        note="高端镜头仍是台厂主导，A 股缺纯标的"),
    _nd(id="cis", n="CMOS 图像传感器", theme="ce", tier=2, par=["lens"], cr3=0.55, cyc=24, gap=0.15, up=0,
        who=["索尼（不可交易）", "三星（不可交易）", "韦尔股份"], a=["韦尔股份"],
        note="索尼三星占大头，韦尔是国产替代主力"),
    _nd(id="sec_cam", n="安防设备", theme="ce", tier=0, par=[], cr3=0.50, cyc=9, gap=0.05, up=0,
        who=["海康威视", "大华股份"], a=["海康威视", "大华股份"], note="国内存量、海外增量，芯片是成本项"),
    _nd(id="panel", n="面板", theme="panel", tier=0, par=[], cr3=0.55, cyc=24, gap=0.05, up=0,
        who=["京东方 A", "TCL 科技", "惠科（未上市）"], a=["京东方A", "TCL科技"],
        note="格局改善但价格随供需摆动"),
    _nd(id="glass_sub", n="玻璃基板", theme="panel", tier=1, par=["panel"], cr3=0.90, cyc=36, gap=0.20, up=0,
        who=["康宁（美）", "旭硝子（日）", "电气硝子（日）"], a=[], note="CR3 九成，扩产 3 年，A 股买不到"),
    _nd(id="appliance", n="家电整机", theme="appliance", tier=0, par=[], cr3=0.65, cyc=9, gap=0.05, up=0,
        who=["美的集团", "格力电器", "海尔智家", "苏泊尔"], a=["美的集团", "格力电器", "海尔智家", "苏泊尔"],
        note="格局稳定，需求看以旧换新与出海"),
    _nd(id="compressor", n="压缩机", theme="appliance", tier=1, par=["appliance"], cr3=0.70, cyc=12, gap=0.10, up=0,
        who=["美芝（美的系）", "凌达（格力系）", "海立股份"], a=[], note="自供为主，外售份额小"),
    _nd(id="mcu", n="家电 MCU", theme="appliance", tier=2, par=["compressor", "appliance"], cr3=0.50, cyc=18, gap=0.15, up=0,
        who=["中颖电子", "兆易创新", "士兰微"], a=["兆易创新"], note="国产替代中，制程要求不高"),
    _nd(id="liquor", n="白酒", theme="liquor", tier=0, par=[], cr3=0.35, cyc=60, gap=0.05, up=0,
        who=["贵州茅台", "五粮液", "泸州老窖", "山西汾酒", "洋河股份"],
        a=["贵州茅台", "五粮液", "泸州老窖", "山西汾酒", "洋河股份"],
        note="基酒要存 5 年，产能天生刚性——这是消费里少有的真瓶颈，但品牌份额分散"),
    _nd(id="package", n="包材", theme="liquor", tier=1, par=["liquor"], cr3=0.15, cyc=12, gap=0.05, up=0,
        who=["裕同科技", "奥瑞金"], a=[], note="极度分散，没有议价权"),
    _nd(id="food", n="食品", theme="food", tier=0, par=[], cr3=0.30, cyc=12, gap=0.00, up=0,
        who=["伊利股份", "海天味业", "双汇发展"], a=["伊利股份", "海天味业", "双汇发展"],
        note="成本看原奶/大豆/猪价，自身无上游瓶颈"),
    _nd(id="raw_agri", n="原奶 / 大豆 / 生猪", theme="food", tier=1, par=["food"], cr3=0.15, cyc=24, gap=0.05, up=0,
        who=["现代牧业（港股）", "四大粮商（不可交易）"], a=[], note="大宗品，看周期不看集中度"),
    _nd(id="machine", n="工程机械", theme="machine", tier=0, par=[], cr3=0.50, cyc=9, gap=0.05, up=0,
        who=["三一重工", "中联重科"], a=["三一重工", "中联重科"], note="周期品，看开工量与更新需求"),
    _nd(id="hyd", n="液压件", theme="machine", tier=1, par=["machine"], cr3=0.40, cyc=12, gap=0.10, up=0,
        who=["恒立液压"], a=["恒立液压"], note="挖机液压国产替代，但产能不紧"),
    _nd(id="steel", n="钢铁", theme="steel", tier=0, par=[], cr3=0.30, cyc=12, gap=-0.05, up=0,
        who=["宝钢股份", "华菱钢铁"], a=["宝钢股份", "华菱钢铁"],
        note="自身集中度低、无定价权，利润被铁矿和需求两头挤"),
    _nd(id="ironore", n="铁矿石", theme="steel", tier=1, par=["steel"], cr3=0.60, cyc=48, gap=0.05, up=1,
        who=["力拓（不可交易）", "必和必拓（不可交易）", "淡水河谷（不可交易）", "FMG（不可交易）"], a=[],
        note="四大矿山占海运量七成，扩产 4 年——上游极紧，但 A 股买不到；这正是「上游紧、下游无定价权」的典型"),
]


# 无上游结构的板块：不是"没查到"，是这类标的天然没有供应商瓶颈
NA_GROUPS = [
    ("资源品（金属/能源）", ["紫金矿业", "洛阳钼业", "江西铜业", "铜陵有色", "华友钴业", "中国铝业", "云铝股份", "南山铝业",
                        "山东黄金", "中金黄金", "西部矿业", "陕西煤业", "中国神华", "兖矿能源", "中煤能源",
                        "中国石化", "中国石油", "长江电力", "国投电力"],
     "它们自己就是最上游。看的是矿山品位、成本曲线、库存和长协价，不是供应商集中度——用瓶颈分反而会误判。"),
    ("化工品", ["恒力石化", "东方盛虹", "旗滨集团", "三友化工", "山东海化", "华鲁恒升", "盐湖股份", "云天化",
              "亚钾国际", "兴发集团", "新和成", "万华化学", "龙佰集团", "合盛硅业"],
     "原料是油、煤、矿，供给弹性由装置检修和新增产能决定，属于价差驱动，用商品价差模块看，不用瓶颈分。"),
    ("农业", ["中粮糖业", "新希望", "牧原股份", "温氏股份", "圣农发展", "民和股份", "北大荒"],
     "成本是饲料与仔猪，价格由猪周期决定。上游是大宗，没有集中度可言。"),
    ("运输与服务", ["中远海控", "招商轮船", "中远海能", "顺丰控股", "上海机场", "中国国航", "中国东航",
                 "分众传媒", "中国中免"],
     "卖的是运力、时刻、点位，产能是船和航线，不是某类产品。看运价与客座率。"),
    ("金融", ["中信证券", "中国平安", "招商银行", "工商银行", "兴业银行", "中国太保"],
     "没有上游供应商。看负债成本、资产质量、利差。"),
    ("运营商", ["中国移动", "中国电信", "中国联通"],
     "上游是设备商（华为/中兴），集采压价，运营商自己不承担瓶颈。"),
    ("地产/建筑/建材", ["保利发展", "万科A", "海螺水泥", "东方雨虹", "中国建筑"],
     "成本是土地、水泥、钢材，均为大宗；需求端决定生死，上游再紧也传不到它。"),
    ("软件", ["金山办公", "用友网络", "科大讯飞"],
     "成本是人力，没有上游瓶颈。看续费率、客单价、算力采购成本。"),
    ("医疗服务", ["爱尔眼科"],
     "卖的是医生与门店，产能是手术台数和医师数，不是某种材料。上游只有设备和耗材，均不紧。"),
    ("商用车动力", ["潍柴动力"],
     "发动机自供，上游是钢铁与芯片，均不紧。"),
]


def score(cr3, cyc, gap, up):
    s = 0.35 * min(cr3, 1) + 0.25 * min(cyc / 24.0, 1) + 0.25 * max(0, gap) + 0.15 * (1 if up else 0)
    if gap < 0:
        s -= 0.20
    return int(round(max(0, s) * 100))


for _x in NODES:
    _x["score"] = score(_x["cr3"], _x["cyc"], _x["gap"], _x["up"])
    _x["tradable"] = bool(_x["a"])


BY_ID = {x["id"]: x for x in NODES}
# 反向索引：par 记的是"我供给谁"（下游），所以 suppliers(x) = 所有 par 里含 x 的节点
UP = {}
# 正向索引：consumers(x) = x 的 par，即它的下游
for _x in NODES:
    for _p in _x["par"]:
        UP.setdefault(_p, []).append(_x)

# ── 公司级"分量"数据：市占率、收入占比、毛利占比、不可替代性、长协锁定 ──
# 全部为估算口径（est=1），用于同一环节内横向比较，不作投资依据
# cn=国内份额 gl=全球份额 rev=该业务占公司营收 gp=该业务占公司毛利 moat=不可替代 lock=长协/绑定
_P = lambda nm, nd, cn, gl, rev, gp, moat, lock, note="": {
    "nm": nm, "nd": nd, "cn": cn, "gl": gl, "rev": rev, "gp": gp,
    "moat": moat, "lock": lock, "note": note}

PROFILES = [
    _P("云南锗业", "inp", 0.60, 0.04, 0.15, 0.20, 0.90, 0.85,
       "国内唯一 6 英寸光通信级磷化铟量产交付（子公司云南鑫耀）；在手订单约 1.3 万片/3 亿元，与 AOI 签 2027-2031 每年 18 万片 4 英寸长协；但锗产品仍是营收主体，磷化铟是增量"),
    _P("源杰科技", "eml", 0.30, 0.03, 0.80, 0.85, 0.70, 0.45,
       "国产光芯片主力，25G/50G EML 已上量，100G 在验证；全球份额仍小，海外四家占 70%+"),
    _P("仕佳光子", "eml", 0.20, 0.02, 0.35, 0.35, 0.55, 0.30,
       "AWG/DFB 为主，EML 不是主力，弹性小于源杰"),
    _P("东山精密", "eml", 0.10, 0.02, 0.08, 0.10, 0.40, 0.30,
       "光芯片只是配套业务，主体是 PCB/结构件，不能用光芯片逻辑给它估值"),
    _P("中际旭创", "opt_mod", 0.35, 0.25, 0.95, 0.95, 0.60, 0.55,
       "全球光模块份额第一梯队，800G/1.6T 主供；但模块环节本身不是瓶颈，赚的是量的钱"),
    _P("新易盛", "opt_mod", 0.18, 0.12, 0.97, 0.97, 0.50, 0.45,
       "纯光模块标的，弹性最直接，客户集中度高"),
    _P("天孚通信", "opt_mod", 0.12, 0.06, 0.85, 0.80, 0.55, 0.40,
       "光器件平台型，配套光模块厂，受益但不主导"),
    _P("沪电股份", "pcb_srv", 0.25, 0.12, 0.55, 0.60, 0.65, 0.55,
       "AI 服务器高多层板主供，层数升级单台价值量 3-8 倍"),
    _P("胜宏科技", "pcb_srv", 0.12, 0.05, 0.35, 0.40, 0.50, 0.35, "AI 板占比提升快，弹性大但基数小"),
    _P("深南电路", "pcb_srv", 0.15, 0.06, 0.30, 0.30, 0.55, 0.40, "通信板老牌，AI 占比低于沪电"),
    _P("生益科技", "ccl", 0.30, 0.12, 0.70, 0.72, 0.55, 0.45, "覆铜板国内龙头，M6 以上高速料涨价直接受益"),
    _P("南亚新材", "ccl", 0.08, 0.03, 0.60, 0.55, 0.40, 0.30, "弹性标的，规模小、纯度低"),
    _P("宏和科技", "eglass", 0.35, 0.12, 0.35, 0.55, 0.70, 0.65,
       "1080 薄布国内主供，特种布收入占比 13.5%→35%，毛利率 59%、净利 +334%；客户已付产能保证金锁 2-3 年"),
    _P("中国巨石", "eglass", 0.30, 0.15, 0.12, 0.10, 0.45, 0.35,
       "电子布是它的小业务，主体是粗纱；弹性不如纯标的，但体量大、能扩产"),
    _P("国际复材", "eglass", 0.18, 0.06, 0.25, 0.22, 0.40, 0.30, "Low-Dk 二代布龙头，净利 +151%~194%"),
    _P("中材科技", "eglass", 0.12, 0.04, 0.10, 0.08, 0.45, 0.40, "定增 44.81 亿规划 9400 万米，风电叶片是主体"),
    _P("铜冠铜箔", "hvlp", 0.20, 0.06, 0.45, 0.35, 0.40, 0.30, "HVLP 低轮廓铜箔认证周期长，是 PCB 的隐形卡点"),
    _P("鼎泰高科", "drill", 0.35, 0.10, 0.65, 0.55, 0.45, 0.30, "微钻耗材，层数越高用量越大"),
    _P("兆易创新", "mem_mod", 0.10, 0.03, 0.55, 0.55, 0.60, 0.40, "NOR/DRAM 自研 + 模组，是设计公司不是纯模组"),
    _P("江波龙", "mem_mod", 0.12, 0.04, 0.95, 0.92, 0.35, 0.25, "纯模组，赚库存差价，价格弹性最大也最容易被压"),
    _P("佰维存储", "mem_mod", 0.08, 0.03, 0.95, 0.90, 0.35, 0.25, "同上，规模小于江波龙"),
    _P("德明利", "mem_mod", 0.06, 0.02, 0.95, 0.90, 0.30, 0.20, "小体量高弹性"),
    _P("澜起科技", "dram_if", 0.45, 0.25, 0.90, 0.85, 0.85, 0.60,
       "DDR5 接口芯片全球三强之一，格局最好的一环；但需求跟服务器走，不是涨价环节"),
    _P("北方华创", "semi_eq", 0.25, 0.05, 0.85, 0.85, 0.70, 0.40, "国产设备平台型龙头，品类最全"),
    _P("中微公司", "semi_eq", 0.18, 0.04, 0.80, 0.80, 0.65, 0.35, "刻蚀主力，HBM 混合键合配套"),
    _P("拓荆科技", "semi_eq", 0.12, 0.03, 0.80, 0.78, 0.60, 0.30, "薄膜沉积，先进封装受益"),
    _P("盛美上海", "semi_eq", 0.10, 0.03, 0.85, 0.80, 0.55, 0.30, "清洗设备"),
    _P("华海清科", "hbm", 0.20, 0.05, 0.80, 0.75, 0.70, 0.35, "CMP 国产独供，HBM 堆叠关键设备"),
    _P("长川科技", "semi_eq", 0.10, 0.03, 0.60, 0.55, 0.50, 0.25, "测试设备"),
    _P("五洲新春", "screw", 0.12, 0.03, 0.15, 0.18, 0.40, 0.30,
       "规划 210 万套、实际周产 500 套；丝杠是机器人里最可能卡的环节，但良率没跨过去"),
    _P("贝斯特", "screw", 0.06, 0.02, 0.10, 0.12, 0.35, 0.25, "2026 上半年丝杠营收仅 22.3 万元，还在样件阶段"),
    _P("恒立液压", "hyd", 0.30, 0.10, 0.25, 0.28, 0.55, 0.35, "挖机液压龙头，丝杠是新增曲线不是主业"),
    _P("双林股份", "screw", 0.05, 0.02, 0.08, 0.10, 0.30, 0.20, "C3 丝杠打到 499 元，价格战参与者"),
    _P("绿的谐波", "harmo", 0.60, 0.15, 0.90, 0.90, 0.75, 0.55,
       "国内人形谐波份额 60-80%、与宇树签三年独家 11 万台、在手订单 28 亿排产到 2027 末；但均价年降 14.6%、毛利率 41→36→32.71%，量增价减"),
    _P("双环传动", "harmo", 0.25, 0.06, 0.25, 0.25, 0.55, 0.35, "齿轮主业，谐波是副线"),
    _P("中大力德", "harmo", 0.10, 0.03, 0.35, 0.35, 0.45, 0.25, "减速器+电机一体化"),
    _P("三花智控", "actuator", 0.35, 0.12, 0.15, 0.15, 0.60, 0.70, "特斯拉 T 链执行器总成，绑定最深"),
    _P("汇川技术", "motor", 0.25, 0.08, 0.35, 0.35, 0.55, 0.35, "伺服/电机平台，机器人是增量"),
    _P("鸣志电器", "motor", 0.10, 0.03, 0.25, 0.25, 0.50, 0.30, "空心杯电机追 Faulhaber"),
    _P("宁德时代", "cell", 0.45, 0.37, 0.75, 0.70, 0.85, 0.60, "全球动力电池份额第一，但电芯环节过剩、价格战"),
    _P("比亚迪", "ev", 0.12, 0.06, 0.80, 0.80, 0.60, 0.45, "整车+电池一体，垂直整合压低上游议价"),
    _P("当升科技", "cathode", 0.15, 0.05, 0.35, 0.35, 0.45, 0.30, "正极加工费模式"),
    _P("容百科技", "cathode", 0.18, 0.06, 0.40, 0.38, 0.45, 0.30, "高镍正极"),
    _P("天赐材料", "electro", 0.30, 0.10, 0.55, 0.50, 0.55, 0.35, "六氟+电解液一体，上轮周期最早反应"),
    _P("恩捷股份", "sep", 0.40, 0.15, 0.75, 0.75, 0.70, 0.45, "隔膜全球龙头，格局最稳但产能利用率下行"),
    _P("赣锋锂业", "li_salt", 0.15, 0.08, 0.55, 0.55, 0.55, 0.35, "锂盐+资源一体，锂价击穿成本线"),
    _P("天齐锂业", "li_salt", 0.12, 0.06, 0.70, 0.70, 0.55, 0.30, "格林布什矿，成本最低但杠杆高"),
    _P("阳光电源", "inv", 0.30, 0.15, 0.55, 0.55, 0.65, 0.45, "逆变器+储能系统双龙头"),
    _P("特变电工", "grid_eq", 0.12, 0.05, 0.35, 0.35, 0.55, 0.40, "变压器出海受益"),
    _P("思源电气", "grid_eq", 0.08, 0.03, 0.30, 0.30, 0.50, 0.35, "开关/互感器"),
    _P("金力永磁", "magnet", 0.20, 0.06, 0.90, 0.90, 0.55, 0.40, "高性能钕铁硼，赚加工费"),
    _P("正海磁材", "magnet", 0.10, 0.03, 0.85, 0.85, 0.45, 0.30, "磁材二线"),
    _P("北方稀土", "re_sep", 0.50, 0.30, 0.80, 0.80, 0.85, 0.55, "配额最大，分离+矿一体"),
    _P("中国稀土", "re_sep", 0.25, 0.10, 0.85, 0.85, 0.75, 0.45, "离子型稀土平台"),
    _P("中航沈飞", "def_air", 0.40, 0.20, 0.90, 0.90, 0.75, 0.55, "歼击机主机厂"),
    _P("航发动力", "def_air", 0.35, 0.18, 0.85, 0.85, 0.75, 0.50, "航空发动机唯一整机"),
    _P("中航光电", "def_elec", 0.25, 0.10, 0.35, 0.35, 0.60, 0.40, "军工连接器龙头"),
    _P("航天电器", "def_elec", 0.15, 0.06, 0.30, 0.30, 0.55, 0.35, "连接器/继电器"),
    _P("立讯精密", "ce_asm", 0.20, 0.08, 0.55, 0.50, 0.55, 0.60, "果链组装+连接器，绑定最深"),
    _P("歌尔股份", "ce_asm", 0.15, 0.06, 0.35, 0.35, 0.50, 0.45, "声学/VR 组装"),
    _P("蓝思科技", "ce_asm", 0.12, 0.05, 0.45, 0.45, 0.45, 0.35, "玻璃盖板"),
    _P("闻泰科技", "ce_asm", 0.10, 0.04, 0.30, 0.30, 0.40, 0.30, "ODM+功率半导体"),
    _P("韦尔股份", "cis", 0.25, 0.10, 0.60, 0.60, 0.65, 0.45, "CIS 国产主力，索尼三星仍主导"),
    _P("海康威视", "sec_cam", 0.35, 0.15, 0.70, 0.70, 0.65, 0.40, "安防龙头，芯片是成本项"),
    _P("大华股份", "sec_cam", 0.15, 0.06, 0.75, 0.75, 0.50, 0.30, "安防第二"),
    _P("京东方A", "panel", 0.28, 0.15, 0.80, 0.80, 0.60, 0.35, "面板龙头，价格随供需摆动"),
    _P("TCL科技", "panel", 0.20, 0.10, 0.65, 0.65, 0.55, 0.30, "面板+光伏双主业"),
    _P("美的集团", "appliance", 0.20, 0.10, 0.55, 0.55, 0.60, 0.40, "家电龙头，压缩机自供"),
    _P("格力电器", "appliance", 0.15, 0.08, 0.70, 0.70, 0.60, 0.40, "空调为主，压缩机自供"),
    _P("海尔智家", "appliance", 0.18, 0.09, 0.60, 0.60, 0.55, 0.35, "全球化布局"),
    _P("苏泊尔", "appliance", 0.08, 0.04, 0.80, 0.80, 0.45, 0.30, "小家电，受控股股东影响"),
    _P("贵州茅台", "liquor", 0.25, 0.10, 0.90, 0.90, 0.95, 0.60, "高端酒份额第一，基酒 5 年刚性"),
    _P("五粮液", "liquor", 0.15, 0.06, 0.85, 0.85, 0.80, 0.45, "浓香龙头"),
    _P("泸州老窖", "liquor", 0.10, 0.04, 0.85, 0.85, 0.75, 0.40, "国窖 1573"),
    _P("山西汾酒", "liquor", 0.08, 0.03, 0.85, 0.85, 0.70, 0.35, "清香龙头"),
    _P("洋河股份", "liquor", 0.08, 0.03, 0.80, 0.80, 0.65, 0.35, "苏酒"),
    _P("伊利股份", "food", 0.20, 0.08, 0.70, 0.70, 0.60, 0.35, "乳业龙头"),
    _P("海天味业", "food", 0.12, 0.05, 0.75, 0.75, 0.65, 0.35, "调味品龙头"),
    _P("双汇发展", "food", 0.10, 0.04, 0.50, 0.55, 0.50, 0.30, "屠宰+肉制品"),
    _P("三一重工", "machine", 0.20, 0.08, 0.55, 0.55, 0.55, 0.35, "挖机龙头"),
    _P("中联重科", "machine", 0.12, 0.05, 0.50, 0.50, 0.50, 0.30, "起重机/混凝土"),
    _P("宝钢股份", "steel", 0.08, 0.04, 0.55, 0.55, 0.50, 0.30, "宝钢体量大但钢铁无定价权"),
    _P("华菱钢铁", "steel", 0.05, 0.02, 0.60, 0.60, 0.40, 0.25, "板材为主"),
    _P("海光信息", "ai_chip", 0.30, 0.03, 0.90, 0.90, 0.75, 0.55, "国产服务器 CPU/DCU，替代逻辑"),
    _P("寒武纪", "ai_chip", 0.05, 0.01, 0.90, 0.90, 0.70, 0.40, "国产 AI 芯片，收入体量小、估值靠预期"),
    _P("三安光电", "csmc", 0.20, 0.06, 0.55, 0.55, 0.55, 0.30, "化合物半导体+LED"),
]

PROF = {}
for _p in PROFILES:
    PROF.setdefault(_p["nm"], {})[_p["nd"]] = _p

# 不在 175 池里的 A 股代码（点进去时要显示）
CODE = {
    "云南锗业": "002428", "源杰科技": "688498", "仕佳光子": "688313", "长光华芯": "688048",
    "绿的谐波": "688017", "双环传动": "002472", "中大力德": "002896", "五洲新春": "603667",
    "贝斯特": "300580", "双林股份": "300100", "金力永磁": "300748", "正海磁材": "300224",
    "英维克": "002837", "高澜股份": "300499", "欧陆通": "300870", "海立股份": "600619",
    "江苏神通": "002438", "东方电气": "600875", "卧龙电驱": "600580", "富创精密": "688409",
    "新莱应材": "300260", "裕同科技": "002831", "柯力传感": "603662", "鸣志电器": "603728",
    "雷赛智能": "002979", "拓普集团": "601689", "赛腾股份": "603283", "中矿资源": "002738",
    "亿纬锂能": "300014", "国轩高科": "002074", "鹏辉能源": "300438", "多氟多": "002407",
    "厦钨新能": "688778", "科华数据": "002335", "首钢股份": "000959", "许继电气": "000400",
    "正海磁材": "300224", "中大力德": "002896",
}

def weight(name, nid):
    """分量分：国内份额 25 + 全球份额 15 + 收入占比 15 + 毛利占比 10 + 不可替代 20 + 长协 15"""
    p = (PROF.get(name) or {}).get(nid)
    if not p:
        return None
    s = 0.25 * p["cn"] + 0.15 * p["gl"] + 0.15 * p["rev"] + 0.10 * p["gp"] + 0.20 * p["moat"] + 0.15 * p["lock"]
    out = dict(p)
    out["w"] = int(round(min(1, s) * 100))
    return out
A_EXTRA = {
    "harmo": ["绿的谐波", "双环传动", "中大力德"],
    "motor": ["鸣志电器", "雷赛智能"],
    "force6": ["柯力传感"],
    "liquid": ["英维克", "高澜股份"],
    "cdu": ["欧陆通"],
    "compressor": ["海立股份"],
    "nuc_eq": ["东方电气", "江苏神通"],
    "avmotor": ["卧龙电驱"],
    "parts": ["富创精密", "新莱应材"],
    "valve": ["新莱应材"],
    "package": ["裕同科技"],
}
for _k, _v in A_EXTRA.items():
    for _nm in _v:
        if _nm not in BY_ID[_k]["a"]:
            BY_ID[_k]["a"].append(_nm)
    BY_ID[_k]["tradable"] = True

# 一票跨多环时，用主业投票；没投的按"越靠下游越主业"处理
PRIMARY = {"宝钢股份": "steel", "宁德时代": "cell", "阳光电源": "inv", "恒立液压": "hyd",
           "北方稀土": "re_sep", "中国稀土": "re_sep", "中国巨石": "eglass", "中航光电": "def_elec"}

NAME2N = {}
for _x in NODES:
    for _nm in _x["a"]:
        NAME2N.setdefault(_nm, []).append(_x)
NA_NAME2 = {}
for _g in NA_GROUPS:
    for _nm in _g[1]:
        NA_NAME2[_nm] = _g


def ancestors(nid, same_theme=None):
    """上游清单：返回 [(节点, 距它几层)]，层数越大越远"""
    seen, q, out = {nid}, [nid], []
    d = {nid: 0}
    while q:
        cur = q.pop(0)
        for p in UP.get(cur, []):
            if p["id"] in seen:
                continue
            if same_theme and p["theme"] != same_theme:
                continue
            seen.add(p["id"])
            d[p["id"]] = d[cur] + 1
            out.append((p, d[p["id"]]))
            q.append(p["id"])
    return out


def for_stock(name):
    """给任意一只票的答案：它在哪、直接上游是谁、最紧一环是谁、买不买得到"""
    ns = NAME2N.get(name)
    if not ns:
        g = NA_NAME2.get(name)
        if g:
            return {"kind": "na", "g": g[0], "why": g[2]}
        return {"kind": "none", "why": "未接入图谱"}
    me = BY_ID.get(PRIMARY.get(name)) or min(ns, key=lambda x: (x["tier"], -x["score"]))
    anc = ancestors(me["id"])
    dm = {a["id"]: d for a, d in anc}
    hard = max((a for a, _ in anc), key=lambda x: x["score"]) if anc else None
    tr = [a for a, _ in anc if a["tradable"]]
    # 只看两层内的上游：再远的紧环对这家公司的成本影响已经很小，只在"全链最硬"里提
    tr2 = [a for a, dd in anc if a["tradable"] and dd <= 2]
    bind = max(tr2, key=lambda x: x["score"]) if tr2 else (max(tr, key=lambda x: x["score"]) if tr else None)
    direct = [{"n": a["n"], "sc": a["score"], "tr": a["tradable"], "d": dd}
              for a, dd in anc if dd == 1]
    direct.sort(key=lambda x: -x["sc"])
    near_pool = [a for a, dd in anc if dd == 1 and a["tradable"]]
    near = max(near_pool, key=lambda x: x["score"]) if near_pool else None
    others = [x["n"] for x in ns if x["id"] != me["id"]]
    return {
        "kind": "chain",
        "id": me["id"], "n": me["n"], "sc": me["score"], "tier": me["tier"],
        "who": me["who"], "note": me["note"], "others": others, "direct": direct,
        "near": ({"n": near["n"], "sc": near["score"], "who": near["a"]} if near else None),
        "hard": ({"n": hard["n"], "sc": hard["score"], "tr": hard["tradable"], "d": dm.get(hard["id"], 0)} if hard else None),
        "bind": ({"n": bind["n"], "sc": bind["score"], "who": bind["a"], "note": bind["note"]} if bind else None),
    }


# 每条赛道"本条"是哪一环：从它开始算层数，只往上收
ROOT = {
    "optics": "opt_mod", "pcb": "pcb_srv", "memory": "mem_mod", "semi_eq": "semi_eq",
    "robot": "robot_bot", "liquid": "liquid", "lithium": "cell", "pv": "mod",
    "storage": "storage_sys", "grid": "grid_eq", "rare": "magnet", "defense": "def_air",
    "nuclear": "nuc_op", "lowalt": "evtol", "solid": "ss_cell", "innov": "biotech",
}


def _row(x, d):
    return {"id": x["id"], "n": x["n"], "tier": d, "cr3": round(x["cr3"], 2), "cycle": x["cyc"],
            "gap": round(x["gap"], 2), "up": bool(x["up"]), "who": x["who"],
            "note": x["note"], "score": x["score"], "tradable": x["tradable"]}


def for_theme(key):
    """赛道弹窗用的表：本条 + 上游各层，形状与 theme.py 原 SUPPLY 一致"""
    rid = ROOT.get(key)
    if not rid or rid not in BY_ID:
        return []
    rows = [_row(BY_ID[rid], 0)]
    for a, d in sorted(ancestors(rid, same_theme=key), key=lambda t: (t[1], -t[0]["score"])):
        rows.append(_row(a, d))
    return rows


def rank(only_tradable=True, limit=None):
    xs = sorted(NODES, key=lambda x: -x["score"])
    if only_tradable:
        xs = [x for x in xs if x["tradable"]]
    return xs if limit is None else xs[:limit]


BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HIST = os.path.join(BASE, "data", "chain_hist.json")
KEEP = 400


def _load_hist():
    try:
        with open(HIST, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) and d.get("days") else {"days": []}
    except Exception:
        return {"days": []}


def record_hist():
    """每天记一次分数快照；同日覆盖，保留 400 天"""
    days = [d for d in _load_hist()["days"] if d.get("date") != date.today().isoformat()]
    days.append({"date": date.today().isoformat(),
                 "scores": {x["id"]: x["score"] for x in NODES}})
    days = sorted(days, key=lambda d: d["date"])[-KEEP:]
    os.makedirs(os.path.dirname(HIST), exist_ok=True)
    tmp = HIST + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"days": days}, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, HIST)
    return len(days)


def _at(days, back):
    target = (date.today() - timedelta(days=back)).isoformat()
    cand = [d for d in days if d["date"] <= target]
    return cand[-1] if cand else None


def trend(nid):
    """这一环的分数趋势：7/30/90 天前对比 + 最近 40 个点"""
    days = _load_hist()["days"]
    cur = None
    for d in reversed(days):
        if nid in d["scores"]:
            cur = d["scores"][nid]
            break
    if cur is None:
        return None
    out = {"n": len(days), "from": days[0]["date"], "cur": cur}
    for k in (7, 30, 90):
        a = _at(days, k)
        out["d%d" % k] = (cur - a["scores"][nid]) if (a and nid in a["scores"]) else None
    out["series"] = [d["scores"][nid] for d in days if nid in d["scores"]][-40:]
    return out


def export():
    record_hist()
    nodes = []
    for x in NODES:
        t = trend(x["id"]) or {}
        nodes.append({"id": x["id"], "n": x["n"], "theme": x["theme"], "theme_label": THEME_LABEL.get(x["theme"], ""),
                      "tier": x["tier"], "score": x["score"], "tradable": x["tradable"],
                      "who": x["who"], "a": x["a"], "note": x["note"], "est": x["est"],
                      "cr3": x["cr3"], "cycle": x["cyc"], "gap": x["gap"], "up": x["up"],
                      "d7": t.get("d7"), "d30": t.get("d30"), "d90": t.get("d90"),
                      "tn": t.get("n"), "ser": t.get("series") or [],
                      "par": x["par"]})
    return {
        "nodes": nodes,
        "profiles": {nm: {nd: weight(nm, nd) for nd in PROF.get(nm, {})} for nm in PROF},
        "name2nodes": {nm: [x["id"] for x in ns] for nm, ns in NAME2N.items()},
        "codes": CODE,
        "top": [{"n": x["n"], "theme": THEME_LABEL.get(x["theme"], ""), "score": x["score"],
                 "who": x["a"] or x["who"], "tradable": x["tradable"], "note": x["note"]}
                for x in rank(False, 18)],
    }


if __name__ == "__main__":
    import json, os
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    os.makedirs(os.path.join(base, "data"), exist_ok=True)
    with open(os.path.join(base, "data", "chain.json"), "w", encoding="utf-8") as f:
        json.dump(export(), f, ensure_ascii=False, indent=1)
    hits = sum(1 for x in NODES for _ in x["a"]) + sum(len(g[1]) for g in NA_GROUPS)
    print(f"节点 {len(NODES)} 个，覆盖标的 {hits} 条；写 data/chain.json")
    for x in rank(False, 8):
        print(f"  {x['score']:>3} {x['n']} {'✓' if x['tradable'] else '（买不到）'}")
