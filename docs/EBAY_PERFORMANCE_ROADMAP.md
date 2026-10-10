# Roadmap performance eBay — collecte, diagnostic, retrait et découverte

Ce programme est distinct de la roadmap produit active
`EBAY_PRODUCT_ROADMAP.md` (Grab, Publish, Monitor, Protect).
Il décrit la suite : mesurer les annonces publiées, juger un retrait,
qualifier un candidat, puis chercher des opportunités.

L’avancement des checkpoints est dans la section du 10 octobre 2026.
Le filtre des tâches est `EBAY_PERFORMANCE_TODO.csv`, aligné sur les cases de ce document.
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
**V3 découvre → V2 qualifie → eBay publie → V1 observe, puis juge le maintien → résultats pour améliorer V2/V3.**

## Contexte retenu
- Partir de la base Seller Workspace déjà en production. Ne pas recréer le catalogue.
- 500 à 2 000 annonces eBay, produits neufs, catégories variées, dropshipping sans stock.
- Publicité eBay au coût par vente (CPS). Le taux est celui du shop, aujourd’hui 2 %, identique sur les annonces.
- Le trafic par annonce et par jour est accessible. La série n’est pas encore complète : le quota quotidien bloque le rattrapage.
- V1 : observation jusqu’à 90 jours glissants. Le relevé quotidien est en place, sa réussite du matin reste à confirmer après la réinitialisation du quota.

## Avancement au 10 octobre 2026

Cinq checkpoints sont tenus. Le contrôle de quota est écrit et le quota réel a été lu. Il n’est pas validé tant qu’une journée réelle n’a pas réussi après la réinitialisation du 11 octobre à 9 h 00. Le diagnostic d’observation peut commencer sans les frais publicitaires. La marge nette et les propositions de retrait attendent ces frais et un contrôle économique distinct.

**Tenus**

- CP01 — SQLite de production, historique des annonces et coûts fournisseur. Remise en service de Flask et du cron documentée dans l’infra.
- CP02 — Huit scopes OAuth, dont Analytics et Fulfillment. Lectures de trafic et de commandes effectives.
- CP03 — Impressions, vues et ventes par annonce et par jour. Les appels suivent les annonces du shop. Seul le shop 1 a un compte eBay actif : Allemagne, France et États-Unis, soit 6 appels. Le shop 11 n’a ni compte eBay ni annonce, donc 0 appel. Une absence Analytics reste absente.
- CP04 — Prix, titre et catégorie historisés. Coûts et livraison fournisseur suivis. La disponibilité reste dans `trackings`.
- CP05 — Taux du shop à 2 %. Les 15 annonces à 13,2 % et les 53 sans taux ont été réalignées. L’extension ne choisit plus le taux.

**En cours**

- CP10 — Quota `sell.analytics.traffic_report` lu par `getRateLimits` avec le jeton d’application. Le 10 octobre au soir : limite 100, utilisés 100, restants 0, fenêtre de 24 h, réinitialisation le 11 octobre 2026 à 9 h 00, heure de Paris. Ce quota est celui de l’application, partagé par toutes les boutiques qui utilisent ces identifiants. Il n’y a pas un quota de 100 par boutique. La réserve est le plus élevé entre 20 appels et le coût quotidien de toutes les boutiques actives. Aujourd’hui ce coût est 6, donc la réserve reste 20. Le relevé de 6 h 20 consomme cette réserve. Le rattrapage utilise le même calcul et ne part que s’il reste la journée plus cette réserve. Un HTTP 429 suspend la journée sans consommer les quatre essais techniques. Validation reportée au test réel après 9 h 00.
- CP06 — Cron root à 6 h 20 et dispatcher toutes les cinq minutes. Le relevé du 11 octobre à 6 h 20 part avant la réinitialisation : il sera refusé, puis repris après 9 h 00, sans zéro inventé.
- CP07 — La file SQLite contient 29 journées, du 10 septembre au 8 octobre inclus, sans trou. Le 10 septembre est partiel, 841 lignes d’impressions, et reste dans la file. Du 11 septembre au 8 octobre, 28 journées n’ont aucune ligne d’impressions. Le 9 octobre est complet, 910 lignes, et n’est pas dans la file. Une journée traitée n’est complète que si les annonces qui existaient ce jour-là sont couvertes.

