from pathlib import Path

import pytest

from projects.seller_workspace.providers.amazon.client import SimpleResponse
from projects.seller_workspace.services.ebay.listing.amazon_source import adapt_amazon_response, canonicalize_amazon_product_url
from projects.seller_workspace.services.ebay.listing.models import ListingContractError

PRODUCT_HTML = r"""
<html><head><title>Fallback title</title></head><body>
  <span id="productTitle"> ACME Portable Fan, Blue </span>
  <a id="bylineInfo">Visit the ACME Store</a>
  <div id="feature-bullets"><ul>
    <li><span class="a-list-item">Quiet three-speed motor</span></li>
    <li><span class="a-list-item">USB rechargeable</span></li>
  </ul></div>
  <div id="productDescription">A compact fan for a desk.</div>
  <div id="corePrice_feature_div"><span class="a-price"><span class="a-offscreen">£19.99</span></span></div>
  <div id="productOverview_feature_div"><table>
    <tr><td>Colour</td><td>Blue</td></tr>
    <tr><td>Power source</td><td>USB</td></tr>
  </table></div>
  <img id="landingImage"
       data-old-hires="https://m.media-amazon.com/images/I/main.jpg"
       data-a-dynamic-image='{"https://m.media-amazon.com/images/I/main.jpg":[1200,1200]}' />
  <script>var imageData = {"hiRes":"https:\/\/m.media-amazon.com\/images\/I\/side.jpg"};</script>
</body></html>
"""


def test_amazon_adapter_builds_canonical_product_and_source_evidence():
    adapted = adapt_amazon_response(
        SimpleResponse(200, PRODUCT_HTML),
        "https://www.amazon.co.uk/gp/product/b0fxg8gv2b?tag=tracking",
    )

    product = adapted.canonical_product
    assert product.source_type == "amazon"
    assert product.source_id == "B0FXG8GV2B"
    assert product.source_url == "https://www.amazon.co.uk/dp/B0FXG8GV2B"
    assert product.title == "ACME Portable Fan, Blue"
    assert product.description.startswith("A compact fan for a desk.")
    assert "Quiet three-speed motor" in product.description
    assert adapted.raw_payload["supplier_layout"]["kind"] == "amazon_homely_v1"
    assert adapted.raw_payload["supplier_layout"]["blocks"][0]["type"] == "bullets"
    assert product.facts == {
        "asin": "B0FXG8GV2B",
        "brand": "ACME",
        "Colour": "Blue",
        "Power source": "USB",
    }
    assert product.images == (
        "https://m.media-amazon.com/images/I/main.jpg",
        "https://m.media-amazon.com/images/I/side.jpg",
    )
    assert adapted.raw_payload["bullets"] == ["Quiet three-speed motor", "USB rechargeable"]
    assert adapted.raw_payload["source_price"] == 19.99
    assert adapted.raw_payload["source_currency"] == "GBP"
    assert len(adapted.raw_payload["html_sha256"]) == 64


def test_amazon_adapter_exposes_selected_clothing_variations_as_facts():
    html = PRODUCT_HTML.replace(
        "</body>",
        """
        <div id="variation_color_name">
          <label>Farbe</label>
          <span class="selection">Ziegelrot</span>
        </div>
        <div id="variation_size_name">
          <label>Größe</label>
          <span class="selection">M</span>
        </div>
        <span id="inline-twister-expanded-dimension-text-sleeve_length">Ärmellos</span>
        </body>""",
    )

    adapted = adapt_amazon_response(
        SimpleResponse(200, html),
        "https://www.amazon.de/dp/B0F95TFMSY",
    )

    assert adapted.canonical_product.facts["Farbe"] == "Ziegelrot"
    assert adapted.canonical_product.facts["Größe"] == "M"
    assert adapted.canonical_product.facts["Ärmellänge"] == "Ärmellos"


def test_amazon_adapter_reads_inline_twister_size_without_color():
    html = PRODUCT_HTML.replace(
        "</body>",
        """
        <div class="a-section a-spacing-none a-padding-none inline-twister-dim-title-value-truncate-expanded">
          <span class="a-size-base a-color-secondary"> Größe: </span>
          <span id="inline-twister-expanded-dimension-text-size_name"
                class="a-size-base a-color-base inline-twister-dim-title-value a-text-bold">L</span>
        </div>
        <input type="hidden" id="ASIN" value="B0F95TFMSY" />
        </body>""",
    )

    adapted = adapt_amazon_response(
        SimpleResponse(200, html),
        "https://www.amazon.de/Amazon-Essentials-Damen-Tanktop-Passform-Ziegelrot/dp/B0F95TFMSY",
    )

    assert adapted.canonical_product.facts["Größe"] == "L"
    assert "Farbe" not in adapted.canonical_product.facts


