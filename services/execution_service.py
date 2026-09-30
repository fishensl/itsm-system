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
from domain_metadata.execution import EXECUTION_PHASES, EXECUTION_ACTIONS, EXECUTION_STAGES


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
    if segment and segment.returned_at:
        return None
    mode = segment.work_mode if segment else mode
    if segment and segment.ended_at:
        return 'return' if mode == C.TASK_WORK_ONSITE else None
    if segment and segment.started_at:
        return 'field_end'
    if segment and segment.arrived_at:
        return 'start'
    phases = EXECUTION_PHASES if mode == C.TASK_WORK_ONSITE else EXECUTION_PHASES[2:4]
    return next((code for code, field, _ in phases if not segment or getattr(segment, field) is None), None)


def can_begin(kind, entity):
    if kind == 'task' and not entity.assigned_to_user_id:
        return False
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
    if entity is not None and kind == 'task' and entity.status == C.TASK_CANCELLED:
        action = ('field_end' if segment and segment.started_at and not segment.ended_at
                  else 'return' if segment and segment.departed_at and not segment.returned_at else None)
    return dict(source='personal', id=segment.id if segment else 0, version=segment.version if segment else 0,
        visit_no=segment.visit_no if segment else 1, work_mode=mode,
        reason=segment.reason if segment else '', next_action=action,
        can_new_visit=bool(segment and next_personal_phase(segment) is None and allowed),
        quality='pending_daily_confirmation' if cross_day else 'recorded' if segment and segment.ended_at else 'open',
        person_days=interval_person_days([(segment.started_at, segment.ended_at)], exclusions) if segment and segment.started_at and segment.ended_at and not cross_day else None,
        phases=[dict(code=code, label=label, time=format_beijing(getattr(segment, field)) if segment else '',
                     applicable=mode == C.TASK_WORK_ONSITE or code in ('start', 'field_end')) for code, field, label in EXECUTION_PHASES])


def execution_source(kind, entity):
    if kind != 'task' or entity.execution_segments:
        return 'personal'
    if any((entity.actual_start, entity.actual_end, entity.departed_at, entity.arrived_at,
            entity.field_ended_at, entity.returned_at)):
        return 'legacy'
    return 'attention' if entity.status == C.TASK_RUNNING else 'personal'


def execution_payload(kind, entity, user, *, member=None, exclusions=None):
    """One action contract for both pages; legacy facts never become personal hours."""
    source = execution_source(kind, entity)
    if member is None:
        member = is_task_member(entity, user) if kind == 'task' else ticket_member(entity, user)
    permitted = (bool(user.is_active) and member and can_access_customer(user, entity.customer_id)
                 and has_permission('task:phase:record', user)
                 and (kind == 'task' or has_permission('ticket:edit', user)))
    if source == 'personal':
        segment = max((s for s in entity.execution_segments if s.user_id == user.id),
                      key=lambda s: s.visit_no, default=None)
        result = segment_payload(segment, kind=kind, entity=entity, exclusions=exclusions)
    else:
        from services.task_field_service import next_phase
        from services.task_schedule_service import _format_phase
        fields = dict(depart='departed_at', arrive='arrived_at', start='actual_start',
                      field_end='field_ended_at', **{'return': 'returned_at'})
        result = dict(source=source, id=0, version=entity.phase_version, visit_no=1,
            work_mode=entity.work_mode, reason='', next_action=next_phase(entity) if source == 'legacy' else None,
            can_new_visit=bool(source == 'legacy' and (entity.returned_at or entity.actual_end or entity.field_ended_at)
                               and next_phase(entity) is None and can_begin(kind, entity)),
            quality='legacy', person_days=None,
            phases=[dict(code=code, label=label, time=_format_phase(getattr(entity, fields[code])),
                applicable=entity.work_mode == C.TASK_WORK_ONSITE or code in ('start', 'field_end'))
                for code, _, label in EXECUTION_PHASES])
        permitted = permitted and entity.assigned_to_user_id == user.id
        result['unavailable_reason'] = ('阶段待核对，请任务管理员按实际时间补录并说明原因' if source == 'attention'
            else '历史任务级记录，仅负责人可续打；不会计为参与人的个人投入')
    if not permitted:
        result.update(next_action=None, can_new_visit=False)
        result['unavailable_reason'] = '仅明确指派、具有本客户范围及打卡权限的本人可操作'
    cancelled = kind == 'task' and entity.status == C.TASK_CANCELLED
    result['requires_reason'] = cancelled and bool(result['next_action'])
    action = result['next_action']
    result['action_label'] = ('异常收尾 · ' if result['requires_reason'] else '') + EXECUTION_ACTIONS.get(action, '')
    if action == 'field_end' and result['work_mode'] != C.TASK_WORK_ONSITE:
        result['action_label'] = '结束实施'
    result['stage_label'] = EXECUTION_STAGES.get(action, '实施已结束' if result['id'] or source == 'legacy' else '暂无待打卡阶段')
    if source == 'attention':
        result['stage_label'] = '阶段待核对'
    editable = entity.status in ((C.TASK_RUNNING, C.TASK_RETURNED) if kind == 'task'
                                 else (C.TICKET_PROCESSING, C.TICKET_SUSPENDED))
    result['can_upload'] = bool(member and editable and has_permission('inspection:edit' if kind == 'task' else 'ticket:edit', user))
    result['can_submit'] = bool(result['can_upload'] and (kind == 'ticket' or entity.assigned_to_user_id == user.id))
    result['can_manage'] = can_manage_execution(kind, entity, user)
    return result


