from decimal import Decimal

from projects.seller_workspace.services.ebay.exchange_rates import eur_equivalent, parse_ecb_reference_rates


ECB_SAMPLE = b"""<?xml version='1.0' encoding='UTF-8'?>
<gesmes:Envelope xmlns:gesmes='http://www.gesmes.org/xml/2002-08-01'
 xmlns='http://www.ecb.int/vocabulary/2002-08-01/eurofxref'>
  <Cube><Cube time='2026-09-24'><Cube currency='USD' rate='1.25'/>
  <Cube currency='GBP' rate='0.80'/></Cube></Cube>
</gesmes:Envelope>"""


def test_parse_ecb_rates_and_convert_foreign_amount_to_eur():
    reference = parse_ecb_reference_rates(ECB_SAMPLE)

    assert reference.published_on == "2026-09-24"
    assert reference.rates_per_eur["USD"] == Decimal("1.25")
    assert eur_equivalent("100", "USD", reference) == {
        "value": "80.00",
        "currency": "EUR",
        "rateDate": "2026-09-24",
    }


def test_eur_and_unknown_currency_do_not_add_a_conversion():
    reference = parse_ecb_reference_rates(ECB_SAMPLE)

    assert eur_equivalent("100", "EUR", reference) is None
    assert eur_equivalent("100", "XYZ", reference) is None
