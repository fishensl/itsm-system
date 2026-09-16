# -*- coding: utf-8 -*-
"""
侧栏分组配置（数据化）

每个一级分组是一个 dict：
  key: 唯一 ID（用于存储用户偏好 / 对应 nav group）
  title: 显示名
  icon: Bootstrap Icons 类
  default_order: 默认排序（数字越小越靠前；相同则按定义先后）
  children: 子项 [{name, url, icon, perm}, ...] （用于显示在系统管理页的预览/编辑）

默认顺序（最新要求）：
  工作台 → 运维管理 → 资产管理 → 客户管理 → 知识库 → 常用工具 → 备件管理 → 销售管理 → 系统管理
"""
from models import db, UserDashboardPreference
from utils.json_fields import dumps_json, parse_json


# 完整侧栏分组（默认含 9 个）
SIDEBAR_GROUPS = [
    {
        'key': 'workbench',
        'title': '工作台',
        'icon': 'bi-speedometer2',
        'default_order': 10,
        'single_link': {'name': '工作台', 'url': '/', 'icon': 'bi-speedometer2', 'perm': 'dashboard:view'},
    },
    {
        'key': 'ops',
        'title': '运维管理',
        'icon': 'bi-tools',
        'default_order': 20,
        'children': [
            # 主要功能：工单与故障
            {'name': '通知中心', 'url': '/app/notification-center', 'icon': 'bi-bell', 'perm': 'notify:view'},
            {'name': '我的通知', 'url': '/app/notifications', 'icon': 'bi-envelope', 'perm': 'dashboard:view'},
            {'name': '客户服务通知', 'url': '/app/customer-notifications', 'icon': 'bi-check-circle', 'perm': 'customer:confirm'},
            {'name': '工单管理', 'url': '/tickets', 'icon': 'bi-ticket-detailed', 'perm': 'ticket:view'},
            {'name': '故障记录', 'url': '/faults', 'icon': 'bi-exclamation-triangle', 'perm': 'fault:view'},
            # V16: 任务安排看板（导入 + 三视图）
            {'name': '任务安排', 'url': '/task-schedule/', 'icon': 'bi-calendar3-week', 'perm': 'task:schedule'},
            # V22: 任务看板已并入工作台（首页），侧栏不再单列
            # V18: 老"巡检任务"已并入"任务安排"，从侧栏移除（URL 仍 301 兼容）
            # 主要功能：巡检链路（人员 → 记录）
            {'name': '巡检人员', 'url': '/inspectors', 'icon': 'bi-person-gear', 'perm': 'inspection:view'},
            {'name': '巡检记录', 'url': '/inspections', 'icon': 'bi-clipboard-data', 'perm': 'inspection:view'},
            # 模板（配置类）
            {'name': '任务模板', 'url': '/task-templates', 'icon': 'bi-file-earmark-text', 'perm': 'inspection:view'},
            {'name': '设备模板', 'url': '/device-check-templates', 'icon': 'bi-gear-wide-connected', 'perm': 'inspection:view'},
            # 报告类放最后
            {'name': '报告管理', 'url': '/reports', 'icon': 'bi-folder2-open', 'perm': 'report:view'},
            {'name': '工时分析', 'url': '/worktime', 'icon': 'bi-graph-up', 'perm': 'dashboard:reports'},
        ],
    },
    {
        'key': 'kb',
        'title': '知识库',
        'icon': 'bi-book',
        'default_order': 50,  # 介于客户管理和常用工具之间
        'children': [
            # 入口
            {'name': '全部知识', 'url': '/knowledge-base', 'icon': 'bi-journal-text', 'perm': 'kb:view'},
            # 主要使用场景分类
            {'name': '故障处置', 'url': '/knowledge-base?category=故障处置', 'icon': 'bi-tools', 'perm': 'kb:view'},
            {'name': '技术手册', 'url': '/knowledge-base?category=技术手册', 'icon': 'bi-book-half', 'perm': 'kb:view'},
            {'name': '项目经验', 'url': '/knowledge-base?category=项目经验', 'icon': 'bi-folder-check', 'perm': 'kb:view'},
            {'name': '业务经验', 'url': '/knowledge-base?category=业务经验', 'icon': 'bi-briefcase', 'perm': 'kb:view'},
        ],
    },
    {
        'key': 'dev',
        'title': '资产管理',
        'icon': 'bi-router',
        'default_order': 30,
        'children': [
            # 核心：设备
            {'name': '设备列表', 'url': '/devices', 'icon': 'bi-hdd-rack', 'perm': 'device:view'},
            # 关联：网络结构
            {'name': '拓扑图', 'url': '/topologies', 'icon': 'bi-diagram-3', 'perm': 'topology:view'},
            # V6.1: 机柜管理
            {'name': '机柜管理', 'url': '/rack', 'icon': 'bi-building', 'perm': 'device:view'},
            # V12: 固件版本库
            {'name': '固件版本库', 'url': '/device-firmwares', 'icon': 'bi-cpu', 'perm': 'device:view'},
            # 字典/配置类放后
            {'name': '设备类型', 'url': '/device-types', 'icon': 'bi-tags', 'perm': 'device:view'},
            {'name': '品牌管理', 'url': '/device-brands', 'icon': 'bi-c-circle', 'perm': 'device:view'},
            {'name': '网络类型', 'url': '/device-network-types', 'icon': 'bi-diagram-2', 'perm': 'device:view'},
            {'name': '自定义字段', 'url': '/device-custom-fields', 'icon': 'bi-columns', 'perm': 'device:view'},
        ],
    },
    {
        'key': 'sales',
        'title': '销售管理',
        'icon': 'bi-graph-up',
        'default_order': 70,
        'children': [
            # 销售链路：线索 → 报价 → 合同 → 项目
            {'name': '商机跟进', 'url': '/opportunities', 'icon': 'bi-lightbulb', 'perm': 'sales:view'},
            {'name': '报价单', 'url': '/quotations', 'icon': 'bi-file-earmark-text', 'perm': 'sales:view'},
            {'name': '合同管理', 'url': '/contracts', 'icon': 'bi-file-earmark-lock', 'perm': 'sales:view'},
            {'name': '项目管理', 'url': '/projects', 'icon': 'bi-folder', 'perm': 'sales:view'},
            # 配置类：合同关联的运维配置（跨域）
            {'name': '合同巡检配置', 'url': '/contract-tasks', 'icon': 'bi-calendar-check', 'perm': 'contract_auto:manage'},
        ],
    },
    {
        'key': 'customer',
        'title': '客户管理',
        'icon': 'bi-people',
        'default_order': 40,  # 在资产管理下、知识库上
        'children': [
            # 客户列表按数据 scope 展示；新增/编辑/导出仍由各动作权限控制。
            {'name': '客户列表', 'url': '/customers', 'icon': 'bi-person-lines-fill', 'perm': 'customer:view'},
            # 字典/分类仍仅管理者可见。
            {'name': '地区管理', 'url': '/regions', 'icon': 'bi-geo-alt', 'perm': 'customer:manage'},
            {'name': '单位类别', 'url': '/customer-categories', 'icon': 'bi-bookmark-star', 'perm': 'customer:manage'},
        ],
    },
    {
        'key': 'spare',
        'title': '备件管理',
        'icon': 'bi-boxes',
        'default_order': 65,  # 在常用工具下、销售管理上
        'children': [
            # 核心
            {'name': '备件档案', 'url': '/spare-parts', 'icon': 'bi-archive', 'perm': 'spare:view'},
            # 关联：备件的库存
            {'name': '库存管理', 'url': '/spare-stocks', 'icon': 'bi-layers', 'perm': 'spare:view'},
            # 流程
            {'name': '采购入库', 'url': '/purchase-orders', 'icon': 'bi-dolly', 'perm': 'spare:view'},
            {'name': '销售出库', 'url': '/sales-orders', 'icon': 'bi-truck', 'perm': 'spare:view'},
        ],
    },
    {
        # V6.1: 常用工具 — 网络运维常用计算/解析工具，纯前端实现
        'key': 'tools',
        'title': '常用工具',
        'icon': 'bi-tools',
        'default_order': 60,  # 在知识库下、备件管理上
        'children': [
            {'name': '网络计算工具', 'url': '/tools/network', 'icon': 'bi-hdd-network', 'perm': None},
            {'name': '通用换算工具', 'url': '/tools/convert', 'icon': 'bi-123', 'perm': None},
            {'name': '报文分析', 'url': '/tools/packet', 'icon': 'bi-search', 'perm': None},
        ],
    },
    {
        'key': 'sys',
        'title': '系统管理',
        'icon': 'bi-gear',
        'default_order': 80,  # 最后
        'children': [
            # 入口
            {'name': '系统概览', 'url': '/system', 'icon': 'bi-speedometer', 'perm': 'dashboard:view'},
            # 主要功能：账号（用户 → 部门 → 权限 紧邻）
            {'name': '账号管理', 'url': '/users', 'icon': 'bi-people-fill', 'perm': 'user:view'},
            {'name': '部门管理', 'url': '/departments/', 'icon': 'bi-diagram-3', 'perm': 'department:view'},
            {'name': '权限管理', 'url': '/permissions', 'icon': 'bi-shield-lock', 'perm': 'permission:view'},
            # 设备密码导出申请审核（admin）
            {'name': '导出审核', 'url': '/system/export-reviews', 'icon': 'bi-file-earmark-check', 'perm': 'device:export_review'},
            # 集成/配置
            {'name': 'AI 对接', 'url': '/ai-config', 'icon': 'bi-robot', 'perm': 'ai:view'},
            # 通知渠道/规则（内网管理项，外网 403）
            {'name': '通知渠道', 'url': '/system/notify-channels', 'icon': 'bi-bell', 'perm': 'notify:view'},
            {'name': '通知规则', 'url': '/system/notify-rules', 'icon': 'bi-diagram-3', 'perm': 'notify:view'},
            # 访问控制（内网/VPN 网段，内网管理项）
            {'name': '访问控制', 'url': '/system/access-control', 'icon': 'bi-shield-lock', 'perm': 'system:access_control'},
            # 巡检审核检查项清单（管理员配置）
            {'name': '巡检审核清单', 'url': '/system/review-checklist', 'icon': 'bi-clipboard-check', 'perm': 'permission:edit'},
            # 数据备份/恢复（页面内 admin_required 限制）
            {'name': '数据备份', 'url': '/system/backup', 'icon': 'bi-shield-lock', 'perm': None},
            # 个人化配置放最后
            {'name': '侧栏自定义', 'url': '/system/sidebar', 'icon': 'bi-list-columns-reverse', 'perm': None},
        ],
    },
]


