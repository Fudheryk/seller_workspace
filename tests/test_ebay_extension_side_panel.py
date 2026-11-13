from pathlib import Path


EXTENSION = Path("projects/seller_workspace/browser_extensions/ebay_listing_capture")


def test_side_panel_is_added_without_replacing_the_popup():
    manifest = (EXTENSION / "manifest.json").read_text(encoding="utf-8")
    background = (EXTENSION / "background.js").read_text(encoding="utf-8")

    assert '"default_popup": "popup.html"' in manifest
    assert '"default_path": "popup.html"' in manifest
    assert '"sidePanel"' in manifest
    assert '"contextMenus"' in manifest
    assert '"open-side-panel"' in manifest
    assert "openPanelOnActionClick" not in background
    assert "setPanelBehavior" not in background
    assert 'contexts: ["action"]' in background
    assert "chrome.sidePanel.open({ windowId })" in background
    assert "chrome.contextMenus.create" in background
    assert "chrome.commands.onCommand" in background
    assert '"version": "0.13.159"' in manifest