def test_amazon_adapter_does_not_mix_nested_fact_table_cells():
    html = PRODUCT_HTML.replace(
        "<tr><td>Colour</td><td>Blue</td></tr>",
        """
        <tr><td>Material</td><td>Glass
          <table><tr><td>Pack size</td><td>4 containers</td></tr></table>
        </td></tr>
        """,
    )

    adapted = adapt_amazon_response(
        SimpleResponse(200, html),
        "https://www.amazon.fr/dp/B0FXG8GV2B",
    )

    assert adapted.canonical_product.facts["Material"] == "Glass"


def test_amazon_adapter_normalizes_french_store_brand_label():
    html = PRODUCT_HTML.replace("Visit the ACME Store", "Visiter la boutique edihome")

    adapted = adapt_amazon_response(
        SimpleResponse(200, html),
        "https://www.amazon.fr/dp/B0FXG8GV2B",
    )

    assert adapted.canonical_product.facts["brand"] == "edihome"


def test_amazon_adapter_cleans_repeated_expansion_text_and_redundant_brand():
    html = PRODUCT_HTML.replace(
        "<tr><td>Colour</td><td>Blue</td></tr>",
        """
        <tr><td>Marque</td><td>HUPIRCT</td></tr>
        <tr><td>Caractéristique spéciale</td><td>
          Fibre chenille épaissie et élargie, coutures renforcées et fermeture sécurisée
          Fibre chenille épaissie et élargie, coutures renforcées et fermeture sécurisée Voir plus
        </td></tr>
        """,
    ).replace("Visit the ACME Store", "Visiter la boutique HUPIRCT")

    adapted = adapt_amazon_response(
        SimpleResponse(200, html),
        "https://www.amazon.fr/dp/B0FXG8GV2B",
    )

    assert adapted.canonical_product.facts["Caractéristique spéciale"] == (
        "Fibre chenille épaissie et élargie, coutures renforcées et fermeture sécurisée"
    )
    assert adapted.canonical_product.facts["Marque"] == "HUPIRCT"
    assert "brand" not in adapted.canonical_product.facts


def test_amazon_adapter_collapses_resized_variants_of_the_same_image():
    html = PRODUCT_HTML.replace(
        'data-old-hires="https://m.media-amazon.com/images/I/main.jpg"',
        'data-old-hires="https://m.media-amazon.com/images/I/main._AC_SY355_.jpg"',
    ).replace(
        '"https://m.media-amazon.com/images/I/main.jpg":[1200,1200]',
        '"https://m.media-amazon.com/images/I/main._AC_SX679_.jpg":[1200,1200]',
    )

    adapted = adapt_amazon_response(
        SimpleResponse(200, html),
        "https://www.amazon.co.uk/dp/B0FXG8GV2B",
    )

    assert adapted.canonical_product.images == (
        "https://m.media-amazon.com/images/I/main.jpg",
        "https://m.media-amazon.com/images/I/side.jpg",
    )


