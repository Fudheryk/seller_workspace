from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import os
import time
from pathlib import Path

from flask import Blueprint, current_app, jsonify, redirect, render_template, request, url_for

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.web_auth import (
    DEFAULT_SESSION_TTL_SECONDS,
    WebAuthError,
    authenticate_web_user,
    get_authenticated_web_user,
    revoke_web_session,
)
from projects.seller_workspace.services.shop_onboarding import provision_api_shop
from projects.seller_workspace.services.ebay.listing.models import ListingContractError

web_auth_api = Blueprint(
    "web_auth_api",
    __name__,
    template_folder=str(Path(__file__).resolve().parents[1] / "web" / "templates"),
)
DEFAULT_COOKIE_NAME = "w3line_web_session"


def _database() -> str | Path:
    return current_app.config.get("WEB_AUTH_DATABASE", DATABASE)


def _cookie_name() -> str:
    return current_app.config.get("WEB_AUTH_COOKIE_NAME", DEFAULT_COOKIE_NAME)


def _ttl_seconds() -> int:
    return int(current_app.config.get("WEB_AUTH_SESSION_TTL_SECONDS", DEFAULT_SESSION_TTL_SECONDS))


def _secure_cookie() -> bool:
    configured = current_app.config.get("WEB_AUTH_SECURE_COOKIE")
    if configured is not None:
        return bool(configured)
    return os.getenv("WEB_AUTH_SECURE_COOKIE", "true").strip().lower() not in {"0", "false", "no"}


def current_request_web_user(*, database: str | Path | None = None):
    return get_authenticated_web_user(request.cookies.get(_cookie_name()), database=database or _database())


def _display_shop_name(shop_id: int) -> str:
    database = current_app.config.get("EBAY_LISTING_DATABASE", _database())
    try:
        with connect_database(database) as conn:
            row = conn.execute(
                "SELECT name FROM shopParameters WHERE shopId=?", (int(shop_id),)
            ).fetchone()
    except sqlite3.OperationalError:
        return ""
    value = str(row[0] or "").strip() if row else ""
    if not value or value.upper().endswith("UNDEFINED"):
        return ""
    return value


@web_auth_api.get("/login")
def login_page():
    if current_request_web_user() is not None:
        return redirect(url_for("web_auth_api.dashboard_page"), code=302)
    return render_template("web_login.html")


@web_auth_api.get("/dashboard")
def dashboard_page():
    user = current_request_web_user()
    if user is None:
        return redirect(url_for("web_auth_api.login_page"), code=302)
    return render_template(
        "web_dashboard.html",
        user=user,
        shop_names={shop_id: _display_shop_name(shop_id) for shop_id in user.shop_ids},
    )


@web_auth_api.post("/api/shops")
@web_auth_api.post("/api/shops/create")
def create_api_shop():
    user = current_request_web_user()
    if user is None:
        return jsonify({"ok": False, "error": "authentication required"}), 401
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "a JSON object is required"}), 400
    created = None
    for attempt in range(3):
        try:
            created = provision_api_shop(
                user.user_id,
                user.email,
                payload.get("name"),
                payload.get("marketplaceId"),
                database=current_app.config.get("EBAY_LISTING_DATABASE", _database()),
            )
            break
        except (ListingContractError, sqlite3.IntegrityError, ValueError) as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc).lower() and "busy" not in str(exc).lower():
                current_app.logger.exception("Unable to provision API shop")
                return jsonify({"ok": False, "error": f"database error: {exc}"}), 500
            if attempt < 2:
                time.sleep(0.25 * (attempt + 1))
                continue
            current_app.logger.warning("Shop creation remained blocked by SQLite after 3 attempts")
            return jsonify({
                "ok": False,
                "error": "La base est temporairement occupée. Réessayez dans quelques secondes.",
            }), 503
    if created is None:  # defensive: every failed branch above already returns
        return jsonify({"ok": False, "error": "Unable to create the shop"}), 500
    return (
        jsonify(
            {
                "ok": True,
                "shopId": created.shop_id,
                "name": created.name,
                "marketplaceId": created.marketplace_id,
                "shopToken": created.token,
                "onboardingUrl": url_for(
                    "web_auth_api.onboarding_page", shop_id=created.shop_id
                ),
            }
        ),
        201,
    )


