import argparse
import copy
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from bs4 import BeautifulSoup


SELECTORS = (
    "link[rel='canonical']",
    "#productTitle",
    "input#ASIN",
    "#contextualIngressPtLabel_deliveryShortLine",
    "#corePrice_feature_div",
    "#availability",
    "#availabilityInsideBuyBox_feature_div",
    "#deliveryBlockMessage",
    "#merchant-info",
    "#primeSavingsUpsellCaption_feature_div",
    "#primeSavingsUpsellBox",
    "#primeExclusivePricingMessage",
    "#add-to-cart-button",
    "#buy-now-button",
    "#outOfStock",
)
ALLOWED_ATTRIBUTES = frozenset({"id", "class", "name", "type"})


def sanitize_fixture(source: Path, destination: Path) -> None:
    document = BeautifulSoup(source.read_text(encoding="utf-8", errors="ignore"), "html.parser")
    output = BeautifulSoup(
        "<!doctype html><html><head><meta charset='utf-8'><title>Sanitized Amazon fixture</title></head>"
        "<body><main id='amazon-fixture'></main></body></html>",
        "html.parser",
    )
    root = output.select_one("#amazon-fixture")
    seen = set()
    for selector in SELECTORS:
        for element in document.select(selector):
            identity = id(element)
            if identity in seen:
                continue
            seen.add(identity)
            clone = copy.deepcopy(element)
            _sanitize_element(clone)
            root.append(clone)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(str(output), encoding="utf-8")


def _sanitize_element(element) -> None:
    for unwanted in element.select("script, style, noscript, iframe, img, svg, source"):
        unwanted.decompose()
    for node in [element, *element.select("*")]:
        retained = {}
        for name, value in list(node.attrs.items()):
            if name in ALLOWED_ATTRIBUTES:
                retained[name] = value
            elif node.name == "link" and name == "rel":
                retained[name] = value
            elif node.name == "link" and name == "href":
                retained[name] = _canonical_url(value)
            elif node.get("id") == "ASIN" and name == "value":
                retained[name] = value
        node.attrs = retained


def _canonical_url(value) -> str:
    parsed = urlsplit(str(value or ""))
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Create a minimal, session-free Amazon DOM fixture.")
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args(argv)
    sanitize_fixture(args.source, args.destination)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
