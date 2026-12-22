"""Telegram alerts. Silently no-ops if not configured; never raises."""
import logging

import requests

log = logging.getLogger(__name__)


class Alerter:
    def __init__(self, token: str, chat_id: str):
        self.token, self.chat_id = token, chat_id

    def send(self, text: str):
        log.warning("ALERT: %s", text)
        if not (self.token and self.chat_id):
            return
        try:
            requests.post(f"https://api.telegram.org/bot{self.token}/sendMessage",
                          json={"chat_id": self.chat_id, "text": text}, timeout=10)
        except Exception:
            log.exception("telegram send failed")