def _copy_group(g):
    """返回分组独立副本（防调用方就地修改 URL 等字段污染共享配置 SIDEBAR_GROUPS）"""
    out = dict(g)
    out['children'] = [dict(c) for c in g.get('children', [])]
    if g.get('single_link'):
        out['single_link'] = dict(g['single_link'])
    return out


def get_default_groups():
    """返回默认顺序的分组副本（用于未自定义用户）"""
    return [_copy_group(g) for g in sorted(SIDEBAR_GROUPS, key=lambda g: g['default_order'])]


def _apply_external_sidebar(groups):
    """外网保留运维管理全部菜单及设备、机柜、拓扑；角色权限过滤仍由调用方执行。

    客户管理/合同/备件/销售等分组外网移除；未配置可信网段（全内网）
    或判定异常时不裁剪（兼容存量部署）。
    """
    from utils.access_control import is_internal_request
    try:
        if is_internal_request():
            return groups
    except Exception:
        return groups
    out = []
    for g in groups:
        if g['key'] == 'workbench':
            out.append(g)
        elif g['key'] == 'ops':
            out.append({**g, 'children': list(g.get('children', []))})
        elif g['key'] == 'dev':
            children = [c for c in g.get('children', [])
                        if c.get('url') in ('/devices', '/rack', '/topologies')]
            if children:
                out.append({**g, 'children': children})
    return out


