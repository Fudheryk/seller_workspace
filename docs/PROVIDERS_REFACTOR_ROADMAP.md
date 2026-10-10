# Roadmap refacto providers

Objectif: transformer les providers en packages clairs, limiter les facades aux
`__init__.py` idiomatiques, et supprimer les anciens fichiers plats quand les
imports sont migres.

Note: la refacto providers est terminee. Les sections "Suite" ci-dessous
servent de backlog pour les prochaines etapes qualite et metier.

## Cible finale

- [x] `projects/seller_workspace/providers/` ne contient plus de providers plats historiques:
  - [x] supprimer `projects/seller_workspace/providers/amazon.py`
  - [x] supprimer `projects/seller_workspace/providers/aliexpress.py`
  - [x] supprimer `projects/seller_workspace/providers/vevor.py`
  - [x] supprimer `projects/seller_workspace/providers/aosom.py`
  - [x] supprimer `projects/seller_workspace/providers/tbtrade.py`
- [x] `projects/seller_workspace/providers/` garde seulement:
  - [x] `projects/seller_workspace/providers/__init__.py`
  - [x] `projects/seller_workspace/providers/result.py`
  - [x] des dossiers par provider
- [x] `product.scraping` importe les providers via les packages.
- [x] Tous les tests passent apres chaque migration.
- [x] Couverture globale maintenue au-dessus de 95%.

## Structure cible

```txt
projects/seller_workspace/providers/
  amazon/
    __init__.py
    client.py
    marketplace.py
    parser.py
    service.py
    session.py
    timing.py

  aliexpress/
    __init__.py
    client.py
    parser.py
    service.py
    tokens.py

  vevor/
    __init__.py
    parser.py
    service.py

  aosom/
    __init__.py
    feed.py
    service.py

  tbtrade/
    __init__.py
    feed.py
    service.py

  result.py
```

## Regles de conception

- [x] Garder les fonctions de parsing pures sous forme de fonctions.
- [x] Introduire une classe uniquement si elle porte un etat utile:
  - [x] session HTTP
  - [x] proxy
  - [x] tokens
  - [x] cache feed
  - [x] configuration injectee
- [x] Eviter les classes `Parser` sans etat.
- [x] Accepter `projects/seller_workspace/providers/<provider>/__init__.py` comme facade publique minimale.
- [x] Eviter les wrappers de compatibilite hors `__init__.py` une fois les imports migres.

## Phase 1 - Migrer Vevor

- [x] Creer `projects/seller_workspace/providers/vevor/`.
- [x] Deplacer `projects/seller_workspace/providers/vevor_parsing.py` vers `projects/seller_workspace/providers/vevor/parser.py`.
- [x] Deplacer `projects/seller_workspace/providers/vevor.py` vers `projects/seller_workspace/providers/vevor/service.py`.
- [x] Creer `projects/seller_workspace/providers/vevor/__init__.py`.
- [x] Exposer depuis `__init__.py`:
  - [x] `scrape_vevor`
  - [x] helpers encore utilises par les tests/imports
- [x] Mettre a jour les imports applicatifs.
- [x] Mettre a jour les tests si necessaire.
- [x] Supprimer les anciens fichiers plats:
  - [x] `projects/seller_workspace/providers/vevor.py`
  - [x] `projects/seller_workspace/providers/vevor_parsing.py`
- [x] Lancer les tests cibles Vevor.
- [x] Lancer la suite complete.

## Phase 2 - Migrer AliExpress

