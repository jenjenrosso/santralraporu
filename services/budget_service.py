# -*- coding: utf-8 -*-
"""
Bütçe Hedefleri Servisi (Budget Service)
========================================
Santral bazında yıllık net üretim bütçelerini saklar ve aylık gerçekleşen
üretim profiline göre aylık bütçelere dağıtır.
"""

import json
import logging
import os
import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

try:
    from config.data_paths import oku_ortak as _dp_ortak
    BUDGET_FILE_PATH = str(_dp_ortak("budget_targets.json"))
except Exception:
    BUDGET_FILE_PATH = os.path.join(
        os.path.dirname(os.path.dirname(__file__)), "data", "budget_targets.json"
    )

# Varsayılan bütçe YOKTUR (bilerek boş): uydurma rakamlar P50 diye
# gösterilemez. Kullanıcı arayüzden girer; dosya o zaman oluşur.
# (Düzeltme notu: otomatik tohumlanan tahmini değerler kaldırıldı.)
DEFAULT_BUDGETS = {}


def load_budget_targets():
    """`data/budget_targets.json` dosyasından bütçeleri okur; yoksa tohumlar."""
    if not os.path.exists(BUDGET_FILE_PATH):
        save_budget_targets(DEFAULT_BUDGETS)
        return DEFAULT_BUDGETS.copy()
    try:
        with open(BUDGET_FILE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else DEFAULT_BUDGETS.copy()
    except Exception as e:
        logger.warning("Bütçe verisi okunamadı, varsayılanlar yüklendi: %s", e)
        return DEFAULT_BUDGETS.copy()


def save_budget_targets(data):
    """Bütçe verisini `data/budget_targets.json` dosyasına yazar."""
    try:
        os.makedirs(os.path.dirname(BUDGET_FILE_PATH), exist_ok=True)
        with open(BUDGET_FILE_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return True
    except Exception as e:
        logger.error("Bütçe verisi kaydedilemedi: %s", e)
        return False


def get_annual_budget(plant_name, year):
    """Belirli santral ve yıl için yıllık bütçe MWh değerini döndürür."""
    budgets = load_budget_targets()
    plant_b = budgets.get(plant_name, {})
    return float(plant_b.get(str(year), 0.0))


def get_monthly_budget_distribution(plant_name, year, df_daily_sub=None):
    """
    Yıllık net bütçeyi aylara dağıtır.
    
    Dağıtım Mantığı:
    ----------------
    Eğer `df_daily_sub` mevcutsa, gerçekleşen aylık üretimin yıllık toplama oranını (profil)
    kullanır. Aksi takdirde aylara eşit (1/12) dağıtır.
    
    Döndürür
    --------
    dict: { '2026-01': MWh, '2026-02': MWh, ... }, toplam_donem_butcesi_mwh
    """
    annual_mwh = get_annual_budget(plant_name, year)
    if annual_mwh <= 0:
        return {}, 0.0

    all_months = [f"{year}-{m:02d}" for m in range(1, 13)]
    monthly_budget = {}

    if df_daily_sub is not None and not df_daily_sub.empty and 'Date' in df_daily_sub.columns:
        df_c = df_daily_sub.copy()
        df_c['_dt'] = pd.to_datetime(df_c['Date'], errors='coerce')
        df_c['_m'] = df_c['_dt'].dt.strftime('%Y-%m')
        
        # Filtrelenen dönemdeki aylık üretimler
        prod_col = 'Prod_Clip_MWh' if 'Prod_Clip_MWh' in df_c.columns else 'Prod_MWh'
        m_grouped = df_c.groupby('_m')[prod_col].sum()
        total_act_mwh = m_grouped.sum()

        if total_act_mwh > 0:
            # Dönemdeki ayların profili
            for m_str, m_prod in m_grouped.items():
                ratio = m_prod / total_act_mwh
                # Yıldan döneme düşen payın aylık dağılımı
                monthly_budget[m_str] = ratio * (annual_mwh * (len(m_grouped) / 12.0))
        else:
            for m_str in all_months:
                monthly_budget[m_str] = annual_mwh / 12.0
    else:
        for m_str in all_months:
            monthly_budget[m_str] = annual_mwh / 12.0

    period_total_budget = sum(monthly_budget.values())
    return monthly_budget, period_total_budget