def get_user_sidebar_groups(user):
    """获取用户的侧栏分组（按用户偏好 + 默认）

    返回: 排序后的分组列表；
    每项: { key, title, icon, enabled, children, single_link }
    """
    pref = UserDashboardPreference.query.filter_by(user_id=user.id).first()
    user_layout = None
    if pref and pref.sidebar_json:
        parsed = parse_json(
            pref.sidebar_json,
            default={},
            field_name='user_dashboard_preference.sidebar_json',
        )
        user_layout = parsed if isinstance(parsed, dict) else None

    # 默认顺序 + 默认全启用
    if not user_layout:
        return _apply_external_sidebar([
            {
                'key': g['key'],
                'title': g['title'],
                'icon': g['icon'],
                'enabled': True,
                'single_link': g.get('single_link'),
                'children': g.get('children', []),
            }
            for g in get_default_groups()
        ])

    # 用户自定义：按 user_layout 给定的 keys 顺序遍历 + 标记 enabled
    custom = user_layout.get('groups', [])
    custom_map = {item['key']: item for item in custom}
    # 完整列表：先按用户给定的 key 顺序（如果用户偏好里有），再用默认顺序补齐缺失项
    custom_order = [item['key'] for item in custom if item['key'] in {g['key'] for g in SIDEBAR_GROUPS}]
    default_order = [g['key'] for g in get_default_groups()]
    # 合并：用户顺序在前 + 默认未出现的补后
    merged_order = list(custom_order) + [k for k in default_order if k not in custom_order]

    groups_out = []
    for key in merged_order:
        cfg = next((g for g in SIDEBAR_GROUPS if g['key'] == key), None)
        if not cfg:
            continue
        if key in custom_map:
            enabled = custom_map[key].get('enabled', True)
        else:
            # 新增的分组（系统升级后用户未设置过），默认启用
            enabled = True
        groups_out.append({
            'key': key,
            'title': cfg['title'],
            'icon': cfg['icon'],
            'enabled': enabled,
            'single_link': dict(cfg['single_link']) if cfg.get('single_link') else None,
            'children': [dict(c) for c in cfg.get('children', [])],
        })
    return _apply_external_sidebar(groups_out)


def save_user_sidebar(user, groups_data):
    """保存用户侧栏偏好

    groups_data: [{'key': 'ops', 'enabled': True}, ...]
    """
    payload = {'groups': [{'key': g['key'], 'enabled': g.get('enabled', True)} for g in groups_data]}
    pref = UserDashboardPreference.query.filter_by(user_id=user.id).first()
    if not pref:
        pref = UserDashboardPreference(user_id=user.id)
        db.session.add(pref)
    pref.sidebar_json = dumps_json(payload)
    db.session.commit()
    return True
