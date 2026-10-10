# Roadmap performance eBay — collecte, diagnostic, retrait et découverte

Ce programme est distinct de la roadmap produit active
`EBAY_PRODUCT_ROADMAP.md` (Grab, Publish, Monitor, Protect).
Il décrit la suite : mesurer les annonces publiées, juger un retrait,
qualifier un candidat, puis chercher des opportunités.

Le backlog filtrable est `EBAY_PERFORMANCE_TODO.csv`.
Les durées sont indicatives.

## Règles non négociables

- Démarrer une collecte minimale dès la semaine 1.
- Ne jamais remplacer des données manquantes par zéro.
- Ne jamais inventer des statistiques journalières à partir de totaux agrégés.
- Séparer marge réelle et marge prévisionnelle ; taux publicitaire CPS global historisé.
- Ne pas retirer une annonce sur le seul critère des faibles impressions.
- Vérifier le coût économique du maintien et les risques fournisseur ou conformité.
- Garder une validation humaine pour les retraits au début.
- Ne pas présenter une estimation de demande comme des ventes observées.

## Vision
**V3 découvre → V2 qualifie → eBay publie → V1 mesure / conserve / optimise / propose le retrait → résultats pour améliorer V2/V3.**

## Contexte retenu
- Partir de la base Seller Workspace déjà en production. Ne pas recréer le catalogue.
- 500 à 2 000 annonces eBay, produits neufs, catégories variées, dropshipping sans stock.
- Publicité eBay au coût par vente (CPS), taux identique sur toutes les annonces.
- Pas encore de série quotidienne fiable de trafic par annonce.
- V1 : observation jusqu’à 90 jours glissants, collecte quotidienne si la granularité le permet.

## Principes de décision
1. Priorité aux données observables et à leur qualité ; MISSING ≠ 0.
2. Impressions d’abord pour le diagnostic, mais retrait conditionné au coût marginal, au risque et au potentiel.
3. Règles explicables V1 avant score pondéré arbitraire.
4. Une vente rentable récente peut protéger une annonce à faible fréquence.
5. Conformité dropshipping eBay et fiabilité fournisseur comme conditions bloquantes.
6. V3 distingue fréquence, marge unitaire et profit attendu avec incertitude.

## Planning indicatif et dépendances
| Jalon | Horizon | Dépendance | Livrable |
|---|---|---|---|
| J00 — Cadrage et demarrage collecte | Semaine 1 | Aucune | Lancer un premier relevé sans attendre la finalisation de l architecture |
| J01 — Audit API et faisabilite | Semaines 1-2 | J00 démarré | Valider les dimensions reellement accessibles avant tout modele de trafic |
| J02 — SQLite et collecte industrialisee | Semaines 2-6 | J01 partiellement validé | Produire une base historique fiable et un collecteur idempotent |
| J03 — V1 diagnostic explicable | Semaines 5-10 | J02 opérationnel | Diagnostiquer sans suppression automatique ni score arbitraire |
| J04 — Evaluation economique du retrait | Apres 30-90 jours de collecte | J03 + historique et frais boutique | Determiner si supprimer apporte une valeur economique |
| J05 — V2 onboarding | Apres stabilisation du collecteur et du diagnostic | J02 + sources concurrence | Qualifier un candidat avant publication |
| J06 — V3 recherche opportunites | Apres validation des sources et V2 | J05 + audit sources demande | Decouvrir candidats REGULAR, HIGH_MARGIN et BALANCED |
| J07 — Integration et pilotage | Apres V1/V2/V3 fonctionnels | J04/J05/J06 | Boucle complete et suivi des resultats |

## Découpage pragmatique
**Livraison 1 (prioritaire) :** J00 à J03, puis collecte en continu. Un premier outil utile peut être obtenu en ~5–10 semaines selon les API et la disponibilité du développeur.

**Période d’observation :** J04 après accumulation d’un historique suffisant (30 jours pour diagnostic préliminaire, jusqu’à 90 jours pour décisions mieux fondées).

**Livraison 2 :** J05, à engager lorsque les données et le diagnostic sont stabilisés.

