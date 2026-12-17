"""
UI Theme and Styling Subsystem
Borusan EnBW Enerji — Rüzgar Santrali İzleme ve Analiz Platformu

CSS enjeksiyonu, marka logoları, metrik kartları ve mobil gezinme çubuğu.
"""

import os
import base64
import logging
import streamlit as st

logger = logging.getLogger(__name__)

CSS_PATH = os.path.join(os.path.dirname(__file__), "corporate.css")

# Dosya (yol, mtime_ns, size) imzalı RAM önbelleği — her rerun'da disk I/O önlenir.
_ASSET_CACHE: dict = {"css": None, "logo": None}


def _file_sig(path: str):
    try:
        st_res = os.stat(path)
        return (os.path.abspath(path), st_res.st_mtime_ns, st_res.st_size)
    except OSError:
        return (str(path), None, None)


def get_logo_base64() -> str | None:
    """Sirket logosunu base64 doner — yol company.yaml > logo_path'tan gelir (mtime önbellekli)."""
    try:
        from config.company import get_logo_path
        company_logo = get_logo_path()
    except Exception:
        company_logo = "assets/borusan_enbw_logo.jpg"
    candidates = [
        company_logo,
        "assets/borusan_enbw_logo.jpg",
        os.path.join(os.getcwd(), "assets", "borusan_enbw_logo.jpg"),
        os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "assets", "borusan_enbw_logo.jpg")
    ]
    for path in candidates:
        if path and os.path.exists(path):
            sig = _file_sig(path)
            ent = _ASSET_CACHE.get("logo")
            if ent is not None and ent[0] == sig:
                return ent[1]
            try:
                with open(path, "rb") as f:
                    b64 = base64.b64encode(f.read()).decode("utf-8")
                _ASSET_CACHE["logo"] = (sig, b64)
                return b64
            except Exception as e:
                logger.debug(f"Logo okunamadı: {e}")
    return None


def _read_corporate_css() -> str:
    """corporate.css dosyasını mtime imzalı bellek önbelleğinden okur."""
    sig = _file_sig(CSS_PATH)
    ent = _ASSET_CACHE.get("css")
    if ent is not None and ent[0] == sig:
        return ent[1]
    css_content = ""
    if os.path.exists(CSS_PATH):
        try:
            with open(CSS_PATH, "r", encoding="utf-8") as f:
                css_content = f.read()
        except Exception as ex:
            logger.debug(f"CSS okunamadı: {ex}")
    _ASSET_CACHE["css"] = (sig, css_content)
    return css_content


_GLOBAL_SPACING_CSS = """
div[data-testid="stMainBlockContainer"] { padding-top: 0.75rem !important; padding-bottom: 1rem !important; }
header[data-testid="stHeader"] { height: 2.25rem !important; min-height: 2.25rem !important; }
section[data-testid="stSidebar"] div[data-testid="stSidebarHeader"] { height: 1.5rem !important; min-height: 1.5rem !important; padding-top: 0.25rem !important; padding-bottom: 0 !important; }
section[data-testid="stSidebar"] div[data-testid="stSidebarUserContent"] { padding-top: 0.35rem !important; }
div[data-testid="stPlotlyChart"] { background: transparent !important; }
div[data-testid="stDataFrame"] { border-radius: 12px; overflow: hidden;
    box-shadow: 0 2px 10px rgba(15,45,89,0.12); }
.page-header-container { margin-bottom: 6px !important; padding-bottom: 8px !important; }
.page-header-container img { height: 44px !important; }
div[data-testid="stMetric"], div[data-testid="stMetricLabel"] { background: transparent !important; }
/* Hayalet 16px dikey bosluk birakan bos Streamlit element kaplarini gizle */
div[data-testid="stElementContainer"]:has(> div[data-testid="stMarkdown"] > div[data-testid="stMarkdownContainer"] > style:only-child),
div[data-testid="stElementContainer"]:has(> div[data-testid="stHtml"] > style:only-child),
div[data-testid="stElementContainer"]:has(iframe[height="0"]) {
    display: none !important;
    margin: 0 !important;
    padding: 0 !important;
    height: 0 !important;
}
"""

