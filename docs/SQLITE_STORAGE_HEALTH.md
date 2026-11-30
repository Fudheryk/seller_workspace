# Monitoring du stockage SQLite

Date : 22 octobre 2026

Le plan de montée en charge et les priorités opérationnelles associées sont
documentés dans
[SUPPLIER_MONITOR_CAPACITY_PLAN.md](SUPPLIER_MONITOR_CAPACITY_PLAN.md).

## Architecture

`scripts/maintenance/check_sqlite_storage_health.py` ouvre `database.db` avec
`mode=ro` et `PRAGMA query_only=ON`. Il mesure la taille de la base et du WAL,
l'utilisation du filesystem, les pages SQLite, toutes les tables et leurs
index, puis contrôle les rétentions existantes. Il ne fait aucun `DELETE`,
`DROP`, `VACUUM` ou checkpoint.

L'historique est un fichier JSON atomique dans
`runtime/cache/sqlite-storage-health-history.json`. Il est limité à 35 jours
et 64 snapshots. Aucune nouvelle table de monitoring n'est créée.

Les politiques restent la propriété des modules existants :

- Supplier Monitor : 14 jours pour `catalog/succeeded`, 31 jours pour
  `catalog/failed`, constantes de `supplier_monitor/repository.py` ;
- métriques quotidiennes : 180 jours, alignés sur la fenêtre du score, constante de
  `ebay/listing_daily_metrics.py` ;
- notifications eBay : 30 jours, constante de `ebay/deletion.py`.

## Seuils

| Contrôle | Warning | Critical |
| --- | ---: | ---: |
| Filesystem utilisé | 85 % | 92 % |
| WAL | 100 MB | 250 MB |
| Croissance sur 7 jours | +25 % ou +50 MB | +50 % ou +100 MB |
| Supplier Monitor `lastPrunedAt` | 2 intervalles de 6 h | 4 intervalles de 6 h |

Une alerte de croissance en pourcentage exige également au moins 10 MB de
croissance absolue. Cela empêche une petite table passant de 4 à 8 Ko d'être
classée critical.

`ebaySourceCaptures` utilise un plancher relatif de 25 MB, car une campagne de
recapture fournisseur rafraîchit volontairement tout un shop en quelques
heures. Les seuils absolus génériques de 50/100 MB restent applicables. Lors
d'un rafraîchissement, la capture remplacée est supprimée dès qu'aucun brouillon
produit ne la référence plus, afin d'éviter une croissance cumulative.

Les données expirées restent visibles comme métriques, sans alerte pendant la
fenêtre normale précédant la purge :

- Supplier Monitor : grâce de 6 heures, égale à
  `HISTORY_PRUNE_INTERVAL_SECONDS`; `lastPrunedAt` reste le signal principal ;
- notifications de suppression eBay : grâce explicite de 7 jours, car la purge
  est opportuniste et dépend d'une nouvelle réception ;
- métriques quotidiennes eBay : grâce de 2 jours, cohérente avec la collecte et
  la purge quotidiennes tout en tolérant un passage manqué.

Seules les lignes plus anciennes que rétention + grâce sont `overdue` et
produisent un warning. Elles deviennent critical si elles sont encore overdue
dans deux snapshots séparés d'au moins une période de grâce, ou si leur âge
dépasse rétention + deux périodes de grâce. Deux snapshots rapprochés ne
peuvent donc pas, à eux seuls, produire un critical.

Les variables `SQLITE_STORAGE_FS_WARNING_PERCENT`,
`SQLITE_STORAGE_FS_CRITICAL_PERCENT`, `SQLITE_STORAGE_WAL_WARNING_MB`,
`SQLITE_STORAGE_WAL_CRITICAL_MB`, `SQLITE_STORAGE_GROWTH_WARNING_PERCENT`,
`SQLITE_STORAGE_GROWTH_CRITICAL_PERCENT`,
`SQLITE_STORAGE_GROWTH_WARNING_MB` et
`SQLITE_STORAGE_GROWTH_CRITICAL_MB` remplacent les valeurs par défaut. Les
options CLI homonymes sans le préfixe sont également disponibles.

## Exécution

```bash
projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.check_sqlite_storage_health
projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.check_sqlite_storage_health --json
```

Le crontab versionné lance la commande tous les jours à 06:50 sous `flock`,
depuis la racine `/home/frederic/project` afin que le package `projects` soit
résolu dans l'environnement minimal de cron. Il s'exécute après la collecte
Performance de 06:20 et écrit dans
`runtime/logs/sqlite-storage-health.log`.

Le Health global horaire (`hourly_healthcheck.py`) vérifie que le dernier
snapshot quotidien a moins de 30 heures, puis collecte une vue SQLite courante
en lecture seule et l'évalue contre l'historique quotidien. Cette vue horaire
n'est pas ajoutée aux 64 snapshots afin de préserver la référence de croissance
sur sept jours. Elle remplace atomiquement
`runtime/cache/sqlite-storage-health-current.json`, lu par la page Santé afin
qu'un incident résolu ne reste pas affiché comme actif. Un warning reste
compatible avec un Health global OK. Un
critical, un snapshot absent ou un snapshot quotidien vieux de plus de 30
heures rend le Health global KO. L'email est alors envoyé exclusivement par
`hourly_healthcheck.send_alert_email`, comme pour les autres contrôles.

La rétention Supplier Monitor est également déclenchée chaque heure par
`prune_supplier_monitor_history.py`. Son garde-fou de six heures évite les
purges inutiles et rend la maintenance indépendante des réclamations de jobs
par l'extension.

Le checker écrit ses événements structurés dans le journal d'activité existant
via `core.logging.log_activity`. Chaque événement contient `severity`, `check`,
`resource`, `current`, `reason` et `timestamp`. Il ne possède aucun code SMTP et
ne crée aucune table ou journal parallèle.

Codes de sortie : `0` OK, `1` warning, `2` critical, `3` erreur technique du
monitoring.

## Exemples

```text
SQLite storage health: OK
database: 374.00 MB
WAL: 0.03 MB
filesystem: 72.00% used
alerts:
  none
```

```text
SQLite storage health: WARNING
database: 374.00 MB
WAL: 118.00 MB
filesystem: 87.00% used
alerts:
  [WARNING] check=filesystem_usage resource=/home/frederic/project current=87.0 reason=>= 85.0%
  [WARNING] check=wal_size resource=database.db-wal current=123731968 reason=>= 104857600 bytes
```

Une sortie JSON complète est obtenue avec `--json`; elle contient le snapshot,
les rétentions, l'état des purges et la liste structurée des alertes.