def can_manage_execution(kind, entity, user):
    from utils.permission import is_supervisor, apply_scope_filter
    model = InspectionTask if kind == 'task' else Ticket
    return bool(user.is_active and (user.is_admin or is_supervisor(user))
        and has_permission('task:schedule' if kind == 'task' else 'ticket:edit', user)
        and can_access_customer(user, entity.customer_id)
        and apply_scope_filter(model.query, model, user).filter_by(id=entity.id).first())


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
    source = execution_source(kind, entity)
    if data.get('source', source) != source:
        raise ServiceError('实施记录来源已更新，请刷新后操作', 409)
    if source != 'personal' and not data.get('new_visit'):
        if source == 'attention':
            raise ServiceError('历史执行中任务缺少阶段依据，请管理员先补录核对', 409)
        if data['expected_version'] + 1 == entity.phase_version:
            from models import TaskPhaseEvent
            previous = TaskPhaseEvent.query.filter_by(task_id=entity_id, phase_version=entity.phase_version).first()
            if previous and previous.phase == phase and previous.source == 'clock':
                return execution_payload(kind, entity, user)
        if data['segment_id'] or data['expected_version'] != entity.phase_version:
            raise ServiceError('历史阶段已更新，请刷新后操作', 409)
        from services.task_field_service import record_phase
        record_phase.__wrapped__(entity_id, user, phase, ip=ip, expected_version=data['expected_version'], reason=data.get('reason', ''))
        return execution_payload(kind, entity, user)
    previous_request = (ExecutionPhaseEvent.query.join(ExecutionSegment, ExecutionPhaseEvent.segment_id == ExecutionSegment.id)
        .filter(_column(kind) == entity_id, ExecutionSegment.user_id == user.id,
                ExecutionPhaseEvent.request_key == request_key).first())
    if previous_request:
        if previous_request.phase != phase:
            raise ServiceError('同一请求标识不能用于不同阶段', 409)
        return execution_payload(kind, entity, user)
    expected = segment.version if segment else entity.phase_version if source == 'legacy' else 0
    if data['segment_id'] != (segment.id if segment else 0) or data['expected_version'] != expected:
        raise ServiceError('个人阶段已更新，请刷新后操作', 409)
    new_visit = data.get('new_visit', False)
    if type(new_visit) is not bool:
        raise ServiceError('返场参数无效', 400)
    legacy_visit = source == 'legacy' and execution_payload(kind, entity, user)['can_new_visit']
    if new_visit and not legacy_visit and (not segment or next_personal_phase(segment) is not None):
        raise ServiceError('请先完成本次实施及返程', 409)
    if (not segment or new_visit) and not can_begin(kind, entity):
        raise ServiceError('当前任务状态不允许新增实施，待审核材料不能同时返场修改', 409)
    if not segment or new_visit:
        baseline = '{}'
        if source == 'legacy':
            from utils.json_fields import dumps_json
            from services.task_schedule_service import task_actual_duration_seconds, task_field_effort
            baseline = dumps_json(dict(seconds=task_actual_duration_seconds(entity),
                person_days=entity.actual_effort if entity.actual_effort is not None else task_field_effort(entity),
                start=entity.actual_start.isoformat() if entity.actual_start else '',
                end=(entity.field_ended_at or entity.actual_end).isoformat() if entity.field_ended_at or entity.actual_end else '',
                rule='legacy_task_frozen', captured_by=user.id))
        mode = data.get('work_mode', getattr(entity, 'work_mode', C.TASK_WORK_ONSITE))
        reason = data.get('reason', '')
        if not isinstance(mode, str) or mode not in C.TASK_WORK_MODES or not isinstance(reason, str) or len(reason) > 500:
            raise ServiceError('工作方式或说明无效', 400)
        if new_visit and not reason.strip():
            raise ServiceError('请填写返场实施原因', 400)
        visit = segment.visit_no + 1 if segment else 1
        segment = ExecutionSegment(**{kind + '_id': entity_id}, user_id=user.id,
            user_name=user.realname or user.username, visit_no=visit, work_mode=mode, reason=reason.strip(), version=0,
            legacy_timing_json=baseline)
        db.session.add(segment)
        entity.execution_segments.append(segment)
    cancelled = kind == 'task' and entity.status == C.TASK_CANCELLED
    if cancelled and (not isinstance(data.get('reason'), str) or not data['reason'].strip() or len(data['reason']) > 500):
        raise ServiceError('取消任务的异常收尾必须说明原因', 400)
    allowed_phase = segment_payload(segment, kind=kind, entity=entity)['next_action']
    if phase != allowed_phase:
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
    if phase in ('depart', 'start'):
        if kind == 'task' and entity.status == C.TASK_SCHEDULED:
            try:
                apply_task_status(entity, C.TASK_RUNNING, now=now + timedelta(hours=8), record_start=False)
            except ValueError as exc:
                raise ServiceError(str(exc), 400) from exc
        elif kind == 'ticket' and entity.status == C.TICKET_ASSIGNED:
            from services.ticket_service import accept_ticket_in_transaction
            accept_ticket_in_transaction(entity, user.username, now=now, start_implementation=False)
    if phase == 'start':
        if kind == 'task' and not entity.actual_start:
            entity.actual_start = now + timedelta(hours=8)
        elif kind == 'ticket' and not entity.started_at:
            from services.ticket_timing_service import record_ticket_event
            entity.started_at = now
            record_ticket_event(entity, 'start', user.username, entity.status, entity.status, occurred_at=now, idempotent=True)
    if kind == 'task':
        entity.actual_effort = execution_summary(entity)['person_days']
    db.session.flush()
    db.session.add(ExecutionPhaseEvent(segment_id=segment.id, actor_id=user.id, phase=phase,
        occurred_at=now, recorded_at=now, request_key=request_key, version=segment.version,
        source='closure' if cancelled else 'clock', reason=data.get('reason', '') if cancelled else ''))
    db.session.add(AuditLog(user_id=user.id, username=user.username, action='execution:phase',
        target_type=kind, target_id=entity_id, detail=f'个人实施 {segment.id}；第 {segment.visit_no} 次；{phase}；版本 {segment.version}', ip=ip))
    return execution_payload(kind, entity, user)


