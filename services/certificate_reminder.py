import html
import math
import os
import socket
import ssl
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from projects.seller_workspace.core.paths import CACHE_DIR
from projects.seller_workspace.services.email import SMTP_BCC, send_email

DEFAULT_DOMAIN = "w3line.pro"
DEFAULT_IP = "193.181.212.109"
DEFAULT_PORT = 2590
DEFAULT_REMINDER_DAYS = 30
DEFAULT_RECIPIENT = "frederic.gilgarcia@gmail.com"


@dataclass(frozen=True)
class CertificateStatus:
    domain: str
    port: int
    expires_at: datetime
    days_remaining: int
    resolved_ips: tuple[str, ...]


def fetch_certificate_status(domain: str, port: int, now=None, timeout=10) -> CertificateStatus:
    context = ssl.create_default_context()
    with socket.create_connection((domain, port), timeout=timeout) as connection:
        with context.wrap_socket(connection, server_hostname=domain) as tls_connection:
            certificate = tls_connection.getpeercert()
    expires_at = datetime.strptime(certificate["notAfter"], "%b %d %H:%M:%S %Y %Z").replace(tzinfo=UTC)
    current_time = now or datetime.now(UTC)
    days_remaining = math.ceil((expires_at - current_time).total_seconds() / 86400)
    resolved_ips = tuple(sorted({address[4][0] for address in socket.getaddrinfo(domain, port)}))
    return CertificateStatus(domain, port, expires_at, days_remaining, resolved_ips)


def reminder_stage(days_remaining: int, reminder_days: int = DEFAULT_REMINDER_DAYS) -> str | None:
    if days_remaining > reminder_days:
        return None
    if days_remaining <= 0:
        return f"expired-{datetime.now(UTC).date().isoformat()}"
    for threshold in (1, 3, 7, 14, reminder_days):
        if days_remaining <= threshold:
            return f"{threshold}-days"
    return f"{reminder_days}-days"


def marker_path(status: CertificateStatus, stage: str, cache_dir: Path = CACHE_DIR) -> Path:
    expiry = status.expires_at.strftime("%Y%m%d%H%M%S")
    safe_domain = status.domain.replace("/", "_")
    return cache_dir / "certificate-reminders" / f"{safe_domain}-{expiry}-{stage}.done"


def renewal_command(domain: str) -> str:
    return (
        "sudo certbot certonly --manual --preferred-challenges dns "
        f"--cert-name {domain} -d {domain} --key-type rsa --rsa-key-size 2048 "
        '--preferred-chain "ISRG Root X1" --force-renewal'
    )


def build_email_body(status: CertificateStatus, expected_ip: str) -> str:
    resolved = ", ".join(status.resolved_ips) or "aucune"
    command = renewal_command(status.domain)
    return (
        "<html><body>"
        "<h2>Renouvellement du certificat Let's Encrypt requis</h2>"
        f"<p>Domaine : <strong>{html.escape(status.domain)}</strong><br>"
        f"IP publique attendue : <strong>{html.escape(expected_ip)}</strong><br>"
        f"IP actuellement resolue : <strong>{html.escape(resolved)}</strong><br>"
        f"Port HTTPS : <strong>{status.port}</strong><br>"
        f"Expiration UTC : <strong>{status.expires_at.isoformat()}</strong><br>"
        f"Jours restants : <strong>{status.days_remaining}</strong></p>"
        "<p>Commande de renouvellement DNS-01 :</p>"
        f"<pre>{html.escape(command)}</pre>"
        "<p>Creer ensuite le TXT demande sous "
        f"<code>_acme-challenge.{html.escape(status.domain)}</code>, puis recharger Nginx :</p>"
        "<pre>sudo nginx -t &amp;&amp; sudo systemctl reload nginx</pre>"
        f"<p>Endpoint concerne : <code>https://{html.escape(status.domain)}:{status.port}/eb/adne</code></p>"
        "</body></html>"
    )


def send_renewal_reminder(
    status: CertificateStatus,
    expected_ip: str,
    recipient: str,
) -> None:
    subject = f"[ACTION] Certificat {status.domain} expire dans {status.days_remaining} jour(s)"
    send_email(
        None,
        subject,
        build_email_body(status, expected_ip),
        recipient_override=recipient,
    )


def configured_recipient() -> str:
    return (
        os.getenv("LE_RENEWAL_REMINDER_EMAIL") or os.getenv("HEALTHCHECK_ALERT_EMAIL") or SMTP_BCC or DEFAULT_RECIPIENT
    )