**Ensuite, sans attendre les frais publicitaires**

- CP11a — Diagnostic d’observation : impressions, vues, ventes, prix, coût fournisseur, disponibilité et qualité des données. La marge affichée ici est prévisionnelle et le dit. Pas de retrait.

**Après des montants eBay observés**

- CP08 — Aucun montant publicitaire renvoyé par eBay. Le taux de 2 % n’est pas une dépense.
- CP09 — Marge nette par vente, seulement avec les frais réellement renvoyés.
- CP11b — Diagnostic économique complet, distinct de CP11a.

**Avant toute proposition de retrait**

- CP12 — Une annonce qui fonctionne mal n’est pas encore une annonce à retirer. Le statut intermédiaire est `REVIEW_CANDIDATE`. `REMOVE_CANDIDATE` vient ensuite, après le coût de maintien, le risque fournisseur ou de conformité, et une validation humaine.

**Reporté**

- CP13 — Prix concurrents et photos.

L’ordre est : confirmer CP10 après 9 h 00 le 11 octobre, puis CP11a, puis les frais et la marge nette, puis seulement les retraits. Ni V2 ni V3 avant une V1 d’observation exploitable. Les horizons de 5 à 10 semaines sont une estimation de développement, pas un critère de validation.

## Principes de décision
1. Priorité aux données observables et à leur qualité ; MISSING ≠ 0.
2. Le diagnostic dit si une annonce est vue et si elle vend. Le retrait est une décision séparée, jamais fondée sur les seules faibles impressions.
3. Règles explicables avant tout score. CP11a observe sans frais publicitaires réels. CP11b attend les montants eBay pour la marge nette.
4. Une vente rentable récente peut protéger une annonce à faible fréquence.
5. Conformité dropshipping eBay et fiabilité fournisseur comme conditions bloquantes.
6. V3 distingue fréquence, marge unitaire et profit attendu avec incertitude.

## Planning indicatif et dépendances
| Jalon | Horizon | Dépendance | Livrable | État au 10 oct. 2026 |
|---|---|---|---|---|
| J00 — Cadrage et demarrage collecte | Semaine 1 | Aucune | Lancer un premier relevé sans attendre la finalisation de l architecture | Tenu |
| J01 — Audit API et faisabilite | Semaines 1-2 | J00 démarré | Valider les dimensions reellement accessibles avant tout modele de trafic | Tenu pour le trafic et les ventes. Publicité et retours non prouvés |
| J02 — SQLite et collecte industrialisee | Semaines 2-6 | J01 partiellement validé | Produire une base historique fiable et un collecteur idempotent | Partiel : collecteur en place, historique incomplet |
| J03 — V1 diagnostic explicable | Semaines 5-10 | Séries déjà collectées pour CP11a. CP11b attend les frais observés | D’abord l’observation, ensuite le diagnostic économique | Pas commencé |
| J04 — Evaluation economique du retrait | Apres 30-90 jours de collecte | J03 + coût de maintien | `REVIEW_CANDIDATE`, puis `REMOVE_CANDIDATE` après validation humaine | Pas commencé |
| J05 — V2 onboarding | Apres stabilisation du collecteur et du diagnostic | J02 + sources concurrence | Qualifier un candidat avant publication | Après la V1 |
| J06 — V3 recherche opportunites | Apres validation des sources et V2 | J05 + audit sources demande | Decouvrir candidats REGULAR, HIGH_MARGIN et BALANCED | Après la V1 |
| J07 — Integration et pilotage | Apres V1/V2/V3 fonctionnels | J04/J05/J06 | Boucle complete et suivi des resultats | Après la V1 |