_NORMAL_BG_CSS = """
div[data-testid="stAppViewContainer"] {
    background-image: linear-gradient(180deg, #dce7f3 0%, #e4edf5 30%, #f2eee4 60%, #f7ecdc 85%, #f8e6cf 100%) !important;
}
header[data-testid="stHeader"] {
    background: transparent !important;
}
"""

_NIGHT_BG_CSS = """
div[data-testid="stAppViewContainer"] {
    background-image: linear-gradient(180deg, #07111e 0%, #0b1526 40%, #0f1e36 80%, #13233d 100%) !important;
}
header[data-testid="stHeader"] {
    background: transparent !important;
}
"""

_PTF_BADGE_CSS = """
.metric-card { position: relative !important; overflow: visible !important; }
.ptf-badge { position: absolute; top: 8px; right: 10px; z-index: 5; }
.ptf-badge[open] { z-index: 60; }
.ptf-badge-btn { list-style: none; cursor: pointer; width: 22px; height: 22px; border-radius: 50%; display: inline-flex; align-items: center; justify-content: center; font-size: 12px; font-weight: 800; color: #0f766e; background: rgba(15, 118, 110, 0.10); border: 1px solid rgba(15, 118, 110, 0.30); user-select: none; transition: all 0.15s ease; }
.ptf-badge-btn::-webkit-details-marker { display: none; }
.ptf-badge-btn:hover, .ptf-badge[open] > .ptf-badge-btn { background: #0f766e; color: #ffffff; }
.ptf-badge-pop { position: absolute; top: 28px; right: 0; min-width: 215px; background: #0f172a; color: #f8fafc; border: 1px solid #334155; border-radius: 10px; padding: 10px 12px; box-shadow: 0 10px 26px rgba(15, 23, 42, 0.28); font-size: 11.5px; line-height: 1.45; text-align: left; }
.info-badge-btn { list-style: none; cursor: pointer; width: 20px; height: 20px; border-radius: 50%; display: inline-flex; align-items: center; justify-content: center; font-size: 11.5px; font-weight: 700; font-family: Georgia, serif; font-style: italic; color: #475569; background: rgba(100, 116, 139, 0.10); border: 1px solid rgba(100, 116, 139, 0.30); user-select: none; transition: all 0.15s ease; }
.info-badge-btn::-webkit-details-marker { display: none; }
.info-badge-btn:hover, .ptf-badge[open] > .info-badge-btn { background: #1e293b; color: #ffffff; border-color: #1e293b; }
.info-badge-pop { position: absolute; top: 26px; right: 0; width: 265px; max-width: 82vw; background: #0f172a; color: #f8fafc; border: 1px solid #334155; border-radius: 10px; padding: 10px 12px; box-shadow: 0 10px 26px rgba(15, 23, 42, 0.30); font-size: 12px; font-weight: 400; line-height: 1.45; text-align: left; white-space: normal; }
"""


