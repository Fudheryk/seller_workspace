import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.source_adapters.registry import (
    CONFIG_PATH,
    allowed_source_providers,
    resolve_source_adapter,
)
from projects.seller_workspace.services.ebay.listing.vevor_source import adapt_vevor_response, canonicalize_vevor_product_url

PROJECT_ROOT = Path(__file__).resolve().parents[3] / "projects" / "seller_workspace"
EXTENSION_CONFIG = (
    PROJECT_ROOT
    / "browser_extensions"
    / "ebay_listing_capture"
    / "providers.json"
)

VEVOR_HTML = """
<html><head>
  <meta property="og:title" content="VEVOR Hydraulic Puller">
  <meta property="og:description" content="Heavy-duty hydraulic puller for workshop use.">
  <meta property="og:image" content="https://img.vevorstatic.com/puller-main.jpg">
  <script type="application/ld+json">
  {
    "@context": "https://schema.org",
    "@type": "Product",
    "name": "VEVOR Hydraulic Puller",
    "description": "Heavy-duty hydraulic puller for workshop use.",
    "brand": {"@type": "Brand", "name": "VEVOR"},
    "sku": "PULLER-10T",
    "mpn": "HP-10T",
    "image": [
      "https://img.vevorstatic.com/puller-main.jpg",
      "https://img.vevorstatic.com/puller-side.jpg"
    ],
    "additionalProperty": [
      {"@type": "PropertyValue", "name": "Capacity", "value": "10 ton"}
    ],
    "offers": {
      "@type": "Offer",
      "availability": "https://schema.org/InStock",
      "price": "42.50",
      "priceCurrency": "GBP"
    }
  }
  </script>
</head><body onload="track()"><h1>VEVOR Hydraulic Puller</h1></body></html>
"""


def test_vevor_adapter_rejects_aws_waf_human_verification():
    challenge = """
    <html><head><title>Human Verification</title></head><body>
      <div id="captcha-container"></div>
      <script>window.gokuProps = {}; CaptchaScript.renderCaptcha();</script>
      <script src="https://x.captcha.awswaf.com/captcha.js"></script>
    </body></html>
    """
    with pytest.raises(ListingContractError, match="CAPTCHA"):
        adapt_vevor_response(
            SimpleNamespace(status_code=200, text=challenge),
            "https://www.vevor.co.uk/category/product-p_010992801449",
        )


def test_server_and_extension_provider_whitelists_are_identical():
    server = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    extension = json.loads(EXTENSION_CONFIG.read_text(encoding="utf-8"))

    assert server == extension
    assert {provider.provider_id for provider in allowed_source_providers()} == {
        "amazon", "vevor", "aliexpress"
    }


@pytest.mark.parametrize(
    ("url", "provider_id"),
    [
        ("https://www.amazon.co.uk/dp/B0FXG8GV2B", "amazon"),
        ("https://shop.vevor.fr/example-p_010149505779", "vevor"),
        ("https://de.aliexpress.com/item/1005008677540190.html", "aliexpress"),
    ],
)
def test_registry_routes_only_whitelisted_https_domains(url, provider_id):
    provider, adapter = resolve_source_adapter(url)

    assert provider.provider_id == provider_id
    assert adapter.provider_id == provider_id


@pytest.mark.parametrize(
    "url",
    [
        "http://www.amazon.co.uk/dp/B0FXG8GV2B",
        "https://amazon.co.uk.attacker.example/dp/B0FXG8GV2B",
        "https://vevor.example/product-p_010149505779",
        "https://example.com/product",
    ],
)
def test_registry_denies_non_https_and_non_whitelisted_domains(url):
    with pytest.raises(ListingContractError):
        resolve_source_adapter(url)


