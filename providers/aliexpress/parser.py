import re
from typing import Dict, Optional, Tuple, Union

from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.core.url_utils import INTERNAL_PRODUCT_URL_PREFIX

AE_GENERATED_URL_PATTERN = (
    r"^https?://(?:w3line\.pro|michevre\.chickenkiller\.com)(?::2590)?/"
    r"productId/(\d+)/skuId/(\d+)/currency/([A-Z]{3})/shipTo/([A-Z]{2})$"
)


def get_product_ae_sku_id(
    product_infos: Dict,
    variant1_label: Optional[str] = None,
    variant1_value: Optional[str] = None,
    variant2_label: Optional[str] = None,
    variant2_value: Optional[str] = None,
    shipped_from: Optional[str] = None,
    label_select_warehouse: str = "Choose Shipped From:",
    label_sku_not_found: str = "SKU_ID_NOT_FOUND",
) -> Optional[Union[str, Tuple[str, ...]]]:
    if product_infos is None:
        return None

    console(
        LogLevel.INFO,
        f"Parameters : variant1Label:{variant1_label}, variant1Value:{variant1_value}, variant2Label:{variant2_label}, variant2Value:{variant2_value}",
        True,
    )
    try:
        variants = (
            product_infos.get("aliexpress_ds_product_get_response", {})
            .get("result", {})
            .get("ae_item_sku_info_dtos", {})
            .get("ae_item_sku_info_d_t_o", [])
        )
        matched_variants = []

        for variant in variants:
            properties = variant.get("ae_sku_property_dtos", {}).get("ae_sku_property_d_t_o", [])
            variant1_match = variant2_match = shipped_from_match = True

            if variant1_label and variant1_value:
                variant1_match = any(
                    prop.get("sku_property_name") == variant1_label
                    and (
                        prop.get("sku_property_value") == variant1_value
                        or prop.get("property_value_definition_name") == variant1_value
                    )
                    for prop in properties
                    if prop.get("sku_property_name") != "Ships From"
                )

            if variant2_label and variant2_value:
                variant2_match = any(
                    prop.get("sku_property_name") == variant2_label
                    and (
                        prop.get("sku_property_value") == variant2_value
                        or prop.get("property_value_definition_name") == variant2_value
                    )
                    for prop in properties
                    if prop.get("sku_property_name") != "Ships From"
                )

            if shipped_from:
                console(LogLevel.INFO, f"Shipped from defined: {shipped_from}", True)
                shipped_from_match = any(
                    prop.get("sku_property_name") == "Ships From" and prop.get("sku_property_value") == shipped_from
                    for prop in properties
                )

            console(
                LogLevel.INFO,
                f"Matches : variant1Match:{str(variant1_match)}, variant2Match:{str(variant2_match)}, shippedFromMatch:{str(shipped_from_match)}",
                True,
            )
            if variant1_match and variant2_match and shipped_from_match:
                matched_variants.append(variant)

        if len(matched_variants) == 1:
            return matched_variants[0].get("sku_id")
        if len(matched_variants) > 1:
            ships_from = {
                prop.get("sku_property_value")
                for variant in matched_variants
                for prop in variant.get("ae_sku_property_dtos", {}).get("ae_sku_property_d_t_o", [])
                if prop.get("sku_property_name") == "Ships From"
            }
            return f"{label_select_warehouse} {', '.join(ships_from)}"
        return label_sku_not_found

    except (KeyError, AttributeError):
        return None


def get_product_ae_info(product_ae: Dict, sku_id: int) -> Tuple[float, int, int, str]:
    def safe_float(value: Union[str, int, float, None], default: float = 0.0) -> float:
        try:
            return float(value)
        except (ValueError, TypeError):
            return default

    def safe_int(value: Union[str, int, None], default: int = 0) -> int:
        try:
            return int(value)
        except (ValueError, TypeError):
            return default

    quantity = 0
    price = 0.0
    online = 0
    title = "Undefined title Ali Express product"

    if not product_ae:
        console(LogLevel.INFO, "Produit AliExpress non fourni ou vide", True)
        return price, quantity, online, title

    try:
        result = product_ae.get("aliexpress_ds_product_get_response", {}).get("result", {})
        skus = result.get("ae_item_sku_info_dtos", {}).get("ae_item_sku_info_d_t_o", [])
        title = result.get("ae_item_base_info_dto", {}).get("subject", title)

        for sku in skus:
            current_sku_id = sku.get("sku_id")
            if current_sku_id is not None and str(current_sku_id) == str(sku_id):
                quantity = 1 if safe_int(sku.get("sku_available_stock")) > 0 else 0
                price = safe_float(sku.get("offer_sale_price")) if quantity > 0 else 0.0
                online = 1
                return price, quantity, online, title

        console(LogLevel.DEBUG, f"SKU {sku_id} non-trouvé, hors ligne", True)
        console(LogLevel.DEBUG, product_ae, True)

    except Exception as e:
        console(LogLevel.INFO, f"Erreur lors de l'extraction des données : {e}", True)
        return price, quantity, online, title

    return price, quantity, online, title


def get_product_ae_info_from_url(url: str):
    match = re.match(AE_GENERATED_URL_PATTERN, url)

    if match:
        product_id, sku_id, currency, country_to_ship = match.groups()
        if product_id.isdigit() and sku_id.isdigit():
            return int(product_id), int(sku_id), currency, country_to_ship

    return None, None, None, None


def is_product_ae_generated_url(url: str) -> bool:
    return bool(re.match(AE_GENERATED_URL_PATTERN, url or ""))


def get_product_ae_original_url(url: str) -> str:
    try:
        product_id, sku_id, currency, country_to_ship = get_product_ae_info_from_url(url)
        if product_id:
            return f"https://aliexpress.com/item/{product_id}.html"
        return "Erreur : Impossible de récupérer l'ID du produit."
    except Exception as e:
        return f"Erreur : {str(e)}"


def get_product_ae_generated_url(
    product_id: int,
    sku_id: Union[int, str],
    currency: str,
    country_to_ship: str,
    label_select_warehouse: str = "Choose Shipped From:",
    label_sku_not_found: str = "SKU_ID_NOT_FOUND",
) -> str:
    if label_select_warehouse in str(sku_id):
        return sku_id
    if label_sku_not_found in str(sku_id):
        return label_sku_not_found
    return (
        f"{INTERNAL_PRODUCT_URL_PREFIX}productId/{product_id}/skuId/{sku_id}/"
        f"currency/{currency}/shipTo/{country_to_ship}"
    )


def clean_double_spaces_in_dict(data):
    if isinstance(data, dict):
        return {key: clean_double_spaces_in_dict(value) for key, value in data.items()}
    if isinstance(data, list):
        return [clean_double_spaces_in_dict(item) for item in data]
    if isinstance(data, str):
        return re.sub(r"\s{2,}", " ", data).strip()
    return data
