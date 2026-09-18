"""Versioned manually verified read-command sheets, never executable scripts."""
import re
from datetime import datetime
from models import db, DeviceCommandProfile, AuditLog
from services.base import ServiceError, transaction
from utils.json_fields import parse_json, dumps_json
from utils.permission import has_permission
from domain_metadata.command_profiles import CAPTURE_CATEGORIES, PROFILE_TEXT_FIELDS


def _publisher(user):
    if not has_permission('inspection:profile:publish', user):
        raise ServiceError('无命令库发布权限', 403)


def serialize(row):
    return dict(id=row.id, parent_id=row.parent_id, name=row.name, vendor=row.vendor,
        model=row.model, firmware=row.firmware, manual_source=row.manual_source,
        validation_note=row.validation_note, baud_rate=row.baud_rate, encoding=row.encoding,
        commands=parse_json(row.commands_json, default=[]),
        published=bool(row.published_at), disabled=bool(row.disabled_at))


def list_profiles(user):
    query = DeviceCommandProfile.query
    if not has_permission('inspection:profile:publish', user):
        query = query.filter(DeviceCommandProfile.published_at.isnot(None),
                             DeviceCommandProfile.disabled_at.is_(None))
    return [serialize(row) for row in query.order_by(DeviceCommandProfile.id.desc()).limit(500)]


def _audit(user, row, action):
    db.session.add(AuditLog(user_id=user.id, username=user.username, action=action,
        target_type='command_profile', target_id=row.id,
        detail=f'{row.name}；版本ID={row.id}；{row.model} / {row.firmware}'))


@transaction
def create_profile(data, user):
    _publisher(user)
    if not isinstance(data, dict):
        raise ServiceError('命令单格式无效', 400)
    values = {}
    for field in PROFILE_TEXT_FIELDS:
        key, limit = field['key'], field['max']
        value = data.get(key, '')
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            raise ServiceError(f'{field["label"]} 必填，长度不能超过 {limit}', 400)
        values[key] = value.strip()
    commands = data.get('commands')
    if not isinstance(commands, list) or not 1 <= len(commands) <= 100:
        raise ServiceError('请配置1至100条规范命令', 400)
    normalized = []
    for item in commands:
        if (not isinstance(item, dict) or not isinstance(item.get('category'), str)
                or item['category'] not in CAPTURE_CATEGORIES):
            raise ServiceError('资料分类无效', 400)
        command, label = item.get('command'), item.get('label')
        if (not isinstance(command, str) or not re.fullmatch(r'(show|display) [a-zA-Z0-9][a-zA-Z0-9 .:/_-]{0,180}', command)
                or re.search(r'\b(tech|technical|diagnostic|debug|reset|clear|save|redirect)\b', command, re.I)):
            raise ServiceError('仅允许有界的单条show/display只读查询，不接受诊断脚本或输出重定向', 400)
        if not isinstance(label, str) or not label.strip() or len(label) > 128:
            raise ServiceError('命令名称必填且不超过128字', 400)
        subtype = item.get('subtype', '')
        if subtype not in ('', 'running', 'startup') or (item['category'] == 'config' and not subtype):
            raise ServiceError('配置命令必须区分运行配置或启动配置', 400)
        normalized.append(dict(category=item['category'], label=label.strip(),
                               command=command, subtype=subtype))
    if type(data.get('baud_rate')) is not int or data['baud_rate'] not in (9600, 19200, 38400, 57600, 115200):
        raise ServiceError('串口波特率无效', 400)
    if data.get('encoding') not in ('utf-8', 'gb18030'):
        raise ServiceError('串口编码无效', 400)
    parent_id = data.get('parent_id')
    if parent_id is not None and (type(parent_id) is not int or not db.session.get(DeviceCommandProfile, parent_id)):
        raise ServiceError('来源版本不存在', 400)
    row = DeviceCommandProfile(**values, parent_id=parent_id,
        baud_rate=data['baud_rate'], encoding=data['encoding'],
        commands_json=dumps_json(normalized), author_id=user.id)
    db.session.add(row)
    db.session.flush()
    _audit(user, row, 'command-profile:create')
    return serialize(row)


@transaction
def publish_profile(profile_id, user, disable=False):
    _publisher(user)
    row = DeviceCommandProfile.query.filter_by(id=profile_id).with_for_update().first()
    if not row:
        raise ServiceError('命令单不存在', 404)
    if disable:
        if not row.disabled_at:
            row.disabled_at = datetime.utcnow()
            _audit(user, row, 'command-profile:disable')
    elif row.disabled_at:
        raise ServiceError('停用版本不能重新发布，请复制为新版本', 409)
    elif not row.published_at:
        row.published_at, row.published_by = datetime.utcnow(), user.id
        _audit(user, row, 'command-profile:publish')
    return serialize(row)
