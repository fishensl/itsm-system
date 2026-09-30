"""Shared, object-scoped field actions for the workbench and task timeline."""
from flask import current_app
from models import db, InspectionTask, AuditLog, TaskPhaseEvent
from utils import constants as C
from utils.permission import has_permission, apply_scope_filter, is_supervisor
from utils.customer_scope import can_access_customer
from services.base import transaction, ServiceError
from services.task_schedule_service import (
    PHASE_CODES, task_timing_payload, local_now, apply_task_status,
    recompute_task_effort, task_member_query,
)


def assigned_query(user):
    return task_member_query(user)


def can_record(task, user):
    return (has_permission('task:phase:record', user)
            and task.assigned_to_user_id == user.id
            and assigned_query(user).filter(InspectionTask.id == task.id).first() is not None)


def authorized_task(task_id, user):
    task = InspectionTask.query.filter_by(id=task_id).with_for_update().first()
    if not task:
        raise ServiceError('任务不存在', 404)
    if not can_access_customer(user, task.customer_id):
        raise ServiceError('无权操作此任务', 403)
    scoped = apply_scope_filter(InspectionTask.query, InspectionTask, user)
    manager = (has_permission('task:schedule', user)
               and (user.is_admin or is_supervisor(user))
               and scoped.filter_by(id=task_id).first() is not None)
    if not manager and not can_record(task, user):
        raise ServiceError('无权操作此任务', 403)
    return task, manager


def next_phase(task):
    if task.status == C.TASK_CANCELLED:
        if task.actual_start and not task.field_ended_at and not task.actual_end and not task.returned_at:
            return 'field_end'
        return 'return' if (task.departed_at or task.arrived_at) and not task.returned_at else None
    if task.status in (C.TASK_CONTRACT_REVIEW, C.TASK_PENDING):
        return None
    if task.returned_at:
        return None
    if task.work_mode in (C.TASK_WORK_REMOTE, C.TASK_WORK_RESIDENT):
        if task.field_ended_at or task.actual_end:
            return None
        return 'field_end' if task.actual_start else 'start'
    if task.field_ended_at:
        return 'return' if task.departed_at or task.arrived_at else None
    if task.actual_end:
        return 'return' if task.departed_at or task.arrived_at else None
    if task.actual_start:
        return 'field_end'
    if task.arrived_at:
        return 'start'
    if task.departed_at:
        return 'arrive'
    return 'depart' if task.status == C.TASK_SCHEDULED else None


def field_payload(task, user=None):
    def date(value):
        return value.isoformat() if value else ''
    timing = task_timing_payload(task)
    travel_na = task.work_mode in (C.TASK_WORK_REMOTE, C.TASK_WORK_RESIDENT)
    if travel_na:
        timing['missing_phases'] = [p for p in timing['missing_phases'] if p not in ('出发', '到达现场', '返程结束')]
    return dict(id=task.id, title=task.title, status=task.status,
                work_mode=task.work_mode, work_mode_reason=task.work_mode_reason,
                phase_version=task.phase_version,
                not_applicable_phases=['depart', 'arrive', 'return'] if travel_na else [],
                assignee_id=task.assigned_to_user_id,
                priority=task.priority or '', task_type=task.task_type or '',
                customer_id=task.customer_id,
                assignee_name=(task.assignee_rel.realname or task.assignee_rel.username) if task.assignee_rel else '',
                planned_start=date(task.planned_start), planned_end=date(task.planned_end),
                scheduled_start=date(task.scheduled_start), scheduled_end=date(task.scheduled_end),
                visit_at=date(task.visit_at), estimated_effort=task.estimated_effort,
                source=task.source or '', remark=task.remark or '',
                contract_exception_status=task.contract_exception_status or '',
                contract_exception_reason=task.contract_exception_reason or '',
                contract_exception_by=task.contract_exception_by or '',
                contract_exception_at=date(task.contract_exception_at),
                customer_name=task.customer_rel.name if task.customer_rel else '',
                next_action=next_phase(task) if user is None or task.assigned_to_user_id == user.id or user.is_admin else None, **timing)


