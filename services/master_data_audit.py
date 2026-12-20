"""
Ana Veri Denetimi (Master Data Audit) — SALT-OKUNUR.

Dort kaynagi karsilastirir, YAZMAZ:
  1. config/plant_registry.yaml   (zengin santral konfigurasyonu)
  2. data/ortak/plants.json       (turbin envanteri)
  3. data/ortak/turbine_metadata.json (koordinat/rakim)
  4. data/ortak/power_curves.parquet + pc_mapping.parquet (egriler)
  + data/santraller/<slug>/ dosya varligi
  + company.yaml varsayilan santral

Guc-egrisi nokta kurallari domain/power_curve_rules.py ile TEK kaynaktan gelir
(validate_power_curve_points). Onceden kurulum_kiti/kur_firma.py'den okunuyordu.
"""
import json
import logging

from loaders.metadata_loader import canonical_turbine_code

logger = logging.getLogger(__name__)

SEVIYE_HATA = "Hata"
SEVIYE_UYARI = "Uyari"
SEVIYE_BILGI = "Bilgi"


def _bulgu(seviye, alan, mesaj, detay=""):
    return {"seviye": seviye, "alan": alan, "mesaj": mesaj, "detay": detay}


def _kur_firma_egri_dogrula():
    """Tek-kural ilkesi: nokta kurallari domain.power_curve_rules'ten alinir.

    Onceden kurulum_kiti/kur_firma.py dinamik import ediliyor ve dosya yoksa
    sessizce daha zayif denetime dusuluyordu. Kural artik domain paketinde;
    import dogrudan, sessiz yedek yok.
    """
    from domain.power_curve_rules import validate_power_curve_points
    return validate_power_curve_points


