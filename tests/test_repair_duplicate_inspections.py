from datetime import date
import pytest
from sqlalchemy import text
from models import db, Customer, InspectionTask, Inspection, AuditLog
from utils.constants import TASK_PENDING, TASK_DONE, TASK_CANCELLED, REVIEW_APPROVED
from scripts.repair_duplicate_inspections_20260920 import repair


@pytest.fixture()
def duplicate_data(app):
    with app.app_context():
        for cid, name in [(5, '鹰潭市水利局'), (13, '铅山县水利局')]:
            db.session.add(Customer(id=cid, name=name))
        db.session.flush()
        for tid,cid,title,status,source,start in [
            (86,5,'鹰潭市水利局2026年第3季度巡检',TASK_DONE,'客户频率自动',date(2026,8,24)),
            (221,5,'鹰潭市水利局2026年第三季度巡检',TASK_PENDING,'客户频率自动',date(2026,7,1)),
            (222,5,'鹰潭市水利局2026年第三季度巡检',TASK_PENDING,'客户频率自动',date(2026,7,1)),
            (20,13,'铅山县水利局2026年二季度巡检',TASK_DONE,'Excel导入',date(2026,4,1)),
            (209,13,'铅山县水利局2026年第二季度巡检',TASK_PENDING,'客户频率自动',date(2026,4,1)),
        ]:
            db.session.add(InspectionTask(id=tid,customer_id=cid,title=title,status=status,source=source,
                                         planned_start=start,task_type='计划',template_category='巡检'))
        db.session.flush()
        db.session.add(Inspection(id=8,task_id=86,customer_id=5,title='审核记录',review_status=REVIEW_APPROVED))
        db.session.commit()


def test_repair_preview_apply_repeat_preserves_originals(app, duplicate_data):
    with app.app_context():
        before = AuditLog.query.count()
        assert len(repair(False)) == 3
        assert db.session.get(InspectionTask,221).status == TASK_PENDING
        repair(True)
        db.session.expire_all()
        assert [db.session.get(InspectionTask,i).status for i in (221,222,209)] == [TASK_CANCELLED]*3
        assert db.session.get(InspectionTask,86).status == TASK_DONE
        assert db.session.get(InspectionTask,86).planned_start == date(2026,8,24)
        assert db.session.get(Inspection,8).review_status == REVIEW_APPROVED
        assert AuditLog.query.count() == before+3
        assert all(row['already_repaired'] for row in repair(True))
        assert AuditLog.query.count() == before+3


def test_repair_rejects_activity_and_rolls_back_entire_batch(app, duplicate_data):
    with app.app_context():
        db.session.execute(text("UPDATE inspection_tasks SET scheduled_start='2026-09-21' WHERE id=209"))
        db.session.commit()
        with pytest.raises(AssertionError, match='activity'):
            try:
                repair(True)
            except Exception:
                db.session.rollback()
                raise
        db.session.expire_all()
        assert db.session.get(InspectionTask,221).status == TASK_PENDING
        assert db.session.get(InspectionTask,86).auto_generation_key is None
