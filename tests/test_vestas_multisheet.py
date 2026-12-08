"""Vestas çok-sekmeli 10 dakikalık SCADA okuyucu için Pitch, WindDir ve eksik-tag dayanıklılık testleri."""

import io
import pandas as pd

from loaders.event_processor import process_scada_data
from processing.scada.vestas_multisheet import (
    _canonical_metric_for_sheet,
    is_vestas_multisheet_excel,
    parse_vestas_multisheet_excel,
)
from services.ingestion_service import _coalesce_canonical_scada_columns


def _make_multisheet_bytes(sheets: dict) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        for name, df in sheets.items():
            df.to_excel(writer, sheet_name=name, index=False)
    return buf.getvalue()


def test_canonical_metric_disambiguates_pitch_winddir_and_stddev():
    assert _canonical_metric_for_sheet("wind speed") == "Ambient WindSpeed Avg."
    assert _canonical_metric_for_sheet("wind speed stddev") == "Ambient WindSpeed StdDev"
    assert _canonical_metric_for_sheet("pitch angle") == "Blades PitchAngle Avg."
    assert _canonical_metric_for_sheet("pitchangle stddev") == "Blades PitchAngle StdDev"
    assert _canonical_metric_for_sheet("winddir relative") == "Ambient WindDir Relative Avg."
    assert _canonical_metric_for_sheet("yaw misalignment") == "Ambient WindDir Relative Avg."
    assert _canonical_metric_for_sheet("winddir absolute") == "WindDir_deg"
    assert _canonical_metric_for_sheet("active power limit") == "Active power limit"
    assert _canonical_metric_for_sheet("possible power") == "Grid Production PossiblePower Avg."
    assert _canonical_metric_for_sheet("reactive power") == "Production LatestAverage Total Reactive Power Avg."
    assert _canonical_metric_for_sheet("Sayfa1", headers=["PCTimeStamp", "T01_Blades PitchAngle Avg. (1)"]) == "Blades PitchAngle Avg."
    assert _canonical_metric_for_sheet("BilinmeyenSekme", headers=["A", "B"]) is None


def test_multisheet_pitch_and_winddir_coalesce_and_preserve_columns():
    raw_bytes = _make_multisheet_bytes(
        {
            "active power": pd.DataFrame(
                {
                    "PCTimeStamp": ["2026-10-01 00:00:00", "2026-10-01 00:10:00"],
                    "T01_Power (1)": [1200.0, 1300.0],
                    "T02_Power (2)": [900.0, 950.0],
                }
            ),
            "wind speed": pd.DataFrame(
                {
                    "PCTimeStamp": ["2026-10-01 00:00:00", "2026-10-01 00:10:00"],
                    "T01_Wind (1)": [7.5, 8.0],
                    "T02_Wind (2)": [6.8, 7.1],
                }
            ),
            "wind speed stddev": pd.DataFrame(
                {
                    "PCTimeStamp": ["2026-10-01 00:00:00", "2026-10-01 00:10:00"],
                    "T01_WindStd (1)": [0.9, 1.1],
                    "T02_WindStd (2)": [0.8, 0.7],
                }
            ),
            "pitch angle": pd.DataFrame(
                {
                    "PCTimeStamp": ["2026-10-01 00:00:00", "2026-10-01 00:10:00"],
                    "T01_Pitch (1)": [-0.5, 1.2],
                    "T02_Pitch (2)": [0.1, 0.8],
                }
            ),
            "pitch stddev": pd.DataFrame(
                {
                    "PCTimeStamp": ["2026-10-01 00:00:00", "2026-10-01 00:10:00"],
                    "T01_PitchStd (1)": [0.2, 0.3],
                    "T02_PitchStd (2)": [0.1, 0.2],
                }
            ),
            "winddir relative": pd.DataFrame(
                {
                    "PCTimeStamp": ["2026-10-01 00:00:00", "2026-10-01 00:10:00"],
                    "T01_Yaw (1)": [2.5, -1.0],
                    "T02_Yaw (2)": [-3.0, -2.5],
                }
            ),
            "winddir absolute": pd.DataFrame(
                {
                    "PCTimeStamp": ["2026-10-01 00:00:00", "2026-10-01 00:10:00"],
                    "T01_Dir (1)": [210.0, 215.0],
                    "T02_Dir (2)": [208.0, 214.0],
                }
            ),
        }
    )

    assert is_vestas_multisheet_excel(raw_bytes) is True
    df_parsed, warnings = parse_vestas_multisheet_excel(raw_bytes)
    assert len(df_parsed) == 4
    assert sorted(df_parsed["Turbine"].unique().tolist()) == ["WTG01", "WTG02"]

    df_proc = _coalesce_canonical_scada_columns(process_scada_data(df_parsed, version=2))
    for col in (
        "ActivePower_kW",
        "WindSpeed_ms",
        "Ambient WindSpeed StdDev",
        "Blades PitchAngle Avg.",
        "Blades PitchAngle StdDev",
        "Ambient WindDir Relative Avg.",
        "WindDir_deg",
    ):
        assert col in df_proc.columns, f"Eksik kolon: {col}"

    w1 = df_proc[df_proc["Turbine"] == "WTG01"].sort_values("PCTimeStamp")
    assert abs(float(w1["WindSpeed_ms"].iloc[0]) - 7.5) < 1e-4
    assert abs(float(w1["Ambient WindSpeed StdDev"].iloc[0]) - 0.9) < 1e-4
    assert abs(float(w1["Blades PitchAngle Avg."].iloc[0]) - (-0.5)) < 1e-4
    assert abs(float(w1["Ambient WindDir Relative Avg."].iloc[0]) - 2.5) < 1e-4
    assert abs(float(w1["WindDir_deg"].iloc[0]) - 210.0) < 1e-4


