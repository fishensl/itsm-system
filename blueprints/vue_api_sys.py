# -*- coding: utf-8 -*-
"""Vue SPA 系统 API（系统域：用户/RBAC / 部门 / 备份 / 审计日志 / 系统概览）

复用 blueprints.vue_api 的 vue_api_bp 蓝图对象与 ok/fail 契约。
"""
from flask import request, current_app
from flask_login import login_required, current_user

from blueprints.vue_api import vue_api_bp, ok, fail
from utils.upload import save_uploaded_file
from models import db, Role, user_regions
from utils.permission import require_permission, admin_required
from utils.operation_token import require_op_token


def audit_log(action, target_type='', target_id=None, detail=''):
    """写操作审计（表 + logger 双写，失败不阻断主流程）"""
    from models import AuditLog
    from utils.access_control import client_ip
    source_ip = client_ip()
    try:
        db.session.add(AuditLog(
            user_id=current_user.id if current_user.is_authenticated else None,
            username=current_user.username if current_user.is_authenticated else '',
            action=action, target_type=target_type, target_id=target_id,
            detail=(detail or '')[:500], ip=source_ip))
        db.session.commit()
        current_app.logger.info(
            '审计[%s] 用户[%s] %s%s, IP=%s',
            action,
            current_user.username if current_user.is_authenticated else '?',
            f'{target_type}#{target_id} ' if target_type else '',
            detail, source_ip)
    except Exception:
        db.session.rollback()
        current_app.logger.warning('审计写入失败: %s', action)


# ==================== 审计日志 ====================
@vue_api_bp.route('/api/audit-logs', methods=['GET'])
@login_required
def api_audit_logs():
    """审计日志查询（admin；敏感操作均经 audit_log 写入）"""
    if not current_user.is_admin:
        return fail('需要管理员权限', 403)
    from models import AuditLog
    page = request.args.get('page', 1, type=int)
    page_size = min(request.args.get('page_size', 20, type=int), 100)
    username = (request.args.get('username') or '').strip()
    action = (request.args.get('action') or '').strip()
    target_type = (request.args.get('target_type') or '').strip()
    date_from = (request.args.get('date_from') or '').strip()
    date_to = (request.args.get('date_to') or '').strip()

    q = AuditLog.query
    if username:
        q = q.filter(AuditLog.username.contains(username))
    if action:
        q = q.filter(AuditLog.action == action)
    if target_type:
        q = q.filter(AuditLog.target_type == target_type)
    if date_from:
        q = q.filter(AuditLog.created_at >= date_from)
    if date_to:
        q = q.filter(AuditLog.created_at <= date_to + ' 23:59:59')
    total = q.count()
    rows = q.order_by(AuditLog.id.desc()).offset((page - 1) * page_size).limit(page_size).all()
    return ok({
        'items': [{
            'id': r.id, 'username': r.username, 'action': r.action,
            'target_type': r.target_type, 'target_id': r.target_id,
            'detail': r.detail, 'ip': r.ip,
            'created_at': r.created_at.strftime('%Y-%m-%d %H:%M:%S') if r.created_at else '',
        } for r in rows],
        'total': total, 'page': page, 'page_size': page_size,
    })


@vue_api_bp.route('/api/dicts/audit', methods=['GET'])
@login_required
def api_audit_dicts():
    if not current_user.is_admin:
        return fail('需要管理员权限', 403)
    from models import AuditLog
    actions = [r[0] for r in db.session.query(AuditLog.action).distinct()
               .filter(AuditLog.action != '').order_by(AuditLog.action).all()]
    target_types = [r[0] for r in db.session.query(AuditLog.target_type).distinct()
                    .filter(AuditLog.target_type != '').order_by(AuditLog.target_type).all()]
    return ok({'actions': actions, 'target_types': target_types})


# ==================== 用户管理（admin） ====================
def _set_user_roles(user, roles):
    """设置用户多角色：校验非空、角色存在；写入 role_codes 并同步主角色 role"""
    codes = [str(r).strip() for r in (roles or []) if str(r).strip()]
    if not codes:
        raise ValueError('至少选择一个角色')
    existing = {r.code for r in Role.query.all()}
    unknown = [c for c in codes if c not in existing]
    if unknown:
        raise ValueError(f'角色不存在：{", ".join(unknown)}')
    user.set_role_codes(codes)


@vue_api_bp.route('/api/users', methods=['GET'])
@login_required
def api_user_list():
    if not current_user.is_admin:
        return fail('需要管理员权限', 403)
    from models import User, Department
    page = max(request.args.get('page', 1, type=int), 1)
    page_size = min(request.args.get('page_size', 20, type=int), 100)
    search = (request.args.get('search') or '').strip()
    q = User.query
    if search:
        like = f'%{search}%'
        q = q.filter(db.or_(User.username.like(like), User.realname.like(like)))
    total = q.count()
    users = q.order_by(User.id).offset((page - 1) * page_size).limit(page_size).all()
    dept_map = {d.id: d.name for d in Department.query.all()}
    roles = [r.code for r in Role.query.filter_by(is_active=True)
             .order_by(Role.sort_order, Role.id).all()]
    role_names = {r.code: r.name for r in Role.query.all()}
    # 用户负责区域：一次 IN 预加载（多对多），避免逐用户 N+1
    region_map = {}
    if users:
        from models import Region
        uids = [u.id for u in users]
        rows = db.session.execute(
            db.select(user_regions.c.user_id, user_regions.c.region_id)
            .where(user_regions.c.user_id.in_(uids))
            .order_by(user_regions.c.region_id)).all()
        for uid, rid in rows:
            region_map.setdefault(uid, []).append(rid)
        region_names = {r.id: r.name for r in Region.query.all()}
    else:
        region_names = {}
    # 用户直接关联客户：一次 IN 预加载
    cust_map = {}
    cust_names = {}
    if users:
        from models import Customer, customer_engineers as _ce
        uids = [u.id for u in users]
        rows = db.session.execute(
            db.select(_ce.c.engineer_id, _ce.c.customer_id)
            .where(_ce.c.engineer_id.in_(uids))
            .order_by(_ce.c.customer_id)).all()
        for uid, cid in rows:
            cust_map.setdefault(uid, []).append(cid)
        if cust_map:
            all_cids = {cid for cids in cust_map.values() for cid in cids}
            cust_names = {c.id: c.name for c in Customer.query.filter(Customer.id.in_(all_cids))}
    return ok({
        'users': [{
            'id': u.id, 'username': u.username, 'realname': u.realname or '',
            'role': u.role or 'viewer', 'role_name': role_names.get(u.role, u.role or 'viewer'),
            'roles': u.role_codes_list(),
            'department_id': u.department_id,
            'department_name': dept_map.get(u.department_id, ''),
            'is_active': bool(u.is_active), 'phone': u.phone or '', 'email': u.email or '',
            'certifications': u.cert_list(),
            'region_ids': region_map.get(u.id, []),
            'region_names': [region_names.get(rid, '') for rid in region_map.get(u.id, [])],
            'customer_ids': cust_map.get(u.id, []),
            'customer_names': [cust_names.get(cid, '') for cid in cust_map.get(u.id, [])],
            'notify_accounts': u.notify_accounts(),
            'vpn_account': u.vpn_account or '',
            'mfa_enabled': bool(u.mfa_enabled),
            # Compatibility alias for old cached clients; high-risk operations
            # reuse the account MFA and no longer have a separate binding.
            'mfa_op_enabled': bool(u.mfa_enabled),
            'must_change_password': bool(u.must_change_password),
            'created_at': u.created_at.strftime('%Y-%m-%d') if u.created_at else '',
        } for u in users],
        'departments': [{'id': d.id, 'name': d.name}
                        for d in Department.query.order_by(Department.sort_order).all()],
        'roles': roles,
        'role_names': role_names,
        'total': total, 'page': page, 'page_size': page_size,
    })