def require_closed_execution(kind, entity_id):
    """Caller holds the same business row lock as punch; historical objects unaffected."""
    rows = ExecutionSegment.query.filter(_column(kind) == entity_id, ExecutionSegment.ended_at.is_(None), ExecutionSegment.returned_at.is_(None)).all()
    if rows:
        raise ServiceError('尚有未结束的个人实施，请先结束实施：' + '、'.join(sorted({row.user_name for row in rows})), 409)


def execution_summary(entity, now=None, exclusions=None, rows=None):
    """Implementation only: union each person's visits, then sum people, never travel/review."""
    from utils.business_time import effective_intervals
    now = now or utc_now()
    rows = entity.execution_segments if rows is None else rows
    groups, pending, active = {}, False, False
    started, ended = [], []
    is_ticket = isinstance(entity, Ticket)
    if exclusions is None:
        exclusions = ticket_pauses_for([entity.id], now).get(entity.id, []) if is_ticket else []
    for row in rows:
        if not row.started_at:
            continue
        started.append(row.started_at)
        end = row.ended_at
        if not end:
            active = True
            active_statuses = (C.TICKET_PROCESSING,) if is_ticket else (C.TASK_RUNNING, C.TASK_RETURNED)
            if entity.status not in active_statuses:
                pending = True
                continue
            end = now
        else:
            ended.append(end)
        if end < row.started_at or (row.started_at + timedelta(hours=8)).date() != (end + timedelta(hours=8)).date():
            pending = True
            continue
        groups.setdefault(row.user_id, []).append((row.started_at, end))
    seconds, days = 0, 0
    for intervals in groups.values():
        valid = effective_intervals(intervals, exclusions)
        seconds += sum((b - a).total_seconds() for a, b in valid)
        days += interval_person_days(valid) or 0
    from utils.json_fields import parse_json
    baselines = [parse_json(row.legacy_timing_json, {}) for row in rows if row.legacy_timing_json and row.legacy_timing_json != '{}']
    baseline_unknown = False
    for baseline in baselines:
        # The frozen task-level baseline uses Beijing time; personal rows use UTC.
        for key, values in (('start', started), ('end', ended)):
            if baseline.get(key):
                values.append(datetime.fromisoformat(baseline[key]) - timedelta(hours=8))
        if baseline.get('seconds') is None or baseline.get('person_days') is None:
            baseline_unknown = True
        else:
            seconds += baseline['seconds']
            days += baseline['person_days']
    known = bool(groups or baselines) and not pending and not baseline_unknown
    return dict(seconds=int(seconds) if known else None,
        person_days=days if known else None,
        started_at=min(started) if started else None,
        ended_at=max(ended) if ended and not active else None,
        active=active, quality='pending_daily_confirmation' if pending or baseline_unknown else 'legacy_plus_personal' if baselines else 'recorded' if started else 'not_started')


