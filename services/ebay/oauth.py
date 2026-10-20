import base64
import secrets
import time
from urllib.parse import unquote, urlencode
from xml.etree import ElementTree

import requests
from flask import jsonify, redirect, request

from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.services.ebay.accounts import (
    consume_connect_grant,
    consume_oauth_state,
    create_oauth_state,
    initialize_ebay_account_tables,
    schedule_shop_enrollment_discovery,
    save_oauth_connection,
)
from projects.seller_workspace.services.ebay.client import XML_NAMESPACE, EbayApiError, EbayConfigurationError
from projects.seller_workspace.services.ebay.config import load_ebay_oauth_config
from projects.seller_workspace.services.ebay.service import get_shop_ebay_marketplace, get_shop_ebay_site_id

OAUTH_STATE_LIFETIME_SECONDS = 600


def _oauth_completion_page(shop_id: int) -> tuple[str, int, dict[str, str]]:
    """Return a small, non-sensitive landing page for the OAuth popup.

    The onboarding page polls the server independently, so the popup does not
    need access to its opener (and can keep ``noopener``).  A visible fallback
    link is kept for browsers that refuse to close a script-opened tab.
    """

    onboarding_url = f"/shops/{int(shop_id)}/onboarding?connected=1"
    html = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><title>eBay connected</title>