@vue_api_bp.route('/api/users', methods=['POST'])
@login_required
def api_user_create():
    if not current_user.is_admin:
        return fail('需要管理员权限', 403)
    from models import User
    data = request.get_json(silent=True) or {}
    username = (data.get('username') or '').strip()
    password = data.get('password') or ''
    if not username:
        return fail('用户名不能为空', 400)
    from utils.password_policy import password_policy_error
    error = password_policy_error(password)
    if error:
        return fail(error, 400)
    if User.query.filter_by(username=username).first():
        return fail(f'用户名「{username}」已存在', 400)
    u = User.create_with_password(
        username=username, password=password,
        realname=(data.get('realname') or '').strip(),
        role=data.get('role') or 'viewer',
        department_id=int(data['department_id']) if data.get('department_id') else None)
    if 'roles' in data:
        try:
            _set_user_roles(u, data['roles'])
        except ValueError as e:
            return fail(str(e), 400)
    elif not u.role_codes_list():
        u.set_role_codes([u.role or 'viewer'])
    u.phone = (data.get('phone') or '').strip()
    u.email = (data.get('email') or '').strip()
    u.is_active = bool(data.get('is_active', True))
    if data.get('certifications') is not None:
        u.set_cert_list(list(data['certifications']))
    if data.get('notify_accounts') is not None:
        u.set_notify_accounts(dict(data['notify_accounts']))
    u.vpn_account = (data.get('vpn_account') or '').strip()
    u.must_change_password = True
    if data.get('region_ids'):
        from models import Region
        u.regions = Region.query.filter(Region.id.in_(
            [int(x) for x in data['region_ids']])).all()
    if data.get('customer_ids') is not None:
        from models import Customer
        u.customers = Customer.query.filter(Customer.id.in_(
            [int(x) for x in data['customer_ids']])).all() if data['customer_ids'] else []
    db.session.add(u)
    db.session.commit()
    audit_log('user:create', 'user', u.id, f'创建用户 {username}')
    return ok({'id': u.id})


@vue_api_bp.route('/api/users/<int:user_id>', methods=['PUT'])
@login_required
def api_user_update(user_id):
    if not current_user.is_admin:
        return fail('需要管理员权限', 403)
    from models import User
    u = User.query.get_or_404(user_id)
    was_active = bool(u.is_active)
    old_username = u.username
    data = request.get_json(silent=True) or {}
    new_username = (data.get('username') or '').strip()
    if not new_username:
        return fail('用户名不能为空', 400)
    if new_username != u.username and User.query.filter_by(username=new_username).first():
        return fail(f'用户名「{new_username}」已被占用', 400)
    u.username = new_username
    u.realname = (data.get('realname') or '').strip()
    if data.get('roles') is not None:
        try:
            _set_user_roles(u, data['roles'])
        except ValueError as e:
            return fail(str(e), 400)
    elif data.get('role') and data.get('role') != u.role:
        codes = [data['role']] + [c for c in u.role_codes_list() if c != data['role']]
        u.set_role_codes(codes)
    u.department_id = int(data['department_id']) if data.get('department_id') else None
    u.is_active = bool(data.get('is_active', True))
    u.phone = (data.get('phone') or '').strip()
    u.email = (data.get('email') or '').strip()
    if data.get('certifications') is not None:
        u.set_cert_list(list(data['certifications']))
    if data.get('notify_accounts') is not None:
        u.set_notify_accounts(dict(data['notify_accounts']))
    if 'vpn_account' in data:
        u.vpn_account = (data.get('vpn_account') or '').strip()
    if 'region_ids' in data:
        from models import Region
        u.regions = Region.query.filter(Region.id.in_(
            [int(x) for x in data['region_ids']])).all() if data['region_ids'] else []
    if 'customer_ids' in data:
        from models import Customer
        u.customers = Customer.query.filter(Customer.id.in_(
            [int(x) for x in data['customer_ids']])).all() if data['customer_ids'] else []
    password = data.get('password') or ''
    if password:
        from utils.password_policy import password_policy_error
        error = password_policy_error(password)
        if error:
            return fail(error, 400)
        u.set_password(password)
        u.must_change_password = True
        u.auth_version = int(u.auth_version or 0) + 1
    if was_active and not u.is_active:
        u.auth_version = int(u.auth_version or 0) + 1
    if new_username != old_username:
        u.auth_version = int(u.auth_version or 0) + 1
    db.session.commit()
    audit_log('user:update', 'user', u.id, f'更新用户 {new_username}')
    return ok(None)


@vue_api_bp.route('/api/users/<int:user_id>/password', methods=['PUT'])
@login_required
@require_op_token()
def api_user_reset_password(user_id):
    """管理员强制重置任意账号密码（无需原密码）"""
    if not current_user.is_admin:
        return fail('需要管理员权限', 403)
    from models import User
    u = User.query.get_or_404(user_id)
    data = request.get_json(silent=True) or {}
    new_pwd = (data.get('new_password') or '').strip()
    from utils.password_policy import password_policy_error
    error = password_policy_error(new_pwd)
    if error:
        return fail(error, 400)
    u.set_password(new_pwd)
    u.must_change_password = True
    u.auth_version = int(u.auth_version or 0) + 1
    db.session.commit()
    audit_log('user:reset_password', 'user', u.id, f'管理员重置用户 {u.username} 的密码')
    return ok(None)


@vue_api_bp.route('/api/users/<int:user_id>', methods=['DELETE'])
@login_required
@require_op_token()
def api_user_delete(user_id):
    if not current_user.is_admin:
        return fail('需要管理员权限', 403)
    from models import User
    u = User.query.get_or_404(user_id)
    if u.id == current_user.id:
        return fail('不能删除当前登录账号', 400)
    audit_log('user:delete', 'user', u.id, f'删除用户 {u.username}')
    User.query.filter_by(id=user_id).delete()
    db.session.commit()
    return ok(None)


@vue_api_bp.route('/api/users/<int:user_id>/offboard', methods=['POST'])
@login_required
@require_permission('mfa:manage')
@require_op_token()
def api_user_offboard(user_id):
    """撤销访问权限；用户行和全部历史业务记录均保留。"""
    from models import User
    from services.base import ServiceError
    from services.offboard_service import offboard_user, run_offboard_hooks
    user = User.query.get_or_404(user_id)
    try:
        snapshot = offboard_user(user, current_user.id)
    except ServiceError as error:
        return fail(error.message, 400)
    errors = run_offboard_hooks(snapshot)
    if errors:
        current_app.logger.warning('用户 %s 离职钩子失败（访问权限已撤销）: %s',
                                   snapshot['username'], '; '.join(errors))
    audit_log('user:offboard', 'user', user.id,
              f'离职清理 {snapshot["username"]}；历史业务记录保留')
    return ok({'hook_warnings': errors})


# ==================== 部门 ====================
@vue_api_bp.route('/api/departments', methods=['GET'])
@login_required
def api_department_list():
    from models import Department, User
    departments = Department.query.order_by(Department.sort_order, Department.id).all()
    users = User.query.filter_by(is_active=True).order_by(User.realname).all()
    return ok({
        'departments': [{
            'id': d.id, 'name': d.name, 'parent_id': d.parent_id,
            'head_id': d.head_id, 'sort_order': d.sort_order,
        } for d in departments],
        'users': [{'id': u.id, 'name': u.realname or u.username} for u in users],
    })


@vue_api_bp.route('/api/departments', methods=['POST'])
@login_required
def api_department_create():
    if not current_user.is_admin:
        return fail('需要管理员权限', 403)
    from models import Department
    data = request.get_json(silent=True) or {}
    name = (data.get('name') or '').strip()
    if not name:
        return fail('部门名称不能为空', 400)
    if Department.query.filter_by(name=name).first():
        return fail('部门名称已存在', 400)
    parent_id = int(data['parent_id']) if data.get('parent_id') else None
    from sqlalchemy import func
    max_sort = db.session.query(func.max(Department.sort_order)).filter_by(
        parent_id=parent_id).scalar() or 0
    d = Department(name=name,
                   parent_id=parent_id,
                   head_id=int(data['head_id']) if data.get('head_id') else None,
                   sort_order=max_sort + 10)
    db.session.add(d)
    db.session.commit()
    audit_log('dept:create', 'department', d.id, f'创建部门 {name}')
    return ok({'id': d.id})


