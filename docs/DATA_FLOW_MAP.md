# DATA_FLOW_MAP

**Projet :** Seller Workspace  
**Phase :** Phase 3 — cartographie, mise à jour après clôture des Phases 5 et 6  
**Date :** 2026-10-22  
**Statut :** Flux documenté, dépendances analytiques découplées, politique de rétention implémentée ; aucune purge de production déclarée

---

## 1. Objectif

Ce document décrit comment les données fournisseur circulent entre :

- le scraping ;
- `supplierMonitorJobs` ;
- `supplierMonitorObservations` ;
- `products` ;
- `trackings` ;
- `supplierOfferChanges` ;
- `crawl_history.db` ;
- les analytics eBay ;
- les APIs / UI.

Le document distingue :

- les données d'état courant ;
- les données de transit ;
- les historiques métier ;
- les historiques techniques ;
- les duplications nécessaires ;
- les duplications dont la suppression pourra être simulée puis exécutée dans les phases suivantes.

---

## 2. Vue générale du flux

```text
Supplier scraping
        │
        ▼
supplierMonitorJobs
        │
        ▼
supplierMonitorObservations
        │
        ├──────────────► crawl_history.db
        │                 audit technique borné
        │
        ▼
      processor
        │
        ├──► products
        │     état courant
        │
        ├──► trackings
        │     historique disponibilité
        │
        └──► supplierOfferChanges
              historique changements prix / shipping

Analytics eBay / performance_collection
        ▲
        │
        ├── trackings
        └── supplierOfferChanges

supplierMonitorObservations
        └── aucune lecture historique par performance_collection
```

---

## 3. Rôle de chaque stockage

### `supplierMonitorJobs`

Rôle principal :

- queue d'exécution Supplier Monitor ;
- rattachement produit / shop / provider ;
- état d'exécution ;
- gestion lease / retry ;
- corrélation technique ;
- audit opérationnel de court terme.

Ce n'est pas une source de vérité métier destinée à porter l'historique long terme des prix ou disponibilités.

---

### `supplierMonitorObservations`

Rôle principal :

- réception du résultat brut d'un job Supplier Monitor ;
- idempotence ;
- payload fournisseur ;
- statut d'application ;
- erreur d'application ;
- transit vers l'état courant et les historiques compacts.

Colonnes métier présentes :

- `resultState`
- `price`
- `itemPrice`
- `shippingPrice`
- `quantity`
- `title`
- `observedAt`

Colonnes techniques / audit présentes :

- `idempotencyKey`
- `contractVersion`
- `provider`
- `receivedAt`
- `evidenceJson`
- `applyStatus`
- `appliedAt`
- `applyError`

Cette table est une table opérationnelle de transit / preuve brute. Depuis la
Phase 5, elle n'est plus une source historique de Performance eBay.

---

### `products`

Rôle principal :

**état courant canonique du produit fournisseur.**

Champs concernés :

- `url`
- `title`
- `price`
- `quantity`
- `online`
- `updated`

`products` représente le présent, pas l'historique.

---

### `trackings`

Rôle principal :

**historique durable de disponibilité fournisseur.**

Structure :

- `productId`
- `available`
- `created`
- `updated`

Le code analytics décrit explicitement cette table comme l'historique durable de disponibilité.

Elle doit être considérée comme la source historique métier de disponibilité, sauf découverte contraire dans une phase ultérieure.

---

### `supplierOfferChanges`

Rôle principal :

**historique compact des changements d'offre fournisseur.**

Structure :

- `productId`
- `field`
- `value`
- `observedAt`
- `source`

Champs observés :

- `supplier_price`
- `supplier_shipping`

Cette table ne stocke que les changements et évite donc les rechecks identiques.

---

### `crawl_history.db`

Rôle principal :

**audit technique du crawling.**

Il conserve notamment :

- run ;
- tentatives ;
- code résultat ;
- durée ;
- captcha ;
- signaux ;
- titre observé ;
- disponibilité ;
- confiance ;
- décision.

Politique actuelle :

- rétention par défaut : 31 jours ;
- plafond : 100 MB ;
- cible après maintenance : 90 MB.

Il ne doit pas être confondu avec l'historique métier.

---

### Politique de rétention Supplier Monitor validée

- job `catalog/succeeded` : 14 jours selon `completedAt` ;
- job `catalog/failed` : 31 jours selon `completedAt` ;
- autre `jobKind` : jamais concerné par cette politique ;
- statut non terminal : jamais concerné par cette politique ;
- `supplierMonitorEvents` et `supplierMonitorObservations` : supprimés
  uniquement avec leur job `catalog` parent expiré, avant le parent.

Les références sémantiques des observations sont `appliedAt` pour `applied` et
`failed`, et `receivedAt` pour `ignored`. Elles servent aux mesures et aux
contrôles temporels ; les observations n'ont pas de purge autonome par âge.

