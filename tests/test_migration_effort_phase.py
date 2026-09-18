"""New timing migrations must preserve pre-existing settlement values."""
import importlib
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def test_timing_migrations_repeat_without_recalculating_history(monkeypatch):
    effort = importlib.import_module('migrations.versions.b7e3c9a10562_ticket_effort_rule')
    phases = importlib.import_module('migrations.versions.c8f4d0b21673_task_phase_events')
    with sa.create_engine('sqlite://').begin() as connection:
        connection.exec_driver_sql('CREATE TABLE users (id INTEGER PRIMARY KEY)')
        connection.exec_driver_sql('CREATE TABLE inspection_tasks (id INTEGER PRIMARY KEY)')
        connection.exec_driver_sql('CREATE TABLE ticket_timing_snapshots (id INTEGER PRIMARY KEY, handling_seconds INTEGER, algorithm_version INTEGER)')
        connection.exec_driver_sql('INSERT INTO ticket_timing_snapshots VALUES (1, 18000, 1)')
        operations = Operations(MigrationContext.configure(connection))
        for migration in (effort, phases):
            monkeypatch.setattr(migration, 'op', operations)
            migration.upgrade()
            migration.upgrade()
        assert connection.exec_driver_sql('SELECT handling_seconds, algorithm_version, effort_rule FROM ticket_timing_snapshots').one() == (18000, 1, 'legacy_hours_v1')
        assert connection.exec_driver_sql('SELECT COUNT(*) FROM task_phase_events').scalar() == 0
        for migration in (phases, effort):
            migration.downgrade()
            migration.downgrade()
        assert connection.exec_driver_sql('SELECT handling_seconds FROM ticket_timing_snapshots').scalar() == 18000
