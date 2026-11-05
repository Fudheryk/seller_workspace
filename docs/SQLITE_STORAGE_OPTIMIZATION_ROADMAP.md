# ROADMAP --- Cartographie et optimisation du stockage Seller Workspace

**Date :** 2026-10-22 **Statut :** Phase 6 terminée / politique implémentée / aucune purge de production exécutée **Périmètre :** Seller Workspace --- SQLite, Supplier Monitor, historiques eBay et données techniques

---

## 1. Objectif

Réduire durablement la taille et la croissance des bases SQLite de Seller Workspace **sans supprimer une donnée encore consommée par le runtime, l'interface, les analyses, l'audit, la conformité ou les mécanismes de reprise**.

Principe impératif :

> **Aucune réduction de rétention et aucune purge de données avant cartographie complète des producteurs, consommateurs, dépendances et usages historiques.**

L'optimisation doit distinguer :

- le nombre de lignes ;
- le poids réel des données ;
- le poids des index ;
- la redondance fonctionnelle ;
- la durée de conservation nécessaire ;
- l'usage métier, technique, analytique ou réglementaire.

---

## 2. État actuel des bases

### Base principale

`projects/seller_workspace/data/database.db` Taille observée : **~564,5 MB** Configuration observée :

- SQLite WAL ;
- `foreign_keys = ON` via le factory commun ;
- `busy_timeout = 30000` ;
- `freelist_count = 0` lors du diagnostic ;
- aucun espace significatif immédiatement récupérable par un simple `VACUUM`.

Conclusion : la taille actuelle correspond principalement à des données et index réellement présents, pas à des pages SQLite déjà libérées.

### Base d'historique crawler

`projects/seller_workspace/data/crawl_history.db` Taille observée : **~88,8 MB** Politique existante :

- `HISTORY_RETENTION_DAYS = 31`
- `HISTORY_MAX_BYTES = 100 MB`
- `HISTORY_TARGET_BYTES = 90 MB`
- maintenance environ toutes les heures ;
- suppression par ancienneté puis par lots si la cible de taille est dépassée ;
- `incremental_vacuum`.

État observé :

- 185 665 observations ;
- 185 663 runs ;
- 1 045 produits ;
- historique observé du 2026-10-04 au 2026-10-22.

Cette base est volontairement bornée et sert à l'audit / fiabilité technique du crawling.

---

## 3. Constats déjà établis

### 3.1 Supplier Monitor observations

`supplierMonitorObservations` Environ **199 493 lignes** au dernier relevé.

Taille de table observée précédemment : **~163,9 MB**, hors une partie des index.

Payload identifié :

- `evidenceJson` : ~85,62 MB ;
- `title` : ~35,11 MB ;
- `applyError` : négligeable.

Redondance mesurée sur :

- `resultState`
- `price`
- `quantity`
- `shippingPrice`

Résultat :

- observations : ~199 419 lors de la mesure ;
- changements significatifs : 2 803 ;
- rechecks identiques : 196 616 ;
- soit **~98,6 % de rechecks identiques** selon cette définition.

Simulation « conserver tous les changements + dernière observation du produit pour chaque jour » :

- lignes actuelles : 199 443 ;
- lignes conservées : 21 970 ;
- lignes redondantes : 177 473 ;
- **89,0 %** supprimables selon cette stratégie ;
- payload redondant mesuré : **107,58 MB** pour `evidenceJson + title + applyError`.

**Important : cette simulation ne constitue pas une autorisation de purge.** Depuis P5.11, `performance_collection.py` ne lit plus `supplierMonitorObservations` : prix et shipping proviennent de `supplierOfferChanges`, disponibilité de `trackings`. La politique 14/31 jours est désormais implémentée, mais aucune purge de production n'est déclarée dans cette roadmap.

---

### 3.2 Supplier Monitor jobs

`supplierMonitorJobs` Dernier état observé :

| jobKind | status | lignes |
| --- | --- | ---: |
| catalog | succeeded | 196 901 |
| catalog | queued | 95 |
| catalog | leased | 5 |
| catalog | received | 3 |
| catalog | failed | 1 |

Aucun job `alert` n'était présent lors de cette mesure.

Simulation avec la même règle « changement + dernière observation quotidienne » :

