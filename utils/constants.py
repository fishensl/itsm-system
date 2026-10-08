# -*- coding: utf-8 -*-
"""业务状态常量（单一真源，替代散落的裸字符串）

注意：存量数据均为中文字符串，常量值必须与之完全一致（改值=脏数据）。
service 层写入边界应使用这些常量与校验函数，防止拼写错误入库。
"""

# ==================== 设备基础枚举 ====================
# Device.location 的业务含义是机柜安装朝向，机房/机柜/U 位由 RackInstall 独立维护。
DEVICE_INSTALLATION_POSITIONS = ('正面', '背面')
DEVICE_POWER_SUPPLIES = ('单电源', '双电源', '四电源')
DEVICE_LOGIN_METHODS = ('SSH', 'Telnet', 'Web', 'SNMP', '本地串口')

# ==================== 工单状态（状态机见 services/ticket_service） ====================
TICKET_PENDING_ASSIGN = '待派单'
TICKET_ASSIGNED = '已派单'
TICKET_ACCEPTED = '已接单'
TICKET_PROCESSING = '处理中'
TICKET_SUSPENDED = '已挂起'
TICKET_SUBMITTED = '待审核'
TICKET_CHECKED = '已验收'
TICKET_CLOSED = '已关闭'
TICKET_CONTRACT_REVIEW = '合同审批'   # V28: 客户合同过期时的例外审批态
# 仅用于兼容历史数据与归档判定，不纳入当前可写状态集合。
TICKET_LEGACY_DONE = '已完成'
TICKET_STATUSES = frozenset({
    TICKET_PENDING_ASSIGN, TICKET_ASSIGNED, TICKET_ACCEPTED,
    TICKET_PROCESSING, TICKET_SUSPENDED, TICKET_SUBMITTED, TICKET_CHECKED,
    TICKET_CLOSED, TICKET_CONTRACT_REVIEW,
})
TICKET_STATUS_TAG = {
    TICKET_PENDING_ASSIGN: 'danger', TICKET_ASSIGNED: 'warning',
    TICKET_ACCEPTED: 'warning', TICKET_PROCESSING: 'primary',
    TICKET_SUSPENDED: 'warning', TICKET_SUBMITTED: 'warning',
    TICKET_CHECKED: 'success', TICKET_CLOSED: 'info',
    TICKET_CONTRACT_REVIEW: 'danger',
}
# 工单状态机转换表；service 只复用此表，不再维护第二份裸字符串定义。
TICKET_TRANSITIONS = {
    TICKET_PENDING_ASSIGN: {TICKET_ASSIGNED, TICKET_CLOSED},
    TICKET_ASSIGNED: {TICKET_PROCESSING, TICKET_ACCEPTED, TICKET_PENDING_ASSIGN, TICKET_CLOSED},
    TICKET_ACCEPTED: {TICKET_PROCESSING, TICKET_ASSIGNED, TICKET_CLOSED},
    TICKET_PROCESSING: {TICKET_SUBMITTED, TICKET_CLOSED, TICKET_SUSPENDED},
    TICKET_SUSPENDED: {TICKET_PROCESSING, TICKET_SUBMITTED},
    TICKET_SUBMITTED: {TICKET_CHECKED, TICKET_PROCESSING},
    TICKET_CHECKED: {TICKET_CLOSED, TICKET_PROCESSING},
    TICKET_CLOSED: {TICKET_PROCESSING},
    TICKET_CONTRACT_REVIEW: {TICKET_PENDING_ASSIGN, TICKET_CLOSED},
}

# ==================== 故障处理结果 ====================
FAULT_RESOLVED = '已解决'
FAULT_OBSERVING = '待观察'
FAULT_UNRESOLVED = '未解决'
FAULT_RESULTS = (FAULT_RESOLVED, FAULT_OBSERVING, FAULT_UNRESOLVED)

# ==================== 巡检任务状态 ====================
TASK_PENDING = '待执行'
TASK_SCHEDULED = '已安排'
TASK_RUNNING = '执行中'
TASK_REVIEWING = '待审核'
TASK_RETURNED = '退回修改'
TASK_DONE = '已完成'
TASK_CANCELLED = '已取消'
TASK_CONTRACT_REVIEW = '合同审批'   # V28: 客户合同过期时的例外审批态
TASK_STATUSES = frozenset({TASK_PENDING, TASK_SCHEDULED, TASK_RUNNING, TASK_REVIEWING, TASK_RETURNED, TASK_DONE,
                           TASK_CANCELLED, TASK_CONTRACT_REVIEW})
