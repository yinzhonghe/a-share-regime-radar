# 数据说明

这里只提交小体积配置和最新快照，方便看板开箱即用。

- `theme.json`：核心 16 条赛道的最新阶段与新闻信号。
- `snapshot150.json`：175 只核心池的最新分级快照，用于次日状态变化对比。
- `consensus.json`：一致预期快照。
- `news.json`：新闻信号输入；`news_hist.json`：新闻信号历史。
- `boards.json` / `boards_scan.json`：行业与概念板块清单。
- `chain.json` / `chain_hist.json`：产业链瓶颈图谱与历史。
- `week_scan.json` / `week_scan_top.json`：全市场周扫描全量结果与首屏摘要。

运行时缓存目录 `kline/`、`commodity/`、`boards/` 不提交，首次运行会重新抓取东方财富公开接口。
