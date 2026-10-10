import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from projects.seller_workspace import iop
from projects.seller_workspace.core.paths import AE_TOKEN_ACTION_REQUIRED_PATH, AE_TOKEN_EMAIL_SENT_PATH, ALIEXPRESS_TOKENS_PATH
from projects.seller_workspace.providers import aliexpress as AE
from projects.seller_workspace.services.aliexpress_auth_alerts import clear_alert_state, send_reauthorization_alert, send_recovery_alert

ALERT_PATH = AE_TOKEN_ACTION_REQUIRED_PATH
TOKENS_PATH = ALIEXPRESS_TOKENS_PATH


def now_paris() -> str:
    return datetime.now(ZoneInfo("Europe/Paris")).strftime("%Y-%m-%d %H:%M:%S Europe/Paris")


def format_ms_timestamp(value) -> str:
    if not value:
        return "inconnue"
    try:
        dt = datetime.fromtimestamp(int(value) / 1000, tz=timezone.utc)
        return dt.astimezone(ZoneInfo("Europe/Paris")).strftime("%Y-%m-%d %H:%M:%S Europe/Paris")
    except Exception:
        return str(value)


def redacted_token_body(body: dict) -> dict:
    redacted = dict(body)
    for key in ("access_token", "refresh_token"):
        if key in redacted:
            redacted[key] = "***redacted***"
    return redacted


def write_reauthorization_marker(reason: str, alert_path=ALERT_PATH) -> None:
    alert_path.parent.mkdir(parents=True, exist_ok=True)
    alert_path.write_text(
        "\n".join(
            [
                "Action humaine requise pour AliExpress",
                f"Date: {now_paris()}",
                f"Raison: {reason}",
                f"URL autorisation: {AE.get_authorization_url()}",
                "Commande ensuite:",
                "projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.aliexpress_token_cli --code 'CODE_OU_URL_DE_REDIRECTION'",
                "",
            ]
        ),
        encoding="utf-8",
    )


def clear_reauthorization_marker(alert_path=ALERT_PATH, email_state_path=AE_TOKEN_EMAIL_SENT_PATH) -> None:
    try:
        alert_path.unlink()
    except FileNotFoundError:
        pass
    clear_alert_state(email_state_path)


def print_reauthorization_instructions(
    reason: str,
    alert_path=ALERT_PATH,
    email_state_path=AE_TOKEN_EMAIL_SENT_PATH,
) -> None:
    write_reauthorization_marker(reason, alert_path=alert_path)
    try:
        sent = send_reauthorization_alert(
            reason,
            AE.get_authorization_url(),
            state_path=email_state_path,
        )
        status = "envoyée" if sent else "déjà envoyée pour cet incident"
        print(f"[{now_paris()}] Alerte email AliExpress {status}")
    except Exception as exc:
        print(f"[{now_paris()}] Échec envoi alerte email AliExpress: {exc}")
    print(f"[{now_paris()}] Réautorisation vendeur AliExpress requise")
    print(f"[{now_paris()}] URL autorisation: {AE.get_authorization_url()}")
    print(
        f"[{now_paris()}] Commande ensuite: "
        "projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.aliexpress_token_cli --code 'CODE_OU_URL_DE_REDIRECTION'"
    )
    print(f"[{now_paris()}] Marqueur cree: {alert_path}")


def warn_if_refresh_token_expires_soon(
    body: dict,
    alert_path=ALERT_PATH,
    email_state_path=AE_TOKEN_EMAIL_SENT_PATH,
) -> bool:
    refresh_expires_in = body.get("refresh_expires_in")
    if refresh_expires_in is None:
        return False

    try:
        remaining = int(refresh_expires_in)
    except (TypeError, ValueError):
        return False

    if remaining <= 7 * 24 * 3600:
        hours = round(remaining / 3600, 2)
        print(f"[{now_paris()}] Refresh token AE proche expiration absolue: " f"{hours} heures restantes")
        print_reauthorization_instructions(
            f"refresh token proche expiration absolue: {hours} heures restantes",
            alert_path=alert_path,
            email_state_path=email_state_path,
        )
        return True

    return False


