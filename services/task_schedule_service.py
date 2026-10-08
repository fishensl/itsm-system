# -*- coding: utf-8 -*-
"""任务安排批量导入（SSR 与 Vue 共用）

从 blueprints/task_schedule.import_excel 抽取为公共服务函数；
SSR 视图与 Vue API 均调用本函数，保证行为一致。
"""
import re
from datetime import datetime, time, timezone, timedelta, date

from flask import current_app

from models import db, User, Customer, InspectionTask, Inspector
from sqlalchemy import cast, String, or_
from utils.constants import (
    REVIEW_APPROVED,
    TASK_CANCELLED,
    TASK_CONTRACT_REVIEW,
    TASK_DONE,
    TASK_PENDING,
    TASK_SCHEDULED,
    TASK_REVIEWING,
    TASK_RETURNED,
    TASK_RUNNING,
    TASK_STATUSES,
    TASK_TRANSITIONS,
    TASK_WORK_ONSITE,
)
from utils.business_time import (
    field_person_days,
    format_duration,
)

_BEIJING = timezone(timedelta(hours=8))


def filter_task_period(query, start_from=None, start_to=None):
    """期间看板按任务期限相交筛选；未安排日期时回退到合同时效。

    单侧日期按该日处理，不跨任务期限/合同时效拼接区间。
    两类日期全空时仅在不限定期间的“全部”中显示。
    """
    if not start_from and not start_to:
        return query
    start = db.func.coalesce(
        InspectionTask.scheduled_start, InspectionTask.scheduled_end,
        InspectionTask.planned_start, InspectionTask.planned_end,
    )
    end = db.func.coalesce(
        InspectionTask.scheduled_end, InspectionTask.scheduled_start,
        InspectionTask.planned_end, InspectionTask.planned_start,
    )
    if start_from:
        query = query.filter(end >= start_from)
    if start_to:
        query = query.filter(start <= start_to)
    return query


def task_member_query(user):
    """Resolve legacy inspector IDs through Inspector.user_id, never as user IDs."""
    from utils.customer_scope import apply_customer_scope
    tokens = ',' + db.func.coalesce(InspectionTask.inspector_ids, '') + ','
    participant = db.session.query(Inspector.id).filter(
        Inspector.user_id == user.id, Inspector.is_active.is_(True),
        tokens.like('%,' + cast(Inspector.id, String) + ',%'),
    ).correlate(InspectionTask).exists()
    return apply_customer_scope(InspectionTask.query, InspectionTask, user).filter(
        or_(InspectionTask.assigned_to_user_id == user.id, participant),
        db.literal(bool(user.is_active)),
    )


def is_task_member(task, user):
    return task_member_query(user).filter(InspectionTask.id == task.id).first() is not None


def set_task_participants(task, user_ids, actor):
    """Update existing Inspector references inside the caller's task transaction."""
    from services.base import ServiceError
    from utils.customer_scope import can_access_customer
    from utils.permission import has_permission, apply_scope_filter
    from models import AuditLog
    if (not has_permission('task:schedule', actor) or not can_access_customer(actor, task.customer_id)
            or apply_scope_filter(InspectionTask.query, InspectionTask, actor).filter_by(id=task.id).first() is None):
        raise ServiceError('无权维护任务参与人', 403)
    if not isinstance(user_ids, list) or len(user_ids) > 30 or any(type(uid) is not int or uid <= 0 for uid in user_ids):
        raise ServiceError('参与人必须为最多30个有效用户ID', 400)
    ids = sorted(set(user_ids))
    from models import ExecutionSegment
    retained = ids + ([task.assigned_to_user_id] if task.assigned_to_user_id else [])
    unfinished = ExecutionSegment.query.filter(ExecutionSegment.task_id == task.id,
        ExecutionSegment.user_id.notin_(retained),
        or_(db.and_(ExecutionSegment.ended_at.is_(None), ExecutionSegment.returned_at.is_(None)),
            db.and_(ExecutionSegment.work_mode == TASK_WORK_ONSITE, ExecutionSegment.returned_at.is_(None)))).first()
    if unfinished:
        raise ServiceError('参与人还有未结束的实施或返程记录，请先完成记录再移出', 409)
    users = User.query.filter(User.id.in_(ids), User.is_active.is_(True)).all()
    if len(users) != len(ids) or any(not can_access_customer(u, task.customer_id) for u in users):
        raise ServiceError('参与人不存在、已停用或不在客户服务范围内', 400)
    inspectors = {i.user_id: i for i in Inspector.query.filter(Inspector.user_id.in_(ids)).all()}
    for uid in ids:
        if uid not in inspectors:
            inspectors[uid] = Inspector(user_id=uid, is_active=True)
            db.session.add(inspectors[uid])
        elif not inspectors[uid].is_active:
            raise ServiceError('巡检人员已停用，请先在人员管理中启用', 400)
    db.session.flush()
    value = ','.join(str(inspectors[uid].id) for uid in ids)
    if len(value) > 256:
        raise ServiceError('参与人数超过当前字段容量', 400)
    if value != (task.inspector_ids or ''):
        db.session.add(AuditLog(user_id=actor.id, username=actor.username, action='task:participants',
            target_type='inspection_task', target_id=task.id,
            detail=f'巡检人员引用 {task.inspector_ids or "空"} → {value or "空"}'))
        task.inspector_ids = value