## Découpage pragmatique
**Livraison 1 (prioritaire) :** J00 à J03, puis collecte en continu. CP11a peut démarrer avec les séries déjà en base. Les 5 à 10 semaines sont une estimation de développement, pas un critère de clôture. Un jalon se ferme sur un résultat mesurable : collecte quotidienne réussie, couverture connue, marge dont le statut est explicite, diagnostic lisible, aucun retrait automatique.

**Période d’observation :** J04 après accumulation d’un historique suffisant (30 jours pour diagnostic préliminaire, jusqu’à 90 jours pour décisions mieux fondées).

**Livraison 2 :** J05, à engager lorsque les données et le diagnostic sont stabilisés.

**Livraison 3 :** J06 puis J07 ; durée à estimer après preuve de faisabilité des sources de demande.

## Gates / décisions GO-NO GO
- **G1 API :** une matrice de granularité prouvée par des tests sur 20 annonces, avec plan B.
- **G2 Collecte :** imports idempotents, logs, sauvegarde restaurable, taux de complétude mesuré.
- **G3 V1 :** CP11a compréhensible sans frais publicitaires réels. CP11b seulement quand la marge nette s’appuie sur des montants observés. Aucune clôture automatique.
- **G4 Retrait :** `REVIEW_CANDIDATE` avant `REMOVE_CANDIDATE`. Coût de maintien, risque fournisseur ou conformité, et validation humaine.
- **G5 V2 :** comparables fiables, conformité, marge et fournisseur vérifiés.
- **G6 V3 :** source de demande clairement qualifiée (observée/proxy/estimée).

## Données à récolter en priorité

La base existe. On complète des séries datées. On ne crée une table que lorsqu’aucune table actuelle ne porte déjà la donnée.

| Priorité | Données | Fréquence | Déjà en base | Reste à faire |
|---|---|---|---|---|
| P0 | Impressions par annonce | Quotidienne | Partiel : `ebayListingMetricDays.impressions`. Le 10 septembre a 841 lignes et reste en file. Du 11 septembre au 8 octobre, aucune ligne | Reprendre ces journées sans traiter une journée partielle comme close |
| P0 | Vues par annonce | Quotidienne | Même couverture que les impressions, métrique `views` | Même rattrapage |
| P0 | Prix de vente eBay | À chaque changement + relevé quotidien | Changements dans `ebayListingFieldChanges.sale_price`. Un relevé du prix courant, pas quarante jours | Poursuivre le relevé quotidien |
| P0 | Disponibilité fournisseur | Quotidienne + changements | Oui : `trackings` et `products.quantity` / `online` | Rien à créer |
| P0 | Ventes et quantités vendues | Synchronisation quotidienne | Oui, du 1er septembre au 9 octobre : `units_sold` et `sales_amount`. Un échec de lecture n’écrit pas de zéro | Poursuivre le relevé quotidien |
| P1 | Coût fournisseur et livraison | Quotidienne ou à chaque changement | Changements dans `supplierOfferChanges` | Les relier à chaque vente au moment de la marge |
| P1 | Dépenses et données publicitaires | Quotidienne si disponibles | Taux du shop à 2 %, réécrit par la conformité. Aucune dépense eBay | Relever `ad_spend` seulement quand eBay renvoie un montant |
| P1 | Prix concurrents comparables | Mis de côté | Non | Pas de collecte. `ebayComparableOffers` reste sans source |
| P1 | Titre, catégorie, caractéristiques | Initialement + changements | Changements `title`, `category_id`, `category_name` | Poursuivre. Les aspects seulement s’ils sont observés |
| P2 | Photo principale et historique des optimisations | À chaque changement | Photo courante seulement : `ebayDiscoveredListings.imageUrl` | Non retenu |

Les annonces, SKU, prix courant, titre et catégorie sont déjà dans `ebayDiscoveredListings`, reliées à `listings` et `products` quand une source fournisseur existe. L’OAuth eBay est déjà en place dans `ebayAccounts`.

