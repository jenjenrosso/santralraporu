"""
Unit tests for calculate_performance_metrics in utils.action_tracker
"""

import pytest
from datetime import datetime, timedelta
from utils.action_tracker import calculate_performance_metrics

def test_calculate_performance_metrics_empty():
    res = calculate_performance_metrics([])
    assert res['summary']['total_actions'] == 0
    assert res['summary']['closed_actions'] == 0
    assert res['company_metrics'] == []
    assert res['person_metrics'] == []
    assert res['bottlenecks'] == []
    assert res['detailed_records'] == []

def test_calculate_performance_metrics_mixed():
    now = datetime.now()
    created_old = (now - timedelta(days=15)).strftime('%d.%m.%Y %H:%M')
    created_recent = (now - timedelta(days=2)).strftime('%d.%m.%Y %H:%M')
    closed_date = (now - timedelta(days=12)).strftime('%d.%m.%Y %H:%M')

    actions = [
        {
            'id': 'ACT-1',
            'plant': 'Bandirma RES',
            'target_company': 'Enercon',
            'target_person': 'Ahmet Yilmaz',
            'status': 'Çözüldü',
            'created_at': created_old,
            'closure_date': closed_date, # ~3 days to close (<= 7 days SLA)
            'impact_mwh': 15.5,
            'reminder_count': 1,
            'subject': 'Inverter Fault'
        },
        {
            'id': 'ACT-2',
            'plant': 'Bandirma RES',
            'target_company': 'Enercon',
            'target_person': 'Ahmet Yilmaz',
            'status': 'Açık',
            'created_at': created_old, # 15 days old (> 7 days SLA -> overdue)
            'closure_date': None,
            'impact_mwh': 25.0,
            'reminder_count': 3,
            'subject': 'Yaw Motor Failure'
        },
        {
            'id': 'ACT-3',
            'plant': 'Canakkale RES',
            'target_company': 'Siemens',
            'target_person': 'Mehmet Kaya',
            'status': 'Açık',
            'created_at': created_recent, # 2 days old (<= 7 days SLA)
            'closure_date': None,
            'impact_mwh': 5.0,
            'reminder_count': 0,
            'subject': 'Oil Filter Warning'
        }
    ]

    res = calculate_performance_metrics(actions, sla_days=7)
    s = res['summary']

    assert s['total_actions'] == 3
    assert s['closed_actions'] == 1
    assert s['open_actions'] == 2
    assert s['global_resolution_rate'] == pytest.approx(33.3, abs=0.1)
    assert s['global_sla_rate'] == 50.0 # 1 met / (1 closed + 1 overdue open); fresh open excluded
    assert s['sla_met_count'] == 1
    assert s['sla_eval_count'] == 2
    assert s['overdue_count'] == 1
    assert s['top_risk_mwh'] == pytest.approx(30.0, abs=0.1)

    # Companies
    comps = {c['company']: c for c in res['company_metrics']}
    assert 'Enercon' in comps
    assert 'Siemens' in comps
    assert comps['Enercon']['total'] == 2
    assert comps['Enercon']['closed'] == 1
    assert comps['Enercon']['open'] == 1
    assert comps['Enercon']['saved_mwh'] == 15.5
    assert comps['Enercon']['risk_mwh'] == 25.0
    assert comps['Siemens']['total'] == 1
    assert comps['Siemens']['closed'] == 0

    # Persons
    pers = {p['person']: p for p in res['person_metrics']}
    assert 'Ahmet Yilmaz' in pers
    assert 'Mehmet Kaya' in pers

    # Bottlenecks (ACT-2 should be in bottlenecks because overdue > 10 days)
    assert len(res['bottlenecks']) >= 1
    assert res['bottlenecks'][0]['id'] == 'ACT-2'
