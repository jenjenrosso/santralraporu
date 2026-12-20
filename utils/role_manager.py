import os
import json
import logging
import re
from typing import Dict, List, Optional, Tuple
logger = logging.getLogger(__name__)

try:
    from config.data_paths import oku_ortak as _dp_ortak
    ROLE_PERMISSIONS_FILE = str(_dp_ortak("role_permissions.json"))
except Exception:
    ROLE_PERMISSIONS_FILE = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'data', 'role_permissions.json')

ALL_MODULES = {
    'turbine': {
        'name': 'Raporlama & Santral KPI Portalı',
        'icon': '🌪️',
        'pages': [
            '📈 Performans & Üretim Özeti',
            '🚨 Anomali & Arıza Teşhisi',
            '🛠️ Aksiyon Takibi',
            'Arıza ve Duruş Analizi',
            'Otomatik Raporlama',
            '🛡️ Değişiklik & Denetim Logları',
            'Admin Paneli'
        ]
    },
    'operations': {
        'name': 'Santral İşletme & Operasyon',
        'icon': '🏭',
        'pages': [
            '⚡ Kısıntı & Derate Talimat Girişleri [Test Aşamasında]',
            '📝 İşlem Kaydı [Test Aşamasında]',
            '🛑 Majör Duruş Listesi',
            '⚡ Şalt Arıza Bakım ve Duruş Listesi',
            '⏱️ Periyodik Muayene & Termin Takibi [Test Aşamasında]',
            '🎓 Yetkinlik ve Eğitimler [Test Aşamasında]',
            '⚡ EPİAŞ Gerçekleşen Üretim [Demo]',
            '⏱️ Saatlik Emre Amadelik [Demo]',
            '🌡️ Trafo Termal İzleme',
            '🛡️ Değişiklik & Denetim Logları'
        ]
    },
    'analysis': {
        'name': 'Türbin Teknik Analiz Modülü',
        'icon': '📈',
        'pages': [
            '📈 Performans ve Güç Eğrisi',
            '💨 Rüzgar Analizi',
            '🛡️ Değişiklik & Denetim Logları'
        ]
    },
    'inventory': {
        'name': 'Varlık ve Ana Veri Merkezi',
        'icon': '🏛️',
        'pages': [
            '📊 Envanter Özeti & Veri Sağlığı',
            '🏭 Santraller & Türbin Envanteri',
            '⚡ Güç Trafoları & Şalt Ekipmanları',
            '👷 Personel & Temsilcilik Sicili',
            '📋 Parametre & Açılır Liste Sözlüğü',
            '📥 Toplu Excel Aktarım & Şablonlar',
            '✏️ Varlık & Ana Veri Düzenleme Yetkisi'
        ]
    },
    'forecast': {
        'name': 'Üretim ve Hava Tahmin Yönetimi',
        'icon': '⚡',
        'pages': [
            '⚡ Türbin Mikro-Üretim Tahmini',
            '❄️ Buzlanma & İSG Emniyeti [Deneysel Model]',
            '🎯 Tahmin vs. Gerçekleşen Doğrulama',
            '📊 GÖP Tahmin Performans & KPI',
        ]
    }
}

STANDARD_ROLES = [
    'Sistem Yöneticisi',
    'Enerji Santralleri Genel Müdür Yardımcısı',
    'Santraller İşletme Müdürü',
    'Santraller İş Zekası ve Bölge Müdürü',
    'Santraller Elektrik Altyapı ve Bölge Müdürü',
    'Santral Yöneticisi',
    'Baş Mühendis - Elektromekanik Mühendislik',
    'Mühendis',
    'Şef Teknisyen',
    'Saha Teknisyeni',
    'Teknisyen',
    'Operatör'
]

MASTER_ASSET_EDIT_PERMISSION = '✏️ Varlık & Ana Veri Düzenleme Yetkisi'

# Tüm hesaplarda İşletme & Operasyon modülü altında görünür olması gereken zorunlu temel listeler
UNIVERSAL_OPERATIONS_PAGES = (
    '🛑 Majör Duruş Listesi',
    '⚡ Şalt Arıza Bakım ve Duruş Listesi',
)

def _inventory_view_pages():
    return [p for p in ALL_MODULES['inventory']['pages'] if p != MASTER_ASSET_EDIT_PERMISSION]

