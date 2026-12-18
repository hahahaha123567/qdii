"""验证共用底层数据复用与双页统一构建及互跳导航。"""
from datetime import date
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / 'scripts') not in sys.path:
    sys.path.insert(0, str(ROOT / 'scripts'))

import build_pages
import refresh_analytics
import shared_data

spec = importlib.util.spec_from_file_location('qdii_site', ROOT / 'scripts/site.py')
site = importlib.util.module_from_spec(spec)
spec.loader.exec_module(site)


class UnifiedProjectTest(unittest.TestCase):
    def test_shared_catalog_is_reused_without_duplicate_download(self):
        today = date(2026, 12, 4)
        catalog_js = 'var r = [["017641","","摩根标普500指数人民币A","QDII-指数",""]];'
        market_js = 'var db = {datas:[["017641","摩根标普500指数人民币A","指数型-海外股票","","","限大额","","","","10"]]};'
        requested = []

        def fake_fetch(url, *, binary=False):
            requested.append(url)
            if url == build_pages.MARKET:
                return market_js
            raise AssertionError(f'不应重复请求共用目录: {url}')

        with tempfile.TemporaryDirectory() as tmp:
            shared_dir = Path(tmp) / 'shared'
            shared_data.save_shared_source(shared_dir, 'fund_catalog.js', catalog_js, today)
            with patch.object(build_pages, 'fetch', side_effect=fake_fetch):
                directory, market = build_pages.load_public(shared_dir=shared_dir, as_of=today)
            self.assertIn('017641', directory)
            self.assertIn('017641', market)
            self.assertEqual(requested, [build_pages.MARKET])
            # 跨日后不再复用旧缓存
            self.assertIsNone(shared_data.read_shared_source(shared_dir, 'fund_catalog.js', date(2026, 12, 5)))

    def test_shared_ecb_fx_is_reused_without_duplicate_download(self):
        today = date(2026, 12, 4)
        ecb_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01" '
            'xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">'
            '<Cube><Cube time="2026-12-03">'
            '<Cube currency="USD" rate="1.05"/><Cube currency="CNY" rate="7.60"/>'
            '</Cube></Cube></gesmes:Envelope>'
        )
        sp500_json = json.dumps({
            'chart': {'result': [{
                'meta': {'symbol': '^SP500TR', 'currency': 'USD', 'exchangeTimezoneName': 'America/New_York'},
                'timestamp': [1796331600],  # 2026-12-03 EST
                'indicators': {'quote': [{'close': [12000.0]}]},
            }]}
        })
        nasdaq_json = json.dumps({'aaData': [{'TimeStamp': '2026-12-03T00:00:00', 'Value': 24000.0}]})
        requested = []

        def fake_fetch(url, *, binary=False, data=None):
            requested.append(url)
            if 'SP500TR' in url:
                return sp500_json
            if url == refresh_analytics.NASDAQ_OFFICIAL and data and data.get('id') == 'XNDX':
                return nasdaq_json
            raise AssertionError(f'不应重复请求共用 ECB 汇率或意外端点: {url}')

        with tempfile.TemporaryDirectory() as tmp:
            shared_dir = Path(tmp) / 'shared'
            shared_data.save_shared_source(shared_dir, 'ecb_fx.xml', ecb_xml, today)
            benchmarks, available, _ = refresh_analytics.load_benchmarks(
                today, fake_fetch, shared_dir=shared_dir
            )
            self.assertIn(date(2026, 12, 3), available)
            self.assertAlmostEqual(benchmarks['SP500TR'][date(2026, 12, 3)], 12000.0 * (7.60 / 1.05))
            self.assertIn(refresh_analytics.NASDAQ_OFFICIAL, requested)
            self.assertFalse(any('ecb.europa.eu' in url for url in requested))

    def test_unified_site_build_outputs_both_pages_with_switcher(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)
            shutil.copytree(ROOT / 'web', target / 'web')
            shutil.copytree(ROOT / 'site', target / 'site')
            shutil.copytree(ROOT / 'scripts', target / 'scripts')
            report = target / 'report.md'
            report.write_text(
                '# 支付宝可申购美股 QDII\n\n## 1 标普500候选\n\n'
                '| 分类 | 基金 | 支付宝代码 |\n| --- | --- | --- |\n'
                '| 标普 500 | 测试基金 | `017641` |\n',
                encoding='utf-8',
            )
            returns_js = target / 'returns-data.js'
            returns_js.write_text('globalThis.qdiiReturns = {};\n', encoding='utf-8')
            with patch.object(site, 'ROOT', target):
                site.restore(ROOT / 'seed/state.tar.gz')
                site.build(target / 'dist', fund_report=report, fund_returns=returns_js)

            etf_html = (target / 'dist/index.html').read_text(encoding='utf-8')
            fund_html = (target / 'dist/fund/index.html').read_text(encoding='utf-8')

            # 场内ETF 页完整且含切换按钮
            self.assertIn('<title>qdii</title>', etf_html)
            self.assertIn('场内ETF', etf_html)
            self.assertIn('href="./fund/"', etf_html)
            self.assertIn('场外支付宝基金', etf_html)
            self.assertNotIn('href="/', etf_html)
            self.assertNotIn('src="/', etf_html)

            # 场外支付宝基金页完整且含切换按钮，共享根目录 favicon
            self.assertIn('<title>qdii</title>', fund_html)
            self.assertIn('场外支付宝基金', fund_html)
            self.assertIn('href="../"', fund_html)
            self.assertIn('场内ETF', fund_html)
            self.assertIn('href="../favicon.svg"', fund_html)
            self.assertIn('id="TOC"', fund_html)
            self.assertTrue((target / 'dist/favicon.svg').exists())
            self.assertFalse((target / 'dist/fund/favicon.svg').exists())
            self.assertTrue((target / 'dist/fund/returns-data.js').exists())


if __name__ == '__main__':
    unittest.main()