- jobs terminés avec observation : 199 453 ;
- jobs conservés : 21 970 ;
- jobs redondants : 177 483 ;
- **89,0 %** ;
- `sourceUrl` redondants : **33,33 MB**.

La présence actuelle exclusive de `catalog` ne permet toutefois pas de supprimer du code ou des règles destinées à d'autres `jobKind` sans cartographier les chemins prévus.

---

### 3.3 Trackings

`trackings` État observé :

- 593 090 lignes ;
- 40 605 produits ;
- historique depuis 2024-09-07.

Analyse de redondance :

- changements d'état : **593 005**
- états identiques consécutifs : **85**

Conclusion : `trackings` possède énormément de lignes mais très peu de redondance logique selon l'état `available`.

Le processor Supplier Monitor utilise déjà une stratégie compacte :

- changement de disponibilité → nouvelle ligne ;
- disponibilité identique → mise à jour de `updated` sur la dernière ligne.

**Ce n'est pas une cible prioritaire de purge.**

---

### 3.4 Supplier Offer Changes

`supplierOfferChanges` État observé :

- 41 995 lignes ;
- 40 610 produits ;
- historique depuis 2026-10-10.

Répartition :

- `supplier_price` : 40 860 lignes ;
- `supplier_shipping` : 1 135 lignes.

Redondance mesurée :

- `supplier_price` : **0 doublon consécutif**
- `supplier_shipping` : **0 doublon consécutif**

Le mécanisme n'insère une nouvelle valeur que lorsqu'elle diffère de la précédente. **Cette table est déjà un historique compact adapté au long terme.**

---

## 4. Flux Supplier Monitor actuellement identifié

Flux simplifié :

```text
Supplier Monitor
      |
      v
supplierMonitorJobs
      |
      v
supplierMonitorObservations
      |
      v
processor
      |
      +---------------------> products
      |                       état courant
      |
      +---------------------> trackings
      |                       changements disponibilité
      |
      +---------------------> supplierOfferChanges
      |                       changements prix / shipping
      |
      +---------------------> crawl_history.db
                              audit technique / fiabilité
      +---------------------> eBay delta sync
                              si changement commercial
```

Le processor : 1\\.  lit les observations `pending` ; 2\\.  valide le résultat ; 3\\.  met à jour `products` ; 4\\.  met à jour `trackings` ; 5\\.  marque l'observation `applied` ; 6\\.  marque le job `succeeded` ; 7\\.  appelle `record_supplier_offer()` ; 8\\.  archive également via `record_observations()` dans `crawl_history.db` ; 9\\.  demande éventuellement une synchronisation eBay si le prix ou la disponibilité a changé.

Cela montre qu'une observation Supplier Monitor peut être représentée ensuite sous plusieurs formes spécialisées.

---

## 5. Classification cible des données

Chaque table importante devra être classée explicitement.

Catégories :

### CURRENT STATE

État courant nécessaire au fonctionnement.

Exemple identifié :

- `products`

### EVENT HISTORY

Historique métier basé sur les changements.

Exemples identifiés :

- `trackings`
- `supplierOfferChanges`

### TECHNICAL AUDIT

Données permettant d'expliquer le comportement d'un moteur, diagnostiquer un problème ou mesurer sa fiabilité.

Exemple identifié :

- `crawl_history.db`

### QUEUE / EPHEMERAL

Données nécessaires à une exécution en cours ou récente.

Candidats :

- `supplierMonitorJobs`
- partie de `supplierMonitorObservations`

### COMPLIANCE / LEGAL

Données dont la rétention peut répondre à une exigence externe.

Candidat à analyser :

- `ebayAccountDeletionNotifications`

### WORKFLOW SNAPSHOT

Snapshots intermédiaires permettant review, correction ou reprise.

Candidats :

- `ebayPendingReviewOffers`
- `ebaySourceCaptures`
- `ebayProductDrafts`
- `ebayListingDrafts`
- `ebayDraftReviewEvents`
- `ebayLlmRuns`

### CACHE

Données reconstructibles et supprimables selon TTL.

À identifier pendant la cartographie.

---

## 6. Tables prioritaires à cartographier

Au minimum :

### Supplier / catalogue

