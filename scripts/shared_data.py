"""场内 ETF 与场外支付宝基金共用的公开底层数据源与解析逻辑。"""
from bisect import bisect_right
from datetime import date, datetime
import json
import math
from pathlib import Path
import re
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

CATALOG_URL = 'https://fund.eastmoney.com/js/fundcode_search.js'
ECB_FX_URL = 'https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.xml'
SHANGHAI = ZoneInfo('Asia/Shanghai')
ECB_NS = '{http://www.ecb.int/vocabulary/2002-08-01/eurofxref}'


def parse_fund_catalog(source):
    """解析东方财富 fundcode_search.js 公开基金目录。"""
    if '=' in source:
        payload = source.split('=', 1)[1].lstrip()
        rows = json.JSONDecoder().raw_decode(payload)[0]
    else:
        rows = json.loads(source[source.index('['):source.rindex(']') + 1])
    if not isinstance(rows, list) or not rows:
        raise ValueError('公开基金目录内容无效或为空')
    return rows


def positive(value):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f'非正有限数值: {value}')
    return number


def parse_ecb_fx_rates(source):
    """解析欧洲央行历史汇率 XML，返回按日期升序的 (YYYY-MM-DD, USD/CNY) 列表。"""
    try:
        document = ElementTree.fromstring(source)
    except ElementTree.ParseError as exc:
        raise ValueError('ECB 汇率 XML 无效') from exc
    rows = []
    for cube in document.findall(f'.//{ECB_NS}Cube[@time]'):
        rates = {item.attrib['currency']: item.attrib['rate'] for item in cube}
        if 'USD' not in rates or 'CNY' not in rates:
            continue
        day = cube.attrib['time']
        date.fromisoformat(day)
        # 两者均为每欧元报价，相除得到每美元对应的人民币数量
        rows.append((day, positive(rates['CNY']) / positive(rates['USD'])))
    if not rows:
        raise ValueError('ECB 汇率数据为空')
    return sorted(rows, key=lambda item: item[0])


def parse_net_worth_trend(source, code=None):
    """解析东方财富 pingzhongdata 单位净值序列，返回按日期升序的 (date, nav) 列表。"""
    if code is not None and not re.search(rf'var\s+fS_code\s*=\s*"{re.escape(code)}"', source):
        raise ValueError(f'{code} 净值序列代码不匹配')
    match = re.search(r'var\s+Data_netWorthTrend\s*=\s*(\[.*?\])\s*;', source, re.S)
    if not match:
        raise ValueError('未找到单位净值序列 Data_netWorthTrend')
    navs = {}
    for item in json.loads(match[1]):
        day = datetime.fromtimestamp(item['x'] / 1000, SHANGHAI).date()
        if day in navs or item.get('y') is None:
            raise ValueError(f'{day} 单位净值无效或重复')
        navs[day] = positive(item['y'])
    if not navs:
        raise ValueError('单位净值序列为空')
    return sorted(navs.items())


def parse_yahoo_chart(source, symbol, currency, *, require_adjusted=False, market_date=None):
    """解析 Yahoo Finance chart JSON，返回按日期升序的 (date, close, adjusted_close) 列表。"""
    payload = json.loads(source)['chart']
    if payload.get('error') or not payload.get('result'):
        raise ValueError(f'{symbol}: 境外参考行情为空或错误')
    result = payload['result'][0]
    meta = result['meta']
    if meta['symbol'] != symbol or meta['currency'] != currency:
        raise ValueError(f'{symbol}: 境外行情代码或币种不匹配')
    tz = ZoneInfo(meta['exchangeTimezoneName'])
    closes = result['indicators']['quote'][0]['close']
    adjusted = result['indicators'].get('adjclose', [{}])[0].get('adjclose', []) if require_adjusted else None
    rows = {}
    for i, (stamp, raw_close) in enumerate(zip(result['timestamp'], closes, strict=True)):
        day = datetime.fromtimestamp(stamp, tz).date()
        if raw_close is None or (market_date is not None and day > market_date):
            continue
        rows[day] = (positive(raw_close), positive(adjusted[i]) if require_adjusted else None)
    if not rows:
        raise ValueError(f'{symbol}: 无有效日线')
    return [(day, close, adj) for day, (close, adj) in sorted(rows.items())]


def convert_usd_to_cny(usd_series, fx_rates, max_gap_days=7):
    """按不晚于当日且间隔不超过 max_gap_days 天的最近 ECB 汇率将美元序列折算为人民币。"""
    fx_dates = sorted(fx_rates)
    converted = []
    for day, value in usd_series:
        index = bisect_right(fx_dates, day) - 1
        if index < 0:
            continue
        fx_date = fx_dates[index]
        if (day - fx_date).days <= max_gap_days:
            rate = fx_rates[fx_date]
            converted.append((day, value * rate, fx_date, rate))
    return converted


def write_text_atomic(path, content, encoding='utf-8'):
    """原子写入文本文件（同目录临时文件替换）。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + '.tmp')
    tmp.write_text(content, encoding=encoding)
    tmp.replace(target)
    return target


def _date_str(value):
    if value is None:
        return datetime.now(SHANGHAI).date().isoformat()
    if isinstance(value, datetime):
        return value.astimezone(SHANGHAI).date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def save_shared_source(shared_dir, filename, content, fetched_date=None):
    """原子写入单份共用底层数据快照并记录采集日期。"""
    if shared_dir is None:
        return None
    directory = Path(shared_dir)
    target = write_text_atomic(directory / filename, content)
    meta_path = directory / 'meta.json'
    meta = {}
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding='utf-8'))
        except (ValueError, OSError):
            meta = {}
    meta[filename] = _date_str(fetched_date)
    write_text_atomic(meta_path, json.dumps(meta, ensure_ascii=False, sort_keys=True))
    return target


def read_shared_source(shared_dir, filename, expected_date=None):
    """若当日共用底层数据快照存在则返回其文本，否则返回 None。"""
    if shared_dir is None:
        return None
    directory = Path(shared_dir)
    target = directory / filename
    meta_path = directory / 'meta.json'
    if not target.exists() or not meta_path.exists():
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding='utf-8'))
    except (ValueError, OSError):
        return None
    if expected_date is not None and meta.get(filename) != _date_str(expected_date):
        return None
    return target.read_text(encoding='utf-8')