- [x] Creer `projects/seller_workspace/providers/aliexpress/`.
- [x] Deplacer `projects/seller_workspace/providers/aliexpress.py` vers `projects/seller_workspace/providers/aliexpress/service.py`.
- [x] Deplacer `projects/seller_workspace/providers/aliexpress_api.py` vers `projects/seller_workspace/providers/aliexpress/client.py`.
- [x] Deplacer `projects/seller_workspace/providers/aliexpress_parser.py` vers `projects/seller_workspace/providers/aliexpress/parser.py`.
- [x] Deplacer `projects/seller_workspace/providers/aliexpress_tokens.py` vers `projects/seller_workspace/providers/aliexpress/tokens.py`.
- [x] Creer `projects/seller_workspace/providers/aliexpress/__init__.py`.
- [x] Exposer l'API publique actuelle depuis `__init__.py`.
- [x] Evaluer `AliExpressClient`:
  - [x] garder des fonctions si les globals restent plus simples
  - [x] ne pas introduire `AliExpressClient` tant que gateway/appkey/appsecret/tokens restent plus simples en fonctions
- [x] Mettre a jour les imports applicatifs.
- [x] Mettre a jour scripts maintenance/diagnostics si necessaire.
- [x] Supprimer les anciens fichiers plats AliExpress.
- [x] Lancer les tests cibles AliExpress.
- [x] Lancer la suite complete.

## Phase 3 - Migrer Amazon

- [x] Creer `projects/seller_workspace/providers/amazon/`.
- [x] Deplacer `projects/seller_workspace/providers/amazon.py` vers `projects/seller_workspace/providers/amazon/service.py`.
- [x] Deplacer `projects/seller_workspace/providers/amazon_http.py` vers `projects/seller_workspace/providers/amazon/client.py` ou `projects/seller_workspace/providers/amazon/http.py`.
- [x] Deplacer `projects/seller_workspace/providers/amazon_session.py` vers `projects/seller_workspace/providers/amazon/session.py`.
- [x] Deplacer `projects/seller_workspace/providers/amazon_timing.py` vers `projects/seller_workspace/providers/amazon/timing.py`.
- [x] Deplacer `projects/seller_workspace/providers/amazon_marketplace.py` vers `projects/seller_workspace/providers/amazon/marketplace.py`.
- [x] Deplacer `projects/seller_workspace/providers/amazon_parser.py` vers `projects/seller_workspace/providers/amazon/parser.py`.
- [x] Creer `projects/seller_workspace/providers/amazon/__init__.py`.
- [x] Exposer l'API publique actuelle depuis `__init__.py`.
- [x] Evaluer `AmazonClient`:
  - [x] session HTTP
  - [x] proxy UK
  - [x] warmup
  - [x] retry CAPTCHA/contexte UK
- [x] Migrer les imports progressivement.
- [x] Supprimer les anciens fichiers plats Amazon.
- [x] Lancer les tests cibles Amazon.
- [x] Lancer la suite complete.

## Phase 4 - Migrer AOSOM

- [x] Creer `projects/seller_workspace/providers/aosom/`.
- [x] Deplacer la logique feed/cache vers `projects/seller_workspace/providers/aosom/feed.py`.
- [x] Deplacer l'orchestration scraping vers `projects/seller_workspace/providers/aosom/service.py`.
- [x] Creer `projects/seller_workspace/providers/aosom/__init__.py`.
- [x] Evaluer une classe `AosomFeedCache` si le cache devient plus clair.
- [x] Mettre a jour les imports.
- [x] Supprimer `projects/seller_workspace/providers/aosom.py`.
- [x] Lancer les tests cibles AOSOM.
- [x] Lancer la suite complete.

## Phase 5 - Migrer TBTrade

- [x] Creer `projects/seller_workspace/providers/tbtrade/`.
- [x] Deplacer la logique feed/cache vers `projects/seller_workspace/providers/tbtrade/feed.py`.
- [x] Deplacer l'orchestration scraping vers `projects/seller_workspace/providers/tbtrade/service.py`.
- [x] Creer `projects/seller_workspace/providers/tbtrade/__init__.py`.
- [x] Evaluer une classe `TbtradeFeedCache` si le cache devient plus clair.
- [x] Mettre a jour les imports.
- [x] Supprimer `projects/seller_workspace/providers/tbtrade.py`.
- [x] Lancer les tests cibles TBTrade.
- [x] Lancer la suite complete.

