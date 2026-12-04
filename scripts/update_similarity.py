import argparse
import calendar
import csv
import json
import math
import re
import statistics
import subprocess
from bisect import bisect_right
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

if __package__:
    from .shared_data import parse_ecb_fx_rates
else:
    from shared_data import parse_ecb_fx_rates

CANDIDATE_COLUMNS = [
    '分类', '基金', '支付宝代码', '日限额（元）', '美国仓位或底层',
    '跟踪方式', '最近公布持仓日期', '近1年收益差', '近1年年化跟踪误差',
    '近3年收益差', '近3年年化跟踪误差',
]
BENCHMARKS = {'SP500TR': '标普 500', 'XNDX': '纳斯达克 100'}


def nav_history(snapshot, code):
    source = (snapshot / f'{code}.js').read_text(encoding='utf-8-sig')
    if not re.search(r'var\s+fS_code\s*=\s*"' + code + r'"', source):
        raise ValueError(f'{code} 净值序列代码不匹配')
    trend = re.search(r'var\s+Data_netWorthTrend\s*=\s*(\[.*?\])\s*;', source, re.S)
    if not trend:
        raise ValueError(f'{code} 缺少历史净值')
    rows = json.loads(trend[1])
    navs = {}
    for row in rows:
        day = datetime.fromtimestamp(row['x'] / 1000, ZoneInfo('Asia/Shanghai')).date()
        nav = row['y']
        if day in navs or not nav or nav <= 0:
            raise ValueError(f'{code} {day} 单位净值无效或重复')
        navs[day] = nav

    actions = (snapshot / f'{code}-actions.html').read_text(encoding='utf-8-sig')
    dividends = re.search(r'除息日</th>.*?<tbody>(.*?)</tbody>', actions, re.S)
    splits = re.search(r'拆分折算日</th>.*?<tbody>(.*?)</tbody>', actions, re.S)
    if not dividends or not splits or not rows:
        raise ValueError(f'{code} 缺少净值、分红或份额折算数据')
    if '暂无拆分信息!' not in splits[1]:
        raise ValueError(f'{code} 有份额折算记录，需先核实并复权')
    cash = {}
    first_nav_date = min(navs)
    for row in re.findall(r'<tr[^>]*>(.*?)</tr>', dividends[1], re.S):
        cells = re.findall(r'<td[^>]*>\s*([^<]*?)\s*</td>', row)
        if cells == ['暂无分红信息!']:
            continue
        _, _, ex_date, payment, _ = cells
        day = date.fromisoformat(ex_date)
        amount = float(re.fullmatch(r'每10份派现金([0-9.]+)元', payment)[1]) / 10
        # 休市除息时，用首个反映该次分红的后续净值办理再投资
        nav_date = min((d for d in navs if d >= day), default=None)
        if nav_date is not None and day >= first_nav_date:
            cash[nav_date] = cash.get(nav_date, 0) + amount

    shares = 1
    history = {}
    for day, nav in sorted(navs.items()):
        shares *= 1 + cash.get(day, 0) / nav
        history[day] = nav * shares
    return history


def benchmark_histories(snapshot):
    rates = {
        date.fromisoformat(day): rate
        for day, rate in parse_ecb_fx_rates((snapshot / 'ecb_fx.xml').read_text(encoding='utf-8'))
    }
    fx_dates = sorted(rates)
    chart = json.loads((snapshot / 'SP500TR.json').read_bytes())['chart']['result'][0]
    meta = chart['meta']
    if meta['symbol'] != '^SP500TR' or meta['currency'] != 'USD':
        raise ValueError('标普 500 总回报指数代码或币种不匹配')
    closes = chart['indicators']['quote'][0]['close']
    sp500 = {
        datetime.fromtimestamp(timestamp, ZoneInfo(meta['exchangeTimezoneName'])).date(): close
        for timestamp, close in zip(chart['timestamp'], closes, strict=True) if close is not None
    }
    with (snapshot / 'NASDAQXNDX.csv').open(encoding='utf-8-sig', newline='') as source:
        nasdaq = {date.fromisoformat(row['observation_date']): float(row['NASDAQXNDX'])
                  for row in csv.DictReader(source) if row['NASDAQXNDX'] not in ('', '.')}

    histories = {}
    for symbol, prices in [('SP500TR', sp500), ('XNDX', nasdaq)]:
        history = {}
        for day, close in prices.items():
            index = bisect_right(fx_dates, day) - 1
            if index >= 0 and (day - fx_dates[index]).days <= 7:
                history[day] = close * rates[fx_dates[index]]
        histories[symbol] = (history, set(prices))
    return histories


