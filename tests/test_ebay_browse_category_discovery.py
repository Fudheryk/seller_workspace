from projects.seller_workspace.services.ebay.listing.models import CanonicalProduct
from projects.seller_workspace.services.ebay.taxonomy.browse_category_discovery import (
    BROWSE_API_PATH,
    BrowseCategoryDiscovery,
    EbayBrowseClient,
    EbayBrowseCategoryDiscovery,
    _parse_discovery,
)


class Client:
    def __init__(self, payloads):
        self.payloads = list(payloads)
        self.calls = []

    def search_categories(self, marketplace_id, *, query=None, gtin=None):
        self.calls.append((marketplace_id, query, gtin))
        return self.payloads.pop(0)


def test_browse_client_sends_marketplace_header_and_refinement_request():
    class Rest:
        def __init__(self):
            self.call = None

        def get_json(self, path, *, params=None, marketplace_id=None):
            self.call = (path, params, marketplace_id)
            return {"total": 0}

    rest = Rest()
    payload = EbayBrowseClient(rest).search_categories(
        "EBAY_DE", query="Magnetbohrmaschine"
    )

    assert payload == {"total": 0}
    assert rest.call == (
        BROWSE_API_PATH,
        {
            "limit": 200,
            "fieldgroups": "MATCHING_ITEMS",
            "q": "Magnetbohrmaschine",
        },
        "EBAY_DE",
    )


def _source(**facts):
    return CanonicalProduct(
        source_type="vevor",
        source_id="010904111138",
        source_url="https://www.vevor.de/example-p_010904111138",
        title="VEVOR Tragbares Sägewerk 355-914mm Kettensägenmühle",
        description="Portable chainsaw mill.",
        facts={"brand": "VEVOR", "mpn": "LJZJDGTZLMDGKKEY3V0", **facts},
        images=(),
    )


def _payload(category_id="85915", category_name="Kettensägen-Ersatzteile"):
    return {
        "total": 8,
        "itemSummaries": [
            {
                "categories": [
                    {"categoryId": category_id, "categoryName": category_name}
                ]
            },
            {
                "categories": [
                    {"categoryId": category_id, "categoryName": category_name}
                ]
            },
        ],
        "refinement": {
            "dominantCategory": {
                "categoryId": category_id,
                "categoryName": category_name,
            }
        },
    }


def test_discovers_dominant_category_by_brand_and_mpn_then_reuses_cache(tmp_path):
    client = Client([_payload()])
    discovery = EbayBrowseCategoryDiscovery(
        tmp_path / "browse.db", client, clock=lambda: 100
    )

    first = discovery.discover("EBAY_DE", _source())
    second = discovery.discover("EBAY_DE", _source())

    assert first is not None
    assert first.query_kind == "mpn"
    assert first.query == "VEVOR LJZJDGTZLMDGKKEY3V0"
    assert first.categories[0].category_id == "85915"
    assert first.result_count == 8
    assert second is not None and second.cached is True
    assert client.calls == [
        ("EBAY_DE", "VEVOR LJZJDGTZLMDGKKEY3V0", None)
    ]


def test_empty_mpn_search_falls_back_to_product_type(tmp_path):
    client = Client([{"total": 0, "itemSummaries": []}, _payload("42226", "Kettensägen")])
    discovery = EbayBrowseCategoryDiscovery(
        tmp_path / "browse.db", client, clock=lambda: 100
    )

    result = discovery.discover(
        "EBAY_DE", _source(product_type="Kettensäge Sägewerke")
    )

    assert result is not None
    assert result.query_kind == "product_type"
    assert result.categories[0].category_id == "42226"
    assert client.calls == [
        ("EBAY_DE", "VEVOR LJZJDGTZLMDGKKEY3V0", None),
        ("EBAY_DE", "Kettensäge Sägewerke", None),
    ]


def test_gtin_is_preferred_and_sent_as_structured_filter(tmp_path):
    client = Client([_payload()])
    discovery = EbayBrowseCategoryDiscovery(tmp_path / "browse.db", client)

    result = discovery.discover("EBAY_DE", _source(ean="0840349902425"))

    assert result is not None and result.query_kind == "gtin"
    assert client.calls == [("EBAY_DE", None, "0840349902425")]


def test_empty_categories_fall_back_to_leaf_category_ids():
    result = _parse_discovery(
        "EBAY_FR",
        "product_type",
        "fil électrique pour clôtures",
        {
            "total": 133,
            "itemSummaries": [
                {"categories": [], "leafCategoryIds": ["157815"]},
                {"categories": [], "leafCategoryIds": ["157815"]},
            ],
            "refinement": {"dominantCategoryId": "157815"},
        },
        cached=False,
    )

    assert result.result_count == 133
    assert result.categories[0].category_id == "157815"
    assert result.categories[0].matching_items == 4


def test_category_refinements_are_parsed_without_matching_items():
    result = _parse_discovery(
        "EBAY_FR",
        "product_type",
        "fil électrique pour clôtures",
        {
            "total": 135,
            "refinement": {
                "dominantCategoryId": "157815",
                "categoryDistributions": [
                    {
                        "categoryId": "157815",
                        "categoryName": "Clôtures électriques",
                        "matchCount": 91,
                    },
                    {
                        "categoryId": "183431",
                        "categoryName": "Clôture électrique : câbles",
                        "matchCount": 32,
                    },
                ],
            },
        },
        cached=False,
    )

    assert result.result_count == 135
    assert [item.category_id for item in result.categories] == ["157815", "183431"]
    assert result.categories[0].name == "Clôtures électriques"


def test_item_hierarchy_counts_only_leaf_categories():
    result = _parse_discovery(
        "EBAY_FR",
        "product_type",
        "fil électrique pour clôtures",
        {
            "total": 1,
            "itemSummaries": [
                {
                    "categories": [
                        {"categoryId": "12576", "categoryName": "Équipements professionnels"},
                        {"categoryId": "11748", "categoryName": "Agriculture"},
                        {"categoryId": "121560", "categoryName": "Elevage, fourrage"},
                    ],
                    "leafCategoryIds": ["121560"],
                }
            ],
        },
        cached=False,
    )

    assert [item.category_id for item in result.categories] == ["121560"]


def test_positive_result_without_decoded_categories_is_not_cached(tmp_path):
    discovery = EbayBrowseCategoryDiscovery(
        tmp_path / "browse.db", Client([]), clock=lambda: 100
    )
    discovery._save(
        BrowseCategoryDiscovery(
            "EBAY_FR",
            "product_type",
            "fil électrique pour clôtures",
            133,
            (),
            False,
        )
    )

    assert (
        discovery._cached(
            "EBAY_FR", "product_type", "fil électrique pour clôtures"
        )
        is None
    )