**Livraison 3 :** J06 puis J07 ; durée à estimer après preuve de faisabilité des sources de demande.

## Gates / décisions GO-NO GO
- **G1 API :** une matrice de granularité prouvée par des tests sur 20 annonces, avec plan B.
- **G2 Collecte :** imports idempotents, logs, sauvegarde restaurable, taux de complétude mesuré.
- **G3 V1 :** diagnostics compréhensibles, marges correctes, aucune clôture automatique.
- **G4 Retrait :** coût marginal de maintien chiffré, critères et validation humaine.
- **G5 V2 :** comparables fiables, conformité, marge et fournisseur vérifiés.
- **G6 V3 :** source de demande clairement qualifiée (observée/proxy/estimée).

## Données à récolter en priorité

La base existe. On complète des séries datées. On ne crée une table que lorsqu’aucune table actuelle ne porte déjà la donnée.

| Priorité | Données | Fréquence | Déjà en base | À collecter |
|---|---|---|---|---|
| P0 | Impressions par annonce | Quotidienne | Non | `ebayListingMetricDays.impressions`, script `collect_listing_performance` |
| P0 | Vues par annonce | Quotidienne | Non | `ebayListingMetricDays.views`, même script |
| P0 | Prix de vente eBay | À chaque changement + relevé quotidien | Dernier prix seulement : `ebayDiscoveredListings.currentPrice` | Changement dans `ebayListingFieldChanges.sale_price`, relevé du jour dans `ebayListingMetricDays.sale_price` |
| P0 | Disponibilité fournisseur | Quotidienne + changements | Oui : `trackings` (`available`, `created`) et `products.quantity` / `online`. Observations dans `supplierMonitorObservations` | Rien à créer ; garder le relevé quotidien |
| P0 | Ventes et quantités vendues | Synchronisation quotidienne | Non. `listingCounters` est un compteur de shop, pas des ventes par annonce | `ebayListingMetricDays.units_sold` et `sales_amount` |
| P1 | Coût fournisseur et livraison | Quotidienne ou à chaque changement | Prix courant dans `products.price`. Détail `itemPrice` / `shippingPrice` dans `supplierMonitorObservations` quand le moniteur passe | Changement seulement : `supplierOfferChanges` |
| P1 | Dépenses et données publicitaires | Quotidienne si disponibles | Taux courant dans `ebayListingAdvertisingRates.advertisingRate` | Emplacement `ebayListingMetricDays.ad_spend` ; pas de collecte tant que l’API ne donne pas la dépense |
| P1 | Prix concurrents comparables | Périodique | Non | `ebayComparableOffers` reçoit un relevé ; pas encore de source périodique |
| P1 | Titre, catégorie, caractéristiques | Initialement + changements | Dernier état : `ebayDiscoveredListings.title`, `categoryId`, `categoryName`. Titre fournisseur dans `products.title`. Aspects sur les brouillons, pas sur l’annonce en ligne | `ebayListingFieldChanges` : `title`, `category_id`, `category_name`, `aspects` |
| P2 | Photo principale et historique des optimisations | À chaque changement | Photo courante : `ebayDiscoveredListings.imageUrl` | Non retenu : ne pas enregistrer les photos |

Les annonces, SKU, prix courant, titre et catégorie sont déjà dans `ebayDiscoveredListings`, reliées à `listings` et `products` quand une source fournisseur existe. L’OAuth eBay est déjà en place dans `ebayAccounts`.

Pour V2/V3 seulement, et après cette collecte : `product_candidates`, `competitor_offers`, `onboarding_snapshots`, `onboarding_decisions`, `discovery_runs`, `discovery_candidates`, `candidate_listing_links`, `outcome_evaluations`.

## Indicateurs de pilotage
- Collecte : annonces couvertes, complétude, retard, erreurs et taux de reprise.
- V1 : annonces par diagnostic, marge réelle, marge projetée, coût de conservation, recommandations validées.
- V2 : candidats publiés, marge à 30/60/90 jours, taux de survie et erreurs de sélection.
- V3 : qualité des correspondances, fréquence estimée, marge, profit attendu et précision ex post.

