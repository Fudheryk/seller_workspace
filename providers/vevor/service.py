from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.providers.vevor.parser import (
    UNCONFIRMED_TITLE,
    _extract_json_ld_product,
    _extract_regex_availability,
    _extract_regex_price,
    _extract_regex_stock,
    _extract_regex_title,
    get_html_title,
)


def scrape_vevor(response, url, unavailableDays):
    console(LogLevel.INFO, "Scraping VEVOR", False)
    console(LogLevel.INFO, f"Url : {url}", False)

    json_ld_product = _extract_json_ld_product(response.text)

    price = json_ld_product.get("price")
    if price is None:
        price = _extract_regex_price(response.text)

    stock = _extract_regex_stock(response.text)
    quantity = 1 if stock and stock > 0 else 0

    title = get_html_title(response)
    if title == "No title found":
        title = json_ld_product.get("title") or _extract_regex_title(response.text) or title

    online = int(response.status_code // 100 == 2)
    availability = json_ld_product.get("availability") or _extract_regex_availability(response.text)

    if availability == "discontinued":
        console(LogLevel.INFO, "Pattern Discontinued found")
        online = 0
        quantity = 0
        price = 0.0
    elif availability in ("outofstock", "soldout"):
        console(LogLevel.INFO, "Pattern Sold Out or Out Of Stock found")
        online = 1
        quantity = 0
        price = 0.0
    elif availability == "instock":
        console(LogLevel.INFO, "Pattern In Stock found")
        online = 1
        quantity = 1
    else:
        console(LogLevel.WARN, "Pattern not found")
        if stock is None:
            # HTTP 200 is not an availability signal. Preserve the previous
            # supplier state when VEVOR changes its page or mixes contradictory
            # variant/recommendation statuses in the payload.
            return price or 0.0, 0, online, UNCONFIRMED_TITLE
        if quantity == 0:
            price = 0.0

    return price, quantity, online, title
