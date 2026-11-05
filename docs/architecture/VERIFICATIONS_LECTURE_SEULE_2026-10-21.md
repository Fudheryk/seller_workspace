# Vérifications opérationnelles en lecture seule — 21 octobre 2026

- Date du relevé : 2026-10-21
- Instantané de code relu : `574b44a`
- Nature : contrôles en lecture seule, sans appel d'écriture eBay et sans
  modification de la base ou des services.

## Sources consultées

- `runtime/logs/listing-performance.log`
- `data/database.db`, ouverte en lecture seule
- `scripts/maintenance/collect_listing_performance.py`
- `scripts/maintenance/backup_project.py`
- `services/backup.py`
- `services/credentials.py`
- `projects/infra/gateway/app.py`
- `/etc/systemd/system/project-flask.service`
- `/etc/nginx/sites-available/project.conf`
- `pytest.ini` et la collecte pytest avec le marqueur `integration`

## Rapport

| Sujet | Résultat vérifié | Preuve / conséquence |
|---|---|---|
| Quota — exécution du 21/10 | Le cron a démarré le 21/10 à 06:20 sous `root`. Il utilise `/home/frederic/project/projects/infra/.venv/bin/python` et le dépôt `/home/frederic/project`. | `listing-performance.log` appartient à `root:root`, a été modifié à 06:20:20 et le traceback donne le chemin absolu du script. |
| Quota — échec | Le traitement s'arrête avant l'appel Analytics DE sur `UnboundLocalError: save_quota_observation`. Le même échec apparaît les 19, 20 et 21 octobre. | L'import local de `save_quota_observation` dans la branche `--show-quota` fait considérer le nom comme une variable locale dans tout `main()` ; le chemin normal l'utilise avant cette affectation (`collect_listing_performance.py`). |
| Observations de quota | Aucune observation n'a été enregistrée et aucune erreur SQLite n'est en cause. | `ebayAnalyticsQuotaObservations` contient 0 ligne ; l'exception Python intervient avant l'écriture. |
| Métriques du 20/10 | 2 745 lignes existent : 915 `ad_rate`, 915 `title`, 915 `sale_price`. Il n'existe aucune impression, vue, vente ou ligne `ebayListingTrafficDays` pour cette journée. | Ces lignes ont été écrites le 20/10 entre 06:20 et 23:25, pas par le cron du 21/10. La collecte trafic du 20/10 n'a pas abouti. |
| Mot de passe gateway | La variable `PASSWORD` n'est déclarée ni dans l'unité systemd, ni dans `projects/infra/.env`, ni dans l'environnement du gestionnaire systemd. Le processus utilise donc le fallback codé en dur. | `projects/infra/gateway/app.py`, `/etc/systemd/system/project-flask.service`. La valeur n'est pas reproduite. |
| Exposition des routes système | `/scrapAllProducts` et `/crawl` sont joignables hors machine sur les ports publics 5000 en HTTP et 2590 en HTTPS. Une requête sans mot de passe retourne HTTP 400. Sur le HTTPS standard 443, la route testée retourne 404. | Flask écoute sur `0.0.0.0:5000`. Nginx écoute sur `0.0.0.0:2590` et son `location /` transmet tout à Flask. Les contrôles via `w3line.pro:5000` et `w3line.pro:2590` ont atteint les routes. |
| `shopCredentials` | Les shops 1, 11 et 12 stockent le même ensemble de champs Google. `private_key` contient le secret cryptographique en clair dans SQLite. `private_key_id`, `client_email`, `client_id` et `project_id` sont des identifiants sensibles, mais ne sont pas eux-mêmes des secrets d'authentification. | `services/credentials.py`, table `shopCredentials`. Aucun contenu secret n'a été affiché. |
| Sauvegarde Drive | L'archive n'est pas chiffrée par l'application : c'est un ZIP compressé sans mot de passe ni AES. Elle contient explicitement `database.db` et `.env`, puis est envoyée telle quelle vers Drive. | `services/backup.py`, `scripts/maintenance/backup_project.py`. Les protections de transport et de stockage propres à Google restent externes au code. |
| 12 `trackings` orphelins | Ils concernent les produits `53922`, `53973`, `53990`, `53998`, `54003`, `54019`, `54129`, `54148`, `54150`, `54155`, `54187` et `54226`. Aucun n'est référencé par `listings` ou `ebayDiscoveredListings`, actif ou non. | Ils ne concernent aucune annonce actuellement connue. Leurs dernières mises à jour remontent au 30/09/2025. |
| Retry orphelin | Le produit `456` possède encore un retry Amazon `pending / AMAZON_UNCONFIRMED`, mais aucune annonce ni découverte eBay ne le référence. | Ce retry orphelin continue d'être mis à jour ; dernière mise à jour observée le 21/10/2026. |
| `catalogProduct` orphelins | 14 058 liens correspondent à 14 058 produits absents : 5 170 pour le shop 5, 8 874 pour le shop 6 et 14 pour le shop 11. Aucun n'est associé à une annonce ou découverte eBay active. | Les liens ont été créés entre le 16/06/2024 et le 07/02/2026. |
| Date de suppression des produits | Elle ne peut pas être déterminée avec la base actuelle : `products` n'a ni tombstone ni journal de suppression. Les dates de `catalogProduct` prouvent seulement quand le lien a été créé. | Aucun événement de suppression produit n'existe dans `ebayActivityEvents`. L'ancien code Sheets contient une suppression physique dans `sheets/database.py`, désormais bloquée à l'entrée. |
| 45 tests désélectionnés | Ils portent tous le marqueur `integration`, exclu par défaut par `-m "not integration"`. Répartition : 12 VEVOR, 9 TBTrade, 5 AOSOM, 10 Amazon, 7 AliExpress et 2 Google Sheets. | Ils interrogent des pages réelles, des API ou un vrai GSheet et dépendent du réseau, des credentials et de données externes. Les deux tests AliExpress bruts explicitement ignorés par `pytest.ini` sont distincts de ces 45. |
| `backup_crontab` sans crontab | Le fichier `ops/root_crontab.txt` est ouvert avec `w` et donc tronqué avant `crontab -l`. Si l'utilisateur n'a aucun crontab, la commande échoue et l'exception est absorbée, mais le fichier reste vide. La sauvegarde continue et embarque cette version vide. | `scripts/maintenance/backup_project.py::backup_crontab`. |

## Décisions à prendre

1. Corriger le défaut de portée de `save_quota_observation`, puis reprendre la
   collecte du 20/10.
2. Retirer les routes système du réseau public ou les placer derrière
   l'authentification web ; leur fallback actuel n'est pas acceptable.
3. Chiffrer `shopCredentials` et les archives avant envoi sur Drive.
4. Décider d'une purge contrôlée des orphelins avant toute activation globale
   des clés étrangères.
5. Rendre `backup_crontab` atomique : capturer d'abord dans un fichier
   temporaire et remplacer la référence uniquement après succès.

## Ouvert

- Confirmer si les ports publics 5000 et 2590 sont volontairement exposés.
- Retrouver la date de suppression des produits via d'anciennes sauvegardes ou journaux externes.
- Vérifier les permissions de partage et la politique de chiffrement du dossier Drive distant.
- Contrôler pourquoi le retry orphelin `456` continue d'être réactivé.
- Exécuter les 45 tests d'intégration uniquement dans un environnement autorisé et supervisé.