def test_vevor_adapter_builds_provider_independent_canonical_product():
    response = SimpleNamespace(status_code=200, text=VEVOR_HTML)
    source_url = (
        "https://www.vevor.co.uk/pullers-c_10000/vevor-hydraulic-puller-p_010149505779"
        "?utm_source=tracking"
    )

    adapted = adapt_vevor_response(response, source_url)

    product = adapted.canonical_product
    assert product.source_type == "vevor"
    assert product.source_id == "010149505779"
    assert product.source_url == (
        "https://www.vevor.co.uk/pullers-c_10000/vevor-hydraulic-puller-p_010149505779"
    )
    assert "?" not in product.source_url
    assert product.title == "VEVOR Hydraulic Puller"
    assert product.facts["sku"] == "PULLER-10T"
    assert product.facts["mpn"] == "HP-10T"
    assert product.facts["Capacity"] == "10 ton"
    assert product.images == (
        "https://img.vevorstatic.com/puller-main.jpg",
        "https://img.vevorstatic.com/puller-side.jpg",
    )
    assert "html" not in adapted.raw_payload
    assert adapted.raw_payload["removed_elements"] == 1
    assert adapted.raw_payload["source_price"] == 42.5
    assert adapted.raw_payload["source_currency"] == "GBP"


def test_vevor_adapter_infers_length_width_height_from_the_title():
    html = """
    <html><head>
      <meta property="og:title" content="VEVOR japanische Futon-Matratze (2032 x 1372 x 89 mm)">
      <meta property="og:image" content="https://img.vevorstatic.com/futon.jpg">
    </head><body>
      <h1>VEVOR japanische Futon-Matratze (2032 x 1372 x 89 mm)</h1>
    </body></html>
    """

    adapted = adapt_vevor_response(
        SimpleNamespace(status_code=200, text=html),
        "https://www.vevor.de/matratzen-c_13431/futon-p_010632599340",
    )

    assert adapted.canonical_product.facts["Länge"] == "2032 mm"
    assert adapted.canonical_product.facts["Breite"] == "1372 mm"
    assert adapted.canonical_product.facts["Höhe"] == "89 mm"


def test_vevor_adapter_uses_breadcrumb_type_and_original_gallery_images():
    images = [
        (
            "https://img.vevorstatic.com/de%2FKKJK1331KCJ000001V2%2Foriginal_img-v10%2F"
            f"wall-chaser-{suffix}.jpg?timestamp=1722392467000&format=webp&format=webp"
        )
        for suffix in ("m100-1.2", "f1", "f2", "f3", "f4", "f5", "f6", "f7", "f8", "f9", "f10", "f11")
    ]
    escaped = json.dumps(images[0]).strip('"')
    html = f"""
    <html><head>
      <meta property="og:title" content="VEVOR Wall Chaser">
      <meta property="og:image" content="https://img.vevorstatic.com/cart.jpg">
    </head><body>
      <div class="gPath_mid">
        <a href="https://www.vevor.de" class="gPath_link gPath_home">Startseite</a>
        <a href="https://www.vevor.de/werkzeuge-c_40028" class="gPath_link" title="Werkzeuge">Werkzeuge</a>
        <a href="https://www.vevor.de/elektrowerkzeuge-c_40341" class="gPath_link" title="Elektrowerkzeuge">Elektrowerkzeuge</a>
        <a href="https://www.vevor.de/saegen-c_41719" class="gPath_link" title="Sägen">Sägen</a>
        <a href="https://www.vevor.de/betonsaegen-c_44148" class="gPath_link" title="Betonsägen">Betonsägen</a>
      </div>
      <h1>VEVOR Wall Chaser</h1>
      <script>window.AGGIMAGEANDVIDEOLIST = [{{"type":"img","origin":"{escaped}"}}];</script>
      {"".join(f'<img src="{url}">' for url in images)}
    </body></html>
    """
    response = SimpleNamespace(status_code=200, text=html)

    adapted = adapt_vevor_response(
        response,
        "https://www.vevor.de/betonsaegen-c_44148/wall-chaser-p_010431170727",
    )

    assert adapted.canonical_product.facts["product_type"] == "Betonsägen"
    assert len(adapted.canonical_product.images) == 12
    assert adapted.canonical_product.images[0].endswith("wall-chaser-m100-1.2.jpg")
    assert all("?" not in url for url in adapted.canonical_product.images)
    assert "cart.jpg" not in adapted.canonical_product.images