def get_default_permissions():
    all_mod_keys = list(ALL_MODULES.keys())
    defaults = {}
    
    defaults['Sistem Yöneticisi'] = {
        'modules': all_mod_keys,
        'pages': {mod: ALL_MODULES[mod]['pages'][:] for mod in all_mod_keys}
    }
    
    mgr_pages = {
        'turbine': [p for p in ALL_MODULES['turbine']['pages'] if p != 'Admin Paneli'],
        'operations': ALL_MODULES['operations']['pages'][:],
        'analysis': ALL_MODULES['analysis']['pages'][:],
        'inventory': _inventory_view_pages(),
        'forecast': ALL_MODULES['forecast']['pages'][:]
    }
    for r in [
        'Enerji Santralleri Genel Müdür Yardımcısı',
        'Santraller İşletme Müdürü',
        'Santraller İş Zekası ve Bölge Müdürü',
        'Santraller Elektrik Altyapı ve Bölge Müdürü'
    ]:
        defaults[r] = {
            'modules': all_mod_keys,
            'pages': {k: v[:] for k, v in mgr_pages.items()}
        }
        
    sy_pages = {
        'turbine': ['Veri Yükleme', '📈 Performans & Üretim Özeti', '🚨 Anomali & Arıza Teşhisi', '🛠️ Aksiyon Takibi', 'Arıza ve Duruş Analizi', 'Otomatik Raporlama'],
        'operations': [p for p in ALL_MODULES['operations']['pages'] if 'Denetim' not in p],
        'analysis': [p for p in ALL_MODULES['analysis']['pages'] if 'Denetim' not in p],
        'inventory': _inventory_view_pages(),
        'forecast': ALL_MODULES['forecast']['pages'][:]
    }
    defaults['Santral Yöneticisi'] = {
        'modules': all_mod_keys,
        'pages': {k: v[:] for k, v in sy_pages.items()}
    }
    
    eng_pages = {
        'turbine': ['Veri Yükleme', '🚨 Anomali & Arıza Teşhisi', '🛠️ Aksiyon Takibi', 'Arıza ve Duruş Analizi', 'Otomatik Raporlama'],
        'operations': ['📝 İşlem Kaydı [Test Aşamasında]', '🛑 Majör Duruş Listesi', '⚡ Şalt Arıza Bakım ve Duruş Listesi'],
        'analysis': ALL_MODULES['analysis']['pages'][:],
        'inventory': _inventory_view_pages(),
        'forecast': ALL_MODULES['forecast']['pages'][:]
    }
    defaults['Mühendis'] = {
        'modules': ['turbine', 'analysis', 'operations', 'inventory', 'forecast'],
        'pages': {k: v[:] for k, v in eng_pages.items()}
    }

    chief_eng_pages = {
        'turbine': ['Veri Yükleme', '📈 Performans & Üretim Özeti', '🚨 Anomali & Arıza Teşhisi', '🛠️ Aksiyon Takibi', 'Arıza ve Duruş Analizi', 'Otomatik Raporlama'],
        'operations': [p for p in ALL_MODULES['operations']['pages'] if 'Denetim' not in p],
        'analysis': ALL_MODULES['analysis']['pages'][:],
        'inventory': _inventory_view_pages(),
        'forecast': ALL_MODULES['forecast']['pages'][:]
    }
    defaults['Baş Mühendis - Elektromekanik Mühendislik'] = {
        'modules': ['turbine', 'analysis', 'operations', 'inventory', 'forecast'],
        'pages': {k: v[:] for k, v in chief_eng_pages.items()}
    }
    
    sef_pages = {
        'turbine': ['Veri Yükleme', '🚨 Anomali & Arıza Teşhisi', '🛠️ Aksiyon Takibi', 'Arıza ve Duruş Analizi'],
        'operations': ['📝 İşlem Kaydı [Test Aşamasında]', '🛑 Majör Duruş Listesi', '⚡ Şalt Arıza Bakım ve Duruş Listesi', '⏱️ Periyodik Muayene & Termin Takibi [Test Aşamasında]'],
        'analysis': ['📈 Performans ve Güç Eğrisi', '💨 Rüzgar Analizi'],
        'inventory': _inventory_view_pages(),
        'forecast': ALL_MODULES['forecast']['pages'][:]
    }
    defaults['Şef Teknisyen'] = {
        'modules': ['operations', 'inventory', 'turbine', 'forecast'],
        'pages': {k: v[:] for k, v in sef_pages.items()}
    }
    
    tech_pages = {
        'turbine': ['Veri Yükleme'],
        'operations': [
            '📝 İşlem Kaydı [Test Aşamasında]',
            '🛑 Majör Duruş Listesi',
            '⚡ Şalt Arıza Bakım ve Duruş Listesi',
            '⏱️ Periyodik Muayene & Termin Takibi [Test Aşamasında]',
        ],
        'analysis': [],
        'inventory': _inventory_view_pages(),
        'forecast': []
    }
    for r in ['Saha Teknisyeni', 'Teknisyen']:
        defaults[r] = {
            'modules': ['operations', 'inventory'],
            'pages': {k: v[:] for k, v in tech_pages.items()}
        }
        
    op_pages = {
        'turbine': ['Veri Yükleme', 'Arıza ve Duruş Analizi'],
        'operations': [
            '📝 İşlem Kaydı [Test Aşamasında]',
            '🛑 Majör Duruş Listesi',
            '⚡ Şalt Arıza Bakım ve Duruş Listesi',
        ],
        'analysis': [],
        'inventory': _inventory_view_pages(),
        'forecast': ALL_MODULES['forecast']['pages'][:]
    }
    defaults['Operatör'] = {
        'modules': ['operations', 'turbine', 'forecast'],
        'pages': {k: v[:] for k, v in op_pages.items()}
    }
    
    return defaults

