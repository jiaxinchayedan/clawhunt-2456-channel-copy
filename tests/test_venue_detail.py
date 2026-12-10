"""场地楼层/厅室校验。

只比场馆主体名会漏掉「同一场馆换厅」这种最常见的改场地形式，
所以场地定位单独作为一项事实比对。
"""

from __future__ import annotations

from app.services.fact_check import (
    check_facts,
    extract_facts,
    extract_venue_details,
)

SOURCE_TEXT = "地点：厦门国际会展中心 3 层 A 厅。活动时间：2026-03-18 14:30。"


def test_venue_detail_extracted():
    """楼层与厅室要被单独抽出，否则「同场馆换厅」无法检测。"""
    assert extract_venue_details("地点：厦门国际会展中心 3 层 A 厅") == ["3层|A厅"]
    assert extract_venue_details("地点：厦门国际会展中心 三楼 A 厅") == ["3层|A厅"]
    assert extract_venue_details("在软件园二期 2 号馆举办") == ["2号馆"]
    assert extract_venue_details("地点：会展中心") == []


def test_venue_hall_changed_is_loss():
    """同一场馆换厅（3 层 A 厅 → 5 层 B 厅）必须判丢失。"""
    source = extract_facts(SOURCE_TEXT)
    result = check_facts(
        source,
        "地点：厦门国际会展中心 5 层 B 厅。活动时间：2026-03-18 14:30。",
        None,
        "formalize",
    )
    assert result.ok is False
    assert "venue_detail" in result.missing


def test_venue_hall_dropped_is_loss():
    """楼层厅室被删掉（只剩场馆名）也要判丢失。"""
    source = extract_facts(SOURCE_TEXT)
    result = check_facts(
        source,
        "地点：厦门国际会展中心。活动时间：2026-03-18 14:30。",
        None,
        "formalize",
    )
    assert result.ok is False
    assert "venue_detail" in result.missing


def test_venue_hall_same_passes():
    """同厅改写不能误报。"""
    source = extract_facts(SOURCE_TEXT)
    result = check_facts(source, SOURCE_TEXT, None, "formalize")
    assert result.ok is True


def test_venue_chinese_floor_equivalent():
    """「3 层」与「三楼」语义等价，不能误报。"""
    source = extract_facts(SOURCE_TEXT)
    result = check_facts(
        source,
        "地点：厦门国际会展中心 三楼 A 厅。活动时间：2026-03-18 14:30。",
        None,
        "formalize",
    )
    assert result.ok is True