- `products`
- `trackings`
- `supplierOfferChanges`
- `supplierMonitorJobs`
- `supplierMonitorObservations`
- `supplierMonitorEvents`
- tables de maintenance Supplier Monitor
- `crawl_history.db / crawl_observations`

### eBay / analytics

- `ebayListingMetricDays`
- `ebayActivityEvents`
- `ebayAccountDeletionNotifications`
- `ebayPendingReviewOffers`
- `ebaySourceCaptures`
- `ebayProductDrafts`
- `ebayListingDrafts`
- `ebayDraftReviewEvents`
- `ebayLlmRuns`
- `ebayAssistedPublicationWorkflows`
- autres tables > 1 MB détectées pendant l'inventaire

---

## 7. Informations à collecter pour chaque table

Créer une fiche par table avec :

| Élément | Question |
| --- | ---: |
| Rôle | Pourquoi cette table existe-t-elle ? |
| Producteurs | Quels fichiers/fonctions écrivent dedans ? |
| Consommateurs | Quels fichiers/fonctions la lisent ? |
| Runtime | Est-elle nécessaire aux opérations actives ? |
| UI | Est-elle directement affichée ? |
| Analytics | Sert-elle aux calculs ou historiques ? |
| Audit | Sert-elle à expliquer une décision passée ? |
| Compliance | Existe-t-il une contrainte externe de conservation ? |
| FK | Quels parents/enfants empêchent une purge isolée ? |
| Index | Quel est leur poids et leur nécessité ? |
| Volumétrie | Nombre de lignes et croissance/jour |
| Payload | Colonnes responsables du poids |
| Redondance | Même information stockée ailleurs ? |
| Reconstruction | Peut-elle être reconstruite ? |
| Rétention actuelle | TTL/purge existants |
| Rétention cible | À déterminer après analyse |
| Source de vérité | Quelle table doit faire autorité ? |

---

## 7.1 Suivi opérationnel

- Les IDs `P\<n>.\<nn>` sont identiques dans le MD et le CSV annexe.
- `[ ]` = à faire ; `[x]` = terminé et vérifié.
- `Commentaire :` reçoit résultat, blocage, décision ou preuve courte.
- Le CSV est le journal détaillé ; ce MD reste la source de vérité fonctionnelle.

# ROADMAP

## Phase 0 --- Gel des purges

**Statut : terminé.** Ce gel a protégé la production pendant la cartographie ;
la politique 14/31 jours n'a été définie et implémentée qu'après validation des
phases 4 et 5.

- [x] **P0.01** conserver la politique antérieure pendant la cartographie ;
  - Commentaire : aucune réduction anticipée n'a été appliquée.
- [x] **P0.02** ne pas supprimer les observations historiques ;
  - Commentaire : respecté pendant la phase de gel.
- [x] **P0.03** ne pas supprimer les jobs historiques ;
  - Commentaire : respecté pendant la phase de gel.
- [x] **P0.04** ne pas lancer de purge massive ;
  - Commentaire : aucune purge massive exécutée.
- [x] **P0.05** ne pas modifier les FK ;
  - Commentaire : intégrité contrôlée avant la suite du chantier.
- [x] **P0.06** ne pas lancer de `VACUUM` volumineux avec seulement ~2 GB de disque libre.
  - Commentaire : aucun `VACUUM` massif exécuté.

Les mécanismes existants continuent à fonctionner.

---

## Phase 1 --- Inventaire physique SQLite

### Objectif

Comprendre exactement où sont les ~564 MB de `database.db`.

### Actions

Pour chaque table et index :

- [ ] **P1.01** nombre de lignes ;
  - Commentaire :
- [ ] **P1.02** taille SQLite réelle ;
  - Commentaire :
- [ ] **P1.03** taille des index ;
  - Commentaire :
- [ ] **P1.04** taille moyenne par ligne ;
  - Commentaire :
- [ ] **P1.05** plus grosse colonne TEXT/JSON/BLOB ;
  - Commentaire :
- [ ] **P1.06** ancienneté ;
  - Commentaire :
- [ ] **P1.07** taux de croissance ;
  - Commentaire :
- [ ] **P1.08** `freelist` ;
  - Commentaire :
- [ ] **P1.09** FK entrantes/sortantes.
  - Commentaire :

### Livrable

`DB_STORAGE_MAP.md` avec classement :

