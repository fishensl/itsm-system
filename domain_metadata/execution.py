"""Shared personal phase labels and UTC field mapping."""
EXECUTION_PHASES = (
    ('depart', 'departed_at', '出发'),
    ('arrive', 'arrived_at', '到达现场'),
    ('start', 'started_at', '开始实施'),
    ('field_end', 'ended_at', '结束实施'),
    ('return', 'returned_at', '返程结束'),
)

PERSONAL_EFFORT_FIELDS = {
    'person_days': '个人跨任务去重人天',
    'task_person_days': '本人分任务累计人天',
    'effective_seconds': '个人有效实施秒数',
    'overlap_seconds': '跨任务重叠秒数',
    'completed_segments': '已结束同日执行段',
    'open_segments': '未结束执行段',
    'pending_segments': '跨日待核定执行段',
}
