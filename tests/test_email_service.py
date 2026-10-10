from email import message_from_string

import pytest

import projects.seller_workspace.services.email as EMAIL


class FakeSMTP:
    instances = []

    def __init__(self, host, port):
        self.host = host
        self.port = port
        self.started_tls = False
        self.login_args = None
        self.sent = None
        self.__class__.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def starttls(self):
        self.started_tls = True

    def login(self, sender, password):
        self.login_args = (sender, password)

    def sendmail(self, sender, recipients, message):
        self.sent = (sender, recipients, message)


def test_load_env_and_attachment_path_normalization(tmp_path, monkeypatch):
    missing = tmp_path / "missing.env"
    EMAIL._load_env_file(missing)

    env_file = tmp_path / "settings.env"
    env_file.write_text("# comment\nTEST_EMAIL_SETTING='value'\nINVALID\n", encoding="utf-8")
    monkeypatch.delenv("TEST_EMAIL_SETTING", raising=False)
    EMAIL._load_env_file(env_file)

    assert EMAIL.os.environ["TEST_EMAIL_SETTING"] == "value"
    assert EMAIL._normalize_attachment_paths(["a.pdf", "a.pdf"], ["b.pdf", None]) == ["a.pdf", "b.pdf"]
    assert EMAIL._normalize_attachment_paths("a.pdf", ["a.pdf", "b.pdf"]) == ["a.pdf", "b.pdf"]


def test_send_email_builds_message_with_attachments_and_callback(tmp_path, monkeypatch):
    FakeSMTP.instances.clear()
    callback_calls = []
    attachment = tmp_path / "report.unknown-extension"
    attachment.write_bytes(b"report-content")
    monkeypatch.setattr(EMAIL.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(EMAIL, "PASSWORD", "secret")
    monkeypatch.setattr(EMAIL, "SMTP_BCC", "copy@example.com")
    monkeypatch.setattr(EMAIL, "MANDATORY_BCC", "copy@example.com")
    monkeypatch.setattr(EMAIL, "get_shop_parameters", lambda shop_id: {"email": "shop@example.com"})
    monkeypatch.setattr(EMAIL, "console", lambda *args, **kwargs: None)

    EMAIL.send_email(
        11,
        "Subject",
        "<strong>Body</strong>",
        attachment_path=str(attachment),
        callback_function=callback_calls.append,
        callback_function_parameter="done",
    )

    smtp = FakeSMTP.instances[0]
    assert smtp.started_tls is True
    assert smtp.login_args == (EMAIL.SENDER, "secret")
    assert smtp.sent[0] == EMAIL.SENDER
    assert smtp.sent[1] == ["shop@example.com", "copy@example.com"]
    message = message_from_string(smtp.sent[2])
    assert message["To"] == "shop@example.com"
    assert message["Subject"] == "Subject"
    assert any(part.get_filename() == attachment.name for part in message.walk())
    assert callback_calls == ["done"]


def test_send_email_supports_override_and_reports_configuration_or_smtp_errors(monkeypatch):
    monkeypatch.setattr(EMAIL, "PASSWORD", "")
    monkeypatch.setattr(EMAIL, "get_shop_parameters", lambda shop_id: (_ for _ in ()).throw(AssertionError))
    with pytest.raises(RuntimeError, match="SMTP_PASSWORD"):
        EMAIL.send_email(11, "Subject", "Body", recipient_override="override@example.com")

    class FailingSMTP(FakeSMTP):
        def starttls(self):
            raise OSError("smtp unavailable")

    errors = []
    monkeypatch.setattr(EMAIL, "PASSWORD", "secret")
    monkeypatch.setattr(EMAIL.smtplib, "SMTP", FailingSMTP)
    monkeypatch.setattr(EMAIL, "console", lambda level, message: errors.append(message))
    with pytest.raises(OSError, match="smtp unavailable"):
        EMAIL.send_email(11, "Subject", "Body", recipient_override="override@example.com")
    assert errors == ["Error while sending email: smtp unavailable"]
