"""
Termal kamera envanter formu (Excel) uretir.

Kullanim:
    python scripts/kur_termal_envanter.py
    -> config/TERMAL_KAMERA_ENVANTER.xlsx

Form, saha ekibiyle doldurulacak ve uygulamanin termal veri modelini
(olcum / alarm / cihaz sagligi) besleyecek kaynak dosyadir.
"""

import os

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "config", "TERMAL_KAMERA_ENVANTER.xlsx")

HEADER_FILL = PatternFill("solid", fgColor="1F3864")
HEADER_FONT = Font(color="FFFFFF", bold=True, size=10)
TITLE_FONT = Font(bold=True, size=12, color="1F3864")
FILL_INPUT = PatternFill("solid", fgColor="FFF2CC")

SHEETS = [
    {
        "name": "Cihazlar",
        "title": "Termal Kamera Cihaz Envanteri",
        "note": "Her termal kamera icin bir satir. Kesif araci ile dogrulanan degerleri (marka/model) yazin.",
        "columns": [
            ("Santral", 16), ("Kamera ID / Etiket", 18), ("IP Adresi", 15), ("Marka", 14),
            ("Model", 18), ("Seri No", 16), ("Yazilim Surumu", 14), ("Montaj Noktasi", 18),
            ("Kamera Tipi", 16), ("Kanallar", 9), ("Yonetim Yazilimi", 18),
            ("Erisim Protokolu", 18), ("RTSP Akisi", 14), ("ONVIF", 9), ("Notlar", 30),
        ],
        "examples": [
            ["Bandirma", "TRM-01", "10.10.1.51", "Hikvision", "DS-2T2A2020-DE", "A1B2C3D4", "5.5.60",
             "Bakis (Bakuş)", "Radiometrik", 1, "Hikvision Client / web", "ISAPI (HTTP)", "rtsp://...", "Evet", ""],
        ],
        "dropdowns": {
            4: ["Hikvision", "Dahua", "Hanwha/Wisenet", "FLIR", "Bosch", "Axis", "Diger"],
            8: ["Bakis (Bakuş)", "Jenerator", "Disli Kutusu", "Main Bearing", "Yaw/Generator Bearing",
                "Trafo", "Kabin", "Diger"],
            9: ["Radiometrik (olcumlu)", "Sabit (yalniz goruntu)", "PtZ", "Diger"],
            12: ["ISAPI (HTTP/HTTPS)", "Dahua CGI", "Wisenet W API", "Modbus TCP", "Modbus RTU",
                 "OPC UA", "4-20 mA + DI", "CSV/Excel döküm", "Diger"],
        },
    },
    {
        "name": "Sinyaller",
        "title": "Termal Sinyal Listesi (Olcum / Alarm / Saglik)",
        "note": "Uygulamaya cekilecek her sinyal icin bir satir. 'Veri Tipi' sutunu analog/dijital ayrimini belirler.",
        "columns": [
            ("Santral", 16), ("Kamera ID", 14), ("Veri Tipi", 14), ("Sinyal Adi", 20), ("Birimi", 10),
            ("Olcum Araligi (min)", 14), ("Olcum Araligi (max)", 14), ("Alarm Esigi", 13),
            ("Erisim Yolu", 18), ("Endpoint / Tag", 30), ("Ornekleme", 13), ("Veri Tipi (Analog/Dijital)", 20),
            ("Notlar", 30),
        ],
        "examples": [
            ["Bandirma", "TRM-01", "Olcum", "Bakis Sicakligi (spot)", "C", "-40", "550", "250",
             "ISAPI (HTTP/HTTPS)", "/ISAPI/Thermal/channels/1/temperature/status", "1 dk", "Analog (4-20 mA -> dijital sayisal)", ""],
            ["Bandirma", "TRM-01", "Alarm", "Yuksek Sicaklik Alarmi", "-", "-", "-", "250",
             "ISAPI (HTTP/HTTPS)", "/ISAPI/Event/notification/alertStream", "anlik", "Dijital (0/1)", ""],
        ],
        "dropdowns": {
            3: ["Olcum", "Alarm", "Cihaz Sagligi", "Sayac (enerji vb.)", "Diger"],
            9: ["ISAPI (HTTP/HTTPS)", "Dahua CGI", "Wisenet W API", "Modbus TCP", "Modbus RTU",
                "OPC UA", "4-20 mA + DI", "CSV/Excel döküm", "Diger"],
            12: ["Analog (4-20 mA / 0-10 V)", "Dijital (0/1)", "Dijital (sayac)", "Metin (seri)"],
        },
    },
    {
        "name": "PLC Tag Esleme",
        "title": "Termal Sinyal -> SCADA/PLC Tag Esleme",
        "note": "Termal kamera sinyali PLC uzerinden geliyorsa analog/dijital kart bilgisi ve scaling buraya yazilir.",
        "columns": [
            ("Santral", 16), ("Termal Sinyal", 22), ("PLC Tag Adi", 24), ("PLC Tipi", 18),
            ("Kart / Kanal", 18), ("4 mA Karsiligi", 14), ("20 mA Karsiligi", 14),
            ("Coefisyon", 12), ("Offset", 12), ("Dijital Esik", 14), ("Notlar", 30),
        ],
        "examples": [
            ["Bandirma", "Bakis Sicakligi (spot)", "TRM01_SPOT_TEMP", "Analog Input", "SM531 AI 4-20mA / Kanal 3",
             "0 C", "300 C", "15.0", "0", "250 C", ""],
        ],
        "dropdowns": {
            4: ["Analog Input (4-20 mA)", "Analog Input (0-10 V)", "Dijital Input (DI)", "Dijital Output (DO)",
                "Modbus Register", "OPC UA Node", "Diger"],
        },
    },
    {
        "name": "Ag Erisimi",
        "title": "Ag Erisim ve Guvenlik",
        "note": "Uygulama sunucusundan kameralara erisim icin gereken ag bilgisi.",
        "columns": [
            ("Santral", 16), ("Segment / VLAN", 18), ("Kamera IP Blogu", 20), ("Gateway", 16),
            ("Acilan Portlar", 20), ("VPN / Uzaklama", 16), ("Erisim Yetkisi", 18),
            ("Yerel Surec / Servis?", 18), ("Firewall Kurali", 24), ("Sorumlu", 18), ("Notlar", 30),
        ],
        "examples": [
            ["Bandirma", "SCADA-DMZ", "10.10.1.0/24", "10.10.1.1", "80,443,554", "VPN", "ACIL (kamera -> sunucu)",
             "Evet (ISAPI)", "TCP 443 10.10.1.51", "", ""],
        ],
        "dropdowns": {
            6: ["ACIL (kamera -> sunucu)", "ACIL (sunucu -> kamera)", "KAPALI (dosya dökümü)", "Talep edilecek"],
        },
    },
    {
        "name": "Test Sonuclari",
        "title": "Entegrasyon Test Sonuclari",
        "note": "Her sinyal icin dogrulama kaydi: fiziksel olcumle karsilastirma zorunludur.",
        "columns": [
            ("Tarih", 12), ("Santral", 16), ("Kamera ID", 14), ("Test Edilen Sinyal", 24),
            ("Beklenen", 18), ("Gerceklesen", 18), ("Sapma", 12), ("Sonuc", 10), ("Test Eden", 18), ("Notlar", 30),
        ],
        "examples": [
            ["2026-10-21", "Bandirma", "TRM-01", "Bakis Sicakligi (spot)", "42.0 C (el termometre)",
             "42.7 C", "0.7 C", "PASS", "", ""],
        ],
        "dropdowns": {
            7: ["PASS", "FAIL", "KISMI", "BEKLIYOR"],
        },
    },
]


