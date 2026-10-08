# -*- coding: utf-8 -*-
"""任务安排蓝图 — 看板视图 + Excel 批量导入

围绕已有 InspectionTask 模型构建一个面向"分工管理"的看板，提供三种视图：
  ① by-engineer  按工程师分列
  ② by-status    按状态分列
  ③ matrix       工程师 × 状态矩阵

数据来源：Excel(成员分工安排表) 一次性导入 → InspectionTask（source='Excel导入'）。
后续仍可与 /inspection-tasks 老页面并行使用，新页面侧重"主管 / 全员"分工视角。
"""
import re
from datetime import date, datetime, timezone, timedelta

from flask import (Blueprint, request, redirect, url_for,
                   flash, jsonify, current_app)
from flask_login import login_required, current_user
from sqlalchemy import or_

from utils.upload import save_uploaded_file
from models import db, InspectionTask, User
from utils.constants import (
    REVIEW_PENDING,
    TASK_CANCELLED,
    TASK_CONTRACT_REVIEW,
    TASK_DONE,
    TASK_PENDING,
    TASK_SCHEDULED,
    TASK_REVIEWING,
    TASK_RETURNED,
    TASK_RUNNING,
    TASK_STATUS_TAG,
)
from utils.permission import require_permission, has_permission, is_supervisor


task_schedule_bp = Blueprint('task_schedule', __name__, url_prefix='/task-schedule')


# 北京本地时间（naive datetime），用于用户可见的 actual_start/actual_end。
# 用固定 +08:00 偏移避免 zoneinfo/tzdata 跨平台问题。
_BEIJING = timezone(timedelta(hours=8))


def local_now():
    """当前北京本地时间（naive）。"""
    return datetime.now(_BEIJING).replace(tzinfo=None)


# ============================================================
# 常量 / 工具
# ============================================================

STATUS_FROM_EXCEL = {
    '未开始': TASK_PENDING,
    TASK_PENDING: TASK_PENDING,
    TASK_SCHEDULED: TASK_SCHEDULED,
    '进行中': TASK_RUNNING,
    TASK_RUNNING: TASK_RUNNING,
    TASK_RETURNED: TASK_RETURNED,
    TASK_DONE: TASK_DONE,
    '完成': TASK_DONE,
    TASK_CANCELLED: TASK_CANCELLED,
    '取消': TASK_CANCELLED,
}

ALL_STATUSES = [TASK_PENDING, TASK_SCHEDULED, TASK_RUNNING, TASK_REVIEWING, TASK_RETURNED,
                TASK_DONE, TASK_CANCELLED]
ACTIVE_STATUSES = [TASK_PENDING, TASK_SCHEDULED, TASK_RUNNING, TASK_REVIEWING, TASK_RETURNED, TASK_DONE]

# 任务安排页将“待审核”显示为 info，其余状态沿用全局状态语义。
STATUS_COLOR = dict(TASK_STATUS_TAG)
STATUS_COLOR[TASK_REVIEWING] = 'info'

# Element Plus 默认语义色的浅色标签样式，用于 Excel 状态单元格。
_EXCEL_TAG_STYLES = {
    'warning': {'fill': 'FAECD8', 'font_color': 'E6A23C', 'bold': True},
    'primary': {'fill': 'D9ECFF', 'font_color': '409EFF', 'bold': True},
    'info': {'fill': 'E9E9EB', 'font_color': '909399', 'bold': True},
    'success': {'fill': 'E1F3D8', 'font_color': '67C23A', 'bold': True},
    'danger': {'fill': 'FDE2E2', 'font_color': 'F56C6C', 'bold': True},
}
TASK_STATUS_EXCEL_STYLES = {
    status: _EXCEL_TAG_STYLES[tag]
    for status, tag in STATUS_COLOR.items()
}
# Web 看板用青色区分「已安排」与灰色「待审核」；Excel 同步该色值。
TASK_STATUS_EXCEL_STYLES[TASK_SCHEDULED] = {
    'fill': 'D5F5F6', 'font_color': '08979C', 'bold': True,
}

# 从 Excel 任务描述里抠出客户名前缀的正则：
#   水科院共青城2026年二季度巡检   -> 水科院共青城
#   鄱阳湖水文2026年六月巡检       -> 鄱阳湖水文
#   赣江中游水文2026年6月巡检      -> 赣江中游水文
#   外洲大队2026年巡检              -> 外洲大队
#   信江饶河水文（景德镇）2026年二季度巡检 -> 信江饶河水文（景德镇）
_CUSTOMER_SUFFIX_RE = re.compile(r'\s*[\d]{4}年.*$')


