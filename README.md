# Seller Workspace

Seller Workspace is the product previously spread across the repository under
the generic “eBay” name. It includes:

- `services/ebay`: listing creation, taxonomy, publication and synchronization;
- `services/supplier_monitor`: browser/server supplier observation queue;
- `providers`, `product`, `shop`, `sheets` and `iop`: supplier integrations,
  product persistence and shop workflows;
- `scripts`: operational commands, cron entrypoints and diagnostics;
- `browser_extensions`: Listing Capture and Supplier Monitor extensions;
- `contracts`, `examples` and `docs`: product-specific contracts and guidance.

Persistent commerce data is isolated in `data/`. Logs, cache, locks and backups
are in `runtime/`. Generated listing files are in `var/`. Foundations
(database, logging, locks) live in `core/`. The host crontab is in `ops/`.
The shared Flask gateway is `projects/infra/gateway/app.py`.

```bash
.venv/bin/pytest -c projects/seller_workspace/pytest.ini --no-cov -q
```