```text
table
rows
table_mb
indexes_mb
bytes_per_row
oldest
newest
growth_per_day
largest_columns
```

### Gate

Aucune optimisation structurelle avant validation de cet inventaire.

---

## Phase 2 --- Cartographie code : READ / WRITE / DELETE

### Objectif

Identifier tous les consommateurs avant suppression d'une donnée.

### Pour chaque table

Rechercher :

- [ ] **P2.01** `SELECT`
  - Commentaire :
- [ ] **P2.02** `JOIN`
  - Commentaire :
- [ ] **P2.03** `INSERT`
  - Commentaire :
- [ ] **P2.04** `UPDATE`
  - Commentaire :
- [ ] **P2.05** `DELETE`
  - Commentaire :
- [ ] **P2.06** fonctions repository ;
  - Commentaire :
- [ ] **P2.07** APIs ;
  - Commentaire :
- [ ] **P2.08** pages UI ;
  - Commentaire :
- [ ] **P2.09** jobs cron ;
  - Commentaire :
- [ ] **P2.10** processors ;
  - Commentaire :
- [ ] **P2.11** scripts maintenance ;
  - Commentaire :
- [ ] **P2.12** analytics ;
  - Commentaire :
- [ ] **P2.13** exports ;
  - Commentaire :
- [ ] **P2.14** tests.
  - Commentaire :

### Classification des lectures

Chaque lecture doit être étiquetée :

```text
RUNTIME
UI
ANALYTICS
AUDIT
MAINTENANCE
COMPLIANCE
TEST_ONLY
LEGACY/DEAD
```

### Livrable

`DB_DEPENDENCY_MAP.md`

---

## Phase 3 --- Cartographie des flux de données

### Objectif

Identifier les duplications volontaires et accidentelles.

Exemple Supplier Monitor à documenter précisément :

```text
observation brute
    |
    +--> état courant
    +--> disponibilité événementielle
    +--> prix/shipping événementiels
    +--> audit crawler
    +--> historique performance
```

Pour chaque information métier :

- prix fournisseur ;
- shipping ;
- disponibilité ;
- quantité ;
- titre ;
- URL source ;
- evidence ;
- résultat technique ;
- timestamps ; identifier toutes les tables où elle existe.

### Livrable

`DATA_FLOW_MAP.md`

---

## Phase 4 --- Définition des sources de vérité

### Objectif

Éviter qu'un historique brut soit conservé uniquement parce qu'un écran analytique le relit alors qu'un historique compact existe déjà.

Cible à confirmer :

| Information | Source de vérité potentielle |
| --- | ---: |
| état produit courant | `products` |
| disponibilité historique | `trackings` |
| dernière confirmation disponibilité | `trackings.updated` |
| prix fournisseur historique | `supplierOfferChanges` |
| shipping historique | `supplierOfferChanges` |
| audit crawling récent | `crawl_history.db` |
| queue Supplier Monitor | `supplierMonitorJobs` |
| observation en attente d'application | `supplierMonitorObservations` |

### Gate

Chaque information importante doit avoir une source de vérité explicitement validée.

---

## Phase 5 --- Suppression des dépendances analytiques au brut

### Point déjà identifié

Depuis P5.11, `performance_collection.py` reconstruit l'historique fournisseur uniquement depuis les sources compactes validées : `supplierOfferChanges` pour le prix et le shipping, `trackings` pour la disponibilité.

Les prérequis au changement de politique ont été validés :

- [x] **P5.01** vérifier précisément la couverture de `trackings` ;
  - Commentaire : couverture de la disponibilité validée.
- [x] **P5.02** vérifier précisément la couverture de `supplierOfferChanges` ;
  - Commentaire : couverture prix et shipping validée.
- [x] **P5.03** reconstruire l'historique depuis les sources compactes ;
  - Commentaire : reconstruction depuis `trackings` et `supplierOfferChanges` validée.
- [x] **P5.04** comparer les résultats ancien/nouveau ;
  - Commentaire : équivalence prix/shipping et disponibilité vérifiée.
- [x] **P5.05** traiter les périodes historiques où les nouvelles tables n'existaient pas encore ;
  - Commentaire : backfill compact réalisé et contrôlé.
