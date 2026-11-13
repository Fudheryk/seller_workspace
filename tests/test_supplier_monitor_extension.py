import json
import subprocess
from pathlib import Path


EXTENSION = Path("projects/seller_workspace/browser_extensions/supplier_monitor")


def test_manifest_is_restricted_to_supported_suppliers_and_w3line():
    manifest = json.loads((EXTENSION / "manifest.json").read_text(encoding="utf-8"))

    assert manifest["manifest_version"] == 3
    assert manifest["version"] == "0.4.17"
    assert manifest["permissions"] == ["alarms", "scripting", "storage", "tabs"]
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
    assert 'const CLAIM_REFILL_THRESHOLD = 1;' in javascript
    assert 'provider: "amazon"' not in javascript
    assert 'job.provider === "amazon"' in javascript
    assert 'amazonCountry: config.amazonCountry' in javascript
    assert "await refreshServerQueue(current, false);" in javascript
    assert 'SUPPORTED_AMAZON_COUNTRIES = Object.freeze(["GB"])' in javascript
    assert 'job.provider === "vevor"' in javascript
    assert "/api/supplier-monitor/jobs/claim" in javascript
    assert "/heartbeat" in javascript
    assert "/observations" in javascript
    assert "supplierMonitorState" in javascript
    assert "MIN_PRODUCT_INTERVAL_MS = 5000" in javascript
    assert "MAX_TAB_CLOSE_RETRIES = 3" in javascript
    assert "TAB_REOPEN_DELAY_MS = 5000" in javascript
    assert "PAGE_OPEN_TIMEOUT_MS = 60 * 1000" in javascript
    assert "PAGE_SCRAPE_TIMEOUT_MS = 120 * 1000" in javascript
    assert "/events" in javascript
    assert "pendingAuditEvents" in javascript
    assert '"retry_exhausted"' in javascript
    assert 'importScripts("feed_parser.js")' in javascript
    assert 'job.provider === "aosom"' in javascript
    assert 'job.provider === "tbtrade"' in javascript
    assert "discardExpiredLocalJobs" in javascript
    assert "LEASE_REFRESH_MARGIN_SECONDS = 8 * 60" in javascript
    assert "SERVER_QUEUE_REFRESH_INTERVAL_MS = 60000" in javascript
    assert "cachedServerQueue" in javascript
    assert "cachedCaptchaCircuits" in javascript
    claim = _javascript_function(javascript, "claim")
    assert "current.jobs.length > CLAIM_REFILL_THRESHOLD" in claim
    assert "MAX_QUEUE - current.jobs.length" in claim
    pump = javascript[javascript.index("async function pump"):
                      javascript.index("async function heartbeatAll")]
    assert "if (forceQueue) current = await refreshServerQueue(current, true);" in pump
    assert "function schedulePump" in javascript
    assert "if (Number(job.leaseExpiresAt || 0) > refreshBefore) continue;" in javascript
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
    refresh_queue = _javascript_function(javascript, "refreshServerQueue")
    assert "current.serverQueue = cachedServerQueue" in refresh_queue
    assert "current.captchaCircuits = cachedCaptchaCircuits" in refresh_queue
    assert "Promise.all" in refresh_queue


def test_stalled_supplier_tab_is_bounded_and_uses_existing_retry_path():
    javascript = (EXTENSION / "background.js").read_text(encoding="utf-8")
    helpers = "\n".join(
        _javascript_function(javascript, name)
        for name in ("timedStageFailure",)
    )
    script = """
      const assert = require('assert');
      const PAGE_OPEN_TIMEOUT_MS = 60 * 1000;
      const PAGE_SCRAPE_TIMEOUT_MS = 120 * 1000;
      %s
      assert.equal(timedStageFailure({localStatus: 'opening', stageStartedAt: 1}, 60000), null);
      assert.equal(
        timedStageFailure({localStatus: 'opening', stageStartedAt: 1}, 60001).errorCode,
        'PAGE_OPEN_TIMEOUT'
      );
      assert.equal(timedStageFailure({localStatus: 'scraping', stageStartedAt: 1}, 120000), null);
      assert.equal(
        timedStageFailure({localStatus: 'scraping', stageStartedAt: 1}, 120001).errorCode,
        'PAGE_SCRAPE_TIMEOUT'
      );
      assert.equal(timedStageFailure({localStatus: 'queued', stageStartedAt: 1}, 999999), null);
    """ % helpers
    result = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr

    recovery = _javascript_function(javascript, "recoverStalledJob")
    assert "chrome.tabs.get" in recovery
    assert "chrome.tabs.remove" in recovery
    assert "handleTabFailure" in recovery
    assert 'errorCode: "SUPPLIER_TAB_MISSING"' in recovery
    pump = javascript[javascript.index("async function pump"):
                      javascript.index("async function heartbeatAll")]
    assert "recoverStalledJob(current)" in pump
    active = _javascript_function(javascript, "activeJob")
    assert '"settling_payload"' in active
    assert '"applying_destination"' in active
    timed_stage = _javascript_function(javascript, "startTimedStage")
    assert "setTimeout(() => pump(), timeoutMs)" in timed_stage
    assert "Manifest V3 service worker" in timed_stage