def test_vevor_adapter_prefers_captured_gallery_script():
    html = """
    <html><head>
      <meta property="og:title" content="VEVOR Wall Chaser">
      <meta property="og:image" content="https://img.vevorstatic.com/cart.jpg">
    </head><body>
      <h1>VEVOR Wall Chaser</h1>
      <script type="application/json" id="vevor-captured-gallery">
        ["https://img.vevorstatic.com/de/KKJK/original_img-v10/wall-chaser-m100-1.2.jpg?timestamp=1&format=webp"]
      </script>
    </body></html>
    """

    adapted = adapt_vevor_response(
        SimpleNamespace(status_code=200, text=html),
        "https://www.vevor.de/betonsaegen-c_44148/wall-chaser-p_010431170727",
    )

    assert adapted.canonical_product.images == (
        "https://img.vevorstatic.com/de/KKJK/original_img-v10/wall-chaser-m100-1.2.jpg",
    )


def test_vevor_adapter_extracts_mp4_from_gallery_data_src_and_html():
    html = """
    <html><head>
      <meta property="og:title" content="VEVOR Sprayer">
      <meta property="og:image" content="https://img.vevorstatic.com/sprayer.jpg">
    </head><body>
      <h1>VEVOR Sprayer</h1>
      <script>window.AGGIMAGEANDVIDEOLIST = [
        {"type":"img","origin":"https://img.vevorstatic.com/de/BBSP/original_img-v5/sprayer-m100-1.2.jpg"},
        {"type":"video","video":"https:\\/\\/vevor-bmp-prm.vevor.com\\/product\\/BBSPPPPE416L4EAKO\\/small\\/battery-powered-sprayer-tvc2.mp4"}
      ];</script>
      <video src="data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw=="
             data-src="https://vevor-bmp-prm.vevor.com/product/BBSPPPPE416L4EAKO/large/battery-powered-sprayer-tvc2.mp4"></video>
    </body></html>
    """

    adapted = adapt_vevor_response(
        SimpleNamespace(status_code=200, text=html),
        "https://www.vevor.de/batteriebetriebenes-spruehgeraet-c_12016/sprayer-p_010348454206",
    )

    assert adapted.canonical_product.videos == (
        "https://vevor-bmp-prm.vevor.com/product/BBSPPPPE416L4EAKO/small/battery-powered-sprayer-tvc2.mp4",
    )
    assert adapted.raw_payload["videos"] == list(adapted.canonical_product.videos)


def test_vevor_adapter_extracts_escaped_mp4_urls_from_html():
    html = """
    <html><head>
      <meta property="og:title" content="VEVOR Sprayer">
      <meta property="og:image" content="https://img.vevorstatic.com/sprayer.jpg">
    </head><body>
      <h1>VEVOR Sprayer</h1>
      <script>var clip = "https:\\/\\/vevor-bmp-prm.vevor.com\\/product\\/ABC\\/small\\/clip.mp4";</script>
    </body></html>
    """

    adapted = adapt_vevor_response(
        SimpleNamespace(status_code=200, text=html),
        "https://www.vevor.de/batteriebetriebenes-spruehgeraet-c_12016/sprayer-p_010348454206",
    )

    assert adapted.canonical_product.videos == (
        "https://vevor-bmp-prm.vevor.com/product/ABC/small/clip.mp4",
    )


def test_vevor_adapter_uses_captured_videos_script():
    html = """
    <html><head>
      <meta property="og:title" content="VEVOR Sprayer">
      <meta property="og:image" content="https://img.vevorstatic.com/sprayer.jpg">
    </head><body>
      <h1>VEVOR Sprayer</h1>
      <script type="application/json" id="vevor-captured-videos">
        ["https://vevor-bmp-prm.vevor.com/product/BBSPPPPE416L4EAKO/small/battery-powered-sprayer-tvc2.mp4"]
      </script>
    </body></html>
    """

    adapted = adapt_vevor_response(
        SimpleNamespace(status_code=200, text=html),
        "https://www.vevor.de/batteriebetriebenes-spruehgeraet-c_12016/sprayer-p_010348454206",
    )

    assert adapted.canonical_product.videos == (
        "https://vevor-bmp-prm.vevor.com/product/BBSPPPPE416L4EAKO/small/battery-powered-sprayer-tvc2.mp4",
    )


