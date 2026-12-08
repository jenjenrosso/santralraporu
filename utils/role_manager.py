import os
import json
import logging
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
            '🔬 DGA Yağ Analizi [Demo]',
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
            '🌳 Varlık Ağacı & Alt Ekipmanlar',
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
            'Tüm Hava ve Üretim Tahmin Analizleri'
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
        'operations': ['📝 İşlem Kaydı [Test Aşamasında]', '🛑 Majör Duruş Listesi', '⚡ Şalt Arıza Bakım ve Duruş Listesi', '🔬 DGA Yağ Analizi [Demo]'],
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
        'forecast': ['Tüm Hava ve Üretim Tahmin Analizleri']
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
            '🔬 DGA Yağ Analizi [Demo]',
        ],
        'analysis': [],
        'inventory': _inventory_view_pages(),
        'forecast': ['Tüm Hava ve Üretim Tahmin Analizleri']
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


def load_role_permissions():
    if os.path.exists(ROLE_PERMISSIONS_FILE):
        try:
            with open(ROLE_PERMISSIONS_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
                if isinstance(data, dict) and data:
                    data = _normalize_legacy_inventory_pages(data)
                    data = _ensure_universal_operations_pages(data)
                    data['Sistem Yöneticisi'] = {
                        'modules': list(ALL_MODULES.keys()),
                        'pages': {mod: ALL_MODULES[mod]['pages'][:] for mod in ALL_MODULES.keys()}
                    }
                    return data
        except Exception as e:
            logger.debug("sessiz gecildi [Exception/gec] load_role_permissions: %s", e)
            
    defaults = get_default_permissions()
    save_role_permissions(defaults)
    return defaults

def save_role_permissions(permissions_dict):
    os.makedirs(os.path.dirname(ROLE_PERMISSIONS_FILE), exist_ok=True)
    permissions_dict['Sistem Yöneticisi'] = {
        'modules': list(ALL_MODULES.keys()),
        'pages': {mod: ALL_MODULES[mod]['pages'][:] for mod in ALL_MODULES.keys()}
    }
    with open(ROLE_PERMISSIONS_FILE, 'w', encoding='utf-8') as f:
        json.dump(permissions_dict, f, ensure_ascii=False, indent=4)

def get_user_overrides():
    perms = load_role_permissions()
    return perms.get("_user_overrides", {})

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
    """Sirket seviyesi anahtar (company.yaml > modules). Kapaliysa rol ne olursa olsun gizlenir."""
    try:
        from config.company import get_module_enabled
        return bool(get_module_enabled(module_id))
    except Exception:
        return True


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
    perms = load_role_permissions()
    role_perm = perms.get(role, {})
    allowed_modules = role_perm.get('modules', [])
    return module_id in allowed_modules

# Yalnızca mskaraoglu kullanıcısına özel sayfalar ve bileşenler
OWNER_USERNAME = "mskaraoglu"
OWNER_ONLY_PAGES = (
    "🌐 NVIDIA FourCastNet (AI Global Tahmin)",
    "🗺️ ERA5 İklim & Rüzgar Sapma Haritası",
)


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
    perms = load_role_permissions()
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


def has_all_plants_access(role: str = None, user_plant: str = None) -> bool:
    """Kullanıcının tüm santralleri seçip görüntüleyebilme yetkisi.
    - Üst yönetim ve Sistem Yöneticisi rolleri, plant alanı ne olursa olsun her zaman tüm santralleri görür.
    - Diğer rollerde plant alanı 'Tümü' (veya boş) ise tüm santralleri görür.
    """
    if (role or '').strip() in ALL_PLANTS_ROLES:
        return True
    p = (user_plant or '').strip()
    return p in ('', 'Tümü')


def filter_authorized_plants(plants, role: str = None, user_plant: str = None):
    """Çoklu-santral sayfalarında kullanıcının yalnızca yetkili olduğu santralleri döndürür."""
    if not plants:
        return []
    if role is None and user_plant is None:
        try:
            import streamlit as _st_rbac
            _u = _st_rbac.session_state.get("user") or {}
            role = _u.get("role", "")
            user_plant = _u.get("plant", "")
        except Exception:
            return list(plants)
    if has_all_plants_access(role, user_plant):
        return list(plants)
    allowed = {x.strip().lower() for x in str(user_plant or "").split(",") if x.strip()}
    if not allowed:
        return list(plants)
    filtered = [p for p in plants if str(p).strip().lower() in allowed or any(a in str(p).strip().lower() for a in allowed)]
    return filtered