def test_captcha_is_detached_without_pausing_or_heartbeating_the_worker():
    javascript = (EXTENSION / "background.js").read_text(encoding="utf-8")
    popup = (EXTENSION / "popup.js").read_text(encoding="utf-8")
    html = (EXTENSION / "popup.html").read_text(encoding="utf-8")

    assert "captchaChallenges" in javascript
    assert 'localStatus: "captcha_detached"' in javascript
    assert "current.jobs = current.jobs.filter" in javascript
    assert "setTimeout(() => pump(), MIN_PRODUCT_INTERVAL_MS)" in javascript
    assert 'message?.type === "MONITOR_DISMISS_CAPTCHA"' in javascript
    assert "normalizedSupplierHost" in javascript
    submit_job = _javascript_function(javascript, "submitJob")
    captcha_branch = submit_job.split('stateName === "CAPTCHA_REQUIRED"', 1)[1]
    assert "current.paused = true" not in captcha_branch
    assert "current.captchaChallenges.push(challenge)" in captcha_branch
    assert 'blocked.localStatus = "circuit_blocked"' in captcha_branch
    assert "releaseCircuitBlockedJobs(current)" in captcha_branch
    active_job = _javascript_function(javascript, "activeJob")
    assert '"captcha"' not in active_job
    heartbeat = _javascript_function(javascript, "refreshLeases")
    assert "current.captchaChallenges" not in heartbeat

    assert 'id="challengeSection"' in html
    assert 'id="challenges"' in html
    assert "Ils ne bloquent plus la queue" in html
    assert 'type: "MONITOR_DISMISS_CAPTCHA"' in popup
    assert "Fermer le challenge" in popup
    assert "Reprendre ce domaine" in popup