def _normalize_legacy_inventory_pages(data: dict) -> dict:
    """Eski 'Tüm Depo ve Varlık İşlemleri' yetkisini yeni salt-okunur 5 sayfaya dönüştürür."""
    view_pages = _inventory_view_pages()
    for key, val in list(data.items()):
        if key == 'Sistem Yöneticisi' or not isinstance(val, dict):
            continue
        if key == '_user_overrides':
            for _u, ucfg in val.items():
                if isinstance(ucfg, dict):
                    inv_p = (ucfg.get('pages') or {}).get('inventory', [])
                    if 'Tüm Depo ve Varlık İşlemleri' in inv_p:
                        ucfg.setdefault('pages', {})['inventory'] = view_pages[:]
        else:
            inv_p = (val.get('pages') or {}).get('inventory', [])
            if 'Tüm Depo ve Varlık İşlemleri' in inv_p:
                val.setdefault('pages', {})['inventory'] = view_pages[:]
    return data


def _normalize_legacy_forecast_pages(data: dict) -> dict:
    """Eski 'Tüm Hava ve Üretim Tahmin Analizleri' yetkisini gerçek tahmin sayfalarına dönüştürür.

    Ayrıca mevcut kayıtlı yetki dosyalarında '🎯 Tahmin vs. Gerçekleşen Doğrulama'
    yetkisi olan rol/kullanıcılara yeni '📊 GÖP Tahmin Performans & KPI' sayfasını
    (doğrulama sayfasıyla aynı görünürlük) ekler.
    """
    real_pages = ALL_MODULES['forecast']['pages'][:]
    _VERIFY_PAGE = '🎯 Tahmin vs. Gerçekleşen Doğrulama'
    _KPI_PAGE = '📊 GÖP Tahmin Performans & KPI'

    def _ensure_kpi_page(fc_p: list) -> list:
        if _VERIFY_PAGE in fc_p and _KPI_PAGE not in fc_p:
            fc_p = list(fc_p) + [_KPI_PAGE]
        return fc_p

    for key, val in list(data.items()):
        if key == 'Sistem Yöneticisi' or not isinstance(val, dict):
            continue
        if key == '_user_overrides':
            for _u, ucfg in val.items():
                if isinstance(ucfg, dict):
                    pages = ucfg.get('pages') or {}
                    fc_p = pages.get('forecast')
                    if not isinstance(fc_p, list):
                        continue
                    if 'Tüm Hava ve Üretim Tahmin Analizleri' in fc_p:
                        pages['forecast'] = real_pages[:]
                    else:
                        pages['forecast'] = _ensure_kpi_page(fc_p)
        else:
            pages = val.get('pages') or {}
            fc_p = pages.get('forecast')
            if not isinstance(fc_p, list):
                continue
            if 'Tüm Hava ve Üretim Tahmin Analizleri' in fc_p:
                pages['forecast'] = real_pages[:]
            else:
                pages['forecast'] = _ensure_kpi_page(fc_p)
    return data