def test_vevor_url_requires_a_supported_product_path():
    with pytest.raises(ListingContractError, match="product ID"):
        canonicalize_vevor_product_url("https://www.vevor.co.uk/category-only")


VEVOR_RICH_HTML = """
<html><head>
  <meta property="og:title" content="VEVOR Pulverisateur">
  <meta property="og:description" content="Pulverisateur a dos.">
  <meta property="og:image" content="https://img.vevorstatic.com/sprayer.jpg">
</head><body>
  <h1>VEVOR Pulverisateur</h1>
  <div id="js-DM_at-goodsDescAttr">
    <dl class="goodsDesc_item"><dt>Materiau</dt><dd>PEHD 5002</dd></dl>
    <dl class="goodsDesc_item"><dt>Batterie</dt><dd>12 V/8 Ah</dd></dl>
  </div>
  <div id="js-DM_at-goodDescInner">
    <div id="js-DM_at-goodDescRich">
      <div class="tepmplate-body">
        <div class="logo">
          <div class="pc-banner">
            <img src="data:image/gif;base64,R0lGODlhAQABAAD/ACwAAAAAAQABAAACADs="
                 data-lazy="https://vevor-goods.vevor.net/vevor/boutique-banner/pc/fr-pc@1x.jpg?x-oss-process=image/format,webp">
          </div>
          <div class="m-banner">
            <img src="https://vevor-goods.vevor.net/vevor/boutique-banner/mobile/fr-m@1x.jpg">
          </div>
        </div>
        <div class="section-title1">Pulverisateur a Dos a Batterie</div>
        <div class="video-section">
          <div class="vevoraplusPC">
            <video poster="https://bmp-prm.vevor.com/poster.jpg">
              <source src="https://bmp-prm.vevor.com/small/hero.mp4" type="video/mp4">
            </video>
          </div>
          <div class="vevoraplusM">
            <video poster="https://bmp-prm.vevor.com/poster-m.jpg"></video>
          </div>
          <div class="video-desc">Fini le pompage manuel.</div>
        </div>
        <div class="vevoraplusPC">
          <div class="vevor-pc-label-swiperbox">
            <div class="vevor-pc-label-slidedotms">
              <label></label><label></label>
              <label>8 Buses</label><label>2 Baguettes</label>
            </div>
            <div class="vevor-pc-label-slide">
              <img class="js-descLazyload" data-lazy="https://vevor-goods.vevor.net/product/slide-a.jpg?x-oss-process=image/format,webp" src="data:image/gif;base64,R0lGODlhAQABAAD/ACwAAAAAAQABAAACADs=">
            </div>
            <div class="vevor-pc-label-slide">
              <img class="js-descLazyload" data-lazy="https://vevor-goods.vevor.net/product/slide-b.jpg?x-oss-process=image/format,webp" src="data:image/gif;base64,R0lGODlhAQABAAD/ACwAAAAAAQABAAACADs=">
            </div>
          </div>
        </div>
        <div class="vevoraplusM">
          <img src="https://vevor-goods.vevor.net/product/slide-a-m.jpg">
        </div>
        <div class="section-title">Caracteristiques principales</div>
        <div class="section5">
          <div class="item">
            <img src="https://vevor-goods.vevor.net/product/feature.jpg">
            <div class="title">Haut Rendement</div>
            <div class="desc">Economise le travail.</div>
          </div>
        </div>
        <div class="section6">
          <img src="https://vevor-goods.vevor.net/product/kit.jpg">
          <img src="https://vevor-goods.vevor.net/product/kit-m.jpg">
        </div>
      </div>
    </div>
    <div>
      <h2>Pulverisation continue</h2>
      <p>Le pulverisateur elimine le pompage manuel.</p>
    </div>
  </div>
</body></html>
"""


def test_vevor_adapter_extracts_supplier_layout_from_rich_description():
    adapted = adapt_vevor_response(
        SimpleNamespace(status_code=200, text=VEVOR_RICH_HTML),
        "https://www.vevor.fr/pulverisateur-p_010348454206",
    )

    layout = adapted.raw_payload["supplier_layout"]
    types = [block["type"] for block in layout["blocks"]]
    slide = next(block for block in layout["blocks"] if block["type"] == "slides")
    video = next(block for block in layout["blocks"] if block["type"] == "video")

    assert adapted.canonical_product.facts["Materiau"] == "PEHD 5002"
    assert adapted.canonical_product.facts["Batterie"] == "12 V/8 Ah"
    assert layout["specs"] == [
        {"name": "Materiau", "value": "PEHD 5002"},
        {"name": "Batterie", "value": "12 V/8 Ah"},
    ]
    assert types[:4] == ["banner", "heading", "video", "slides"]
    assert "paragraph" in types
    assert "features" in types
    assert layout["blocks"][0]["url"] == "https://vevor-goods.vevor.net/vevor/boutique-banner/pc/fr-pc@1x.jpg"
    assert video["src"] == "https://bmp-prm.vevor.com/small/hero.mp4"
    assert video["caption"] == "Fini le pompage manuel."
    assert [item["label"] for item in slide["items"]] == ["8 Buses", "2 Baguettes"]
    assert "slide-a-m.jpg" not in str(layout)
    assert "mobile/fr-m@1x.jpg" not in str(layout)
    assert "?x-oss-process" not in str(layout)
    assert "Pulverisation continue" in adapted.canonical_product.description
    assert "PEHD 5002" in adapted.canonical_product.description
    assert "8 Buses" in adapted.raw_payload["supplier_text"]


def test_vevor_adapter_reads_wrapped_template_and_protocol_relative_images():
    html = """
    <html><head>
      <meta property="og:title" content="VEVOR Jack">
      <meta property="og:image" content="https://img.vevorstatic.com/jack.jpg">
    </head><body>
      <h1>VEVOR Jack</h1>
      <div id="js-DM_at-goodDescRich">
        <div class="tepmplate-body">
          <div class="new-desc-wrap">
            <div class="vevoraplusPC">
              <div class="vevor-pc-swiperbox">
                <div class="vevor-pc-slide">
                  <img src="//vevor-goods.vevor.net/product/slide-a.jpg">
                </div>
              </div>
            </div>
            <div class="feature-photo">
              <img srcset="https://vevor-goods.vevor.net/product/kit.jpg 1x">
            </div>
          </div>
        </div>
      </div>
    </body></html>
    """

    adapted = adapt_vevor_response(
        SimpleNamespace(status_code=200, text=html),
        "https://www.vevor.fr/cric-p_010562514476",
    )
    layout = adapted.raw_payload["supplier_layout"]
    types = [block["type"] for block in layout["blocks"]]
    urls = str(layout)

    assert "slides" in types
    assert "image" in types
    assert "https://vevor-goods.vevor.net/product/slide-a.jpg" in urls
    assert "https://vevor-goods.vevor.net/product/kit.jpg" in urls


def test_vevor_adapter_prefers_original_img_and_largest_srcset():
    html = """
    <html><head>
      <meta property="og:title" content="VEVOR Jack">
      <meta property="og:image" content="https://img.vevorstatic.com/jack.jpg">
    </head><body>
      <h1>VEVOR Jack</h1>
      <div id="js-DM_at-goodDescRich">
        <div class="tepmplate-body">
          <div class="section6">
            <img data-lazy="https://vevor-goods.vevor.net/product/thumb.webp"
                 data-original="https://img.vevorstatic.com/fr/SKU/original_img-v4/hero.jpg">
          </div>
          <div class="feature-photo">
            <img srcset="https://vevor-goods.vevor.net/product/small.jpg 400w, https://vevor-goods.vevor.net/product/large.jpg 1200w">
          </div>
        </div>
      </div>
    </body></html>
    """

    adapted = adapt_vevor_response(
        SimpleNamespace(status_code=200, text=html),
        "https://www.vevor.fr/cric-p_010562514476",
    )
    urls = str(adapted.raw_payload["supplier_layout"])

    assert "original_img-v4/hero.jpg" in urls
    assert "thumb.webp" not in urls
    assert "product/large.jpg" in urls
    assert "product/small.jpg" not in urls


