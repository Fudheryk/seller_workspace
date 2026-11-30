# Plan de capacité Supplier Monitor

**État :** référence opérationnelle  
**Dernière mesure :** 2026-11-22  
**Dernière modification :** 2026-11-22  
**Périmètre :** produits surveillés, agents Chrome, API Supplier Monitor,
traitement des observations et stockage SQLite.

## Conclusion

L'architecture actuelle peut absorber une augmentation progressive du nombre
de produits et d'agents. La priorité immédiate n'est cependant pas le CPU ou la
RAM : le filesystem est déjà utilisé à 90 %. Après extension du disque, SQLite
reste adapté à une montée modérée si elle est mesurée par paliers.

SQLite fonctionne en WAL et accepte les lectures pendant une écriture, mais ne
possède toujours qu'un écrivain à la fois. Ajouter des ressources serveur ne
supprime donc pas la sérialisation des transactions d'écriture.

## Instantané de référence

Mesures relevées sur `data/database.db` et `data/crawl_history.db` le
22 novembre 2026 :

| Indicateur | Valeur |
| --- | ---: |
| Agents ayant traité un job sur 24 h | 2 |
| Produits fournisseur éligibles liés à une annonce | 2 367 |
| Jobs créés sur 24 h | 13 795 |
| Observations reçues sur 24 h | 13 790 |
| Observations en attente d'application | 4 |
| Jobs Supplier Monitor conservés | 180 829 |
| Observations Supplier Monitor conservées | 181 219 |
| Taille de la base principale | environ 472 Mo |
| Tables et index Supplier Monitor | environ 213 Mo |
| Historique crawl séparé | environ 89 Mo, plafond 100 Mo |
| WAL au moment du relevé | environ 145 Ko |
| Filesystem racine | 15 Go, 90 % utilisés, 1,6 Go disponibles |

Cet instantané indique que le processeur d'observations suit la charge actuelle.
Le faible nombre de lignes en attente et le petit WAL ne montrent pas de
contention soutenue au moment du relevé. L'espace disque disponible est en
revanche insuffisant pour engager sereinement une forte croissance.

## Modèle de croissance

Un produit redevient éligible deux heures après sa dernière actualisation. À
capacité suffisante, le plafond est donc approximativement :

```text
contrôles par jour = produits surveillés × 12
lignes de succès conservées = contrôles par jour × 14 jours
```

Les échecs sont conservés 31 jours. La mesure actuelle représente environ
1,2 Ko par couple job/observation avec ses index dans la base principale.

| Produits surveillés | Contrôles/jour au maximum | Stockage technique sur 14 jours |
| ---: | ---: | ---: |
| 1 000 | 12 000 | environ 200 Mo |
| 5 000 | 60 000 | environ 1 Go |
| 10 000 | 120 000 | environ 2 Go |

Ces estimations ne comprennent pas les autres tables, le WAL, les sauvegardes,
les logs et l'espace temporaire nécessaire aux opérations de maintenance. Une
purge SQLite libère des pages réutilisables, mais ne garantit pas une réduction
immédiate de la taille du fichier principal.

## Comportement des agents

- Un agent conserve jusqu'à cinq leases localement, mais ne scrape qu'un produit
  à la fois. Plusieurs navigateurs apportent donc le parallélisme réel.
- Les tickets, leases et clés d'idempotence empêchent normalement deux agents
  d'appliquer deux fois la même observation.
- Chaque claim exécute actuellement la détection globale des produits dus avant
  de réserver ses jobs. Beaucoup d'agents augmentent donc aussi le nombre de
  scans et de transactions `BEGIN IMMEDIATE`.
- Les circuits CAPTCHA sont isolés par agent et domaine. Ajouter des agents peut
  multiplier la pression sur un fournisseur même si chaque agent se protège
  individuellement.
- Une fois tous les produits contrôlés dans la fenêtre de deux heures, ajouter
  des agents n'améliore plus la fraîcheur.

## Priorités

### P0 — Augmenter la capacité disque avant les agents

À réaliser avant toute montée de charge :

1. étendre le filesystem à au moins 30 Go; 50 Go donnent une marge plus saine
   pour la base, les sauvegardes et les logs;
2. conserver les fichiers SQLite sur un disque local SSD/NVMe, pas sur un
   partage réseau généraliste;
3. vérifier qu'une sauvegarde complète dispose également de suffisamment
   d'espace et peut être restaurée;
4. relancer le contrôle de santé SQLite après extension.