def test_amazon_adapter_extracts_full_gallery_and_underlying_hls_video():
    gallery = r'''
    <script>
      var obj = {"colorImages":{"initial":[
        {"hiRes":"https:\/\/m.media-amazon.com\/images\/I\/51YetUhRyJL._AC_SL1500_.jpg"},
        {"hiRes":"https:\/\/m.media-amazon.com\/images\/I\/61beoegmCyL._AC_SL1500_.jpg"},
        {"hiRes":"https:\/\/m.media-amazon.com\/images\/I\/61gP4+q7DnL._AC_SL1500_.jpg"},
        {"hiRes":"https:\/\/m.media-amazon.com\/images\/I\/61tayiVkh6L._AC_SL1500_.jpg"},
        {"hiRes":"https:\/\/m.media-amazon.com\/images\/I\/61DpHgmyYoL._AC_SL1500_.jpg"},
        {"hiRes":"https:\/\/m.media-amazon.com\/images\/I\/71o5ciO9WKL._AC_SL1500_.jpg"}
      ]},"videos":[{"url":"https:\/\/m.media-amazon.com\/images\/S\/video\/main.m3u8"}]};
    </script>
    '''
    html = PRODUCT_HTML.replace("</body>", gallery + "</body>")

    adapted = adapt_amazon_response(
        SimpleResponse(200, html),
        "https://www.amazon.fr/dp/B09WN8YPDC",
    )

    assert adapted.canonical_product.images[-6:] == (
        "https://m.media-amazon.com/images/I/51YetUhRyJL.jpg",
        "https://m.media-amazon.com/images/I/61beoegmCyL.jpg",
        "https://m.media-amazon.com/images/I/61gP4+q7DnL.jpg",
        "https://m.media-amazon.com/images/I/61tayiVkh6L.jpg",
        "https://m.media-amazon.com/images/I/61DpHgmyYoL.jpg",
        "https://m.media-amazon.com/images/I/71o5ciO9WKL.jpg",
    )
    assert adapted.canonical_product.videos == (
        "https://m.media-amazon.com/images/S/video/main.m3u8",
    )
    assert adapted.raw_payload["videos"] == list(adapted.canonical_product.videos)


def test_amazon_adapter_keeps_extensionless_amazon_cdn_video():
    html = PRODUCT_HTML.replace(
        "</body>",
        '<video src="https://m.media-amazon.com/images/G/03/kindle/journeys/OH7DIM2Bk4tB2B0cXOd1798NXuQ0zsoNydMVbg8hC2gJc3D/OTM0OWI3YjEt"></video></body>',
    )

    adapted = adapt_amazon_response(
        SimpleResponse(200, html),
        "https://www.amazon.de/gp/aw/d/B0F95TFMSY",
    )

    assert adapted.canonical_product.videos == (
        "https://m.media-amazon.com/images/G/03/kindle/journeys/OH7DIM2Bk4tB2B0cXOd1798NXuQ0zsoNydMVbg8hC2gJc3D/OTM0OWI3YjEt",
    )


@pytest.mark.parametrize(
    "url",
    [
        "https://www.amazon.co.uk/dp/not-an-asin",
        "https://example.com/dp/B0FXG8GV2B",
    ],
)
def test_amazon_url_rejects_non_product_urls(url):
    with pytest.raises(ListingContractError):
        canonicalize_amazon_product_url(url)


def test_amazon_url_unwraps_identical_markdown_link():
    asin, url = canonicalize_amazon_product_url(
        "[https://www.amazon.co.uk/dp/B0FXG8GV2B](https://www.amazon.co.uk/dp/B0FXG8GV2B)"
    )
    assert asin == "B0FXG8GV2B"
    assert url == "https://www.amazon.co.uk/dp/B0FXG8GV2B"


def test_amazon_url_canonicalizes_mobile_aw_product_pages():
    asin, url = canonicalize_amazon_product_url("https://www.amazon.de/gp/aw/d/B0F95TFMSY")
    assert asin == "B0F95TFMSY"
    assert url == "https://www.amazon.de/dp/B0F95TFMSY"


def test_amazon_url_drops_query_and_fragment():
    asin, url = canonicalize_amazon_product_url(
        "https://www.amazon.co.uk/dp/B0FXG8GV2B?psc=1&utm_source=ads#reviews"
    )
    assert asin == "B0FXG8GV2B"
    assert url == "https://www.amazon.co.uk/dp/B0FXG8GV2B"


def test_amazon_url_rejects_mismatched_markdown_link():
    with pytest.raises(ListingContractError, match="identical"):
        canonicalize_amazon_product_url("[https://www.amazon.co.uk/dp/B0FXG8GV2B](https://example.com/dp/B0FXG8GV2B)")


def test_amazon_adapter_rejects_captcha_and_missing_images():
    with pytest.raises(ListingContractError, match="CAPTCHA"):
        adapt_amazon_response(
            SimpleResponse(200, "<html><title>Amazon CAPTCHA</title><body>Robot Check</body></html>"),
            "https://www.amazon.co.uk/dp/B0FXG8GV2B",
        )

    html = PRODUCT_HTML.replace('<img id="landingImage"', '<img id="otherImage"').replace(
        'var imageData = {"hiRes":"https:\\/\\/m.media-amazon.com\\/images\\/I\\/side.jpg"};',
        "",
    )
    with pytest.raises(ListingContractError, match="image"):
        adapt_amazon_response(
            SimpleResponse(200, html),
            "https://www.amazon.co.uk/dp/B0FXG8GV2B",
        )


