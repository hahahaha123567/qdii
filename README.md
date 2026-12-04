# QDII

整合**场内ETF**（原 `qdii-observatory`）与**场外支付宝基金**（原 `qdii-fund`）的公开美股 QDII 看板，支持部署到短路径 GitHub Pages（如 `https://<user>.github.io/qdii/`）。只处理公开市场数据。

## 页面结构

- **场内ETF**（`./`）：标普500 / 纳斯达克100 场内 QDII 区间收益率图、溢价率图、同指数评分表（含 VOO / QQQ 美元与人民币参考），以及防守资产分红再投资收益图。
- **场外支付宝基金**（`./fund/`）：支付宝可申购美股 QDII 清单，按标普500候选、纳指100候选、忽略行业、中国+香港持有超过 5% 分组展示申购限额、持仓披露、收益差、年化跟踪误差与累计收益走势图。
- 两页顶部均提供 **场内ETF** / **场外支付宝基金** 切换按钮，保留各自完整功能。

## 共用底层数据

两模块共用的公开上游数据由 `scripts/shared_data.py` 统一解析，并在 `data/shared/` 只保留单份当日快照：

- 东方财富公开基金目录（`fundcode_search.js` → `data/shared/fund_catalog.js`）
- 欧洲央行历史参考汇率（`eurofxref-hist.xml` → `data/shared/ecb_fx.xml`）
- 站点共享单份 `favicon.svg`（`dist/favicon.svg`）

## 本地构建与预览

```bash
# 1. 初始化场内数据（首次或空目录）
python3 scripts/site.py restore seed/state.tar.gz

# 2. 更新场内行情（同时刷新 data/shared/ 中的基金目录与 ECB 汇率）
python3 scripts/qdii_market.py update

# 3. 刷新场外支付宝基金清单（自动复用 data/shared/ 中的当日基金目录与 ECB 汇率）
python3 scripts/build_pages.py \
  --output /tmp/qdii-report.md \
  --holdings-cache exports/.tmp/holdings.json \
  --returns-output /tmp/qdii-returns.js \
  --shared-dir data/shared

# 4. 统一构建静态站点到 dist/（dist/index.html 与 dist/fund/index.html）
python3 scripts/site.py build dist \
  --fund-report /tmp/qdii-report.md \
  --fund-returns /tmp/qdii-returns.js

# 5. 本地预览
python3 -m http.server 8876 --directory dist --bind 127.0.0.1
```

## 验证命令

```bash
python3 -m unittest discover -s tests
node --test tests/*.test.mjs
```

## 文档

- [场内数据来源、计算口径及交易日历](docs/qdii-market-data.md)
- [场内部署、调度与状态持久化](docs/deployment.md)
- [场外支付宝美股 QDII 刷新规范](docs/alipay-us-qdii-refresh.md)
- [场外 Pages 定时发布与额度核验](docs/github-pages.md)