def inject_corporate_css():
    """Kurumsal CSS stil dosyasını Streamlit sayfasına enjekte eder.

    Tum katmanlar (corporate.css + global daraltma + tema + zemin gradyani +
    ptf-badge) tek bir birlesik `<style>` blogunda basilir; aksi halde her
    ayri `st.markdown("<style>...")` cagrisi duzende 1rem (~16px) hayalet
    dikey bosluk birakir.
    """
    css_content = _read_corporate_css()

    if not css_content:
        # Fallback CSS
        css_content = """
        .metric-card {
            background: linear-gradient(135deg, #f8fafc, #eef2ff);
            border-radius: 12px;
            padding: 20px;
            border-left: 4px solid #007BC0;
            box-shadow: 0 2px 8px rgba(0,0,0,0.06);
            margin-bottom: 10px;
        }
        .metric-value { font-size: 28px; font-weight: 800; color: #1e293b; }
        .metric-label { font-size: 12px; color: #6b7280; text-transform: uppercase; letter-spacing: 1px; }
        """

    # Tema katmani (palet degiskenleri; varsayilan = mevcut gorunum, degisiklik yok).
    tema_css_txt = ""
    is_authenticated = bool(st.session_state.get("user") or st.session_state.get("logged_in") or st.session_state.get("username"))
    tema_anahtari = ""
    try:
        from ui.styles.themes import tema_css, aktif_tema_anahtari, apply_plotly_defaults
        tema_css_txt = tema_css() or ""
        apply_plotly_defaults()
        tema_anahtari = aktif_tema_anahtari()
    except Exception as ex:
        logger.debug(f"Tema CSS atlandi: {ex}")

    # Portal zemin gradyani: yalnizca giris yapilmisken (giris fotografi ezilmez).
    zemin_css = ""
    if is_authenticated and tema_anahtari == "normal":
        # Acik zeminli: ustte celik mavisi, altta soft turuncu.
        zemin_css = _NORMAL_BG_CSS
    elif is_authenticated and tema_anahtari == "gece_operasyon":
        zemin_css = _NIGHT_BG_CSS

    merged_css = "\n".join(
        _p for _p in (css_content, _GLOBAL_SPACING_CSS, tema_css_txt, zemin_css, _PTF_BADGE_CSS) if _p
    )
    st.markdown(f"<style>\n{merged_css}\n</style>", unsafe_allow_html=True)

    inject_turkish_calendar_locale()


def inject_turkish_calendar_locale():
    """Streamlit BaseWeb takvim açılır pencerelerindeki ay ve gün adlarını Türkçeleştirir.

    DOM yapısını veya React düğümlerini değiştirmeden yalnızca Text.nodeValue günceller;
    window.parent.__srTrCalInstalled bayrağı ile sayfa başına tek MutationObserver kurar.
    """
    try:
        import streamlit.components.v1 as components
        components.html(
            """
            <script>
            (function() {
                try {
                    const pWin = window.parent;
                    const pDoc = pWin && pWin.document;
                    if (!pDoc || pWin.__srTrCalInstalled) return;
                    pWin.__srTrCalInstalled = true;

                    const MONTHS = {
                        "January": "Ocak", "February": "Şubat", "March": "Mart",
                        "April": "Nisan", "May": "Mayıs", "June": "Haziran",
                        "July": "Temmuz", "August": "Ağustos", "September": "Eylül",
                        "October": "Ekim", "November": "Kasım", "December": "Aralık"
                    };
                    const DAYS = {
                        "Mo": "Pt", "Tu": "Sa", "We": "Ça", "Th": "Pe",
                        "Fr": "Cu", "Sa": "Ct", "Su": "Pz",
                        "Mon": "Pzt", "Tue": "Sal", "Wed": "Çar", "Thu": "Per",
                        "Fri": "Cum", "Sat": "Cmt", "Sun": "Paz"
                    };

                    function translateTree(root, includeDays) {
                        if (!root) return;
                        const walker = pDoc.createTreeWalker(root, NodeFilter.SHOW_TEXT, null);
                        let node;
                        while ((node = walker.nextNode())) {
                            const raw = node.nodeValue;
                            if (!raw) continue;
                            const trimmed = raw.trim();
                            if (!trimmed) continue;
                            if (MONTHS[trimmed]) {
                                node.nodeValue = raw.replace(trimmed, MONTHS[trimmed]);
                            } else if (includeDays && DAYS[trimmed]) {
                                node.nodeValue = raw.replace(trimmed, DAYS[trimmed]);
                            }
                        }
                    }

                    function scanCalendars() {
                        const cals = pDoc.querySelectorAll('[data-baseweb="calendar"]');
                        cals.forEach(c => translateTree(c, true));
                        const menus = pDoc.querySelectorAll('[data-baseweb="menu"], [role="listbox"]');
                        menus.forEach(m => translateTree(m, false));
                    }

                    let scheduled = false;
                    const observer = new MutationObserver(() => {
                        if (scheduled) return;
                        scheduled = true;
                        pWin.requestAnimationFrame(() => {
                            scheduled = false;
                            scanCalendars();
                        });
                    });
                    observer.observe(pDoc.body, { childList: true, subtree: true, characterData: true });
                    scanCalendars();
                } catch (e) {}
            })();
            </script>
            """,
            height=0,
            width=0,
        )
    except Exception:
        pass