## Risques et points à vérifier
- La granularité eBay Analytics par annonce et par jour est incertaine : ne pas la présumer.
- Les ventes réalisées des concurrents ne sont pas forcément accessibles : tester avant V3.
- Une annonce dormante peut être économiquement neutre : retirer seulement avec justification.
- Vérifier le modèle de dropshipping autorisé par eBay et les délais de livraison.
- Une même publicité CPS peut avoir des frais uniquement sur ventes attribuées : utiliser les frais réels en V1.
- SQLite : WAL, migrations, sauvegardes et tests de restauration.

## Ce qui est volontairement hors périmètre initial
Clôture automatique, prix dynamiques, optimisation automatique du taux publicitaire, modèle ML complexe, publication massive non validée.

## Jalons

## J00 — Cadrage et demarrage collecte

**Horizon :** Semaine 1  
**Priorité du jalon :** P0  
**Objectif :** Démarrer les séries P0 manquantes sur la base actuelle, sans recréer le catalogue

## TODO détaillée

- [ ] **J00-01 [P0]** Vérifier la couverture des annonces déjà présentes dans `ebayDiscoveredListings`, `listings` et `products`
  - **Terminé quand :** Écart connu entre annonces eBay actives et lignes déjà en base
- [ ] **J00-02 [P0]** Tenir le tableau de priorité ci-dessus comme dictionnaire : une série n’est créée que si la donnée est absente
  - **Terminé quand :** Chaque ligne P0 a un emplacement existant ou une série à ouvrir
- [ ] **J00-03 [P0]** Vérifier que les comptes OAuth existants ont les scopes Analytics nécessaires aux impressions et aux vues
  - **Terminé quand :** Test de lecture sur 20 annonces, sans nouveau secret dans le dépôt
- [ ] **J00-04 [P0]** Ouvrir les séries quotidiennes absentes : impressions, vues, historique du prix de vente eBay, ventes et quantités
  - **Terminé quand :** Premier relevé horodaté en SQLite pour ces quatre séries. La disponibilité fournisseur reste dans `trackings`
- [ ] **J00-05 [P0]** Noter hypotheses, inconnues et risques de conformite
  - **Terminé quand :** Registre de risques versionne

## Critères de sortie du jalon
- [ ] Tous les éléments P0 ont une preuve de réalisation.
- [ ] Les limites et problèmes non résolus sont documentés.
- [ ] Les livrables sont versionnés et reproductibles.
- [ ] Décision explicite : poursuivre, corriger ou reporter.

## Notes / décisions
- Date de validation :
- Responsable :
- Risques ouverts :

## J01 — Audit API et faisabilite

**Horizon :** Semaines 1-2  
**Priorité du jalon :** P0  
**Objectif :** Valider les dimensions reellement accessibles avant tout modele de trafic

## TODO détaillée

- [ ] **J01-01 [P0]** Tester 20 annonces et rapports 1/7/30 jours pour impressions et vues
  - **Terminé quand :** Matrice metrique x dimension x periode x API
- [ ] **J01-02 [P0]** Verifier si LISTING x DAY est possible ou si seulement des agregats existent
  - **Terminé quand :** Preuve par payloads et limites documentees
- [ ] **J01-03 [P0]** Tester pagination, quotas, retards, retroactivite et dates marketplace
  - **Terminé quand :** Journal de tests reproductible
- [ ] **J01-04 [P0]** Tester Fulfillment pour commandes, annulations et retours
  - **Terminé quand :** Rapprochement ventes/listing fiable
- [ ] **J01-05 [P1]** Tester rapports Marketing CPS : ventes attribuees, ad_fees, statut, impressions si disponibles
  - **Terminé quand :** Schema de publicite fonde sur champs observes
- [ ] **J01-06 [P0]** Definir plan B si trafic journalier par annonce indisponible
  - **Terminé quand :** Strategie de snapshots periodiques sans inventer des valeurs quotidiennes
- [ ] **J01-07 [P1]** Verifier possibilites et restrictions de recherche concurrentielle et de ventes observees
  - **Terminé quand :** Matrice V2/V3 de sources et niveaux de confiance

