"""六类事实提取（含边界与反例）。"""

from __future__ import annotations

from app.services.fact_check import (
    check_facts,
    extract_dates,
    extract_facts,
    extract_fee_texts,
    extract_guests,
    extract_signup_links,
    extract_times,
    extract_venues,
    required_facts,
)


def test_extract_six_facts():
    """硬要求：六类事实都能从源稿提取到。"""
    text = (
        "活动时间：2026-03-18 14:30-17:00。"
        "地点：厦门国际会展中心 3 层 A 厅。"
        "嘉宾：林晓峰。"
        "费用：免费。"
        "报名请点击 {{signup_link}}。"
    )
    facts = extract_facts(text)

    assert facts["date"] == ["2026-03-18"]
    assert facts["time"] == ["14:30-17:00"]
    assert facts["venue"] == ["厦门国际会展中心"]
    assert facts["fee_text"] == ["免费"]
    assert facts["signup_link"] == ["{{signup_link}}"]
    assert facts["guests"] == ["林晓峰"]


def test_date_variants():
    assert extract_dates("2026年3月18日举办") == ["2026-03-18"]
    assert extract_dates("3月18日见") == ["--03-18"]
    assert extract_dates("2026-3-8 下午") == ["2026-03-08"]
    assert extract_dates("没有任何日期") == []


def test_time_variants():
    assert extract_times("14:30-17:00") == ["14:30-17:00"]
    assert extract_times("下午两点开始") == ["14:00"]
    assert extract_times("上午9点30分") == ["09:30"]
    assert extract_times("晚上七点") == ["19:00"]
    assert extract_times("不写时间") == []


def test_time_meridiem_applies_to_numeric_range():
    """上下午标记在区间之前时，起止时间都要偏移（曾经漏掉，导致下午 2:30 记成 02:30）。"""
    assert extract_times("下午2:30-5:00") == ["14:30-17:00"]
    assert extract_times("下午 14:30-17:00") == ["14:30-17:00"], "已是 24 小时制不应再偏移"
    assert extract_times("晚上7:00-9:00") == ["19:00-21:00"]


def test_time_cn_minutes():
    """「半」「一刻」「三刻」「X分」这类分钟表达不能丢。"""
    assert extract_times("下午两点半") == ["14:30"]
    assert extract_times("两点半") == ["02:30"]
    assert extract_times("下午两点三十分") == ["14:30"]
    assert extract_times("上午九点一刻") == ["09:15"]
    assert extract_times("下午三点三刻") == ["15:45"]


def test_time_cn_range_with_minutes():
    """中文数字时间区间：两端都要提取，且都应用上下午标记。"""
    assert extract_times("下午两点半到五点") == ["14:30", "17:00"]
    assert extract_times("下午两点到五点") == ["14:00", "17:00"]


def test_time_meridiem_not_double_shifted():
    """下午 14:30 不应变成 26:30。"""
    assert extract_times("下午14:30 开始") == ["14:30"]


def test_venue_variants():
    assert extract_venues("地点：厦门国际会展中心 3 层 A 厅") == ["厦门国际会展中心"]
    assert extract_venues("在软件园二期举办") == ["软件园二期"]
    assert extract_venues("线上直播") == []


def test_fee_and_guest_and_link():
    assert extract_fee_texts("费用：￥199/人") == ["￥199/人"]
    assert extract_fee_texts("免费参加") == []
    assert extract_guests("主讲：张伟、李娜") == ["张伟", "李娜"]
    assert extract_guests("林晓峰老师将分享") == ["林晓峰"]
    assert extract_signup_links("点击 {{signup_link}} 报名") == ["{{signup_link}}"]
    assert extract_signup_links("点击链接报名") == []


def test_structured_json_preferred():
    """content_json 有结构化值时优先，正则只做补充。"""
    text = "活动时间：2026-03-18 14:30。"
    payload = {"date": "2026-03-20", "time": "10:00", "venue": "软件园二期"}
    facts = extract_facts(text, payload)
    assert "2026-03-20" in facts["date"]
    assert "10:00" in facts["time"]
    assert facts["venue"] == ["软件园二期"]


def test_shorten_required_subset():
    assert required_facts("shorten") == ("date", "time", "signup_link")
    # 场地定位（venue_detail）随 venue 一起强制，防止「同场馆换厅」漏检
    assert set(required_facts("formalize")) == {
        "date", "time", "venue", "fee_text", "signup_link", "guests", "venue_detail"
    }


def test_check_facts_detects_lost_time():
    source = extract_facts("活动时间：2026-03-18 14:30-17:00。地点：会展中心。")
    result = check_facts(source, "活动将于近期举行，地点：会展中心。", None, "formalize")
    assert result.ok is False
    assert "time" in result.missing


def test_check_facts_passes_when_wording_changes():
    """换措辞但事实仍在，不应误判。"""
    source = extract_facts("活动时间：2026-03-18 14:30-17:00。地点：会展中心。")
    result = check_facts(
        source,
        "本次活动定于 2026-03-18 14:30-17:00 举行，地点：会展中心。",
        None,
        "formalize",
    )
    assert result.ok is True
    assert result.missing == {}
