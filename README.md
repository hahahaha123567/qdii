# QDII

公开美股 QDII 市场数据看板，在一个静态站点内同时提供**场内 ETF 行情与溢价跟踪**和**场外支付宝可申购基金筛选**，支持通过 GitHub Actions 定时采集并部署到 GitHub Pages（如 `https://<user>.github.io/qdii/`）。

本项目仅处理公开市场数据，不引入任何个人持仓、账单、账号或资产信息。

## 核心功能

站点包含两个独立页面，顶部通过切换按钮互跳：

- **场内 ETF（`./`）**
  - 覆盖标普 500、纳斯达克 100 场内 QDII ETF 的区间收益率曲线与折溢价率走势。
  - 提供同指数多维评分表，并引入 VOO / QQQ 的美元及人民币参考基准用于横向对比。
  - 提供防守资产在现金分红再投资口径下的收益对比图。
- **场外支付宝基金（`./fund/`）**
  - 追踪支付宝渠道可申购的美股 QDII 基金，按「标普 500 候选」「纳指 100 候选」「忽略行业」「中国+香港持有超过 5%」分组呈现。
  - 自动核验申购状态与日限额、解析定期报告 PDF 提取最新持仓披露，并按人民币口径重算近 1 年 / 近 3 年收益差与年化跟踪误差。
  - 页首提供可交互的累计收益对比走势图，支持按时段切换与标的勾选。

## 技术栈与数据架构

- **无前端构建依赖**：Python 3.12 标准库、SQLite、原生 JavaScript 与 CSS。
- **静态渲染与文档解析**：使用 Pandoc 渲染场外报告页面，使用 Poppler (`pdftotext`) 提取定期报告 PDF 文本。
- **共用底层数据**：东方财富公开基金目录（`fundcode_search.js` → `data/shared/fund_catalog.js`）与欧洲央行历史参考汇率（`eurofxref-hist.xml` → `data/shared/ecb_fx.xml`）由 `scripts/shared_data.py` 统一解析并在 `data/shared/` 缓存单份当日快照，供场内与场外模块复用。
- **数据治理**：原始上游响应只新增归档、不直接修改；数据库、原始响应和本地缓存不进入源码提交，`seed/state.tar.gz` 作为公开历史启动包用于首次初始化。

## 环境依赖

- Python 3.12+
- Pandoc（场外页面 HTML 渲染）
- Poppler / `pdftotext`（基金定期报告 PDF 解析）
- Node.js 22+（可选，仅用于运行前端单元测试）

macOS 可通过 Homebrew 安装系统依赖：

```bash
brew install pandoc poppler
```

## 本地构建与预览

```bash
# 1. 初始化场内历史数据（首次运行或空目录时执行）
python3 scripts/site.py restore seed/state.tar.gz

# 2. 更新场内 ETF 行情（同时刷新 data/shared/ 中的基金目录与 ECB 汇率）
python3 scripts/qdii_market.py update

# 3. 刷新场外支付宝基金清单（自动复用 data/shared/ 中的当日缓存）
python3 scripts/build_pages.py \
  --output /tmp/qdii-report.md \
  --holdings-cache exports/.tmp/holdings.json \
  --returns-output /tmp/qdii-returns.js \
  --shared-dir data/shared

# 4. 统一构建静态站点到 dist/（输出 dist/index.html 与 dist/fund/index.html）
python3 scripts/site.py build dist \
  --fund-report /tmp/qdii-report.md \
  --fund-returns /tmp/qdii-returns.js

# 5. 本地预览
python3 -m http.server 8876 --directory dist --bind 127.0.0.1
```

访问 `http://127.0.0.1:8876/` 查看场内 ETF 页面，访问 `http://127.0.0.1:8876/fund/` 查看场外支付宝基金页面。

## 自动化更新与部署

仓库内置 GitHub Actions 工作流（[`.github/workflows/publish.yml`](.github/workflows/publish.yml)）：

1. 在仓库 **Settings → Pages → Build and deployment** 中将 **Source** 设为 **GitHub Actions**。
2. 工作流会在以下时机自动执行并发布站点：
   - 每日北京时间 `07:35`：按中美交易日历采集前一日场内 ETF 行情与共用底层数据。
   - 每日北京时间 `10:17`：刷新场外支付宝基金申购额度、定期报告持仓与跟踪指标。
   - 推送至 `main` 分支（测试通过后重建发布）或手动触发 **Run workflow**。
3. 运行状态通过 `market-state` prerelease 持久化，原始上游响应按月归档到 `market-raw-YYYY-MM` prerelease。
4. 跨年前需维护 [`config/qdii_trading_calendar.json`](config/qdii_trading_calendar.json)，避免未知年份被误判为普通工作日。

## 目录结构

```text
.
├── .github/workflows/publish.yml  # 定时采集、测试与 GitHub Pages 部署工作流
├── config/                        # 市场配置与中美交易日历
├── docs/                          # 数据口径、部署说明与刷新规范
├── exports/                       # 场外支付宝美股 QDII 导出文档
├── scripts/                       # 数据采集、指标计算与静态站点构建脚本
├── seed/state.tar.gz              # 公开历史启动状态包
├── site/                          # 场外基金页面模板、样式与交互脚本
├── web/qdii/                      # 场内 ETF 页面前端资源
└── tests/                         # Python 与 Node.js 自动化测试
```

## 验证命令

```bash
python3 -m unittest discover -s tests
node --test tests/*.test.mjs
```

## 参考文档

- [场内数据来源、计算口径及交易日历](docs/qdii-market-data.md)
- [场内部署、调度与状态持久化](docs/deployment.md)
- [场外支付宝美股 QDII 刷新规范](docs/alipay-us-qdii-refresh.md)
- [场外 Pages 定时发布与额度核验](docs/github-pages.md)