<style>body{{margin:0;background:#f5f7fb;color:#101936;font:16px system-ui,sans-serif}}main{{max-width:520px;margin:12vh auto;padding:32px;background:#fff;border:1px solid #dce3f0;border-radius:14px;box-shadow:0 12px 35px #18254a14}}h1{{margin-top:0}}a{{color:#075ce5;font-weight:700}}</style></head>
<body><main><h1>eBay account connected</h1><p>Read-only discovery has started. You can return to the onboarding tab; it will update automatically.</p>
<p><a href="{onboarding_url}">Continue onboarding</a></p></main>
<script>window.setTimeout(function(){{ window.close(); }}, 1400);</script></body></html>"""
    return html, 200, {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store"}


def _exchange_authorization_code(code: str, session=None) -> dict:
    config = load_ebay_oauth_config()
    credentials = base64.b64encode(f"{config.client_id}:{config.client_secret}".encode("utf-8")).decode("ascii")
    http = session or requests.Session()
    try:
        response = http.post(
            config.token_url,
            headers={"Authorization": f"Basic {credentials}", "Content-Type": "application/x-www-form-urlencoded"},
            data={"grant_type": "authorization_code", "code": code, "redirect_uri": config.ru_name},
            timeout=config.timeout,
        )
        response.raise_for_status()
        payload = response.json()
        if not payload.get("access_token") or not payload.get("refresh_token"):
            raise ValueError("token response is incomplete")
        return payload
    except requests.HTTPError as exc:
        response = exc.response
        error_name = "unknown_error"
        if response is not None:
            try:
                error_name = response.json().get("error", error_name)
            except (AttributeError, TypeError, ValueError):
                pass
        status = response.status_code if response is not None else "unknown"
        raise EbayApiError(f"Unable to exchange the eBay authorization code: {error_name} (HTTP {status})") from exc
    except (requests.RequestException, ValueError, TypeError) as exc:
        raise EbayApiError("Unable to exchange the eBay authorization code") from exc


def _xml_text(root, name: str) -> str:
    node = root.find(f"{{{XML_NAMESPACE}}}{name}")
    return (node.text or "").strip() if node is not None else ""


def _get_user_identity(access_token: str, site_id: int, session=None) -> tuple[str, str | None]:
    config = load_ebay_oauth_config()
    http = session or requests.Session()
    body = ElementTree.tostring(
        ElementTree.Element("GetUserRequest", xmlns=XML_NAMESPACE),
        encoding="utf-8",
        xml_declaration=True,
    )
    try:
        response = http.post(
            (
                "https://api.sandbox.ebay.com/ws/api.dll"
                if config.environment == "sandbox"
                else "https://api.ebay.com/ws/api.dll"
            ),
            headers={
                "Content-Type": "text/xml",
                "X-EBAY-API-CALL-NAME": "GetUser",
                "X-EBAY-API-COMPATIBILITY-LEVEL": "1455",
                "X-EBAY-API-SITEID": str(site_id),
                "X-EBAY-API-IAF-TOKEN": access_token,
            },
            data=body,
            timeout=config.timeout,
        )
        response.raise_for_status()
        root = ElementTree.fromstring(response.content)
    except (requests.RequestException, ElementTree.ParseError) as exc:
        raise EbayApiError("Unable to identify the connected eBay account") from exc
    if _xml_text(root, "Ack") not in {"Success", "Warning"}:
        raise EbayApiError("eBay rejected the account identity request")
    user = root.find(f"{{{XML_NAMESPACE}}}User")
    if user is None:
        raise EbayApiError("eBay account identity is missing from GetUser response")
    user_id = _xml_text(user, "UserID")
    eias_token = _xml_text(user, "EIASToken") or None
    if not user_id:
        raise EbayApiError("eBay UserID is missing from GetUser response")
    return user_id, eias_token


def init_app(app) -> None:
    initialize_ebay_account_tables()

    @app.get("/ebay/privacy")
    def ebay_privacy():
        return (
            """<!doctype html>
<html lang="fr"><head><meta charset="utf-8"><title>Confidentialite - Integration eBay</title></head>
<body><h1>Politique de confidentialite</h1>
<p>Cette application utilise l'autorisation eBay afin de mettre a jour le prix et la quantite
des annonces des comptes vendeurs connectes.</p>
<p>Elle ne collecte pas les mots de passe eBay. Les jetons OAuth sont conserves sur le serveur
et ne sont pas transmis aux feuilles de calcul ni au navigateur.</p>
<p>Les donnees de connexion sont supprimees lorsqu'une notification eBay de suppression de compte
correspondante est recue.</p>
<p>Contact : frederic.gilgarcia@gmail.com</p></body></html>""",
            200,
            {"Content-Type": "text/html; charset=utf-8"},
        )

    @app.get("/ebay/connect")
    def ebay_connect():
        grant = request.headers.get("X-Ebay-Connect-Grant") or request.args.get("grant", "")
        if not grant:
            return jsonify({"error": "one-time connection grant is required"}), 400
        try:
            config = load_ebay_oauth_config()
        except ValueError as exc:
            console(LogLevel.ERROR, f"eBay OAuth connection is not configured: {exc}")
            return jsonify({"error": "eBay OAuth is not configured"}), 503
        shop_id = consume_connect_grant(grant)
        if shop_id is None:
            return jsonify({"error": "invalid or expired connection grant"}), 403
        try:
            get_shop_ebay_site_id(shop_id)
        except EbayConfigurationError as exc:
            console(LogLevel.ERROR, f"eBay OAuth connection is not configured: {exc}")
            return jsonify({"error": "shop is not configured for eBay"}), 400
        state = secrets.token_urlsafe(32)
        create_oauth_state(shop_id, state, int(time.time()) + OAUTH_STATE_LIFETIME_SECONDS)
        query = urlencode(
            {
                "client_id": config.client_id,
                "redirect_uri": config.ru_name,
                "response_type": "code",
                "scope": " ".join(config.scopes),
                "state": state,
            }
        )
        return redirect(f"{config.authorization_url}?{query}", code=302)

    @app.get("/ebay/oauth/callback")
    def ebay_oauth_callback():
        state = request.headers.get("X-Ebay-OAuth-State") or request.args.get("state", "")
        encoded_header_code = request.headers.get("X-Ebay-OAuth-Code")
        code = unquote(encoded_header_code) if encoded_header_code else request.args.get("code", "")
        oauth_error = request.headers.get("X-Ebay-OAuth-Error") or request.args.get("error")
        if oauth_error:
            return jsonify({"error": "eBay authorization was declined"}), 400
        if not state or not code:
            return jsonify({"error": "code and state are required"}), 400
        shop_id = consume_oauth_state(state)
        if shop_id is None:
            return jsonify({"error": "invalid or expired OAuth state"}), 400
        try:
            config = load_ebay_oauth_config()
            site_id = get_shop_ebay_site_id(shop_id)
            marketplace_id = get_shop_ebay_marketplace(shop_id)
            token_payload = _exchange_authorization_code(code)
            user_id, eias_token = _get_user_identity(token_payload["access_token"], site_id)
            granted_scopes = tuple(
                filter(None, str(token_payload.get("scope") or "").split())
            ) or config.scopes
            account_id = save_oauth_connection(
                shop_id,
                config.environment,
                site_id,
                marketplace_id,
                user_id,
                eias_token,
                token_payload,
                granted_scopes,
            )
            schedule_shop_enrollment_discovery(shop_id)
        except (ValueError, KeyError, EbayApiError, EbayConfigurationError) as exc:
            console(LogLevel.ERROR, f"eBay OAuth callback failed for shop {shop_id}: {exc}")
            return jsonify({"error": "unable to connect the eBay account"}), 502
        console(LogLevel.INFO, f"eBay account {account_id} connected to shop {shop_id}; API remains disabled")
        return _oauth_completion_page(shop_id)