## Critères de sortie du jalon
- [ ] Tous les éléments P0 ont une preuve de réalisation.
- [ ] Les limites et problèmes non résolus sont documentés.
- [ ] Les livrables sont versionnés et reproductibles.
- [ ] Décision explicite : poursuivre, corriger ou reporter.

## Notes / décisions
- Date de validation :
- Responsable :
- Risques ouverts :

## J02 — SQLite et collecte industrialisee

**Horizon :** Semaines 2-6  
**Priorité du jalon :** P0  
**Objectif :** Étendre la base existante avec les séries P0 manquantes et un collecteur idempotent

## TODO détaillée

- [ ] **J02-01 [P0]** Activer WAL, foreign_keys, busy_timeout et migrations versionnees
  - **Terminé quand :** Base testable et migrations reversibles ou restaurees
- [ ] **J02-02 [P0]** Creer ebay_listings, traffic_snapshots avec period_start/end/dimension/source
  - **Terminé quand :** Aucune ventilation journaliere artificielle
- [ ] **J02-03 [P0]** Creer orders/order_lines, listing_events, price_history, supplier_offer_history
  - **Terminé quand :** Historique datable et jointures fiables
- [ ] **J02-04 [P0]** Creer ad_rate_history global et ad_transactions avec frais reellement factures
  - **Terminé quand :** Marge realisee distincte de marge projetee
- [ ] **J02-05 [P0]** Implementer imports idempotents avec cle de deduplication
  - **Terminé quand :** Deux executions identiques ne dupliquent rien
- [ ] **J02-06 [P0]** Representer MISSING, ZERO, NOT_APPLICABLE, STALE distinctement
  - **Terminé quand :** Qualite des donnees exploitable
- [ ] **J02-07 [P0]** Gerer jetons, retry/backoff, limites API, logs, reprise et alertes
  - **Terminé quand :** Echecs visibles et recuperables
- [ ] **J02-08 [P0]** Planifier collecte quotidienne avec fuseau marketplace et UTC technique
  - **Terminé quand :** Execution automatisee avec journal
- [ ] **J02-09 [P0]** Tester sauvegarde et restauration SQLite
  - **Terminé quand :** Restauration integre et verifiee
- [ ] **J02-10 [P1]** Mettre en place controle de couverture par metrique
  - **Terminé quand :** Objectif >=95% sur donnees techniquement disponibles

## Critères de sortie du jalon
- [ ] Tous les éléments P0 ont une preuve de réalisation.
- [ ] Les limites et problèmes non résolus sont documentés.
- [ ] Les livrables sont versionnés et reproductibles.
- [ ] Décision explicite : poursuivre, corriger ou reporter.

## Notes / décisions
- Date de validation :
- Responsable :
- Risques ouverts :

## J03 — V1 diagnostic explicable

**Horizon :** Semaines 5-10  
**Priorité du jalon :** P0  
**Objectif :** Diagnostiquer sans suppression automatique ni score arbitraire

## TODO détaillée

- [ ] **J03-01 [P0]** Calculer impressions par jour exploitable et vues sur periodes comparables
  - **Terminé quand :** Metriques avec denominateurs et qualite explicites
- [ ] **J03-02 [P0]** Calculer ventes, marge contributive reelle et projetee
  - **Terminé quand :** Frais CPS reels sur ventes attribuees et scenario global previsionnel
- [ ] **J03-03 [P0]** Historiser disponibilite fournisseur et changements de prix/contenu
  - **Terminé quand :** Periodes de transition et indisponibilite reconnues
- [ ] **J03-04 [P0]** Implementer LOW_VISIBILITY, LOW_ATTRACTIVENESS, LOW_CONVERSION
  - **Terminé quand :** Diagnostics lisibles avec preuves
- [ ] **J03-05 [P0]** Implementer NEGATIVE_MARGIN, SUPPLIER_RISK, DATA_MISSING, RECENT_CHANGE
  - **Terminé quand :** Regles prioritaires testees
- [ ] **J03-06 [P0]** Identifier PROFiT_PROTECTED et differences REGULAR/HIGH_MARGIN/BALANCED
  - **Terminé quand :** Vente rentable recente protegee de retrait simpliste
