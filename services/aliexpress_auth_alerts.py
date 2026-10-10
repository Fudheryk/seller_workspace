import html
import json
import os
import time
from pathlib import Path

from projects.seller_workspace.core.paths import AE_TOKEN_EMAIL_SENT_PATH
from projects.seller_workspace.services.email import send_email

DEFAULT_ALERT_EMAIL = "frederic.gilgarcia@gmail.com"
ALERT_SUBJECT = "[ALERTE] Scraping AliExpress interrompu - réautorisation requise"
RECOVERY_SUBJECT = "[OK] Scraping AliExpress rétabli"


def get_alert_recipient() -> str:
    return os.getenv(
        "ALIEXPRESS_ALERT_EMAIL",
        os.getenv("HEALTHCHECK_ALERT_EMAIL", DEFAULT_ALERT_EMAIL),
    )


def _write_sent_state(reason: str, state_path: Path) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = state_path.with_suffix(state_path.suffix + ".tmp")
    temporary_path.write_text(
        json.dumps({"reason": reason, "sent_at": int(time.time())}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary_path.replace(state_path)


def send_reauthorization_alert(
    reason: str,
    authorization_url: str,
    state_path: Path = AE_TOKEN_EMAIL_SENT_PATH,
) -> bool:
    """Send one email for the current AE authentication incident."""
    if state_path.exists():
        return False

    safe_reason = html.escape(reason)
    safe_url = html.escape(authorization_url, quote=True)
    body = f"""
    <html><body>
      <p>Le scraping AliExpress est interrompu pour protéger les prix et stocks existants.</p>
      <p><strong>Cause :</strong> {safe_reason}</p>
      <p><a href="{safe_url}">Autoriser à nouveau l'application AliExpress</a></p>
      <p>Après autorisation, copiez l'URL finale de redirection puis lancez :</p>
      <pre>projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.aliexpress_token_cli --code 'URL_OU_CODE'</pre>
      <p>Un email de confirmation sera envoyé lorsque les nouveaux tokens seront enregistrés.</p>
    </body></html>
    """
    send_email(
        1,
        ALERT_SUBJECT,
        body,
        recipient_override=get_alert_recipient(),
    )
    _write_sent_state(reason, state_path)
    return True


def send_recovery_alert(account: str | None = None, state_path: Path = AE_TOKEN_EMAIL_SENT_PATH) -> bool:
    """Confirm recovery only when an outage alert was previously sent."""
    if not state_path.exists():
        return False

    account_line = f"<p><strong>Compte :</strong> {html.escape(account)}</p>" if account else ""
    body = f"""
    <html><body>
      <p>Les nouveaux tokens AliExpress ont été enregistrés avec succès.</p>
      {account_line}
      <p>Le scraping AliExpress est rétabli. Les prochains exports et scrapes planifiés
      utiliseront automatiquement la nouvelle autorisation.</p>
    </body></html>
    """
    send_email(
        1,
        RECOVERY_SUBJECT,
        body,
        recipient_override=get_alert_recipient(),
    )
    state_path.unlink(missing_ok=True)
    return True


def clear_alert_state(state_path: Path = AE_TOKEN_EMAIL_SENT_PATH) -> None:
    state_path.unlink(missing_ok=True)