def test_captcha_confirmation_and_domain_circuit_are_bounded():
    javascript = (EXTENSION / "background.js").read_text(encoding="utf-8")

    accept = _javascript_function(javascript, "acceptObservation")
    assert "CAPTCHA_CONFIRMATION_RELOAD_DELAY_MS = 2000" in javascript
    assert 'observation?.resultState === "CAPTCHA_REQUIRED" && !job.captchaFirstDetectedAt' in accept
    assert "setTimeout(() => pump(), CAPTCHA_CONFIRMATION_RELOAD_DELAY_MS)" in accept
    assert "chrome.tabs.reload(Number(retrying.tabId))" in _javascript_function(javascript, "openNext")
    assert "captchaConfirmations: 2" in accept
    assert "MAX_TAB_CLOSE_RETRIES" not in accept
    assert 'type: "MONITOR_RESUME_CAPTCHA_DOMAIN"' in (EXTENSION / "popup.js").read_text(encoding="utf-8")
    assert "/api/supplier-monitor/captcha-circuits/resume" in javascript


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
    assert "CAPTCHA_REQUIRED" in parser
    assert "captcha.awswaf.com" in parser
    assert 'resultState: challenge ? "CAPTCHA_REQUIRED" : "UNCONFIRMED"' in page
    assert "AVAILABILITY_NOT_CONFIRMED" in parser
    assert "ITEM_PRICE_MISSING" in parser
    assert 'shippingPrice: 0' in page
    assert 'quantity: 1' in page
    assert 'resultState: "CONFIRMED_UNAVAILABLE"' in page
    assert 'captureSource: "browser_same_origin_fetch"' in page
    assert 'credentials: "include"' in page
    assert "new DOMParser().parseFromString" in page
    assert "waitForReload" in page
    assert "settleBeforePayload" in page
    assert "SUPPLIER_PAYLOAD_READY" in page
    assert "message port closed" in page
    assert "DOM_SETTLE_MS" not in page
    assert "waitForUsableShipButton" in page
    assert "waitForDestinationContent" in page
    assert "retryWhenReady" in page
    assert "DELIVERY_DESTINATION_UNCONFIRMED" in page
    assert "SUPPLIER_RESTORE_STOREFRONT" in page
    background = (EXTENSION / "background.js").read_text(encoding="utf-8")
    manifest = (EXTENSION / "manifest.json").read_text(encoding="utf-8")
    assert "settleBeforePayload" in background
    assert "SUPPLIER_PAYLOAD_READY" in background
    assert "preferVisibleStock" in page
    assert "product_dom" in page
    assert "SUPPLIER_RESTORE_STOREFRONT" in background
    assert "preferVisibleStock" in background
    assert "applyVevorShipTo" in background
    manual = background.split("const VEVOR_TEST_URL", 1)[1]
    assert "vevorTestPayload" in manual
    assert "W3LineVevorParser" in manual
    assert "finally" in manual
    assert "await api(" not in manual
    assert "nicht auf lager" in manual
    assert "initialShipTo" in manual
    assert "product_dom" in manual
    restore_finally = manual.split("} finally {", 1)[1].split("vevorManualTestRunning = false", 1)[0]
    assert "testError" not in restore_finally
    page_finally = page.split("} finally {", 1)[1].split("run().catch", 1)[0]
    assert "throw " not in page_finally
    assert "SUPPLIER_PAGE_ERROR" not in page_finally
    assert "globalThis.testVevorShipping" in background
    assert "SHIP_TO_FAILED" in background
    assert "VEVOR_SETTLE_MS" not in background
    assert "pause(700)" not in background
    assert "pause(5000)" not in background
    assert '"scripting"' in manifest


def test_vevor_parser_money_status_and_storefront_helpers_execute_in_node():
    script = f"""
      const assert = require('assert');
      const parser = require('./{EXTENSION.as_posix()}/vevor_parser.js');
      assert.equal(parser.parseMoney('1.234,99 €'), 1234.99);
      assert.equal(parser.parseMoney('$1,234.99'), 1234.99);
      assert.equal(parser.parseMoney('119,90 €'), 119.9);
      assert.equal(parser.parseMoney('119.90 €'), 119.9);
      assert.equal(parser.parseMoney('1.199,90 €'), 1199.9);
      assert.equal(parser.parseMoney('119,90\\u00a0€'), 119.9);
      assert.equal(parser.parseMoney('11990'), 11990);
      assert.equal(parser.statusFrom('https://schema.org/InStock'), 'instock');
      assert.equal(parser.statusFrom('https://schema.org/OutOfStock'), 'outofstock');
      assert.deepEqual(parser.storefront('https://www.vevor.fr/p_1'),
        {{ host: 'vevor.fr', country: 'FR', currency: 'EUR' }});
      assert.equal(parser.storefront('https://vevor.example/p_1'), null);
      const challenge = {{
        title: 'Human Verification',
        documentElement: {{ outerHTML: '<div id="captcha-container"></div><script src="https://x.captcha.awswaf.com/captcha.js"></script>' }},
        querySelector: (selector) => selector === '#captcha-container' ? {{}} : null,
      }};
      assert.equal(parser.captchaChallenge(challenge), true);
    """
    result = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr


def test_vevor_visible_price_keeps_european_decimals_across_elements():
    script = """
      const assert = require('assert');
      const parser = require('./__PARSER__/vevor_parser.js');
      const PAGE = 'https://www.vevor.de/pompe-p_010514984858';

      function element(tag, attrs, children) {
        const node = { tag, attrs: attrs || {}, children, parentElement: null };
        for (const child of children) {
          if (child && typeof child === 'object') child.parentElement = node;
        }
        node.textContent = children.map((child) => typeof child === 'string' ? child : child.textContent).join('');
        node.getAttribute = (name) => node.attrs[name] == null ? null : String(node.attrs[name]);
        node.getBoundingClientRect = () => ({ width: 12, height: 12, top: 0, left: 0, right: 12, bottom: 12 });
        node.classList = { contains: (name) => String(node.attrs.class || '').split(/\\s+/).includes(name) };
        node.querySelectorAll = (selector) => query(node, selector);
        node.querySelector = (selector) => query(node, selector)[0] || null;
        return node;
      }

      function matches(node, part) {
        if (!node || !node.tag || part === '*') return Boolean(node && node.tag);
        let rest = part;
        const tag = rest.match(/^[a-zA-Z0-9]+/);
        if (tag) {
          if (node.tag !== tag[0].toLowerCase()) return false;
          rest = rest.slice(tag[0].length);
        }
        const classes = [...rest.matchAll(/\\.([^\\[.#]+)/g)].map((item) => item[1]);
        const className = node.attrs.class || '';
        if (classes.some((name) => !className.split(/\\s+/).includes(name))) return false;
        const id = rest.match(/#([^\\[.#]+)/);
        if (id && node.attrs.id !== id[1]) return false;
        for (const attr of rest.matchAll(/\\[([^\\]=*]+)(?:(\\*)?=(?:'([^']*)'|"([^"]*)"))?\\]/g)) {
          const value = node.attrs[attr[1]];
          if (value == null) return false;
          const expected = attr[3] != null ? attr[3] : attr[4];
          if (expected == null) continue;
          if (attr[2] === '*' && !String(value).includes(expected)) return false;
          if (attr[2] !== '*' && String(value) !== expected) return false;
        }
        return true;
      }

      function descendants(node) {
        const found = [];
        for (const child of node.children || []) {
          if (!child || !child.tag) continue;
          found.push(child, ...descendants(child));
        }
        return found;
      }

      function query(node, selector) {
        const found = [];
        for (const alternative of selector.split(',')) {
          const steps = alternative.trim().split(/\\s+/);
          let pool = descendants(node);
          for (const step of steps) pool = pool.filter((item) => matches(item, step));
          found.push(...pool);
        }
        return found;
      }

      function parseHtml(html) {
        const root = element('document', {}, []);
        const stack = [root];
        const pattern = /<\\/([a-zA-Z0-9]+)>|<([a-zA-Z0-9]+)([^>]*)\\/?>|([^<]+)/g;
        for (const token of html.matchAll(pattern)) {
          if (token[1]) {
            while (stack.length > 1 && stack.at(-1).tag !== token[1].toLowerCase()) stack.pop();
            if (stack.length > 1) stack.pop();
            continue;
          }
          if (token[2]) {
            const attrs = {};
            for (const attr of token[3].matchAll(/([:@a-zA-Z0-9_-]+)(?:='([^']*)'|="([^"]*)")?/g)) {
              attrs[attr[1]] = attr[2] ?? attr[3] ?? '';
            }
            const child = element(token[2].toLowerCase(), attrs, []);
            stack.at(-1).children.push(child);
            child.parentElement = stack.at(-1);
            const voidTags = new Set(['link', 'meta', 'img', 'br', 'input']);
            if (!token[0].endsWith('/>') && !voidTags.has(child.tag)) stack.push(child);
            continue;
          }
          const text = token[4].replace(/&#x([0-9a-f]+);/gi, (_, hex) => String.fromCodePoint(parseInt(hex, 16)))
            .replace(/&#(\\d+);/g, (_, digits) => String.fromCodePoint(Number(digits)))
            .replace(/&nbsp;/g, '\\u00a0');
          if (text) stack.at(-1).children.push(text);
        }
        const refresh = (node) => {
          if (!node || !node.tag) return node || '';
          node.textContent = node.children.map(refresh).join('');
          return node.textContent;
        };
        refresh(root);
        const view = { getComputedStyle: () => ({ display: 'block', visibility: 'visible', opacity: '1' }) };
        const attach = (node) => {
          if (!node || !node.tag) return;
          node.ownerDocument = root;
          (node.children || []).forEach(attach);
        };
        root.defaultView = view;
        attach(root);
        root.documentElement = root;
        root.innerHTML = html;
        root.title = '';
        return root;
      }

      function extractOf(fragment, head) {
        const document = parseHtml(
          "<html><head><link rel='canonical' href='" + PAGE + "'>" + (head || "") +
          "</head><body><main>" + fragment + "<div class='detailStatus'>Auf Lager</div></main></body></html>"
        );
        const result = parser.extract(document, PAGE);
        assert.equal(result.ok, true, JSON.stringify(result));
        assert.equal(result.site.currency, 'EUR');
        return result;
      }

      function priceOf(fragment) {
        return extractOf(fragment).price;
      }

      assert.equal(priceOf("<div class='compItem_shopPrice'>119,90 €</div>"), 119.9);
      assert.equal(priceOf("<div class='compItem_shopPrice'>119.90 €</div>"), 119.9);
      assert.equal(priceOf("<div class='compItem_shopPrice'>1.199,90 €</div>"), 1199.9);
      assert.equal(priceOf("<div class='compItem_shopPrice'>119,9&#x30; €</div>"), 119.9);
      assert.equal(priceOf(
        "<div class='compItem_shopPrice'><span>119,9</span><span>&#x30;</span><span> €</span></div>"
      ), 119.9);
      assert.equal(priceOf(
        "<section class='DM_goodPrice' content='11990' data-shop-price='11990'>" +
        "<div><span data-int='0'>119</span> <span data-decimal='0'>90</span> <i>&nbsp;</i><i>€</i></div></section>"
      ), 119.9);

      assert.equal(priceOf("<section class='DM_goodPrice'>119,90 €</section>"), 119.9);
      assert.equal(parser.parseMoney('11990'), 11990);
      const ambiguous = parser.extract(parseHtml(
        "<html><head><link rel='canonical' href='" + PAGE + "'></head><body><main>" +
        "<section class='DM_goodPrice' content='11990' data-shop-price='11990'>11990</section>" +
        "<div class='detailStatus'>Auf Lager</div></main></body></html>"
      ), PAGE);
      assert.equal(ambiguous.ok, false, JSON.stringify(ambiguous));
      assert.equal(ambiguous.reason, "ITEM_PRICE_MISSING");
      assert.notEqual(ambiguous.price, 11990);

      const unavailable = parser.extract(parseHtml(
        "<html><head><link rel='canonical' href='" + PAGE + "'></head><body><main>" +
        "<section class='DM_goodPrice'>119,90 €</section>" +
        "<div class='detailStatus'>Nicht auf Lager</div></main></body></html>"
      ), PAGE);
      assert.equal(unavailable.ok, true, JSON.stringify(unavailable));
      assert.equal(unavailable.available, false);
      assert.equal(unavailable.evidence.availabilitySource, 'product_dom');
      assert.match(unavailable.evidence.availabilityText, /Nicht auf Lager/);
    """.replace("__PARSER__", EXTENSION.as_posix())
    result = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr


