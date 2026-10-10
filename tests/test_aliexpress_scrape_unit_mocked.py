from projects.seller_workspace.providers import aliexpress as AE

GENERATED_URL = (
    "https://w3line.pro:2590/productId/1005010327946224/"
    "skuId/12000051975469938/currency/GBP/shipTo/UK"
)


def _fake_product_infos_for_sku(sku_id: int, title: str, price: str, stock: str):
    # Structure minimale attendue par getProductAEInfo()
    return {
        "aliexpress_ds_product_get_response": {
            "result": {
                "ae_item_base_info_dto": {"subject": title},
                "ae_item_sku_info_dtos": {
                    "ae_item_sku_info_d_t_o": [
                        {
                            "sku_id": str(sku_id),
                            "offer_sale_price": price,
                            "sku_available_stock": stock,
                        }
                    ]
                },
            }
        }
    }


def test_parse_and_extract_title_price_quantity_without_network():
    product_id, sku_id, currency, ship_to = AE.getProductAEInfoFromUrl(GENERATED_URL)

    assert product_id == 1005010327946224
    assert sku_id == 12000051975469938
    assert currency == "GBP"
    assert ship_to == "UK"

    fake_infos = _fake_product_infos_for_sku(
        sku_id=sku_id,
        title="Demo Product Title",
        price="12.34",
        stock="7",
    )

    # Ici on ne teste pas AE.getProductAE réel, juste l'extraction
    price, quantity, online, title = AE.getProductAEInfo(fake_infos, sku_id)

    assert title == "Demo Product Title"
    assert price == 12.34
    assert quantity == 1
    assert online == 1
