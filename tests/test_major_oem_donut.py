# -*- coding: utf-8 -*-
"""OEM donut tooltip sözleşmesi: customdata ASLA NaN içermez (regresyon kilidi)."""
import math

import pandas as pd

from views.components.major_downtime_charts import (
    build_oem_donut_hovertexts,
    build_oem_donut_payload,
)


def _koru_benzeri():
    rows = []
    for i in range(18):
        rows.append({
            "turbine": "WTG%02d" % ((i % 16) + 1),
            "turbine_oem": "Vestas",
            "is_derate": False,
            "duration_hours": 5.0,
            "lost_mwh": 10.0,
            "year": 2026,
        })
    return pd.DataFrame(rows)


def test_oem_donut_customdata_koru_senaryosunda_sonlu():
    df = _koru_benzeri()
    labels, values, custom = build_oem_donut_payload(df, "_count", {"Vestas": 126}, False)
    assert labels == ["Vestas"]
    assert values == [18.0]
    assert len(custom) == 1
    tot, fn, pw = custom[0]
    assert tot == 18.0
    assert fn == 126
    assert pw == 18.0 / 126
    for v in (tot, fn, pw):
        assert math.isfinite(float(v)), "tooltip NaN içermemeli"


def test_oem_donut_filo_eslesmesi_yoksa_gorunumdeki_turbin_sayisina_duser():
    df = _koru_benzeri()
    labels, values, custom = build_oem_donut_payload(df, "_count", {}, False)
    assert custom[0][1] == 16  # fleet lookup yoksa grafikteki 16 benzersiz türbin
    for v in custom[0]:
        assert math.isfinite(float(v)), "tooltip NaN içermemeli"


def test_oem_donut_nan_girdi_sizmiyor():
    df = _koru_benzeri()
    df.loc[0, "lost_mwh"] = float("nan")
    labels, values, custom = build_oem_donut_payload(df, "lost_mwh", {"Vestas": 126}, False)
    for row in custom:
        for v in row:
            assert math.isfinite(float(v)), "tooltip NaN içermemeli"
    ht = build_oem_donut_hovertexts(labels, custom, ",.1f", "MWh")
    assert len(ht) == 1 and "NaN" not in ht[0]


def test_oem_donut_hovertext_koru_senaryosu():
    """1B hovertext: Koru senaryosunda beklenen metinler, NaN yok."""
    labels, _values, custom = build_oem_donut_payload(_koru_benzeri(), "_count", {"Vestas": 126}, False)
    ht = build_oem_donut_hovertexts(labels, custom, ",.0f", "adet")
    assert len(ht) == 1
    assert "Vestas" in ht[0]
    assert "18 adet" in ht[0]
    assert "126 adet" in ht[0]
    assert "0.14" in ht[0]
    assert "NaN" not in ht[0]


def test_oem_donut_pie_hovertext_kullanir_customdata_index_yok():
    """Kaynak sözleşmesi: go.Pie bloğunda %{customdata[ geçemez, %{hovertext} kullanılır."""
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "views" / "components" / "major_downtime_charts.py").read_text(encoding="utf-8")
    i = src.find("fig_oem = go.Figure(go.Pie(")
    assert i != -1
    seg = src[i:i + 1500]
    assert "%{customdata[" not in seg
    assert "%{hovertext}" in seg
