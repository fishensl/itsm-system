# -*- coding: utf-8 -*-
"""Vue SPA 专用 API 蓝图（/api/*）

设计约束：
- 统一响应契约：成功 {"code":0,"data":...} / 失败 {"code":1,"message":...}
- 只服务 Vue 前端；SSR 页面不受影响（随迁随化，不重复实现已有 API）
- 复用 services/ 业务层与 utils/permission 权限体系
- 图标：后端 sidebar 用 bi-*（Bootstrap Icons），此处映射为 Element Plus 图标名
"""
from flask import Blueprint, jsonify, request, current_app, send_from_directory, session
from flask_login import login_user, logout_user, login_required, current_user
import os

from utils.upload import save_uploaded_file
from models import db, User
from domain_metadata.device_categories import DEVICE_CATEGORIES
from utils.permission import get_user_permissions, has_permission, require_permission
from utils.operation_token import require_op_token
from utils.json_fields import dumps_json, parse_json
from utils.business_time import format_beijing
from utils.sidebar_config import get_user_sidebar_groups
from utils import constants as _const
from app import csrf, limiter

vue_api_bp = Blueprint('vue_api', __name__)


# ==================== Vue SPA 静态服务（生产：dist 构建产物） ====================
_APP_DIST = None


def _app_dist_dir():
    """构建产物目录 static/app/（CI 构建后解压于此）；不存在则返回 None（开发走 Vite）"""
    global _APP_DIST
    if _APP_DIST is None:
        candidate = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                 'static', 'app')
        _APP_DIST = candidate if os.path.isdir(candidate) else ''
    return _APP_DIST or None


@vue_api_bp.route('/app/', defaults={'path': ''})
@vue_api_bp.route('/app/<path:path>')
def vue_spa(path):
    """SPA 入口：静态文件直出，其余路径回退 index.html（history 路由）"""
    dist = _app_dist_dir()
    if dist is None:
        return fail('前端构建产物未部署（开发环境请使用 Vite dev server :5173）', 404)
    full = os.path.normpath(os.path.join(dist, path))
    if path and os.path.isfile(full):
        return send_from_directory(dist, path)
    # history 路由回退：index.html 由 Vue Router 接管。入口响应统一 no-store，
    # 不再把内部构建版本写进用户 URL；静态资源文件名自身已带内容 hash。
    return send_from_directory(dist, 'index.html')

# ==================== 统一响应契约 ====================
def ok(data=None, message=''):
    return jsonify({'code': 0, 'data': data, 'message': message})


def fail(message, status=400):
    return jsonify({'code': 1, 'data': None, 'message': message}), status


# ==================== 图标映射：bi-* → Element Plus 图标名 ====================
_ICON_MAP = {
    'bi-speedometer2': 'Odometer', 'bi-tools': 'Tools', 'bi-ticket-detailed': 'Tickets',
    'bi-exclamation-triangle': 'Warning', 'bi-calendar3-week': 'Calendar',
    'bi-person-gear': 'User', 'bi-clipboard-data': 'Document', 'bi-file-earmark-text': 'Document',
    'bi-gear-wide-connected': 'SetUp', 'bi-folder2-open': 'FolderOpened', 'bi-book': 'Notebook',
    'bi-journal-text': 'Document', 'bi-book-half': 'Reading', 'bi-folder-check': 'FolderChecked',
    'bi-briefcase': 'Briefcase', 'bi-plus-circle': 'CirclePlus', 'bi-router': 'Connection',
    'bi-diagram-3': 'Share', 'bi-building': 'OfficeBuilding', 'bi-hdd-rack': 'Monitor',
    'bi-people': 'UserFilled', 'bi-person': 'User', 'bi-lightbulb': 'Lightning',
    'bi-file-earmark-lock': 'Lock', 'bi-archive': 'Box', 'bi-graph-up': 'TrendCharts',
    'bi-shield-check': 'CircleCheck', 'bi-server': 'Monitor', 'bi-cloud': 'Cloudy',
    'bi-sliders': 'Operation', 'bi-wrench-adjustable': 'Tools', 'bi-key': 'Key',
    'bi-shield-lock': 'Lock', 'bi-database': 'Coin', 'bi-robot': 'Cpu', 'bi-hdd-network': 'Monitor',
    'bi-people-fill': 'UserFilled', 'bi-chat-dots': 'ChatDotRound', 'bi-clipboard-check': 'Finished',
    'bi-kanban': 'Files',
}


def _map_icon(bi):
    if not bi:
        return 'Document'
    return _ICON_MAP.get(bi, 'Document')


# ==================== 认证 ====================
@vue_api_bp.route('/api/auth/login', methods=['POST'])
@csrf.exempt  # 必须最外层：Flask-Limiter 包装会吞豁免标记
@limiter.limit('5 per minute;30 per hour', methods=['POST'])
def api_login():
    from datetime import datetime, timedelta
    from utils.access_control import client_ip
    from utils.settings import setting_bool
    from utils.session_security import establish_session
    data = request.get_json(silent=True) or request.form
    username = (data.get('username') or '').strip()
    password = data.get('password') or ''
    user = User.query.filter_by(username=username).first()
    if user and not user.is_active:
        current_app.logger.warning(f'停用账号 [{username}] 尝试登录(Vue)')
        return fail('该账号已停用，请联系管理员', 403)
    now = datetime.utcnow()
    if user and user.login_locked_until and user.login_locked_until > now:
        return fail('登录失败次数过多，账号已临时锁定', 423)
    if user and user.check_password(password):
        # 明文/pbkdf2 升级逻辑与 SSR 登录一致（显式提交）
        if getattr(user, '_plaintext_upgraded', False):
            db.session.commit()
        elif user.needs_rehash():
            user.set_password(password)
            db.session.commit()
        user.login_fail_count = 0
        user.login_locked_until = None
        db.session.commit()
        enforce_mfa = bool(current_app.config.get('MFA_ENFORCE')) or setting_bool('mfa_enforce', False)
        initial_account_requires_bind = bool(
            user.must_change_password and not user.mfa_enabled)
        # 用户主动绑定登录 MFA 后立即生效；全局开关只负责强制未绑定用户先完成绑定。
        # 初始密码账号即使全局开关关闭也必须先绑定，随后再完成首次改密。
        if user.mfa_enabled or enforce_mfa or initial_account_requires_bind:
            session.clear()
            session['pending_mfa_user_id'] = user.id
            session['pending_mfa_at'] = int(now.timestamp())
            session['pending_mfa_ip'] = client_ip()
            return ok({'mfa_required': bool(user.mfa_enabled),
                       'bind_required': not bool(user.mfa_enabled)})
        login_user(user)
        establish_session(user, auth_strength='password')
        current_app.logger.info(f'用户 [{username}] 登录成功(Vue)')
        return ok({'user': _user_payload(user)})
    if user:
        user.login_fail_count = int(user.login_fail_count or 0) + 1
        locked = user.login_fail_count >= 5
        if locked:
            user.login_locked_until = now + timedelta(minutes=15)
            user.login_fail_count = 0
        if locked:
            from services.notification_outbox import queue_internal
            queue_internal('security_event', '登录连续失败', f'用户={username}，IP={client_ip()}，已锁定15分钟', commit=False)
        db.session.commit()
    current_app.logger.warning(f'用户 [{username}] 登录失败(Vue)')
    return fail('用户名或密码错误', 401)


@vue_api_bp.route('/api/auth/mfa/verify', methods=['POST'])
@csrf.exempt
@limiter.limit('5 per minute;20 per hour', methods=['POST'])
def api_login_mfa_verify():
    from datetime import datetime
    from services.auth_service import verify_user_mfa
    from utils.access_control import client_ip
    from utils.session_security import establish_session
    user_id = session.get('pending_mfa_user_id')
    pending_at = session.get('pending_mfa_at')
    if not user_id or not pending_at or int(datetime.utcnow().timestamp()) - int(pending_at) > 300:
        current_app.logger.warning(
            'MFA 登录拒绝 reason=pending_missing_or_expired user_id=%s ip=%s',
            user_id or '-', client_ip())
        session.clear()
        return fail('登录验证已过期，请重新输入密码', 401)
    if session.get('pending_mfa_ip') != client_ip():
        current_app.logger.warning(
            'MFA 登录拒绝 reason=source_changed user_id=%s pending_ip=%s current_ip=%s',
            user_id, session.get('pending_mfa_ip') or '-', client_ip())
        session.clear()
        return fail('登录验证来源发生变化，请重新登录', 401)
    user = User.query.filter_by(id=int(user_id), is_active=True).first()
    if not user:
        current_app.logger.warning(
            'MFA 登录拒绝 reason=user_unavailable user_id=%s ip=%s', user_id, client_ip())
        session.clear()
        return fail('账号不可用', 401)
    data = request.get_json(silent=True) or {}
    if not verify_user_mfa(user, 'login', data.get('code', ''),
                           allow_recovery=bool(data.get('recovery'))):
        db.session.commit()
        current_app.logger.warning(
            'MFA 登录拒绝 reason=code_invalid user_id=%s recovery=%s ip=%s',
            user.id, bool(data.get('recovery')), client_ip())
        # pending session remains valid so the user can retry without re-entering the password.
        return fail('动态码或恢复码不正确', 400)
    db.session.commit()
    session.clear()
    login_user(user)
    establish_session(user, auth_strength=(
        'mfa_recovery' if data.get('recovery') else 'mfa_totp'))
    current_app.logger.info('用户 [%s] MFA 登录成功', user.username)
    return ok({'user': _user_payload(user)})


@vue_api_bp.route('/api/auth/logout', methods=['POST'])
@login_required
def api_logout():
    current_app.logger.info(f'用户 [{current_user.username}] 登出(Vue)')
    logout_user()
    session.clear()
    return ok(None)


@vue_api_bp.route('/api/auth/me', methods=['GET'])
@login_required
def api_me():
    return ok(_user_payload(current_user))


@vue_api_bp.route('/api/meta/entities', methods=['GET'])
@login_required
def api_entity_metadata():
    """返回当前用户可见实体的统一字段档案（不包含任何业务值）。

    无参数调用保留最初发布的核心实体集合；扩展模块必须显式传 entities，
    防止注册表扩容悄然改变旧客户端的响应体。
    """
    from domain_metadata import ENTITY_SCHEMAS

    requested = [name.strip() for name in (request.args.get('entities') or '').split(',')
                 if name.strip()]
    names = requested or ['device', 'ticket', 'fault', 'inspection', 'spare', 'customer']
    unknown = [name for name in names if name not in ENTITY_SCHEMAS]
    if unknown:
        return fail(f'未知实体：{", ".join(unknown)}', 400)
    visible = {
        name: ENTITY_SCHEMAS[name].as_dict()
        for name in names
        if has_permission(ENTITY_SCHEMAS[name].view_permission, current_user)
    }
    return ok({'entities': visible})


@vue_api_bp.route('/api/auth/change-password', methods=['POST'])
@login_required
def api_change_password():
    """自助改密（SPA 弹窗）：校验旧密码 + 新密码强度，成功后强制重新登录"""
    data = request.get_json(silent=True) or {}
    old_pwd = data.get('old_password') or ''
    new_pwd = data.get('new_password') or ''
    if not current_user.check_password(old_pwd):
        return fail('原密码不正确', 400)
    from utils.password_policy import password_policy_error
    error = password_policy_error(new_pwd)
    if error:
        return fail(error, 400)
    user_id = current_user.id
    username = current_user.username
    current_user.set_password(new_pwd)
    current_user.must_change_password = False
    current_user.auth_version = int(current_user.auth_version or 0) + 1
    db.session.commit()
    from blueprints.vue_api_sys import audit_log
    audit_log('user:change_password', 'user', user_id, f'用户 {username} 自助修改密码')
    logout_user()
    return ok(None)


def _user_payload(user):
    """当前用户信息 + 权限码数组（admin 短路全量权限）"""
    return {
        'id': user.id,
        'username': user.username,
        'realname': user.realname or user.username,
        'role': user.role or 'viewer',
        'roles': user.role_codes_list(),
        'department_id': user.department_id,
        'region_ids': [r.id for r in user.regions],
        'customer_ids': [c.id for c in user.customers],
        'permissions': get_user_permissions(user),
        'is_supervisor': user.is_supervisor,
        'must_change_password': bool(user.must_change_password),
        # 前端全局账号菜单和登录后安全提醒的数据源。只返回绑定状态，
        # 不返回种子、恢复码等任何 MFA 凭据。
        'mfa_enabled': bool(user.mfa_enabled),
    }


# ==================== 侧栏（Vue 版数据结构） ====================
@vue_api_bp.route('/api/auth/sidebar-groups', methods=['GET'])
@login_required
def api_sidebar_groups():
    from utils.ui_version import sidebar_url
    groups = get_user_sidebar_groups(current_user)
    out = []
    for g in groups:
        if not g.get('enabled'):
            continue
        item = {
            'key': g['key'],
            'title': g['title'],
            'icon': _map_icon(g.get('icon')),
            'enabled': True,
        }
        if g.get('single_link'):
            sl = g['single_link']
            item['single_link'] = {
                'name': sl.get('name', g['title']),
                # Vue SPA 专属：无条件映射已迁移页面到 /app/*（与系统界面版本无关）
                'url': sidebar_url(sl.get('url', '/'), force=True),
                'icon': _map_icon(sl.get('icon') or g.get('icon')),
            }
        else:
            children = []
            for c in g.get('children', []):
                perm = c.get('perm')
                if perm and not has_permission(perm):
                    continue
                children.append({
                    'name': c['name'],
                    'url': sidebar_url(c['url'], force=True),
                    'icon': _map_icon(c.get('icon')),
                    'perm': perm,
                })
            item['children'] = children
            # 权限裁剪后无可见子项 → 整组剔除（避免显示空分组）
            if not children:
                continue
        out.append(item)
    return ok(out)


# ==================== Dashboard ====================
@vue_api_bp.route('/api/dashboard/overview', methods=['GET'])
@login_required
def api_dashboard_overview():
    """Vue 工作台聚合数据：统计卡 + 我的待办 + 快捷入口 + 到期授权 + 最近巡检"""
    from datetime import date, timedelta
    from sqlalchemy import func

    me = current_user
    role = me.role or 'viewer'
    me_realname = me.realname or me.username

    # ---- 统计 ----
    counts = {
        'customer': _count('customers'),
        'device': _count('devices'),
        'inspection': _count('inspections'),
        'ticket': _count('tickets'),
        'fault': _count('faults'),
        'kb': _count('knowledge_base'),
        'opp': _count('opportunities'),
        'contract': _count('contracts'),
        'project': _count('projects'),
        'spare': _count('spare_parts'),
        'region': _count('regions'),
    }

    # ---- 我的待办（工单/巡检/故障 或 商机/合同） ----
    from models import (Ticket, InspectionTask, Fault,
                        Opportunity, Contract, Customer, Device, Inspection)
    customer_map = {c.id: c.name for c in Customer.query.all()}
    my_tasks = []

    if role in ('admin', 'operator') or has_permission('task:schedule'):
        my_tickets = Ticket.query.filter(
            Ticket.assigned_to.in_([me_realname, me.username]),
            ~Ticket.status.in_([_const.TICKET_CHECKED, _const.TICKET_CLOSED])
        ).order_by(Ticket.created_at.desc()).limit(8).all()
        for t in my_tickets:
            my_tasks.append({
                'type_label': '工单', 'type_color': 'danger',
                'title': t.title,
                'sub': f"{customer_map.get(t.customer_id, '-')} · {t.priority} · {t.status}",
                'url': f'/app/tickets/{t.id}',
                'time': t.created_at.strftime('%m-%d %H:%M') if t.created_at else '',
                # FAR-时间 升序 = 最新在前，且与任务截止时间同值域可混合排序
                'sort_time': _FAR_EPOCH - _sort_epoch(t.created_at),
            })
        # 巡检待办：与任务看板同规则角色自动匹配（V23 并入我的待办）——
        # 有派发权看全部（含未指派）；主管看本部门；工程师只看自己的
        my_insp = _apply_task_scope(
            InspectionTask.query.filter(
                InspectionTask.status.in_([
                    _const.TASK_PENDING,
                    _const.TASK_SCHEDULED,
                    _const.TASK_RUNNING,
                    _const.TASK_REVIEWING,
                    _const.TASK_RETURNED,
                ])),
            current_user,
        )[0].order_by(InspectionTask.id.desc()).limit(5).all()
        for t in my_insp:
            my_tasks.append({
                'type_label': '巡检', 'type_color': 'primary',
                'title': t.title,
                'sub': f"{customer_map.get(t.customer_id, '-')} · {_const.TASK_STATUS_LABEL.get(t.status, t.status)} · {t.task_type}",
                'url': '/app/task-schedule',
                'time': (t.planned_start.strftime('%m-%d') if t.planned_start else '') + '~' +
                        (t.planned_end.strftime('%m-%d') if t.planned_end else ''),
                'sort_time': _sort_epoch(t.planned_end),  # 截止时间升序：最紧迫/已过期置顶
            })
        my_faults = Fault.query.filter(Fault.result != '已解决').order_by(Fault.fault_time.desc()).limit(5).all()
        for f in my_faults:
            my_tasks.append({
                'type_label': '故障', 'type_color': 'warning',
                'title': f.title,
                'sub': f"{customer_map.get(f.customer_id, '-')} · {f.fault_type or '-'}",
                'url': '/app/faults',
                'time': f.fault_time.strftime('%m-%d %H:%M') if f.fault_time else '',
                # FAR-时间 升序 = 最新在前，与任务截止时间同值域可混合排序
                'sort_time': _FAR_EPOCH - _sort_epoch(f.fault_time),
            })
    elif role == 'sales':
        my_opps = Opportunity.query.filter(
            Opportunity.owner.in_([me_realname, me.username]),
            ~Opportunity.stage.in_([_const.OPP_STAGE_WON, _const.OPP_STAGE_LOST])
        ).order_by(Opportunity.expected_close_date.asc().nullslast()).limit(8).all()
        for o in my_opps:
            my_tasks.append({
                'type_label': '商机', 'type_color': 'primary',
                'title': o.title,
                'sub': f"{customer_map.get(o.customer_id, '-')} · {o.stage} · {o.expected_amount or 0}",
                'url': '/app/sales?tab=opps',
                'time': o.expected_close_date.strftime('%Y-%m-%d') if o.expected_close_date else '-',
            })
        my_contracts = Contract.query.filter(Contract.status == _const.CONTRACT_ACTIVE) \
            .order_by(Contract.end_date.asc().nullslast()).limit(5).all()
        for c in my_contracts:
            my_tasks.append({
                'type_label': '合同', 'type_color': 'success',
                'title': c.title,
                'sub': f"{customer_map.get(c.customer_id, '-')} · {c.amount or 0}",
                'url': '/app/sales?tab=contracts',
                'time': c.end_date.strftime('%Y-%m-%d') if c.end_date else '-',
            })
    # 合并列表按紧迫度排序（升序）：巡检按计划截止时间（最紧迫/已过期置顶），
    # 工单/故障用 FAR-时间（最新在前，与任务截止同值域混合）；无时间的沉底
    if role in ('admin', 'operator') or has_permission('task:schedule'):
        my_tasks.sort(key=lambda x: x.get('sort_time') or _FAR_EPOCH)
        for _t in my_tasks:
            _t.pop('sort_time', None)
    my_tasks = my_tasks[:12]

    # ---- 即将到期授权 ----
    today = date.today()
    deadline = today + timedelta(days=30)
    expiring_devices = []
    if role in ('admin', 'operator', 'viewer'):
        # 两侧各取最近 8 条再合并，避免旧过期记录挤掉最近到期项；
        # 使用日期比较兼容 PostgreSQL / SQLite，不做数据库特定的日期减法。
        expired = Device.query.filter(Device.license_expiry < today).order_by(
            Device.license_expiry.desc(), Device.id).limit(8).all()
        upcoming = Device.query.filter(
            Device.license_expiry >= today, Device.license_expiry <= deadline
        ).order_by(Device.license_expiry, Device.id).limit(8).all()
        nearest = sorted(expired + upcoming, key=lambda d: (
            abs((d.license_expiry - today).days), d.license_expiry, d.id
        ))[:8]
        for d in nearest:
            expiring_devices.append({
                'id': d.id, 'device_name': d.device_name,
                'customer_name': customer_map.get(d.customer_id, '-'),
                'license_expiry': d.license_expiry.strftime('%Y-%m-%d') if d.license_expiry else '',
                'remaining_days': (d.license_expiry - today).days if d.license_expiry else 0,
            })

    # ---- 最近巡检 ----
    recent_inspections = []
    if role in ('admin', 'operator', 'viewer'):
        for i in Inspection.query.order_by(Inspection.id.desc()).limit(5).all():
            recent_inspections.append({
                'id': i.id, 'title': i.title,
                'customer_name': customer_map.get(i.customer_id, '-'),
                'inspection_date': i.inspection_date.strftime('%Y-%m-%d') if i.inspection_date else '',
                'overall_status': i.overall_status,
            })

    # ---- 即将到期客户（V28：30 天内合同到期/已过期；仅客户管理者可见） ----
    expiring_customers = []
    if has_permission('customer:manage'):
        from utils.customer_contract import contract_remaining_days as _crd
        deadline2 = today + timedelta(days=30)
        for c in Customer.query.filter(
                Customer.contract_end_date.isnot(None),
                Customer.contract_end_date <= deadline2
        ).order_by(Customer.contract_end_date).limit(8).all():
            rem = _crd(c)
            expiring_customers.append({
                'id': c.id, 'name': c.name,
                'contract_end_date': c.contract_end_date.isoformat() if c.contract_end_date else '',
                'remaining_days': rem,
            })

    # ---- 统计卡（按角色） ----
    def card(label, value, sub, icon, accent, url):
        return {'label': label, 'value': value, 'sub': sub, 'icon': _map_icon(icon),
                'accent': accent, 'url': url}

    metrics = [card('客户总数', counts['customer'], f"{counts['region']} 个地区", 'bi-people', '#2563eb',
                    '/app/customers'),
               card('设备总数', counts['device'], '全部设备', 'bi-hdd-rack', '#059669', '/app/devices'),
               card('巡检记录', counts['inspection'], '全部巡检', 'bi-clipboard-check', '#7c3aed',
                    '/app/inspections'),
               card('工单总数', counts['ticket'], '含历史故障', 'bi-ticket-detailed', '#f59e0b',
                    '/app/tickets'),
               card('知识条目', counts['kb'], '故障案例与手册', 'bi-book', '#0891b2',
                    '/app/knowledge-base?category=故障案例'),
               card('备件档案', counts['spare'], '备件管理', 'bi-archive', '#16a34a', '/app/spare-parts'),
               card('商机跟进', counts['opp'], '销售管线', 'bi-lightbulb', '#475569',
                    '/app/sales?tab=opps'),
               card('合同总数', counts['contract'], '执行跟踪', 'bi-file-earmark-lock', '#ea580c',
                    '/app/sales?tab=contracts')]

    # ---- 快捷入口 ----
    if current_user.is_admin:
        quick_entries = [
            {'url': '/app/customers', 'title': '客户管理', 'sub': '客户信息维护', 'icon': 'bi-people'},
            {'url': '/app/devices', 'title': '设备管理', 'sub': '设备档案与密码', 'icon': 'bi-hdd-rack'},
            {'url': '/app/tickets', 'title': '工单管理', 'sub': '派单/接单/处理', 'icon': 'bi-ticket-detailed'},
            {'url': '/app/knowledge-base', 'title': '知识库', 'sub': '故障案例与手册', 'icon': 'bi-book'},
            {'url': '/app/system/users', 'title': '账号管理', 'sub': '账号与角色', 'icon': 'bi-people-fill'},
        ]
    elif role == 'operator':
        quick_entries = [
            {'url': '/app/devices', 'title': '设备管理', 'sub': '设备档案', 'icon': 'bi-hdd-rack'},
            {'url': '/app/tickets', 'title': '工单处理', 'sub': '我的工单', 'icon': 'bi-ticket-detailed'},
            {'url': '/app/task-schedule', 'title': '任务安排', 'sub': '执行计划巡检', 'icon': 'bi-calendar3-week'},
            {'url': '/app/inspections', 'title': '巡检记录', 'sub': '提交巡检报告', 'icon': 'bi-clipboard-check'},
            {'url': '/app/knowledge-base', 'title': '知识库', 'sub': '快速查询', 'icon': 'bi-book'},
        ]
    elif role == 'sales':
        quick_entries = [
            {'url': '/app/customers', 'title': '客户管理', 'sub': '客户信息', 'icon': 'bi-people'},
            {'url': '/app/sales?tab=opps', 'title': '商机跟进', 'sub': '阶段推进', 'icon': 'bi-lightbulb'},
            {'url': '/app/sales?tab=quotations', 'title': '报价单', 'sub': '生成报价', 'icon': 'bi-file-earmark-text'},
            {'url': '/app/sales?tab=contracts', 'title': '合同管理', 'sub': '合同执行', 'icon': 'bi-file-earmark-lock'},
            {'url': '/app/sales?tab=projects', 'title': '项目管理', 'sub': '项目进度', 'icon': 'bi-graph-up'},
        ]
    else:
        quick_entries = [
            {'url': '/app/customers', 'title': '客户管理', 'sub': '查看客户', 'icon': 'bi-people'},
            {'url': '/app/devices', 'title': '设备管理', 'sub': '查看设备', 'icon': 'bi-hdd-rack'},
            {'url': '/app/tickets', 'title': '工单管理', 'sub': '查看工单', 'icon': 'bi-ticket-detailed'},
            {'url': '/app/knowledge-base', 'title': '知识库', 'sub': '查看知识', 'icon': 'bi-book'},
        ]

    # 设备类型分布
    device_type_stats = []
    if role in ('admin', 'operator', 'viewer'):
        rows = db.session.query(Device.device_type, func.count(Device.id)) \
            .group_by(Device.device_type).order_by(func.count(Device.id).desc()).all()
        device_type_stats = [[r[0] or '未分类', r[1]] for r in rows]

    return ok({
        'counts': counts,
        'metrics': metrics,
        'quick_entries': quick_entries,
        'my_tasks': my_tasks,
        'expiring_devices': expiring_devices,
        'expiring_customers': expiring_customers,
        'recent_inspections': recent_inspections,
        'device_type_stats': device_type_stats,
    })


def _count(table):
    from sqlalchemy import text
    try:
        return db.session.execute(text(f'SELECT COUNT(*) FROM {table}')).scalar() or 0
    except Exception:
        return 0


# ==================== 设备管理 ====================
class _FormAdapter:
    """把 JSON dict 适配为表单风格（提供 getlist），复用 services 层现有逻辑"""

    def __init__(self, data):
        self._d = data or {}

    def get(self, key, default=None):
        return self._d.get(key, default)

    def getlist(self, key):
        v = self._d.get(key)
        if v is None:
            return []
        if isinstance(v, list):
            return v
        return [v]

    def to_dict(self):
        return self._d


