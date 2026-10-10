import json
import subprocess
from pathlib import Path


EXTENSION = Path("projects/seller_workspace/browser_extensions/supplier_monitor")


def test_manifest_is_restricted_to_supported_suppliers_and_w3line():
    manifest = json.loads((EXTENSION / "manifest.json").read_text(encoding="utf-8"))

    assert manifest["manifest_version"] == 3
    assert manifest["version"] == "0.3.1"
    assert manifest["permissions"] == ["alarms", "storage", "tabs"]
    assert set(manifest["host_permissions"]) == {
        "https://w3line.pro/*",
        "https://w3line.pro:2590/*",
        "https://amazon.co.uk/*",
        "https://*.amazon.co.uk/*",
        "https://vevor.de/*",
        "https://*.vevor.de/*",
        "https://vevor.fr/*",
        "https://*.vevor.fr/*",
        "https://vevor.com/*",
        "https://*.vevor.com/*",
        "https://vevor.co.uk/*",
        "https://*.vevor.co.uk/*",
        "https://aosom.co.uk/*",
        "https://*.aosom.co.uk/*",
        "https://tbtrade.co.uk/*",
        "https://*.tbtrade.co.uk/*",
        "https://pop-eu-prod.s3.eu-central-1.amazonaws.com/*",
    }
    assert manifest["content_scripts"][0]["matches"] == [
        "https://amazon.co.uk/*", "https://*.amazon.co.uk/*"
    ]
    assert "vevor_parser.js" in manifest["content_scripts"][1]["js"]
    assert "https://*.vevor.com/*" in manifest["content_scripts"][1]["matches"]


def test_background_claims_supported_suppliers_and_keeps_a_bounded_durable_queue():
    javascript = (EXTENSION / "background.js").read_text(encoding="utf-8")

    assert 'const MAX_QUEUE = 5;' in javascript
    assert 'provider: "amazon"' not in javascript
    assert 'job.provider === "amazon"' in javascript
    assert 'amazonCountry: config.amazonCountry' in javascript
    assert 'SUPPORTED_AMAZON_COUNTRIES = Object.freeze(["GB"])' in javascript
    assert 'job.provider === "vevor"' in javascript
    assert "/api/supplier-monitor/jobs/claim" in javascript
    assert "/heartbeat" in javascript
    assert "/observations" in javascript
    assert "supplierMonitorState" in javascript
    assert "MIN_PRODUCT_INTERVAL_MS = 5000" in javascript
    assert "MAX_TAB_CLOSE_RETRIES = 3" in javascript
    assert "TAB_REOPEN_DELAY_MS = 5000" in javascript
    assert "/events" in javascript
    assert "pendingAuditEvents" in javascript
    assert '"retry_exhausted"' in javascript
    assert 'importScripts("feed_parser.js")' in javascript
    assert 'job.provider === "aosom"' in javascript
    assert 'job.provider === "tbtrade"' in javascript
    assert "discardExpiredLocalJobs" in javascript
    assert "Le lease avait expiré ; le job local obsolète a été retiré." in javascript
    get_state = javascript[javascript.index('message?.type === "MONITOR_GET_STATE"'):
                           javascript.index('message?.type === "MONITOR_SET_PAUSED"')]
    assert "saveState(current)" not in get_state
    heartbeat = javascript[javascript.index("async function heartbeatAll"):
                           javascript.index("async function releaseJob")]
    assert "let current = await state();" in heartbeat
    assert "const current = await state();" not in heartbeat
    assert "/api/supplier-monitor/queue" in javascript
    assert "shopToken" not in javascript


def test_amazon_parser_requires_uk_total_cost_and_handles_operator_states():
    javascript = (EXTENSION / "amazon_page.js").read_text(encoding="utf-8")

    assert "SW1A 1AA" not in javascript
    assert "GLUXZipUpdateInput" not in javascript
    assert "DELIVERY_CONTEXT_MISMATCH" in javascript
    assert "SHIPPING_PRICE_MISSING" in javascript
    assert "MEMBER_ONLY_PRICE" in javascript
    assert "CAPTCHA_REQUIRED" in javascript
    assert "item.value + shipping.value" in javascript
    assert 'deliveryCountry: "GB"' in javascript