VEVOR_ARTICLE_HTML = """
<html><head>
  <meta property="og:title" content="VEVOR Dreistufige Hochdruckluftpumpe">
  <meta property="og:image" content="https://img.vevorstatic.com/pump.jpg">
</head><body>
  <h1>VEVOR Dreistufige Hochdruckluftpumpe</h1>
  <div id="js-DM_at-goodDescRich">
    <div class="description-content">
      <div class="logo">
        <div class="pc-banner">
          <img src="https://vevor-goods.vevor.net/vevor/boutique-banner/pc/de-pc@1x.jpg">
        </div>
        <div class="m-banner">
          <img src="https://vevor-goods.vevor.net/vevor/boutique-banner/mobile/de-m@1x.jpg">
        </div>
      </div>
      <div class="pc-tops">
        <img src="https://vevor-goods.vevor.net/product/QQCQB000000000001/pcp-hand-pump-a100-1.4.jpg">
      </div>
      <div class="flex flex-tops nowrap">
        <div class="flex-item">
          <img src="https://vevor-goods.vevor.net/product/QQCQB000000000001/pcp-hand-pump-m100-1.2.jpg">
        </div>
        <div class="flex-item">
          <div class="flex-item-txt-title">3-stufige Handbugelpumpe</div>
          <div class="flex-item-txt-smalltitle">Schnelles Einrichten</div>
          <div class="flex-item-txt-describe">Die 3-stufige Hochdruck-Handpumpe besteht aus verdicktem Edelstahl.</div>
          <div class="flex-item-uls">
            <ul class="flex-item-uls-li">
              <li class="flex-item-uls-lis">
                <div class="flex-item-uls-lis-right"><span>4500 psi 3-stufige PCP-Pumpe</span></div>
              </li>
              <li class="flex-item-uls-lis">
                <div class="flex-item-uls-lis-right"><span>304 Edelstahl</span></div>
              </li>
            </ul>
          </div>
        </div>
        <div class="flex-item border-left">
          <div id="pc">
            <div class="flex-item-txt-describe">VEVOR ist eine fuhrende Marke, die zum Gerate und Werkzeuge engagiert.</div>
            <div class="pcdescribe-title">Warum VEVOR wahlen?</div>
          </div>
          <div id="h5">mobile brand pitch</div>
        </div>
      </div>
      <div class="flex">
        <div class="flex-item">
          <img src="https://vevor-goods.vevor.net/product/QQCQB000000000001/pcp-hand-pump-m100-2.jpg">
          <div class="flex-item-txt">
            <div class="flex-item-txt-title">Hochdruckhandpumpe</div>
            <div class="flex-item-txt-describe">Unsere dreistufige Pumpe mit einem maximalen Arbeitsdruck von 4500 psi.</div>
          </div>
        </div>
        <div class="flex-item">
          <img src="https://vevor-goods.vevor.net/product/QQCQB000000000001/pcp-hand-pump-m100-3.jpg">
          <div class="flex-item-txt">
            <div class="flex-item-txt-title">Langlebiges Pumpengehause</div>
            <div class="flex-item-txt-describe">Das dickere Edelstahlgehause hat eine hohere Festigkeit.</div>
          </div>
        </div>
      </div>
      <div class="flex flex-tops">
        <div class="flex-item">
          <div class="flex-item-txt-title">Spezifikationen</div>
          <div class="flex-item-uls2">
            <ul class="flex-item-uls-li">
              <li class="flex-item-uls-lis">
                <div class="flex-item-uls-lis-right"><span>Modell: 3-stufige PCP-Handpumpe</span></div>
              </li>
              <li class="flex-item-uls-lis">
                <div class="flex-item-uls-lis-right"><span>Druck: 0-4500 psi (0-30 MPa)</span></div>
              </li>
            </ul>
          </div>
        </div>
      </div>
    </div>
    <div class="content h5Content">
      <img src="https://vevor-goods.vevor.net/product/QQCQB000000000001/pcp-hand-pump-m100-2.jpg">
      <div class="description-title">Duplicate mobile title</div>
      <div class="texts">Mobile duplicate text that should not appear twice.</div>
    </div>
    <div>
      <h3>Luftgewehr-PCP-Pumpe: Hochwertige, robuste Konstruktion fur lange Lebensdauer</h3>
      <p>Es ist eine grossartige Investition fur jeden, der regelmassig PCP-Luftgewehrsysteme verwendet.</p>
    </div>
  </div>
</body></html>
"""


