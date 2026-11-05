# DB_STORAGE_MAP

**Projet :** Seller Workspace  
**Base :** `projects/seller_workspace/data/database.db`  
**Date de mesure :** 2026-10-22  
**Phase :** Phase 1 — Inventaire physique SQLite  
**Statut :** Inventaire physique validé, aucune purge effectuée

---

## 1. Objet

Ce document cartographie l'état physique actuel de la base SQLite principale de Seller Workspace.

Il couvre :

- nombre de lignes ;
- taille physique des tables ;
- taille physique des index ;
- taille moyenne par ligne ;
- colonnes TEXT / JSON / BLOB les plus lourdes ;
- ancienneté des données ;
- croissance récente ;
- état SQLite (`freelist`, WAL, `auto_vacuum`) ;
- dépendances FK entrantes et sortantes.

Ce document **ne décide pas encore quoi supprimer**.  
Les usages runtime, analytics, audit, compliance et maintenance seront traités dans les phases suivantes.

---

## 2. État global de la base

### Fichiers SQLite

| Élément | Valeur |
|---|---:|
| `database.db` | ~566 MB |
| `database.db-wal` | ~4.2 MB |
| `database.db-shm` | ~32 KB |
| `page_size` | 4096 B |
| `page_count` | 144695 |
| `freelist_count` | 0 |
| `auto_vacuum` | 0 |
| `journal_mode` | WAL |

### Conclusion physique immédiate

`freelist_count = 0` signifie qu'il n'existe actuellement **aucun volume significatif de pages SQLite déjà libérées mais encore présentes dans le fichier**.

La taille actuelle de la base correspond donc essentiellement à des données et index encore réellement utilisés par SQLite.

Un simple `VACUUM` ne constitue pas une solution de réduction tant qu'aucune donnée n'a été supprimée.

---

## 3. Tables principales par poids total

Mesure finale avec **auto-index SQLite inclus**.

| Table | Lignes | Table MB | Index MB | Total MB |
|---|---:|---:|---:|---:|
| `supplierMonitorObservations` | ~200140 | 164.52 | 17.18 | **181.70** |
| `supplierMonitorJobs` | ~197516 | 72.88 | 15.39 | **88.27** |
| `ebayAccountDeletionNotifications` | ~103697 | 40.62 | 9.33 | **49.95** |
| `ebayListingMetricDays` | 245165 | 18.70 | 22.54 | **41.23** |
| `trackings` | 593094 | 13.07 | 18.65 | **31.72** |
| `products` | 40610 | 19.54 | 10.00 | **29.55** |
| `ebayActivityEvents` | 43713 | 19.50 | 7.95 | **27.46** |
| `ebayPendingReviewOffers` | 1188 | 18.36 | 0.16 | **18.53** |
| `ebaySourceCaptures` | 1535 | 16.69 | 0.05 | **16.74** |
| `ebayProductDrafts` | 1289 | 13.85 | 0.02 | **13.87** |
| `ebayDraftReviewEvents` | 1447 | 10.61 | 0.02 | **10.63** |
| `ebayListingDrafts` | 1444 | 10.35 | 0.06 | **10.41** |
| `ebayLlmRuns` | 3027 | 6.29 | 0.08 | **6.37** |
| `ebayAspectResolutionEvents` | 21942 | 3.76 | 1.41 | **5.17** |
| `ebayListingImageCache` | 12480 | 3.89 | 1.18 | **5.07** |
| `ebayTaxonomyCategoryAspects` | 10228 | 3.97 | 0.45 | **4.42** |
| `ebayAssistedPublicationWorkflows` | 1388 | 4.19 | 0.04 | **4.23** |
| `supplierOfferChanges` | 41995 | 1.97 | 1.41 | **3.39** |
| `ebayListingTrafficObservationArchive` | 16024 | 1.76 | 0.95 | **2.71** |
| `catalogProduct` | 42518 | 0.99 | 1.20 | **2.19** |

### Lecture

Le stockage est très concentré.

Les deux tables Supplier Monitor représentent à elles seules environ :

- `supplierMonitorObservations` : **181.70 MB**
- `supplierMonitorJobs` : **88.27 MB**

Soit environ **269.97 MB** au total, avant même de considérer les autres mécanismes d'historique.

---

## 4. Nombre de lignes : volume logique vs poids réel

Les tables avec le plus de lignes ne sont pas forcément les plus lourdes.