def _device_payload(d, customer_map=None, rack_map=None, pwd_map=None):
    iface = parse_json(d.interface, default=[], field_name='device.interface')
    if not isinstance(iface, list):
        iface = []
    rack = (rack_map or {}).get(d.id)
    installs = d.rack_installs or []
    rack_install = max(installs, key=lambda item: item.id or 0) if installs else None
    pwd = (pwd_map or {}).get(d.id)
    return {
        'id': d.id,
        'customer_id': d.customer_id,
        'customer_name': (customer_map or {}).get(d.customer_id, ''),
        'device_name': d.device_name,
        'device_type': d.device_type or '',
        'brand': d.brand or '',
        'model': d.model or '',
        'serial_number': d.serial_number or '',
        'network_type': d.network_type or '',
        'ip_address': d.ip_address or '',
        'port': d.port,
        'username': d.username or '',
        'has_password': bool(d.password_encrypted),
        'login_method': d.login_method or '',
        'location': d.location or '',
        'power_supply': d.power_supply or '',
        'rated_power_w': d.rated_power_w,
        'interface': iface,
        'os_version': d.os_version or '',
        'rule_version': d.rule_version or '',
        'is_maintenance': bool(d.is_maintenance),
        'is_in_use': bool(d.is_in_use),
        'license_expiry': d.license_expiry.strftime('%Y-%m-%d') if d.license_expiry else '',
        'license_start': d.license_start.strftime('%Y-%m-%d') if d.license_start else '',
        'build_date': d.build_date.strftime('%Y-%m-%d') if d.build_date else '',
        'cert_expiry_date': d.cert_expiry_date.strftime('%Y-%m-%d') if d.cert_expiry_date else '',
        'license_remaining_days': (d.license_expiry - __import__('datetime').date.today()).days
        if d.license_expiry else None,
        # 机柜位置（最近一次上架记录）与上次改密信息，与导出口径一致（vue_export.build_rack_map/build_pwd_map）
        'rack_location': rack[0] if rack else '',
        'rack_name': rack[1] if rack else '',
        'rack_slot': rack[2] if rack else '',
        'rack_id': rack_install.rack_id if rack_install else None,
        'rack_install_id': rack_install.id if rack_install else None,
        'rack_start_u': rack_install.start_u if rack_install else None,
        'rack_occupy_u': rack_install.occupy_u if rack_install else 1,
        'pwd_changed_by': pwd[0] if pwd else '',
        'pwd_changed_at': pwd[1] if pwd else '',
        'remark': d.remark or '',
        'created_at': d.created_at.strftime('%Y-%m-%d %H:%M') if d.created_at else '',
    }


@vue_api_bp.route('/api/devices', methods=['GET'])
@login_required
@require_permission('device:view')
def api_device_list():
    """设备分页列表（DataTable 数据源）"""
    from models import Device as _Device, Customer as _Customer, RackInstall as _RI
    from sqlalchemy.orm import joinedload as _jl, selectinload as _sil

    page = request.args.get('page', 1, type=int)
    page_size = min(request.args.get('page_size', 20, type=int), 100)
    q = _Device.query.options(
        _jl(_Device.customer).joinedload(_Customer.region_rel),
        _sil(_Device.rack_installs).joinedload(_RI.rack_rel),
    )
    from utils.customer_scope import apply_customer_scope
    q = apply_customer_scope(q, _Device, current_user)
    from utils.device_filters import apply_device_filters
    q = apply_device_filters(q, _Device, _RI, {
        **request.args,
        'room_locations': request.args.getlist('room_locations[]') or
        request.args.getlist('room_locations') or request.args.get('room_location'),
    })

    total = q.count()
    rows = q.order_by(_Device.id.desc()).offset((page - 1) * page_size).limit(page_size).all()
    visible_customer_ids = {d.customer_id for d in rows if d.customer_id}
    customer_map = {c.id: c.name for c in _Customer.query.filter(
        _Customer.id.in_(visible_customer_ids)).all()} if visible_customer_ids else {}
    from blueprints.vue_export import build_rack_map, build_pwd_map
    rack_map = build_rack_map(rows)
    pwd_map = build_pwd_map(rows)
    return ok({
        'items': [_device_payload(d, customer_map, rack_map, pwd_map) for d in rows],
        'total': total, 'page': page, 'page_size': page_size,
    })


@vue_api_bp.route('/api/devices/tree', methods=['GET'])
@login_required
@require_permission('device:view')
def api_device_tree():
    """设备三级折叠树：市 → 客户 → 设备

    未关联客户的设备归「未关联客户」组（最后）；关联客户但无地区归「未分配地区」。
    与列表接口共用筛选参数（search/brand/device_type/is_in_use）。
    """
    from models import Device as _D, Customer as _C, Region as _R, RackInstall as _RI
    from sqlalchemy.orm import selectinload as _sil
    q = _D.query.options(_sil(_D.rack_installs).joinedload(_RI.rack_rel))
    from utils.customer_scope import apply_customer_scope
    q = apply_customer_scope(q, _D, current_user)
    from utils.device_filters import apply_device_filters
    q = apply_device_filters(q, _D, _RI, {
        **request.args,
        'room_locations': request.args.getlist('room_locations[]') or
        request.args.getlist('room_locations') or request.args.get('room_location'),
    })
    devices = q.order_by(_D.id.desc()).all()
    visible_customer_ids = {d.customer_id for d in devices if d.customer_id}
    customers = {c.id: c for c in _C.query.filter(
        _C.id.in_(visible_customer_ids)).all()} if visible_customer_ids else {}
    regions = {r.id: r for r in _R.query.all()}
    customer_map = {c.id: c.name for c in customers.values()}
    from blueprints.vue_export import build_rack_map, build_pwd_map
    rack_map = build_rack_map(devices)
    pwd_map = build_pwd_map(devices)

    def city_of(c):
        r = regions.get(c.region_id)
        if r:
            if r.parent_id:
                p = regions.get(r.parent_id)
                return p.name if p else r.name
            return r.name
        return c.city or ''

    cities = {}   # city -> {customer_id: {name, devices}}
    unassigned = []  # 未关联客户设备
    for d in devices:
        payload = _device_payload(d, customer_map, rack_map, pwd_map)
        c = customers.get(d.customer_id)
        if not c:
            unassigned.append(payload)
            continue
        cg = cities.setdefault(city_of(c), {})
        cg.setdefault(c.id, {'id': c.id, 'name': c.name, 'devices': []})['devices'].append(payload)

    tree = []
    for city, cg in cities.items():
        children = sorted(
            ({'id': cid, 'name': info['name'], 'device_count': len(info['devices']),
              'children': info['devices']} for cid, info in cg.items()),
            key=lambda x: x['name'])
        tree.append({'id': None, 'name': city or '未分配地区', 'region': True,
                     'customer_count': len(children),
                     'device_count': sum(len(x['children']) for x in children),
                     'children': children})
    tree.sort(key=lambda g: (g['name'] == '未分配地区', g['name']))
    if unassigned:
        tree.append({'id': None, 'name': '未关联客户', 'region': False,
                     'customer_count': 0, 'device_count': len(unassigned),
                     'children': unassigned})
    return ok({'tree': tree, 'total': len(devices)})


@vue_api_bp.route('/api/v2/devices/export', methods=['POST'])
@login_required
@require_permission('device:view')
def api_v2_device_export():
    """设备导出（JSON：base64 返回 xlsx；三类预设 + 自由列；含密码列 → 400 走申请流）"""
    import base64
    from sqlalchemy.orm import selectinload as _sil
    from utils.excel_export import export_xlsx
    from blueprints.vue_export import (resolve_device_columns, device_export_rows,
                                       build_rack_map, build_pwd_map,
                                       DEVICE_EXPORT_COLUMN_MAP, device_export_filename)
    from models import Device as _D, Customer as _C, RackInstall as _RI
    data = request.get_json(silent=True) or {}
    try:
        codes = resolve_device_columns(data.get('preset'), data.get('columns'))
    except ValueError as e:
        return fail(str(e), 400)
    if 'password' in codes:
        return fail('设备密码导出需走审核流程，请点击"导出申请"提交（原因必填）', 400)
    q = _D.query.options(
        _sil(_D.rack_installs).joinedload(_RI.rack_rel),
    )
    from utils.customer_scope import apply_customer_scope
    q = apply_customer_scope(q, _D, current_user)
    from utils.device_filters import apply_device_filters
    q = apply_device_filters(q, _D, _RI, data)
    devices = q.order_by(_D.id.desc()).all()
    visible_customer_ids = {d.customer_id for d in devices if d.customer_id}
    customer_map = {c.id: c.name for c in _C.query.filter(
        _C.id.in_(visible_customer_ids)).all()} if visible_customer_ids else {}
    headers = [DEVICE_EXPORT_COLUMN_MAP[c] for c in codes]
    rows = device_export_rows(devices, codes, customer_map,
                              build_rack_map(devices), build_pwd_map(devices))
    download_name = device_export_filename(
        customer_map.get(int(data['customer_id'])) if data.get('customer_id') else '',
        data.get('preset') or '')
    tmp_path, download_name = export_xlsx(headers, rows, download_name, sheet_name='设备信息')
    with open(tmp_path, 'rb') as fh:
        b64 = base64.b64encode(fh.read()).decode('ascii')
    try:
        os.remove(tmp_path)
    except OSError:
        pass
    from blueprints.vue_api_sys import audit_log
    from utils.export_audit import export_audit_detail
    audit_log('device:export', 'device', None,
              export_audit_detail(data, len(devices), codes))
    return ok({'filename': download_name, 'content': b64})


@vue_api_bp.route('/api/v2/devices/import', methods=['POST'])
@login_required
@require_permission('device:add')
@require_op_token()
def api_v2_device_import():
    """设备批量导入：同一端点支持预检与三种执行模式。"""
    from utils.upload import validate_upload, save_temp_upload, open_excel, cleanup_temp_file
    from utils.import_templates import get_import_field_mapping
    from models import Device as _D, Customer as _C, DeviceImportBatch
    from services.device_import_service import (
        execute_device_import, normalize_device_import_cell, prepare_device_import)
    encrypted_file = request.files.get('encrypted_file')
    plain_file = request.files.get('import_file')
    from services.credential_envelope_service import (
        consume_binary_request_envelope, purpose_required)
    encrypted_transport = bool(encrypted_file)
    tmp = None
    if encrypted_file:
        max_bytes = int(current_app.config.get('ENVELOPE_MAX_IMPORT_MB', 20)) * 1024 * 1024
        ciphertext = encrypted_file.read(max_bytes + 17)
        if len(ciphertext) > max_bytes + 16:
            return fail('加密导入文件超过大小限制', 400)
        try:
            consumed = consume_binary_request_envelope(
                'device.password.import',
                challenge_id=request.form.get('challenge_id', ''),
                iv=request.form.get('iv', ''),
                ciphertext=ciphertext,
                operation_token=request.headers.get('X-Operation-Token', ''),
                max_plaintext=max_bytes,
            )
            file_bytes = consumed.payload
        except Exception as exc:
            return fail(str(exc) or '安全信封无效或已失效，请重新操作', 400)
        import tempfile
        original_name = request.form.get('original_filename') or 'devices.xlsx'
        extension = os.path.splitext(original_name)[1].lower()
        if extension not in {'.xlsx', '.xls'}:
            return fail('不支持的设备导入文件类型', 400)
        from io import BytesIO
        from utils.upload_content import inspect_content, UnsafeUpload
        try:
            inspect_content(BytesIO(file_bytes), extension)
        except UnsafeUpload as exc:
            return fail(str(exc), 400)
        handle = tempfile.NamedTemporaryFile(delete=False, suffix=extension)
        try:
            handle.write(file_bytes)
        finally:
            handle.close()
        tmp = handle.name
    else:
        if purpose_required('device.password.import'):
            return fail('设备导入文件必须使用凭据传输信封', 400)
        if not plain_file:
            return fail('请选择要导入的 Excel 文件', 400)
        from services.credential_envelope_service import note_raw_credential_compat
        note_raw_credential_compat('device.password.import')
        ok_flag, err, _ = validate_upload(
            plain_file, {'.xlsx', '.xls'}, max_size_mb=20)
        if not ok_flag:
            return fail(err, 400)
        tmp = save_temp_upload(plain_file, suffix='.xlsx')
    try:
        import hashlib
        from uuid import uuid4
        with open(tmp, 'rb') as uploaded:
            file_sha256 = hashlib.sha256(uploaded.read()).hexdigest()
        wb, ws, err2 = open_excel(tmp, app=current_app)
        if err2:
            return fail(err2[0], 400)
        field_mapping = get_import_field_mapping('device')
        col_map = {
            field_mapping[str(cell.value).strip()]: index
            for index, cell in enumerate(ws[1])
            if cell.value and field_mapping.get(str(cell.value).strip())
        }
        if 'device_name' not in col_map:
            return fail('导入文件缺少必需列「名称」', 400)
        rows = []
        for row_no in range(2, ws.max_row + 1):
            row = {'_row': row_no, '_present': set(col_map)}
            for field, index in col_map.items():
                value = ws.cell(row=row_no, column=index + 1).value
                row[field] = normalize_device_import_cell(field, value)
            if any(value for key, value in row.items() if not key.startswith('_')):
                rows.append(row)

        import json
        try:
            mappings = json.loads(request.form.get('network_mappings') or '{}')
        except (TypeError, ValueError):
            return fail('网络类型映射格式无效', 400)
        mode = (request.form.get('mode') or 'create').strip()
        dry_run = str(request.form.get('dry_run') or '').lower() in {'1', 'true', 'yes'}
        clear_empty = str(request.form.get('clear_empty') or '').lower() in {'1', 'true', 'yes'}
        batch_id = (request.form.get('batch_id') or '').strip() or uuid4().hex
        if len(batch_id) > 64:
            return fail('导入批次号过长', 400)
        if not dry_run:
            previous = DeviceImportBatch.query.filter_by(batch_id=batch_id).first()
            if previous:
                if (previous.user_id != current_user.id or previous.file_sha256 != file_sha256 or
                        previous.mode != mode or bool(previous.clear_empty) != clear_empty):
                    return fail('导入批次号已用于其他文件或参数', 409)
                from utils.json_fields import parse_json
                previous_result = parse_json(previous.result_json, default={})
                previous_result['duplicate_submission'] = True
                # 批次记录与业务数据同事务落库；兼容旧批次尚无 committed 字段。
                previous_result['committed'] = True
                previous_result['dry_run'] = False
                return ok(previous_result)
        from utils.customer_scope import apply_customer_scope, has_full_customer_scope
        customers = {c.name: c for c in apply_customer_scope(
            _C.query, _C, current_user).all()}
        allow_unassigned = has_full_customer_scope(current_user)
        accessible_ids = {item[0] for item in apply_customer_scope(
            _D.query, _D, current_user).with_entities(_D.id).all()}
        try:
            prepared = prepare_device_import(
                rows, customers, accessible_ids, allow_unassigned, mode, mappings, clear_empty)
        except Exception as exc:
            db.session.rollback()
            return fail(str(exc) or '设备导入预检失败', 400)
        response = {
            **prepared['counts'],
            # 兼容旧客户端/自动化脚本；新界面统一使用 create/update。
            'created': prepared['counts']['create'],
            'updated': prepared['counts']['update'],
            'errors': prepared['errors'],
            'skip_details': prepared['skip_details'],
            'total_errors': prepared['counts']['failed'],
            'unknown_network_types': prepared['unknown_network_types'],
            'network_type_options': prepared['network_type_options'],
            'dry_run': dry_run,
            'committed': False,
            'batch_id': batch_id,
            'file_sha256': file_sha256,
        }
        if prepared['error_details']:
            import base64
            import io
            import openpyxl
            error_wb = openpyxl.Workbook()
            error_ws = error_wb.active
            error_ws.title = '导入错误'
            error_ws.append(['Excel行号', '设备名称', '错误原因'])
            for row_no, device_name, message in prepared['error_details']:
                error_ws.append([row_no, device_name, message])
            error_ws.freeze_panes = 'A2'
            error_ws.column_dimensions['A'].width = 14
            error_ws.column_dimensions['B'].width = 32
            error_ws.column_dimensions['C'].width = 80
            output = io.BytesIO()
            error_wb.save(output)
            response['errors_file'] = {
                'filename': '设备导入错误明细.xlsx',
                'content': base64.b64encode(output.getvalue()).decode('ascii'),
            }
        if dry_run or prepared['counts']['failed']:
            db.session.rollback()
            if not dry_run:
                from blueprints.vue_api_sys import audit_log
                audit_log('device:import_rejected', 'device', None,
                          f'批次={batch_id}; 模式={mode}; '
                          f'失败={response["failed"]}; 设备整批未写入')
            return ok(response)
        try:
            result = execute_device_import(
                prepared, operator_name=current_user.realname or current_user.username)
        except Exception as exc:
            db.session.rollback()
            current_app.logger.exception('设备批量导入执行失败: %s', exc)
            return fail(f'设备导入执行失败：{exc}', 400)
        from utils.json_fields import dumps_json
        # 该回执与设备变更一起提交；commit 失败只返回错误，不返回成功回执。
        response['committed'] = True
        db.session.add(DeviceImportBatch(
            batch_id=batch_id, user_id=current_user.id, file_sha256=file_sha256,
            mode=mode, clear_empty=clear_empty, result_json=dumps_json(response)))
        try:
            db.session.commit()
        except Exception as exc:
            db.session.rollback()
            current_app.logger.exception('设备批量导入提交失败: %s', exc)
            return fail(f'批量提交失败：{exc}', 400)
        for customer_id in result['customer_ids']:
            _sync_device_count(customer_id)
        from blueprints.vue_api_sys import audit_log
        audit_log('device:import', 'device', None,
                  f'批次={batch_id}; 模式={mode}; 新增={response["create"]}; 更新={response["update"]}; '
                  f'无变化={response["unchanged"]}; 密码更新={result["password_updates"]}; '
                  f'传输={"信封" if encrypted_transport else "兼容通道"}')
        return ok(response)
    finally:
        cleanup_temp_file(tmp)


@vue_api_bp.route('/api/v2/devices/batch-update', methods=['POST'])
@login_required
@require_permission('device:edit')
def api_v2_device_batch_update():
    """设备批量修改。

    普通字段：{device_ids, field, value}，field 限白名单（自有字段，日期/布尔自动转换）。
    机柜位置：{device_ids, rack_id, start_u, occupy_u} —— 迁移走旧上架记录后新建，
    机房位置/机柜号取目标机柜的 location/name；U 位范围与占用冲突校验（含批内互占），冲突整体回滚。
    """
    from services.device_service import _parse_date, normalize_device_choice, normalize_rated_power
    from blueprints.vue_api_asset import _check_u_range, _check_u_conflict
    from models import Device as _D, Rack as _R, RackInstall as _RI
    data = request.get_json(silent=True) or {}
    ids = [int(x) for x in (data.get('device_ids') or []) if x]
    if not ids:
        return fail('请选择要批量修改的设备', 400)
    from utils.customer_scope import apply_customer_scope
    devices = apply_customer_scope(
        _D.query.filter(_D.id.in_(ids)), _D, current_user).all()
    if len(devices) != len(ids):
        return fail('部分设备不存在、已删除或不在当前数据范围', 400)

    # ---------- 机柜位置批量迁移 ----------
    rack_custom_name = str(data.get('rack_custom_name') or '').strip()[:64]
    if 'rack_id' in data or rack_custom_name:
        customer_ids = {device.customer_id for device in devices}
        if len(customer_ids) != 1 or None in customer_ids:
            return fail('批量修改机柜号只能选择同一客户且已关联客户的设备', 400)
        customer_id = next(iter(customer_ids))
        if rack_custom_name:
            rack_location = str(data.get('rack_location') or '').strip()[:128]
            rack = _R.query.filter_by(
                customer_id=customer_id, name=rack_custom_name,
                location=rack_location,
            ).order_by(_R.id).first()
            if not rack:
                rack = _R(customer_id=customer_id, name=rack_custom_name,
                          location=rack_location, total_u=42)
                db.session.add(rack)
                try:
                    db.session.flush()
                except Exception as e:
                    db.session.rollback()
                    current_app.logger.exception('批量修改设备时创建机柜失败: %s', e)
                    return fail(f'创建机柜失败：{e}', 400)
        else:
            try:
                rack_id = int(data['rack_id'])
            except (TypeError, ValueError):
                return fail('机柜参数无效', 400)
            rack = _R.query.get(rack_id)
        if not rack:
            return fail('机柜不存在', 404)
        if rack.customer_id != customer_id:
            return fail('设备与机柜必须属于同一客户', 400)
        try:
            start_u = int(data.get('start_u') or 1)
            occupy_u = int(data.get('occupy_u') or 1)
            rated_w = int(data.get('rated_w') or 0)
        except (TypeError, ValueError):
            if rack_custom_name:
                db.session.rollback()
            return fail('机柜 U 位参数无效', 400)
        try:
            _check_u_range(rack, start_u, occupy_u)
        except ValueError as e:
            if rack_custom_name:
                db.session.rollback()
            return fail(str(e), 400)
        # 基线 = 该机柜现有占用（排除本次迁移设备的旧记录，旧记录将删除）
        moving_ids = set(ids)
        by_id = {d.id: d for d in devices}
        baseline = [i for i in rack.installs if i.device_id not in moving_ids]
        # 批内自动连续排布：第 i 台起始 U = start_u + i*occupy_u，逐台范围/冲突校验（含批内互占）
        assignments = []  # (device, start_u)
        for i, did in enumerate(ids):
            cur_start = start_u + i * occupy_u
            try:
                _check_u_range(rack, cur_start, occupy_u)
                _check_u_conflict(baseline, cur_start, occupy_u)
            except ValueError as e:
                db.session.rollback()
                return fail(str(e), 400)
            baseline.append(_RI(rack_id=rack.id, device_id=did, start_u=cur_start,
                                occupy_u=occupy_u))
            assignments.append((by_id[did], cur_start))
        try:
            for d, cur_start in assignments:
                # 迁移走旧上架记录（防旧机柜幽灵占位），新建当前机柜记录
                for inst in d.rack_installs or []:
                    db.session.delete(inst)
                db.session.add(_RI(rack_id=rack.id, device_id=d.id, start_u=cur_start,
                                   occupy_u=occupy_u, rated_w=rated_w))
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            current_app.logger.exception('设备批量迁移机柜失败: %s', e)
            return fail(f'批量迁移机柜失败：{e}', 400)
        from blueprints.vue_api_sys import audit_log
        audit_log('device:batch_update', 'device', None,
                  f'批量迁移 {len(devices)} 台设备至机柜「{rack.name}」U{start_u}+')
        return ok({'count': len(devices)})

    # ---------- 普通字段批量修改 ----------
    field = (data.get('field') or '').strip()
    value = data.get('value')
    TEXT_FIELDS = {'location', 'power_supply', 'network_type', 'brand', 'model',
                   'device_type', 'remark'}
    BOOL_FIELDS = {'is_in_use', 'is_maintenance'}
    DATE_FIELDS = {'build_date', 'license_start', 'license_expiry', 'cert_expiry_date'}
    NUMBER_FIELDS = {'rated_power_w'}
    if field == 'rack_location':
        # 机房位置：已上架设备更新所在机柜 Rack.location；未上架设备写入自身 rack_location。全部生效
        text = str(value or '').strip()
        for d in devices:
            installs = d.rack_installs or []
            if installs:
                inst = max(installs, key=lambda x: x.id or 0)
                if inst.rack_rel:
                    inst.rack_rel.location = text
                    continue
            d.rack_location = text
        db.session.commit()
        from blueprints.vue_api_sys import audit_log
        audit_log('device:batch_update', 'device', None,
                  f'批量修改 {len(devices)} 台设备机房位置为「{text}」')
        return ok({'count': len(devices)})
    if field not in TEXT_FIELDS | BOOL_FIELDS | DATE_FIELDS | NUMBER_FIELDS:
        return fail('不支持的批量修改字段', 400)
    try:
        if field in BOOL_FIELDS:
            parsed = bool(value) if isinstance(value, bool) else str(value).strip().lower() in ('1', 'true', 'on', '是')
        elif field in DATE_FIELDS:
            parsed = _parse_date(value) if value else None
        elif field == 'rated_power_w':
            parsed = normalize_rated_power(value)
        elif field in {'location', 'power_supply'}:
            parsed = normalize_device_choice(field, value)
        else:
            parsed = str(value or '').strip()
        for d in devices:
            setattr(d, field, parsed)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        current_app.logger.exception('设备批量修改失败: %s', e)
        return fail(f'批量修改失败：{e}', 400)
    from blueprints.vue_api_sys import audit_log
    audit_log('device:batch_update', 'device', None,
              f'批量修改 {len(devices)} 台设备字段 {field}')
    for cid in {d.customer_id for d in devices if d.customer_id}:
        try:
            _sync_device_count(cid)
        except Exception:
            current_app.logger.exception('批量修改后刷新客户 %s 设备数失败', cid)
    return ok({'count': len(devices)})


@vue_api_bp.route('/api/devices/<int:device_id>/related', methods=['GET'])
@login_required
@require_permission('device:view')
def api_device_related(device_id):
    """设备反向关联：关联工单（related_device_id）+ 巡检记录（任务 device_ids_json 反查）"""
    from models import Device as _D, Ticket as _TK, InspectionTask as _IT, Inspection as _IC
    from utils.customer_scope import require_device_access
    require_device_access(current_user, _D.query.get_or_404(device_id))
    tickets = [{'id': t.id, 'number': t.number, 'title': t.title, 'status': t.status,
                'created_at': t.created_at.strftime('%Y-%m-%d') if t.created_at else ''}
               for t in _TK.query.filter_by(related_device_id=device_id)
               .order_by(_TK.id.desc()).limit(50).all()]
    inspections = []
    task_ids = []
    for t in _IT.query.filter(_IT.device_ids_json.isnot(None)).all():
        from utils.json_fields import parse_json
        try:
            ids = {int(x) for x in parse_json(t.device_ids_json, [], 'task.device_ids_json')}
        except (ValueError, TypeError):
            continue
        if device_id in ids:
            task_ids.append(t.id)
    if task_ids:
        rows = _IC.query.filter(_IC.task_id.in_(task_ids)).order_by(_IC.id.desc()).limit(50).all()
        inspections = [{'id': i.id, 'title': i.title, 'task_title': i.task_rel.title if i.task_rel else '',
                        'overall_status': i.overall_status or '',
                        'review_status': i.review_status or _const.REVIEW_DRAFT_LABEL,
                        'inspection_date': i.inspection_date.strftime('%Y-%m-%d') if i.inspection_date else ''}
                       for i in rows]
    return ok({'tickets': tickets, 'inspections': inspections})


@vue_api_bp.route('/api/devices/<int:device_id>', methods=['GET'])
@login_required
@require_permission('device:view')
def api_device_get(device_id):
    from models import Device as _Device
    d = _Device.query.get_or_404(device_id)
    from utils.customer_scope import require_device_access
    require_device_access(current_user, d)
    from blueprints.vue_export import build_rack_map, build_pwd_map
    return ok(_device_payload(d, {d.customer_id: d.customer.name if d.customer else ''},
                              build_rack_map([d]), build_pwd_map([d])))


