# Google Sheet — intégration retirée

Google Sheet et Apps Script appartiennent à l'ancien système. Depuis octobre
2026, ils ne sont plus une source de données, ne peuvent plus modifier SQLite
et ne disposent plus de routes HTTP dans la gateway.

Les anciennes commandes `refreshProductsSheet`, `refreshCatalogsSheet`,
`generateExportShop` et `generateLinksSheet` sont volontairement neutralisées
et retournent le code 2. Ne pas recréer ces routes et ne pas réinstaller leurs
déclencheurs Apps Script.

Les annonces proviennent uniquement des flux eBay explicites et les données
produit des collecteurs fournisseur actuels. Toute future facturation doit être
implémentée nativement sur SQLite avant d'être réactivée.