def local_now():
    """当前北京本地时间（naive）。"""
    return datetime.now(_BEIJING).replace(tzinfo=None)


_ACTIVE_TIMING_STATUSES = frozenset({TASK_RUNNING})
_DAY_WINDOW_START = time(8, 30)
_DAY_WINDOW_END = time(17, 30)
_DAY_WINDOW_SECONDS = 9 * 60 * 60


def task_duration_seconds(start, end):
    """实施耗时（北京本地 naive）。

    - 同一天：``end - start`` 完整自然时长，不裁剪起止（07:06→15:50 = 8小时44分）；
    - 跨天：首日计到 17:30，中间每天 08:30-17:30 计 9 小时（周末照计），
      末日从 08:30 计到实际结束；空窗区间记 0；
    - 边界缺失或 ``end < start`` 返回 ``None``，不臆造数据。
    """
    if not start or not end or end < start:
        return None
    if start.date() == end.date():
        return int((end - start).total_seconds())
    total = 0
    first_day_end = datetime.combine(start.date(), _DAY_WINDOW_END)
    if first_day_end > start:
        total += int((first_day_end - start).total_seconds())
    day = start.date() + timedelta(days=1)
    while day < end.date():
        total += _DAY_WINDOW_SECONDS
        day += timedelta(days=1)
    last_day_start = datetime.combine(end.date(), _DAY_WINDOW_START)
    if end > last_day_start:
        total += int((end - last_day_start).total_seconds())
    return total


def task_actual_duration_seconds(task, now=None):
    """实施耗时：``actual_start → actual_end``（执行中按 ``now``）。

    Only running tasks are calculated up to ``now``. Reviewing/returned/completed
    tasks use their frozen ``actual_end``. Tasks without a reliable start/end boundary
    return ``None`` so no timing is invented.
    """
    if getattr(task, 'execution_segments', []):
        from services.execution_service import execution_summary
        return execution_summary(task, now - timedelta(hours=8) if now else None)['seconds']
    if not task.actual_start:
        return None
    end = task.field_ended_at or task.actual_end
    if not end and task.status in _ACTIVE_TIMING_STATUSES:
        end = now or local_now()
    if not end:
        return None
    # 按展示的分钟精度计算：卡片显示 "07:06" 时，秒级误差不得让耗时少一分钟。
    return task_duration_seconds(
        task.actual_start.replace(second=0, microsecond=0),
        end.replace(second=0, microsecond=0))


def format_task_duration(seconds):
    """Format elapsed seconds as an exact, human-readable hour/minute value."""
    return format_duration(seconds)


def task_actual_effort(task, now=None):
    """实际人天（自然日半天粒度现场口径）。

    阶段打点优先：``start = departed_at or actual_start``；
    ``end = returned_at or field_ended_at or actual_end``（执行中按 ``now``）。
    无可靠边界时回退历史存储值；工单 ``person_days`` 口径不受影响。
    """
    return task_field_effort(task, now=now)


def task_field_bounds(task, now=None):
    """现场工时跨度边界（北京本地 naive）。

    阶段打点优先，缺失时按历史链回退：
    ``start: departed_at → actual_start``；
    ``end: returned_at → field_ended_at → actual_end → 执行中按 now``。
    """
    start = task.departed_at or task.actual_start
    end = task.returned_at or task.field_ended_at or task.actual_end
    if not end and start and task.status in _ACTIVE_TIMING_STATUSES:
        end = now or local_now()
    return start, end


