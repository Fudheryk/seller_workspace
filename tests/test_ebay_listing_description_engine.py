from dataclasses import replace

import pytest

from projects.seller_workspace.services.ebay.listing.description_engine import (
    INVENTORY_ITEM_DESCRIPTION_MAX_LENGTH,
    description_template_prompt_addendum,
    render_ebay_description,
    render_inventory_item_description,
)
from projects.seller_workspace.services.ebay.listing.models import (
    AspectProposal,
    CanonicalProduct,
    CategoryCandidate,
    ListingContractError,
    ListingPreparationRequest,
    ListingProposal,
)
from projects.seller_workspace.services.ebay.listing.validator import ListingValidationError, validate_listing_proposal


def _proposal(**overrides):
    images = overrides.pop(
        "images",
        (
            "https://example.test/a.jpg",
            "https://example.test/b.jpg",
            "https://example.test/c.jpg",
        ),
    )
    return ListingProposal(
        title=overrides.get("title", "Fan <quiet>"),
        description=overrides.get("description", "Quiet & efficient\nFor indoor use"),
        aspects=overrides.get(
            "aspects",
            (
                AspectProposal("Brand", "ACME & Co", "ACME"),
                AspectProposal("MPN", None, None),
            ),
        ),
        images=images,
        primary_image=overrides.get("primary_image", images[0]),
    )


def _request(template="none", images=None):
    images = images or ("https://example.test/a.jpg",)
    source = CanonicalProduct("amazon", "ASIN", None, "Fan", "Quiet", {}, images)
    return ListingPreparationRequest(
        "EBAY_GB",
        source,
        CategoryCandidate("123", "Fans", ("Fans",), True),
        (),
        description_template=template,
    )


def test_description_engine_owns_html_and_escapes_llm_text():
    html = render_ebay_description(_proposal(images=("https://example.test/image.jpg",)))

    assert "Fan &lt;quiet&gt;" in html
    assert "<p>Quiet &amp; efficient</p>" in html
    assert "ACME &amp; Co" in html
    assert "<strong>" not in html
    assert "MPN" not in html
    assert "<img" not in html


def test_description_engine_rejects_unknown_template():
    with pytest.raises(ListingContractError, match="unsupported"):
        render_ebay_description(_proposal(), template_name="seller_custom")


def test_story_template_interleaves_tagged_images_and_appends_unused():
    html = render_ebay_description(
        _proposal(description="Le tapis qui donne envie.\n{{IMAGE:1}}\nFacile à vivre.\n{{IMAGE:2}}"),
        template_name="story_v1",
    )

    assert "linear-gradient(135deg,#16324f" in html
    assert "<p>Le tapis qui donne envie.</p>" in html
    assert html.index("https://example.test/a.jpg") < html.index("Facile à vivre")
    assert html.index("Facile à vivre") < html.index("https://example.test/b.jpg")
    assert "https://example.test/c.jpg" in html
    assert "{{IMAGE:" not in html


def test_hero_template_uses_first_tagged_image_as_hero():
    html = render_ebay_description(
        _proposal(description="{{IMAGE:1}}\nUn tapis qui donne envie.\n{{IMAGE:2}}"),
        template_name="hero_v1",
    )

    assert "linear-gradient(135deg,#111111" in html
    assert "margin:0 0 20px" in html
    assert html.index("https://example.test/a.jpg") < html.index("Un tapis qui donne envie")
    assert "https://example.test/c.jpg" in html


def test_mosaic_gallery_takes_three_photos_and_leaves_later_slots():
    images = (
        "https://example.test/a.jpg",
        "https://example.test/b.jpg",
        "https://example.test/c.jpg",
        "https://example.test/d.jpg",
    )
    html = render_ebay_description(
        _proposal(
            description="Choisissez ce tapis.\n{{GALLERY}}\nLe détail du tissage.\n{{IMAGE:4}}",
            images=images,
        ),
        template_name="mosaic_v1",
    )

    assert "linear-gradient(135deg,#7a4e12" in html
    assert "<table" in html
    assert "height:auto" in html
    assert "object-fit:contain" in html
    assert "object-fit:cover" not in html
    assert "height:200px" not in html
    assert html.index("https://example.test/a.jpg") < html.index("Le détail du tissage")
    assert html.index("Le détail du tissage") < html.index("https://example.test/d.jpg")
    assert "{{GALLERY}}" not in html