def extract_customer_name(title):
    """从任务标题里提取客户名（去掉 yyyy年... 后缀）"""
    if not title:
        return ''
    name = _CUSTOMER_SUFFIX_RE.sub('', str(title).strip())
    return name.strip()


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
    """预估工作量 cell -> float(人天) | None

    接受 1 / 1.5 / "3" / "0.5天" / "3人天" 等写法；非法或空返回 None。
    """
    if v is None or v == '':
        return None
    if isinstance(v, (int, float)):
        return float(v) if v >= 0 else None
    s = str(v).strip()
    if not s:
        return None
    # 去掉"人天/天/日/days/d"等单位后缀（人天优先匹配，避免先吃掉"天"剩"人"）
    s = re.sub(r'(人天|天|日|days?|d)\s*$', '', s, flags=re.IGNORECASE).strip()
    try:
        f = float(s)
    except ValueError:
        return None
    return f if f >= 0 else None


def _fmt_effort(v):
    """float 人天 -> 展示字符串（1.0→'1'，0.5→'0.5'，None→''）。"""
    if v is None:
        return ''
    # %g 去掉多余小数位：1.0→1, 0.5→0.5, 3.5→3.5
    return '%g' % v


def is_overdue(task, today=None):
    """计划截止过了今天且未完成 = 逾期"""
    if not task.planned_end:
        return False
    if task.status in (TASK_DONE, TASK_CANCELLED):
        return False
    today = today or date.today()
    return task.planned_end < today


# ============================================================
# 数据组装（看板）
# ============================================================

def _base_query():
    """看板只看通过本页面创建/导入的"分工"任务。"""
    # 仅取 source 为本系统已知值的 — 保留全部 source 也无妨
    return InspectionTask.query


def _effective_request_args(args):
    """默认期间口径：请求里既没带 `period`，也没手填 `start_from`/`start_to` 时，
    自动落到 `this_quarter`，使看板/列表/导出默认展示本季度。

    返回 (effective_args, effective_period)：
      - effective_args：传给 _apply_filters 的 args（包装了 period 覆盖）；
      - effective_period：回填筛选条 f_period 用于"本季"按钮高亮。
    用户点了期间按钮或手填了日期则尊重原值。
    """
    # ``period=`` 是前端“全部时间”的显式选择，不能再次回退成“本季度”。
    # 只有请求中完全没有 period 且也没有手填日期时，才应用默认季度。
    has_explicit_period = 'period' in args
    has_explicit_date = bool(args.get('start_from', '')) or bool(args.get('start_to', ''))
    if not has_explicit_period and not has_explicit_date:
        effective_period = 'this_quarter'
        from werkzeug.datastructures import MultiDict
        # 复制成可变 MultiDict 再注入 period，避免改动原始 request.args
        merged = MultiDict(args.to_dict(flat=True))
        merged.setlist('period', [effective_period])
        return merged, effective_period
    return args, args.get('period', '')


def _period_today():
    """与浏览器季度快捷选项一致，使用北京时间确定当前年份/季度。"""
    from datetime import datetime
    from utils.business_time import BEIJING
    return datetime.now(BEIJING).date()


def _apply_filters(query, args):
    """筛选条参数 → SQL filter"""
    import calendar
    engineer_id = args.get('engineer_id', type=int)
    status = args.get('status', '')
    customer_id = args.get('customer_id', type=int)
    # V17: 期间快捷（当月/当季/当年）— 优先级低于手填日期
    period = args.get('period', '')
    start_from_raw = args.get('start_from', '')
    start_to_raw = args.get('start_to', '')
    if period and not start_from_raw and not start_to_raw:
        today = _period_today()
        if period == 'this_month':
            start_from_raw = today.replace(day=1).isoformat()
            last = calendar.monthrange(today.year, today.month)[1]
            start_to_raw = today.replace(day=last).isoformat()
        elif period in ('this_quarter', 'quarter_1', 'quarter_2', 'quarter_3', 'quarter_4'):
            qm = (today.month - 1) // 3 if period == 'this_quarter' else int(period[-1]) - 1
            sm, em = qm * 3 + 1, qm * 3 + 3
            start_from_raw = date(today.year, sm, 1).isoformat()
            start_to_raw = date(today.year, em,
                                calendar.monthrange(today.year, em)[1]).isoformat()
        elif period == 'this_year':
            start_from_raw = date(today.year, 1, 1).isoformat()
            start_to_raw = date(today.year, 12, 31).isoformat()
    start_from = parse_excel_date(start_from_raw)
    start_to = parse_excel_date(start_to_raw)
    q = args.get('q', '').strip()
    overdue = args.get('overdue', '')

    if engineer_id:
        query = query.filter(InspectionTask.assigned_to_user_id == engineer_id)
    if status:
        query = query.filter(InspectionTask.status == status)
    if customer_id:
        query = query.filter(InspectionTask.customer_id == customer_id)
    if start_from:
        query = query.filter(InspectionTask.planned_start >= start_from)
    if start_to:
        query = query.filter(InspectionTask.planned_start <= start_to)
    if q:
        query = query.filter(InspectionTask.title.contains(q))
    if overdue:
        today = date.today()
        query = query.filter(
            InspectionTask.planned_end < today,
            ~InspectionTask.status.in_((TASK_DONE, TASK_CANCELLED)),
        )
    # V17: 主管隐式只看本部门任务（有 task:dispatch 跨部门派发权限的不受限）
    if (is_supervisor(current_user)
            and not has_permission('task:dispatch')
            and current_user.department_id):
        dept_user_ids = [u.id for u in
                         User.query.filter_by(department_id=current_user.department_id).all()]
        if dept_user_ids:
            query = query.filter(or_(
                InspectionTask.assigned_to_user_id.in_(dept_user_ids),
                InspectionTask.assigned_to_user_id.is_(None),
                InspectionTask.dispatched_by == current_user.id,
            ))
    return query