## Phase 6 - Nettoyage final

- [x] Remplacer les imports anciens restants.
- [x] Verifier qu'aucun ancien fichier plat provider n'est reference:

```bash
grep -R "providers\\.amazon\\|providers\\.aliexpress\\|providers\\.vevor\\|providers\\.aosom\\|providers\\.tbtrade" -n . --exclude-dir=.venv
```

- [x] Verifier la racine de `projects/seller_workspace/providers/`:

```bash
find providers -maxdepth 1 -type f | sort
```

- [x] Mettre a jour `projects/seller_workspace/docs/PROJECT_STRUCTURE.md`.
- [x] Mettre a jour cette roadmap.
- [x] Lancer la suite complete.
- [x] Confirmer la couverture globale.

## Suite 1 - Qualite code et bonnes pratiques

- [x] Ajouter un outillage lint/format adapte au projet:
  - [x] `flake8` pour les erreurs de style et imports inutilises.
  - [x] `black` pour un formatage Python stable.
  - [x] `isort` pour l'ordre des imports.
  - [x] `mypy` uniquement sur les modules les plus stables ou metier.
- [x] Ajouter les dependances choisies dans un fichier dev dedie.
- [x] Ajouter une configuration projet:
  - [x] `.flake8`.
  - [x] configuration format/imports dans `pyproject.toml`.
  - [x] exclusions explicites pour `.venv`, `cache`, `logs`, `backups`, `data`, `locks` et `tests/fixtures`.
- [x] Ajouter une commande de verification locale:
  - [x] `pytest`.
  - [x] lint.
  - [x] format check.
  - [x] import check.
  - [x] typage cible.
- [x] Documenter cette commande dans `projects/seller_workspace/docs/PROJECT_STRUCTURE.md`.
- [x] Corriger les alertes progressivement, module par module, sans gros refactor global.
- [x] Auditer les couplages inutiles:
  - [x] supprimer les imports morts detectes par `flake8`.
  - [x] rediriger les helpers Amazon marketplace vers `providers.amazon.marketplace`.
  - [x] retirer les expositions AliExpress inutiles (`PROJECT_ROOT`).
  - [x] limiter les exceptions lint aux contraintes documentees (scripts CLI avec `sys.path`, `__init__.py` publics).
- [x] Garder la couverture globale au-dessus de 95% apres chaque vague de corrections.
- [x] Ajouter une surveillance automatique de taille des modules providers:
  - [x] `projects/seller_workspace/scripts/quality/check_provider_sizes.py`.
  - [x] seuil courant: 300 lignes par module provider hors `__init__.py`.
  - [x] execution integree dans `projects/seller_workspace/scripts/check_quality.sh`.

## Suite 2 - Forfaits shop, tarification TTC et limite CSV

- [x] Auditer la table existante de forfait/tarification:
  - [x] identifier son nom exact.
  - [x] identifier les colonnes forfait, shop, devise, prix HT/TTC existantes.
  - [x] verifier comment les Google Sheets recuperent deja la tarification TTC associee au shop lie.
  - [x] implementer la priorite `listingCounters.count` puis fallback historique sur les tranches `prices.min`/`prices.max`.
- [x] Formaliser la regle metier de tarification mensuelle GBP:
  - [x] forfait 200: `TTC = (11 GBP HT + 1 GBP HT) * 1.20 = 14.40 GBP TTC`.
  - [x] forfait 400: `TTC = (22 GBP HT + 1 GBP HT) * 1.20 = 27.60 GBP TTC`.
  - [x] forfait 600: `TTC = (33 GBP HT + 1 GBP HT) * 1.20 = 40.80 GBP TTC`.
  - [x] forfait 800: `TTC = (44 GBP HT + 1 GBP HT) * 1.20 = 54.00 GBP TTC`.
  - [x] forfait 1000: `TTC = (55 GBP HT + 1 GBP HT) * 1.20 = 67.20 GBP TTC`.