- [x] **P5.06** ajouter les tests de non-régression.
  - Commentaire : tests Performance et réconciliation validés.

### Critère de sortie

Une observation Supplier Monitor ancienne doit pouvoir disparaître sans modifier :

- [x] **P5.07** l'état courant ;
  - Commentaire : `products` reste la source canonique de l'état courant.
- [x] **P5.08** l'historique prix ;
  - Commentaire : `supplierOfferChanges(field='supplier_price')` est la source canonique.
- [x] **P5.09** l'historique shipping ;
  - Commentaire : `supplierOfferChanges(field='supplier_shipping')` est la source canonique.
- [x] **P5.10** l'historique disponibilité ;
  - Commentaire : `trackings` est la source canonique.
- [x] **P5.11** les vues performance nécessaires ;
  - Commentaire : dépendances analytiques retirées de `performance_collection.py` ; tests ciblés prix, disponibilité et dernier shipping validés.
- [x] **P5.12** les décisions eBay ;
  - Commentaire : aucun besoin décisionnel eBay ne dépend du brut historique.
- [x] **P5.13** l'audit requis.
  - Commentaire : `crawl_history.db` assure l'audit technique borné.

**Phase 5 terminée.** `performance_collection.py` ne lit plus
`supplierMonitorObservations` : prix et shipping historiques proviennent de
`supplierOfferChanges`, disponibilité historique de `trackings`.

---

## Phase 6 --- Définition des politiques de rétention

**Statut : politique validée, documentée et implémentée. Aucune purge de
production n'a été exécutée dans cette phase.** Les simulations quantitatives,
la purge réelle et la récupération physique d'espace relèvent des phases
suivantes.

### Politique Supplier Monitor

| Donnée | Éligibilité | Référence temporelle | Sort |
| --- | --- | --- | --- |
| job `catalog/succeeded` | terminé depuis plus de 14 jours | `completedAt` | job et enfants supprimés |
| job `catalog/failed` | terminé depuis plus de 31 jours | `completedAt` | job et enfants supprimés |
| job `catalog` non terminal (`queued`, `leased`, `received`, `needs_action`) | jamais éligible par cette politique | aucune | conservé |
| job `jobKind != 'catalog'` | jamais éligible par cette politique | aucune | conservé |
| observation enfant | uniquement lorsque son job `catalog` parent est expiré | voir sémantique ci-dessous | supprimée avec le parent |

Les observations ne possèdent pas de purge autonome par âge. Pour les mesures,
simulations et contrôles temporels, la référence sémantique est :

- observation `applied` ou `failed` : `appliedAt` ;
- observation `ignored` : `receivedAt` ;
- job `catalog` `succeeded` ou `failed` : `completedAt`.

L'ordre transactionnel reste :

1. `supplierMonitorEvents` ;
2. `supplierMonitorObservations` ;
3. `supplierMonitorJobs`.

`trackings` et `supplierOfferChanges` restent les historiques métier. La
politique existante de `crawl_history.db` est inchangée : référence
`observed_at`, rétention 31 jours, plafond 100 MB, cible 90 MB.

### Suivi Phase 6

- [x] **P6.01** politiques définies et validées par type de données ;
  - Commentaire : contrat final ci-dessus.
- [x] **P6.02** catégories soumises à rétention définies ;
  - Commentaire : seuls les jobs `catalog` terminaux et expirés, avec leurs enfants.
- [x] **P6.03** références temporelles définies ;
  - Commentaire : `appliedAt`, `receivedAt`, `completedAt` et `observed_at` selon le stockage.
- [x] **P6.04** exceptions définies ;
  - Commentaire : autres `jobKind` et statuts non terminaux exclus.
- [x] **P6.05** contrat central de rétention implémenté ;
  - Commentaire : 14 jours pour `catalog/succeeded`, 31 jours pour `catalog/failed`.
- [x] **P6.06** politique validée documentée ;
  - Commentaire : roadmap, tracker et cartographie des flux harmonisés.
- [x] **P6.07** politique de rétention fonctionnelle clôturée ;
  - Commentaire : aucune contradiction documentaire restante ; aucune purge de production déclarée.

---

## Phase 7 --- Optimisation des écritures futures

### Objectif

Éviter de produire inutilement des données lourdes avant de les purger.

À évaluer :

