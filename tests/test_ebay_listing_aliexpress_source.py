from types import SimpleNamespace

import pytest

from projects.seller_workspace.services.ebay.listing.aliexpress_homelinetool_layout import (
    render_aliexpress_homelinetool_html,
)
from projects.seller_workspace.services.ebay.listing.aliexpress_source import (
    adapt_aliexpress_response,
    canonicalize_aliexpress_product_url,
)
from projects.seller_workspace.services.ebay.listing.description_engine import (
    render_ebay_description,
    supplier_description_template_for_source,
    uses_description_image_slots,
)
from projects.seller_workspace.services.ebay.listing.models import AspectProposal, ListingContractError, ListingProposal
from projects.seller_workspace.services.ebay.listing.source_adapters.registry import resolve_source_adapter


ALIEXPRESS_HTML = """
<html style="--color-brand-primary:#D3031C" lang="de"><head>
  <link rel="canonical" href="https://de.aliexpress.com/item/1005008677540190.html">
  <meta property="product:price:amount" content="299,99">
  <meta property="product:price:currency" content="EUR">
</head><body>
  <h1 data-pl="product-title">MERACH Heimtrainer S26B2</h1>
  <div class="specification--line--IXeRJI7">
    <div class="specification--prop--Jh28bKu">
      <div class="specification--title--SfH3sA8">Markenname</div>
      <div class="specification--desc--Dxx6W0W">MERACH</div>
    </div>
  </div>
  <ul class="seo-sellpoints--sellerPoint--RcmFO_y">
    <li><pre><strong>Leises magnetisches Widerstandsrad</strong> Nahezu geräuscharmes Training.</pre></li>
    <li style="display:none"><pre><strong>Leichter Transport aus Deutschland</strong> Paketgewicht 31,0 kg.</pre></li>
  </ul>
  <script>window.detail={"imagePathList":[
    "https://ae-pic-a1.aliexpress-media.com/kf/main.jpg",
    "https://ae-pic-a1.aliexpress-media.com/kf/side.jpg"
  ],"videoUrl":"https://video.example.test/product.mp4"};</script>
</body></html>
"""


def test_aliexpress_adapter_extracts_original_gallery_sell_points_and_no_video():
    adapted = adapt_aliexpress_response(
        SimpleNamespace(status_code=200, text=ALIEXPRESS_HTML),
        "https://de.aliexpress.com/item/1005008677540190.html?spm=tracking",
    )

    product = adapted.canonical_product
    assert product.source_type == "aliexpress"
    assert product.source_id == "1005008677540190"
    assert product.source_url == "https://de.aliexpress.com/item/1005008677540190.html"
    assert product.title == "MERACH Heimtrainer S26B2"
    assert product.images == (
        "https://ae-pic-a1.aliexpress-media.com/kf/main.jpg",
        "https://ae-pic-a1.aliexpress-media.com/kf/side.jpg",
    )
    assert product.videos == ()
    assert product.facts["Markenname"] == "MERACH"
    assert "Leises magnetisches Widerstandsrad" in product.description
    assert "Leichter Transport aus Deutschland" in product.description
    assert adapted.raw_payload["source_price"] == 299.99
    assert adapted.raw_payload["source_currency"] == "EUR"
    assert adapted.raw_payload["supplier_layout"]["kind"] == "aliexpress_homelinetool_v1"


def test_aliexpress_homelinetool_renderer_has_brand_header_footer_and_images():
    adapted = adapt_aliexpress_response(
        SimpleNamespace(status_code=200, text=ALIEXPRESS_HTML),
        "https://de.aliexpress.com/item/1005008677540190.html",
    )
    html = render_aliexpress_homelinetool_html(
        title=adapted.canonical_product.title,
        aspects=(AspectProposal("Marke", "MERACH", "MERACH"),),
        marketplace_id="EBAY_DE",
        fallback_images=adapted.canonical_product.images,
        layout=adapted.raw_payload["supplier_layout"],
    )

    assert html.count("HOMELYTOOL") == 2
    assert "#D3031C" in html
    assert "Produktvorteile" in html
    assert "Produktspezifikation" in html
    assert "main.jpg" in html and "side.jpg" in html
    assert "<video" not in html

    proposal = ListingProposal(
        title=adapted.canonical_product.title,
        description="Fallback",
        aspects=(AspectProposal("Marke", "MERACH", "MERACH"),),
        images=adapted.canonical_product.images,
        primary_image=adapted.canonical_product.images[0],
    )
    assert supplier_description_template_for_source("aliexpress") == "aliexpress_homelinetool_v1"
    assert uses_description_image_slots("aliexpress_homelinetool_v1") is True
    rendered = render_ebay_description(
        proposal,
        template_name="aliexpress_homelinetool_v1",
        marketplace_id="EBAY_DE",
        supplier_layout=adapted.raw_payload["supplier_layout"],
    )
    assert "HOMELYTOOL" in rendered
    assert "product.mp4" not in rendered


def test_aliexpress_url_requires_https_item_identity():
    provider, adapter = resolve_source_adapter(
        "https://de.aliexpress.com/item/1005008677540190.html"
    )
    assert provider.provider_id == "aliexpress"
    assert adapter.provider_id == "aliexpress"
    with pytest.raises(ListingContractError):
        canonicalize_aliexpress_product_url("http://de.aliexpress.com/item/1005008677540190.html")
    with pytest.raises(ListingContractError):
        canonicalize_aliexpress_product_url("https://de.aliexpress.com/category/fitness.html")
