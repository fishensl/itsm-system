# -*- coding: utf-8 -*-
"""统一业务时间计算。

新计时事件统一使用 UTC（数据库中为 naive UTC）；展示和工作时段按
Asia/Shanghai 计算。任务安排的历史字段仍是北京本地 naive 时间，调用方
通过 ``business_seconds_local`` 兼容，避免改变既有统计。
"""
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from utils.work_calendar import (
    BUSINESS_CALENDAR_VERSION,
    HOLIDAYS,
    MAKEUP_WORKDAYS,
)


UTC = timezone.utc
BEIJING = ZoneInfo('Asia/Shanghai')
SECONDS_PER_PERSON_DAY = 8 * 60 * 60


@dataclass(frozen=True)
class BusinessCalendar:
    timezone_name: str = 'Asia/Shanghai'
    weekdays: tuple = (0, 1, 2, 3, 4)
    periods: tuple = (
        (time(8, 30), time(12, 0)),
        (time(13, 30), time(17, 30)),
    )
    holidays: frozenset = HOLIDAYS
    makeup_workdays: frozenset = MAKEUP_WORKDAYS
    version: int = BUSINESS_CALENDAR_VERSION

    @property
    def timezone(self):
        return ZoneInfo(self.timezone_name)

    def is_workday(self, value):
        """按法定节假日、调休覆盖和基础周历判定是否计入工时。"""
        if value in self.makeup_workdays:
            return True
        if value in self.holidays:
            return False
        return value.weekday() in self.weekdays


DEFAULT_CALENDAR = BusinessCalendar()


def _as_utc(value):
    """将 aware/naive datetime 归一为 aware UTC；naive 按 UTC 解释。"""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _merge_intervals(intervals, lower, upper):
    normalized = []
    for item in intervals or ():
        if not item or len(item) != 2:
            continue
        start, end = _as_utc(item[0]), _as_utc(item[1])
        if not start or not end:
            continue
        start, end = max(start, lower), min(end, upper)
        if end > start:
            normalized.append((start, end))
    normalized.sort(key=lambda value: value[0])
    merged = []
    for start, end in normalized:
        if not merged or start > merged[-1][1]:
            merged.append([start, end])
        else:
            merged[-1][1] = max(merged[-1][1], end)
    return [(start, end) for start, end in merged]


def overlap_seconds(interval, exclusions):
    """返回自然时间区间与排除区间的合并重叠秒数。"""
    if not interval or len(interval) != 2:
        return 0
    start, end = _as_utc(interval[0]), _as_utc(interval[1])
    if not start or not end or end <= start:
        return 0
    return int(sum((right - left).total_seconds()
                   for left, right in _merge_intervals(exclusions, start, end)))


def _business_seconds_without_exclusions(start_utc, end_utc, calendar):
    start_local = start_utc.astimezone(calendar.timezone)
    end_local = end_utc.astimezone(calendar.timezone)
    total = 0
    current_day = start_local.date()
    end_day = end_local.date()
    while current_day <= end_day:
        if calendar.is_workday(current_day):
            for period_start, period_end in calendar.periods:
                window_start = datetime.combine(
                    current_day, period_start, tzinfo=calendar.timezone)
                window_end = datetime.combine(
                    current_day, period_end, tzinfo=calendar.timezone)
                overlap_start = max(start_local, window_start)
                overlap_end = min(end_local, window_end)
                if overlap_end > overlap_start:
                    total += int((overlap_end - overlap_start).total_seconds())
        current_day += timedelta(days=1)
    return total


def business_seconds(start_utc, end_utc, calendar=None, exclusions=()):
    """计算 UTC 边界之间的北京工作时间秒数，并扣除排除区间。

    ``exclusions`` 使用相同 UTC 语义，重叠区间会先合并，避免重复扣除。
    当前日历使用已发布的中国法定节假日及调休安排；未覆盖年份按基础周历
    处理。历史快照通过 ``calendar.version`` 固定口径。
    """
    calendar = calendar or DEFAULT_CALENDAR
    start, end = _as_utc(start_utc), _as_utc(end_utc)
    if not start or not end or end <= start:
        return 0
    total = _business_seconds_without_exclusions(start, end, calendar)
    for excluded_start, excluded_end in _merge_intervals(exclusions, start, end):
        total -= _business_seconds_without_exclusions(
            excluded_start, excluded_end, calendar)
    return max(int(total), 0)


def business_seconds_local(start_local, end_local, calendar=None, exclusions=()):
    """兼容北京本地 naive 时间字段（任务安排等旧数据）。"""
    calendar = calendar or DEFAULT_CALENDAR

    def to_utc(value):
        if value is None:
            return None
        aware = value.replace(tzinfo=calendar.timezone) if value.tzinfo is None else value
        return aware.astimezone(UTC)

    converted = []
    for start, end in exclusions or ():
        converted.append((to_utc(start), to_utc(end)))
    return business_seconds(to_utc(start_local), to_utc(end_local),
                            calendar=calendar, exclusions=converted)


