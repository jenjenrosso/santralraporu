"""Faz 1: EPİAŞ Saatlik PTF (USD) + finansal kayıp testleri. data/'ya yazmaz, canlı HTTP yapmaz."""
import pandas as pd

from utils import role_manager as rm
from calculators import financial_loss as fl
from services import ptf_service as ptf


def test_can_view_financial_ptf_only_owner_and_all_plants_managers():
    assert rm.can_view_financial_ptf(role="İşletme Teknisyeni", user_plant="9 - Saros WPP", username="mskaraoglu") is True
    assert rm.can_view_financial_ptf(role="İşletme Teknisyeni", user_plant="2 - Bandirma WPP", username="MSKARAOGLU") is True
    for r in [
        "Sistem Yöneticisi",
        "Enerji Santralleri Genel Müdür Yardımcısı",
        "Santraller İşletme Müdürü",
        "Santraller İş Zekası ve Bölge Müdürü",
    ]:
        assert rm.can_view_financial_ptf(role=r, user_plant="9 - Saros WPP", username="yonetici1") is True
    # Tek sahalılar kesinlikle False
    assert rm.can_view_financial_ptf(role="İşletme Teknisyeni", user_plant="9 - Saros WPP", username="teknisyen1") is False
    assert rm.can_view_financial_ptf(role="Mühendis", user_plant="2 - Bandirma WPP", username="muhendis1") is False
    assert rm.can_view_financial_ptf(role="Santral Yöneticisi", user_plant="9 - Saros WPP", username="yonetici2") is False
    # Boş/anonim fail-closed
    assert rm.can_view_financial_ptf(role="", user_plant="", username="") is False
    assert rm.can_view_financial_ptf(role="İşletme Teknisyeni", user_plant="", username="") is False
    # "Tümü" ancak geçerli kullanıcı varken açılır; boş kullanıcıda kapalı
    assert rm.can_view_financial_ptf(role="İşletme Teknisyeni", user_plant="Tümü", username="kullanici1") is True
    assert rm.can_view_financial_ptf(role="", user_plant="Tümü", username="") is False


def test_compute_event_ptf_loss_usd_hourly_exact_prefix_sum():
    df_ptf = pd.DataFrame({
        "ts": pd.to_datetime(["2026-01-10 00:00", "2026-01-10 01:00", "2026-01-10 02:00"]),
        "price_try": [1000.0, 1400.0, 1800.0],
        "price_usd": [50.0, 70.0, 90.0],
        "price_eur": [45.0, 63.0, 81.0],
    })
    df_ev = pd.DataFrame([{
        "Time from": pd.Timestamp("2026-01-10 00:15"),
        "Time to": pd.Timestamp("2026-01-10 02:45"),
        "loss": 10.0,
    }])
    out = fl.compute_event_ptf_loss_usd(df_ev, df_ptf, "loss")
    assert abs(float(out.loc[0, "PTF_USD_Per_MWh"]) - 70.0) < 1e-9
    assert abs(float(out.loc[0, "PTF_Loss_USD"]) - 700.0) < 1e-9
    assert abs(float(out.loc[0, "PTF_Coverage_Pct"]) - 100.0) < 1e-9

    # Kısmi PTF: 3 saatlik aralıkta 2 saat mevcut
    df_ptf2 = pd.DataFrame({
        "ts": pd.to_datetime(["2026-01-10 00:00", "2026-01-10 02:00"]),
        "price_try": [1000.0, 1800.0],
        "price_usd": [50.0, 90.0],
        "price_eur": [45.0, 81.0],
    })
    out2 = fl.compute_event_ptf_loss_usd(df_ev, df_ptf2, "loss")
    assert abs(float(out2.loc[0, "PTF_USD_Per_MWh"]) - 70.0) < 1e-9
    assert abs(float(out2.loc[0, "PTF_Coverage_Pct"]) - (2 / 3 * 100.0)) < 1e-9

    # Hiç PTF yok: 0 uydurma, NaN + %0
    df_ev3 = pd.DataFrame([{
        "Time from": pd.Timestamp("2025-01-01 00:00"),
        "Time to": pd.Timestamp("2025-01-01 02:00"),
        "loss": 5.0,
    }])
    out3 = fl.compute_event_ptf_loss_usd(df_ev3, df_ptf, "loss")
    assert pd.isna(out3.loc[0, "PTF_USD_Per_MWh"])
    assert pd.isna(out3.loc[0, "PTF_Loss_USD"])
    assert float(out3.loc[0, "PTF_Coverage_Pct"]) == 0.0


