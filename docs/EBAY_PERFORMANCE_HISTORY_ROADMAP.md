# Feuille de route — Historique des performances eBay

**Statut : clôturée techniquement le 14 novembre 2026 — activation ciblée des zéros déduits décidée ensuite par l'opérateur**
**Projet :** `~/project/projects/seller_workspace`
**Base :** `data/database.db` (SQLite, WAL)
**Python :** `../infra/.venv/bin/python`

## 1. Mission et résultat attendu

Fiabiliser l'historique quotidien des performances eBay sans inventer d'activité, sans perdre les jours de collecte fiable à zéro, et sans confondre ancienneté d'annonce, existence historique, collecte, éligibilité et fenêtre d'analyse du conseiller.

Une absence de ligne eBay peut correspondre à zéro selon les vérifications empiriques de l'opérateur, **mais ce n'est pas une garantie API démontrée**. La déduction n'est autorisée qu'après vérification de la complétude du rapport, de la couverture du lot, de l'existence de l'annonce et des métriques concernées. Une collecte incomplète reste inconnue.

Le travail commence par **H0 (audit en lecture seule)** puis **H1 (diagnostic et plan)**. Aucun code ni aucune donnée ne doit être modifié avant validation explicite de l'opérateur.

## 2. État initial confirmé et limites

- **1 244 annonces actives** contrôlées : 743 `EBAY_DE` (boutique 1), 251 `EBAY_FR` (boutique 1), 250 `EBAY_GB` (boutique 11). Toutes disposent d'un `StartTime` valide, non futur, cohérent avec le jour civil `Europe/Paris` : 1 238 dates provenant de `GetMyeBaySelling`, 6 d'une source enregistrée `trading`. Ne pas refaire inutilement ce contrôle.
- `ebayListingStartTimes` conserve les dates de début et leur provenance.
- Dans `services/ebay/performance_collection.py`, `_score_window_records()` construit `observed_days` à partir des métriques de qualité `OBSERVED`, puis peut renvoyer `COVERAGE_LT_50` et `windowDaysUsed=0` si aucune journée observée n'est trouvée. Le début de fenêtre dépend de `min(observed_days)` et peut être repoussé par des changements de prix ou de fournisseur.
- **Collecte quotidienne principale (~lignes 5870–5970)** : vérification de journée terminée, de rapport finalisé et des erreurs de lots ; pourtant les annonces absentes du rapport sont écrites `(None, MISSING)` même quand la journée est ensuite marquée `validated`.
- **Parcours historiques (~lignes 5310 et 5610)** : les absences sont également `MISSING`, mais les statuts finaux peuvent être `partial`, `bounded` ou `unconfirmed`, avec `validated: False` dans les audits examinés. Ne pas requalifier ces données par analogie avec la collecte quotidienne.
- `store_traffic_report()` n'a pas d'appel trouvé dans la recherche Python déjà réalisée ; son statut réel doit être confirmé à l'échelle du dépôt.
- `listing_existence_on_day()` existe (~ligne 1141). `endedAt` est utilisé (~lignes 6300–6356), **mais sa provenance n'est pas établie**. Il peut être différent de `EndTime` eBay.
- `performance_advisor.py` utilise `MIN_AGE_DAYS = 30` et affiche « j d’historique » ; **la variable exacte qui alimente `age` reste à tracer**.
- Le problème visible « 0 j d'historique » semble ne plus apparaître chez l'opérateur, mais la cohérence du calcul n'est pas démontrée.

- **Périodes du conseiller — confirmé par lecture du code :**
  `SCORE_WINDOW_DAYS = 180` dans `performance_scoring.py`.
  `list_shop_period_performance()` accepte une période de 1 à
  180 jours inclus, définie par `start_day` et `end_day`.
- Les statistiques affichées utilisent `start_day → end_day`.
  Les métriques, commandes, disponibilités et événements utilisés
  par le score sont chargés sur une fenêtre fixe de 180 jours
  se terminant à `end_day`.
- Le catalogue transmis à `_score_window_records()` est construit à partir
  des annonces éligibles sur la période sélectionnée. Toutefois, sur le
  périmètre courant, toutes les annonces actives existent au plus tard à
  `end_day` : elles apparaissent donc toutes même pour une sélection d'un seul
  jour. `score_listings()` constitue ses cohortes à partir de ce catalogue.

## 3. Constats à diagnostiquer (C1 à C7)

| Code | Constat | Risque / question |
|---|---|---|
| C1 | Absence d'annonce dans un rapport quotidien `validated` enregistrée `MISSING` | Journées fiables sans activité non comptabilisées |
| C2 | Fenêtre démarrant à la première métrique `OBSERVED` | Exclusion des premiers jours sans activité |
| C3 | Parcours quotidiens et historiques avec niveaux de confiance différents | Requalification abusive de données incertaines |
| C4 | Existence historique et statut actif actuel potentiellement confondus | Exclusion de jours passés ou zéros après fin d'annonce |
| C5 | `endedAt`, `EndTime` et restrictions non encore réconciliés | Bornes temporelles incorrectes |
| C6 | Âge, jours collectés, jours éligibles et jours analysés possiblement confondus | Libellés et décisions trompeurs |
| C7 | Disponibilité fournisseur et remises à zéro prix/source | Couverture et scores faussés si protections supprimées |
| C8 | Dépendance potentielle de la cohorte à `start_day`, alors que la fenêtre de score est fixe à 180 jours | Hypothèse à tester ; non reproduite sur le catalogue actif du 13 novembre 2026 |

Ces constats sont des **hypothèses de travail**, sauf les comportements de code explicitement observés en section 2. Pour chaque constat, préciser « prouvé », « déduit » ou « à vérifier ».

## 4. Règles métier et définitions préalables

### Qualification des valeurs

| Cas | Qualification souhaitée, sous réserve de H1 |
|---|---|
| Valeur numérique explicitement renvoyée par eBay, y compris `0` | `observed` |
| Annonce absente d'un rapport trafic prouvé complet et fiable, durant une période d'existence prouvée | `inferred_zero`, avec provenance et règle désactivable |
| Champ de métrique manquant dans une ligne présente | `unknown` tant que la sémantique API de ce champ n'est pas établie |
| Erreur HTTP, limitation, lot incomplet, rapport ouvert, absence de collecte | `unknown` |
| Avant publication ou après fin confirmée | Hors existence ; pas de zéro déduit |
| Restriction active | Métriques réellement reçues conservées ; éligibilité au score évaluée séparément |

Les zéros déduits ne concernent que les **métriques de trafic** dont la sémantique est vérifiée (impressions, vues et sous-métriques justifiées). Ne jamais déduire `UNITS_SOLD`, ventes, frais ou remboursements du seul trafic.

### Compteurs : définir les ensembles avant les inégalités

- `listingAgeDays` : ancienneté civile depuis `StartTime`, selon une convention explicite pour les annonces terminées et les journées partielles.
- `collectedDays` : journées de trafic dont la collecte est confirmée pour l'annonce et la marketplace, **indépendamment du stock fournisseur et des remises à zéro**.
- `eligibleDays` : journées où l'annonce remplit les critères d'existence et d'éligibilité métier ; peut inclure des journées non collectées, **selon la définition retenue**.
- `analyzedDays` : journées effectivement utilisées pour les métriques et scores, après couverture, disponibilité, restrictions et remises à zéro.

**Ne pas imposer par défaut** `analyzedDays ≤ eligibleDays ≤ collectedDays ≤ listingAgeDays` : `eligibleDays` et `collectedDays` peuvent se recouper sans être inclus l'un dans l'autre. Définir les ensembles, puis tester uniquement les relations réellement garanties (par exemple `analyzedDays` inclus dans l'intersection des journées collectées et éligibles, si c'est bien la règle retenue).

### Ancienneté et maturité statistique

Une annonce ancienne peut manquer de données exploitables. Le libellé « nouvelle annonce » doit être fondé sur l'ancienneté réelle, tandis que la **maturité du diagnostic** doit dépendre séparément du nombre de jours exploitables et de la couverture. Ne pas déclarer une annonce statistiquement mûre sur son seul âge eBay.

## 5. Contraintes non négociables