def _engineers_with_tasks():
    """列出可作为任务负责人的用户 — 限"巡检人员"名册内的活跃用户。

    任务安排的看板列 / 筛选下拉 / 指派下拉 / 矩阵行均以此为唯一数据源，
    避免 admin 等非巡检人员混入负责人候选。要新增候选人先到
    /inspectors 把用户勾选为巡检人员。
    """
    from models import Inspector
    inspector_uids = [uid for (uid,) in db.session.query(Inspector.user_id)
                      .filter(Inspector.is_active == True).all()]  # noqa: E712
    if not inspector_uids:
        return []
    assigned_ids = {tid for (tid,) in db.session.query(InspectionTask.assigned_to_user_id)
                    .filter(InspectionTask.assigned_to_user_id.isnot(None)).distinct().all()}
    users = (User.query
             .filter(User.id.in_(inspector_uids),
                     User.is_active == True)
             .order_by(User.id).all())  # noqa: E712
    # 优先把"被分配过任务"的排到前面，便于看板列稳定
    ordered = sorted(users, key=lambda u: (0 if u.id in assigned_ids else 1, u.id))
    return ordered


def _kpi_counts(tasks):
    """根据已筛选的任务列表算 KPI（前端拿来直接展示）"""
    today = date.today()
    total = len(tasks)
    todo = sum(1 for t in tasks if t.status == TASK_PENDING)
    scheduled = sum(1 for t in tasks if t.status == TASK_SCHEDULED)
    doing = sum(1 for t in tasks if t.status == TASK_RUNNING)
    done = sum(1 for t in tasks if t.status == TASK_DONE)
    overdue = sum(1 for t in tasks if is_overdue(t, today))
    # 预估工作量合计（人天）— 未设置的当 0，便于"任务量"口径更准确
    effort_total = sum(t.estimated_effort or 0 for t in tasks)
    effort_done = sum(t.estimated_effort or 0 for t in tasks if t.status == TASK_DONE)
    # 实际工作量合计（仅已完成任务有实际值）
    actual_effort_done = sum(t.actual_effort or 0 for t in tasks if t.status == TASK_DONE)
    return {
        'total': total, 'todo': todo, 'scheduled': scheduled,
        'doing': doing, 'done': done, 'overdue': overdue,
        'effort_total': effort_total, 'effort_done': effort_done,
        'actual_effort_done': actual_effort_done,
    }


# ============================================================
# 路由
# ============================================================

@task_schedule_bp.route('/')
@login_required
@require_permission('task:schedule')
def index():
    """看板首页（SSR 已剥离：302 到 SPA 任务看板）"""
    return redirect('/app/task-schedule')


@task_schedule_bp.route('/list')
@login_required
@require_permission('task:schedule')
def list_view():
    """扁平表格视图（SSR 已剥离：302 到 SPA 任务看板）"""
    return redirect('/app/task-schedule')


# ============================================================
# 导入 / 模板下载
# ============================================================

EXCEL_HEADERS = [
    '客户名称', '任务描述', '优先级', '合同时效开始日期', '合同时效结束日期',
    '任务期限开始日期', '任务期限结束日期', '完成状态', '负责人',
    '实施开始时间', '实施结束时间', '实施耗时', '预估人天', '实际人天',
]
TASK_STATUS_EXCEL_COLUMN_STYLES = {
    EXCEL_HEADERS.index('完成状态') + 1: TASK_STATUS_EXCEL_STYLES,
}

# 导出在导入模板列基础上追加阶段打点与分段耗时；导入列保持稳定，
# 阶段列的时间标签统一从 domain_metadata 字段注册表读取。
PHASE_EXPORT_KEYS = ('departed_at', 'arrived_at', 'field_ended_at', 'returned_at')
PHASE_SEGMENT_HEADERS = ('去程耗时', '等待耗时', '现场耗时', '返程耗时', '总跨度')


def _phase_export_headers():
    from domain_metadata import get_entity_schema
    field_map = get_entity_schema('inspection_task').field_map
    return [field_map[key].label for key in PHASE_EXPORT_KEYS]


TASK_EXPORT_HEADERS = EXCEL_HEADERS + _phase_export_headers() + list(PHASE_SEGMENT_HEADERS)


