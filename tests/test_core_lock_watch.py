from unittest.mock import Mock

import projects.seller_workspace.core.lock_watch as LW


def _patch_lock_dir(tmp_path, monkeypatch):
    lock_dir = tmp_path / "locks"
    lock_dir.mkdir()
    monkeypatch.setattr(LW, "LOCK_DIR", str(lock_dir))
    monkeypatch.setattr(LW, "console", lambda *args, **kwargs: None)
    return lock_dir


def test_lock_handler_detects_existing_locks_by_state(tmp_path, monkeypatch):
    lock_dir = _patch_lock_dir(tmp_path, monkeypatch)
    (lock_dir / "1-shop").write_text("lock", encoding="utf-8")

    assert LW.LockHandler(2, "start").lock_found is True
    assert LW.LockHandler(1, "run").lock_found is False


def test_lock_handler_updates_state_on_created_and_deleted(tmp_path, monkeypatch):
    _patch_lock_dir(tmp_path, monkeypatch)
    handler = LW.LockHandler(2, "start")
    event = Mock(src_path="locks/1-shop")

    handler.on_created(event)
    assert handler.lock_found is True

    handler.on_deleted(event)
    assert handler.lock_found is False


def test_analytics_traffic_lock_is_not_a_scrape_level(tmp_path, monkeypatch):
    lock_dir = _patch_lock_dir(tmp_path, monkeypatch)
    (lock_dir / "analytics-traffic.lock").write_text("", encoding="utf-8")
    handler = LW.LockHandler(1, "run")

    assert handler.lock_found is False
    handler.on_created(Mock(src_path=str(lock_dir / "analytics-traffic.lock")))
    assert handler.lock_found is False
    handler.lock_found = True
    handler.on_deleted(Mock(src_path=str(lock_dir / "analytics-traffic.lock")))
    assert handler.lock_found is True


def test_lock_handler_ignores_higher_created_and_deleted_locks(tmp_path, monkeypatch):
    _patch_lock_dir(tmp_path, monkeypatch)
    handler = LW.LockHandler(2, "start")
    event = Mock(src_path="locks/3-shop")

    handler.on_created(event)
    assert handler.lock_found is False

    handler.lock_found = True
    handler.on_deleted(event)
    assert handler.lock_found is True


class FakeObserver:
    def __init__(self):
        self.schedule = Mock()
        self.start = Mock()
        self.stop = Mock()
        self.join = Mock()


def test_wait_for_unlock_starts_and_stops_observer(tmp_path, monkeypatch):
    _patch_lock_dir(tmp_path, monkeypatch)
    observer = FakeObserver()
    monkeypatch.setattr(LW, "Observer", Mock(return_value=observer))

    LW.wait_for_unlock(2, "start")

    observer.schedule.assert_called_once()
    observer.start.assert_called_once()
    observer.stop.assert_called_once()
    observer.join.assert_called_once()


def test_create_remove_and_check_lock_file(tmp_path, monkeypatch):
    lock_dir = _patch_lock_dir(tmp_path, monkeypatch)
    monkeypatch.setattr(LW, "wait_for_unlock", Mock())

    assert LW.check_existing_lock(2) is False
    assert LW.create_lock(2, "start") is True
    assert (lock_dir / "2").exists()
    assert LW.check_existing_lock(2) is True

    LW.remove_lock(2)
    assert not (lock_dir / "2").exists()

    LW.remove_lock(2)


def test_level_one_lock_uses_additional_number(tmp_path, monkeypatch):
    lock_dir = _patch_lock_dir(tmp_path, monkeypatch)
    monkeypatch.setattr(LW, "wait_for_unlock", Mock())

    assert LW.create_lock(1, "start", additional_number=7) is True

    assert (lock_dir / "1-7").exists()
    assert LW.check_existing_lock(1, additional_number=7) is True
    LW.remove_lock(1, additional_number=7)
    assert not (lock_dir / "1-7").exists()


def test_create_and_remove_lock_report_errors(tmp_path, monkeypatch):
    _patch_lock_dir(tmp_path, monkeypatch)
    monkeypatch.setattr(LW, "wait_for_unlock", Mock())
    monkeypatch.setattr(LW, "open", Mock(side_effect=OSError("boom")), raising=False)

    assert LW.create_lock(2, "start") is False

    monkeypatch.setattr(LW.os.path, "exists", lambda path: True)
    monkeypatch.setattr(LW.os, "remove", Mock(side_effect=OSError("boom")))

    LW.remove_lock(2)