def task_field_effort(task, now=None):
    """现场人天（自然日半天粒度）；无边界时回退历史存储值。"""
    if getattr(task, 'execution_segments', []):
        from services.execution_service import execution_summary
        return execution_summary(task, now - timedelta(hours=8) if now else None)['person_days']
    start, end = task_field_bounds(task, now=now)
    days = field_person_days(start, end)
    if days is None:
        return task.actual_effort
    return days


def recompute_task_effort(task, now=None):
    """按当前边界重算并写回 ``actual_effort`` 存储列。

    列表 KPI 直接汇总存储列，状态转换/阶段打点后必须同步；读时 payload
    仍会独立重算，因此补打阶段后无需回写也会即时生效。
    """
    task.actual_effort = task_field_effort(task, now=now)
    return task.actual_effort


PHASE_FIELDS = (
    ('departed_at', '出发'),
    ('arrived_at', '到达现场'),
    ('field_ended_at', '现场结束'),
    ('returned_at', '返程结束'),
)
PHASE_CODES = {
    'depart': 'departed_at',
    'arrive': 'arrived_at',
    'field_end': 'field_ended_at',
    'return': 'returned_at',
}


def _format_phase(value):
    return value.strftime('%Y-%m-%d %H:%M') if value else ''


def _phase_segment_seconds(start, end):
    """两个时间点之间的自然秒数；缺失或倒挂返回 None。"""
    if not start or not end or end < start:
        return None
    return int((end - start).total_seconds())


def _timing_segments(task, now=None):
    if getattr(task, 'execution_segments', []):
        seconds = task_actual_duration_seconds(task, now)
        return dict(_EMPTY_SEGMENTS, work_seconds=seconds, work_text=format_task_duration(seconds))
    start, end = task_field_bounds(task, now=now)
    values = {
        'travel_out': (task.departed_at, task.arrived_at),
        'wait': (task.arrived_at, task.actual_start),
        'work': (task.actual_start, task.field_ended_at),
        'travel_back': (task.field_ended_at, task.returned_at),
        'total': (start, end),
    }
    segments = {}
    for key, (seg_start, seg_end) in values.items():
        seconds = _phase_segment_seconds(seg_start, seg_end)
        segments[f'{key}_seconds'] = seconds
        segments[f'{key}_text'] = format_task_duration(seconds) if seconds is not None else ''
    return segments


def format_task_period(start, end):
    """将合同时效/任务期限统一格式化为可展示的日期区间。"""
    start_text = start.isoformat() if start else ''
    end_text = end.isoformat() if end else ''
    if start_text and end_text:
        return f'{start_text} 至 {end_text}'
    if start_text:
        return f'{start_text} 起'
    if end_text:
        return f'{end_text} 止'
    return ''


_EMPTY_SEGMENTS = {
    'travel_out_seconds': None, 'travel_out_text': '',
    'wait_seconds': None, 'wait_text': '',
    'work_seconds': None, 'work_text': '',
    'travel_back_seconds': None, 'travel_back_text': '',
    'total_seconds': None, 'total_text': '',
}


def task_timing_payload(task, now=None):
    """序列化合同时效、任务期限、实施时效与阶段打点的统一契约。"""
    if not task:
        return {
            'contract_period_text': '', 'task_deadline_text': '',
            'actual_start': '', 'actual_end': '',
            'actual_duration_hours': None, 'actual_duration_text': '',
            'actual_effort': None,
            'departed_at': '', 'arrived_at': '',
            'field_ended_at': '', 'returned_at': '',
            'segments': dict(_EMPTY_SEGMENTS),
            'missing_phases': [],
        }
    seconds = task_actual_duration_seconds(task, now=now)
    personal = bool(getattr(task, 'execution_segments', []))
    summary = None
    if personal:
        from services.execution_service import execution_summary
        summary = execution_summary(task, now - timedelta(hours=8) if now else None)
    return {
        'timing_source': 'personal' if personal else 'legacy',
        'timing_quality': summary['quality'] if summary else 'legacy',
        'implementation_ended_at': _format_phase(summary['ended_at'] + timedelta(hours=8)) if summary and summary['ended_at'] else _format_phase(task.field_ended_at),
        'first_submitted_at': _format_phase(task.actual_end),
        'contract_period_text': format_task_period(
            task.planned_start, task.planned_end),
        'task_deadline_text': format_task_period(
            task.scheduled_start, task.scheduled_end),
        'actual_start': _format_phase(task.actual_start),
        'actual_end': _format_phase(task.actual_end),
        'departed_at': _format_phase(task.departed_at),
        'arrived_at': _format_phase(task.arrived_at),
        'field_ended_at': _format_phase(task.field_ended_at),
        'returned_at': _format_phase(task.returned_at),
        'actual_duration_hours': (
            round(seconds / 3600, 2) if seconds is not None else None
        ),
        'actual_duration_text': format_task_duration(seconds),
        'actual_effort': task_field_effort(task, now=now),
        'segments': _timing_segments(task, now=now),
        'missing_phases': [] if personal else [
            label for key, label in PHASE_FIELDS
            if not getattr(task, key, None)
        ],
    }