def test_showcase_template_uses_full_bleed_banner_and_skips_image_1_slot():
    html = render_ebay_description(
        _proposal(description="{{IMAGE:1}}\nUn tapis qui donne envie.\n{{IMAGE:2}}"),
        template_name="showcase_v1",
    )

    assert "max-width:900px" in html
    assert "width:100%;max-height:1200px;object-fit:contain" in html
    assert "height:auto" in html
    assert "max-height:420px" not in html
    assert "object-fit:cover" not in html
    assert html.count("https://example.test/a.jpg") == 1
    assert html.index("https://example.test/a.jpg") < html.index("Un tapis qui donne envie")
    assert html.index("Un tapis qui donne envie") < html.index("https://example.test/b.jpg")
    assert "https://example.test/c.jpg" in html
    assert "{{IMAGE:" not in html
    assert "<video" not in html


def test_showcase_template_uses_source_mp4_as_banner_when_present():
    html = render_ebay_description(
        _proposal(description="{{IMAGE:1}}\nUn tapis qui donne envie.\n{{IMAGE:2}}"),
        template_name="showcase_v1",
        video_urls=(
            "https://cdn.example.test/clip.m3u8",
            "https://cdn.example.test/hero.mp4",
        ),
    )

    assert html.index("<video") < html.index("Un tapis qui donne envie")
    assert 'src="https://cdn.example.test/hero.mp4"' in html
    assert "https://cdn.example.test/clip.m3u8" not in html
    assert 'poster="https://example.test/a.jpg"' in html
    assert html.count("https://example.test/a.jpg") == 1
    assert "<img" in html
    assert html.index("https://example.test/b.jpg") > html.index("Un tapis qui donne envie")


def test_showcase_template_keeps_image_banner_when_video_is_not_mp4():
    html = render_ebay_description(
        _proposal(description="Un tapis qui donne envie."),
        template_name="showcase_v1",
        video_urls=("https://cdn.example.test/clip.m3u8",),
    )

    assert "<video" not in html
    assert 'src="https://example.test/a.jpg"' in html


def test_visual_templates_insert_uploaded_urls_not_source_urls():
    html = render_ebay_description(
        _proposal(description="{{IMAGE:1}}\nEnvie d'acheter."),
        template_name="hero_v1",
        image_urls=("https://i.ebayimg.com/uploaded.jpg",),
    )

    assert "https://i.ebayimg.com/uploaded.jpg" in html
    assert "example.test" not in html


def test_description_images_use_ebay_full_size_cdn_url():
    html = render_ebay_description(
        _proposal(description="{{IMAGE:1}}", images=("https://i.ebayimg.com/images/g/abc/s-l500.jpg",)),
        template_name="story_v1",
        image_urls=("https://i.ebayimg.com/images/g/abc/s-l500.jpg",),
    )

    assert "s-l1600.jpg" in html
    assert "s-l500.jpg" not in html
    assert "object-fit:cover" not in html


def test_validator_rejects_image_slots_when_no_template_selected():
    images = ("https://example.test/a.jpg",)
    proposal = ListingProposal("Fan", "See {{IMAGE:1}}", (), images, images[0])

    with pytest.raises(ListingValidationError) as exc_info:
        validate_listing_proposal(_request("none", images), proposal)

    assert "description_image_slots_forbidden" in {issue.code for issue in exc_info.value.issues}


def test_validator_allows_image_slots_for_visual_templates():
    images = ("https://example.test/a.jpg",)
    proposal = ListingProposal("Fan", "See {{IMAGE:1}}", (), images, images[0])

    validate_listing_proposal(_request("story_v1", images), proposal)


def test_validator_allows_image_slots_for_aliexpress_supplier_template():
    images = ("https://example.test/a.jpg",)
    proposal = ListingProposal("Fan", "See {{IMAGE:1}}", (), images, images[0])

    validate_listing_proposal(_request("aliexpress_homelinetool_v1", images), proposal)


@pytest.mark.parametrize("description", ["<p>Formatted</p>", "# Formatted heading", "```html"])
def test_validator_rejects_llm_owned_description_formatting(description):
    image = "https://example.test/image.jpg"
    proposal = ListingProposal("Fan", description, (), (image,), image)

    with pytest.raises(ListingValidationError) as exc_info:
        validate_listing_proposal(_request(), replace(proposal, description=description))

    assert "description_formatting_forbidden" in {issue.code for issue in exc_info.value.issues}


def test_prompt_addendum_asks_for_sales_copy_and_image_tokens():
    addendum = description_template_prompt_addendum("story_v1", "EBAY_DE", 3)

    assert "DESCRIPTION TEMPLATE OVERRIDE (story_v1)" in addendum
    assert "{{IMAGE:1}}" in addendum
    assert "{{IMAGE:3}}" in addendum
    assert "German" in addendum
    assert description_template_prompt_addendum("none", "EBAY_FR", 2) == ""


def test_showcase_prompt_addendum_asks_not_to_emit_banner_slot():
    addendum = description_template_prompt_addendum("showcase_v1", "EBAY_DE", 3)

    assert "DESCRIPTION TEMPLATE OVERRIDE (showcase_v1)" in addendum
    assert "Do not emit {{IMAGE:1}}" in addendum
    assert "source MP4" in addendum
    assert "{{IMAGE:2}}" in addendum
    assert "{{GALLERY}}" not in addendum