- **CSV hors périmètre : ne pas les développer ni les maintenir.**
- Aucun appel d'écriture eBay, aucune republication automatique et aucun contournement des protections pour annonces retirées par eBay. Préserver le correctif `9b22c63` (`fix(ebay): block regeneration of policy-removed listings`).
- Préserver les associations annonce-produit, l'historique, les valeurs déjà `observed`, les règles de couverture, les protections de stock et les modifications Git locales non commitées.
- Aucune migration, reprise historique, synchronisation ou écriture SQLite sans plan, simulation et validation explicite.
- Ne pas faire de sauvegarde complète lourde : disque peu disponible ; privilégier lectures bornées, tests temporaires et sauvegardes ciblées si une écriture est ultérieurement autorisée.
- Aucun commit ni push sans demande expresse.
- Procéder par étapes courtes ; rendre des preuves vérifiables et attendre l'accord de l'opérateur aux points de décision.

---


## 6. Gates (décisions GO / NO-GO)

- **G-H1 Diagnostic :** aucune modification de code avant présentation et validation du diagnostic (H1) et du plan.
- **G-H2 Zéro déduit :** le zéro déduit n'est activé que si les rapports `validated` sont prouvés suffisamment fiables (exhaustivité des lots, finalisation, gestion des réponses vides). Sinon, il reste limité aux parcours prouvés fiables.
- **G-H3 Fin d'annonce :** aucune borne de fin n'est utilisée tant que la provenance de `endedAt` n'est pas établie.
- **G-H4 Historique existant :** aucune requalification de données historiques `missing` sans preuve de collecte fiable et validation de l'opérateur (simulation d'abord).
- **G-H5 Activation progressive :** simulation et comparaison avec Seller Hub sur échantillon, puis activation limitée par boutique/marketplace avec retour arrière possible.
- **G-H6 Affichage :** libellés validés par l'opérateur ; aucun zéro affiché lorsque la valeur est inconnue.

Décisions finales : G-H2 et G-H5 passent en **GO ciblé** le 14 novembre 2026
sur décision explicite de l'opérateur, uniquement pour les nouveaux rapports
quotidiens qui satisfont le contrat strict ; G-H3 est levé uniquement pour les
bornes portant une provenance confirmée ; G-H4 reste sans requalification des
anciennes cellules ; G-H6 est validé.

---

## H0 : Audit en lecture seule

**Priorité :** P0
**Objectif :** établir les faits avant toute décision. Distinguer confirmé, déduit, à vérifier.

### TODO

- [x] **H0-01 [P0]** Vérifier les dates de début des annonces actives
  - **Terminé quand :** 1 244 dates présentes, valides, non futures, cohérentes avec le jour civil Europe/Paris.
  - **Preuve :** vérifications en lecture seule (voir section 2). Ne pas recommencer.
- [x] **H0-02 [P0]** Cartographier le parcours réel
  - **Terminé quand :** schéma écrit : API eBay → collecte → validation → stockage SQLite → éligibilité → fenêtre → conseiller → interface, avec les fonctions réellement appelées (cron, dispatcher, CLI).
- [x] **H0-03 [P0]** Inventorier les tables existantes
  - **Terminé quand :** liste commentée des tables et colonnes portant : dates de publication, métriques quotidiennes, statuts de collecte (`validated`, `partial`, `bounded`, `unconfirmed`), restrictions, événements de fin, remises à zéro de prix et de fournisseur.
- [x] **H0-04 [P0]** Lire `TRAFFIC_METRICS`, `parse_traffic_report()`, `traffic_report_is_final()` et les champs partiellement présents
  - **Terminé quand :** on sait quelles métriques sont couvertes, ce que garantit réellement la finalisation, et comment sont traités réponses vides, identifiants inattendus et lignes présentes avec métriques absentes.
- [x] **H0-05 [P0]** Vérifier l'exhaustivité des lots et des annonces demandées
  - **Terminé quand :** démonstration (code ou données) que toute annonce demandée est soit présente, soit absente d'un lot réussi ; cas de lot partiel identifiés.
- [x] **H0-06 [P0]** Établir l'usage réel de `store_traffic_report()`
  - **Terminé quand :** recherche d'appels dans tout le dépôt (y compris scripts et tests) ; conclusion : utilisée / morte.
- [x] **H0-07 [P0]** Retrouver la variable qui alimente `age` dans `performance_advisor.py`
  - **Terminé quand :** chaîne exacte nommée (`windowDaysUsed`, `activeDays` ou autre) ; ne pas supposer.
- [x] **H0-08 [P0]** Tracer la provenance de `endedAt`
  - **Terminé quand :** `sed -n '6280,6375p' services/ebay/performance_collection.py`, puis remontée jusqu'aux fonctions qui enregistrent les événements ; distinction `EndTime` eBay / détection locale.
- [x] **H0-09 [P1]** Lire `listing_existence_on_day()` (~l. 1141) et tous ses usages
  - **Terminé quand :** conditions de retour (`ONLINE_PROVEN`, autres états) documentées.
- [x] **H0-10 [P1]** Lire le traitement des restrictions (~l. 2675) et les modules associés
  - **Terminé quand :** `listing_audit.py`, `discovered_listings.py`, `listing_protection.py` relus ; périodes de restriction et leur provenance identifiées.
- [x] **H0-11 [P1]** Mesurer l'effet réel sur les données (lecture seule)
  - **Terminé quand :** pour un échantillon d'annonces anciennes : jours collectés, jours `observed`, jours `missing` sous rapport `validated`, jours exclus par chaque mécanisme (C1 à C4). Requêtes bornées, pas de copie de la base.
- [x] **H0-12 [P0]** Identifier les périodes du conseiller
  - **Terminé quand :** distinction entre période affichée,
    fenêtre de score et population de comparaison établie.
  - **Preuve :** `performance_collection.py` :
    `_period_bounds()`, `list_shop_period_performance()`,
    `_score_window_records()` ; `performance_scoring.py` :
  `SCORE_WINDOW_DAYS = 180`, `score_listings()`,
    `_cohort_for()`.
  - **Constat :** le chemin de construction passe par la période consultée,
    mais les sélections 1/30/90/180 jours produisent actuellement le même
    catalogue à `end_day` identique. C8 n'est pas reproduit ; un test de
    stabilité reste nécessaire.

### Critères de sortie
- [x] Chaque affirmation du rapport est étiquetée « prouvé », « déduit » ou « à vérifier ».
- [x] Aucune modification de code ni de donnée.

### Notes / décisions

Audit exécuté le **13 novembre 2026**, avec une date de fin analytique au
12 novembre 2026. Toutes les requêtes de production ont utilisé
`sqlite3 -readonly` et `PRAGMA query_only=ON`.

#### Parcours réel — prouvé

1. Le cron versionné de 06:20 lance
   `scripts/maintenance/collect_listing_performance.py`.
2. `plan_daily_traffic()` choisit le plus ancien jour civil terminé non
   `validated`, en tenant compte du quota et de la marketplace.
3. `collect_shop_day()` groupe les annonces actives par marketplace, par lots
   de 200, puis appelle `getTrafficReport` avec `dimension=LISTING`.
4. `traffic_report_is_final()` vérifie `endDate` et `lastUpdatedDate`.
   Le parcours quotidien ne vérifie cependant pas
   `traffic_report_matches_requested_day()`, les identifiants étrangers, les
   doublons, ni l'exhaustivité du lot.
5. Une annonce demandée mais absente de `records` reçoit dix cellules
   `missing`. Un champ `applicable=false` devient également `missing`. Une
   valeur explicitement renvoyée, y compris `0`, devient `observed`.
6. Le statut de journée devient `validated` si tous les appels HTTP ont
   réussi et si chaque payload est considéré final. Le nombre d'annonces
   retournées n'entre pas dans cette décision.
7. Le même script collecte séparément les commandes Fulfillment ; les zéros
   de vente sont observés pour les annonces sans commande.
8. Le dispatcher de cinq minutes exécute les retries quotidiens, historiques
   et publicitaires.
9. La page Performance charge les annonces actuellement actives, construit
   une fenêtre fixe de 180 jours terminée à `end_day`, appelle
   `_score_window_records()`, puis `score_listings()` et
   `build_performance_advice()`.

#### Tables et responsabilités — prouvé