def validate_task_schedule_period(task, status=None):
    """分别校验合同时效与任务期限。

    ``planned_*`` 是合同时效；``scheduled_*`` 是主管下达的任务期限。
    「已安排」必须已明确负责人和完整任务期限，但不会启动实施计时。
    返回错误文案或 None。
    """
    target_status = status or task.status
    if task.planned_start and task.planned_end and task.planned_start > task.planned_end:
        return '合同时效开始日期不能晚于结束日期'
    if (task.scheduled_start and task.scheduled_end
            and task.scheduled_start > task.scheduled_end):
        return '任务期限开始日期不能晚于结束日期'
    if target_status == TASK_SCHEDULED and (
            not task.scheduled_start or not task.scheduled_end):
        return '变更为「已安排」前必须填写完整的任务期限'
    if target_status == TASK_SCHEDULED and not task.assigned_to_user_id:
        return '变更为「已安排」前必须选择负责人'
    return None


STATUS_FROM_EXCEL = {
    '未开始': TASK_PENDING, TASK_PENDING: TASK_PENDING,
    TASK_SCHEDULED: TASK_SCHEDULED,
    '进行中': TASK_RUNNING, TASK_RUNNING: TASK_RUNNING, TASK_RETURNED: TASK_RETURNED,
    TASK_DONE: TASK_DONE, '完成': TASK_DONE,
    TASK_CANCELLED: TASK_CANCELLED, '取消': TASK_CANCELLED,
}
PRIORITY_VALUES = {'低', '中', '高', '紧急'}
ALLOWED_EXCEL_EXT = {'.xlsx', '.xls'}

_CUSTOMER_SUFFIX_RE = re.compile(r'\s*[\d]{4}年.*$')


def extract_customer_name(title):
    """从任务标题里提取客户名（去掉 yyyy年... 后缀）"""
    if not title:
        return ''
    return _CUSTOMER_SUFFIX_RE.sub('', str(title).strip()).strip()


def parse_excel_date(v):
    """Excel cell value -> date | None"""
    if v is None or v == '':
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()
    if not s:
        return None
    for fmt in ('%Y-%m-%d', '%Y/%m/%d', '%Y.%m.%d', '%Y年%m月%d日'):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def parse_excel_datetime(v):
    """Excel cell value -> datetime | None"""
    if v is None or v == '':
        return None
    if isinstance(v, datetime):
        return v
    if isinstance(v, date):
        return datetime.combine(v, datetime.min.time())
    d = parse_excel_date(v)
    return datetime.combine(d, datetime.min.time()) if d else None


def _parse_effort(v):
    """预估工作量 cell -> float(人天) | None"""
    if v is None or v == '':
        return None
    if isinstance(v, (int, float)):
        return float(v) if v >= 0 else None
    s = str(v).strip()
    if not s:
        return None
    s = re.sub(r'(人天|天|日|days?|d)\s*$', '', s, flags=re.IGNORECASE).strip()
    try:
        return float(s) if float(s) >= 0 else None
    except ValueError:
        return None