# 看板排序优先级：逾期最前 → 退回修改 → 执行中 → 待审核 → 已安排 → 待执行
# → 已完成 → 已取消（值越小越靠前）
TASK_SORT_PRIORITY = {TASK_RETURNED: 0, TASK_RUNNING: 1, TASK_REVIEWING: 2, TASK_SCHEDULED: 3,
                      TASK_PENDING: 4, TASK_DONE: 5, TASK_CANCELLED: 6,
                      TASK_CONTRACT_REVIEW: 7}
# 任务状态机转换表（key=当前状态, value=允许的下一状态集合）
TASK_TRANSITIONS = {
    # 保留待执行→执行中的兼容转换；新调度流程优先走“已安排”。
    TASK_PENDING: {TASK_SCHEDULED, TASK_RUNNING, TASK_CANCELLED},
    TASK_SCHEDULED: {TASK_PENDING, TASK_RUNNING, TASK_CANCELLED},
    TASK_RUNNING: {TASK_PENDING, TASK_SCHEDULED, TASK_REVIEWING, TASK_CANCELLED},
    TASK_REVIEWING: {TASK_RUNNING, TASK_RETURNED, TASK_DONE},
    TASK_RETURNED: {TASK_REVIEWING, TASK_CANCELLED},
    TASK_DONE: set(),
    TASK_CANCELLED: set(),
    TASK_CONTRACT_REVIEW: {TASK_PENDING, TASK_SCHEDULED, TASK_CANCELLED},
    # 审核通过→已排期且有负责人时为已安排，否则待执行；拒绝→已取消
}
TASK_STATUS_TAG = {
    TASK_PENDING: 'warning', TASK_SCHEDULED: 'info',
    TASK_RUNNING: 'primary', TASK_REVIEWING: 'warning', TASK_RETURNED: 'danger',
    TASK_DONE: 'success', TASK_CANCELLED: 'info', TASK_CONTRACT_REVIEW: 'danger',
}
# 待指派/排期的任务统一展示为“待安排”；保留原存储值兼容历史与接口。
TASK_STATUS_LABEL = {status: status for status in TASK_STATUS_TAG}
TASK_STATUS_LABEL[TASK_PENDING] = '待安排'

# ==================== 巡检记录审核状态 ====================
REVIEW_DRAFT = ''           # 草稿（未提交）
REVIEW_DRAFT_LABEL = '草稿'  # API 展示/筛选别名；数据库仍保存空串
REVIEW_PENDING = '待审核'
REVIEW_APPROVED = '已通过'
REVIEW_REJECTED = '已退回'
REVIEW_STATUSES = frozenset({REVIEW_DRAFT, REVIEW_PENDING, REVIEW_APPROVED, REVIEW_REJECTED})
REVIEW_STATUS_TAG = {
    REVIEW_DRAFT: 'info', REVIEW_PENDING: 'warning', REVIEW_APPROVED: 'success',
    REVIEW_REJECTED: 'danger',
}

# ==================== 巡检记录总体状态 ====================
OVERALL_NORMAL = '正常'
OVERALL_WARNING = '警告'
OVERALL_ERROR = '异常'
OVERALL_STATUSES = frozenset({OVERALL_NORMAL, OVERALL_WARNING, OVERALL_ERROR})
OVERALL_STATUS_TAG = {
    OVERALL_NORMAL: 'success', OVERALL_WARNING: 'warning', OVERALL_ERROR: 'danger',
}

# ==================== 商机阶段 ====================
OPP_STAGE_INITIAL = '初步接触'
OPP_STAGE_REQUIREMENT = '需求确认'
OPP_STAGE_PROPOSAL = '方案报价'
OPP_STAGE_NEGOTIATION = '商务谈判'
OPP_STAGE_WON = '成交'
OPP_STAGE_LOST = '失败'
OPP_STAGES = (OPP_STAGE_INITIAL, OPP_STAGE_REQUIREMENT, OPP_STAGE_PROPOSAL,
              OPP_STAGE_NEGOTIATION, OPP_STAGE_WON, OPP_STAGE_LOST)
OPP_STAGE_TAG = {
    OPP_STAGE_INITIAL: 'info', OPP_STAGE_REQUIREMENT: 'info',
    OPP_STAGE_PROPOSAL: 'primary', OPP_STAGE_NEGOTIATION: 'warning',
    OPP_STAGE_WON: 'success', OPP_STAGE_LOST: 'danger',
}
# 商机阶段转换表（S6：顺序推进，终态不可回退；业务附加校验见 sales_service）
OPP_TRANSITIONS = {
    OPP_STAGE_INITIAL: {OPP_STAGE_REQUIREMENT, OPP_STAGE_WON, OPP_STAGE_LOST},
    OPP_STAGE_REQUIREMENT: {OPP_STAGE_PROPOSAL, OPP_STAGE_WON, OPP_STAGE_LOST},
    OPP_STAGE_PROPOSAL: {OPP_STAGE_NEGOTIATION, OPP_STAGE_WON, OPP_STAGE_LOST},
    OPP_STAGE_NEGOTIATION: {OPP_STAGE_WON, OPP_STAGE_LOST},
    OPP_STAGE_WON: set(),
    OPP_STAGE_LOST: set(),
}

