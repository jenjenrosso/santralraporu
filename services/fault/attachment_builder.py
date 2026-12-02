"""
Grafik ve Belge Ek Yonetim Modulu (Attachment Builder)
Borusan EnBW Enerji — Ruzgar Santrali Isletme Platformu

E-posta ekleri icin headless Matplotlib grafiklerini (PNG) olusturur,
base64 dizesine cevirir ve PDF vaka dosyalari (dossier) uretimini yonetir.
"""

import io
import os
import base64
import logging
from typing import Tuple, List, Dict, Any

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)


def generate_power_curve_chart_images(
    df_filtered: pd.DataFrame,
    wind_col: str,
    power_col: str,
    plot_turbines: List[str],
    pc_mapping: Dict[str, str],
    pc_curves: Dict[str, pd.DataFrame],
    threshold_pct: float = 10.0,
    wind_speed_range: Tuple[float, float] = (3.0, 25.0),
    chart_img_path: str = None
) -> Tuple[str, str]:
    """
    Secili turbinler icin Power Curve SCADA ve katalog egrisi grafigini cizer.
    Dosyaya kaydeder ve (file_path, base64_str) dondurur.
    """
    if not chart_img_path:
        import uuid
        uid = uuid.uuid4().hex[:10]
        try:
            from config.data_paths import mail_gecici as _dp_mg
            chart_img_path = str(_dp_mg(f"temp_email_pc_chart_{uid}.png"))
        except Exception:
            chart_img_path = f"data/temp_email_pc_chart_{uid}.png"
    os.makedirs(os.path.dirname(chart_img_path) or ".", exist_ok=True)
    if not plot_turbines:
        return "", ""

    n_plots = len(plot_turbines)
    fig, axes = plt.subplots(1, n_plots, figsize=(7.5 * n_plots, 4.4), dpi=130)
    if n_plots == 1:
        axes = [axes]

    chart_base64 = ""
    try:
        for idx, t_code in enumerate(plot_turbines):
            ax = axes[idx]
            df_t = df_filtered[df_filtered['Turbine'] == t_code]
            df_t_prod = df_t[(df_t[wind_col] >= wind_speed_range[0]) & (df_t[wind_col] <= wind_speed_range[1])]
            ax.scatter(df_t[wind_col], df_t[power_col], color='#94a3b8', alpha=0.25, s=6, label='SCADA (10dk)')

            df_t_r = df_t_prod[df_t_prod[power_col] > 0].copy()
            if not df_t_r.empty:
                bins_w = np.arange(0, 25.5, 0.5)
                df_t_r['w_bin'] = pd.cut(df_t_r[wind_col], bins=bins_w)
                emp_c = df_t_r.groupby('w_bin', observed=False).mean(numeric_only=True)
                x_mid = [b.mid for b in emp_c.index]
                ax.plot(x_mid, emp_c[power_col], color='#F47B20', linewidth=2.5, label='Gerceklesen Egri')

            pc_t_name = pc_mapping.get(t_code)
            if pc_t_name and pc_t_name in pc_curves:
                d_p_curve = pc_curves[pc_t_name]
                ax.plot(d_p_curve[d_p_curve.columns[0]], d_p_curve[d_p_curve.columns[1]], color='#16a34a', linewidth=2.0, linestyle='--', label=f'Teorik ({pc_t_name})')
                ax.plot(d_p_curve[d_p_curve.columns[0]], d_p_curve[d_p_curve.columns[1]] * (1.0 - threshold_pct / 100.0), color='#dc2626', linewidth=1.5, linestyle=':', label=f'-%{threshold_pct:.0f} Sapma Siniri')

            ax.set_title(f"Turbin: {t_code} ({pc_t_name})", fontsize=11, fontweight='bold', color='#1e293b')
            ax.set_xlabel("Ruzgar Hizi (m/s)", fontsize=9)
            ax.set_ylabel("Aktif Guc (kW)", fontsize=9)
            ax.grid(True, linestyle='--', alpha=0.5)
            ax.legend(fontsize=8.5, loc='upper left')

        plt.tight_layout()
        fig.savefig(chart_img_path, format='png', bbox_inches='tight')
        
        buf = io.BytesIO()
        fig.savefig(buf, format='png', bbox_inches='tight')
        buf.seek(0)
        chart_base64 = base64.b64encode(buf.read()).decode('utf-8')
    finally:
        plt.close(fig)

    return chart_img_path, chart_base64


def generate_availability_chart_images(
    df_avail_res: pd.DataFrame,
    avail_threshold: float,
    plant_name: str,
    chart_img_path: str = None
) -> Tuple[str, str]:
    """
    Santral genelinde turbin availability cubuk grafigini cizer.
    Dosyaya kaydeder ve (file_path, base64_str) dondurur.
    """
    if not chart_img_path:
        import uuid
        uid = uuid.uuid4().hex[:10]
        try:
            from config.data_paths import mail_gecici as _dp_mg2
            chart_img_path = str(_dp_mg2(f"temp_email_avail_chart_{uid}.png"))
        except Exception:
            chart_img_path = f"data/temp_email_avail_chart_{uid}.png"
    os.makedirs(os.path.dirname(chart_img_path) or ".", exist_ok=True)
    if df_avail_res is None or df_avail_res.empty:
        return "", ""

    fig, ax = plt.subplots(figsize=(10, 4.2), dpi=130)
    chart_base64 = ""
    try:
        df_plot = df_avail_res.sort_values(by='Availability_Pct', ascending=True)
        colors = ['#dc2626' if v < avail_threshold else ('#F47B20' if v < 95 else '#16a34a') for v in df_plot['Availability_Pct']]

        ax.bar(df_plot['Turbine'], df_plot['Availability_Pct'], color=colors, width=0.65)
        ax.axhline(avail_threshold, color='#dc2626', linestyle='--', linewidth=1.5, label=f'Esik: %{avail_threshold:.1f}')
        ax.set_title(f"{plant_name} — Turbin Utility Availability Analizi (%)", fontsize=11, fontweight='bold', color='#0f172a')
        ax.set_ylabel("Utility Availability (%)", fontsize=9, color='#475569')
        ax.set_ylim(max(0, df_plot['Availability_Pct'].min() - 15), 105)
        ax.grid(True, axis='y', linestyle='--', alpha=0.5)
        ax.tick_params(axis='x', rotation=45)
        ax.legend(loc='lower right', fontsize=8)

        plt.tight_layout()
        fig.savefig(chart_img_path, format='png', bbox_inches='tight')

        buf = io.BytesIO()
        fig.savefig(buf, format='png', bbox_inches='tight')
        buf.seek(0)
        chart_base64 = base64.b64encode(buf.read()).decode('utf-8')
    finally:
        plt.close(fig)

    return chart_img_path, chart_base64


def generate_case_pdf_bytes(
    item: Dict[str, Any],
    plant_name: str,
    df_scada: pd.DataFrame,
    time_col: str,
    wind_col: str,
    power_col: str
) -> bytes:
    """PDF vaka dosyasini uretir."""
    from utils.case_pdf_generator import generate_case_dossier_pdf
    return generate_case_dossier_pdf(
        item=item,
        plant_name=plant_name,
        df_scada=df_scada,
        time_col=time_col,
        wind_col=wind_col,
        power_col=power_col
    )
