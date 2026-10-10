#!/usr/bin/env python3
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
os.chdir(PROJECT_ROOT)

"""
Vérifie la conformité d'un export prod Amazon (TSV avec en-tête).

Usage:
  python check_prod_amazon_expectations.py .tmp_prod.txt [.tmp_validation.txt]
"""


import csv
import re
import sys
from pathlib import Path


def normalize_url(url: str) -> str:
    """
    Normalise les variantes d'URL Amazon observées:
    - amazon.co.ukdp/ASIN -> amazon.co.uk/dp/ASIN
    - conserve le format canonique https://www.amazon.<tld>/dp/<ASIN>
    """
    raw = (url or "").strip()
    if not raw:
        return ""
    raw = raw.replace("amazon.co.ukdp/", "amazon.co.uk/dp/")
    m = re.search(r"https?://(?:www\.)?amazon\.([a-z.]+)/dp/([A-Za-z0-9]+)", raw, flags=re.IGNORECASE)
    if m:
        suffix = m.group(1).lower()
        asin = m.group(2).upper()
        return f"https://www.amazon.{suffix}/dp/{asin}"
    return raw


def asin_from_url(url: str) -> str:
    m = re.search(r"/dp/([A-Z0-9]+)$", url)
    return m.group(1) if m else ""


def load_expectations(path: Path) -> dict[str, tuple[float, str]]:
    """
    Charge les attentes depuis un TSV avec colonnes:
    liens | prix | disponibilité
    """
    expected: dict[str, tuple[float, str]] = {}
    rows = csv.DictReader(path.open(encoding="utf-8", errors="ignore"), delimiter="\t")
    for row in rows:
        url = normalize_url(row.get("liens") or "")
        dispo = (row.get("disponibilité") or "").strip().lower()
        if not url:
            continue
        price_txt = (row.get("prix") or "").strip().replace(",", ".")
        price = float(price_txt) if price_txt else 0.0
        expected[url] = (price, dispo)
    return expected


def parse_price(value: str) -> float:
    raw = (value or "").strip().replace(",", ".")
    return float(raw) if raw else 0.0


def main() -> int:
    if len(sys.argv) < 2:
        print("Usage: python check_prod_amazon_expectations.py <fichier_prod_tsv> [fichier_validation_tsv]")
        return 2

    prod_path = Path(sys.argv[1])
    validation_path = Path(sys.argv[2]) if len(sys.argv) >= 3 else Path(".tmp_validation.txt")

    if not prod_path.exists():
        print(f"ERROR: fichier prod introuvable: {prod_path}")
        return 2
    if not validation_path.exists():
        print(f"ERROR: fichier validation introuvable: {validation_path}")
        return 2

    expected = load_expectations(validation_path)
    if not expected:
        print(f"ERROR: aucune expectation lue dans {validation_path}")
        return 2

    rows = list(csv.DictReader(prod_path.open(encoding="utf-8", errors="ignore"), delimiter="\t"))
    by_url = {}
    for row in rows:
        url = normalize_url(row.get("Lien") or "")
        if url:
            by_url[url] = row

    invalid_expected_asins = [u for u in expected if len(asin_from_url(u)) != 10]
    valid_expected = {u: v for u, v in expected.items() if len(asin_from_url(u)) == 10}

    missing = [u for u in valid_expected if u not in by_url]
    mismatches = []
    ok_count = 0

    for url, (exp_price, exp_dispo) in valid_expected.items():
        row = by_url.get(url)
        if row is None:
            continue
        got_price = parse_price(row.get("Prix Achat", "0"))
        got_dispo = (row.get("Dispo") or "").strip().lower()
        price_ok = abs(got_price - exp_price) < 0.01
        dispo_ok = got_dispo == exp_dispo
        if price_ok and dispo_ok:
            ok_count += 1
        else:
            mismatches.append(
                {
                    "url": url,
                    "expected_price": exp_price,
                    "got_price": got_price,
                    "expected_dispo": exp_dispo,
                    "got_dispo": got_dispo,
                    "title": (row.get("Titre") or "").strip(),
                    "online": (row.get("En ligne") or "").strip(),
                    "updated": (row.get("Mise à jour") or "").strip(),
                }
            )

    total = len(valid_expected)
    checked = total - len(missing)
    print(f"TOTAL attendu   : {total}")
    print(f"Lignes trouvées : {checked}")
    print(f"Conformes       : {ok_count}")
    print(f"Ecarts          : {len(mismatches)}")
    print(f"Manquantes      : {len(missing)}")

    if invalid_expected_asins:
        print(f"ASIN invalides  : {len(invalid_expected_asins)} (longueur != 10)")
        for u in invalid_expected_asins:
            print(f"- {u}")
    if missing:
        print("\nURLs manquantes:")
        for u in missing:
            print(f"- {u}")

    if mismatches:
        print("\nEcarts détaillés:")
        for mm in mismatches:
            print(
                f"- {mm['url']} | prix attendu={mm['expected_price']:.2f}, obtenu={mm['got_price']:.2f} "
                f"| dispo attendue={mm['expected_dispo']}, obtenue={mm['got_dispo']} "
                f"| en_ligne={mm['online']} | maj={mm['updated']}"
            )

    return 0 if (not missing and not mismatches) else 1


if __name__ == "__main__":
    raise SystemExit(main())