def report_details(pdf):
    result = subprocess.run(
        ['pdftotext', '-layout', '-f', '1', '-l', '2', str(pdf), '-'],
        check=True, capture_output=True, text=True,
    )
    return report_identity(result.stdout)


def report_identity(text):
    digits = r'[\d〇○零一二三四五六七八九十]+'
    match = re.search(rf'送出日期\s*[：:]?\s*({digits})\s*年\s*({digits})\s*月\s*({digits})\s*日', text)
    if not match:
        raise ValueError('定期报告缺少送出日期')
    parts = map(lambda part: part.translate(str.maketrans('〇○零一二三四五六七八九', '000123456789')),
                match.groups())
    numbers = []
    for part in parts:
        if '十' in part:
            tens, ones = part.split('十')
            numbers.append(10 * int(tens or '1') + int(ones or '0'))
        else:
            numbers.append(int(part))
    published = date(*numbers)
    cover = re.sub(r'\s+', '', text.split('\f', 1)[0])
    for index_name, symbol in [('标普500', 'SP500TR'), (r'(?:纳斯达克|纳指)100', 'XNDX')]:
        if re.search(index_name + r'(?:指数|交易型开放式指数|ETF)', cover, re.I):
            if '联接' in cover:
                return published, symbol, 'ETF 联接'
            if '增强' not in cover:
                return published, symbol, '正式指数跟踪'
    return published, None, '走势近似'