def test_multisheet_resilient_when_tags_turbines_or_sheets_missing():
    # Sadece Pitch + WindDir Relative var (ActivePower/WindSpeed/Temp yok),
    # Pitch'te WTG01+WTG02 ve 2 zaman dilimi var, WindDir'de sadece WTG01 ve 1 dilim + bozuk değer var,
    # ayrıca boş sekme ve tanınmayan sekme içeriyor.
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        # Üst başlıklı sekme (satır 3'te PCTimeStamp)
        pd.DataFrame(
            [
                ["Vestas Export", None, None],
                [None, None, None],
                ["PCTimeStamp", "WTG01_Pitch", "WTG02_Pitch"],
                ["2026-10-01 00:00:00", 1.5, 2.0],
                ["2026-10-01 00:10:00", "BAD_NUM", 2.5],
            ]
        ).to_excel(writer, sheet_name="pitch angle", index=False, header=False)

        pd.DataFrame(
            {
                "PCTimeStamp": ["2026-10-01 00:00:00"],
                "T01_Rel (1)": [-4.0],
            }
        ).to_excel(writer, sheet_name="winddir relative", index=False)

        pd.DataFrame({"Bilgi": ["Açıklama"]}).to_excel(writer, sheet_name="Notlar", index=False)
        pd.DataFrame().to_excel(writer, sheet_name="BosSekme", index=False)
        # Türbin kolonsuz metrik sekmesi (atlamalı, patlamamalı)
        pd.DataFrame({"PCTimeStamp": ["2026-10-01 00:00:00"], "Toplam": [100.0]}).to_excel(
            writer, sheet_name="ambient temp", index=False
        )

    raw_bytes = buf.getvalue()
    assert is_vestas_multisheet_excel(raw_bytes) is True

    df_out, warnings = parse_vestas_multisheet_excel(raw_bytes)
    # WTG01 (2 dilim) + WTG02 (2 dilim) = 4 satırın hiçbiri düşmemeli
    assert len(df_out) == 4
    assert "Blades PitchAngle Avg." in df_out.columns
    assert "Ambient WindDir Relative Avg." in df_out.columns
    # Hatalı string 'BAD_NUM' ve WTG02 için eksik WindDir NaN olmalı
    w1 = df_out[df_out["Turbine"] == "WTG01"].sort_values("PCTimeStamp")
    assert pd.isna(w1["Blades PitchAngle Avg."].iloc[1])
    assert abs(float(w1["Ambient WindDir Relative Avg."].iloc[0]) - (-4.0)) < 1e-4
    assert pd.isna(w1["Ambient WindDir Relative Avg."].iloc[1])
    assert any("Notlar" in w for w in warnings)
    assert any("türbin sütunu bulunamadı" in w for w in warnings)


def test_coalesce_handles_comma_wind_direction_and_excludes_estimated_wind():
    from loaders.column_resolver import resolve_wind_speed_col

    df = pd.DataFrame(
        {
            "PCTimeStamp": ["2026-10-01 00:00:00"],
            "Turbine": ["WTG01"],
            "Wind speed, Average": [8.2],
            "Wind speed, StdDev": [0.9],
            "Wind speed estimated, Average": [7.1],
            "Wind direction relative, Average": [-2.4],
            "Wind direction absolute, Average": [195.0],
            "Temperature, Average": [18.5],
        }
    )
    assert resolve_wind_speed_col(df.columns) == "Wind speed, Average"

    out = _coalesce_canonical_scada_columns(df.copy())
    assert "WindSpeed_ms" in out.columns
    assert abs(float(out["WindSpeed_ms"].iloc[0]) - 8.2) < 1e-6
    assert "Wind speed estimated, Average" in out.columns
    assert "WindDir_deg" in out.columns
    assert abs(float(out["WindDir_deg"].iloc[0]) - 195.0) < 1e-6
    assert "Wind direction relative, Average" in out.columns
    assert abs(float(out["Wind direction relative, Average"].iloc[0]) - (-2.4)) < 1e-6
    assert "AmbientTemp_C" in out.columns
    assert abs(float(out["AmbientTemp_C"].iloc[0]) - 18.5) < 1e-6

