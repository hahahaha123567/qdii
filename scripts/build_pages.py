import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

if __package__:
    from .refresh_analytics import Disclosure, refresh_rows
    from .shared_data import CATALOG_URL, parse_fund_catalog, read_shared_source, save_shared_source
    from .update_similarity import BENCHMARKS, CANDIDATE_COLUMNS
else:
    from refresh_analytics import Disclosure, refresh_rows
    from shared_data import CATALOG_URL, parse_fund_catalog, read_shared_source, save_shared_source
    from update_similarity import BENCHMARKS, CANDIDATE_COLUMNS

DIRECTORY = CATALOG_URL
MARKET = 'https://fund.eastmoney.com/Data/Fund_JJJZ_Data.aspx?t=8&page=1,50000'
MARKET_FUND = ('https://fundmobapi.eastmoney.com/FundMApi/FundRateInfo.ashx'
               '?FCODE={code}&deviceid=1&plat=Android&product=EFund&version=6.5.5')
ANT = 'https://www.fund123.cn/matiaria?fundCode={code}'
SHANGHAI = ZoneInfo('Asia/Shanghai')
CODE = re.compile(r'\x60(\d{6})\x60')
CANDIDATE_SECTIONS = ('标普 500 候选', '纳斯达克 100 候选', '新增美股候选')
INDUSTRIES = ('房地产', '石油', '消费', '医疗')
PAGE_HEADINGS = {
    '标普 500 候选': '## 1 标普500候选',
    '纳斯达克 100 候选': '## 2 纳指100候选',
    **{industry: f'### 3.{number} {industry}' for number, industry in enumerate(INDUSTRIES, 1)},
    '中国+香港持有超过 5%': '## 4 中国+香港持有超过 5%',
}
CURRENCY = re.compile('美元|美钞|美汇|港元|港币')
PURCHASE_OPEN = ('开放申购', '限大额', '限大额申购', '限额申购', '暂停大额申购')
PURCHASE_CLOSED = ('暂停申购', '暂停销售', '不可售', '封闭期', '场内交易', '认购期', '停止申购')
# 天天基金申购状态页将达到该阈值的占位金额显示为「无限额」
NO_LIMIT_DISPLAY = Decimal('800000000')


@dataclass
class Report:
    groups: dict
    headings: dict


DEFAULT_TIMEOUT = 20
LARGE_FILE_TIMEOUT = 60
LARGE_FILE_HOSTS = {
    'query1.finance.yahoo.com',
    'query2.finance.yahoo.com',
    'fred.stlouisfed.org',
    'indexes.nasdaqomx.com',
    'www.ecb.europa.eu',
    'pdf.dfcfw.com',
}
LARGE_FILE_URLS = {DIRECTORY, MARKET}


def fetch(url, *, binary=False, timeout=None, data=None):
    headers = {'User-Agent': 'Mozilla/5.0', 'Cache-Control': 'no-cache'}
    host = urlsplit(url).hostname
    if host == 'api.fund.eastmoney.com':
        headers['Referer'] = 'https://fundf10.eastmoney.com/'
    body = None
    if data is not None:
        body = urlencode(data).encode('utf-8') if isinstance(data, dict) else data
        headers['Content-Type'] = 'application/x-www-form-urlencoded'
    if timeout is None:
        timeout = (LARGE_FILE_TIMEOUT
                   if binary or host in LARGE_FILE_HOSTS or url in LARGE_FILE_URLS
                   else DEFAULT_TIMEOUT)
    request = Request(url, data=body, headers=headers)
    for attempt in range(3):
        try:
            with urlopen(request, timeout=timeout) as response:
                content = response.read()
                return content if binary else content.decode('utf-8-sig')
        except HTTPError as error:
            if error.code not in (408, 429, 500, 502, 503, 504, 514) or attempt == 2:
                raise
        except (TimeoutError, URLError):
            if attempt == 2:
                raise
        time.sleep(2 ** attempt)


