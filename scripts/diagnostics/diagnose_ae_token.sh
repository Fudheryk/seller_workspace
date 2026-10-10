#!/usr/bin/env bash
# Diagnostic AliExpress token/scraping.
# Usage:
#   projects/seller_workspace/scripts/diagnostics/diagnose_ae_token.sh
#   projects/seller_workspace/scripts/diagnostics/diagnose_ae_token.sh 2026-07-08
#   projects/seller_workspace/scripts/diagnostics/diagnose_ae_token.sh 08/07/2026

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$PROJECT_DIR"

SINCE_INPUT="${1:-2026-07-08}"
TAIL_LINES="${TAIL_LINES:-200}"

read -r SINCE_DATE SINCE_COMPACT < <(
python3 - "$SINCE_INPUT" <<'PY'
from datetime import datetime
import sys

value = sys.argv[1]
for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%Y%m%d"):
    try:
        dt = datetime.strptime(value, fmt)
        print(dt.strftime("%Y-%m-%d"), dt.strftime("%Y%m%d"))
        raise SystemExit(0)
    except ValueError:
        pass

raise SystemExit(f"Invalid date: {value}. Expected YYYY-MM-DD, DD/MM/YYYY, or YYYYMMDD.")
PY
)

section() {
    printf "\n## %s\n" "$1"
}

section "Context"
date
echo "project=$PROJECT_DIR"
echo "diagnostic_script=$SCRIPT_DIR/$(basename "${BASH_SOURCE[0]}")"
echo "since=$SINCE_DATE"
echo "tail_lines=$TAIL_LINES"

section "Token metadata (redacted)"
python3 - <<'PY'
import json
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

path = Path("projects/seller_workspace/data/aliexpress_tokens.json")
if not path.exists():
    print("projects/seller_workspace/data/aliexpress_tokens.json: missing")
    raise SystemExit(0)

data = json.loads(path.read_text(encoding="utf-8"))

def fmt_ms(value):
    if not value:
        return "unknown"
    try:
        return datetime.fromtimestamp(int(value) / 1000, tz=timezone.utc).astimezone(
            ZoneInfo("Europe/Paris")
        ).strftime("%Y-%m-%d %H:%M:%S Europe/Paris")
    except Exception:
        return str(value)

def fmt_epoch(value):
    if not value:
        return "unknown"
    try:
        return datetime.fromtimestamp(int(value), tz=timezone.utc).astimezone(
            ZoneInfo("Europe/Paris")
        ).strftime("%Y-%m-%d %H:%M:%S Europe/Paris")
    except Exception:
        return str(value)

print(f"account={data.get('account') or 'unknown'}")
print(f"seller_id={data.get('seller_id') or 'unknown'}")
print(f"user_id={data.get('user_id') or 'unknown'}")
print(f"has_access_token={bool(data.get('access_token'))}")
print(f"has_refresh_token={bool(data.get('refresh_token'))}")
print(f"access_expire={fmt_ms(data.get('expire_time'))}")
print(f"refresh_valid_until={fmt_ms(data.get('refresh_token_valid_time'))}")
print(f"refresh_expires_in_seconds={data.get('refresh_expires_in')}")
print(f"updated_at={fmt_epoch(data.get('updated_at'))}")
PY

section "Action marker"
if [[ -f logs/ae_token_action_required.txt ]]; then
    cat logs/ae_token_action_required.txt
else
    echo "No action marker."
fi

section "Cron entries"
if crontab -l >/tmp/ae_cron_diag.$$ 2>/dev/null; then
    grep -E "refresh_token|scrapAllProducts|cleanup_logs" /tmp/ae_cron_diag.$$ || true
else
    echo "No crontab or crontab unavailable."
fi
rm -f /tmp/ae_cron_diag.$$

section "projects/seller_workspace/runtime/logs/refresh_token.log since $SINCE_DATE"
python3 - "$SINCE_DATE" "$TAIL_LINES" <<'PY'
from collections import deque
from pathlib import Path
import re
import sys

since = sys.argv[1]
tail_lines = int(sys.argv[2])
path = Path("projects/seller_workspace/runtime/logs/refresh_token.log")
if not path.exists():
    path = Path("refresh_token.log")