def task_export_row(task, now=None):
    """Build one task export row from the shared timing calculation."""
    from services.task_schedule_service import task_timing_payload

    timing = task_timing_payload(task, now=now)
    segments = timing['segments']
    user = task.assignee_rel
    return [
        task.customer_rel.name if task.customer_rel else '',
        task.title,
        task.priority or '',
        task.planned_start.isoformat() if task.planned_start else '',
        task.planned_end.isoformat() if task.planned_end else '',
        task.scheduled_start.isoformat() if task.scheduled_start else '',
        task.scheduled_end.isoformat() if task.scheduled_end else '',
        task.status,
        (user.realname or user.username) if user else '',
        timing['actual_start'],
        timing['actual_end'],
        timing['actual_duration_text'],
        _fmt_effort(task.estimated_effort),
        _fmt_effort(timing['actual_effort']),
        timing['departed_at'],
        timing['arrived_at'],
        timing['field_ended_at'],
        timing['returned_at'],
        segments['travel_out_text'],
        segments['wait_text'],
        segments['work_text'],
        segments['travel_back_text'],
        segments['total_text'],
    ]

# 优先级允许值（与 UI 保持一致；超出范围回退 '中'）
PRIORITY_VALUES = {'低', '中', '高', '紧急'}


@task_schedule_bp.route('/import/template')
@login_required
@require_permission('task:schedule')
def import_template():
    """下载 Excel 导入模板（含表头 + 1 行示例）"""
    from utils.excel_export import export_xlsx, send_temp_export
    rows = [[
        '示例客户A', '示例客户A2026年二季度巡检', '中',
        '2026-04-01', '2026-06-30', '2026-06-15', '2026-06-19', TASK_DONE, '张三',
        '2026-06-15 09:00', '2026-06-15 17:00', '8小时', '1', '1'
    ]]
    tmp_path, download_name = export_xlsx(
        EXCEL_HEADERS, rows,
        filename='任务安排导入模板.xlsx',
        sheet_name='成员分工安排表',
        column_value_styles=TASK_STATUS_EXCEL_COLUMN_STYLES,
    )
    return send_temp_export(tmp_path, download_name)


@task_schedule_bp.route('/import', methods=['POST'])
@login_required
@require_permission('task:schedule')
def import_excel():
    """批量导入"成员分工安排表"（复用 services.task_schedule_service 公共服务）"""
    from services.task_schedule_service import import_task_excel
    f = request.files.get('importFile')
    if not f:
        flash('请选择 Excel 文件', 'danger')
        return redirect(url_for('task_schedule.index'))
    try:
        result = import_task_excel(f, current_user)
    except ValueError as e:
        db.session.rollback()
        flash(str(e), 'danger')
        return redirect(url_for('task_schedule.index'))
    except Exception as e:
        db.session.rollback()
        current_app.logger.exception('任务安排导入失败')
        flash(f'导入失败：{e}', 'danger')
        return redirect(url_for('task_schedule.index'))
    msg_parts = [f'新增 {result["created"]}', f'更新 {result["updated"]}']
    if result['new_customer_names']:
        msg_parts.append(f'自动创建客户 {len(result["new_customer_names"])} 个：'
                         + '、'.join(result['new_customer_names'][:8])
                         + ('...' if len(result['new_customer_names']) > 8 else ''))
    if result['skipped']:
        msg_parts.append(f'跳过 {result["skipped"]} 行（' + '；'.join(result['skip_reasons'][:5])
                         + ('...' if len(result['skip_reasons']) > 5 else '') + '）')
    flash('导入完成：' + '；'.join(msg_parts), 'success' if not result['skipped'] else 'warning')
    return redirect(url_for('task_schedule.index'))

    return redirect(url_for('task_schedule.index'))


# ============================================================
# AJAX：改状态 / 改负责人 / 快速新建
# ============================================================

def _apply_status(task, new_status, now=None, allow_reopen=False):
    """改任务状态 + 状态机校验 + 自动维护 actual_start/actual_end 时间戳。单条/批量复用。
    校验失败抛 ValueError（由调用方转 400/flash）。allow_reopen 语义见 check_task_transition。"""
    from services.task_schedule_service import apply_task_status
    return apply_task_status(
        task, new_status, allow_reopen=allow_reopen, now=now)


def _notify_status_change(task, old_status):
    """写入成功后才发通知；渠道失败不回滚业务状态。"""
    if old_status == task.status:
        return
    try:
        from utils.wecom_notify import notify_task_status_changed
        notify_task_status_changed(
            task, old_status,
            current_user.realname or current_user.username,
            current_user.id)
    except Exception:
        current_app.logger.warning(
            '任务状态变更通知失败 task_id=%s', task.id, exc_info=True)


def _apply_assignee(task, user, now=None):
    """指派负责人；user=None 视为清除。已派发过的不覆盖派发人。"""
    now = now or local_now()
    from services.execution_service import require_reassignment_closed
    if task.assigned_to_user_id != (user.id if user else None):
        require_reassignment_closed('task', task.id)
    if user is None:
        task.assigned_to_user_id = None
        return
    task.assigned_to_user_id = user.id
    task.dispatched_by = task.dispatched_by or current_user.id
    task.dispatched_at = task.dispatched_at or now


