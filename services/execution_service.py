"""Personal facts integrated with the existing task/ticket services and workbench."""
from datetime import datetime, timedelta
from sqlalchemy import or_
from models import db, User, InspectionTask, Ticket, ExecutionSegment, ExecutionPhaseEvent, AuditLog
from services.base import ServiceError, transaction
from services.task_schedule_service import is_task_member, apply_task_status
from utils import constants as C
from utils.customer_scope import can_access_customer, apply_customer_scope
from utils.permission import has_permission
from utils.business_time import format_beijing, interval_person_days
from domain_metadata.execution import EXECUTION_PHASES


def utc_now():
    return datetime.utcnow()


def _column(kind):
    if kind == 'task':
        return ExecutionSegment.task_id
    if kind == 'ticket':
        return ExecutionSegment.ticket_id
    raise ServiceError('实施对象无效', 400)


def ticket_member(ticket, user, candidates=None):
    # Historical names can collide with usernames or other real names. Fail closed.
    name = (ticket.assigned_to or '').strip()
    if not name:
        return False
    matches = ([u for u in candidates if name in (u.username, u.realname)] if candidates is not None
               else User.query.filter(or_(User.username == name, User.realname == name)).all())
    return len(matches) == 1 and matches[0].id == user.id and user.is_active


def authorized_entity(kind, entity_id, user):
    model = InspectionTask if kind == 'task' else Ticket if kind == 'ticket' else None
    if model is None:
        raise ServiceError('实施对象无效', 400)
    entity = model.query.filter_by(id=entity_id).populate_existing().with_for_update().first()
    if not entity:
        raise ServiceError('任务不存在', 404)
    if not has_permission('task:phase:record', user) or not can_access_customer(user, entity.customer_id):
        raise ServiceError('无权记录此任务的个人实施时间', 403)
    if not (is_task_member(entity, user) if kind == 'task' else ticket_member(entity, user) and has_permission('ticket:edit', user)):
        raise ServiceError('仅明确指派的本人或巡检参与人可以打卡；工单同名需先修正指派', 403)
    return entity


def latest_segment(kind, entity_id, user_id):
    return ExecutionSegment.query.filter(_column(kind) == entity_id, ExecutionSegment.user_id == user_id).order_by(ExecutionSegment.visit_no.desc()).first()


def next_personal_phase(segment, mode=C.TASK_WORK_ONSITE):
    mode = segment.work_mode if segment else mode
    phases = EXECUTION_PHASES if mode == C.TASK_WORK_ONSITE else EXECUTION_PHASES[2:4]
    return next((code for code, field, _ in phases if not segment or getattr(segment, field) is None), None)


def can_begin(kind, entity):
    return entity.status in ((C.TASK_SCHEDULED, C.TASK_RUNNING, C.TASK_RETURNED) if kind == 'task' else (C.TICKET_ASSIGNED, C.TICKET_PROCESSING))


def segment_payload(segment, *, kind=None, entity=None, exclusions=None):
    mode = segment.work_mode if segment else getattr(entity, 'work_mode', C.TASK_WORK_ONSITE)
    action = next_personal_phase(segment, mode)
    allowed = entity is None or can_begin(kind, entity)
    if not allowed and action not in ('field_end', 'return'):
        action = None
    cross_day = bool(segment and segment.started_at and segment.ended_at and
                     (segment.started_at + timedelta(hours=8)).date() != (segment.ended_at + timedelta(hours=8)).date())
    if exclusions is None:
        exclusions = ticket_pauses_for([segment.ticket_id]).get(segment.ticket_id, []) if segment and segment.ticket_id and segment.ended_at else []
    return dict(id=segment.id if segment else 0, version=segment.version if segment else 0,
        visit_no=segment.visit_no if segment else 1, work_mode=mode,
        reason=segment.reason if segment else '', next_action=action,
        can_new_visit=bool(segment and next_personal_phase(segment) is None and allowed),
        quality='pending_daily_confirmation' if cross_day else 'recorded' if segment and segment.ended_at else 'open',
        person_days=interval_person_days([(segment.started_at, segment.ended_at)], exclusions) if segment and segment.ended_at and not cross_day else None,
        phases=[dict(code=code, label=label, time=format_beijing(getattr(segment, field)) if segment else '',
                     applicable=mode == C.TASK_WORK_ONSITE or code in ('start', 'field_end')) for code, field, label in EXECUTION_PHASES])


