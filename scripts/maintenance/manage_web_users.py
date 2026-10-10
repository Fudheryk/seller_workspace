#!/usr/bin/env python3
"""Provision and inspect web users without exposing passwords in arguments."""

import argparse
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from projects.seller_workspace.services.web_auth import (
    WebAuthError,
    create_web_user,
    get_web_user_by_email,
    reset_web_user_password,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Provision web users and grant access to existing shops.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    create = subparsers.add_parser("create", help="Create one email/password user.")
    create.add_argument("--email", required=True, help="Login email address.")
    create.add_argument(
        "--shop-id",
        required=True,
        action="append",
        type=int,
        help="Shop the user may access; repeat for multiple shops.",
    )
    create.add_argument(
        "--password-env",
        default="WEB_USER_PASSWORD",
        help="Environment variable containing the initial password.",
    )

    show = subparsers.add_parser("show", help="Show a user and authorized shop IDs.")
    show.add_argument("--email", required=True, help="Login email address.")

    reset_password = subparsers.add_parser(
        "reset-password",
        help="Replace a password and revoke all existing web sessions.",
    )
    reset_password.add_argument("--email", required=True, help="Login email address.")
    reset_password.add_argument(
        "--password-env",
        default="WEB_USER_PASSWORD",
        help="Environment variable containing the new password.",
    )
    return parser


def main(argv=None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "create":
            password = os.getenv(args.password_env)
            if not password:
                raise WebAuthError(f"environment variable {args.password_env} is missing or empty")
            user = create_web_user(args.email, password, args.shop_id)
            print(
                f"Created web user {user.email} (ID {user.user_id}) for shops " f"{', '.join(map(str, user.shop_ids))}."
            )
            return 0
        if args.command == "reset-password":
            password = os.getenv(args.password_env)
            if not password:
                raise WebAuthError(f"environment variable {args.password_env} is missing or empty")
            result = reset_web_user_password(args.email, password)
            print(f"Reset password for {result.user.email}; " f"revoked {result.sessions_revoked} web session(s).")
            return 0
        user = get_web_user_by_email(args.email)
        if user is None:
            print("Web user not found.")
            return 1
        print(f"Web user {user.email} (ID {user.user_id}); shops: " f"{', '.join(map(str, user.shop_ids)) or 'none'}.")
        return 0
    except WebAuthError as exc:
        print(f"Error: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