def test_vevor_adapter_parses_description_content_article_layout():
    from projects.seller_workspace.services.ebay.listing.vevor_supplier_layout import render_vevor_supplier_html

    adapted = adapt_vevor_response(
        SimpleNamespace(status_code=200, text=VEVOR_ARTICLE_HTML),
        "https://www.vevor.de/standpumpe-c_11108/4500-psi-luftpumpe-air-pump-pcp-handpumpe-hochdruck-luftgewehre-standpumpe-a-p_010504398285",
    )
    layout = adapted.raw_payload["supplier_layout"]
    types = [block["type"] for block in layout["blocks"]]
    serialized = str(layout)
    html = render_vevor_supplier_html(
        title=adapted.canonical_product.title,
        aspects=(),
        marketplace_id="EBAY_DE",
        layout=layout,
        fallback_description="Es ist eine grossartige Investition fur jeden.",
    )

    assert types[0] == "banner"
    assert layout["blocks"][0]["url"] == "https://vevor-goods.vevor.net/vevor/boutique-banner/pc/de-pc@1x.jpg"
    assert "pcp-hand-pump-a100-1.4.jpg" in serialized
    assert "pcp-hand-pump-m100-1.2.jpg" in serialized
    assert "mobile/de-m@1x.jpg" not in serialized
    assert "Warum VEVOR" not in str(layout)
    assert "fuhrende Marke" not in str(layout)
    assert "Duplicate mobile title" not in str(layout)
    assert "grossartige Investition" not in str(layout)
    assert layout["specs"] == [
        {"name": "Modell", "value": "3-stufige PCP-Handpumpe"},
        {"name": "Druck", "value": "0-4500 psi (0-30 MPa)"},
    ]
    assert "3-stufige Handbugelpumpe" in adapted.raw_payload["supplier_text"]
    assert "4500 psi 3-stufige PCP-Pumpe" in adapted.raw_payload["supplier_text"]
    assert html.index("pcp-hand-pump-m100-1.2.jpg") < html.index("3-stufige Handbugelpumpe")
    assert html.index("3-stufige Handbugelpumpe") < html.index("pcp-hand-pump-m100-2.jpg")
    assert html.index("pcp-hand-pump-m100-2.jpg") < html.index("Hochdruckhandpumpe")
    assert html.index("Hochdruckhandpumpe") < html.index("pcp-hand-pump-m100-3.jpg")
    assert "grossartige Investition" not in html
    assert "Warum VEVOR" not in html
    assert "Duplicate mobile title" not in html
    assert "•" in html
    assert "304 Edelstahl" in html


