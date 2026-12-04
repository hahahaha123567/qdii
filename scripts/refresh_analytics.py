import json
import math
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from .shared_data import ECB_FX_URL, read_shared_source, save_shared_source
    from .update_similarity import BENCHMARKS, benchmark_histories, fund_comparison, nav_history, report_identity
else:
    from shared_data import ECB_FX_URL, read_shared_source, save_shared_source
    from update_similarity import BENCHMARKS, benchmark_histories, fund_comparison, nav_history, report_identity

ANNOUNCEMENTS = ('https://api.fund.eastmoney.com/f10/JJGG?fundcode={code}'
                 '&pageIndex=1&pageSize=20&type=3')
REPORT_PDF = 'https://pdf.dfcfw.com/pdf/H2_{identifier}_1.pdf'
NET_VALUES = 'https://fund.eastmoney.com/pingzhongdata/{code}.js?asof={date}'
FUND_ACTIONS = 'https://fundf10.eastmoney.com/fhsp_{code}.html'
SP500 = ('https://{host}.finance.yahoo.com/v8/finance/chart/%5ESP500TR'
         '?period1=915148800&period2={end}&interval=1d')
NASDAQ_OFFICIAL = 'https://indexes.nasdaqomx.com/Index/HistoryData'
NASDAQ = 'https://fred.stlouisfed.org/graph/fredgraph.csv?id=NASDAQXNDX'
ECB = ECB_FX_URL
SECTION = re.compile(r'^[ \t]*\d+\.\d+(?:\.\d+)*[ \t]+([\u4e00-\u9fff].*)$', re.M)
PORTFOLIO_VALUE = r'[\d,]+\.\d{2}[ \t]+(\d+\.\d{2})\s*%?'
SHARE_CODE = re.compile(r'`(\d{6})`')


@dataclass(frozen=True)
class Disclosure:
    announced: str
    published: str
    holdings: str
    target: str | None
    method: str
    url: str


def report_section(text, title):
    sections = list(SECTION.finditer(text))
    for current, following in zip(sections, sections[1:]):
        if re.search(title, current[1]) and not re.search(r'[…\.]{3}', current[1]):
            return text[current.end():following.start()]
    return ''


def country_ratio(section, country):
    match = re.search(rf'^[ \t]*(?:{country})[ \t]+{PORTFOLIO_VALUE}$', section, re.M)
    return match[1] if match else None


def parse_disclosure(text):
    published, target, method = report_identity(text)
    text = text.replace('\f', '\n')
    countries = report_section(text, r'国家.*(?:股票|权益)')
    usa = country_ratio(countries, r'美国(?:市场)?')
    china = country_ratio(countries, r'中国(?:内地|大陆)?')
    hong_kong = country_ratio(countries, r'(?:中国)?香港(?:特别行政区)?')
    entries = []
    if usa is not None:
        entries.append(f'美国上市股票 {usa}%')
    if china is not None or hong_kong is not None:
        entries.append(f'中国内地 {china or "0.00"}%，中国香港 {hong_kong or "0.00"}%')

    holding_text = report_section(text, r'基金投资明细|投资基金明细')
    holdings = re.findall(rf'^(\d{{1,2}})[ \t\n]+(.*?)[ \t\n]+{PORTFOLIO_VALUE}$',
                          holding_text, re.M | re.S)
    target_text = report_section(text, r'目标基金基本情况')
    target_code = re.search(r'基金主代码\s+(\d{6})', target_text)
    target_name = re.search(r'基金名称\s+([^\n]+)', target_text)
    if target_code and target_name:
        name = re.sub(r'\s+', '', target_name[1])
        weight = next((weight for _, name_text, weight in holdings
                       if name in re.sub(r'\s+', '', name_text)), None)
        entries.append(f'目标 ETF {target_code[1]}' + (f' 占净值 {weight}%' if weight else ''))
    if holdings and (len(holdings) > 1 or not target_code):
        total = sum(float(weight) for _, _, weight in holdings)
        entries.append(f'前 {len(holdings)} 项基金投资合计占净值 {total:.2f}%')
    if not entries and re.search(r'未持有(?:股票|权益投资)', countries):
        entries.append('季报未列直接股票持仓')

    industry = report_section(text, r'按行业分类.*(?:股票|权益)')
    sectors = re.findall(rf'^([\u4e00-\u9fff]+)(?:[ \t]+[A-Za-z &-]+)?\s+{PORTFOLIO_VALUE}$',
                         industry, re.M)
    sectors = sorted(((float(weight), name) for name, weight in sectors
                      if name not in ('合计', '总计')), reverse=True)[:3]
    entries.extend(f'{name} {weight:.2f}%' for weight, name in sectors)
    if not entries:
        raise ValueError('定期报告中未识别到可核实的市场仓位或底层')
    return '；'.join(entries), published, target, method