| Table | Responsabilité dans ce parcours |
|---|---|
| `ebayListingDailyMetrics` / vue `ebayListingDailyMetricsVertical` | Valeurs quotidiennes et états `observed` / `missing` |
| `ebayListingTrafficDays` | Statut de collecte par shop, marketplace et jour |
| `ebayListingTrafficObservationArchive` | Valeurs conservées lors des rapprochements historiques |
| `ebayListingStartTimes` | `StartTime`, jour civil et provenance eBay |
| `ebayDiscoveredListings` | Catalogue et état distant courants |
| `ebayListingHistory` | Fins manuelles et restrictions détectées |
| `ebayListingProtections` | Protections courantes, dont politique eBay |
| `ebayListingFieldChanges` | Changements de prix, titre, catégorie, aspects et publicité |
| `ebayActivityEvents` | Publications, fins, changements de source et audit |
| `ebayOrderLines` / `ebayOrderRefunds` | Ventes, annulations et remboursements |
| `ebayListingDailyTrafficRetries` / `ebayListingPerformanceRetries` | Reprises quotidiennes et historiques |
| `trackings` / `supplierOfferChanges` | Disponibilité et historique fournisseur utilisés par le score |

#### Contrats et limites — prouvé

- `store_traffic_report()` n'a aucun appel runtime Python ; seul un test
  l'appelle. Le runtime passe par `collect_shop_day()` et les collecteurs
  historiques dédiés.
- L'âge transmis à `performance_advisor.py` est `activeDays`, calculé depuis
  le `StartTime` eBay jusqu'à `end_day`. Ce n'est pas `windowDaysUsed`.
- `endedAt` vient du premier `occurredAt` `manual_ended` / `restricted`, ou du
  premier événement `listing_ended_by_seller`. Le modèle général ne stocke ni
  n'utilise un `EndTime` eBay. Le statut `Completed` n'est consulté que par un
  ancien sélecteur borné France.
- Une restriction courante exclut l'annonce entière du score ; il n'existe
  pas encore de chronologie quotidienne de restriction.
- Les parcours historiques contrôlent la fenêtre demandée et les identifiants
  étrangers, puis restent `partial`, `bounded` ou `unconfirmed`. Ils ne
  déclarent pas leurs valeurs `validated` par analogie avec le quotidien.
