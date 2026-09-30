"""Personal execution facts shared by existing inspection tasks and tickets."""
from datetime import datetime
from models.base import db


class ExecutionSegment(db.Model):
    __tablename__ = 'execution_segments'
    id = db.Column(db.Integer, primary_key=True)
    task_id = db.Column(db.Integer, db.ForeignKey('inspection_tasks.id'))
    ticket_id = db.Column(db.Integer, db.ForeignKey('tickets.id'))
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    user_name = db.Column(db.String(128), nullable=False)
    visit_no = db.Column(db.Integer, nullable=False)
    work_mode = db.Column(db.String(16), nullable=False)
    reason = db.Column(db.String(500), nullable=False, default='')
    # Captured only when the first personal visit follows a closed legacy task.
    legacy_timing_json = db.Column(db.Text, nullable=False, default='{}', server_default='{}')
    version = db.Column(db.Integer, nullable=False, default=0)
    # All new timestamps are UTC naive. Existing task timestamps remain Beijing.
    departed_at = db.Column(db.DateTime)
    arrived_at = db.Column(db.DateTime)
    started_at = db.Column(db.DateTime)
    ended_at = db.Column(db.DateTime)
    returned_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    __table_args__ = (
        db.CheckConstraint('(task_id IS NOT NULL AND ticket_id IS NULL) OR (task_id IS NULL AND ticket_id IS NOT NULL)', name='ck_execution_one_entity'),
        db.UniqueConstraint('task_id', 'user_id', 'visit_no', name='uq_execution_task_visit'),
        db.UniqueConstraint('ticket_id', 'user_id', 'visit_no', name='uq_execution_ticket_visit'),
        db.Index('ix_execution_user_started', 'user_id', 'started_at'),
    )


class ExecutionPhaseEvent(db.Model):
    __tablename__ = 'execution_phase_events'
    id = db.Column(db.Integer, primary_key=True)
    segment_id = db.Column(db.Integer, db.ForeignKey('execution_segments.id'), nullable=False)
    actor_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    phase = db.Column(db.String(24), nullable=False)
    occurred_at = db.Column(db.DateTime, nullable=False)
    recorded_at = db.Column(db.DateTime)
    previous_at = db.Column(db.DateTime)
    source = db.Column(db.String(16), nullable=False, default='clock', server_default='clock')
    reason = db.Column(db.String(500), nullable=False, default='', server_default='')
    request_key = db.Column(db.String(64), nullable=False)
    version = db.Column(db.Integer, nullable=False)
    __table_args__ = (
        db.UniqueConstraint('segment_id', 'request_key', name='uq_execution_request'),
        db.UniqueConstraint('segment_id', 'version', name='uq_execution_event_version'),
    )