def test_compute_daily_mwh_ptf_usd_weights_each_day_correctly():
    df_daily = pd.DataFrame({
        "Date": [pd.Timestamp("2026-03-01").date(), pd.Timestamp("2026-03-02").date()],
        "Prod_MWh": [100.0, 200.0],
    })
    df_ptf = pd.DataFrame({
        "ts": pd.to_datetime([
            "2026-03-01 00:00", "2026-03-01 12:00",
            "2026-03-02 00:00", "2026-03-02 12:00",
        ]),
        "price_try": [1000.0, 1000.0, 1600.0, 1600.0],
        "price_usd": [50.0, 50.0, 80.0, 80.0],
        "price_eur": [45.0, 45.0, 72.0, 72.0],
    })
    info = fl.compute_daily_mwh_ptf_usd(df_daily, df_ptf, "Prod_MWh", date_col="Date")
    assert abs(float(info["usd"]) - 21000.0) < 1e-6
    assert abs(float(info["avg_ptf_usd"]) - 70.0) < 1e-9
    assert abs(float(info["coverage_pct"]) - 100.0) < 1e-9
    assert info["method"] == "Günlük EPİAŞ PTF (USD)"
    # Kapsam %0 ise usd None (0 uydurma)
    info2 = fl.compute_daily_mwh_ptf_usd(df_daily, pd.DataFrame(columns=["ts", "price_try", "price_usd", "price_eur"]), "Prod_MWh")
    assert info2["usd"] is None
    assert info2["avg_ptf_usd"] is None
    assert info2["coverage_pct"] == 0.0


def test_ptf_badge_html_escaping_and_missing_data_honesty():
    info = {"usd": 700.0, "avg_ptf_usd": 70.0, "coverage_pct": 100.0, "mwh_total": 10.0, "method": "Günlük EPİAŞ PTF (USD)"}
    html_out = fl.build_ptf_card_badge_html("<script>alert(1)</script>", 10.0, info)
    assert "<details class='ptf-badge'>" in html_out
    assert "$" in html_out
    assert "<script>" not in html_out
    assert "&lt;script&gt;" in html_out
    assert fl.format_usd(1234567.0) == "$1,234,567"
    assert fl.format_usd(452.5) == "$452.5"
    assert fl.format_usd(None) == "—"
    missing = fl.build_ptf_card_badge_html("Kayıp", 5.0, {"usd": None, "avg_ptf_usd": None, "coverage_pct": 0.0, "method": "X"})
    assert "$0" not in missing
    assert "PTF verisi henüz yüklenmedi" in missing


def test_ptf_service_chunk_parser_handles_epias_payload(monkeypatch, tmp_path):
    payload = {
        "items": [
            {"date": "2026-01-10", "hour": "00:00", "price": 1000.0, "priceUsd": 50.0, "priceEur": 45.0},
            {"date": "2026-01-10", "hour": "01:00", "price": 1400.0, "priceUsd": 70.0, "priceEur": 63.0},
            {"date": "2026-01-10", "hour": "02:00", "price": 1800.0, "priceUsd": 90.0, "priceEur": 81.0},
        ]
    }

    class _Resp:
        status_code = 200

        def json(self):
            return payload

    class _Sess:
        def __init__(self):
            self.calls = []

        def post(self, url, headers=None, json=None, timeout=None):
            self.calls.append({"url": url, "headers": headers, "json": json})
            assert url == ptf.PTF_MCP_URL
            assert (headers or {}).get("TGT") == "TGT123"
            assert "startDate" in (json or {}) and "endDate" in (json or {})
            return _Resp()

    class _Client:
        def __init__(self):
            self.session = _Sess()

        def get_tgt(self, force_refresh=False):
            return "TGT123"

    import datetime as _dt

    df = ptf.fetch_ptf_chunk(_Client(), _dt.date(2026, 1, 10), _dt.date(2026, 1, 10))
    assert list(df.columns) == ["ts", "price_try", "price_usd", "price_eur"]
    assert len(df) == 3
    assert str(df["ts"].iloc[0]) == "2026-01-10 00:00:00"
    assert abs(float(df["price_usd"].iloc[1]) - 70.0) < 1e-9

    # Artımsal dedup: aynı blok iki kez uygulanınca satır sayısı artmaz
    monkeypatch.setattr(ptf, "_ptf_path", lambda: tmp_path / "epias_ptf_hourly.parquet")
    monkeypatch.setattr(ptf, "fetch_ptf_chunk", lambda client, s, e: df)
    monkeypatch.setattr("services.epias_service.EpiasClient", lambda *a, **k: _Client())

    r1 = ptf.update_ptf_incremental(default_start_year=2026)
    assert int(r1["total_rows"]) == 3
    p1 = tmp_path / "epias_ptf_hourly.parquet"
    assert p1.exists()
    r2 = ptf.update_ptf_incremental(default_start_year=2026)
    assert int(r2["total_rows"]) == 3
    assert int(r2["rows_added"]) == 0


