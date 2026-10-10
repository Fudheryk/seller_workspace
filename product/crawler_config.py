import re

DOMAINS = {
    "vevor.co.uk": {
        "catalogId": 3,
        "start_url": "https://vevor.co.uk",
        "is_category_link": lambda url: bool(re.match(r"^https://(www\.)?vevor\.co\.uk/.+", url)),
        "is_product_link": lambda url: bool(re.match(r"^https://(www\.)?vevor\.co\.uk/.+-p_\d+$", url)),
        "browse_desktop": True,
    },
}
