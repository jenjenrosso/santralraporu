import os
import requests
import datetime
import logging
from audit_logger import log_activity

logger = logging.getLogger(__name__)

try:
    from config.data_paths import oku_ortak as _dp_ortak
    TEAMS_CONFIG_FILE = str(_dp_ortak("teams_config.json"))
except Exception:
    TEAMS_CONFIG_FILE = "data/teams_config.json"

def _get_ssl_verify():
    """
    Kurumsal ve güvenli SSL doğrulamasını yapılandırır:
    - Kurumsal ağlar için REQUESTS_CA_BUNDLE veya CURL_CA_BUNDLE tanımlı ise özel CA sertifikası kullanılır.
    - Varsayılan olarak her zaman standart güvenli SSL doğrulaması (True) zorunludur.
    """
    ca_bundle = os.getenv("REQUESTS_CA_BUNDLE") or os.getenv("CURL_CA_BUNDLE")
    if ca_bundle and os.path.exists(ca_bundle):
        return ca_bundle
    return True

def get_teams_config():
    """Teams Webhook yapılandırmasını ConfigRepository (SQLite WAL) üzerinden döner."""
    from repositories.config_repository import get_teams_config as repo_get_teams_config
    return repo_get_teams_config()


def save_teams_config(cfg):
    """Teams Webhook yapılandırmasını ConfigRepository (SQLite WAL) üzerinden kaydeder."""
    from repositories.config_repository import save_teams_config as repo_save_teams_config
    return repo_save_teams_config(cfg)

