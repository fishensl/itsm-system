# -*- coding: utf-8 -*-
"""拓扑客户范围：观察模式下拉完整、写入不因空客户 404；强制模式保持严格。"""
import io
import os

import pytest

from models import Customer, Topology, User, UserPermission, db


DIAGRAM_XML = (
    '<mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/>'
    '<mxCell id="2" value="设备" vertex="1" parent="1">'
    '<mxGeometry x="10" y="10" width="80" height="40" as="geometry"/>'
    '</mxCell></root></mxGraphModel>'
)


@pytest.fixture()
def observe_mode(app):
    previous = app.config.get('CUSTOMER_SCOPE_ENFORCE')
    app.config['CUSTOMER_SCOPE_ENFORCE'] = False
    yield
    app.config['CUSTOMER_SCOPE_ENFORCE'] = previous


@pytest.fixture()
def operator_with_topology_perms(app, op_client):
    with app.app_context():
        op = User.query.filter_by(username='op').first()
        for code in ('topology:add', 'topology:edit'):
            if not UserPermission.query.filter_by(
                    user_id=op.id, permission_code=code).first():
                db.session.add(UserPermission(
                    user_id=op.id, permission_code=code, grant_type='grant'))
        db.session.commit()
    return op_client


def _seed_customers(app):
    with app.app_context():
        c1 = Customer(name='范围客户A')
        c2 = Customer(name='范围客户B')
        db.session.add_all([c1, c2])
        db.session.commit()
        return c1.id, c2.id


def _cleanup_upload(app, topology_id):
    with app.app_context():
        template = Topology.query.get(topology_id)
        if template is None or not template.file_path:
            return
        full = os.path.join(app.root_path, 'static', template.file_path)
        if os.path.isfile(full):
            os.remove(full)


def _upload(client, filename='scope.drawio', customer_id=None):
    data = {
        'topo_file': (io.BytesIO(DIAGRAM_XML.encode('utf-8')), filename),
        'topo_type': '网络拓扑图',
    }
    if customer_id is not None:
        data['customer_id'] = str(customer_id)
    return client.post('/api/topologies/upload', data=data,
                       content_type='multipart/form-data')


class TestTopologyObserveMode:
    def test_dropdowns_include_all_customers_without_touching_other_modules(
            self, operator_with_topology_perms, observe_mode, app):
        _seed_customers(app)

        dicts = operator_with_topology_perms.get('/api/topologies/dicts')
        assert dicts.status_code == 200
        names = {row['name'] for row in dicts.get_json()['data']['customers']}
        assert {'范围客户A', '范围客户B'} <= names

        meta = operator_with_topology_perms.get('/api/topologies/editor-meta')
        assert meta.status_code == 200
        body = meta.get_json()
        assert {'范围客户A', '范围客户B'} <= {row['name'] for row in body['customers']}
        assert body['can_add'] is True

        tickets = operator_with_topology_perms.get('/api/dicts/tickets').get_json()
        assert tickets['data']['customers'] == []

    def test_upload_without_customer_succeeds(self, operator_with_topology_perms,
                                              observe_mode, app):
        response = _upload(operator_with_topology_perms)
        assert response.status_code == 200
        body = response.get_json()
        assert body['code'] == 0
        tid = body['data']['id']
        try:
            with app.app_context():
                template = Topology.query.get(tid)
                assert template is not None
                assert template.customer_id is None
        finally:
            _cleanup_upload(app, tid)

    def test_upload_with_selected_customer_groups_under_customer(
            self, operator_with_topology_perms, observe_mode, app):
        c1_id, _ = _seed_customers(app)
        response = _upload(operator_with_topology_perms, customer_id=c1_id)
        assert response.status_code == 200
        body = response.get_json()
        assert body['code'] == 0
        tid = body['data']['id']
        try:
            with app.app_context():
                template = Topology.query.get(tid)
                assert template.customer_id == c1_id
            listing = operator_with_topology_perms.get('/api/topologies').get_json()
            item = next(row for row in listing['data']['items'] if row['id'] == tid)
            assert item['customer_name'] == '范围客户A'
        finally:
            _cleanup_upload(app, tid)

    def test_online_save_without_customer_succeeds(self, operator_with_topology_perms,
                                                   observe_mode, app):
        response = operator_with_topology_perms.post(
            '/topologies/api/diagram',
            json={'name': '观察期在线图', 'customer_id': None,
                  'template_type': 'network', 'diagram_xml': DIAGRAM_XML})
        assert response.status_code == 200
        body = response.get_json()
        assert body['ok'] is True
        with app.app_context():
            template = Topology.query.get(body['id'])
            assert template.customer_id is None
            assert template.source == 'draw'

    def test_import_meta_for_unassigned_upload_succeeds(
            self, operator_with_topology_perms, observe_mode, app):
        with app.app_context():
            template = Topology(name='待导入', source='upload', file_type='drawio',
                                file_path='uploads/topologies/scope-import.drawio',
                                customer_id=None)
            db.session.add(template)
            db.session.commit()
            tid = template.id

        response = operator_with_topology_perms.get(
            f'/api/topologies/editor-meta?id=0&import={tid}')
        assert response.status_code == 200
        body = response.get_json()
        assert body['import']['type'] == 'drawio'
        assert body['import']['customer_id'] is None

    def test_metadata_update_can_clear_customer(self, operator_with_topology_perms,
                                                observe_mode, app):
        c1_id, _ = _seed_customers(app)
        with app.app_context():
            template = Topology(name='待改客户', customer_id=c1_id, source='draw',
                                file_type='other', diagram_xml=DIAGRAM_XML)
            db.session.add(template)
            db.session.commit()
            tid = template.id

        response = operator_with_topology_perms.put(
            f'/api/topologies/{tid}',
            json={'name': '待改客户', 'customer_id': None})
        assert response.status_code == 200
        with app.app_context():
            assert Topology.query.get(tid).customer_id is None


class TestTopologyEnforcedMode:
    def test_enforced_mode_keeps_strict_scope(self, app, operator_with_topology_perms):
        app.config['CUSTOMER_SCOPE_ENFORCE'] = True
        try:
            c1_id, _ = _seed_customers(app)

            dicts = operator_with_topology_perms.get('/api/topologies/dicts')
            assert dicts.status_code == 200
            assert dicts.get_json()['data']['customers'] == []

            without = operator_with_topology_perms.post(
                '/topologies/api/diagram',
                json={'name': '无客户', 'customer_id': None,
                      'template_type': 'network', 'diagram_xml': DIAGRAM_XML})
            assert without.status_code == 404

            with_customer = operator_with_topology_perms.post(
                '/topologies/api/diagram',
                json={'name': '越权客户', 'customer_id': c1_id,
                      'template_type': 'network', 'diagram_xml': DIAGRAM_XML})
            assert with_customer.status_code == 404
        finally:
            app.config['CUSTOMER_SCOPE_ENFORCE'] = True