def _resolve_header_date_range_badge() -> str:
    """Session state'teki aktif tarih aralığını okur ve üst başlık için şık bir rozet HTML'i döner."""
    try:
        import datetime as _dt
        import pandas as _pd

        s_val = st.session_state.get("global_start_date")
        e_val = st.session_state.get("global_end_date")
        if not s_val or not e_val:
            gdp = st.session_state.get("global_date_picker")
            if isinstance(gdp, (tuple, list)) and len(gdp) >= 2:
                s_val = s_val or gdp[0]
                e_val = e_val or gdp[1]
            elif isinstance(gdp, (tuple, list)) and len(gdp) == 1:
                s_val = s_val or gdp[0]
                e_val = e_val or gdp[0]
        if not s_val or not e_val:
            yat_d = st.session_state.get("yat_sel_tarih")
            if isinstance(yat_d, (tuple, list)) and len(yat_d) >= 2:
                s_val, e_val = yat_d[0], yat_d[1]

        if not s_val or not e_val:
            return ""

        s_ts = _pd.to_datetime(s_val, errors="coerce")
        e_ts = _pd.to_datetime(e_val, errors="coerce")
        if _pd.isna(s_ts) or _pd.isna(e_ts):
            return ""

        days = max(1, (e_ts.date() - s_ts.date()).days + 1)
        range_txt = f"{s_ts:%d.%m.%Y} – {e_ts:%d.%m.%Y}"
        return (
            "<div style='margin-left: auto; background: #f8fafc; border: 1px solid #cbd5e1; "
            "border-left: 3.5px solid #007BC0; border-radius: 8px; padding: 6px 12px; "
            "display: flex; flex-direction: column; align-items: flex-start; white-space: nowrap; "
            "box-shadow: 0 1px 3px rgba(15,23,42,0.05);'>"
            "<span style='font-size: 9.5px; font-weight: 700; color: #64748b; text-transform: uppercase; letter-spacing: 0.5px;'>Seçili Tarih Aralığı</span>"
            f"<span style='font-size: 13px; font-weight: 700; color: #0f172a; margin-top: 1px;'>📅 {range_txt} <span style='font-weight: 600; color: #007BC0;'>({days} Gün)</span></span>"
            "</div>"
        )
    except Exception:
        return ""


def render_page_header(title: str, subtitle: str, icon: str = "", border: bool = True, show_date_badge: bool = True):
    """Sayfa tepe başlığı ve kurumsal logonun standart sunumu.
    border=False: alt cizgiyi cizmez (disarida tam-boy cizgi kullanilacaksa)."""
    logo_b64 = get_logo_base64()
    date_badge_html = _resolve_header_date_range_badge() if show_date_badge else ""
    if logo_b64:
        _cizgi = ("border-bottom: 3px solid; border-image: linear-gradient(90deg, #F47B20, #007BC0) 1;"
                  if border else "")
        st.markdown(f"""
        <div class='page-header-container' style='display: flex; align-items: center; gap: 20px; flex-wrap: wrap; margin-bottom: 10px; padding-bottom: 15px; {_cizgi}'>
            <img src='data:image/jpeg;base64,{logo_b64}' style='height: 50px; mix-blend-mode: multiply;' />
            <div>
                <h1 style='margin: 0; font-size: 24px; color: #1e293b; font-weight: 700;'>{icon} {title}</h1>
                <p style='margin: 0; font-size: 12.5px; color: #6b7280; letter-spacing: 1px;'>{subtitle}</p>
            </div>
            {date_badge_html}
        </div>
        """, unsafe_allow_html=True)
    else:
        st.title(f"{icon} {title}")
        st.caption(subtitle)


def render_section_header(text: str, subtitle: str | None = None):
    """Bölüm başlığı şeridi (subtitle opsiyonel, geriye dönük uyumlu)."""
    if subtitle:
        st.markdown(
            f"<div class='section-header'>{text}<div style='font-size: 12px; font-weight: 500; opacity: 0.75; margin-top: 2px;'>{subtitle}</div></div>",
            unsafe_allow_html=True,
        )
    else:
        st.markdown(f"<div class='section-header'>{text}</div>", unsafe_allow_html=True)


