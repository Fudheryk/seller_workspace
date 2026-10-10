import json
import re

from projects.seller_workspace.providers.amazon.marketplace import _expected_currency


def _parse_price(value) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None

    text = re.sub(r"[^\d,.\s]", "", text).strip().replace(" ", "")
    if not text:
        return None

    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        text = text.replace(",", ".")

    try:
        return float(text)
    except ValueError:
        return None


def _matches_expected_currency(text: str, url: str) -> bool:
    _, tokens, _ = _expected_currency(url)
    if not tokens:
        return True
    low = (text or "").lower()
    return any(token.lower() in low for token in tokens)


def _extract_title_html(soup) -> str:
    title_tag = soup.select_one("#productTitle")
    if title_tag:
        title = title_tag.get_text(" ", strip=True)
        if title:
            return title

    if soup.title:
        title = soup.title.get_text(" ", strip=True)
        if title:
            return title

    return "AMAZON_TITLE_NOT_FOUND"


def _extract_price_html(soup, html: str, url: str) -> float:
    currency_code, tokens, _ = _expected_currency(url)

    for amount_input in soup.select("input[name$='[customerVisiblePrice][amount]']"):
        amount = amount_input.get("value")
        if not amount:
            continue
        name = amount_input.get("name") or ""
        currency_name = name.replace("[amount]", "[currencyCode]")
        currency_input = soup.select_one(f"input[name='{currency_name}']")
        code = (currency_input.get("value") if currency_input else "") or ""
        if currency_code and code and code.upper() != currency_code:
            continue
        price = _parse_price(amount)
        if price is not None:
            return price

    pay_price_selectors = [
        "#corePriceDisplay_desktop_feature_div .priceToPay .a-offscreen",
        "#corePriceDisplay_desktop_feature_div .reinventPricePriceToPayMargin .a-offscreen",
        "#corePrice_feature_div .priceToPay .a-offscreen",
        "#corePrice_feature_div .reinventPricePriceToPayMargin .a-offscreen",
        "#apex_desktop .priceToPay .a-offscreen",
        "#apex_desktop_qualifiedBuyBox .priceToPay .a-offscreen",
    ]
    for selector in pay_price_selectors:
        for node in soup.select(selector):
            txt = node.get_text(" ", strip=True)
            price = _parse_price(txt)
            if price is None:
                continue
            if _matches_expected_currency(txt, url):
                return price

    selectors = [
        "#priceblock_ourprice",
        "#priceblock_dealprice",
        "#priceblock_saleprice",
        "#price_inside_buybox",
        "#corePriceDisplay_desktop_feature_div .a-offscreen",
        "#corePrice_feature_div .a-offscreen",
        "#apex_desktop_qualifiedBuyBox .a-price .a-offscreen",
        "#buybox .a-price .a-offscreen",
        "#buyBoxAccordion .a-price .a-offscreen",
    ]
    fallback_price = None
    for selector in selectors:
        for node in soup.select(selector):
            txt = node.get_text(" ", strip=True)
            price = _parse_price(txt)
            if price is None:
                continue
            if _matches_expected_currency(txt, url):
                return price
            if fallback_price is None:
                fallback_price = price

    meta_price = soup.select_one('meta[property="product:price:amount"]')
    if meta_price and meta_price.get("content"):
        price = _parse_price(meta_price.get("content"))
        if price is not None:
            return price

    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = script.string or script.get_text()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except Exception:
            continue
        payloads = data if isinstance(data, list) else [data]
        for payload in payloads:
            if not isinstance(payload, dict):
                continue
            offers = payload.get("offers")
            if isinstance(offers, dict):
                price = _parse_price(offers.get("price"))
                if price is not None:
                    return price
            elif isinstance(offers, list):
                for offer in offers:
                    if isinstance(offer, dict):
                        price = _parse_price(offer.get("price"))
                        if price is not None:
                            return price

    if currency_code and tokens:
        pattern = r"(?:%s)\s*(\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{2}))" % "|".join(re.escape(t) for t in tokens)
        for hit in re.findall(pattern, html, flags=re.IGNORECASE):
            price = _parse_price(hit)
            if price is not None:
                return price

    if fallback_price is not None and not currency_code:
        return fallback_price

    return 0.0


def _extract_quantity_html(soup, html: str, seen_as_uk: bool = True) -> int:
    low = html.lower()
    metadata_out_patterns = [
        "schema.org/outofstock",
        '"availability":{"status":"out_of_stock"',
        '\\"availability\\":{\\"status\\":\\"out_of_stock\\"',
        "&quot;availability&quot;:{&quot;status&quot;:&quot;out_of_stock&quot;",
        '"canaddtocart":false',
        '\\"canaddtocart\\":false',
        "&quot;canaddtocart&quot;:false",
        '"canaddtostandardcart":false',
        '\\"canaddtostandardcart\\":false',
        "&quot;canaddtostandardcart&quot;:false",
    ]
    if any(p in low for p in metadata_out_patterns):
        return 0

    metadata_in_patterns = [
        "schema.org/instock",
        '"availability":{"status":"in_stock"',
        '\\"availability\\":{\\"status\\":\\"in_stock\\"',
        "&quot;availability&quot;:{&quot;status&quot;:&quot;in_stock&quot;",
        '"canaddtocart":true',
        '\\"canaddtocart\\":true',
        "&quot;canaddtocart&quot;:true",
        '"canaddtostandardcart":true',
        '\\"canaddtostandardcart\\":true',
        "&quot;canaddtostandardcart&quot;:true",
    ]
    if any(p in low for p in metadata_in_patterns):
        return 1

    add_to_cart_btn = soup.select_one("#add-to-cart-button")
    availability_node = soup.select_one("#availability")
    availability_txt = availability_node.get_text(" ", strip=True).lower() if availability_node else ""

    if add_to_cart_btn is not None and "in stock" in availability_txt:
        return 1
    if "cannot be dispatched" in availability_txt or "cannot be delivered" in availability_txt:
        return 0
    if "currently unavailable" in availability_txt or "out of stock" in availability_txt:
        return 0
    if "in stock" in availability_txt:
        return 1
    if add_to_cart_btn is not None:
        return 1

    in_patterns = [
        "dispatches from amazon",
        "fulfilled by amazon",
        "left in stock",
    ]
    if any(p in low for p in in_patterns):
        return 1

    out_patterns_strict = [
        "out of stock",
        "temporarily out of stock",
    ]
    if any(p in low for p in out_patterns_strict):
        return 0

    if seen_as_uk and "currently unavailable" in low:
        return 0

    return 0