@vue_api_bp.route('/api/departments/<int:dept_id>', methods=['PUT'])
@login_required
def api_department_update(dept_id):
    if not current_user.is_admin:
        return fail('需要管理员权限', 403)
    from models import Department
    d = Department.query.get_or_404(dept_id)
    data = request.get_json(silent=True) or {}
    name = (data.get('name') or '').strip()
    if name:
        d.name = name
    if data.get('parent_id'):
        d.parent_id = int(data['parent_id'])
    if 'head_id' in data:
        d.head_id = int(data['head_id']) if data.get('head_id') else None
    if data.get('sort_order') is not None:
        d.sort_order = int(data['sort_order'])
    db.session.commit()
    audit_log('dept:update', 'department', dept_id, f'更新部门 {d.name}')
    return ok(None)


@vue_api_bp.route('/api/departments/reorder', methods=['PUT'])
@login_required
def api_department_reorder():
    if not current_user.is_admin:
        return fail('需要管理员权限', 403)
    from models import Department
    from utils.reorder import reorder_siblings
    data = request.get_json(silent=True) or {}
    parent_id = int(data['parent_id']) if data.get('parent_id') else None
    try:
        old_ids, new_ids = reorder_siblings(Department, data.get('ids'), parent_id)
    except ValueError as exc:
        return fail(str(exc), 400)
    db.session.commit()
    audit_log('dept:reorder', 'department', parent_id,
              f'父节点={parent_id}; 旧顺序={old_ids}; 新顺序={new_ids}')
    return ok(None)


@vue_api_bp.route('/api/departments/<int:dept_id>', methods=['DELETE'])
@login_required
def api_department_delete(dept_id):
    if not current_user.is_admin:
        return fail('需要管理员权限', 403)
    from models import Department, User
    d = Department.query.get_or_404(dept_id)
    if User.query.filter_by(department_id=dept_id).count() > 0:
        return fail(f'部门「{d.name}」下仍有成员，无法删除', 400)
    if Department.query.filter_by(parent_id=dept_id).count() > 0:
        return fail(f'部门「{d.name}」下有子部门，无法删除', 400)
    db.session.delete(d)
    db.session.commit()
    audit_log('dept:delete', 'department', dept_id, f'删除部门 {d.name}')
    return ok(None)


# ==================== 界面版本切换 ====================
@vue_api_bp.route('/api/system/ui-version', methods=['GET'])
@login_required
def api_ui_version_get():
    from utils.ui_version import get_ui_version, _VUE_URL_MAP
    return ok({'version': get_ui_version(), 'vue_migrated_count': len(_VUE_URL_MAP)})


@vue_api_bp.route('/api/system/ui-version', methods=['PUT'])
@login_required
def api_ui_version_set():
    if not current_user.is_admin:
        return fail('需要管理员权限', 403)
    from utils.ui_version import set_ui_version
    data = request.get_json(silent=True) or {}
    version = data.get('version')
    if version not in ('vue', 'ssr'):
        return fail('非法的界面版本', 400)
    if version == 'ssr':
        return fail('SSR 已移除，系统仅支持 Vue 界面', 410)
    set_ui_version(version)
    audit_log('system:ui_version', 'system', None, f'切换默认界面为 {version}')
    return ok({'version': 'vue'})


# ==================== 系统概览 ====================
@vue_api_bp.route('/api/system/overview', methods=['GET'])
@login_required
def api_system_overview():
    """系统概览：业务统计 + 最近用户 + 版本 + 部署信息（与 SSR 系统概览同模块结构）"""
    from models import (User, Customer, Device, Ticket, Inspection,
                        Topology, Department)
    from utils.system_info import collect_deployment_info
    stats = {
        'user_active': User.query.filter_by(is_active=True).count(),
        'user_total': User.query.count(),
        'department': Department.query.count(),
        'customer': Customer.query.count(),
        'device': Device.query.count(),
        'topology': Topology.query.count(),
        'inspection': Inspection.query.count(),
        'ticket': Ticket.query.count(),
    }
    recent_users = [
        {'name': u.realname or u.username, 'username': u.username, 'role': u.role or 'viewer'}
        for u in User.query.order_by(User.id.desc()).limit(5).all()
    ]
    try:
        with open(current_app.root_path + '/VERSION', encoding='utf-8') as f:
            version = f.read().strip()
    except Exception:
        version = 'unknown'
    from utils.backup_config import get_backup_status
    backup_status = get_backup_status()
    backup_status.pop('last_error', None)
    return ok({'stats': stats, 'recent_users': recent_users, 'version': version,
               'deploy': collect_deployment_info(), 'backup': backup_status})


@vue_api_bp.route('/api/system/repair-device-counts', methods=['POST'])
@login_required
@require_permission('system:repair')
def api_repair_device_counts():
    """全客户重算 device_count/等级（修复冗余快照与 devices 表不一致，如幽灵设备残留）。

    口径与删除校验一致（devices 表实际行数）。返回修复明细，写审计日志。
    """
    from models import Customer as _Cust, Device as _Dev
    from services.device_service import sync_customer_device_count
    rows = []
    for c in _Cust.query.order_by(_Cust.id).all():
        real = _Dev.query.filter_by(customer_id=c.id).count()
        if c.device_count != real:
            rows.append({'customer_id': c.id, 'name': c.name,
                         'before': c.device_count or 0, 'after': real})
    for r in rows:
        try:
            sync_customer_device_count(r['customer_id'])
        except Exception:
            db.session.rollback()
    if rows:
        audit_log('system:repair_device_counts', 'system', None,
                  f'修复 {len(rows)} 个客户设备数: ' +
                  '; '.join(f"{r['name']}({r['before']}→{r['after']})" for r in rows[:20]))
    return ok({'fixed': len(rows), 'details': rows[:50],
               'total_customers': _Cust.query.count()})

# ==================== 侧栏自定义 ====================
@vue_api_bp.route('/api/system/sidebar', methods=['GET'])
@login_required
def api_sidebar_custom_get():
    """全部分组（含禁用）+ 当前启停/顺序（按用户偏好顺序）"""
    from utils.sidebar_config import get_user_sidebar_groups
    current = get_user_sidebar_groups(current_user)
    return ok([
        {'key': g['key'], 'title': g['title'], 'enabled': bool(g.get('enabled', True))}
        for g in current
    ])


@vue_api_bp.route('/api/system/sidebar', methods=['PUT'])
@login_required
def api_sidebar_custom_save():
    from utils.sidebar_config import save_user_sidebar
    payload = request.get_json(silent=True) or {}
    groups_data = payload.get('groups', [])
    if not isinstance(groups_data, list) or not all(
            isinstance(g, dict) and g.get('key') for g in groups_data):
        return fail('参数错误', 400)
    save_user_sidebar(current_user, groups_data)
    return ok(None)


@vue_api_bp.route('/api/system/sidebar/reset', methods=['POST'])
@login_required
def api_sidebar_custom_reset():
    from models import UserDashboardPreference
    pref = UserDashboardPreference.query.filter_by(user_id=current_user.id).first()
    if pref:
        pref.sidebar_json = None
        db.session.commit()
    return ok(None)

# ==================== AI 对接 ====================
def _ai_payload(c):
    return {
        'id': c.id,
        'provider': c.provider or 'OpenAI',
        'api_endpoint': c.api_endpoint or '',
        'has_api_key': bool(c.api_key_encrypted),
        'model_name': c.model_name or '',
        'max_tokens': c.max_tokens or 2048,
        'temperature': c.temperature if c.temperature is not None else 0.7,
        'inspection_prompt_template': c.inspection_prompt_template or '',
        'fault_prompt_template': c.fault_prompt_template or '',
        'is_enabled': bool(c.is_enabled),
    }