def test_vevor_parser_supports_four_storefronts_and_conservative_states():
    parser = (EXTENSION / "vevor_parser.js").read_text(encoding="utf-8")
    page = (EXTENSION / "vevor_page.js").read_text(encoding="utf-8")

    for domain, country, currency in (
        ("vevor.de", "DE", "EUR"),
        ("vevor.fr", "FR", "EUR"),
        ("vevor.com", "US", "USD"),
        ("vevor.co.uk", "GB", "GBP"),
    ):
        assert f'"{domain}": {{ country: "{country}", currency: "{currency}" }}' in parser
    assert "MIXED_AVAILABILITY_SIGNALS" in parser
    assert "AVAILABILITY_NOT_CONFIRMED" in parser
    assert "ITEM_PRICE_MISSING" in parser
    assert 'shippingPrice: 0' in page
    assert 'quantity: 1' in page
    assert 'resultState: "CONFIRMED_UNAVAILABLE"' in page
    assert 'captureSource: "browser_same_origin_fetch"' in page
    assert 'credentials: "include"' in page
    assert "new DOMParser().parseFromString" in page


def test_vevor_parser_money_status_and_storefront_helpers_execute_in_node():
    script = f"""
      const assert = require('assert');
      const parser = require('./{EXTENSION.as_posix()}/vevor_parser.js');
      assert.equal(parser.parseMoney('1.234,99 €'), 1234.99);
      assert.equal(parser.parseMoney('$1,234.99'), 1234.99);
      assert.equal(parser.statusFrom('https://schema.org/InStock'), 'instock');
      assert.equal(parser.statusFrom('https://schema.org/OutOfStock'), 'outofstock');
      assert.deepEqual(parser.storefront('https://www.vevor.fr/p_1'),
        {{ host: 'vevor.fr', country: 'FR', currency: 'EUR' }});
      assert.equal(parser.storefront('https://vevor.example/p_1'), null);
    """
    result = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr


def test_official_feed_parser_extracts_aosom_and_tbtrade_in_node():
    script = f"""
      const assert = require('assert');
      const parser = require('./{EXTENSION.as_posix()}/feed_parser.js');
      const aosom = parser.aosom(
        'SKU\\tSin\\t2B Product Price\\tshiping_fee\\tStock\\tTitle\\nSKU-1\\tSKU-1\\t19.99 GBP\\t3.01\\tIn Stock\\tChair\\n',
        'https://www.aosom.co.uk/item/chair~SKU-1.html'
      );
      assert.equal(aosom.ok, true);
      assert.equal(aosom.available, true);
      assert.equal(aosom.price, 23);
      assert.equal(aosom.shippingPrice, 3.01);
      const tbtrade = parser.tbtrade(
        'link,price,stock_level,status,stock_availaiblity,title,sku\\n' +
        'https://tbtrade.co.uk/item.html,8.50 GBP,3,enabled,In Stock,Item,TB-1\\n',
        'https://tbtrade.co.uk/item.html'
      );
      assert.equal(tbtrade.ok, true);
      assert.equal(tbtrade.available, true);
      assert.equal(tbtrade.price, 8.5);
      const missing = parser.tbtrade('link,price\\nhttps://tbtrade.co.uk/other.html,1\\n',
        'https://tbtrade.co.uk/item.html');
      assert.equal(missing.ok, false);
    """
    result = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr


def test_vevor_parser_extracts_confirmed_json_ld_product_in_node():
    script = f"""
      const assert = require('assert');
      const parser = require('./{EXTENSION.as_posix()}/vevor_parser.js');
      function page(url, availability, price) {{
        const canonical = {{ href: url }};
        const script = {{ textContent: JSON.stringify({{
          '@type': 'Product', name: 'VEVOR Test',
          offers: {{ price, availability: `https://schema.org/${{availability}}` }}
        }}) }};
        return {{
          title: 'VEVOR Test',
          documentElement: {{ innerHTML: '' }},
          querySelector(selector) {{
            if (selector === "link[rel='canonical']") return canonical;
            return null;
          }},
          querySelectorAll(selector) {{
            if (selector === "script[type='application/ld+json']") return [script];
            return [];
          }},
        }};
      }}
      const available = parser.extract(
        page('https://www.vevor.de/example-p_123', 'InStock', '56.99'),
        'https://www.vevor.de/example-p_123'
      );
      assert.equal(available.ok, true);
      assert.equal(available.available, true);
      assert.equal(available.price, 56.99);
      assert.equal(available.site.country, 'DE');
      assert.equal(available.site.currency, 'EUR');
      const unavailable = parser.extract(
        page('https://www.vevor.com/example-p_456', 'OutOfStock', '99.00'),
        'https://www.vevor.com/example-p_456'
      );
      assert.equal(unavailable.ok, true);
      assert.equal(unavailable.available, false);
      assert.equal(unavailable.site.currency, 'USD');
    """
    result = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr


def test_extension_javascript_is_syntactically_valid():
    for filename in ("background.js", "amazon_page.js", "vevor_parser.js", "vevor_page.js", "popup.js"):
        result = subprocess.run(
            ["node", "--check", str(EXTENSION / filename)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr
