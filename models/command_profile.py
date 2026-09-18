"""Immutable command-sheet revisions; publication records human validation."""
from datetime import datetime
from models.base import db


class DeviceCommandProfile(db.Model):
    __tablename__ = 'device_command_profiles'
    id = db.Column(db.Integer, primary_key=True)
    parent_id = db.Column(db.Integer, db.ForeignKey('device_command_profiles.id'))
    name = db.Column(db.String(128), nullable=False)
    vendor = db.Column(db.String(64), nullable=False)
    model = db.Column(db.String(128), nullable=False, index=True)
    firmware = db.Column(db.String(128), nullable=False)
    manual_source = db.Column(db.String(500), nullable=False)
    validation_note = db.Column(db.String(1000), nullable=False)
    baud_rate = db.Column(db.Integer, nullable=False, default=9600)
    encoding = db.Column(db.String(16), nullable=False, default='utf-8')
    commands_json = db.Column(db.Text, nullable=False)
    author_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    published_by = db.Column(db.Integer, db.ForeignKey('users.id'))
    published_at = db.Column(db.DateTime, index=True)
    disabled_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