def render_metric_card(
    label: str,
    value: str,
    unit: str = "",
    color: str = "blue",
    subtitle: str | None = None,
    badge_html: str = "",
    info_text: str | None = None,
):
    """Kurumsal metrik kartı bileşeni."""
    import html as _html

    unit_html = f"<span class='metric-unit'>{unit}</span>" if unit else ""
    sub_html = f"<div style='font-size: 11px; color: #64748b; margin-top: 5px; font-weight: 500; line-height: 1.3;'>{subtitle}</div>" if subtitle else ""
    if badge_html:
        badge = badge_html
    elif info_text:
        safe_info = _html.escape(info_text)
        badge = (
            "<details class='ptf-badge'>"
            "<summary class='info-badge-btn' title='Açıklamayı gör'>i</summary>"
            f"<div class='info-badge-pop'>{safe_info}</div>"
            "</details>"
        )
    else:
        badge = ""
    card_html = (
        f"<div class='metric-card {color}'>{badge}"
        f"<div class='metric-label'>{label}</div>"
        f"<div class='metric-value'>{value} {unit_html}</div>"
        f"{sub_html}"
        f"</div>"
    )
    st.markdown(card_html, unsafe_allow_html=True)


def render_mobile_navigation(active_item: str = "hub"):
    """Mobil ekranlar için sabit Alt Gezinme Çubuğu (Bottom Navigation Bar)."""
    st.markdown("""
    <style>
        .st-key-mobile_bottom_bar {
            display: none;
        }
        @media (max-width: 768px) {
            .st-key-mobile_bottom_bar {
                display: block !important;
                position: fixed !important;
                bottom: 0 !important;
                left: 0 !important;
                right: 0 !important;
                height: 62px !important;
                background: #0F2D59 !important;
                border-top: 2.5px solid #F47B20 !important;
                z-index: 999999 !important;
                box-shadow: 0 -4px 15px rgba(0,0,0,0.35) !important;
                padding: 4px 6px !important;
            }
            .st-key-mobile_bottom_bar div[data-testid="column"] {
                padding: 0 1px !important;
                min-width: 0 !important;
            }
            .st-key-mobile_bottom_bar button {
                width: 100% !important;
                min-height: 52px !important;
                height: 52px !important;
                padding: 2px 0 !important;
                border-radius: 8px !important;
                border: none !important;
                background: transparent !important;
                color: #94a3b8 !important;
                font-size: 10.5px !important;
                font-weight: 600 !important;
                line-height: 1.15 !important;
                white-space: pre-wrap !important;
                display: flex !important;
                flex-direction: column !important;
                align-items: center !important;
                justify-content: center !important;
                transition: all 0.15s ease !important;
            }
            .st-key-mobile_bottom_bar button:hover,
            .st-key-mobile_bottom_bar button:active {
                color: #ffffff !important;
                background: rgba(244, 123, 32, 0.2) !important;
            }
            .st-key-mobile_bottom_bar button[kind="primary"] {
                color: #ffffff !important;
                background: rgba(244, 123, 32, 0.3) !important;
                border-bottom: 2.5px solid #F47B20 !important;
                font-weight: 800 !important;
            }
        }
    </style>
    """, unsafe_allow_html=True)

    with st.container(key="mobile_bottom_bar"):
        c1, c2, c3, c4, c5 = st.columns(5)
        with c1:
            t1 = "primary" if active_item in ["hub", None, ""] else "secondary"
            if st.button("🏠\nPortal", key="mob_btn_hub", type=t1, width="stretch"):
                if st.session_state.get('active_module') is not None:
                    st.session_state['active_module'] = None
                    st.rerun()
        with c2:
            t2 = "primary" if active_item == "executive" else "secondary"
            if st.button("📊\nYönetici", key="mob_btn_exec", type=t2, width="stretch"):
                st.session_state['active_module'] = 'turbine'
                st.session_state['sidebar_menu_radio'] = 'Yönetici Özeti'
                st.session_state['nav_page_target'] = 'Yönetici Özeti'
                st.rerun()
        with c3:
            t3 = "primary" if active_item == "turbine" else "secondary"
            if st.button("🌀\nTürbin", key="mob_btn_turb", type=t3, width="stretch"):
                if st.session_state.get('active_module') != 'turbine':
                    st.session_state['active_module'] = 'turbine'
                    st.session_state['sidebar_menu_radio'] = 'Yönetici Özeti'
                    st.rerun()
        with c4:
            t4 = "primary" if active_item == "inventory" else "secondary"
            if st.button("📦\nDepo", key="mob_btn_inv", type=t4, width="stretch"):
                if st.session_state.get('active_module') != 'inventory':
                    st.session_state['active_module'] = 'inventory'
                    st.rerun()
        with c5:
            t5 = "primary" if active_item == "reports" else "secondary"
            if st.button("📑\nRapor", key="mob_btn_rep", type=t5, width="stretch"):
                st.session_state['active_module'] = 'turbine'
                st.session_state['sidebar_menu_radio'] = 'Otomatik Raporlama'
                st.session_state['nav_page_target'] = 'Otomatik Raporlama'
                st.rerun()