@vue_api_bp.route('/api/devices', methods=['POST'])
@login_required
@require_permission('device:add')
@require_op_token(when=lambda: bool((request.get_json(silent=True) or {}).get('password')) or
                  bool((request.get_json(silent=True) or {}).get('credential_envelope')))
def api_device_create():
    from services.device_service import create_device_from_form
    data = request.get_json(silent=True) or {}
    from services.credential_envelope_service import apply_credential_field
    try:
        data, password_enveloped = apply_credential_field(
            data, 'device.password.create', field='password')
    except Exception as e:
        return fail(str(e) or '设备凭据处理失败', 400)
    from utils.customer_scope import has_full_customer_scope, require_customer_access
    if not data.get('customer_id') and not has_full_customer_scope(current_user):
        return fail('受限数据范围用户创建设备时必须选择可见客户', 400)
    require_customer_access(current_user, data.get('customer_id'))
    # checkbox 归一化：JSON boolean → service 期望 'on'
    form = dict(data)
    form['is_maintenance'] = 'on' if data.get('is_maintenance') else ''
    form['is_in_use'] = 'on' if data.get('is_in_use', True) else ''
    try:
        d = create_device_from_form(_FormAdapter(form))
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return fail(str(e) or '设备创建失败', 400)
    _sync_device_count(d.customer_id)
    if data.get('password'):
        from blueprints.vue_api_sys import audit_log
        source = '传输信封' if password_enveloped else '兼容通道'
        audit_log('device:password_change', 'device', d.id,
                  f'创建设备「{d.device_name}」并设置登录密码（{source}）')
    return ok({'id': d.id})


@vue_api_bp.route('/api/devices/<int:device_id>', methods=['PUT'])
@login_required
@require_permission('device:edit')
@require_op_token(when=lambda: bool((request.get_json(silent=True) or {}).get('password')) or
                  bool((request.get_json(silent=True) or {}).get('credential_envelope')))
def api_device_update(device_id):
    from services.device_service import update_device_from_form
    from flask_login import current_user as _cu
    data = request.get_json(silent=True) or {}
    from services.credential_envelope_service import apply_credential_field
    try:
        data, password_enveloped = apply_credential_field(
            data, 'device.password.update', target_id=device_id, field='password')
    except Exception as e:
        return fail(str(e) or '设备凭据处理失败', 400)
    from models import Device as _Device
    from utils.customer_scope import require_device_access, require_customer_access
    existing_device = _Device.query.get_or_404(device_id)
    require_device_access(current_user, existing_device)
    require_customer_access(current_user, data.get('customer_id', existing_device.customer_id))
    form = dict(data)
    form['is_maintenance'] = 'on' if data.get('is_maintenance') else ''
    form['is_in_use'] = 'on' if data.get('is_in_use') else ''
    form['changed_by_name'] = _cu.realname or _cu.username
    try:
        d = update_device_from_form(device_id, _FormAdapter(form))
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return fail(str(e) or '设备更新失败', 400)
    _sync_device_count(d.customer_id)
    if data.get('password'):
        from blueprints.vue_api_sys import audit_log
        source = '传输信封' if password_enveloped else '兼容通道'
        audit_log('device:password_change', 'device', d.id,
                  f'修改设备「{d.device_name}」登录密码（{source}）')
    return ok({'id': d.id})


@vue_api_bp.route('/api/devices/<int:device_id>', methods=['DELETE'])
@login_required
@require_permission('device:delete')
def api_device_delete(device_id):
    from services.device_service import delete_device
    from models import Device as _D
    d = _D.query.get_or_404(device_id)
    from utils.customer_scope import require_device_access
    require_device_access(current_user, d)
    from blueprints.vue_api_sys import audit_log
    audit_log('device:delete', 'device', device_id, f'删除设备「{d.device_name}」')
    try:
        cid = delete_device(device_id)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return fail(str(e) or '设备删除失败', 400)
    if cid:
        try:
            _sync_device_count(cid)
        except Exception:
            current_app.logger.exception('设备删除后刷新客户 %s 设备数失败', cid)
    return ok(None)


def _scoped_batch_devices(raw_ids):
    from models import Device as _Device
    try:
        ids = list(dict.fromkeys(int(value) for value in (raw_ids or []) if value))
    except (TypeError, ValueError):
        return [], [], '设备 ID 参数无效'
    if not ids or len(ids) > 500:
        return [], ids, '请选择 1-500 台设备'
    from utils.customer_scope import apply_customer_scope
    devices = apply_customer_scope(
        _Device.query.filter(_Device.id.in_(ids)), _Device, current_user).all()
    if len(devices) != len(ids):
        return [], ids, '部分设备不存在或不在当前数据范围'
    by_id = {device.id: device for device in devices}
    return [by_id[item_id] for item_id in ids], ids, ''


@vue_api_bp.route('/api/v2/devices/batch-delete/preview', methods=['POST'])
@login_required
@require_permission('device:delete')
def api_v2_device_batch_delete_preview():
    from services.device_service import preview_device_delete
    data = request.get_json(silent=True) or {}
    devices, _ids, error = _scoped_batch_devices(data.get('device_ids'))
    if error:
        return fail(error, 400)
    return ok(preview_device_delete(devices))


@vue_api_bp.route('/api/v2/devices/batch-delete', methods=['POST'])
@login_required
@require_permission('device:delete')
def api_v2_device_batch_delete():
    from services.device_service import delete_devices, preview_device_delete
    data = request.get_json(silent=True) or {}
    devices, ids, error = _scoped_batch_devices(data.get('device_ids'))
    if error:
        return fail(error, 400)
    impact = preview_device_delete(devices)
    try:
        customer_ids = delete_devices(devices)
    except Exception as exc:
        current_app.logger.exception('设备批量删除失败: %s', exc)
        return fail(f'批量删除失败：{exc}', 400)
    for customer_id in customer_ids:
        _sync_device_count(customer_id)
    from blueprints.vue_api_sys import audit_log
    audit_log('device:batch_delete', 'device', None,
              f'批量删除 {len(ids)} 台设备；IDs={ids}; '
              f'工单={impact["tickets"]}; 巡检任务={impact["inspection_tasks"]}; '
              f'配置备份={impact["config_backups"]}; 机柜={impact["rack_installs"]}')
    return ok({'count': len(ids)})


@vue_api_bp.route('/api/v2/devices/<int:device_id>/reveal-password', methods=['POST'])
@limiter.limit('5 per minute;30 per hour')
@login_required
@require_permission('device:reveal')
@require_op_token(external_required=True)
def api_device_reveal_password(device_id):
    """查看设备明文密码（审计）。

    注意：路径用 /api/v2 前缀——blueprints/asset 已有同路径 /api/devices/<id>/reveal-password
    （SSR 前端在用），注册顺序上 asset 先注册，同 rule 会被遮蔽。
    """
    from utils.crypto import decrypt_password
    from models import Device as _Device, PasswordHistory as _PH
    data = request.get_json(silent=True) or {}
    credential_envelope = data.get('credential_envelope')
    consumed = None
    if credential_envelope:
        from services.credential_envelope_service import consume_request_envelope
        try:
            consumed = consume_request_envelope(
                'device.password.reveal', credential_envelope, target_id=device_id,
                operation_token=request.headers.get('X-Operation-Token', ''))
        except Exception as e:
            return fail(str(e) or '安全信封无效或已失效，请重新操作', 400)
        history_id = consumed.payload.get('history_id')
        bound_history_id = consumed.history_id
        if (str(history_id) if history_id not in (None, '') else None) != bound_history_id:
            return fail('安全信封无效或已失效，请重新操作', 400)
    else:
        from services.credential_envelope_service import purpose_required
        if purpose_required('device.password.reveal'):
            return fail('敏感字段必须使用凭据传输信封', 400)
        history_id = data.get('history_id')
    d = _Device.query.get_or_404(device_id)
    from utils.customer_scope import require_device_access
    require_device_access(current_user, d)
    if history_id:
        h = _PH.query.filter_by(id=int(history_id), device_id=device_id).first()
        if not h:
            return fail('历史记录不存在', 404)
        pwd = decrypt_password(h.password_encrypted) if h.password_encrypted else ''
        kind = f'历史密码(#{h.id})'
    else:
        pwd = decrypt_password(d.password_encrypted) if d.password_encrypted else ''
        kind = '当前密码'
    current_app.logger.info(
        '密码查看审计(Vue): 用户[%s] 查看设备[%s](id=%s) %s, IP=%s',
        current_user.username, d.device_name, d.id, kind, request.remote_addr)
    # 审计写表（供 admin 审计查询页）
    from blueprints.vue_api_sys import audit_log
    audit_log('device:reveal', 'device', d.id, f'查看设备「{d.device_name}」{kind}')
    from utils.access_control import client_ip
    from utils.security_events import note_password_reveal
    note_password_reveal(current_user.id, current_user.username, d.id, client_ip())
    if consumed:
        return ok({'credential_envelope': consumed.encrypt_response({
            'password': pwd,
            'kind': 'history' if history_id else 'current',
            'history_id': int(history_id) if history_id else None,
        })})
    return ok({'password': pwd})


@vue_api_bp.route('/api/v2/devices/<int:device_id>/password-copy-audit', methods=['POST'])
@limiter.limit('10 per minute;60 per hour')
@login_required
@require_permission('device:reveal')
def api_device_password_copy_audit(device_id):
    from models import Device as _Device
    from blueprints.vue_api_sys import audit_log
    device = _Device.query.get_or_404(device_id)
    from utils.customer_scope import require_device_access
    require_device_access(current_user, device)
    audit_log('device:password_copy', 'device', device.id,
              f'复制设备「{device.device_name}」密码到剪贴板')
    return ok(None)


@vue_api_bp.route('/api/v2/devices/<int:device_id>/password-history', methods=['GET'])
@login_required
@require_permission('device:view')
def api_device_password_history(device_id):
    """历史密码列表（不含明文）"""
    from models import Device as _D, PasswordHistory as _PH
    from utils.customer_scope import require_device_access
    require_device_access(current_user, _D.query.get_or_404(device_id))
    rows = _PH.query.filter_by(device_id=device_id)\
        .order_by(_PH.id.desc()).limit(50).all()
    return ok([{
        'id': h.id,
        'changed_by': h.changed_by or '-',
        'created_at': h.created_at.strftime('%Y-%m-%d %H:%M') if h.created_at else '-',
        'remark': h.remark or '-',
    } for h in rows])


# ==================== 设备配置备份（V22：巡检同步可见 + 受控下载/在线查看） ====================
@vue_api_bp.route('/api/devices/<int:device_id>/config-backups', methods=['GET'])
@login_required
@require_permission('device:view')
def api_device_config_backups(device_id):
    """设备配置备份列表（含巡检上传同步的记录）"""
    from models import Device as _D, DeviceConfigBackup as _DCB, SubmissionAsset as _SA
    from utils.customer_scope import require_device_access
    require_device_access(current_user, _D.query.get_or_404(device_id))
    rows = _DCB.query.filter_by(device_id=device_id).order_by(_DCB.id.desc()).limit(50).all()
    asset_names = {}
    if rows:
        assets = _SA.query.filter(
            _SA.target_id.in_([row.id for row in rows]),
            _SA.asset_type.in_(('config_text', 'config_zip')),
        ).order_by(_SA.id.desc()).all()
        for asset in assets:
            if asset.file_name:
                asset_names.setdefault(asset.target_id, asset.file_name)
    return ok([{
        'id': b.id,
        'backup_type': b.backup_type or '',
        'backup_method': b.backup_method or '',
        'backup_date': b.backup_date.strftime('%Y-%m-%d') if b.backup_date else '',
        'has_content': bool(b.config_content),
        'has_file': bool(b.file_path),
        'file_name': asset_names.get(b.id) or (b.file_path or '').split('/')[-1] or '',
        'checksum': (b.checksum or '')[:10],
        'created_by': b.created_by or '',
        'created_at': b.created_at.strftime('%Y-%m-%d %H:%M') if b.created_at else '',
    } for b in rows])


@vue_api_bp.route('/api/devices/config-backup/<int:backup_id>/download', methods=['GET'])
@login_required
@require_permission('device:view')
@require_op_token(external_required=True)
def api_device_config_backup_download(backup_id):
    """配置备份文件受控下载（防路径穿越，替代静态裸暴露）"""
    from models import DeviceConfigBackup as _DCB
    b = _DCB.query.get_or_404(backup_id)
    from utils.customer_scope import require_device_access
    require_device_access(current_user, b.device_rel)
    if not b.file_path:
        return fail('该备份无附件文件', 404)
    full = os.path.realpath(os.path.join('static', b.file_path))
    base = os.path.realpath(os.path.join('static', 'uploads'))
    if not full.startswith(base + os.sep) or not os.path.isfile(full):
        return fail('文件不存在', 404)
    from blueprints.vue_api_sys import audit_log
    audit_log('device:config_download', 'device', b.device_id, f'下载配置备份 {b.id}')
    response = send_from_directory(os.path.dirname(full), os.path.basename(full), as_attachment=True)
    response.headers['Cache-Control'] = 'no-store'
    return response


@vue_api_bp.route('/api/devices/config-backup/<int:backup_id>/content', methods=['GET'])
@login_required
@require_permission('device:view')
@require_op_token(external_required=True)
def api_device_config_backup_content(backup_id):
    """配置文本在线查看"""
    from models import DeviceConfigBackup as _DCB
    b = _DCB.query.get_or_404(backup_id)
    from utils.customer_scope import require_device_access
    require_device_access(current_user, b.device_rel)
    from blueprints.vue_api_sys import audit_log
    audit_log('device:config_view', 'device', b.device_id, f'查看配置备份 {b.id}')
    response = ok({'id': b.id, 'content': b.config_content or ''})
    response.headers['Cache-Control'] = 'no-store'
    return response


@vue_api_bp.route('/api/devices/<int:device_id>/config-backup', methods=['POST'])
@login_required
@require_permission('device:edit')
def api_device_config_backup_add(device_id):
    """新增配置备份（multipart：config_content / backup_type / config_file）"""
    import hashlib
    from datetime import date as _date
    from utils.upload import validate_upload
    from utils.upload_content import TEXT_EXTENSIONS
    from models import DeviceConfigBackup as _DCB
    from models import Device as _D
    from utils.customer_scope import require_device_access
    require_device_access(current_user, _D.query.get_or_404(device_id))
    content = request.form.get('config_content', '')
    backup_type = request.form.get('backup_type', '运行配置')
    backup_method = request.form.get('backup_method', '手动输入')
    file_path = ''
    f = request.files.get('config_file')
    if f and f.filename:
        valid, error, safe_name = validate_upload(f, TEXT_EXTENSIONS, max_size_mb=20)
        if not valid:
            return fail(error, 400)
        upload_dir = os.path.join(current_app.root_path, 'static', 'uploads', 'configs', str(device_id))
        os.makedirs(upload_dir, exist_ok=True)
        from uuid import uuid4
        ts = uuid4().hex
        name_base, name_ext = os.path.splitext(safe_name)
        safe_name = f'{name_base}_{ts}{name_ext}'
        full_path = os.path.join(upload_dir, safe_name)
        save_uploaded_file(f, full_path)
        file_path = f'uploads/configs/{device_id}/{safe_name}'
        backup_method = '文件上传'
        if not content:
            try:
                with open(full_path, 'r', encoding='utf-8', errors='replace') as fh:
                    content = fh.read()
            except Exception:
                pass
    if not content and not file_path:
        return fail('请填写配置内容或上传配置文件', 400)
    checksum = hashlib.md5(content.encode('utf-8')).hexdigest() if content else ''
    backup = _DCB(
        device_id=device_id, backup_type=backup_type, config_content=content,
        backup_method=backup_method, backup_date=_date.today(),
        file_path=file_path, checksum=checksum,
        created_by=(current_user.realname or current_user.username),
    )
    db.session.add(backup)
    db.session.commit()
    return ok({'id': backup.id})


@vue_api_bp.route('/api/devices/config-backup/<int:backup_id>/delete', methods=['POST'])
@login_required
@require_permission('device:delete')
def api_device_config_backup_delete(backup_id):
    """删除配置备份（含关联文件）"""
    import os as _os
    from models import DeviceConfigBackup as _DCB
    backup = _DCB.query.get_or_404(backup_id)
    from utils.customer_scope import require_device_access
    require_device_access(current_user, backup.device_rel)
    if backup.file_path:
        full = _os.path.join(current_app.root_path, 'static', backup.file_path.replace('/', _os.sep))
        if _os.path.exists(full):
            try:
                _os.remove(full)
            except Exception:
                pass
    db.session.delete(backup)
    db.session.commit()
    return ok(None)


@vue_api_bp.route('/api/devices/config-backup/<int:backup_id>/rollback', methods=['POST'])
@login_required
@require_permission('device:edit')
def api_device_config_backup_rollback(backup_id):
    """回滚：把选中版本内容写为新备份（标记来源，不覆盖历史）"""
    import hashlib
    from datetime import date as _date
    from models import DeviceConfigBackup as _DCB
    src = _DCB.query.get_or_404(backup_id)
    from utils.customer_scope import require_device_access
    require_device_access(current_user, src.device_rel)
    content = src.config_content or ''
    checksum = hashlib.md5(content.encode('utf-8')).hexdigest() if content else ''
    backup = _DCB(
        device_id=src.device_id, backup_type=src.backup_type, config_content=content,
        backup_method=f'回滚自 #{src.id}', backup_date=_date.today(),
        checksum=checksum,
        created_by=(current_user.realname or current_user.username),
    )
    db.session.add(backup)
    db.session.commit()
    return ok({'id': backup.id})


@vue_api_bp.route('/api/devices/config-backup/diff', methods=['GET'])
@login_required
@require_permission('device:view')
@require_op_token(external_required=True)
def api_device_config_backup_diff():
    """两版本逐行对比"""
    from blueprints.asset.config_backups import _compute_config_diff
    from models import DeviceConfigBackup as _DCB
    a_id = request.args.get('a', type=int)
    b_id = request.args.get('b', type=int)
    if not a_id or not b_id or a_id == b_id:
        return fail('请选择两个不同的版本进行对比', 400)
    ba = _DCB.query.get(a_id)
    bb = _DCB.query.get(b_id)
    if not ba or not bb:
        return fail('备份版本不存在', 404)
    from utils.customer_scope import require_device_access
    require_device_access(current_user, ba.device_rel)
    require_device_access(current_user, bb.device_rel)
    from blueprints.vue_api_sys import audit_log
    audit_log('device:config_diff', 'device', ba.device_id, f'对比配置备份 {a_id}/{b_id}')
    response = ok({'lines': _compute_config_diff(ba.config_content or '', bb.config_content or '')})
    response.headers['Cache-Control'] = 'no-store'
    return response


def _sync_device_count(customer_id):
    """同步客户 device_count 冗余字段（委托统一入口 services.device_service）"""
    from services.device_service import sync_customer_device_count
    return sync_customer_device_count(customer_id)


def _count_by(table, col, value):
    from sqlalchemy import text
    return db.session.execute(
        text(f'SELECT COUNT(*) FROM {table} WHERE {col} = :v'), {'v': value}).scalar() or 0


# ==================== 通知中心 ====================
from utils.notifications import notify  # noqa: E402  (统一入口，详见 utils/notifications.py)


@vue_api_bp.route('/api/notifications', methods=['GET'])
@login_required
def api_notifications():
    """通知列表：全部（按时间倒序，limit 50）"""
    from models import Notification
    rows = Notification.query.filter_by(user_id=current_user.id)\
        .order_by(Notification.id.desc()).limit(50).all()
    return ok({'items': [{
        'id': n.id, 'category': n.category, 'title': n.title,
        'content': n.content or '', 'link': n.link, 'is_read': bool(n.is_read),
        'created_at': n.created_at.strftime('%m-%d %H:%M') if n.created_at else '',
    } for n in rows]})


@vue_api_bp.route('/api/notifications/unread-count', methods=['GET'])
@login_required
def api_notifications_unread():
    from models import Notification
    cnt = Notification.query.filter_by(user_id=current_user.id, is_read=False).count()
    return ok({'unread': cnt})


@vue_api_bp.route('/api/notifications/read', methods=['POST'])
@login_required
def api_notifications_read():
    """已读：传 ids 数组或全部已读（不传 ids）"""
    from models import Notification
    data = request.get_json(silent=True) or {}
    ids = data.get('ids')
    if ids:
        Notification.query.filter(
            Notification.id.in_(ids), Notification.user_id == current_user.id
        ).update({'is_read': True}, synchronize_session=False)
    else:
        Notification.query.filter_by(user_id=current_user.id, is_read=False)\
            .update({'is_read': True}, synchronize_session=False)
    db.session.commit()
    return ok(None)


# ==================== 全局搜索 ====================
@vue_api_bp.route('/api/search', methods=['GET'])
@login_required
def api_global_search():
    """跨模块搜索：设备/客户/工单/知识库，各限 5 条，按权限过滤"""
    q = (request.args.get('q') or '').strip()
    if not q or len(q) < 2:
        return ok({'devices': [], 'customers': [], 'tickets': [], 'knowledge': []})
    result = {'devices': [], 'customers': [], 'tickets': [], 'knowledge': []}

    if has_permission('device:view'):
        from models import Device, Customer
        from utils.customer_scope import apply_customer_scope
        device_q = apply_customer_scope(Device.query, Device, current_user)
        rows = device_q.filter(
            Device.device_name.contains(q) | Device.ip_address.contains(q)
        ).order_by(Device.id.desc()).limit(5).all()
        customer_ids = {d.customer_id for d in rows if d.customer_id}
        cname_map = {c.id: c.name for c in Customer.query.filter(
            Customer.id.in_(customer_ids)).all()} if customer_ids else {}
        result['devices'] = [{'id': d.id, 'title': d.device_name,
                              'sub': f"{cname_map.get(d.customer_id, '')} · {d.ip_address or ''}"}
                             for d in rows]

    if has_permission('customer:view'):
        from models import Customer
        from utils.customer_scope import apply_customer_scope
        customer_q = apply_customer_scope(Customer.query, Customer, current_user)
        rows = customer_q.filter(
            Customer.name.contains(q) | Customer.contact_person.contains(q) |
            Customer.phone.contains(q)
        ).order_by(Customer.id.desc()).limit(5).all()
        result['customers'] = [{'id': c.id, 'title': c.name,
                                'sub': f"{c.contact_person or ''} · {c.phone or ''}"} for c in rows]

    if has_permission('ticket:view'):
        from models import Ticket
        rows = Ticket.query.filter(Ticket.title.contains(q) | Ticket.number.contains(q))\
            .order_by(Ticket.id.desc()).limit(5).all()
        result['tickets'] = [{'id': t.id, 'title': t.title,
                              'sub': f"{t.number} · {t.status}"} for t in rows]

    if has_permission('kb:view'):
        from models import KnowledgeBase
        rows = KnowledgeBase.query.filter(KnowledgeBase.title.contains(q))\
            .order_by(KnowledgeBase.id.desc()).limit(5).all()
        result['knowledge'] = [{'id': k.id, 'title': k.title,
                                'sub': k.category or ''} for k in rows]

    return ok(result)


# ==================== 任务看板（巡检任务） ====================
_FAR_EPOCH = 4102444800  # 2100-01-01 哨兵：无时间项的待办沉底（升序排序时排最后）


def _sort_epoch(v):
    """datetime/date → 可比较 epoch 秒（PG 的 Date 列返回 date，无 .timestamp()）；None → 哨兵"""
    if v is None:
        return _FAR_EPOCH
    from datetime import datetime as _dt
    if isinstance(v, _dt):
        return v.timestamp()
    return _dt(v.year, v.month, v.day).timestamp()


def _apply_task_scope(query, user):
    """任务数据角色自动匹配（看板 / 工作台待办共用）：
    - 有 task:dispatch → 全部（含未指派）
    - 部门主管（无派发权）→ 本部门任务 + 未指派 + 本人派发
    - 其余（普通工程师）→ 仅指派给自己的任务
    返回 (query, scope: 'all'|'dept'|'mine')
    """
    from models import InspectionTask as _IT, User as _U
    from sqlalchemy import or_ as _or_
    from utils.permission import has_permission as _hp, is_supervisor as _sup

    if _hp('task:dispatch'):
        return query, 'all'
    if _sup(user) and getattr(user, 'department_id', None):
        dept_user_ids = [u.id for u in
                         _U.query.filter_by(department_id=user.department_id).all()]
        if dept_user_ids:
            query = query.filter(_or_(
                _IT.assigned_to_user_id.in_(dept_user_ids),
                _IT.assigned_to_user_id.is_(None),
                _IT.dispatched_by == user.id,
            ))
        return query, 'dept'
    return query.filter(_IT.assigned_to_user_id == user.id), 'mine'


def _task_payload(t, customer_map=None):
    from datetime import date
    from services.task_schedule_service import task_timing_payload
    today = date.today()
    overdue = (
        t.status in (_const.TASK_PENDING, _const.TASK_SCHEDULED, _const.TASK_RUNNING, _const.TASK_RETURNED)
        and t.planned_end
        and t.planned_end < today
    )
    return {
        'id': t.id,
        'title': t.title,
        'status': t.status,
        'task_type': t.task_type or '',
        'customer_id': t.customer_id,
        'customer_name': (customer_map or {}).get(t.customer_id, ''),
        'planned_start': t.planned_start.strftime('%m-%d') if t.planned_start else '',
        'planned_end': t.planned_end.strftime('%m-%d') if t.planned_end else '',
        'scheduled_start': (
            t.scheduled_start.strftime('%m-%d') if t.scheduled_start else ''),
        'scheduled_end': (
            t.scheduled_end.strftime('%m-%d') if t.scheduled_end else ''),
        'assigned_to_user_id': t.assigned_to_user_id,
        'assigned_to_name': t.assignee_rel.realname or t.assignee_rel.username
        if t.assignee_rel else '',
        'estimated_effort': t.estimated_effort,
        **task_timing_payload(t),
        'overdue': overdue,
        'priority': t.priority or '中',
    }


