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
    cfg = get_teams_config()
    if not cfg.get("enabled", True):
        return False, "Teams bildirimleri devre dışı bırakılmış."
        
    webhook_url = cfg.get("webhook_url", "").strip()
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
            # Simülasyon Modu
            log_activity(
                modul="Santral İşletme Modülü",
                menu="İşlem Kaydı",
                sekme="Teams Bildirimi",
                islem_tipi="💬 Teams Bildirimi",
                detay=f"[Teams Simülasyonu] {event_type} bildirimi oluşturuldu: [{op.get('santral')}] {op.get('sistem')} ({op.get('olay')})",
                saha=op.get('santral', '-')
            )
            return True, "Teams bildirim kartı oluşturuldu ve loglandı (Webhook URL girildiğinde doğrudan kanala basılacaktır)."
    except Exception as e:
        return False, f"Teams gönderim hatası: {e}"