#### `supplierMonitorObservations`

Pour un recheck identique :

- [ ] **P7.01** faut-il réellement réécrire `title` ?
  - Commentaire :
- [ ] **P7.02** faut-il conserver `evidenceJson` complet ?
  - Commentaire :
- [ ] **P7.03** peut-on conserver uniquement une preuve récente ?
  - Commentaire :
- [ ] **P7.04** peut-on stocker un compteur de confirmations ?
  - Commentaire :
- [ ] **P7.05** peut-on mettre à jour `lastCheckedAt` plutôt qu'insérer un snapshot complet ?
  - Commentaire :

#### `supplierMonitorJobs`

- [ ] **P7.06** `sourceUrl` doit-elle être répétée dans chaque job ?
  - Commentaire :
- peut-elle être référencée depuis le produit ou une configuration ?
- [ ] **P7.07** combien d'informations d'un job `succeeded` restent nécessaires après traitement ?
  - Commentaire :

### Priorité

Normaliser / dédupliquer avant d'envisager la compression des JSON.

---

## Phase 8 --- Tests de sécurité avant purge

Créer des tests couvrant :

- [ ] **P8.01** FK ;
  - Commentaire :
- [ ] **P8.02** queue active ;
  - Commentaire :
- [ ] **P8.03** claim/lease/heartbeat ;
  - Commentaire :
- [ ] **P8.04** réception observation ;
  - Commentaire :
- [ ] **P8.05** processor ;
  - Commentaire :
- [ ] **P8.06** mise à jour `products` ;
  - Commentaire :
- [ ] **P8.07** `trackings` ;
  - Commentaire :
- [ ] **P8.08** `supplierOfferChanges` ;
  - Commentaire :
- [ ] **P8.09** performance history ;
  - Commentaire :
- [ ] **P8.10** alertes ;
  - Commentaire :
- [ ] **P8.11** erreurs ;
  - Commentaire :
- [ ] **P8.12** reprise ;
  - Commentaire :
- [ ] **P8.13** purge ;
  - Commentaire :
- [ ] **P8.14** suppression parent/enfants dans le bon ordre.
  - Commentaire :

Ajouter des tests de rétention explicites.

### Gate

Aucune purge de production avant suite verte.

---

## Phase 9 --- Simulation de purge

Avant tout `DELETE` : produire :

- [ ] **P9.01** nombre de lignes supprimables ;
  - Commentaire :
- [ ] **P9.02** taille logique concernée ;
  - Commentaire :
- [ ] **P9.03** distribution par âge ;
  - Commentaire :
- [ ] **P9.04** distribution par statut ;
  - Commentaire :
- [ ] **P9.05** distribution par `jobKind` ;
  - Commentaire :
- [ ] **P9.06** nombre de produits concernés ;
  - Commentaire :
- [ ] **P9.07** FK enfants ;
  - Commentaire :
- [ ] **P9.08** exemples de lignes conservées/supprimées.
  - Commentaire :

La simulation doit être reproductible par SQL.

### Gate

Validation humaine des chiffres avant exécution.

---

## Phase 10 --- Purge contrôlée

Procéder en petits lots.

Ordre Supplier Monitor si confirmé :

```text
supplierMonitorEvents
        ↓
supplierMonitorObservations
        ↓
supplierMonitorJobs
```

Après chaque lot :

- [ ] **P10.01** `PRAGMA foreign_key_check`;
  - Commentaire :
- [ ] **P10.02** contrôle du processor ;
  - Commentaire :
- [ ] **P10.03** contrôle API ;
  - Commentaire :
- [ ] **P10.04** contrôle `/login`;
  - Commentaire :
- [ ] **P10.05** contrôle Supplier Monitor ;
  - Commentaire :
- [ ] **P10.06** contrôle analytics/performance.
  - Commentaire :

Ne pas bloquer SQLite par une transaction massive inutile.

---

## Phase 11 --- Récupération physique de l'espace

Un `DELETE` ne réduit pas automatiquement la taille du fichier SQLite.

Après purge :

- [ ] **P11.01** mesurer `page_count` ;
  - Commentaire :
- [ ] **P11.02** mesurer `freelist_count` ;
  - Commentaire :
- [ ] **P11.03** mesurer taille réelle ;
  - Commentaire :