@vue_api_bp.route('/api/ai-config', methods=['GET'])
@login_required
@require_permission('ai:view')
def api_ai_config_list():
    from models import AIConfig
    configs = AIConfig.query.order_by(AIConfig.id.desc()).all()
    return ok([_ai_payload(c) for c in configs])


@vue_api_bp.route('/api/ai-config', methods=['POST'])
@login_required
@require_permission('ai:edit')
@require_op_token(when=lambda: bool((request.get_json(silent=True) or {}).get('api_key')) or
                  bool((request.get_json(silent=True) or {}).get('credential_envelope')))
def api_ai_config_add():
    from models import AIConfig
    from utils.crypto import encrypt_password
    data = request.get_json(silent=True) or {}
    from services.credential_envelope_service import apply_credential_field
    try:
        data, _ = apply_credential_field(
            data, 'ai.credential.create', field='api_key')
    except Exception as exc:
        return fail(str(exc) or 'AI 凭据处理失败', 400)
    cfg = AIConfig(
        provider=(data.get('provider') or 'OpenAI').strip() or 'OpenAI',
        api_endpoint=(data.get('api_endpoint') or '').strip(),
        model_name=(data.get('model_name') or '').strip(),
        max_tokens=int(data.get('max_tokens') or 2048),
        temperature=float(data.get('temperature') if data.get('temperature') is not None else 0.7),
        inspection_prompt_template=(data.get('inspection_prompt_template') or '').strip(),
        fault_prompt_template=(data.get('fault_prompt_template') or '').strip(),
        is_enabled=bool(data.get('is_enabled')),
    )
    key = (data.get('api_key') or '').strip()
    if key:
        cfg.api_key_encrypted = encrypt_password(key)
    db.session.add(cfg)
    db.session.commit()
    current_app.logger.info('AI 配置新增: id=%s', cfg.id)
    audit_log('ai:create', 'ai_config', cfg.id,
              f'新增 AI 配置 {cfg.provider}/{cfg.model_name or "未指定模型"}')
    return ok({'id': cfg.id})


@vue_api_bp.route('/api/ai-config/<int:cid>', methods=['PUT'])
@login_required
@require_permission('ai:edit')
@require_op_token(when=lambda: bool((request.get_json(silent=True) or {}).get('api_key')) or
                  bool((request.get_json(silent=True) or {}).get('credential_envelope')))
def api_ai_config_update(cid):
    from models import AIConfig
    from utils.crypto import encrypt_password
    cfg = AIConfig.query.get_or_404(cid)
    data = request.get_json(silent=True) or {}
    from services.credential_envelope_service import apply_credential_field
    try:
        data, _ = apply_credential_field(
            data, 'ai.credential.update', target_id=cid, field='api_key')
    except Exception as exc:
        return fail(str(exc) or 'AI 凭据处理失败', 400)
    if data.get('provider') is not None:
        cfg.provider = (data['provider'] or 'OpenAI').strip() or 'OpenAI'
    if data.get('api_endpoint') is not None:
        cfg.api_endpoint = (data['api_endpoint'] or '').strip()
    if data.get('model_name') is not None:
        cfg.model_name = (data['model_name'] or '').strip()
    if data.get('max_tokens') is not None:
        cfg.max_tokens = int(data['max_tokens'] or 2048)
    if data.get('temperature') is not None:
        cfg.temperature = float(data['temperature'])
    if data.get('inspection_prompt_template') is not None:
        cfg.inspection_prompt_template = (data['inspection_prompt_template'] or '').strip()
    if data.get('fault_prompt_template') is not None:
        cfg.fault_prompt_template = (data['fault_prompt_template'] or '').strip()
    if data.get('is_enabled') is not None:
        cfg.is_enabled = bool(data['is_enabled'])
    key = (data.get('api_key') or '').strip()
    if key:
        cfg.api_key_encrypted = encrypt_password(key)
    db.session.commit()
    audit_log('ai:update', 'ai_config', cfg.id,
              f'更新 AI 配置 {cfg.provider}/{cfg.model_name or "未指定模型"}')
    return ok(None)


@vue_api_bp.route('/api/ai-config/<int:cid>', methods=['DELETE'])
@login_required
@require_permission('ai:edit')
def api_ai_config_delete(cid):
    from models import AIConfig
    cfg = AIConfig.query.get_or_404(cid)
    label = f'{cfg.provider}/{cfg.model_name or "未指定模型"}'
    db.session.delete(cfg)
    db.session.commit()
    current_app.logger.info('AI 配置删除: id=%s', cid)
    audit_log('ai:delete', 'ai_config', cid, f'删除 AI 配置 {label}')
    return ok(None)


@vue_api_bp.route('/api/ai-config/<int:cid>/test', methods=['POST'])
@login_required
@require_permission('ai:edit')
def api_ai_config_test(cid):
    from models import AIConfig
    from utils.ai_client import AIClient
    cfg = AIConfig.query.get_or_404(cid)
    ok_flag, msg = AIClient(cfg).test_connection()
    audit_log('ai:test', 'ai_config', cfg.id,
              f'测试 AI 配置 {cfg.provider}/{cfg.model_name or "未指定模型"}：'
              f'{"成功" if ok_flag else "失败"}')
    return ok({'success': ok_flag, 'message': msg})

# ==================== 数据备份 ====================
@vue_api_bp.route('/api/system/backup/stats', methods=['GET'])
@login_required
@admin_required
def api_backup_stats():
    from models import (User, Customer, Device, Ticket, Inspection, Fault,
                        KnowledgeBase, SparePart, Topology)
    import os
    stats = {
        'user': User.query.count(), 'customer': Customer.query.count(),
        'device': Device.query.count(), 'ticket': Ticket.query.count(),
        'inspection': Inspection.query.count(), 'fault': Fault.query.count(),
        'kb': KnowledgeBase.query.count(), 'spare': SparePart.query.count(),
        'topology': Topology.query.count(),
    }
    root = os.path.abspath(current_app.root_path)
    file_size = 0
    for disk_rel in ('reports', 'uploads', os.path.join('static', 'uploads')):
        d = os.path.join(root, disk_rel)
        if os.path.isdir(d):
            for dp, _ds, fs in os.walk(d):
                for fn in fs:
                    try:
                        file_size += os.path.getsize(os.path.join(dp, fn))
                    except OSError:
                        pass
    from utils.backup_config import get_backup_status
    return ok({'stats': stats, 'file_size_mb': round(file_size / 1024 / 1024, 1),
               'backup': get_backup_status()})


@vue_api_bp.route('/api/system/backup/export', methods=['POST'])
@login_required
@admin_required
@require_op_token(when=lambda: bool((request.get_json(silent=True) or {}).get('password')) or
                  bool((request.get_json(silent=True) or {}).get('credential_envelope')))
def api_backup_export():
    """导出备份包：服务端落盘 reports/exports/{token}.zip，返回 token 供一次性下载。

    避免大包 base64 全量回传浏览器（大数据量时内存/连接瓶颈）。
    下载走 /api/system/backup/export-download/<token>（一次性，24h 有效，下载后自动清理）。
    """
    from datetime import datetime
    from utils.data_io import build_export_zip
    from blueprints.vue_export import save_export_file
    data = request.get_json(silent=True) or {}
    from services.credential_envelope_service import apply_credential_field
    try:
        data, _ = apply_credential_field(
            data, 'backup.password.export', field='password')
    except Exception as exc:
        return fail(str(exc) or '备份口令处理失败', 400)
    config_only = bool(data.get('config_only'))
    password = (data.get('password') or '').strip() or None
    tmp_path, size, manifest = build_export_zip(config_only=config_only, password=password)
    ts = datetime.utcnow().strftime('%Y%m%d_%H%M%S')
    suffix = '_config' if config_only else ''
    enc_mark = '_encrypted' if password else ''
    download_name = f'itsm_backup_{ts}{suffix}{enc_mark}.zip'
    current_app.logger.info('用户 [%s] 导出备份包 %s（%s 字节）', current_user.username,
                            download_name, size)
    audit_log('backup:export', 'backup', None, f'导出备份包 {download_name}')
    # 服务端落盘 + ExportFile 登记（token 一次性下载）。
    # 注意：build_export_zip(password=...) 已用 Fernet 整包加密（magic 头），
    # 此处不传 password 避免叠加 pyzipper 层（双密码）；导入时用户用同一密码解密。
    token = save_export_file(tmp_path, download_name, password=None,
                             user_id=current_user.id)
    return ok({'token': token, 'filename': download_name, 'size': size})