def _ensure_universal_operations_pages(data: dict) -> dict:
    """İşletme & Operasyon modülüne erişimi olan her rol/kullanıcıda temel duruş listelerinin görünürlüğünü garanti eder."""
    def _patch_cfg(cfg: dict) -> None:
        if not isinstance(cfg, dict):
            return
        mods = cfg.get('modules')
        if not isinstance(mods, list) or 'operations' not in mods:
            return
        pages_map = cfg.setdefault('pages', {})
        op_pages = pages_map.setdefault('operations', [])
        if not isinstance(op_pages, list):
            op_pages = list(op_pages) if op_pages else []
            pages_map['operations'] = op_pages
        for req_page in UNIVERSAL_OPERATIONS_PAGES:
            if req_page not in op_pages:
                op_pages.append(req_page)

    for key, val in list(data.items()):
        if key == 'Sistem Yöneticisi' or not isinstance(val, dict):
            continue
        if key == '_user_overrides':
            for _u, ucfg in val.items():
                _patch_cfg(ucfg)
        else:
            _patch_cfg(val)
    return data


import copy as _copy

_ROLE_PERMS_CACHE = {"sig": None, "data": None}


def _role_perms_file_sig():
    try:
        st_res = os.stat(ROLE_PERMISSIONS_FILE)
        return (os.path.abspath(ROLE_PERMISSIONS_FILE), st_res.st_mtime_ns, st_res.st_size)
    except OSError:
        return (str(ROLE_PERMISSIONS_FILE), None, None)


