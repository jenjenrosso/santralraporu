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
            {"date": "2026-01-10", "hour": 1, "price": 1000.0, "priceUsd": 50.0, "priceEur": 45.0},
            {"date": "2026-01-10", "hour": 2, "price": 1400.0, "priceUsd": 70.0, "priceEur": 63.0},
            {"date": "2026-01-10", "hour": "03:00", "price": 1800.0, "priceUsd": 90.0, "priceEur": 81.0},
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
