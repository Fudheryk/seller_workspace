from flask import Blueprint, current_app, jsonify, request

from projects.seller_workspace.core.database import DATABASE
from projects.seller_workspace.services.ebay.shop_overview_api import _authorized_shop, _cors, _error
from projects.seller_workspace.services.supplier_monitor.repository import (
    DESTINATION_COUNTRIES,
    delete_destination_alert,
    enqueue_destination_alert,
    list_destination_alerts,
    set_destination_alert_paused,
)


destination_alerts_api = Blueprint("destination_alerts_api", __name__)


def _database():
    return current_app.config.get("EBAY_LISTING_DATABASE", DATABASE)


@destination_alerts_api.route("/api/shops/<int:shop_id>/destination-alerts", methods=["GET"])
def read_destination_alerts(shop_id: int):
    if not _authorized_shop(shop_id):
        return _error("authentication required", 401)
    return _cors(jsonify({
        "ok": True,
        "countries": [{"code": code, "name": name} for code, name in DESTINATION_COUNTRIES],
        "alerts": list_destination_alerts(shop_id, database=_database()),
    }))


@destination_alerts_api.route("/api/shops/<int:shop_id>/destination-alerts", methods=["POST"])
def create_destination_alert(shop_id: int):
    if not _authorized_shop(shop_id):
        return _error("authentication required", 401)
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    try:
        alert = enqueue_destination_alert(
            shop_id,
            payload.get("url"),
            payload.get("countryCode"),
            database=_database(),
        )
    except ValueError as exc:
        return _error(str(exc), 400)
    return _cors(jsonify({"ok": True, "alert": alert})), 201


@destination_alerts_api.route(
    "/api/shops/<int:shop_id>/destination-alerts/<int:alert_id>",
    methods=["POST"],
)
def update_destination_alert(shop_id: int, alert_id: int):
    if not _authorized_shop(shop_id):
        return _error("authentication required", 401)
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    action = str(payload.get("action") or "")
    if action not in {"pause", "resume"}:
        return _error("action must be pause or resume", 400)
    try:
        alert = set_destination_alert_paused(
            shop_id,
            alert_id,
            action == "pause",
            database=_database(),
        )
    except ValueError as exc:
        return _error(str(exc), 400)
    return _cors(jsonify({"ok": True, "alert": alert}))


@destination_alerts_api.route(
    "/api/shops/<int:shop_id>/destination-alerts/<int:alert_id>",
    methods=["DELETE"],
)
def remove_destination_alert(shop_id: int, alert_id: int):
    if not _authorized_shop(shop_id):
        return _error("authentication required", 401)
    try:
        delete_destination_alert(shop_id, alert_id, database=_database())
    except ValueError as exc:
        return _error(str(exc), 400)
    return _cors(jsonify({"ok": True}))