def amount(value):
    try:
        parsed = Decimal(str(value))
    except InvalidOperation as error:
        raise ValueError('金额格式无效') from error
    if not parsed.is_finite() or parsed < 0:
        raise ValueError('额度必须为有限非负金额')
    return parsed


def parse_ant(html, code):
    context = re.search(r'window\.context\s*=\s*', html)
    if not context:
        raise ValueError('蚂蚁公开页缺少销售状态')
    payload = json.JSONDecoder().raw_decode(html[context.end():])[0]
    material = payload.get('materialInfo') or {}
    brief = material.get('fundBrief') or {}
    if not payload.get('success') or material.get('fundCode') != code or brief.get('fundCode') != code:
        raise ValueError('蚂蚁公开页返回错误或基金代码不符')
    status = brief.get('saleStatus')
    if status in ('暂停销售', '暂停申购', '不可售', '封闭期'):
        return False, None
    if status not in ('正常申购', '开放申购', '限大额', '限额申购'):
        raise ValueError(f'蚂蚁销售状态无法识别（{status!r}）')
    minimum = brief.get('purchaseMinMount')
    return True, None if minimum in (None, '', '--') else amount(minimum)


def active_notices(records, today):
    active = {}
    for code, record in records.items():
        first, last = date.fromisoformat(record['from']), date.fromisoformat(record['through'])
        if (not re.fullmatch(r'\d{6}', code) or not record['source'].startswith('https://') or first > last):
            raise ValueError(f'{code} 的额度公告缺少有效代码、日期或出处')
        limit = record['limit']
        if limit != '开放':
            amount(limit)
        if first <= today <= last:
            active[code] = limit
    return active


def resolve_quota(minimum, market):
    status, maximum = market
    if status in PURCHASE_CLOSED:
        return None
    if status not in PURCHASE_OPEN or maximum in (None, '', '--', '0', '0.0'):
        raise ValueError('公开申购数据未核实正额度')
    if status == '开放申购' and maximum == '无限额':
        return '开放'
    cap = amount(maximum)
    if cap == 0:
        raise ValueError('公开申购数据未核实正额度')
    if status == '开放申购' and cap >= NO_LIMIT_DISPLAY:
        return '开放'
    if minimum is None:
        raise ValueError('蚂蚁公开页缺少起购金额')
    if cap < minimum:
        return None
    return f'{cap:f}'.rstrip('0').rstrip('.') if cap % 1 else f'{cap:.0f}'


def table(cells, rows):
    return '\n'.join('| ' + ' | '.join(row) + ' |' for row in [cells, ['---'] * len(cells), *rows])


def parse_report(document):
    groups, headings = {}, {}
    section, candidate_table = None, False
    for line in document.splitlines():
        if line.startswith('## 3 '):
            section = line[5:]
        elif line.startswith('### '):
            section = re.sub(r'^\d+(?:\.\d+)?\s+', '', line[4:])
        if not line.startswith('|'):
            candidate_table = False
            continue
        cells = [cell.strip() for cell in line.strip('|').split(' | ')]
        if cells[:2] == ['分类', '基金']:
            candidate_table = True
            groups[section] = []
            headings[section] = cells
        elif candidate_table and CODE.search(cells[2]):
            groups[section].append(cells)
    if not groups or CANDIDATE_SECTIONS[0] not in headings:
        raise ValueError('持仓分类清单结构无法识别')
    return Report(groups, headings)


