"""
Merkezi Şema ve Kolon Doğrulama Motoru (Schema & Column Resolver)
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Bu modül, SCADA ve Event veri çerçevelerinin (DataFrame) sütun yapısını
deterministik olarak analiz eder; yanlış veri setlerinde rastgele sütun seçilmesini (örn: columns[1])
ve heuristik çakışmaları %100 önler.
"""

from typing import List, Optional
import pandas as pd
import logging

logger = logging.getLogger(__name__)

# Kanonik rüzgar hızı kolonları (öncelik sırasına göre).
# Ham OEM kolonları kaldırıldığında (wideclean vb.) bile kanonik isim korunur.
CANONICAL_WIND_SPEED_COLS = (
    "WindSpeed_ms",
    "wind_speed_ms",
    "Ambient WindSpeed Avg.",
    "Wind Speed Avg.",
    "Wind Speed",
)

_WIND_SPEED_KEYS = ("windspeed", "wind speed", "wind_speed", "rüzgar hızı", "ruzgar hizi")
# 'dir/yön' yön kolonlarını, 'std/stddev' ise rüzgar hızının STANDART SAPMASINI
# (örn. 'Ambient WindSpeed StdDev') dışlar. Bu kolon rüzgar hızı sanılırsa teorik
# güç eğrisi ~0 çıkar ve tüm kayıp/overperformans hesabı çöker.
_WIND_SPEED_EXCLUDE = (
    "dir", "yön", "yon",
    "std", "stddev", "std_dev", "deviation",
    "min", "max",
    "estim", "calculated",
)

_RUN_COUNTER_KEYS = ("hourcounters average run", "run avg", "run_hours")


def resolve_run_counter_col(columns) -> Optional[str]:
    """Run sayacı kolonunu deterministik seçer (ilk eşleşen; saat/saniye ayrımı yapmaz)."""
    cols = list(columns) if columns is not None else []
    for c in cols:
        if any(k in str(c).lower() for k in _RUN_COUNTER_KEYS):
            return c
    return None


def is_run_counter_reliable(
    series,
    min_coverage: float = 0.80,
    min_positive_ratio: float = 0.50,
) -> bool:
    """Run sayacı sütunu güvenilir mi? (SSOT güvenilirlik kapısı)

    Sayaç en az `min_coverage` oranında dolu VE satırların en az
    `min_positive_ratio` kadarında >0 ise güvenilirdir. Aksi halde
    (Gamesa all-zero, GE seyrek sayaç) sayaç yokmuş gibi davranılır;
    `run >= 599` zorunlu tutulursa bütün güç eğrisi sessizce kaybolur.
    """
    try:
        import pandas as _pd

        s = _pd.to_numeric(series, errors="coerce")
    except Exception:
        return False
    try:
        if s.empty:
            return False
        coverage = float(s.notna().mean())
        positive = float((s.fillna(0.0) > 0.0).mean())
    except Exception:
        return False
    return coverage >= min_coverage and positive >= min_positive_ratio


def resolve_wind_speed_col(columns) -> Optional[str]:
    """DataFrame kolonlarından **gerçek** rüzgar hızı kolonunu deterministik seçer.

    Kurallar:
    1. Kanonik isimler her zaman önceliklidir (kolon sırasından bağımsız).
    2. Bulunamazsa heuristik aramada yön ve standart sapma kolonları elenir;
       'avg'/'mean' içeren adaylar tercih edilir.
    3. Kanonik dışı bir seçim yapılırsa WARNING loglanır (sessiz sapmayı önler).
    """
    cols = list(columns) if columns is not None else []
    if not cols:
        return None

    for canon in CANONICAL_WIND_SPEED_COLS:
        if canon in cols:
            return canon

    lower = {c: str(c).lower() for c in cols}

    def _rank(c: str) -> int:
        return 0 if ("avg" in lower[c] or "mean" in lower[c]) else 1

    for keys in (_WIND_SPEED_KEYS, ("wind", "rüzgar", "ruzgar")):
        candidates = [
            c for c in cols
            if any(k in lower[c] for k in keys)
            and not any(ex in lower[c] for ex in _WIND_SPEED_EXCLUDE)
        ]
        if candidates:
            chosen = sorted(candidates, key=_rank)[0]
            logger.warning(
                "Kanonik rüzgar hızı kolonu bulunamadı; heuristik seçim: %r "
                "(adaylar: %s). Theo/kayıp hesapları için kolonu doğrulayın.",
                chosen, candidates,
            )
            return chosen

    logger.error("Rüzgar hızı kolonu tespit edilemedi; teorik güç hesaplanamayacak.")
    return None