@task_schedule_bp.route('/<int:task_id>/upload-report', methods=['POST'])
@login_required
@require_permission('inspection:edit')
def upload_report(task_id):
    """工程师从任务详情上传巡检报告 → 自动生成/复用巡检记录并提交审核（SSR 版）"""
    import os
    from services.inspection_service import upload_report_for_task
    from utils.upload import validate_upload
    task = InspectionTask.query.get_or_404(task_id)
    f = request.files.get('report_file')
    if not f:
        flash('请选择要上传的巡检报告文件', 'danger')
        return redirect(url_for('task_schedule.task_detail', task_id=task_id))
    ALLOWED_REPORT_EXT = {'.doc', '.docx', '.pdf', '.xlsx', '.xls',
                          '.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp', '.zip'}
    ok_flag, err, safe_name = validate_upload(f, ALLOWED_REPORT_EXT, max_size_mb=50)
    if not ok_flag:
        flash(err or '文件校验失败', 'danger')
        return redirect(url_for('task_schedule.task_detail', task_id=task_id))
    from uuid import uuid4
    folder = '/'.join(('uploads', 'inspection_reports', str(task.id), uuid4().hex))
    os.makedirs(os.path.join('static', folder), exist_ok=True)
    rel_path = '/'.join((folder, safe_name))
    save_uploaded_file(f, os.path.join('static', rel_path))
    conclusion = (request.form.get('conclusion') or '').strip()
    remark = (request.form.get('remark') or '').strip()
    try:
        inspection, version, _ = upload_report_for_task(
            task.id, rel_path, conclusion,
            current_user_id=current_user.id,
            current_user_name=current_user.realname or current_user.username,
            force=current_user.is_admin,
            remark=remark,
        )
    except Exception as e:
        db.session.rollback()
        current_app.logger.exception('上传巡检报告失败 task_id=%s', task_id)
        flash(str(e) or '上传失败', 'danger')
        return redirect(url_for('task_schedule.task_detail', task_id=task_id))
    flash(f'报告已上传（版本 {version.version_no}）并提交审核，任务状态：{task.status}', 'success')
    return redirect(url_for('task_schedule.task_detail', task_id=task_id))


@task_schedule_bp.route('/<int:task_id>/status', methods=['POST'])
@login_required
@require_permission('task:schedule')
def change_status(task_id):
    """AJAX 改单个任务状态"""
    task = InspectionTask.query.get_or_404(task_id)
    new_status = (request.form.get('status') or
                  (request.get_json(silent=True) or {}).get('status') or '').strip()
    if new_status not in ALL_STATUSES:
        return jsonify(success=False, error='非法状态'), 400

    old_status = task.status
    try:
        _apply_status(task, new_status)
    except ValueError as e:
        return jsonify(success=False, error=str(e)), 400
    db.session.commit()
    _notify_status_change(task, old_status)
    return jsonify(success=True, status=new_status)


@task_schedule_bp.route('/<int:task_id>/complete-time', methods=['POST'])
@login_required
@require_permission('task:schedule')
def set_complete_time(task_id):
    """完成时间由巡检审核通过自动记录，兼容端点禁止手工覆盖。"""
    InspectionTask.query.get_or_404(task_id)
    return jsonify(
        success=False,
        error='实施结束时间由巡检记录审核通过自动生成，不能手工修改',
    ), 400


@task_schedule_bp.route('/<int:task_id>/title', methods=['POST'])
@login_required
@require_permission('task:schedule')
def set_title(task_id):
    """AJAX 改任务标题。"""
    task = InspectionTask.query.get_or_404(task_id)
    raw = (request.form.get('title') or
           (request.get_json(silent=True) or {}).get('title') or '').strip()
    if not raw:
        return jsonify(success=False, error='标题不能为空'), 400
    task.title = raw
    db.session.commit()
    return jsonify(success=True, title=task.title)


@task_schedule_bp.route('/<int:task_id>/effort', methods=['POST'])
@login_required
@require_permission('task:schedule')
def set_effort(task_id):
    """AJAX 改预估工作量（人天）。空串=清除为 None。"""
    task = InspectionTask.query.get_or_404(task_id)
    raw = (request.form.get('estimated_effort') or
           (request.get_json(silent=True) or {}).get('estimated_effort') or '').strip()
    if not raw:
        task.estimated_effort = None
    else:
        effort = _parse_effort(raw)
        if effort is None:
            return jsonify(success=False, error='工作量格式不正确（应为数字，如 1 或 0.5）'), 400
        task.estimated_effort = effort
    db.session.commit()
    return jsonify(success=True,
                   estimated_effort=task.estimated_effort,
                   estimated_effort_text=_fmt_effort(task.estimated_effort))


