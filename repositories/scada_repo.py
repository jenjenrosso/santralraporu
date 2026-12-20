"""
SCADA Data Repository
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Bu repository, SCADA 10-dakikalık ve günlük özet parquet dosyalarının
PyArrow ve atomik yazma/okuma altyapısıyla güvenli şekilde yönetilmesini sağlar.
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


class ScadaRepository:
    """SCADA veri dosyaları için soyutlanmış I/O deposu."""

    def __init__(self, data_dir: Optional[str] = None):
        self.data_dir = data_dir or os.path.join(os.getcwd(), "data")

    def resolve_scada_path(self, plant_name: str) -> Optional[str]:
        """Santral adına göre 10-dakikalık SCADA parquet dosyasının yolunu bulur."""
        clean_name = plant_name.replace(" - ", "_").replace(" ", "_")
        candidates = []
        try:
            from config.data_paths import scada_path as _dp_scada
            if os.path.abspath(self.data_dir) == os.path.abspath(os.path.join(os.getcwd(), "data")):
                candidates.append(str(_dp_scada(plant_name)))
        except Exception:
            pass
        candidates += [
            os.path.join(self.data_dir, f"{plant_name}.parquet"),
            os.path.join(self.data_dir, f"{clean_name}.parquet"),
            os.path.join(self.data_dir, f"scada_{plant_name}.parquet"),
            os.path.join(self.data_dir, f"scada_{clean_name}.parquet"),
        ]
        for c in candidates:
            if os.path.exists(c):
                return c

        # Glob araması: yalnızca santralin ayırıcı çekirdeği (örn. "9 - Saros WPP" → "saros")
        # tam kelime olarak aranır. Genel "WPP" ekiyle başka santralin dosyası seçilmez;
        # birden fazla farklı santral eşleşirse None dönülür.
        token = _plant_core_token(plant_name)
        if not token:
            return None
        matches = []
        for path in glob.glob(os.path.join(self.data_dir, "*.parquet")):
            base_low = _plant_match_norm(os.path.basename(path))
            if "daily_summary" in base_low or "event" in base_low:
                continue
            if _token_matches_text(token, base_low):
                matches.append(path)
        return _pick_unambiguous_match(matches, token)

    def resolve_daily_summary_path(self, plant_name: str) -> Optional[str]:
        """Santral adına göre daily_summary parquet dosyasının yolunu bulur."""
        candidates = []
        try:
            from config.data_paths import daily_path as _dp_gunluk
            if os.path.abspath(self.data_dir) == os.path.abspath(os.path.join(os.getcwd(), "data")):
                candidates.append(str(_dp_gunluk(plant_name)))
        except Exception:
            pass
        candidates += [
            os.path.join(self.data_dir, f"daily_summary_{plant_name}.parquet"),
            os.path.join(self.data_dir, f"daily_summary_{plant_name.replace(' - ', '_')}.parquet"),
            os.path.join(self.data_dir, f"daily_summary_{plant_name.replace(' ', '_')}.parquet"),
        ]
        for c in candidates:
            if os.path.exists(c):
                return c

        token = _plant_core_token(plant_name)
        if not token:
            return None
        matches = []
        for path in glob.glob(os.path.join(self.data_dir, "*.parquet")):
            base_low = _plant_match_norm(os.path.basename(path))
            if not base_low.startswith("daily_summary"):
                continue
            if _token_matches_text(token, base_low):
                matches.append(path)
        return _pick_unambiguous_match(matches, token)

    def load_scada(self, plant_name: str, columns: Optional[List[str]] = None) -> Optional[pd.DataFrame]:
        """Santralin 10-dakikalık SCADA parquet verisini okur."""
        path = self.resolve_scada_path(plant_name)
        if not path or not os.path.exists(path):
            logger.warning(f"SCADA dosyası bulunamadı: {plant_name}")
            return None
        return read_parquet_safe(path, columns=columns)

    def load_daily_summary(self, plant_name: str) -> Optional[pd.DataFrame]:
        """Santralin günlük özet verisini okur."""
        path = self.resolve_daily_summary_path(plant_name)
        if not path or not os.path.exists(path):
            logger.debug(f"Günlük özet dosyası bulunamadı: {plant_name}")
            return None
        return read_parquet_safe(path)

    def save_scada(self, df: pd.DataFrame, plant_name: str) -> bool:
        """SCADA verisini atomik olarak diske yazar."""
        try:
            from config.data_paths import scada_path as _dp_scada2, yazima_hazirla as _dp_hazir
            if os.path.abspath(self.data_dir) == os.path.abspath(os.path.join(os.getcwd(), "data")):
                target_path = str(_dp_hazir(_dp_scada2(plant_name)))
            else:
                target_path = os.path.join(self.data_dir, f"{plant_name}.parquet")
        except Exception:
            target_path = os.path.join(self.data_dir, f"{plant_name}.parquet")
        save_parquet_atomic(df, target_path)
        return True

    def save_daily_summary(self, df: pd.DataFrame, plant_name: str) -> bool:
        """Günlük özet verisini atomik olarak kaydeder."""
        try:
            from config.data_paths import daily_path as _dp_gunluk2, yazima_hazirla as _dp_hazir2
            if os.path.abspath(self.data_dir) == os.path.abspath(os.path.join(os.getcwd(), "data")):
                target_path = str(_dp_hazir2(_dp_gunluk2(plant_name)))
            else:
                target_path = os.path.join(self.data_dir, f"daily_summary_{plant_name}.parquet")
        except Exception:
            target_path = os.path.join(self.data_dir, f"daily_summary_{plant_name}.parquet")
        save_parquet_atomic(df, target_path)
        return True



_scada_repo_instance = None

def get_scada_repository() -> ScadaRepository:
    global _scada_repo_instance
    if _scada_repo_instance is None:
        _scada_repo_instance = ScadaRepository()
    return _scada_repo_instance