def send_teams_operation_notification(op, event_type="OPEN", user_str=""):
    """
    Yeni bir işlem kaydı açıldığında (OPEN) veya kapatıldığında (CLOSE)
    Microsoft Teams kanalına zengin formatlı bildirim kartı iletir.
    Kurumsal SSL Proxy ve Power Platform Workflows tam uyumludur.
    """
    cfg = get_teams_config() or {}
    # `enabled` anahtarı yoksa fail-closed kapalı kabul edilir.
    if not cfg.get("enabled", False):
        return False, "Teams bildirimleri devre dışı bırakılmış."

    webhook_url = str(cfg.get("webhook_url") or "").strip()
    is_open = (event_type.upper() == "OPEN")
    
    # Kart Başlığı ve Renkleri
    if is_open:
        title = f"🔴 [YENİ İŞLEM BAŞLATILDI] {op.get('santral', 'Santral')} — {op.get('sistem', 'Sistem')}"
        theme_color = "DC2626"  # Kırmızı
        status_text = f"🔴 {op.get('durum', 'Aktif')}"
        action_summary = "Yeni bir arıza / operasyonel işlem kaydı sisteme girildi ve teknik ekiplerin takibine alındı."
    else:
        title = f"🟢 [İŞLEM TAMAMLANDI & ÇÖZÜLDÜ] {op.get('santral', 'Santral')} — {op.get('sistem', 'Sistem')}"
        theme_color = "16A34A"  # Yeşil
        status_text = "🟢 Pasif (Tamamlandı)"
        action_summary = "Arıza / bakım işlemi başarıyla giderilmiş ve kapanış aksiyonu sisteme işlenmiştir."

    facts = [
        {"name": "🏭 Santral / Saha:", "value": str(op.get('santral', '-'))},
        {"name": "⚙️ Sistem / Ekipman:", "value": str(op.get('sistem', '-'))},
        {"name": "⚡ Olay Türü:", "value": str(op.get('olay', '-'))},
        {"name": "📌 İşlem Durumu:", "value": status_text},
        {"name": "🕒 Başlangıç Zamanı:", "value": str(op.get('baslangic_tarihi', '-'))}
    ]
    
    if not is_open:
        facts.append({"name": "🏁 Bitiş / Kapanış Zamanı:", "value": str(op.get('bitis_tarihi', datetime.datetime.now().strftime('%Y-%m-%d %H:%M')))})
        facts.append({"name": "👤 Kapatan Yetkili:", "value": str(op.get('kapatan', user_str))})
    else:
        facts.append({"name": "👤 Kaydı Açan:", "value": str(op.get('kaydeden', user_str))})

    try:
        from config.company import brand_text as _tbt
        _tb = _tbt()
    except Exception:
        _tb = ""
    # 1. Klasik MessageCard Formatı (Teams Webhook)
    card_payload = {
        "@type": "MessageCard",
        "@context": "http://schema.org/extensions",
        "themeColor": theme_color,
        "summary": title,
        "sections": [{
            "activityTitle": f"🌪️ **{_tb} · SANTRAL OPERASYON BİLDİRİMİ**",
            "activitySubtitle": f"İşlem Kaydı #{op.get('id', 'ISL-000')} · {datetime.datetime.now().strftime('%d.%m.%Y %H:%M')}",
            "activityImage": "https://img.icons8.com/color/96/wind-turbine.png",
            "text": f"### {title}\n{action_summary}",
            "facts": facts,
            "markdown": True
        }]
    }

    if op.get('aciklama'):
        card_payload["sections"].append({
            "title": "📝 **İlk Tespit & Olay Açıklaması:**",
            "text": str(op.get('aciklama', '-')),
            "markdown": True
        })
        
    if not is_open and op.get('kapanis_aksiyonu'):
        card_payload["sections"].append({
            "title": "✅ **Alınan Çözüm Aksiyonu (Nasıl Tamamlandı?):**",
            "text": str(op.get('kapanis_aksiyonu', '-')),
            "markdown": True
        })

    # 2. Modern Power Automate / Workflows / Power Platform Adaptive Card Formatı (v1.2 Tam Uyumlu)
    adaptive_facts = [{"title": f['name'], "value": f['value']} for f in facts]
    adaptive_body = [
        {
            "type": "TextBlock",
            "size": "Medium",
            "weight": "Bolder",
            "text": f"🌪️ {_tb} · {title}",
            "color": "Attention" if is_open else "Good"
        },
        {
            "type": "TextBlock",
            "text": f"İşlem Kaydı: #{op.get('id', 'ISL-000')} · {datetime.datetime.now().strftime('%d.%m.%Y %H:%M')}",
            "isSubtle": True,
            "spacing": "None"
        },
        {
            "type": "FactSet",
            "facts": adaptive_facts
        }
    ]
    if op.get('aciklama'):
        adaptive_body.append({
            "type": "TextBlock",
            "text": f"**İlk Tespit:** {op.get('aciklama')}",
            "wrap": True
        })
    if not is_open and op.get('kapanis_aksiyonu'):
        adaptive_body.append({
            "type": "TextBlock",
            "text": f"**Çözüm Aksiyonu:** {op.get('kapanis_aksiyonu')}",
            "wrap": True,
            "color": "Good"
        })

    adaptive_card = {
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "type": "AdaptiveCard",
        "version": "1.2",
        "body": adaptive_body,
        "msteams": {
            "width": "Full"
        }
    }

    # Hem Power Automate Workflows hem de standart Webhook için evrensel hibrit paket
    summary_md = f"🌪️ **{_tb} · {title}**\n\n{action_summary}\n\n* **Santral:** {op.get('santral', '-')}\n* **Sistem:** {op.get('sistem', '-')}\n* **Olay:** {op.get('olay', '-')}\n* **Durum:** {status_text}\n* **Zaman:** {op.get('baslangic_tarihi', '-')}\n* **Açıklama:** {op.get('aciklama', '-')}"
    if not is_open and op.get('kapanis_aksiyonu'):
        summary_md += f"\n* **Çözüm:** {op.get('kapanis_aksiyonu')}"

    adaptive_card_payload = {
        "type": "message",
        "title": title,
        "text": summary_md,
        "message": summary_md,
        "summary": title,
        "id": op.get('id', 'ISL-000'),
        "santral": str(op.get('santral', '-')),
        "sistem": str(op.get('sistem', '-')),
        "olay": str(op.get('olay', '-')),
        "durum": status_text,
        "baslangic_tarihi": str(op.get('baslangic_tarihi', '-')),
        "bitis_tarihi": str(op.get('bitis_tarihi', '-')),
        "aciklama": str(op.get('aciklama', '-')),
        "kapanis_aksiyonu": str(op.get('kapanis_aksiyonu', '-')),
        "kaydeden": str(op.get('kaydeden', user_str)),
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.adaptive",
                "contentUrl": None,
                "content": adaptive_card
            }
        ]
    }

    # Canlı Webhook Kontrolü
    is_live_url = webhook_url and webhook_url.startswith("http") and (
        "office.com" in webhook_url or 
        "logic.azure.com" in webhook_url or 
        "powerplatform.com" in webhook_url or 
        "powerautomate.com" in webhook_url or 
        "webhook" in webhook_url
    )
    
    try:
        if is_live_url:
            is_workflow = ("logic.azure.com" in webhook_url or "powerplatform" in webhook_url or "powerautomate" in webhook_url)
            chosen_payload = adaptive_card_payload if is_workflow else card_payload
            
            ssl_verify = _get_ssl_verify()
            response = requests.post(
                webhook_url, 
                json=chosen_payload, 
                headers={"Content-Type": "application/json"}, 
                timeout=12,
                verify=ssl_verify
            )
            
            # Eğer 400 dönerse diğer formatı dene (Otomatik Fallback)
            if response.status_code not in [200, 202]:
                fallback_payload = card_payload if chosen_payload == adaptive_card_payload else adaptive_card_payload
                response = requests.post(
                    webhook_url, 
                    json=fallback_payload, 
                    headers={"Content-Type": "application/json"}, 
                    timeout=12,
                    verify=ssl_verify
                )

            if response.status_code in [200, 202]:
                log_activity(
                    modul="Santral İşletme Modülü",
                    menu="İşlem Kaydı",
                    sekme="Teams Bildirimi",
                    islem_tipi="💬 Teams Bildirimi",
                    detay=f"Microsoft Teams kanalına {event_type} bildirimi başarıyla iletildi: [{op.get('santral')}] {op.get('sistem')} ({op.get('olay')})",
                    saha=op.get('santral', '-')
                )
                return True, "Microsoft Teams kanalına bildirim kartı başarıyla iletildi! 🎉"
            else:
                return False, f"Teams Webhook Yanıt Hatası (HTTP {response.status_code}): {response.text[:120]}"
        else:
            # Boş ya da geçersiz/yanlış yazılmış URL: gerçek gönderim yapılmadı,
            # başarı izlenimi vermeden açık hata döndür (fail-closed).
            try:
                log_activity(
                    modul="Santral İşletme Modülü",
                    menu="İşlem Kaydı",
                    sekme="Teams Bildirimi",
                    islem_tipi="💬 Teams Bildirimi",
                    detay=f"[Teams Gönderilmedi] Geçersiz/boş webhook URL nedeniyle {event_type} bildirimi iletilemedi: [{op.get('santral')}] {op.get('sistem')} ({op.get('olay')})",
                    saha=op.get('santral', '-')
                )
            except Exception as ex_log:
                logger.warning("Teams gönderilemedi log kaydı yazılamadı: %s", ex_log)
            return False, (
                "Teams bildirimi gönderilmedi: geçerli bir Webhook URL tanımlı değil "
                "(URL boş, http(s) değil veya desteklenen bir Teams/Power Automate adresi değil)."
            )
    except Exception as e:
        return False, f"Teams gönderim hatası: {e}"