def import_task_excel(file_storage, user):
    """批量导入"成员分工安排表"（upsert by (title, customer_id)）

    Args:
        file_storage: Flask request.files 文件对象
        user: 操作人（current_user）
    Returns:
        {created, updated, skipped, skip_reasons, new_customer_names}
    Raises:
        ValueError: 文件/表头/数据校验失败
    """
    from utils.upload import (validate_upload, save_temp_upload,
                              open_excel, cleanup_temp_file)

    ok_flag, err, _ = validate_upload(file_storage, ALLOWED_EXCEL_EXT, max_size_mb=5)
    if not ok_flag:
        raise ValueError(err)

    tmp = save_temp_upload(file_storage, suffix='.xlsx')
    try:
        wb, ws, err = open_excel(tmp, app=current_app)
        if err:
            raise ValueError(err[0] if isinstance(err, (list, tuple)) else str(err))

        header = [c.value for c in ws[1]]
        col = {}
        for i, h in enumerate(header):
            if h:
                col[str(h).strip()] = i

        required = ['任务描述', '负责人']
        miss = [h for h in required if h not in col]
        if miss:
            raise ValueError('Excel 缺少必需列：' + '、'.join(miss))

        created = 0
        updated = 0
        skipped = 0
        skip_reasons = []
        new_customer_names = []

        user_by_name = {}
        for u in User.query.filter(User.is_active == True).all():  # noqa: E712
            key = (u.realname or '').strip() or u.username
            if key:
                user_by_name[key] = u

        for r in range(2, ws.max_row + 1):
            def cell(name):
                idx = col.get(name)
                if idx is None:
                    return None
                return ws.cell(r, idx + 1).value

            def cell_any(*names):
                for name in names:
                    value = cell(name)
                    if value not in (None, ''):
                        return value
                return None

            title = str(cell('任务描述') or '').strip()
            if not title:
                continue

            owner_name = str(cell('负责人') or '').strip()
            if not owner_name:
                skipped += 1
                skip_reasons.append(f'第{r}行：负责人为空')
                continue
            assignee = user_by_name.get(owner_name)
            if not assignee:
                skipped += 1
                skip_reasons.append(f'第{r}行：找不到负责人 "{owner_name}"')
                continue

            customer_name = str(cell('客户名称') or '').strip() or extract_customer_name(title)
            if not customer_name:
                skipped += 1
                skip_reasons.append(f'第{r}行：无法从「客户名称」列或标题中识别客户')
                continue
            customer = Customer.query.filter_by(name=customer_name).first()
            if not customer:
                customer = Customer(name=customer_name)
                db.session.add(customer)
                db.session.flush()
                new_customer_names.append(customer_name)

            raw_status = str(cell('完成状态') or '').strip()
            status = STATUS_FROM_EXCEL.get(raw_status, TASK_PENDING)
            raw_priority = str(cell('优先级') or '').strip()
            priority = raw_priority if raw_priority in PRIORITY_VALUES else '中'

            planned_start = parse_excel_date(cell_any(
                '合同时效开始日期', '要求开始日期', '合同要求开始日期',
                '计划开始日期', '开始日期'))
            planned_end = parse_excel_date(cell_any(
                '合同时效结束日期', '要求截止日期', '合同要求截止日期',
                '计划完成日期', '完成日期'))
            scheduled_start = parse_excel_date(cell_any(
                '任务期限开始日期', '安排开始日期', '排期开始日期'))
            scheduled_end = parse_excel_date(cell_any(
                '任务期限结束日期', '安排结束日期', '排期结束日期'))
            actual_start = parse_excel_datetime(cell_any(
                '实施开始时间', '实际开始时间', '开始时间'))
            actual_end = parse_excel_datetime(cell_any(
                '实施结束时间', '实际完成时间', '完成时间'))
            effort = _parse_effort(cell_any('预估人天', '预估工作量'))
            actual_effort = _parse_effort(cell_any('实际人天', '实际工作量'))
            if planned_start and planned_end and planned_end < planned_start:
                raise ValueError(f'第{r}行：合同时效结束日期不能早于开始日期')
            if scheduled_start and scheduled_end and scheduled_end < scheduled_start:
                raise ValueError(f'第{r}行：任务期限结束日期不能早于开始日期')
            if actual_start and actual_end and actual_end < actual_start:
                raise ValueError(f'第{r}行：实施结束时间不能早于实施开始时间')

            existing = (InspectionTask.query
                        .filter_by(title=title, customer_id=customer.id)
                        .populate_existing().with_for_update().first())
            if existing:
                if (existing.execution_segments or any((existing.actual_start, existing.actual_end,
                        existing.departed_at, existing.arrived_at, existing.field_ended_at, existing.returned_at))):
                    skipped += 1
                    skip_reasons.append(f'第{r}行：已有实施事实，请在任务安排中编辑或据实更正，导入不能覆盖')
                    continue
                effective_scheduled_start = scheduled_start or existing.scheduled_start
                effective_scheduled_end = scheduled_end or existing.scheduled_end
                if status == TASK_SCHEDULED and (
                        not effective_scheduled_start or not effective_scheduled_end):
                    raise ValueError(f'第{r}行：「已安排」任务必须填写完整的任务期限')
                existing.status = status
                existing.priority = priority
                existing.assigned_to_user_id = assignee.id
                existing.planned_start = planned_start or existing.planned_start
                existing.planned_end = planned_end or existing.planned_end
                existing.scheduled_start = scheduled_start or existing.scheduled_start
                existing.scheduled_end = scheduled_end or existing.scheduled_end
                if actual_start:
                    existing.actual_start = actual_start
                if actual_end:
                    existing.actual_end = actual_end
                if effort is not None:
                    existing.estimated_effort = effort
                if existing.actual_start and existing.actual_end:
                    recompute_task_effort(existing)
                elif actual_effort is not None:
                    existing.actual_effort = actual_effort
                existing.dispatched_by = existing.dispatched_by or user.id
                existing.dispatched_at = existing.dispatched_at or datetime.utcnow()
                updated += 1
            else:
                if status == TASK_SCHEDULED and (
                        not scheduled_start or not scheduled_end):
                    raise ValueError(f'第{r}行：「已安排」任务必须填写完整的任务期限')
                task = InspectionTask(
                    title=title,
                    task_type='计划',
                    status=status,
                    priority=priority,
                    customer_id=customer.id,
                    planned_start=planned_start,
                    planned_end=planned_end,
                    scheduled_start=scheduled_start,
                    scheduled_end=scheduled_end,
                    actual_start=actual_start,
                    actual_end=actual_end,
                    estimated_effort=effort,
                    actual_effort=actual_effort,
                    assigned_to_user_id=assignee.id,
                    dispatched_by=user.id,
                    dispatched_at=datetime.utcnow(),
                    source='Excel导入',
                    template_category='巡检',
                    created_by=(user.realname or user.username),
                )
                if task.actual_start and task.actual_end:
                    recompute_task_effort(task)
                db.session.add(task)
                created += 1

        db.session.commit()
        return {
            'created': created, 'updated': updated, 'skipped': skipped,
            'skip_reasons': skip_reasons, 'new_customer_names': new_customer_names,
        }
    finally:
        cleanup_temp_file(tmp)