def months_ago(day, months):
    year, month = divmod(day.year * 12 + day.month - 1 - months, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def tracking_metrics(nav, benchmark, pairs, min_samples):
    if len(pairs) < min_samples:
        return None, None
    fund_returns = [nav[end] / nav[start] - 1 for start, end in pairs]
    benchmark_returns = [benchmark[end] / benchmark[start] - 1 for start, end in pairs]
    errors = [fund - index for fund, index in zip(fund_returns, benchmark_returns)]
    try:
        correlation = statistics.correlation(fund_returns, benchmark_returns)
    except statistics.StatisticsError:
        correlation = None
    return correlation, statistics.stdev(errors) * math.sqrt(252)


def fund_comparison(nav, benchmarks, benchmark_days, previous_us_day, end, target):
    dates = sorted(day for day in benchmark_days & nav.keys() if day <= end)
    if not dates:
        raise ValueError('基金净值与两项比较基准无共同估值日')
    daily_pairs = [(start, stop) for start, stop in zip(dates, dates[1:])
                   if previous_us_day[stop] == start]
    coverage_start = max(min(nav), min(benchmark_days))
    windows = {months: months_ago(end, months) for months in (12, 36, 3, 1)}
    windows[0] = dates[0]
    pairs_by_window = {
        months: [(start, stop) for start, stop in daily_pairs if start >= start_date]
        if coverage_start <= start_date else []
        for months, start_date in windows.items()
    }
    if target is None:
        for window in (12, 3, 1, 0):
            correlations = {symbol: tracking_metrics(nav, prices, pairs_by_window[window], 10)[0]
                            for symbol, prices in benchmarks.items()}
            available = [symbol for symbol, corr in correlations.items() if corr is not None]
            if available:
                target = max(available, key=correlations.__getitem__)
                break
        if target is None:
            raise ValueError('缺少可用于候选分组的有效收益样本')

    benchmark = benchmarks[target]
    comparisons = []
    errors = []
    for window in (12, 36):
        _, error = tracking_metrics(nav, benchmark, pairs_by_window[window], 10)
        errors.append(error)
        if error is None:
            comparisons.extend(['—', '—'])
            continue
        start = next(day for day in dates if day >= windows[window])
        spread = nav[end] / nav[start] - benchmark[end] / benchmark[start]
        comparisons.extend([f'{spread * 100:+.2f} 个百分点', f'{error * 100:.2f}%'])
    return target, comparisons, errors[0]


def markdown_table(headings, rows, numeric_from=None):
    alignment = ['---:' if numeric_from is not None and i >= numeric_from else '---'
                 for i in range(len(headings))]
    return '\n'.join('| ' + ' | '.join(row) + ' |' for row in [headings, alignment, *rows])


def update(document, snapshot, as_of):
    prefix, default_text = document.split('## 1 默认\n', 1)
    default_text, tail = default_text.split('\n## 2 忽略行业', 1)
    rows = []
    candidate_table = False
    for line in default_text.splitlines():
        if not line.startswith('|'):
            candidate_table = False
            continue
        cells = [cell.strip() for cell in line.strip('|').split(' | ')]
        if cells[:2] == ['分类', '基金']:
            candidate_table = True
        elif candidate_table and re.search(r'`\d{6}`', cells[2]):
            rows.append(cells[:5])
    if not rows:
        raise ValueError('默认表没有基金')
    share_codes = [re.findall(r'`(\d{6})`', row[2]) for row in rows]
    codes = [shares[0] for shares in share_codes]
    if len(set(codes)) != len(codes):
        raise ValueError('默认候选表包含重复基金')

    navs = {code: nav_history(snapshot, code) for code in codes}
    benchmark_data = benchmark_histories(snapshot)
    benchmarks = {symbol: history for symbol, (history, _) in benchmark_data.items()}
    us_days = sorted(set.union(*(days for _, days in benchmark_data.values())))
    previous_us_day = dict(zip(us_days[1:], us_days))
    benchmark_days = set.intersection(*(set(history) for history in benchmarks.values()))
    common_days = set.intersection(benchmark_days, *(set(nav) for nav in navs.values()))
    end = max(day for day in common_days if day <= as_of)
    thresholds = {months: months_ago(end, months) for months in (12, 36, 3, 1)}
    candidates = {symbol: [] for symbol in BENCHMARKS}
    for row, code in zip(rows, codes, strict=True):
        nav = navs[code]
        published, target, method = report_details(snapshot / f'{code}.pdf')
        if published > as_of:
            raise ValueError(f'{code} 季报公布日晚于计算截止日')
        target, comparisons, one_year_error = fund_comparison(
            nav, benchmarks, benchmark_days, previous_us_day, end, target,
        )
        main = row + [method, published.isoformat(), *comparisons]
        rank = (method == '走势近似', one_year_error if one_year_error is not None else math.inf)
        candidates[target].append((rank, main))

    sections = [
        f'{len(rows)} 只基金、{sum(map(len, share_codes))} 个份额。申购状态与额度取本文所列清单快照，净值截至 {end}。',
        '正式指数跟踪与 ETF 联接排在走势近似产品之前，各组按近 1 年年化跟踪误差从低到高排列。'
        '走势近似产品按较高的近 1 年相关性归组，缺样本时依次尝试近 3 月、近 1 月和全时间。'
        '等权、其他指数和主动基金保留原持仓主题与底层信息。',
        '比较基准为按欧洲央行参考汇率折算人民币的税前总回报指数。净值取每行首个可买人民币份额，'
        '含已计入净值的费用及分红再投资。收益差为对应期间基金累计收益率减基准累计收益率，'
        '未扣个人申购赎回费。跟踪误差为配对日收益差的样本标准差乘以 √252。'
        f'近 1 年、近 3 年分别从 {thresholds[12]}、{thresholds[36]} 起取共同估值日。'
        '历史不完整或少于 10 个有效日收益样本时显示「—」。',
    ]
    for symbol, entries in candidates.items():
        entries.sort(key=lambda item: item[0])
        sections.append(f'### {BENCHMARKS[symbol]} 候选\n\n' +
                        markdown_table(CANDIDATE_COLUMNS, [main for _, main in entries], 7))
    sections.append('[标普 500 总回报行情](https://finance.yahoo.com/quote/%5ESP500TR/history/) · '
                    '[纳斯达克 100 总回报行情](https://fred.stlouisfed.org/series/NASDAQXNDX) · '
                    '[欧洲央行汇率](https://www.ecb.europa.eu/stats/exchange_rates/html/index.en.html)')
    return prefix + '## 1 默认\n\n' + '\n\n'.join(sections) + '\n\n## 2 忽略行业' + tail


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='按本地公开数据快照重新生成 QDII 清单的默认相似度表')
    parser.add_argument('document', type=Path)
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('--as-of', required=True, type=date.fromisoformat, help='计算截止日 YYYY-MM-DD')
    args = parser.parse_args()
    updated = update(args.document.read_text(encoding='utf-8'), args.snapshot, args.as_of)
    args.document.write_text(updated, encoding='utf-8')
