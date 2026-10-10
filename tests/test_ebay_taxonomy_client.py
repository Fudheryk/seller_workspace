from projects.seller_workspace.services.ebay.taxonomy.client import EbayTaxonomyClient


class RestClient:
    def __init__(self):
        self.calls = []

    def get_json(self, path, **kwargs):
        self.calls.append((path, kwargs))
        return {"ok": True}


def test_taxonomy_client_exposes_only_targeted_reads():
    rest = RestClient()
    client = EbayTaxonomyClient(rest)

    client.get_default_tree("EBAY_FR")
    client.get_category_suggestions("71", "running shoes")
    client.get_category_subtree("71", "15709")
    client.get_category_aspects("71", "15709")
    client.get_expired_categories("71", ("15709", "99999"))

    assert rest.calls == [
        (
            "/commerce/taxonomy/v1/get_default_category_tree_id",
            {"params": {"marketplace_id": "EBAY_FR"}},
        ),
        (
            "/commerce/taxonomy/v1/category_tree/71/get_category_suggestions",
            {"params": {"q": "running shoes"}},
        ),
        (
            "/commerce/taxonomy/v1/category_tree/71/get_category_subtree",
            {"params": {"category_id": "15709"}},
        ),
        (
            "/commerce/taxonomy/v1/category_tree/71/get_item_aspects_for_category",
            {"params": {"category_id": "15709"}},
        ),
        (
            "/commerce/taxonomy/v1/category_tree/71/get_expired_categories",
            {"params": {"category_ids": "15709,99999"}},
        ),
    ]
    assert not hasattr(client, "get_full_tree")
