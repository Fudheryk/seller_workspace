# eBay marketplace profit settings

Managed pricing is configured independently for every marketplace enabled for a
shop (`EBAY_DE`, `EBAY_FR`, `EBAY_GB`, `EBAY_US`). The Settings page presents
these values in the same marketplace tabs as Item location.

For an available product, the managed price is:

```text
target margin = margin coefficient × supplier cost + margin base
selling price = (supplier cost + target margin + fixed fee)
                / (1 - eBay fee rate - advertising rate)
```

The listing route determines which marketplace rule is used. A DE listing never
uses the FR rule merely because both listings belong to the same seller account.
Per-listing advertising rates still override the marketplace default.

For compatibility, an existing shop-wide profit configuration remains the
fallback until that marketplace is saved from Settings. New or edited
marketplace configurations are stored in `ebayMarketplaceProfitSettings`.

Stock-zero listings use the technical price `9.99`. When supplier stock returns,
the normal percentage, fixed-markup or managed-price rule is recalculated and
replaces `9.99` in the same stock update workflow.

Initialize or update the schema with:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/init_ebay_listing_schema.py
```

The command is idempotent. Runtime access to Settings also creates the new table
if the schema command has not run yet.