def discover(catalog, stored, scope):
    supported = set(stored.groups) | set(CANDIDATE_SECTIONS) | set(INDUSTRIES)
    known = {code: section for section, rows in stored.groups.items()
             for row in rows for code in CODE.findall(row[2])}
    candidates = dict(known)
    for code in set(catalog) | set(scope):
        if code in scope:
            review = scope[code]
            section = review['section']
            if not review.get('source') or (section is not None and section not in supported):
                raise ValueError(f'{code} 的范围复核缺少来源或分组无效')
            if section is None:
                candidates.pop(code, None)
            else:
                candidates[code] = section
            continue
        if code in known:
            continue
        name, category = catalog[code]
        overseas = 'QDII' in category or category == '指数型-海外股票' or 'QDII' in name.upper()
        if not overseas or CURRENCY.search(name):
            continue
        if category in ('QDII-纯债', 'QDII-混合债'):
            continue
        if (code.startswith(('159', '51', '52', '56', '58')) and
                re.search('ETF', name, re.I) and '联接' not in name):
            continue
        compact = re.sub(r'\s+', '', name)
        if re.search('纳斯达克100|纳指100', compact):
            candidates[code] = '纳斯达克 100 候选'
        elif re.search('标普500', compact) and not re.search('等权|增强|低波|成长|价值', compact):
            candidates[code] = '标普 500 候选'
        elif re.search('美国|美股|标普|纳斯达克|纳指|道琼斯|中美', compact):
            for terms, section in [('房地产|REIT', '房地产'), ('石油|油气', '石油'),
                                   ('消费', '消费'), ('生物|医疗|医药', '医疗')]:
                if re.search(terms, compact, re.I):
                    candidates[code] = section
                    break
            else:
                candidates[code] = '新增美股候选'
        elif not (category == '指数型-海外股票' and
                  re.search('恒生|港股|香港|日经|印度|越南|中韩|德国|法国|富时100', compact)):
            candidates[code] = None
    return candidates


def clean_cell(value):
    return str(value).replace('|', '｜').replace('\n', ' ').replace('<', '＜').replace('>', '＞')


def select_rows(stored, verified):
    selected = {}
    output_codes = []
    sections = dict.fromkeys([*CANDIDATE_SECTIONS, *INDUSTRIES, *stored.groups])
    for section in sections:
        prior = stored.groups.get(section, [])
        rows = []
        section_funds = {code: (name, cap) for code, (group, name, cap) in verified.items() if group == section}
        for original in prior:
            prior_codes = CODE.findall(original[2])
            active_codes = [code for code in prior_codes if code in section_funds]
            if not active_codes:
                continue
            row = original[:5]
            caps = [section_funds.pop(code)[1] for code in active_codes]
            row[2] = ' / '.join(f'`{code}`' for code in active_codes)
            row[3] = caps[0] if len(set(caps)) == 1 else ' / '.join(caps)
            rows.append(row)
        for code, (name, limit) in sorted(section_funds.items()):
            classification = '忽略' if section in INDUSTRIES else section.removesuffix(' 候选')
            rows.append([classification, f'[{clean_cell(name)}]({ANT.format(code=code)})',
                         f'`{code}`', limit, '—'])
        if not rows:
            continue
        selected[section] = rows
        output_codes.extend(code for row in rows for code in CODE.findall(row[2]))
    if set(output_codes) != set(verified) or len(output_codes) != len(verified):
        raise ValueError('生成页面与本轮核验通过的基金代码不完全一致')
    return selected


def known_disclosures(stored, cache):
    previous = {}
    if cache and cache.exists():
        previous = {code: Disclosure(**item) for code, item in json.loads(cache.read_text()).items()}
    for section, rows in stored.groups.items():
        for row in rows:
            source = re.search(r'\]\((https://[^)]+/H2_AN(\d{4})(\d{2})(\d{2})\d+_\d+\.pdf)\)', row[1])
            if not source:
                continue
            url, year, month, day = source.groups()
            announced = f'{year}-{month}-{day}'
            method, published = row[5:7] if len(row) >= 7 else ('—', announced)
            target = next((symbol for symbol, label in BENCHMARKS.items() if section == f'{label} 候选'), None)
            if method not in ('ETF 联接', '正式指数跟踪'):
                target = None
            for code in CODE.findall(row[2]):
                if code not in previous or previous[code].announced < announced:
                    previous[code] = Disclosure(announced, published, row[4], target, method, url)
    return previous


