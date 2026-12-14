"""
DGA (Çözünmüş Gaz Analizi) Merkezi Veri ve Kalıcılık Servisi
Borusan EnBW Enerji — Santral İşletme & Operasyon

Bu servis trafo etiket (nameplate) bilgileri, DGA yağ numuneleri,
özel limit ayarları ve denetim (audit) loglarını merkezi Parquet ve JSON
dosyalarında atomik/güvenli olarak saklar.
"""

import os
import json
import uuid
import threading
import datetime
from pathlib import Path
from typing import Dict, Any, Optional
import pandas as pd

# Proje dizinleri
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_ROOT = PROJECT_ROOT / "data"
DGA_DIR = DATA_ROOT / "dga"
DOCS_DIR = DGA_DIR / "docs"

TRANSFORMERS_FILE = DGA_DIR / "dga_transformers.parquet"
SAMPLES_FILE = DGA_DIR / "dga_samples.parquet"
AUDIT_FILE = DGA_DIR / "dga_audit.parquet"
CONFIG_FILE = DGA_DIR / "dga_config.json"

_FILE_LOCK = threading.RLock()

# Standart kolonlar
TRANSFORMER_COLS = [
    "trafo_id", "plant", "name", "brand", "trafo_type", "serial_no",
    "mfg_year", "first_energy_date", "frequency", "phases", "vector_group",
    "cooling_type", "power_kva", "voltage_hv", "voltage_lv", "current_hv",
    "current_lv", "uk_percent", "tap_min_v", "tap_nom_v", "tap_max_v",
    "oltc_tap_count", "oltc_ratio", "oltc_type", "oltc_current",
    "oltc_serial_no", "weight_oil", "weight_total", "created_by", "created_at"
]

SAMPLE_COLS = [
    "sample_id", "trafo_id", "plant", "trafo_name", "sample_date",
    "receipt_date", "analysis_date", "source", "treatment_stage", "lab",
    "lab_sample_no", "work_order", "temp_c", "h2", "ch4", "co", "co2",
    "c2h6", "c2h4", "c2h2", "o2", "n2", "h2o", "tdcg",
    "bdv_kv", "acidity_mg_koh", "ift_mn_m", "tan_delta_90c", "furan_2fal_ppb",
    "report_file", "below_dl_flags", "dl_policy", "verified",
    "created_by", "created_at", "updated_at"
]

AUDIT_COLS = ["ts", "user", "role", "action", "detail"]

COMBUSTIBLE_GASES = ["h2", "ch4", "co", "c2h6", "c2h4", "c2h2"]

# Gaz anahtarları (negatif değer kesinlikle reddedilir — P0-5).
_GAS_KEYS = frozenset(["h2", "ch4", "co", "co2", "c2h6", "c2h4", "c2h2", "o2", "n2", "h2o"])


def dga_sayi_guvenli(v, nd=None) -> float:
    """NaN taşıyamayan katmanlar (grafik, JSON, e-posta) için güvenli sayı.

    Ham parquet'te ölçülmemiş (NaN) değerler korunur; yalnızca bu yardımcı
    ile 0.0 yazılır. Boş/hatalı giriş de 0.0 olur.
    """
    try:
        f = float(v)
    except (TypeError, ValueError):
        return 0.0
    try:
        if pd.isna(f):
            return 0.0
    except Exception:
        return 0.0
    return round(f, nd) if nd is not None else f


def clear_dga_cache():
    """Hedefli DGA önbellek temizliği (tüm uygulamanın cache'ini silmez)."""
    for fn_name in ("get_transformers_df", "get_samples_df"):
        fn = globals().get(fn_name)
        if fn is not None and hasattr(fn, "clear"):
            try:
                fn.clear()
            except Exception:
                pass


def _ensure_dirs():
    DGA_DIR.mkdir(parents=True, exist_ok=True)
    DOCS_DIR.mkdir(parents=True, exist_ok=True)


