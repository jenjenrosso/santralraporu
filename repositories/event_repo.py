"""
Event Data Repository
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Olay (Event / Alarm) günlüklerinin okunması, atomik saklanması
ve filtrelenmesini yöneten repository katmanı.
"""

import os
import re
import glob
import logging
from typing import Optional, List
import pandas as pd
from infrastructure.parquet_store import read_parquet_safe, save_parquet_atomic

logger = logging.getLogger(__name__)

_PLANT_TR_FOLD = str.maketrans({
    "İ": "i", "I": "i", "ı": "i", "Ğ": "g", "ğ": "g",
    "Ü": "u", "ü": "u", "Ş": "s", "ş": "s", "Ö": "o", "ö": "o",
    "Ç": "c", "ç": "c",
})


def _plant_match_norm(text: str) -> str:
    return str(text or "").translate(_PLANT_TR_FOLD).lower()


def _plant_core_token(plant_name: str) -> str:
    """Dosya eşleştirmede kullanılacak santral çekirdeği.

    Baştaki sıra numarası ("9 - ") ve sondaki tür eki (WPP/RES/GES/HES) atılır:
    "9 - Saros WPP" → "saros", "Test_WPP" → "test".
    """
    s = str(plant_name or "").strip()
    s = re.sub(r"^\s*\d+\s*[-–—_.]?\s*", "", s).strip()
    s = re.sub(r"[\s_\-–—]+(?:WPP|RES|GES|HES)\s*$", "", s, flags=re.IGNORECASE).strip()
    s = _plant_match_norm(s)
    if not s:
        s = _plant_match_norm(plant_name).strip()
    return s


def _token_matches_text(token: str, text_norm: str) -> bool:
    if not token:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", text_norm) is not None


def _known_plant_tokens() -> List[str]:
    try:
        from config.plant_registry import list_plants
        toks = set()
        for p in list_plants():
            if not isinstance(p, dict):
                continue
            for key in ("id", "display_name"):
                tok = _plant_core_token(p.get(key) or "")
                if tok:
                    toks.add(tok)
        return sorted(toks)
    except Exception:
        return []


def _pick_unambiguous_match(matches: List[str], token: str) -> Optional[str]:
    """Eşleşen dosyalar farklı santrallere ait görünüyorsa None döner."""
    if not matches:
        return None
    if len(matches) == 1:
        return matches[0]
    known = _known_plant_tokens()
    owner_sets = []
    for m in matches:
        base_low = _plant_match_norm(os.path.basename(m))
        owner_sets.append({t for t in known if _token_matches_text(t, base_low)})
    if known:
        owner_union = set().union(*owner_sets) if owner_sets else set()
        if len(owner_union) > 1:
            return None
        for owners in owner_sets:
            if owners and token not in owners:
                return None
    return sorted(matches)[0]


class EventRepository:
    """Olay ve alarm kayıtları için dosya/veri tabanı deposu."""

    def __init__(self, data_dir: Optional[str] = None):
        self.data_dir = data_dir or os.path.join(os.getcwd(), "data")

    def resolve_event_path(self, plant_name: str) -> Optional[str]:
        """Santrale ait event parquet dosyasının yolunu bulur."""
        clean_name = plant_name.replace(" - ", "_").replace(" ", "_")
        candidates = []
        try:
            from config.data_paths import event_path as _dp_event
            if os.path.abspath(self.data_dir) == os.path.abspath(os.path.join(os.getcwd(), "data")):
                candidates.append(str(_dp_event(plant_name)))
        except Exception:
            pass
        candidates += [
            os.path.join(self.data_dir, f"events_{plant_name}.parquet"),
            os.path.join(self.data_dir, f"events_{clean_name}.parquet"),
            os.path.join(self.data_dir, f"event_{plant_name}.parquet"),
            os.path.join(self.data_dir, f"df_event_{plant_name}.parquet"),
            os.path.join(self.data_dir, f"{plant_name}_events.parquet"),
        ]
        for c in candidates:
            if os.path.exists(c):
                return c

        # Glob araması: yalnızca santralin ayırıcı çekirdeği (örn. "9 - Saros WPP" → "saros")
        # tam kelime olarak aranır; genel "WPP" ekiyle başka santralin dosyası seçilmez.
        token = _plant_core_token(plant_name)
        if not token:
            return None
        matches = []
        for path in glob.glob(os.path.join(self.data_dir, "*.parquet")):
            base_low = _plant_match_norm(os.path.basename(path))
            if "event" not in base_low:
                continue
            if _token_matches_text(token, base_low):
                matches.append(path)
        return _pick_unambiguous_match(matches, token)

    def load_events(self, plant_name: str) -> Optional[pd.DataFrame]:
        """Santralin olay günlüğü verisini okur."""
        path = self.resolve_event_path(plant_name)
        if not path or not os.path.exists(path):
            logger.debug(f"Olay dosyası bulunamadı: {plant_name}")
            return None
        return read_parquet_safe(path)

    def save_events(self, df: pd.DataFrame, plant_name: str) -> bool:
        """Olay günlüğü verisini atomik olarak kaydeder."""
        try:
            from config.data_paths import event_path as _dp_event2, yazima_hazirla as _dp_hazir
            if os.path.abspath(self.data_dir) == os.path.abspath(os.path.join(os.getcwd(), "data")):
                target_path = str(_dp_hazir(_dp_event2(plant_name)))
            else:
                target_path = os.path.join(self.data_dir, f"events_{plant_name}.parquet")
        except Exception:
            target_path = os.path.join(self.data_dir, f"events_{plant_name}.parquet")
        save_parquet_atomic(df, target_path)
        return True


    def filter_events(
        self,
        df_events: pd.DataFrame,
        turbine_ids: Optional[List[str]] = None,
        categories: Optional[List[str]] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None
    ) -> pd.DataFrame:
        """Olay DataFrame'ini türbin, kategori ve tarih aralığına göre filtreler."""
        if df_events is None or df_events.empty:
            return pd.DataFrame()

        filtered = df_events.copy()

        # Türbin filtresi
        if turbine_ids:
            col = next((c for c in ['Turbine', 'Turbine_ID', 'Unit', 'TurbineID'] if c in filtered.columns), None)
            if col:
                filtered = filtered[filtered[col].astype(str).isin([str(t) for t in turbine_ids])]

        # Kategori filtresi
        if categories:
            col = next((c for c in ['Category', 'Kategori', 'Event_Type', 'EventType'] if c in filtered.columns), None)
            if col:
                filtered = filtered[filtered[col].astype(str).isin(categories)]

        # Tarih filtresi
        time_col = next((c for c in ['Start_Time', 'StartTime', 'Start Time', 'Timestamp'] if c in filtered.columns), None)
        if time_col and pd.api.types.is_datetime64_any_dtype(filtered[time_col]):
            if start_date:
                filtered = filtered[filtered[time_col] >= pd.to_datetime(start_date)]
            if end_date:
                end_ts = pd.to_datetime(end_date)
                # Yalnızca tarih (saat 00:00:00) geldiyse seçili günün tamamını kapsa:
                # gün sonuna (23:59:59.999999) genişlet, aksi halde o günün olayları dışarıda kalır.
                if pd.notna(end_ts) and end_ts == end_ts.normalize():
                    end_ts = end_ts + pd.Timedelta(days=1) - pd.Timedelta(microseconds=1)
                filtered = filtered[filtered[time_col] <= end_ts]

        return filtered


_event_repo_instance = None

def get_event_repository() -> EventRepository:
    global _event_repo_instance
    if _event_repo_instance is None:
        _event_repo_instance = EventRepository()
    return _event_repo_instance