def _javascript_function(source, name):
    markers = (f"async function {name}(", f"function {name}(")
    start = next(index for index in (source.find(marker) for marker in markers) if index != -1)
    depth = 0
    started = False
    for index, char in enumerate(source[start:], start):
        if char == "{":
            depth += 1
            started = True
        elif char == "}":
            depth -= 1
            if started and depth == 0:
                return source[start:index + 1]
    raise AssertionError(name)


def test_vevor_restoration_uses_the_observed_destination_not_the_storefront():
    background = (EXTENSION / "background.js").read_text(encoding="utf-8")
    helpers = "\n".join(
        _javascript_function(background, name)
        for name in ("vevorStorefrontCountry", "vevorRestorationCountry", "vevorObservedShipTo")
    )
    script = """
      const assert = require('assert');
      %s
      assert.equal(vevorStorefrontCountry('https://www.vevor.de/p_1'), 'DE');
      assert.equal(vevorStorefrontCountry('https://www.vevor.fr/p_1'), 'FR');
      assert.equal(vevorStorefrontCountry('https://www.vevor.com/p_1'), 'US');
      assert.equal(vevorStorefrontCountry('https://www.vevor.co.uk/p_1'), 'GB');
      assert.equal(vevorRestorationCountry('fr'), 'FR');
      assert.equal(vevorRestorationCountry(''), null);
      assert.equal(vevorRestorationCountry(null), null);
      const frenchStoreObservedGerman = vevorObservedShipTo({
        countryCode: 'DE', postalCode: '10115', provinceCode: 'BE', cityName: 'Berlin'
      });
      assert.equal(vevorStorefrontCountry('https://www.vevor.fr/pompe'), 'FR');
      assert.deepEqual(frenchStoreObservedGerman, {
        countryCode: 'DE', postalCode: '10115', provinceCode: 'BE', cityName: 'Berlin'
      });
      assert.notEqual(frenchStoreObservedGerman.countryCode, 'FR');
      assert.deepEqual(vevorObservedShipTo({ countryCode: 'CH', postalCode: '  ', cityName: '' }), {
        countryCode: 'CH'
      });
      assert.equal(vevorObservedShipTo({ postalCode: '75001' }), null);
    """ % helpers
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


