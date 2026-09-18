# -*- coding: utf-8 -*-
"""提交版本服务 — 巡检记录 / 工单审核闭环的版本化管理

每次"上传报告+提交审核" = add_version() 追加一条 SubmissionVersion；
审核 = review_version() 把审核结果/意见写回对应版本。
全部版本永久保留，单条记录即可复查完整提交与审核历史。
"""
import os
from datetime import datetime

from models import db, SubmissionVersion, SubmissionAsset
from services.base import ServiceError, transaction
from utils.constants import REVIEW_APPROVED, REVIEW_PENDING, REVIEW_REJECTED
from utils.json_fields import dumps_json


def add_asset(version_id, asset_type, file_path='', file_name='', device_id=None,
              content_text='', target_id=None, skip_reason=''):
    """为版本追加一条提交资料记录（含必传项豁免 skip_reason）。"""
    a = SubmissionAsset(
        version_id=version_id,
        asset_type=asset_type,
        file_path=file_path or '',
        file_name=file_name or (file_path or '').split('/')[-1] or '',
        device_id=device_id,
        content_text=content_text or '',
        target_id=target_id,
        skip_reason=skip_reason or '',
    )
    db.session.add(a)
    db.session.flush()
    return a


def add_version(entity_type, entity_id, report_file='', content=None,
                submitted_by_user_id=None, review_status=REVIEW_PENDING,
                assigned_reviewer_id=None):
    """追加一个提交版本（version_no 自动 +1）。返回 SubmissionVersion 实例。"""
    entity_type = entity_type if entity_type in ('inspection', 'ticket') else 'inspection'
    latest = SubmissionVersion.query \
        .filter_by(entity_type=entity_type, entity_id=entity_id) \
        .order_by(SubmissionVersion.version_no.desc()).first()
    version_no = (latest.version_no + 1) if latest else 1
    v = SubmissionVersion(
        entity_type=entity_type,
        entity_id=entity_id,
        version_no=version_no,
        report_file=report_file or '',
        content_json=dumps_json(content or {}),
        submitted_by=submitted_by_user_id,
        submitted_at=datetime.utcnow(),
        review_status=review_status or '',
        assigned_reviewer_id=assigned_reviewer_id,
    )
    db.session.add(v)
    db.session.flush()
    return v


def review_version(version_id, approved, reviewer_user_id=None, comment='', requirements='', checklist=None):
    """审核指定版本：写回审核结果/审核人/时间/意见/修改要求/检查项勾选。返回该版本实例。"""
    v = SubmissionVersion.query.get_or_404(version_id)
    v.review_status = REVIEW_APPROVED if approved else REVIEW_REJECTED
    v.reviewed_by = reviewer_user_id
    v.reviewed_at = datetime.utcnow()
    if comment:
        v.review_comment = comment
    if requirements:
        v.revision_requirements = requirements
    if checklist is not None:
        v.review_checklist_json = dumps_json(checklist or {})
    return v


def list_versions(entity_type, entity_id):
    """按版本号升序返回全部版本（含提交人/审核人姓名 + 资料明细）。"""
    rows = SubmissionVersion.query \
        .filter_by(entity_type=entity_type, entity_id=entity_id) \
        .order_by(SubmissionVersion.version_no.asc()).all()
    payloads = [_version_payload(v) for v in rows]
    _attach_assets(payloads)
    return payloads


def _attach_assets(payloads):
    """批量预取各版本的资料明细（防 N+1）"""
    if not payloads:
        return
    version_ids = [p['id'] for p in payloads]
    rows = SubmissionAsset.query \
        .filter(SubmissionAsset.version_id.in_(version_ids)) \
        .order_by(SubmissionAsset.id.asc()).all()
    by_version = {}
    for a in rows:
        by_version.setdefault(a.version_id, []).append(a)
    for p in payloads:
        p['assets'] = [_asset_payload(a) for a in by_version.get(p['id'], [])]


def _asset_payload(a):
    device_name = ''
    if a.device_id:
        dev = a.device_rel
        if dev:
            device_name = dev.device_name or ''
    return {
        'id': a.id,
        'asset_type': a.asset_type or '',
        'file_path': a.file_path or '',
        'file_name': a.file_name or '',
        'device_id': a.device_id,
        'device_name': device_name,
        'has_content': bool(a.content_text),
        # 配置正文只从带权限校验的 /assets/<id>/content 返回，列表不携带敏感内容。
        'content_text': '',
        'target_id': a.target_id,
        'skip_reason': a.skip_reason or '',
    }


