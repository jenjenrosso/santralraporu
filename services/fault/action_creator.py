"""
Anomali Kaynakli Aksiyon Kart Uretim Modulu (Action Creator)
Borusan EnBW Enerji — Ruzgar Santrali Isletme Platformu

Bu modul; tespit edilen veya manuel girilen anomalilerden standart semaya
ve ACID veri tabani garantisine sahip acik aksiyon karti olusturur.
"""

import logging
from typing import List, Dict, Any, Optional, Union
from datetime import datetime

logger = logging.getLogger(__name__)


def create_fault_action_item(
    plant: str,
    turbines: List[str],
    anomaly_type: str,
    subject: str,
    recipients: List[str],
    cc_list: Optional[List[str]] = None,
    created_by: str = "Sistem",
    impact_mwh: float = 0.0,
    deviation_desc: str = "",
    notes: str = "",
    analysis_period: str = "",
    initial_reminder_days: int = 7,
    split_by_turbine: bool = False,
    per_turbine_details: Optional[List[Dict[str, Any]]] = None,
    target_company: Optional[str] = None
) -> Union[Dict[str, Any], List[Dict[str, Any]]]:
    """
    Anomali bildirimi kaynakli yeni bir aksiyon karti olusturur.
    utils.action_tracker.create_action servisine guvenli delege eder.
    """
    from utils.action_tracker import create_action, load_actions, save_actions

    clean_recipients = list(dict.fromkeys([r.strip() for r in recipients if r and r.strip()]))
    clean_cc = list(dict.fromkeys([c.strip() for c in (cc_list or []) if c and c.strip()]))

    new_action = create_action(
        plant=plant,
        turbines=turbines,
        anomaly_type=anomaly_type,
        subject=subject,
        recipients=clean_recipients,
        cc_list=clean_cc,
        created_by=created_by,
        impact_mwh=float(impact_mwh),
        deviation_desc=deviation_desc,
        notes=notes,
        analysis_period=analysis_period or datetime.now().strftime("%d.%m.%Y"),
        initial_reminder_days=initial_reminder_days,
        split_by_turbine=split_by_turbine,
        per_turbine_details=per_turbine_details
    )

    # Eger ozel hedef firma (OEM vb.) verilmisse aksiyon kaydinda guncelle
    if target_company:
        actions = load_actions()
        updated = False
        target_ids = {a['id'] for a in (new_action if isinstance(new_action, list) else [new_action]) if 'id' in a}
        for a in actions:
            if a.get('id') in target_ids:
                a['target_company'] = target_company
                updated = True
        if updated:
            save_actions(actions)
            if isinstance(new_action, list):
                for item in new_action:
                    item['target_company'] = target_company
            elif isinstance(new_action, dict):
                new_action['target_company'] = target_company
    
    logger.info(f"Anomali aksiyon karti olusturuldu: {plant} - {anomaly_type} ({len(turbines)} turbin)")
    return new_action
