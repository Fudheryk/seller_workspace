import projects.seller_workspace.product.runner as Runner
import projects.seller_workspace.product.selection_repository as PR


def test_repository_public_constants_are_available():
    assert PR.STOCK_PENDING_SCRAP == 1
    assert PR.MAX_URLS_TEST > 0


def test_runner_delegates_no_products_without_crashing(monkeypatch):
    calls = []
    monkeypatch.setattr(Runner, "start_monitoring_thread", lambda *args: None)
    monkeypatch.setattr(Runner, "console", lambda *args, **kwargs: calls.append(args))
    monkeypatch.setattr(Runner.LLW, "LOCK_DAILY_SCRAP", 1)
    monkeypatch.setattr(Runner, "get_products_trackings", lambda *args: (None, None))
    monkeypatch.setattr(Runner.time, "time", lambda: 1000)

    Runner.scrap_products(number_threads=1)

    assert any("No products analyzed" in args[1] for args in calls if len(args) > 1)
