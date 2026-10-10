from unittest.mock import Mock

import pytest

import projects.seller_workspace.services.monitor as SM


class FakeThread:
    def __init__(self, target, args, daemon):
        self.target = target
        self.args = args
        self.daemon = daemon
        self.started = False

    def start(self):
        self.started = True


def test_register_lock_cleanup_registers_once(monkeypatch):
    SM._cleanup_registered = False
    SM._cleanup_lock_level = None
    SM._cleanup_lock_additional_number = None
    atexit_register = Mock()
    signal_register = Mock()
    monkeypatch.setattr(SM.atexit, "register", atexit_register)
    monkeypatch.setattr(SM.signal, "signal", signal_register)

    SM.register_lock_cleanup("lock", "shop")
    SM.register_lock_cleanup("lock-2", "shop-2")

    assert SM._cleanup_lock_level == "lock-2"
    assert SM._cleanup_lock_additional_number == "shop-2"
    atexit_register.assert_called_once_with(SM._remove_registered_lock)
    assert signal_register.call_count == 2
    SM._cleanup_registered = False
    SM._cleanup_lock_level = None
    SM._cleanup_lock_additional_number = None


def test_remove_registered_lock_delegates_to_lock_watch(monkeypatch):
    SM._cleanup_lock_level = "lock"
    SM._cleanup_lock_additional_number = "shop"
    remove_lock = Mock()
    monkeypatch.setattr(SM.LLW, "remove_lock", remove_lock)

    SM._remove_registered_lock()

    remove_lock.assert_called_once_with("lock", "shop")
    SM._cleanup_lock_level = None
    SM._cleanup_lock_additional_number = None


def test_start_monitoring_thread_registers_and_starts_thread(monkeypatch):
    monkeypatch.setattr(SM, "register_lock_cleanup", Mock())
    monkeypatch.setattr(SM.threading, "Thread", FakeThread)

    thread = SM.start_monitoring_thread("lock", "shop")

    SM.register_lock_cleanup.assert_called_once_with("lock", "shop")
    assert thread.target is SM.monitor_system_and_terminate
    assert thread.args == ("lock", "shop")
    assert thread.daemon is True
    assert thread.started is True


def test_termination_handler_removes_lock_and_exits(monkeypatch):
    monkeypatch.setattr(SM, "console", lambda *args, **kwargs: None)
    remove_lock = Mock()
    monkeypatch.setattr(SM, "_remove_registered_lock", remove_lock)

    with pytest.raises(SystemExit):
        SM._termination_handler(15, None)

    remove_lock.assert_called_once()


def test_monitor_system_terminates_after_sustained_cpu_overload(monkeypatch):
    monkeypatch.setattr(SM, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(SM.psutil, "cpu_percent", Mock(side_effect=[100, 100]))
    monkeypatch.setattr(SM.time, "time", Mock(side_effect=[0, SM.NON_RESPONSIVE_TIME_LIMIT + 1]))
    monkeypatch.setattr(SM.time, "sleep", Mock())
    monkeypatch.setattr(SM.os, "getpid", Mock(return_value=123))
    monkeypatch.setattr(SM.os, "kill", Mock())
    monkeypatch.setattr(SM.LLW, "remove_lock", Mock())

    SM.monitor_system_and_terminate("lock", "shop")

    SM.LLW.remove_lock.assert_called_once_with("lock", "shop")
    SM.os.kill.assert_called_once_with(123, SM.signal.SIGTERM)


def test_monitor_system_resets_overload_timer_when_cpu_recovers(monkeypatch):
    monkeypatch.setattr(SM, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(SM.psutil, "cpu_percent", Mock(side_effect=[100, 0, KeyboardInterrupt]))
    monkeypatch.setattr(SM.time, "time", Mock(side_effect=[0, 3]))
    monkeypatch.setattr(SM.time, "sleep", Mock())

    with pytest.raises(KeyboardInterrupt):
        SM.monitor_system_and_terminate("lock", "shop")
