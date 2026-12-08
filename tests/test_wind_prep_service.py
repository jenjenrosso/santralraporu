"""
Unit tests for services.wind_prep_service
"""

import pandas as pd
import numpy as np
import pytest
from services.wind_prep_service import get_sector_angle, prepare_wind_scada_data

def test_get_sector_angle():
    sector_angles = np.linspace(0, 337.5, 16)
    assert get_sector_angle(0, sector_angles) == 0.0
    assert get_sector_angle(10, sector_angles) == 0.0
    assert get_sector_angle(25, sector_angles) == 22.5
    # Eksik yön Kuzey (0.0) uydurulmaz; NaN korunur ve sektör agregasyonundan
    # hariç tutulur (M6 düzeltmesi, 09.12.2026 kullanıcı onaylı).
    assert np.isnan(get_sector_angle(np.nan, sector_angles))

def test_prepare_wind_scada_data_basic():
    dates = pd.date_range("2026-01-01 00:00", periods=6, freq="10min")
    df = pd.DataFrame({
        'PCTimeStamp': dates,
        'Turbine': ['T01'] * 6,
        'Active Power': [100.0, 200.0, 300.0, 400.0, 500.0, 600.0],
        'WindSpeed': [5.0, 6.0, 7.0, 8.0, 9.0, 10.0],
        'WindDir Absolute': [0, 45, 90, 180, 270, 350],
        'Ambient Temp': [12.0, 12.5, 13.0, 13.5, 14.0, 14.5]
    })

    (
        df_out, time_col, p_col, w_col, dir_col, temp_col,
        min_date, max_date, min_t, max_t, imp_dir, imp_temp
    ) = prepare_wind_scada_data(df, "Test Plant", use_curt=False)

    assert time_col == 'PCTimeStamp'
    assert 'Sector_Angle' in df_out.columns
    assert len(df_out) == 6
    assert min_t <= 12.0
    assert max_t >= 14.0