def latest_pending_version(entity_type, entity_id):
    """返回当前待审核的最新版本（无则 None）。"""
    return SubmissionVersion.query \
        .filter_by(entity_type=entity_type, entity_id=entity_id, review_status=REVIEW_PENDING) \
        .order_by(SubmissionVersion.version_no.desc()).first()


def report_display_name(entity_type, customer_name, task_title, storage_name, version_no=None, approved=False):
    """报告可读文件名：{任务标题}报告{NN}.{ext}，审核通过（定稿）去掉序号。

    - 任务标题未含客户名时拼接客户前缀（如「鄱阳县水利局5月例行巡检报告01.docx」）
    - 审核中/已退回：带两位版本序号（01/02/...）；审核通过（定稿）：无序号
    - 存储名仅用于取扩展名（存储名可能是清洗后的短名/不可读）
    返回纯文件名（不含路径）。
    """
    ext = os.path.splitext(storage_name or '')[1]
    base = task_title or ''
    if customer_name and base and not base.startswith(customer_name):
        base = f'{customer_name}{base}'
    label = '处理报告' if entity_type == 'ticket' else '报告'
    name = f'{base}{label}'
    if not approved and version_no:
        name += f'{int(version_no):02d}'
    if ext:
        name += ext
    if len(name) > 100:
        name = name[:100 - len(ext)] + ext
    return name or storage_name or '报告'


def version_context(entity_type, entity_id):
    """查询版本所属实体的客户名/标题（inspection→task→customer；ticket→customer）"""
    customer_name = ''
    title = ''
    if entity_type == 'ticket':
        from models import Ticket
        t = Ticket.query.get(entity_id)
        if t:
            title = t.title or ''
            customer_name = t.customer_rel.name if t.customer_rel else ''
    else:
        from models import Inspection
        i = Inspection.query.get(entity_id)
        if i:
            title = i.title or ''
            task = i.task_rel
            if task:
                title = task.title or title
                customer_name = task.customer_rel.name if task.customer_rel else ''
            else:
                customer_name = i.customer_rel.name if i.customer_rel else ''
    return customer_name, title


# ==================== 删除与引用一致性 ====================

def _upload_full_path(rel_path):
    """相对 static 的上传文件绝对路径；越界/非法返回 None（兼容历史缺前缀路径）。"""
    value = str(rel_path or '').replace('\\', '/').strip().lstrip('/')
    if not value or '..' in value.split('/'):
        return None
    base = os.path.realpath(os.path.join('static', 'uploads'))
    candidates = [os.path.join('static', value)]
    if not value.startswith(('uploads/', 'static/')):
        candidates.append(os.path.join(base, value))
    for candidate in candidates:
        full = os.path.realpath(candidate)
        if full.startswith(base + os.sep):
            return full
    return None


def _remove_upload_file(rel_path, *, excluding_version=None, excluding_asset=None, remove_all_references=False):
    """删除上传文件（含清理 uuid 空目录）；文件不存在返回 False。"""
    full = _upload_full_path(rel_path)
    if not full or not os.path.isfile(full):
        return False
    from services.task_material_service import draft_references_path
    # Shared drafts and historical versions are independent references.
    if draft_references_path(full):
        return False
    if not remove_all_references:
        versions = SubmissionVersion.query
        assets = SubmissionAsset.query
        if excluding_version is not None:
            versions = versions.filter(SubmissionVersion.id != excluding_version)
            if excluding_asset is None:
                assets = assets.filter(SubmissionAsset.version_id != excluding_version)
        if excluding_asset is not None:
            assets = assets.filter(SubmissionAsset.id != excluding_asset)
        if any(_upload_full_path(path) == full for (path,) in versions.with_entities(SubmissionVersion.report_file).all() if path):
            return False
        if any(_upload_full_path(path) == full for (path,) in assets.with_entities(SubmissionAsset.file_path).all() if path):
            return False
    try:
        os.remove(full)
        parent = os.path.dirname(full)
        if len(os.path.basename(parent)) == 32:
            try:
                os.rmdir(parent)
            except OSError:
                pass
    except OSError:
        return False
    return True