def test_vevor_supplier_template_copies_layout_and_ignores_llm_slots():
    layout = {
        "kind": "vevor_supplier_v1",
        "specs": [{"name": "Batterie", "value": "12 V/8 Ah"}],
        "blocks": [
            {"type": "banner", "url": "https://vevor-goods.vevor.net/banner.jpg"},
            {
                "type": "video",
                "src": "https://bmp-prm.vevor.com/small/hero.mp4",
                "poster": "https://bmp-prm.vevor.com/poster.jpg",
                "caption": "Fini le pompage.",
            },
            {
                "type": "slides",
                "items": [
                    {"label": "8 Buses", "url": "https://vevor-goods.vevor.net/slide-a.jpg"},
                    {"label": "2 Baguettes", "url": "https://vevor-goods.vevor.net/slide-b.jpg"},
                ],
            },
            {"type": "heading", "text": "Pulverisation continue"},
            {"type": "paragraph", "text": "Le pulverisateur elimine le pompage manuel."},
        ],
    }
    html = render_ebay_description(
        _proposal(description="{{IMAGE:1}}\nTexte LLM ignore."),
        template_name="vevor_supplier_v1",
        marketplace_id="EBAY_FR",
        supplier_layout=layout,
    )

    assert 'src="https://vevor-goods.vevor.net/banner.jpg"' in html
    assert html.index("banner.jpg") < html.index("<video")
    assert 'src="https://bmp-prm.vevor.com/small/hero.mp4"' in html
    assert "8 Buses" in html
    assert "border-radius:23px" in html
    assert html.index("8 Buses") < html.index("slide-a.jpg")
    assert html.index("slide-a.jpg") < html.index("slide-b.jpg")
    assert "Pulverisation continue" in html
    assert "Le pulverisateur elimine le pompage manuel." in html
    assert "12 V/8 Ah" in html
    assert "letter-spacing:.14em;\">VEVOR</div>" in html
    assert "{{IMAGE:1}}" not in html
    assert "Texte LLM ignore." not in html
    assert "input" not in html
    assert "<script" not in html
    assert "newsletter" not in html


def test_vevor_supplier_prompt_asks_for_fallback_copy_without_image_slots():
    addendum = description_template_prompt_addendum("vevor_supplier_v1", "EBAY_FR", 3)

    assert "DESCRIPTION TEMPLATE OVERRIDE (vevor_supplier_v1)" in addendum
    assert "fallback" in addendum
    assert "{{IMAGE:1}}" not in addendum
    assert "{{GALLERY}}" not in addendum


def test_amazon_homely_template_copies_aplus_and_homely_chrome():
    layout = {
        "kind": "amazon_homely_v1",
        "specs": [{"name": "Marque", "value": "edihome"}],
        "blocks": [
            {
                "type": "image",
                "url": "https://m.media-amazon.com/images/S/aplus-media-library-service-media/hero.jpg",
            },
            {"type": "heading", "text": "Conservez vos aliments de la meilleure façon"},
            {"type": "paragraph", "text": "Gardez vos aliments frais."},
            {"type": "bullets", "items": ["Sans BPA", "100% étanche"], "titled": True},
        ],
    }
    html = render_ebay_description(
        _proposal(description="{{IMAGE:1}}\nTexte LLM ignore."),
        template_name="amazon_homely_v1",
        marketplace_id="EBAY_FR",
        video_urls=("https://m.media-amazon.com/images/S/al-eu/demo.mp4/productVideoOptimized.mp4",),
        supplier_layout=layout,
    )

    assert html.index("homely") < html.index("<video")
    assert html.index("<video") < html.index("hero.jpg")
    assert "Conservez vos aliments de la meilleure façon" in html
    assert "Gardez vos aliments frais." in html
    assert "Sans BPA" in html
    assert "#3C4B57" in html
    assert "Outils et solutions pour la maison." in html
    assert "{{IMAGE:1}}" not in html
    assert "Texte LLM ignore." not in html
    assert "<script" not in html


def test_amazon_homely_skips_storefront_mp4_in_header():
    html = render_ebay_description(
        _proposal(description="Gardez vos aliments frais."),
        template_name="amazon_homely_v1",
        marketplace_id="EBAY_FR",
        video_urls=("https://www.amazon.fr/v1/reviews/clip.mp4",),
    )

    assert "<video" not in html
    assert "clip.mp4" not in html
    assert "homely" in html


