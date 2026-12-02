"""
Training Module Email Dispatch Helper (Sunucu modunda devre dışı).
"""


def dispatch_training_email(recipients, cc_list, subject, html_content, auto_send=True):
    """Sunucu modunda otomatik e-posta gönderimi devre dışıdır."""
    return False, "ℹ️ Sunucu modunda otomatik e-posta gönderimi devre dışıdır."
