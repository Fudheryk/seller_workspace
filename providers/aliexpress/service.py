import random
import time
from threading import Lock
from typing import Dict, Optional, Tuple, Union

from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.providers.aliexpress import client as api
from projects.seller_workspace.providers.aliexpress import parser
from projects.seller_workspace.providers.aliexpress import tokens as token_store

# Définition des variables globales en majuscules
GATEWAY = token_store.GATEWAY

APPKEY = token_store.APPKEY
APPSECRET = token_store.APPSECRET

LABEL_SELECT_WAREHOUSE = "Choose Shipped From:"
LABEL_SKU_NOT_FOUND = "SKU_ID_NOT_FOUND"
LABEL_API_FAILED = "AE_API_FAILED"
LABEL_AUTH_FAILED = "AE_AUTH_FAILED"

AE_AUTH_ERROR_MARKERS = token_store.AE_AUTH_ERROR_MARKERS

TOKENS_PATH = token_store.TOKENS_PATH
AUTH_REDIRECT_URI = token_store.AUTH_REDIRECT_URI

tokens = token_store.read_initial_tokens(TOKENS_PATH)

REFRESH_TOKEN = tokens.get("refresh_token")
ACCESS_TOKEN = tokens.get("access_token")

sellerCode = ""


def get_authorization_url() -> str:
    return token_store.get_authorization_url(APPKEY, AUTH_REDIRECT_URI)


def _token_payload_from_response(response_body: Dict, fallback_refresh_token: Optional[str] = None) -> Dict:
    return token_store.token_payload_from_response(response_body, fallback_refresh_token)


def save_tokens(token_payload: Dict) -> None:
    token_store.save_tokens(token_payload, TOKENS_PATH)


def load_tokens() -> Tuple[Optional[str], Optional[str]]:
    return token_store.load_tokens(TOKENS_PATH)


def get_current_access_token() -> Optional[str]:
    """Relit le token depuis le fichier pour eviter un token global stale."""
    global ACCESS_TOKEN, REFRESH_TOKEN

    try:
        access_token, refresh_token = load_tokens()
    except (FileNotFoundError, token_store.json.JSONDecodeError):
        return ACCESS_TOKEN

    ACCESS_TOKEN = access_token
    REFRESH_TOKEN = refresh_token
    return ACCESS_TOKEN


def _is_auth_error_response(response_body: Optional[Dict]) -> bool:
    return token_store.is_auth_error_response(response_body)


def createTokenAE(sellerCode: str) -> Tuple[Optional[str], Optional[str]]:
    """Crée un access_token et un refresh_token à partir d'un code vendeur."""
    global ACCESS_TOKEN, REFRESH_TOKEN
    ACCESS_TOKEN, REFRESH_TOKEN = api.create_token(
        sellerCode,
        GATEWAY,
        APPKEY,
        APPSECRET,
        _token_payload_from_response,
        save_tokens,
    )
    return ACCESS_TOKEN, REFRESH_TOKEN


def getProductAE(
    accessToken: Optional[str] = None,
    productId: Union[int, str, None] = None,
    currency: str = "",
    countryToShip: str = "",
    lang: str = "",
    **kwargs,
) -> Optional[Dict]:
    """Récupère les informations d'un produit sur AliExpress."""
    accessToken = kwargs.pop("access_token", accessToken)
    if kwargs:
        raise TypeError(f"unexpected AliExpress argument(s): {', '.join(sorted(kwargs))}")
    if not accessToken or productId is None:
        raise ValueError("AliExpress access token and product ID are required")
    return api.get_product(
        accessToken,
        productId,
        currency,
        countryToShip,
        lang,
        GATEWAY,
        APPKEY,
        APPSECRET,
    )


def getProductAESkuId(
    productInfos: Dict,
    variant1Label: Optional[str] = None,
    variant1Value: Optional[str] = None,
    variant2Label: Optional[str] = None,
    variant2Value: Optional[str] = None,
    shippedFrom: Optional[str] = None,
) -> Optional[Union[str, Tuple[str, ...]]]:
    return parser.get_product_ae_sku_id(
        productInfos,
        variant1_label=variant1Label,
        variant1_value=variant1Value,
        variant2_label=variant2Label,
        variant2_value=variant2Value,
        shipped_from=shippedFrom,
        label_select_warehouse=LABEL_SELECT_WAREHOUSE,
        label_sku_not_found=LABEL_SKU_NOT_FOUND,
    )