class ScadaSchema:
    """Doğrulanmış SCADA Şema Metadata Sınıfı."""

    def __init__(
        self,
        time_col: Optional[str] = None,
        wind_col: Optional[str] = None,
        power_col: Optional[str] = None,
        turbine_col: Optional[str] = None,
        pitch_col: Optional[str] = None,
        yaw_col: Optional[str] = None,
        dir_col: Optional[str] = None,
        temp_col: Optional[str] = None,
        is_valid: bool = False,
        warnings: Optional[List[str]] = None
    ):
        self.time_col = time_col
        self.wind_col = wind_col
        self.power_col = power_col
        self.turbine_col = turbine_col
        self.pitch_col = pitch_col
        self.yaw_col = yaw_col
        self.dir_col = dir_col or yaw_col
        self.temp_col = temp_col
        self.is_valid = is_valid
        self.warnings = warnings or []

    def __repr__(self) -> str:
        return (
            f"<ScadaSchema valid={self.is_valid} time={self.time_col} "
            f"power={self.power_col} wind={self.wind_col} dir={self.dir_col} turb={self.turbine_col}>"
        )


def resolve_scada_columns(columns, plant_id: str = None) -> ScadaSchema:
    """
    Sadece kolon adları listesinden (0-RAM, DataFrame satırları gerekmeden)
    deterministik olarak doğrulanmış ScadaSchema nesnesi üretir.
    """
    if columns is None or len(columns) == 0:
        return ScadaSchema(is_valid=False, warnings=["Veri seti kolonları tanımlı değil."])

    cols = list(columns)
    warnings: List[str] = []
    registry_map: dict = {}
    if plant_id:
        try:
            from config.plant_registry import get_scada_mapping
            registry_map = get_scada_mapping(plant_id) or {}
        except Exception:
            registry_map = {}

    def _registry_col(*keys):
        for k in keys:
            want = registry_map.get(k)
            if want and want in cols:
                return want
        return None

    # 0. Registry onceligi (varsa)
    _reg_wind = _registry_col("wind_speed_col")
    _reg_power = _registry_col("active_power_col")
    _reg_pitch = _registry_col("pitch_angle_col")

    # 1. Zaman Damgası Sütunu
    time_col = None
    for c in cols:
        cl = str(c).lower().strip()
        if cl in ['pctimestamp', 'timestamp', 'datetime', 'zaman', 'tarih', 'time', 'date']:
            time_col = c
            break
    if not time_col:
        for c in cols:
            cl = str(c).lower().strip()
            if any(k in cl for k in ['timestamp', 'pctime', 'tarih_saat']):
                time_col = c
                break

    # 2. Aktif Güç Sütunu (Power) — Sıcaklık, reaktif güç, possible power veya hedef güç hariç tutulur
    power_col = _reg_power
    if not power_col:
        power_keywords = ['activepower_kw', 'activepower', 'active power', 'aktif güç', 'aktif guc', 'grid active power', 'grid production power', 'power avg', 'power_kw', 'power_mw']
        _pwr_ex = ('possible', 'reactive', 'reaktif', 'temp', 'bearing', 'rate', 'derate', 'state', 'time', 'target', 'order', 'loss', 'kayip', 'limit', 'setpoint', 'curtail')
        for p in power_keywords:
            for c in cols:
                cl = str(c).lower().strip()
                if p in cl and not any(ex in cl for ex in _pwr_ex):
                    power_col = c
                    break
            if power_col:
                break

    # 3. Rüzgar Hızı Sütunu (Wind) — Yön, açı, std veya sapma hariç tutulur
    wind_col = _reg_wind
    if not wind_col:
        wind_col = resolve_wind_speed_col(cols)

    # 4. Türbin Tanımlayıcı Sütun
    turb_col = None
    for c in cols:
        cl = str(c).lower().strip()
        if cl in ['turbine', 'türbin', 'turbs', 'wtg', 'unit', 'sistem']:
            turb_col = c
            break

    # 5. Kanat Açısı Sütunu (Pitch)
    pitch_col = _reg_pitch
    if not pitch_col:
        for c in cols:
            cl = str(c).lower().strip()
            if any(k in cl for k in ['pitch angle', 'blade pitch', 'pitch_angle', 'kanat açısı', 'kanat acisi']):
                pitch_col = c
                break

    # 6. Yönlenme / Gövde Açısı Sütunu (Yaw)
    yaw_col = None
    for c in cols:
        cl = str(c).lower().strip()
        if any(k in cl for k in ['nacelle position', 'yaw position', 'nacelle pos', 'gövde pozisyonu', 'rotordir', 'direction']):
            yaw_col = c
            break

    # 7. Rüzgar Yönü Sütunu (Direction)
    dir_col = 'WindDir_deg' if 'WindDir_deg' in cols else None
    if not dir_col:
        for c in cols:
            cl = str(c).lower().strip()
            if any(k in cl for k in ['winddir absolute', 'winddir', 'direction', 'yön', 'yon', 'vane', 'nacelle', 'yaw', 'dir']) and 'pitch' not in cl and 'relative' not in cl:
                dir_col = c
                break
    if not dir_col and yaw_col:
        dir_col = yaw_col

    # 8. Dış Ortam Sıcaklık Sütunu (Ambient Temperature)
    temp_col = 'AmbientTemp_C' if 'AmbientTemp_C' in cols else None
    if not temp_col:
        for c in cols:
            cl = str(c).lower().strip()
            if any(k in cl for k in ['temp', 'sıcaklık', 'sicaklik']) and not any(ex in cl for ex in ['gear', 'bearing', 'gen', 'oil', 'inverter', 'phase', 'wind', 'dir', 'power']):
                temp_col = c
                break

    is_valid = (time_col is not None) and (power_col is not None)
    if not time_col:
        warnings.append("Zaman damgası sütunu (Timestamp) tespit edilemedi.")
    if not power_col:
        if plant_id and registry_map.get("active_power_col"):
            warnings.append(
                f"[{plant_id}] Aktif Güç sütunu bulunamadı; "
                f"registry beklenen: '{registry_map.get('active_power_col')}'. "
                f"plant_registry.yaml > scada_format'i duzeltin.")
        else:
            warnings.append("Aktif Güç sütunu (ActivePower) tespit edilemedi.")
    if not wind_col:
        if plant_id and registry_map.get("wind_speed_col"):
            warnings.append(
                f"[{plant_id}] Ruzgar Hizi sutunu bulunamadi; "
                f"registry beklenen: '{registry_map.get('wind_speed_col')}'.")
        else:
            warnings.append("Rüzgar Hızı sütunu (WindSpeed) tespit edilemedi.")

    return ScadaSchema(
        time_col=time_col,
        wind_col=wind_col,
        power_col=power_col,
        turbine_col=turb_col,
        pitch_col=pitch_col,
        yaw_col=yaw_col,
        dir_col=dir_col,
        temp_col=temp_col,
        is_valid=is_valid,
        warnings=warnings
    )


def resolve_scada_schema(df: pd.DataFrame, plant_id: str = None) -> ScadaSchema:
    """
    SCADA veri çerçevesini deterministik olarak inceler ve doğrulanmış ScadaSchema nesnesi üretir.
    Rastgele indeks veya bilinmeyen sütun fallback'i yapmaz.
    """
    if df is None or df.empty:
        return ScadaSchema(is_valid=False, warnings=["Veri seti boş veya DataFrame tanımsız."])
    return resolve_scada_columns(list(df.columns), plant_id=plant_id)