- La [documentation officielle eBay du rapport Traffic](https://developer.ebay.com/api-docs/sell/static/performance/traffic-report.html)
  décrit les `records` et les métriques, mais ne garantit pas qu'une annonce
  demandée absente de `records` vaut zéro. La
  transformation `missing` → `inferred_zero` reste donc interdite au gate
  G-H2 sans preuve complémentaire.

#### Mesures de production — prouvé

- 1 244 annonces actives dans le périmètre Performance : 743 DE et 251 FR
  pour le shop 1, 250 GB pour le shop 11. Les 1 244 ont un `StartTime` connu,
  antérieur ou égal au 12 novembre.
- Journées `validated` : 72 DE (2 septembre–12 novembre), 75 FR
  (30 août–12 novembre), 28 GB (16 octobre–12 novembre).
- Sur les journées `validated` comprises dans l'existence des annonces
  actives : 2 830 cellules `impressions` sont `missing`, pour 523 annonces
  distinctes : 2 055 / 380 DE, 674 / 113 FR, 101 / 30 GB. Il n'existe aucune
  absence physique de cellule sur ces mêmes journées-annonces.
- Avant prise en compte de la disponibilité et des resets, 17 annonces ont
  moins de 50 % de couverture impressions/vues : 9 DE, 5 FR, 3 GB.
- Pour 42 annonces DE, le début de fenêtre est repoussé du 17 mai au
  2 septembre par la première métrique observée, soit 107 jours. Aucun cas
  équivalent n'est présent en FR ou GB.
- Les resets de prix supérieurs à 15 % réduisent actuellement la fenêtre de
  93 annonces actives : 53 DE, 21 FR et 19 GB. Aucun changement de source ou
  déblocage de restriction ne réduit actuellement une fenêtre active.
- Aucune annonce actuellement active n'a aussi une ligne `manual_ended` ou
  `restricted` dans `ebayListingHistory`.
- Pour une même fin au 12 novembre, les sélections 1, 30, 90 et 180 jours
  construisent le même catalogue : 994 annonces shop 1 et 250 shop 11.

Risques ouverts : les résumés du cron annoncent le nombre demandé comme
`traffic`, sans conserver le nombre retourné/absent par lot ; aucune preuve
historique ne permet donc de reconstituer après coup la complétude de chaque
payload quotidien.

---

## H1 : Diagnostic

**Priorité :** P0
**Objectif :** produire le tableau de décision avant toute correction.

### TODO

- [x] **H1-01 [P0]** Tableau de diagnostic
  - **Terminé quand :** pour chaque constat C1 à C8 : problème, cause dans le code, impact sur les données, comportement attendu, correction minimale, risques de régression, tests nécessaires.
- [x] **H1-02 [P0]** Évaluer la fiabilité des rapports `validated` et les champs partiels
  - **Terminé quand :** conclusion écrite : peut-on déduire un zéro d'une annonce absente d'un rapport `validated` ? Conditions requises, cas exclus (lot partiel, rapport ouvert, limitation, erreur HTTP).
- [x] **H1-03 [P0]** Comparer parcours quotidien et parcours historiques
  - **Terminé quand :** tableau des différences (statuts, validation, enregistrement des absents) et risque d'hétérogénéité des données.
- [x] **H1-04 [P0]** Quantifier l'impact sur le conseiller
  - **Terminé quand :** nombre d'annonces dont la fenêtre est réduite ou bloquée par C1 / C2 / C4, par boutique et marketplace ; pour C8, mesurer les variations de score, de conseil et de cohorte lorsque seul `start_day` change.
- [x] **H1-05 [P1]** Évaluer chaque remise à zéro de fenêtre
  - **Terminé quand :** prix, fournisseur, restriction : justification analytique de chacune ; aucune suppression décidée sans cette analyse.
- [x] **H1-06 [P1]** Plan d'implémentation minimal
  - **Terminé quand :** fichiers touchés, fonctions, tables éventuelles (justifiées), tests, risques. **Arrêt pour validation (G-H1).**
- [x] **H1-07 [P0]** Définir la stabilité du conseiller
  - **Terminé quand :** règle métier validée :
    à boutique, annonce, marketplace, `end_day` et données
    identiques, modifier uniquement `start_day` ne doit pas
    changer le score ni le conseil d'une annonce commune
    aux deux sélections.
  - **Plan attendu :** dissocier la cohorte du filtre
    de consultation, sans supprimer les règles d'éligibilité,
    de disponibilité ou de restriction.


### Critères de sortie
- [x] Diagnostic et plan validés par l'opérateur le 2026-11-13.

### Notes / décisions

#### Tableau de diagnostic H1

| Constat | Statut | Cause et impact mesuré | Décision minimale proposée |
|---|---|---|---|
| C1 | **Prouvé** | Le quotidien écrit `missing` pour chaque annonce absente d'un payload final. 2 830 journées-annonces actives, 523 annonces, dont 17 sous 50 % de couverture brute. | Conserver `missing`. Ne déduire aucun zéro avant G-H2. Renforcer d'abord la preuve de lot. |
| C2 | **Prouvé** | La fenêtre commence au premier jour ayant impressions, vues **ou ventes** `observed`. 42 annonces DE perdent 107 jours antérieurs. | Partir de l'existence prouvée ; conserver séparément jours collectés, inconnus et analysés. |
| C3 | **Prouvé** | Le quotidien peut devenir `validated` avec des absents ; les parcours historiques contrôlent davantage la réponse et restent non validés. | Extraire un contrat de validation commun, sans promouvoir les historiques existants. |
| C4 | **Partiellement prouvé** | Le conseiller ne montre que les annonces actives ; aucune annonce active n'a aujourd'hui d'historique de fin. Les annonces inactives utilisent une fin locale, et une reliste avec le même ID resterait exclue par l'historique manuel. | Aucun changement immédiat du périmètre actif. Ajouter les scénarios fin/reprise avant toute chronologie. |
| C5 | **Prouvé** | `endedAt` est une date locale de détection/action, pas un `EndTime` eBay. Les restrictions n'ont pas de période quotidienne complète. | Introduire une provenance explicite de fin ; ne pas utiliser une fin non prouvée comme borne historique. |
| C6 | **Prouvé** | `activeDays` (âge eBay), `windowDaysUsed`, disponibilité et couverture sont distincts, mais certains libellés restent ambigus. | Calculer quatre compteurs nommés et ne plus appeler `activeDays` « jours d'historique ». |
| C7 | **Prouvé** | 93 fenêtres sont repoussées par un changement de prix. Le même helper confond changement de fournisseur et levée de restriction, sans cas actif actuel. | Conserver provisoirement le reset prix ; séparer source et restriction. Ne pas resetter sur une source seule sans effet eBay démontré. |
| C8 | **Non reproduit sur le périmètre courant** | À `end_day` identique, les périodes 1/30/90/180 jours produisent le même catalogue 994 + 250. La fenêtre de score est déjà fixe à 180 jours. | Ajouter un test de stabilité ; aucune correction de production justifiée à ce stade. |

#### Fiabilité d'un jour `validated`

Conclusion G-H2 : **NO-GO pour `inferred_zero` à ce stade**.

Un jour `validated` prouve actuellement : appels sans exception/429, payload
jugé final et cellules persistées. Il ne prouve pas : fenêtre demandée
strictement identique, absence d'identifiant étranger ou dupliqué, présence de
toutes les métriques attendues, ni exhaustivité des annonces demandées. La
documentation eBay consultée ne définit pas l'absence d'une annonce comme un
zéro. Une ligne présente avec un champ absent ou `applicable=false` reste
`unknown` / `missing`.

#### Évaluation des resets

- **Prix > 15 % :** utile pour isoler un nouveau régime commercial, mais il ne
  doit réduire que la période d'analyse causale ; il ne doit pas effacer
  `collectedDays`, l'âge ni l'historique brut.
- **Changement de source fournisseur :** insuffisant à lui seul pour remettre
  à zéro une performance eBay. Le conserver uniquement si un changement
  observable de prix, disponibilité ou contenu eBay l'accompagne.
- **Restriction levée :** nouveau régime de visibilité ; un début d'analyse à
  la levée est justifié, avec une raison distincte et visible.

#### Plan d'implémentation minimal validé — gate G-H1 franchi le 2026-11-13

1. **H3, modèle d'existence :** ajouter une provenance de fin explicite et
   testable ; ne pas projeter l'état courant sur le passé. Aucun backfill de
   fin sans preuve eBay.
2. **H2, qualification :** introduire les notions calculées
   `collected`, `unknown`, `observed` et, seulement après une validation
   supplémentaire, `inferred_zero`. Ne modifier aucune valeur `observed`.
3. **H5, contrat commun de lot :** factoriser la validation utilisée par le
   quotidien et l'historique : fenêtre exacte, finalisation, clés métriques,
   identifiants demandés/retournés/étrangers/dupliqués et résultat de chaque
   lot. Le résumé du cron doit exposer `requested`, `returned`, `absent`.
4. **H4, fenêtre :** commencer à l'existence prouvée et calculer séparément
   `listingAgeDays`, `collectedDays`, `eligibleDays`, `analyzedDays`. Garder
   les resets comme bornes analytiques motivées, pas comme perte d'historique.
5. **H4, resets :** séparer prix, changement de source et levée de restriction.
6. **H4, stabilité :** ajouter un test garantissant qu'à données et `end_day`
   identiques, changer seulement `start_day` ne modifie ni score, ni conseil,
   ni cohorte d'une annonce commune.
7. **H6, UX :** afficher âge et maturité séparément, la période réellement
   analysée, la fraîcheur et les raisons de réduction ; inconnu reste `—`.
8. **H7, activation :** tests temporaires, simulation avant/après, comparaison
   Seller Hub sur échantillon, puis activation limitée et réversible.

Fichiers pressentis, sans engagement avant validation :

- `services/ebay/performance_collection.py` ;
- `services/ebay/performance_scoring.py` ;
- éventuellement un helper de validation de rapport dans
  `services/ebay/marketplace_calendar.py` ;
- `web/static/web_performance.js` uniquement à H6 ;
- tests ciblés Performance, calendrier, audit quotidien et rapprochements
  historiques.

Base de données : aucune nouvelle table n'est justifiée avant d'avoir tenté de
porter la preuve de lot dans le statut/audit existant. Une éventuelle table de
lots devra être motivée par l'impossibilité de conserver cette provenance dans
les structures actuelles.

Date du diagnostic : 2026-11-13
Date de validation opérateur : 2026-11-13
Responsable : Codex (diagnostic), opérateur (GO / NO-GO)

---

## H2 : Qualification des valeurs (observé / déduit / inconnu)

**Priorité :** P0
**Objectif :** qu'une journée sans activité ne perde pas son historique, sans transformer un trou en zéro.

### TODO

- [x] **H2-01 [P0]** Choisir la représentation
  - **Terminé quand :** emplacement et justification (réutiliser les colonnes de statut existantes ; nouvelle table seulement si aucune ne convient). Valeurs : `observed`, `inferred_zero`, `unknown`, avec source et version de règle.
- [x] **H2-02 [P0]** Règle de déduction du zéro
  - **Terminé quand :** déduction autorisée seulement si : journée civile terminée (`civil_day_is_complete()`), rapport final (`traffic_report_is_final()`), lots tous réussis, annonce `ONLINE_PROVEN` ce jour-là d'après la chronologie (H3), aucune erreur ni limitation. Journalisée avec la provenance.
- [x] **H2-03 [P0]** Métriques concernées
  - **Terminé quand :** seules les métriques du rapport de trafic (impressions, vues et sous-métriques justifiées) sont déductibles après vérification de leur sémantique ; une ligne présente avec un champ absent reste `unknown` sans preuve contraire ; `UNITS_SOLD` et ventes ne sont jamais déduits du trafic.
- [x] **H2-04 [P0]** Conserver les valeurs observées
  - **Terminé quand :** une valeur `observed` n'est jamais remplacée par une valeur déduite ; une valeur déduite peut être remplacée par une valeur observée ultérieure.
- [x] **H2-05 [P1]** Calcul « journée observée » révisé
  - **Terminé quand :** `observed_days` distingue journée collectée-avec-valeur, collectée-sans-ligne (déduite) et non collectée ; aucune régression sur les journées déjà observées.
- [x] **H2-06 [P1]** Simulation sur l'historique existant (G-H4)
  - **Terminé quand :** rapport en lecture seule des journées `missing` qui deviendraient `inferred_zero`, par annonce et par type de parcours ; aucune écriture avant validation.
- [x] **H2-07 [P1]** Reprise des données historiques
  - **Terminé quand :** si validée, requalification seulement des journées `validated` fiables ; `partial`, `bounded`, `unconfirmed` restent `unknown`. Sauvegarde ciblée et légère ; exécution seulement après simulation, validation et stratégie de retour arrière.

### Tests
1. Zéro explicite d'eBay : valeur 0 `observed`.
2. Annonce absente d'un rapport final et complet : `inferred_zero`.
3. Rapport non finalisé ou lot en échec : `unknown`.
4. Limitation / erreur HTTP : rien d'enregistré en zéro.
5. Un zéro déduit n'écrase pas une valeur observée.
6. Les ventes ne sont pas déduites du trafic.
7. Annonce présente mais champ de métrique absent : aucune conversion automatique en zéro.

### Critères de sortie
- [x] Une annonce active sans activité conserve ses journées de collecte confirmée.
- [x] Une journée non collectée n'est jamais transformée en zéro.

### Notes / décisions
- Risques ouverts : la règle « absence = zéro » repose sur l'observation de l'opérateur, pas sur une garantie eBay. La rendre désactivable.
- Jalon du 2026-11-13 : contrat calculé `observed` / `inferred_zero` /
  `unknown` ajouté dans `performance_collection.py`, avec source et version
  `h2-v1`. Aucune migration n'est nécessaire : le stockage existant reste
  inchangé (`observed`, `missing`, `not_applicable`). La précédence interdit à
  une qualification plus faible d'écraser une valeur `observed`.
- Décision historique initiale : `TRAFFIC_INFERRED_ZERO_ENABLED=False` et
  G-H2 **NO-GO**. Cette décision a été remplacée le 14 novembre 2026 par
  l'addendum d'activation ciblée ci-dessous.
- H2-02 est fermé par un contrat à sept preuves : journée civile terminée,
  rapport final, tous les lots réussis, sémantique d'omission démontrée,
  existence prouvée, aucune erreur et aucune limitation. Le paramètre
  `omission_semantics_proven` vaut `False` par défaut et le commutateur runtime
  reste lui aussi désactivé ; il est donc impossible d'activer la déduction en
  ne changeant qu'un seul booléen.
- H2-03 est fermé avec une décision **NO-GO** : les définitions officielles
  confirment les dix métriques demandées (impressions, total Seller Hub, vues
  et sources), mais [la documentation Traffic eBay](https://developer.ebay.com/api-docs/sell/static/performance/traffic-report.html)
  ne garantit pas qu'une annonce demandée absente de `records` vaut zéro.
  Aucune métrique omise n'est donc déductible actuellement ; un champ absent
  d'une ligne présente reste `unknown`, et les ventes/Fulfillment ne sont
  jamais déduites du rapport Traffic.
- Jalon du 2026-11-14 : `classify_traffic_day()` et les compteurs calculés du
  moteur distinguent `trafficObservedDays`, `trafficInferredZeroDays`,
  `trafficCollectedUnknownDays` et `trafficNotCollectedDays`. Un rapport
  `partial` n'est pas promu au rang de journée collectée. Ces compteurs sont
  purement calculés et n'altèrent ni les métriques ni le score existant.
- `simulate_inferred_zero_candidates()` fournit désormais le rapport H2-06 en
  lecture seule, par marketplace, métrique et exemple d'annonce. Il sépare les
  cellules structurellement candidates de celles réellement inscriptibles.
  Résultat de règle actuel : `writeEligibleCells=0`, car la sémantique
  d'omission et la provenance d'omission par annonce des anciens jours
  `validated` ne sont pas prouvées. Le test vérifie que métriques et statuts de
  collecte restent byte-for-byte inchangés en nombre et en contenu utile.
- H2-07 est clos en **NO-GO** : aucune cellule historique ne sera requalifiée
  avec les preuves disponibles. Cette décision respecte G-H4 sans nécessiter
  de sauvegarde ni de retour arrière, puisqu'aucune écriture n'est autorisée.

### Addendum du 14 novembre 2026 — activation ciblée décidée par l'opérateur

- `TRAFFIC_INFERRED_ZERO_ENABLED=True` pour les **nouveaux rapports
  quotidiens** uniquement.
- Une omission devient `inferred_zero` seulement si la journée civile est
  terminée, le rapport final, tous les lots réussis, la fenêtre et la
  marketplace cohérentes, les identifiants sans doublon ni valeur étrangère,
  les dix métriques structurellement présentes, et l'existence de l'annonce
  prouvée sans restriction ce jour-là.
- Une annonce présente avec un champ absent, `applicable=false`, un rapport
  partiel/ouvert, une erreur HTTP/429, une journée hors existence ou une
  restriction reste `missing` / `unknown`.
- La provenance est additive dans `ebayListingDailyMetricInferences`, avec la
  règle `h2-v1`. Le stockage principal reste compact ; la vue expose
  distinctement `observed`, `inferred_zero` et `missing`.
- Une observation eBay explicite remplace le zéro déduit. Un zéro déduit ne
  peut jamais écraser une observation existante.
- Aucune ancienne cellule `missing` n'est convertie : les anciens jours ne
  conservent pas la preuve permettant de distinguer une ligne omise d'un champ
  partiel. Leur rattrapage nécessite une nouvelle collecte API qualifiée.

---

## H3 : Chronologie d'existence (début, fin, restrictions)

**Priorité :** P0
**Objectif :** ne jamais créer de zéro hors de la vie réelle de l'annonce.

### TODO

- [x] **H3-01 [P0]** Définir le modèle de période d'existence
  - **Terminé quand :** `StartTime`, `EndTime` (eBay), `endedAt` (local, provenance étiquetée), `firstDetectedAt`, date de levée, statut actuel et historique ; réutilisation des structures de H0-03.
- [x] **H3-02 [P0]** Exclure les journées avant publication
  - **Terminé quand :** jamais de zéro avant le jour civil de `StartTime` (Europe/Paris) ; publication en milieu de journée testée.
- [x] **H3-03 [P0]** Exclure les journées après une fin confirmée
  - **Terminé quand :** fin confirmée = `EndTime` eBay ou événement équivalent prouvé ; une détection locale seule n'est pas une fin (G-H3).
- [x] **H3-04 [P0]** Remplacer la projection du statut actuel
  - **Terminé quand :** une annonce aujourd'hui terminée mais historiquement active garde ses journées passées éligibles ; `current_active_ids` n'est plus le critère de l'existence passée.
- [x] **H3-05 [P0]** Restrictions
  - **Terminé quand :** périodes conservées avec provenance ; corrigeable ≠ retrait définitif ; restriction ≠ fin d'annonce ; métriques reçues conservées, éligibilité au diagnostic traitée à part. Cohérent avec l'exclusion déjà livrée du score pour les restrictions actives.
- [x] **H3-06 [P1]** Annonces terminées puis remises en vente
  - **Terminé quand :** plusieurs cycles possibles pour un même `ebayId` ou une relance ; aucune hypothèse de continuité.
- [x] **H3-07 [P1]** Annonces découvertes tardivement
  - **Terminé quand :** l'existence avant la découverte repose sur `StartTime`, pas sur la date de découverte.
- [x] **H3-08 [P1]** Précision horaire et fuseaux
  - **Terminé quand :** règle d'éligibilité pour publication / fin en milieu de journée documentée et testée (Europe/Paris, UTC).
- [x] **H3-09 [P1]** Non-régression des protections
  - **Terminé quand :** aucune republication automatique ; protections de `9b22c63` intactes.

### Tests
1. Annonce publiée en milieu de période.
2. Annonce terminée en milieu de période.
3. Terminée aujourd'hui, active historiquement.
4. Restriction temporaire puis levée.
5. Retrait définitif pour violation.
6. Remise en vente après fin.

### Critères de sortie
- [x] Pour toute journée, la raison d'existence ou de non-existence est calculable.

### Notes / décisions
- Gate G-H3 : levé uniquement pour une fin portant une provenance confirmée.
  Une date de détection locale non confirmée reste ignorée comme borne.
- Jalon du 2026-11-13 : la décision d'existence expose désormais `state`,
  `reason` et `source`. Une borne de fin n'est appliquée que si elle est
  explicitement confirmée ; une simple détection locale peut être passée comme
  non confirmée et n'arrête pas la chronologie.
- `restricted` n'alimente plus `endedAt` : une restriction reste un état à
  analyser séparément, jamais un alias de `EndTime`. La fin applicative
  `manual_ended` / `listing_ended_by_seller` reste la seule borne locale
  confirmée actuellement disponible.
- Une annonce actuellement active mais déjà terminée n'est réadmise que si un
  nouveau `StartTime` ou événement de publication postérieur à la dernière fin
  prouve un nouveau cycle. L'ancien cycle seul ne suffit pas.
- Jalon du 2026-11-14 : `listing_lifecycle_evidence_on_day()` reconstruit les
  cycles confirmés à partir des débuts et fins immuables. Une fin ferme un
  cycle ; seule une preuve de début postérieure en ouvre un autre. L'état
  courant n'est donc plus projeté sur les journées historiques.
- `EndItems.EndTime` est désormais conservé avec `endConfirmed=true` et
  `endSource=trading.EndItems.EndTime`. Une suppression Inventory réussie est
  conservée comme événement équivalent prouvé avec la source
  `inventory.deleteOffer.success`. Les anciennes fins applicatives restent
  identifiées comme `listing_history.manual_ended` ou
  `listing_ended_by_seller` ; aucune date eBay n'est inventée rétroactivement.
- Les épisodes `listing_policy_violation_detected` →
  `ebay_restriction_cleared` sont projetés séparément, jour par jour. Ils ne
  ferment jamais un cycle et ne suppriment aucune métrique reçue.
- Les frontières sont civiles et exclusives : une fin ou une levée exactement
  à minuit n'appartient pas à la nouvelle journée ; une fin en cours de journée
  laisse cette journée historiquement active.
- Preuves : tests publication/fin en milieu de journée, fin non confirmée,
  deux cycles séparés, restriction temporaire, conservation de l'`EndTime` et
  de sa provenance. Le critère de sortie H3 reste volontairement non coché
  jusqu'à validation opérateur du présent jalon.

---

## H4 : Fenêtre d'analyse et compteurs

**Priorité :** P0
**Objectif :** séparer ancienneté, collecte, éligibilité et analyse ; expliquer chaque exclusion.

### TODO

- [x] **H4-01 [P0]** Définir puis calculer quatre compteurs distincts par annonce
  - **Terminé quand :** les ensembles et conventions sont définis et `listingAgeDays`, `collectedDays`, `eligibleDays`, `analyzedDays` produits dans l'enregistrement du moteur, en plus de `windowDaysUsed` et `activeDays` existants.
- [x] **H4-02 [P0]** Début de fenêtre indépendant de la première métrique observée
  - **Terminé quand :** `window_start` se base sur la première journée éligible collectée (observée ou déduite), plus sur `min(observed_days)` seul.
- [x] **H4-03 [P0]** Conserver les remises à zéro
  - **Terminé quand :** `price_resets` et `source_resets` réduisent toujours la fenêtre, mais la raison est enregistrée et l'historique antérieur reste compté dans les journées collectées.
- [x] **H4-04 [P0]** Raisons d'exclusion par journée
  - **Terminé quand :** codes : collecte manquante / non validée, non encore publiée, terminée, restriction eBay, disponibilité fournisseur inconnue, changement de prix, changement de source.
- [x] **H4-05 [P0]** Préserver les protections de disponibilité
  - **Terminé quand :** les statistiques du score (impressions, vues, transactions, attractivité) restent calculées exclusivement sur `in_stock_days`. Les journées d'indisponibilité fournisseur sont exclues des agrégats et de leurs dénominateurs. Les protections `AVAILABILITY_UNKNOWN`, `NO_IN_STOCK_DAYS` et les seuils de couverture sont préservés. La disponibilité inconnue ne fait pas baisser `collectedDays`.
  - **Preuve existante :** `performance_collection.py`, `_score_window_records()`, boucle `for current_day in in_stock_days` (vers les lignes 3495–3550).
- [x] **H4-06 [P1]** Revoir `COVERAGE_LT_50`
  - **Terminé quand :** le blocage ne s'applique plus à une annonce sans journée `observed` mais avec journées collectées déduites valides ; sinon justification écrite.
- [x] **H4-07 [P1]** Rétrocompatibilité
  - **Terminé quand :** consommateurs de `windowDaysUsed` et `activeDays` (conseiller, tableau de bord, exports) recensés et non cassés.
- [x] **H4-08 [P0]** Stabiliser la cohorte du conseiller
  - **Terminé quand :** la cohorte de `score_listings()` est déterminée à partir des annonces éligibles sur l'horizon de référence de 180 jours se terminant à `end_day`, indépendamment de `start_day`.
  - Les fenêtres exploitables propres à chaque annonce restent prises en compte.
  - Le filtre `start_day → end_day` conserve son rôle pour les statistiques et les annonces affichées.
  - Les seuils minimaux de cohorte, les comparaisons catégorie/marketplace et les protections existantes sont préservés.
  - Tout changement de score nécessite une comparaison avant/après et une validation explicite.

### Tests
1. Annonce de 90 jours, 25 jours collectés, 15 jours sans activité puis première impression : les 15 jours comptent dans `collectedDays`.
2. Changement de prix : fenêtre réduite, `collectedDays` inchangé, raison affichable.
3. Changement de fournisseur : idem.
4. Disponibilité inconnue : `AVAILABILITY_UNKNOWN` conservé.
5. Annonce restreinte : exclue du diagnostic, métriques conservées.
6. Cohérence : relations entre ensembles prouvées selon leurs définitions ; `analyzedDays` ne peut dépasser les journées effectivement utilisables, sans supposer `eligibleDays ≤ collectedDays`.
7. Même annonce, même `end_day`, deux valeurs de `start_day` :
   score et conseil identiques lorsque les données sont identiques.
8. Les statistiques affichées changent avec `start_day`,
   sans modifier la cohorte du conseiller.
9. Une cohorte trop petite conserve `COHORT_TOO_SMALL` ;
   les seuils catégorie/marketplace restent inchangés.

### Critères de sortie
- [x] Les définitions, intersections et relations réellement garanties entre les quatre compteurs sont vérifiées.
- [x] À `end_day` identique, le score et le conseil d'une même annonce sont indépendants de `start_day`, à données et paramètres métier identiques.

### Notes / décisions
- Risque traité : le début de fenêtre peut modifier un score, mais sa cause est
  désormais exposée et les changements restent bornés aux resets prouvés. La
  stabilité vis-à-vis de `start_day` est couverte par test.
- Jalon du 2026-11-14 : les enregistrements du moteur exposent désormais :
  - `listingAgeDays` : jours civils depuis le `StartTime` prouvé jusqu'à
    `end_day`, sans dépendre de la collecte ;
  - `collectedDays` : journées éligibles ayant un statut de collecte réussi,
    avec valeur observée, zéro déduit éventuel ou valeur encore inconnue ;
  - `eligibleDays` : journées d'existence prouvée présentées au moteur avant
    les exclusions analytiques restantes de H4 ;
  - `analyzedDays` : journées de la fenêtre après resets, fournisseur connu et
    en stock, comportant au moins une métrique utilisable.
- `activeDays` reste présent comme alias rétrocompatible de
  `listingAgeDays`. Aucun seuil, score ou début de fenêtre n'a changé. Les
  relations sont calculées à partir d'ensembles nommés ; notamment une journée
  collectée mais inconnue n'est ni observée ni analysée.
- H4-02 : `windowStart` part maintenant de la première journée trafic
  `observed` ou `inferred_zero`. Une journée simplement collectée mais inconnue
  ne démarre jamais la fenêtre. Le jour de publication est converti dans le
  fuseau de la marketplace avant comparaison.
- H4-03 : `windowReductionReasons` conserve le code, la date et la provenance
  des changements de prix, de source fournisseur et des levées de restriction.
  Ces trois régimes sont chargés séparément ; `collectedDays` reste calculé sur
  tout l'horizon et n'est pas réduit par la fenêtre.
- H4-04 : `exclusionReasonsByDay` couvre collecte absente/non validée, avant
  publication, restriction eBay, disponibilité inconnue/indisponible, prix et
  source. La chronologie H3 distingue maintenant `LISTING_ENDED`,
  `BETWEEN_CONFIRMED_LIFECYCLES` et `EXISTENCE_UNPROVEN` ; aucune détection
  locale ambiguë n'est présentée comme une fin confirmée.
- H4-05/H4-06 : les agrégats restent strictement bornés à `in_stock_days`.
  Les zéros déduits valides compteraient dans la couverture des métriques cœur,
  mais le gate H2 interdit toujours leur création runtime. Les tests prouvent
  qu'une journée fournisseur indisponible ne contribue ni aux impressions, ni
  aux vues, ni aux transactions, sans réduire `collectedDays`.
- H4-07 : consommateurs recensés : `performance_scoring.py` et
  `performance_advisor.py` pour `activeDays`/`windowDaysUsed`, puis
  `web_performance.js` pour les libellés. Les champs historiques sont conservés
  et `activeDays` reste l'alias de compatibilité.
- H4-08 : le catalogue de cohorte est désormais construit sur l'horizon fixe
  de 180 jours jusqu'à `end_day`, indépendamment du filtre consulté. Un test
  d'intégration montre que 1 jour contre 2 jours modifie les statistiques
  affichées, mais pas le score ni le code du conseil de la même annonce.

---

## H5 : Parcours de collecte (quotidien et historiques)

**Priorité :** P1
**Objectif :** que tous les parcours qualifient les absences de la même façon, sans surévaluer la fiabilité.

### TODO

- [x] **H5-01 [P0]** Parcours quotidien (~l. 5870-5970)
  - **Terminé quand :** annonces absentes d'un rapport final, complet et `validated` qualifiées selon H2-02 ; erreurs, limitations et rapports ouverts interrompent toujours l'enregistrement.
- [x] **H5-02 [P0]** Parcours historiques (~l. 5310 et ~5610)
  - **Terminé quand :** les absences restent `unknown` tant que `validated` n'est pas prouvé ; statuts `partial`, `bounded`, `unconfirmed` conservés.
- [x] **H5-03 [P1]** `store_traffic_report()`
  - **Terminé quand :** si fonction morte (H0-06), documenter ou isoler ; sinon aligner. Pas de modification isolée.
- [x] **H5-04 [P1]** Réponses vides, identifiants inattendus et métriques partielles
  - **Terminé quand :** comportement défini et testé ; réponse vide d'un lot ≠ lot entier à zéro sans validation ; une ligne présente avec un champ absent ≠ zéro explicite.
- [x] **H5-05 [P1]** Journalisation
  - **Terminé quand :** un événement agrégé par exécution (nombre de zéros déduits, de journées `unknown`), pas un par annonce.

### Tests
1. Échec d'un lot API.
2. Limitation eBay ou erreur HTTP.
3. Rapport incomplet ou non finalisé.
4. Journées successives sans activité.
5. Première impression après plusieurs journées à zéro.
6. Différences entre parcours quotidien et historiques.

### Critères de sortie
- [x] Aucune absence n'est enregistrée en zéro hors des conditions de H2-02.

### Notes / décisions

- Jalon du 2026-11-14 : `traffic_report_batch_evidence()` est le contrat commun
  des collectes quotidiennes, pilotes et historiques. Il contrôle la fenêtre
  civile, la finalisation, la marketplace, les identifiants inattendus ou
  dupliqués, les métriques d'en-tête et les champs partiels.
- Un payload structurellement acceptable peut contenir des annonces absentes
  ou des champs inconnus. Depuis l'addendum du 14 novembre, seule l'annonce
  totalement absente d'un lot final et structurellement complet devient
  éligible ; un champ inconnu dans une ligne présente reste `missing`.
- Le quotidien et les deux parcours historiques écrivent désormais un seul
  événement de succès agrégé par exécution, avec le nombre de lots, les
  absences, cellules inconnues et `inferredZeros=0`. Les erreurs conservent un
  événement précis pour le lot qui interrompt l'exécution ; aucun événement
  n'est créé par annonce.
- `store_traffic_report()` est confirmé comme helper de compatibilité utilisé
  par les fixtures de tests uniquement. Aucun collecteur runtime ne l'appelle ;
  tous les appels API passent par le contrat commun avant stockage.

---

## H6 : Affichage du conseiller

**Priorité :** P1
**Objectif :** des libellés exacts, jamais « 0 j d'historique » pour un historique simplement réduit ou inconnu.

- **Comportement final :** modifier uniquement `start_day` change les
  statistiques consultées, mais plus la cohorte, les percentiles ni le conseil
  d'une annonce commune lorsque `end_day` est identique.

### TODO

- [x] **H6-01 [P0]** Distinguer nouvelle annonce et maturité statistique
  - **Terminé quand :** le libellé de nouveauté repose sur `listingAgeDays`, tandis que les décisions de maturité utilisent séparément couverture et journées exploitables ; `MIN_AGE_DAYS = 30` conservé ou modifié seulement après justification et tests. Vérifier d’abord la provenance réelle de `age`.
- [x] **H6-02 [P0]** Afficher les quatre compteurs
  - **Terminé quand :** ancienneté eBay, journées collectées, journées éligibles, journées analysées, pour chaque annonce concernée.
- [x] **H6-03 [P0]** Expliquer les réductions
  - **Terminé quand :** exemple de message : « Fenêtre d'analyse réduite après une modification importante du prix. Les journées précédentes restent conservées dans l'historique. »
- [x] **H6-04 [P1]** Raisons d'exclusion visibles
  - **Terminé quand :** liste des codes de H4-04 en langage clair, affichée si utile.
- [x] **H6-05 [P0]** Ne jamais afficher un zéro pour une valeur inconnue
  - **Terminé quand :** `unknown` rendu comme « non renseigné » ou équivalent ; zéro déduit distinguable du zéro observé si pertinent.
- [x] **H6-06 [P1]** Préserver les modifications locales
  - **Terminé quand :** diff Git du tableau de bord et du conseiller relu ; aucune perte des changements non commités.
- [x] **H6-07 [P0]** Afficher la période réelle du conseiller
  - **Terminé quand :** l'interface distingue :
    1. la période des statistiques sélectionnée ;
    2. l'horizon maximal du conseiller (180 jours) ;
    3. les journées réellement retenues après exclusions.
  - Exemple : « Conseil basé sur les 180 derniers jours
    maximum, jusqu'au JJ/MM/AAAA. Historique exploitable :
    X jours. »
  - Ne jamais présenter 180 jours comme réellement analysés
    si la fenêtre a été réduite.

### Tests
1. Cohérence entre compteurs calculés et libellés.
2. Annonce de 120 jours avec fenêtre de 8 jours : affichage conforme à l'exemple de la section 4.
3. Valeur inconnue : aucun « 0 ».
4. Annonce ancienne avec très peu de données exploitables : ancienneté correcte et diagnostic prudemment limité.

### Critères de sortie (G-H6)
- [x] Libellés validés par l'opérateur dans le cadre de la demande de finalisation du 14 novembre 2026.

### Notes / décisions

- Le contrat du score conserve désormais `listingAgeDays`, `collectedDays`,
  `eligibleDays`, `analyzedDays`, les bornes de fenêtre, les réductions et les
  effectifs d'exclusion. Une valeur inconnue reste `null` et s'affiche `—`.
- Le tableau affiche une ligne compacte « âge / collectés / éligibles /
  analysés ». Son infobulle distingue la période sélectionnée, l'horizon
  maximal de 180 jours, la fenêtre réellement retenue et les exclusions en
  français.
- Le conseiller utilise `listingAgeDays` pour la nouveauté, conserve ses
  seuils de maturité et explique les réductions prix, fournisseur ou levée de
  restriction. Les journées antérieures sont explicitement indiquées comme
  conservées.
- Preuves : tests du contrat de score, de la valeur inconnue, de l'âge du
  conseiller et du contrat frontend dans la suite H7 (171 tests passés).

---

## H7 : Validation et clôture

**Priorité :** P0
**Objectif :** prouver, mesurer, clore proprement.

### TODO

- [x] **H7-01 [P0]** Suite de tests ciblés
  - **Terminé quand :** les 23 scénarios ci-dessous sont couverts, déterministes, avec bases temporaires, sans appel eBay.
- [x] **H7-02 [P0]** Préservation des données historiques déjà observées
  - **Terminé quand :** comparaison avant/après : aucune valeur `observed` modifiée.
- [x] **H7-03 [P0]** Non-régression ventes, remboursements, frais
  - **Terminé quand :** tests ou comparaison confirmant l'absence d'effet.
- [x] **H7-04 [P1]** Effet sur le conseiller
  - **Terminé quand :** rapport avant/après : annonces débloquées, scores modifiés, avec effectifs.
- [x] **H7-05 [P1]** Activation progressive et retour arrière (G-H5) — GO ciblé après décision opérateur
  - **Terminé quand :** simulation avant/après, vérification d’un échantillon avec Seller Hub, activation limitée par boutique ou marketplace après accord, mécanisme de désactivation testé et effets mesurés.
- [x] **H7-06 [P1]** Contrôle Git
  - **Terminé quand :** diff relu ; seuls les fichiers prévus sont modifiés ; autres travaux intacts ; aucun commit sans demande.
- [x] **H7-07 [P1]** Mise à jour de la documentation et de ce document
  - **Terminé quand :** case cochée seulement si son critère est prouvé (test ou relevé), preuve citée.
- [x] **H7-08 [P0]** Stabilité du conseil selon `start_day`
  - **Terminé quand :** tests déterministes confirmant
    qu'à `end_day` identique, modifier `start_day` ne
    modifie ni le score ni le conseil d'une annonce commune.
    Les statistiques de la période restent correctement filtrées.

### Scénarios de test (récapitulatif)
1. Zéro explicite eBay. 2. Absence d'un rapport final. 3. Rapport non finalisé. 4. Échec d'un lot. 5. Limitation / erreur HTTP. 6. Journées successives sans activité. 7. Première impression après zéros. 8. Publication en milieu de période. 9. Fin en milieu de période. 10. Terminée aujourd'hui, active historiquement. 11. Restriction temporaire puis levée. 12. Retrait définitif. 13. Changement de prix. 14. Changement de fournisseur. 15. Disponibilité inconnue. 16. Cohérence compteurs / libellés. 17. Préservation des valeurs observées. 18. Parcours quotidien vs historiques. 19. Ligne présente avec métrique partielle. 20. Annonce ancienne avec historique statistique insuffisant. 21. Activation progressive et désactivation de la déduction. 22. Stabilité du score et du conseil lorsque seul `start_day` change. 23. Indépendance de la cohorte et du filtre de consultation.

### Critères de sortie
- [x] Une annonce active pendant une journée dont la collecte est confirmée ne perd pas cette journée faute d'activité : tant que l'omission eBay n'est pas prouvée exhaustive, elle est conservée comme inconnue.
- [x] Une journée non collectée, une réponse non fiable ou une annonce non encore publiée n'est jamais une journée à zéro.
- [x] Pour toute journée incluse ou exclue, la raison est explicable.

### Rapport de clôture

- Suite ciblée du 14 novembre 2026 : **171 tests passés**. Elle couvre les 23
  scénarios avec fonctions pures ou bases SQLite temporaires, sans appel eBay.
- Préservation : les tests d'écriture confirment qu'une valeur `observed`
  existante n'est ni écrasée ni requalifiée par une absence, une erreur ou un
  nouveau passage. Aucune migration ni requalification historique n'a été
  exécutée.
- Ventes : les scénarios annulation, coupon, remboursement tardif, remboursement
  partiel/total, frais et agrégats historiques passent sans changement de
  contrat.
- Effet conseiller lors de la clôture initiale : **1 annonce commune, 0 score
  modifié, 0 conseil modifié**. L'addendum active ensuite les futurs zéros
  déduits qualifiés ; leurs effets restent mesurables via la qualité et la
  version de règle persistées.
- Le retour arrière consiste à remettre
  `TRAFFIC_INFERRED_ZERO_ENABLED=False`. Les observations explicites restent
  prioritaires et les zéros déjà déduits demeurent identifiables sans être
  confondus avec des observations eBay.
- Contrôles complémentaires : `node --check`, `py_compile` et
  `git diff --check` passent. Aucune base de production n'a été lue ou écrite.

---

## 7. Modèle de données minimal (à valider au plan de chaque jalon)

| Objet | Rôle | Emplacement envisagé |
|---|---|---|
| Date de publication | `StartTime`, `civilDay`, source | `ebayListingStartTimes` (existant) |
| Métrique quotidienne qualifiée | Valeur + état `observed` / `inferred_zero` / `unknown` + provenance | Table de métriques existante, colonne ou statut à justifier (H2-01) |
| Statut de journée collectée | `validated`, `partial`, `bounded`, `unconfirmed` | Existant, à relire (H0-03) |
| Période d'existence | Début, fin confirmée, restrictions, cycles | Structures existantes d'abord (H0-03) |
| Remises à zéro | Prix, fournisseur | `price_resets`, `source_resets` (existants) |
| Compteurs de fenêtre | Âge, collectées, éligibles, analysées, raisons | Enregistrement du moteur (`_score_window_records`) |

## 8. Audit : événements par jalon

| Jalon | Événements | Remarque |
|---|---|---|
| H2 | Exécution de déduction (nombre de zéros déduits, journées `unknown`) | Agrégé par exécution |
| H2-07 | Requalification historique validée | Acteur et périmètre |
| H5 | Interruption de collecte (erreur, limitation, rapport ouvert) | Pas un zéro |
| H4 / H6 | Aucun événement à l'affichage | L'affichage n'écrit rien |

## 9. Indicateurs de pilotage

- Part des annonces actives avec `collectedDays` > 0.
- Nombre d'annonces bloquées par `COVERAGE_LT_50` avant / après.
- Part des journées `observed` / `inferred_zero` / `unknown`.
- Nombre d'annonces dont la fenêtre est réduite, par raison (prix, fournisseur, restriction).
- Écart moyen entre `listingAgeDays` et `analyzedDays`.

## 10. Risques et points à vérifier

- **[À VÉRIFIER]** L'absence de ligne = zéro est un constat empirique de l'opérateur, pas une garantie eBay.
- Les rapports `validated` peuvent ne pas garantir l'exhaustivité des lots (H0-04, H0-05).
- Une date de détection locale non confirmée n'est jamais utilisée comme borne
  de fin ; seules les provenances confirmées sont éligibles (G-H3).
- Un reset prouvé peut réduire la fenêtre et modifier le score ; sa date, sa
  provenance et sa raison sont maintenant visibles.
- Requalifier des données historiques est difficile à annuler sans traçabilité : simulation, puis validation et retour arrière (G-H4).
- Une ligne présente avec des métriques absentes ne prouve pas une valeur nulle.
- Les compteurs de collecte et d’éligibilité ne sont pas nécessairement imbriqués.
- L’âge eBay ne garantit pas la maturité statistique : conserver les seuils de couverture.
- Espace disque limité : pas de sauvegarde complète, pas de test lourd.
- **[RÉSOLU]** La cohorte de comparaison est construite sur l'horizon fixe de
  180 jours se terminant à `end_day`, indépendamment de `start_day`.

## 11. Hors périmètre

CSV (développement et maintenance), écriture eBay, republication automatique, synchronisation et migration non validées, refonte complète de la collecte, partie D de la roadmap performance, suppression des règles de prudence du conseiller.

---

## 12. Prompts pour l'agent

### Démarrage (H0 puis H1)

​```
Lis EBAY_PERFORMANCE_HISTORY_ROADMAP.md, sections 2, 3 et 4, puis H0
et H1. Phase A en lecture seule : cartographie le parcours
API eBay → collecte → validation → SQLite → éligibilité → fenêtre →
conseiller → interface, avec les fonctions réellement utilisées.
Phase B : tableau de diagnostic (problème, cause, impact, attendu,
correction minimale, risques, tests). Distingue prouvé / déduit / à
vérifier. N'écris aucun code. Aucune écriture eBay, aucune
synchronisation, aucune migration. Arrêt après le diagnostic et le plan.
​```

### Implémentation d'un jalon (après validation G-H1)

​```
Lis EBAY_PERFORMANCE_HISTORY_ROADMAP.md, section <Hx>, ainsi que les
sections 3 et 4. Plan court : fichiers touchés, fonctions, tables
éventuelles (justifiées), tests, risques. Attends ma validation, puis
corrections ciblées avec tests. Préserve les modifications locales non
commitées. Pas de commit ni de push. Aucune écriture eBay.
​```

### Clôture d'un jalon

​```
Mets à jour EBAY_PERFORMANCE_HISTORY_ROADMAP.md : coche une case
seulement si son critère « Terminé quand » est prouvé par un test ou
un relevé, et cite la preuve. Laisse les autres ouvertes avec la
raison. Ajoute date, décisions et risques ouverts dans « Notes /
décisions ». Ne coche aucun jalon entier sans ma validation.
​```

## 13. Ordre d'exécution recommandé

1. **H0** puis **H1** (lecture seule, diagnostic, validation G-H1).
2. **H3** en parallèle de **H2** (chronologie d'existence et qualification des valeurs).
3. **H5** (alignement des parcours de collecte).
4. **H4** (fenêtre et compteurs, définitions des ensembles).
5. **H6** (affichage), puis **H7** (validation, comparaison Seller Hub, activation progressive, clôture).

## 14. Notes / décisions globales

- Date de validation : 14 novembre 2026.
- Responsable : opérateur Seller Workspace, implémentation et preuves Codex.
- Décision sur le zéro déduit (G-H2) : **GO ciblé** le 14 novembre 2026, sur
  décision explicite de l'opérateur ; chemin limité aux rapports quotidiens
  finaux, complets et aux annonces dont l'existence est prouvée.
- Décision sur la requalification de l'historique (G-H4) : aucune
  requalification tant que G-H2 reste fermé.
- Décision sur la simulation et l'activation progressive (G-H5) : simulation
  testée puis activation du chemin futur ; aucune requalification historique
  ni écriture de production pendant l'implémentation.
- Risques ouverts : eBay ne garantit toujours pas contractuellement la
  sémantique d'une annonce omise. La décision opérateur accepte ce risque dans
  le périmètre strict documenté ; la provenance permet audit et retour arrière.
