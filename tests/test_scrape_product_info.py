from projects.seller_workspace.product.scraping import scrape_product_info

# --------------------------------------------------
# CONFIG TEST
# --------------------------------------------------

URLS = [
    # URL générée (celle utilisée en prod)
    "https://w3line.pro:2590/productId/1005010016246834/skuId/12000050849635111/currency/GBP/shipTo/UK",
]

ONLINE = 1
UNAVAILABLE_DAYS = 0

# --------------------------------------------------
# RUN TEST
# --------------------------------------------------

if __name__ == "__main__":
    print("\n🧪 TEST scrape_product_info\n")

    for url in URLS:
        print("────────────────────────────────────────")
        print(f"URL : {url}")

        result = scrape_product_info(url=url, online=ONLINE, unavailableDays=UNAVAILABLE_DAYS)

        print("\n📊 Résultat brut :")
        for k, v in result.items():
            print(f"{k:10} : {v}")

        print("────────────────────────────────────────\n")