@web_auth_api.get("/shops/<int:shop_id>/listings")
def listings_page(shop_id: int):
    user = current_request_web_user()
    if user is None:
        return redirect(url_for("web_auth_api.login_page"), code=302)
    if shop_id not in user.shop_ids:
        return render_template("web_forbidden.html", user=user), 403
    return render_template("web_listings.html", user=user, shop_id=shop_id, shop_name=_display_shop_name(shop_id))


@web_auth_api.get("/shops/<int:shop_id>/overview")
def shop_overview_page(shop_id: int):
    user = current_request_web_user()
    if user is None:
        return redirect(url_for("web_auth_api.login_page"), code=302)
    if shop_id not in user.shop_ids:
        return render_template("web_forbidden.html", user=user), 403
    return render_template("web_shop_overview.html", user=user, shop_id=shop_id, shop_name=_display_shop_name(shop_id))


@web_auth_api.get("/shops/<int:shop_id>/review")
def review_page(shop_id: int):
    user = current_request_web_user()
    if user is None:
        return redirect(url_for("web_auth_api.login_page"), code=302)
    if shop_id not in user.shop_ids:
        return render_template("web_forbidden.html", user=user), 403
    return render_template("web_review.html", user=user, shop_id=shop_id, shop_name=_display_shop_name(shop_id))


@web_auth_api.get("/shops/<int:shop_id>/activity")
def activity_page(shop_id: int):
    user = current_request_web_user()
    if user is None:
        return redirect(url_for("web_auth_api.login_page"), code=302)
    if shop_id not in user.shop_ids:
        return render_template("web_forbidden.html", user=user), 403
    return render_template("web_activity.html", user=user, shop_id=shop_id, shop_name=_display_shop_name(shop_id))


@web_auth_api.get("/shops/<int:shop_id>/health")
def health_page(shop_id: int):
    user = current_request_web_user()
    if user is None:
        return redirect(url_for("web_auth_api.login_page"), code=302)
    if shop_id not in user.shop_ids:
        return render_template("web_forbidden.html", user=user), 403
    return render_template(
        "web_health.html",
        user=user,
        shop_id=shop_id,
        shop_name=_display_shop_name(shop_id),
    )


@web_auth_api.get("/shops/<int:shop_id>/aspects")
def aspects_page(shop_id: int):
    user = current_request_web_user()
    if user is None:
        return redirect(url_for("web_auth_api.login_page"), code=302)
    if shop_id not in user.shop_ids:
        return render_template("web_forbidden.html", user=user), 403
    return render_template("web_aspects.html", user=user, shop_id=shop_id, shop_name=_display_shop_name(shop_id))


@web_auth_api.get("/shops/<int:shop_id>/performance")
def performance_page(shop_id: int):
    user = current_request_web_user()
    if user is None:
        return redirect(url_for("web_auth_api.login_page"), code=302)
    if shop_id not in user.shop_ids:
        return render_template("web_forbidden.html", user=user), 403
    return render_template("web_performance.html", user=user, shop_id=shop_id, shop_name=_display_shop_name(shop_id))


@web_auth_api.get("/shops/<int:shop_id>/sales")
def sales_page(shop_id: int):
    user = current_request_web_user()
    if user is None:
        return redirect(url_for("web_auth_api.login_page"), code=302)
    if shop_id not in user.shop_ids:
        return render_template("web_forbidden.html", user=user), 403
    return render_template(
        "web_sales.html",
        user=user,
        shop_id=shop_id,
        shop_name=_display_shop_name(shop_id),
        shops=[
            {"shop_id": allowed_shop_id, "name": _display_shop_name(allowed_shop_id)}
            for allowed_shop_id in user.shop_ids
        ],
    )