patterns = re.compile(
    r"(D.marrage|R.ponse API|chec|Tokens|Refresh token|Access token|"
    r"Reautorisation|IllegalRefreshToken|IllegalAccessToken|ReadTimeout|Erreur|error|expired)",
    re.IGNORECASE,
)

if not path.exists():
    print("projects/seller_workspace/runtime/logs/refresh_token.log: missing")
    raise SystemExit(0)

rows = deque(maxlen=tail_lines)
keep = False
for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
    match = re.match(r"\[(\d{4}-\d{2}-\d{2})", line)
    if match:
        keep = match.group(1) >= since
    if keep and patterns.search(line):
        rows.append(line)

if rows:
    print("\n".join(rows))
else:
    print("No relevant refresh log lines.")
PY

section "Activity logs since $SINCE_DATE"
mapfile -t ACTIVITY_FILES < <(
    find logs -maxdepth 1 -type f -name 'activity_*.txt' | sort | while read -r file; do
        base="$(basename "$file")"
        day="${base#activity_}"
        day="${day%.txt}"
        if [[ "$day" == "$SINCE_COMPACT" || "$day" > "$SINCE_COMPACT" ]]; then
            echo "$file"
        fi
    done
)

if [[ "${#ACTIVITY_FILES[@]}" -eq 0 ]]; then
    echo "No activity files since $SINCE_DATE."
else
    printf "%s\n" "${ACTIVITY_FILES[@]}"
    echo "--- relevant lines (tail $TAIL_LINES) ---"
    grep -hE "AliExpress|AE_|\\[AE\\]|IllegalAccessToken|IllegalRefreshToken|chickenkiller|scrape_aliexpress|Skipping AliExpress|Provider found: chickenkiller" "${ACTIVITY_FILES[@]}" \
        | tail -n "$TAIL_LINES" || true
fi

section "Database AliExpress products since $SINCE_DATE"
if ! command -v sqlite3 >/dev/null 2>&1; then
    echo "sqlite3 unavailable."
elif [[ ! -f projects/seller_workspace/data/database.db ]]; then
    echo "projects/seller_workspace/data/database.db missing."
else
sqlite3 -header -column projects/seller_workspace/data/database.db <<SQL
SELECT id, label FROM providers ORDER BY id;

SELECT COUNT(*) AS ae_products
FROM products
WHERE url LIKE '%chickenkiller.com%';

SELECT COUNT(*) AS ae_products_updated_since
FROM products
WHERE url LIKE '%chickenkiller.com%'
  AND updated >= strftime('%s', '$SINCE_DATE');

SELECT datetime(updated, 'unixepoch', 'localtime') AS updated_local,
       id,
       price,
       quantity,
       online,
       substr(title, 1, 60) AS title,
       url
FROM products
WHERE url LIKE '%chickenkiller.com%'
  AND updated >= strftime('%s', '$SINCE_DATE')
ORDER BY updated DESC
LIMIT 20;

SELECT datetime(updated, 'unixepoch', 'localtime') AS updated_local,
       id,
       price,
       quantity,
       online,
       substr(title, 1, 60) AS title,
       url
FROM products
WHERE url LIKE '%chickenkiller.com%'
  AND updated >= strftime('%s', '$SINCE_DATE')
  AND price = 0
  AND quantity = 0
  AND online = 0
ORDER BY updated DESC
LIMIT 20;

SELECT datetime(t.created, 'unixepoch', 'localtime') AS tracking_created_local,
       p.id AS product_id,
       t.available,
       p.price,
       p.quantity,
       p.online,
       p.url
FROM trackings t
JOIN products p ON p.id = t.productId
WHERE p.url LIKE '%chickenkiller.com%'
  AND t.created >= strftime('%s', '$SINCE_DATE')
ORDER BY t.created DESC
LIMIT 20;
SQL
fi

section "Useful next commands"
cat <<EOF
projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.aliexpress_token_cli --auth-url
projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.aliexpress_token_cli --code 'CODE_OU_URL_DE_REDIRECTION'
projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.refresh_aliexpress_token
projects/seller_workspace/scripts/diagnostics/diagnose_ae_token.sh $SINCE_DATE
EOF