Pour `crawl_history.db`, la référence reste `observed_at`, avec 31 jours de
rétention, un maximum de 100 MB et une cible de 90 MB.

Cette politique est définie et implémentée. Aucune purge de production n'est
déclarée ici.

---

## 4. Flux par type d'information

| Information | Capture initiale | Transit / brut | État courant | Historique métier | Audit technique | Analytics |
|---|---|---|---|---|---|---|
| Prix fournisseur | scraper | `supplierMonitorObservations.price` | `products.price` | `supplierOfferChanges` | `crawl_history.db` partiellement | oui |
| Shipping | scraper | `supplierMonitorObservations.shippingPrice` | pas identifié comme état courant canonique dans `products` | `supplierOfferChanges` | partiel | oui |
| Disponibilité | scraper | `supplierMonitorObservations.resultState/quantity` | `products.quantity`, `products.online` | `trackings` | `crawl_history.db` | oui |
| Titre | scraper | `supplierMonitorObservations.title` | `products.title` | aucun historique métier dédié identifié | `crawl_history.db` | usage à surveiller |
| URL source | job / catalogue | `supplierMonitorJobs.sourceUrl` | `products.url` | aucun historique dédié | non principal | non identifié comme besoin historique |
| Evidence brute | scraper | `supplierMonitorObservations.evidenceJson` | aucune | aucune | rôle audit brut | non identifié comme historique métier cible |
| Résultat technique crawl | scraper | observation / crawl metadata | aucune | aucune | `crawl_history.db` | fiabilité / diagnostic |
| Date d'observation | scraper | `observedAt` | `products.updated` pour l'état courant | `trackings`, `supplierOfferChanges` | `crawl_history.db` | oui |

---

## 5. Duplications confirmées

### D1 — disponibilité

Stockée ou dérivable dans :

- `supplierMonitorObservations`
- `products`
- `trackings`
- `crawl_history.db`

Qualification :

**Duplication confirmée et partiellement justifiée.**

Justification :

- `products` = état courant ;
- `trackings` = historique métier ;
- `crawl_history.db` = audit technique ;
- `supplierMonitorObservations` = transit brut.

État après Phase 5 :

Performance lit `trackings` comme historique durable de disponibilité et ne
relit plus les observations brutes.

---

### D2 — prix fournisseur

Stocké dans :

- `supplierMonitorObservations.price`
- `products.price`
- `supplierOfferChanges`
- audit technique selon le chemin de crawl

Qualification :

**Duplication confirmée et partiellement justifiée.**

Justification :

- `products.price` = valeur actuelle ;
- `supplierOfferChanges` = historique compact ;
- observation = résultat brut.

État après Phase 5 :

`performance_collection` utilise uniquement
`supplierOfferChanges(field='supplier_price')` pour cet historique.

---

### D3 — shipping fournisseur

Stocké dans :

- `supplierMonitorObservations.shippingPrice`
- `supplierOfferChanges`

Qualification :

**Duplication confirmée.**

La source métier historique validée est
`supplierOfferChanges(field='supplier_shipping')`. La lecture directe du
shipping brut par Performance a été supprimée en Phase 5.

---

### D4 — titre

Stocké dans :

- `supplierMonitorObservations.title`
- `products.title`
- `crawl_history.db`

Qualification :

**Duplication confirmée.**

Le titre courant appartient à `products`.

La conservation longue du titre dans chaque observation brute n'est pas encore justifiée fonctionnellement.

---

### D5 — URL source

Stockée dans :

- `supplierMonitorJobs.sourceUrl`
- `products.url`

Qualification :

**Duplication confirmée.**

Cette duplication peut être nécessaire pendant l'exécution d'un job pour figer la cible exacte au moment de la création.

La nécessité de conserver `sourceUrl` dans les jobs anciens doit être évaluée séparément.

---

### D6 — preuve / evidence

Stockée principalement dans :

- `supplierMonitorObservations.evidenceJson`

Qualification :

**Payload lourd sans historique métier compact identifié.**

Son rôle semble être audit / diagnostic / justification du résultat brut.

La durée de conservation nécessaire reste à déterminer.

---

## 6. Duplications classées par statut

### CONFIRMÉE / JUSTIFIÉE

- `products` vs historiques : état courant vs historique ;
- `trackings` vs `products` : disponibilité historique vs disponibilité courante ;
- `supplierOfferChanges` vs `products` : changements historiques vs prix courant ;
- `crawl_history.db` vs état métier : audit technique borné vs données métier.

### CONFIRMÉE / DÉCOUPLÉE EN PHASE 5

- `supplierMonitorObservations` vs `trackings` pour la disponibilité ;
- `supplierMonitorObservations` vs `supplierOfferChanges` pour prix / shipping ;
- `supplierMonitorObservations` vs `products` pour titre / prix / quantité ;
- vues Performance désormais alimentées par les historiques métier compacts.

### POTENTIELLEMENT ÉLIMINABLE SELON LA POLITIQUE ET LES PHASES D'EXÉCUTION

