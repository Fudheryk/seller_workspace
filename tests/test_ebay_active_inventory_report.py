import io
import sqlite3
import zipfile

from projects.seller_workspace.services.ebay.active_inventory_report import (
    parse_active_inventory_report,
    persist_active_inventory_baseline,
)
from projects.seller_workspace.services.ebay.discovered_listings import (
    DiscoveredListingObservation,
    upsert_discovered_listing,
)


XML = b"""<?xml version='1.0' encoding='utf-8'?>
<BulkDataExchangeResponses xmlns='urn:ebay:apis:eBLBaseComponents'>
  <ActiveInventoryReport>
    <SKUDetails><SKU>ABC</SKU><Price currencyID='EUR'>265.0</Price>
      <Quantity>0</Quantity><ItemID>111</ItemID></SKUDetails>
  </ActiveInventoryReport>
</BulkDataExchangeResponses>"""


def test_parse_zipped_active_inventory_report():
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("report.xml", XML)

    assert parse_active_inventory_report(output.getvalue())[0].price == "265.00"


def test_persist_report_marks_supported_api_listing_as_baseline(tmp_path):
    database = tmp_path / "report.db"
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE shops (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO shops VALUES (1)")
    upsert_discovered_listing(
        DiscoveredListingObservation(1, "EBAY_DE", "111", "api"),
        database=database,
    )
    upsert_discovered_listing(
        DiscoveredListingObservation(1, "EBAY_UNKNOWN", "999", "api"),
        database=database,
    )
    rows = parse_active_inventory_report(XML)
    unknown = rows[0].__class__("999", "", 1, "10.00", "AUD")

    result = persist_active_inventory_baseline(
        1, "task-1", rows + [unknown], observed_at=1234, database=database
    )

    assert result.imported == 1
    assert result.unsupported == 1
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT seenViaCsv, lastSeenCsvAt FROM ebayDiscoveredListings "
            "WHERE shopId=1 AND ebayId='111'"
        ).fetchone() == (1, 1234)