@vue_api_bp.route('/api/system/backup/export-download/<token>', methods=['GET'])
@login_required
@admin_required
def api_backup_export_download(token):
    """一次性下载备份包（创建人/admin；响应头 X-Export-Password 下发加密包密码；审计）"""
    from blueprints.vue_export import serve_export_file
    resp = serve_export_file(token, current_user.id, current_user.is_admin)
    if resp is None:
        return fail('导出文件不存在、已下载或已失效（一次性下载，24h 内有效）', 404)
    audit_log('backup:export_download', 'backup', None, '下载备份包')
    return resp


@vue_api_bp.route('/api/system/backup/import', methods=['POST'])
@login_required
@admin_required
@require_op_token(when=lambda: bool(request.form.get('password')) or
                  bool(request.form.get('credential_envelope')))
def api_backup_import():
    import tempfile
    import os
    import shutil
    from datetime import datetime as _dt
    confirm = (request.form.get('confirm') or '').strip()
    if confirm != '我确认覆盖':
        return fail('请输入"我确认覆盖"以二次确认')
    f = request.files.get('backup_file')
    if not f or not f.filename or not f.filename.lower().endswith('.zip'):
        return fail('请选择 .zip 备份包')
    restore_key = request.form.get('restore_secret_key') == '1'
    raw_password = (request.form.get('password') or '').strip()
    envelope_text = request.form.get('credential_envelope') or ''
    if envelope_text:
        if raw_password:
            return fail('敏感字段不得同时以明文和信封提交', 400)
        try:
            import json
            from services.credential_envelope_service import consume_request_envelope
            envelope = json.loads(envelope_text)
            consumed = consume_request_envelope(
                'backup.password.import', envelope,
                operation_token=request.headers.get('X-Operation-Token', ''))
            import_password = consumed.payload.get('password')
            if not isinstance(import_password, str):
                return fail('安全信封无效或已失效，请重新操作', 400)
            import_password = import_password.strip() or None
        except Exception as exc:
            return fail(str(exc) or '备份口令处理失败', 400)
    else:
        from services.credential_envelope_service import (
            note_raw_credential_compat, purpose_required)
        if raw_password and purpose_required('backup.password.import'):
            return fail('敏感字段必须使用凭据传输信封', 400)
        if raw_password:
            note_raw_credential_compat('backup.password.import')
        import_password = raw_password or None
    tmp_fd, tmp_path = tempfile.mkstemp(suffix='.zip', prefix='itsm_import_')
    os.close(tmp_fd)

    # 导入前自动备份当前数据；兜底失败时拒绝继续覆盖恢复。
    pre_import_name = ''
    try:
        from utils.data_io import build_export_zip
        backup_dir = current_app.config.get('BACKUP_DIR') or os.path.join(current_app.root_path, 'backups')
        os.makedirs(backup_dir, exist_ok=True)
        ts = _dt.utcnow().strftime('%Y%m%d_%H%M%S')
        pre_import_name = f'pre_import_{ts}.zip'
        tmp_backup, _size, _manifest = build_export_zip(config_only=False)
        shutil.move(tmp_backup, os.path.join(backup_dir, pre_import_name))
        audit_log('backup:pre_import', 'backup', None,
                  f'导入前自动备份当前数据到 backups/{pre_import_name}')
        current_app.logger.info('用户 [%s] 导入前自动备份: %s', current_user.username, pre_import_name)
    except Exception as e:
        pre_import_name = ''
        current_app.logger.exception('导入前自动备份失败，已停止导入')
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        return fail(f'导入前自动备份失败，已停止导入：{e}', 500)

    try:
        save_uploaded_file(f, tmp_path)
        result = None
        try:
            from utils.data_io import perform_import, finalize_import_restore
            result = perform_import(tmp_path, restore_secret_key=restore_key,
                                    password=import_password)
            from utils.permission import bump_role_cache_version
            bump_role_cache_version()
            db.session.commit()
            finalize_import_restore(result)
        except Exception as e:
            db.session.rollback()
            if result is not None:
                from utils.data_io import discard_import_restore
                discard_import_restore(result)
            current_app.logger.exception('导入备份失败')
            if pre_import_name:
                return fail(f'导入失败：{e}（已自动备份当前数据到 backups/{pre_import_name}，可据此恢复）')
            return fail(f'导入失败：{e}')
        try:
            from utils.permission import invalidate_role
            from models import Role
            for r in Role.query.all():
                invalidate_role(r.code)
        except Exception:
            pass
        msg = (f'导入成功：恢复 {result["restored_rows"]} 行数据、'
               f'{result["restored_files"]} 个文件')
        if result['secret_key_restored']:
            msg += '，已还原加密密钥'
        else:
            msg += '（未还原加密密钥）'
        if result['warnings']:
            msg += '。警告：' + '；'.join(result['warnings'][:3])
        if pre_import_name:
            msg += f'。导入前已自动备份当前数据到 backups/{pre_import_name}'
        current_app.logger.info('用户 [%s] 导入备份：%s', current_user.username, msg)
        audit_log('backup:import', 'backup', None, '导入备份包（覆盖恢复）')
        return ok({'message': msg, 'pre_import_file': pre_import_name or None})
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass


@vue_api_bp.route('/api/system/backup/config', methods=['GET'])
@login_required
@admin_required
def api_backup_config_get():
    """读自动备份配置（启用开关/时间/保留份数）"""
    from utils.backup_config import get_backup_config
    return ok(get_backup_config())


@vue_api_bp.route('/api/system/backup/config', methods=['POST'])
@login_required
@admin_required
def api_backup_config_save():
    """保存自动备份配置；变更时间后重排调度器备份任务"""
    from utils.backup_config import save_backup_config
    data = request.get_json(silent=True) or {}
    ok_flag, errors = save_backup_config(data)
    if not ok_flag:
        return fail('；'.join(errors), 400)
    try:
        from utils.scheduler import reschedule_backup
        reschedule_backup()
    except Exception:
        current_app.logger.warning('备份任务重排失败')
    audit_log('backup:config', 'backup', None, '更新自动备份配置')
    safe_config = {key: data.get(key) for key in ('backup_enabled', 'backup_time', 'backup_keep')
                   if key in data}
    current_app.logger.info('用户 [%s] 更新自动备份配置: %s', current_user.username, safe_config)
    return ok(None)

# ==================== 权限管理 ====================
def _role_permission_map(role):
    from utils.permission import PERMISSION_MAP
    if role.code == 'admin':
        return set(PERMISSION_MAP.keys())
    return {rp.permission_code for rp in role.role_perms}


@vue_api_bp.route('/api/roles', methods=['GET'])
@login_required
@require_permission('permission:view')
def api_roles_list():
    from models import Role, User
    from utils.permission import PERMISSION_MAP
    # 含停用角色：停用后可再编辑启用；矩阵/下拉用 active_only 过滤
    roles = Role.query.order_by(Role.sort_order, Role.id).all()
    user_counts = dict(db.session.execute(
        db.select(User.role, db.func.count()).group_by(User.role)).all())
    return ok({
        'perm_map': [{'code': k, 'label': v} for k, v in PERMISSION_MAP.items()],
        'roles': [
            {
                'id': r.id, 'code': r.code, 'name': r.name, 'description': r.description or '',
                'is_system': bool(r.is_system), 'is_active': bool(r.is_active),
                'sort_order': r.sort_order or 0,
                'user_count': int(user_counts.get(r.code, 0)),
                'permissions': sorted(_role_permission_map(r)),
            }
            for r in roles
        ],
    })