def test_amazon_homely_prompt_asks_for_fallback_copy_without_image_slots():
    addendum = description_template_prompt_addendum("amazon_homely_v1", "EBAY_FR", 3)

    assert "DESCRIPTION TEMPLATE OVERRIDE (amazon_homely_v1)" in addendum
    assert "fallback" in addendum
    assert "{{IMAGE:1}}" not in addendum


def test_supplier_description_template_follows_source_type():
    from projects.seller_workspace.services.ebay.listing.description_engine import supplier_description_template_for_source

    assert supplier_description_template_for_source("vevor") == "vevor_supplier_v1"
    assert supplier_description_template_for_source("amazon") == "amazon_homely_v1"
    assert supplier_description_template_for_source("other") is None


def test_vevor_supplier_falls_back_to_source_video_and_llm_copy_without_layout():
    html = render_ebay_description(
        _proposal(description="Repli factuel."),
        template_name="vevor_supplier_v1",
        marketplace_id="EBAY_DE",
        video_urls=("https://cdn.example.test/hero.mp4",),
    )

    assert 'src="https://cdn.example.test/hero.mp4"' in html
    assert "Repli factuel." in html
    assert "Ausrüstung für Haus, Werkstatt und Baustelle." in html
    assert "VEVOR" in html
    assert "https://example.test/a.jpg" in html


def test_vevor_supplier_skips_storefront_review_video_in_header():
    html = render_ebay_description(
        _proposal(description="Moteur en cuivre puissant."),
        template_name="vevor_supplier_v1",
        marketplace_id="EBAY_FR",
        video_urls=(
            "https://www.vevor.fr/ponceuse-girafe-electrique-c_11011/upload/vevor/review_video/20221122/A01.mp4",
        ),
    )

    assert "<video" not in html
    assert "review_video" not in html
    assert "Moteur en cuivre puissant." in html
    assert "https://example.test/a.jpg" in html


def test_vevor_supplier_interleaves_gallery_when_layout_has_no_photos():
    layout = {
        "kind": "vevor_supplier_v1",
        "specs": [{"name": "Modele", "value": "ZG-C"}],
        "blocks": [
            {"type": "heading", "text": "Airbags puissants"},
            {"type": "paragraph", "text": "Leve sans abimer."},
            {"type": "heading", "text": "Poignee reglable"},
            {"type": "paragraph", "text": "Confort de levage."},
        ],
    }
    html = render_ebay_description(
        _proposal(
            description="Texte LLM ignore.",
            images=(
                "https://img.vevorstatic.com/fr/SKU/original_img-v4/jack-1.jpg",
                "https://img.vevorstatic.com/fr/SKU/original_img-v4/jack-2.jpg",
                "https://img.vevorstatic.com/fr/SKU/original_img-v4/jack-3.jpg",
            ),
        ),
        template_name="vevor_supplier_v1",
        marketplace_id="EBAY_FR",
        supplier_layout=layout,
        image_urls=(
            "https://i.ebayimg.com/images/g/abc/s-l500.jpg",
            "https://i.ebayimg.com/images/g/def/s-l500.jpg",
        ),
    )

    assert "Airbags puissants" in html
    assert "original_img-v4/jack-1.jpg" in html
    assert "original_img-v4/jack-2.jpg" in html
    assert "original_img-v4/jack-3.jpg" in html
    assert html.index("Airbags puissants") < html.index("jack-1.jpg")
    assert html.index("jack-1.jpg") < html.index("Poignee reglable")
    assert html.index("Poignee reglable") < html.index("jack-2.jpg")
    assert "s-l500" not in html
    assert "i.ebayimg.com" not in html
    assert "Texte LLM ignore." not in html


def test_validator_rejects_image_slots_for_vevor_supplier_template():
    images = ("https://example.test/a.jpg",)
    proposal = ListingProposal("Fan", "See {{IMAGE:1}}", (), images, images[0])

    with pytest.raises(ListingValidationError) as exc_info:
        validate_listing_proposal(_request("vevor_supplier_v1", images), proposal)

    assert "description_image_slots_forbidden" in {issue.code for issue in exc_info.value.issues}


def test_aspects_heading_follows_marketplace_locale():
    de = render_ebay_description(_proposal(), marketplace_id="EBAY_DE")
    gb = render_ebay_description(_proposal(), marketplace_id="EBAY_GB")
    fallback = render_ebay_description(_proposal())

    assert "Eigenschaften" in de
    assert "Item specifics" in gb
    assert "Caractéristiques" in fallback


def test_inventory_item_description_stays_within_ebay_limit():
    html = render_inventory_item_description(
        _proposal(description=("Very long sales copy. {{IMAGE:1}}\n" + ("Spec line\n" * 400)))
    )

    assert 1 <= len(html) <= INVENTORY_ITEM_DESCRIPTION_MAX_LENGTH
    assert "{{IMAGE:1}}" not in html
    assert "<img" not in html