def test_vevor_country_selector_recovers_without_a_fixed_delay():
    background = (EXTENSION / "background.js").read_text(encoding="utf-8")
    helpers = "\n".join(
        _javascript_function(background, name)
        for name in (
            "diagnoseVevorCountry",
            "pollUntilReady",
            "ensureShippingRecovery",
            "decideShippingRecovery",
            "destinationAllowsExtraction",
            "vevorReloadAfterSubmit",
            "separateRestoreFailure",
            "vevorStorefrontCountry",
            "vevorRestorationCountry",
            "vevorObservedShipTo",
        )
    )
    script = r"""
      const assert = require('assert');
      %s
      (async () => {

      function clock() {
        let time = 0;
        const pauses = [];
        return {
          pauses,
          now: () => time,
          pause: async (ms) => {
            pauses.push(ms);
            time += ms;
          },
        };
      }

      const readyNow = diagnoseVevorCountry({
        formVisible: true, loading: false, optionValues: ['DE', 'CH', 'FR'], expectedCountryCode: 'CH',
      });
      assert.equal(readyNow.ready, true);
      assert.equal(readyNow.optionCount, 3);
      const immediate = clock();
      const immediateResult = await pollUntilReady({
        read: () => readyNow,
        now: immediate.now,
        pause: immediate.pause,
        timeoutMs: 5000,
      });
      assert.equal(immediateResult.ready, true);
      assert.equal(immediateResult.waitedMs, 0);
      assert.deepEqual(immediate.pauses, []);

      const delayed = clock();
      const delayedResult = await pollUntilReady({
        read: () => diagnoseVevorCountry({
          formVisible: true,
          loading: delayed.now() < 2000,
          optionValues: delayed.now() < 2000 ? [] : ['CH', 'DE'],
          expectedCountryCode: 'CH',
        }),
        now: delayed.now,
        pause: delayed.pause,
        timeoutMs: 5000,
      });
      assert.equal(delayedResult.ready, true);
      assert.equal(delayedResult.waitedMs, 2000);
      assert.ok(delayedResult.waitedMs < 5000);
      assert.ok(!delayed.pauses.includes(5000));

      const spinning = clock();
      const spinningResult = await pollUntilReady({
        read: () => diagnoseVevorCountry({
          formVisible: true, loading: true, optionValues: [], expectedCountryCode: 'CH',
        }),
        now: spinning.now,
        pause: spinning.pause,
        timeoutMs: 5000,
      });
      assert.equal(spinningResult.ready, false);
      assert.equal(spinningResult.code, 'COUNTRY_LOADING_TIMEOUT');
      assert.equal(spinningResult.message, 'Le sélecteur du pays reste en chargement.');
      assert.ok(spinningResult.waitedMs >= 5000);
      const spinBucket = { reloadCount: 0, maxReloads: 2, lastFailure: null };
      assert.equal(decideShippingRecovery(spinBucket, spinningResult.code).action, 'reload');
      assert.equal(spinBucket.reloadCount, 1);

      const empty = diagnoseVevorCountry({
        formVisible: true, loading: false, optionValues: [], expectedCountryCode: 'CH',
      });
      assert.equal(empty.ready, false);
      assert.equal(empty.code, 'COUNTRY_OPTIONS_EMPTY');
      assert.equal(empty.message, 'Le formulaire est visible mais aucune option de pays n\'est disponible.');
      const emptyBucket = { reloadCount: 0, maxReloads: 2, lastFailure: null };
      assert.equal(decideShippingRecovery(emptyBucket, empty.code).action, 'reload');

      const job = {};
      const applyBucket = ensureShippingRecovery(job, 'apply');
      const firstReload = decideShippingRecovery(applyBucket, 'COUNTRY_LOADING_TIMEOUT');
      assert.equal(firstReload.action, 'reload');
      assert.equal(firstReload.attempt, 1);
      const recovered = diagnoseVevorCountry({
        formVisible: true, loading: false, optionValues: ['DE', 'CH'], expectedCountryCode: 'CH',
      });
      assert.equal(recovered.ready, true);
      assert.equal(applyBucket.reloadCount, 1);

      const exhausted = { reloadCount: 0, maxReloads: 2, lastFailure: null };
      assert.equal(decideShippingRecovery(exhausted, 'COUNTRY_LOADING_TIMEOUT').action, 'reload');
      assert.equal(decideShippingRecovery(exhausted, 'COUNTRY_OPTIONS_EMPTY').action, 'reload');
      const failed = decideShippingRecovery(exhausted, 'COUNTRY_LOADING_TIMEOUT');
      assert.deepEqual(failed, {
        action: 'fail', status: 'UNCONFIRMED', reason: 'COUNTRY_LOADING_TIMEOUT',
      });
      assert.equal(exhausted.reloadCount, 2);

      decideShippingRecovery(ensureShippingRecovery(job, 'apply'), 'COUNTRY_OPTIONS_EMPTY');
      const restoredJob = JSON.parse(JSON.stringify(job));
      assert.equal(ensureShippingRecovery(restoredJob, 'apply').reloadCount, 2);
      const restoreBucket = ensureShippingRecovery(restoredJob, 'restore');
      assert.equal(restoreBucket.reloadCount, 0);
      assert.equal(decideShippingRecovery(restoreBucket, 'COUNTRY_NOT_READY').action, 'reload');
      assert.equal(restoredJob.shippingRecovery.apply.reloadCount, 2);
      assert.equal(restoredJob.shippingRecovery.restore.reloadCount, 1);

      const provinceClock = clock();
      let province = '';
      const provinceResult = await pollUntilReady({
        read: () => ({ ready: province === 'GL', value: province }),
        now: provinceClock.now,
        pause: async (ms) => {
          await provinceClock.pause(ms);
          if (provinceClock.now() >= 1000) province = 'GL';
        },
        timeoutMs: 8000,
      });
      assert.equal(provinceResult.ready, true);
      assert.equal(provinceResult.value, 'GL');
      assert.equal(provinceResult.waitedMs, 1000);

      const cityClock = clock();
      let city = '';
      const cityResult = await pollUntilReady({
        read: () => ({ ready: city === 'Leuggelbach', value: city }),
        now: cityClock.now,
        pause: async (ms) => {
          await cityClock.pause(ms);
          if (cityClock.now() >= 1500) city = 'Leuggelbach';
        },
        timeoutMs: 8000,
      });
      assert.equal(cityResult.ready, true);
      assert.equal(cityResult.waitedMs, 1500);

      assert.equal(destinationAllowsExtraction(false, 'CH', 'CH'), false);
      assert.equal(destinationAllowsExtraction(true, 'DE', 'CH'), false);
      assert.equal(destinationAllowsExtraction(true, null, 'CH'), false);
      assert.equal(destinationAllowsExtraction(true, 'CH', 'CH'), true);
      assert.equal(vevorReloadAfterSubmit(true, false), 'wait');
      assert.equal(vevorReloadAfterSubmit(false, false), 'unconfirmed');
      assert.equal(vevorReloadAfterSubmit(false, true), 'reload');

      const observation = { resultState: 'CONFIRMED_UNAVAILABLE', price: 119.9, error: null };
      const separated = separateRestoreFailure(observation, 'Le sélecteur du pays n\'est pas opérationnel.');
      assert.equal(separated.observation.resultState, 'CONFIRMED_UNAVAILABLE');
      assert.equal(separated.observation.price, 119.9);
      assert.equal(separated.error, null);
      assert.equal(separated.restoration.confirmed, false);
      assert.equal(separated.restoration.error, 'Le sélecteur du pays n\'est pas opérationnel.');

      assert.equal(vevorStorefrontCountry('https://www.vevor.fr/pompe'), 'FR');
      const observedGerman = vevorObservedShipTo({
        countryCode: 'DE', postalCode: '10115', provinceCode: 'BE', cityName: 'Berlin',
      });
      assert.equal(observedGerman.countryCode, 'DE');
      assert.notEqual(observedGerman.countryCode, 'FR');
      assert.equal(diagnoseVevorCountry({
        formVisible: true, loading: false, optionValues: [], expectedCountryCode: 'CH', countryCode: 'CH',
      }).ready, false);
      })().catch((error) => {
        console.error(error);
        process.exit(1);
      });
    """ % helpers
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
