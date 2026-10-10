# Project Structure

Product code is grouped under `projects/`:

- `projects/seller_workspace`: eBay catalogue, supplier monitoring, browser
  extensions, contracts, invoices examples and product documentation;
- `projects/thai_english`: Thai2English crawl and distributed job processing;
- `projects/breakout_ai_public`: independent public static site deployment.

`/home/frederic/project` only contains `projects/`. `projects/infra` holds the gateway, the shared tooling, `.env` and `.venv`. What still spans more than one product:

- `projects/infra/gateway`: Flask process that registers every product (`python -m projects.infra.gateway.app`), plus its systemd unit
- `projects/infra/dev`: shared virtualenv requirements, lint and coverage settings

Each product keeps its tests and its `pytest.ini` inside its own directory.

Seller-specific domains live under `projects/seller_workspace/`:

- `providers`: supplier integrations (Amazon, AliExpress, VEVOR, etc.)
- `product`: product scraping and persistence pipeline
- `sheets`: Google Sheets read/write and synchronization helpers
- `shop`: shop-scoped actions (exports, billing, spreadsheet workflows)
- `services`: eBay, supplier-monitor and operational service adapters
- `scripts`: app actions, maintenance, cron entrypoints and diagnostics
- `core`: database, logging, locks and seller paths
- `ops`: host crontab for this product
- `runtime`: logs, cache, locks and backups for this product only

## Mise a jour eBay

Le calcul des prix et quantites reste centralise dans `projects/seller_workspace/shop/export.py`. Le meme
jeu de lignes alimente l'export CSV historique et la couche API eBay situee dans
`projects/seller_workspace/services/ebay/`.

`EBAY_UPDATE_MODE` choisit la sortie: `auto` (API si configuree, sinon CSV),
`api`, `csv` ou `both`. L'authentification accepte soit
`EBAY_ACCESS_TOKEN[_SHOP_<id>]`, soit `EBAY_CLIENT_ID`, `EBAY_CLIENT_SECRET` et
`EBAY_REFRESH_TOKEN[_SHOP_<id>]`. `EBAY_ENVIRONMENT=sandbox` cible le sandbox;
la production est utilisee par defaut.

Voir `projects/seller_workspace/docs/EBAY_API.md` pour le flux, la configuration et les limites.

Le callback de conformite eBay Marketplace Account Deletion est expose sur
`/eb/adne`; voir `projects/seller_workspace/docs/EBAY_ACCOUNT_DELETION.md`.