def _version_entity(version):
    from models import Inspection, Ticket
    model = {'inspection': Inspection, 'ticket': Ticket}.get(version.entity_type)
    return model.query.get(version.entity_id) if model else None


def _lock_material_tasks(versions):
    # Match draft adoption's task-first lock order for shared inspection materials.
    from models import Inspection, InspectionTask
    ids = [v.entity_id for v in versions if v.entity_type == 'inspection']
    if ids:
        task_ids = db.session.query(Inspection.task_id).filter(Inspection.id.in_(ids))
        InspectionTask.query.filter(InspectionTask.id.in_(task_ids)).order_by(InspectionTask.id).with_for_update().all()


def _entity_path_fields(entity):
    """实体上可能承载报告路径的字段名（inspection 有 submitted_report/report_file）。"""
    return tuple(field for field in ('submitted_report', 'report_file')
                 if hasattr(entity, field))


def _primary_paths(version, entity):
    paths = {version.report_file or ''}
    if entity is not None:
        for field in _entity_path_fields(entity):
            paths.add(getattr(entity, field) or '')
    paths.discard('')
    return paths


def latest_report_path(version, exclude_asset_id=None):
    """同版本最新的 report 附件路径（用于删除后的引用回退）。"""
    candidates = [a for a in (version.assets or [])
                  if a.asset_type == 'report' and a.file_path
                  and a.id != exclude_asset_id]
    if not candidates:
        return ''
    candidates.sort(key=lambda a: (a.created_at or datetime.min, a.id), reverse=True)
    return candidates[0].file_path or ''


@transaction
def delete_asset(asset_id, *, is_admin=False):
    """删除一条提交附件：磁盘文件 + 记录，并修正版本/实体引用。

    非管理员仅能删除「未通过版本」或「非主引用」的重复件。
    """
    asset = SubmissionAsset.query.get(asset_id)
    if not asset:
        raise ServiceError('附件不存在或已删除')
    version = asset.version_rel
    if not version:
        raise ServiceError('附件缺少所属提交版本')
    _lock_material_tasks([version])
    entity = _version_entity(version)
    asset_type = asset.asset_type or ''
    file_name = asset.file_name or ''
    file_path = asset.file_path or ''
    is_primary = bool(file_path) and file_path in _primary_paths(version, entity)
    if not is_admin and version.review_status == REVIEW_APPROVED and is_primary:
        raise ServiceError('已通过版本的报告文件仅管理员可删除')

    replacement = latest_report_path(version, exclude_asset_id=asset_id)
    file_removed = _remove_upload_file(file_path, excluding_version=version.id, excluding_asset=asset.id)
    db.session.delete(asset)
    db.session.flush()
    if version.report_file == file_path:
        version.report_file = replacement
    if entity is not None:
        for field in _entity_path_fields(entity):
            if getattr(entity, field) == file_path:
                setattr(entity, field, replacement or version.report_file or '')
    return {'asset_id': asset_id, 'asset_type': asset_type, 'file_name': file_name,
            'file_path': file_path, 'file_removed': file_removed,
            'replaced_with': replacement or ''}


@transaction
def delete_version(version_id, *, is_admin=False):
    """删除整轮提交（附件文件 + 版本行 + 审核留痕），并修正实体引用。

    非管理员仅能删除未通过的提交版本。
    """
    version = SubmissionVersion.query.get(version_id)
    if not version:
        raise ServiceError('提交版本不存在或已删除')
    _lock_material_tasks([version])
    if not is_admin and version.review_status == REVIEW_APPROVED:
        raise ServiceError('已通过的提交版本仅管理员可删除')
    entity_type, entity_id = version.entity_type, version.entity_id
    version_no = version.version_no
    review_status = version.review_status or ''
    entity = _version_entity(version)
    paths = {version.report_file or ''}
    paths.update(a.file_path or '' for a in (version.assets or []))
    paths.discard('')
    files_removed = sum(1 for path in paths if _remove_upload_file(path, excluding_version=version.id))
    for asset in list(version.assets or []):
        db.session.delete(asset)
    db.session.delete(version)
    db.session.flush()

    remaining = (SubmissionVersion.query
                 .filter_by(entity_type=entity_type, entity_id=entity_id)
                 .order_by(SubmissionVersion.version_no.desc()).first())
    fallback = ''
    if remaining:
        fallback = remaining.report_file or latest_report_path(remaining) or ''
    if entity is not None:
        for field in _entity_path_fields(entity):
            if getattr(entity, field) in paths:
                setattr(entity, field, fallback)
        if remaining is None and hasattr(entity, 'review_status'):
            entity.review_status = ''
            if hasattr(entity, 'reviewer_id'):
                entity.reviewer_id = None
    return {'version_id': version_id, 'version_no': version_no,
            'review_status': review_status, 'files_removed': files_removed,
            'fallback_report': fallback}


