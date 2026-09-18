"""Server-owned, encrypted upload drafts. Never accept persisted paths from clients."""
import os
import hashlib
from datetime import datetime
from models import db, InspectionTask, TaskMaterialDraft, AuditLog, User
from services.task_schedule_service import is_task_member
from services.base import ServiceError, transaction
from utils.crypto import encrypt_password, decrypt_password
from utils.json_fields import parse_json, dumps_json
from utils.customer_scope import can_access_customer
from utils.permission import has_permission
from utils.constants import TASK_RUNNING, TASK_RETURNED


def authorized_draft_task(task_id, user, *, submitter_only=False):
    task = InspectionTask.query.filter_by(id=task_id).populate_existing().with_for_update().first()
    if not task:
        raise ServiceError('任务不存在', 404)
    if not has_permission('inspection:edit', user) or not can_access_customer(user, task.customer_id):
        raise ServiceError('无权访问任务草稿', 403)
    if not user.is_admin and (task.assigned_to_user_id != user.id if submitter_only else not is_task_member(task, user)):
        raise ServiceError('仅任务负责人可汇总提交；参与人仅可维护自己的贡献草稿', 403)
    return task


def _payload(row):
    if not row:
        return {}
    decoded = parse_json(decrypt_password(row.payload_encrypted), default=None, field_name='task_material_draft')
    if not isinstance(decoded, dict) or 'config_texts' not in decoded:
        raise ServiceError('草稿无法解密或内容损坏，请核对配对密钥备份', 409)
    return decoded


def _files(row, payload):
    # IDs identify slots in this exact draft revision, not filesystem objects.
    def reference(slot):
        return hashlib.sha256(f'{row.id}:{row.version}:{slot}'.encode()).hexdigest()[:24]
    files = []
    for key, label in [('report_path', '巡检报告'), ('config_zip_path', '完整配置包'),
                       ('topology_file_path', '拓扑图'), ('asset_list_path', '资产表')]:
        if payload.get(key):
            files.append((key, None, dict(id=reference(key), category=label,
                                          name=os.path.basename(payload[key]))))
    for index, item in enumerate(payload.get('config_texts', [])):
        files.append(('config_texts', index, dict(id=reference(f'config_texts:{index}'),
            category='文本配置', name=item.get('name') or item.get('file_name') or '设备配置')))
    return files


def summary(row):
    payload = _payload(row)
    files = [item for _, _, item in _files(row, payload)] if row else []
    return dict(version=row.version if row else 0, files=files,
                has_report=bool(payload.get('report_path')),
                conclusion=payload.get('conclusion', ''), remark=payload.get('remark', ''),
                reviewer_id=payload.get('reviewer_id'),
                skip_reasons={key: value for key, value in payload.items() if key.endswith('_skip_reason')},
                updated_at=row.updated_at.isoformat() if row else '')


def read_draft(task_id, user):
    authorized_draft_task(task_id, user)
    return summary(TaskMaterialDraft.query.filter_by(task_id=task_id, user_id=user.id).first())


def merge_draft(task_id, user, incoming, expected_version, *, consume=False, replace_fields=()):
    task = authorized_draft_task(task_id, user, submitter_only=consume)
    if task.status not in (TASK_RUNNING, TASK_RETURNED):
        raise ServiceError('仅执行中或退回修改的任务可以使用草稿', 400)
    row = TaskMaterialDraft.query.filter_by(task_id=task_id, user_id=user.id).first()
    if expected_version != (row.version if row else 0):
        raise ServiceError('草稿已被另一端更新，请重新打开资料窗口', 409)
    result = _payload(row)
    for key, value in incoming.items():
        if key == 'config_texts':
            result[key] = result.get(key, []) + value
        elif value not in ('', None) or (key in ('conclusion', 'remark') and key in replace_fields):
            result[key] = value
        else:
            result.setdefault(key, value)
    for path, reason in [('report_path', 'report_skip_reason'), ('config_zip_path', 'config_zip_skip_reason'),
                         ('topology_file_path', 'topology_skip_reason'), ('asset_list_path', 'asset_list_skip_reason')]:
        if incoming.get(path):
            result[reason] = ''
    _prune_sources(result)
    if consume and row:
        db.session.delete(row)  # Committed atomically by the existing submission service.
    return result, row


def _persist(task_id, user, result, row, ip='', action='task:material-draft'):
    _prune_sources(result)
    serialized = dumps_json(result)
    if len(serialized.encode('utf-8')) > 16 * 1024 * 1024:
        raise ServiceError('草稿文本内容超过16MiB，请将完整配置作为压缩包上传', 413)
    if row is None:
        row = TaskMaterialDraft(task_id=task_id, user_id=user.id, version=0)
        db.session.add(row)
    row.payload_encrypted = encrypt_password(serialized)
    row.version += 1
    row.updated_at = datetime.utcnow()
    db.session.add(AuditLog(user_id=user.id, username=user.username, action=action,
                           target_type='inspection_task', target_id=task_id,
                           detail=f'保存资料草稿，版本 {row.version}', ip=ip))
    db.session.flush()
    return summary(row)


def _file_key(category, value):
    return hashlib.sha256((category + ':' + dumps_json(value)).encode()).hexdigest()