@vue_api_bp.route('/api/task-board', methods=['GET'])
@login_required
@require_permission('task:schedule')
def api_task_board():
    """任务看板：按状态分组；逾期任务标记；支持客户/负责人筛选。

    角色自动匹配（V22）：有 task:dispatch 看全部；部门主管（无派发权）只看本部门
    （含未指派与本人派发）；普通工程师只看指派给自己的任务。
    """
    from models import InspectionTask as _IT, Customer as _C
    from sqlalchemy.orm import joinedload as _jl

    customer_id = request.args.get('customer_id', type=int)
    assignee_id = request.args.get('assignee_id', type=int)
    show_cancelled = request.args.get('show_cancelled') == '1'

    q = _IT.query.options(
        _jl(_IT.customer_rel), _jl(_IT.assignee_rel),
    )
    if customer_id:
        q = q.filter(_IT.customer_id == customer_id)
    if assignee_id:
        q = q.filter(_IT.assigned_to_user_id == assignee_id)
    if not show_cancelled:
        q = q.filter(_IT.status != _const.TASK_CANCELLED)

    # 角色自动匹配：非派发权用户强制收窄数据范围（显式筛选仅起进一步收窄作用）
    q, scope = _apply_task_scope(q, current_user)

    tasks = q.order_by(_IT.planned_start.asc().nullslast(), _IT.id.desc()).all()

    customer_map = {c.id: c.name for c in _C.query.all()}
    groups = {}
    for st in (
        _const.TASK_PENDING,
        _const.TASK_SCHEDULED,
        _const.TASK_RUNNING,
        _const.TASK_REVIEWING,
        _const.TASK_RETURNED,
        _const.TASK_DONE,
    ):
        groups[st] = [_task_payload(t, customer_map) for t in tasks if t.status == st]

    # 汇总
    return ok({
        'groups': groups,
        'status_tag': _const.TASK_STATUS_TAG,
        'total': len(tasks),
        'pending': len(groups[_const.TASK_PENDING]),
        'scheduled': len(groups[_const.TASK_SCHEDULED]),
        'running': len(groups[_const.TASK_RUNNING]),
        'reviewing': len(groups[_const.TASK_REVIEWING]),
        'returned': len(groups[_const.TASK_RETURNED]),
        'done': len(groups[_const.TASK_DONE]),
        'scope': scope,
        'scope_label': {'all': '全部任务', 'dept': '部门任务', 'mine': '我的任务'}[scope],
    })


@vue_api_bp.route('/api/task-board/<int:task_id>/status', methods=['POST'])
@login_required
@require_permission('task:dispatch')
def api_task_board_status(task_id):
    """看板内状态流转：复用服务层状态机（校验 + local_now 时间戳维护）

    重开（已完成/已取消 → 执行中）为纠正性操作，仅限管理员/部门主管，并写审计日志。
    """
    from models import InspectionTask as _IT
    from services.task_schedule_service import apply_task_status
    from utils.permission import is_supervisor
    data = request.get_json(silent=True) or {}
    status = data.get('status', '')
    t = _IT.query.get_or_404(task_id)
    old_status = t.status
    is_reopen = (
        t.status in (_const.TASK_DONE, _const.TASK_CANCELLED)
        and status == _const.TASK_RUNNING
    )
    if is_reopen:
        is_admin = getattr(current_user, 'is_admin', False)
        if not is_admin and not is_supervisor(current_user):
            return jsonify({'success': False, 'error': '重开已完成/已取消任务需要管理员或部门主管权限'}), 403
    try:
        apply_task_status(t, status, allow_reopen=is_reopen)
    except ValueError as e:
        db.session.rollback()
        return fail(str(e), 400)
    db.session.commit()
    try:
        from utils.wecom_notify import notify_task_status_changed
        notify_task_status_changed(
            t, old_status,
            current_user.realname or current_user.username,
            current_user.id)
    except Exception:
        current_app.logger.warning(
            '任务看板状态变更通知失败 task_id=%s', task_id, exc_info=True)
    if is_reopen:
        from blueprints.vue_api_sys import audit_log
        audit_log('task:reopen', 'inspection_task', t.id,
                  f'任务「{t.title}」由 {old_status} 重开为执行中（操作人：'
                  f'{current_user.realname or current_user.username}）')
        current_app.logger.info(
            '任务重开审计(Vue): 用户[%s] 重开任务[%s](id=%s), IP=%s',
            current_user.username, t.title, t.id, request.remote_addr)
    return ok(None)


@vue_api_bp.route('/api/dicts/task-board', methods=['GET'])
@login_required
@require_permission('task:schedule')
def api_task_board_dicts():
    from models import Customer as _C, User as _U, InspectionTask as _IT
    from sqlalchemy import or_ as _or_
    from utils.permission import has_permission as _hp, is_supervisor as _sup

    me = current_user
    # 客户下拉：派发权看全部；否则优先直接关联客户，无关联时按负责区域过滤
    if _hp('task:dispatch'):
        customers = [{'id': c.id, 'name': c.name} for c in _C.query.order_by(_C.name).all()]
    else:
        # 直接查关联表，避免同一会话内管理员刚调整用户范围后 relationship identity map 仍旧。
        from models import customer_engineers as _ce, user_regions as _ur
        cust_ids = list(db.session.scalars(
            db.select(_ce.c.customer_id).where(_ce.c.engineer_id == me.id)))
        region_ids = list(db.session.scalars(
            db.select(_ur.c.region_id).where(_ur.c.user_id == me.id)))
        qc = _C.query.order_by(_C.name)
        if cust_ids or region_ids:
            conds = []
            if cust_ids:
                conds.append(_C.id.in_(cust_ids))
            if region_ids:
                conds.append(_C.region_id.in_(region_ids))
            qc = qc.filter(_or_(*conds))
        customers = [{'id': c.id, 'name': c.name} for c in qc.all()]

    # 负责人下拉：派发权看全部有任务用户；主管看部门成员；否则仅自己
    if _hp('task:dispatch'):
        uq = _U.query.filter_by(is_active=True).order_by(_U.realname)
        assignee_users = [u for u in uq.all()
                          if _IT.query.filter_by(assigned_to_user_id=u.id).first()]
    elif _sup(me) and me.department_id:
        dept_ids = [u.id for u in _U.query.filter_by(department_id=me.department_id).all()]
        assignee_users = [u for u in _U.query.filter(
            _U.id.in_(dept_ids), _U.is_active.is_(True)).order_by(_U.realname).all()
            if _IT.query.filter_by(assigned_to_user_id=u.id).first()]
    else:
        assignee_users = [me] if _IT.query.filter_by(assigned_to_user_id=me.id).first() else []
    assignees = [{'id': u.id, 'name': u.realname or u.username} for u in assignee_users]
    return ok({'customers': customers, 'assignees': assignees})
def _ticket_payload(t, customer_map=None, timing=None):
    from datetime import datetime
    from services.ticket_service import ticket_completeness
    from models import Device as _D, Customer as _C
    from services.submission_version_service import report_display_name
    from services.ticket_timing_service import ticket_timing_payload
    complete, missing = ticket_completeness(t)
    timing = timing or ticket_timing_payload(t)
    related_device = _D.query.get(t.related_device_id) if t.related_device_id else None
    customer_name = (customer_map or {}).get(t.customer_id, '')
    # 外网脱敏：仅输出客户最小集（名称/办公室/门牌号/地图定位），隐藏客户/设备主数据
    external = False
    try:
        from utils.access_control import is_internal_request
        external = not is_internal_request()
    except Exception:
        external = False
    if external and not customer_name:
        customer_name = t.customer_name_text or ''  # 外网建单手填客户名
    customer_min = None
    if t.customer_id and external:
        cust = _C.query.get(t.customer_id)
        if cust:
            customer_min = {
                'name': cust.name,
                'office': cust.office or '',
                'office_room': getattr(cust, 'office_room', '') or '',
                'map_location': getattr(cust, 'map_location', '') or '',
            }
    # 处理报告名：按最新版本拼接（定稿去序号）
    report_name = ''
    if t.report_file:
        from models import SubmissionVersion as _SV
        latest = _SV.query.filter_by(entity_type='ticket', entity_id=t.id) \
            .order_by(_SV.version_no.desc()).first()
        if latest:
            report_name = report_display_name(
                'ticket', customer_name, t.title or '',
                (t.report_file or '').split('/')[-1],
                latest.version_no, latest.review_status == _const.REVIEW_APPROVED)
        else:
            report_name = (t.report_file or '').split('/')[-1]
    return {
        'id': t.id,
        'number': t.number,
        'title': t.title,
        'status': t.status,
        'priority': t.priority,
        'customer_id': t.customer_id,
        'customer_name': customer_name,
        # 外网工单客户最小集（名称/办公室/门牌号/地图定位）；内网为 None
        'customer': customer_min,
        'reporter': t.reporter or '',
        'reporter_phone': t.reporter_phone or '',
        'fault_location': t.fault_location or '',
        'related_device_id': t.related_device_id,
        'related_device_name': related_device.device_name if related_device else '',
        'assigned_to': t.assigned_to or '',
        'created_by': t.created_by or '',
        'created_at': t.created_at.strftime('%Y-%m-%d %H:%M') if t.created_at else '',
        'fault_category_id': t.fault_category_id,
        # 三级分级分类（与 Fault 一致；历史工单为空）
        'fault_category_level1': t.fault_category_level1 or '',
        'fault_category_level2': t.fault_category_level2 or '',
        'fault_category_level3': t.fault_category_level3 or '',
        'fault_category': '/'.join(x for x in (
            t.fault_category_level1 or '', t.fault_category_level2 or '',
            t.fault_category_level3 or '') if x),
        'severity_level': t.severity_level or '',
        'source_type': t.source_type or '',
        'diagnosis': t.diagnosis or '',
        'solution': t.solution or '',
        'description': t.description or '',
        'audit_status': t.audit_status or '',
        'audit_by': t.audit_by or '',
        'audit_at': t.audit_at.strftime('%Y-%m-%d %H:%M') if t.audit_at else '',
        'audit_comment': t.audit_comment or '',
        'accept_status': t.accept_status or '',
        'accept_comment': t.accept_comment or '',
        'report_file': bool(t.report_file),
        'report_name': report_name,
        'complete': complete,
        'missing_fields': missing,
        # S6 SLA：未关闭且已过截止时间 → 标记超时（列表红标提醒）
        'sla_deadline': t.sla_deadline.strftime('%Y-%m-%d %H:%M') if t.sla_deadline else '',
        'sla_overdue': bool(t.sla_deadline and t.status != _const.TICKET_CLOSED
                            and t.sla_deadline < datetime.utcnow()),
        'assigned_at': t.assigned_at.strftime('%Y-%m-%d %H:%M') if t.assigned_at else '',
        'visit_at': format_beijing(t.visit_at) if t.visit_at else '',
        'accepted_at': t.accepted_at.strftime('%Y-%m-%d %H:%M') if t.accepted_at else '',
        'completed_at': t.completed_at.strftime('%Y-%m-%d %H:%M') if t.completed_at else '',
        'reported_at': timing['reported_at'],
        'handling_started_at': timing['started_at'],
        'handling_finished_at': timing['finished_at'],
        'response_duration': timing['response_duration_text'],
        'handling_duration': timing['handling_duration_text'],
        'handling_person_days': timing['handling_person_days'],
        'effort_rule': timing.get('effort_rule_label', '历史小时折算'),
        'timing_quality': timing.get('timing_quality_label', '历史记录'),
        'closure_duration': timing['closure_duration_text'],
        'timing_source': timing['source'],
        'timing': timing,
        # V28: 挂起 / 处置进展 / 合同例外
        'suspended': bool(t.suspended_at),
        'suspended_at': t.suspended_at.strftime('%Y-%m-%d %H:%M') if t.suspended_at else '',
        'suspended_seconds': t.suspended_seconds or 0,
        'contract_exception_status': t.contract_exception_status or '',
        'contract_exception_reason': t.contract_exception_reason or '',
        'progresses': _ticket_progresses(t.id),
        'suspends': _ticket_suspends(t.id),
    }


def _ticket_progresses(ticket_id):
    """工单处置进展（倒序：最新在前）"""
    from models import TicketProgress
    from utils.json_fields import parse_json
    rows = TicketProgress.query.filter_by(ticket_id=ticket_id)\
        .order_by(TicketProgress.id.desc()).limit(50).all()
    return [{
        'content': p.content or '',
        'photos': parse_json(p.photos_json or '', default=[], field_name='progress_photos'),
        'operator': p.operator or '',
        'created_at': p.created_at.strftime('%Y-%m-%d %H:%M') if p.created_at else '',
    } for p in rows]