- [ ] **P11.04** effectuer checkpoint WAL si approprié ;
  - Commentaire :
- [ ] **P11.05** choisir une méthode de compactage compatible avec l'espace disque disponible.
  - Commentaire :

**Contrainte actuelle : environ 2 GB seulement disponibles.** Ne pas lancer aveuglément un `VACUUM` complet.

Étudier :

- [ ] **P11.06** `incremental_vacuum` si compatible avec la configuration ;
  - Commentaire :
- [ ] **P11.07** reconstruction contrôlée ;
  - Commentaire :
- [ ] **P11.08** stockage temporaire externe si nécessaire ;
  - Commentaire :
- [ ] **P11.09** fenêtre de maintenance.
  - Commentaire :

---

## Phase 12 --- Monitoring permanent de croissance

Ajouter un diagnostic automatique périodique :

```text
database size
WAL size
free pages
top tables
top indexes
rows/table
growth/day
disk free
```

Seuils d'alerte :

- [x] **P12.01** croissance anormale d'une table ;
  - Commentaire : comparaison à un snapshot vieux d'au moins sept jours. Alerte
    warning à +50 MB ou +25 %, critical à +100 MB ou +50 %. La règle en
    pourcentage exige aussi +10 MB afin d'éviter les faux positifs sur les
    petites tables.
- [x] **P12.02** disque > seuil défini ;
  - Commentaire : warning à 85 %, critical à 92 %, configurables par variables
    d'environnement ou options CLI.
- [x] **P12.03** WAL anormalement gros ;
  - Commentaire : warning à 100 MB, critical à 250 MB, configurables. Le
    checker ne déclenche aucun checkpoint.
- [x] **P12.04** table technique dépassant sa rétention ;
  - Commentaire : contrôle en lecture seule des jobs/observations Supplier
    Monitor, de `ebayListingDailyMetrics` et des notifications de suppression
    eBay, en réutilisant les constantes propriétaires. Les compteurs `expired`
    restent informatifs pendant les grâces normales : 6 h Supplier Monitor,
    7 jours notifications opportunistes et 2 jours métriques quotidiennes.
- [x] **P12.05** job de purge défaillant.
  - Commentaire : `supplierMonitorMaintenance.lastPrunedAt` est contrôlé à deux
    puis quatre intervalles. Seules les données `overdue` après rétention +
    grâce alertent. Le critical exige deux snapshots espacés d'au moins la
    grâce ou un âge supérieur à deux grâces ; deux snapshots rapprochés ne
    suffisent jamais.

Le point d'entrée est `scripts/maintenance/check_sqlite_storage_health.py`.
Il ouvre la base en lecture seule, ne fait ni purge, ni checkpoint, ni VACUUM,
et conserve dans `runtime/cache/sqlite-storage-health-history.json` au plus 64
snapshots et 35 jours. Le cron versionné l'exécute chaque jour à 06:50, après
la collecte Performance. Les codes sont 0 OK, 1 warning, 2 critical et 3 erreur
technique. Voir `docs/SQLITE_STORAGE_HEALTH.md`.

---

# Priorités actuelles

## P0 --- Ne rien supprimer sans phase d'exécution validée

La politique est définie et implémentée, mais aucune purge de production ni
récupération physique d'espace n'est déclarée dans la Phase 6.

## P1 --- Supplier Monitor

Plus gros potentiel d'optimisation déjà démontré :

- observations lourdes ;
- très forte redondance ;
- jobs également répétitifs ;
- plusieurs historiques spécialisés existent déjà.

Le consommateur analytique Performance est découplé depuis P5.11. **Aucune purge n'est autorisée par ce seul changement** : la politique de rétention doit être validée séparément en phase 6.

## P2 --- eBay Account Deletion Notifications

Environ 40,6 MB de table + index significatif.

À analyser avec prudence en raison d'un possible rôle de conformité/audit.

## P3 --- JSON eBay

Mesures déjà observées :

- `ebayPendingReviewOffers` : ~17,11 MB de JSON ;
- `ebaySourceCaptures` : ~14,99 MB ;
- `ebayProductDrafts` : ~12,41 MB.

Faible nombre de lignes mais poids important par snapshot.