def _prune_sources(result):
    if not result.get('material_sources'):
        return
    active = {_file_key(key, result[key]) for key in ('report_path', 'config_zip_path', 'topology_file_path', 'asset_list_path') if result.get(key)}
    active.update(_file_key('config_texts', item) for item in result.get('config_texts', []))
    result['material_sources'] = {key: value for key, value in result['material_sources'].items() if key in active}


def draft_references_path(full_path):
    """Fail closed on unreadable drafts; caller must never unlink uncertain files."""
    from services.submission_version_service import _upload_full_path
    for row in TaskMaterialDraft.query.yield_per(100):
        payload = _payload(row)
        paths = [payload.get(key) for key in ('report_path', 'config_zip_path', 'topology_file_path', 'asset_list_path')]
        paths.extend(item.get('file_path') for item in payload.get('config_texts', []))
        if any(_upload_full_path(path) == full_path for path in paths if path):
            return True
    return False


@transaction
def save_draft(task_id, user, incoming, expected_version, ip='', *, replace_fields=()):
    result, row = merge_draft(task_id, user, incoming, expected_version, replace_fields=replace_fields)
    return _persist(task_id, user, result, row, ip)


@transaction
def remove_draft_file(task_id, user, file_id, expected_version, ip=''):
    result, row = merge_draft(task_id, user, {}, expected_version)
    if not row:
        raise ServiceError('草稿不存在', 404)
    match = next(((key, index) for key, index, item in _files(row, result)
                  if item['id'] == file_id), None)
    if match is None:
        raise ServiceError('文件引用不存在或已变化，请刷新草稿', 404)
    key, index = match
    if index is None:
        result.pop(key)
    else:
        result[key].pop(index)
    # Physical files may already be referenced elsewhere. Never unlink here.
    return _persist(task_id, user, result, row, ip, action='task:material-draft-remove')


def list_contributions(task_id, user):
    task = authorized_draft_task(task_id, user, submitter_only=True)
    rows = (db.session.query(TaskMaterialDraft, User)
            .join(User, User.id == TaskMaterialDraft.user_id)
            .filter(TaskMaterialDraft.task_id == task_id, User.id != user.id)
            .order_by(TaskMaterialDraft.updated_at.desc()).all())
    return [dict(user_id=author.id, author=author.realname or author.username,
                 version=row.version, files=summary(row)['files'])
            for row, author in rows if is_task_member(task, author)]


@transaction
def adopt_contribution(task_id, user, source_user_id, source_version, file_id, expected_version, ip=''):
    """Copy a server-resolved reference, not a caller-supplied path or content."""
    task = authorized_draft_task(task_id, user, submitter_only=True)
    author = db.session.get(User, source_user_id)
    if not author or author.id == user.id or not is_task_member(task, author):
        raise ServiceError('贡献人已不属于本任务或不可采用自己的资料', 403)
    result, target = merge_draft(task_id, user, {}, expected_version)
    source = TaskMaterialDraft.query.filter_by(task_id=task_id, user_id=source_user_id).first()
    if not source or source.version != source_version:
        raise ServiceError('贡献资料已变化，请刷新后采用', 409)
    payload = _payload(source)
    match = next(((key, index) for key, index, info in _files(source, payload) if info['id'] == file_id), None)
    if match is None:
        raise ServiceError('贡献文件不存在', 404)
    key, index = match
    if index is None:
        if result.get(key):
            raise ServiceError('已有同类文件，请先移除当前草稿引用后再采用', 409)
        groups = {
            'report_path': ('report_path',),
            'config_zip_path': ('config_zip_path', 'config_zip_file_name', 'config_zip_device_id'),
            'topology_file_path': ('topology_file_path', 'topology_file_name'),
            'asset_list_path': ('asset_list_path', 'asset_list_file_name'),
        }
        for field in groups[key]:
            result[field] = payload.get(field, '')
        reason = {'report_path': 'report_skip_reason', 'config_zip_path': 'config_zip_skip_reason',
                  'topology_file_path': 'topology_skip_reason', 'asset_list_path': 'asset_list_skip_reason'}[key]
        result[reason] = ''
    else:
        item = payload[key][index]
        existing = result.setdefault('config_texts', [])
        if item in existing:
            raise ServiceError('该资料已经采用', 409)
        existing.append(item)
        result['config_text_skip_reason'] = ''
    result.setdefault('config_texts', [])
    value = payload[key] if index is None else payload[key][index]
    info = next(info for _, _, info in _files(source, payload) if info['id'] == file_id)
    result.setdefault('material_sources', {})[_file_key(key, value)] = dict(
        user_id=author.id, author=author.realname or author.username,
        draft_id=source.id, draft_version=source.version, file_id=file_id,
        category=info['category'], name=info['name'])
    db.session.add(AuditLog(user_id=user.id, username=user.username, action='task:material-adopt',
                           target_type='inspection_task', target_id=task_id,
                           detail=f'贡献人 {author.id}；草稿 {source.id}；版本 {source.version}；文件 {file_id}；目标版本 {expected_version + 1}', ip=ip))
    return _persist(task_id, user, result, target, ip)
