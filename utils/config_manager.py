import os
import re
import yaml
import logging
logger = logging.getLogger(__name__)

def sort_plant_names(plants):
    """Santral listesini baştaki numaraya göre sıralar (1, 2, ..., 10)."""
    def _key(p):
        m = re.match(r'\s*(\d+)', str(p))
        return (int(m.group(1)) if m else 10 ** 9, str(p))
    return sorted(list(plants), key=_key)

class ConfigManager:
    _instance = None
    _config_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "config", "plant_registry.yaml")
    _registry = {}

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(ConfigManager, cls).__new__(cls)
            cls._instance.load_registry()
        return cls._instance

    def load_registry(self):
        if not os.path.exists(self._config_path):
            self._registry = {"plants": []}
            return
            
        with open(self._config_path, "r", encoding="utf-8") as f:
            self._registry = yaml.safe_load(f) or {"plants": []}
            
    def get_all_plants(self):
        """Returns a list of all plant IDs."""
        return sort_plant_names([p.get("id") for p in self._registry.get("plants", [])])
        
    def get_plant_config(self, plant_id: str):
        """Returns the configuration dictionary for a specific plant."""
        for p in self._registry.get("plants", []):
            if p.get("id") == plant_id:
                return p
        return None
        
    def get_display_name(self, plant_id: str):
        config = self.get_plant_config(plant_id)
        return config.get("display_name", plant_id) if config else plant_id
        
    def get_center_turbine_coordinates(self, plant_id: str):
        """
        Finds the turbine closest to the geometric centroid (mean lat, mean lon)
        of all turbines for the plant from turbine_metadata.json.
        Returns: (lat, lon, designation, turbine_id)
        """
        import json
        import numpy as np

        try:
            from config.data_paths import oku_ortak as _dp_ortak
            meta_path = str(_dp_ortak("turbine_metadata.json"))
        except Exception:
            meta_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "turbine_metadata.json")
        if os.path.exists(meta_path):
            try:
                with open(meta_path, "r", encoding="utf-8") as f:
                    all_meta = json.load(f)

                plant_meta = all_meta.get(plant_id)
                if not plant_meta:
                    p_clean = plant_id.lower().replace('ı', 'i').replace('ğ', 'g').replace('ü', 'u').replace('ş', 's').replace('ö', 'o').replace('ç', 'c')
                    for k in all_meta.keys():
                        k_clean = k.lower().replace('ı', 'i').replace('ğ', 'g').replace('ü', 'u').replace('ş', 's').replace('ö', 'o').replace('ç', 'c')
                        if p_clean in k_clean or k_clean in p_clean:
                            plant_meta = all_meta[k]
                            break

                if plant_meta:
                    try:
                        from loaders.metadata_loader import canonical_turbine_code as _canon_t
                    except Exception:
                        _canon_t = None
                    coords = []
                    for t_id, t in plant_meta.items():
                        if isinstance(t, dict) and 'latitude' in t and 'longitude' in t:
                            try:
                                disp_name = (
                                    _canon_t(plant_meta, t_id)
                                    if _canon_t is not None
                                    else str(t.get('designation', str(t_id)))
                                )
                                coords.append((
                                    t_id,
                                    float(t['latitude']),
                                    float(t['longitude']),
                                    disp_name,
                                ))
                            except (ValueError, TypeError):
                                pass

                    if coords:
                        lats = [c[1] for c in coords]
                        lons = [c[2] for c in coords]
                        c_lat, c_lon = np.mean(lats), np.mean(lons)
                        dists = [(np.hypot(c[1] - c_lat, c[2] - c_lon), c[1], c[2], c[3], c[0]) for c in coords]
                        dists.sort()
                        best = dists[0]
                        return float(best[1]), float(best[2]), str(best[3]), str(best[4])
            except Exception as e:
                logger.debug("sessiz gecildi [Exception/gec] get_center_turbine_coordinates: %s", e)

        # Fallback to plant_registry.yaml coordinates
        cfg = self.get_plant_config(plant_id)
        if cfg and 'coordinates' in cfg:
            return float(cfg['coordinates'].get('lat', 40.36)), float(cfg['coordinates'].get('lon', 28.16)), "Genel Santral", ""
        return 40.36, 28.16, "Varsayılan", ""

config = ConfigManager()