Pour V2/V3 seulement, et après cette collecte : `product_candidates`, `competitor_offers`, `onboarding_snapshots`, `onboarding_decisions`, `discovery_runs`, `discovery_candidates`, `candidate_listing_links`, `outcome_evaluations`.

## Indicateurs de pilotage
- Collecte : annonces couvertes, complétude, retard, erreurs et taux de reprise.
- V1 : annonces par diagnostic, marge réelle, marge projetée, coût de conservation, recommandations validées.
- V2 : candidats publiés, marge à 30/60/90 jours, taux de survie et erreurs de sélection.
- V3 : qualité des correspondances, fréquence estimée, marge, profit attendu et précision ex post.

## Risques et points à vérifier
- Le trafic par annonce et par jour est prouvé. La limite effective de `traffic_report` est lue, pas codée en dur : 100 appels par 24 h le 10 octobre, partagés par l’application. Le shop 1 coûte 6 appels. Le shop 11 n’est pas connecté. La réserve effective est 20 tant que le coût quotidien des boutiques actives reste en dessous.
- Une journée présente dans la file peut déjà contenir des lignes partielles. Le 10 septembre en est une : 841 lignes, statut toujours en attente.
- Les ventes réalisées des concurrents ne sont pas forcément accessibles : tester avant V3.
- Une annonce peu vue peut coûter très peu à conserver. Une annonce apparemment rentable peut porter un risque fournisseur ou de conformité. Le diagnostic ne propose pas le retrait.
- Une même publicité CPS peut avoir des frais uniquement sur ventes attribuées. La marge nette attend ces frais. La marge prévisionnelle doit être nommée comme telle.
- SQLite : WAL, migrations, sauvegardes et tests de restauration.

## Ce qui est volontairement hors périmètre initial
Clôture automatique, prix dynamiques, optimisation automatique du taux publicitaire, modèle ML complexe, publication massive non validée.

## Jalons

## J00 — Cadrage et demarrage collecte

**Horizon :** Semaine 1  
**Priorité du jalon :** P0  
**Objectif :** Démarrer les séries P0 manquantes sur la base actuelle, sans recréer le catalogue

## TODO détaillée

- [x] **J00-01 [P0]** Vérifier la couverture des annonces déjà présentes dans `ebayDiscoveredListings`, `listings` et `products`
  - **Terminé quand :** 910 annonces actives et 3 terminées, toutes reliées à un produit. Les annonces ne sont pas supprimées pour combler un trou d’impressions
- [x] **J00-02 [P0]** Tenir le tableau de priorité ci-dessus comme dictionnaire : une série n’est créée que si la donnée est absente
  - **Terminé quand :** Chaque ligne P0 a un emplacement existant ou une série à ouvrir
- [x] **J00-03 [P0]** Vérifier que les comptes OAuth existants ont les scopes Analytics nécessaires aux impressions et aux vues
  - **Terminé quand :** Huit scopes en place, lectures de trafic et de commandes réussies, sans nouveau secret dans le dépôt
- [x] **J00-04 [P0]** Ouvrir les séries quotidiennes absentes : impressions, vues, historique du prix de vente eBay, ventes et quantités
  - **Terminé quand :** Relevés horodatés en SQLite. La disponibilité fournisseur reste dans `trackings`. Les jours manquants sont du rattrapage, pas une série à créer
- [x] **J00-05 [P0]** Noter hypotheses, inconnues et risques de conformite
  - **Terminé quand :** Risques ouverts notés ci-dessous et dans la section risques

## Critères de sortie du jalon
- [x] Tous les éléments P0 ont une preuve de réalisation.
- [x] Les limites et problèmes non résolus sont documentés.
- [ ] Les livrables sont versionnés et reproductibles.
- [x] Décision explicite : poursuivre, corriger ou reporter.

## Notes / décisions
- Date de validation : 10 octobre 2026
- Décision : poursuivre vers le rattrapage et le diagnostic. Photos et prix concurrents reportés.
- Livrables encore non commités : quota, conformité du taux publicitaire, collecteur.
- Risques ouverts : quota Analytics épuisé jusqu’au 11 octobre à 9 h 00 ; 29 journées en file, dont le 10 septembre déjà partiel.