@transaction
def record_personal_phase(kind, entity_id, user, data, ip=''):
    entity = authorized_entity(kind, entity_id, user)
    for key in ('segment_id', 'expected_version'):
        if type(data.get(key)) is not int or data[key] < 0:
            raise ServiceError('执行段及版本必填', 400)
    phase, request_key = data.get('phase'), data.get('request_key')
    if not isinstance(phase, str) or phase not in dict((code, field) for code, field, _ in EXECUTION_PHASES) or not isinstance(request_key, str) or not 8 <= len(request_key) <= 64:
        raise ServiceError('阶段或请求标识无效', 400)
    segment = latest_segment(kind, entity_id, user.id)
    previous_request = (ExecutionPhaseEvent.query.join(ExecutionSegment, ExecutionPhaseEvent.segment_id == ExecutionSegment.id)
        .filter(_column(kind) == entity_id, ExecutionSegment.user_id == user.id,
                ExecutionPhaseEvent.request_key == request_key).first())
    if previous_request:
        if previous_request.phase != phase:
            raise ServiceError('同一请求标识不能用于不同阶段', 409)
        return segment_payload(segment, kind=kind, entity=entity)
    if data['segment_id'] != (segment.id if segment else 0) or data['expected_version'] != (segment.version if segment else 0):
        raise ServiceError('个人阶段已更新，请刷新后操作', 409)
    new_visit = data.get('new_visit', False)
    if type(new_visit) is not bool:
        raise ServiceError('返场参数无效', 400)
    if new_visit and (not segment or next_personal_phase(segment) is not None):
        raise ServiceError('请先完成本次实施及返程', 409)
    if (not segment or new_visit) and not can_begin(kind, entity):
        raise ServiceError('当前任务状态不允许新增实施，待审核材料不能同时返场修改', 409)
    if not segment or new_visit:
        mode = data.get('work_mode', getattr(entity, 'work_mode', C.TASK_WORK_ONSITE))
        reason = data.get('reason', '')
        if not isinstance(mode, str) or mode not in C.TASK_WORK_MODES or not isinstance(reason, str) or len(reason) > 500:
            raise ServiceError('工作方式或说明无效', 400)
        if new_visit and not reason.strip():
            raise ServiceError('请填写返场实施原因', 400)
        visit = segment.visit_no + 1 if segment else 1
        segment = ExecutionSegment(**{kind + '_id': entity_id}, user_id=user.id,
            user_name=user.realname or user.username, visit_no=visit, work_mode=mode, reason=reason.strip(), version=0)
        db.session.add(segment)
    if phase != next_personal_phase(segment):
        raise ServiceError('不能跳过或重复推进个人阶段', 409)
    if not can_begin(kind, entity) and phase not in ('field_end', 'return'):
        raise ServiceError('当前任务状态不允许继续实施', 409)
    now = utc_now()
    if segment.id is None:
        segment.created_at = now
    recorded = [getattr(segment, field) for _, field, _ in EXECUTION_PHASES if getattr(segment, field)]
    if recorded and now < max(recorded):
        raise ServiceError('服务器时间早于已记录阶段，请核对时钟', 409)
    field = next(field for code, field, _ in EXECUTION_PHASES if code == phase)
    setattr(segment, field, now)
    segment.version += 1
    if phase == 'start':
        if kind == 'task' and entity.status == C.TASK_SCHEDULED:
            try:
                apply_task_status(entity, C.TASK_RUNNING, now=now + timedelta(hours=8))
            except ValueError as exc:
                raise ServiceError(str(exc), 400) from exc
        elif kind == 'ticket' and entity.status == C.TICKET_ASSIGNED:
            from services.ticket_service import accept_ticket_in_transaction
            accept_ticket_in_transaction(entity, user.username, now=now)
    db.session.flush()
    db.session.add(ExecutionPhaseEvent(segment_id=segment.id, actor_id=user.id, phase=phase,
        occurred_at=now, request_key=request_key, version=segment.version))
    db.session.add(AuditLog(user_id=user.id, username=user.username, action='execution:phase',
        target_type=kind, target_id=entity_id, detail=f'个人实施 {segment.id}；第 {segment.visit_no} 次；{phase}；版本 {segment.version}', ip=ip))
    return segment_payload(segment, kind=kind, entity=entity)


def require_closed_execution(kind, entity_id):
    """Caller holds the same business row lock as punch; historical objects unaffected."""
    rows = ExecutionSegment.query.filter(_column(kind) == entity_id, ExecutionSegment.ended_at.is_(None)).all()
    if rows:
        raise ServiceError('尚有未结束的个人实施，请先结束实施：' + '、'.join(sorted({row.user_name for row in rows})), 409)


def has_execution_history(kind, entity_ids):
    return ExecutionSegment.query.filter(_column(kind).in_(entity_ids)).first() is not None


def workbench_ticket_query(user):
    _, unfinished = personal_completion_filters('ticket', user.id)
    return apply_customer_scope(Ticket.query, Ticket, user).filter(
        Ticket.assigned_to.in_([name for name in (user.username, user.realname) if name]),
        or_(Ticket.status.in_([C.TICKET_ASSIGNED, C.TICKET_PROCESSING, C.TICKET_SUSPENDED, C.TICKET_SUBMITTED]),
            db.and_(Ticket.status.in_([C.TICKET_CHECKED, C.TICKET_CLOSED]), unfinished)))


