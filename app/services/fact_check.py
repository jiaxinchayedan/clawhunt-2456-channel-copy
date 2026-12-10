"""事实提取与保持校验。

六类事实：日期、时间、场地、fee_text、{{signup_link}}、嘉宾姓名。

提取策略：优先取 content_json 的结构化字段，缺失时回退到正文正则。
归一化后以「集合包含」比对，并保留「结果全文包含源原文」的兜底，
避免改写把措辞换掉就误判为事实丢失。判定方向始终是保真优先。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Mapping

from app.contract import FACT_KEYS, SHORTEN_REQUIRED_FACTS, VENUE_DETAIL_KEY

SIGNUP_PLACEHOLDER = "{{signup_link}}"

# ---------------------------------------------------------------- 正则表

_DATE_ISO_RE = re.compile(r"(\d{4})\s*[-/年]\s*(\d{1,2})\s*[-/月]\s*(\d{1,2})\s*日?")
_DATE_MD_RE = re.compile(r"(?<![\d年])(\d{1,2})\s*月\s*(\d{1,2})\s*日")
_DATE_ISO_ONLY_RE = re.compile(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)")

_TIME_RANGE_RE = re.compile(
    r"(?<!\d)(\d{1,2})\s*[:：]\s*(\d{2})\s*[-~～至到]\s*(\d{1,2})\s*[:：]\s*(\d{2})(?!\d)"
)
_TIME_SINGLE_RE = re.compile(r"(?<!\d)(\d{1,2})\s*[:：]\s*(\d{2})(?!\d)")
# 中文数字时间：两点半 / 下午两点半 / 下午两点三十分 / 晚上七点
_TIME_CN_NUM_RE = re.compile(
    r"(上午|下午|晚上|中午|傍晚)?\s*([一二三四五六七八九十两]{1,3})\s*[点时]"
    r"(?:\s*(半|一刻|三刻|[一二三四五六七八九十]{1,3}\s*分|\d{1,2}\s*分))?"
)
_TIME_CN_RE = re.compile(
    r"(上午|下午|晚上|中午|傍晚)?\s*(\d{1,2})\s*[点时](?:\s*(\d{1,2})\s*分)?"
)

_CN_DIGITS = {
    "零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}

_VENUE_LABEL_RE = re.compile(r"(?:场地|地点|会场|地址)\s*[:：]\s*([^\n，。；;,]{2,60})")
_VENUE_IN_RE = re.compile(r"在\s*([^\n，。；;,]{2,40}?)\s*(?:举办|举行|开展|召开)")

_FEE_LABEL_RE = re.compile(r"(?:费用|价格|票价|报名费)\s*[:：]\s*([^\n。；;]{1,60})")
_FEE_AMOUNT_RE = re.compile(r"(?:¥|￥|\$)?\s*\d+(?:\.\d+)?\s*元\s*/?\s*(?:人|位)?")

_GUEST_LABEL_RE = re.compile(r"(?:嘉宾|主讲|分享人|讲师)\s*[:：]\s*([^\n。；;]{2,60})")
_GUEST_TITLE_RE = re.compile(r"([\u4e00-\u9fa5]{2,4})\s*(?:老师|先生|女士|博士|总|总监|经理)")

_SPLIT_RE = re.compile(r"[、,，/／\s]+")


def _cn_to_int(token: str) -> int | None:
    """把「十」「十二」「两」这类中文数字转成整数，超出 0–23 返回 None。"""
    if not token:
        return None
    if token.isdigit():
        value = int(token)
        return value if 0 <= value <= 23 else None
    if len(token) == 1:
        value = _CN_DIGITS.get(token)
        return value if value is not None and 0 <= value <= 23 else None
    if token == "十":
        return 10
    if token.startswith("十"):
        rest = _CN_DIGITS.get(token[1:])
        return 10 + rest if rest is not None else None
    if token.endswith("十"):
        head = _CN_DIGITS.get(token[:-1])
        return head * 10 if head is not None else None
    if len(token) == 3 and token[1] == "十":
        head = _CN_DIGITS.get(token[0])
        tail = _CN_DIGITS.get(token[2])
        if head is not None and tail is not None:
            return head * 10 + tail
    return None


def _apply_meridiem(hour: int, meridiem: str | None) -> int:
    """把「下午两点」修成 14 点；无上下午标记则原样返回。"""
    if not meridiem:
        return hour
    if meridiem in ("下午", "晚上", "傍晚") and 0 < hour < 12:
        return hour + 12
    if meridiem == "中午" and hour < 11:
        return hour + 12
    if meridiem == "上午" and hour == 12:
        return 0
    return hour


#: 上下午标记的最远回看距离（字符）。中文里「下午」紧邻时间，留 6 个字符足够。
_MERIDIEM_LOOKBACK = 6
_MERIDIEM_WORDS = ("上午", "下午", "晚上", "中午", "傍晚")


def _meridiem_before(text: str, start: int) -> str | None:
    """回看时间片段之前的一小段文本，取出最近的上下午标记。

    用于「下午2:30-5:00」「下午两点半到五点」这类标记只出现一次、
    但需要同时作用于起止时间的写法。
    """
    window = text[max(0, start - _MERIDIEM_LOOKBACK):start]
    best: str | None = None
    best_pos = -1
    for word in _MERIDIEM_WORDS:
        pos = window.rfind(word)
        if pos > best_pos:
            best, best_pos = word, pos
    return best


def _cn_minute(token: str | None) -> int:
    """把「半」「一刻」「三刻」「二十分」「30分」这类分钟表达转成分钟数。"""
    if not token:
        return 0
    token = token.strip()
    if token == "半":
        return 30
    if token == "一刻":
        return 15
    if token == "三刻":
        return 45
    if token.endswith("分"):
        token = token[:-1].strip()
    if token.isdigit():
        value = int(token)
        return value if 0 <= value <= 59 else 0
    value = _cn_to_int(token)
    return value if value is not None and 0 <= value <= 59 else 0


def _fmt_time(hour: int, minute: int) -> str:
    return f"{hour:02d}:{minute:02d}"


def _normalize_date(year: int, month: int, day: int) -> str:
    return f"{year:04d}-{month:02d}-{day:02d}"


# ---------------------------------------------------------------- 提取


def _as_str_list(value: object, *, split: bool = False) -> list[str]:
    """把结构化字段值规整成字符串列表。

    `split` 控制是否按分隔符拆分，默认**不拆**：
    - fee_text「￥199/人」、venue「厦门国际会展中心 3 层 A 厅」这类是**标量**，
      按 `/`、空格拆开会得到「￥199」「人」「3」「层」等碎片，
      导致校验退化成「只要碎片出现过就算保留」，语义被推翻也发现不了。
    - 只有明确的多值字段（如 guests「张伟、李娜」）才传 `split=True`。
    """
    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        if not split:
            return [text]
        parts = [p.strip() for p in _SPLIT_RE.split(text) if p.strip()]
        return parts or [text]
    if isinstance(value, (list, tuple, set)):
        out: list[str] = []
        for item in value:
            # 列表里的每个元素都是独立值，不再二次拆分
            out.extend(_as_str_list(item, split=False))
        return out
    return [str(value).strip()]


def extract_dates(text: str) -> list[str]:
    found: list[str] = []
    consumed: list[tuple[int, int]] = []
    for match in _DATE_ISO_RE.finditer(text):
        y, m, d = (int(g) for g in match.groups())
        found.append(_normalize_date(y, m, d))
        consumed.append(match.span())
    for match in _DATE_ISO_ONLY_RE.finditer(text):
        if any(s <= match.start() < e for s, e in consumed):
            continue
        y, m, d = (int(g) for g in match.groups())
        found.append(_normalize_date(y, m, d))
    for match in _DATE_MD_RE.finditer(text):
        if any(s <= match.start() < e for s, e in consumed):
            continue
        m, d = (int(g) for g in match.groups())
        found.append(f"--{m:02d}-{d:02d}")
    return _dedupe(found)


def extract_times(text: str) -> list[str]:
    found: list[str] = []
    consumed: list[tuple[int, int]] = []

    for match in _TIME_RANGE_RE.finditer(text):
        h1, m1, h2, m2 = (int(g) for g in match.groups())
        if 0 <= h1 <= 23 and 0 <= h2 <= 23:
            # 「下午2:30-5:00」的上下午标记在区间之前，需回看一小段前缀
            meridiem = _meridiem_before(text, match.start())
            h1 = _apply_meridiem(h1, meridiem)
            h2 = _apply_meridiem(h2, meridiem)
            found.append(f"{_fmt_time(h1, m1)}-{_fmt_time(h2, m2)}")
            consumed.append(match.span())

    for match in _TIME_SINGLE_RE.finditer(text):
        if any(s <= match.start() < e for s, e in consumed):
            continue
        h, m = int(match.group(1)), int(match.group(2))
        h = _apply_meridiem(h, _meridiem_before(text, match.start()))
        if 0 <= h <= 23 and 0 <= m <= 59:
            found.append(_fmt_time(h, m))
            consumed.append(match.span())

    for match in _TIME_CN_RE.finditer(text):
        if any(s <= match.start() < e for s, e in consumed):
            continue
        meridiem, hour_raw, minute_raw = match.group(1), match.group(2), match.group(3)
        hour = int(hour_raw)
        hour = _apply_meridiem(hour, meridiem)
        minute = int(minute_raw) if minute_raw else 0
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            found.append(_fmt_time(hour, minute))
            consumed.append(match.span())

    for match in _TIME_CN_NUM_RE.finditer(text):
        if any(s <= match.start() < e for s, e in consumed):
            continue
        meridiem = match.group(1) or _meridiem_before(text, match.start())
        hour = _cn_to_int(match.group(2))
        if hour is None:
            continue
        hour = _apply_meridiem(hour, meridiem)
        minute = _cn_minute(match.group(3))
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            found.append(_fmt_time(hour, minute))
            consumed.append(match.span())

    return _dedupe(found)


#: 楼层/厅室定位，例如「3 层」「三楼」「A 厅」「B 座」「2 号馆」。
#: 场地校验必须带上它：只比主体名会漏掉「同一场馆换厅」这种最常见的改场地形式。
_VENUE_DETAIL_RE = re.compile(
    r"(\d{1,2}\s*[层楼]|[一二三四五六七八九十]{1,2}\s*[层楼]"
    r"|[A-Za-z]\s*[厅室馆座]|\d{1,2}\s*号\s*[馆厅室])"
)


def _venue_detail(raw: str) -> str:
    """抽出场地里的楼层/厅室定位，归一成可比对的短串。

    归一规则：「三楼」→「3层」、「３层」→「3层」、空格一律去掉，
    这样「3 层 A 厅」与「三楼A厅」视为同一场地。
    """
    parts = []
    for match in _VENUE_DETAIL_RE.finditer(raw or ""):
        token = re.sub(r"\s+", "", match.group(0))
        token = token.replace("楼", "层")
        # 中文数字楼层归一成阿拉伯数字
        cn_floor = re.fullmatch(r"([一二三四五六七八九十]{1,2})层", token)
        if cn_floor:
            value = _cn_to_int(cn_floor.group(1))
            if value is not None:
                token = f"{value}层"
        parts.append(token)
    return "|".join(_dedupe(parts))


def extract_venues(text: str) -> list[str]:
    found = [_clean_venue(m.group(1)) for m in _VENUE_LABEL_RE.finditer(text)]
    if not found:
        found = [_clean_venue(m.group(1)) for m in _VENUE_IN_RE.finditer(text)]
    return _dedupe([v for v in found if v])


def extract_venue_details(text: str) -> list[str]:
    """提取场地定位（楼层/厅室），与场地主体分开校验。"""
    details: list[str] = []
    for match in _VENUE_LABEL_RE.finditer(text):
        detail = _venue_detail(match.group(1))
        if detail:
            details.append(detail)
    if not details:
        for match in _VENUE_IN_RE.finditer(text):
            detail = _venue_detail(match.group(1))
            if detail:
                details.append(detail)
    return _dedupe(details)


def extract_fee_texts(text: str) -> list[str]:
    found = [_clean_fee(m.group(1)) for m in _FEE_LABEL_RE.finditer(text)]
    if not found:
        found = [m.group(0).strip() for m in _FEE_AMOUNT_RE.finditer(text)]
    return _dedupe([v for v in found if v])


def extract_signup_links(text: str) -> list[str]:
    return [SIGNUP_PLACEHOLDER] if SIGNUP_PLACEHOLDER in text else []


def extract_guests(text: str) -> list[str]:
    found: list[str] = []
    for match in _GUEST_LABEL_RE.finditer(text):
        # 嘉宾是明确的多值字段：「张伟、李娜」要拆成两个人
        found.extend(_as_str_list(match.group(1), split=True))
    if not found:
        found.extend(m.group(1) for m in _GUEST_TITLE_RE.finditer(text))
    return _dedupe([g.strip(" 　·") for g in found if g.strip(" 　·")])


def _clean_venue(raw: str) -> str:
    value = raw.strip(" 　·、，。；;:：")
    # 去掉紧跟的说明性括号内容，例如「（3 层）」
    value = re.sub(r"[（(][^）)]{0,20}[）)]$", "", value).strip()
    # 去掉楼栋/楼层/厅室这类补充定位，只留场地主体
    value = re.sub(r"\s+\d+\s*[层楼].*$", "", value).strip()
    value = re.sub(r"\s+[A-Za-z]\s*[厅室馆]$", "", value).strip()
    return value


def _clean_fee(raw: str) -> str:
    return raw.strip(" 　·、，。；;:：")


def _dedupe(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        key = item.strip()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(key)
    return out


def extract_facts(text: str, content_json: Mapping | None = None) -> dict[str, list[str]]:
    """提取六类事实，外加场地定位（楼层/厅室）作为第七项。

    content_json 里已有结构化值时优先，缺失才走正则。
    """
    data: dict[str, list[str]] = {key: [] for key in FACT_KEYS}
    data[VENUE_DETAIL_KEY] = []
    payload = content_json or {}

    structured = {
        "date": payload.get("date") or payload.get("event_date"),
        "time": payload.get("time") or payload.get("event_time"),
        "venue": payload.get("venue") or payload.get("location"),
        "fee_text": payload.get("fee_text") or payload.get("fee"),
        "signup_link": payload.get("signup_link"),
        "guests": payload.get("guests") or payload.get("guest"),
    }
    for key, value in structured.items():
        # 只有 guests 是多值字段，其余五类都是标量，不能按分隔符拆
        values = _as_str_list(value, split=(key == "guests"))
        if key == "date":
            values = _normalize_structured_dates(values)
        elif key == "time":
            values = _normalize_structured_times(values)
        elif key == "venue":
            # 结构化 venue 同样要抽出楼层/厅室，与正文走同一套规则
            for raw in values:
                detail = _venue_detail(raw)
                if detail:
                    data[VENUE_DETAIL_KEY].append(detail)
            values = [_clean_venue(v) for v in values if _clean_venue(v)]
        elif key == "fee_text":
            values = [_clean_fee(v) for v in values if _clean_fee(v)]
        elif key == "signup_link":
            values = [v for v in values if SIGNUP_PLACEHOLDER in v]
        data[key] = _dedupe(values)
    data[VENUE_DETAIL_KEY] = _dedupe(data[VENUE_DETAIL_KEY])

    body = text or ""
    fallbacks = {
        "date": extract_dates,
        "time": extract_times,
        "venue": extract_venues,
        "fee_text": extract_fee_texts,
        "signup_link": extract_signup_links,
        "guests": extract_guests,
    }
    for key, extractor in fallbacks.items():
        if not data[key]:
            data[key] = extractor(body)
        elif key in ("date", "time"):
            # 结构化值与正文值合并，避免正文里还有额外日期被漏掉
            data[key] = _dedupe(data[key] + extractor(body))

    # 场地定位同样合并：结构化 venue 与正文里的楼层/厅室都要收齐
    data[VENUE_DETAIL_KEY] = _dedupe(data[VENUE_DETAIL_KEY] + extract_venue_details(body))

    return data


def _normalize_structured_dates(values: list[str]) -> list[str]:
    out: list[str] = []
    for value in values:
        match = _DATE_ISO_RE.fullmatch(value.strip()) or _DATE_ISO_ONLY_RE.fullmatch(value.strip())
        if match:
            y, m, d = (int(g) for g in match.groups())
            out.append(_normalize_date(y, m, d))
            continue
        match = _DATE_MD_RE.fullmatch(value.strip())
        if match:
            m, d = (int(g) for g in match.groups())
            out.append(f"--{m:02d}-{d:02d}")
            continue
        out.extend(extract_dates(value))
    return out


def _normalize_structured_times(values: list[str]) -> list[str]:
    out: list[str] = []
    for value in values:
        extracted = extract_times(value)
        out.extend(extracted if extracted else [value.strip()])
    return out


# ---------------------------------------------------------------- 比对


@dataclass
class FactCheckResult:
    ok: bool
    missing: dict[str, list[str]] = field(default_factory=dict)
    required: tuple[str, ...] = FACT_KEYS
    source: dict[str, list[str]] = field(default_factory=dict)
    result: dict[str, list[str]] = field(default_factory=dict)

    def as_meta(self) -> dict:
        return {
            "ok": self.ok,
            "missing_facts": self.missing,
            "required_facts": list(self.required),
        }


def required_facts(operation: str) -> tuple[str, ...]:
    """shorten 只强制日期、时间与报名占位符；其余 operation 要求六类全保留。

    场地定位（楼层/厅室）随 venue 一起强制：只比场馆主体名会漏掉
    「同一场馆换厅」这种最常见的改场地形式。
    """
    if operation == "shorten":
        return tuple(SHORTEN_REQUIRED_FACTS)
    return tuple(FACT_KEYS) + (VENUE_DETAIL_KEY,)


#: 否定/作废语境标记。事实出现在这些词的邻近窗口里，说明它已被推翻，
#: 不能算「保留」——否则把源值抄进「以上均已作废」的句子里就能骗过校验。
_NEGATION_MARKERS = (
    "已取消", "取消", "作废", "已作废", "失效", "无效",
    "改期", "延期", "不再", "旧信息", "旧价", "过期", "不再使用",
    "已变更", "改到", "调整为", "暂停",
)

#: 判断否定语境时，事实值前后各看多少字符
_NEGATION_WINDOW = 20


def _in_negation_context(haystack: str, value: str) -> bool:
    """事实值的所有出现位置是否都处于否定/作废语境。

    返回 True 表示「每次出现都在否定语境里」，即该事实实际上已被推翻。
    只要有一处出现在正常语境，就认为事实仍然成立。
    """
    if not value:
        return False
    start = 0
    found_any = False
    while True:
        pos = haystack.find(value, start)
        if pos < 0:
            break
        found_any = True
        window_start = max(0, pos - _NEGATION_WINDOW)
        window_end = min(len(haystack), pos + len(value) + _NEGATION_WINDOW)
        window = haystack[window_start:window_end]
        if not any(marker in window for marker in _NEGATION_MARKERS):
            return False  # 有一处正常语境，事实成立
        start = pos + len(value)
    # 完全没出现，或所有出现都在否定语境
    return found_any


def _dates_equivalent(expected: str, candidates: Iterable[str]) -> bool:
    """判断期望日期是否被候选日期覆盖，只允许「无年份 → 补全年份」这一个方向。

    源稿写「3月18日」（记为 `--03-18`）、改写补全为「2026年3月18日」
    （`2026-03-18`），语义相同，不算丢失。

    反向不算：源稿有年份、改写丢了年份属于信息缺失，仍判丢失；
    年份被改（2026 → 2027）也必须判丢失，不能只看月日。
    """
    candidates = list(candidates)
    if expected in candidates:
        return True
    if not expected.startswith("--"):
        return False
    expected_md = expected[-5:]
    return any(candidate[-5:] == expected_md for candidate in candidates)


def check_facts(
    source_facts: Mapping[str, list[str]],
    rewritten_text: str,
    rewritten_content_json: Mapping | None,
    operation: str,
) -> FactCheckResult:
    """比对改写结果是否保住了源稿事实。

    判定：源值在结果提取集合中命中，或结果全文包含源值原文且不在否定语境中。
    换措辞不会被误判（结构化提取负责归一），但删掉、或把事实写进
    「已取消 / 已作废 / 已改期」这类否定句里，都会暴露为丢失。
    """
    result_facts = extract_facts(rewritten_text, rewritten_content_json)
    required = required_facts(operation)
    haystack = rewritten_text or ""
    if rewritten_content_json:
        haystack += "\n" + "\n".join(str(v) for v in rewritten_content_json.values())

    missing: dict[str, list[str]] = {}
    for key in required:
        expected = list(source_facts.get(key) or [])
        if not expected:
            continue
        actual = set(result_facts.get(key) or [])
        lost: list[str] = []
        for value in expected:
            # 否定语境优先于「提取命中」：值被抄进「已作废」句子里时，
            # 提取器照样能提取到它，但那不叫保留事实。
            if _in_negation_context(haystack, value):
                lost.append(value)
                continue
            if key == "date" and _dates_equivalent(value, actual):
                continue
            if value in actual:
                continue
            if value in haystack:
                continue
            lost.append(value)
        if lost:
            missing[key] = lost

    return FactCheckResult(
        ok=not missing,
        missing=missing,
        required=required,
        source={k: list(v) for k, v in source_facts.items()},
        result=result_facts,
    )