## J01 — Audit API et faisabilite

**Horizon :** Semaines 1-2  
**Priorité du jalon :** P0  
**Objectif :** Valider les dimensions reellement accessibles avant tout modele de trafic

## TODO détaillée

- [x] **J01-01 [P0]** Tester le relevé quotidien d’impressions et de vues par annonce
  - **Terminé quand :** `getTrafficReport`, dimension `LISTING`, une journée. Les rapports 7 et 30 jours ne servent pas à fabriquer une série quotidienne
- [x] **J01-02 [P0]** Verifier si LISTING x DAY est possible ou si seulement des agregats existent
  - **Terminé quand :** Une journée et des lots d’annonces renvoient le détail. Une requête multi-jours n’est pas utilisée comme historique
- [x] **J01-03 [P0]** Tester pagination, quotas, retards, retroactivite et dates marketplace
  - **Terminé quand :** Lots de 200 annonces. Quota `traffic_report` lu : 100 appels / 24 h, 6 appels pour le shop 1. Rétrospection de deux ans. HTTP 429, erreur 2001. Journal `analytics-quota.log`
- [ ] **J01-04 [P0]** Tester Fulfillment pour commandes, annulations et retours
  - **Terminé quand :** Les commandes alimentent `units_sold` et `sales_amount`. Annulations et retours restent à rapprocher
- [ ] **J01-05 [P1]** Tester rapports Marketing CPS : ventes attribuees, ad_fees, statut, impressions si disponibles
  - **Terminé quand :** Un premier montant eBay observé. Aucun appel de rapport n’a encore abouti
- [x] **J01-06 [P0]** Definir plan B si trafic journalier par annonce indisponible
  - **Terminé quand :** Plan B non requis. Le relevé journalier par annonce fonctionne. Une absence reste `missing`
- [ ] **J01-07 [P1]** Verifier possibilites et restrictions de recherche concurrentielle et de ventes observees
  - **Terminé quand :** Reporté avec CP13. Pas de matrice avant la V1

## Critères de sortie du jalon
- [ ] Tous les éléments P0 ont une preuve de réalisation.
- [x] Les limites et problèmes non résolus sont documentés.
- [ ] Les livrables sont versionnés et reproductibles.
- [x] Décision explicite : poursuivre, corriger ou reporter.

## Notes / décisions
- Date de validation : 10 octobre 2026 pour le trafic et les ventes
- Décision : poursuivre la collecte. Reporter la recherche concurrentielle. La publicité réelle reste ouverte.
- Risques ouverts : annulations et retours non rapprochés ; aucun `ad_fees` observé.

## J02 — SQLite et collecte industrialisee

**Horizon :** Semaines 2-6  
**Priorité du jalon :** P0  
**Objectif :** Étendre la base existante avec les séries P0 manquantes et un collecteur idempotent

## TODO détaillée

- [ ] **J02-01 [P0]** Activer WAL, foreign_keys, busy_timeout et migrations versionnees
  - **Terminé quand :** Base testable et migrations reversibles ou restaurees
- [x] **J02-02 [P0]** Ranger le trafic dans `ebayListingMetricDays`, sans table parallèle
  - **Terminé quand :** Impressions et vues par annonce et par jour. Aucune ventilation inventée à partir d’un total
- [x] **J02-03 [P0]** Historiser prix, titre, catégorie et offres fournisseur sur les tables existantes
  - **Terminé quand :** `ebayListingFieldChanges` et `supplierOfferChanges`. Les ventes du jour sont des métriques, pas encore des lignes de commande
- [ ] **J02-04 [P0]** Distinguer le taux publicitaire du shop et la dépense réellement facturée
  - **Terminé quand :** Taux à 2 % historisé. `ad_spend` seulement sur un montant eBay. Marge réelle encore absente
- [x] **J02-05 [P0]** Implementer imports idempotents avec cle de deduplication
  - **Terminé quand :** Deux exécutions d’une même journée ne dupliquent pas les métriques