def require_reassignment_closed(kind, entity_id, user_id=None):
    if kind == 'task':
        entity = db.session.get(InspectionTask, entity_id)
        if (entity and execution_source(kind, entity) == 'legacy'
                and (user_id is None or user_id == entity.assigned_to_user_id)):
            from services.task_field_service import next_phase
            if next_phase(entity):
                raise ServiceError('历史任务尚有未闭合的实施或返程，请先据实收尾再改派', 409)
    query = ExecutionSegment.query.filter(_column(kind) == entity_id,
        or_(db.and_(ExecutionSegment.ended_at.is_(None), ExecutionSegment.returned_at.is_(None)),
            db.and_(ExecutionSegment.work_mode == C.TASK_WORK_ONSITE, ExecutionSegment.returned_at.is_(None))))
    if user_id is not None:
        query = query.filter(ExecutionSegment.user_id == user_id)
    if query.first():
        raise ServiceError('尚有未闭合的实施或返程，请先完成阶段或由管理员按事实更正再改派', 409)


def has_execution_history(kind, entity_ids):
    return ExecutionSegment.query.filter(_column(kind).in_(entity_ids)).first() is not None


def workbench_ticket_query(user):
    _, unfinished = personal_completion_filters('ticket', user.id)
    return apply_customer_scope(Ticket.query, Ticket, user).filter(
        Ticket.assigned_to.in_([name for name in (user.username, user.realname) if name]),
        or_(Ticket.status.in_([C.TICKET_ASSIGNED, C.TICKET_PROCESSING, C.TICKET_SUSPENDED, C.TICKET_SUBMITTED]),
            db.and_(Ticket.status.in_([C.TICKET_CHECKED, C.TICKET_CLOSED]), unfinished)))


