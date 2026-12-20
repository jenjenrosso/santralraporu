import os
import json
import sqlite3
import threading
import logging
import hashlib
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

try:
    from config.data_paths import oku_ortak as _dp_ortak
    ACTIONS_FILE = str(_dp_ortak('action_records.json'))
    ACTIONS_DB_FILE = str(_dp_ortak('actions.db'))
    USERS_FILE = str(_dp_ortak('users.json'))
except Exception:
    _dp_base = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'data')
    ACTIONS_FILE = os.path.join(_dp_base, 'action_records.json')
    ACTIONS_DB_FILE = os.path.join(_dp_base, 'actions.db')
    USERS_FILE = os.path.join(_dp_base, 'users.json')

_actions_db_lock = threading.Lock()
_actions_db_initialized = False

KNOWN_DOMAINS = {
    'vestas.com': 'Vestas (OEM)',
    'siemensgamesa.com': 'Siemens Gamesa (OEM)',
    'siemens.com': 'Siemens Energy (OEM)',
    'nordex-online.com': 'Nordex (OEM)',
    'ge.com': 'GE Vernova (OEM)',
    'vernova.com': 'GE Vernova (OEM)',
    'teias.gov.tr': 'TEİAŞ (Şebeke / Trafo)',
    'epias.com.tr': 'EPİAŞ',
    'enerjisa.com': 'Enerjisa',
    'borusan.com': 'Borusan EnBW (Saha / Teknik)',
    'borusanenbw.com.tr': 'Borusan EnBW (Saha / Teknik)',
    'borusanenbwenerji.com': 'Borusan EnBW (Saha / Teknik)',
    'borusanenbw.com': 'Borusan EnBW (Saha / Teknik)',
}