def test_ptf_live_24h_payload_no_hour_shift():
    import datetime as _dt

    _usd_by_hour = {
        0: 9.99, 1: 7.67, 2: 6.10, 3: 5.20, 4: 5.55, 5: 8.40,
        6: 15.30, 7: 28.75, 8: 42.10, 9: 55.60, 10: 61.25, 11: 64.80,
        12: 58.20, 13: 52.10, 14: 48.90, 15: 47.50, 16: 49.80,
        17: 58.90, 18: 72.40, 19: 85.10, 20: 91.30, 21: 94.75,
        22: 96.20, 23: 98.62,
    }
    payload = {
        "items": [
            {"date": "2026-06-01T00:00:00+03:00", "hour": f"{h:02d}:00",
             "price": 1000.0 + h, "priceUsd": _usd_by_hour[h], "priceEur": 8.0}
            for h in range(24)
        ]
    }

    class _Resp:
        status_code = 200

        def json(self):
            return payload

    class _Sess:
        def post(self, url, headers=None, json=None, timeout=None):
            return _Resp()

    class _Client:
        def __init__(self):
            self.session = _Sess()

        def get_tgt(self, force_refresh=False):
            return "TGT123"

    df = ptf.fetch_ptf_chunk(_Client(), _dt.date(2026, 6, 1), _dt.date(2026, 6, 1))
    assert len(df) == 24, f"beklenen 24 saat, gelen {len(df)}"
    assert str(df["ts"].iloc[0]) == "2026-06-01 00:00:00"
    assert abs(float(df.loc[df["ts"] == "2026-06-01 00:00:00", "price_usd"].iloc[0]) - 9.99) < 1e-9
    assert abs(float(df.loc[df["ts"] == "2026-06-01 01:00:00", "price_usd"].iloc[0]) - 7.67) < 1e-9
    assert abs(float(df.loc[df["ts"] == "2026-06-01 23:00:00", "price_usd"].iloc[0]) - 98.62) < 1e-9
    assert df["ts"].nunique() == 24


def test_ptf_zero_mwh_honesty_shows_zero_not_missing():
    df_daily = pd.DataFrame({
        "Date": [pd.Timestamp("2026-03-01").date(), pd.Timestamp("2026-03-02").date()],
        "Loss_MWh": [0.0, 0.0],
    })
    df_ptf = pd.DataFrame({
        "ts": pd.to_datetime(["2026-03-01 00:00", "2026-03-02 12:00"]),
        "price_try": [1000.0, 1600.0],
        "price_usd": [50.0, 80.0],
        "price_eur": [45.0, 72.0],
    })
    info = fl.compute_daily_mwh_ptf_usd(df_daily, df_ptf, "Loss_MWh", date_col="Date")
    assert info["usd"] == 0.0
    assert info["avg_ptf_usd"] is not None
    assert info["coverage_pct"] > 0
    import datetime as _dt2

    pinfo = fl.compute_period_ptf_usd(0.0, df_ptf, _dt2.date(2026, 3, 1), _dt2.date(2026, 3, 2))
    assert pinfo["usd"] == 0.0
    assert pinfo["avg_ptf_usd"] is not None
    assert pinfo["coverage_pct"] > 0
    badge = fl.build_ptf_card_badge_html("Majör Hasar Kaybı", 0.0, info)
    assert "$0" in badge
    assert "PTF verisi henüz yüklenmedi" not in badge


def test_ptf_wiring_respects_permission_guard():
    for path in [
        "views/yonetici_ozeti/overview_widgets.py",
        "views/3_Ariza_ve_Durus_Analizi.py",
        "views/components/major_downtime_charts.py",
    ]:
        src = open(path, encoding="utf-8").read()
        assert "can_view_financial_ptf" in src, f"{path}: guard yok"
    ov = open("views/yonetici_ozeti/overview_widgets.py", encoding="utf-8").read()
    assert "badge_html" in ov
    th = open("ui/styles/theme.py", encoding="utf-8").read()
    assert "badge_html" in th
    assert "ptf-badge" in th


