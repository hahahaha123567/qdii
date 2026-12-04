"""场内 ETF 与场外支付宝基金共用的公开底层数据源与解析逻辑。"""
from datetime import date, datetime
import json
import math
from pathlib import Path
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
        cny = float(rates['CNY'])
        usd = float(rates['USD'])
        if not (math.isfinite(cny) and cny > 0 and math.isfinite(usd) and usd > 0):
            raise ValueError(f'ECB 汇率非正有限数值: {day}')
        # 两者均为每欧元报价，相除得到每美元对应的人民币数量
        rows.append((day, cny / usd))
    if not rows:
        raise ValueError('ECB 汇率数据为空')
    return sorted(rows, key=lambda item: item[0])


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
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / filename
    tmp = target.with_suffix(target.suffix + '.tmp')
    tmp.write_text(content, encoding='utf-8')
    tmp.replace(target)

    meta_path = directory / 'meta.json'
    meta = {}
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding='utf-8'))
        except (ValueError, OSError):
            meta = {}
    meta[filename] = _date_str(fetched_date)
    meta_tmp = meta_path.with_suffix('.tmp')
    meta_tmp.write_text(json.dumps(meta, ensure_ascii=False, sort_keys=True), encoding='utf-8')
    meta_tmp.replace(meta_path)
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