def _atomic_write_parquet(df: pd.DataFrame, target_path: Path):
    """Veri kaybını ve bozulmaları önlemek için benzersiz geçici dosya ile atomik yazım."""
    _ensure_dirs()
    tmp_path = target_path.with_name(f".{target_path.stem}_{uuid.uuid4().hex[:8]}.tmp.parquet")
    try:
        df.to_parquet(tmp_path, index=False, engine="pyarrow")
        os.replace(tmp_path, target_path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


# ==============================================================================
# TRAFOLAR (TRANSFORMERS)
# ==============================================================================

from infrastructure.cache import safe_cache_data

@safe_cache_data(ttl=120, max_entries=8, show_spinner=False)
def get_transformers_df() -> pd.DataFrame:
    """Tüm trafo envanterini tek doğruluk kaynağı olan master_assets.db'den döner.
    (master_assets.db boş/erişilemezse geriye dönük uyumluluk için dga_transformers.parquet kullanılır.)"""
    try:
        from repositories import master_asset_repo as _ma_repo
        df_m = _ma_repo.list_transformers()
        if df_m is not None and not df_m.empty:
            rows = []
            for _, r in df_m.iterrows():
                mva = r.get("rated_mva")
                power_str = f"{float(mva):g} MVA" if (mva is not None and pd.notna(mva)) else ""
                yr = r.get("mfg_year")
                yr_str = str(int(round(float(yr)))) if (yr is not None and pd.notna(yr) and float(yr) > 0) else ""
                uk = r.get("uk_percent")
                uk_str = str(uk) if (uk is not None and pd.notna(uk)) else ""
                taps = r.get("oltc_taps")
                taps_str = str(int(round(float(taps)))) if (taps is not None and pd.notna(taps)) else ""
                rows.append({
                    "trafo_id": str(r.get("trafo_id") or ""),
                    "plant": str(r.get("plant_id") or ""),
                    "name": str(r.get("name") or ""),
                    "brand": str(r.get("brand") or ""),
                    "trafo_type": str(r.get("role") or ""),
                    "serial_no": str(r.get("serial_no") or ""),
                    "mfg_year": yr_str,
                    "first_energy_date": "",
                    "frequency": "50",
                    "phases": "3",
                    "vector_group": str(r.get("vector_group") or ""),
                    "cooling_type": str(r.get("cooling_type") or ""),
                    "power_kva": power_str,
                    "voltage_hv": str(r.get("voltage_kv") or ""),
                    "voltage_lv": "",
                    "current_hv": "",
                    "current_lv": "",
                    "uk_percent": uk_str,
                    "tap_min_v": "",
                    "tap_nom_v": "",
                    "tap_max_v": "",
                    "oltc_tap_count": taps_str,
                    "oltc_ratio": "",
                    "oltc_type": str(r.get("oltc_type") or ""),
                    "oltc_current": "",
                    "oltc_serial_no": "",
                    "weight_oil": "",
                    "weight_total": "",
                    "created_by": str(r.get("updated_by") or "master"),
                    "created_at": str(r.get("updated_at") or ""),
                })
            df_out = pd.DataFrame(rows)
            for col in TRANSFORMER_COLS:
                if col not in df_out.columns:
                    df_out[col] = ""
            return df_out[TRANSFORMER_COLS]
    except Exception:
        pass

    with _FILE_LOCK:
        if not TRANSFORMERS_FILE.exists():
            return pd.DataFrame(columns=TRANSFORMER_COLS)
        try:
            df = pd.read_parquet(TRANSFORMERS_FILE)
            for col in TRANSFORMER_COLS:
                if col not in df.columns:
                    df[col] = ""
            return df
        except Exception:
            return pd.DataFrame(columns=TRANSFORMER_COLS)


def upsert_transformer(data: Dict[str, Any], username: str = "sistem") -> str:
    """
    Trafoyu kaydeder veya günceller.
    Benzersizlik kuralı: (plant, name) veya seri_no (eğer doluysa).
    """
    with _FILE_LOCK:
        df = get_transformers_df()
        now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        plant = str(data.get("plant") or data.get("m_tesis") or "").strip()
        name = str(data.get("name") or data.get("m_trafo") or "").strip()
        serial = str(data.get("serial_no") or data.get("m_seri") or "").strip()

        if not name:
            raise ValueError("Trafo adı boş olamaz.")

        trafo_id = str(data.get("trafo_id") or "").strip()

        # Mevcut kaydı bul (trafo_id veya plant+name veya serial_no)
        idx_match = None
        if trafo_id and not df.empty and "trafo_id" in df.columns:
            m = df.index[df["trafo_id"] == trafo_id].tolist()
            if m:
                idx_match = m[0]

        if idx_match is None and not df.empty:
            # plant + name eşleşmesi
            m = df.index[(df["plant"].str.lower() == plant.lower()) & (df["name"].str.lower() == name.lower())].tolist()
            if m:
                idx_match = m[0]
            elif serial:
                m_ser = df.index[df["serial_no"].astype(str).str.strip() == serial].tolist()
                if m_ser:
                    idx_match = m_ser[0]

        if idx_match is not None:
            trafo_id = df.at[idx_match, "trafo_id"]
            created_at = df.at[idx_match, "created_at"]
            created_by = df.at[idx_match, "created_by"]
        else:
            if not trafo_id:
                trafo_id = str(uuid.uuid4())
            created_at = now_str
            created_by = username

        row_dict = {
            "trafo_id": trafo_id,
            "plant": plant,
            "name": name,
            "brand": str(data.get("brand") or data.get("m_marka") or ""),
            "trafo_type": str(data.get("trafo_type") or data.get("m_tip") or ""),
            "serial_no": serial,
            "mfg_year": str(data.get("mfg_year") or data.get("m_imalat") or ""),
            "first_energy_date": str(data.get("first_energy_date") or data.get("m_enerji") or ""),
            "frequency": str(data.get("frequency") or data.get("m_frekans") or "50"),
            "phases": str(data.get("phases") or data.get("m_faz") or "3"),
            "vector_group": str(data.get("vector_group") or data.get("m_baglanti") or ""),
            "cooling_type": str(data.get("cooling_type") or data.get("m_sogutma") or ""),
            "power_kva": str(data.get("power_kva") or data.get("m_guc") or ""),
            "voltage_hv": str(data.get("voltage_hv") or data.get("m_ger_yg") or ""),
            "voltage_lv": str(data.get("voltage_lv") or data.get("m_ger_ag") or ""),
            "current_hv": str(data.get("current_hv") or data.get("m_akim_yg") or ""),
            "current_lv": str(data.get("current_lv") or data.get("m_akim_ag") or ""),
            "uk_percent": str(data.get("uk_percent") or data.get("m_uk") or ""),
            "tap_min_v": str(data.get("tap_min_v") or data.get("m_poz_min") or ""),
            "tap_nom_v": str(data.get("tap_nom_v") or data.get("m_poz_nom") or ""),
            "tap_max_v": str(data.get("tap_max_v") or data.get("m_poz_max") or ""),
            "oltc_tap_count": str(data.get("oltc_tap_count") or data.get("m_kd_sayisi") or ""),
            "oltc_ratio": str(data.get("oltc_ratio") or data.get("m_kd_orani") or ""),
            "oltc_type": str(data.get("oltc_type") or data.get("m_kademe") or ""),
            "oltc_current": str(data.get("oltc_current") or data.get("m_kd_akim") or ""),
            "oltc_serial_no": str(data.get("oltc_serial_no") or data.get("m_kd_seri") or ""),
            "weight_oil": str(data.get("weight_oil") or data.get("m_ag_yag") or ""),
            "weight_total": str(data.get("weight_total") or data.get("m_ag_toplam") or ""),
            "created_by": created_by,
            "created_at": created_at
        }

        row_df = pd.DataFrame([row_dict])
        if idx_match is not None:
            for k, v in row_dict.items():
                df.at[idx_match, k] = v
        else:
            df = pd.concat([df, row_df], ignore_index=True)

        _atomic_write_parquet(df, TRANSFORMERS_FILE)
        clear_dga_cache()
        log_audit("trafo_kaydet", user=username, role="admin", detail=f"{plant} - {name} ({trafo_id})")
        return trafo_id


def delete_transformer(trafo_id: str, username: str = "sistem") -> bool:
    """Trafoyu ve varsa bağlı kayıtları siler."""
    with _FILE_LOCK:
        df = get_transformers_df()
        if df.empty or trafo_id not in df["trafo_id"].values:
            return False
        df = df[df["trafo_id"] != trafo_id].reset_index(drop=True)
        _atomic_write_parquet(df, TRANSFORMERS_FILE)
        clear_dga_cache()
        log_audit("trafo_sil", user=username, role="admin", detail=f"ID: {trafo_id}")
        return True


# ==============================================================================
# NUMUNELER (SAMPLES)
# ==============================================================================

@safe_cache_data(ttl=120, max_entries=8, show_spinner=False)
def get_samples_df(trafo_id: Optional[str] = None, plant: Optional[str] = None) -> pd.DataFrame:
    """Numuneleri filtreli veya tüm liste olarak döner."""
    with _FILE_LOCK:
        if not SAMPLES_FILE.exists():
            return pd.DataFrame(columns=SAMPLE_COLS)
        try:
            df = pd.read_parquet(SAMPLES_FILE)
            _num_cols = {
                "temp_c", "h2", "ch4", "co", "co2", "c2h6", "c2h4", "c2h2",
                "o2", "n2", "h2o", "tdcg", "bdv_kv", "acidity_mg_koh",
                "ift_mn_m", "tan_delta_90c", "furan_2fal_ppb",
            }
            for col in SAMPLE_COLS:
                if col not in df.columns:
                    df[col] = 0.0 if col in _num_cols else ""
                elif col in _num_cols:
                    # P0-5: ölçülmemiş (NaN) değerler korunur; 0.0 ile
                    # doldurulmaz. NaN taşıyamayan katmanlar
                    # dga_sayi_guvenli() kullanır.
                    df[col] = pd.to_numeric(df[col], errors="coerce")
            if trafo_id:
                df = df[df["trafo_id"] == trafo_id]
            if plant:
                df = df[df["plant"].str.lower() == plant.lower()]
            return df
        except Exception:
            return pd.DataFrame(columns=SAMPLE_COLS)


def upsert_sample(data: Dict[str, Any], username: str = "sistem") -> str:
    """
    DGA yağ numunesini kaydeder veya günceller.
    Benzersizlik: (trafo_id, lab_sample_no) veya (trafo_id, sample_date, source, treatment_stage)
    """
    with _FILE_LOCK:
        df = get_samples_df()
        now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        trafo_id = str(data.get("trafo_id") or "").strip()
        trafo_name = str(data.get("trafo_name") or data.get("m_trafo") or "").strip()
        plant = str(data.get("plant") or data.get("m_tesis") or "").strip()

        # Eğer trafo_id verilmemişse trafo adından ve tesisinden id bul
        if not trafo_id and trafo_name:
            tr_df = get_transformers_df()
            m = pd.DataFrame()
            if plant and not tr_df.empty:
                m = tr_df[(tr_df["plant"].astype(str).str.lower() == plant.lower()) & (tr_df["name"].astype(str).str.lower() == trafo_name.lower())]
            if m.empty and not tr_df.empty:
                m = tr_df[tr_df["name"].astype(str).str.lower() == trafo_name.lower()]

            if not m.empty:
                trafo_id = m.iloc[0]["trafo_id"]
                if not plant:
                    plant = m.iloc[0]["plant"]
                trafo_name = m.iloc[0]["name"]
            else:
                # Yeni trafo oluştur
                trafo_id = upsert_transformer({"name": trafo_name, "plant": plant}, username=username)

        sample_id = str(data.get("sample_id") or "").strip()
        sample_date = str(data.get("sample_date") or data.get("date") or datetime.date.today().isoformat()).strip()
        source = str(data.get("source") or "main").strip().lower()
        treatment_stage = str(data.get("treatment_stage") or "yok").strip().lower()
        dl_policy = str(data.get("dl_policy") or "zero").strip().lower()
        lab = str(data.get("lab") or data.get("m_lab") or "").strip()
        lab_sample_no = str(data.get("lab_sample_no") or "").strip()
        work_order = str(data.get("work_order") or "").strip()

        # Gaz değerlerini float olarak çek (P0-5: negatif gaz reddedilir)
        def _get_val(k):
            val = data.get(k.lower())
            if val is None and isinstance(data.get("g"), dict):
                val = data["g"].get(k.upper()) or data["g"].get(k.lower())
            if val is None:
                val = data.get("g_" + k.upper()) or data.get("g_" + k.lower())
            try:
                v = float(val)
            except (ValueError, TypeError):
                return 0.0
            if pd.notna(v) and v < 0 and k.lower() in _GAS_KEYS:
                raise ValueError(f"Negatif gaz değeri kabul edilmez: {k}={v} ppm")
            return v if (pd.notna(v) and v >= 0) else 0.0

        h2 = _get_val("h2")
        ch4 = _get_val("ch4")
        co = _get_val("co")
        co2 = _get_val("co2")
        c2h6 = _get_val("c2h6")
        c2h4 = _get_val("c2h4")
        c2h2 = _get_val("c2h2")
        o2 = _get_val("o2")
        n2 = _get_val("n2")
        h2o = _get_val("h2o")

        # TDCG her zaman gaz toplamından hesaplanır (P0-5). Dışarıdan gelen
        # tdcg değeri, gaz toplamı > 0 iken hesaplananı ezemez; yalnızca
        # gazlar boşken yedek olarak kabul edilir.
        tdcg_calc = round(h2 + ch4 + co + c2h6 + c2h4 + c2h2, 2)
        try:
            _tdcg_verilen = data.get("tdcg")
            _tdcg_verilen = None if _tdcg_verilen in (None, "") else float(_tdcg_verilen)
            if _tdcg_verilen is not None and (not pd.notna(_tdcg_verilen) or _tdcg_verilen < 0):
                _tdcg_verilen = None
        except (ValueError, TypeError):
            _tdcg_verilen = None
        if tdcg_calc > 0:
            tdcg = tdcg_calc
        elif _tdcg_verilen is not None:
            tdcg = round(_tdcg_verilen, 2)
        else:
            tdcg = 0.0

        # Eşleşen numune bul
        idx_match = None
        if sample_id and not df.empty:
            m = df.index[df["sample_id"] == sample_id].tolist()
            if m:
                idx_match = m[0]

        if idx_match is None and not df.empty:
            if lab_sample_no:
                m = df.index[(df["trafo_id"] == trafo_id) & (df["lab_sample_no"] == lab_sample_no)].tolist()
                if m:
                    idx_match = m[0]

            if idx_match is None:
                m = df.index[
                    (df["trafo_id"] == trafo_id) &
                    (df["sample_date"] == sample_date) &
                    (df["source"] == source) &
                    (df["treatment_stage"] == treatment_stage)
                ].tolist()
                if m:
                    idx_match = m[0]

        if idx_match is not None:
            sample_id = df.at[idx_match, "sample_id"]
            created_at = df.at[idx_match, "created_at"]
            created_by = df.at[idx_match, "created_by"]
        else:
            if not sample_id:
                sample_id = str(uuid.uuid4())
            created_at = now_str
            created_by = username

        row_dict = {
            "sample_id": sample_id,
            "trafo_id": trafo_id,
            "plant": plant,
            "trafo_name": trafo_name,
            "sample_date": sample_date,
            "receipt_date": str(data.get("receipt_date") or ""),
            "analysis_date": str(data.get("analysis_date") or ""),
            "source": source,
            "treatment_stage": treatment_stage,
            "lab": lab,
            "lab_sample_no": lab_sample_no,
            "work_order": work_order,
            "temp_c": float(data.get("temp_c") or 0.0),
            "h2": h2, "ch4": ch4, "co": co, "co2": co2,
            "c2h6": c2h6, "c2h4": c2h4, "c2h2": c2h2,
            "o2": o2, "n2": n2, "h2o": h2o,
            "tdcg": tdcg,
            "bdv_kv": _get_val("bdv_kv"),
            "acidity_mg_koh": _get_val("acidity_mg_koh"),
            "ift_mn_m": _get_val("ift_mn_m"),
            "tan_delta_90c": _get_val("tan_delta_90c"),
            "furan_2fal_ppb": _get_val("furan_2fal_ppb"),
            "report_file": str(data.get("report_file") or ""),
            "below_dl_flags": str(data.get("below_dl_flags") or "{}"),
            "dl_policy": dl_policy,
            # P0-5: verified açıkça verilmediyse False varsayılır; manuel/OCR
            # ayrımı çağrıcının açık onayına bırakılır (UI manuel form True verir).
            "verified": bool(data.get("verified", False)),
            "created_by": created_by,
            "created_at": created_at,
            "updated_at": now_str
        }

        row_df = pd.DataFrame([row_dict])
        if idx_match is not None:
            for k, v in row_dict.items():
                df.at[idx_match, k] = v
        else:
            df = pd.concat([df, row_df], ignore_index=True)

        for _nc in (
            "temp_c", "h2", "ch4", "co", "co2", "c2h6", "c2h4", "c2h2",
            "o2", "n2", "h2o", "tdcg", "bdv_kv", "acidity_mg_koh",
            "ift_mn_m", "tan_delta_90c", "furan_2fal_ppb",
        ):
            if _nc in df.columns:
                # P0-5: tip normalizasyonu yapılır ama NaN korunur.
                df[_nc] = pd.to_numeric(df[_nc], errors="coerce")

        _atomic_write_parquet(df, SAMPLES_FILE)
        clear_dga_cache()
        log_audit("numune_kaydet", user=username, role="user", detail=f"{trafo_name} ({sample_date}) - TDCG: {tdcg}")
        return sample_id


def delete_sample(sample_id: str, username: str = "sistem") -> bool:
    """Numuneyi siler."""
    with _FILE_LOCK:
        df = get_samples_df()
        if df.empty or sample_id not in df["sample_id"].values:
            return False
        df = df[df["sample_id"] != sample_id].reset_index(drop=True)
        _atomic_write_parquet(df, SAMPLES_FILE)
        clear_dga_cache()
        log_audit("numune_sil", user=username, role="admin", detail=f"ID: {sample_id}")
        return True


# ==============================================================================
# AUDIT & KONFİGÜRASYON
# ==============================================================================

def log_audit(action: str, user: str = "-", role: str = "-", detail: str = ""):
    """Denetim kaydını Parquet'e ekler."""
    with _FILE_LOCK:
        _ensure_dirs()
        now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        record = {
            "ts": now_str,
            "user": str(user or "-"),
            "role": str(role or "-"),
            "action": str(action),
            "detail": str(detail)
        }
        df_new = pd.DataFrame([record])
        if AUDIT_FILE.exists():
            try:
                df = pd.read_parquet(AUDIT_FILE)
                df = pd.concat([df, df_new], ignore_index=True)
                if len(df) > 5000:
                    df = df.iloc[-5000:].reset_index(drop=True)
            except Exception:
                df = df_new
        else:
            df = df_new
        _atomic_write_parquet(df, AUDIT_FILE)


def get_audit_logs() -> pd.DataFrame:
    """Denetim loglarını döner."""
    with _FILE_LOCK:
        if not AUDIT_FILE.exists():
            return pd.DataFrame(columns=AUDIT_COLS)
        try:
            return pd.read_parquet(AUDIT_FILE)
        except Exception:
            return pd.DataFrame(columns=AUDIT_COLS)


def get_dga_config() -> Dict[str, Any]:
    """Özel limitler ve DGA ayarlarını JSON'dan okur."""
    with _FILE_LOCK:
        if not CONFIG_FILE.exists():
            return {}
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}