Critère de sortie P0 : filesystem inférieur à 70 % après extension, sauvegarde
vérifiée et aucune alerte active de rétention ou de WAL.

### P1 — Monter les agents par paliers

Ordre recommandé :

1. conserver la mesure de référence avec 2 agents;
2. passer à 4 agents pendant 24 à 48 heures;
3. passer à 6 agents seulement si le palier précédent reste stable;
4. arrêter d'ajouter des agents lorsque la majorité des produits respecte déjà
   la cadence de deux heures.

Un palier est interrompu si l'un des signaux suivants apparaît :

- erreur `database is locked`;
- plus de 500 observations en attente ou une attente supérieure à 5 minutes;
- expiration répétée de leases ou échecs de heartbeat;
- WAL supérieur au seuil warning de 100 Mo;
- filesystem à 85 % ou plus;
- purge Supplier Monitor en retard;
- hausse durable des CAPTCHA ou des blocages fournisseur.

### P2 — Optimiser le chemin SQLite avant une forte croissance

À planifier si 6 agents ne suffisent plus ou si les transactions commencent à
attendre :

- sortir `enqueue_due_browser_jobs` du chemin de chaque claim et le déclencher
  une seule fois par ordonnanceur;
- mesurer la durée et le plan SQL de la sélection des produits dus;
- conserver des transactions courtes et regrouper les écritures compatibles;
- augmenter la limite du processeur, actuellement 100 observations par minute,
  uniquement après un test de charge;
- suivre séparément la latence des routes `claim`, `heartbeat` et
  `observations`;
- vérifier la durée des purges et les checkpoints WAL.

### P3 — Préparer PostgreSQL lorsque SQLite devient la limite

Une migration n'est pas requise pour la charge actuelle. Elle devient prioritaire
si plusieurs de ces conditions se répètent malgré P2 :

- contention d'écriture ou erreurs de verrouillage;
- WAL durablement élevé ou checkpoints perturbant l'API;
- retard d'observations impossible à résorber;
- dizaines d'agents actifs;
- plusieurs dizaines de milliers de produits surveillés;
- besoin de plusieurs processus serveurs écrivant réellement en parallèle.

La file Supplier Monitor, ses leases et ses observations constituent le premier
périmètre logique à isoler ou migrer. L'idempotence et les transitions d'état
doivent être conservées pendant la migration.

## Ressources serveur utiles

| Ressource | Impact attendu |
| --- | --- |
| Espace disque | Prioritaire; absorbe la rétention, les sauvegardes et les pics. |
| IOPS/latence SSD | Très utile pour les transactions et checkpoints SQLite. |
| RAM | Améliore le cache fichier, mais ne crée pas plusieurs écrivains SQLite. |
| CPU | Utile pour Flask et les traitements, rarement le premier plafond ici. |
| Nombre de processus web | Améliore les requêtes indépendantes, mais peut accroître la concurrence sur l'écrivain SQLite. |
| Réseau | Utile aux agents, sans corriger les limites fournisseurs ou CAPTCHA. |

## Indicateurs à conserver dans chaque relevé

- nombre de produits surveillés et âge du plus ancien produit dû;
- agents distincts actifs sur 24 heures;
- jobs et observations par heure et par jour;
- observations `pending` et âge de la plus ancienne;
- jobs `queued`, `leased`, `received`, `failed` et `needs_action`;
- erreurs de lease, heartbeat, transport et SQLite;
- taille de la base, du WAL, des tables Supplier Monitor et du filesystem;
- date de la dernière purge et volume supprimé;
- CAPTCHA par fournisseur et par agent;
- durée des routes Supplier Monitor et du traitement minute.

## Fichiers de référence

- `core/database.py` : WAL, timeout SQLite et connexions.
- `services/supplier_monitor/repository.py` : fréquence, leases, rétention,
  claims, observations et purge.
- `services/supplier_monitor/processor.py` : application des observations et
  écritures secondaires.
- `browser_extensions/supplier_monitor/background.js` : file locale et
  exécution séquentielle par navigateur.
- `ops/root_crontab.txt` : traitement minute et purge horaire.
- [SQLITE_STORAGE_HEALTH.md](SQLITE_STORAGE_HEALTH.md) : seuils et alertes.

## Historique

| Date | Changement | Commentaire |
| --- | --- | --- |
| 2026-11-22 | Création du plan de capacité | Mesure de 2 agents, 2 367 produits éligibles, 472 Mo de base et filesystem à 90 %. |