def _ticket_suspends(ticket_id):
    """工单挂起历史（倒序）"""
    from models import TicketSuspend
    rows = TicketSuspend.query.filter_by(ticket_id=ticket_id)\
        .order_by(TicketSuspend.id.desc()).limit(20).all()
    out = []
    for s in rows:
        dur = ''
        if s.started_at and s.ended_at:
            mins = int((s.ended_at - s.started_at).total_seconds() // 60)
            dur = f'{mins // 60}h{mins % 60}m' if mins >= 60 else f'{mins}min'
        out.append({
            'reason': s.reason or '',
            'operator': s.operator or '',
            'started_at': s.started_at.strftime('%m-%d %H:%M') if s.started_at else '',
            'ended_at': s.ended_at.strftime('%m-%d %H:%M') if s.ended_at else '',
            'duration': dur,
        })
    return out


def _ticket_logs(ticket_id):
    from models import TicketLog
    rows = TicketLog.query.filter_by(ticket_id=ticket_id)\
        .order_by(TicketLog.id.desc()).limit(50).all()
    return [{'action': x.action, 'operator': x.operator or '',
             'comment': x.comment or '',
             'created_at': x.created_at.strftime('%m-%d %H:%M') if x.created_at else ''}
            for x in rows]


@vue_api_bp.route('/api/tickets', methods=['GET'])
@login_required
@require_permission('ticket:view')
def api_ticket_list():
    from models import Ticket as _T, Customer as _C
    from datetime import date as _date
    page = request.args.get('page', 1, type=int)
    page_size = min(request.args.get('page_size', 20, type=int), 100)
    search = (request.args.get('search') or '').strip()
    status = (request.args.get('status') or '').strip()
    priority = (request.args.get('priority') or '').strip()
    customer_id = request.args.get('customer_id', type=int)
    scope = (request.args.get('scope') or 'all').strip()
    date_from = request.args.get('date_from') or ''
    date_to = request.args.get('date_to') or ''
    incomplete_only = request.args.get('incomplete_only', type=int) == 1

    q = _T.query
    # S6 数据隔离：scope != all 时按用户数据范围收窄（部门/仅自己，复用 apply_scope_filter）
    from utils.permission import apply_scope_filter
    q = apply_scope_filter(q, _T, current_user)
    if search:
        q = q.filter(_T.title.contains(search) | _T.number.contains(search))
    if status:
        q = q.filter(_T.status == status)
    if priority:
        q = q.filter(_T.priority == priority)
    if customer_id:
        q = q.filter(_T.customer_id == customer_id)
    if scope == 'mine':
        me = current_user.realname or current_user.username
        q = q.filter((_T.assigned_to == me) | (_T.created_by == me))
    if date_from:
        try:
            q = q.filter(_T.created_at >= _date.fromisoformat(date_from))
        except ValueError:
            pass
    if date_to:
        try:
            q = q.filter(_T.created_at <= _date.fromisoformat(date_to))
        except ValueError:
            pass
    rows_all = q.order_by(_T.id.desc()).all()
    if incomplete_only:
        from services.ticket_service import ticket_completeness
        rows_all = [t for t in rows_all if not ticket_completeness(t)[0]]
    total = len(rows_all)
    rows = rows_all[(page - 1) * page_size: page * page_size]
    customer_map = {c.id: c.name for c in _C.query.all()}
    from services.ticket_timing_service import ticket_timing_payloads
    timing_map = ticket_timing_payloads(rows)
    return ok({'items': [_ticket_payload(t, customer_map, timing_map.get(t.id)) for t in rows],
               'total': total, 'page': page, 'page_size': page_size})


@vue_api_bp.route('/api/tickets/<int:ticket_id>', methods=['GET'])
@login_required
@require_permission('ticket:view')
def api_ticket_get(ticket_id):
    from models import Ticket as _T
    t = _T.query.get_or_404(ticket_id)
    payload = _ticket_payload(t)
    payload['logs'] = _ticket_logs(t.id)
    return ok(payload)


@vue_api_bp.route('/api/tickets', methods=['POST'])
@login_required
@require_permission('ticket:add')
def api_ticket_create():
    from services.ticket_service import create_ticket, assign_ticket, accept_ticket
    data = request.get_json(silent=True) or {}
    me = current_user.realname or current_user.username
    # 内外网均保留客户关联，并校验调用者数据范围。
    from utils.customer_scope import require_customer_access, require_device_access
    try:
        customer_id = int(data['customer_id']) if data.get('customer_id') else None
        related_device_id = int(data['related_device_id']) if data.get('related_device_id') else None
    except (TypeError, ValueError):
        return fail('客户或设备 ID 无效', 400)
    if customer_id:
        require_customer_access(current_user, customer_id)
    if related_device_id:
        from models import Device
        require_device_access(current_user, Device.query.get_or_404(related_device_id))
    try:
        t = create_ticket(data, me)
        # 自接单：录单+派单+接单一体
        if data.get('dispatch_mode') == 'self_accept':
            assign_ticket(t.id, me, me, remark='录单时自行接单',
                          visit_at=data.get('visit_at'))
            accept_ticket(t.id, me, remark='录单即开工')
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return fail(str(e) or '工单创建失败', 400)
    # V28: 工单新建 → 多渠道通知（规则接收人：如销售）
    try:
        from services.customer_notify_service import notify_ticket
        notify_ticket(t, 'ticket_new')
    except Exception:
        db.session.rollback()
        current_app.logger.warning('客户工单通知未确认 id=%s', t.id)
    try:
        from utils.wecom_notify import wecom_broadcast, EVENT_TICKET_NEW
        from utils.wecom_notify import ticket_notification_content
        from utils.notification_content import ticket_subject
        wecom_broadcast(
            EVENT_TICKET_NEW, ticket_subject(t),
            ticket_notification_content(t, actor=me),
            f'/app/tickets/{t.id}', mode='markdown')
    except Exception:
        current_app.logger.warning('工单新建多渠道通知失败 id=%s', t.id)
    from utils.constants import TICKET_CONTRACT_REVIEW
    if t.status == TICKET_CONTRACT_REVIEW:
        try:
            from utils.notifications import notify_contract_review_request
            notify_contract_review_request(
                current_user.department_id,
                f'工单合同例外申请：{t.number}',
                f'{me} 申请为过期合同客户创建工单「{t.title}」：'
                f'{t.contract_exception_reason}',
                f'/app/tickets/{t.id}', except_user_id=current_user.id)
        except Exception:
            current_app.logger.warning('工单合同例外通知失败 id=%s', t.id, exc_info=True)
    return ok({'id': t.id, 'number': t.number})


@vue_api_bp.route('/api/tickets/<int:ticket_id>', methods=['PUT'])
@login_required
@require_permission('ticket:edit')
def api_ticket_update(ticket_id):
    from services.ticket_service import update_ticket
    data = request.get_json(silent=True) or {}
    me = current_user.realname or current_user.username
    try:
        update_ticket(ticket_id, data, me)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return fail(str(e) or '工单更新失败', 400)
    return ok(None)


@vue_api_bp.route('/api/tickets/<int:ticket_id>', methods=['DELETE'])
@login_required
@require_permission('ticket:delete')
def api_ticket_delete(ticket_id):
    from models import Ticket as _T, TicketLog
    t = _T.query.filter_by(id=ticket_id).with_for_update().first_or_404()
    from services.execution_service import has_execution_history
    if has_execution_history('ticket', [ticket_id]):
        return fail('工单已有个人实施记录，请保留记录并使用关闭操作', 409)
    current_app.logger.info(
        '工单删除审计(Vue): 用户[%s] 删除工单[%s](id=%s), IP=%s',
        current_user.username, t.number, t.id, request.remote_addr)
    from blueprints.vue_api_sys import audit_log
    audit_log('ticket:delete', 'ticket', t.id, f'删除工单「{t.number}」')
    TicketLog.query.filter_by(ticket_id=ticket_id).delete()
    _T.query.filter_by(id=ticket_id).delete()
    db.session.commit()
    return ok(None)


@vue_api_bp.route('/api/tickets/<int:ticket_id>/archive-as-case', methods=['POST'])
@login_required
@require_permission('kb:add')
def api_ticket_archive_as_case(ticket_id):
    """归档为知识库案例（仅已关闭/已验收/已完成；内容由诊断/方案/描述拼装）"""
    from models import Ticket as _T, KnowledgeBase as _KB
    t = _T.query.get_or_404(ticket_id)
    if t.status not in (
        _const.TICKET_CLOSED,
        _const.TICKET_CHECKED,
        _const.TICKET_LEGACY_DONE,
    ):
        return fail(f'仅已关闭/已验收/已完成工单可归档（当前状态：{t.status}）', 400)
    content_parts = []
    if t.diagnosis:
        content_parts.append(f'## 诊断分析\n\n{t.diagnosis}\n')
    if t.solution:
        content_parts.append(f'## 解决方案\n\n{t.solution}\n')
    if t.description:
        content_parts.append(f'## 故障描述\n\n{t.description}\n')
    if t.fault_category_level1:
        rc = [f'一级分类：{t.fault_category_level1}']
        if t.fault_category_level2:
            rc.append(f'二级分类：{t.fault_category_level2}')
        if t.root_cause_category:
            rc.append(f'根因分类：{t.root_cause_category}')
        if t.severity_level:
            rc.append(f'严重级别：{t.severity_level}')
        content_parts.append('## 根因分析\n\n' + '\n'.join(rc) + '\n')
    content = '\n\n'.join(content_parts) if content_parts else f'（工单 #{t.number} 归档）'
    tags = ['工单归档']
    if t.fault_category_level1:
        tags.append(t.fault_category_level1)
    if t.root_cause_category:
        tags.append(t.root_cause_category)
    kb = _KB(
        title=f'【案例】{t.title}', category='故障处置', content=content,
        related_ticket_id=t.id, tags=','.join(tags),
        created_by=current_user.realname or current_user.username,
    )
    db.session.add(kb)
    db.session.commit()
    from blueprints.vue_api_sys import audit_log
    audit_log('kb:create', 'kb', kb.id, f'工单 {t.number} 归档为知识库案例 #{kb.id}')
    return ok({'id': kb.id})


@vue_api_bp.route('/api/tickets/<int:ticket_id>/action', methods=['POST'])
@login_required
@require_permission('ticket:edit')
def api_ticket_action(ticket_id):
    """工单状态机动作：assign/accept/submit/audit/accept_check/close

    submit 支持 multipart 表单（report_file 处理报告 + diagnosis + solution + remark），
    JSON 请求也可带 diagnosis/solution（无文件）。
    """
    from services.ticket_service import (assign_ticket, accept_ticket, submit_ticket,
                                         audit_ticket, accept_check_ticket, close_ticket,
                                         unassign_ticket, reopen_ticket,
                                         suspend_ticket, resume_ticket, add_progress,
                                         contract_review_ticket)
    data = request.get_json(silent=True) or {}
    if request.form:
        for k, v in request.form.items():
            data[k] = v
    action = data.get('action', '')
    me = current_user.realname or current_user.username
    remark = data.get('remark', '')
    report_path = ''
    # 审核/客户验收/合同例外审核属于审核岗动作，需 ticket:review 或 contract:review 权限
    if action in ('audit', 'accept_check'):
        from utils.permission import has_permission
        if not has_permission('ticket:review'):
            return jsonify({'success': False, 'error': '权限不足，需要工单审核权限',
                            'required': 'ticket:review'}), 403
    # 派单：需独立派单权限 ticket:assign（admin 短路自动拥有），部门主管亦可派单
    if action in ('assign', 'reassign'):
        from utils.permission import has_permission as _hp_assign, is_supervisor as _sup_assign
        if not _hp_assign('ticket:assign') and not getattr(current_user, 'is_admin', False) \
                and not _sup_assign(current_user):
            return jsonify({'success': False, 'error': '权限不足，需要工单派单权限',
                            'required': 'ticket:assign'}), 403
    if action == 'contract_review':
        from utils.permission import has_permission as _hp2, is_supervisor as _sup2
        if not _hp2('contract:review') and not getattr(current_user, 'is_admin', False) \
                and not _sup2(current_user):
            return jsonify({'success': False, 'error': '合同例外审核需要部门主管或合同审核权限',
                            'required': 'contract:review'}), 403
    try:
        if action == 'submit' and request.files.get('report_file'):
            from utils.upload import validate_upload
            from models import Ticket as _T3
            ALLOWED_REPORT_EXT = {'.doc', '.docx', '.pdf', '.xlsx', '.xls',
                                  '.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp', '.zip'}
            f = request.files['report_file']
            ok_flag, err, safe_name = validate_upload(f, ALLOWED_REPORT_EXT, max_size_mb=50)
            if not ok_flag:
                return fail(err or '文件校验失败')
            t3 = _T3.query.get_or_404(ticket_id)
            from uuid import uuid4
            report_dir = '/'.join(('uploads', 'ticket_reports', str(t3.id), uuid4().hex))
            os.makedirs(os.path.join('static', report_dir), exist_ok=True)
            report_path = '/'.join((report_dir, safe_name))
            save_uploaded_file(f, os.path.join('static', report_path))

        # V28: 处置进展照片（多图，multipart 字段 photos）
        progress_photos = []
        if action == 'add_progress' and request.files.getlist('photos'):
            from utils.upload import validate_upload
            from models import Ticket as _T4
            ALLOWED_IMG = {'.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp'}
            t4 = _T4.query.get_or_404(ticket_id)
            pdir = os.path.join('static', 'uploads', 'ticket_progress', str(t4.id))
            os.makedirs(pdir, exist_ok=True)
            for pf in request.files.getlist('photos'):
                ok_flag, err, safe_name = validate_upload(pf, ALLOWED_IMG, max_size_mb=20)
                if not ok_flag:
                    return fail(err or '现场照片校验失败')
                from uuid import uuid4
                safe_name = f'{uuid4().hex}_{safe_name}'
                save_uploaded_file(pf, os.path.join(pdir, safe_name))
                progress_photos.append(f'uploads/ticket_progress/{t4.id}/{safe_name}')

        if action == 'assign':
            if not data.get('assignee'):
                return fail('请填写指派处理人', 400)
            assign_ticket(ticket_id, data['assignee'], me,
                          remark or f'派给 {data["assignee"]}',
                          visit_at=data.get('visit_at'))
        elif action == 'accept':
            accept_ticket(ticket_id, me, remark or '已接单，开始处理')
        elif action == 'submit':
            submit_ticket(ticket_id, me, remark or '提交审核',
                          diagnosis=data.get('diagnosis'), solution=data.get('solution'),
                          report_path=report_path, submitter_user_id=current_user.id,
                          note=data.get('note') or '')
        elif action == 'audit':
            approved = bool(data.get('approved'))
            audit_ticket(ticket_id, approved, me, remark or ('审核通过' if approved else '退回修改'),
                         requirements=data.get('requirements') or '')
        elif action == 'accept_check':
            approved = bool(data.get('approved'))
            accept_check_ticket(ticket_id, me, remark or ('客户验收通过' if approved else '客户验收退回'),
                                approved=approved)
        elif action == 'close':
            close_ticket(ticket_id, me, remark or '关闭工单')
        elif action == 'reopen':
            # 重开已关闭工单：纠正性操作，仅限管理员/部门主管 + 审计
            from utils.permission import is_supervisor
            if not getattr(current_user, 'is_admin', False) and not is_supervisor(current_user):
                return jsonify({'success': False, 'error': '重开已关闭工单需要管理员或部门主管权限'}), 403
            reopen_ticket(ticket_id, me, remark or '重开工单')
            from blueprints.vue_api_sys import audit_log
            audit_log('ticket:reopen', 'ticket', ticket_id,
                      f'重开已关闭工单（操作人：{me}）')
            current_app.logger.info(
                '工单重开审计(Vue): 用户[%s] 重开工单[%s](id=%s), IP=%s',
                current_user.username, ticket_id, ticket_id, request.remote_addr)
        elif action == 'reassign':
            unassign_ticket(ticket_id, me, remark or '撤回重派')
        elif action == 'suspend':
            suspend_ticket(ticket_id, me, data.get('reason') or data.get('remark') or '')
        elif action == 'resume':
            resume_ticket(ticket_id, me, remark or '恢复处理')
        elif action == 'add_progress':
            add_progress(ticket_id, me, content=data.get('content') or data.get('remark') or '',
                         photos=progress_photos)
        elif action == 'contract_review':
            approved = bool(data.get('approved'))
            contract_review_ticket(ticket_id, approved, me, data.get('comment') or '')
        else:
            return fail(f'未知动作: {action}', 400)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return fail(str(e) or '操作失败', 400)

    # ---- 事件源：通知被指派/创建人（派单与审核结果） ----
    try:
        from models import Ticket as _T2, User as _U2
        t = _T2.query.get(ticket_id)
        target_name = None
        if action == 'assign':
            target_name = data.get('assignee')
        elif action in ('audit', 'accept_check', 'close'):
            target_name = t.created_by or (t.assigned_to if action == 'close' else None)
        if target_name:
            target = _U2.query.filter(
                (_U2.username == target_name) | (_U2.realname == target_name)).first()
            if target and target.id != current_user.id:
                status_map = {'audit': '审核通过' if data.get('approved') else '审核退回',
                              'accept_check': '验收通过' if data.get('approved') else '验收退回',
                              'close': '已关闭', 'assign': '有新工单派给你'}
                notify(target.id, 'ticket', f'工单 {t.number} {status_map.get(action, action)}',
                       t.title, f'/app/tickets/{t.id}')
        # 提交审核：通知提交人部门负责人 + 全部 admin（无部门时仅 admin）
        if action == 'submit':
            from utils.notifications import notify_review_submitted
            notify_review_submitted(
                current_user.department_id, 'ticket',
                f'工单 {t.number} 提交审核', f'{me} 提交了工单「{t.title}」的处理结果',
                f'/app/tickets/{t.id}', except_user_id=current_user.id)
            from utils.wecom_notify import wecom_broadcast, EVENT_TICKET_REVIEW_PENDING
            wecom_broadcast(EVENT_TICKET_REVIEW_PENDING,
                            f'工单 {t.number} 提交审核',
                            f'{me} 提交了工单「{t.title}」的处理结果',
                            f'/app/tickets/{t.id}')
        # 派发：多渠道通知被指派人
        from utils.notification_content import ticket_subject
        if action == 'assign':
            from utils.wecom_notify import (
                EVENT_TICKET_ASSIGN, ticket_notification_content, wecom_broadcast)
            assign_target = _U2.query.filter(
                (_U2.username == (data.get('assignee') or '')) |
                (_U2.realname == (data.get('assignee') or ''))).first()
            assignee_name = ((assign_target.realname or assign_target.username)
                             if assign_target else (data.get('assignee') or ''))
            wecom_broadcast(
                EVENT_TICKET_ASSIGN,
                ticket_subject(t),
                ticket_notification_content(t, actor=me, assignee=assignee_name),
                f'/app/tickets/{t.id}',
                target_user_ids=[assign_target.id] if assign_target else [],
                mode='markdown')
        if action == 'add_progress':
            from utils.wecom_notify import (
                EVENT_TICKET_PROGRESS, ticket_notification_content, wecom_broadcast)
            progress_text = (data.get('content') or data.get('remark') or '').strip()
            wecom_broadcast(
                EVENT_TICKET_PROGRESS,
                ticket_subject(t),
                ticket_notification_content(
                    t, actor=me, assignee=t.assigned_to, progress=progress_text),
                f'/app/tickets/{t.id}', mode='markdown')
        # 审核通过（已验收）：工单完成 → 多渠道 markdown 摘要通知（规则接收人）
        if action == 'audit' and data.get('approved'):
            from utils.wecom_notify import wecom_broadcast, EVENT_TICKET_COMPLETED
            from utils.wecom_notify import ticket_notification_content
            wecom_broadcast(EVENT_TICKET_COMPLETED,
                            ticket_subject(t),
                            '通知事项：审核通过\n' + ticket_notification_content(t, actor=me),
                            f'/app/tickets/{t.id}', mode='markdown')
    except Exception:
        current_app.logger.warning('工单通知发送失败 ticket_id=%s', ticket_id)
    try:
        from services.customer_notify_service import notify_ticket
        if action == 'assign':
            notify_ticket(t, 'ticket_assign')
        elif action == 'audit' and data.get('approved'):
            notify_ticket(t, 'ticket_completed')
    except Exception:
        db.session.rollback()
        current_app.logger.warning('客户工单通知未确认 id=%s', ticket_id)
    return ok(None)


@vue_api_bp.route('/api/tickets/<int:ticket_id>/versions', methods=['GET'])
@login_required
@require_permission('ticket:view')
def api_ticket_versions(ticket_id):
    """工单提交版本历史（每次提交处理结果 + 每轮审核意见）"""
    from services.submission_version_service import list_versions
    return ok(list_versions('ticket', ticket_id))


@vue_api_bp.route('/api/tickets/report/latest/<int:ticket_id>', methods=['GET'])
@login_required
@require_permission('ticket:view')
def api_ticket_report_latest(ticket_id):
    """下载工单最新版处理报告（SSR 模板链接用）"""
    from models import SubmissionVersion as _SV
    v = _SV.query \
        .filter_by(entity_type='ticket', entity_id=ticket_id) \
        .filter(_SV.report_file != '') \
        .order_by(_SV.version_no.desc()).first()
    if not v:
        return fail('报告不存在', 404)
    from utils.file_access_security import require_submission_access
    require_submission_access(v)
    return _send_report_file(v.report_file)


@vue_api_bp.route('/api/dicts/tickets', methods=['GET'])
@login_required
@require_permission('ticket:view')
def api_ticket_dicts():
    from models import Device as _D
    from utils.customer_scope import customer_dropdown_options
    from blueprints.vue_api_ops import _fault_category_tree
    customers = customer_dropdown_options(current_user)
    # 三级分类树（与故障管理页一致：选一级→二级→三级级联）
    fault_types = _fault_category_tree()
    # S6: 移除「已接单」——不可达死状态（accept 直接转处理中），仅作历史数据兼容保留在状态机表
    statuses = [
        _const.TICKET_PENDING_ASSIGN,
        _const.TICKET_ASSIGNED,
        _const.TICKET_PROCESSING,
        _const.TICKET_SUSPENDED,
        _const.TICKET_SUBMITTED,
        _const.TICKET_CHECKED,
        _const.TICKET_CLOSED,
        _const.TICKET_CONTRACT_REVIEW,
    ]
    priorities = ['紧急', '高', '中', '低']
    from utils.permission import SEVERITY_LEVELS
    from utils.customer_scope import apply_customer_scope
    device_query = apply_customer_scope(_D.query, _D, current_user)
    devices = [{'id': d.id, 'device_name': d.device_name, 'customer_id': d.customer_id}
               for d in device_query.order_by(_D.device_name).all()]
    return ok({'customers': customers, 'fault_types': fault_types,
               'statuses': statuses, 'priorities': priorities, 'severity_levels': list(SEVERITY_LEVELS),
               'devices': devices})
@vue_api_bp.route('/api/dicts/devices', methods=['GET'])
@login_required
@require_permission('device:view')
def api_device_dicts():
    from models import (Device as _Device, DeviceType as _DT, NetworkType as _NT,
                        Brand as _Brand, RackInstall as _RI)
    from utils.constants import DEVICE_INSTALLATION_POSITIONS, DEVICE_LOGIN_METHODS
    from services.device_service import get_power_supply_choices
    from utils.customer_scope import customer_dropdown_options, apply_customer_scope
    brands = [item.name for item in _Brand.query.order_by(_Brand.sort_order, _Brand.id).all()]
    types = [{'name': t.name} for t in _DT.query.order_by(_DT.sort_order, _DT.id).all()]
    network_types = [
        t.name for t in _NT.query.order_by(_NT.sort_order, _NT.id).all()
    ]
    customers = customer_dropdown_options(current_user)
    from sqlalchemy.orm import selectinload as _selectinload
    visible_device_query = apply_customer_scope(
        _Device.query.options(_selectinload(_Device.rack_installs).joinedload(_RI.rack_rel)),
        _Device, current_user,
    )
    selected_customer_id = request.args.get('customer_id', type=int)
    if selected_customer_id is not None:
        visible_device_query = visible_device_query.filter(
            _Device.customer_id == selected_customer_id)
    visible_devices = visible_device_query.all()
    room_locations = sorted({
        location
        for device in visible_devices
        for location in (
            str(device.rack_location or '').strip(),
            *(
                str(install.rack_rel.location or '').strip()
                for install in (device.rack_installs or []) if install.rack_rel
            ),
        )
        if location
    })
    return ok({
        'brands': brands,
        'device_types': types,
        'device_categories': [
            {'key': key, 'label': value['label'], 'description': '、'.join(value['keywords'])}
            for key, value in DEVICE_CATEGORIES.items()
        ],
        'network_types': network_types,
        'customers': customers,
        'installation_positions': list(DEVICE_INSTALLATION_POSITIONS),
        'power_supplies': list(get_power_supply_choices()),
        'login_methods': list(DEVICE_LOGIN_METHODS),
        'room_locations': room_locations,
    })


# ==================== 客户管理 ====================
def _serialize_extra_fields(raw):
    """JSON 数组 [{name,value},...] → JSON 字符串（空则 ''），与 services 的 serialize_extra_fields 对齐"""
    if not raw:
        return ''
    if isinstance(raw, str):
        return raw
    pairs = []
    for item in raw:
        if isinstance(item, dict) and str(item.get('name') or '').strip():
            pairs.append({'name': str(item.get('name')).strip(),
                          'value': str(item.get('value') or '').strip()})
    return dumps_json(pairs) if pairs else ''


def _customer_payload(c, region_map=None, category_map=None, customer_map=None):
    from services.customer_service import parse_extra_fields
    from utils.customer_contract import contract_status, contract_remaining_days
    customer_map = customer_map or {}
    parent = customer_map.get(c.parent_id)
    path = [c.name]
    seen = {c.id}
    cursor = parent
    while cursor and cursor.id not in seen:
        path.append(cursor.name)
        seen.add(cursor.id)
        cursor = customer_map.get(cursor.parent_id)
    path.reverse()
    return {
        'id': c.id,
        'name': c.name,
        'contact_person': c.contact_person or '',
        'phone': c.phone or '',
        'email': c.email or '',
        'level': c.level or '常规',
        'city': c.city or '',
        'address': c.address or '',
        'office': c.office or '',
        'office_room': c.office_room or '',
        'map_location': c.map_location or '',
        'contract_start_date': c.contract_start_date.isoformat() if c.contract_start_date else '',
        'contract_end_date': c.contract_end_date.isoformat() if c.contract_end_date else '',
        'contract_status': contract_status(c),
        'contract_remaining_days': contract_remaining_days(c),
        'source': c.source or '',
        'remark': c.remark or '',
        'region_id': c.region_id,
        'category_id': c.category_id,
        'parent_id': c.parent_id,
        'parent_name': parent.name if parent else '',
        'hierarchy_path': ' / '.join(path),
        'has_onsite': bool(c.has_onsite),
        'has_onsite_label': '有' if c.has_onsite else '无',
        'onsite_contact': c.onsite_contact or '',
        'onsite_phone': c.onsite_phone or '',
        'onsite_office': c.onsite_office or '',
        'has_drill': bool(c.has_drill),
        'inspection_frequency': c.inspection_frequency or '',
        'auto_inspection_tasks': bool(c.auto_inspection_tasks),
        'notify_inherit_parent': bool(c.notify_inherit_parent),
        'device_count': c.device_count or 0,
        'category_name': (category_map or {}).get(c.category_id, ''),
        'region_name': (region_map or {}).get(c.region_id, ''),
        'created_at': c.created_at.strftime('%Y-%m-%d %H:%M') if c.created_at else '',
        'extra_fields': parse_extra_fields(c),
    }


@vue_api_bp.route('/api/v2/customers/export', methods=['POST'])
@login_required
@require_permission('customer:export')
def api_v2_customer_export():
    """客户导出（base64；columns 可选列筛选 + 创建时间范围）"""
    import base64
    from datetime import date as _date
    from sqlalchemy.orm import joinedload as _jl
    from utils.excel_export import export_xlsx
    from blueprints.vue_export import CUSTOMER_EXPORT_COLUMNS, resolve_columns
    from domain_metadata import get_entity_schema
    from models import Device as _D, Inspection as _I, Ticket as _T
    from sqlalchemy import func
    from utils.customer_contract import contract_status
    from models import Customer as _C
    data = request.get_json(silent=True) or {}
    date_from = (data.get('date_from') or '').strip()
    date_to = (data.get('date_to') or '').strip()
    q = _C.query.options(_jl(_C.category_rel), _jl(_C.region_rel)).order_by(_C.name)
    from utils.customer_scope import apply_customer_scope
    q = apply_customer_scope(q, _C, current_user)
    if date_from:
        q = q.filter(_C.created_at >= date_from)
    if date_to:
        q = q.filter(_C.created_at <= date_to + ' 23:59:59')
    customers = q.all()
    customer_map = {item.id: item for item in apply_customer_scope(
        _C.query, _C, current_user).all()}
    customer_ids = [item.id for item in customers]
    device_counts = dict(db.session.query(_D.customer_id, func.count(_D.id))
                         .filter(_D.customer_id.in_(customer_ids))
                         .group_by(_D.customer_id).all()) if customer_ids else {}
    inspection_counts = dict(db.session.query(_I.customer_id, func.count(_I.id))
                             .filter(_I.customer_id.in_(customer_ids))
                             .group_by(_I.customer_id).all()) if customer_ids else {}
    ticket_counts = dict(db.session.query(_T.customer_id, func.count(_T.id))
                         .filter(_T.customer_id.in_(customer_ids))
                         .group_by(_T.customer_id).all()) if customer_ids else {}
    # Explicit selections may include opt-in detail fields; an empty selection retains
    # the historical default column set.
    try:
        codes = (resolve_columns(CUSTOMER_EXPORT_COLUMNS, data.get('columns'))
                 if data.get('columns') else
                 resolve_columns(get_entity_schema('customer').export_columns(), None))
    except ValueError as e:
        return fail(str(e), 400)
    headers = [dict(CUSTOMER_EXPORT_COLUMNS)[code] for code in codes]
    rows = []
    for c in customers:
        hierarchy = _customer_payload(c, customer_map=customer_map)
        vals = {
            'name': c.name,
            'parent_name': hierarchy['parent_name'],
            'hierarchy_path': hierarchy['hierarchy_path'],
            'contact_person': c.contact_person or '',
            'phone': c.phone or '',
            'email': c.email or '',
            'region': (f'{c.region_rel.parent.name} - {c.region_rel.name}' if c.region_rel and c.region_rel.parent
                       else (c.region_rel.name if c.region_rel else '')),
            'city': c.city or '',
            'address': c.address or '',
            'category': c.category_rel.name if c.category_rel else '',
            'level': c.level or '',
            'office': c.office or '',
            'office_room': c.office_room or '',
            'map_location': c.map_location or '',
            'has_onsite': '是' if c.has_onsite else '否',
            'onsite_contact': c.onsite_contact or '',
            'onsite_phone': c.onsite_phone or '',
            'onsite_office': c.onsite_office or '',
            'has_drill': '是' if c.has_drill else '否',
            'frequency': c.inspection_frequency or '',
            'contract_start_date': c.contract_start_date.strftime('%Y-%m-%d') if c.contract_start_date else '',
            'contract_end_date': c.contract_end_date.strftime('%Y-%m-%d') if c.contract_end_date else '',
            'contract_status': contract_status(c),
            'device_count': device_counts.get(c.id, 0),
            'inspection_count': inspection_counts.get(c.id, 0),
            'ticket_count': ticket_counts.get(c.id, 0),
            'source': c.source or '',
            'remark': c.remark or '',
            'created_at': c.created_at.strftime('%Y-%m-%d') if c.created_at else '',
        }
        rows.append([vals[code] for code in codes])
    tmp_path, download_name = export_xlsx(headers, rows, f'客户导出_{_date.today().isoformat()}.xlsx',
                                          sheet_name='客户信息')
    with open(tmp_path, 'rb') as fh:
        b64 = base64.b64encode(fh.read()).decode('ascii')
    try:
        os.remove(tmp_path)
    except OSError:
        pass
    from blueprints.vue_api_sys import audit_log
    from utils.export_audit import export_audit_detail
    audit_log('customer:export', 'customer', None,
              export_audit_detail(data, len(customers), codes))
    return ok({'filename': download_name, 'content': b64})


@vue_api_bp.route('/api/v2/customers/import', methods=['POST'])
@login_required
@require_permission('customer:add')
def api_v2_customer_import():
    """客户批量导入（multipart import_file；与 SSR 导入同字段映射）"""
    from utils.upload import validate_upload, save_temp_upload, open_excel, cleanup_temp_file
    from utils.import_templates import get_import_template
    from services.customer_service import _parse_contract_date
    from models import Customer as _C, Region as _R, CustomerCategory as _CC
    if 'import_file' not in request.files:
        return fail('请选择要导入的 Excel 文件', 400)
    f = request.files['import_file']
    ok_flag, err, _ = validate_upload(f, {'.xlsx', '.xls'}, max_size_mb=20)
    if not ok_flag:
        return fail(err, 400)
    tmp = save_temp_upload(f, suffix='.xlsx')
    success = 0
    unknown_categories = set()
    imported_customers = []
    pending_parents = []
    try:
        wb, ws, err2 = open_excel(tmp, app=current_app)
        if err2:
            return fail(err2[0], 400)
        col_map = {}
        header = [c.value for c in ws[1]]
        for i, h in enumerate(header):
            if h:
                col_map[str(h).strip()] = i

        def _cell(r, name):
            idx = col_map.get(name)
            if idx is None:
                return ''
            v = ws.cell(r, idx + 1).value
            return str(v).strip() if v is not None else ''

        TRUE_SET = {'是', '1', 'true', 'True', 'Y', 'y', '有'}
        template_fields = get_import_template('customer')['fields']
        for r in range(2, ws.max_row + 1):
            row_data = {field: _cell(r, header) for header, field in template_fields}
            name = row_data['name']
            if not name:
                continue
            if _C.query.filter_by(name=name).first():
                continue
            region_id = None
            region_name = row_data['region_name']
            if region_name:
                region = _R.query.filter_by(name=region_name.split(' - ')[-1]).first()
                if region:
                    region_id = region.id
            category_id = None
            cat_name = row_data['category_name']
            if cat_name:
                cat = _CC.query.filter_by(name=cat_name).first()
                if cat:
                    category_id = cat.id
                else:
                    unknown_categories.add(cat_name)
            customer = _C(
                name=name, contact_person=row_data['contact_person'] or None,
                phone=row_data['phone'] or None, email=row_data['email'] or None,
                region_id=region_id, category_id=category_id,
                city=row_data['city'] or None, address=row_data['address'] or None,
                office=row_data['office'] or '', level=row_data['level'] or '常规',
                office_room=row_data['office_room'] or '',
                map_location=row_data['map_location'] or '',
                has_onsite=row_data['has_onsite'] in TRUE_SET,
                onsite_contact=row_data['onsite_contact'] or '',
                onsite_phone=row_data['onsite_phone'] or '',
                onsite_office=row_data['onsite_office'] or '',
                has_drill=row_data['has_drill'] in TRUE_SET,
                inspection_frequency=row_data['inspection_frequency'] or '',
                contract_start_date=_parse_contract_date(row_data['contract_start_date']),
                contract_end_date=_parse_contract_date(row_data['contract_end_date']),
                source=row_data['source'] or None, remark=row_data['remark'] or None,
            )
            db.session.add(customer)
            imported_customers.append(customer)
            pending_parents.append((r, customer, row_data.get('parent_name', '')))
            success += 1
        db.session.flush()
        from utils.customer_scope import apply_customer_scope
        visible_parent_map = {item.name: item for item in apply_customer_scope(
            _C.query, _C, current_user).all()}
        visible_parent_map.update({item.name: item for item in imported_customers})
        parent_errors = []
        from services.customer_service import _resolve_parent_id
        for row_no, customer, parent_name in pending_parents:
            if not parent_name:
                continue
            parent = visible_parent_map.get(parent_name)
            if not parent:
                parent_errors.append(f'第{row_no}行：上级单位「{parent_name}」不存在或不在当前数据范围')
                continue
            try:
                customer.parent_id = _resolve_parent_id(parent.id, self_id=customer.id)
            except Exception as exc:  # noqa: BLE001
                parent_errors.append(f'第{row_no}行：{exc}')
        if parent_errors:
            db.session.rollback()
            return fail('；'.join(parent_errors[:20]), 400)
        from utils.customer_scope import has_full_customer_scope
        if imported_customers and not has_full_customer_scope(current_user):
            current_user.customers.extend(imported_customers)
        db.session.commit()
    finally:
        cleanup_temp_file(tmp)
    return ok({'created': success, 'unknown_categories': sorted(unknown_categories)})


@vue_api_bp.route('/api/customers', methods=['GET'])
@login_required
@require_permission('customer:view')
def api_customer_list():
    """客户分页列表（DataTable 数据源）"""
    from models import Customer as _C, Region as _R, CustomerCategory as _CC

    page = request.args.get('page', 1, type=int)
    page_size = min(request.args.get('page_size', 20, type=int), 100)
    search = (request.args.get('search') or '').strip()
    level = (request.args.get('level') or '').strip()
    category_id = request.args.get('category_id', type=int)
    region_id = request.args.get('region_id', type=int)

    from utils.customer_scope import apply_customer_scope
    q = apply_customer_scope(_C.query, _C, current_user)
    if search:
        q = q.filter(_C.name.contains(search) |
                     _C.contact_person.contains(search) |
                     _C.phone.contains(search))
    if level:
        q = q.filter(_C.level == level)
    if category_id:
        q = q.filter(_C.category_id == category_id)
    if region_id:
        q = q.filter(_C.region_id == region_id)

    total = q.count()
    rows = q.order_by(_C.id.desc()).offset((page - 1) * page_size).limit(page_size).all()
    region_map = {r.id: r.name for r in _R.query.all()}
    category_map = {cc.id: cc.name for cc in _CC.query.all()}
    visible_customers = apply_customer_scope(_C.query, _C, current_user).all()
    customer_map = {item.id: item for item in visible_customers}
    return ok({'items': [_customer_payload(c, region_map, category_map, customer_map) for c in rows],
               'total': total, 'page': page, 'page_size': page_size})


@vue_api_bp.route('/api/customers/tree', methods=['GET'])
@login_required
@require_permission('customer:view')
def api_customer_tree():
    """客户业务层级树：parent_id 是唯一真源，地区只是展示属性。"""
    from models import Customer as _C, Region as _R, CustomerCategory as _CC
    search = (request.args.get('search') or '').strip()
    level = (request.args.get('level') or '').strip()
    category_id = request.args.get('category_id', type=int)
    from utils.customer_scope import apply_customer_scope
    visible = apply_customer_scope(_C.query, _C, current_user).order_by(_C.name).all()
    visible_map = {item.id: item for item in visible}
    q = _C.query.filter(_C.id.in_(visible_map))
    if search:
        q = q.filter(_C.name.contains(search) |
                     _C.contact_person.contains(search) |
                     _C.phone.contains(search))
    if level:
        q = q.filter(_C.level == level)
    if category_id:
        q = q.filter(_C.category_id == category_id)
    matched = q.order_by(_C.name).all()
    region_map = {r.id: r.name for r in _R.query.all()}
    category_map = {cc.id: cc.name for cc in _CC.query.all()}
    include_ids = {item.id for item in matched}
    for item in matched:
        cursor = visible_map.get(item.parent_id)
        seen = {item.id}
        while cursor and cursor.id not in seen:
            include_ids.add(cursor.id)
            seen.add(cursor.id)
            cursor = visible_map.get(cursor.parent_id)
    children_by_parent = {}
    for item_id in include_ids:
        item = visible_map[item_id]
        parent_id = item.parent_id if item.parent_id in include_ids else None
        children_by_parent.setdefault(parent_id, []).append(item)

    def build_node(customer, ancestry):
        payload = _customer_payload(customer, region_map, category_map, visible_map)
        if customer.id in ancestry:
            payload['children'] = []
            return payload
        children = sorted(children_by_parent.get(customer.id, []), key=lambda item: item.name)
        payload['children'] = [build_node(child, ancestry | {customer.id}) for child in children]
        payload['customer_count'] = 1 + sum(child.get('customer_count', 1)
                                            for child in payload['children'])
        return payload

    roots = sorted(children_by_parent.get(None, []), key=lambda item: item.name)
    tree = [build_node(root, set()) for root in roots]
    return ok({'tree': tree, 'total': len(matched)})


@vue_api_bp.route('/api/customers/<int:customer_id>', methods=['GET'])
@login_required
@require_permission('customer:view')
def api_customer_get(customer_id):
    from models import Customer as _C, Region as _R, CustomerCategory as _CC
    c = _C.query.get_or_404(customer_id)
    from utils.customer_scope import require_customer_access
    require_customer_access(current_user, c.id)
    region_map = {r.id: r.name for r in _R.query.all()}
    category_map = {cc.id: cc.name for cc in _CC.query.all()}
    from utils.customer_scope import apply_customer_scope
    visible_customers = apply_customer_scope(_C.query, _C, current_user).all()
    customer_map = {item.id: item for item in visible_customers}
    payload = _customer_payload(c, region_map, category_map, customer_map)
    payload['inspection_count'] = _count_by('inspections', 'customer_id', c.id)
    payload['ticket_count'] = _count_by('tickets', 'customer_id', c.id)
    return ok(payload)


@vue_api_bp.route('/api/customers', methods=['POST'])
@login_required
@require_permission('customer:add')
def api_customer_create():
    from services.customer_service import create_customer
    data = request.get_json(silent=True) or {}
    # checkbox 归一化：JSON boolean → service 期望 'on'
    form = dict(data)
    form['has_onsite'] = 'on' if data.get('has_onsite') else ''
    form['has_drill'] = 'on' if data.get('has_drill') else ''
    form['extra_fields'] = _serialize_extra_fields(data.get('extra_fields'))
    try:
        c = create_customer(form, device_count=0)
        from utils.customer_scope import has_full_customer_scope
        if not has_full_customer_scope(current_user):
            current_user.customers.append(c)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return fail(str(e) or '客户创建失败', 400)
    # 与 SSR 一致：按巡检频率自动生成本年度任务（失败不阻塞）
    if c.inspection_frequency:
        try:
            from utils.customer_task_generator import generate_for_customer
            generate_for_customer(c.id)
        except Exception:
            current_app.logger.exception('客户 %s 任务自动生成失败', c.id)
    return ok({'id': c.id, 'level': c.level})


@vue_api_bp.route('/api/customers/<int:customer_id>/auto-inspection', methods=['PUT'])
@login_required
@require_permission('customer:edit')
def api_customer_auto_inspection(customer_id):
    from services.customer_service import set_auto_inspection_tasks
    from services.base import ServiceError
    from utils.customer_scope import require_customer_access
    from blueprints.vue_api_sys import audit_log
    require_customer_access(current_user, customer_id)
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return fail('请提交自动巡检开关', 400)
    try:
        customer = set_auto_inspection_tasks(customer_id, data.get('enabled'))
    except ServiceError as exc:
        return fail(str(exc), 400)
    audit_log('customer:edit', 'customer', customer.id,
              f'自动巡检任务生成：{"开启" if customer.auto_inspection_tasks else "关闭"}')
    return ok({'auto_inspection_tasks': customer.auto_inspection_tasks})


@vue_api_bp.route('/api/customers/<int:customer_id>', methods=['PUT'])
@login_required
@require_permission('customer:edit')
def api_customer_update(customer_id):
    from services.customer_service import update_customer
    data = request.get_json(silent=True) or {}
    from utils.customer_scope import require_customer_access
    require_customer_access(current_user, customer_id)
    form = dict(data)
    form['has_onsite'] = 'on' if data.get('has_onsite') else ''
    form['has_drill'] = 'on' if data.get('has_drill') else ''
    form['extra_fields'] = _serialize_extra_fields(data.get('extra_fields'))
    try:
        c = update_customer(customer_id, form)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return fail(str(e) or '客户更新失败', 400)
    # 与 SSR 一致：频率变更后幂等补打本年度任务
    if c.inspection_frequency:
        try:
            from utils.customer_task_generator import generate_for_customer
            generate_for_customer(c.id)
        except Exception:
            current_app.logger.exception('客户 %s 任务自动生成失败', c.id)
    return ok({'id': c.id, 'level': c.level})


@vue_api_bp.route('/api/customers/<int:customer_id>', methods=['DELETE'])
@login_required
@require_permission('customer:delete')
def api_customer_delete(customer_id):
    from models import Customer as _C
    from services.customer_service import delete_customer
    c = _C.query.get_or_404(customer_id)
    from utils.customer_scope import require_customer_access
    require_customer_access(current_user, c.id)
    current_app.logger.info(
        '客户删除审计(Vue): 用户[%s] 删除客户[%s](id=%s), IP=%s',
        current_user.username, c.name, c.id, request.remote_addr)
    from blueprints.vue_api_sys import audit_log
    audit_log('customer:delete', 'customer', c.id, f'删除客户「{c.name}」')
    try:
        delete_customer(customer_id)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return fail(str(e) or '客户删除失败', 400)
    return ok(None)


@vue_api_bp.route('/api/dicts/customers', methods=['GET'])
@login_required
@require_permission('customer:view')
def api_customer_dicts():
    from models import CustomerCategory as _CC, Region as _R, Customer as _C
    categories = [{'id': cc.id, 'name': cc.name}
                  for cc in _CC.query.order_by(_CC.sort_order, _CC.id).all()]
    regions = [{'id': r.id, 'name': r.name, 'parent_id': r.parent_id}
               for r in _R.query.order_by(_R.sort_order, _R.id).all()]
    from utils.customer_scope import apply_customer_scope
    customers = [{'id': item.id, 'name': item.name, 'parent_id': item.parent_id}
                 for item in apply_customer_scope(_C.query, _C, current_user)
                 .order_by(_C.name).all()]
    return ok({'customer_categories': categories, 'regions': regions, 'customers': customers,
               'levels': ['auto', '核心', '重点', '常规']})


# ==================== 巡检记录 ====================
def _inspection_payload(i, customer_map=None, full=False, task_map=None):
    """巡检序列化。注意 review_status 的 ''(草稿) 在 API 边界归一为 '草稿'（过滤时反向映射）"""
    from utils.json_fields import parse_json
    from services.inspection_service import inspection_completeness
    from services.submission_version_service import report_display_name
    from utils.permission import has_permission
    complete, missing = inspection_completeness(i)
    task = (task_map or {}).get(i.task_id) or i.task_rel
    task_title = task.title if task else ''
    from services.task_schedule_service import task_timing_payload
    task_timing = task_timing_payload(task)
    customer_name = (customer_map or {}).get(i.customer_id, '')
    # 现场报告名：按最新版本号拼接（定稿去序号），无版本回退存储名
    submitted_name = ''
    if i.submitted_report:
        from models import SubmissionVersion as _SV
        latest = _SV.query.filter_by(entity_type='inspection', entity_id=i.id) \
            .order_by(_SV.version_no.desc()).first()
        if latest:
            submitted_name = report_display_name(
                'inspection', customer_name, task_title,
                (i.submitted_report or '').split('/')[-1],
                latest.version_no, latest.review_status == _const.REVIEW_APPROVED)
        else:
            submitted_name = (i.submitted_report or '').split('/')[-1]
    payload = {
        'id': i.id,
        'title': i.title,
        'customer_id': i.customer_id,
        'customer_name': customer_name,
        'task_id': i.task_id,
        'task_title': task_title,
        'task_status': task.status if task else '',
        'task_contract_period': task_timing['contract_period_text'],
        'task_deadline_period': task_timing['task_deadline_text'],
        'task_actual_start': task_timing['actual_start'],
        'task_actual_end': task_timing['actual_end'],
        'task_implementation_ended_at': task_timing.get('implementation_ended_at', ''),
        'task_actual_duration': task_timing['actual_duration_text'],
        'task_actual_effort': task_timing['actual_effort'],
        'task_departed_at': task_timing['departed_at'],
        'task_arrived_at': task_timing['arrived_at'],
        'task_field_ended_at': task_timing['field_ended_at'],
        'task_returned_at': task_timing['returned_at'],
        'task_segments': task_timing['segments'],
        'task_missing_phases': task_timing['missing_phases'],
        'inspection_date': i.inspection_date.strftime('%Y-%m-%d') if i.inspection_date else '',
        'overall_status': i.overall_status or '',
        'review_status': i.review_status or _const.REVIEW_DRAFT_LABEL,
        'reviewer_id': i.reviewer_id,
        'reviewer_name': (
            i.assigned_reviewer_rel.realname or i.assigned_reviewer_rel.username
        ) if i.assigned_reviewer_rel else '',
        'can_review': bool(
            i.review_status == _const.REVIEW_PENDING and
            has_permission('inspection:review', current_user) and
            (current_user.is_admin or i.reviewer_id in (None, current_user.id))
        ),
        'inspector_name': i.inspector_name or i.inspector or '',
        'inspector_user_id': i.inspector_user_id,
        'report_file': bool(i.report_file),
        'report_label': '有' if i.report_file else '无',
        'report_file_name': (i.report_file or '').split('/')[-1] or '',
        'submitted_report': bool(i.submitted_report),
        'submitted_report_name': submitted_name,
        'complete': complete,
        'missing_fields': missing,
        'location': i.location or '',
        'conclusion': i.conclusion or '',
    }
    if full:
        payload['content_json'] = parse_json(i.content_json, [], 'inspection.content_json')
        payload['field_values_json'] = parse_json(i.field_values_json, {}, 'inspection.field_values_json')
        payload['sections_json'] = parse_json(i.sections_json, {}, 'inspection.sections_json')
        payload['review_comment'] = i.review_comment or ''
        payload['reviewed_at'] = i.reviewed_at.strftime('%Y-%m-%d %H:%M') if i.reviewed_at else ''
        payload['created_at'] = i.created_at.strftime('%Y-%m-%d %H:%M') if i.created_at else ''
    return payload


@vue_api_bp.route('/api/inspections', methods=['GET'])
@login_required
@require_permission('inspection:view')
def api_inspection_list():
    from models import Inspection as _I, Customer as _C, InspectionTask as _IT
    from sqlalchemy.orm import joinedload as _jl
    from datetime import date as _date
    page = request.args.get('page', 1, type=int)
    page_size = min(request.args.get('page_size', 20, type=int), 100)
    search = (request.args.get('search') or '').strip()
    status = (request.args.get('status') or '').strip()
    review_status = (request.args.get('review_status') or '').strip()
    customer_id = request.args.get('customer_id', type=int)
    task_id = request.args.get('task_id', type=int)
    date_from = request.args.get('date_from') or ''
    date_to = request.args.get('date_to') or ''
    incomplete_only = request.args.get('incomplete_only', type=int) == 1

    q = _I.query.options(_jl(_I.customer_rel), _jl(_I.task_rel))
    # S6 数据隔离：非 all 范围按用户收窄（inspection 无 assigned_to，按 created/inspector 过滤）
    from utils.permission import apply_scope_filter
    q = apply_scope_filter(q, _I, current_user)
    if search:
        q = q.filter(_I.title.contains(search))
    if status:
        q = q.filter(_I.overall_status == status)
    if review_status:
        q = q.filter(_I.review_status == (
            _const.REVIEW_DRAFT if review_status == _const.REVIEW_DRAFT_LABEL else review_status
        ))
    if customer_id:
        q = q.filter(_I.customer_id == customer_id)
    if task_id:
        q = q.filter(_I.task_id == task_id)
    if date_from:
        try:
            q = q.filter(_I.inspection_date >= _date.fromisoformat(date_from))
        except ValueError:
            pass
    if date_to:
        try:
            q = q.filter(_I.inspection_date <= _date.fromisoformat(date_to))
        except ValueError:
            pass
    rows_all = q.order_by(_I.inspection_date.desc(), _I.id.desc()).all()
    if incomplete_only:
        from services.inspection_service import inspection_completeness
        rows_all = [i for i in rows_all if not inspection_completeness(i)[0]]
    total = len(rows_all)
    rows = rows_all[(page - 1) * page_size: page * page_size]
    customer_map = {c.id: c.name for c in _C.query.all()}
    task_ids = {i.task_id for i in rows if i.task_id}
    task_map = {t.id: t for t in _IT.query.filter(_IT.id.in_(task_ids)).all()} if task_ids else {}
    return ok({'items': [_inspection_payload(i, customer_map, task_map=task_map) for i in rows],
               'total': total, 'page': page, 'page_size': page_size})


@vue_api_bp.route('/api/inspections/<int:inspection_id>', methods=['GET'])
@login_required
@require_permission('inspection:view')
def api_inspection_get(inspection_id):
    from models import Inspection as _I
    i = _I.query.get_or_404(inspection_id)
    payload = _inspection_payload(i, {i.customer_id: i.customer_rel.name if i.customer_rel else ''}, full=True)
    return ok(payload)


@vue_api_bp.route('/api/inspections', methods=['POST'])
@login_required
@require_permission('inspection:add')
def api_inspection_create():
    from services.inspection_service import create_inspection
    data = request.get_json(silent=True) or {}
    try:
        i = create_inspection(data, current_user.realname or current_user.username)
        if data.get('conclusion'):
            i.conclusion = data['conclusion']
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return fail(str(e) or '巡检创建失败', 400)
    return ok({'id': i.id})


@vue_api_bp.route('/api/inspections/<int:inspection_id>', methods=['PUT'])
@login_required
@require_permission('inspection:edit')
def api_inspection_update(inspection_id):
    from services.inspection_service import update_inspection
    data = request.get_json(silent=True) or {}
    try:
        i = update_inspection(inspection_id, data)
        if 'conclusion' in data:
            i.conclusion = data.get('conclusion') or ''
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return fail(str(e) or '巡检更新失败', 400)
    return ok({'id': i.id})


@vue_api_bp.route('/api/inspections/<int:inspection_id>', methods=['DELETE'])
@login_required
@require_permission('inspection:delete')
def api_inspection_delete(inspection_id):
    from services.inspection_service import delete_inspection
    from models import Inspection as _I
    i = _I.query.get_or_404(inspection_id)
    current_app.logger.info(
        '巡检删除审计(Vue): 用户[%s] 删除巡检[%s](id=%s), IP=%s',
        current_user.username, i.title, i.id, request.remote_addr)
    try:
        delete_inspection(inspection_id)
    except Exception as e:
        db.session.rollback()
        return fail(str(e) or '巡检删除失败', 400)
    return ok(None)


@vue_api_bp.route('/api/inspections/<int:inspection_id>/submit', methods=['POST'])
@login_required
@require_permission('inspection:edit')
def api_inspection_submit(inspection_id):
    """提交审核：review_status → 待审核。

    支持 multipart（report_file 现场报告上传，补齐"记录页新建→提交审核"闭环）：
    带文件时保存到 submission 版本并置 submitted_report 后再提交。
    """
    from services.inspection_service import submit_for_review
    from services.submission_version_service import add_version, latest_pending_version
    from utils.upload import validate_upload
    from models import Inspection as _I
    from utils.constants import REVIEW_PENDING as _RP

    ALLOWED_REPORT_EXT = {'.doc', '.docx', '.pdf', '.xlsx', '.xls',
                          '.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp', '.zip'}
    i = _I.query.get_or_404(inspection_id)
    data = request.get_json(silent=True) or request.form or {}
    reviewer_id = data.get('reviewer_id')
    report_path = ''
    if request.files.get('report_file'):
        if i.submitted_report or latest_pending_version('inspection', inspection_id):
            return fail('该记录已有报告或待审核版本，请勿重复上传', 400)
        ok_flag, err, safe_name = validate_upload(request.files['report_file'], ALLOWED_REPORT_EXT, max_size_mb=50)
        if not ok_flag:
            return fail(err, 400)
        from uuid import uuid4
        subdir = f'inspection_reports/{i.id}/{uuid4().hex}'
        os.makedirs(os.path.join('static', 'uploads', subdir), exist_ok=True)
        report_path = os.path.join(subdir, safe_name)
        save_uploaded_file(request.files['report_file'], os.path.join('static', 'uploads', report_path))
        i.submitted_report = report_path
        add_version('inspection', inspection_id, report_file=report_path,
                    content={'conclusion': i.conclusion or '', 'remark': ''},
                    submitted_by_user_id=current_user.id, review_status=_RP)
    try:
        submit_for_review(
            inspection_id, current_user.realname or current_user.username,
            reviewer_id=reviewer_id, current_user_id=current_user.id,
            department_id=current_user.department_id)
    except Exception as e:
        db.session.rollback()
        return fail(str(e) or '提交审核失败', 400)
    # 提交审核：只通知本轮明确选择的审核人。
    try:
        from services.customer_notify_service import notify_task
        from models import SubmissionVersion
        if i.task_rel and SubmissionVersion.query.filter_by(entity_type='inspection', entity_id=i.id).count() <= 1:
            notify_task(i.task_rel, 'inspection_field_completed')
    except Exception:
        db.session.rollback()
        current_app.logger.warning('客户巡检结束通知未确认 inspection_id=%s', inspection_id)
    try:
        from utils.notifications import notify
        notify(
            i.reviewer_id, 'inspection',
            f'巡检记录 #{inspection_id} 等待你审核',
            f'{current_user.realname or current_user.username} 提交了「{i.customer_rel.name if i.customer_rel else ""}」巡检记录',
            f'/app/inspections/{inspection_id}')
        from utils.wecom_notify import (
            EVENT_INSPECTION_REVIEW_PENDING,
            inspection_record_review_notification_content,
            inspection_review_notification_content,
            wecom_broadcast,
        )
        actor_name = current_user.realname or current_user.username
        task = i.task_rel
        title = task.title if task else (i.title or '巡检记录')
        content = (
            inspection_review_notification_content(task, actor_name)
            if task else inspection_record_review_notification_content(i, actor_name)
        )
        wecom_broadcast(
            EVENT_INSPECTION_REVIEW_PENDING,
            title, content, '',
            target_user_ids=[i.reviewer_id] if i.reviewer_id else [],
            mode='markdown')
    except Exception:
        current_app.logger.warning('巡检提交通知发送失败 inspection_id=%s', inspection_id)
    return ok(None)


# ==================== 巡检审核检查项清单（V23：系统级可配置） ====================
DEFAULT_REVIEW_CHECKLIST = [
    {'name': '核心设备配置备份', 'enabled': True},
    {'name': '拓扑图', 'enabled': True},
    {'name': '资产信息', 'enabled': True},
    {'name': '链路状态及信息', 'enabled': True},
    {'name': '路由信息', 'enabled': True},
    {'name': '现场图片', 'enabled': True},
    {'name': '设备除尘', 'enabled': True},
    {'name': '机房环境', 'enabled': True},
    {'name': '会议测试', 'enabled': True},
]
REVIEW_CHECKLIST_SETTING_KEY = 'inspection_review_checklist'


def _get_review_checklist():
    """读取巡检审核检查项清单（SystemSetting，无效/缺失回退默认 9 项）"""
    from utils.json_fields import parse_json
    from models import SystemSetting
    row = SystemSetting.query.filter_by(key=REVIEW_CHECKLIST_SETTING_KEY).first()
    items = parse_json(row.value if row else '', [], 'system_settings.review_checklist')
    if not isinstance(items, list) or not items:
        return [dict(x) for x in DEFAULT_REVIEW_CHECKLIST]
    return items


@vue_api_bp.route('/api/system/inspection-review-checklist', methods=['GET'])
@login_required
@require_permission('inspection:view')
def api_review_checklist_get():
    return ok({'items': _get_review_checklist()})


@vue_api_bp.route('/api/system/inspection-review-checklist', methods=['PUT'])
@login_required
@require_permission('permission:edit')
def api_review_checklist_put():
    """管理员保存检查项清单（[{name, enabled}]，name 非空）"""
    from models import SystemSetting
    data = request.get_json(silent=True) or {}
    items = data.get('items') or []
    cleaned = []
    for it in items:
        if not isinstance(it, dict):
            continue
        name = (it.get('name') or '').strip()
        if name:
            cleaned.append({'name': name, 'enabled': bool(it.get('enabled', True))})
    if not cleaned:
        return fail('检查项不能为空', 400)
    row = SystemSetting.query.filter_by(key=REVIEW_CHECKLIST_SETTING_KEY).first()
    if not row:
        row = SystemSetting(key=REVIEW_CHECKLIST_SETTING_KEY, value='')
        db.session.add(row)
    row.value = dumps_json(cleaned)
    db.session.commit()
    return ok({'items': cleaned})


@vue_api_bp.route('/api/inspections/<int:inspection_id>/ai-analyze', methods=['POST'])
@login_required
@require_permission('inspection:review')
def api_inspection_ai_analyze(inspection_id):
    """AI 辅助审核：基于巡检记录内容生成分析建议（需在 AI 对接中启用配置）"""
    from utils.json_fields import parse_json
    from models import AIConfig, Inspection as _I
    cfg = AIConfig.query.filter_by(is_enabled=True).order_by(AIConfig.id).first()
    if not cfg:
        return fail('未配置可用的 AI 服务（系统设置 → AI 对接），无法使用 AI 辅助分析', 400)
    i = _I.query.get_or_404(inspection_id)
    if i.reviewer_id and i.reviewer_id != current_user.id and not current_user.is_admin:
        return fail('该巡检记录已指派给其他审核人', 403)
    parts = [f'巡检标题：{i.title}']
    if i.conclusion:
        parts.append(f'结论：{i.conclusion}')
    parts.append(f'总体状态：{i.overall_status or "-"}')
    parts.append(f'审核状态：{i.review_status or "-"}')
    if i.location:
        parts.append(f'地点：{i.location}')
    content = parse_json(i.content_json, [], 'inspection.content_json')
    if content:
        import json as _json
        parts.append('检查内容：' + _json.dumps(content, ensure_ascii=False)[:1500])
    from services.submission_version_service import latest_pending_version
    v = latest_pending_version('inspection', inspection_id)
    if v and v.content:
        import json as _json
        parts.append('最新提交内容：' + _json.dumps(v.content, ensure_ascii=False)[:1500])
    prompt = ('你是 IT 运维巡检审核助手。请基于以下巡检记录给出审核建议：'
              '1) 资料是否完整、结论与内容是否一致；2) 需要重点核实的事项；'
              '3) 建议通过或退回及理由。\n\n' + '\n'.join(parts))
    from utils.ai_client import AIClient
    try:
        text = AIClient(cfg).chat(prompt)
    except Exception as e:
        current_app.logger.warning('AI 巡检分析失败 inspection_id=%s: %s', inspection_id, e)
        return fail(f'AI 调用失败：{e}', 500)
    return ok({'analysis': text})


@vue_api_bp.route('/api/inspections/<int:inspection_id>/review', methods=['POST'])
@login_required
@require_permission('inspection:review')
def api_inspection_review(inspection_id):
    """审核巡检：approved=True 通过 / False 退回修改。
    remark=退回原因/审核意见，requirements=需要修改的内容（空时由需修改检查项自动拼装），
    checklist=检查项勾选 {"项名": "合格|需修改|不适用"}。"""
    from services.inspection_service import review_inspection
    from models import Inspection as _IC
    from services.submission_version_service import latest_pending_version
    data = request.get_json(silent=True) or {}
    inspection_before = _IC.query.get_or_404(inspection_id)
    if (inspection_before.reviewer_id and
            inspection_before.reviewer_id != current_user.id and
            not current_user.is_admin):
        return fail('该巡检记录已指派给其他审核人', 403)
    task_id = inspection_before.task_id
    task_old_status = inspection_before.task_rel.status if inspection_before.task_rel else ''
    approved = bool(data.get('approved'))
    remark = data.get('remark') or ''
    requirements = data.get('requirements') or ''
    checklist = data.get('checklist')
    if not approved and not requirements and isinstance(checklist, dict):
        need_fix = [name for name, status in checklist.items() if status == '需修改']
        if need_fix:
            requirements = '请完善：' + '、'.join(need_fix)
    try:
        review_inspection(
            inspection_id, approved, current_user.realname or current_user.username,
            remark, requirements, checklist, reviewer_user_id=current_user.id)
    except Exception as e:
        db.session.rollback()
        return fail(str(e) or '审核失败', 400)
    # ---- 审核通过但正式报告生成失败：补审计 + 通知管理员（service 层不碰 request）----
    if approved and current_app.config.get('AUTO_GENERATE_INSPECTION_REPORT'):
        try:
            from models import Inspection as _IG
            i = _IG.query.get(inspection_id)
            if i and i.review_status == _const.REVIEW_APPROVED and not i.report_file:
                from blueprints.vue_api_sys import audit_log
                from utils.notifications import _admin_user_ids, notify
                audit_log('inspection:report_failed', 'inspection', inspection_id,
                          f'巡检记录 #{inspection_id} 审核通过但正式报告生成失败，'
                          f'请在记录详情中点击"补生成报告"修复')
                for uid in _admin_user_ids(except_user_id=current_user.id):
                    notify(uid, 'inspection',
                           f'巡检 #{inspection_id} 正式报告生成失败',
                           '审核已通过但 Word 报告生成失败，请在巡检记录中点击"补生成报告"修复',
                           f'/app/inspections/{inspection_id}')
        except Exception:
            current_app.logger.warning('巡检报告失败审计/通知异常 inspection_id=%s', inspection_id)
    # ---- 事件源：审核结果通知提交工程师 ----
    try:
        from utils.notifications import notify
        i = _IC.query.get(inspection_id)
        target_uid = None
        if i:
            v = latest_pending_version('inspection', inspection_id)
            target_uid = (v.submitted_by if v else None) or i.inspector_user_id
        if target_uid and target_uid != current_user.id:
            approved_message = (
                '审核已通过并生成正式报告'
                if current_app.config.get('AUTO_GENERATE_INSPECTION_REPORT')
                else '审核已通过')
            notify(target_uid, 'inspection',
                   f'巡检「{i.title if i else ""}」审核{"通过" if approved else "退回"}',
                   '\n'.join(filter(None, [remark, requirements])) or (
                       approved_message if approved else '请按修改要求重新提交'),
                   f'/app/inspections/{inspection_id}')
    except Exception:
        current_app.logger.warning('巡检审核通知失败 inspection_id=%s', inspection_id)
    if task_id:
        try:
            from models import InspectionTask as _ITN
            from utils.wecom_notify import notify_task_status_changed
            task = db.session.get(_ITN, task_id)
            if task:
                notify_task_status_changed(
                    task, task_old_status,
                    current_user.realname or current_user.username,
                    current_user.id, review_reason=remark, review_requirements=requirements)
        except Exception:
            current_app.logger.warning(
                '巡检审核任务状态通知失败 inspection_id=%s',
                inspection_id, exc_info=True)
    return ok(None)


@vue_api_bp.route('/api/inspections/<int:inspection_id>/regenerate-report', methods=['POST'])
@login_required
@require_permission('inspection:review')
def api_inspection_regenerate_report(inspection_id):
    """补生成正式报告：仅限已通过的巡检且 report_file 为空（审核通过时生成失败的修复入口）。

    幂等：已有报告文件时拒绝（避免覆盖已定稿报告）。
    """
    if not current_app.config.get('AUTO_GENERATE_INSPECTION_REPORT'):
        return fail('当前仅支持人工上传报告，自动生成功能未启用', 400)
    from services.inspection_service import _generate_report_for_inspection
    from models import Inspection as _IC
    from utils.constants import REVIEW_APPROVED
    i = _IC.query.get_or_404(inspection_id)
    if i.review_status != REVIEW_APPROVED:
        return fail('仅审核已通过的巡检记录可补生成报告', 400)
    if i.report_file:
        return fail(f'该记录已有正式报告（{i.report_file}），无需补生成', 400)
    try:
        fname = _generate_report_for_inspection(i)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        current_app.logger.exception('补生成巡检报告失败 inspection_id=%s', inspection_id)
        return fail(f'报告生成失败：{str(e)[:200]}', 500)
    if not fname:
        return fail('报告生成器未返回文件路径，请检查服务端日志', 500)
    from blueprints.vue_api_sys import audit_log
    audit_log('inspection:regenerate_report', 'inspection', inspection_id,
              f'补生成正式报告 {fname}（操作人：{current_user.realname or current_user.username}）')
    current_app.logger.info(
        '巡检报告补生成审计: 用户[%s] 记录[%s](id=%s), IP=%s',
        current_user.username, inspection_id, inspection_id, request.remote_addr)
    return ok({'report_file': fname})


@vue_api_bp.route('/api/inspections/assets/<int:asset_id>/download', methods=['GET'])
@login_required
@require_permission('inspection:view')
def api_submission_asset_download(asset_id):
    """下载提交资料文件（配置包/拓扑图/资产清单等，防路径穿越）"""
    from models import SubmissionAsset as _SA
    a = _SA.query.get_or_404(asset_id)
    from utils.file_access_security import require_submission_access
    require_submission_access(a.version_rel)
    if a.asset_type in ('config_text', 'config_zip'):
        from utils.operation_token import require_op_token
        denied = require_op_token(external_required=True)(lambda: None)()
        if denied is not None:
            return denied
    if not a.file_path:
        return fail('该资料无附件文件', 404)
    return _send_report_file(a.file_path)


@vue_api_bp.route('/api/inspections/assets/<int:asset_id>/content', methods=['GET'])
@login_required
@require_permission('inspection:view')
def api_submission_asset_content(asset_id):
    """提交资料文本内容在线查看（核心设备文本配置）"""
    from models import SubmissionAsset as _SA
    a = _SA.query.get_or_404(asset_id)
    from utils.file_access_security import require_submission_access
    require_submission_access(a.version_rel)
    from utils.operation_token import require_op_token
    denied = require_op_token(external_required=True)(lambda: None)()
    if denied is not None:
        return denied
    return ok({'id': a.id, 'content': a.content_text or ''})


@vue_api_bp.route('/api/task-schedule/<int:task_id>/required-assets', methods=['GET'])
@login_required
@require_permission('inspection:view')
def api_task_required_assets(task_id):
    """任务提交资料必传配置（按任务模板）+ 任务客户设备列表（提交弹窗数据源）"""
    from services.inspection_service import (
        get_task_required_assets, inspection_reviewer_options)
    from models import InspectionTask as _IT, Device as _D
    t = _IT.query.get_or_404(task_id)
    devices = [{
        'id': d.id,
        'device_name': d.device_name,
        'device_type': d.device_type or '',
        'ip_address': d.ip_address or '',
        'is_in_use': bool(d.is_in_use),
    } for d in _D.query.filter_by(customer_id=t.customer_id)
        .order_by(_D.device_type, _D.device_name, _D.id).all()]
    request_limit_mb = max(
        1, int(current_app.config.get('MAX_CONTENT_LENGTH', 0) / 1024 / 1024))
    config_zip_limit_mb = min(
        request_limit_mb,
        max(1, int(current_app.config.get('INSPECTION_CONFIG_MAX_MB', request_limit_mb))),
    )
    submitter = t.assignee_rel or current_user
    reviewer_department_id = current_user.department_id
    if t.assignee_rel:
        reviewer_department_id = t.assignee_rel.department_id or reviewer_department_id
    reviewers = inspection_reviewer_options(submitter, reviewer_department_id)
    return ok({
        'required_assets': get_task_required_assets(t),
        'devices': devices,
        'reviewers': reviewers,
        'default_reviewer_id': reviewers[0]['id'] if reviewers else None,
        'upload_limits': {
            'request_mb': request_limit_mb,
            'config_zip_mb': config_zip_limit_mb,
        },
    })


@vue_api_bp.route('/api/inspections/task/<int:task_id>/material-draft', methods=['GET'])
@login_required
@require_permission('inspection:edit')
def api_task_material_draft(task_id):
    from services.task_material_service import read_draft
    from services.base import ServiceError
    try:
        return ok(read_draft(task_id, current_user))
    except ServiceError as exc:
        return fail(exc.message, exc.code if isinstance(exc.code, int) else 400)


@vue_api_bp.route('/api/inspections/task/<int:task_id>/material-draft/files/<file_id>', methods=['DELETE'])
@login_required
@require_permission('inspection:edit')
def api_task_material_draft_remove(task_id, file_id):
    from services.task_material_service import remove_draft_file
    from services.base import ServiceError
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or type(data.get('expected_version')) is not int:
        return fail('草稿版本必填', 400)
    try:
        return ok(remove_draft_file(task_id, current_user, file_id,
                                   data['expected_version'], request.remote_addr or ''))
    except ServiceError as exc:
        return fail(exc.message, exc.code if isinstance(exc.code, int) else 400)


@vue_api_bp.route('/api/inspections/task/<int:task_id>/material-contributions', methods=['GET', 'POST'])
@login_required
@require_permission('inspection:edit')
def api_task_material_contributions(task_id):
    from services.task_material_service import list_contributions, adopt_contribution
    from services.base import ServiceError
    try:
        if request.method == 'GET':
            return ok(list_contributions(task_id, current_user))
        data = request.get_json(silent=True)
        if (not isinstance(data, dict) or any(type(data.get(key)) is not int for key in
                ('source_user_id', 'source_version', 'expected_version'))
                or not isinstance(data.get('file_id'), str)):
            return fail('贡献人、文件和双方草稿版本必填', 400)
        return ok(adopt_contribution(task_id, current_user, data['source_user_id'],
            data['source_version'], data['file_id'], data['expected_version'], request.remote_addr or ''))
    except ServiceError as exc:
        return fail(exc.message, exc.code if isinstance(exc.code, int) else 400)


@vue_api_bp.route('/api/inspections/task/<int:task_id>/report', methods=['POST'])
@login_required
@require_permission('inspection:edit')
def api_inspection_upload_report(task_id):
    """工程师首次提交或向最近版本补传巡检资料。

    multipart 字段：
      mode=submit(默认，建版本并提交审核) | supplement(补传到最近版本，不改变状态)
      report_file(必传，可豁免：report_skip_reason) + conclusion + remark
      config_zip(完整配置包) + config_zip_device_id + config_zip_skip_reason
      config_text_file_N / config_text_content_N / config_text_name_N /
      config_text_device_id_N（核心设备文本配置；名称可自定义，设备关联可选）
      config_text_skip_reason
      topology_file（拓扑图）+ topology_skip_reason
      asset_list（资产清单 Excel，提交时解析导入设备）+ asset_list_skip_reason
    """
    from services.inspection_service import (supplement_report_assets_for_task,
                                             upload_report_for_task)
    from services.base import ServiceError
    from utils.upload import validate_upload
    from models import InspectionTask as _IT

    ALLOWED_REPORT_EXT = {'.doc', '.docx', '.pdf', '.xlsx', '.xls',
                          '.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp', '.zip'}
    ALLOWED_ZIP_EXT = {'.zip'}
    ALLOWED_TEXT_EXT = {'.txt', '.cfg', '.conf', '.log', '.text'}
    ALLOWED_TOPOLOGY_EXT = {'.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp',
                            '.pdf', '.vsd', '.vsdx', '.drawio', '.xml'}
    ALLOWED_ASSET_EXT = {'.xlsx', '.xls'}

    saved_paths = []

    def _save_file(f, subdir, allowed, max_mb=50, *, storage_only_zip=False):
        ok_flag, err, safe_name = validate_upload(
            f, allowed, max_size_mb=max_mb, storage_only_zip=storage_only_zip)
        if not ok_flag:
            return None, err
        from uuid import uuid4
        subdir = f'{subdir}/{uuid4().hex}'
        os.makedirs(os.path.join('static', 'uploads', subdir), exist_ok=True)
        rel = '/'.join(('uploads', subdir, safe_name))
        save_uploaded_file(f, os.path.join('static', rel))
        saved_paths.append(rel)
        return rel, None

    def _upload_fail(message, status=400):
        db.session.rollback()
        for rel in saved_paths:
            try:
                os.remove(os.path.join('static', rel))
            except OSError:
                pass
        return fail(message, status)

    task = _IT.query.get_or_404(task_id)
    mode = (request.form.get('mode') or 'submit').strip().lower()
    if mode not in ('submit', 'supplement', 'draft'):
        return fail('未知上传模式', 400)
    from services.task_material_service import authorized_draft_task
    if mode == 'draft':
        try:
            authorized_draft_task(task_id, current_user)
        except ServiceError as exc:
            return fail(exc.message, exc.code if isinstance(exc.code, int) else 400)
    elif (not current_user.is_admin and task.assigned_to_user_id and
            task.assigned_to_user_id != current_user.id):
        return fail('仅任务负责人可以正式提交或补传资料', 403)
    supplementing = mode == 'supplement'
    using_draft = request.form.get('use_draft') == '1'
    try:
        draft_version = int(request.form.get('draft_version', '0'))
    except ValueError:
        return fail('草稿版本无效', 400)

    report_path = ''
    report_skip_reason = (request.form.get('report_skip_reason') or '').strip()
    f = request.files.get('report_file')
    if f:
        report_path, err = _save_file(f, f'inspection_reports/{task.id}', ALLOWED_REPORT_EXT)
        if err:
            return _upload_fail('巡检报告：' + (err or '文件校验失败'))

    # 完整配置备份包
    config_zip_path = ''
    config_zip_file_name = ''
    config_zip_device_id = request.form.get('config_zip_device_id') or None
    config_zip_skip_reason = (request.form.get('config_zip_skip_reason') or '').strip()
    f = request.files.get('config_zip')
    if f:
        config_zip_file_name = (f.filename or '').strip()
        request_limit_mb = max(
            1, int(current_app.config.get('MAX_CONTENT_LENGTH', 0) / 1024 / 1024))
        config_zip_limit_mb = min(
            request_limit_mb,
            max(1, int(current_app.config.get(
                'INSPECTION_CONFIG_MAX_MB', request_limit_mb))),
        )
        config_zip_path, err = _save_file(
            f, f'inspection_configs/{task.id}', ALLOWED_ZIP_EXT,
            max_mb=config_zip_limit_mb, storage_only_zip=True)
        if err:
            return _upload_fail('完整配置备份包：' + (err or '文件校验失败'))

    # 核心设备文本配置（动态行：文件 N 或粘贴 N + 设备 N）
    config_texts = []
    handled_idx = set()
    for key, fobj in request.files.items():
        if not key.startswith('config_text_file_'):
            continue
        n = key.rsplit('_', 1)[-1]
        if not n.isdigit():
            continue
        handled_idx.add(n)
        tpath, err = _save_file(fobj, f'inspection_configs/{task.id}', ALLOWED_TEXT_EXT)
        if err:
            return _upload_fail('核心设备文本配置：' + (err or '文件校验失败'))
        dev_id = request.form.get(f'config_text_device_id_{n}') or None
        display_name = (request.form.get(f'config_text_name_{n}') or '').strip()
        content = ''
        try:
            with open(os.path.join('static', tpath), 'r', encoding='utf-8', errors='replace') as fh:
                content = fh.read()
        except Exception:
            pass
        config_texts.append({
            'device_id': dev_id,
            'name': display_name or (fobj.filename or '').strip(),
            'content': content,
            'file_path': tpath,
            'file_name': fobj.filename or '',
        })
    for n, value in request.form.items():
        if not n.startswith('config_text_content_'):
            continue
        idx = n.rsplit('_', 1)[-1]
        if not idx.isdigit() or idx in handled_idx:
            continue
        content = (value or '').strip()
        if not content:
            continue
        dev_id = request.form.get(f'config_text_device_id_{idx}') or None
        display_name = (request.form.get(f'config_text_name_{idx}') or '').strip()
        if not display_name and not dev_id:
            return _upload_fail(f'核心设备文本配置第 {int(idx) + 1} 项请填写配置名称或关联设备')
        config_texts.append({
            'device_id': dev_id,
            'name': display_name,
            'content': content,
            'file_path': '',
            'file_name': '',
        })
    config_text_skip_reason = (request.form.get('config_text_skip_reason') or '').strip()

    # 拓扑图
    topology_file_path = ''
    topology_file_name = ''
    topology_skip_reason = (request.form.get('topology_skip_reason') or '').strip()
    f = request.files.get('topology_file')
    if f:
        topology_file_path, err = _save_file(f, f'inspection_topologies/{task.id}', ALLOWED_TOPOLOGY_EXT)
        if err:
            return _upload_fail('拓扑图：' + (err or '文件校验失败'))
        topology_file_name = f.filename or ''

    # 资产清单（保存 + 解析导入设备）
    asset_list_path = ''
    asset_list_file_name = ''
    asset_list_skip_reason = (request.form.get('asset_list_skip_reason') or '').strip()
    asset_import_result = None
    f = request.files.get('asset_list')
    if f:
        asset_list_path, err = _save_file(f, f'inspection_assets/{task.id}', ALLOWED_ASSET_EXT)
        if err:
            return _upload_fail('资产清单：' + (err or '文件校验失败'))
        asset_list_file_name = f.filename or ''
    conclusion = (request.form.get('conclusion') or '').strip()
    remark = (request.form.get('remark') or '').strip()
    reviewer_id = request.form.get('reviewer_id') or None
    me = current_user
    payload = {
        'report_path': report_path,
        'conclusion': conclusion,
        'remark': remark,
        'reviewer_id': reviewer_id,
        'report_skip_reason': report_skip_reason,
        'config_zip_path': config_zip_path,
        'config_zip_file_name': config_zip_file_name,
        'config_zip_device_id': config_zip_device_id,
        'config_zip_skip_reason': config_zip_skip_reason,
        'config_texts': config_texts,
        'config_text_skip_reason': config_text_skip_reason,
        'topology_file_path': topology_file_path,
        'topology_file_name': topology_file_name,
        'topology_skip_reason': topology_skip_reason,
        'asset_list_path': asset_list_path,
        'asset_list_file_name': asset_list_file_name,
        'asset_list_skip_reason': asset_list_skip_reason,
    }
    try:
        if mode == 'draft':
            from services.task_material_service import save_draft
            return ok({'draft_saved': True, 'draft': save_draft(
                task.id, me, payload, draft_version, request.remote_addr or '',
                replace_fields=request.form.keys())})
        if using_draft:
            from services.task_material_service import merge_draft
            payload, _ = merge_draft(task.id, me, payload, draft_version, consume=True,
                                     replace_fields=request.form.keys())
        if payload['asset_list_path']:
            from services.asset_list_service import import_asset_list
            asset_import_result = import_asset_list(
                payload['asset_list_path'], task.customer_id,
                me.realname or me.username, payload['asset_list_file_name'], commit=False)
        if supplementing:
            supplement_payload = {k: v for k, v in payload.items()
                                  if not k.endswith('_skip_reason') and k != 'reviewer_id'}
            inspection, version, asset_result = supplement_report_assets_for_task(
                task.id, current_user_id=me.id, current_user_name=me.realname or me.username,
                force=me.is_admin, **supplement_payload)
        else:
            inspection, version, asset_result = upload_report_for_task(
                task.id, current_user_id=me.id, current_user_name=me.realname or me.username,
                force=me.is_admin, **payload)
    except ServiceError as e:
        current_app.logger.warning('巡检资料%s被拒绝 task_id=%s reason=%s',
                                   '补传' if supplementing else '提交', task_id, e)
        return _upload_fail(str(e) or ('补传失败' if supplementing else '上传失败'), e.code if isinstance(e.code, int) else 400)
    except Exception:
        current_app.logger.exception('巡检资料%s失败 task_id=%s',
                                     '补传' if supplementing else '提交', task_id)
        return _upload_fail('巡检资料保存失败，错误已记录，请稍后重试', 400)

    if asset_import_result is not None:
        try:
            from services.device_service import sync_customer_device_count
            sync_customer_device_count(task.customer_id)
        except Exception:
            current_app.logger.warning('巡检资产清单导入后设备数同步失败 task_id=%s', task_id)

    if supplementing or asset_result['assets'] or asset_result['skipped']:
        try:
            from blueprints.vue_api_sys import audit_log
            audit_log('inspection:supplement' if supplementing else '巡检提交资料同步',
                      'task', task.id,
                      '版本 %d；附件 %d 项、配置备份 %d 条、拓扑 %d 条、资产新增/更新 %s/%s' % (
                          version.version_no, asset_result['assets'],
                          asset_result['config_backups'], asset_result['topologies'],
                          (asset_import_result or {}).get('created', 0),
                          (asset_import_result or {}).get('updated', 0)))
        except Exception:
            current_app.logger.warning('巡检资料同步审计失败 task_id=%s', task_id)

    if not supplementing:
        if version.version_no == 1:
            try:
                from services.customer_notify_service import notify_task
                notify_task(task, 'inspection_field_completed')
            except Exception:
                db.session.rollback()
                current_app.logger.warning('客户巡检结束通知未确认 task_id=%s', task_id)
        # 首次/退回重提才发送审核通知；补传不重复制造审核通知。
        try:
            from utils.notifications import notify
            notify(
                inspection.reviewer_id, 'inspection',
                f'任务「{task.title}」等待你审核',
                f'{me.realname or me.username} 提交了巡检资料（{inspection.customer_rel.name if inspection.customer_rel else ""}）',
                '/app/inspections')
        except Exception:
            current_app.logger.warning('巡检资料提交通知发送失败 task_id=%s', task_id)

        try:
            from utils.wecom_notify import (
                EVENT_INSPECTION_REVIEW_PENDING,
                inspection_review_notification_content,
                wecom_broadcast)
            wecom_broadcast(
                EVENT_INSPECTION_REVIEW_PENDING,
                task.title,
                inspection_review_notification_content(
                    task, me.realname or me.username),
                '',
                target_user_ids=[inspection.reviewer_id] if inspection.reviewer_id else [],
                mode='markdown')
        except Exception:
            current_app.logger.warning(
                '巡检资料提交渠道通知失败 task_id=%s', task_id, exc_info=True)

    return ok({'inspection_id': inspection.id, 'version_no': version.version_no,
               'task_status': task.status,
               'supplemented': supplementing,
               'config_backups': asset_result['config_backups'],
               'topologies': asset_result['topologies'],
               'skipped': asset_result['skipped'],
               'asset_import': asset_import_result})


@vue_api_bp.route('/api/inspections/<int:inspection_id>/versions', methods=['GET'])
@login_required
@require_permission('inspection:view')
def api_inspection_versions(inspection_id):
    """巡检记录提交版本历史（每次上传报告 + 每轮审核意见）"""
    from services.submission_version_service import list_versions
    return ok(list_versions('inspection', inspection_id))


@vue_api_bp.route('/api/inspections/report/latest/<int:inspection_id>', methods=['GET'])
@login_required
@require_permission('inspection:view')
def api_inspection_report_latest(inspection_id):
    """下载巡检记录最新版现场报告（SSR 模板链接用）"""
    from models import SubmissionVersion as _SV
    v = _SV.query \
        .filter_by(entity_type='inspection', entity_id=inspection_id) \
        .filter(_SV.report_file != '') \
        .order_by(_SV.version_no.desc()).first()
    if not v:
        return fail('报告不存在', 404)
    from utils.file_access_security import require_submission_access
    require_submission_access(v)
    return _send_report_file(v.report_file)


@vue_api_bp.route('/api/inspections/report/<int:version_id>', methods=['GET'])
@login_required
@require_permission('inspection:view')
def api_inspection_report_download(version_id):
    """下载某版上传的现场报告（防路径穿越；文件名按客户+任务拼接，定稿去序号）"""
    from models import SubmissionVersion as _SV
    from services.submission_version_service import report_display_name, version_context
    v = _SV.query.get_or_404(version_id)
    if v.entity_type != 'inspection' or not v.report_file:
        return fail('报告不存在', 404)
    customer_name, title = version_context('inspection', v.entity_id)
    storage_name = (v.report_file or '').split('/')[-1] or ''
    download_name = report_display_name('inspection', customer_name, title,
                                        storage_name, v.version_no,
                                        v.review_status == _const.REVIEW_APPROVED)
    from utils.file_access_security import require_submission_access
    require_submission_access(v)
    return _send_report_file(v.report_file, download_name=download_name)


@vue_api_bp.route('/api/tickets/report/<int:version_id>', methods=['GET'])
@login_required
@require_permission('ticket:view')
def api_ticket_report_download(version_id):
    """下载某版上传的工单处理报告（防路径穿越；文件名按客户+工单拼接，定稿去序号）"""
    from models import SubmissionVersion as _SV
    from services.submission_version_service import report_display_name, version_context
    v = _SV.query.get_or_404(version_id)
    if v.entity_type != 'ticket' or not v.report_file:
        return fail('报告不存在', 404)
    customer_name, title = version_context('ticket', v.entity_id)
    storage_name = (v.report_file or '').split('/')[-1] or ''
    download_name = report_display_name('ticket', customer_name, title,
                                        storage_name, v.version_no,
                                        v.review_status == _const.REVIEW_APPROVED)
    from utils.file_access_security import require_submission_access
    require_submission_access(v)
    return _send_report_file(v.report_file, download_name=download_name)


@vue_api_bp.route('/api/submissions/assets/<int:asset_id>', methods=['DELETE'])
@login_required
@require_permission('report:delete')
def api_submission_asset_delete(asset_id):
    """删除一条提交附件（含磁盘文件），自动修正版本/记录引用并写审计。"""
    from models import SubmissionAsset as _SA
    from services.base import ServiceError
    from services.submission_version_service import delete_asset
    from utils.file_access_security import require_submission_access

    asset = _SA.query.get_or_404(asset_id)
    version = asset.version_rel
    if not version:
        return fail('附件缺少所属提交版本', 400)
    require_submission_access(version)
    entity_type, entity_id = version.entity_type, version.entity_id
    target = f'{asset.asset_type or ""} {asset.file_name or asset.file_path or ""}'.strip()
    try:
        result = delete_asset(asset_id, is_admin=bool(current_user.is_admin))
    except ServiceError as exc:
        return fail(exc.message, 400)

    from blueprints.vue_api_sys import audit_log
    audit_log('submission:asset_delete', entity_type, entity_id,
              f'删除提交附件 {target}')
    return ok(result)


@vue_api_bp.route('/api/submissions/versions/<int:version_id>', methods=['DELETE'])
@login_required
@require_permission('report:delete')
def api_submission_version_delete(version_id):
    """删除整轮提交（含附件文件与审核留痕），自动修正引用并写审计。"""
    from models import SubmissionVersion as _SV
    from services.base import ServiceError
    from services.submission_version_service import delete_version
    from utils.file_access_security import require_submission_access

    version = _SV.query.get_or_404(version_id)
    require_submission_access(version)
    entity_type, entity_id = version.entity_type, version.entity_id
    version_no, review_status = version.version_no, version.review_status or '未审核'
    try:
        result = delete_version(version_id, is_admin=bool(current_user.is_admin))
    except ServiceError as exc:
        return fail(exc.message, 400)

    from blueprints.vue_api_sys import audit_log
    audit_log('submission:version_delete', entity_type, entity_id,
              f'删除第 {version_no} 轮提交（{review_status}）')
    return ok(result)


@vue_api_bp.route('/api/reports/upload-file', methods=['DELETE'])
@login_required
@require_permission('report:delete')
def api_report_upload_file_delete():
    """删除 static/uploads 下的报告文件并清理引用（报告中心列表用）。"""
    from services.base import ServiceError
    from services.submission_version_service import delete_upload_file

    data = request.get_json(silent=True) or {}
    rel_path = (data.get('path') or '').strip()
    if not rel_path:
        return fail('缺少文件路径', 400)
    try:
        result = delete_upload_file(rel_path, is_admin=bool(current_user.is_admin))
    except ServiceError as exc:
        return fail(exc.message, 400)

    from blueprints.vue_api_sys import audit_log
    audit_log('report:delete', 'report', None, f'删除上传报告文件 {rel_path}')
    return ok(result)


@require_op_token(external_required=True)
def _send_report_file(rel_path, download_name=None):
    """安全下载 static/uploads/ 下的报告文件：realpath 校验防路径穿越。

    download_name 提供时以该可读文件名作为附件下载名（UTF-8 filename*）。
    """
    from urllib.parse import quote
    full = os.path.realpath(os.path.join('static', rel_path))
    base = os.path.realpath(os.path.join('static', 'uploads'))
    if not full.startswith(base + os.sep) or not os.path.isfile(full):
        # 历史数据可能缺少 uploads/ 前缀（static/uploads/<rel> 真实存在）。
        value = str(rel_path or '').replace('\\', '/').strip().lstrip('/')
        alt = os.path.realpath(os.path.join(base, value))
        if (value and not value.startswith(('uploads/', 'static/'))
                and alt.startswith(base + os.sep) and os.path.isfile(alt)):
            full = alt
        else:
            return fail('文件不存在', 404)
    resp = send_from_directory(os.path.dirname(full), os.path.basename(full), as_attachment=True)
    if download_name:
        resp.headers['Content-Disposition'] = \
            f"attachment; filename*=UTF-8''{quote(download_name)}"
    return resp


@vue_api_bp.route('/api/dicts/inspections', methods=['GET'])
@login_required
@require_permission('inspection:view')
def api_inspection_dicts():
    from models import Inspector as _I, InspectionTask as _IT
    from services.inspection_service import inspection_reviewer_options
    from utils.customer_scope import customer_dropdown_options
    customers = customer_dropdown_options(current_user)
    inspectors = [{'user_id': ins.user_id, 'name': ins.name}
                  for ins in _I.query.filter_by(is_active=True).order_by(_I.id).all()]
    tasks = []
    for t in _IT.query.order_by(_IT.id.desc()).limit(500).all():
        tasks.append({
            'id': t.id, 'title': t.title, 'status': t.status,
            'customer_id': t.customer_id,
            'customer_name': t.customer_rel.name if t.customer_rel else '',
            'assignee_id': t.assigned_to_user_id,
            'has_record': bool(t.records),
        })
    overall_statuses = [
        _const.OVERALL_NORMAL,
        _const.OVERALL_WARNING,
        _const.OVERALL_ERROR,
    ]
    review_statuses = [
        _const.REVIEW_DRAFT_LABEL,
        _const.REVIEW_PENDING,
        _const.REVIEW_APPROVED,
        _const.REVIEW_REJECTED,
    ]
    reviewers = inspection_reviewer_options(current_user, current_user.department_id)
    return ok({'customers': customers, 'inspectors': inspectors, 'tasks': tasks,
               'reviewers': reviewers,
               'default_reviewer_id': reviewers[0]['id'] if reviewers else None,
               'overall_statuses': overall_statuses, 'review_statuses': review_statuses})

# ==================== 地区管理 ====================
def _region_payload(r):
    return {'id': r.id, 'name': r.name, 'parent_id': r.parent_id, 'sort_order': r.sort_order or 0}


@vue_api_bp.route('/api/regions', methods=['GET'])
@login_required
@require_permission('region:view')
def api_region_list():
    from sqlalchemy.orm import joinedload
    from models import Region
    cities = Region.query.options(joinedload(Region.children)) \
        .filter_by(parent_id=None).order_by(Region.sort_order, Region.id).all()
    out = []
    for c in cities:
        kids = sorted(c.children, key=lambda d: (d.sort_order or 0, d.id))
        out.append({**_region_payload(c), 'children': [_region_payload(k) for k in kids]})
    return ok(out)


@vue_api_bp.route('/api/regions', methods=['POST'])
@login_required
@require_permission('region:add')
def api_region_add():
    from models import Region
    from sqlalchemy import func
    data = request.get_json(silent=True) or {}
    name = (data.get('name') or '').strip()
    if not name:
        return fail('地区名称不能为空')
    parent_id = data.get('parent_id') or None
    if Region.query.filter_by(name=name, parent_id=parent_id).first():
        return fail(f'同级已存在同名地区 "{name}"')
    max_so = db.session.query(func.max(Region.sort_order)).filter_by(parent_id=parent_id).scalar() or 0
    r = Region(name=name, parent_id=parent_id, sort_order=max_so + 1)
    db.session.add(r)
    db.session.commit()
    return ok({'id': r.id})


@vue_api_bp.route('/api/regions/<int:rid>', methods=['PUT'])
@login_required
@require_permission('region:edit')
def api_region_update(rid):
    from models import Region
    r = Region.query.get_or_404(rid)
    data = request.get_json(silent=True) or {}
    name = (data.get('name') or '').strip()
    if not name:
        return fail('地区名称不能为空')
    parent_id = data.get('parent_id') or None
    if parent_id == rid:
        return fail('不能将地区挂到自身')
    r.name = name
    r.parent_id = parent_id
    if 'sort_order' in data:
        r.sort_order = int(data.get('sort_order') or 0)
    db.session.commit()
    return ok(None)


@vue_api_bp.route('/api/regions/reorder', methods=['PUT'])
@login_required
@require_permission('region:edit')
def api_region_reorder():
    from models import Region
    from utils.reorder import reorder_siblings
    data = request.get_json(silent=True) or {}
    parent_id = int(data['parent_id']) if data.get('parent_id') else None
    try:
        old_ids, new_ids = reorder_siblings(Region, data.get('ids'), parent_id)
    except ValueError as exc:
        return fail(str(exc), 400)
    db.session.commit()
    from blueprints.vue_api_sys import audit_log
    audit_log('region:reorder', 'region', parent_id,
              f'父节点={parent_id}; 旧顺序={old_ids}; 新顺序={new_ids}')
    return ok(None)


@vue_api_bp.route('/api/regions/<int:rid>', methods=['DELETE'])
@login_required
@require_permission('region:delete')
def api_region_delete(rid):
    from models import Region
    r = Region.query.get_or_404(rid)
    if Region.query.filter_by(parent_id=rid).count() > 0:
        return fail('该地区下还有子地区，请先删除子地区')
    db.session.delete(r)
    db.session.commit()
    return ok(None)


# ==================== 单位类别 ====================
@vue_api_bp.route('/api/customer-categories', methods=['GET'])
@login_required
@require_permission('category:view')
def api_category_list():
    from models import CustomerCategory
    cats = CustomerCategory.query.order_by(CustomerCategory.sort_order, CustomerCategory.id).all()
    return ok([{'id': c.id, 'name': c.name, 'sort_order': c.sort_order or 0} for c in cats])


@vue_api_bp.route('/api/customer-categories', methods=['POST'])
@login_required
@require_permission('category:edit')
def api_category_add():
    from models import CustomerCategory
    data = request.get_json(silent=True) or {}
    name = (data.get('name') or '').strip()
    if not name:
        return fail('类别名称不能为空')
    if CustomerCategory.query.filter_by(name=name).first():
        return fail('类别名称已存在')
    from sqlalchemy import func
    max_sort = db.session.query(func.max(CustomerCategory.sort_order)).scalar() or 0
    cat = CustomerCategory(name=name, sort_order=max_sort + 10)
    db.session.add(cat)
    db.session.commit()
    return ok({'id': cat.id})


@vue_api_bp.route('/api/customer-categories/reorder', methods=['PUT'])
@login_required
@require_permission('category:edit')
def api_category_reorder():
    from models import CustomerCategory
    from utils.reorder import reorder_all
    data = request.get_json(silent=True) or {}
    try:
        old_ids, new_ids = reorder_all(CustomerCategory, data.get('ids'))
    except ValueError as exc:
        return fail(str(exc), 400)
    db.session.commit()
    from blueprints.vue_api_sys import audit_log
    audit_log('customer-category:reorder', 'customer-category', None,
              f'旧顺序={old_ids}; 新顺序={new_ids}')
    return ok(None)


@vue_api_bp.route('/api/customer-categories/<int:cid>', methods=['PUT'])
@login_required
@require_permission('category:edit')
def api_category_update(cid):
    from models import CustomerCategory
    cat = CustomerCategory.query.get_or_404(cid)
    data = request.get_json(silent=True) or {}
    name = (data.get('name') or '').strip()
    if name:
        cat.name = name
    if 'sort_order' in data:
        cat.sort_order = int(data.get('sort_order') or 0)
    db.session.commit()
    return ok(None)


@vue_api_bp.route('/api/customer-categories/<int:cid>', methods=['DELETE'])
@login_required
@require_permission('category:edit')
def api_category_delete(cid):
    from models import CustomerCategory, Customer
    cat = CustomerCategory.query.get_or_404(cid)
    count = Customer.query.filter_by(category_id=cid).count()
    if count > 0:
        return fail(f'类别「{cat.name}」下有 {count} 个客户，无法删除')
    db.session.delete(cat)
    db.session.commit()
    return ok(None)


# ==================== V24 导出筛选（巡检/工单/故障 + 资料包 bundle + 一次性下载） ====================
def _export_body():
    return request.get_json(silent=True) or {}


def _apply_date_range(q, column, data):
    date_from = (data.get('date_from') or '').strip()
    date_to = (data.get('date_to') or '').strip()
    if date_from:
        q = q.filter(column >= date_from)
    if date_to:
        q = q.filter(column <= date_to + ' 23:59:59')
    return q


@vue_api_bp.route('/api/inspections/export', methods=['POST'])
@login_required
@require_permission('inspection:view')
def api_v2_inspection_export():
    """巡检记录导出（base64 xlsx；columns + 客户 + 巡检日期范围）"""
    from sqlalchemy.orm import joinedload as _jl
    import base64
    from datetime import date as _date
    from utils.excel_export import export_xlsx
    from blueprints.vue_export import (INSPECTION_EXPORT_COLUMNS, resolve_columns,
                                       generic_rows)
    from models import Inspection as _I
    data = _export_body()
    try:
        codes = resolve_columns(INSPECTION_EXPORT_COLUMNS, data.get('columns'))
    except ValueError as e:
        return fail(str(e), 400)
    q = _I.query.options(_jl(_I.customer_rel), _jl(_I.task_rel))
    if data.get('customer_id'):
        q = q.filter(_I.customer_id == int(data['customer_id']))
    q = _apply_date_range(q, _I.inspection_date, data)
    records = q.order_by(_I.inspection_date.desc(), _I.id.desc()).all()
    headers = [dict(INSPECTION_EXPORT_COLUMNS)[c] for c in codes]
    from services.task_schedule_service import local_now as _task_now, task_timing_payload
    timing_now = _task_now()
    timing_map = {
        r.id: task_timing_payload(r.task_rel, now=timing_now) for r in records
    }

    def cell(r, code):
        timing = timing_map[r.id]
        return {
            'title': r.title or '', 'customer': r.customer_rel.name if r.customer_rel else '',
            'inspector': r.inspector_name or r.inspector or '',
            'task_title': r.task_rel.title if r.task_rel else '',
            'task_status': r.task_rel.status if r.task_rel else '',
            'task_contract_period': timing['contract_period_text'],
            'task_deadline_period': timing['task_deadline_text'],
            'task_actual_start': timing['actual_start'],
            'task_actual_end': timing['actual_end'],
            'task_implementation_ended_at': timing.get('implementation_ended_at', ''),
            'task_actual_duration': timing['actual_duration_text'],
            'task_actual_effort': timing['actual_effort'],
            'inspection_date': r.inspection_date.strftime('%Y-%m-%d') if r.inspection_date else '',
            'overall_status': r.overall_status or '',
            'review_status': r.review_status or '',
            'conclusion': r.conclusion or '',
            'location': r.location or '',
            'created_at': r.created_at.strftime('%Y-%m-%d %H:%M') if r.created_at else '',
        }.get(code, '')

    rows = generic_rows(records, codes, cell)
    tmp_path, download_name = export_xlsx(headers, rows, f'巡检导出_{_date.today().isoformat()}.xlsx',
                                          sheet_name='巡检记录')
    with open(tmp_path, 'rb') as fh:
        b64 = base64.b64encode(fh.read()).decode('ascii')
    try:
        os.remove(tmp_path)
    except OSError:
        pass
    from blueprints.vue_api_sys import audit_log
    from utils.export_audit import export_audit_detail
    audit_log('inspection:export', 'inspection', None,
              export_audit_detail(data, len(records), codes))
    return ok({'filename': download_name, 'content': b64})


@vue_api_bp.route('/api/inspections/export-bundle', methods=['POST'])
@login_required
@require_permission('inspection:view')
@require_op_token(external_required=True)
def api_v2_inspection_export_bundle():
    """巡检资料包 zip：客户/巡检{id}_{标题}/项目/ 目录 + 记录明细.xlsx（仅最新版本）"""
    from sqlalchemy.orm import joinedload as _jl
    from datetime import date as _date
    from utils.excel_export import export_xlsx
    from blueprints.vue_export import (INSPECTION_EXPORT_COLUMNS, BUNDLE_ITEM_LABELS,
                                       build_records_bundle, save_export_file, _safe_name)
    from models import Inspection as _I, Customer as _C
    data = _export_body()
    items = {str(x) for x in (data.get('items') or []) if str(x)}
    if items & {'config_text', 'config_zip'}:
        from utils.operation_token import require_op_token
        denied = require_op_token(external_required=True)(lambda: None)()
        if denied is not None:
            return denied
    unknown = items - set(BUNDLE_ITEM_LABELS)
    if unknown:
        return fail(f'未知导出项目：{", ".join(sorted(unknown))}', 400)
    if not items:
        return fail('请至少勾选一个导出项目', 400)
    q = _I.query.options(_jl(_I.customer_rel), _jl(_I.task_rel))
    from utils.permission import apply_scope_filter
    q = apply_scope_filter(q, _I, current_user)
    if data.get('customer_id'):
        q = q.filter(_I.customer_id == int(data['customer_id']))
    q = _apply_date_range(q, _I.inspection_date, data)
    records = q.order_by(_I.inspection_date.desc(), _I.id.desc()).all()
    if not records:
        return fail('没有符合条件的巡检记录', 400)
    customer_map = {c.id: c.name for c in _C.query.all()}
    codes = [c for c, _ in INSPECTION_EXPORT_COLUMNS]
    headers = [h for _, h in INSPECTION_EXPORT_COLUMNS]
    from services.task_schedule_service import local_now as _task_now, task_timing_payload
    timing_now = _task_now()
    timing_map = {
        r.id: task_timing_payload(r.task_rel, now=timing_now) for r in records
    }

    def cell(r, code):
        timing = timing_map[r.id]
        return {
            'title': r.title or '', 'customer': customer_map.get(r.customer_id, ''),
            'inspector': r.inspector_name or r.inspector or '',
            'task_title': r.task_rel.title if r.task_rel else '',
            'task_status': r.task_rel.status if r.task_rel else '',
            'task_contract_period': timing['contract_period_text'],
            'task_deadline_period': timing['task_deadline_text'],
            'task_actual_start': timing['actual_start'],
            'task_actual_end': timing['actual_end'],
            'task_implementation_ended_at': timing.get('implementation_ended_at', ''),
            'task_actual_duration': timing['actual_duration_text'],
            'task_actual_effort': timing['actual_effort'],
            'inspection_date': r.inspection_date.strftime('%Y-%m-%d') if r.inspection_date else '',
            'overall_status': r.overall_status or '',
            'review_status': r.review_status or '',
            'conclusion': r.conclusion or '',
            'location': r.location or '',
            'created_at': r.created_at.strftime('%Y-%m-%d %H:%M') if r.created_at else '',
        }.get(code, '')

    from blueprints.vue_export import generic_rows
    rows = generic_rows(records, codes, cell)
    excel_path, _ = export_xlsx(headers, rows, f'巡检明细_{_date.today().isoformat()}.xlsx',
                                sheet_name='巡检记录')
    from blueprints.vue_export import _latest_versions
    versions = _latest_versions('inspection', [r.id for r in records])
    files = []
    for r in records:
        folder = f'{_safe_name(customer_map.get(r.customer_id, "未知客户"))}/巡检{r.id}_{_safe_name(r.title or "")}'
        v = versions.get(r.id)
        assets = v.assets if v else []
        for a in assets:
            if a.asset_type not in items or not a.file_path:
                continue
            full = os.path.join('static', a.file_path.replace('/', os.sep))
            fname = a.file_name or os.path.basename(a.file_path)
            files.append((full, f'{folder}/{BUNDLE_ITEM_LABELS[a.asset_type]}/{fname}'))
        if 'config_text' in items:
            for a in assets:
                if a.asset_type == 'config_text' and not a.file_path and a.content_text:
                    import tempfile
                    try:
                        fd, txt_path = tempfile.mkstemp(suffix='.txt', prefix='cfgtext_')
                        with os.fdopen(fd, 'w', encoding='utf-8') as f:
                            f.write(a.content_text or '')
                        fname = a.file_name or f'config_{a.id}.txt'
                        files.append((txt_path, f'{folder}/核心设备文本配置/{fname}'))
                    except OSError:
                        pass
        if 'formal_report' in items and r.report_file:
            full = os.path.join('static', r.report_file.replace('/', os.sep))
            fname = os.path.basename(r.report_file)
            files.append((full, f'{folder}/正式报告/{fname}'))
    zip_path = build_records_bundle(excel_path, files, '巡检资料包')
    token = save_export_file(zip_path, f'巡检资料包_{_date.today().isoformat()}.zip',
                             user_id=current_user.id)
    from blueprints.vue_api_sys import audit_log
    from utils.export_audit import export_audit_detail
    audit_log('inspection:export_bundle', 'inspection', None,
              export_audit_detail(data, len(records), sorted(items), token))
    return ok({'filename': f'巡检资料包_{_date.today().isoformat()}.zip',
               'download_url': f'/api/v2/export-download/{token}'})


@vue_api_bp.route('/api/tickets/export', methods=['POST'])
@login_required
@require_permission('ticket:view')
def api_v2_ticket_export():
    """工单导出（base64 xlsx；columns + 客户 + 创建时间范围）"""
    from sqlalchemy.orm import joinedload as _jl
    import base64
    from datetime import date as _date
    from utils.excel_export import export_xlsx
    from blueprints.vue_export import (TICKET_EXPORT_COLUMNS, TICKET_EXPORT_AVAILABLE_COLUMNS,
                                       resolve_columns, generic_rows)
    from models import Ticket as _T, Device as _D
    data = _export_body()
    try:
        codes = resolve_columns(TICKET_EXPORT_AVAILABLE_COLUMNS, data.get('columns')) \
            if data.get('columns') else resolve_columns(TICKET_EXPORT_COLUMNS, None)
    except ValueError as e:
        return fail(str(e), 400)
    q = _T.query.options(_jl(_T.customer_rel))
    from utils.permission import apply_scope_filter
    q = apply_scope_filter(q, _T, current_user)
    if data.get('customer_id'):
        q = q.filter(_T.customer_id == int(data['customer_id']))
    q = _apply_date_range(q, _T.created_at, data)
    records = q.order_by(_T.id.desc()).all()
    headers = [dict(TICKET_EXPORT_AVAILABLE_COLUMNS)[c] for c in codes]
    device_ids = {r.related_device_id for r in records if r.related_device_id}
    device_map = dict(db.session.query(_D.id, _D.device_name)
                      .filter(_D.id.in_(device_ids)).all()) if device_ids else {}
    from services.ticket_service import ticket_completeness
    from services.ticket_timing_service import ticket_timing_payloads
    timing_map = ticket_timing_payloads(records)

    def cell(r, code):
        complete, _ = ticket_completeness(r)
        timing = timing_map[r.id]
        return {
            'number': r.number or '', 'title': r.title or '', 'priority': r.priority or '',
            'status': r.status or '', 'customer': r.customer_rel.name if r.customer_rel else '',
            'severity_level': r.severity_level or '',
            'reporter': r.reporter or '', 'reporter_phone': r.reporter_phone or '',
            'related_device_name': device_map.get(r.related_device_id, ''),
            'fault_category': '/'.join(x for x in (r.fault_category_level1 or '',
                                                   r.fault_category_level2 or '',
                                                   r.fault_category_level3 or '') if x),
            'assigned_to': r.assigned_to or '',
            'created_by': r.created_by or '',
            'description': r.description or '', 'diagnosis': r.diagnosis or '',
            'solution': r.solution or '', 'complete': '是' if complete else '否',
            'audit_status': r.audit_status or '', 'accept_status': r.accept_status or '',
            'sla_deadline': r.sla_deadline.strftime('%Y-%m-%d %H:%M') if r.sla_deadline else '',
            'created_at': r.created_at.strftime('%Y-%m-%d %H:%M') if r.created_at else '',
            'assigned_at': r.assigned_at.strftime('%Y-%m-%d %H:%M') if r.assigned_at else '',
            'accepted_at': r.accepted_at.strftime('%Y-%m-%d %H:%M') if r.accepted_at else '',
            'completed_at': r.completed_at.strftime('%Y-%m-%d %H:%M') if r.completed_at else '',
            'reported_at': timing['reported_at'],
            'handling_started_at': timing['started_at'],
            'handling_finished_at': timing['finished_at'],
            'response_duration': timing['response_duration_text'],
            'handling_duration': timing['handling_duration_text'],
            'handling_person_days': timing['handling_person_days'],
            'effort_rule': timing.get('effort_rule_label', '历史小时折算'),
            'timing_quality': timing.get('timing_quality_label', '历史记录'),
            'closure_duration': timing['closure_duration_text'],
            'timing_source': timing['source'],
        }.get(code, '')

    rows = generic_rows(records, codes, cell)
    tmp_path, download_name = export_xlsx(headers, rows, f'工单导出_{_date.today().isoformat()}.xlsx',
                                          sheet_name='工单')
    with open(tmp_path, 'rb') as fh:
        b64 = base64.b64encode(fh.read()).decode('ascii')
    try:
        os.remove(tmp_path)
    except OSError:
        pass
    from blueprints.vue_api_sys import audit_log
    from utils.export_audit import export_audit_detail
    audit_log('ticket:export', 'ticket', None,
              export_audit_detail(data, len(records), codes))
    return ok({'filename': download_name, 'content': b64})


@vue_api_bp.route('/api/tickets/export-bundle', methods=['POST'])
@login_required
@require_permission('ticket:view')
def api_v2_ticket_export_bundle():
    """工单处理报告包 zip：客户/工单{id}_{标题}/处理报告/（最新版本）+ 记录明细.xlsx"""
    from sqlalchemy.orm import joinedload as _jl
    from datetime import date as _date
    from utils.excel_export import export_xlsx
    from blueprints.vue_export import (TICKET_EXPORT_COLUMNS, build_records_bundle,
                                       save_export_file, _safe_name, _latest_versions,
                                       generic_rows)
    from models import Ticket as _T, Customer as _C
    data = _export_body()
    q = _T.query.options(_jl(_T.customer_rel))
    from utils.permission import apply_scope_filter
    q = apply_scope_filter(q, _T, current_user)
    if data.get('customer_id'):
        q = q.filter(_T.customer_id == int(data['customer_id']))
    q = _apply_date_range(q, _T.created_at, data)
    records = q.order_by(_T.id.desc()).all()
    if not records:
        return fail('没有符合条件的工单', 400)
    customer_map = {c.id: c.name for c in _C.query.all()}
    headers = [h for _, h in TICKET_EXPORT_COLUMNS]
    codes = [c for c, _ in TICKET_EXPORT_COLUMNS]
    from services.ticket_timing_service import ticket_timing_payloads
    timing_map = ticket_timing_payloads(records)

    def cell(r, code):
        timing = timing_map[r.id]
        return {
            'number': r.number or '', 'title': r.title or '', 'priority': r.priority or '',
            'status': r.status or '', 'customer': customer_map.get(r.customer_id, ''),
            'reporter': r.reporter or '', 'assigned_to': r.assigned_to or '',
            'created_by': r.created_by or '',
            'created_at': r.created_at.strftime('%Y-%m-%d %H:%M') if r.created_at else '',
            'completed_at': r.completed_at.strftime('%Y-%m-%d %H:%M') if r.completed_at else '',
            'reported_at': timing['reported_at'],
            'handling_started_at': timing['started_at'],
            'handling_finished_at': timing['finished_at'],
            'response_duration': timing['response_duration_text'],
            'handling_duration': timing['handling_duration_text'],
            'handling_person_days': timing['handling_person_days'],
            'effort_rule': timing.get('effort_rule_label', '历史小时折算'),
            'timing_quality': timing.get('timing_quality_label', '历史记录'),
            'closure_duration': timing['closure_duration_text'],
            'timing_source': timing['source'],
        }.get(code, '')

    rows = generic_rows(records, codes, cell)
    excel_path, _ = export_xlsx(headers, rows, f'工单明细_{_date.today().isoformat()}.xlsx',
                                sheet_name='工单')
    versions = _latest_versions('ticket', [r.id for r in records])
    files = []
    for r in records:
        v = versions.get(r.id)
        if not v or not v.report_file:
            continue
        folder = f'{_safe_name(customer_map.get(r.customer_id, "未知客户"))}/工单{r.id}_{_safe_name(r.title or "")}'
        full = os.path.join('static', v.report_file.replace('/', os.sep))
        fname = os.path.basename(v.report_file)
        files.append((full, f'{folder}/处理报告/{fname}'))
    zip_path = build_records_bundle(excel_path, files, '工单报告包')
    token = save_export_file(zip_path, f'工单报告包_{_date.today().isoformat()}.zip',
                             user_id=current_user.id)
    from blueprints.vue_api_sys import audit_log
    from utils.export_audit import export_audit_detail
    audit_log('ticket:export_bundle', 'ticket', None,
              export_audit_detail(data, len(records), ['report'], token))
    return ok({'filename': f'工单报告包_{_date.today().isoformat()}.zip',
               'download_url': f'/api/v2/export-download/{token}'})


@vue_api_bp.route('/api/faults/export', methods=['POST'])
@login_required
@require_permission('fault:view')
def api_v2_fault_export():
    """故障记录导出（base64 xlsx；columns + 客户 + 故障时间范围）"""
    from sqlalchemy.orm import joinedload as _jl
    import base64
    from datetime import date as _date
    from utils.excel_export import export_xlsx
    from blueprints.vue_export import (FAULT_EXPORT_COLUMNS, FAULT_EXPORT_AVAILABLE_COLUMNS,
                                       resolve_columns, generic_rows)
    from models import Fault as _F, Ticket as _T
    data = _export_body()
    try:
        codes = resolve_columns(FAULT_EXPORT_AVAILABLE_COLUMNS, data.get('columns')) \
            if data.get('columns') else resolve_columns(FAULT_EXPORT_COLUMNS, None)
    except ValueError as e:
        return fail(str(e), 400)
    q = _F.query.options(_jl(_F.customer_rel))
    from utils.permission import apply_scope_filter
    q = apply_scope_filter(q, _F, current_user)
    if data.get('customer_id'):
        q = q.filter(_F.customer_id == int(data['customer_id']))
    q = _apply_date_range(q, _F.fault_time, data)
    records = q.order_by(_F.fault_time.desc(), _F.id.desc()).all()
    headers = [dict(FAULT_EXPORT_AVAILABLE_COLUMNS)[c] for c in codes]
    ticket_ids = {r.ticket_id for r in records if r.ticket_id}
    ticket_map = dict(db.session.query(_T.id, _T.number)
                      .filter(_T.id.in_(ticket_ids)).all()) if ticket_ids else {}
    from services.ticket_timing_service import fault_timing_payloads
    timing_map = fault_timing_payloads(records)

    def cell(r, code):
        timing = timing_map[r.id]
        return {
            'title': r.title or '', 'customer': r.customer_rel.name if r.customer_rel else '',
            'handler': r.handler or '',
            'fault_time': r.fault_time.strftime('%Y-%m-%d %H:%M') if r.fault_time else '',
            'fault_type': r.fault_type or '',
            'fault_category': '/'.join(x for x in (r.fault_category_level1 or '',
                                                   r.fault_category_level2 or '',
                                                   r.fault_category_level3 or '') if x),
            'result': r.result or '', 'impact_range': r.impact_range or '',
            'fault_description': r.fault_description or '',
            'fault_cause': r.fault_cause or '',
            'solution': r.solution or '',
            'recovery_time': timing['finished_at'],
            'handling_started_at': timing['started_at'],
            'handling_duration': timing['handling_duration_text'],
            'handling_person_days': timing['handling_person_days'],
            'effort_rule': timing.get('effort_rule_label', '历史小时折算'),
            'timing_quality': timing.get('timing_quality_label', '历史记录'),
            'timing_source': timing['source'],
            'ticket_number': ticket_map.get(r.ticket_id, ''),
            'created_at': r.created_at.strftime('%Y-%m-%d %H:%M') if r.created_at else '',
        }.get(code, '')

    rows = generic_rows(records, codes, cell)
    tmp_path, download_name = export_xlsx(headers, rows, f'故障导出_{_date.today().isoformat()}.xlsx',
                                          sheet_name='故障记录')
    with open(tmp_path, 'rb') as fh:
        b64 = base64.b64encode(fh.read()).decode('ascii')
    try:
        os.remove(tmp_path)
    except OSError:
        pass
    from blueprints.vue_api_sys import audit_log
    from utils.export_audit import export_audit_detail
    audit_log('fault:export', 'fault', None,
              export_audit_detail(data, len(records), codes))
    return ok({'filename': download_name, 'content': b64})


@vue_api_bp.route('/api/inspections/import', methods=['POST'])
@login_required
@require_permission('inspection:add')
def api_v2_inspection_import():
    """巡检记录批量导入（multipart import_file；字段由导入模板注册表统一定义）。"""
    from utils.upload import validate_upload, save_temp_upload, open_excel, cleanup_temp_file
    from services.batch_import_service import import_inspections
    if 'import_file' not in request.files:
        return fail('请选择要导入的 Excel 文件', 400)
    f = request.files['import_file']
    ok_flag, err, _ = validate_upload(f, {'.xlsx', '.xls'}, max_size_mb=20)
    if not ok_flag:
        return fail(err, 400)
    tmp = save_temp_upload(f, suffix='.xlsx')
    try:
        wb, ws, err2 = open_excel(tmp, app=current_app)
        if err2:
            return fail(err2[0], 400)
        success, errors, skipped = import_inspections(ws)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        current_app.logger.exception('巡检记录导入失败')
        return fail(f'导入失败：{e}', 400)
    finally:
        cleanup_temp_file(tmp)
    msg = f'巡检记录导入完成：新增 {success} 条'
    return ok({'message': msg, 'success': success, 'skipped': skipped, 'errors': errors[:50]})


@vue_api_bp.route('/api/faults/import', methods=['POST'])
@login_required
@require_permission('fault:add')
def api_v2_fault_import():
    """故障记录批量导入（multipart import_file；字段由导入模板注册表统一定义）。"""
    from utils.upload import validate_upload, save_temp_upload, open_excel, cleanup_temp_file
    from services.batch_import_service import import_faults
    if 'import_file' not in request.files:
        return fail('请选择要导入的 Excel 文件', 400)
    f = request.files['import_file']
    ok_flag, err, _ = validate_upload(f, {'.xlsx', '.xls'}, max_size_mb=20)
    if not ok_flag:
        return fail(err, 400)
    tmp = save_temp_upload(f, suffix='.xlsx')
    try:
        wb, ws, err2 = open_excel(tmp, app=current_app)
        if err2:
            return fail(err2[0], 400)
        success, errors, skipped = import_faults(ws)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        current_app.logger.exception('故障记录导入失败')
        return fail(f'导入失败：{e}', 400)
    finally:
        cleanup_temp_file(tmp)
    msg = f'故障记录导入完成：新增 {success} 条'
    return ok({'message': msg, 'success': success, 'skipped': skipped, 'errors': errors[:50]})


@vue_api_bp.route('/api/v2/export-download/<token>', methods=['GET'])
@login_required
@require_op_token(external_required=True)
def api_v2_export_download(token):
    """一次性文件下载（bundle zip / 设备密码包；GET 后即删；密码包经响应头下发密码）"""
    from blueprints.vue_export import serve_export_file
    resp = serve_export_file(token, current_user.id, current_user.is_admin)
    if resp is None:
        return fail('下载链接不存在、已失效或已使用', 404)
    return resp
