from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit

from flask import Blueprint, current_app, jsonify, render_template, request

from projects.seller_workspace.core.database import DATABASE
from projects.seller_workspace.services.onbuy.client import (
    OnBuyApiError,
    OnBuyConfigurationError,
)
from projects.seller_workspace.services.onbuy.service import OnBuyService
from projects.seller_workspace.services.web_auth_api import (
    _display_shop_name,
    current_request_web_user,
)

onbuy_api = Blueprint(
    "onbuy_api",
    __name__,
    template_folder=str(Path(__file__).resolve().parents[2] / "web" / "templates"),
)


def _database():
    return current_app.config.get(
        "ONBUY_DATABASE",
        current_app.config.get("EBAY_LISTING_DATABASE", DATABASE),
    )


def _authorized(shop_id: int):
    user = current_request_web_user(database=current_app.config.get("WEB_AUTH_DATABASE", _database()))
    if user is None:
        return None, (jsonify({"ok": False, "error": "authentication required"}), 401)
    if int(shop_id) not in user.shop_ids:
        return None, (jsonify({"ok": False, "error": "shop access denied"}), 403)
    return user, None


def _service(shop_id: int) -> OnBuyService:
    return OnBuyService(shop_id, database=_database())


def _pagination():
    try:
        page = max(1, int(request.args.get("page", "1")))
        limit = max(4, min(200, int(request.args.get("limit", "25"))))
    except ValueError as exc:
        raise ValueError("invalid pagination") from exc
    return page, limit, (page - 1) * limit


def _require_browser_write():
    if request.headers.get("X-Requested-With") != "XMLHttpRequest":
        return jsonify({"ok": False, "error": "browser request header required"}), 403
    origin = request.headers.get("Origin")
    if origin:
        parsed = urlsplit(origin)
        expected = urlsplit(request.host_url)
        if (parsed.scheme, parsed.netloc) != (expected.scheme, expected.netloc):
            return jsonify({"ok": False, "error": "cross-origin request rejected"}), 403
    return None


@onbuy_api.get("/shops/<int:shop_id>/marketplaces/onbuy")
def onbuy_page(shop_id: int):
    user = current_request_web_user(database=current_app.config.get("WEB_AUTH_DATABASE", _database()))
    if user is None:
        from flask import redirect, url_for

        return redirect(url_for("web_auth_api.login_page"), code=302)
    if shop_id not in user.shop_ids:
        return render_template("web_forbidden.html", user=user), 403
    return render_template(
        "web_onbuy.html",
        user=user,
        shop_id=shop_id,
        shop_name=_display_shop_name(shop_id),
    )


@onbuy_api.get("/api/shops/<int:shop_id>/marketplaces/onbuy/status")
def onbuy_status(shop_id: int):
    _user, denied = _authorized(shop_id)
    if denied:
        return denied
    return jsonify({"ok": True, **_service(shop_id).connection_status()})


@onbuy_api.get("/api/shops/<int:shop_id>/marketplaces/onbuy/catalog")
def onbuy_catalog(shop_id: int):
    _user, denied = _authorized(shop_id)
    if denied:
        return denied
    try:
        page, limit, offset = _pagination()
        status = str(request.args.get("status") or "all").strip().lower()
        if status not in {"all", "confirmed", "ambiguous", "not_found", "error", "unverified"}:
            raise ValueError("unsupported catalog status")
        items, total = _service(shop_id).catalog(
            search=str(request.args.get("search") or ""),
            status=status,
            limit=limit,
            offset=offset,
        )
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({"ok": True, "items": items, "page": page, "limit": limit, "total": total})


@onbuy_api.get("/api/shops/<int:shop_id>/marketplaces/onbuy/offers")
def onbuy_offers(shop_id: int):
    _user, denied = _authorized(shop_id)
    if denied:
        return denied
    try:
        page, limit, offset = _pagination()
        status = str(request.args.get("status") or "all").strip().lower()
        items, total, unmatched = _service(shop_id).offers(
            search=str(request.args.get("search") or ""),
            status=status,
            limit=limit,
            offset=offset,
        )
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify(
        {
            "ok": True,
            "items": items,
            "page": page,
            "limit": limit,
            "total": total,
            "unmatchedImports": unmatched,
        }
    )


@onbuy_api.post("/api/shops/<int:shop_id>/marketplaces/onbuy/discover")
def onbuy_discover(shop_id: int):
    _user, denied = _authorized(shop_id)
    if denied:
        return denied
    rejected = _require_browser_write()
    if rejected:
        return rejected
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or not isinstance(payload.get("productIds"), list):
        return jsonify({"ok": False, "error": "productIds array is required"}), 400
    return _remote_action(lambda: _service(shop_id).discover(payload["productIds"]))


@onbuy_api.post("/api/shops/<int:shop_id>/marketplaces/onbuy/import-offers")
def onbuy_import_offers(shop_id: int):
    _user, denied = _authorized(shop_id)
    if denied:
        return denied
    rejected = _require_browser_write()
    if rejected:
        return rejected
    payload = request.get_json(silent=True) or {}
    try:
        limit = max(1, min(int(payload.get("limit", 100)), 100))
        offset = max(0, int(payload.get("offset", 0)))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "invalid import pagination"}), 400
    return _remote_action(lambda: _service(shop_id).import_offers(limit=limit, offset=offset))


@onbuy_api.post("/api/shops/<int:shop_id>/marketplaces/onbuy/competition")
def onbuy_competition(shop_id: int):
    _user, denied = _authorized(shop_id)
    if denied:
        return denied
    rejected = _require_browser_write()
    if rejected:
        return rejected
    payload = request.get_json(silent=True) or {}
    skus = payload.get("skus") or []
    if not isinstance(skus, list):
        return jsonify({"ok": False, "error": "skus must be an array"}), 400
    return _remote_action(lambda: _service(shop_id).refresh_competition(skus))


def _remote_action(callback):
    try:
        result = callback()
    except OnBuyConfigurationError:
        return jsonify({"ok": False, "error": "Connexion OnBuy non configurée"}), 409
    except PermissionError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 403
    except (OnBuyApiError, ValueError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 502 if isinstance(exc, OnBuyApiError) else 400
    return jsonify({"ok": True, **result})


def init_app(app) -> None:
    app.register_blueprint(onbuy_api)

