from projects.seller_workspace.core.logging import LogLevel, console


def fetch_shop_products_sheet(spreadsheetAccess):
    console(LogLevel.INFO, "Récupération des données depuis la feuille Produits du shop", False)
    worksheet_produits = spreadsheetAccess.worksheet("Produits")
    produits_data = worksheet_produits.get_all_values()
    urls = [row[4] for row in produits_data[1:] if len(row) >= 5]
    console(LogLevel.INFO, f"Nombre de URL trouvé : {len(urls)}", False)
    return urls


def fetch_shop_listing_sheet(spreadsheetAccess):
    console(LogLevel.INFO, "Récupération des données depuis la feuille Listing du shop", False)
    worksheet_listing = spreadsheetAccess.worksheet("Listing")
    listing_data = worksheet_listing.get_all_values()
    default_quantity = listing_data[3][15]
    pending_order_max = listing_data[4][15]
    listing_data = [
        {
            "reference": row[1],
            "ebay_id": row[2],
            "margin": row[17],
            "quantity": row[19],
            "stock_pending": row[14],
        }
        for row in listing_data[8:]
    ]
    return {
        "default_quantity": default_quantity,
        "pending_order_max": pending_order_max,
        "listing_data": listing_data,
    }


def fetch_shop_sales_sheet(spreadsheetAccess):
    console(LogLevel.INFO, "Récupération des données depuis la feuille Ventes du shop", False)
    worksheet_ventes = spreadsheetAccess.worksheet("Ventes")
    ventes_data = worksheet_ventes.get_all_values()
    return {
        "shippingDelay": ventes_data[1][8],
    }


def fetch_shop_parameters_sheet(spreadsheetAccess):
    console(LogLevel.INFO, "Récupération des données depuis la feuille Paramètres du shop", False)
    worksheet_parametres = spreadsheetAccess.worksheet("Paramètres")
    parametres_data = worksheet_parametres.get_all_values()
    return {
        "email": parametres_data[2][1],
        "currency_code": parametres_data[4][1],
        "shipping_country": parametres_data[5][1],
        "aliexpress_lang": parametres_data[6][1],
        "default_margin": parametres_data[7][1],
    }


def fetch_shop_generate_links_sheet(spreadsheetAccess):
    console(LogLevel.INFO, "Récupération des données depuis la feuille Générer Liens du shop", False)
    worksheet_generate_links = spreadsheetAccess.worksheet("Générer Liens")
    generate_links_data = worksheet_generate_links.get_all_values()

    rows = []
    for row in generate_links_data[5:]:
        if len(row) >= 8:
            rows.append(
                {
                    "product_id": row[1],
                    "variant_1_label": row[2],
                    "variant_1_value": row[3],
                    "variant_2_label": row[4],
                    "variant_2_value": row[5],
                    "shipped_from": row[6],
                    "url": row[7],
                }
            )

    console(LogLevel.INFO, f"Nombre de lignes traitées : {len(rows)}", False)
    return rows
