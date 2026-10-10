import time
from typing import Dict, Optional, Tuple, Union

from projects.seller_workspace import iop
from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.providers.aliexpress import parser


def create_token(
    seller_code: str,
    gateway: str,
    app_key: str,
    app_secret: str,
    token_payload_from_response,
    save_tokens,
) -> Tuple[Optional[str], Optional[str]]:
    endpoint = gateway + "rest"

    if not seller_code:
        raise ValueError("SellerCode must not be empty.")

    client = iop.IopClient(endpoint, app_key, app_secret)
    request = iop.IopRequest("/auth/token/create")
    request.add_api_param("code", seller_code)

    try:
        console(LogLevel.DEBUG, "Calling AliExpress token creation", True)
        time.sleep(2)
        response = client.execute(request)
        response_body = response.body

        if "access_token" in response_body and "refresh_token" in response_body:
            token_payload = token_payload_from_response(response_body)
            save_tokens(token_payload)
            return token_payload["access_token"], token_payload["refresh_token"]
        raise ValueError("Tokens not found in the response.")
    except Exception as e:
        print("An error occurred:", e)
        if hasattr(e, "response") and e.response:
            print("Response content:", e.response.body)
        return None, None


def get_product(
    access_token: str,
    product_id: Union[int, str],
    currency: str,
    country_to_ship: str,
    lang: str,
    gateway: str,
    app_key: str,
    app_secret: str,
) -> Optional[Dict]:
    endpoint = gateway + "sync"

    try:
        if not access_token:
            raise ValueError("Missing AliExpress access token.")
        console(
            LogLevel.DEBUG,
            f"Parameters: [currency: {currency}, productId: {product_id}, lang: {lang}, countryToShip: {country_to_ship}]",
            True,
        )
        client = iop.IopClient(endpoint, app_key, app_secret)
        request = iop.IopRequest("aliexpress.ds.product.get")
        request.add_api_param("target_currency", currency)
        request.add_api_param("product_id", product_id)
        request.add_api_param("target_language", lang)
        request.add_api_param("ship_to_country", country_to_ship)
        request.add_api_param("remove_personal_benefit", "false")
        response = client.execute(request, access_token)
        result = parser.clean_double_spaces_in_dict(response.body)

        print(response)
        print(result)

        return result
    except Exception as e:
        print(f"An error occurred: {e}")
        return None