| Table | Lignes | Total MB approximatif |
|---|---:|---:|
| `trackings` | 593094 | 31.72 |
| `ebayListingMetricDays` | 245165 | 41.23 |
| `supplierMonitorObservations` | ~200140 | 181.70 |
| `supplierMonitorJobs` | ~197516 | 88.27 |
| `ebayAccountDeletionNotifications` | ~103697 | 49.95 |
| `ebayActivityEvents` | 43713 | 27.46 |
| `catalogProduct` | 42518 | 2.19 |
| `supplierOfferChanges` | 41995 | 3.39 |
| `products` | 40610 | 29.55 |

### Point important

`trackings` possède presque **3 fois plus de lignes** que `supplierMonitorObservations`, mais occupe environ **6 fois moins d'espace**.

La priorité d'optimisation ne doit donc pas être déterminée uniquement par le nombre de lignes.

---

## 5. Taille moyenne par ligne

| Table | Taille moyenne / ligne |
|---|---:|
| `supplierMonitorObservations` | ~862 B |
| `supplierMonitorJobs` | ~386.9 B |
| `ebayAccountDeletionNotifications` | ~410.7 B |
| `ebayListingMetricDays` | ~80 B |
| `trackings` | ~23.1 B |
| `products` | ~504.6 B |
| `ebayActivityEvents` | ~467.9 B |
| `ebayPendingReviewOffers` | ~16.2 KB |
| `ebaySourceCaptures` | ~11.4 KB |
| `ebayProductDrafts` | ~11.3 KB |
| `ebayDraftReviewEvents` | ~7.7 KB |
| `ebayListingDrafts` | ~7.5 KB |
| `ebayLlmRuns` | ~2.2 KB |

### Lecture

Deux phénomènes différents existent :

1. **tables de très forte volumétrie**, comme Supplier Monitor ;
2. **tables de faible volumétrie mais snapshots très lourds**, comme drafts, captures et review offers.

Ces deux familles devront être traitées différemment.

---

## 6. Colonnes les plus lourdes

### Top colonnes identifiées

| Table | Colonne | Poids total |
|---|---|---:|
| `supplierMonitorObservations` | `evidenceJson` | **85.89 MB** |
| `supplierMonitorJobs` | `sourceUrl` | **37.07 MB** |
| `supplierMonitorObservations` | `title` | **35.20 MB** |
| `ebaySourceCaptures` | `rawPayloadJson` | **14.99 MB** |
| `ebayPendingReviewOffers` | `offerPayloadJson` | **13.32 MB** |
| `ebayProductDrafts` | `canonicalPayloadJson` | **12.41 MB** |
| `ebayAccountDeletionNotifications` | `notificationId` | 7.22 MB |
| `products` | `title` | 7.10 MB |
| `products` | `url` | 7.03 MB |
| `supplierMonitorObservations` | `idempotencyKey` | 6.87 MB |
| `supplierMonitorJobs` | `workerId` | 6.78 MB |
| `ebayActivityEvents` | `detailsJson` | 6.51 MB |
| `ebayAccountDeletionNotifications` | `usernameHash` | 6.33 MB |
| `ebayAccountDeletionNotifications` | `userIdHash` | 6.33 MB |
| `ebayAccountDeletionNotifications` | `payloadHash` | 6.33 MB |
| `ebayAccountDeletionNotifications` | `eiasTokenHash` | 6.33 MB |
| `supplierMonitorJobs` | `correlationId` | 6.02 MB |

### Point majeur

Les trois colonnes suivantes représentent déjà environ **158 MB de texte** :

- `supplierMonitorObservations.evidenceJson`
- `supplierMonitorObservations.title`
- `supplierMonitorJobs.sourceUrl`

Cela confirme que le problème Supplier Monitor n'est pas seulement un problème de nombre de lignes, mais aussi de répétition de payloads texte.

---

## 7. Historique et ancienneté

### Supplier Monitor

| Table | Colonne | Plus ancien | Plus récent |
|---|---|---|---|
| `supplierMonitorJobs` | `created` | 2026-10-01 07:41:43 | 2026-10-22 05:34:06 |
| `supplierMonitorJobs` | `completedAt` | 2026-10-01 07:50:54 | 2026-10-22 05:35:03 |
| `supplierMonitorObservations` | `observedAt` | 2026-10-01 07:41:51 | 2026-10-22 05:34:58 |
| `supplierMonitorObservations` | `receivedAt` | 2026-10-01 07:41:50 | 2026-10-22 05:34:58 |
| `supplierOfferChanges` | `observedAt` | 2026-10-10 17:36:47 | 2026-10-22 03:19:53 |