@web_auth_api.get("/shops/<int:shop_id>/sales-categories")
def sales_categories_page(shop_id: int):
    user = current_request_web_user()
    if user is None:
        return redirect(url_for("web_auth_api.login_page"), code=302)
    if shop_id not in user.shop_ids:
        return render_template("web_forbidden.html", user=user), 403
    return render_template(
        "web_sales_categories.html",
        user=user,
        shop_id=shop_id,
        shop_name=_display_shop_name(shop_id),
        shops=[
            {"shop_id": allowed_shop_id, "name": _display_shop_name(allowed_shop_id)}
            for allowed_shop_id in user.shop_ids
        ],
    )


@web_auth_api.get("/shops/<int:shop_id>/alerts")
def alerts_page(shop_id: int):
    user = current_request_web_user()
    if user is None:
        return redirect(url_for("web_auth_api.login_page"), code=302)
    if shop_id not in user.shop_ids:
        return render_template("web_forbidden.html", user=user), 403
    from projects.seller_workspace.services.supplier_monitor.repository import DESTINATION_COUNTRIES
    return render_template(
        "web_alerts.html",
        user=user,
        shop_id=shop_id,
        shop_name=_display_shop_name(shop_id),
        countries=DESTINATION_COUNTRIES,
    )


@web_auth_api.get("/shops/<int:shop_id>/settings")
def settings_page(shop_id: int):
    user = current_request_web_user()
    if user is None:
        return redirect(url_for("web_auth_api.login_page"), code=302)
    if shop_id not in user.shop_ids:
        return render_template("web_forbidden.html", user=user), 403
    return render_template("web_settings.html", user=user, shop_id=shop_id, shop_name=_display_shop_name(shop_id))


@web_auth_api.get("/shops/<int:shop_id>/onboarding")
def onboarding_page(shop_id: int):
    user = current_request_web_user()
    if user is None:
        return redirect(url_for("web_auth_api.login_page"), code=302)
    if shop_id not in user.shop_ids:
        return render_template("web_forbidden.html", user=user), 403
    return render_template(
        "web_onboarding.html",
        user=user,
        shop_id=shop_id,
        shop_name=_display_shop_name(shop_id),
    )


@web_auth_api.post("/api/auth/login")
def login():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "a JSON object is required"}), 400
    try:
        session = authenticate_web_user(
            payload.get("email"),
            payload.get("password"),
            ttl_seconds=_ttl_seconds(),
            database=_database(),
        )
    except WebAuthError:
        session = None
    if session is None:
        return jsonify({"ok": False, "error": "invalid email or password"}), 401
    response = jsonify(
        {
            "ok": True,
            "user": session.user.to_dict(),
            "expiresAt": session.expires_at,
        }
    )
    response.set_cookie(
        _cookie_name(),
        session.token,
        max_age=_ttl_seconds(),
        secure=_secure_cookie(),
        httponly=True,
        samesite="Lax",
        path="/",
    )
    return response


@web_auth_api.get("/api/auth/session")
def current_session():
    user = current_request_web_user()
    if user is None:
        return jsonify({"ok": False, "authenticated": False}), 401
    return jsonify({"ok": True, "authenticated": True, "user": user.to_dict()})


@web_auth_api.post("/api/auth/logout")
def logout():
    revoke_web_session(request.cookies.get(_cookie_name()), database=_database())
    response = jsonify({"ok": True, "authenticated": False})
    response.delete_cookie(
        _cookie_name(),
        secure=_secure_cookie(),
        httponly=True,
        samesite="Lax",
        path="/",
    )
    return response


def init_app(app) -> None:
    app.register_blueprint(web_auth_api)