La compaction sélective est implémentée dans
`services/ebay/listing/workflow_payload_compaction.py`, sans exécution sur la
base de production :

- `ebayProductDrafts.canonicalPayloadJson` et
  `ebayListingDrafts.currentSnapshotJson` restent intégraux ;
- `CATEGORY/VALIDATED` reste le cache LLM intégral ;
- les autres snapshots ne deviennent éligibles que lorsque le workflow
  `COMPLETED`, le Pending Offer `PUBLISHED_LIVE`, le listing, l'association
  confirmée et la route Inventory concordent ;
- les preuves compactes conservent le SHA-256 du JSON original exact ;
- les réponses LLM `REJECTED` ne deviennent éligibles qu'après 31 jours.

Dry-run read-only du 22 octobre 2026 : 870 workflows satisfont toutes les
gardes, pour un gain logique estimé à 31 623 670 octets (30,16 MiB). Le gain
est inférieur à l'hypothèse initiale de 43--48 MB parce que 1 173 workflows
`COMPLETED` ont leurs trois identifiants, mais seulement 871 conservent une
liaison `listings` cohérente et 870 une route Inventory cohérente. **Aucune
compaction de production n'est autorisée avant décision explicite sur cet
écart.** L'appel automatique reste donc désactivé par défaut ; son activation
exige explicitement `EBAY_WORKFLOW_PAYLOAD_COMPACTION_ENABLED=1` après cette
décision.

## P4 --- Index

Après stabilisation du modèle :

- vérifier les index dupliqués ;
- vérifier les index inutilisés ;
- ne supprimer aucun index uniquement parce qu'il est volumineux ;
- mesurer les requêtes qu'il accélère.

---

# Décisions déjà prises

- Les FK sont désormais activées par le factory SQLite commun.
- Les violations FK historiques identifiées ont été nettoyées.
- Les connexions runtime principales ont été migrées vers le factory commun.
- `trackings` n'est pas considéré comme une cible prioritaire de réduction.
- `supplierOfferChanges` est considéré comme un historique compact correctement dédupliqué.
- `crawl_history.db` possède déjà une politique de rétention/taille cohérente.
- La politique Supplier Monitor est désormais 14 jours pour les jobs `catalog/succeeded` et 31 jours pour les jobs `catalog/failed`, après découplage des consommateurs historiques.
- Les jobs non `catalog` et les statuts non terminaux ne sont pas concernés par cette politique.
- `ebayAccountDeletionNotifications` applique une rétention de 30 jours basée sur `received`, par lots bornés et sans modifier le traitement du webhook.
- La Phase 6 n'a exécuté aucune purge de production.
- Aucun `VACUUM` massif ne doit être lancé sans stratégie tenant compte de l'espace disque disponible.

---

# Questions encore ouvertes

1. Quelle politique dédiée faudra-t-il définir si un autre `jobKind` devient éligible ?
2. Résolu : `ebayAccountDeletionNotifications` conserve 30 jours de reçus pseudonymisés, sans purge de production exécutée pendant l'implémentation.
3. Résolu techniquement : 870 workflows eBay sont actuellement compactables
   avec toutes les gardes ; l'écart avec les 1 173 workflows `COMPLETED`
   identifiés doit être expliqué avant toute exécution de production.
4. Quels index représentent un coût important sans bénéfice runtime ?
5. Quel mécanisme de compactage SQLite est sûr avec l'espace disque disponible ?
6. Quel lot de purge simulé puis réel sera autorisé dans les phases suivantes ?

---

# Critère de réussite global

Le chantier sera terminé lorsque :

- chaque grosse table possède un rôle documenté ;
- chaque grosse table possède ses producteurs et consommateurs identifiés ;
- chaque donnée importante possède une source de vérité ;
- les données techniques ont une rétention explicite ;
- les données métier longues sont compactes ;
- aucune vue ou décision ne dépend inutilement de snapshots bruts ;
- les purges sont testées et automatisées ;
- la croissance quotidienne de la base est prévisible et maîtrisée ;
- les FK restent propres ;
- l'espace disque peut être récupéré sans risque opérationnel.

---

## Règle de travail

> **Cartographier → prouver la redondance → découpler les consommateurs → tester → simuler → purger → compacter → monitorer.**

Ne jamais inverser cet ordre.
