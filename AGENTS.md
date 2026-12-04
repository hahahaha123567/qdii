# QDII

本项目整合原 `qdii-observatory`（场内ETF）与 `qdii-fund`（场外支付宝基金），只处理公开市场数据，不引入个人持仓、账单、账号或资产报告。

- Python 3.12 标准库、SQLite、原生 JavaScript，无前端构建依赖；场外页面渲染使用 Pandoc 与 Poppler (`pdftotext`)
- 场内 ETF 数据口径与交易日规则见 `docs/qdii-market-data.md`；部署与持久化见 `docs/deployment.md`
- 场外支付宝基金刷新规范见 `docs/alipay-us-qdii-refresh.md`；Pages 额度核验见 `docs/github-pages.md`
- 共用底层数据（东方财富公开基金目录 `fund_catalog.js`、欧洲央行历史汇率 `ecb_fx.xml`）由 `scripts/shared_data.py` 统一解析并在 `data/shared/` 缓存单份，当日内跨模块复用
- 原始响应只新增归档，不直接修改；数据库、原件与共用缓存不进入源码提交，`seed/state.tar.gz` 是审核过的公开历史启动包
- 最终输出站点包含两个完整页面并通过顶部切换按钮互跳：`dist/index.html`（场内ETF）与 `dist/fund/index.html`（场外支付宝基金），保持两页各自既有的数据口径与交互完整性
- 用户说「刷新文档」「刷新支付宝美股 QDII 文档」时，按 `docs/alipay-us-qdii-refresh.md` 查询最新数据并原地更新 `exports/2026-12-03-alipay-us-qdii.md`
- 修改后运行 `python3 -m unittest discover -s tests` 和 `node --test tests/*.test.mjs`
- 新年度前维护 `config/qdii_trading_calendar.json`；不能把未知年份当普通工作日
