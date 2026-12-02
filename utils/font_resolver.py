"""
Cross-Platform Font Resolver and PDF Typography Manager
Borusan EnBW Enerji — Ruzgar Santrali Isletme Platformu

Windows, Linux/Docker ve macOS ortamlarinda sistem fontlarini dinamik olarak tespit eder.
Hardcoded 'C:/Windows/Fonts/' bagimliligini ortadan kaldirir ve ReportLab / Matplotlib
icin Turkce karakter destekli tipografi saglar.
"""

import os
import sys
import logging
from typing import Tuple, Optional

logger = logging.getLogger(__name__)

# Olası sistem font arama dizinleri (Isletim sistemi bazli)
_FONT_SEARCH_PATHS = {
    "win32": [
        os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "Fonts"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Windows", "Fonts"),
    ],
    "linux": [
        "/usr/share/fonts/truetype/dejavu",
        "/usr/share/fonts/truetype/freefont",
        "/usr/share/fonts/truetype/liberation",
        "/usr/share/fonts/TTF",
        "/usr/local/share/fonts",
        os.path.expanduser("~/.fonts"),
        os.path.expanduser("~/.local/share/fonts"),
    ],
    "darwin": [
        "/Library/Fonts",
        "/System/Library/Fonts",
        os.path.expanduser("~/Library/Fonts"),
    ]
}

# Standart font adaylari (Oncelik sirasina gore)
_FONT_CANDIDATES = {
    "regular": [
        "arial.ttf", "Arial.ttf",
        "DejaVuSans.ttf", "dejavusans.ttf",
        "FreeSans.ttf", "freesans.ttf",
        "LiberationSans-Regular.ttf",
        "segoeui.ttf", "SegoeUI.ttf"
    ],
    "bold": [
        "arialbd.ttf", "Arial-Bold.ttf", "Arial_Bold.ttf",
        "DejaVuSans-Bold.ttf", "dejavusans-bold.ttf",
        "FreeSansBold.ttf", "freesansbold.ttf",
        "LiberationSans-Bold.ttf",
        "segoeuib.ttf", "SegoeUI-Bold.ttf"
    ],
    "italic": [
        "ariali.ttf", "Arial-Italic.ttf",
        "DejaVuSans-Oblique.ttf",
        "FreeSansOblique.ttf",
        "LiberationSans-Italic.ttf",
        "segoeuii.ttf"
    ]
}


def find_system_font(style: str = "regular") -> Optional[str]:
    """
    Belirtilen stilde (regular, bold, italic) sistemde bulunan ilk gecerli TTF font yolunu doner.
    """
    platform_key = "win32" if sys.platform == "win32" else ("darwin" if sys.platform == "darwin" else "linux")
    search_dirs = _FONT_SEARCH_PATHS.get(platform_key, [])
    # Ek olarak tum platform dizinlerini de yedek olarak ara
    for p in _FONT_SEARCH_PATHS.values():
        for d in p:
            if d and d not in search_dirs:
                search_dirs.append(d)

    candidates = _FONT_CANDIDATES.get(style, _FONT_CANDIDATES["regular"])

    for s_dir in search_dirs:
        if not os.path.isdir(s_dir):
            continue
        for candidate in candidates:
            cand_path = os.path.join(s_dir, candidate)
            if os.path.isfile(cand_path):
                logger.debug(f"Sistem fontu tespit edildi ({style}): {cand_path}")
                return cand_path

    logger.debug(f"Sistemde ozel font bulunamadi ({style}), dahili standart fontlara donulecek.")
    return None


_REGISTERED_FONTS = False
_NORM_FONT_NAME = "Helvetica"
_BOLD_FONT_NAME = "Helvetica-Bold"
_ITALIC_FONT_NAME = "Helvetica-Oblique"


def register_reportlab_fonts() -> Tuple[str, str, str]:
    """
    ReportLab icin Turkce uyumlu fontlari cross-platform guvenle kaydeder.
    Font bulunamazsa dahili Helvetica fontlarina gracefully fallback yapar.
    Hicbir zaman sessizce cokmez veya exception patlatmaz.
    Dondurulen deger: (normal_font_name, bold_font_name, italic_font_name)
    """
    global _REGISTERED_FONTS, _NORM_FONT_NAME, _BOLD_FONT_NAME, _ITALIC_FONT_NAME
    if _REGISTERED_FONTS:
        return _NORM_FONT_NAME, _BOLD_FONT_NAME, _ITALIC_FONT_NAME

    try:
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont

        reg_path = find_system_font("regular")
        bold_path = find_system_font("bold")
        italic_path = find_system_font("italic")

        if reg_path and os.path.exists(reg_path):
            try:
                pdfmetrics.registerFont(TTFont("TurkishSans", reg_path))
                _NORM_FONT_NAME = "TurkishSans"
            except Exception as e_reg:
                logger.debug(f"TurkishSans normal font kayit uyarisi: {e_reg}")

        if bold_path and os.path.exists(bold_path):
            try:
                pdfmetrics.registerFont(TTFont("TurkishSans-Bold", bold_path))
                _BOLD_FONT_NAME = "TurkishSans-Bold"
            except Exception as e_bold:
                logger.debug(f"TurkishSans-Bold font kayit uyarisi: {e_bold}")

        if italic_path and os.path.exists(italic_path):
            try:
                pdfmetrics.registerFont(TTFont("TurkishSans-Italic", italic_path))
                _ITALIC_FONT_NAME = "TurkishSans-Italic"
            except Exception as e_it:
                logger.debug(f"TurkishSans-Italic font kayit uyarisi: {e_it}")

    except ImportError:
        logger.debug("ReportLab kutuphanesi yuklu degil, font kaydi atlandi.")
    except Exception as e:
        logger.warning(f"Font kayit beklenmeyen durumu: {e}")

    _REGISTERED_FONTS = True
    return _NORM_FONT_NAME, _BOLD_FONT_NAME, _ITALIC_FONT_NAME