def test_amazon_adapter_reports_soft_404_as_unavailable_not_captcha():
    html = """
    <h1>Looking for something?</h1>
    <p>The Web address you entered is not a functioning page on our site.</p>
    <a href="/ref=cs_404_link">Amazon home page</a>
    <script>validateCaptcha</script>
    """
    with pytest.raises(ListingContractError, match="unavailable or does not exist"):
        adapt_amazon_response(
            SimpleResponse(200, html),
            "https://www.amazon.co.uk/dp/B0FCFZDY9Y",
        )


@pytest.mark.parametrize("fixture_name", ["amazon-source-web.txt", "amazon-source-web-nok.txt"])
def test_amazon_adapter_handles_captured_production_page_shapes(fixture_name):
    html = (Path(__file__).parent / "fixtures" / fixture_name).read_text(encoding="utf-8")

    adapted = adapt_amazon_response(
        SimpleResponse(200, html),
        "https://www.amazon.co.uk/dp/B0FXG8GV2B",
    )

    assert adapted.canonical_product.title
    assert adapted.canonical_product.description
    assert len(adapted.canonical_product.facts) >= 2
    assert len(adapted.canonical_product.images) >= 1
    if fixture_name == "amazon-source-web.txt":
        assert (
            "https://m.media-amazon.com/images/S/vse-vms-transcoding-artifact-eu-west-1-prod/"
            "8edb0063-c25d-477d-80e9-916e75f903b2/default.jobtemplate.hls.m3u8"
        ) in adapted.canonical_product.videos
        assert all(
            video.startswith("https://m.media-amazon.com/")
            for video in adapted.canonical_product.videos
        )


APLUS_HTML = """
<div id="featurebullets_feature_div">
  <div id="feature-bullets">
    <h1>About this item</h1>
    <ul>
      <li><span class="a-list-item">Safe: 100% BPA free, microwave and freezer.</span></li>
      <li><span class="a-list-item">See more</span></li>
    </ul>
  </div>
</div>
<div id="aplus_feature_div">
  <div class="aplus-v2 desktop">
    <img src="https://images-na.ssl-images-amazon.com/images/G/01/x-locale/common/grey-pixel.gif"
         data-src="https://m.media-amazon.com/images/S/aplus-media-library-service-media/hero.jpg" alt="hero" />
    <h3>Conservez vos aliments de la meilleure façon</h3>
    <p>Nos contenants vous aident à mieux conserver les aliments.</p>
    <h4>100 % étanche</h4>
    <p>Les récipients en verre Edihome avec couvercles sont hermétiques.</p>
    <ul>
      <li>4 pièces</li>
      <li>Sans BPA</li>
    </ul>
    <img data-src="https://m.media-amazon.com/images/S/aplus-media-library-service-media/lifestyle.jpg" alt="lifestyle" />
  </div>
</div>
<video src="blob:https://www.amazon.fr/abc"></video>
<video><source src="https://m.media-amazon.com/images/S/al-eu-726f4d26-7fdb/product.mp4/productVideoOptimized.mp4" /></video>
"""


def test_amazon_adapter_parses_aplus_and_ignores_blob_videos():
    html = PRODUCT_HTML.replace("</body>", APLUS_HTML + "</body>")

    adapted = adapt_amazon_response(
        SimpleResponse(200, html),
        "https://www.amazon.fr/dp/B0D9HP467V",
    )

    layout = adapted.raw_payload["supplier_layout"]
    assert layout["kind"] == "amazon_homely_v1"
    types = [block["type"] for block in layout["blocks"]]
    assert types.count("image") >= 2
    assert "heading" in types
    assert "paragraph" in types
    assert any(block.get("type") == "bullets" and block.get("titled") for block in layout["blocks"])
    assert "hero.jpg" in str(layout)
    assert "Conservez vos aliments de la meilleure façon" in adapted.canonical_product.description
    assert "blob:" not in adapted.canonical_product.videos
    assert any(url.endswith("productVideoOptimized.mp4") for url in adapted.canonical_product.videos)