@vue_api_bp.route('/api/roles', methods=['POST'])
@login_required
@require_permission('permission:edit')
def api_roles_add():
    from models import Role
    data = request.get_json(silent=True) or {}
    code = (data.get('code') or '').strip().lower()
    name = (data.get('name') or '').strip()
    if not code or not name:
        return fail('角色代码和名称不能为空')
    if not code.replace('_', '').isalnum():
        return fail('角色代码仅允许字母/数字/下划线')
    if Role.query.filter_by(code=code).first():
        return fail(f'角色代码 {code} 已存在')
    max_sort = db.session.query(db.func.max(Role.sort_order)).scalar() or 0
    role = Role(code=code, name=name, description=(data.get('description') or '').strip(),
                is_system=False, is_active=bool(data.get('is_active', True)),
                sort_order=max_sort + 10)
    db.session.add(role)
    from utils.permission import bump_role_cache_version
    bump_role_cache_version()
    db.session.commit()
    audit_log('role:create', 'role', role.id, f'创建角色 {role.code}/{role.name}')
    return ok({'id': role.id})


@vue_api_bp.route('/api/roles/<int:rid>', methods=['PUT'])
@login_required
@require_permission('permission:edit')
def api_roles_update(rid):
    from models import Role
    from utils.permission import bump_role_cache_version, invalidate_role
    role = Role.query.get_or_404(rid)
    data = request.get_json(silent=True) or {}
    name = (data.get('name') or '').strip()
    if not name:
        return fail('角色名称不能为空')
    role.name = name
    role.description = (data.get('description') or '').strip()
    if 'sort_order' in data:
        role.sort_order = int(data.get('sort_order') or 0)
    role.is_active = bool(data.get('is_active', role.is_active))
    bump_role_cache_version()
    db.session.commit()
    invalidate_role(role.code)
    audit_log('role:update', 'role', role.id, f'更新角色 {role.code}/{role.name}')
    return ok(None)


@vue_api_bp.route('/api/roles/reorder', methods=['PUT'])
@login_required
@require_permission('permission:edit')
def api_roles_reorder():
    from models import Role
    from utils.reorder import reorder_all
    data = request.get_json(silent=True) or {}
    try:
        old_ids, new_ids = reorder_all(Role, data.get('ids'))
    except ValueError as exc:
        return fail(str(exc), 400)
    from utils.permission import bump_role_cache_version
    bump_role_cache_version()
    db.session.commit()
    audit_log('role:reorder', 'role', None, f'旧顺序={old_ids}; 新顺序={new_ids}')
    return ok(None)


@vue_api_bp.route('/api/roles/<int:rid>', methods=['DELETE'])
@login_required
@require_permission('permission:edit')
@admin_required
def api_roles_delete(rid):
    from models import Role, RolePermission, User
    from utils.permission import bump_role_cache_version, invalidate_role
    role = Role.query.get_or_404(rid)
    if role.is_system:
        return fail(f'角色 {role.name} 是系统内置角色，不可删除', 400)
    bound = User.query.filter(
        (User.role == role.code) | (User.role_codes.like(f'%"{role.code}"%')),
        User.is_active == True).count()
    if bound > 0:
        return fail(f'角色 {role.name} 还有 {bound} 个活跃用户，无法删除', 400)
    role_id, role_label = role.id, f'{role.code}/{role.name}'
    RolePermission.query.filter_by(role_id=role.id).delete()
    db.session.delete(role)
    bump_role_cache_version()
    db.session.commit()
    invalidate_role(role.code)
    audit_log('role:delete', 'role', role_id, f'删除角色 {role_label}')
    return ok(None)


@vue_api_bp.route('/api/roles/<int:rid>/permissions', methods=['PUT'])
@login_required
@require_permission('permission:edit')
def api_roles_permissions_save(rid):
    from models import Role, RolePermission
    from utils.permission import PERMISSION_MAP, bump_role_cache_version, invalidate_role
    role = Role.query.get_or_404(rid)
    if role.code == 'admin':
        return fail('admin 角色拥有系统全部权限，无需配置', 400)
    data = request.get_json(silent=True) or {}
    codes = data.get('codes')
    if not isinstance(codes, list):
        return fail('权限代码必须为数组', 400)
    target = {str(code) for code in codes}
    unknown = sorted(target - set(PERMISSION_MAP))
    if unknown:
        return fail(f'未知权限代码：{", ".join(unknown)}', 400)
    existing = {rp.permission_code for rp in role.role_perms}
    for code in target - existing:
        db.session.add(RolePermission(role_id=role.id, permission_code=code))
    for code in existing - target:
        rp = RolePermission.query.filter_by(role_id=role.id, permission_code=code).first()
        if rp:
            db.session.delete(rp)
    bump_role_cache_version()
    db.session.commit()
    invalidate_role(role.code)
    audit_log('role:permissions', 'role', role.id,
              f'更新角色 {role.code} 权限矩阵：{len(existing)} → {len(target)} 项')
    return ok(None)


@vue_api_bp.route('/api/roles/permissions', methods=['PUT'])
@login_required
@require_permission('permission:edit')
def api_roles_permissions_batch_save():
    """一次事务保存权限矩阵；先完整校验，再统一写入和刷新多 worker 缓存。"""
    from models import Role, RolePermission
    from utils.permission import PERMISSION_MAP, bump_role_cache_version, invalidate_role
    payload = (request.get_json(silent=True) or {}).get('roles')
    if not isinstance(payload, list) or not payload:
        return fail('角色权限矩阵不能为空', 400)
    normalized = []
    seen = set()
    valid_codes = set(PERMISSION_MAP)
    for item in payload:
        if not isinstance(item, dict):
            return fail('角色权限数据格式不正确', 400)
        try:
            role_id = int(item.get('id'))
        except (TypeError, ValueError):
            return fail('角色 ID 格式不正确', 400)
        if role_id in seen:
            return fail(f'角色 ID {role_id} 重复', 400)
        seen.add(role_id)
        codes = item.get('codes')
        if not isinstance(codes, list):
            return fail(f'角色 ID {role_id} 的权限代码必须为数组', 400)
        target = {str(code) for code in codes}
        unknown = sorted(target - valid_codes)
        if unknown:
            return fail(f'未知权限代码：{", ".join(unknown)}', 400)
        role = db.session.get(Role, role_id)
        if role is None:
            return fail(f'角色 ID {role_id} 不存在', 400)
        if role.code == 'admin':
            return fail('admin 角色拥有系统全部权限，无需配置', 400)
        normalized.append((role, target))

    changed = []
    for role, target in normalized:
        existing = {rp.permission_code for rp in role.role_perms}
        if existing == target:
            continue
        for code in target - existing:
            db.session.add(RolePermission(role_id=role.id, permission_code=code))
        for row in list(role.role_perms):
            if row.permission_code not in target:
                db.session.delete(row)
        changed.append((role, len(existing), len(target)))
    if changed:
        bump_role_cache_version()
    db.session.commit()
    for role, _before, _after in changed:
        invalidate_role(role.code)
    audit_log('role:permissions', 'role', None,
              '批量更新权限矩阵：' + ('；'.join(
                  f'{role.code} {_before}→{_after} 项'
                  for role, _before, _after in changed) or '无变化'))
    return ok({'count': len(changed)})


@vue_api_bp.route('/api/users/<int:uid>/permissions', methods=['GET'])
@login_required
@require_permission('permission:view')
def api_user_permissions_get(uid):
    from models import User
    from utils.permission import PERMISSION_MAP
    user = User.query.get_or_404(uid)
    overrides = {}
    for up in user.extra_permissions:
        overrides[up.permission_code] = {
            'grant_type': up.grant_type,
            'expire_at': up.expire_at.strftime('%Y-%m-%d') if up.expire_at else '',
            'remark': up.remark or '',
        }
    return ok({
        'user': {'id': user.id, 'username': user.username, 'realname': user.realname or user.username},
        'perm_map': [{'code': k, 'label': v} for k, v in PERMISSION_MAP.items()],
        'overrides': overrides,
    })


