from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.core.url_utils import clean_url
from projects.seller_workspace.providers import aliexpress as AE


def generate_AE_product_urls(generate_links_data, currency="GBP", countryToShip="UK", lang="en"):
    """
    Generate internal AliExpress product URLs from Generate Links sheet rows.

    The AliExpress token is expected to have been loaded into AE.ACCESS_TOKEN by
    the caller process.
    """
    console(LogLevel.INFO, "Génération des URLs pour les produits", False)
    generated_urls = []

    for row in generate_links_data:
        console(LogLevel.DEBUG, f"URL actuelle : {row.get('url')}", False)

        product_id = row.get("product_id")
        if not product_id:
            console(LogLevel.DEBUG, "product_id vide → skip", False)
            generated_urls.append(row.get("url"))
            continue

        if AE.isProductAEGeneratedUrl(row.get("url")):
            console(LogLevel.DEBUG, "URL déjà générée → normalisation", False)
            generated_urls.append(clean_url(row.get("url")))
            continue

        console(
            LogLevel.DEBUG,
            f"Scrap produit {product_id} | "
            f"variants: {row.get('variant_1_label')}={row.get('variant_1_value')} / "
            f"{row.get('variant_2_label')}={row.get('variant_2_value')} | "
            f"shipped_from={row.get('shipped_from')}",
            False,
        )

        product_infos = AE.getProductAE(
            AE.ACCESS_TOKEN,
            product_id,
            currency,
            countryToShip,
            lang,
        )

        if not product_infos:
            console(
                LogLevel.ERROR,
                f"Impossible de récupérer le produit {product_id}",
                False,
            )
            generated_urls.append(row.get("url"))
            continue

        sku_id = AE.getProductAESkuId(
            product_infos,
            row.get("variant_1_label"),
            row.get("variant_1_value"),
            row.get("variant_2_label"),
            row.get("variant_2_value"),
            row.get("shipped_from"),
        )

        generated_urls.append(
            AE.getProductAEGeneratedUrl(
                product_id,
                sku_id,
                currency,
                countryToShip,
            )
        )

    console(
        LogLevel.INFO,
        f"Nombre d'URLs générées : {len(generated_urls)}",
        False,
    )

    return generated_urls