def test_format_ptf_update_modal_payload_success_and_error():
    ok_res = {
        "ok": True, "updated": True, "rows_added": 5, "total_rows": 100,
        "min_ts": "2020-01-01 00:00:00", "max_ts": "2026-12-10 23:00:00",
        "fetched_from": "2020-01-01", "fetched_to": "2026-12-10",
        "message": "PTF güncellendi.",
    }
    stt, ttl, det = ptf.format_ptf_update_modal_payload(ok_res)
    assert stt == "success"
    assert "01.01.2020" in det and "10.12.2026" in det
    assert "veritabanına kaydedilmiştir" in det
    same_res = dict(ok_res, rows_added=0)
    stt2, ttl2, _ = ptf.format_ptf_update_modal_payload(same_res)
    assert stt2 == "success"
    assert ttl2 == "PTF ve Kur Verileri Güncel"
    err_res = {"ok": False, "rows_added": 0, "total_rows": 0, "message": "bağlantı koptu"}
    stt3, ttl3, det3 = ptf.format_ptf_update_modal_payload(err_res)
    assert stt3 == "error"
    assert ttl3 == "PTF ve Kur Verileri Çekilemedi"
    assert "bağlantı koptu" in det3


def test_ptf_overlay_and_persistent_modal_wired():
    ov = open("views/yonetici_ozeti/overview_widgets.py", encoding="utf-8").read()
    assert "render_upload_overlay" in ov
    assert "set_action_result_modal" in ov
    assert "render_pending_action_result_modal" in ov
    assert '"_ptf_fetch_modal_result"' in ov or "'_ptf_fetch_modal_result'" in ov
    ep = open("views_isletme/6_Epias_Gerceklesen_Uretim.py", encoding="utf-8").read()
    assert "render_upload_overlay" in ep
    assert '"_ptf_fetch_modal_result"' in ep or "'_ptf_fetch_modal_result'" in ep


def test_pie_ptf_hover_uses_hovertext_not_pie_customdata():
    # Plotly Pie, 2D custom_data'yı dilim başına sarar -> %{customdata[1]} undefined
    # kalır ve ekranda rakamsız "$" görünür. Pastalarda 1D hovertext kullanılır.
    # (Bar/waterfall trace'lerindeki endeksli customdata kullanımı etkilenmez.)
    for path in [
        "views/3_Ariza_ve_Durus_Analizi.py",
        "views/yonetici_ozeti/overview_widgets.py",
        "views/yonetici_ozeti/charts_and_tables.py",
    ]:
        src = open(path, encoding="utf-8").read()
        assert "PTF Kaybı: <b>$%{customdata[1]:,.0f}</b>" not in src, f"{path}: pasta customdata[1] kalmış"
        assert "PTF Karşılığı: <b>$%{customdata:,.0f}</b>" not in src, f"{path}: pasta customdata kalmış"
        assert 'hovertemplate="%{hovertext}<extra></extra>"' in src, f"{path}: hovertext deseni yok"


def test_chief_technician_views_own_plant_ptf_only_and_cannot_update_global():
    chief = {"role": "Şef Teknisyen", "user_plant": "9 - Saros WPP", "username": "saros_sef"}
    # Saha izolasyonu korunur: başka sahayı göremez.
    assert rm.has_all_plants_access(chief["role"], chief["user_plant"]) is False
    assert rm.is_plant_authorized("2 - Bandirma WPP", chief["role"], chief["user_plant"]) is False
    # Kendi sahasının PTF'sini görür, başkasınınkini göremez.
    assert rm.can_view_financial_ptf(plant_id="9 - Saros WPP", **chief) is True
    assert rm.can_view_financial_ptf(plant_id="2 - Bandirma WPP", **chief) is False
    # Global EPİAŞ çekim butonunu göremez.
    assert rm.can_update_financial_ptf(chief["role"], chief["user_plant"], chief["username"]) is False
    # Diğer tek sahalı roller PTF'yi göremez.
    for r in ["Saha Teknisyeni", "İşletme Teknisyeni", "Teknisyen", "Operatör", "Mühendis"]:
        assert rm.can_view_financial_ptf(role=r, user_plant="9 - Saros WPP", username="teknisyen1") is False
        assert rm.can_view_financial_ptf(role=r, user_plant="9 - Saros WPP", username="teknisyen1", plant_id="9 - Saros WPP") is False
    # Boş/anonim fail-closed.
    assert rm.can_view_financial_ptf(role="", user_plant="", username="") is False