def personal_completion_filters(kind, user_id):
    model = InspectionTask if kind == 'task' else Ticket
    latest = (db.session.query(ExecutionSegment.id).filter(_column(kind) == model.id,
        ExecutionSegment.user_id == user_id).order_by(ExecutionSegment.visit_no.desc()).limit(1).correlate(model).scalar_subquery())
    exists = db.session.query(ExecutionSegment.id).filter(_column(kind) == model.id,
        ExecutionSegment.user_id == user_id).correlate(model).exists()
    unfinished = db.session.query(ExecutionSegment.id).filter(ExecutionSegment.id == latest,
        or_(ExecutionSegment.ended_at.is_(None), db.and_(ExecutionSegment.work_mode == C.TASK_WORK_ONSITE,
            ExecutionSegment.returned_at.is_(None)))).correlate(model).exists()
    return exists, unfinished


def personal_segments_for(kind, ids, user_id):
    rows = ExecutionSegment.query.filter(_column(kind).in_(ids), ExecutionSegment.user_id == user_id).order_by(ExecutionSegment.visit_no).all()
    return {getattr(row, kind + '_id'): row for row in rows}


def personal_history(kind, entity_id, user):
    entity = authorized_entity(kind, entity_id, user)
    rows = ExecutionSegment.query.filter(_column(kind) == entity_id, ExecutionSegment.user_id == user.id).order_by(ExecutionSegment.visit_no.desc()).limit(30).all()
    pauses = ticket_pauses_for([entity_id]).get(entity_id, []) if kind == 'ticket' else []
    return [segment_payload(row, kind=kind, entity=entity, exclusions=pauses) for row in rows]


def personal_effort(user, now=None):
    """Current Beijing month, completed same-day facts only; no historical guessing."""
    from utils.customer_scope import visible_customer_ids
    from utils.business_time import effective_intervals
    now = now or utc_now()
    local = now + timedelta(hours=8)
    lower = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0) - timedelta(hours=8)
    query = (ExecutionSegment.query.outerjoin(InspectionTask, InspectionTask.id == ExecutionSegment.task_id)
        .outerjoin(Ticket, Ticket.id == ExecutionSegment.ticket_id)
        .filter(ExecutionSegment.user_id == user.id, ExecutionSegment.created_at <= now,
                or_(ExecutionSegment.ended_at.is_(None), ExecutionSegment.ended_at >= lower)))
    customer_ids = visible_customer_ids(user)
    if customer_ids is not None:
        query = query.filter(or_(InspectionTask.customer_id.in_(customer_ids), Ticket.customer_id.in_(customer_ids)))
    rows = query.all()
    ticket_ids = {r.ticket_id for r in rows if r.ticket_id}
    pauses = ticket_pauses_for(ticket_ids, now)
    groups, open_count, pending_count, complete_count = {}, 0, 0, 0
    for row in rows:
        if not row.ended_at or not row.started_at:
            open_count += 1
            continue
        if (row.started_at + timedelta(hours=8)).date() != (row.ended_at + timedelta(hours=8)).date():
            pending_count += 1
            continue
        a, b = max(row.started_at, lower), min(row.ended_at, now)
        if b < a:
            continue
        complete_count += 1
        groups.setdefault(('task', row.task_id) if row.task_id else ('ticket', row.ticket_id), []).append((a, b))
    combined, task_days, task_seconds = [], 0, 0
    for (kind, entity_id), intervals in groups.items():
        valid = effective_intervals(intervals, pauses.get(entity_id, []) if kind == 'ticket' else [])
        task_days += interval_person_days(valid) or 0
        task_seconds += sum((b - a).total_seconds() for a, b in valid)
        combined.extend(valid)
    union = effective_intervals(combined)
    personal_seconds = sum((b - a).total_seconds() for a, b in union)
    return dict(period=local.strftime('%Y-%m'), person_days=(interval_person_days(union) or 0) if complete_count else None,
        task_person_days=task_days if complete_count else None,
        effective_seconds=int(personal_seconds) if complete_count else None,
        overlap_seconds=int(task_seconds - personal_seconds), completed_segments=complete_count,
        open_segments=open_count, pending_segments=pending_count,
        rule='natural_half_day_segments_v3', scope='completed_same_day_personal')


def ticket_pauses_for(ticket_ids, now=None):
    from models import TicketSuspend
    result = {}
    if not ticket_ids:
        return result
    now = now or utc_now()
    for pause in TicketSuspend.query.filter(TicketSuspend.ticket_id.in_(ticket_ids)).all():
        if pause.started_at:
            result.setdefault(pause.ticket_id, []).append((pause.started_at, pause.ended_at or now))
    return result