- [x] **J02-06 [P0]** Representer MISSING, ZERO, NOT_APPLICABLE, STALE distinctement
  - **Terminé quand :** Qualité `observed`, `missing` ou `not_applicable`. Un zéro eBay est `observed`. Un trou n’est pas un zéro
- [ ] **J02-07 [P0]** Gerer jetons, retry/backoff, limites API, logs, reprise et alertes
  - **Terminé quand :** Le quota est consulté et un HTTP 429 est reporté. La réserve couvre le coût quotidien de toutes les boutiques actives. Une journée historique récupérée après réinitialisation manque encore
- [ ] **J02-08 [P0]** Planifier collecte quotidienne avec fuseau marketplace et UTC technique
  - **Terminé quand :** Cron root à 6 h 20 pour la veille UTC. La réussite du 11 octobre est attendue après 9 h 00, pas à 6 h 20
- [ ] **J02-09 [P0]** Tester sauvegarde et restauration SQLite
  - **Terminé quand :** Restauration integre et verifiee
- [ ] **J02-10 [P1]** Mettre en place controle de couverture par metrique
  - **Terminé quand :** Les 29 journées du 10 septembre au 8 octobre sont reprises, y compris le 10 septembre partiel. Une journée n’est complète que pour les annonces qui existaient ce jour-là

## Critères de sortie du jalon
- [ ] Tous les éléments P0 ont une preuve de réalisation.
- [x] Les limites et problèmes non résolus sont documentés.
- [ ] Les livrables sont versionnés et reproductibles.
- [x] Décision explicite : poursuivre, corriger ou reporter.

## Notes / décisions
- Date : 10 octobre 2026, jalon non clos
- Décision : ne pas lancer les 29 journées tant que le quota est à 0. Après 9 h 00 le 11 octobre, une journée par passage.
- Risques ouverts : le relevé de 6 h 20 partage la fenêtre déjà épuisée ; la couverture trafic reste incomplète.

## J03 — V1 diagnostic explicable

**Horizon :** Semaines 5-10  
**Priorité du jalon :** P0  
**Objectif :** Diagnostiquer sans suppression automatique ni score arbitraire

## TODO détaillée

- [ ] **J03-01 [P0]** Calculer impressions par jour exploitable et vues sur periodes comparables
  - **Terminé quand :** CP11a. Jours observés, impressions, vues et qualité explicites, sans attendre les frais publicitaires
- [ ] **J03-02 [P0]** Calculer ventes, marge contributive reelle et projetee
  - **Terminé quand :** CP11b. La marge prévisionnelle est nommée comme telle. La marge nette attend un montant publicitaire eBay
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
  - **Terminé quand :** CP11a. Annonce, marketplace, jours observés, impressions, vues, ventes, disponibilité et diagnostic provisoire. Aucun retrait
- [ ] **J03-09 [P0]** Tester cas limites zero vs missing, listing jeune, fournisseur indisponible
  - **Terminé quand :** Tests unitaires des decisions

## Critères de sortie du jalon
- [ ] Tous les éléments P0 ont une preuve de réalisation.
- [ ] Les limites et problèmes non résolus sont documentés.
- [ ] Les livrables sont versionnés et reproductibles.
- [ ] Décision explicite : poursuivre, corriger ou reporter.

## Notes / décisions
- Pas commencé pour le rapport. Les séries d’observation existent déjà et suffisent pour CP11a. La marge nette et les retraits non.
- Date de validation :
- Responsable :
- Risques ouverts : une marge prévisionnelle ne doit pas être présentée comme une marge nette.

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
  - **Terminé quand :** Le diagnostic de fonctionnement reste distinct de la décision de retrait
- [ ] **J04-04 [P0]** Definir gates de retrait : donnees, disponibilite, prix, ventes, modifications recentes
  - **Terminé quand :** `REVIEW_CANDIDATE` avant `REMOVE_CANDIDATE`. Validation humaine obligatoire. Aucun retrait sur les seules faibles impressions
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
