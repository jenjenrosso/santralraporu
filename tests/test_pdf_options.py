"""
PDF tablo seçenekleri kilitleri (wrap + oranlı sütun + opsiyonel grafik).
Varsayılan çağrı davranışı değişmez.
"""
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from services.pdf_builder import generate_corporate_pdf


def test_wrapped_table_with_chart(tmp_path):
    img = str(tmp_path / "c.png")
    fig, ax = plt.subplots(figsize=(10, 4))
    ax.barh(["WTG01"], [300.0], color=["#dc2626"])
    fig.tight_layout()
    fig.savefig(img, dpi=100)
    plt.close(fig)
    pdf = generate_corporate_pdf(
        "T", "P", "01.01.2026",
        [{"label": "A", "val": "1", "color": "#000"}],
        ["Öncelik", "Türbin", "Hüküm", "Güven", "Dilim"],
        [["1", "WTG02", "Anemometre yanlılığı: " + "uzun metin " * 10, "Yüksek", "31764"]],
        manager_note="n", table_title="T",
        table_col_widths=[12, 20, 106, 22, 20],
        table_wrap=True,
        chart_image_path=img,
    )
    assert pdf[:5] == b"%PDF-"
    assert len(pdf) > 5000


def test_missing_chart_skipped_silently():
    pdf = generate_corporate_pdf(
        "T", "P", "01.01.2026", [], ["A", "B"], [["1", "kısa metin"]],
        chart_image_path="/yok/boyle.png",
    )
    assert pdf[:5] == b"%PDF-"