@task_schedule_bp.route('/<int:task_id>/actual-effort', methods=['POST'])
@login_required
@require_permission('task:schedule')
def set_actual_effort(task_id):
    """实际人天由状态时间自动折算，兼容端点禁止手工覆盖。"""
    InspectionTask.query.get_or_404(task_id)
    return jsonify(
        success=False,
        error='实际人天由实施开始至审核通过的实施耗时自动计算，不能手工修改',
    ), 400


@task_schedule_bp.route('/<int:task_id>/assign', methods=['POST'])
@login_required
@require_permission('task:schedule')
def change_assignee(task_id):
    """AJAX 改负责人"""
    task = InspectionTask.query.filter_by(id=task_id).populate_existing().with_for_update().first_or_404()
    from services.execution_service import require_reassignment_closed
    from services.base import ServiceError
    try:
        require_reassignment_closed('task', task.id)
    except ServiceError as exc:
        return jsonify(success=False, error=exc.message), 409
    payload = request.get_json(silent=True) or {}
    uid = request.form.get('assignee_id', type=int) or payload.get('assignee_id')
    try:
        uid = int(uid) if uid is not None else None
    except (TypeError, ValueError):
        return jsonify(success=False, error='非法用户ID'), 400

    if uid:
        user = User.query.get(uid)
        if not user:
            return jsonify(success=False, error='用户不存在'), 400
        _apply_assignee(task, user)
        name = user.realname or user.username
    else:
        if task.status == TASK_SCHEDULED:
            return jsonify(
                success=False,
                error='「已安排」任务不能清空负责人，请先改回「待执行」',
            ), 400
        _apply_assignee(task, None)
        name = ''
    db.session.commit()
    return jsonify(success=True, assignee_id=task.assigned_to_user_id, assignee_name=name)


@task_schedule_bp.route('/<int:task_id>/status-form', methods=['POST'])
@login_required
@require_permission('task:schedule')
def change_status_form(task_id):
    """表单版改状态（兼容老 task_dispatch 的 accept/start/complete 重定向落点）"""
    task = InspectionTask.query.get_or_404(task_id)
    new_status = (request.values.get('status') or '').strip()
    if new_status not in ALL_STATUSES:
        flash('非法状态', 'danger')
        return redirect(url_for('task_schedule.list_view'))
    old_status = task.status
    try:
        _apply_status(task, new_status)
    except ValueError as e:
        flash(str(e), 'danger')
        return redirect(request.referrer or url_for('task_schedule.list_view'))
    db.session.commit()
    _notify_status_change(task, old_status)
    flash('任务状态已更新为「%s」' % new_status, 'success')
    return redirect(request.referrer or url_for('task_schedule.list_view'))


@task_schedule_bp.route('/<int:task_id>/assign-form', methods=['POST'])
@login_required
@require_permission('task:dispatch')
def assign_form(task_id):
    """表单版派发（兼容老 task_dispatch 的 assign 重定向落点）"""
    task = InspectionTask.query.filter_by(id=task_id).populate_existing().with_for_update().first_or_404()
    from services.execution_service import require_reassignment_closed
    from services.base import ServiceError
    try:
        require_reassignment_closed('task', task.id)
    except ServiceError as exc:
        return jsonify(success=False, error=exc.message), 409
    uid = request.form.get('assignee_id', type=int)
    if not uid:
        flash('请选择派发对象', 'danger')
        return redirect(url_for('task_schedule.list_view'))
    user = User.query.get(uid)
    if not user:
        flash('用户不存在', 'danger')
        return redirect(url_for('task_schedule.list_view'))
    task.assigned_to_user_id = user.id
    task.dispatched_by = current_user.id
    task.dispatched_at = datetime.utcnow()
    db.session.commit()
    flash('任务已派发给 %s' % (user.realname or user.username), 'success')
    return redirect(url_for('task_schedule.list_view'))