def check_task_transition(task, new_status, allow_reopen=False,
                          allow_contract_review=False, allow_review_complete=False,
                          allow_review_return=False):
    """任务状态机校验（SSR 看板 / Vue 看板共用）。

    - 合法转换见 utils.constants.TASK_TRANSITIONS；
    - 「已完成」只能由巡检记录审核通过产生，禁止手工跳过审核；
    - allow_reopen=True：已完成/已取消 → 执行中 的纠正性重开（调用端做权限+审计）。
    - allow_review_complete=True：仅供巡检审核通过的受控入口结束任务。
    返回错误文案；None 表示允许。
    """
    if new_status not in TASK_STATUSES:
        return '非法状态：%s' % new_status
    period_error = validate_task_schedule_period(task, new_status)
    if period_error:
        return period_error
    if new_status == task.status:
        return None
    if task.status == TASK_CONTRACT_REVIEW and not allow_contract_review:
        return '合同审批任务只能通过合同例外审核接口流转'
    if new_status == TASK_DONE and not allow_review_complete:
        return '已完成状态只能由巡检记录审核通过后自动生成'
    if new_status == TASK_RETURNED and not allow_review_return:
        return '退回修改状态只能由巡检记录审核退回后自动生成'
    allowed = TASK_TRANSITIONS.get(task.status, set())
    if new_status in allowed:
        if new_status == TASK_DONE and not any(
                r.review_status == REVIEW_APPROVED for r in task.records):
            return '任务必须提交巡检记录并审核通过后才能完成'
        return None
    # 重开：已完成/已取消的任务允许重新置为「执行中」（误标完成/取消的纠正出口）。
    # 该转换不在 TASK_TRANSITIONS 表内，仅 allow_reopen=True 的受控入口可达。
    if allow_reopen and task.status in (TASK_DONE, TASK_CANCELLED) and new_status == TASK_RUNNING:
        return None
    # 无记录任务仍允许取消，但不允许绕过记录审核直接完成。
    if new_status == TASK_CANCELLED and not task.records:
        return None
    return '不允许从「%s」变更为「%s」' % (task.status, new_status)


