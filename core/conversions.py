RATE_GBP_EUR = 1.16
RATE_GBP_USD = 1.26


def convert_to_gbp(price, currency):
    currency_exchange = {"$": RATE_GBP_USD, "€": RATE_GBP_EUR}
    if currency in currency_exchange:
        return round(price / currency_exchange[currency], 2)
    return round(price, 2)
