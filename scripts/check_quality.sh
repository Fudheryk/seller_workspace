#!/usr/bin/env bash
set -euo pipefail

PYTHON_BIN="${PYTHON_BIN:-projects/infra/.venv/bin/python}"
PATHS=(projects/infra/gateway projects/seller_workspace projects/thai_english projects/breakout_ai_public)
MYPY_PATHS=(projects/seller_workspace/core/conversions.py projects/seller_workspace/core/url_utils.py projects/seller_workspace/core/reference_codes.py projects/seller_workspace/providers/result.py projects/seller_workspace/shop/billing.py)

"${PYTHON_BIN}" -m pytest -c projects/seller_workspace/pytest.ini
"${PYTHON_BIN}" -m pytest -c projects/infra/gateway/pytest.ini
"${PYTHON_BIN}" -m pytest -c projects/breakout_ai_public/pytest.ini
"${PYTHON_BIN}" -m pytest -c projects/thai_english/pytest.ini
"${PYTHON_BIN}" -m flake8 --config projects/infra/dev/.flake8 "${PATHS[@]}"
"${PYTHON_BIN}" -m black --config projects/infra/dev/pyproject.toml --check "${PATHS[@]}"
"${PYTHON_BIN}" -m isort --settings-path projects/infra/dev/pyproject.toml --check-only "${PATHS[@]}"
"${PYTHON_BIN}" -m mypy --config-file projects/infra/dev/pyproject.toml "${MYPY_PATHS[@]}"
"${PYTHON_BIN}" projects/seller_workspace/scripts/quality/check_provider_sizes.py --max-lines 300
