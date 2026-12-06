from pathlib import Path

EXTENSION = Path("projects/seller_workspace/browser_extensions/ebay_listing_capture")


def test_extension_hides_shop_catalog_from_capture_and_keeps_manual_csv_import():
    html = (EXTENSION / "popup.html").read_text(encoding="utf-8")
    javascript = (EXTENSION / "popup.js").read_text(encoding="utf-8")

    assert 'id="shopOverview"' in html
    assert 'id="shopOverview" hidden' in html
    assert "Produits du shop" not in html
    assert "Import Seller Hub" in html
    assert 'id="shopProducts"' in html
    assert "/api/shops/overview" in javascript
    assert "shopOverview.hidden = !manualMode" in javascript
    assert "shopProductsOutput.replaceChildren()" in javascript
    assert "shopProductsOutput.append" not in javascript
    assert 'id="requestCsvExport"' not in html
    assert "/generateExportShop?token=" not in javascript
    assert "manual_csv" in javascript
    assert 'id="manualImportMarketplace"' in html
    assert 'id="manualListingFile"' in html
    assert "/api/shops/manual-listings/import" in javascript
    assert "discoveredListings" in javascript
    assert "FormData" in javascript
    assert 'shopDraftsOutput.textContent = ""' in javascript


def test_extension_can_explicitly_associate_the_open_supplier_page():
    html = (EXTENSION / "popup.html").read_text(encoding="utf-8")
    javascript = (EXTENSION / "popup.js").read_text(encoding="utf-8")
    manifest = (EXTENSION / "manifest.json").read_text(encoding="utf-8")

    assert 'id="sourceAssociation"' in html
    assert 'id="existingListing"' in html
    assert 'id="confirmAssociation"' in html
    assert "/api/shops/listings/source-association" in javascript
    assert 'method: "POST"' in javascript
    assert 'method: "PUT"' not in javascript or 'associationRequest("PUT"' in javascript
    assert "expectedSourceId" in javascript
    assert "Aucune écriture eBay effectuée" in javascript
    assert "Annonce eBay existante, mais fiche fournisseur absente du catalogue interne" in javascript
    assert '"version": "0.13.186"' in manifest