VEVOR_SECTION_HTML = """
<html><head>
  <meta property="og:title" content="VEVOR Toilettensitzerhoehung">
  <meta property="og:image" content="https://img.vevorstatic.com/seat.jpg">
</head><body>
  <h1>VEVOR Toilettensitzerhoehung</h1>
  <div id="js-DM_at-goodDescInner">
    <div id="js-DM_at-goodDescRich">
      <div class="container">
        <div class="logo">
          <div class="pc-banner">
            <img src="https://vevor-goods.vevor.net/vevor/boutique-banner/pc/de-pc@1x.jpg">
          </div>
          <div class="m-banner">
            <img src="https://vevor-goods.vevor.net/vevor/boutique-banner/mobile/de-m@1x.jpg">
          </div>
        </div>
        <div class="section-title">10 cm Toilettensitzerhoehung: Erleichtern Sie Ihre Notdurft</div>
        <div class="video-section">
          <div class="video-section-img-pc">
            <img src="https://vevor-goods.vevor.net/product/LBSDSJGMTZDW0KLIA/raised-toilet-seat-a100-1.4.jpg">
          </div>
          <div class="video-section-img-m">
            <img src="https://vevor-goods.vevor.net/product/LBSDSJGMTZDW0KLIA/raised-toilet-seat-a100-1.4-m.jpg">
          </div>
          <div class="section-desc">Unser Toilettensitz-Erhoehungsset erhoeht den Toilettensitz um 100 mm.</div>
        </div>
        <div class="section">
          <div class="section-title"></div>
          <div class="section-img">
            <img src="https://vevor-goods.vevor.net/product/LBSDSJGMTZDW0KLIA/raised-toilet-seat-a100-2.2.jpg">
          </div>
          <div class="section-mobile-img">
            <img src="https://vevor-goods.vevor.net/product/LBSDSJGMTZDW0KLIA/raised-toilet-seat-a100-2.2-m.jpg">
          </div>
          <div class="section-desc">Dieser WC-Sitz wird ueber dem WC-Sitzdeckel montiert.</div>
        </div>
        <div class="section">
          <div class="section-img">
            <img src="https://vevor-goods.vevor.net/product/LBSDSJGMTZDW0KLIA/raised-toilet-seat-a100-2.3.jpg">
          </div>
          <div class="section-mobile-img">
            <img src="https://vevor-goods.vevor.net/product/LBSDSJGMTZDW0KLIA/raised-toilet-seat-a100-2.3-m.jpg">
          </div>
          <div class="section-desc">Wir verwenden hochfestes PP-Material.</div>
        </div>
      </div>
    </div>
    <div>
      <h3>Erhoehter Toilettensitz fuer mehr Komfort und Sicherheit</h3>
      <p>Der erhoehte Toilettensitz von VEVOR wurde fuer mehr Komfort und Sicherheit entwickelt.</p>
    </div>
  </div>
</body></html>
"""


def test_vevor_adapter_parses_container_section_layout():
    from projects.seller_workspace.services.ebay.listing.vevor_supplier_layout import render_vevor_supplier_html

    adapted = adapt_vevor_response(
        SimpleNamespace(status_code=200, text=VEVOR_SECTION_HTML),
        "https://www.vevor.de/toilettensicherheitsrahmen-schienen-c_12539/vevor-toilettensitzerhoehung-10-2-cm-erhoeht-136-kg-universelle-toilettenerhoehung-fuer-senioren-p_010436386494",
    )
    layout = adapted.raw_payload["supplier_layout"]
    serialized = str(layout)
    html = render_vevor_supplier_html(
        title=adapted.canonical_product.title,
        aspects=(),
        marketplace_id="EBAY_DE",
        layout=layout,
        fallback_description="Der erhoehte Toilettensitz von VEVOR wurde fuer mehr Komfort und Sicherheit entwickelt.",
    )

    assert layout["blocks"][0]["type"] == "banner"
    assert "raised-toilet-seat-a100-1.4.jpg" in serialized
    assert "raised-toilet-seat-a100-2.2.jpg" in serialized
    assert "a100-1.4-m.jpg" not in serialized
    assert "a100-2.2-m.jpg" not in serialized
    assert "mobile/de-m@1x.jpg" not in serialized
    assert "Erhoehter Toilettensitz fuer mehr Komfort" not in serialized
    assert "10 cm Toilettensitzerhoehung" in adapted.raw_payload["supplier_text"]
    assert "100 mm" in adapted.raw_payload["supplier_text"]
    assert html.index("a100-1.4.jpg") < html.index("100 mm")
    assert html.index("100 mm") < html.index("a100-2.2.jpg")
    assert html.index("a100-2.2.jpg") < html.index("WC-Sitzdeckel")
    assert html.index("WC-Sitzdeckel") < html.index("a100-2.3.jpg")
    assert "fuer mehr Komfort und Sicherheit entwickelt" not in html