def apply_task_status(task, new_status, allow_reopen=False,
                      allow_contract_review=False, allow_review_complete=False,
                      now=None, allow_review_return=False, record_start=None):
    """改任务状态 + 状态机校验 + 自动维护 actual_start/actual_end。

    与 blueprints/task_schedule._apply_status 行为一致，供 Vue API 复用；
    校验失败抛 ValueError。各 allow_* 参数语义见 check_task_transition。
    """
    err = check_task_transition(
        task, new_status, allow_reopen=allow_reopen,
        allow_contract_review=allow_contract_review,
        allow_review_complete=allow_review_complete, allow_review_return=allow_review_return)
    if err:
        raise ValueError(err)
    now = now or local_now()
    previous_status = task.status
    if new_status == TASK_RUNNING and previous_status != new_status and record_start is None:
        raise ValueError('请使用任务的本人打卡入口开始执行，不能用状态修改代替真实打卡')
    if new_status != previous_status and new_status in (TASK_PENDING, TASK_SCHEDULED):
        if any((task.actual_start, task.departed_at, task.arrived_at, task.field_ended_at,
                task.returned_at, getattr(task, 'execution_segments', []))):
            raise ValueError('已有实施事实不能回退为未执行；请使用阶段更正或取消收尾')
    if new_status == TASK_RUNNING:
        # 首次执行固定起点；纠正性重开保留原始起点，继续计算完整生命周期。
        if record_start and not task.actual_start:
            task.actual_start = now
        if previous_status in (TASK_DONE, TASK_CANCELLED):
            task.actual_end = None
            task.actual_effort = None
    elif new_status in (TASK_PENDING, TASK_SCHEDULED) and previous_status == TASK_RUNNING:
        # 执行中撤回到执行前阶段表示本轮重置：清空计时边界，
        # 下次再进入「执行中」时以新时间重新起算。
        task.actual_start = None
        task.actual_end = None
        task.actual_effort = None
    task.status = new_status
    if new_status == TASK_REVIEWING and previous_status == TASK_RUNNING and not task.actual_end:
        # 首次提交表示实施完成；退回重传不得把审核/修改等待时间追加进来。
        task.actual_end = now
    if new_status in (TASK_REVIEWING, TASK_RETURNED, TASK_DONE):
        # 历史待审核记录可能没有结束时间，只采用真实提交记录，不以审核时间兜底。
        if not task.actual_end and task.id:
            from models import Inspection, SubmissionVersion
            submitted_at = db.session.query(db.func.min(SubmissionVersion.submitted_at)).join(
                Inspection, Inspection.id == SubmissionVersion.entity_id).filter(
                SubmissionVersion.entity_type == 'inspection',
                Inspection.task_id == task.id).scalar()
            if submitted_at:
                submitted_local = submitted_at + timedelta(hours=8)
                if not task.actual_start or submitted_local >= task.actual_start:
                    task.actual_end = submitted_local
        if task.actual_end:
            recompute_task_effort(task, now=now)
    return task


def review_task_contract_exception(task, approved, reviewer_name, comment=''):
    """审核过期客户任务的合同例外申请。"""
    if task.status != TASK_CONTRACT_REVIEW:
        raise ValueError(f'任务当前状态「{task.status}」不能进行合同例外审核')
    target = (
        TASK_SCHEDULED
        if approved and task.assigned_to_user_id
        and task.scheduled_start and task.scheduled_end
        else TASK_PENDING
    ) if approved else TASK_CANCELLED
    apply_task_status(task, target, allow_contract_review=True)
    task.contract_exception_status = '通过' if approved else '拒绝'
    note = (comment or '').strip()
    if note:
        current = (task.contract_exception_reason or '').rstrip()
        task.contract_exception_reason = f'{current}\n审核意见：{note}' if current else f'审核意见：{note}'
    current_app.logger.info(
        '任务合同例外审核: task_id=%s approved=%s reviewer=%s',
        task.id, approved, reviewer_name)
    return task