def denetle(registry, plants, metadata, curves, mapping, dosya_durumu, varsayilan_santral):
    """Saf denetim: hepsi enjekte edilir, dosya okunmaz, yazma yok.

    registry: [{id, display_name, turbine_count, capacity_mw, scada_format...}]
    plants: {plant_id: {"turbines": [{name, model, capacity_mw, pc_no}]}}
    metadata: {plant_id: {turbin: {...}}}
    curves: {kod: [(ws, kw)]}
    mapping: [(plant, turbine, kod)]
    dosya_durumu: {plant_id: {"scada": bool, "event": bool, "daily": bool}}
    """
    bulgular = []

    reg_ids = {str(p.get("id", "")) for p in (registry or []) if p.get("id")}
    env_ids = set((plants or {}).keys())
    meta_ids = set((metadata or {}).keys())

    # A. Kayit kumesi farklari
    for pid in sorted(env_ids - reg_ids):
        bulgular.append(_bulgu(SEVIYE_UYARI, "Kayit Kumesi",
                               f"{pid!r} envanterde var, registry yaml'da yok.",
                               "plant_registry.yaml'a ekleyin veya envanterden cikarin."))
    for pid in sorted(reg_ids - env_ids):
        bulgular.append(_bulgu(SEVIYE_UYARI, "Kayit Kumesi",
                               f"{pid!r} registry'de var, envanterde (plants.json) yok.",
                               "Turbin listesi bos olan santral analizlere giremez."))
    for pid in sorted(meta_ids - (reg_ids | env_ids)):
        bulgular.append(_bulgu(SEVIYE_BILGI, "Kayit Kumesi",
                               f"{pid!r} yalnizca metadata'da var (koordinat artik).",
                               "Kullanilmayan koordinat kaydi; temizlenebilir."))

    # B. Sayi/kapasite tutarliligi
    for p in (registry or []):
        pid = str(p.get("id", ""))
        if not pid or pid not in env_ids:
            continue
        turbinler = ((plants[pid] or {}).get("turbines", []) or [])
        if p.get("turbine_count") not in (None, "", len(turbinler)):
            bulgular.append(_bulgu(SEVIYE_UYARI, "Sayi/Kapasite",
                                   f"{pid}: registry adet={p.get('turbine_count')}, envanter={len(turbinler)}."))
        try:
            toplam = round(sum(float(t.get("capacity_mw", 0) or 0) for t in turbinler), 2)
            if p.get("capacity_mw") not in (None, "") and abs(float(p["capacity_mw"]) - toplam) > 0.01:
                bulgular.append(_bulgu(SEVIYE_UYARI, "Sayi/Kapasite",
                                       f"{pid}: registry {p.get('capacity_mw')} MW != turbin toplami {toplam} MW."))
        except (TypeError, ValueError):
            bulgular.append(_bulgu(SEVIYE_HATA, "Sayi/Kapasite",
                                   f"{pid}: kapasite sayisal degil.", str(p.get("capacity_mw"))))

    def _canon_by_code(plant_meta, raw_names):
        """Ham türbin adlarını kanonik WTGxx koduna göre {kod: ham_ad} sözlüğüne çevirir."""
        out = {}
        for raw in raw_names:
            s = str(raw or "").strip()
            if not s:
                continue
            try:
                code = str(canonical_turbine_code(plant_meta or {}, s) or s)
            except Exception:
                code = s
            out.setdefault(code, s)
        return out

    meta_all = metadata or {}

    # C. Turbin metadata kapsami (seri-no anahtarli Saros/Pelit dahil kanonik WTGxx)
    for pid in sorted(env_ids):
        p_meta = meta_all.get(pid, {}) or {}
        env_by_code = _canon_by_code(
            p_meta,
            [t.get("name", "") for t in ((plants[pid] or {}).get("turbines", []) or [])],
        )
        meta_by_code = _canon_by_code(p_meta, list(p_meta.keys()))
        for code in sorted(set(env_by_code) - set(meta_by_code)):
            eksik = env_by_code[code]
            bulgular.append(_bulgu(SEVIYE_UYARI, "Metadata Kapsami",
                                   f"{pid}/{eksik}: envanterde var, koordinat metadata'da yok.",
                                   "Harita ve konumsal analizler bu turbini atlar."))
        for code in sorted(set(meta_by_code) - set(env_by_code)):
            fazla = meta_by_code[code]
            bulgular.append(_bulgu(SEVIYE_BILGI, "Metadata Kapsami",
                                   f"{pid}/{fazla}: metadata'da var, envanterde yok."))

    # D+E. Egri referans + nokta kurallari (tek kural: kur_firma)
    kullanilan = set()
    for pid in sorted(env_ids):
        for t in ((plants[pid] or {}).get("turbines", []) or []):
            kod = str(t.get("pc_no", "") or "").strip()
            if kod:
                kullanilan.add(kod)
            elif str(t.get("name", "")):
                bulgular.append(_bulgu(SEVIYE_UYARI, "Egri Referansi",
                                       f"{pid}/{t.get('name')}: turbin hicbir egri koduna bagli degil."))
    for kod in sorted(kullanilan - set((curves or {}).keys())):
        bulgular.append(_bulgu(SEVIYE_HATA, "Egri Referansi",
                               f"{kod!r} koda bagli turbin var ama egrinin noktasi yok.",
                               "GUC_EGRILERI'ne ekleyin; bu turbinlerin kayip hesabi sapar."))
    for kod in sorted(set((curves or {}).keys()) - kullanilan):
        bulgular.append(_bulgu(SEVIYE_BILGI, "Egri Referansi",
                               f"{kod!r} egrisini kullanan turbin yok (olu egri)."))
    dogrula = _kur_firma_egri_dogrula()
    if dogrula is not None and curves:
        try:
            ham = [(k, w, p) for k, nok in curves.items() for w, p in nok]
            dogrula(ham, "denetim")
        except Exception as ex:
            for satir in str(ex).splitlines()[:1]:
                bulgular.append(_bulgu(SEVIYE_HATA, "Egri Nokta Kurali", satir))
    # mapping capraz kontrol (pc_mapping WTGxx <-> envanter seri-no/designation kanonik eslesme)
    map_kumesi = set()
    for p, t, _ in (mapping or []):
        _pid = str(p)
        _pmeta = meta_all.get(_pid, {}) or {}
        try:
            _tcode = str(canonical_turbine_code(_pmeta, str(t)) or t)
        except Exception:
            _tcode = str(t)
        map_kumesi.add((_pid, _tcode))
    for pid in sorted(env_ids):
        _pmeta = meta_all.get(pid, {}) or {}
        for t in ((plants[pid] or {}).get("turbines", []) or []):
            ad = str(t.get("name", ""))
            if not ad:
                continue
            try:
                ad_code = str(canonical_turbine_code(_pmeta, ad) or ad)
            except Exception:
                ad_code = ad
            if (pid, ad_code) not in map_kumesi:
                bulgular.append(_bulgu(SEVIYE_UYARI, "Eslesme Tablosu",
                                       f"{pid}/{ad}: pc_mapping.parquet'te satiri yok.",
                                       "Kurulum kiti --apply ile tablo tazelenir."))

    # F. Varsayilan santral
    if varsayilan_santral and varsayilan_santral not in (reg_ids | env_ids):
        bulgular.append(_bulgu(SEVIYE_HATA, "Varsayilan Santral",
                               f"company.yaml varsayilan {varsayilan_santral!r} kayitlarda yok."))

    # G. Veri dosyalari
    for pid in sorted(reg_ids | env_ids):
        durum = (dosya_durumu or {}).get(pid, {})
        if not durum.get("scada"):
            bulgular.append(_bulgu(SEVIYE_BILGI, "Veri Dosyasi",
                                   f"{pid}: scada.parquet yok (henuz veri yuklenmemis olabilir)."))
        if durum.get("scada") and not durum.get("daily"):
            bulgular.append(_bulgu(SEVIYE_BILGI, "Veri Dosyasi",
                                   f"{pid}: SCADA var ama gunluk ozet yok (ozet kurulmamis)."))
    for pid in sorted(set((dosya_durumu or {}).keys()) - (reg_ids | env_ids)):
        if pid.lower().strip() in ("tümü", "tumu", "all", "toplam"):
            continue  # sanal toplam klasoru, yetim degil
        bulgular.append(_bulgu(SEVIYE_UYARI, "Veri Dosyasi",
                               f"{pid!r} klasoru kayitlarda yok (yetim veri klasoru)."))

    return bulgular