def beijing_naive_to_utc(value):
    """北京本地 datetime（naive/aware）转为数据库使用的 naive UTC。"""
    if value is None:
        return None
    aware = value.replace(tzinfo=BEIJING) if value.tzinfo is None else value
    return aware.astimezone(UTC).replace(tzinfo=None)


def parse_beijing_to_utc(value):
    """解析 datetime-local/常用文本并转换为 naive UTC。"""
    if not value:
        return None
    if isinstance(value, datetime):
        return beijing_naive_to_utc(value)
    text = str(value).strip()
    for fmt in ('%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M', '%Y-%m-%dT%H:%M:%S'):
        try:
            return beijing_naive_to_utc(datetime.strptime(text, fmt))
        except (TypeError, ValueError):
            continue
    return None


def format_duration(seconds):
    """将整数秒格式化为统一的小时/分钟文本。"""
    if seconds is None:
        return ''
    seconds = max(int(seconds), 0)
    if seconds < 60:
        return '<1分钟'
    total_minutes = seconds // 60
    hours, minutes = divmod(total_minutes, 60)
    if hours and minutes:
        return f'{hours}小时{minutes}分钟'
    if hours:
        return f'{hours}小时'
    return f'{minutes}分钟'


def person_days(seconds, hours_per_day=8):
    """整数秒按固定工时折算人天。"""
    if seconds is None:
        return None
    divisor = float(hours_per_day) * 60 * 60
    if divisor <= 0:
        raise ValueError('hours_per_day 必须大于 0')
    return round(max(int(seconds), 0) / divisor, 2)


FIELD_HALF_DAY_SECONDS = 4 * 60 * 60


def effective_intervals(intervals, exclusions=()):
    """UTC interval union with holes removed, reusable across per-task calculations."""
    rows = [(_as_utc(a), _as_utc(b)) for a, b in intervals if a is not None and b is not None and b >= a]
    if not rows:
        return []
    lower, upper = min(a for a, _ in rows), max(b for _, b in rows)
    merged = _merge_intervals(rows, lower, upper)
    holes = _merge_intervals(exclusions, lower, upper)
    result = []
    for start, end in merged:
        cursor = start
        for left, right in holes:
            if right <= cursor or left >= end:
                continue
            if left > cursor:
                result.append((cursor, min(left, end)))
            cursor = max(cursor, right)
            if cursor >= end:
                break
        if cursor < end:
            result.append((cursor, end))
    return result


def interval_person_days(intervals, exclusions=()):
    """北京自然日半天人天；同一人的 UTC 执行段先并集，再扣除挂起。

    无记录返回 None，明确的零时长返回 0。人员之间由调用方分别计算后
    相加，禁止把多人区间混成一个区间或按段分别向上取整。
    """
    rows = list(intervals)
    if not rows or any(a is None or b is None for a, b in rows):
        return None
    rows = [(_as_utc(a), _as_utc(b)) for a, b in rows]
    if any(b < a for a, b in rows):
        return None
    lower, upper = min(a for a, _ in rows), max(b for _, b in rows)
    merged = _merge_intervals(rows, lower, upper)
    days = {}
    for start, end in merged:
        current = start.astimezone(BEIJING)
        end = end.astimezone(BEIJING)
        while current < end:
            right = min(end, datetime.combine(current.date() + timedelta(days=1),
                                               time.min, tzinfo=BEIJING))
            seconds = (right - current).total_seconds() - overlap_seconds(
                (current, right), exclusions)
            days[current.date()] = days.get(current.date(), 0) + max(seconds, 0)
            current = right
    return sum(0 if seconds <= 0 else .5 if seconds <= FIELD_HALF_DAY_SECONDS else 1
               for seconds in days.values())


def field_person_days(start_local, end_local):
    """现场工时按自然日半天粒度折算人天（巡检任务新口径）。

    入参为北京本地 naive datetime（与任务 ``actual_*`` 同口径）。规则：

    - 每个自然日与 ``[start, end]`` 的重叠 ≤ 0 不计；
    - 0 < 重叠 ≤ 4 小时记 0.5 人天；
    - 重叠 > 4 小时记 1.0 人天；
    - 跨日累加，周末与法定节假日照计（现场出勤即计）；
    - ``start``/``end`` 缺失或 ``end < start`` 返回 ``None``，由调用方回退存储值。

    工单新快照使用同一半天粒度；历史快照保留 ``person_days`` 旧口径。
    """
    if start_local is None or end_local is None:
        return None
    if end_local < start_local:
        return None
    total = 0.0
    current = start_local
    while current < end_local:
        day_end = datetime.combine(
            current.date() + timedelta(days=1), time.min)
        overlap = (min(end_local, day_end) - current).total_seconds()
        total += 0.5 if overlap <= FIELD_HALF_DAY_SECONDS else 1.0
        current = day_end
    return total


def format_beijing(value, fmt='%Y-%m-%d %H:%M'):
    """将 UTC datetime 格式化为北京时间；naive 按 UTC 解释。"""
    utc_value = _as_utc(value)
    return utc_value.astimezone(BEIJING).strftime(fmt) if utc_value else ''