@task_schedule_bp.route('/quick-add', methods=['POST'])
@login_required
@require_permission('task:schedule')
def quick_add():
    """看板内"+ 新任务"快速新建"""
    title = (request.form.get('title') or '').strip()
    customer_id = request.form.get('customer_id', type=int)
    assignee_id = request.form.get('assignee_id', type=int)
    priority = (request.form.get('priority') or '中').strip()
    planned_start = parse_excel_date(request.form.get('planned_start'))
    planned_end = parse_excel_date(request.form.get('planned_end'))
    scheduled_start = parse_excel_date(request.form.get('scheduled_start'))
    scheduled_end = parse_excel_date(request.form.get('scheduled_end'))
    effort = _parse_effort(request.form.get('estimated_effort'))

    if not title:
        flash('任务标题不能为空', 'danger')
        return redirect(request.referrer or url_for('task_schedule.index'))
    if not customer_id:
        flash('请选择客户', 'danger')
        return redirect(request.referrer or url_for('task_schedule.index'))
    if planned_start and planned_end and planned_start > planned_end:
        flash('合同时效开始日期不能晚于结束日期', 'danger')
        return redirect(request.referrer or url_for('task_schedule.index'))
    if scheduled_start and scheduled_end and scheduled_start > scheduled_end:
        flash('任务期限开始日期不能晚于结束日期', 'danger')
        return redirect(request.referrer or url_for('task_schedule.index'))

    # V28: 客户合同过期门禁 → 合同审批态
    from utils.customer_contract import contract_expired as _ce
    from models import Customer as _C
    status = (
        TASK_SCHEDULED
        if assignee_id and scheduled_start and scheduled_end
        else TASK_PENDING
    )
    exception_reason = (request.form.get('contract_exception_reason') or '').strip()
    cust = _C.query.get(customer_id) if customer_id else None
    if cust is not None and _ce(cust):
        if not exception_reason:
            flash('该客户合同已过期，请填写合同例外原因后提交（需部门主管审核）', 'danger')
            return redirect(request.referrer or url_for('task_schedule.index'))
        status = TASK_CONTRACT_REVIEW

    task = InspectionTask(
        title=title,
        task_type='计划',
        status=status,
        priority=priority,
        customer_id=customer_id,
        assigned_to_user_id=assignee_id or None,
        planned_start=planned_start,
        planned_end=planned_end,
        scheduled_start=scheduled_start,
        scheduled_end=scheduled_end,
        estimated_effort=effort,
        dispatched_by=current_user.id,
        dispatched_at=datetime.utcnow(),
        source='手动',
        template_category='巡检',
        created_by=(current_user.realname or current_user.username),
        contract_exception_status=REVIEW_PENDING if status == TASK_CONTRACT_REVIEW else '',
        contract_exception_reason=exception_reason,
        contract_exception_by=(current_user.realname or current_user.username),
        contract_exception_at=datetime.utcnow() if status == TASK_CONTRACT_REVIEW else None,
    )
    db.session.add(task)
    db.session.commit()
    if status == TASK_CONTRACT_REVIEW:
        try:
            from utils.notifications import notify_contract_review_request
            notify_contract_review_request(
                current_user.department_id,
                f'任务合同例外申请：{task.title}',
                f'{current_user.realname or current_user.username} 申请为过期合同客户安排任务：'
                f'{exception_reason}',
                '/app/task-schedule', except_user_id=current_user.id)
        except Exception:
            current_app.logger.warning('任务合同例外通知失败 task_id=%s', task.id, exc_info=True)
    flash('任务已创建', 'success')
    return redirect(request.referrer or url_for('task_schedule.index'))


@task_schedule_bp.route('/<int:task_id>/delete', methods=['POST'])
@login_required
@require_permission('task:schedule')
def delete_task(task_id):
    """删除任务"""
    task = InspectionTask.query.filter_by(id=task_id).with_for_update().first_or_404()
    from services.execution_service import has_execution_history
    if has_execution_history('task', [task_id]):
        return jsonify(success=False, error='任务已有个人实施记录，不能删除'), 409
    db.session.delete(task)
    db.session.commit()
    flash('任务已删除', 'success')
    return redirect(request.referrer or url_for('task_schedule.index'))


@task_schedule_bp.route('/regenerate', methods=['POST'])
@login_required
@require_permission('task:schedule')
def regenerate():
    """按各客户巡检频率一次性回填本年度全部任务（幂等，可重复点）。

    生产历史客户多半在新增/编辑时才生成任务，老存量客户缺当年任务；
    跨年/跨季度后任务也不会自动滚动。此入口让管理员手动补齐。
    幂等性由 generate_for_all_customers 内部的 (customer_id, planned_start)
    existing 集合保证。
    """
    from utils.customer_task_generator import generate_for_all_customers
    try:
        n = generate_for_all_customers()
        flash(f'已回填 {n} 个本年度巡检任务', 'success')
    except Exception as e:
        current_app.logger.exception('regenerate 任务回填失败')
        flash(f'回填失败：{e}', 'danger')
    return redirect(request.referrer or url_for('task_schedule.index'))


# ============================================================
# AJAX 批量操作（列表视图工具栏调用）
# ============================================================

def _parse_ids(form):
    """从 form 里抠 ids 多值字段为 List[int]，去重、剔非法"""
    raw = form.getlist('ids') or form.getlist('ids[]')
    out = []
    seen = set()
    for v in raw:
        try:
            i = int(v)
        except (TypeError, ValueError):
            continue
        if i not in seen:
            seen.add(i)
            out.append(i)
    return out


