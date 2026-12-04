import io
import json
from contextlib import redirect_stderr
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scripts import build_pages as build
from scripts import refresh_analytics as analytics


class PagesTest(TestCase):
    def test_quarterly_report_uses_target_etf_weight_as_pct_of_net_assets(self):
        document = (
            '广发纳斯达克100交易型开放式指数证券投资基金联接基金（QDII）\n'
            '2026年第3季度报告\n报告送出日期：2026 年 10 月 27 日\f'
            '2.1.1 目标基金基本情况\n基金名称 广发纳斯达克100交易型开放式指数证券投资基金\n'
            '基金主代码 159941\n'
            '5.2 报告期末在各个国家（地区）证券市场的股票及存托凭证投资分布\n'
            '本基金本报告期末未持有股票及存托凭证。\n'
            '5.9 报告期末按公允价值占基金资产净值比例大小排序的前十名基金投资明细\n'
            '1\n广发纳斯达克100交易型开放式指数证券投资基金\n股票型\n19,213,210,025.49 90.61\n'
            '2\nProShares UltraPro QQQ\n股票型\n265,037,630.97 1.25\n'
            '5.10 投资组合报告附注\n'
        )
        summary, published, target, method = analytics.parse_disclosure(document)
        self.assertIn('159941 占净值 90.61%', summary)
        self.assertIn('基金投资', summary)
        self.assertEqual((published, target, method), (date(2026, 10, 27), 'XNDX', 'ETF 联接'))

    def test_unchanged_announcement_reuses_holdings_without_downloading_pdf(self):
        prior = analytics.Disclosure('2026-10-27', '2026-10-27', '目标 ETF 159941 占净值 90.61%',
                                     'XNDX', 'ETF 联接', 'https://example.org/prior.pdf')
        requests = []

        def fetch(url):
            requests.append(url)
            return json.dumps({'ErrCode': 0, 'Data': [
                {'FUNDCODE': '270042', 'TITLE': '2026年第3季度报告', 'ATTACHTYPE': '0',
                 'PUBLISHDATEDesc': '2026-10-27', 'ID': 'AN202610271830977495'},
            ]})

        self.assertEqual(analytics.refresh_disclosure('270042', date(2026, 12, 4), fetch, prior), prior)
        self.assertEqual(requests, [analytics.ANNOUNCEMENTS.format(code='270042')])

    def test_public_sale_status_requires_positive_available_purchase_quota(self):
        page = ('<script>window.context = {"success":true,"materialInfo":{"fundCode":"022525",'
                '"fundBrief":{"fundCode":"022525","saleStatus":"正常申购","purchaseMinMount":"1.00"},'
                '"titleInfo":{"fundLimit":"0--"}}};</script>')
        sale, minimum = build.parse_ant(page, '022525')
        self.assertTrue(sale)
        self.assertEqual(minimum, Decimal('1.00'))
        self.assertEqual(build.resolve_quota(minimum, ('限大额', '2')), '2')
        self.assertEqual(build.resolve_quota(minimum, ('开放申购', '100000000000')), '开放')
        self.assertIsNone(build.resolve_quota(minimum, ('限大额', '0.50')))
        self.assertIsNone(build.resolve_quota(minimum, ('暂停申购', '200')))
        for maximum in ('', '0'):
            with self.assertRaisesRegex(ValueError, '未核实正额度'):
                build.resolve_quota(minimum, ('限大额', maximum))

    def test_applicable_notice_only_overrides_on_effective_dates(self):
        notice = {'017641': {'from': '2026-12-04', 'through': '2026-12-04',
                            'limit': '10', 'source': 'https://example.org/notice.pdf'}}
        self.assertEqual(build.active_notices(notice, date(2026, 12, 4)), {'017641': '10'})
        self.assertEqual(build.active_notices(notice, date(2026, 12, 3)), {})
        self.assertEqual(build.active_notices(notice, date(2026, 12, 5)), {})

    def test_live_catalog_expands_beyond_last_published_codes(self):
        document = Path('exports/2026-12-03-alipay-us-qdii.md').read_text()
        stored = build.parse_report(document)
        catalog = {
            '027001': ('某基金纳斯达克100指数人民币D', '指数型-海外股票'),
            '027002': ('某基金全球精选混合(QDII)A', 'QDII-混合偏股'),
            '027003': ('某基金标普500指数美元A', '指数型-海外股票'),
            '027004': ('某基金美国消费股票人民币A', 'QDII-普通股票'),
        }
        universe = build.discover(catalog, stored, {})
        self.assertEqual(universe['027001'], '纳斯达克 100 候选')
        self.assertEqual(universe['027004'], '消费')
        self.assertIsNone(universe['027002'])
        self.assertNotIn('027003', universe)
        self.assertIn('017641', universe)

    def test_selects_only_verified_shares_before_fetching_analytics(self):
        document = Path('exports/2026-12-03-alipay-us-qdii.md').read_text()
        stored = build.parse_report(document)
        result = build.select_rows(
            stored, {'019305': ('标普 500 候选', '摩根标普500指数(QDII)人民币C', '10'),
                     '027001': ('纳斯达克 100 候选', '某基金纳斯达克100指数D', '20')}
        )
        self.assertEqual(result['标普 500 候选'][0][2:4], ['`019305`', '10'])
        self.assertEqual(result['纳斯达克 100 候选'][0][2:4], ['`027001`', '20'])
        self.assertTrue(all(len(row) == 5 for rows in result.values() for row in rows))

    def test_build_without_secret_publishes_only_publicly_verified_codes(self):
        directory = [
            ['017641', '', '摩根标普500指数人民币A', '指数型-海外股票'],
            ['019305', '', '摩根标普500指数人民币C', '指数型-海外股票'],
            ['027001', '', '某基金纳斯达克100指数D', '指数型-海外股票'],
            ['027002', '', '某基金纳斯达克100指数I', '指数型-海外股票'],
            ['027003', '', '某基金纳斯达克100指数E', '指数型-海外股票'],
            ['027004', '', '某基金全球精选混合(QDII)A', 'QDII-混合偏股'],
        ]
        market = [
            ['017641', '', '', '', '', '限大额', '', '', '', '10'],
            ['019305', '', '', '', '', '限大额', '', '', '', '10'],
            ['027002', '', '', '', '', '限大额', '', '', '', '0'],
            ['027003', '', '', '', '', '限大额', '', '', '', '0.50'],
            ['027004', '', '', '', '', '限大额', '', '', '', '100'],
        ]

        days = [date(2022, 12, 2) + timedelta(weeks=i) for i in range(210)]
        market_values = {day: 100 + i for i, day in enumerate(days)}
        benchmarks = ({symbol: market_values for symbol in analytics.BENCHMARKS},
                      set(days), dict(zip(days[1:], days)))
        downloaded = []

        def fetch(url, *, binary=False):
            if url == build.DIRECTORY:
                return 'var r=' + json.dumps(directory)
            if url == build.MARKET:
                return 'var db={datas:' + json.dumps(market) + '}'
            if url == build.MARKET_FUND.format(code='027001'):
                return json.dumps({'ErrCode': 0, 'Datas': {'SGZT': '限大额', 'MAXSG': '20'}})
            if url == build.MARKET_FUND.format(code='027002'):
                return json.dumps({'ErrCode': 0, 'Datas': {'SGZT': '限大额', 'MAXSG': ''}})
            for code in ('019305', '027001'):
                if url == analytics.ANNOUNCEMENTS.format(code=code):
                    return json.dumps({'ErrCode': 0, 'Data': [
                        {'FUNDCODE': code, 'TITLE': '2026年第3季度报告', 'ATTACHTYPE': '0',
                         'PUBLISHDATEDesc': '2026-10-27', 'ID': 'AN202610279876543210'},
                    ]})
                if url == analytics.NET_VALUES.format(code=code, date=date(2026, 12, 4)):
                    records = [{'x': int(datetime(d.year, d.month, d.day, tzinfo=build.SHANGHAI).timestamp() * 1000),
                                'y': 100 + 2 * i} for i, d in enumerate(days)]
                    return f'var fS_code = "{code}"; var Data_netWorthTrend = {json.dumps(records)};'
                if url == analytics.FUND_ACTIONS.format(code=code):
                    return ('除息日</th><tbody><tr><td>暂无分红信息!</td></tr></tbody>'
                            '拆分折算日</th><tbody>暂无拆分信息!</tbody>')
            if url == analytics.REPORT_PDF.format(identifier='AN202610279876543210') and binary:
                downloaded.append(url)
                return b'%PDF-fixture'
            code = url.rsplit('=', 1)[1]
            status = '正常申购' if code in {row[0] for row in directory[1:]} else '不可售'
            material = {'fundCode': code, 'fundBrief': {
                'fundCode': code, 'saleStatus': status, 'purchaseMinMount': '1',
            }}
            return 'window.context = ' + json.dumps({'success': True, 'materialInfo': material})

        with TemporaryDirectory() as temp:
            output = Path(temp) / 'report.md'
            state = Path(temp) / 'holdings.json'
            returns = Path(temp) / 'returns-data.js'
            state.write_text(json.dumps({'027001': {
                'announced': '2026-07-20', 'published': '2026-07-20', 'holdings': '美国上市股票 85.00%',
                'target': 'XNDX', 'method': '正式指数跟踪', 'url': 'https://example.org/older.pdf',
            }}))
            args = ['build_pages.py', '--output', str(output), '--holdings-cache', str(state),
                    '--returns-output', str(returns)]
            report = (
                '某基金纳斯达克100指数\n报告送出日期：2026年10月27日\n'
                '5.2 报告期末在各个国家（地区）的股票投资分布\n美国 1,000.00 96.00\n'
                '5.3 报告期末按行业分类的股票投资组合\n'
            ).encode()
            with (patch.object(build, 'fetch', side_effect=fetch), patch('sys.argv', args),
                  patch.object(build, 'datetime') as clock,
                  patch.object(analytics, 'load_benchmarks', return_value=benchmarks),
                  patch.object(analytics.subprocess, 'run', return_value=CompletedProcess([], 0, report, b''))):
                clock.now.return_value = datetime(2026, 12, 4, tzinfo=build.SHANGHAI)
                build.main()
                build.main()
            page = output.read_text()
            self.assertIn('`027001` | 20', page)
            self.assertIn('`019305` | 10', page)
            self.assertNotIn('`017641`', page)
            self.assertNotIn('`027002`', page)
            self.assertNotIn('`027003`', page)
            self.assertNotIn('`027004`', page)
            self.assertIn('2 个待复核候选', page)
            self.assertEqual(len(downloaded), 1)
            self.assertNotIn('美国上市股票 85.00%', page)
            self.assertEqual(json.loads(state.read_text())['027001']['announced'], '2026-10-27')
            charts = json.loads(returns.read_text().split(' = ', 1)[1].removesuffix(';\n'))
            self.assertEqual([fund['code'] for fund in charts['SP500TR']['funds']], ['019305'])
            self.assertEqual([fund['code'] for fund in charts['XNDX']['funds']], ['027001'])
            self.assertEqual(charts['XNDX']['funds'][0]['history'][-1][0], days[-1].isoformat())
            self.assertEqual(charts['XNDX']['benchmark'][-1][0], days[-1].isoformat())
            self.assertRegex(page, r'`027001` \| 20 \| 美国上市股票 96.00% \| 正式指数跟踪 \| 2026-10-27 \| [+-]\d')
            self.assertIn(days[-1].isoformat(), page)

    def test_fetch_uses_60s_timeout_for_large_files(self):
        observed = []

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return b'ok'

        def fake_urlopen(request, timeout):
            observed.append((request.full_url, timeout))
            return FakeResponse()

        with patch.object(build, 'urlopen', side_effect=fake_urlopen):
            build.fetch(analytics.NASDAQ)
            build.fetch(analytics.ECB)
            build.fetch(analytics.REPORT_PDF.format(identifier='AN123'), binary=True)
            build.fetch(build.DIRECTORY)
            build.fetch(build.ANT.format(code='019305'))

        self.assertEqual([timeout for _, timeout in observed], [60, 60, 60, 60, 20])

    def test_fetch_nasdaq_csv_uses_official_primary_and_fred_fallback(self):
        official_payload = json.dumps({
            'aaData': [
                {'TimeStamp': '2026-12-04T00:00:00', 'Value': None},
                {'TimeStamp': '2026-12-03T00:00:00', 'Value': 33780.36},
                {'TimeStamp': '2026-12-02T00:00:00', 'Value': 33479.89},
            ]
        })

        def primary_fetch(url, *, binary=False, data=None):
            if url == analytics.NASDAQ_OFFICIAL and data and data.get('id') == 'XNDX':
                return official_payload
            raise AssertionError(f'unexpected url: {url}')

        csv_text = analytics.fetch_nasdaq_csv(date(2026, 12, 4), primary_fetch)
        self.assertEqual(
            csv_text,
            'observation_date,NASDAQXNDX\n2026-12-02,33479.89\n2026-12-03,33780.36\n',
        )

        def fallback_fetch(url, *, binary=False, data=None):
            if url == analytics.NASDAQ_OFFICIAL:
                raise TimeoutError('official timeout')
            if url == analytics.NASDAQ:
                return 'observation_date,NASDAQXNDX\n2026-12-03,33780.36\n'
            raise AssertionError(f'unexpected url: {url}')

        self.assertIn('33780.36', analytics.fetch_nasdaq_csv(date(2026, 12, 4), fallback_fetch))

    def test_load_benchmarks_error_includes_source_name_and_url(self):
        def fake_fetch(url, *, binary=False, data=None):
            if 'SP500TR' in url:
                return '{}'
            if url == analytics.NASDAQ_OFFICIAL:
                raise TimeoutError('official timed out')
            if 'NASDAQXNDX' in url:
                raise TimeoutError('The read operation timed out')
            raise AssertionError(f'unexpected url: {url}')

        with TemporaryDirectory() as temp:
            with self.assertRaises(RuntimeError) as context:
                analytics.load_benchmarks(Path(temp), date(2026, 12, 4), fake_fetch)
        message = str(context.exception)
        self.assertIn('纳斯达克100总回报指数', message)
        self.assertIn(analytics.NASDAQ_OFFICIAL, message)
        self.assertIn(analytics.NASDAQ, message)
        self.assertIn('The read operation timed out', message)

    def test_refresh_rows_continues_when_benchmarks_fail(self):
        groups = {
            '标普 500 候选': [
                ['标普 500', '[博时标普500](https://example.org/old.pdf)', '`019305`', '10', '旧持仓'],
            ],
        }
        previous = {
            '019305': analytics.Disclosure(
                '2026-10-27', '2026-10-27', '美国上市股票 95.00%', 'SP500TR', '正式指数跟踪',
                'https://pdf.dfcfw.com/pdf/H2_AN202610279876543210_1.pdf',
            ),
        }

        def fake_fetch(url, *, binary=False):
            if 'SP500TR' in url:
                raise TimeoutError('The read operation timed out')
            if url == analytics.ANNOUNCEMENTS.format(code='019305'):
                return json.dumps({'ErrCode': 0, 'Data': [
                    {'FUNDCODE': '019305', 'TITLE': '2026年第3季度报告', 'ATTACHTYPE': '0',
                     'PUBLISHDATEDesc': '2026-10-27', 'ID': 'AN202610279876543210'},
                ]})
            raise AssertionError(f'unexpected url: {url}')

        stderr = io.StringIO()
        with redirect_stderr(stderr):
            rows, errors, updated, chart_data = analytics.refresh_rows(
                groups, build.CANDIDATE_SECTIONS, date(2026, 12, 4), fake_fetch, 2, previous,
            )
        self.assertIn('基准数据获取失败', stderr.getvalue())
        self.assertIn('标普500总回报指数', stderr.getvalue())
        self.assertIn('finance.yahoo.com', stderr.getvalue())
        self.assertEqual(errors, {})
        self.assertEqual(chart_data, {})
        self.assertEqual(len(rows['标普 500 候选']), 1)
        row = rows['标普 500 候选'][0]
        self.assertEqual(row[4], '美国上市股票 95.00%')
        self.assertEqual(row[7:12], ['—', '—', '—', '—', '—'])
        self.assertIn('019305', updated)
