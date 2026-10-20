from projects.seller_workspace.services.ebay.listing.marketing_client import (
    MARKETING_SCOPE,
    ZERO_STOCK_BASIS_WARNING,
    EbayMarketingClient,
    align_promoted_listing_rate,
    campaign_warning_after_publish,
    enroll_listing_in_general_campaign,
)


class Response:
    def __init__(self, status_code, payload=None, content=None, headers=None):
        self.status_code = status_code
        self.payload = payload or {}
        if content is not None:
            self.content = content
        elif payload:
            self.content = b"json"
        elif status_code in {201, 204}:
            self.content = b""
        else:
            self.content = b"json"
        self.headers = headers or {}

    def json(self):
        return self.payload


class Session:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def _call(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return self.responses.pop(0)

    def get(self, url, **kwargs):
        return self._call("GET", url, **kwargs)

    def post(self, url, **kwargs):
        return self._call("POST", url, **kwargs)


def test_align_promoted_listing_rate_updates_the_cost_per_sale_bid():
    updated = []

    class Client:
        def find_campaigns_for_listing(self, listing_id, marketplace_id, sku=""):
            return (
                {"campaignId": "camp-1", "fundingStrategy": {"fundingModel": "COST_PER_SALE"}},
                {"campaignId": "camp-cpc", "fundingStrategy": {"fundingModel": "COST_PER_CLICK"}},
            )

        def update_ad_bid(self, campaign_id, listing_id, marketplace_id, bid_percentage):
            updated.append((campaign_id, listing_id, bid_percentage))

    calls = align_promoted_listing_rate(Client(), "111", "EBAY_FR", "2.0")

    assert calls == 2
    assert updated == [("camp-1", "111", "2.0")]


def test_enroll_skips_when_marketing_scope_is_missing():
    enrollment = enroll_listing_in_general_campaign(
        lambda force: "token",
        listing_id="395678371750",
        marketplace_id="EBAY_FR",
        bid_percentage="2.0",
        scopes="https://api.ebay.com/oauth/api_scope/sell.inventory",
    )

    assert enrollment.enrolled is False
    assert "sell.marketing" in enrollment.warning


def test_enroll_reuses_running_general_campaign_and_creates_ad():
    session = Session(
        [
            Response(
                200,
                {
                    "total": 1,
                    "campaigns": [
                        {
                            "campaignId": "camp-1",
                            "campaignName": "Campagne générale EBAY_FR",
                            "marketplaceId": "EBAY_FR",
                            "fundingStrategy": {"fundingModel": "COST_PER_SALE"},
                        }
                    ],
                },
            ),
            Response(201),
        ]
    )

    enrollment = enroll_listing_in_general_campaign(
        lambda force: "token",
        listing_id="395678371750",
        marketplace_id="EBAY_FR",
        bid_percentage="2.5",
        scopes=MARKETING_SCOPE,
        client=EbayMarketingClient(lambda force: "token", base_url="https://api.example", session=session),
    )

    assert enrollment.enrolled is True
    assert enrollment.campaign_id == "camp-1"
    assert enrollment.warning == ""
    assert session.calls[0][1].endswith("/sell/marketing/v1/ad_campaign")
    assert session.calls[0][2]["params"]["funding_strategy"] == "COST_PER_SALE"
    assert session.calls[1][1].endswith("/ad_campaign/camp-1/ad")
    assert session.calls[1][2]["json"] == {"listingId": "395678371750", "bidPercentage": "2.5"}


def test_enroll_creates_a_general_campaign_when_none_is_running():
    session = Session(
        [
            Response(200, {"total": 0, "campaigns": []}),
            Response(
                201,
                headers={"Location": "https://api.example/sell/marketing/v1/ad_campaign/camp-new"},
            ),
            Response(201),
        ]
    )

    enrollment = enroll_listing_in_general_campaign(
        lambda force: "token",
        listing_id="398339327597",
        marketplace_id="EBAY_FR",
        bid_percentage=None,
        scopes=MARKETING_SCOPE,
        client=EbayMarketingClient(lambda force: "token", base_url="https://api.example", session=session),
    )

    assert enrollment.enrolled is True
    assert enrollment.campaign_id == "camp-new"
    created = session.calls[1][2]["json"]
    assert created["campaignName"] == "Campagne générale EBAY_FR"
    assert created["fundingStrategy"] == {
        "fundingModel": "COST_PER_SALE",
        "bidPercentage": "2.0",
    }
    assert created["marketplaceId"] == "EBAY_FR"


def test_enroll_updates_bid_when_listing_is_already_in_general_campaign():
    session = Session(
        [
            Response(
                200,
                {
                    "total": 1,
                    "campaigns": [
                        {
                            "campaignId": "camp-1",
                            "campaignName": "Campagne générale EBAY_FR",
                            "marketplaceId": "EBAY_FR",
                            "fundingStrategy": {"fundingModel": "COST_PER_SALE"},
                        }
                    ],
                },
            ),
            Response(
                409,
                {"errors": [{"errorId": 35015, "message": "Listing is already in the campaign"}]},
            ),
            Response(
                200,
                {
                    "campaigns": [
                        {
                            "campaignId": "camp-1",
                            "campaignName": "Campagne générale EBAY_FR",
                        }
                    ]
                },
            ),
            Response(200),
        ]
    )

    enrollment = enroll_listing_in_general_campaign(
        lambda force: "token",
        listing_id="395678371750",
        marketplace_id="EBAY_FR",
        bid_percentage="2.0",
        scopes=MARKETING_SCOPE,
        client=EbayMarketingClient(lambda force: "token", base_url="https://api.example", session=session),
    )

    assert enrollment.enrolled is True
    assert enrollment.warning == ""
    assert session.calls[2][1].endswith("/ad_campaign/find_campaign_by_ad_reference")
    assert session.calls[3][1].endswith("/bulk_update_ads_bid_by_listing_id")
    assert session.calls[3][2]["json"] == {"requests": [{"listingId": "395678371750", "bidPercentage": "2.0"}]}


def test_enroll_returns_warning_without_raising_on_marketing_error():
    session = Session([Response(403, {"errors": [{"message": "insufficient_scope"}]})])

    enrollment = enroll_listing_in_general_campaign(
        lambda force: "token",
        listing_id="395678371750",
        marketplace_id="EBAY_FR",
        bid_percentage="2.0",
        scopes=MARKETING_SCOPE,
        client=EbayMarketingClient(lambda force: "token", base_url="https://api.example", session=session),
    )

    assert enrollment.enrolled is False
    assert "Campagne générale non activée" in enrollment.warning


def test_campaign_warning_after_publish_can_be_disabled():
    warning = campaign_warning_after_publish(
        lambda force: "token",
        listing_id="1",
        marketplace_id="EBAY_FR",
        advertising_rate="2.0",
        scopes="",
        enabled=False,
    )
    assert warning is None


def test_campaign_warning_after_publish_reports_missing_scope():
    warning = campaign_warning_after_publish(
        lambda force: "token",
        listing_id="395678371750",
        marketplace_id="EBAY_FR",
        advertising_rate="2.0",
        scopes="",
        enabled=True,
    )
    assert warning is not None
    assert "sell.marketing" in warning


def test_enroll_without_listing_id_returns_warning():
    enrollment = enroll_listing_in_general_campaign(
        lambda force: "token",
        listing_id="  ",
        marketplace_id="EBAY_FR",
        bid_percentage="2.0",
        scopes=MARKETING_SCOPE,
    )
    assert enrollment.enrolled is False
    assert "listingId" in enrollment.warning


def test_enroll_uses_campaign_id_from_create_payload_and_refreshes_after_401():
    session = Session(
        [
            Response(401, {"errors": [{"message": "expired"}]}),
            Response(200, {"total": 0, "campaigns": []}),
            Response(201, {"campaignId": "camp-json"}),
            Response(201),
        ]
    )

    enrollment = enroll_listing_in_general_campaign(
        lambda force: "token",
        listing_id="395678371750",
        marketplace_id="EBAY_FR",
        bid_percentage="3.0",
        scopes=MARKETING_SCOPE,
        client=EbayMarketingClient(lambda force: "token", base_url="https://api.example", session=session),
    )

    assert enrollment.enrolled is True
    assert enrollment.campaign_id == "camp-json"


def test_enroll_paginates_campaigns_and_ignores_ebay_default_names():
    session = Session(
        [
            Response(
                200,
                {
                    "total": 2,
                    "campaigns": [
                        {
                            "campaignId": "other",
                            "campaignName": "Soldes",
                            "marketplaceId": "EBAY_FR",
                            "fundingStrategy": "COST_PER_SALE",
                        }
                    ],
                },
            ),
            Response(
                200,
                {
                    "total": 2,
                    "campaigns": [
                        {
                            "campaignId": "standard",
                            "campaignName": "Promoted Listings Standard",
                            "marketplaceId": "EBAY_FR",
                            "fundingStrategy": {"fundingModel": "COST_PER_SALE"},
                        }
                    ],
                },
            ),
            Response(
                201,
                headers={"Location": "https://api.example/sell/marketing/v1/ad_campaign/camp-new"},
            ),
            Response(201),
        ]
    )

    enrollment = enroll_listing_in_general_campaign(
        lambda force: "token",
        listing_id="395678371750",
        marketplace_id="EBAY_FR",
        bid_percentage="2.0",
        scopes=MARKETING_SCOPE,
        client=EbayMarketingClient(lambda force: "token", base_url="https://api.example", session=session),
    )

    assert enrollment.campaign_id == "camp-new"
    assert session.calls[2][2]["json"]["campaignName"] == "Campagne générale EBAY_FR"
    assert len(session.calls) == 4


def test_enroll_does_not_reuse_basis_campaign():
    session = Session(
        [
            Response(
                200,
                {
                    "total": 1,
                    "campaigns": [
                        {
                            "campaignId": "basis-1",
                            "campaignName": "Basis",
                            "marketplaceId": "EBAY_DE",
                            "fundingStrategy": {"fundingModel": "COST_PER_SALE"},
                        }
                    ],
                },
            ),
            Response(201, {"campaignId": "camp-ours"}),
            Response(201),
        ]
    )

    enrollment = enroll_listing_in_general_campaign(
        lambda force: "token",
        listing_id="398339327597",
        marketplace_id="EBAY_DE",
        bid_percentage="4.5",
        scopes=MARKETING_SCOPE,
        client=EbayMarketingClient(lambda force: "token", base_url="https://api.example", session=session),
    )

    assert enrollment.enrolled is True
    assert enrollment.campaign_id == "camp-ours"
    created = session.calls[1][2]["json"]
    assert created["campaignName"] == "Campagne générale EBAY_DE"
    assert created["fundingStrategy"]["bidPercentage"] == "4.5"
    assert session.calls[2][1].endswith("/ad_campaign/camp-ours/ad")
    assert session.calls[2][2]["json"] == {
        "listingId": "398339327597",
        "bidPercentage": "4.5",
    }


def test_enroll_moves_listing_out_of_basis_into_general_campaign():
    session = Session(
        [
            Response(
                200,
                {
                    "total": 1,
                    "campaigns": [
                        {
                            "campaignId": "basis-1",
                            "campaignName": "Basis",
                            "marketplaceId": "EBAY_DE",
                            "fundingStrategy": {"fundingModel": "COST_PER_SALE"},
                        }
                    ],
                },
            ),
            Response(201, {"campaignId": "camp-ours"}),
            Response(
                409,
                {"errors": [{"errorId": 35015, "message": "Listing is already in the campaign"}]},
            ),
            Response(
                200,
                {
                    "campaigns": [
                        {
                            "campaignId": "basis-1",
                            "campaignName": "Basis",
                        }
                    ]
                },
            ),
            Response(200),
            Response(201),
        ]
    )

    enrollment = enroll_listing_in_general_campaign(
        lambda force: "token",
        listing_id="398339327597",
        marketplace_id="EBAY_DE",
        bid_percentage="3.0",
        scopes=MARKETING_SCOPE,
        client=EbayMarketingClient(lambda force: "token", base_url="https://api.example", session=session),
    )

    assert enrollment.enrolled is True
    assert enrollment.campaign_id == "camp-ours"
    assert session.calls[3][1].endswith("/ad_campaign/find_campaign_by_ad_reference")
    assert session.calls[4][1].endswith("/bulk_delete_ads_by_listing_id")
    assert session.calls[4][2]["json"] == {"requests": [{"listingId": "398339327597"}]}
    assert session.calls[5][1].endswith("/ad_campaign/camp-ours/ad")
    assert session.calls[5][2]["json"]["bidPercentage"] == "3.0"


def test_enroll_uses_inventory_reference_for_inventory_listings():
    session = Session(
        [
            Response(
                200,
                {
                    "total": 1,
                    "campaigns": [
                        {
                            "campaignId": "camp-1",
                            "campaignName": "Campagne générale EBAY_DE",
                            "marketplaceId": "EBAY_DE",
                            "fundingStrategy": {"fundingModel": "COST_PER_SALE"},
                        }
                    ],
                },
            ),
            Response(200, {"adIds": ["ad-1"]}),
        ]
    )

    enrollment = enroll_listing_in_general_campaign(
        lambda force: "token",
        listing_id="398339327597",
        marketplace_id="EBAY_DE",
        bid_percentage="4.5",
        scopes=MARKETING_SCOPE,
        sku="w3-1-ebay-de-asin-digest12",
        client=EbayMarketingClient(lambda force: "token", base_url="https://api.example", session=session),
    )

    assert enrollment.enrolled is True
    assert session.calls[1][1].endswith("/create_ads_by_inventory_reference")
    assert session.calls[1][2]["json"] == {
        "bidPercentage": "4.5",
        "inventoryReferenceId": "w3-1-ebay-de-asin-digest12",
        "inventoryReferenceType": "INVENTORY_ITEM",
    }


def test_enroll_falls_back_to_listing_id_when_inventory_reference_fails():
    session = Session(
        [
            Response(
                200,
                {
                    "total": 1,
                    "campaigns": [
                        {
                            "campaignId": "camp-1",
                            "campaignName": "Campagne générale EBAY_DE",
                            "marketplaceId": "EBAY_DE",
                            "fundingStrategy": {"fundingModel": "COST_PER_SALE"},
                        }
                    ],
                },
            ),
            Response(400, {"errors": [{"message": "inventory reference not ready"}]}),
            Response(201),
        ]
    )

    enrollment = enroll_listing_in_general_campaign(
        lambda force: "token",
        listing_id="398339327597",
        marketplace_id="EBAY_DE",
        bid_percentage="2.0",
        scopes=MARKETING_SCOPE,
        sku="w3-1-ebay-de-asin-digest12",
        client=EbayMarketingClient(lambda force: "token", base_url="https://api.example", session=session),
    )

    assert enrollment.enrolled is True
    assert session.calls[1][1].endswith("/create_ads_by_inventory_reference")
    assert session.calls[2][1].endswith("/ad_campaign/camp-1/ad")
    assert session.calls[2][2]["json"] == {
        "listingId": "398339327597",
        "bidPercentage": "2.0",
    }


def test_enroll_treats_http_200_with_nested_ad_errors_as_failure():
    session = Session(
        [
            Response(
                200,
                {
                    "total": 1,
                    "campaigns": [
                        {
                            "campaignId": "camp-1",
                            "campaignName": "Campagne générale EBAY_DE",
                            "marketplaceId": "EBAY_DE",
                            "fundingStrategy": {"fundingModel": "COST_PER_SALE"},
                        }
                    ],
                },
            ),
            Response(
                200,
                {
                    "ads": [
                        {
                            "errors": [
                                {
                                    "errorId": 35007,
                                    "message": "listing is not eligible for Promoted Listings",
                                }
                            ]
                        }
                    ]
                },
            ),
        ]
    )

    enrollment = enroll_listing_in_general_campaign(
        lambda force: "token",
        listing_id="",
        marketplace_id="EBAY_DE",
        bid_percentage="2.0",
        scopes=MARKETING_SCOPE,
        sku="w3-1-ebay-de-asin-digest12",
        client=EbayMarketingClient(lambda force: "token", base_url="https://api.example", session=session),
    )

    assert enrollment.enrolled is False
    assert "35007" in enrollment.warning
    assert "not eligible" in enrollment.warning


def test_enroll_does_not_treat_eligibility_error_as_already_promoted():
    session = Session(
        [
            Response(
                200,
                {
                    "total": 1,
                    "campaigns": [
                        {
                            "campaignId": "camp-1",
                            "campaignName": "Campagne générale EBAY_DE",
                            "marketplaceId": "EBAY_DE",
                            "fundingStrategy": {"fundingModel": "COST_PER_SALE"},
                        }
                    ],
                },
            ),
            Response(
                400,
                {"errors": [{"errorId": 35007, "message": "listing is not eligible"}]},
            ),
        ]
    )

    enrollment = enroll_listing_in_general_campaign(
        lambda force: "token",
        listing_id="398339327597",
        marketplace_id="EBAY_DE",
        bid_percentage="2.0",
        scopes=MARKETING_SCOPE,
        client=EbayMarketingClient(lambda force: "token", base_url="https://api.example", session=session),
    )

    assert enrollment.enrolled is False
    assert "35007" in enrollment.warning
    assert len(session.calls) == 2


def test_zero_stock_publication_warns_that_basis_toggle_can_stay_off():
    session = Session(
        [
            Response(
                200,
                {
                    "total": 1,
                    "campaigns": [
                        {
                            "campaignId": "camp-1",
                            "campaignName": "Campagne générale EBAY_DE",
                            "marketplaceId": "EBAY_DE",
                            "fundingStrategy": {"fundingModel": "COST_PER_SALE"},
                        }
                    ],
                },
            ),
            Response(201),
        ]
    )
    client = EbayMarketingClient(lambda force: "token", base_url="https://api.example", session=session)

    warning = campaign_warning_after_publish(
        lambda force: "token",
        listing_id="398339327597",
        marketplace_id="EBAY_DE",
        advertising_rate="2.0",
        scopes=MARKETING_SCOPE,
        enabled=True,
        available_quantity=0,
        client=client,
    )

    assert warning == ZERO_STOCK_BASIS_WARNING


def test_positive_stock_publication_does_not_warn_when_enrollment_succeeds():
    session = Session(
        [
            Response(
                200,
                {
                    "total": 1,
                    "campaigns": [
                        {
                            "campaignId": "camp-1",
                            "campaignName": "Campagne générale EBAY_DE",
                            "marketplaceId": "EBAY_DE",
                            "fundingStrategy": {"fundingModel": "COST_PER_SALE"},
                        }
                    ],
                },
            ),
            Response(201),
        ]
    )

    warning = campaign_warning_after_publish(
        lambda force: "token",
        listing_id="398339327597",
        marketplace_id="EBAY_DE",
        advertising_rate="2.0",
        scopes=MARKETING_SCOPE,
        enabled=True,
        available_quantity=1,
        client=EbayMarketingClient(lambda force: "token", base_url="https://api.example", session=session),
    )

    assert warning is None


def test_ad_report_download_accepts_the_gzip_payload():
    session = Session([Response(200, content=b"\x1f\x8bpayload")])
    client = EbayMarketingClient(lambda force: "token", base_url="https://api.example", session=session)

    payload = client.download_ad_report("EBAY_US", "321546481010")

    assert payload == b"\x1f\x8bpayload"
    headers = session.calls[0][2]["headers"]
    assert headers["Accept"] == "*/*"
    assert headers["X-EBAY-C-MARKETPLACE-ID"] == "EBAY_US"
    assert session.calls[0][1].endswith("/sell/marketing/v1/ad_report/321546481010")