# ==================== 报价单状态 ====================
QUOTATION_DRAFT = '草稿'
QUOTATION_SENT = '已发送'
QUOTATION_ACCEPTED = '已接受'
QUOTATION_REJECTED = '已拒绝'
QUOTATION_STATUSES = frozenset({
    QUOTATION_DRAFT, QUOTATION_SENT, QUOTATION_ACCEPTED, QUOTATION_REJECTED,
})
QUOTATION_STATUS_TAG = {
    QUOTATION_DRAFT: 'info', QUOTATION_SENT: 'primary',
    QUOTATION_ACCEPTED: 'success', QUOTATION_REJECTED: 'danger',
}
# 报价单转换表（S6：草稿→已发送→{已接受,已拒绝}；终态不可回退）
QUOTATION_TRANSITIONS = {
    QUOTATION_DRAFT: {QUOTATION_SENT, QUOTATION_ACCEPTED, QUOTATION_REJECTED},
    QUOTATION_SENT: {QUOTATION_ACCEPTED, QUOTATION_REJECTED},
    QUOTATION_ACCEPTED: set(),
    QUOTATION_REJECTED: set(),
}

# ==================== 合同状态 ====================
CONTRACT_DRAFT = '草签'
CONTRACT_SIGNED = '已签'
CONTRACT_ACTIVE = '执行中'
CONTRACT_DONE = '已完成'
CONTRACT_TERMINATED = '已终止'
CONTRACT_STATUSES = frozenset({
    CONTRACT_DRAFT, CONTRACT_SIGNED, CONTRACT_ACTIVE, CONTRACT_DONE, CONTRACT_TERMINATED,
})
CONTRACT_STATUS_TAG = {
    CONTRACT_DRAFT: 'info', CONTRACT_SIGNED: 'primary', CONTRACT_ACTIVE: 'success',
    CONTRACT_DONE: 'info', CONTRACT_TERMINATED: 'danger',
}
# 合同状态转换表（S6：草签→已签→执行中→{已完成,已终止}；终态不可回退）
CONTRACT_TRANSITIONS = {
    CONTRACT_DRAFT: {CONTRACT_SIGNED, CONTRACT_ACTIVE, CONTRACT_TERMINATED},
    CONTRACT_SIGNED: {CONTRACT_ACTIVE, CONTRACT_TERMINATED},
    CONTRACT_ACTIVE: {CONTRACT_DONE, CONTRACT_TERMINATED},
    CONTRACT_DONE: set(),
    CONTRACT_TERMINATED: set(),
}

# ==================== 项目状态 ====================
PROJECT_NOT_STARTED = '未启动'
PROJECT_ACTIVE = '进行中'
PROJECT_DONE = '已完成'
PROJECT_PAUSED = '已暂停'
PROJECT_STATUSES = frozenset({PROJECT_NOT_STARTED, PROJECT_ACTIVE, PROJECT_DONE, PROJECT_PAUSED})
PROJECT_STATUS_TAG = {
    PROJECT_NOT_STARTED: 'info', PROJECT_ACTIVE: 'primary', PROJECT_DONE: 'success',
    PROJECT_PAUSED: 'warning',
}