- [x] Ajouter un test unitaire de calcul TTC:
  - [x] verifier le montant HT de souscription.
  - [x] verifier le frais de conversion fixe `1 GBP HT`.
  - [x] verifier le taux TVA `20%`.
  - [x] verifier le TTC final en GBP.
- [x] Ajouter ou adapter le repository shop/forfait:
  - [x] recuperer le forfait rattache au shop.
  - [x] recuperer la devise du shop.
  - [x] recuperer la tarification TTC a exposer aux Google Sheets.
  - [x] couvrir le cas exemple: shop `11` Malanu, forfait `400`, devise `GBP`, TTC `27.60`.
- [x] Mettre a jour la generation Google Sheets si necessaire:
  - [x] afficher ou synchroniser la tarification TTC associee au shop lie.
  - [x] verifier que les donnees forfait/devise ne sont pas dupliquees hors repository.
- [x] Appliquer la regle metier CSV:
  - [x] le nombre de produits exportes doit correspondre au forfait rattache au shop.
  - [x] si l'onglet `Listing` contient plus de produits que le forfait, exporter uniquement les X premiers produits.
  - [x] exemple: forfait `400`, onglet `Listing` avec `401` produits, CSV avec les `400` premiers produits.
  - [x] conserver l'ordre de l'onglet `Listing` pour determiner les "premiers" produits.
- [x] Ajouter des tests d'export CSV:
  - [x] forfait 200 limite a 200 lignes produits.
  - [x] forfait 400 limite a 400 lignes produits.
  - [x] listing inferieur au forfait exporte toutes les lignes.
  - [x] listing superieur au forfait tronque sans erreur.
  - [x] headers CSV conserves et non comptes comme produits.
- [x] Lancer les tests cibles:
  - [x] tests repository shop/forfait.
  - [x] tests Google Sheets tarification.
  - [x] tests export CSV.
- [x] Lancer la suite complete.

## Suite 3 - Zero legacy projet

- [x] Supprimer les facades et wrappers de compatibilite hors `__init__.py`:
  - [x] supprimer `projects/seller_workspace/product/repository.py`.
  - [x] remplacer les imports applicatifs par `product.selection_repository`.
  - [x] supprimer `shop.export.sendExport`.
  - [x] supprimer les wrappers export inutilises avant suppression du module commun historique.
  - [x] auditer les wrappers restants avant suppression du module commun historique.
  - [x] deplacer les helpers references/insertion produit vers `core/product_records.py`.
  - [x] supprimer le module commun historique et migrer ses usages vers des modules explicites.
- [x] Supprimer les noms historiques restants:
  - [x] remplacer les mentions `fallback legacy` par `fallback historique` ou par un nom metier clair.
  - [x] supprimer les commentaires TODO obsoletes ou les convertir en taches de roadmap.
  - [x] verifier les scripts `projects/seller_workspace/scripts/app_actions/` pour distinguer vrais points d'entree cron/app et facades inutiles.
- [x] Verifier les fichiers a la racine:
  - [x] garder uniquement `app.py`, `start.sh` et la configuration projet.
  - [x] documenter explicitement chaque fichier racine conserve.
- [x] Nettoyer `ops/root_crontab.txt` des entrees hors projet et des cron desactives historiques.
- [x] Verifier les imports interdits:

```bash
grep -R "product\\.repository\\|sendExport\\|common_utils\\|sheets_repository" -n . --exclude-dir=.venv
```

- [x] Lancer les tests cibles apres chaque suppression.
- [x] Lancer la suite complete.

## Definition of done

- [x] `pytest` complet vert.
- [x] Couverture globale superieure a 95%.
- [x] Plus aucun provider plat historique.
- [x] Les imports publics passent par les packages provider.
- [x] Les `__init__.py` restent courts et stables.
- [x] Pas de classe ajoutee sans etat ou benefice clair.
