from projects.seller_workspace.services.ebay.app_tokens import EbayApplicationTokenProvider
from projects.seller_workspace.services.ebay.config import EbayApplicationConfig


class Response:
    status_code = 200

    def __init__(self, token):
        self.token = token

    def json(self):
        return {"access_token": self.token, "expires_in": 7200}


class Session:
    def __init__(self):
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return Response(f"token-{len(self.calls)}")


def config():
    return EbayApplicationConfig(
        environment="production",
        client_id="client-id",
        client_secret="client-secret",
        token_url="https://api.ebay.test/token",
        timeout=12,
    )


def test_application_token_is_reused_until_forced_or_near_expiry():
    now = [1000.0]
    session = Session()
    provider = EbayApplicationTokenProvider(config(), session=session, clock=lambda: now[0])

    assert provider.get_token() == "token-1"
    assert provider.get_token() == "token-1"
    assert len(session.calls) == 1

    assert provider.get_token(force_refresh=True) == "token-2"
    assert len(session.calls) == 2

    now[0] += 7100
    assert provider.get_token() == "token-3"
    assert len(session.calls) == 3


def test_application_token_uses_client_credentials_scope():
    session = Session()
    provider = EbayApplicationTokenProvider(config(), session=session)

    provider.get_token()

    _, request = session.calls[0]
    assert request["data"] == {
        "grant_type": "client_credentials",
        "scope": "https://api.ebay.com/oauth/api_scope",
    }
    assert request["timeout"] == 12
    assert request["headers"]["Authorization"].startswith("Basic ")
