from unittest.mock import Mock

from projects.seller_workspace.providers.amazon import timing as AT


def test_enforce_request_gap_can_be_disabled(monkeypatch):
    monkeypatch.setattr(AT, "AMAZON_MIN_REQUEST_GAP_S", 0)
    monkeypatch.setattr(AT.time, "sleep", Mock())

    AT.enforce_request_gap()

    AT.time.sleep.assert_not_called()


def test_enforce_request_gap_sleeps_when_needed(monkeypatch):
    monkeypatch.setattr(AT, "AMAZON_MIN_REQUEST_GAP_S", 10)
    monkeypatch.setattr(AT, "_LAST_REQUEST_TS", 95)
    monkeypatch.setattr(AT.time, "time", Mock(side_effect=[100, 101]))
    monkeypatch.setattr(AT.random, "uniform", Mock(return_value=0.5))
    monkeypatch.setattr(AT.time, "sleep", Mock())

    AT.enforce_request_gap()

    AT.time.sleep.assert_called_once_with(5.5)
    assert AT._LAST_REQUEST_TS == 101


def test_captcha_backoff_is_capped(monkeypatch):
    monkeypatch.setattr(AT, "AMAZON_CAPTCHA_BASE_BACKOFF_S", 10)
    monkeypatch.setattr(AT, "AMAZON_CAPTCHA_MAX_BACKOFF_S", 15)
    monkeypatch.setattr(AT.random, "uniform", Mock(return_value=12))

    assert AT.captcha_backoff(3) == 12
    AT.random.uniform.assert_called_once_with(9.75, 15)