@transaction
def delete_upload_file(rel_path, *, is_admin=False):
    """删除 static/uploads 下的报告文件并清理全部数据库引用（报告中心用）。

    非管理员仅能删除未被已通过版本/记录作为主引用的文件。
    """
    raw = str(rel_path or '').replace('\\', '/').strip().lstrip('/')
    if not raw:
        raise ServiceError('缺少文件路径')
    if raw.startswith('static/'):
        raw = raw[len('static/'):]
    value = raw if raw.startswith('uploads/') else 'uploads/' + raw
    variants = {value, value[len('uploads/'):]}
    if not _upload_full_path(value):
        raise ServiceError('文件路径不合法')

    versions = SubmissionVersion.query.filter(
        SubmissionVersion.report_file.in_(variants)).all()
    assets = SubmissionAsset.query.filter(
        SubmissionAsset.file_path.in_(variants)).all()
    _lock_material_tasks(versions + [asset.version_rel for asset in assets if asset.version_rel])
    entity_refs = []
    from models import Fault, Inspection, Ticket
    for model in (Inspection, Ticket, Fault):
        for field in _entity_path_fields(model):
            column = getattr(model, field)
            for row in model.query.filter(column.in_(variants)).all():
                entity_refs.append((row, field))
    is_primary = bool(entity_refs) or any(
        v.review_status == REVIEW_APPROVED for v in versions)
    if not is_admin and is_primary:
        raise ServiceError('该文件已被已通过记录引用，仅管理员可删除')

    file_removed = _remove_upload_file(value, remove_all_references=True)
    for asset in assets:
        version = asset.version_rel
        db.session.delete(asset)
        if version and version.report_file in variants:
            version.report_file = latest_report_path(version, exclude_asset_id=asset.id)
    for version in versions:
        if version.report_file in variants:
            version.report_file = latest_report_path(version)
    for row, field in entity_refs:
        setattr(row, field, '')
    db.session.flush()
    return {'file_path': value, 'file_removed': file_removed,
            'assets_removed': len(assets), 'versions_touched': len(versions)}


def _version_payload(v):
    from utils.json_fields import parse_json
    submitter = v.submitter_rel
    reviewer = v.reviewer_rel
    assigned_reviewer = v.assigned_reviewer_rel
    storage_name = (v.report_file or '').split('/')[-1] or ''
    customer_name, title = version_context(v.entity_type, v.entity_id)
    approved = v.review_status == REVIEW_APPROVED
    return {
        'id': v.id,
        'version_no': v.version_no,
        'report_file': bool(v.report_file),
        'report_name': report_display_name(v.entity_type, customer_name, title,
                                           storage_name, v.version_no, approved),
        'content': parse_json(v.content_json, {}, 'submission_versions.content_json'),
        'submitted_by_name': (submitter.realname or submitter.username) if submitter else '',
        'submitted_at': v.submitted_at.strftime('%Y-%m-%d %H:%M') if v.submitted_at else '',
        'review_status': v.review_status or '',
        'assigned_reviewer_id': v.assigned_reviewer_id,
        'assigned_reviewer_name': (
            assigned_reviewer.realname or assigned_reviewer.username
        ) if assigned_reviewer else '',
        'reviewed_by_name': (reviewer.realname or reviewer.username) if reviewer else '',
        'reviewed_at': v.reviewed_at.strftime('%Y-%m-%d %H:%M') if v.reviewed_at else '',
        'review_comment': v.review_comment or '',
        'revision_requirements': v.revision_requirements or '',
        'checklist': parse_json(v.review_checklist_json, {}, 'submission_versions.review_checklist_json'),
    }