@vue_api_bp.route('/api/users/<int:uid>/permissions', methods=['PUT'])
@login_required
@require_permission('permission:edit')
@admin_required
def api_user_permissions_save(uid):
    from models import User, UserPermission
    from datetime import datetime
    user = User.query.get_or_404(uid)
    data = request.get_json(silent=True) or {}
    overrides = data.get('overrides') or {}
    UserPermission.query.filter_by(user_id=user.id).delete()
    db.session.flush()
    for code, item in overrides.items():
        state = (item.get('grant_type') or '').strip()
        if state not in ('grant', 'deny'):
            continue
        expire_at = None
        expire_raw = (item.get('expire_at') or '').strip()
        if expire_raw:
            try:
                expire_at = datetime.strptime(expire_raw, '%Y-%m-%d')
            except ValueError:
                return fail(f'权限 {code} 的过期日期格式错误（应为 YYYY-MM-DD）', 400)
        db.session.add(UserPermission(
            user_id=user.id, permission_code=code, grant_type=state,
            granted_by_user_id=current_user.id, granted_at=datetime.utcnow(),
            expire_at=expire_at, remark=(item.get('remark') or '').strip(),
        ))
    db.session.commit()
    audit_log('user:permissions', 'user', user.id,
              f'更新用户 {user.username} 权限覆盖：{len(overrides)} 项')
    return ok(None)


# ==================== 访问控制（内网/VPN 可信网段） ====================
@vue_api_bp.route('/api/system/access-control', methods=['GET'])
@login_required
@require_permission('system:access_control')
def api_access_control_get():
    """读取可信网段配置（每行一个 CIDR；空 = 全部视为内网）"""
    from models import SystemSetting
    from utils.access_control import TRUSTED_NETWORKS_KEY
    row = SystemSetting.query.get(TRUSTED_NETWORKS_KEY)
    networks = [ln.strip() for ln in (row.value or '').splitlines() if ln.strip()] \
        if row and row.value else []
    return ok({'trusted_networks': networks, 'enabled': bool(networks)})


@vue_api_bp.route('/api/system/access-control', methods=['PUT'])
@login_required
@require_permission('system:access_control')
def api_access_control_save():
    """保存可信网段（校验 CIDR 格式；保存后即时生效无需重启）"""
    from models import SystemSetting
    from utils.access_control import TRUSTED_NETWORKS_KEY
    import ipaddress
    data = request.get_json(silent=True) or {}
    lines = [(str(x) or '').strip() for x in (data.get('trusted_networks') or [])]
    lines = [ln for ln in lines if ln]
    # 校验：每行必须可解析为 IP 或 CIDR
    bad = []
    for ln in lines:
        try:
            if '/' in ln:
                ipaddress.ip_network(ln, strict=False)
            else:
                ipaddress.ip_address(ln)
        except ValueError:
            bad.append(ln)
    if bad:
        return fail(f'网段格式错误：{", ".join(bad)}（应为 IP 或 CIDR，如 192.168.0.0/16）', 400)
    row = SystemSetting.query.get(TRUSTED_NETWORKS_KEY)
    if not row:
        row = SystemSetting(key=TRUSTED_NETWORKS_KEY)
        db.session.add(row)
    row.value = '\n'.join(lines)
    db.session.commit()
    audit_log('system:access_control', 'system_setting', None,
              f'保存可信网段配置：{len(lines)} 条')
    return ok({'trusted_networks': lines, 'enabled': bool(lines)})


# ==================== 多渠道通知（渠道配置 / 通知规则，内网管理项） ====================
_CHANNEL_SECRET_STORAGE = {
    'secret': 'secret_encrypted',
    'app_secret': 'app_secret_encrypted',
    'webhook_url': 'webhook_url_encrypted',
}
_CHANNEL_SECRET_FIELDS = frozenset(_CHANNEL_SECRET_STORAGE)
_CHANNEL_ENCRYPTED_FIELDS = frozenset(_CHANNEL_SECRET_STORAGE.values())


def _channel_payload(c):
    """渠道序列化：敏感项仅输出 has_secret 标记，不回传密文"""
    cfg = __import__('utils.json_fields', fromlist=['parse_json']).parse_json(
        c.config_json or '', default={}, field_name='channel_config')
    if not isinstance(cfg, dict):
        cfg = {}
    expected_secret = ('webhook_url_encrypted' if c.channel_type == 'wecom'
                       else 'app_secret_encrypted')
    has_secret = bool(cfg.get(expected_secret))
    public = {k: v for k, v in cfg.items()
              if k not in _CHANNEL_SECRET_FIELDS | _CHANNEL_ENCRYPTED_FIELDS}
    return {
        'id': c.id, 'channel_type': c.channel_type, 'name': c.name or c.channel_type,
        'is_enabled': bool(c.is_enabled), 'sort_order': c.sort_order or 0,
        'config': public, 'has_secret': bool(has_secret),
    }


@vue_api_bp.route('/api/notify/channels', methods=['GET'])
@login_required
@require_permission('notify:view')
def api_notify_channels_list():
    from models import NotifyChannelConfig
    rows = NotifyChannelConfig.query.order_by(NotifyChannelConfig.sort_order,
                                              NotifyChannelConfig.id).all()
    return ok({'channels': [_channel_payload(c) for c in rows]})


@vue_api_bp.route('/api/notify/channels/<channel_type>', methods=['PUT'])
@login_required
@require_permission('notify:edit')
@require_op_token(when=lambda: bool((request.get_json(silent=True) or {}).get('credential_envelope')) or
                  any(bool(((request.get_json(silent=True) or {}).get('config') or {}).get(key))
                      for key in _CHANNEL_SECRET_FIELDS))
def api_notify_channel_save(channel_type):
    """保存渠道配置（敏感项留空=不修改，保持已存密文）。"""
    from models import NotifyChannelConfig
    from utils.json_fields import parse_json, dumps_json
    data = request.get_json(silent=True) or {}
    incoming = dict(data.get('config') or {})
    if _CHANNEL_ENCRYPTED_FIELDS & incoming.keys():
        return fail('通知凭据密文字段不得由客户端直接提交', 400)
    credential_envelope = data.pop('credential_envelope', None)
    allowed_secrets = ({'webhook_url'} if channel_type == 'wecom'
                       else {'app_secret'} if channel_type in {'dingtalk', 'feishu'}
                       else set())
    submitted_secrets = {key for key in _CHANNEL_SECRET_FIELDS if incoming.get(key)}
    if submitted_secrets - allowed_secrets:
        return fail('该通知渠道的敏感配置字段不正确', 400)
    raw_secret = next(iter(submitted_secrets), None)
    from services.credential_envelope_service import (
        consume_request_envelope, note_raw_credential_compat, purpose_required)
    if credential_envelope:
        if raw_secret:
            return fail('敏感字段不得同时以明文和信封提交', 400)
        try:
            consumed = consume_request_envelope(
                'notification.credential.update', credential_envelope,
                target_id=channel_type,
                operation_token=request.headers.get('X-Operation-Token', ''))
        except Exception as exc:
            return fail(str(exc) or '通知凭据处理失败', 400)
        secret_key = consumed.payload.get('secret_key')
        secret_value = consumed.payload.get('secret')
        if secret_key not in allowed_secrets or not isinstance(secret_value, str):
            return fail('安全信封无效或已失效，请重新操作', 400)
        incoming[secret_key] = secret_value
    elif raw_secret and purpose_required('notification.credential.update'):
        return fail('敏感字段必须使用凭据传输信封', 400)
    elif raw_secret:
        note_raw_credential_compat('notification.credential.update')
    row = NotifyChannelConfig.query.filter_by(channel_type=channel_type).first()
    if not row:
        row = NotifyChannelConfig(channel_type=channel_type)
        db.session.add(row)
    row.name = (data.get('name') or channel_type).strip()
    if 'is_enabled' in data:
        row.is_enabled = bool(data.get('is_enabled'))
    if 'sort_order' in data:
        row.sort_order = int(data.get('sort_order') or 0)
    cfg = parse_json(row.config_json or '', default={}, field_name='channel_config')
    if not isinstance(cfg, dict):
        cfg = {}
    if channel_type == 'wecom' and incoming.get('webhook_url'):
        from utils.notify_channels.wecom import validate_webhook_url
        try:
            validate_webhook_url(incoming['webhook_url'])
            from services.customer_notify_service import ensure_destination_available
            ensure_destination_available(incoming['webhook_url'])
        except Exception as exc:
            return fail(str(exc) or '企业微信 Webhook 地址无效', 400)
    # 敏感项加密存储
    for k in _CHANNEL_SECRET_FIELDS:
        if k in incoming and incoming[k]:
            from utils.crypto import encrypt_password
            cfg[_CHANNEL_SECRET_STORAGE[k]] = encrypt_password(str(incoming[k]))
    for k, v in incoming.items():
        if k in _CHANNEL_SECRET_FIELDS or v is None:
            continue
        cfg[str(k)] = v
    if channel_type == 'wecom':
        # 企业微信渠道已统一为群机器人，清除旧自建应用配置，避免双轨误导。
        for legacy_key in ('corpid', 'corp_id', 'agent_id', 'address_by',
                           'secret_encrypted'):
            cfg.pop(legacy_key, None)
        if row.is_enabled and not cfg.get('webhook_url_encrypted'):
            return fail('启用企业微信通知前请先配置群机器人 Webhook', 400)
    row.config_json = dumps_json(cfg)
    db.session.commit()
    audit_log('notify:channel_save', 'notify_channel', row.id,
              f'保存通知渠道 {channel_type}，启用={bool(row.is_enabled)}')
    return ok(_channel_payload(row))


