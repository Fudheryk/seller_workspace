import projects.seller_workspace.core.logging as logging_mod
from projects.seller_workspace.core.logging import log_activity


def _freeze_day(monkeypatch, day):
    def strftime(fmt, *_args):
        if fmt == "%Y%m%d":
            return day
        if fmt == "%Y-%m-%d %H:%M:%S":
            return f"{day[:4]}-{day[4:6]}-{day[6:]} 04:30:00"
        raise AssertionError(fmt)

    monkeypatch.setattr(logging_mod.time, "strftime", strftime)


def test_activity_log_follows_the_day_of_the_write(tmp_path, monkeypatch):
    monkeypatch.setattr(logging_mod, "LOGS_DIR", tmp_path)
    monkeypatch.setattr(logging_mod, "ACTIVITY_LOG_FILE", str(tmp_path / "activity_20261011.txt"))
    _freeze_day(monkeypatch, "20261012")
    log_activity("sync started")
    written = (tmp_path / "activity_20261012.txt").read_text(encoding="utf-8")
    assert "2026-10-12 04:30:00 - sync started" in written
    assert not (tmp_path / "activity_20261011.txt").exists()


def test_root_writer_returns_the_log_to_the_directory_owner(tmp_path, monkeypatch):
    monkeypatch.setattr(logging_mod, "LOGS_DIR", tmp_path)
    _freeze_day(monkeypatch, "20261012")
    monkeypatch.setattr(logging_mod.os, "geteuid", lambda: 0)
    calls = {}
    monkeypatch.setattr(logging_mod.os, "fchown", lambda fd, uid, gid: calls.setdefault("chown", (uid, gid)))
    monkeypatch.setattr(logging_mod.os, "fchmod", lambda fd, mode: calls.setdefault("chmod", mode))
    log_activity("from cron")
    directory = tmp_path.stat()
    assert calls["chown"] == (directory.st_uid, directory.st_gid)
    assert calls["chmod"] == 0o664


def test_web_user_does_not_try_to_take_ownership(tmp_path, monkeypatch):
    monkeypatch.setattr(logging_mod, "LOGS_DIR", tmp_path)
    _freeze_day(monkeypatch, "20261012")
    monkeypatch.setattr(logging_mod.os, "geteuid", lambda: 1001)

    def refuse(*_args):
        raise AssertionError("the web user must not chown the log")

    monkeypatch.setattr(logging_mod.os, "fchown", refuse)
    monkeypatch.setattr(logging_mod.os, "fchmod", refuse)
    log_activity("from flask")
    assert (tmp_path / "activity_20261012.txt").is_file()