- [ ] **J03-07 [P1]** Comparer par categorie uniquement si cohortes suffisantes
  - **Terminé quand :** Pas de percentiles trompeurs
- [ ] **J03-08 [P0]** Produire rapport CLI ou tableau minimal triable
  - **Terminé quand :** Liste actionable et justification par annonce
- [ ] **J03-09 [P0]** Tester cas limites zero vs missing, listing jeune, fournisseur indisponible
  - **Terminé quand :** Tests unitaires des decisions

## Critères de sortie du jalon
- [ ] Tous les éléments P0 ont une preuve de réalisation.
- [ ] Les limites et problèmes non résolus sont documentés.
- [ ] Les livrables sont versionnés et reproductibles.
- [ ] Décision explicite : poursuivre, corriger ou reporter.

## Notes / décisions
- Date de validation :
- Responsable :
- Risques ouverts :

## J04 — Evaluation economique du retrait

**Horizon :** Apres 30-90 jours de collecte  
**Priorité du jalon :** P0  
**Objectif :** Determiner si supprimer apporte une valeur economique

## TODO détaillée

- [ ] **J04-01 [P0]** Relever abonnement boutique, annonces incluses, frais insertion/renouvellement
  - **Terminé quand :** Cout marginal par annonce documente
- [ ] **J04-02 [P0]** Evaluer limites catalogue, cout de maintenance, erreurs fournisseur, risque compte
  - **Terminé quand :** Cout d opportunite et risque operationnel qualifies
- [ ] **J04-03 [P0]** Distinguer dormant sans cout, optimisable, a risque, deficitaire
  - **Terminé quand :** Arbre de decision economique
- [ ] **J04-04 [P0]** Definir gates de retrait : donnees, disponibilite, prix, ventes, modifications recentes
  - **Terminé quand :** Regles versionnees et justifiables
- [ ] **J04-05 [P0]** Definir 60 jours exploitables / 90 et 3 evaluations comme hypotheses a calibrer
  - **Terminé quand :** Seuils valides sur distributions reelles
- [ ] **J04-06 [P0]** Construire workflow de validation humaine + reverification juste avant cloture
  - **Terminé quand :** Aucune cloture non confirmee
- [ ] **J04-07 [P1]** Mesurer faux positifs et raisons de maintien
  - **Terminé quand :** Audit des recommandations

## Critères de sortie du jalon
- [ ] Tous les éléments P0 ont une preuve de réalisation.
- [ ] Les limites et problèmes non résolus sont documentés.
- [ ] Les livrables sont versionnés et reproductibles.
- [ ] Décision explicite : poursuivre, corriger ou reporter.

## Notes / décisions
- Date de validation :
- Responsable :
- Risques ouverts :

## J05 — V2 onboarding

**Horizon :** Apres stabilisation du collecteur et du diagnostic  
**Priorité du jalon :** P1  
**Objectif :** Qualifier un candidat avant publication

## TODO détaillée

- [ ] **J05-01 [P0]** Creer product_candidates et identite canonique produit/variantes
  - **Terminé quand :** Candidat lie a fournisseurs et futurs listings
- [ ] **J05-02 [P0]** Rechercher offres eBay comparables avec controle de correspondance
  - **Terminé quand :** Matches notes par confiance
- [ ] **J05-03 [P0]** Comparer prix total livraison et conditions comparables
  - **Terminé quand :** Benchmark horodate et echantillon qualifie
- [ ] **J05-04 [P0]** Calculer marge projetee avec frais eBay, taux CPS global et retours
  - **Terminé quand :** Scenarios attribue/non attribue documentes
- [ ] **J05-05 [P0]** Verifier fournisseur, disponibilite, livraison et conformite dropshipping eBay
  - **Terminé quand :** Hard gates avant publication
- [ ] **J05-06 [P1]** Evaluer demande par signaux observes vs proxies vs estimations
  - **Terminé quand :** Aucune vente concurrente inventee