- observations anciennes déjà `applied` / `ignored` ;
- `evidenceJson` ancien au-delà d'une éventuelle fenêtre d'audit ;
- titres répétés dans les observations ;
- `sourceUrl` répété dans les jobs terminés.

Aucune purge de production n'est déclarée par la cartographie ou la Phase 6.

---

## 7. Dépendance analytique résolue

La Phase 3 avait identifié des lectures directes de
`supplierMonitorObservations` dans `performance_collection.py`. Elles ont été
supprimées en Phase 5 :

```text
prix historique          -> supplierOfferChanges / supplier_price
shipping historique      -> supplierOfferChanges / supplier_shipping
disponibilité historique -> trackings
```

Le contrôle source ne trouve plus de lecture SQL de
`supplierMonitorObservations` dans `performance_collection.py`.

---

## 8. Sources de vérité validées

Ces sources ont été confirmées pendant les Phases 4 et 5.

| Information | Source de vérité proposée |
|---|---|
| produit courant | `products` |
| disponibilité courante | `products.online` / `products.quantity` |
| disponibilité historique | `trackings` |
| prix fournisseur courant | `products.price` |
| prix fournisseur historique | `supplierOfferChanges` |
| shipping historique | `supplierOfferChanges` |
| exécution Supplier Monitor active | `supplierMonitorJobs` |
| observation en attente / application | `supplierMonitorObservations` |
| audit technique récent | `crawl_history.db` |

---

## 9. Volumétrie associée au flux

Mesure Phase 3 :

| Table | Lignes |
|---|---:|
| `products` | 40 610 |
| `trackings` | 593 094 |
| `supplierOfferChanges` | 41 995 |
| `supplierMonitorJobs` | 197 516 |
| `supplierMonitorObservations` | 200 207 |

Le contraste est important :

- près de 200k observations brutes ;
- près de 200k jobs ;
- seulement ~42k changements fournisseur compacts.

Cela confirme que les tables de transit enregistrent beaucoup plus d'événements que l'historique métier compact.

---

## 10. Flux actuel après Phase 5

Le flux historique compact est maintenant :

```text
scraper
   │
   ▼
supplierMonitorJobs
   │
   ▼
supplierMonitorObservations
   │
   ▼
processor
   │
   ├──► products
   │      état courant
   │
   ├──► trackings
   │      historique disponibilité
   │
   ├──► supplierOfferChanges
   │      historique prix / shipping
   │
   └──► crawl_history.db
          audit technique récent

analytics / UI
   │
   ├──► products
   ├──► trackings
   └──► supplierOfferChanges

PAS de dépendance historique longue
sur supplierMonitorObservations
```

Dans ce flux :

- les observations brutes suivent exclusivement la rétention de leur job parent ;
- les jobs `catalog/succeeded` sont conservés 14 jours et les jobs `catalog/failed` 31 jours ;
- les historiques métier compacts restent disponibles ;
- l'audit technique conserve sa propre politique bornée.

Les autres `jobKind` et les statuts non terminaux ne sont jamais concernés par
cette politique.

---

## 11. Conditions avant exécution d'une purge de production

Les conditions de découplage et les tests de politique sont validés. Restent à
traiter dans les phases suivantes :

1. simuler quantitativement les lots réellement éligibles ;
2. vérifier l'espace temporaire requis et la stratégie de récupération physique ;
3. valider l'exploitation, la sauvegarde et le rollback ;
4. exécuter un lot borné et en contrôler les FK ;
5. seulement ensuite planifier une purge récurrente.

---

## 12. Limites de la Phase 6

La définition et l'implémentation de la politique ne signifient pas que les
actions suivantes ont été exécutées :

- supprimer les anciennes observations ;
- supprimer les anciens jobs ;
- supprimer `evidenceJson` ;
- supprimer `sourceUrl` des jobs ;
- lancer manuellement la routine de purge sur la base de production ;
- supprimer `trackings` ;
- supprimer `supplierOfferChanges`.

---

## 13. Conclusion mise à jour après Phase 6

La cartographie confirme que l'application possède déjà les briques nécessaires pour séparer :

- état courant ;
- historique métier compact ;
- audit technique ;
- transit brut.

La dépendance historique au brut est supprimée. La politique de rétention est
définie et implémentée, mais aucune purge de production ni récupération
physique d'espace n'est déclarée. Ces opérations relèvent des phases suivantes.

---

## 14. Gate Phase 3

- [x] flux Supplier Monitor cartographié ;
- [x] état courant identifié ;
- [x] historiques métier identifiés ;
- [x] audit technique identifié ;
- [x] duplications documentées ;
- [x] dépendance analytique résiduelle identifiée puis supprimée en Phase 5 ;
- [x] conditions préalables à toute purge documentées.

### P3.01

- [x] `DATA_FLOW_MAP.md` produit
- [x] duplications documentées
- [x] relecture humaine finale effectuée