def latest_report(code, as_of, fetch):
    feed = json.loads(fetch(ANNOUNCEMENTS.format(code=code)))
    if feed.get('ErrCode') != 0:
        raise ValueError('定期报告目录不可用')
    reports = []
    for entry in feed.get('Data') or []:
        title = entry['TITLE']
        if (entry['FUNDCODE'] != code or entry['ATTACHTYPE'] != '0' or '摘要' in title
                or not re.search(r'第\s*[1234一二三四]\s*季度报告|半年度报告|中期报告|年度报告', title)):
            continue
        published = date.fromisoformat(entry['PUBLISHDATEDesc'])
        if published <= as_of and re.fullmatch(r'AN\d+', entry['ID']):
            reports.append((published, entry['ID']))
    if not reports:
        raise ValueError('没有可用的公开定期报告')
    published, identifier = max(reports)
    return published, REPORT_PDF.format(identifier=identifier)


def refresh_disclosure(code, as_of, fetch, previous):
    published, url = latest_report(code, as_of, fetch)
    if previous:
        if published.isoformat() <= previous.announced:
            return previous
        if url == previous.url:
            return replace(previous, announced=published.isoformat())
    pdf = fetch(url, binary=True)
    if not pdf.startswith(b'%PDF-'):
        raise ValueError('定期报告响应不是 PDF')
    report = subprocess.run(['pdftotext', '-raw', '-', '-'], input=pdf, capture_output=True, check=False)
    if report.returncode:
        raise ValueError(f'定期报告 PDF 无法提取文本（退出码 {report.returncode}）')
    holdings, report_date, target, method = parse_disclosure(report.stdout.decode('utf-8'))
    if report_date > as_of or report_date > published:
        raise ValueError('PDF 送出日期晚于本次披露日期')
    return Disclosure(published.isoformat(), report_date.isoformat(), holdings, target, method, url)


def nasdaq_official_csv(payload):
    data = json.loads(payload)
    rows = [
        (entry['TimeStamp'][:10], entry['Value'])
        for entry in data.get('aaData') or []
        if entry.get('TimeStamp') and entry.get('Value') is not None
    ]
    if not rows:
        raise ValueError('Nasdaq 官方接口未返回有效 XNDX 历史数据')
    rows.sort(key=lambda item: item[0])
    return 'observation_date,NASDAQXNDX\n' + '\n'.join(f'{day},{value}' for day, value in rows) + '\n'


def fetch_nasdaq_csv(as_of, fetch):
    official_error = None
    try:
        payload = fetch(NASDAQ_OFFICIAL, data={
            'id': 'XNDX',
            'startDate': '1999-03-04',
            'endDate': as_of.isoformat(),
            'timeOfDay': 'EOD',
        })
        return nasdaq_official_csv(payload)
    except (ValueError, KeyError, TypeError, OSError) as error:
        official_error = error
    try:
        return fetch(NASDAQ)
    except (ValueError, KeyError, TypeError, OSError) as fred_error:
        raise RuntimeError(
            f'纳斯达克100总回报指数获取失败：'
            f'Nasdaq官方（{NASDAQ_OFFICIAL}）{official_error}；'
            f'FRED备用（{NASDAQ}）{fred_error}'
        ) from fred_error


def load_benchmarks(snapshot, as_of, fetch, shared_dir=None):
    end = int(datetime.combine(as_of + timedelta(days=1), time(), tzinfo=timezone.utc).timestamp())
    last_sp500_error = None
    last_sp500_url = None
    for host in ('query1', 'query2'):
        url = SP500.format(host=host, end=end)
        try:
            sp500 = fetch(url)
            break
        except (ValueError, KeyError, TypeError, OSError) as error:
            last_sp500_error = error
            last_sp500_url = url
    else:
        raise RuntimeError(
            f'标普500总回报指数（{last_sp500_url}）获取失败：{last_sp500_error}'
        ) from last_sp500_error
    (snapshot / 'SP500TR.json').write_text(sp500, encoding='utf-8')

    nasdaq_csv = fetch_nasdaq_csv(as_of, fetch)
    (snapshot / 'NASDAQXNDX.csv').write_text(nasdaq_csv, encoding='utf-8')

    ecb_xml = read_shared_source(shared_dir, 'ecb_fx.xml', expected_date=as_of)
    if ecb_xml is None:
        try:
            ecb_xml = fetch(ECB)
        except (ValueError, KeyError, TypeError, OSError) as error:
            raise RuntimeError(f'欧洲央行参考汇率（{ECB}）获取失败：{error}') from error
        save_shared_source(shared_dir, 'ecb_fx.xml', ecb_xml, as_of)
    (snapshot / 'ecb_fx.xml').write_text(ecb_xml, encoding='utf-8')

    try:
        history = benchmark_histories(snapshot)
    except (ValueError, KeyError, TypeError, OSError) as error:
        raise RuntimeError(f'基准数据解析失败（SP500TR / NASDAQXNDX / ECB）：{error}') from error
    benchmarks = {symbol: prices for symbol, (prices, _) in history.items()}
    calendar = sorted(set.union(*(days for _, days in history.values())))
    common = set.intersection(*(set(prices) for prices in benchmarks.values()))
    available = {day for day in common if day <= as_of}
    if not available or max(available) < as_of - timedelta(days=7):
        raise ValueError('两项指数或人民币汇率缺少最近七天内的共同估值')
    return benchmarks, available, dict(zip(calendar[1:], calendar))