# 前端状态构建产物由 scripts/generate_frontend_status.py 从此目录生成。
# values 的键是稳定的 TypeScript 常量键；tags 是同一业务真源中的语义色。
STATUS_CATALOG = {
    'TICKET_STATUS': {
        'values': {
            'PENDING_ASSIGN': TICKET_PENDING_ASSIGN, 'ASSIGNED': TICKET_ASSIGNED,
            'ACCEPTED': TICKET_ACCEPTED, 'PROCESSING': TICKET_PROCESSING,
            'SUSPENDED': TICKET_SUSPENDED, 'SUBMITTED': TICKET_SUBMITTED,
            'CHECKED': TICKET_CHECKED, 'CLOSED': TICKET_CLOSED,
            'CONTRACT_REVIEW': TICKET_CONTRACT_REVIEW,
        },
        'tags': TICKET_STATUS_TAG,
    },
    'TASK_STATUS': {
        'values': {
            'PENDING': TASK_PENDING, 'SCHEDULED': TASK_SCHEDULED,
            'RUNNING': TASK_RUNNING, 'REVIEWING': TASK_REVIEWING, 'RETURNED': TASK_RETURNED,
            'DONE': TASK_DONE, 'CANCELLED': TASK_CANCELLED,
            'CONTRACT_REVIEW': TASK_CONTRACT_REVIEW,
        },
        'tags': TASK_STATUS_TAG,
        'labels': TASK_STATUS_LABEL,
    },
    'REVIEW_STATUS': {
        'values': {
            'DRAFT': REVIEW_DRAFT, 'PENDING': REVIEW_PENDING, 'APPROVED': REVIEW_APPROVED,
            'REJECTED': REVIEW_REJECTED,
        },
        'tags': REVIEW_STATUS_TAG,
    },
    'OVERALL_STATUS': {
        'values': {'NORMAL': OVERALL_NORMAL, 'WARNING': OVERALL_WARNING, 'ERROR': OVERALL_ERROR},
        'tags': OVERALL_STATUS_TAG,
    },
    'OPP_STAGE': {
        'values': {
            'INITIAL': OPP_STAGE_INITIAL, 'REQUIREMENT': OPP_STAGE_REQUIREMENT,
            'PROPOSAL': OPP_STAGE_PROPOSAL, 'NEGOTIATION': OPP_STAGE_NEGOTIATION,
            'WON': OPP_STAGE_WON, 'LOST': OPP_STAGE_LOST,
        },
        'tags': OPP_STAGE_TAG,
    },
    'QUOTATION_STATUS': {
        'values': {
            'DRAFT': QUOTATION_DRAFT, 'SENT': QUOTATION_SENT,
            'ACCEPTED': QUOTATION_ACCEPTED, 'REJECTED': QUOTATION_REJECTED,
        },
        'tags': QUOTATION_STATUS_TAG,
    },
    'CONTRACT_STATUS': {
        'values': {
            'DRAFT': CONTRACT_DRAFT, 'SIGNED': CONTRACT_SIGNED, 'ACTIVE': CONTRACT_ACTIVE,
            'DONE': CONTRACT_DONE, 'TERMINATED': CONTRACT_TERMINATED,
        },
        'tags': CONTRACT_STATUS_TAG,
    },
    'PROJECT_STATUS': {
        'values': {
            'NOT_STARTED': PROJECT_NOT_STARTED, 'ACTIVE': PROJECT_ACTIVE,
            'DONE': PROJECT_DONE, 'PAUSED': PROJECT_PAUSED,
        },
        'tags': PROJECT_STATUS_TAG,
    },
}

# ==================== 采集任务状态 ====================
COLLECT_PENDING = 'pending'
COLLECT_RUNNING = 'running'
COLLECT_SUCCESS = 'success'
COLLECT_FAILED = 'failed'
COLLECT_STATUSES = frozenset({COLLECT_PENDING, COLLECT_RUNNING, COLLECT_SUCCESS, COLLECT_FAILED})


def is_valid_status(value, allowed) -> bool:
    """校验状态值是否在允许集合内（service 层写入边界使用）"""
    return value in allowed


# ==================== 工单来源类型 ====================
TICKET_SOURCE_MANUAL = '手动创建'
TICKET_SOURCE_FAULT = '故障转单'
TICKET_SOURCE_TYPES = frozenset({
    TICKET_SOURCE_MANUAL, '客户报修', '巡检发现', '定期维护', TICKET_SOURCE_FAULT,
})

# ==================== SLA 阈值（按优先级 → 处理小时数） ====================
SLA_HOURS_BY_PRIORITY = {'高': 4, '中': 24, '低': 72}
SLA_DEFAULT_HOURS = 24

# ==================== 巡检审核超时提醒 ====================
REVIEW_TIMEOUT_DAYS = 3   # 提交审核后 N 天未审核 → 提醒部门主管 + admin

# ==================== 客户合同服务期（V28） ====================
CUSTOMER_CONTRACT_ACTIVE = '服务中'
CUSTOMER_CONTRACT_EXPIRING = '即将到期'
CUSTOMER_CONTRACT_EXPIRED = '已过期'
CUSTOMER_CONTRACT_NONE = '未设置合同'
CUSTOMER_CONTRACT_STATUSES = frozenset({
    CUSTOMER_CONTRACT_ACTIVE, CUSTOMER_CONTRACT_EXPIRING,
    CUSTOMER_CONTRACT_EXPIRED, CUSTOMER_CONTRACT_NONE,
})
CUSTOMER_CONTRACT_REMIND_DAYS = 30   # 合同到期前 N 天 → 提前提醒

# ==================== 工单挂起超时提醒（V28） ====================
SUSPEND_TIMEOUT_DAYS = 2   # 工单挂起超 N 天未恢复 → 提醒工程师/主管/销售

TASK_WORK_ONSITE = 'onsite'
TASK_WORK_REMOTE = 'remote'
TASK_WORK_RESIDENT = 'resident'
TASK_WORK_MODES = {TASK_WORK_ONSITE: '现场出差', TASK_WORK_REMOTE: '远程处置', TASK_WORK_RESIDENT: '驻场实施'}
