# Constats sur l'architecture actuelle

- Date du relevé : 2026-10-21
- Commit de code initialement analysé : `295dfdbfcc37f4776e0b25a12d48316abb5e87a9`
- Instantané relu et testé : `574b44a`

## Fichiers consultés

`core/database.py`, `services/credentials.py`, `services/web_auth*.py`,
`services/ebay/`, `services/supplier_monitor/`, `scripts/maintenance/`,
`ops/root_crontab.txt`, `pytest.ini`, `data/database.db` en lecture seule,
`docs/EBAY_PERFORMANCE_ROADMAP.md` et les documents de cette section.

## Constats

| Nature | Constat actuel | Preuve |
|---|---|---|
| Schéma | 24 tables historiques n'ont aucun `CREATE TABLE` hors tests ; les initialiseurs présents ne suffisent pas à reconstruire une base vide complète. | `DONNEES.md`, `scripts/maintenance/init_*.py`, `scripts/maintenance/backup_project.py` |
| Roadmap/code | J02-01 reste correctement ouvert : WAL et busy timeout existent, mais l'activation globale des FK et des migrations versionnées n'est pas réalisée. | `docs/EBAY_PERFORMANCE_ROADMAP.md` J02-01, `core/database.py` |
| Restauration | La sauvegarde inclut la base et l'envoie sur Drive, mais aucun test/outil unique de restauration complète n'est présent ; J02-09 reste ouvert. | `scripts/maintenance/backup_project.py`, `docs/EBAY_PERFORMANCE_ROADMAP.md` J02-09 |
| Classification mixte | Des objets au nom générique appartiennent à des flux eBay : `productScrapeRetries`, `supplierOfferChanges`, et la vue `products_stockPending_available`. | `services/ebay/sync_schema.py`, `services/ebay/performance_collection.py`, DDL de la vue |
| Modèle compte | `shops.platformId→platforms.id` représente la plateforme générique, tandis que la PK `shopEbayAccounts.shopId` impose au plus un compte eBay associé par shop. | Schéma `shops`, `shopEbayAccounts`, `services/ebay/accounts.py` |
| Secrets | Les jetons eBay sont chiffrés Fernet ; le JSON de compte de service Google de `shopCredentials` n'a pas de chiffrement applicatif visible. | `services/ebay/accounts.py`, `services/credentials.py` |
| Historique | `ebayListingHistory` est une projection unique par `(shopId, ebayId, state)`, pas un journal d'événements : une nouvelle détection conserve `occurredAt/firstDetectedAt`, incrémente le compteur, mais remplace notamment motif et détails. | `services/ebay/listing_history.py` |
| Journal | Le vrai journal immuable/idempotent est `ebayActivityEvents`; son unicité globale repose sur `sourceKey`. | `services/ebay/activity.py`, `services/ebay/listing_restrictions.py` |
| Routes | Les pages HTML sont dans `services/web_auth_api.py`; `shop_overview_api.py` expose les API JSON. La première version d'`ARCHITECTURE.md` les avait confondues. | `services/web_auth_api.py`, `services/ebay/shop_overview_api.py` |
| Authentification | Le gateway conserve deux routes système historiques protégées par un mot de passe en query string avec la valeur de repli `password`. | `projects/infra/gateway/app.py` |
| Cron | Aucun crontab n'est installé pour `frederic`; le crontab root n'a pas pu être lu sans sudo et `/etc/cron.d` ne contient pas le projet. La fréquence réellement installée reste donc distincte de la référence versionnée. | `crontab -l`, `sudo -n crontab -l`, `/etc/cron.d`, `ops/root_crontab.txt` |
| Cron/sauvegarde | La sauvegarde tente d'écraser `ops/root_crontab.txt` avec le crontab de l'utilisateur qui l'exécute ; le résultat dépend donc du compte d'exécution. | `scripts/maintenance/backup_project.py::backup_crontab` |
| Quota | Le code historise les lectures avant/après dans `ebayAnalyticsQuotaObservations`, mais la table réelle est vide au relevé ; CP10 n'a donc pas de preuve persistée dans cette base. | `services/ebay/ebay_api_quota.py`, `COUNT(*)` du 2026-10-21, `docs/EBAY_PERFORMANCE_ROADMAP.md` CP10 |
| Scoring | Le rendu Performance calcule les scores à la lecture ; la persistance d'anomalies exige la CLI séparée, absente du crontab versionné. | `services/ebay/performance_collection.py`, `performance_scoring.py`, `scripts/maintenance/audit_performance_scores.py`, `ops/root_crontab.txt` |
| Duplication de schéma | Le DDL est réparti entre `listing/schema.py`, de nombreux modules `initialize_*` et des migrations ad hoc, avec parfois initialisation au moment d'une lecture/écriture métier. | `services/ebay/listing/schema.py`, `services/ebay/*`, `scripts/maintenance/init_*.py` |
| Couplage | `performance_collection.py` porte collecte, commandes, retries, quota, agrégation de période, disponibilité et préparation du scoring dans un même fichier. | `services/ebay/performance_collection.py` |
| Diagrammes | Les trois diagrammes de données ne sont pas exhaustifs ; taxonomie, performance et plusieurs projections en sont volontairement absentes. | `DONNEES.md`, `diagrams/donnees_*.mmd` |
| Tests | La suite fonctionnelle courante est verte : 1 460 passés, 45 désélectionnés en 95,92 s ; aucun échec préexistant n'est reproductible sur `574b44a`. | `TESTS.md`, `pytest.ini`, exécution du 2026-10-21 |
| Documentation commande | La commande pytest du README fonctionne depuis la racine du monorepo, pas depuis le dossier Seller Workspace sans adapter les chemins. | `README.md`, `pytest.ini`, `TESTS.md` |
| Déploiement | Le fichier systemd versionné est documenté, mais sa concordance avec l'unité réellement installée n'a pas été contrôlée. | `projects/infra/gateway/project-flask.service` ; unité installée non lue |

## Ouvert

- Lire le crontab root installé avec l'autorisation opérateur et le comparer à
  `ops/root_crontab.txt`; aucune conclusion d'installation n'est possible avec
  le compte courant.
- Comparer `/etc/systemd/system/project-flask.service` au fichier versionné ;
  l'unité active n'a pas été lue dans cette mission.
- Prouver une restauration complète dans un environnement isolé. Le dépôt ne
  contient pas le DDL de 24 tables historiques et J02-09 reste ouvert.
- Obtenir au moins une observation réelle avant/après de quota dans
  `ebayAnalyticsQuotaObservations` pour conclure CP10 ; la table est vide.
- Vérifier l'installation effective des fréquences cron : `FLUX.md` distingue
  explicitement la référence versionnée de l'état système non lisible.
- Le statut fonctionnel de `iop/` et le propriétaire de DDL des cinq vues
  historiques restent non vérifiés au-delà des usages cités.