@transaction
def record_phase(task_id, user, phase, *, value=None, correction=False, clear=False, ip='', expected_version=None, reason=''):
    task, manager = authorized_task(task_id, user)
    if correction and not manager:
        raise ServiceError('补录或修改阶段需要任务管理权限', 403)
    if phase not in dict(PHASE_CODES, start='actual_start'):
        raise ServiceError('阶段无效', 400)
    from services.execution_service import execution_source
    source = execution_source('task', task)
    if source == 'personal':
        raise ServiceError('请刷新后使用统一的本人打卡入口；个人执行段不能再写入任务级阶段', 409)
    if not correction and task.assigned_to_user_id != user.id:
        raise ServiceError('历史任务级记录仅负责人可以续打，管理员请使用注明原因的更正', 403)
    old_status = task.status
    if task.status == C.TASK_CANCELLED and not reason.strip():
        raise ServiceError('已取消任务的异常收尾必须填写原因', 400)
    fields = dict(PHASE_CODES, start='actual_start')
    if phase not in fields:
        raise ServiceError('阶段无效', 400)
    column = fields[phase]
    old = getattr(task, column)
    if correction:
        if not manager:
            raise ServiceError('补录或修改阶段需要任务管理权限', 403)
        if not reason.strip():
            raise ServiceError('请填写补录或修订原因', 400)
        if (task.actual_end or task.status in (C.TASK_REVIEWING, C.TASK_RETURNED, C.TASK_DONE)) and phase in ('start', 'field_end'):
            raise ServiceError('已提交的实施起止已冻结；本入口不能修改历史核定边界', 409)
    elif old:
        # Retry of a completed action must never advance to the next stage.
        return field_payload(task)
    elif phase != next_phase(task):
        raise ServiceError('任务阶段已变化，请刷新后操作', 409)
    if expected_version is not None and expected_version != task.phase_version:
        raise ServiceError('记录已被另一端更新，请刷新后操作', 409)
    if task.work_mode != C.TASK_WORK_ONSITE and phase in ('depart', 'arrive', 'return'):
        raise ServiceError('当前工作方式不记录路程阶段', 400)
    now = local_now()
    target = None if clear else (value or now)
    if target and target > now:
        raise ServiceError('阶段时间不能晚于当前时间', 400)
    if phase == 'start' and not correction:
        try:
            apply_task_status(task, C.TASK_RUNNING, now=target, record_start=True)
        except ValueError as exc:
            raise ServiceError(str(exc), 400) from exc
    else:
        setattr(task, column, target)
        if correction and phase == 'start':
            task._execution_time_corrected = True
    if phase == 'depart' and task.status == C.TASK_SCHEDULED:
        apply_task_status(task, C.TASK_RUNNING, now=now, record_start=False)
    times = [task.departed_at, task.arrived_at, task.actual_start,
             task.field_ended_at, task.returned_at]
    present = [t for t in times if t is not None]
    if present != sorted(present):
        raise ServiceError('阶段时间顺序不正确', 400)
    recompute_task_effort(task)
    task.phase_version += 1
    previous = (TaskPhaseEvent.query.filter_by(task_id=task.id, phase=phase)
                .order_by(TaskPhaseEvent.id.desc()).first())
    db.session.add(TaskPhaseEvent(
        task_id=task.id, phase=phase, phase_version=task.phase_version,
        occurred_at=getattr(task, column), previous_at=old, recorded_at=now,
        actor_id=user.id, actor_name=user.realname or user.username,
        source='correction' if correction else 'clock', reason=reason[:500],
        supersedes_id=previous.id if previous else None))
    labels = dict(depart='出发', arrive='到达现场', start='开始实施', field_end='现场结束', **{'return': '返程结束'})
    def display(t):
        return t.strftime('%Y-%m-%d %H:%M') if t else '空'
    detail = f'{labels[phase]}: {display(old)} → {display(getattr(task, column))}'
    if reason:
        detail += '；说明：' + reason[:300]
    db.session.add(AuditLog(user_id=user.id, username=user.username,
                           action='task:phase', target_type='inspection_task',
                           target_id=task.id, detail=detail, ip=ip))
    current_app.logger.info('任务阶段 %s task=%s user=%s', phase, task.id, user.id)
    result = field_payload(task)
    if task.status != old_status:
        result['_status_changed_from'] = old_status
    return result


def phase_history(task_id, user, page=1):
    authorized_task(task_id, user)
    query = TaskPhaseEvent.query.filter_by(task_id=task_id)
    def stamp(value):
        return value.isoformat(timespec='seconds') if value else None
    rows = query.order_by(TaskPhaseEvent.id.desc()).offset((page - 1) * 30).limit(30).all()
    return {'total': query.count(), 'page': page, 'items': [dict(
        id=row.id, phase=row.phase, phase_version=row.phase_version,
        occurred_at=stamp(row.occurred_at), previous_at=stamp(row.previous_at),
        recorded_at=stamp(row.recorded_at), actor_name=row.actor_name,
        source=row.source, reason=row.reason, supersedes_id=row.supersedes_id,
    ) for row in rows]}


@transaction
def change_work_mode(task_id, user, mode, reason, expected_version, ip=''):
    task, _ = authorized_task(task_id, user)
    if task.execution_segments:
        raise ServiceError('已有个人执行段，工作方式在每次实施开始前选择', 409)
    if mode not in C.TASK_WORK_MODES:
        raise ServiceError('工作方式无效', 400)
    if expected_version != task.phase_version:
        raise ServiceError('记录已被另一端更新，请刷新后操作', 409)
    if task.status not in (C.TASK_SCHEDULED, C.TASK_RUNNING):
        raise ServiceError('仅实施前或实施中的任务可设置工作方式', 400)
    if any((task.departed_at, task.arrived_at, task.field_ended_at, task.returned_at, task.actual_end)):
        raise ServiceError('已有路程或结束记录，不能更改工作方式', 400)
    reason = reason.strip()
    if not reason or len(reason) > 500:
        raise ServiceError('请填写500字以内的工作方式说明', 400)
    old = task.work_mode
    task.work_mode, task.work_mode_reason = mode, reason
    task.phase_version += 1
    db.session.add(AuditLog(user_id=user.id, username=user.username, action='task:work-mode',
                           target_type='inspection_task', target_id=task.id,
                           detail=f'{old} → {mode}；{reason}'[:500], ip=ip))
    return field_payload(task)