### Historiques plus anciens

| Table | Colonne | Plus ancien |
|---|---|---|
| `products` | `created` | 2024-06-16 15:16:54 |
| `catalogProduct` | `created` | 2024-06-16 15:16:54 |
| `listings` | `created` | 2024-07-10 19:24:26 |
| `trackings` | `created` | 2024-09-07 01:13:57 |

### Lecture

Supplier Monitor est extrêmement récent par rapport au reste du modèle, mais représente déjà la majorité du stockage.

---

## 8. Croissance récente

Moyenne observée sur les 7 derniers jours :

| Table | Moyenne lignes / jour | Min | Max |
|---|---:|---:|---:|
| `supplierMonitorObservations` | **8733.1** | 1769 | 10829 |
| `supplierMonitorJobs` | **8728.4** | 1815 | 10788 |
| `ebayActivityEvents` | 184.5 | 12 | 973 |

### Lecture

En régime actif normal, Supplier Monitor ajoute typiquement autour de **9 000 à 11 000 jobs et observations par jour**.

Cette croissance est structurelle.

À taille moyenne constante, ces deux tables sont donc les premières responsables de la croissance future de `database.db`.

---

## 9. Foreign Keys — Supplier Monitor

### `supplierMonitorJobs`

Dépend de :

```text
supplierMonitorJobs.shopId    -> shops.id
supplierMonitorJobs.productId -> products.id
```

Tables enfants :

```text
supplierMonitorEvents.jobId       -> supplierMonitorJobs.id
supplierMonitorObservations.jobId -> supplierMonitorJobs.id
```

Toutes les relations observées sont en :

```text
ON DELETE NO ACTION
```

### `supplierMonitorObservations`

Dépend de :

```text
supplierMonitorObservations.productId -> products.id
supplierMonitorObservations.jobId     -> supplierMonitorJobs.id
```

### Conséquence

Une purge future de `supplierMonitorJobs` ne peut pas être réalisée indépendamment.

L'ordre de suppression devra au minimum respecter les enfants :

```text
supplierMonitorEvents
supplierMonitorObservations
        ↓
supplierMonitorJobs
```

La Phase 1 ne décide cependant pas encore si ces données doivent être supprimées.

---

## 10. Foreign Keys — produits

`products` possède de nombreux enfants :

```text
catalogProduct
listings
marketplaceCatalogMatches
marketplaceOperations
marketplaceSellerListings
onbuyListingImports
productScrapeRetries
supplierMonitorEvents
supplierMonitorJobs
supplierMonitorObservations
trackings
```

Toutes les FK observées sont en `ON DELETE NO ACTION`.

### Conséquence

Toute suppression future d'un produit doit être explicitement orchestrée.

---

## 11. Foreign Keys — autres graphes importants

### `shops`

`shops` est une racine structurante avec de nombreux enfants :

- catalogues ;
- listings ;
- eBay settings ;
- historiques ;
- marketplace ;
- Supplier Monitor ;
- utilisateurs ;
- OnBuy.

### `ebayListingDrafts`

Possède notamment comme enfants :

- `ebayAssistedPublicationWorkflows`
- `ebayDraftReviewEvents`
- `ebayListingDraftReviewState`
- `ebayListingDraftSources`
- `ebayListingDraftSubmissions`
- `ebayLlmRuns`
- `ebayPendingReviewOffers`
- `ebaySellerItemDrafts`

### `ebayProductDrafts`

Enfants :

- `ebayListingDraftSources`
- `ebayLlmRuns`
- `ebayProductDraftOwners`

### `ebaySourceCaptures`

Enfant :

- `ebayProductDrafts`

Ces graphes devront être pris en compte lors de l'analyse des snapshots JSON.

---

## 12. Intégrité FK

Le contrôle :

```sql
PRAGMA foreign_key_check;
```

n'a retourné aucune ligne lors de l'inventaire.

### Statut

**Intégrité FK valide au moment de la mesure.**

---

## 13. Classement physique des priorités

Ce classement est uniquement basé sur le **potentiel physique de réduction**.

Il ne constitue pas encore une décision métier.

### P0 — très fort impact