@vue_api_bp.route('/api/notify/channels/<channel_type>/test', methods=['POST'])
@login_required
@require_permission('notify:edit')
def api_notify_channel_test(channel_type):
    """渠道连通性测试：用户渠道按账号发送，群 Webhook 直接发送。"""
    from utils.notify_channels import channel_class
    from models import NotifyChannelConfig
    data = request.get_json(silent=True) or {}
    account = (data.get('account') or '').strip()
    mode = (data.get('mode') or 'text').strip()
    row = NotifyChannelConfig.query.filter_by(channel_type=channel_type).first()
    if not row:
        return fail('渠道未配置', 400)
    cls = channel_class(channel_type)
    if cls is None:
        return fail(f'渠道类型 {channel_type} 未实现适配器', 400)
    if getattr(cls, 'delivery_scope', 'user') != 'channel' and not account:
        return fail('请填写接收测试消息的渠道账号', 400)
    from utils.json_fields import parse_json
    cfg = parse_json(row.config_json or '', default={}, field_name='channel_config')
    ch = cls({'channel_type': row.channel_type}, cfg if isinstance(cfg, dict) else {})
    ok_flag, message = ch.send_test(account, mode)
    audit_log('notify:channel_test', 'notify_channel', row.id,
              f'测试通知渠道 {channel_type}：{"成功" if ok_flag else "失败"}')
    return ok({'ok': ok_flag, 'message': message}) if ok_flag else fail(message, 400)


@vue_api_bp.route('/api/notify/rules', methods=['GET'])
@login_required
@require_permission('notify:view')
def api_notify_rules_list():
    from models import NotifyRule, User
    from utils.json_fields import parse_json
    from utils.wecom_notify import EVENT_LABELS
    rows = NotifyRule.query.order_by(NotifyRule.id).all()
    rules = []
    for r in rows:
        rec = parse_json(r.recipients_json or '', default={}, field_name='notify_rule')
        rules.append({
            'event_type': r.event_type,
            'label': r.label or EVENT_LABELS.get(r.event_type, r.event_type),
            'is_enabled': bool(r.is_enabled),
            'roles': rec.get('roles') or [],
            'users': rec.get('users') or [],
        })
    # 补未种子的事件类型（默认关闭），保证前端能看到全部可配项
    existing = {r.event_type for r in rows}
    role_rows = Role.query.filter_by(is_active=True).order_by(Role.sort_order, Role.id).all()
    user_rows = User.query.filter_by(is_active=True).order_by(User.id).all()
    return ok({'rules': rules,
               'event_types': [{'key': k, 'label': v}
                               for k, v in EVENT_LABELS.items() if k not in existing],
               'role_options': [{'code': role.code, 'name': role.name}
                                for role in role_rows],
               'user_options': [{'id': user.id,
                                 'name': user.realname or user.username}
                                for user in user_rows]})


def _normalize_notify_rule(data):
    from models import User
    from utils.wecom_notify import EVENT_LABELS
    event_type = str(data.get('event_type') or '').strip()
    if event_type not in EVENT_LABELS:
        raise ValueError(f'未知通知类型：{event_type}')
    valid_roles = {role.code for role in Role.query.filter_by(is_active=True).all()}
    roles = list(dict.fromkeys(str(value).strip() for value in (data.get('roles') or [])
                              if str(value).strip()))
    unknown_roles = [code for code in roles if code not in valid_roles]
    if unknown_roles:
        raise ValueError(f'角色不存在或已停用：{", ".join(unknown_roles)}')
    users = []
    for value in data.get('users') or []:
        try:
            users.append(int(value))
        except (TypeError, ValueError) as exc:
            raise ValueError('接收用户格式不正确') from exc
    users = list(dict.fromkeys(users))
    if users:
        valid_users = {row[0] for row in db.session.query(User.id).filter(
            User.id.in_(users), User.is_active.is_(True)).all()}
        missing = [str(uid) for uid in users if uid not in valid_users]
        if missing:
            raise ValueError(f'用户不存在或已停用：{", ".join(missing)}')
    return {
        'event_type': event_type,
        'is_enabled': bool(data.get('is_enabled', True)),
        'roles': roles,
        'users': users,
    }


def _apply_notify_rule(data):
    from models import NotifyRule
    from utils.json_fields import dumps_json
    from utils.wecom_notify import EVENT_LABELS
    event_type = data['event_type']
    row = NotifyRule.query.filter_by(event_type=event_type).first()
    if not row:
        row = NotifyRule(event_type=event_type, label=EVENT_LABELS[event_type])
        db.session.add(row)
    row.is_enabled = data['is_enabled']
    row.recipients_json = dumps_json({
        'roles': data['roles'], 'users': data['users']})
    return row


@vue_api_bp.route('/api/notify/rules', methods=['POST'])
@login_required
@require_permission('notify:edit')
def api_notify_rule_save():
    data = request.get_json(silent=True) or {}
    try:
        normalized = _normalize_notify_rule(data)
    except ValueError as exc:
        return fail(str(exc), 400)
    row = _apply_notify_rule(normalized)
    db.session.commit()
    audit_log('notify:rule_save', 'notify_rule', row.id,
              f'保存通知规则 {normalized["event_type"]}：'
              f'角色 {len(normalized["roles"])} 个、用户 {len(normalized["users"])} 个')
    return ok(None)


@vue_api_bp.route('/api/notify/rules', methods=['PUT'])
@login_required
@require_permission('notify:edit')
def api_notify_rules_batch_save():
    """一次事务保存整张通知规则表，任一规则非法则全部拒绝。"""
    data = request.get_json(silent=True) or {}
    payload = data.get('rules')
    if not isinstance(payload, list) or not payload:
        return fail('通知规则不能为空', 400)
    try:
        normalized = [_normalize_notify_rule(item if isinstance(item, dict) else {})
                      for item in payload]
    except ValueError as exc:
        return fail(str(exc), 400)
    event_types = [item['event_type'] for item in normalized]
    if len(event_types) != len(set(event_types)):
        return fail('通知规则中存在重复事件', 400)
    rows = [_apply_notify_rule(item) for item in normalized]
    db.session.commit()
    audit_log('notify:rule_save', 'notify_rule', None,
              f'批量保存通知规则 {len(rows)} 条')
    return ok({'count': len(rows)})
