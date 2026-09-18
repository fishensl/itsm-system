from datetime import datetime, timezone

import pytest

from utils.business_time import (
    business_seconds,
    business_seconds_local,
    field_person_days,
    format_duration,
    overlap_seconds,
    person_days,
)


def _utc(value):
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)


def test_business_seconds_uses_beijing_work_periods():
    # 北京周一 08:00-18:00 = 7.5 个工作小时。
    assert business_seconds(_utc('2026-08-24T00:00:00'),
                            _utc('2026-08-24T10:00:00')) == 7.5 * 3600


def test_business_seconds_skips_weekend_and_merges_exclusions():
    start = _utc('2026-08-21T00:30:00')  # 北京周五 08:30
    end = _utc('2026-08-24T09:30:00')    # 北京周一 17:30
    exclusions = [
        (_utc('2026-08-24T01:00:00'), _utc('2026-08-24T02:00:00')),
        (_utc('2026-08-24T01:30:00'), _utc('2026-08-24T02:30:00')),
    ]
    # 两个完整工作日 15h，排除区间合并后扣 1.5h。
    assert business_seconds(start, end, exclusions=exclusions) == 13.5 * 3600


def test_business_seconds_uses_statutory_holidays_and_makeup_workdays():
    # 2026-06-19（周五）是端午节，不应计入实施耗时。
    assert business_seconds_local(
        datetime(2026, 6, 19, 8, 30),
        datetime(2026, 6, 19, 17, 30),
    ) == 0
    # 2026-02-14（周六）为春节调休上班日，应按正常工作时段计入。
    assert business_seconds_local(
        datetime(2026, 2, 14, 8, 30),
        datetime(2026, 2, 14, 17, 30),
    ) == 7.5 * 3600
    # 尚无正式年度安排时仍按基础周历，不能臆造调休。
    assert business_seconds_local(
        datetime(2027, 2, 13, 8, 30),
        datetime(2027, 2, 13, 17, 30),
    ) == 0


def test_local_compatibility_matches_existing_task_semantics():
    assert business_seconds_local(
        datetime(2026, 8, 24, 8, 30),
        datetime(2026, 8, 24, 17, 30),
    ) == 7.5 * 3600


def test_overlap_duration_and_person_days_helpers():
    start = _utc('2026-08-24T00:00:00')
    end = _utc('2026-08-24T08:00:00')
    assert overlap_seconds((start, end), [
        (_utc('2026-08-24T01:00:00'), _utc('2026-08-24T03:00:00')),
        (_utc('2026-08-24T02:00:00'), _utc('2026-08-24T04:00:00')),
    ]) == 3 * 3600
    assert format_duration(8 * 3600 + 4 * 60) == '8小时4分钟'
    assert person_days(8 * 3600) == 1
    assert person_days(4 * 3600) == 0.5
    with pytest.raises(ValueError):
        person_days(1, hours_per_day=0)


def test_field_person_days_uses_natural_day_half_day_granularity():
    # 2 小时 → 0.5；恰好 4 小时仍为 0.5（含 4 小时边界）。
    assert field_person_days(
        datetime(2026, 8, 24, 9, 0), datetime(2026, 8, 24, 11, 0)) == 0.5
    assert field_person_days(
        datetime(2026, 8, 24, 12, 0), datetime(2026, 8, 24, 16, 0)) == 0.5
    # 超过 4 小时 → 1.0；全天 → 1.0。
    assert field_person_days(
        datetime(2026, 8, 24, 8, 0), datetime(2026, 8, 24, 12, 0, 1)) == 1.0
    assert field_person_days(
        datetime(2026, 8, 24, 8, 0), datetime(2026, 8, 24, 19, 0)) == 1.0
    # 跨日累加：当天 16h=1.0，次日 13h=1.0。
    assert field_person_days(
        datetime(2026, 8, 24, 8, 0), datetime(2026, 8, 25, 13, 0)) == 2.0


def test_field_person_days_counts_weekends_holidays_and_cross_midnight():
    # 周末照计：2026-08-22 是周六。
    assert field_person_days(
        datetime(2026, 8, 22, 9, 0), datetime(2026, 8, 22, 17, 0)) == 1.0
    # 法定节假日照计：2026-06-19 端午节。
    assert field_person_days(
        datetime(2026, 6, 19, 9, 0), datetime(2026, 6, 19, 17, 0)) == 1.0
    # 跨午夜：两天各 1 小时 → 0.5 + 0.5。
    assert field_person_days(
        datetime(2026, 8, 24, 23, 0), datetime(2026, 8, 25, 1, 0)) == 1.0


def test_field_person_days_returns_none_for_missing_or_inverted_bounds():
    assert field_person_days(None, datetime(2026, 8, 24, 9, 0)) is None
    assert field_person_days(datetime(2026, 8, 24, 9, 0), None) is None
    assert field_person_days(
        datetime(2026, 8, 25, 9, 0), datetime(2026, 8, 24, 9, 0)) is None
    # 同一时刻没有重叠 → 0，不算人天。
    assert field_person_days(
        datetime(2026, 8, 24, 9, 0), datetime(2026, 8, 24, 9, 0)) == 0.0


def test_interval_effort_unions_before_rounding_and_subtracts_suspension():
    from utils.business_time import interval_person_days
    def at(hour):
        return datetime(2026, 9, 19, hour)  # UTC; Saturday in Beijing
    assert interval_person_days([(at(1), at(2)), (at(3), at(4))]) == .5
    assert interval_person_days([(at(1), at(4)), (at(2), at(5))]) == .5
    assert interval_person_days([(at(1), at(6))]) == 1
    assert interval_person_days([(at(1), at(6))], [(at(2), at(4)), (at(3), at(5))]) == .5
    assert interval_person_days([(at(15), at(17))]) == 1  # Beijing midnight
    assert interval_person_days([(None, at(2))]) is None
    assert interval_person_days([(at(2), at(1))]) is None
    assert interval_person_days([(at(1), at(1))]) == 0