- [ ] **J05-07 [P1]** Implementer PUBLISH/TEST/REVIEW/REJECT avec justification
  - **Terminé quand :** Decision explicable et versionnee
- [ ] **J05-08 [P0]** Conserver snapshot de decision et lien candidat-listing
  - **Terminé quand :** Evaluation ex post a 30/60/90 jours

## Critères de sortie du jalon
- [ ] Tous les éléments P0 ont une preuve de réalisation.
- [ ] Les limites et problèmes non résolus sont documentés.
- [ ] Les livrables sont versionnés et reproductibles.
- [ ] Décision explicite : poursuivre, corriger ou reporter.

## Notes / décisions
- Date de validation :
- Responsable :
- Risques ouverts :

## J06 — V3 recherche opportunites

**Horizon :** Apres validation des sources et V2  
**Priorité du jalon :** P2  
**Objectif :** Decouvrir candidats REGULAR, HIGH_MARGIN et BALANCED

## TODO détaillée

- [ ] **J06-01 [P0]** Auditer acces fournisseurs, eBay recherche et droits d usage
  - **Terminé quand :** Sources autorisees et limites explicites
- [ ] **J06-02 [P0]** Definir familles de produits et contraintes exclusion/conformite
  - **Terminé quand :** Univers de recherche controle
- [ ] **J06-03 [P0]** Rechercher produits fournisseurs et dedupliquer catalogue existant
  - **Terminé quand :** Candidats nouveaux uniquement
- [ ] **J06-04 [P0]** Calculer prix cible, marge unitaire et risque fournisseur
  - **Terminé quand :** Opportunites viables en premiere passe
- [ ] **J06-05 [P1]** Mesurer concurrence et signaux de demande avec incertitude
  - **Terminé quand :** Scores de confiance visibles
- [ ] **J06-06 [P1]** Produire 3 classements REGULAR, HIGH_MARGIN, BALANCED
  - **Terminé quand :** Frequence, marge et profit 90j separes
- [ ] **J06-07 [P1]** Transmettre top candidats a V2 sans publication automatique
  - **Terminé quand :** Pipeline V3->V2 trace
- [ ] **J06-08 [P1]** Mesurer precision des predictions apres publication
  - **Terminé quand :** Backtesting et amelioration

## Critères de sortie du jalon
- [ ] Tous les éléments P0 ont une preuve de réalisation.
- [ ] Les limites et problèmes non résolus sont documentés.
- [ ] Les livrables sont versionnés et reproductibles.
- [ ] Décision explicite : poursuivre, corriger ou reporter.

## Notes / décisions
- Date de validation :
- Responsable :
- Risques ouverts :

## J07 — Integration et pilotage

**Horizon :** Apres V1/V2/V3 fonctionnels  
**Priorité du jalon :** P2  
**Objectif :** Boucle complete et suivi des resultats

## TODO détaillée

- [ ] **J07-01 [P0]** Relier discovery_id, candidate_id, listing_id et order_lines
  - **Terminé quand :** Tracabilite bout en bout
- [ ] **J07-02 [P0]** Comparer previsions V2/V3 aux profits V1 a 30/60/90 jours
  - **Terminé quand :** Rapport predit vs realise
- [ ] **J07-03 [P1]** Mesurer taux de survie, profit par annonce, frequence et marge par profil
  - **Terminé quand :** KPIs par strategie
- [ ] **J07-04 [P1]** Mettre en place revisions de seuils versionnees et simulations
  - **Terminé quand :** Aucun changement silencieux
- [ ] **J07-05 [P1]** Ajouter controle des droits et audit des actions destructives
  - **Terminé quand :** Historique decisions et validations
- [ ] **J07-06 [P1]** Formaliser procedures incidents, sauvegardes et supervision
  - **Terminé quand :** Exploitation reproductible

## Critères de sortie du jalon
- [ ] Tous les éléments P0 ont une preuve de réalisation.
- [ ] Les limites et problèmes non résolus sont documentés.
- [ ] Les livrables sont versionnés et reproductibles.
- [ ] Décision explicite : poursuivre, corriger ou reporter.

## Notes / décisions
- Date de validation :
- Responsable :
- Risques ouverts :
