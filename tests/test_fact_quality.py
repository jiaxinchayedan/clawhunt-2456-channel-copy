"""审核发现的阻断级与重要级缺陷的回归用例。

每条对应一次真实误判或真实漏洞，防止后续重构把它们带回来。
"""

from __future__ import annotations

import pytest

from app.services.fact_check import check_facts, extract_facts

# ---------------------------------------------------------------- B1 结构化字段


def test_structured_fee_text_not_split():
    """fee_text 是标量：「￥199/人」不能被拆成「￥199」「人」。"""
    facts = extract_facts("", {"fee_text": "￥199/人"})
    assert facts["fee_text"] == ["￥199/人"]


def test_structured_venue_not_split():
    """venue 是标量：「厦门国际会展中心 3 层 A 厅」不能按空格拆成碎片。"""
    facts = extract_facts("", {"venue": "厦门国际会展中心 3 层 A 厅"})
    assert facts["venue"] == ["厦门国际会展中心"], facts["venue"]


def test_structured_guests_still_split():
    """guests 是多值字段，仍要按顿号拆开。"""
    facts = extract_facts("", {"guests": "张伟、李娜"})
    assert facts["guests"] == ["张伟", "李娜"]


def test_fee_semantics_reversed_is_detected():
    """源稿「￥199/人」被改写成「免费，￥199 是旧价」必须报丢失。"""
    source = extract_facts("", {"fee_text": "￥199/人"})
    result = check_facts(source, "本次免费参加，￥199 是去年旧价", None, "formalize")
    assert result.ok is False
    assert result.missing.get("fee_text") == ["￥199/人"]


# ---------------------------------------------------------------- B2 假阳性


def test_fact_in_voided_sentence_is_detected():
    """把事实抄进「已作废」句子不能算保留。"""
    source = extract_facts("活动时间：2026-03-18 14:30-17:00。地点：会展中心。费用：免费。")
    rewritten = (
        "活动已取消。附注：2026-03-18 14:30-17:00 会展中心 免费"
        "（以上均为旧信息，已作废）"
    )
    result = check_facts(source, rewritten, None, "formalize")
    assert result.ok is False, "否定语境下的事实不能判为保留"
    assert set(result.missing) == {"date", "time", "venue", "fee_text"}


@pytest.mark.parametrize(
    "marker",
    ["已取消", "已作废", "已改期", "不再使用", "旧信息"],
)
def test_various_negation_markers(marker):
    source = extract_facts("活动时间：2026-03-18 14:30-17:00。")
    rewritten = f"{marker}：2026-03-18 14:30-17:00"
    result = check_facts(source, rewritten, None, "formalize")
    assert result.ok is False, f"{marker} 语境未被识别"


def test_normal_rewrite_still_passes():
    """正常改写不能被否定检测误伤。"""
    source = extract_facts("活动时间：2026-03-18 14:30-17:00。地点：会展中心。费用：免费。")
    rewritten = "本次活动定于 2026-03-18 14:30-17:00 举行，地点：会展中心，费用：免费。"
    result = check_facts(source, rewritten, None, "formalize")
    assert result.ok is True


# ---------------------------------------------------------------- I2 日期等价


def test_yearless_date_completed_with_year_passes():
    """源稿「3月18日」，改写补全为「2026年3月18日」，语义相同，不算丢失。"""
    source = extract_facts("活动定于3月18日举行。")
    assert source["date"] == ["--03-18"]
    result = check_facts(source, "活动定于2026年3月18日举行。", None, "formalize")
    assert result.ok is True


def test_date_year_dropped_is_still_loss():
    """源稿有年份、改写丢了年份属于信息缺失，仍判丢失。"""
    source = extract_facts("活动定于2026年3月18日举行。")
    result = check_facts(source, "活动定于3月18日举行。", None, "formalize")
    assert result.ok is False


def test_date_year_changed_is_loss():
    """年份被改（2026→2027）必须判丢失，不能只看月日。"""
    source = extract_facts("活动定于2026年3月18日举行。")
    result = check_facts(source, "活动定于2027年3月18日举行。", None, "formalize")
    assert result.ok is False


def test_date_month_day_changed_is_loss():
    source = extract_facts("活动定于3月18日举行。")
    result = check_facts(source, "活动定于4月20日举行。", None, "formalize")
    assert result.ok is False