def render_report(stored, groups, now, source, share_count, pending=0, failed=0):
    parts = [
        '# 支付宝可申购美股 QDII',
        f'额度核验 **{now.astimezone(SHANGHAI):%Y-%m-%d %H:%M}（北京时间）** · '
        f'**{share_count} 个可申购份额**',
        f'额度参考 {clean_cell(source)}。支付宝实际限额和账户剩余额度以买入页为准。',
        '持仓取最新公开定期报告，百分比均占基金净值。无更新的持仓沿用已核实摘要。'
        '每次构建根据首个已核验份额的净值及人民币折算税前总回报指数重算收益差和年化跟踪误差。'
        '各行列明共同估值截止日。样本不足显示「—」。',
    ]
    if pending:
        parts.append(f'{pending} 个待复核候选未纳入，原因见当次构建日志。')
    if failed:
        parts.append(f'{failed} 行持仓或指标未能完成刷新，原因见当次构建日志。')
    industry_started = False
    for section in dict.fromkeys([*CANDIDATE_SECTIONS, *INDUSTRIES, *groups]):
        if not (rows := groups.get(section)):
            continue
        if section in INDUSTRIES and not industry_started:
            parts.append('## 3 忽略行业')
            industry_started = True
        if section in CANDIDATE_SECTIONS:
            headings = [*CANDIDATE_COLUMNS, '净值截至']
        else:
            headings = [*stored.headings.get(section, CANDIDATE_COLUMNS)[:5], '最近公布持仓日期']
        parts.extend([PAGE_HEADINGS.get(section, f'## {section}'), table(headings, rows)])
    return '\n\n'.join(parts) + '\n'


def collect(directory, market, candidates, notices, workers):
    def observe(code):
        for_sale, minimum = parse_ant(fetch(ANT.format(code=code)), code)
        if not for_sale:
            return None
        if code in notices:
            limit = notices[code]
            if limit == '开放':
                return limit
            if amount(limit) == 0:
                return None
            return resolve_quota(minimum, ('限大额', limit))
        reference = market.get(code)
        if reference is not None and reference[0] in PURCHASE_OPEN:
            try:
                return resolve_quota(minimum, reference)
            except ValueError:
                pass
        # 批量表对部分 LOF 没有记录，单基金接口作为备用
        response = json.loads(fetch(MARKET_FUND.format(code=code)))
        purchase = response.get('Datas')
        if response.get('ErrCode') != 0 or not purchase:
            raise ValueError('逐份额公开申购资料不可用')
        return resolve_quota(minimum, (purchase.get('SGZT'), purchase.get('MAXSG')))

    verified, issues = {}, {}
    with ThreadPoolExecutor(max_workers=workers) as executor:
        jobs = {code: executor.submit(observe, code) for code in sorted(candidates)}
        for code, future in jobs.items():
            name = directory.get(code, ('目录未载明', ''))[0]
            try:
                limit = future.result()
                if limit is not None:
                    section = candidates[code]
                    if not section:
                        raise ValueError('有支付宝额度，待复核美国仓位或底层')
                    verified[code] = (section, name, limit)
            except (ValueError, KeyError, TypeError, OSError) as error:
                issues[code] = (name, str(error))
    return verified, issues


def load_public(shared_dir=None, as_of=None):
    catalog_text = read_shared_source(shared_dir, 'fund_catalog.js', expected_date=as_of)
    if catalog_text is None:
        catalog_text = fetch(DIRECTORY)
        save_shared_source(shared_dir, 'fund_catalog.js', catalog_text, as_of)
    directory_data = parse_fund_catalog(catalog_text)
    directory = {row[0]: (row[2], row[3]) for row in directory_data}
    market_data = json.JSONDecoder().raw_decode(fetch(MARKET).split('datas:', 1)[1].lstrip())[0]
    for row in market_data:
        directory.setdefault(row[0], (row[1], row[2]))
    market = {row[0]: (row[5], row[9]) for row in market_data}
    if not directory or not market or not any('QDII' in kind for _, kind in directory.values()):
        raise ValueError('公开目录或代销参考数据缺少有效内容')
    return directory, market


