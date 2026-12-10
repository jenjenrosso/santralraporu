# -*- coding: utf-8 -*-
"""SCADA ve Event Log yüklemeleri için tam ekran durum katmanı ve kalıcı onay penceresi."""
from __future__ import annotations

import html
import streamlit as st


def render_upload_overlay(placeholder, title: str, detail: str = "") -> None:
    """Yükleme devam ederken ekranın ortasında büyük, belirgin bir durum kartı gösterir."""
    safe_title = html.escape(str(title or "Dosya Yükleniyor..."))
    safe_detail = html.escape(str(detail or ""))
    detail_html = (
        f"<div style='margin-top:10px; font-size:14px; color:#475569; line-height:1.5;'>{safe_detail}</div>"
        if safe_detail
        else ""
    )
    placeholder.markdown(
        f"""
        <style>
        @keyframes _agy_spin {{
            0% {{ transform: rotate(0deg); }}
            100% {{ transform: rotate(360deg); }}
        }}
        </style>
        <div style="position:fixed; inset:0; background:rgba(15,23,42,0.58); backdrop-filter:blur(3px);
                    z-index:999999; display:flex; align-items:center; justify-content:center; padding:24px;">
            <div style="background:#ffffff; border-radius:16px; padding:32px 38px; max-width:480px; width:100%;
                        box-shadow:0 24px 60px rgba(15,23,42,0.35); border-top:6px solid #007BC0; text-align:center;">
                <div style="width:54px; height:54px; margin:0 auto 18px auto; border:5px solid #e2e8f0;
                            border-top:5px solid #007BC0; border-radius:50%; animation:_agy_spin 0.9s linear infinite;"></div>
                <div style="font-size:21px; font-weight:800; color:#0f172a;">{safe_title}</div>
                {detail_html}
                <div style="margin-top:16px; font-size:12px; color:#64748b;">
                    Lütfen işlem tamamlanana kadar sayfayı kapatmayın.
                </div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _play_upload_notification_sound(state: str = "success") -> None:
    """Yükleme tamamlandığında veya hata verdiğinde tek seferlik bildirim sesi çalar."""
    # 1. Yerel Windows sistem bildirimi (sekme arka plandayken veya simge durumundayken de duyulur)
    try:
        import winsound
        icon = winsound.MB_ICONASTERISK if state == "success" else winsound.MB_ICONHAND
        winsound.MessageBeep(icon)
    except Exception:
        pass

    # 2. Tarayıcı Web Audio API (harici ses dosyası gerektirmez, ağ üzerinden bağlananlarda da çalışır)
    try:
        import streamlit.components.v1 as components

        notes_js = "[[523.25, 0.0, 0.14], [659.25, 0.13, 0.22]]" if state == "success" else "[[330.0, 0.0, 0.16], [261.63, 0.16, 0.24]]"
        components.html(
            f"""
            <script>
            (function() {{
                try {{
                    const AudioCtx = window.AudioContext || window.webkitAudioContext;
                    if (!AudioCtx) return;
                    const ctx = new AudioCtx();
                    const notes = {notes_js};
                    const now = ctx.currentTime;
                    notes.forEach(([freq, offset, dur]) => {{
                        const osc = ctx.createOscillator();
                        const gain = ctx.createGain();
                        osc.type = 'sine';
                        osc.frequency.setValueAtTime(freq, now + offset);
                        gain.gain.setValueAtTime(0.001, now + offset);
                        gain.gain.exponentialRampToValueAtTime(0.12, now + offset + 0.02);
                        gain.gain.exponentialRampToValueAtTime(0.001, now + offset + dur);
                        osc.connect(gain);
                        gain.connect(ctx.destination);
                        osc.start(now + offset);
                        osc.stop(now + offset + dur + 0.02);
                    }});
                }} catch (e) {{}}
            }})();
            </script>
            """,
            height=0,
            width=0,
        )
    except Exception:
        pass


def set_upload_result_modal(state: str, title: str, detail: str = "") -> None:
    """Yükleme tamamlandığında veya hata verdiğinde kalıcı onay penceresi için sonucu kaydeder."""
    st.session_state["_upload_modal_result"] = {
        "state": state,
        "title": str(title or ""),
        "detail": str(detail or ""),
        "sound_played": False,
    }


@st.dialog("Dosya Yükleme Durumu", width="small")
def _show_upload_result_dialog(res: dict) -> None:
    state = res.get("state", "success")
    title = res.get("title", "")
    detail = res.get("detail", "")
    if not res.get("sound_played", False):
        res["sound_played"] = True
        _play_upload_notification_sound(state)
    if state == "success":
        st.success(f"### ✅ {title}")
    else:
        st.error(f"### ❌ {title}")
    if detail:
        st.markdown(detail)
    st.markdown("<div style='margin-top:8px;'></div>", unsafe_allow_html=True)
    if st.button("Tamam", type="primary", use_container_width=True, key="btn_close_upload_result_modal"):
        st.session_state.pop("_upload_modal_result", None)
        st.rerun()


def render_pending_upload_result_modal() -> None:
    """Kullanıcı 'Tamam' diyene kadar yükleme sonucunu ekranın ortasında tutar."""
    res = st.session_state.get("_upload_modal_result")
    if isinstance(res, dict) and res.get("title"):
        _show_upload_result_dialog(res)


_ACTION_RESULT_DIALOGS: dict = {}


def _get_action_result_dialog(dialog_title: str, close_key: str):
    """Başlıklı kalıcı sonuç diyaloğu (başlık/kapatma anahtarına göre önbellekli).

    Streamlit 1.56 `dismissible=False` desteklemezse güvenli geri dönüşle
    eski imzaya düşer; pencere dışarı tıklama/ESC ile kapanmaz.
    """
    cache_key = (str(dialog_title), str(close_key))
    cached = _ACTION_RESULT_DIALOGS.get(cache_key)
    if cached is not None:
        return cached
    try:
        _deco = st.dialog(dialog_title, width="small", dismissible=False)
    except TypeError:
        _deco = st.dialog(dialog_title, width="small")

    @_deco
    def _show_action_result_dialog(res: dict, _session_key: str, _close_key: str) -> None:
        state = res.get("state", "success")
        title = res.get("title", "")
        detail = res.get("detail", "")
        if state == "success":
            st.success(f"### ✅ {title}")
        else:
            st.error(f"### ❌ {title}")
        if detail:
            st.markdown(detail)
        st.markdown("<div style='margin-top:8px;'></div>", unsafe_allow_html=True)
        if st.button("Tamam", type="primary", use_container_width=True, key=_close_key):
            st.session_state.pop(_session_key, None)
            st.rerun()

    _ACTION_RESULT_DIALOGS[cache_key] = _show_action_result_dialog
    return _show_action_result_dialog


def set_action_result_modal(
    session_key: str,
    state: str,
    title: str,
    detail: str = "",
    _session=None,
) -> None:
    """Genel amaçlı kalıcı sonuç penceresi için sonucu kaydeder.

    `state`: "success" ya da "error". `_session` yalnızca testlerde düz
    sözlük geçmek içindir; üretimde `st.session_state` kullanılır.
    """
    store = _session if _session is not None else st.session_state
    store[str(session_key)] = {
        "state": state,
        "title": str(title or ""),
        "detail": str(detail or ""),
    }


def render_pending_action_result_modal(
    session_key: str,
    dialog_title: str = "İşlem Sonucu",
    close_key: str = "btn_close_action_result_modal",
) -> None:
    """Kullanıcı 'Tamam' butonuna basmadıkça sonuç penceresini ekranda tutar."""
    res = st.session_state.get(session_key)
    if isinstance(res, dict) and res.get("title"):
        _get_action_result_dialog(dialog_title, close_key)(res, str(session_key), str(close_key))