def style_sheet(ws, spec):
    ws["A1"] = spec["title"]
    ws["A1"].font = TITLE_FONT
    ws["A2"] = spec["note"]
    ws["A2"].alignment = Alignment(wrap_text=True, vertical="top")
    ws.row_dimensions[2].height = 30
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=max(3, len(spec["columns"])))

    header_row = 4
    for idx, (name, width) in enumerate(spec["columns"], start=1):
        cell = ws.cell(row=header_row, column=idx, value=name)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
        ws.column_dimensions[get_column_letter(idx)].width = width
    ws.row_dimensions[header_row].height = 32
    ws.freeze_panes = ws.cell(row=header_row + 1, column=1)

    for r, row in enumerate(spec["examples"], start=header_row + 1):
        for c, val in enumerate(row, start=1):
            cell = ws.cell(row=r, column=c, value=val)
            cell.fill = FILL_INPUT
            cell.alignment = Alignment(wrap_text=True, vertical="top")

    for col_idx, options in spec.get("dropdowns", {}).items():
        letter = get_column_letter(col_idx)
        dv = DataValidation(type="list", formula1='"' + ",".join(options) + '"', allow_blank=True)
        ws.add_data_validation(dv)
        dv.add(f"{letter}{header_row + 1}:{letter}{header_row + 400}")

    ws.sheet_view.zoomScale = 90


def main():
    wb = Workbook()
    wb.remove(wb.active)
    for spec in SHEETS:
        ws = wb.create_sheet(spec["name"][:31])
        style_sheet(ws, spec)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    wb.save(OUT)
    print(f"Olusturuldu: {OUT}")
    print("Sayfalar:", ", ".join(s["name"] for s in SHEETS))


if __name__ == "__main__":
    main()