@task_schedule_bp.route('/batch/status', methods=['POST'])
@login_required
@require_permission('task:schedule')
def batch_status():
    """批量改状态"""
    ids = _parse_ids(request.form)
    new_status = (request.form.get('status') or '').strip()
    if not ids:
        return jsonify(success=False, error='未选择任务'), 400
    if new_status not in ALL_STATUSES:
        return jsonify(success=False, error='非法状态'), 400

    tasks = InspectionTask.query.filter(InspectionTask.id.in_(ids)).all()
    now = local_now()
    # 重开（已完成/已取消 → 执行中）为纠正性操作，仅限管理员/部门主管
    reopens = [
        t for t in tasks
        if t.status in (TASK_DONE, TASK_CANCELLED) and new_status == TASK_RUNNING
    ]
    if reopens:
        is_admin = getattr(current_user, 'is_admin', False)
        if not is_admin and not is_supervisor(current_user):
            db.session.rollback()
            return jsonify(success=False,
                           error=f'重开已完成/已取消任务（{len(reopens)} 条）需要管理员或部门主管权限'), 403
    try:
        for t in tasks:
            _apply_status(t, new_status, now, allow_reopen=bool(reopens))
    except ValueError as e:
        db.session.rollback()
        return jsonify(success=False, error=str(e)), 400
    db.session.commit()
    if reopens:
        from blueprints.vue_api_sys import audit_log
        audit_log('task:reopen', 'inspection_task', None,
                  f'批量重开 {len(reopens)} 个已完成/已取消任务 → 执行中（操作人：'
                  f'{current_user.realname or current_user.username}）')
        current_app.logger.info(
            '任务重开审计(SSR): 用户[%s] 批量重开 %d 个任务, IP=%s',
            current_user.username, len(reopens), request.remote_addr)
    return jsonify(success=True, count=len(tasks), status=new_status)


@task_schedule_bp.route('/batch/assign', methods=['POST'])
@login_required
@require_permission('task:schedule')
def batch_assign():
    """批量指派负责人；assignee_id 为空串视为清除指派"""
    ids = _parse_ids(request.form)
    raw_uid = (request.form.get('assignee_id') or '').strip()
    if not ids:
        return jsonify(success=False, error='未选择任务'), 400

    user = None
    if raw_uid:
        try:
            user = User.query.get(int(raw_uid))
        except (TypeError, ValueError):
            user = None
        if not user:
            return jsonify(success=False, error='用户不存在'), 400

    tasks = InspectionTask.query.filter(InspectionTask.id.in_(ids)).order_by(InspectionTask.id).populate_existing().with_for_update().all()
    from services.execution_service import require_reassignment_closed
    from services.base import ServiceError
    try:
        for task in tasks:
            require_reassignment_closed('task', task.id)
    except ServiceError as exc:
        return jsonify(success=False, error=exc.message), 409
    if user is None and any(t.status == TASK_SCHEDULED for t in tasks):
        return jsonify(
            success=False,
            error='「已安排」任务不能清空负责人，请先改回「待执行」',
        ), 400
    now = local_now()
    for t in tasks:
        _apply_assignee(t, user, now)
    db.session.commit()
    name = (user.realname or user.username) if user else ''
    return jsonify(success=True, count=len(tasks),
                   assignee_id=(user.id if user else None), assignee_name=name)


@task_schedule_bp.route('/batch/delete', methods=['POST'])
@login_required
@require_permission('task:schedule')
def batch_delete():
    """批量删除任务"""
    ids = _parse_ids(request.form)
    if not ids:
        return jsonify(success=False, error='未选择任务'), 400

    InspectionTask.query.filter(InspectionTask.id.in_(ids)).order_by(InspectionTask.id).with_for_update().all()
    from services.execution_service import has_execution_history
    if has_execution_history('task', ids):
        return jsonify(success=False, error='所选任务包含个人实施记录，不能删除'), 409

    count = (InspectionTask.query
             .filter(InspectionTask.id.in_(ids))
             .delete(synchronize_session=False))
    db.session.commit()
    return jsonify(success=True, count=count)


# ============================================================
# 任务详情（V18：收编自老 /inspection-tasks/<id>）
# ============================================================

@task_schedule_bp.route('/<int:task_id>')
@login_required
def task_detail(task_id):
    """任务详情（SSR 已剥离：302 到 SPA 任务看板）"""
    if not (has_permission('task:schedule') or has_permission('inspection:view')):
        flash('权限不足，需要：任务安排-看板 或 巡检管理-查看', 'danger')
        return redirect(url_for('index'))
    return redirect('/app/task-schedule')


@task_schedule_bp.route('/export')
@login_required
@require_permission('task:schedule')
def export_excel():
    """按当前筛选条件导出 Excel"""
    from utils.excel_export import export_xlsx, send_temp_export

    # V18: 导出口径与看板一致（默认本季度）
    eff_args, _eff_period = _effective_request_args(request.args)
    query = _apply_filters(_base_query(), eff_args)
    tasks = query.order_by(InspectionTask.planned_end.asc(), InspectionTask.id.desc()).all()

    now = local_now()
    rows = [task_export_row(task, now=now) for task in tasks]

    tmp_path, download_name = export_xlsx(
        TASK_EXPORT_HEADERS, rows,
        filename=f'任务安排_{date.today().isoformat()}.xlsx',
        sheet_name='成员分工安排表',
        column_value_styles=TASK_STATUS_EXCEL_COLUMN_STYLES,
    )
    return send_temp_export(tmp_path, download_name)