def workbench_tasks(user, page=1, view='current'):
    """Rank/filter the combined scoped set before paginating, including first punch and delivery."""
    from services.task_field_service import assigned_query, field_payload
    from sqlalchemy.orm import joinedload
    _, unfinished = personal_completion_filters('task', user.id)
    has_any = InspectionTask.execution_segments.any()
    legacy_return = db.and_(~has_any, InspectionTask.work_mode == C.TASK_WORK_ONSITE,
        InspectionTask.returned_at.is_(None), or_(InspectionTask.departed_at.isnot(None), InspectionTask.arrived_at.isnot(None)))
    legacy_open = db.and_(~has_any, InspectionTask.actual_start.isnot(None),
        InspectionTask.field_ended_at.is_(None), InspectionTask.actual_end.is_(None), InspectionTask.returned_at.is_(None))
    tasks = assigned_query(user).filter(or_(InspectionTask.status.in_([
        C.TASK_SCHEDULED, C.TASK_RUNNING, C.TASK_REVIEWING, C.TASK_RETURNED]),
        db.and_(InspectionTask.status == C.TASK_DONE, or_(unfinished, legacy_return)),
        db.and_(InspectionTask.status == C.TASK_CANCELLED, or_(unfinished, legacy_return, legacy_open)))).options(
            joinedload(InspectionTask.customer_rel), joinedload(InspectionTask.assignee_rel)).all()
    tickets = workbench_ticket_query(user).options(joinedload(Ticket.customer_rel)).all() if has_permission('ticket:edit', user) else []
    names = {t.assigned_to for t in tickets}
    candidates = User.query.filter(or_(User.username.in_(names), User.realname.in_(names))).all() if names else []
    pauses = ticket_pauses_for([t.id for t in tickets])
    today = (utc_now() + timedelta(hours=8)).date()
    entries, counts = [], dict(active=0, ready=0, materials=0, review=0, attention=0, future=0)
    order = dict(active=0, attention=1, materials=2, ready=3, future=4, review=5)
    for kind, rows in [('task', tasks), ('ticket', tickets)]:
        for entity in rows:
            execution = execution_payload(kind, entity, user,
                member=True if kind == 'task' else ticket_member(entity, user, candidates), exclusions=pauses.get(entity.id, []) if kind == 'ticket' else [])
            plan = entity.scheduled_start if kind == 'task' else (entity.visit_at + timedelta(hours=8)).date() if entity.visit_at else None
            if execution['source'] == 'attention' or execution['requires_reason']:
                group = 'attention'
            elif execution['next_action'] and (execution['id'] or execution['source'] == 'legacy'):
                group = 'active'
            elif execution['next_action']:
                group = 'future' if plan and plan > today else 'ready'
            elif execution['can_upload']:
                group = 'materials'
            else:
                group = 'review'
            counts[group] += 1
            entries.append((order[group], plan or today, -entity.id, kind, entity, execution, group))
    visible = [e for e in entries if view == 'all' or (e[6] == 'future' if view == 'future' else e[6] not in ('future', 'review'))]
    # If all available work is scheduled in the future, still expose first punch immediately.
    if not visible and view == 'current':
        visible = [e for e in entries if e[6] == 'future']
    visible.sort(key=lambda e: e[:4])
    page = min(max(1, page), max(1, (len(visible) + 11) // 12))
    items = []
    for _, _, _, kind, entity, execution, group in visible[(page-1)*12:page*12]:
        row = field_payload(entity, user) if kind == 'task' else dict(id=entity.id, title=entity.title,
            status=entity.status, customer_name=entity.customer_rel.name if entity.customer_rel else entity.customer_name_text,
            scheduled_start=(entity.visit_at + timedelta(hours=8)).strftime('%Y-%m-%d') if entity.visit_at else '', scheduled_end='')
        items.append(dict(row, kind=kind, execution=execution, group=group))
    return dict(entries=items, items=[r for r in items if r['kind'] == 'task'],
        ticket_items=[r for r in items if r['kind'] == 'ticket'], total=len(visible), all_total=len(entries),
        ticket_total=sum(e[3] == 'ticket' for e in visible), page=page, counts=counts,
        personal_effort=personal_effort(user))


def personal_completion_filters(kind, user_id):
    model = InspectionTask if kind == 'task' else Ticket
    latest = (db.session.query(ExecutionSegment.id).filter(_column(kind) == model.id,
        ExecutionSegment.user_id == user_id).order_by(ExecutionSegment.visit_no.desc()).limit(1).correlate(model).scalar_subquery())
    exists = db.session.query(ExecutionSegment.id).filter(_column(kind) == model.id,
        ExecutionSegment.user_id == user_id).correlate(model).exists()
    unfinished = db.session.query(ExecutionSegment.id).filter(ExecutionSegment.id == latest,
        or_(db.and_(ExecutionSegment.ended_at.is_(None), ExecutionSegment.returned_at.is_(None)), db.and_(ExecutionSegment.work_mode == C.TASK_WORK_ONSITE,
            ExecutionSegment.returned_at.is_(None)))).correlate(model).exists()
    return exists, unfinished


def personal_segments_for(kind, ids, user_id):
    rows = ExecutionSegment.query.filter(_column(kind).in_(ids), ExecutionSegment.user_id == user_id).order_by(ExecutionSegment.visit_no).all()
    return {getattr(row, kind + '_id'): row for row in rows}


def personal_history(kind, entity_id, user):
    model = InspectionTask if kind == 'task' else Ticket
    entity = db.session.get(model, entity_id)
    if not entity:
        raise ServiceError('任务不存在', 404)
    manager = can_manage_execution(kind, entity, user)
    if not manager:
        authorized_entity(kind, entity_id, user)
    query = ExecutionSegment.query.filter(_column(kind) == entity_id)
    if not manager:
        query = query.filter_by(user_id=user.id)
    rows = query.order_by(ExecutionSegment.id.desc()).limit(30).all()
    pauses = ticket_pauses_for([entity_id]).get(entity_id, []) if kind == 'ticket' else []
    events = ExecutionPhaseEvent.query.filter(ExecutionPhaseEvent.segment_id.in_([r.id for r in rows])).order_by(ExecutionPhaseEvent.id.desc()).all()
    return [dict(segment_payload(row, kind=kind, entity=entity, exclusions=pauses), user_name=row.user_name,
        can_correct=manager, events=[dict(phase=e.phase, source=e.source, reason=e.reason,
            occurred_at=format_beijing(e.occurred_at), previous_at=format_beijing(e.previous_at),
            recorded_at=format_beijing(e.recorded_at), actor_id=e.actor_id) for e in events if e.segment_id == row.id]) for row in rows]


@transaction
def correct_personal_phase(kind, entity_id, user, data, ip=''):
    model = InspectionTask if kind == 'task' else Ticket
    entity = model.query.filter_by(id=entity_id).populate_existing().with_for_update().first()
    if not entity or not can_manage_execution(kind, entity, user):
        raise ServiceError('阶段更正需要本客户范围内的任务管理权限', 403)
    if type(data.get('segment_id')) is not int or data['segment_id'] <= 0:
        raise ServiceError('实施记录标识无效', 400)
    row = ExecutionSegment.query.filter(_column(kind) == entity_id, ExecutionSegment.id == data.get('segment_id')).first()
    if not row or type(data.get('expected_version')) is not int or row.version != data['expected_version']:
        raise ServiceError('实施记录已更新，请刷新后更正', 409)
    phase, reason = data.get('phase'), data.get('reason')
    field = dict((c, f) for c, f, _ in EXECUTION_PHASES).get(phase) if isinstance(phase, str) else None
    if not field or not isinstance(reason, str) or not reason.strip() or len(reason) > 500:
        raise ServiceError('请选择阶段并填写500字以内的更正原因', 400)
    if phase in ('depart', 'arrive', 'return') and row.work_mode != C.TASK_WORK_ONSITE:
        raise ServiceError('本次实施不适用路程阶段', 400)
    frozen = entity.actual_end if kind == 'task' else entity.completed_at
    if frozen and phase in ('start', 'field_end'):
        raise ServiceError('提交后的实施起止已冻结，不能改写已审核的时间依据', 409)
    try:
        target = datetime.strptime(data.get('value', ''), '%Y-%m-%d %H:%M:%S') - timedelta(hours=8)
    except (ValueError, TypeError):
        raise ServiceError('请提供北京时间，格式为 YYYY-MM-DD HH:mm:ss', 400)
    now = utc_now()
    if target > now:
        raise ServiceError('更正时间不能晚于当前时间', 400)
    old = getattr(row, field)
    setattr(row, field, target)
    times = [getattr(row, f) for _, f, _ in EXECUTION_PHASES if getattr(row, f)]
    if times != sorted(times):
        raise ServiceError('阶段时间顺序不正确', 400)
    row.version += 1
    from uuid import uuid4
    db.session.add(ExecutionPhaseEvent(segment_id=row.id, actor_id=user.id, phase=phase, version=row.version,
        occurred_at=target, recorded_at=now, previous_at=old, source='correction', reason=reason.strip(), request_key=uuid4().hex))
    db.session.add(AuditLog(user_id=user.id, username=user.username, action='execution:correct', target_type=kind,
        target_id=entity_id, detail=f'执行段 {row.id}；{phase}：{old} → {target}；{reason}', ip=ip))
    if kind == 'task':
        summary = execution_summary(entity)
        entity.actual_effort = summary['person_days']
        if summary['started_at']:
            entity._execution_time_corrected = True
            entity.actual_start = summary['started_at'] + timedelta(hours=8)
    return execution_payload(kind, entity, user)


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
        if row.returned_at and not row.started_at:
            continue  # Cancelled trip closed before implementation; no work to confirm.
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