def load_refresh_token(tokens_path=TOKENS_PATH):
    if not tokens_path.exists():
        raise SystemExit(f"[{now_paris()}] {tokens_path} introuvable")

    tokens = json.loads(tokens_path.read_text(encoding="utf-8"))
    refresh_token = tokens.get("refresh_token")
    refresh_token_valid_time = tokens.get("refresh_token_valid_time")

    if not refresh_token:
        raise SystemExit(f"[{now_paris()}] refresh_token manquant dans le fichier JSON")

    return refresh_token, refresh_token_valid_time


def ensure_refresh_token_not_expired(
    refresh_token_valid_time,
    alert_path=ALERT_PATH,
    email_state_path=AE_TOKEN_EMAIL_SENT_PATH,
) -> None:
    if not refresh_token_valid_time:
        return

    now_ms = int(datetime.now(tz=timezone.utc).timestamp() * 1000)
    if now_ms >= int(refresh_token_valid_time):
        reason = f"refresh token expire depuis {format_ms_timestamp(refresh_token_valid_time)}"
        print(f"[{now_paris()}] {reason}")
        print_reauthorization_instructions(
            reason,
            alert_path=alert_path,
            email_state_path=email_state_path,
        )
        raise SystemExit(1)


def refresh_token(
    tokens_path=TOKENS_PATH,
    alert_path=ALERT_PATH,
    email_state_path=AE_TOKEN_EMAIL_SENT_PATH,
) -> int:
    print(f"[{now_paris()}] Démarrage du refresh token AliExpress")
    refresh_token_value, refresh_token_valid_time = load_refresh_token(tokens_path)
    ensure_refresh_token_not_expired(
        refresh_token_valid_time,
        alert_path=alert_path,
        email_state_path=email_state_path,
    )

    endpoint = AE.GATEWAY.rstrip("/") + "/rest"
    client = iop.IopClient(endpoint, AE.APPKEY, AE.APPSECRET)
    request = iop.IopRequest("/auth/token/refresh")
    request.add_api_param("refresh_token", refresh_token_value)

    try:
        resp = client.execute(request)
    except Exception as exc:
        raise SystemExit(f"[{now_paris()}] Erreur reseau/API refresh token AliExpress: {exc}")

    body = resp.body or {}
    print(f"[{now_paris()}] Réponse API:", redacted_token_body(body))

    if str(body.get("code")) != "0" or "access_token" not in body:
        if body.get("code") == "IllegalRefreshToken":
            print_reauthorization_instructions(
                "AliExpress a retourne IllegalRefreshToken",
                alert_path=alert_path,
                email_state_path=email_state_path,
            )
        print(f"[{now_paris()}] Échec du refresh du token AliExpress")
        raise SystemExit(1)

    new_tokens = AE._token_payload_from_response(body, refresh_token_value)
    AE.service.TOKENS_PATH = tokens_path
    AE.service.save_tokens(new_tokens)

    print(f"[{now_paris()}] Tokens AliExpress mis à jour -> {tokens_path.resolve()}")
    print(f"[{now_paris()}] Access token expire: {format_ms_timestamp(new_tokens.get('expire_time'))}")
    print(
        f"[{now_paris()}] Refresh token valide jusqu'à: "
        f"{format_ms_timestamp(new_tokens.get('refresh_token_valid_time'))}"
    )
    if not warn_if_refresh_token_expires_soon(
        body,
        alert_path=alert_path,
        email_state_path=email_state_path,
    ):
        try:
            send_recovery_alert(new_tokens.get("account"), state_path=email_state_path)
        except Exception as exc:
            print(f"[{now_paris()}] Échec envoi email de rétablissement AliExpress: {exc}")
        clear_reauthorization_marker(alert_path=alert_path, email_state_path=email_state_path)
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Refresh AliExpress access token.")
    parser.add_argument("--tokens-path", type=Path, default=TOKENS_PATH)
    parser.add_argument("--alert-path", type=Path, default=ALERT_PATH)
    parser.add_argument("--email-state-path", type=Path, default=AE_TOKEN_EMAIL_SENT_PATH)
    args = parser.parse_args(argv)
    return refresh_token(
        tokens_path=args.tokens_path,
        alert_path=args.alert_path,
        email_state_path=args.email_state_path,
    )


if __name__ == "__main__":
    raise SystemExit(main())
