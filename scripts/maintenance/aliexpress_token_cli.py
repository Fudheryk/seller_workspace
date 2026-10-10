import argparse
from datetime import datetime
from urllib.parse import parse_qs, urlparse

from projects.seller_workspace import iop
from projects.seller_workspace.core.paths import AE_TOKEN_ACTION_REQUIRED_PATH, AE_TOKEN_EMAIL_SENT_PATH
from projects.seller_workspace.providers import aliexpress as AE
from projects.seller_workspace.services.aliexpress_auth_alerts import clear_alert_state, send_recovery_alert


def _extract_code(value: str | None) -> str | None:
    if not value:
        return None

    if "://" not in value:
        return value.strip()

    parsed = urlparse(value)
    params = parse_qs(parsed.query)
    code = params.get("code", [None])[0]
    return code.strip() if code else None


def _format_ms(value):
    if not value:
        return "unknown"
    try:
        return datetime.fromtimestamp(int(value) / 1000).astimezone().isoformat()
    except (TypeError, ValueError, OSError):
        return str(value)


def _print_human_steps() -> None:
    print("Action humaine requise pour AliExpress:")
    print("1. Ouvrir cette URL dans un navigateur:")
    print(f"   {AE.get_authorization_url()}")
    print("2. Se connecter au compte vendeur et autoriser l'application.")
    print("3. Copier l'URL finale de redirection, ou seulement le parametre code.")
    print("4. Lancer:")
    print("   projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.aliexpress_token_cli --code 'CODE_OU_URL_DE_REDIRECTION'")


def create_token(code: str) -> int:
    endpoint = AE.GATEWAY.rstrip("/") + "/rest"
    client = iop.IopClient(endpoint, AE.APPKEY, AE.APPSECRET)
    request = iop.IopRequest("/auth/token/create")
    request.add_api_param("code", code)

    response = client.execute(request)
    body = response.body or {}

    if str(body.get("code")) != "0" or "access_token" not in body:
        print("Echec creation token AliExpress.")
        print(body)
        return 1

    token_payload = AE._token_payload_from_response(body)
    AE.save_tokens(token_payload)

    try:
        send_recovery_alert(token_payload.get("account"), state_path=AE_TOKEN_EMAIL_SENT_PATH)
    except Exception as exc:
        print(f"Avertissement: echec envoi email de retablissement AliExpress: {exc}")
    AE_TOKEN_ACTION_REQUIRED_PATH.unlink(missing_ok=True)
    clear_alert_state(AE_TOKEN_EMAIL_SENT_PATH)

    print(f"Tokens AliExpress mis a jour: {AE.TOKENS_PATH}")
    print(f"Compte: {token_payload.get('account') or 'unknown'}")
    print(f"Access token expire: {_format_ms(token_payload.get('expire_time'))}")
    print("Refresh token valide jusqu'a: " f"{_format_ms(token_payload.get('refresh_token_valid_time'))}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Cree un nouveau token AliExpress depuis un code vendeur.")
    parser.add_argument(
        "--code",
        help="Code vendeur AliExpress, ou URL de redirection contenant ?code=...",
    )
    parser.add_argument(
        "--auth-url",
        action="store_true",
        help="Affiche uniquement l'URL d'autorisation vendeur.",
    )
    args = parser.parse_args(argv)

    if args.auth_url:
        print(AE.get_authorization_url())
        return 0

    code = _extract_code(args.code)
    if not code:
        _print_human_steps()
        return 0

    return create_token(code)


if __name__ == "__main__":
    raise SystemExit(main())
