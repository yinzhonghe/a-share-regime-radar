# A股规律雷达

A 股规律监测工具：**核心赛道雷达 + 全市场板块周扫描 + 每日收盘复盘看板**。

项目只做公开行情数据的结构化观察，不预测涨跌，不构成投资建议。

## 功能

- **核心赛道雷达（16 条产业主线）**：按 60/20 周相对沪深300 超额、52 周位置、成交额扩散等指标，识别“回调中 / 蓄势 / 早期 / 启动 / 主升 / 过热 / 退潮 / 无信号”阶段。
- **新闻信号 S0-S4**：把订单、扩产、涨价、政策、技术路线等事件分级，只有 S3/S4 视为有效信号。
- **每日收盘复盘**：对 175 只核心池标的计算滚动 52 周区间位置、中轴年漂移、回归 t、方差比，并结合商品驱动、一致预期分级为“破位 / 陷阱 / 预警 / 观察 / 高位 / 正常”。
- **全市场板块周扫描**：扫描东方财富行业与概念板块，按同一套相对强弱口径打分，补充核心 16 条之外的候选，不自动并入核心雷达。
- **静态看板**：`dashboard/index.html` 可直接打开，支持赛道明细、商品映射、全市场板块筛选与深链。

## 快速开始

环境：Python 3.10+，仅使用标准库，无需安装第三方依赖。

```powershell
# 1) 重算 16 条赛道与新闻信号
python tools/theme.py

# 2) 生成收盘日报和看板数据
python tools/monitor_v2.py close

# 3) 可选：全市场板块周扫描
python tools/week_scan.py

# 4) 打开静态看板
start dashboard/index.html
```

产物：

- `reports/日报_YYYY-MM-DD.md`
- `dashboard/dashboard.json`
- `dashboard/dashboard_data.js`
- `data/theme.json`
- 周扫描：`reports/周扫描_YYYY-MM-DD.md`、`data/week_scan.json`、`dashboard/scan_data.js`

## 每日自动运行

`.github/workflows/daily.yml` 已配置为：

- 每周一至周五 **07:00 UTC / 15:00 北京时间** 自动运行；
- 依次执行 `python tools/theme.py` 与 `python tools/monitor_v2.py close`；
- 将当日日报、看板数据和状态快照提交回仓库；
- 支持在 GitHub Actions 页面手动 `Run workflow`。

> GitHub 定时任务使用 UTC。公开仓库长期无活动时，GitHub 可能自动暂停 schedule，需要在 Actions 页面重新启用。定时任务也可能延迟数分钟到数十分钟。

## 目录

```text
.
├─ tools/                 # 取数、指标、分级、日报与周扫描
├─ dashboard/             # 静态看板与数据快照
├─ data/                  # 小体积配置与最新快照
├─ reports/               # 日报与周扫描报告
└─ .github/workflows/     # GitHub Actions
```

## 数据与限制

- 行情、商品主力连续、一致预期均来自东方财富公开 HTTP 接口，不需要 API Key。
- `data/kline/`、`data/commodity/`、`data/boards/` 是运行时缓存，不提交；首次运行会重新抓取。
- 东方财富接口存在限流和区域网络差异。GitHub Runner 取数失败时，任务会失败并保留错误日志；本地网络通常更稳定。
- “观察”只表示价格处于低位、驱动未继续恶化，样本外检验仅跑平基准，**不是买入信号**。
- 本项目不处理账户、交易、下单，也不提供投资建议。

## License

MIT