def _load_role_permissions_cached_ro():
    """Salt-okunur yetki sözlüğünü mtime imzalı bellek önbelleğinden döndürür."""
    sig = _role_perms_file_sig()
    if _ROLE_PERMS_CACHE["data"] is not None and _ROLE_PERMS_CACHE["sig"] == sig:
        return _ROLE_PERMS_CACHE["data"]
    if os.path.exists(ROLE_PERMISSIONS_FILE):
        try:
            with open(ROLE_PERMISSIONS_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
                if isinstance(data, dict) and data:
                    data = _normalize_legacy_inventory_pages(data)
                    data = _normalize_legacy_forecast_pages(data)
                    data = _ensure_universal_operations_pages(data)
                    data['Sistem Yöneticisi'] = {
                        'modules': list(ALL_MODULES.keys()),
                        'pages': {mod: ALL_MODULES[mod]['pages'][:] for mod in ALL_MODULES.keys()}
                    }
                    _ROLE_PERMS_CACHE["sig"] = sig
                    _ROLE_PERMS_CACHE["data"] = data
                    return data
        except Exception as e:
            logger.debug("sessiz gecildi [Exception/gec] load_role_permissions: %s", e)

    defaults = get_default_permissions()
    save_role_permissions(defaults)
    _ROLE_PERMS_CACHE["sig"] = _role_perms_file_sig()
    _ROLE_PERMS_CACHE["data"] = defaults
    return defaults


def load_role_permissions():
    return _copy.deepcopy(_load_role_permissions_cached_ro())


def save_role_permissions(permissions_dict):
    os.makedirs(os.path.dirname(ROLE_PERMISSIONS_FILE), exist_ok=True)
    permissions_dict['Sistem Yöneticisi'] = {
        'modules': list(ALL_MODULES.keys()),
        'pages': {mod: ALL_MODULES[mod]['pages'][:] for mod in ALL_MODULES.keys()}
    }
    with open(ROLE_PERMISSIONS_FILE, 'w', encoding='utf-8') as f:
        json.dump(permissions_dict, f, ensure_ascii=False, indent=4)
    _ROLE_PERMS_CACHE["sig"] = None
    _ROLE_PERMS_CACHE["data"] = None

def get_user_overrides():
    """Kullanıcı override sözlüğünün derin kopyasını döner; çağıran önbelleği bozamaz."""
    perms = _load_role_permissions_cached_ro()
    return _copy.deepcopy(perms.get("_user_overrides", {}))

def get_user_override(username):
    if not username:
        return None
    overrides = get_user_overrides()
    return overrides.get(username)

def save_user_override(username, modules, pages):
    if not username:
        return
    perms = load_role_permissions()
    if "_user_overrides" not in perms:
        perms["_user_overrides"] = {}
    perms["_user_overrides"][username] = {
        "modules": modules,
        "pages": pages
    }
    save_role_permissions(perms)

def remove_user_override(username):
    if not username:
        return
    perms = load_role_permissions()
    if "_user_overrides" in perms and username in perms["_user_overrides"]:
        del perms["_user_overrides"][username]
        save_role_permissions(perms)

def _company_allows(module_id: str) -> bool:
    """Sirket seviyesi anahtar (company.yaml > modules). Kapaliysa rol ne olursa olsun gizlenir.

    Okuma hatasında fail-closed: modül kapalı (False) kabul edilir.
    """
    try:
        from config.company import get_module_enabled
        return bool(get_module_enabled(module_id))
    except Exception as e:
        logger.warning(
            "company modül anahtarı okunamadı (%s); erişim fail-closed kapatıldı: %s",
            module_id, e,
        )
        return False


def can_access_module(role, module_id, username=None):
    if not _company_allows(module_id):
        return False
    if role == 'Sistem Yöneticisi':
        return True
    if username:
        user_cfg = get_user_override(username)
        if user_cfg is not None:
            return module_id in user_cfg.get("modules", [])
    if not role:
        return False
    perms = _load_role_permissions_cached_ro()
    role_perm = perms.get(role, {})
    allowed_modules = role_perm.get('modules', [])
    return module_id in allowed_modules

# Yalnızca mskaraoglu kullanıcısına özel sayfalar ve bileşenler
OWNER_USERNAME = "mskaraoglu"
OWNER_ONLY_PAGES = ()


def is_owner_user(username=None) -> bool:
    """Yalnızca `mskaraoglu` oturumu için True döner (diğer roller ve adminler dahil gizler)."""
    if username is None:
        try:
            import streamlit as _st

            user_obj = _st.session_state.get("user")
            username = _st.session_state.get("username") or (
                user_obj.get("username") if isinstance(user_obj, dict) else ""
            )
        except Exception:
            username = ""
    return str(username or "").strip().lower() == OWNER_USERNAME


def can_access_page(role, module_id, page_name, username=None):
    uname_norm = str(username or "").strip().lower()
    if any(p == page_name or p in page_name or page_name in p for p in OWNER_ONLY_PAGES):
        return uname_norm == OWNER_USERNAME
    if role == 'Sistem Yöneticisi':
        return True
    if not can_access_module(role, module_id, username=username):
        return False
    if username:
        user_cfg = get_user_override(username)
        if user_cfg is not None:
            module_pages = user_cfg.get('pages', {}).get(module_id, [])
            for p in module_pages:
                if p == page_name or p in page_name or page_name in p:
                    return True
            return False
    if not role:
        return False
    perms = _load_role_permissions_cached_ro()
    role_perm = perms.get(role, {})
    module_pages = role_perm.get('pages', {}).get(module_id, [])
    
    for p in module_pages:
        if p == page_name or p in page_name or page_name in p:
            return True
    return False

def filter_menu_items(role, module_id, menu_items, username=None):
    if not _company_allows(module_id):
        return []
    if role == 'Sistem Yöneticisi':
        return menu_items
    filtered = []
    for item in menu_items:
        if can_access_page(role, module_id, item, username=username):
            filtered.append(item)
    return filtered


def can_edit_master_assets(role: str, username: str = None) -> bool:
    """Varlık ve Ana Veri Merkezi yazma/düzenleme yetkisi.
    Varsayılan olarak yalnızca 'Sistem Yöneticisi' yetkili; Admin Paneli üzerinden
    herhangi bir role veya kullanıcıya '✏️ Varlık & Ana Veri Düzenleme Yetkisi' verilip geri alınabilir.
    """
    if role == 'Sistem Yöneticisi':
        return True
    return bool(
        filter_menu_items(
            role,
            'inventory',
            [MASTER_ASSET_EDIT_PERMISSION],
            username=username,
        )
    )


ALL_PLANTS_ROLES = {
    'Sistem Yöneticisi',
    'Enerji Santralleri Genel Müdür Yardımcısı',
    'Santraller İşletme Müdürü',
    'Santraller İş Zekası ve Bölge Müdürü',
    'Santraller Elektrik Altyapı ve Bölge Müdürü',
}


def _read_session_user() -> Dict[str, str]:
    """Oturumdaki kullanıcı sözlüğü (yoksa / runtime yoksa boş sözlük)."""
    try:
        import streamlit as _st_rbac

        _u = _st_rbac.session_state.get("user") or {}
        if isinstance(_u, dict):
            return _u
    except Exception:
        pass
    return {}


def has_all_plants_access(role: str = None, user_plant: str = None) -> bool:
    """Kullanıcının tüm santralleri seçip görüntüleyebilme yetkisi.
    - Üst yönetim ve Sistem Yöneticisi rolleri, plant alanı ne olursa olsun her zaman tüm santralleri görür.
    - Diğer rollerde plant alanı 'Tümü' (veya boş) ise tüm santralleri görür.
    - Argümansız çağrıda oturumdaki `user` kaydından role/plant okunur
      (oturum yoksa non-streamlit uyumluluk için boş değerlerle değerlendirilir).
    """
    if role is None and user_plant is None:
        _u = _read_session_user()
        role = _u.get("role", "")
        user_plant = _u.get("plant", "")
    if (role or '').strip() in ALL_PLANTS_ROLES:
        return True
    p = (user_plant or '').strip()
    return p in ('', 'Tümü')


def _plant_core_token(val: str) -> str:
    """Saha adını karşılaştırılabilir çekirdeğe indirger.

    Baştaki "N - " öneki, sondaki santral tipi (WPP/RES/GES/HES/SPP/HPP) ve
    Türkçe karakter duyarlılığı temizlenir:
    "9 - Saros WPP" / "Saros WPP" / "Saros RES" / "Saros" -> "saros".
    """
    s = str(val or "").strip()
    s = re.sub(r"^\s*\d+\s*-\s*", "", s)
    s = re.sub(r"\s*\([^)]*\)\s*$", "", s)
    s = re.sub(r"\s*\b(wpp|res|ges|hes|spp|hpp)\b\s*$", "", s, flags=re.IGNORECASE)
    s = s.lower()
    for _a, _b in (("ı", "i"), ("ş", "s"), ("ğ", "g"), ("ü", "u"), ("ö", "o"), ("ç", "c")):
        s = s.replace(_a, _b)
    s = re.sub(r"[^a-z0-9 ]+", "", s)
    return re.sub(r"\s+", " ", s).strip()


def get_session_user_scope(role: str = None, user_plant: str = None) -> Tuple[bool, List[str]]:
    """Oturumdaki (veya verilen) kullanıcı için `(tum_sahalar_mi, yetkili_ham_sahalar)` döndürür."""
    if role is None and user_plant is None:
        _u = _read_session_user()
        role = _u.get("role", "")
        user_plant = _u.get("plant", "")
    has_all = has_all_plants_access(role, user_plant)
    raw = [x.strip() for x in str(user_plant or "").split(",") if x.strip()]
    return has_all, raw


def is_plant_authorized(plant_id: str, role: str = None, user_plant: str = None) -> bool:
    """Tek saha için yetki denetimi (fail-closed).

    Tüm sahalara erişimi varsa True. Aksi halde boş/"Tümü"/"Tüm Santraller"
    her zaman False; yalnızca kullanıcının virgülle ayrılmış yetkili sahalarından
    biriyle tam eşleşme (case-insensitive) veya boş-olmayan çekirdek-token
    eşitliği varsa True.
    """
    if role is None and user_plant is None:
        _u = _read_session_user()
        role = _u.get("role", "")
        user_plant = _u.get("plant", "")
    if has_all_plants_access(role, user_plant):
        return True
    p = str(plant_id or "").strip()
    if not p or p in ("Tümü", "Tüm Santraller"):
        return False
    allowed = [x.strip() for x in str(user_plant or "").split(",") if x.strip()]
    if not allowed:
        return False
    pl = p.lower()
    for a in allowed:
        if pl == a.strip().lower():
            return True
    tok = _plant_core_token(p)
    if tok:
        for a in allowed:
            if _plant_core_token(a) == tok:
                return True
    return False


def filter_authorized_plants(plants, role: str = None, user_plant: str = None):
    """Çoklu-santral sayfalarında kullanıcının yalnızca yetkili olduğu santralleri döndürür.

    Eşleşme yoksa BOŞ liste döner (asla tüm santraller açılmaz).
    """
    if not plants:
        return []
    if role is None and user_plant is None:
        _u = _read_session_user()
        role = _u.get("role", "")
        user_plant = _u.get("plant", "")
    if has_all_plants_access(role, user_plant):
        return list(plants)
    return [p for p in plants if is_plant_authorized(p, role=role, user_plant=user_plant)]


def filter_df_by_authorized_plants(df, plant_col: str, role: str = None, user_plant: str = None):
    """Veri çerçevesini yetkili sahalara süzer (satır bazında fail-closed).

    - `df` boşsa/None ise olduğu gibi döner.
    - Tüm-saha yetkisi olan kullanıcı için çerçeve olduğu gibi döner.
    - Tüm-saha yetkisi OLMAYAN kullanıcı için `plant_col` kolonu yoksa veri
      sızdırmamak için boş çerçeve (`df.iloc[0:0]`) döner ve uyarı loglanır.
    """
    if df is None:
        return df
    if role is None and user_plant is None:
        _u = _read_session_user()
        role = _u.get("role", "")
        user_plant = _u.get("plant", "")
    if getattr(df, "empty", True):
        return df
    if plant_col not in getattr(df, "columns", []):
        if has_all_plants_access(role, user_plant):
            return df
        logger.warning(
            "filter_df_by_authorized_plants: '%s' kolonu bulunamadı; "
            "kısıtlı kullanıcı için boş çerçeve döndürülüyor (fail-closed).",
            plant_col,
        )
        return df.iloc[0:0]
    if has_all_plants_access(role, user_plant):
        return df
    mask = df[plant_col].astype(str).map(lambda v: is_plant_authorized(v, role=role, user_plant=user_plant))
    try:
        return df[mask.fillna(False).astype(bool)].copy()
    except Exception:
        return df[mask.fillna(False).astype(bool)]


def can_view_financial_ptf(role: str = None, user_plant: str = None, username: str = None, plant_id: str = None) -> bool:
    """Finansal PTF (USD) görünürlüğü — fail-closed SSOT.

    - `is_owner_user(username)` True ise True.
    - `(role or '').strip() in ALL_PLANTS_ROLES` ise True.
    - `Şef Teknisyen`, yalnızca kendi yetkili sahasında görür (saha izolasyonu korunur):
      `plant_id` verildiyse `is_plant_authorized` ile, verilmediyse `user_plant`
      doluysa True (boşsa fail-closed False).
    - Oturumda geçerli bir kullanıcı varken `(user_plant or '').strip() in ("Tümü", "Tüm Santraller")` ise True.
    - Boş/anonim oturumda (`""`) veya diğer tek sahalı rollerde False.
    """
    if role is None and user_plant is None and username is None and plant_id is None:
        _u = _read_session_user()
        role = _u.get("role", "")
        user_plant = _u.get("plant", "")
        try:
            import streamlit as _st_fin

            username = _st_fin.session_state.get("username") or _u.get("username", "")
        except Exception:
            username = _u.get("username", "")
    if is_owner_user(username):
        return True
    if (role or "").strip() in ALL_PLANTS_ROLES:
        return True
    if (role or "").strip() == "Şef Teknisyen":
        if not str(username or "").strip():
            return False
        if plant_id is not None:
            return bool(is_plant_authorized(plant_id, role=role, user_plant=user_plant))
        return bool(str(user_plant or "").strip())
    if str(user_plant or "").strip() in ("Tümü", "Tüm Santraller") and bool(str(username or "").strip()):
        return True
    return False


PTF_VIEW_ROLES = set(ALL_PLANTS_ROLES) | {"Şef Teknisyen"}


def can_update_financial_ptf(role: str = None, user_plant: str = None, username: str = None) -> bool:
    """Global PTF güncelleme yetkisi — yalnızca owner + tüm-saha yöneticileri.

    `Şef Teknisyen` dahil tüm tek sahalı rollerde `user_plant` 'Tümü'/'Tüm Santraller'
    olsa bile fail-closed False döner.
    """
    if role is None and user_plant is None and username is None:
        _u = _read_session_user()
        role = _u.get("role", "")
        user_plant = _u.get("plant", "")
        try:
            import streamlit as _st_fin_u

            username = _st_fin_u.session_state.get("username") or _u.get("username", "")
        except Exception:
            username = _u.get("username", "")
    if is_owner_user(username):
        return True
    if (role or "").strip() in ALL_PLANTS_ROLES:
        return True
    return False