def refresh_rows(groups, candidate_sections, as_of, fetch, workers, previous, shared_dir=None):
    jobs = [(section, row) for section, rows in groups.items() for row in rows]
    if not jobs:
        return {}, {}, previous, {}
    errors = {}
    disclosure_count = 0
    performance_count = 0
    candidate_count = sum(section in candidate_sections for section, _ in jobs)
    with TemporaryDirectory() as temporary, ThreadPoolExecutor(max_workers=workers) as pool:
        snapshot = Path(temporary)
        market = None
        if candidate_count:
            try:
                market = load_benchmarks(snapshot, as_of, fetch, shared_dir=shared_dir)
            except (ValueError, KeyError, TypeError, OSError, RuntimeError) as error:
                print(f'基准数据获取失败，将跳过净值跟踪指标与收益图并继续后续流程：{error}', file=sys.stderr)

        def refresh(job):
            section, original = job
            row = original[:5]
            code = SHARE_CODE.search(row[2])[1]
            failures = []
            disclosure = None
            target, method, published = None, '—', '—'
            prior = previous.get(code)
            try:
                disclosure = refresh_disclosure(code, as_of, fetch, prior)
            except (ValueError, KeyError, TypeError, OSError) as error:
                failures.append(f'持仓：{error}')
            if current := disclosure or prior:
                name = row[1][1:row[1].index(']')]
                row[1] = f'[{name}]({current.url})'
                published, target, method = current.published, current.target, current.method
                row[4] = current.holdings if disclosure else f'{current.holdings}（本次刷新失败）'
            else:
                row[4] = '持仓刷新失败'
            if section not in candidate_sections:
                return code, section, row + [published], None, disclosure, False, failures, []

            valuation = '—'
            comparisons = ['—'] * 4
            error_year = None
            calculated = False
            history = []
            if market is not None:
                try:
                    (snapshot / f'{code}.js').write_text(
                        fetch(NET_VALUES.format(code=code, date=as_of)), encoding='utf-8')
                    (snapshot / f'{code}-actions.html').write_text(
                        fetch(FUND_ACTIONS.format(code=code)), encoding='utf-8')
                    nav = nav_history(snapshot, code)
                    benchmarks, common, calendar = market
                    days = common & nav.keys()
                    if not days:
                        raise ValueError('没有共同估值日')
                    end = max(days)
                    history = [[day.isoformat(), round(nav[day], 8)] for day in sorted(days)]
                    target, comparisons, error_year = fund_comparison(
                        nav, benchmarks, common, calendar, end, target)
                    section = f'{BENCHMARKS[target]} 候选'
                    valuation = end.isoformat()
                    calculated = True
                except (ValueError, KeyError, TypeError, OSError) as error:
                    failures.append(f'净值指标：{error}')
            rank = (method not in ('ETF 联接', '正式指数跟踪'),
                    error_year if error_year is not None else math.inf)
            return (code, section, row + [method, published, *comparisons, valuation],
                    rank, disclosure, calculated, failures, history)

        refreshed = {}
        histories = {}
        updated = dict(previous)
        for code, section, row, rank, disclosed, calculated, failures, history in pool.map(refresh, jobs):
            histories[code] = history
            if disclosed:
                updated[code] = disclosed
                disclosure_count += 1
            performance_count += int(calculated)
            refreshed.setdefault(section, []).append((rank, row))
            if failures:
                errors[row[2]] = failures
    if not disclosure_count:
        raise ValueError('所有已核验基金的持仓刷新均失败')
    if market is not None and candidate_count and not performance_count:
        raise ValueError('所有指数候选的净值指标重算均失败')
    rows = {
        section: [row for _, row in sorted(entries, key=lambda entry: entry[0])]
        if section in candidate_sections else [row for _, row in entries]
        for section, entries in refreshed.items()
    }
    chart_data = {}
    if market:
        benchmarks, common, _ = market
        for symbol, index in BENCHMARKS.items():
            funds = rows.get(f'{index} 候选', [])
            fund_series = []
            for row in funds:
                code = SHARE_CODE.search(row[2])[1]
                fund_series.append({
                    'name': row[1][1:row[1].index(']')], 'code': code, 'history': histories[code],
                })
            chart_data[symbol] = {
                'benchmark': [[day.isoformat(), round(benchmarks[symbol][day], 8)] for day in sorted(common)],
                'funds': fund_series,
            }
    return rows, errors, updated, chart_data