def _get_actions_db_conn():
    os.makedirs(os.path.dirname(ACTIONS_DB_FILE) or "data", exist_ok=True)
    conn = sqlite3.connect(ACTIONS_DB_FILE, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


def init_actions_storage():
    """ACID garantili SQLite altyapısını, actions, notifications ve outbox tablolarını başlatır."""
    global _actions_db_initialized
    if _actions_db_initialized:
        return
    with _actions_db_lock:
        if _actions_db_initialized:
            return
        try:
            with _get_actions_db_conn() as conn:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS actions (
                        id TEXT PRIMARY KEY,
                        plant TEXT,
                        target_company TEXT,
                        target_person TEXT,
                        subject TEXT,
                        anomaly_type TEXT,
                        status TEXT,
                        created_at TEXT,
                        json_payload TEXT NOT NULL,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_actions_plant ON actions(plant);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_actions_status ON actions(status);")

                conn.execute("""
                    CREATE TABLE IF NOT EXISTS notifications (
                        id TEXT PRIMARY KEY,
                        action_id TEXT,
                        channel TEXT,
                        recipient TEXT,
                        sent_at TEXT,
                        idempotency_key TEXT UNIQUE,
                        status TEXT,
                        error TEXT,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_notif_idempotency ON notifications(idempotency_key);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_notif_action_id ON notifications(action_id);")

                conn.execute("""
                    CREATE TABLE IF NOT EXISTS notification_queue (
                        id TEXT PRIMARY KEY,
                        action_id TEXT,
                        channel TEXT,
                        recipient TEXT,
                        payload TEXT,
                        scheduled_for TEXT,
                        status TEXT DEFAULT 'PENDING',
                        retry_count INTEGER DEFAULT 0,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_queue_status ON notification_queue(status);")
                conn.commit()

                # Migration: SQLite tablosu boşsa ve JSON dosyası varsa taşı
                cur = conn.execute("SELECT COUNT(*) FROM actions")
                if cur.fetchone()[0] == 0 and os.path.exists(ACTIONS_FILE):
                    try:
                        with open(ACTIONS_FILE, 'r', encoding='utf-8') as f:
                            j_data = json.load(f)
                        if isinstance(j_data, list):
                            for act in j_data:
                                conn.execute("""
                                    INSERT OR REPLACE INTO actions (
                                        id, plant, target_company, target_person, subject,
                                        anomaly_type, status, created_at, json_payload
                                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                                """, (
                                    act.get('id'),
                                    act.get('plant', '-'),
                                    act.get('target_company', '-'),
                                    act.get('target_person', '-'),
                                    act.get('subject', '-'),
                                    act.get('anomaly_type', '-'),
                                    act.get('status', 'Açık'),
                                    act.get('created_at', ''),
                                    json.dumps(act, ensure_ascii=False)
                                ))
                            conn.commit()
                    except Exception as me:
                        logger.warning(f"Actions JSON migration uyarısı: {me}")
            _actions_db_initialized = True
        except Exception as e:
            logger.error(f"Actions DB başlatma hatası: {e}")


def compute_idempotency_key(action_id: str, date_str: str, recipient: str, channel: str = "email") -> str:
    """Aksiyon, tarih/döngü, alıcı ve kanal bazında deterministik SHA-256 idempotency anahtarı üretir."""
    raw = f"{str(action_id).strip()}_{str(date_str).strip()}_{str(recipient).strip()}_{str(channel).strip()}".lower()
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def get_notification_logs(action_id: str = None, limit: int = 50) -> list:
    """Gönderilen veya başarısız olan bildirim loglarını döner."""
    init_actions_storage()
    try:
        with _get_actions_db_conn() as conn:
            if action_id:
                cur = conn.execute("""
                    SELECT id, action_id, channel, recipient, sent_at, idempotency_key, status, error, created_at
                    FROM notifications
                    WHERE action_id = ?
                    ORDER BY created_at DESC
                    LIMIT ?
                """, (action_id, limit))
            else:
                cur = conn.execute("""
                    SELECT id, action_id, channel, recipient, sent_at, idempotency_key, status, error, created_at
                    FROM notifications
                    ORDER BY created_at DESC
                    LIMIT ?
                """, (limit,))
            rows = cur.fetchall()
            return [dict(r) for r in rows]
    except Exception as e:
        logger.error(f"Bildirim geçmişi okuma hatası: {e}")
        return []


def load_actions():
    """ACID SQLite WAL veritabanından aksiyon listesini okur; gerekirse JSON fallback yapar."""
    init_actions_storage()
    try:
        with _get_actions_db_conn() as conn:
            cur = conn.execute("SELECT json_payload FROM actions ORDER BY created_at DESC")
            rows = cur.fetchall()
            actions = []
            for r in rows:
                try:
                    act_obj = json.loads(r['json_payload'])
                    actions.append(act_obj)
                except (json.JSONDecodeError, TypeError) as ex_act:
                    logger.debug(f"Action json_payload parse atlandı: {ex_act}")
            if actions:
                return actions
    except Exception as e:
        logger.warning(f"SQLite actions okuma hatası, JSON fallback: {e}")

    # Fallback to ACTIONS_FILE
    if os.path.exists(ACTIONS_FILE):
        try:
            with open(ACTIONS_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
                if isinstance(data, list):
                    return data
        except Exception as je:
            logger.error(f"Fallback actions.json okuma hatası: {je}")
    return []


def save_actions(actions_list):
    """Aksiyonları ACID SQLite veritabanına ve eşzamanlı olarak atomik JSON'a kaydeder."""
    init_actions_storage()
    with _actions_db_lock:
        try:
            with _get_actions_db_conn() as conn:
                for act in actions_list:
                    conn.execute("""
                        INSERT OR REPLACE INTO actions (
                            id, plant, target_company, target_person, subject,
                            anomaly_type, status, created_at, json_payload
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        act.get('id'),
                        act.get('plant', '-'),
                        act.get('target_company', '-'),
                        act.get('target_person', '-'),
                        act.get('subject', '-'),
                        act.get('anomaly_type', '-'),
                        act.get('status', 'Açık'),
                        act.get('created_at', ''),
                        json.dumps(act, ensure_ascii=False)
                    ))
                # Listede olmayan silinmiş aksiyonları DB'den de temizle
                cur = conn.execute("SELECT id FROM actions")
                db_ids = [row[0] for row in cur.fetchall()]
                current_ids = {act.get('id') for act in actions_list if act.get('id')}
                for db_id in db_ids:
                    if db_id not in current_ids:
                        conn.execute("DELETE FROM actions WHERE id = ?", (db_id,))
                conn.commit()
        except Exception as e:
            logger.error(f"SQLite actions kaydetme hatası: {e}")

        # Atomik JSON senkronizasyonu
        try:
            os.makedirs(os.path.dirname(ACTIONS_FILE), exist_ok=True)
            tmp_file = f"{ACTIONS_FILE}.tmp"
            with open(tmp_file, 'w', encoding='utf-8') as f:
                json.dump(actions_list, f, ensure_ascii=False, indent=4)
            os.replace(tmp_file, ACTIONS_FILE)
        except Exception as je:
            logger.warning(f"Actions JSON senkronizasyon hatası: {je}")

def resolve_target_entity(emails):
    """
    E-posta adres listesinden firma adı ve kişi adını otomatik ayrıştırır.
    """
    if not emails:
        return 'Bilinmeyen Firma', 'Belirtilmedi'
        
    primary_email = emails[0].strip().lower()
    
    # 1. Kullanıcılar dosyasından ad eşleştirmesi
    user_name = None
    if os.path.exists(USERS_FILE):
        try:
            with open(USERS_FILE, 'r', encoding='utf-8') as f:
                users_data = json.load(f)
                for u_k, u_v in users_data.items():
                    if str(u_v.get('email', '')).strip().lower() == primary_email:
                        user_name = u_v.get('name')
                        break
        except (OSError, json.JSONDecodeError) as ex_u:
            logger.debug(f"Kullanıcı dosyası okuma atlandı: {ex_u}")
            
    # E-posta adresinden isim türetme (Örn: murat.ozsahin@... -> Murat Özşahin)
    if not user_name:
        local_part = primary_email.split('@')[0]
        parts = local_part.replace('_', '.').replace('-', '.').split('.')
        clean_parts = [p.capitalize() for p in parts if p.isalpha() and len(p) > 1]
        user_name = ' '.join(clean_parts) if clean_parts else local_part
        
    # 2. Domain'den firma eşleştirmesi
    domain_part = primary_email.split('@')[-1] if '@' in primary_email else ''
    company_name = KNOWN_DOMAINS.get(domain_part)
    
    if not company_name:
        d_base = domain_part.split('.')[0] if '.' in domain_part else domain_part
        company_name = f"{d_base.capitalize()} (Dış Servis / Tedarikçi)" if d_base else "Harici Firma"
        
    return company_name, user_name

_CLOSED_STATUS_MARKERS = ('Çözüldü', 'Kapatıldı', 'Tamamlandı', 'İptal')


def _is_action_open(act):
    return not any(m in str(act.get('status', '')) for m in _CLOSED_STATUS_MARKERS)


def _period_bounds(period_str):
    """'01.06.2026 – 31.07.2026' gibi dönem metninden (başlangıç, bitiş) tarihleri çıkarır."""
    import re
    try:
        ds = re.findall(r'(\d{2})\.(\d{2})\.(\d{4})', str(period_str or ''))
        if not ds:
            return None
        ds = sorted(datetime(int(y), int(m), int(d)) for d, m, y in ds)
        return ds[0], ds[-1]
    except Exception:
        return None


def _extend_period(old_period, new_period):
    """Eski dönemi yeni raporun dönemiyle genişletir (en erken başlangıç, en geç bitiş)."""
    bo, bn = _period_bounds(old_period), _period_bounds(new_period)
    if not bo:
        return new_period or old_period
    if not bn:
        return old_period
    s = min(bo[0], bn[0])
    e = max(bo[1], bn[1])
    return f"{s.strftime('%d.%m.%Y')} – {e.strftime('%d.%m.%Y')}"


def _extract_deviation_pct(deviation_desc):
    import re
    try:
        m = re.search(r'%\s*(\d+(?:[.,]\d+)?)', str(deviation_desc or ''))
        if m:
            return m.group(1).replace('.', ',')
    except Exception as e_dev_pct:
        logger.debug("Sapma yüzdesi çıkarılamadı: %s", e_dev_pct)
    return None


def _find_open_matching_action(actions, plant, turbines, anomaly_type):
    """Aynı santral + aynı arıza tipi + aynı türbin setinde AÇIK kayıt varsa döndürür."""
    try:
        want = set(turbines or [])
    except Exception:
        want = set()
    for a in actions or []:
        try:
            if not _is_action_open(a):
                continue
            if str(a.get('plant', '')) != str(plant or ''):
                continue
            if str(a.get('anomaly_type', '')) != str(anomaly_type or ''):
                continue
            have = a.get('turbines', [])
            have = set(have if isinstance(have, list) else [have])
            if have == want and want:
                return a
        except Exception as e_match:
            logger.debug("Açık aksiyon eşleşmesi atlandı: %s", e_match)
            continue
    return None


def _merge_period_report(act, new_impact, new_period, new_deviation_pct, user_name, now, now_str):
    """
    Kapanmamış olaya ait yeni dönem raporunu mevcut açık kayda işler:
    dönem genişler, risk kümülatif toplanır, sapma güncellenir, tarihçeye
    açıklayıcı not düşülür. Mükerrer dönem tekrarında risk iki kez sayılmaz.
    """
    old_period = act.get('analysis_period', 'Belirtilmedi')
    old_impact = float(act.get('impact_mwh', 0) or 0)
    try:
        add_impact = float(new_impact or 0)
    except Exception:
        add_impact = 0.0
    bo, bn = _period_bounds(old_period), _period_bounds(new_period)
    duplicate_period = bool(bo and bn and bn[0] >= bo[0] and bn[1] <= bo[1])
    new_total = round(old_impact if duplicate_period else (old_impact + add_impact), 1)
    new_period_str = _extend_period(old_period, new_period)
    dev_txt = f" %{new_deviation_pct}" if new_deviation_pct else ""
    if duplicate_period:
        note = (
            f"🔄 {now_str} tarihli dönem raporu mevcut açık kayıtla birleştirildi (yeni kayıt açılmadı)."
            f" Bu dönem ({new_period}) zaten takipte olduğundan toplam risk değişmedi ({new_total:,.1f} MWh)."
            f" Güncel sapma:{dev_txt}."
            f" Olay kapanmadıkça gelen her dönem raporu bu kayda işlenmeye devam edecek."
        )
    else:
        note = (
            f"🔄 {now_str} tarihli dönem raporu mevcut açık kayıtla birleştirildi (yeni kayıt açılmadı):"
            f" dönem {old_period} → {new_period_str};"
            f" dönem sapması{dev_txt}; dönem kaybı {add_impact:,.1f} MWh eklendi,"
            f" toplam risk {old_impact:,.1f} → {new_total:,.1f} MWh."
            f" Olay kapanmadıkça gelen her dönem raporu bu kayda işlenmeye devam edecek."
        )
    act['analysis_period'] = new_period_str
    act['impact_mwh'] = new_total
    act['priority'] = "Yüksek" if new_total > 100 else ("Orta" if new_total > 30 else "Normal")
    try:
        interval = int(act.get('reminder_interval_days', 7) or 7)
    except Exception:
        interval = 7
    act['next_reminder_date'] = (now + timedelta(days=interval)).strftime('%d.%m.%Y') if interval > 0 else act.get('next_reminder_date')
    try:
        hist = act.setdefault('history', [])
        hist.append({"date": now_str, "user": user_name or "Sistem",
                     "action": "Dönem Raporu Birleştirildi", "note": note})
    except Exception as e_hist:
        logger.debug("Dönem raporu geçmiş kaydı atlandı: %s", e_hist)
    return act


def _next_daily_action_id(actions, now_dt) -> str:
    """Gün içi mevcut en yüksek `ACT-YYYYMMDD-NNN` sıra numarasının +1'ini üretir.

    Mevcut kayıt sayımına dayanmadığı için aradan bir kayıt silindiğinde
    mevcut bir ID'yi yeniden üretip `INSERT OR REPLACE` ile ezmez.
    """
    prefix = f"ACT-{now_dt.strftime('%Y%m%d')}-"
    max_seq = 0
    for act in actions or []:
        if not isinstance(act, dict):
            continue
        aid = str(act.get("id") or "")
        if not aid.startswith(prefix):
            continue
        tail = aid[len(prefix):]
        seq_part = tail.split("-", 1)[0]
        if seq_part.isdigit():
            max_seq = max(max_seq, int(seq_part))
    return f"{prefix}{max_seq + 1:03d}"


def create_action(    plant,
    turbines,
    anomaly_type,
    subject,
    recipients,
    cc_list=None,
    created_by="Mehmet Sait Karaoğlu",
    impact_mwh=0.0,
    deviation_desc="",
    notes="",
    analysis_period="",
    initial_reminder_days=7,
    split_by_turbine=False,
    per_turbine_details=None
):
    """
    Anomali bildirim e-postası atıldığında otomatik açık aksiyon kaydı oluşturur.
    split_by_turbine=True ise veya birden çok türbin varsa her türbin için ayrı tekil aksiyon kaydı açar.
    """
    actions = load_actions()
    now = datetime.now()
    now_str = now.strftime('%d.%m.%Y %H:%M')
    
    company_name, person_name = resolve_target_entity(recipients)
    next_rem_date = (now + timedelta(days=initial_reminder_days)).strftime('%d.%m.%Y') if initial_reminder_days > 0 else None
    
    turb_list = turbines if isinstance(turbines, list) else [turbines]
    
    if split_by_turbine and len(turb_list) > 1:
        created_records = []
        details_map = {}
        if per_turbine_details:
            if isinstance(per_turbine_details, dict):
                details_map = per_turbine_details
            elif isinstance(per_turbine_details, list):
                for item in per_turbine_details:
                    if isinstance(item, dict) and 'turbine' in item:
                        details_map[item['turbine']] = item
        
        n_turbs = len(turb_list)
        even_loss = round(impact_mwh / n_turbs, 1) if n_turbs > 0 else 0.0
        batch_id = _next_daily_action_id(actions, now)
        
        for idx, t in enumerate(turb_list):
            t_info = details_map.get(t, {})
            t_impact = float(t_info.get('impact_mwh', even_loss))
            # Kapanmamış olayın yeni dönem raporu: yeni kayıt açma, mevcudu güncelle.
            _match = _find_open_matching_action(actions, plant, [t], anomaly_type)
            if _match is not None:
                try:
                    _dev = t_info.get('deviation_pct')
                    _dev_txt = f"{float(_dev):.1f}".replace('.', ',') if _dev is not None else _extract_deviation_pct(deviation_desc)
                except Exception:
                    _dev_txt = _extract_deviation_pct(deviation_desc)
                _merge_period_report(_match, t_impact, analysis_period, _dev_txt, created_by, now, now_str)
                if per_turbine_details:
                    try:
                        _match['per_turbine_details'] = per_turbine_details
                    except Exception as e_det_batch:
                        logger.debug("Türbin detayı işlenemedi: %s", e_det_batch)
                created_records.append(_match)
                continue
            t_action_id = f"{batch_id}-{t}"
            
            clean_cat = anomaly_type.split('/')[0].strip() if '/' in anomaly_type else anomaly_type
            t_subject = f"[{clean_cat}] {plant} — {t} Takip & Müdahale Aksiyonu"
            
            extra_desc = ""
            if 'downtime_hours' in t_info:
                extra_desc += f" (Duruş: {t_info['downtime_hours']:.1f} sa"
            if 'availability_pct' in t_info:
                extra_desc += f", Emre Amadelik: %{t_info['availability_pct']:.1f}"
            if 'deviation_pct' in t_info:
                extra_desc += f", Sapma: %{t_info['deviation_pct']:.1f}"
            if extra_desc: extra_desc += ")"
            
            t_desc = f"{t} türbini için {analysis_period or 'seçili dönem'} performans takibi{extra_desc}"
            
            rec = {
                "id": t_action_id,
                "plant": plant,
                "turbines": [t],
                "anomaly_type": anomaly_type,
                "subject": t_subject,
                "recipients": recipients,
                "cc_list": cc_list or [],
                "target_company": company_name,
                "target_person": person_name,
                "created_by": created_by,
                "created_at": now_str,
                "status": "Açık (Yanıt Bekleniyor)",
                "priority": "Yüksek" if t_impact > 100 else ("Orta" if t_impact > 30 else "Normal"),
                "impact_mwh": round(t_impact, 1),
                "analysis_period": analysis_period or "Belirtilmedi",
                "deviation_desc": t_desc,
                "notes": notes,
                "reminder_interval_days": initial_reminder_days,
                "next_reminder_date": next_rem_date,
                "reminder_count": 0,
                "last_reminder_date": None,
                "closure_date": None,
                "closure_notes": None,
                "parent_batch_id": batch_id,
                "history": [
                    {
                        "date": now_str,
                        "user": created_by,
                        "action": "Oluşturuldu",
                        "note": f"Toplu bildirimden ({batch_id}) türbin bazlı tekil aksiyon olarak açıldı. Muhatap: '{company_name}' ({person_name})."
                    }
                ]
            }
            created_records.append(rec)
            actions.insert(0, rec)
            
        save_actions(actions)
        return created_records[0] if created_records else None
    else:
        # Tekil veya toplu standart aksiyon kaydı — önce kapanmamış eşleşme ara.
        _match_single = _find_open_matching_action(actions, plant, turb_list, anomaly_type)
        if _match_single is not None:
            _merge_period_report(_match_single, impact_mwh, analysis_period,
                                 _extract_deviation_pct(deviation_desc),
                                 created_by, now, now_str)
            if per_turbine_details:
                try:
                    _match_single['per_turbine_details'] = per_turbine_details
                except Exception as e_det_single:
                    logger.debug("Türbin detayı işlenemedi: %s", e_det_single)
            save_actions(actions)
            return _match_single
        # Tekil veya toplu standart aksiyon kaydı
        action_id = _next_daily_action_id(actions, now)
        new_record = {
            "id": action_id,
            "plant": plant,
            "turbines": turb_list,
            "anomaly_type": anomaly_type,
            "subject": subject,
            "recipients": recipients,
            "cc_list": cc_list or [],
            "target_company": company_name,
            "target_person": person_name,
            "created_by": created_by,
            "created_at": now_str,
            "status": "Açık (Yanıt Bekleniyor)",
            "priority": "Yüksek" if impact_mwh > 100 else ("Orta" if impact_mwh > 30 else "Normal"),
            "impact_mwh": round(impact_mwh, 1),
            "analysis_period": analysis_period or "Belirtilmedi",
            "deviation_desc": deviation_desc,
            "notes": notes,
            "reminder_interval_days": initial_reminder_days,
            "next_reminder_date": next_rem_date,
            "reminder_count": 0,
            "last_reminder_date": None,
            "closure_date": None,
            "closure_notes": None,
            "per_turbine_details": per_turbine_details,
            "history": [
                {
                    "date": now_str,
                    "user": created_by,
                    "action": "Oluşturuldu",
                    "note": f"Anomali bildirimi e-postası '{company_name}' ({person_name}) muhatabına gönderildi. Otomatik aksiyon takibi başlatıldı."
                }
            ]
        }
        actions.insert(0, new_record)
        save_actions(actions)
        return new_record


def add_action(action_dict_or_plant, **kwargs):
    """
    Uyumluluk fonksiyonu: Dict veya bağımsız parametreler alarak create_action çağrısı yapar.
    """
    if isinstance(action_dict_or_plant, dict):
        d = action_dict_or_plant
        turbs = d.get('turbines') or ([d['turbine']] if 'turbine' in d else ['WTG'])
        return create_action(
            plant=d.get('plant', 'Genel'),
            turbines=turbs,
            anomaly_type=d.get('anomaly_type') or d.get('action_title', 'AI Heyeti Teşhisi'),
            subject=d.get('subject') or d.get('action_title', 'AI Heyeti Kök Neden Teşhisi'),
            recipients=d.get('recipients', ['saha@borusanenbw.com']),
            notes=d.get('description', '') or d.get('notes', ''),
            created_by=d.get('created_by', d.get('source', "3'lü AI Heyeti (Root Cause Council)"))
        )
    return create_action(plant=action_dict_or_plant, **kwargs)

def split_action_by_turbines(action_id, user_name="Sistem"):
    """
    Birden fazla türbin içeren toplu bir aksiyon kaydını,
    her bir türbin için bağımsız takip edilebilen tekil aksiyon kartlarına ayrıştırır.
    """
    actions = load_actions()
    target_idx = None
    target_act = None
    for idx, a in enumerate(actions):
        if a.get('id') == action_id:
            target_idx = idx
            target_act = a
            break
            
    if target_act is None:
        return False, "Aksiyon bulunamadı."
        
    turbines = target_act.get('turbines', [])
    if len(turbines) <= 1:
        return False, "Bu aksiyonda zaten tek bir türbin bulunmaktadır."
        
    now_str = datetime.now().strftime('%d.%m.%Y %H:%M')
    n_turbs = len(turbines)
    total_impact = float(target_act.get('impact_mwh', 0.0))
    impact_per_turb = round(total_impact / n_turbs, 1) if n_turbs > 0 else 0.0

    details_map = {}
    pt_details = target_act.get('per_turbine_details')
    if pt_details:
        if isinstance(pt_details, dict):
            details_map = pt_details
        elif isinstance(pt_details, list):
            for item in pt_details:
                if isinstance(item, dict) and 'turbine' in item:
                    details_map[item['turbine']] = item

    if not details_map:
        plant_val = target_act.get('plant', '')
        from config.data_paths import oku_event as _dp_oku_ev
        ev_file = str(_dp_oku_ev(plant_val))
        if os.path.exists(ev_file):
            try:
                import pandas as pd
                df_ev_split = pd.read_parquet(ev_file)
                period_str = target_act.get('analysis_period', '')
                if '–' in period_str or '-' in period_str:
                    sep = '–' if '–' in period_str else '-'
                    parts = period_str.split(sep)
                    if len(parts) == 2:
                        d_start = pd.to_datetime(parts[0].strip(), errors='coerce', dayfirst=True)
                        d_end = pd.to_datetime(parts[1].strip() + " 23:59:59", errors='coerce', dayfirst=True)
                        t_col = 'Time from' if 'Time from' in df_ev_split.columns else df_ev_split.columns[0]
                        df_ev_split[t_col] = pd.to_datetime(df_ev_split[t_col], errors='coerce')
                        if pd.notnull(d_start) and pd.notnull(d_end):
                            df_ev_split = df_ev_split[(df_ev_split[t_col] >= d_start) & (df_ev_split[t_col] <= d_end)]

                lost_cols = [c for c in df_ev_split.columns if any(k in c.lower() for k in ['lost', 'kayıp'])]
                dur_cols = [c for c in df_ev_split.columns if any(k in c.lower() for k in ['duration', 'süre']) and 'min' in c.lower()]
                turb_cols = [c for c in df_ev_split.columns if any(k in c.lower() for k in ['turbine', 'türbin'])]

                if lost_cols and turb_cols:
                    tc = turb_cols[0]
                    lc = lost_cols[0]
                    dc = dur_cols[0] if dur_cols else None
                    df_ev_split['calc_loss_mwh'] = pd.to_numeric(df_ev_split[lc], errors='coerce').fillna(0) / 1000.0
                    df_ev_split['calc_dur_h'] = (pd.to_numeric(df_ev_split[dc], errors='coerce').fillna(0) / 60.0) if dc else 0.0

                    grp = df_ev_split[df_ev_split[tc].isin(turbines)].groupby(tc).agg({'calc_loss_mwh': 'sum', 'calc_dur_h': 'sum'}).reset_index()
                    for _, r_g in grp.iterrows():
                        details_map[r_g[tc]] = {
                            "impact_mwh": round(float(r_g['calc_loss_mwh']), 1),
                            "downtime_hours": round(float(r_g['calc_dur_h']), 1)
                        }
            except (KeyError, ValueError, TypeError) as ex_dm:
                logger.debug(f"Details map okuma atlandı: {ex_dm}")

    new_actions = []
    base_id = target_act['id']
    
    for t in turbines:
        t_id = f"{base_id}-{t}"
        clean_cat = target_act.get('anomaly_type', 'Aksiyon').split('/')[0].strip()
        t_subj = f"[{clean_cat}] {target_act.get('plant')} — {t} Takip & Müdahale Aksiyonu"
        
        t_info = details_map.get(t, {})
        t_actual_impact = float(t_info.get('impact_mwh', impact_per_turb))
        t_dur_info = t_info.get('downtime_hours', None)
        t_dev_desc = f"{t} türbini için {target_act.get('analysis_period', '')} dönemi aksiyon kaydı"
        if t_dur_info is not None:
            t_dev_desc += f" ({t_dur_info:.1f} sa duruş, {t_actual_impact:,.1f} MWh kayıp)."
        else:
            t_dev_desc += "."
        
        t_act = {
            "id": t_id,
            "plant": target_act.get('plant'),
            "turbines": [t],
            "anomaly_type": target_act.get('anomaly_type'),
            "subject": t_subj,
            "recipients": target_act.get('recipients', []),
            "cc_list": target_act.get('cc_list', []),
            "target_company": target_act.get('target_company'),
            "target_person": target_act.get('target_person'),
            "created_by": target_act.get('created_by'),
            "created_at": target_act.get('created_at', now_str),
            "status": target_act.get('status', 'Açık (Yanıt Bekleniyor)'),
            "priority": target_act.get('priority', 'Orta'),
            "impact_mwh": round(t_actual_impact, 1),
            "analysis_period": target_act.get('analysis_period', ''),
            "deviation_desc": t_dev_desc,
            "notes": target_act.get('notes', ''),
            "reminder_interval_days": target_act.get('reminder_interval_days', 7),
            "next_reminder_date": target_act.get('next_reminder_date'),
            "reminder_count": target_act.get('reminder_count', 0),
            "last_reminder_date": target_act.get('last_reminder_date'),
            "closure_date": None,
            "closure_notes": None,
            "parent_batch_id": base_id,
            "history": [
                {
                    "date": now_str,
                    "user": user_name or target_act.get('created_by', 'Sistem'),
                    "action": "Türbin Bazlı Ayrıştırıldı",
                    "note": f"'{base_id}' numaralı toplu bildirimden {t} türbini için bağımsız tekil aksiyon olarak ayrıştırıldı."
                }
            ]
        }
        new_actions.append(t_act)
        
    # Eski toplu aksiyonu çıkarıp yerine ayrıştırılmış türbin aksiyonlarını ekle
    actions.pop(target_idx)
    for n_a in reversed(new_actions):
        actions.insert(target_idx, n_a)
        
    save_actions(actions)
    return True, f"Aksiyon başarıyla {len(new_actions)} adet bağımsız türbin aksiyonuna ayrıştırıldı."

def update_action_recipients(action_id, recipients, cc_list=None, updated_by="Kullanıcı"):
    """Aksiyonun alıcı (To) ve bilgi (CC) e-posta listelerini günceller."""
    actions = load_actions()
    updated = False
    now_str = datetime.now().strftime('%d.%m.%Y %H:%M')

    for act in actions:
        if act['id'] == action_id:
            if isinstance(recipients, str):
                recipients = [r.strip() for r in recipients.replace(',', ';').split(';') if r.strip()]
            if cc_list is not None and isinstance(cc_list, str):
                cc_list = [c.strip() for c in cc_list.replace(',', ';').split(';') if c.strip()]

            act['recipients'] = recipients
            if cc_list is not None:
                act['cc_list'] = cc_list

            company_name, person_name = resolve_target_entity(recipients)
            if company_name and company_name != "Belirtilmedi":
                act['target_company'] = company_name
            if person_name and person_name != "İlgili Birim":
                act['target_person'] = person_name

            act.setdefault('history', []).append({
                "date": now_str,
                "user": updated_by,
                "action": "Alıcı Listesi Güncellendi",
                "note": f"Alıcı (To): {'; '.join(recipients)} | CC: {'; '.join(cc_list or [])}"
            })
            updated = True
            break

    if updated:
        save_actions(actions)
    return updated

def add_action_note(action_id, user_name, note_text, new_status=None):
    actions = load_actions()
    updated = False
    now_str = datetime.now().strftime('%d.%m.%Y %H:%M')
    
    for act in actions:
        if act['id'] == action_id:
            if new_status:
                act['status'] = new_status
            act.setdefault('history', []).append({
                "date": now_str,
                "user": user_name,
                "action": "Güncelleme",
                "note": note_text
            })
            updated = True
            break
    if updated:
        save_actions(actions)
    return updated

def close_action(action_id, user_name, closure_notes=""):
    actions = load_actions()
    updated = False
    now_str = datetime.now().strftime('%d.%m.%Y %H:%M')
    
    for act in actions:
        if act['id'] == action_id:
            act['status'] = "Çözüldü & Kapatıldı"
            act['closure_date'] = now_str
            act['closure_notes'] = closure_notes
            act['next_reminder_date'] = None
            act.setdefault('history', []).append({
                "date": now_str,
                "user": user_name,
                "action": "Kapatıldı",
                "note": f"Aksiyon başarıyla çözüldü ve kapatıldı. Not: {closure_notes}"
            })
            updated = True
            break
    if updated:
        save_actions(actions)
    return updated

def reopen_action(action_id, user_name, reopen_notes=""):
    """Kapatılmış bir aksiyon kaydını tekrar açık duruma getirir."""
    actions = load_actions()
    updated = False
    now_str = datetime.now().strftime('%d.%m.%Y %H:%M')
    
    for act in actions:
        if act['id'] == action_id:
            act['status'] = "Açık (Yanıt Bekleniyor)"
            act['closure_date'] = None
            act['closure_notes'] = None
            act.setdefault('history', []).append({
                "date": now_str,
                "user": user_name,
                "action": "Yeniden Açıldı",
                "note": f"Aksiyon yeniden açıldı. {reopen_notes}".strip()
            })
            updated = True
            break
    if updated:
        save_actions(actions)
    return updated

def delete_action(action_id):
    actions = load_actions()
    new_actions = [act for act in actions if act['id'] != action_id]
    if len(new_actions) != len(actions):
        save_actions(new_actions)
        return True
    return False


# SLA / MTTR analitiği `services/action_analytics_and_mailer.py` altındadır.
from services.action_analytics_and_mailer import (  # noqa: E402, F401
    parse_action_datetime,
    _init_agg_entry,
    _update_agg_entry,
    calculate_performance_metrics,
)