#### `supplierMonitorObservations`

- ~181.70 MB total ;
- ~200k lignes ;
- ~8733 nouvelles lignes/jour récemment ;
- `evidenceJson` = 85.89 MB ;
- `title` = 35.20 MB ;
- historique récent seulement.

#### `supplierMonitorJobs`

- ~88.27 MB total ;
- ~197k lignes ;
- ~8728 nouvelles lignes/jour ;
- `sourceUrl` = 37.07 MB.

### P1 — impact important

#### `ebayAccountDeletionNotifications`

- ~49.95 MB total ;
- ~103.7k lignes ;
- nombreuses colonnes hashées ;
- rôle compliance/audit à cartographier avant toute décision.

#### `ebayListingMetricDays`

- ~41.23 MB total ;
- plus de la moitié du poids provient des index ;
- rôle analytics probable.

#### `trackings`

- ~31.72 MB total ;
- 593k lignes ;
- ligne très compacte ;
- redondance précédemment observée très faible.

#### `products`

- ~29.55 MB ;
- état courant ;
- table structurante.

#### `ebayActivityEvents`

- ~27.46 MB ;
- historique/audit à analyser.

### P2 — snapshots lourds

- `ebayPendingReviewOffers`
- `ebaySourceCaptures`
- `ebayProductDrafts`
- `ebayDraftReviewEvents`
- `ebayListingDrafts`
- `ebayLlmRuns`

Faible nombre de lignes mais payloads JSON importants.

---

## 14. Constats physiques validés

### C1 — Le stockage n'est pas actuellement gonflé par une freelist

`freelist_count = 0`.

### C2 — Supplier Monitor domine le stockage

Les deux tables principales Supplier Monitor représentent environ **270 MB**.

### C3 — Le nombre de lignes seul n'est pas un bon indicateur

`trackings` est beaucoup plus volumineuse en lignes mais beaucoup plus compacte.

### C4 — Les payloads texte répétés représentent une part majeure du problème

`evidenceJson`, `title`, `sourceUrl` sont particulièrement coûteux.

### C5 — Plusieurs historiques spécialisés existent déjà

La cartographie fonctionnelle devra déterminer lesquels sont réellement nécessaires.

### C6 — Les index peuvent représenter une part très importante

Exemples :

- `ebayListingMetricDays` : 22.54 MB d'index pour 18.70 MB de table ;
- `trackings` : 18.65 MB d'index pour 13.07 MB de table.

Les index devront être analysés par usage avant toute suppression.

### C7 — Les FK imposent un ordre strict de purge

Toutes les FK principales observées utilisent `ON DELETE NO ACTION`.

---

## 15. Ce que la Phase 1 ne permet pas encore de conclure

La Phase 1 ne permet pas encore de dire :

- qu'une table est inutile ;
- qu'un historique est trop long ;
- qu'un index est inutile ;
- qu'un snapshot peut être supprimé ;
- qu'une donnée est reconstructible ;
- qu'un champ peut être dédupliqué sans impact ;
- qu'une rétention peut être raccourcie.

Ces réponses nécessitent la **Phase 2 — cartographie READ / WRITE / DELETE** puis la cartographie fonctionnelle.

---

## 16. Gate Phase 1

### Contrôles

- [x] P1.01 — nombre de lignes
- [x] P1.02 — taille SQLite réelle
- [x] P1.03 — taille des index, auto-index inclus
- [x] P1.04 — taille moyenne par ligne
- [x] P1.05 — plus grosses colonnes TEXT / JSON / BLOB
- [x] P1.06 — ancienneté
- [x] P1.07 — taux de croissance
- [x] P1.08 — freelist / SQLite state
- [x] P1.09 — FK entrantes / sortantes et `foreign_key_check`

### P1.10

- [x] `DB_STORAGE_MAP.md` produit
- [x] inventaire physique consolidé
- [ ] relecture humaine finale effectuée

---

## 17. Prochaine phase

Après validation humaine de ce document :

> **Phase 2 — Cartographie code READ / WRITE / DELETE**

Objectif :

identifier précisément, pour chaque table prioritaire :

- qui écrit ;
- qui lit ;
- qui supprime ;
- runtime ;
- UI ;
- analytics ;
- audit ;
- compliance ;
- maintenance ;
- test-only ;
- code legacy/dead.

Aucune purge ne doit être effectuée avant cette cartographie.