def veriyi_yukle():
    """Gercek dosyalari okur (salt-okunur). Agir SCADA okunmaz, sema yeterli."""
    from config import data_paths as DP
    from config import plant_registry as PR

    registry = PR.list_plants()
    plants = {}
    try:
        plants = json.loads(DP.oku_ortak("plants.json").read_text(encoding="utf-8")) or {}
    except Exception as ex:
        logger.debug("plants.json okunamadi: %s", ex)
    metadata = {}
    try:
        metadata = json.loads(DP.oku_ortak("turbine_metadata.json").read_text(encoding="utf-8")) or {}
    except Exception as ex:
        logger.debug("turbine_metadata okunamadi: %s", ex)
    curves = {}
    try:
        import pandas as _pd
        _df = _pd.read_parquet(str(DP.oku_ortak("power_curves.parquet")),
                               columns=["Power_Curve", "Wind_Speed", "Active_Power_kW"])
        for kod, grp in _df.groupby("Power_Curve"):
            curves[str(kod)] = sorted((float(w), float(p)) for w, p in
                                      zip(grp["Wind_Speed"], grp["Active_Power_kW"]))
    except Exception as ex:
        logger.debug("power_curves okunamadi: %s", ex)
    mapping = []
    try:
        import pandas as _pd
        _dm = _pd.read_parquet(str(DP.oku_ortak("pc_mapping.parquet")))
        for r in _dm.itertuples(index=False):
            mapping.append((str(r[0]), str(r[1]), str(r[2])))
    except Exception as ex:
        logger.debug("pc_mapping okunamadi: %s", ex)

    tum_pidler = sorted({str(p.get("id")) for p in registry if p.get("id")} | set(plants.keys()))
    try:
        _kok = DP.SANTRALLER_DIR
        if _kok.is_dir():
            tum_pidler = sorted(set(tum_pidler) | {d.name for d in _kok.iterdir() if d.is_dir()})
    except Exception:
        pass
    dosya_durumu = {}
    for pid in tum_pidler:
        dosya_durumu[pid] = {
            "scada": DP.scada_path(pid).exists(),
            "event": DP.event_path(pid).exists(),
            "daily": DP.daily_path(pid).exists(),
        }
    try:
        from config.company import get_default_plant as _vdp
        varsayilan = _vdp()
    except Exception:
        varsayilan = ""
    return {"registry": registry, "plants": plants, "metadata": metadata,
            "curves": curves, "mapping": mapping,
            "dosya_durumu": dosya_durumu, "varsayilan": varsayilan}


def ozet(bulgular):
    s = {SEVIYE_HATA: 0, SEVIYE_UYARI: 0, SEVIYE_BILGI: 0}
    for b in bulgular or []:
        if b.get("seviye") in s:
            s[b["seviye"]] += 1
    return {"hata": s[SEVIYE_HATA], "uyari": s[SEVIYE_UYARI],
            "bilgi": s[SEVIYE_BILGI], "toplam": len(bulgular or [])}


def run_master_data_audit():
    v = veriyi_yukle()
    bulgular = denetle(v["registry"], v["plants"], v["metadata"], v["curves"],
                       v["mapping"], v["dosya_durumu"], v["varsayilan"])
    return {"ozet": ozet(bulgular), "bulgular": bulgular}