def main():
    parser = argparse.ArgumentParser(description='核验支付宝场外基金额度并生成 Pages 清单')
    parser.add_argument('--report', type=Path, default=Path('exports/2026-12-03-alipay-us-qdii.md'))
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--scope', type=Path, default=Path('data/fund-scope.json'),
                        help='带来源链接的产品范围复核记录')
    parser.add_argument('--notices', type=Path, default=Path('data/purchase-notices.json'),
                        help='经核实适用于支付宝的额度公告')
    parser.add_argument('--workers', type=int, default=6)
    parser.add_argument('--holdings-cache', type=Path, help='跨部署复用已解析持仓的 JSON 文件')
    parser.add_argument('--returns-output', type=Path, help='收益图使用的 JavaScript 数据文件')
    parser.add_argument('--shared-dir', type=Path, default=Path('data/shared'),
                        help='与场内模块共用的底层数据缓存目录（基金目录与 ECB 汇率）')
    args = parser.parse_args()

    started = datetime.now(SHANGHAI)
    source_report = parse_report(args.report.read_text(encoding='utf-8'))
    directory, market = load_public(args.shared_dir, started.date())
    scope = json.loads(args.scope.read_text(encoding='utf-8')) if args.scope.exists() else {}
    notice_data = json.loads(args.notices.read_text(encoding='utf-8')) if args.notices.exists() else {}
    notices = active_notices(notice_data, started.date())
    candidates = discover(directory, source_report, scope)
    verified, issues = collect(directory, market, candidates, notices, args.workers)
    print(f'扫描 {len(directory)} 个目录份额，检查 {len(candidates)} 个候选，通过 {len(verified)} 个，待核 {len(issues)} 个。')
    for code, (name, issue) in issues.items():
        print(f'{code} {name}：{issue}', file=sys.stderr)
    if not verified and issues:
        raise SystemExit('本轮无可核验份额且存在待核项，停止发布')
    source = '蚂蚁基金公开销售状态、天天基金公开申购数据及适用公告'
    try:
        selected = select_rows(source_report, verified)
        previous = known_disclosures(source_report, args.holdings_cache)
        groups, errors, updated, chart_data = refresh_rows(
            selected, CANDIDATE_SECTIONS, started.date(), fetch, args.workers, previous,
            shared_dir=args.shared_dir,
        )
    except (ValueError, KeyError, TypeError, OSError, RuntimeError) as error:
        raise SystemExit(f'刷新持仓及跟踪指标失败：{error}') from error
    for codes, reasons in errors.items():
        print(f'{codes} ' + '；'.join(reasons), file=sys.stderr)
    completed = datetime.now(SHANGHAI)
    if completed.date() != started.date():
        raise SystemExit('额度核验跨日，请重跑本次发布')
    page = render_report(source_report, groups, completed, source, len(verified), len(issues), len(errors))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(page, encoding='utf-8')
    if args.returns_output:
        args.returns_output.parent.mkdir(parents=True, exist_ok=True)
        args.returns_output.write_text(
            'globalThis.qdiiReturns = ' + json.dumps(chart_data, ensure_ascii=True, separators=(',', ':')) + ';\n',
            encoding='utf-8',
        )
    if args.holdings_cache:
        args.holdings_cache.parent.mkdir(parents=True, exist_ok=True)
        temporary = args.holdings_cache.with_suffix('.tmp')
        temporary.write_text(json.dumps({code: asdict(item) for code, item in updated.items()},
                                        ensure_ascii=False, sort_keys=True), encoding='utf-8')
        temporary.replace(args.holdings_cache)


if __name__ == '__main__':
    main()
