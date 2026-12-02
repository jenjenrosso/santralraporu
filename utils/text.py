"""
Text Processing Utilities
Borusan EnBW Enerji — Rüzgar Santrali İzleme ve Raporlama Platformu
"""

import re

_EMOJI_REGEX = re.compile(
    r'[\U00010000-\U0010ffff]'
    r'|[\u2600-\u27bf]'
    r'|[\u2300-\u23ff]'
    r'|[\u2b50-\u2b55]'
    r'|[\u200d]'
    r'|[\ufe0f]'
)

def strip_emojis(text: str) -> str:
    """Removes emoji characters from string for clean ReportLab / PDF / email rendering."""
    if not isinstance(text, str):
        return text
    return _EMOJI_REGEX.sub('', text).strip()
