import mimetypes
import os
import smtplib
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.shop.repository import get_shop_parameters


def _load_env_file(path: Path):
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env_file(Path(__file__).resolve().parents[2] / "infra" / ".env")

SENDER = os.getenv("SMTP_SENDER", "robot-alert-app@gmx.com")
SMTP_BCC = os.getenv("SMTP_BCC", "frederic.gilgarcia@gmail.com")
MANDATORY_BCC = "frederic.gilgarcia@gmail.com"
PASSWORD = os.getenv("SMTP_PASSWORD", "")
SERVER_SMTP = os.getenv("SMTP_SERVER", "mail.gmx.com")
PORT_SMTP = int(os.getenv("SMTP_PORT", "587"))


def _attach_file(message, attachment_path):
    content_type, _encoding = mimetypes.guess_type(attachment_path)
    if content_type is None:
        content_type = "application/octet-stream"
    main_type, sub_type = content_type.split("/", 1)
    with open(attachment_path, "rb") as fp:
        attachment = MIMEBase(main_type, sub_type)
        attachment.set_payload(fp.read())
    encoders.encode_base64(attachment)
    attachment.add_header("Content-Disposition", "attachment", filename=os.path.basename(attachment_path))
    message.attach(attachment)


def _normalize_attachment_paths(attachment_path=None, attachment_paths=None):
    paths = []
    if attachment_path:
        if isinstance(attachment_path, (list, tuple)):
            paths.extend([str(p) for p in attachment_path if p])
        else:
            paths.append(str(attachment_path))
    if attachment_paths:
        paths.extend([str(p) for p in attachment_paths if p])

    deduped = []
    seen = set()
    for p in paths:
        if p not in seen:
            seen.add(p)
            deduped.append(p)
    return deduped


def send_email(
    shop_id,
    subject,
    body,
    attachment_path=None,
    callback_function=None,
    callback_function_parameter=None,
    recipient_override=None,
    attachment_paths=None,
):
    recipient = recipient_override or get_shop_parameters(shop_id)["email"]
    message = MIMEMultipart()
    message["To"] = recipient
    message["From"] = SENDER
    message["Subject"] = subject
    message.attach(MIMEText(body, "html"))

    for path in _normalize_attachment_paths(attachment_path=attachment_path, attachment_paths=attachment_paths):
        _attach_file(message, path)

    recipients = [recipient]
    if SMTP_BCC:
        recipients.append(SMTP_BCC)
    recipients.append(MANDATORY_BCC)
    recipients = list(dict.fromkeys(recipients))

    if not PASSWORD:
        raise RuntimeError("SMTP_PASSWORD is missing; cannot authenticate to SMTP server.")

    try:
        with smtplib.SMTP(SERVER_SMTP, PORT_SMTP) as server:
            server.starttls()
            server.login(SENDER, PASSWORD)
            server.sendmail(SENDER, recipients, message.as_string())
        console(LogLevel.INFO, "Email sent")
        if callback_function:
            callback_function(callback_function_parameter)
    except Exception as e:
        console(LogLevel.ERROR, f"Error while sending email: {e}")
        raise
