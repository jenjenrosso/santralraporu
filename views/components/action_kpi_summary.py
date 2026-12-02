"""
Aksiyon Takibi KPI Özeti ve Dağılım Grafikleri Bileşeni
Borusan EnBW Enerji - Rüzgar Santrali İşletme Platformu
"""

from datetime import datetime
import logging
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from theme import render_section_header

logger = logging.getLogger(__name__)


def compute_action_kpis(actions: list) -> dict:
    """Tek geçişte açık/kapalı aksiyon metriklerini ve anomali dağılımlarını hesaplar."""
    today_date = datetime.now().date()
    open_actions = []
    closed_actions = []
    due_reminders = []
    total_risk_mwh = 0.0
    oem_counts = {}

    anom_type_counts = {
        "Power Curve": 0,
        "Yaw Misalignment": 0,
        "Blade Pitch": 0,
        "Utility Availability": 0,
        "Diğer": 0,
    }
    anom_loss_by_type = {k: 0.0 for k in anom_type_counts}

    for a in actions:
        status_str = a.get("status", "")
        is_closed = ("Çözüldü" in status_str or "Kapatıldı" in status_str)
        loss = float(a.get("impact_mwh", 0.0) or 0.0)

        if is_closed:
            closed_actions.append(a)
        else:
            open_actions.append(a)
            total_risk_mwh += loss
            comp = a.get("target_company", "Diğer")
            oem_counts[comp] = oem_counts.get(comp, 0) + 1

            r_str = a.get("next_reminder_date")
            if r_str:
                try:
                    if datetime.strptime(r_str, "%d.%m.%Y").date() <= today_date:
                        due_reminders.append(a)
                except Exception as ex_date:
                    logger.debug(f"Hatırlatma tarihi parse uyarısı: {ex_date}")

        at = a.get("anomaly_type", "").lower()
        if "power curve" in at or "üretim" in at:
            cat = "Power Curve"
        elif "yaw" in at or "rüzgar takip" in at:
            cat = "Yaw Misalignment"
        elif "pitch" in at or "kanat" in at:
            cat = "Blade Pitch"
        elif "availability" in at or "duruş" in at or "emre amadelik" in at:
            cat = "Utility Availability"
        else:
            cat = "Diğer"
        anom_type_counts[cat] += 1
        anom_loss_by_type[cat] += loss

    top_target = max(oem_counts, key=oem_counts.get) if oem_counts else "—"
    return {
        "today_date": today_date,
        "open_actions": open_actions,
        "closed_actions": closed_actions,
        "due_reminders": due_reminders,
        "n_total": len(actions),
        "n_open": len(open_actions),
        "n_closed": len(closed_actions),
        "n_overdue": len(due_reminders),
        "total_risk_mwh": total_risk_mwh,
        "anom_type_counts": anom_type_counts,
        "anom_loss_by_type": anom_loss_by_type,
        "top_target": top_target,
    }