def getProductAEInfo(productAE: Dict, skuId: int) -> Tuple[float, int, int, str]:
    return parser.get_product_ae_info(productAE, skuId)


def getProductAEInfoFromUrl(url: str):
    return parser.get_product_ae_info_from_url(url)


def isProductAEGeneratedUrl(url: str) -> bool:
    return parser.is_product_ae_generated_url(url)


def getProductAEOrignalUrl(url: str) -> str:
    return parser.get_product_ae_original_url(url)


def getProductAEGeneratedUrl(
    productId: int,
    skuId: Union[int, str],
    currency: str,
    countryToShip: str,
) -> str:
    return parser.get_product_ae_generated_url(
        productId,
        skuId,
        currency,
        countryToShip,
        label_select_warehouse=LABEL_SELECT_WAREHOUSE,
        label_sku_not_found=LABEL_SKU_NOT_FOUND,
    )


def clean_double_spaces_in_dict(data):
    return parser.clean_double_spaces_in_dict(data)


# ─── Rate limiter AliExpress (partagé entre threads) ────────────────────────
_AE_RATE_LOCK = Lock()
_AE_NEXT_ALLOWED_TS = 0.0
AE_MIN_INTERVAL_S = 2.0


def ae_wait_turn(min_interval_s: float = AE_MIN_INTERVAL_S) -> None:
    """Temporise globalement les appels AliExpress entre threads."""
    global _AE_NEXT_ALLOWED_TS

    while True:
        with _AE_RATE_LOCK:
            now = time.time()
            wait_s = _AE_NEXT_ALLOWED_TS - now
            if wait_s <= 0:
                _AE_NEXT_ALLOWED_TS = now + min_interval_s
                return
        time.sleep(min(wait_s, 2.0) + random.uniform(0.0, 0.05))


def scrape_aliexpress(response, url, unavailableDays):
    online = 0
    title = "AE_TITLE_NOT_FOUND"
    price = 0.0
    quantity = 0

    if not isProductAEGeneratedUrl(url):
        return price, quantity, online, title

    productId, skuId, currency, countryToShip = getProductAEInfoFromUrl(url)

    console(
        LogLevel.INFO, f"[AE] START productId={productId} skuId={skuId} cur={currency} shipTo={countryToShip}", True
    )

    access_token = get_current_access_token()
    if not access_token:
        console(LogLevel.WARN, "[AE] Missing access token", True)
        return 0.0, 0, 0, LABEL_AUTH_FAILED

    ae_wait_turn()
    productAE = getProductAE(access_token, productId, currency, countryToShip, "en")
    if not productAE or (isinstance(productAE, dict) and productAE.get("error_response")):
        err = (productAE or {}).get("error_response", {})
        console(
            LogLevel.WARN, f"[AE] API_ERROR productId={productId} code={err.get('code')} msg={err.get('msg')}", True
        )
        if _is_auth_error_response(productAE):
            return 0.0, 0, 0, LABEL_AUTH_FAILED

        for attempt in range(1, 4):
            ae_wait_turn()
            productAE = getProductAE(access_token, productId, currency, countryToShip, "en")
            if productAE and not productAE.get("error_response"):
                break
            if _is_auth_error_response(productAE):
                return 0.0, 0, 0, LABEL_AUTH_FAILED
            time.sleep(1.0 * attempt)

    if productAE and not productAE.get("error_response"):
        price, quantity, online, title = getProductAEInfo(productAE, skuId)
    else:
        title = LABEL_API_FAILED
        price, quantity, online = 0.0, 0, 0

    console(
        LogLevel.INFO,
        f"[AE] DONE productId={productId} skuId={skuId} online={online} qty={quantity} price={price}",
        True,
    )

    return price, quantity, online, title


if __name__ == "__main__":
    print("Use python -m projects.seller_workspace.scripts.maintenance.aliexpress_token_cli to create a new AliExpress token.")
    print(get_authorization_url())