def get_webhook_for_plant(plant_name: str):
    """
    Santrale özel webhook varsa onu, yoksa genel webhook_url'yi döner.
    Dönüş: (url, source) -> source in ('plant', 'global', 'none')
    """
    cfg = get_teams_config() or {}
    plant_map = cfg.get("plant_webhooks") or {}
    if isinstance(plant_map, dict) and plant_name:
        direct = str(plant_map.get(plant_name) or "").strip()
        if direct:
            return direct, "plant"
        p_low = str(plant_name).strip().lower()
        for k, v in plant_map.items():
            if str(k).strip().lower() == p_low and str(v or "").strip():
                return str(v).strip(), "plant"
    global_url = str(cfg.get("webhook_url") or "").strip()
    if global_url:
        return global_url, "global"
    return "", "none"


def save_plant_webhook(plant_name: str, webhook_url: str, as_global: bool = False):
    """Santral bazlı veya genel Teams webhook URL'sini ConfigRepository'ye kaydeder."""
    cfg = get_teams_config() or {}
    url_clean = str(webhook_url or "").strip()
    if as_global:
        cfg["webhook_url"] = url_clean
    else:
        pm = dict(cfg.get("plant_webhooks") or {})
        if url_clean:
            pm[str(plant_name)] = url_clean
        else:
            pm.pop(str(plant_name), None)
        cfg["plant_webhooks"] = pm
    cfg.setdefault("enabled", True)
    save_teams_config(cfg)