def render_action_kpi_and_charts(actions: list, render_html_fn) -> dict:
    """Üst KPI kartları, dairesel dağılım grafikleri ve vade uyarısını çizer."""
    kpis = compute_action_kpis(actions)
    n_total = kpis["n_total"]
    n_open = kpis["n_open"]
    n_closed = kpis["n_closed"]
    n_overdue = kpis["n_overdue"]
    due_reminders = kpis["due_reminders"]
    total_risk_mwh = kpis["total_risk_mwh"]
    anom_type_counts = kpis["anom_type_counts"]
    anom_loss_by_type = kpis["anom_loss_by_type"]
    top_target = kpis["top_target"]

    # 1. ÜST KPI ÖZET KARTLARI
    col_k1, col_k2, col_k3, col_k4 = st.columns(4)
    with col_k1:
        render_html_fn(f"""
        <div class='metric-card blue'>
            <div class='metric-label'>Toplam Aksiyon Kaydı</div>
            <div class='metric-value'>{n_total} <span class='metric-unit'>Kayıt</span></div>
            <div style='font-size: 11.5px; color: #64748b; margin-top: 4px;'>Açık: {n_open} · Kapanan: {n_closed}</div>
        </div>
        """)
    with col_k2:
        render_html_fn(f"""
        <div class='metric-card orange'>
            <div class='metric-label'>Açık (Süreçte) Aksiyon</div>
            <div class='metric-value'>{n_open} <span class='metric-unit'>Adet</span></div>
            <div style='font-size: 11.5px; color: #64748b; margin-top: 4px;'>Toplamın %{(n_open/n_total*100) if n_total>0 else 0:.0f}'i</div>
        </div>
        """)
    with col_k3:
        badge_col = "red" if due_reminders else "green"
        render_html_fn(f"""
        <div class='metric-card {badge_col}'>
            <div class='metric-label'>Takip Vadesi Gelen</div>
            <div class='metric-value'>{n_overdue} <span class='metric-unit'>Aksiyon</span></div>
            <div style='font-size: 11.5px; color: #64748b; margin-top: 4px;'>Kritik Bekleme Süresi</div>
        </div>
        """)
    with col_k4:
        render_html_fn(f"""
        <div class='metric-card purple'>
            <div class='metric-label'>Risk Altındaki Kayıp</div>
            <div class='metric-value'>{total_risk_mwh:,.1f} <span class='metric-unit'>MWh</span></div>
            <div style='font-size: 11.5px; color: #64748b; margin-top: 4px;'>Başlıca Muhatap: <strong>{top_target}</strong></div>
        </div>
        """)

    # 2. DAİRESEL ANALİZ GRAFİKLERİ
    render_section_header("🍩 Aksiyon Durumu ve Anomali Dinamikleri (Dairesel Dağılım)")
    col_pie1, col_pie2 = st.columns(2)

    with col_pie1:
        stat_labels = ["Açık (Süreçte)", "Çözüldü & Kapatıldı"]
        stat_values = [n_open, n_closed]
        stat_colors = ["#F47B20", "#10b981"]
        n_on_track = max(0, n_open - n_overdue)
        if n_overdue > 0:
            stat_labels = ["Açık (Normal Süreçte)", "Takip Vadesi Geçen", "Çözüldü & Kapatıldı"]
            stat_values = [n_on_track, n_overdue, n_closed]
            stat_colors = ["#3b82f6", "#ef4444", "#10b981"]

        fig_pie_stat = go.Figure(data=[go.Pie(
            labels=stat_labels,
            values=stat_values,
            hole=0.55,
            marker=dict(colors=stat_colors),
            textinfo='label+percent+value',
            texttemplate='<b>%{label}</b><br>%{value} adet (%{percent})',
            hoverinfo='label+value+percent'
        )])
        fig_pie_stat.update_layout(
            title="<b>Aksiyon Çözüm & Takip Durumu</b>",
            annotations=[dict(text=f"<b>{n_total}</b><br>Toplam", x=0.5, y=0.5, font_size=16, showarrow=False)],
            template='plotly_white',
            height=340,
            margin=dict(l=20, r=20, t=50, b=20),
            showlegend=False
        )
        st.plotly_chart(fig_pie_stat, width="stretch")

    with col_pie2:
        anom_active_cats = {k: v for k, v in anom_type_counts.items() if v > 0}
        if not anom_active_cats:
            anom_active_cats = {"Power Curve": 0, "Yaw Misalignment": 0, "Blade Pitch": 0, "Utility Availability": 0}

        color_map_anom = {
            "Power Curve": "#007BC0",
            "Yaw Misalignment": "#8b5cf6",
            "Blade Pitch": "#f59e0b",
            "Utility Availability": "#dc2626",
            "Diğer": "#64748b"
        }
        anom_labels = list(anom_active_cats.keys())
        anom_vals = list(anom_active_cats.values())
        anom_cols = [color_map_anom.get(k, "#64748b") for k in anom_labels]

        fig_pie_anom = go.Figure(data=[go.Pie(
            labels=anom_labels,
            values=anom_vals,
            hole=0.55,
            marker=dict(colors=anom_cols),
            textinfo='label+percent+value',
            texttemplate='<b>%{label}</b><br>%{value} bildirim (%{percent})',
            hoverinfo='label+value+percent'
        )])
        fig_pie_anom.update_layout(
            title="<b>Anomali Dinamikleri Dağılımı (Kategori Bazında)</b>",
            annotations=[dict(text=f"<b>{sum(anom_vals)}</b><br>Bildirim", x=0.5, y=0.5, font_size=16, showarrow=False)],
            template='plotly_white',
            height=340,
            margin=dict(l=20, r=20, t=50, b=20),
            showlegend=False
        )
        st.plotly_chart(fig_pie_anom, width="stretch")

    # 3. 4 ANOMALİ TÜRÜ MİNİ KARTLARI
    mini_cards = [
        ("📈 POWER CURVE", "Power Curve", "#eff6ff", "#bfdbfe", "#007BC0", "#1e40af"),
        ("🧭 YAW OFFSET HATASI", "Yaw Misalignment", "#fbf5ff", "#e9d5ff", "#8b5cf6", "#6b21a8"),
        ("📐 BLADE PITCH", "Blade Pitch", "#fffbeb", "#fde68a", "#f59e0b", "#92400e"),
        ("⚡ UTILITY AVAILABILITY", "Utility Availability", "#fef2f2", "#fecaca", "#dc2626", "#991b1b"),
    ]
    cols_mini = st.columns(4)
    for col_m, (lbl, cat_k, bg_c, bd_c, ac_c, tx_c) in zip(cols_mini, mini_cards):
        with col_m:
            render_html_fn(f"""
            <div style='background: {bg_c}; border: 1px solid {bd_c}; border-top: 3px solid {ac_c}; border-radius: 8px; padding: 10px 14px; text-align: center;'>
                <div style='font-size: 11px; color: {tx_c}; font-weight: bold;'>{lbl}</div>
                <div style='font-size: 20px; font-weight: 800; color: {ac_c}; margin: 2px 0;'>{anom_type_counts[cat_k]} <span style='font-size: 12px; font-weight: normal;'>aksiyon</span></div>
                <div style='font-size: 11px; color: #64748b;'>Kayıp: <b>{anom_loss_by_type[cat_k]:,.1f} MWh</b></div>
            </div>
            """)

    if due_reminders:
        render_html_fn(f"""
        <div style='background: #fef2f2; border-left: 4px solid #dc2626; border-radius: 8px; padding: 14px 18px; margin: 15px 0 20px 0;'>
            <div style='display: flex; align-items: center; gap: 10px;'>
                <span style='font-size: 20px;'>⏰</span>
                <div>
                    <strong style='color: #991b1b; font-size: 14px;'>Dikkat: {len(due_reminders)} adet açık aksiyonun takip vadesi dolmuştur!</strong>
                    <div style='color: #7f1d1d; font-size: 12.5px; margin-top: 3px;'>
                        Vadesi dolmuş açık aksiyonlarınızı aşağıdaki tablodan seçerek durum ve gelişme notu güncelleyebilirsiniz.
                    </div>
                </div>
            </div>
        </div>
        """)

    with st.expander("📜 Bildirim & Hatırlatma İletim Günlüğü (Audit Log)", expanded=False):
        from utils.action_tracker import get_notification_logs
        notif_logs = get_notification_logs(limit=25)
        if notif_logs:
            df_notifs = pd.DataFrame(notif_logs)[['sent_at', 'action_id', 'channel', 'recipient', 'status', 'idempotency_key']]
            df_notifs.columns = ['Zaman', 'Aksiyon ID', 'Kanal', 'Alıcı', 'Durum', 'Idempotency Key (SHA-256)']
            st.dataframe(df_notifs, width="stretch", hide_index=True)
        else:
            st.caption("Henüz kayıtlı bildirim günlüğü bulunmuyor.")

    return kpis