def save_dga_config(config: Dict[str, Any], username: str = "admin"):
    """Özel limitleri kaydeder."""
    with _FILE_LOCK:
        _ensure_dirs()
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2, ensure_ascii=False)
        log_audit("limit_degisikligi", user=username, role="admin", detail="Özel limitler güncellendi.")


# ==============================================================================
# HTML STORE KÖPRÜSÜ (EXPORT JSON FOR HTML)
# ==============================================================================

def export_state_for_html(active_trafo_name: Optional[str] = None) -> Dict[str, Any]:
    """
    HTML tarafındaki `Store.get` ve sayfa yüklemesine tam uyumlu
    JSON anlık görüntüsü (snapshot) oluşturur.
    """
    tr_df = get_transformers_df()
    sm_df = get_samples_df()
    cfg = get_dga_config()
    audit_df = get_audit_logs()

    # 1. dga_trafos_v1 formatı: { "TR-1": { m_tesis: ..., m_trafo: ..., ... } }
    trafos_obj = {}
    for _, row in tr_df.iterrows():
        tname = str(row["name"]).strip()
        if not tname:
            continue
        trafos_obj[tname] = {
            "m_tesis": str(row.get("plant", "")),
            "m_trafo": tname,
            "m_marka": str(row.get("brand", "")),
            "m_tip": str(row.get("trafo_type", "")),
            "m_seri": str(row.get("serial_no", "")),
            "m_imalat": str(row.get("mfg_year", "")),
            "m_enerji": str(row.get("first_energy_date", "")),
            "m_frekans": str(row.get("frequency", "50")),
            "m_faz": str(row.get("phases", "3")),
            "m_baglanti": str(row.get("vector_group", "")),
            "m_sogutma": str(row.get("cooling_type", "")),
            "m_guc": str(row.get("power_kva", "")),
            "m_ger_yg": str(row.get("voltage_hv", "")),
            "m_ger_ag": str(row.get("voltage_lv", "")),
            "m_akim_yg": str(row.get("current_hv", "")),
            "m_akim_ag": str(row.get("current_lv", "")),
            "m_uk": str(row.get("uk_percent", "")),
            "m_poz_min": str(row.get("tap_min_v", "")),
            "m_poz_nom": str(row.get("tap_nom_v", "")),
            "m_poz_max": str(row.get("tap_max_v", "")),
            "m_kd_sayisi": str(row.get("oltc_tap_count", "")),
            "m_kd_orani": str(row.get("oltc_ratio", "")),
            "m_kademe": str(row.get("oltc_type", "")),
            "m_kd_akim": str(row.get("oltc_current", "")),
            "m_kd_seri": str(row.get("oltc_serial_no", "")),
            "m_ag_yag": str(row.get("weight_oil", "")),
            "m_ag_toplam": str(row.get("weight_total", ""))
        }

    # 2. dga_history_v2 formatı: { "TR-1": [ { date: ..., tesis: ..., g: {...}, tdcg: ... } ] }
    history_obj = {}
    for _, row in sm_df.iterrows():
        tname = str(row["trafo_name"]).strip()
        if not tname:
            continue
        if tname not in history_obj:
            history_obj[tname] = []

        # P0-5: HTML deposu NaN taşıyamaz (json geçersiz olur); ölçülmemiş
        # değerler burada 0.0 yazılır, ham parquet'te NaN korunur.
        g_dict = {
            "H2": dga_sayi_guvenli(row.get("h2")),
            "CH4": dga_sayi_guvenli(row.get("ch4")),
            "CO": dga_sayi_guvenli(row.get("co")),
            "CO2": dga_sayi_guvenli(row.get("co2")),
            "C2H6": dga_sayi_guvenli(row.get("c2h6")),
            "C2H4": dga_sayi_guvenli(row.get("c2h4")),
            "C2H2": dga_sayi_guvenli(row.get("c2h2")),
            "O2": dga_sayi_guvenli(row.get("o2")),
            "N2": dga_sayi_guvenli(row.get("n2")),
            "H2O": dga_sayi_guvenli(row.get("h2o"))
        }

        rec = {
            "date": str(row.get("sample_date", "")),
            "tesis": str(row.get("plant", "")),
            "lab": str(row.get("lab", "")),
            "source": str(row.get("source", "main")),
            "treatment_stage": str(row.get("treatment_stage", "yok")),
            "lab_sample_no": str(row.get("lab_sample_no", "")),
            "work_order": str(row.get("work_order", "")),
            "g": g_dict,
            "tdcg": dga_sayi_guvenli(row.get("tdcg")),
            "user": str(row.get("created_by", "-"))
        }
        history_obj[tname].append(rec)

    # Sırala
    for tname in history_obj:
        history_obj[tname].sort(key=lambda x: x["date"], reverse=True)

    # 3. Audit log listesi
    audit_list = []
    if not audit_df.empty:
        for _, row in audit_df.iloc[::-1].head(300).iterrows():
            audit_list.append({
                "ts": str(row.get("ts", "")),
                "user": str(row.get("user", "")),
                "role": str(row.get("role", "")),
                "action": str(row.get("action", "")),
                "detail": str(row.get("detail", ""))
            })

    return {
        "dga_trafos_v1": trafos_obj,
        "dga_history_v2": history_obj,
        "dga_limits_v1": cfg.get("limits") if isinstance(cfg, dict) else None,
        "dga_audit_v1": audit_list
    }