def get_all_local_ips() -> list:
    import socket
    ips = []
    try:
        raw_ips = socket.gethostbyname_ex(socket.gethostname())[2]
        for ip in raw_ips:
            if not ip.startswith("127."):
                ips.append(ip)
    except (socket.error, OSError) as ex_sock:
        logger.debug(f"Yerel IP adresleri sorgulanamadı: {ex_sock}")
    return ips


def get_local_network_ip() -> str:
    ips = get_all_local_ips()
    wifi_ips = [ip for ip in ips if ip.startswith("192.168.")]
    if wifi_ips:
        return wifi_ips[0]
    home_ips = [ip for ip in ips if ip.startswith("172.")]
    if home_ips:
        return home_ips[0]
    if ips:
        return ips[0]
    return "localhost"


def render_mobile_connect_card(port: int = 8504):
    """Sidebar veya ana ekranda cep telefonundan hızlı bağlanmak için QR kod ve IP kartı."""
    import io
    try:
        import qrcode
    except ImportError:
        logger.debug("qrcode paketi bulunamadı, mobil kart atlandı.")
        return

    ips = get_all_local_ips()
    default_ip = get_local_network_ip()

    if len(ips) > 1:
        sel_ip = st.selectbox(
            "📶 Bağlantı Ağı (Wi-Fi):",
            ips,
            index=ips.index(default_ip) if default_ip in ips else 0,
            key="sb_mobile_net_ip"
        )
    else:
        sel_ip = default_ip

    connect_url = f"http://{sel_ip}:{port}"
    qr = qrcode.QRCode(version=1, box_size=3, border=1)
    qr.add_data(connect_url)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="#0F2D59", back_color="#ffffff")

    buf = io.BytesIO()
    qr_img.save(buf, format="PNG")
    qr_b64 = base64.b64encode(buf.getvalue()).decode("utf-8")

    st.markdown(f"""
    <div style='background: #f8fafc; border: 1.5px solid #cbd5e1; border-radius: 10px; padding: 10px; text-align: center; margin-top: 6px;'>
        <div style='font-size: 11px; font-weight: 800; color: #0F2D59; text-transform: uppercase; margin-bottom: 4px;'>
            📱 Wi-Fi ile Mobil Bağlantı
        </div>
        <img src='data:image/png;base64,{qr_b64}' style='width: 110px; height: 110px; border-radius: 6px; border: 1px solid #e2e8f0; margin-bottom: 5px;' />
        <div style='font-size: 12px; color: #475569; word-break: break-all;'>
            <a href='{connect_url}' target='_blank' style='color: #007BC0; font-weight: bold; text-decoration: none;'>{connect_url}</a>
        </div>
        <div style='font-size: 10px; color: #64748b; margin-top: 4px; line-height: 1.3;'>
            Telefonunuzun bu bilgisayarla aynı Wi-Fi ağına bağlı olduğundan emin olun.
        </div>
    </div>
    """, unsafe_allow_html=True)