def send_teams_before_after_card(
    plant_name: str,
    turbine: str,
    intervention_date_str: str,
    before_range_str: str,
    after_range_str: str,
    dev_before_str: str,
    dev_after_str: str,
    improvement_str: str,
    est_gain_str: str,
    image_bytes: bytes = b"",
    image_mime: str = "image/jpeg",
    note: str = "",
    sender_name: str = "",
    webhook_url_override: str = "",
):
    """
    Müdahale Öncesi / Sonrası Power Curve özet kartını (kompakt grafik görseli dahil)
    ilgili santralin (veya genel) Microsoft Teams webhook kanalına iletir.
    """
    import base64

    webhook_url = str(webhook_url_override or "").strip()
    source_lbl = "özel"
    if not webhook_url:
        webhook_url, source_lbl = get_webhook_for_plant(plant_name)

    if not webhook_url:
        return False, "Bu santral için (veya genel) kayıtlı bir Teams Webhook URL bulunamadı."

    try:
        from config.company import brand_text as _tbt
        _tb = _tbt()
    except Exception:
        _tb = "Santral Raporu"

    title = f"📈 {plant_name} · {turbine} — Müdahale Öncesi / Sonrası Power Curve"
    facts = [
        {"title": "🏭 Santral:", "value": str(plant_name)},
        {"title": "🌀 Türbin:", "value": str(turbine)},
        {"title": "📅 Müdahale Tarihi:", "value": str(intervention_date_str)},
        {"title": "🔵 Öncesi / 🟠 Sonrası:", "value": f"{before_range_str}  →  {after_range_str}"},
        {"title": "📊 Öncesi / Sonrası Sapma:", "value": f"{dev_before_str}  →  {dev_after_str}"},
        {"title": "📈 Net İyileşme:", "value": str(improvement_str)},
        {"title": "⚡ Tahmini Aylık Kazanç:", "value": str(est_gain_str)},
    ]
    if sender_name:
        facts.append({"title": "👤 Paylaşan:", "value": str(sender_name)})

    body = [
        {
            "type": "TextBlock",
            "size": "Medium",
            "weight": "Bolder",
            "text": title,
            "wrap": True,
        },
        {
            "type": "TextBlock",
            "text": f"{_tb} · {datetime.datetime.now().strftime('%d.%m.%Y %H:%M')}",
            "isSubtle": True,
            "spacing": "None",
        },
        {"type": "FactSet", "facts": facts},
    ]
    if note:
        body.append({"type": "TextBlock", "text": f"**Not:** {note}", "wrap": True})

    img_b64 = ""
    if image_bytes:
        img_b64 = base64.b64encode(image_bytes).decode("ascii")
        body.append({
            "type": "Image",
            "url": f"data:{image_mime};base64,{img_b64}",
            "size": "Stretch",
            "altText": f"{plant_name} {turbine} Power Curve",
        })

    adaptive_card = {
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "type": "AdaptiveCard",
        "version": "1.2",
        "body": body,
        "msteams": {"width": "Full"},
    }
    payload = {
        "type": "message",
        "title": title,
        "santral": str(plant_name),
        "turbin": str(turbine),
        "image_mime": image_mime,
        "image_base64": img_b64,
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.adaptive",
                "contentUrl": None,
                "content": adaptive_card,
            }
        ],
    }

    try:
        ssl_verify = _get_ssl_verify()
        resp = requests.post(
            webhook_url,
            json=payload,
            headers={"Content-Type": "application/json"},
            timeout=15,
            verify=ssl_verify,
        )
        # Eğer Teams 413/400 döndürürse (bazı kanallarda base64 görsel boyut/politika engeli),
        # görselsiz özet kartla yeniden dene ve kullanıcıya açıkça bildir.
        if resp.status_code not in (200, 202) and img_b64:
            body_no_img = [b for b in body if b.get("type") != "Image"]
            adaptive_card_no_img = dict(adaptive_card, body=body_no_img)
            payload_no_img = {
                "type": "message",
                "title": title,
                "santral": str(plant_name),
                "turbin": str(turbine),
                "attachments": [
                    {
                        "contentType": "application/vnd.microsoft.card.adaptive",
                        "contentUrl": None,
                        "content": adaptive_card_no_img,
                    }
                ],
            }
            resp2 = requests.post(
                webhook_url,
                json=payload_no_img,
                headers={"Content-Type": "application/json"},
                timeout=15,
                verify=ssl_verify,
            )
            if resp2.status_code in (200, 202):
                log_activity(
                    modul="Türbin Teknik Analiz",
                    menu="Performans ve Güç Eğrisi",
                    sekme="Müdahale Öncesi/Sonrası",
                    islem_tipi="💬 Teams Bildirimi",
                    detay=f"Teams kartı (görsel reddedildi HTTP {resp.status_code}, metin özeti iletildi): {plant_name} / {turbine}",
                    saha=plant_name,
                )
                return True, f"Teams kanalı gömülü görseli kabul etmedi (HTTP {resp.status_code}); KPI özet kartı metin olarak başarıyla iletildi ({source_lbl} webhook)."
            return False, f"Teams Webhook Hatası (HTTP {resp.status_code} / {resp2.status_code}): {resp.text[:160]}"

        if resp.status_code in (200, 202):
            log_activity(
                modul="Türbin Teknik Analiz",
                menu="Performans ve Güç Eğrisi",
                sekme="Müdahale Öncesi/Sonrası",
                islem_tipi="💬 Teams Bildirimi",
                detay=f"Müdahale Öncesi/Sonrası görselli kartı Teams'e iletildi: {plant_name} / {turbine} ({len(image_bytes)/1024:.1f} KB)",
                saha=plant_name,
            )
            return True, f"Görselli Power Curve kartı Teams kanalına başarıyla iletildi ({source_lbl} webhook, {len(image_bytes)/1024:.1f} KB)."
        return False, f"Teams Webhook Yanıt Hatası (HTTP {resp.status_code}): {resp.text[:160]}"
    except Exception as exc:
        return False, f"Teams gönderim hatası: {exc}"
