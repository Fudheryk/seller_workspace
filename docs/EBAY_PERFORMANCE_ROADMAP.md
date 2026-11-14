# Roadmap performance eBay — collecte, diagnostic, retrait et découverte

Ce programme est distinct de la roadmap produit active
`EBAY_PRODUCT_ROADMAP.md` (Grab, Publish, Monitor, Protect).
Il décrit la suite : mesurer les annonces publiées, juger un retrait,
qualifier un candidat, puis chercher des opportunités.

L’avancement des checkpoints est dans la section du 10 octobre 2026.
Le filtre des tâches est `EBAY_PERFORMANCE_TODO.csv`, aligné sur les cases de ce document.
Les durées sont indicatives.

La période de test de l’assistant de recommandation V1, son feedback versionné
et le portefeuille des pistes V2 sont suivis dans
[`PERFORMANCE_ADVISOR_ROADMAP.md`](PERFORMANCE_ADVISOR_ROADMAP.md).

## Règles non négociables

- Démarrer une collecte minimale dès la semaine 1.
- Ne jamais remplacer des données manquantes par zéro.
- Ne jamais inventer des statistiques journalières à partir de totaux agrégés.
- Séparer marge réelle et marge prévisionnelle ; taux publicitaire CPS global historisé.
- Ne pas retirer une annonce sur le seul critère des faibles impressions.
- Vérifier le coût économique du maintien et les risques fournisseur ou conformité.
- Garder une validation humaine pour les retraits au début.
- Ne pas présenter une estimation de demande comme des ventes observées.
- Un écran n’est pas terminé parce qu’il affiche un tableau. Le parcours, les états vides, les erreurs et la traçabilité font partie du jalon.
- L’interface vit dans l’application Flask existante. Pas de projet frontend séparé, pas de logique métier dans les templates, pas de clôture automatique.
- Toute fonctionnalité écrit ses événements dans l’audit déjà en place, `ebayActivityEvents` et la page Activité. Erreur technique, anomalie de données, blocage métier et événement attendu restent distincts. Aucun secret OAuth ou fournisseur n’est journalisé. Pas de second journal.

## Vision
**V3 découvre → V2 qualifie → eBay publie → V1 observe, puis juge le maintien → résultats pour améliorer V2/V3.**

## Contexte retenu
- Partir de la base Seller Workspace déjà en production. Ne pas recréer le catalogue.
- 500 à 2 000 annonces eBay, produits neufs, catégories variées, dropshipping sans stock.
- Publicité eBay au coût par vente (CPS). Le taux est celui du shop, aujourd’hui 2 %, identique sur les annonces.
- Le trafic par annonce et par jour est accessible. La série n’est pas encore complète : le quota quotidien bloque le rattrapage.
- V1 : observation jusqu’à 180 jours glissants, alignée sur la fenêtre du score. Le relevé quotidien est en place, sa réussite du matin reste à confirmer après la réinitialisation du quota.

## Avancement au 8 novembre 2026

La collecte réelle couvre désormais le trafic, les commandes, les remboursements
Fulfillment, les frais eBay présents sur les commandes et les dépenses
publicitaires Marketing. Les remboursements et les frais de vente observés
sont désormais projetés par annonce et par date de vente dans Performance,
sans estimation. La marge nette CP09 reste distincte et n'est pas validée.

**Tenus**

- CP01 — SQLite de production, historique des annonces et coûts fournisseur. Remise en service de Flask et du cron documentée dans l’infra.
- CP02 — Huit scopes OAuth, dont Analytics et Fulfillment. Lectures de trafic et de commandes effectives.
- CP03 — Impressions, vues et ventes par annonce et par jour. Les appels suivent les annonces du shop. Seul le shop 1 a un compte eBay actif : Allemagne, France et États-Unis, soit 6 appels. Le shop 11 n’a ni compte eBay ni annonce, donc 0 appel. Une absence Analytics reste absente.
- CP04 — Prix, titre et catégorie historisés. Coûts et livraison fournisseur suivis. La disponibilité reste dans `trackings`.
- CP05 — Taux du shop à 2 %. Les 15 annonces à 13,2 % et les 53 sans taux ont été réalignées. L’extension ne choisit plus le taux.
- [x] CP08 — Dépenses publicitaires eBay observées : 14 cellules `ad_spend`
  du 11 octobre au 5 novembre 2026, 20,13 EUR sur EBAY_DE et 5,36 EUR sur
  EBAY_FR, soit 25,49 EUR. Un jour sans rapport reste `Non collecté`, jamais
  zéro par défaut.

**En cours**

- CP10 — Quota `sell.analytics.traffic_report` lu par `getRateLimits` avec le jeton d’application. Le 10 octobre au soir : limite 100, utilisés 100, restants 0, fenêtre de 24 h, réinitialisation le 11 octobre 2026 à 9 h 00, heure de Paris. Ce quota est celui de l’application, partagé par toutes les boutiques qui utilisent ces identifiants. Il n’y a pas un quota de 100 par boutique. La réserve est le plus élevé entre 20 appels et le coût quotidien de toutes les boutiques actives. Aujourd’hui ce coût est 6, donc la réserve reste 20. Le relevé de 6 h 20 consomme cette réserve. Le rattrapage utilise le même calcul et ne part que s’il reste la journée plus cette réserve. Un HTTP 429 suspend la journée sans consommer les quatre essais techniques. Validation reportée au test réel après 9 h 00.
- [x] CP06 — Cron root à 6 h 20 et dispatcher toutes les cinq minutes. Preuve opérationnelle validée : le passage du 12 octobre n'a traité que la France ; les six passages complets consécutifs France + Allemagne vont du 13 au 18 octobre. Le scénario isolé « 429 puis reprise automatique après 9 h » n'a pas été rejoué proprement et reste explicitement hors de cette preuve.
- CP07 — La file SQLite contient 29 journées, du 10 septembre au 8 octobre inclus, sans trou. Le 10 septembre est partiel, 841 lignes d’impressions, et reste dans la file. Du 11 septembre au 8 octobre, 28 journées n’ont aucune ligne d’impressions. Le 9 octobre est complet, 910 lignes, et n’est pas dans la file. Une journée traitée n’est complète que si les annonces qui existaient ce jour-là sont couvertes.

**Ensuite, sans attendre les frais publicitaires**

- CP11a — Diagnostic d’observation : impressions, vues, ventes, prix, coût fournisseur, disponibilité et qualité des données. La marge affichée ici est prévisionnelle et le dit. Pas de retrait.

**Après des montants eBay observés**

- CP09 — Marge nette par vente, seulement avec des composantes comparables.
  Treize lignes de commande portent 152,20 de `marketplaceFee` observés
  (55,91 EUR, 37,18 GBP et 59,11 USD). Ils sont projetés par annonce/jour vers
  `selling_fee`. La marge nette reste indisponible lorsque coût fournisseur,
  frais, publicité et remboursement ne sont pas tous comparables dans la même
  devise.
- CP11b — Diagnostic économique complet, distinct de CP11a.

**Avant toute proposition de retrait**

- CP12 — Une annonce qui fonctionne mal n’est pas encore une annonce à retirer. Le statut intermédiaire est `REVIEW_CANDIDATE`. `REMOVE_CANDIDATE` vient ensuite, après le coût de maintien, le risque fournisseur ou de conformité, et une validation humaine.

**Reporté**

- CP13 — Prix concurrents et photos.

L’ordre est : confirmer CP10 après 9 h 00 le 11 octobre, puis la supervision et le tableau d’observation dans Flask, puis les frais et la marge nette, puis seulement les retraits. L’interface de J00 à J07 est spécifiée maintenant et développée avec chaque jalon. Ni V2 ni V3 avant une V1 d’observation exploitable. Les horizons de 5 à 10 semaines sont une estimation de développement, pas un critère de validation.

## Principes de décision
1. Priorité aux données observables et à leur qualité ; MISSING ≠ 0.
2. Le diagnostic dit si une annonce est vue et si elle vend. Le retrait est une décision séparée, jamais fondée sur les seules faibles impressions.
3. Règles explicables avant tout score. CP11a observe sans frais publicitaires réels. CP11b attend les montants eBay pour la marge nette.
4. Une vente rentable récente peut protéger une annonce à faible fréquence.
5. Conformité dropshipping eBay et fiabilité fournisseur comme conditions bloquantes.
6. V3 distingue fréquence, marge unitaire et profit attendu avec incertitude.

## Planning indicatif et dépendances
| Jalon | Horizon | Dépendance | Livrable | Interface, dans le même jalon | État au 10 oct. 2026 |
|---|---|---|---|---|---|
| J00 — Cadrage et demarrage collecte | Semaine 1 | Aucune | Lancer un premier relevé sans attendre la finalisation de l architecture | Navigation, shop, statuts visuels | Données tenues. Interface non livrée |
| J01 — Audit API et faisabilite | Semaines 1-2 | J00 démarré | Valider les dimensions reellement accessibles avant tout modele de trafic | Journal Activité, page Audit. Pas d’écran Intégrations | Clos. Au 8 nov., trafic, commandes, remboursement Fulfillment, frais de vente sur commande et dépenses publicitaires sont prouvés. Frais et remboursements sont projetés ; la marge nette CP09 reste ouverte. Recherche concurrentielle reportée |
| J02 — SQLite et collecte industrialisee | Semaines 2-6 | J01 partiellement validé | Produire une base historique fiable et un collecteur idempotent | Tableau Performance et journal Activité | 12 oct. Non clos. Quotidien FR et DE sur la journée civile. Couverture partielle. US et GB hors quotidien |
| J03 — V1 diagnostic explicable | Semaines 5-10 | Séries déjà collectées pour CP11a. CP11b attend les frais observés | D’abord l’observation, ensuite le diagnostic économique | Liste du jour et fiche du mois, en lecture. Diagnostics non livrés | 12 oct. Non clos. Observation parcourable. Diagnostics et marge nette non commencés |
| J04 — Evaluation economique du retrait | Apres 30-90 jours de collecte | J03 + coût de maintien | `REVIEW_CANDIDATE`, puis `REMOVE_CANDIDATE` après validation humaine | File de décisions et dossier de retrait | 12 oct. Non clos. Pas commencé |
| J05 — V2 onboarding | Apres stabilisation du collecteur et du diagnostic | J02 + sources concurrence | Qualifier un candidat avant publication | Qualification et décision de publication | Après la V1 |
| J06 — V3 recherche opportunites | Apres validation des sources et V2 | J05 + audit sources demande | Decouvrir candidats REGULAR, HIGH_MARGIN et BALANCED | Recherche et transfert vers V2 | Après la V1 |
| J07 — Integration et pilotage | Apres V1/V2/V3 fonctionnels | J04/J05/J06 | Boucle complete et suivi des resultats | Parcours découverte jusqu’au profit | Après la V1 |

Il n’y a pas de jalon UI séparé. Un jalon n’est clos que si son contrat UI est parcourable.

## Avancement au 12 octobre 2026 — J01 à J04

J02 à J04 restent ouverts. J01 est clos le 12 octobre 2026. L’audit cité par les contrats est le journal Activité, page `/shops/<id>/activity`. Ce n’est pas un nouvel écran.

- J01. Clos. Le trafic par annonce et par jour, les commandes, une opération de
  remboursement Fulfillment, les frais eBay présents sur dix commandes et les
  dépenses publicitaires Marketing sont prouvés. La page Activité distingue
  désormais cette collecte prouvée et sa projection dans les colonnes
  Performance. CP08 est clos ; CP09 reste ouvert uniquement pour la marge nette. La recherche
  concurrentielle est reportée à CP13.
- J02. Le quotidien France et Allemagne lit la journée civile déjà terminée. Une absence reste `missing`. Un zéro eBay reste observé. Les États-Unis et le Royaume-Uni restent hors de ce quotidien. Le rattrapage historique reste fermé. La couverture est connue et partielle.
- J03. La liste du jour et la fiche mensuelle sont parcourables, avec export CSV. Le dénominateur du jour est l’ensemble éligible à la date affichée. Les diagnostics CP11a et la marge nette ne sont pas commencés.
- J04. Pas commencé. Aucun `REVIEW_CANDIDATE` ni `REMOVE_CANDIDATE`.

Prochaines tâches, dans l’ordre :

1. J02-08. Confirmer une collecte automatique de 6 h 20 pour la veille civile France et Allemagne. Ne pas ouvrir les États-Unis, le Royaume-Uni ni le rattrapage historique.
2. J03-01. Ouvrir CP11a : jours observés, impressions, vues, ventes et qualité, sans frais publicitaires et sans proposition de retrait.
3. CP09. Définir puis valider la marge nette uniquement sur les ventes dont
   toutes les composantes observées sont comparables dans la même devise.

## Découpage pragmatique
**Livraison 1 (prioritaire) :** J00 à J03, puis collecte en continu. CP11a peut démarrer avec les séries déjà en base. Les 5 à 10 semaines sont une estimation de développement, pas un critère de clôture. Un jalon se ferme sur un résultat mesurable : collecte quotidienne réussie, couverture connue, marge dont le statut est explicite, diagnostic lisible, aucun retrait automatique.

**Période d’observation :** J04 après accumulation d’un historique suffisant (30 jours pour diagnostic préliminaire, jusqu’à 90 jours pour décisions mieux fondées).

**Livraison 2 :** J05, à engager lorsque les données et le diagnostic sont stabilisés.

**Livraison 3 :** J06 puis J07 ; durée à estimer après preuve de faisabilité des sources de demande.

UI01 et UI02 ne sont pas des jalons. Ils regroupent des livraisons qui restent dans J00 à J07.

| Regroupement | Moment | Tâches | Ce qui est livré |
|---|---|---|---|
| UI01 — Supervision et performance | Après validation de CP10 et CP06 | J00-06, J01-08, J02-11, J03-08 | Navigation réutilisée, capacités API, supervision, tableau en lecture seule |
| UI02 — Diagnostic et décisions | Pendant J03 et J04, puis avec V2 et V3 | J03-10, J04-08, J05-09, J06-09, J07-07 | Diagnostics expliqués, revue des retraits, qualification, recherche, pilotage |

J02-11 peut être développé avant les dépenses publicitaires réelles. J04-08 attend des calculs de maintien fiables. J00 et J01 ne sont pas rouverts : leur contrat UI est défini, les pages Flask existantes sont réutilisées, les compléments viennent avec UI01.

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
Clôture automatique, prix dynamiques, optimisation automatique du taux publicitaire, modèle ML complexe, publication massive non validée, frontend indépendant.

## Contrat UI de bout en bout

L’interface est une dimension de J00 à J07, pas une phase ajoutée après coup. Le périmètre est spécifié maintenant. Le développement suit la validation des jalons, dans Seller Workspace.

Chaque contrat de jalon répond aux mêmes questions : écrans, parcours, données et leur source, actions, états vides ou manquants, permissions et confirmations, tests de sortie.

Le registre des écrans évite d’en oublier un ou d’en construire deux.

| Écran | Jalon | Rôle |
|---|---|---|
| Navigation Performance | J00 | Entrer dans Collecte, Performance, Décisions, Qualification, Découverte et Résultats |
| Audit | J01 | Voir les capacités prouvées, les dernières lectures stockées et ce qui n’est pas prouvé |
| Supervision | J02 | Quota, collectes, 429, reprises, couverture, fraîcheur |
| Liste des annonces | J03 | Filtrer et repérer les données insuffisantes |
| Fiche annonce | J03 | Courbes, changements, ruptures, diagnostic et ses preuves |
| File de décisions | J04 | Conserver, optimiser ou marquer un candidat au retrait |
| Dossier de retrait | J04 | Coûts, risques, protection, confirmation explicite |
| Candidats | J05 | Qualifier ou rejeter avant publication |
| Recherches | J06 | Lancer une recherche et envoyer un candidat à V2 |
| Résultats | J07 | Relier découverte, publication, performance et profit |

### Qualité commune

Aucun écran n’est clos sur le seul affichage d’un tableau.

| Dimension | Exigence |
|---|---|
| Navigation | Accès cohérent, retour, liens entre les objets |
| Filtres | Shop, marketplace, période et statut selon l’écran |
| Données | Origine, fraîcheur, granularité et couverture visibles |
| États | Chargement, vide, erreur, incomplet, indisponible |
| Actions | Droit, confirmation, pas de doublon |
| Traçabilité | Historique des décisions et des opérations |
| Performance | Pagination côté serveur |
| Tests | Parcours, erreurs, cas limites |
| Sécurité | Session, permissions, CSRF, aucun secret dans la page |
| Exploitation | Une opération ou un changement d’état se retrouve dans le journal. L’affichage d’une page n’écrit pas d’événement |
| Audit | Même registre, lien depuis l’écran métier, incident courant distinct de l’historique |

Une donnée manquante, un zéro observé, une valeur non applicable et une valeur périmée restent visuellement distincts. Une estimation n’est pas affichée comme une observation. Une reprise manuelle ne contourne pas le quota.

La supervision dit si le système fonctionne. L’audit des erreurs dit ce qui a échoué, pourquoi et avec quel impact. L’audit des décisions dit qui a décidé quoi, sur quelles données. Les trois utilisent la page Activité existante, `/shops/<id>/activity`.

### Ce que l’audit sait déjà faire

Relevé du 10 octobre 2026, avant d’étendre le mécanisme.

- La table est `ebayActivityEvents`. Les champs utiles sont `created`, `shopId`, `marketplaceId`, `category`, `action`, `source`, `title`, `subjectType`, `subjectId`, `outcome`, `detailsJson`, `sourceKey`, `actor`.
- La page filtre par boutique, catégorie, nature, vue importante ou complète, et recherche. Elle ouvre le détail d’un événement.
- La collecte performance écrit déjà un événement : sujet `shop_day`, jour en `subjectId`, détails `httpStatus`, `retryAfter`, `quotaStatus`, `callCount`. `sourceKey` change à chaque tentative, donc l’historique reste.
- Il n’y a pas de colonne de gravité, de jalon, ni d’état ouvert ou résolu. La nature `http_error` ne vise que les erreurs fournisseur, pas un HTTP 429 Analytics. Un 429 de relevé est aujourd’hui une ligne `sync` avec `outcome` `error`, sans moyen de la marquer résolue après une reprise réussie.
- Le rattachement à une annonce passe par `subjectType` et `subjectId`. Le relevé quotidien pointe vers la journée, pas vers chaque annonce. Il n’y a pas d’identifiant d’exécution cron : `sourceKey` est le seul lien d’exécution.
- Complément J00-06A, le même jour : les écarts UI et d’activité, avec fichiers et jalon de correction, sont dans le jalon J00. L’affichage d’une page n’écrit pas d’événement. Les HTTP 429, les reprises et leur résolution restent du ressort de J02.

On n’ajoute pas de table. Les champs manquants, surtout l’état courant d’un incident, se greffent sur ce schéma. Un zéro renvoyé par eBay, une annonce absente du rapport, une annonce créée après le jour, un quota insuffisant avant l’appel, un diagnostic impossible et un refus de clôture ne sont pas des erreurs système. Un HTTP 429 est un incident de quota. Une erreur SQLite pendant l’import est une erreur technique.

### Audit et diagnostic des erreurs

Chaque contrat de jalon ajoute les événements produits, leur gravité, l’identifiant de corrélation, leur visibilité dans l’audit existant, le lien depuis l’écran métier, le traitement de l’incident et un test de traçabilité.

### Ordre de développement

1. J00 et J01 ne sont pas rouverts. Leur contrat est écrit. Les compléments s’appuient sur les pages Flask existantes, avec UI01.
2. Dès la validation de CP10 et CP06, et sans attendre les frais publicitaires : navigation commune, supervision J02, liste des annonces J03 en lecture seule.
3. Après les règles de diagnostic : fiche annonce et justifications.
4. Après un calcul de maintien fiable : file de décisions J04.
5. Avec V2 : qualification J05.
6. Avec V3 : recherche J06, sans publication directe.
7. À l’intégration : résultats J07.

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
- [ ] **J00-06 [P1]** Auditer l’interface et le dispositif d’activité existants, puis poser les conventions UI communes
  - Le tableau Performance déjà visible est une base conservée, sans refonte. Il relève du critère J03-08. Il ne clôt pas J00-06.
  - **Sous-étape A — Audit préalable :** inventorier et vérifier navigation Flask, routes, templates, filtres, statuts, liens d’annonces, permissions et mécanisme `ebayActivityEvents` / page Activité. Documenter les composants réutilisables, les écarts et leurs jalons de correction.
  - **Sous-étape B — Fondations communes :** corriger les écarts relevant de J00 et permettre aux écrans suivants de réutiliser la navigation, les filtres, les conventions de qualité des données, les liens d’annonces et l’accès à l’audit existant.
  - **Terminé quand :**
    1. L’audit de l’existant est documenté avec références au code.
    2. Aucun composant ou système d’audit existant n’est inutilement dupliqué.
    3. Les conventions communes sont définies et effectivement réutilisables.
    4. Les boutiques non connectées, les données manquantes et les erreurs techniques restent distinguables.
    5. Les liens d’annonces et d’activité respectent les identifiants et permissions existants.
    6. Les tests des parcours communs passent.
    7. Les écarts reportés sont explicitement rattachés à J01–J07.

## Rapport d’écarts J00-06A

Relevé du 10 octobre 2026, lecture du code seulement. J00-06 reste ouverte : le rapport ne clôt pas la tâche. J00-06B attend une validation explicite.

Classes : réutilisable sans modification ; à corriger dans J00-06B ; à traiter dans J01 ou J02 ; à reporter à un jalon ultérieur.

| Élément | Existant vérifié | Écart constaté | Correction proposée | Priorité | Jalon |
|---|---|---|---|---|---|
| Navigation | `web_auth_api.py` : `/shops/<id>/{overview,listings,review,aspects,performance,activity,settings}`. La barre est recopiée dans `web_listings.html`, `web_review.html`, `web_shop_overview.html`, `web_aspects.html`, `web_performance.html`, `web_activity.html`, `web_settings.html`. Ordre : Overview, Listings, Review, Aspects, Performance, Audit, Settings. Le dashboard `web_dashboard.html` choisit la boutique, puis ouvre Overview. | Pas de fragment commun. L’entrée Performance est déjà posée. `/shops/<id>/onboarding` existe et n’est pas dans cette barre. | Garder la barre recopiée. Ne pas extraire un framework. Laisser l’onboarding hors barre. | Réutilisable sans modification | J00-06 |
| Boutique | Session `user.shop_ids`. Une page hors session redirige vers `/login`. Une boutique absente de la session rend `web_forbidden.html` en 403. Les API passent par `_authorized_shop`. | Il n’existe pas de sélecteur de boutique dans la page. La roadmap le supposait. | Les écrans suivants restent sur `/shops/<id>/…`. | Réutilisable sans modification | J00-06 |
| Marketplace | Listings : filtre et pastilles dans `web_listings.js`. Aspects : cartes et filtre client dans `web_aspects.js`. Performance : cartes `aspect-marketplace-card` et filtre serveur dans `list_shop_day_performance`. | Trois réalisations, pas un composant unique. | Performance reste alignée sur Aspects. Les pastilles de Listings ne sont pas la convention Performance. | Réutilisable sans modification | J00-06 |
| Période et fuseau | Aspects : 30 jours glissants, `shop_aspects`, `periodDays`. Activité : pas de filtre de période, rétention 365 jours dans `initialize_activity_schema`. Performance : un jour `ebayListingMetricDays.day`, produit en UTC (`timezone.utc`). L’heure d’un événement d’audit s’affiche avec le fuseau du navigateur (`web_activity.js`). | Le jour Performance est une date UTC sans libellé. Il n’y a pas de sélecteur de période commun. | Libeller le jour comme le jour UTC déjà stocké. Ne pas recalculer les journées. | À corriger dans J00-06B | J00-06B |
| Qualité des métriques | `QUALITIES` = `observed`, `missing`, `not_applicable`. `shown_metric` : un zéro observé reste `0`, une qualité vide ou absente devient « Manquant », `not_applicable` devient « Non applicable ». Classes `performance-quality` dans `web_auth.css`. | Aucune qualité « périmé » en base ni à l’écran. | Ne pas inventer cet état. Le réserver à l’écran qui aura une règle de fraîcheur. | À traiter dans J01 ou J02 | J02 |
| Liens d’annonce | `ebayUrl` dans `web_listings.js` : `EBAY_AU`, `EBAY_FR`, `EBAY_DE`, `EBAY_GB`, `EBAY_US`, repli `ebay.com`, pas de lien si `ebayId` est vide. Performance : `web_performance.js`, mêmes URL publiques, sans `EBAY_AU`. Identifiant : `ebayDiscoveredListings.ebayId`. | La carte des domaines diverge. Le tableau Performance ne montre ni `linkStatus` ni `productId`. | Aligner le lien Performance sur `ebayUrl`. Le rattachement produit reste celui de Listings. | À corriger dans J00-06B | J00-06B |
| Identité annonce-produit | `reconcile_discovered_listing_links` : `linked`, `untracked`, ou `conflict` si plusieurs `productId` dans `listings`. `web_listings.js` `statusFor` affiche Issue, Unmonitored ou Ignored. Un `ebayId` non numérique est refusé par `list_existing_product_candidates` sans événement. L’association confirmée écrit `category=association`, `subjectType=ebay_listing`. | Le menu Catégorie de `web_activity.html` omet `association` et `settings`, pourtant présentes dans `ACTIVITY_CATEGORIES`. | Ajouter ces deux catégories déjà persistées au menu existant. Pas de nouvel écran. | À corriger dans J00-06B | J00-06B |
| Boutique sans compte eBay | Overview et Settings : « Not connected », état `warning`, via `connection.connected`. Un rafraîchissement d’annonces sans compte répond 409 `this shop has no connected eBay account` (`shop_overview_api.py`). Aucune écriture dans `ebayActivityEvents` à l’ouverture d’une page. | Le contrat précédent demandait un événement à l’affichage. Cela contredit la règle : une boutique volontairement non connectée n’est pas une erreur technique. | Conserver l’état warning. N’écrire un événement que sur un contrôle explicite, une opération ou un changement d’état. | À corriger dans J00-06B | J00-06B |
| Vides, chargement, erreurs, droits | Chargement et vide sur Aspects, Performance et Activité. SQLite verrouillée : 503. Performance et Activité : 401 puis retour `/login`. | Pas de jeton CSRF dédié. Le modèle réel est le cookie de session et l’appel same-origin. | Ne pas ajouter un mécanisme CSRF dans J00. | Réutilisable sans modification | J00-06 |
| Pagination et mémoire des filtres | Activité : pages de 25, précédent / suivant, filtres en mémoire. Listings : cookie `listingsFilters_<shopId>` et query string. Aspects : filtre local, sans mémoire. Performance : pages de 50, « Afficher la suite », sans URL ni cookie. | Aucun état de filtre partageable vers Activité. | Ne pas généraliser le cookie de Listings. Un lien profond vers un incident reste à faire avec la supervision. | À traiter dans J01 ou J02 | J02 |
| Styles réutilisables | `web_auth.css` : `workspace-shell`, `aspect-metrics`, `aspect-marketplace-card`, `aspect-explorer-tools`, `table-scroll`, `pagination`, `empty-state`. Performance les emploie déjà. | Pas de bibliothèque de composants. | Les écrans suivants recopient ces classes. Pas de nouveau frontend. | Réutilisable sans modification | J00-06 |
| Journal d’activité | Table `ebayActivityEvents` dans `activity.py`. Écriture unique : `record_activity_event`, `INSERT OR IGNORE` sur `sourceKey`. Page `/shops/<id>/activity`, API `POST /api/shops/activity` et `/detail`. | Pas de seconde table à créer. `sourceKey` nul n’est pas dédupliqué par SQLite. | Conserver la table, la page et `sourceKey`. | Réutilisable sans modification | J00-06 |
| Événements de collecte | `_record_performance_activity` : sujet `shop_day`, `source=listing_performance`, catégorie `sync` ou `error`, `sourceKey` horodaté donc une ligne par tentative. Détails : `httpStatus`, `retryAfter`, `quotaStatus`, `callCount`, huit messages d’erreur au plus. | Pas de couche de masquage des secrets. Les jetons ne sont pas dans ces champs ; un message d’exception pourrait en contenir un. La nature `http_error` ignore le 429 Analytics. Aucun état ouvert ou résolu. | Vérifier que les messages enregistrés ne portent pas de jeton. Le 429, la reprise et la sortie de l’incident courant restent à J02. | À traiter dans J01 ou J02 | J02 |

## Critères de sortie du jalon
- [x] Tous les éléments P0 ont une preuve de réalisation.
- [x] Les limites et problèmes non résolus sont documentés.
- [ ] Les livrables sont versionnés et reproductibles.
- [x] Décision explicite : poursuivre, corriger ou reporter.
- [ ] Le contrat UI du jalon est parcourable.
- [ ] Les erreurs et événements critiques du jalon sont visibles et investigables dans l’interface d’audit existante.

### Contrat UI du jalon

- **Écrans concernés :** barre existante, avec Performance entre Aspects et Audit. Pages réelles : Overview, Listings, Review, Aspects, Performance, Audit (`/shops/<id>/activity`), Settings. Le dashboard choisit la boutique.
- **Parcours utilisateur :** ouvrir une boutique autorisée, lire Performance pour un jour et une marketplace, ouvrir l’annonce publique par son `ebayId`, puis ouvrir le journal d’audit existant. Collecte, Décisions, Qualification, Découverte et Résultats ne sont pas des entrées de navigation.
- **Données affichées :** shop, marketplace, `ebayId`, jour UTC stocké. Qualités réellement portées : observé, zéro observé, manquant, non applicable. « Périmé » n’est pas un état en base.
- **Source :** `ebayDiscoveredListings`, `ebayListingMetricDays`, `listings` et `products` pour le rattachement. Compte eBay : `connection.connected` dans Overview et Settings. Pas de nouveau frontend.
- **Composants réutilisés :** routes et session de `web_auth_api.py`, `_authorized_shop`, classes `aspect-metrics`, `aspect-marketplace-card`, `aspect-explorer-tools` et `table-scroll`, lien public calé sur `ebayUrl`, journal `ebayActivityEvents` via `record_activity_event` et la page Activité.
- **Actions :** choisir le jour et la marketplace, paginer, ouvrir l’annonce et le journal. Aucune action métier. L’affichage n’écrit pas d’événement.
- **États à gérer :** chargement, vide, erreur de lecture, 401, 403, 503. Boutique non connectée : avertissement « Not connected », distinct d’une erreur technique et d’une métrique manquante. `linkStatus` `untracked` ou `conflict` reste celui de Listings.
- **Permissions et confirmations :** cookie de session, boutique dans `user.shop_ids`. Aucune confirmation. Pas de nouveau contrôle CSRF : le modèle actuel est le cookie et l’appel same-origin.
- **Tests UI :** ordre de navigation ; même `ebayId` et même domaine public depuis Listings et Performance, y compris `EBAY_AU` ; zéro observé distinct de « Manquant » ; filtres jour et marketplace ; 403 si la boutique n’est pas dans la session.
- **Tests de classification :** une boutique sans compte reste un avertissement, pas un événement d’ouverture de page et pas un HTTP 429. Un `ebayId` non numérique est refusé sans événement. Un rattachement produit n’est journalisé que lors de l’association confirmée, catégorie `association`.
- **Critères de sortie :** les jalons suivants réutilisent cette barre, ces qualités, ce lien d’annonce et la page Activité.
- **Événements audités :** aucun événement nouveau dans J00. Les anomalies de configuration déjà visibles restent : compte absent, `linkStatus` `untracked` ou `conflict`. Les HTTP 429 et leur résolution restent à J02.
- **Parcours d’investigation :** Overview ou Settings montre « Not connected ». Listings montre le conflit ou l’absence de produit. L’association confirmée se retrouve dans Activité, sujet `ebay_listing`. Le relevé Analytics se retrouve déjà sous la catégorie `sync` ou `error`, sujet `shop_day`.
- **Tests d’audit :** ouvrir Performance ou Activité n’ajoute pas de ligne. Une association confirmée reste filtrable par la catégorie `association`, sans jeton. Un 429 Analytics n’est pas classé `http_error`.
- **Livrable :** le rapport d’écarts J00-06A, avec fichiers et jalon de chaque correction.
- **Dépendances :** J00-06B dépend de cet audit. Aucune donnée nouvelle. Les écrans métier viennent avec leur jalon. L’audit réutilise `ebayActivityEvents`.

## Contrôles J00-06 avant clôture

Revue du 10 octobre 2026. L’écran est conservé. Aucun de ces contrôles n’est confirmé. J00-06 reste ouverte tant qu’ils ne sont pas prouvés dans le code et par les tests.

- [ ] Sélecteur de boutique existant et réutilisable. Aujourd’hui le shop est choisi sur le dashboard, puis affiché dans le sous-titre. Il n’y a pas de sélecteur commun dans la page.
- [ ] Convention commune des filtres et des dates. La consultation quotidienne lit la date comme journée civile de la marketplace (`?day=&marketplace=`), pas comme l’horloge du serveur. « Toutes » additionne ces journées locales et reste partielle tant qu’une marketplace est en attente. Les ventes affichées restent une journée UTC. Listings, Aspects et le journal ont chacun leur propre filtre.
- [ ] États zéro, manquant et non applicable distincts. `shown_metric` rend `0`, « Manquant » et « Non applicable ». Le 9 octobre 2026, la base du shop 1 contient 860 `observed` et 50 `missing`, et aucune ligne `not_applicable`. Le tableau ne montre donc pas encore « N/A ».
- [ ] Liens d’annonces cohérents entre modules. Listings et Performance passent par `ebayItemUrl` dans `web_ebay_links.js`, y compris `EBAY_AU`. Le test de cette destination n’est pas encore exécuté.
- [ ] Audit de l’interface. Il s’agit de la revue des écrans, des filtres, des statuts et des liens. Le menu Audit ouvre le journal existant `/shops/<id>/activity` ; ce journal n’est pas l’objet de la revue J00. Les HTTP 429 restent à J02-11.
- [ ] Tests de permissions et de navigation réussis. Le test actuel vérifie l’ordre Aspects, Performance, Audit. Il ne couvre pas les six contrôles.

## Dénominateur du tableau, réservé à J03-08

Le 12 octobre 2026, `list_shop_day_performance` ne filtre plus sur `remoteState='active'`. Le dénominateur d’un jour est l’ensemble qui pouvait être en ligne ce jour-là. Une date de publication eBay, un événement `published_live` ou une offre datée peut exclure une annonce parue après le jour. La date `created` ne le peut pas : c’est l’insertion locale, pas la publication. Une fin enregistrée avant le jour retire l’annonce, sauf si elle est encore active. Une annonce retirée du catalogue reste dans les jours où sa publication, ou un relevé, la place. Un relevé observé ce jour-là la conserve. Ce dénominateur ne clôt pas J03-08 : CP11a, la disponibilité et les diagnostics restent ouverts. Le défilement interne combiné à « Afficher la suite » se valide avec J03-08, pas avec J00-06.

## Plan J00-06B

L’écran reste en place. Pas de refonte graphique. À faire seulement pour rendre les six contrôles vrais :

1. Libeller le jour comme le jour UTC stocké, sans recalculer les dates.
2. Aligner le lien d’annonce de `web_performance.js` sur `ebayUrl`.
3. L’audit de J00 est une revue de l’interface. Le journal Activité n’est pas modifié pour cette revue.
4. Garder « non connectée » comme avertissement, sans événement à l’ouverture.
5. Étendre les tests aux permissions, à la navigation, aux trois états et à l’absence d’écriture à l’affichage.
6. Laisser à J02-11 le 429 et l’incident courant. Laisser à J03-08 le dénominateur historique, le volume du tableau et les colonnes métier.

## Notes / décisions
- Date de validation : 10 octobre 2026 pour les données. Interface non livrée.
- Décision : poursuivre vers le rattrapage et le diagnostic. Photos et prix concurrents reportés.
- Collecteur, quota et taux publicitaire versionnés.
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
- [x] **J01-04 [P0]** Tester Fulfillment pour commandes, annulations et retours
  - **Terminé quand :** Les commandes alimentent `units_sold` et `sales_amount`. Annulations et retours restent à rapprocher
  - **Preuve du 12 octobre 2026.** Relecture Fulfillment des 9 journées qui ont des commandes : 15 lignes, toutes `PAID` et `NONE_REQUESTED`. Chaque ligne alimente `units_sold` et `sales_amount`. Aucune annulation, aucun remboursement dans la réponse. Un jour de vente déjà synchronisé sans commande affiche 0 annulation. Un jour non lu reste `Manquant`. Les retours restent `Remboursements non synchronisés` : Fulfillment n’est pas la source financière, et une absence n’est pas un zéro.
  - **Preuve complémentaire du 8 novembre 2026.** Une opération de
    remboursement de 52,94 EUR est enregistrée dans `ebayOrderRefunds`, avec
    `refundId=5209283712` et une date eBay du 6 novembre à 11:48:35 UTC. La
    capacité de collecte est donc prouvée dans Activité. Le 8 novembre, cette
    opération est projetée à la date de vente dans `refundAmount`. Comme eBay
    ne fournit pas de quantité, `unitsRefunded` reste `missing` ; aucune unité
    n'est inventée.
- [x] **J01-05 [P1]** Tester rapports Marketing CPS : ventes attribuees, ad_fees, statut, impressions si disponibles
  - **Terminé quand :** Un premier montant eBay observé. Le 12 octobre, des
    `ad_fees` du 11 octobre sont enregistrés. Cette preuve initiale seule ne
    couvrait pas CP08 ; la preuve multi-date du 8 novembre le clôt.
  - **Preuve complémentaire du 8 novembre 2026.** Quatorze cellules observées
    couvrent plusieurs dates jusqu'au 5 novembre, pour 25,49 EUR au total.
    CP08 est clos. Le taux configuré de 2 % reste une configuration, jamais une
    dépense observée.
- [x] **J01-06 [P0]** Definir plan B si trafic journalier par annonce indisponible
  - **Terminé quand :** Plan B non requis. Le relevé journalier par annonce fonctionne. Une absence reste `missing`
- [x] **J01-07 [P1]** Verifier possibilites et restrictions de recherche concurrentielle et de ventes observees
  - **Terminé quand :** Reporté avec CP13. Pas de matrice avant la V1. Le journal d’audit affiche cette capacité comme reportée, pas comme une donnée disponible.
- [x] **J01-08 [P1]** Afficher les capacités eBay réellement prouvées
  - **Terminé quand :** Une métrique absente est expliquée par l’écran, sans lecture du code
  - **Preuve du 12 octobre 2026.** La page Audit affiche les capacités lues en local : prouvée, non vérifiée ou reportée. Elle ne rappelle pas eBay. Une absence n’y est pas un zéro. Un scope absent n’y est pas une donnée disponible.

## Critères de sortie du jalon
- [x] Tous les éléments P0 ont une preuve de réalisation.
- [x] Les limites et problèmes non résolus sont documentés.
- [x] Les livrables sont versionnés et reproductibles.
- [x] Décision explicite : poursuivre, corriger ou reporter.
- [x] Le contrat UI du jalon est parcourable.
- [x] Les erreurs et événements critiques du jalon sont visibles et investigables dans l’interface d’audit existante.

### Contrat UI du jalon

- **Écrans concernés :** page Audit, `/shops/<id>/activity`. Il n’y a pas d’écran Intégrations.
- **Parcours utilisateur :** choisir une boutique et voir ce que l’API permet, ce qui a été lu, et ce qui reste non vérifié.
- **Données affichées :** scopes, dernière lecture réussie, ressource, granularité, quota connu, erreurs d’autorisation.
- **Source :** `ebayAccounts`, `ebayAnalyticsQuotaState`, dernières collectes. La page ne relance pas l’API.
- **Actions :** filtrer par shop. Aucune collecte.
- **États à gérer :** vide, capacité non prouvée affichée comme non vérifiée, shop sans compte eBay, erreur d’autorisation.
- **Permissions et confirmations :** lecture seule, session existante. Aucun secret affiché.
- **Tests UI :** un scope manquant et une ressource non testée ne ressemblent pas à une donnée disponible.
- **Critères de sortie :** l’utilisateur comprend pourquoi une métrique est absente.
- **Événements audités :** OAuth, scope insuffisant, HTTP 401, 403 et 429, réponse inexploitable, granularité non supportée. Une capacité non prouvée n’est pas une erreur.
- **Parcours d’investigation :** depuis la page Audit vers l’événement, puis retour vers la boutique et la ressource.
- **Tests d’audit :** un 401 et une capacité non vérifiée ne portent pas le même classement. Aucun secret dans le détail.
- **Dépendances :** trafic, commandes, remboursement Fulfillment, frais eBay
  sur commande et collecte publicitaire CP08 prouvés. La projection financière
  quotidienne est raccordée ; seule la marge nette CP09 reste ouverte.

## Notes / décisions
- Date de validation initiale : 12 octobre 2026. Mise à jour le 8 novembre :
  remboursements Fulfillment, frais eBay de commande et dépenses publicitaires
  multi-dates sont également prouvés dans le journal Activité.
- Décision : jalon clos. Poursuivre la collecte. La recherche concurrentielle
  reste reportée à CP13. CP08 est clos sur plusieurs montants Marketing
  observés.
- Risques ouverts : la projection n'autorise pas encore une marge nette lorsque
  les composantes ne sont pas comparables dans une même devise. CP09 reste
  ouvert sur ce calcul. La dernière lecture de quota stockée doit rester datée.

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
  - **Terminé quand :** Qualité `observed`, `missing` ou `not_applicable`. Un zéro eBay est `observed`. Un trou n’est pas un zéro, y compris dans les dénominateurs des composantes du score.
  - **Preuve du 18 octobre 2026 :** V divise les impressions observées uniquement par les jours observés et confirmés en stock ; sa couverture reste calculée séparément sur tous les jours confirmés en stock, avec le seuil de 50 %. Les tests prouvent qu’un jour `missing` ne change pas V, qu’une couverture de 51 % ne donne pas une confiance supérieure à 100 % à trafic observé identique, et qu’un zéro `observed` reste zéro dans V.
- [ ] **J02-07 [P0]** Gerer jetons, retry/backoff, limites API, logs, reprise et alertes
  - **Terminé quand :** Le quota est consulté et un HTTP 429 est reporté. La réserve couvre le coût quotidien de toutes les boutiques actives. Une journée historique récupérée après réinitialisation manque encore
- [x] **J02-08 [P0]** Planifier collecte quotidienne avec fuseau marketplace et UTC technique
  - **Terminé quand :** Cron root à 6 h 20 pour la veille UTC. La réussite du 11 octobre est attendue après 9 h 00, pas à 6 h 20. La journée civile de chaque marketplace n’est pas activée tant qu’un appel réel n’a pas confirmé le découpage
  - **Validation CP06 au 18 octobre 2026.** La France et l’Allemagne demandent la journée civile locale. Le 12 octobre n'a traité que la France ; six passages complets consécutifs France + Allemagne sont observés du 13 au 18 octobre. Les États-Unis et le Royaume-Uni restent hors du quotidien, le rattrapage historique reste fermé et le scénario isolé « 429 puis reprise automatique après 9 h » n'a pas été rejoué proprement.
  - **Constat fuseau — 11 octobre 2026, non terminé.** `getTrafficReport` envoie `date_range:[YYYYMMDD..YYYYMMDD]`, sans décalage. La date est choisie en UTC par le collecteur, puis stockée telle quelle dans `ebayListingMetricDays.day`. La réponse Analytics est en dimension `LISTING` : elle ne renvoie pas la date du rapport. Les commandes utilisent `creationdate` en `Z`, donc UTC explicite. Le rapport publicitaire utilise aussi `dateFrom`/`dateTo` en `Z`. Ces trois conventions ne sont pas encore alignées. Les fuseaux retenus, non branchés sur l’appel, sont `EBAY_FR` `Europe/Paris`, `EBAY_DE` `Europe/Berlin`, `EBAY_GB` `Europe/London`, `EBAY_US` `America/Los_Angeles`. Les bornes locales, y compris les journées de 23 et 25 heures, sont testées sans appel. Les anciennes journées ne sont pas réécrites. La documentation eBay du filtre `date_range` dit que le format court `YYYYMMDD` est le fuseau `America/Los_Angeles`, pas une journée UTC. Les autres fuseaux doivent être envoyés en ISO 8601 avec décalage ; eBay ignore l’heure et retient 00:00:00.000 à 23:59:59.000. Ce format est codé et testé. La journée demandée n’est pas la veille UTC. C’est la plus ancienne journée civile locale déjà terminée depuis le 9 octobre qui n’est pas encore validée. À 6 h 20 Europe/Paris le 11 octobre 2026, EBAY_US doit le 9 octobre : le 10 octobre est encore ouvert à Los Angeles. Le 12 octobre à 6 h 20, ce 9 octobre reste dû s’il n’a pas été validé ; le 10 octobre vient au passage suivant. Les 29 journées jusqu’au 8 octobre restent hors de ce chemin. Un `endDate` qui répète la fin demandée ne prouve pas que le rapport est consolidé : `lastUpdatedDate` doit aussi couvrir la fin de journée, sinon la journée n’est pas validée et sera redemandée. Un rapport dont `endDate` ou `lastUpdatedDate` ne couvre pas minuit local n’est pas stocké. Une journée déjà marquée validée dans `ebayListingTrafficDays` n’est pas redemandée. Le blocage global reste en place : quota lu à 0/100, réinitialisation `2026-10-11T07:00:00.000Z`, aucun appel de validation FR/DE envoyé, réserve de 20 conservée, rattrapage des 29 journées suspendu. Les ventes et la dépense pub restent en UTC.
- [ ] **J02-09 [P0]** Tester sauvegarde et restauration SQLite
  - **Terminé quand :** Restauration integre et verifiee
- [ ] **J02-10 [P1]** Mettre en place controle de couverture par metrique
  - **Terminé quand :** Les 29 journées du 10 septembre au 8 octobre sont reprises, y compris le 10 septembre partiel. Une journée n’est complète que pour les annonces qui existaient ce jour-là. La disponibilité est connue seulement si des intervalles `trackings.created` → `trackings.updated + 4 h 30` couvrent au moins 75 % de la journée ; une absence reste `AVAILABILITY_UNKNOWN`, jamais une rupture. `quantity=0` ne vaut indisponible que lorsqu’un relevé confirmé a créé cet état.
- [ ] **J02-11 [P1]** Superviser la collecte dans Seller Workspace
  - **Terminé quand :** Un incident de quota, de 429 ou de couverture se comprend dans la supervision et s’ouvre dans l’activité existante. Après une reprise réussie, l’historique reste et l’incident n’est plus courant. La reprise manuelle respecte le quota
- [x] **J02-02A [P0]** Auditer les métriques utilisées par le score
  - **Preuve :** le collecteur courant stocke seulement `LISTING_IMPRESSION_TOTAL`, `LISTING_VIEWS_TOTAL` et `TOTAL_IMPRESSION_TOTAL`. Aucune ventilation des vues n’est fabriquée.
- [x] **J02-10A [P1]** Auditer et borner la disponibilité reconstruite
  - **Preuve :** chaque relevé vaut jusqu’à `updated + 4 h 30`, sans dépasser le relevé suivant ; un jour exige 75 % de couverture confirmée. Sous 50 % de jours connus dans la fenêtre, le score porte `AVAILABILITY_UNKNOWN`.
- [x] **J02-12 [P1]** Valider l’extension prospective des métriques de trafic
  - **Preuve :** les deux ventilations d’impressions et les cinq ventilations de vues sont demandées dans le même `getTrafficReport`. Le stockage compact les conserve sans déduire les absences. `TRANSACTION` reste exclu : Fulfillment demeure la source des transactions. Le rattrapage explicitement demandé le 25 octobre 2026 est borné à une journée-marketplace par passage et respecte la réserve de quota.

### Proposition de collecte à valider — ventilation du trafic

Implémenté le 25 octobre 2026 : le même `getTrafficReport` demande désormais `LISTING_IMPRESSION_SEARCH_RESULTS_PAGE`, `LISTING_IMPRESSION_STORE` et les cinq métriques `LISTING_VIEWS_SOURCE_*`. Cela ajoute sept valeurs, sans appel quotidien supplémentaire. `TRANSACTION` n’est volontairement pas collecté : les lignes Fulfillment non annulées restent la source retenue. Le rattrapage historique, accepté ultérieurement, réutilise le verrou Analytics, traite au plus une journée-marketplace par passage et s’arrête avant la réserve de quota.

## Constat du journal — 10 octobre 2026, 22 h 20

Lecture seule de `ebayActivityEvents` où `source='listing_performance'`, de `ebayListingPerformanceRetries`, de `ebayListingMetricDays` et de `ebayAnalyticsQuotaState`. Shop 1. Le collecteur n’a pas été modifié et aucune journée n’a été relancée.

32 événements, tous titrés « Relevé quotidien à reprendre », catégorie `sync`, résultat `error`. Aucun OAuth, aucune requête invalide, aucun réseau, aucune erreur SQLite.

| Cause | Preuve | Impact sur les données | Correction, non appliquée | Test encore à faire | Tâche |
|---|---|---|---|---|---|
| Quota Analytics épuisé. HTTP 429, erreur eBay 2001, sur `getTrafficReport` | 3 événements `daily_collection`, 10, 11 et 12 septembre, tentative 2, le 10 octobre de 21 h 37 à 21 h 45. Sept messages par journée : 3 DE, 2 FR, 1 GB, 1 US. `httpStatus` structuré vide : le code est dans `errors` | Aucune impression ni vue écrite comme zéro. Le 10 septembre garde 841 lignes, dont 339 observées, et les 69 annonces US n’ont pas de ligne. Les 11 et 12 septembre n’ont aucune impression. Les ventes, lues hors quota Analytics, restent des zéros observés | Attendre la réinitialisation. Une seule journée quand le reste couvre 6 appels plus la réserve de 20. Ne pas relancer les 29 | Après le 11 octobre, 9 h 00 : quota suffisant, une journée, impressions stockées, ligne de reprise sortie de `pending`, événement 429 conservé | J02-07 |
| File d’attente, pas un échec d’appel | 29 événements `daily_collection_scheduled` à 20 h 56, erreur `traffic incomplete`, tentative 1. 26 journées n’ont jamais appelé eBay | Du 13 septembre au 8 octobre : ventes présentes, impressions absentes, pas des zéros | Le libellé `error` du simple planning se distingue du 429 dans la supervision | Le filtre du journal sépare « pas encore appelé » et « 429 » | J02-11 |
| Journée partielle encore ouverte | Reprise du 10 septembre : `pending`, `attemptIndex` 2, `lastError` contient le 429 | 841 lignes d’impressions, pas 910. US absent | Ne pas clore cette journée | La reprise ajoute les annonces encore sans ligne, sans écraser les 339 observées | J02-10 |
| Reprise programmée avant le quota | 29 lignes `pending`. Prochaine tentative du 11 octobre, 7 h 00 à 9 h 20. Réinitialisation lue à 9 h 00 : limite 100, utilisé 100, reste 0 | Un appel à 6 h 20 ou à 7 h 00 rencontre le même 429 | Le dispatcher consulte le quota et n’appelle pas. Le cron de 6 h 20 ne fabrique pas de zéros | Le 11 octobre, aucun `getTrafficReport` tant que le reste est inférieur à 6 + 20 | J02-08 |
| Ancien décompte de tentatives | `attemptIndex` 2 sur les trois journées appelées. `callCount` 0. Le code actuel n’incrémente pas ce compteur sur un 429 | Deux tentatives techniques déjà consommées par l’ancien passage | Ne pas réécrire ces compteurs | Un nouveau 429 laisse `attemptIndex` inchangé | J02-07 |

Il n’y a pas d’annonce active `EBAY_GB` aujourd’hui. L’appel GB appartient au passage du 10 octobre. Le décompte actuel est de 6 appels : 3 DE, 2 FR, 1 US. `http429Count` du quota vaut 0 : ce compteur n’a pas enregistré ces refus. Le journal, lui, les contient.

## Critères de sortie du jalon
- [ ] Tous les éléments P0 ont une preuve de réalisation.
- [x] Les limites et problèmes non résolus sont documentés.
- [ ] Les livrables sont versionnés et reproductibles.
- [x] Décision explicite : poursuivre, corriger ou reporter.
- [ ] Le contrat UI du jalon est parcourable.
- [ ] Les erreurs et événements critiques du jalon sont visibles et investigables dans l’interface d’audit existante.

### Contrat UI du jalon

- **Écrans concernés :** Supervision, historique des collectes, qualité des données.
- **Parcours utilisateur :** voir le quota, la dernière collecte, les journées en attente et la couverture, puis demander une reprise après confirmation.
- **Données affichées :** limite, consommation, réserve, réinitialisation, état quotidien et historique, HTTP 429, couverture par date, shop, marketplace et métrique.
- **Source :** `ebayAnalyticsQuotaState`, `ebayListingPerformanceRetries`, `ebayListingMetricDays`. Pas les dépenses publicitaires.
- **Actions :** filtrer. Reprise manuelle seulement si le quota le permet.
- **États à gérer :** vide, zéro observé, absence, annonce non éligible, journée partielle, quota inconnu, shop non connecté, erreur 429.
- **Permissions et confirmations :** la reprise demande une confirmation et reste soumise au quota. Elle est journalisée.
- **Tests UI :** un 429 et une journée partielle ne s’affichent pas comme une collecte réussie. Une reprise refusée par le quota n’appelle pas `getTrafficReport`.
- **Critères de sortie :** diagnostiquer l’incident, voir son impact et vérifier sa résolution dans l’interface.
- **Événements audités :** échec de cron, quota insuffisant avant l’appel, HTTP 429, erreur SQLite, doublon évité, journée partielle, écart de couverture. Le quota insuffisant est informatif. Le 429 est un incident. Le zéro eBay et l’annonce absente du rapport ne le sont pas.
- **Parcours d’investigation :** la supervision ouvre la journée en attente, l’audit montre boutique, marketplace, jour, heure, code eBay, quota, prochaine tentative et `sourceKey`. Après une reprise réussie, l’historique reste et l’incident n’est plus courant.
- **Tests d’audit :** un 429 contrôlé est enregistré, filtrable et distinct d’une journée simplement reportée. La reprise réussie ne laisse pas l’incident affiché comme actif.
- **Dépendances :** CP10 et CP06 validés par une journée réelle. Le développement peut préparer les pages en lecture seule avant cette validation, pas la reprise manuelle. Premier cas concret : les 429 Analytics déjà produits par la collecte.

## Notes / décisions
- Date : 10 octobre 2026, jalon non clos. Complément du 12 octobre : quotidien France et Allemagne sur la journée civile. Le jalon reste ouvert.
- Décision : ne pas lancer les 29 journées historiques sans nouvelle autorisation. Le quotidien ne couvre pas les États-Unis ni le Royaume-Uni.
- Risques ouverts : la réussite automatique de 6 h 20 n’est pas prouvée ici ; la couverture trafic reste partielle.

## J03 — V1 diagnostic explicable

**Horizon :** Semaines 5-10  
**Priorité du jalon :** P0  
**Objectif :** Diagnostiquer sans suppression automatique ni score arbitraire

### Score diagnostic explicable — spécification validée le 18 octobre 2026

Le moteur pur vit dans `performance_scoring.py` et ne lit ni n’écrit SQLite. La page ne journalise rien. Le score reste un indice relatif de diagnostic, sans retrait ni action eBay ; ses poids et ses constantes de lissage sont des hypothèses initiales non calibrées, pas une mesure objective de qualité.

- Fenêtre glissante de 180 jours, plafonnée à l’historique disponible. Un changement du prix de vente supérieur à 15 % ou un changement de produit fournisseur redémarre la fenêtre de score sans supprimer l’historique brut.
- Disponibilité utilisée comme dénominateur. Une journée est connue si les intervalles confirmés, prolongés par une fraîcheur maximale de 4 h 30, en couvrent au moins 75 %. Numérateurs et dénominateurs utilisent exclusivement les mêmes jours confirmés en stock. Un trou produit `AVAILABILITY_UNKNOWN`.
- V = impressions recherche + boutique par jour en stock, poids 0,25. A = vues recherche + boutique / impressions correspondantes, poids 0,30. C = lignes Fulfillment non annulées / vues totales, poids 0,45.
- A et C sont lissés par `(succès + k × taux_cohorte) / (essais + k)`, avec `k_A=200` et `k_C=100`. Le zéro forcé est supprimé pour A et C ; V observé à zéro reste `0/100`.
- En l’absence de ventilation des vues, A vaut `VIEWS_SOURCE_UNKNOWN`. V+C donnent un « score partiel V + C », confiance plafonnée à moyenne, sans goulot et sans `A_CORRIGER` ni `REVIEW_CANDIDATE`. `COMPONENTS_INSUFFICIENT` signifie désormais moins de deux composantes disponibles. Un poids de V supérieur à 70 % reste un avertissement `PARTIAL_VISIBILITY_DOMINANT`, pas un blocage.
- Le poids de C est modulé par `min(1, vues_totales/100)` ; le reliquat est redistribué proportionnellement. Tous les poids effectifs sont exposés.
- Cohorte catégorie + marketplace à partir de 5 annonces, sinon marketplace à partir de 10. Couverture minimale 50 %. Confiance élevée à 90 jours en stock et 300 vues ou 1 000 impressions ; moyenne à 30 jours et 100 vues ou 300 impressions ; faible sinon, et forcée faible sous 14 jours en stock.
- Score bas : `<35`. A non faible : percentile `≥35`. `REVIEW_CANDIDATE` conserve ses gates stricts et n’est jamais produit par un score partiel. Aucun `REMOVE_CANDIDATE` n’existe dans ce moteur.
- Les anomalies calculables sont retournées dans le résultat. Seule la commande explicite `audit_performance_scores` les écrit dans `ebayActivityEvents`, avec une `sourceKey` déterministe. `VIEWS_SOURCE_UNKNOWN`, `COHORT_TOO_SMALL` et `AVAILABILITY_UNKNOWN` sont des états attendus, pas des incidents.

#### Décisions et revue externe

| Décision | Raison | Statut |
|---|---|---|
| Poids V/A/C 0,25/0,30/0,45 et lissages 200/100 | Hypothèses de départ à calibrer sur historique | Accepté |
| Transactions plutôt qu’unités | Une ligne de 3 unités reste une transaction | Accepté ; source Fulfillment |
| Suppression du zéro forcé pour A et C | Continuité du lissage sur les petits volumes | Accepté ; V conserve le zéro forcé |
| Données restreintes aux jours en stock | Éviter de pénaliser une annonce pour une rupture fournisseur | Accepté |
| Moteur pur séparé de l’audit | Aucun effet de bord à la consultation | Accepté |
| Trois catégories de vues | Ne pas fabriquer un CTR avec des vues sans impressions | Accepté ; collecte détaillée encore proposée |
| Fenêtre score distincte de l’historique brut | Repartir après un changement majeur sans perdre la preuve | Accepté |
| Score partiel V+C | Donner un signal prudent avant la ventilation des vues | Accepté ; confiance ≤ moyenne, aucun goulot fort |
| `REVIEW_CANDIDATE` strict | Revue humaine seulement sur preuves complètes | Accepté |
| Déduction `inferred_zero` pour une ligne Analytics absente | Test B3 sur 823 `ELIGIBLE_ABSENCE` : voisinage positif des deux côtés dans 28,19 % des 188 cellules FR et 15,75 % des 635 cellules DE, au-dessus du seuil de 10 % ; concentration par lots et catégories non aléatoire ; les vrais zéros observés ont un comportement différent. Le critère ventes contradictoires passe (0/823), mais ne compense pas les critères échoués. | Rejet empirique initial **remplacé le 14/11/2026 par une décision opérateur explicite** : activation future uniquement sur rapport final/complet, existence prouvée, provenance `h2-v1`; aucun legacy requalifié. |

La stabilité entre relectures n’a pas pu être validée : l’archive
conserve les lignes présentes à chaque lecture, mais pas la liste exhaustive
des identifiants absents. Elle ne permet donc pas de mesurer correctement le
passage « absent puis présent ». La question `inferred_zero` ne pourra être
réouverte qu’après archivage de la liste des absents à chaque lecture et un
mois complet de données de disponibilité. La table
`ebayListingAvailabilityDays` n’est pas créée. La décision opérateur ultérieure
accepte ce risque pour les nouveaux rapports répondant au contrat strict ; elle
ne modifie pas rétroactivement les résultats de cette étude.

#### Répartition réelle après implémentation — shop 1, données au 16 octobre 2026

Le calcul en lecture seule porte sur les 907 annonces actives et éligibles ce
jour-là. 823 scores sont calculables, tous partiels V+C ; 84 sont indisponibles :
66 `COMPONENTS_INSUFFICIENT`, 17 `NO_IN_STOCK_DAYS` et 1
`AVAILABILITY_UNKNOWN`. Les confiances des scores calculables sont 749 faibles
et 74 moyennes. Les statuts produits sont 780 `NOUVEAU`, 18 `A_SURVEILLER` et
25 sans statut ; aucun score partiel ne produit de goulot, `A_CORRIGER` ou
`REVIEW_CANDIDATE`.

| Score | 0–9 | 10–19 | 20–29 | 30–39 | 40–49 | 50–59 | 60–69 | 70–79 | 80–89 | 90–99 | 100 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Annonces | 78 | 90 | 74 | 87 | 69 | 89 | 77 | 90 | 82 | 85 | 2 |

Limite à rendre visible : 821 des 823 scores partiels portent
`PARTIAL_VISIBILITY_DOMINANT`; 265 reposent à 100 % sur V après modulation de
C faute de vues. Ils seraient trompeurs s’ils étaient lus comme une mesure
globale : l’interface les nomme donc « score partiel V+C », plafonne leur
confiance et expose l’avertissement. La ventilation prospective des vues est la
condition pour obtenir A et un score complet.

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
- [ ] **J03-08 [P0]** Afficher le tableau de performance des annonces
  - **Terminé quand :** CP11a, en lecture seule dans Flask. Filtres shop, marketplace et période. Impressions, vues, ventes, jours observés, disponibilité et qualité. Une absence n’est pas un zéro. Le dénominateur est l’ensemble éligible à la date affichée, pas les annonces actives au moment de la lecture. Le défilement reste utilisable sur plusieurs centaines de lignes. Aucun retrait
  - **Dénominateur, 12 octobre 2026.** Le tableau compte les annonces qui pouvaient être en ligne le jour affiché. Une publication prouvée après ce jour sort du décompte. Une fin prouvée avant ce jour aussi, sauf si l’annonce est encore active. L’insertion locale ne sert pas de date de publication. Cela ne coche pas la tâche : CP11a, la disponibilité et les diagnostics restent ouverts.
  - L’écran Performance actuel est la première version de ce tableau. Il ne valide pas J00-06.
  - **Complément J03-08 — fiche mensuelle.** Une ligne par jour UTC d’une annonce. Titre, prix et taux CPS affichent « Première observation », « Inchangé » ou « Modifié » seulement entre deux observations stockées. Un jour sans relevé reste « Manquant » : la dernière valeur n’est pas reconduite. Un événement d’audit `price_updated` rattaché à l’annonce est une observation de prix ce jour-là. La vue essentielle du journal masque ces événements tant que la catégorie Prix ou la recherche de l’annonce n’est pas ouverte. L’adresse conserve `day` pour le tableau, `month` et `ebayId` pour la fiche. Le taux configuré, y compris un repli à 2 %, n’est pas une dépense. Les dépenses réelles viennent uniquement d’`ad_spend`; les frais de vente observés viennent de `marketplaceFee` via `selling_fee`. La couverture est comptée par métrique. La chronologie montre les changements observés sans en déduire la cause des performances. La marge nette reste indisponible tant que toutes ses composantes ne sont pas comparables. Le statut courant de l’annonce est affiché sans historique quotidien, car cet historique n’existe pas. Le relevé local enregistre désormais aussi le titre du jour, comme le prix ; les jours déjà passés sans ce relevé ne sont pas reconstitués. La colonne Jour Semaine donne la lettre de la date stockée (L, M, Me, J, V, S, D) : gras le week-end, gras et couleur un jour férié national de la marketplace. Elle ne déplace pas la journée. Le fuseau marketplace est affiché, avec la mention que la convention de journée n’est pas confirmée. Les totaux ne mélangent pas deux référentiels, parce que la collecte n’a pas changé de référentiel.
- **Mise à jour financière du 8 novembre 2026.** La mention historique du
  complément J03-08 selon laquelle CP08 n'était pas fiable est remplacée par
  la preuve multi-date ci-dessus : CP08 est clos. Les dépenses publicitaires
  `ad_spend`, les remboursements Fulfillment et les frais eBay de commande
  sont collectés. Les cellules quotidiennes, de période, d'export et de fiche
  mensuelle utilisent désormais `refund_amount`, `units_refunded` et
  `selling_fee`. Une quantité de remboursement absente reste manquante et
  aucune valeur absente n'est convertie en zéro. Seule la marge nette CP09
  reste à valider.
- [ ] **J03-09 [P0]** Tester cas limites zero vs missing, listing jeune, fournisseur indisponible
  - **Terminé quand :** Tests unitaires des decisions
- [ ] **J03-10 [P1]** Expliquer chaque diagnostic dans la fiche annonce
  - **Terminé quand :** Le classement montre les métriques, la période, le seuil et la couverture utilisés
- [x] **J03-01A [P0]** Isoler le moteur de score pur
  - **Preuve :** `performance_scoring.py` ne connaît ni Flask, ni SQLite, ni eBay. Les tests unitaires couvrent zéro/manquant, lissage, poids, fenêtre et disponibilité.
- [x] **J03-04A [P0]** Produire les composantes V/A/C et le score partiel
  - **Preuve :** A absent produit le score partiel V+C, confiance au plus moyenne, sans goulot ni statut fort. Un score complet expose les trois percentiles, leurs valeurs brutes/lissées et leurs poids.
- [x] **J03-07A [P1]** Appliquer les cohortes minimales
  - **Preuve :** catégorie + marketplace à partir de 5, sinon marketplace à partir de 10, sinon `COHORT_TOO_SMALL`.
- [x] **J03-10A [P1]** Exposer l’explication du score sans effet de bord
  - **Preuve :** score, confiance, période, historique partiel, composantes, poids, cohorte, motifs et avertissements sont rendus depuis le résultat serveur.
- [x] **J03-11 [P1]** Séparer l’audit des anomalies du calcul
  - **Preuve :** `record_score_anomalies` est idempotent par `sourceKey` et n’est appelé ni par le moteur ni par le rendu. La commande reste manuelle et n’a pas de cron.

## Critères de sortie du jalon
- [ ] Tous les éléments P0 ont une preuve de réalisation.
- [ ] Les limites et problèmes non résolus sont documentés.
- [ ] Les livrables sont versionnés et reproductibles.
- [ ] Décision explicite : poursuivre, corriger ou reporter.
- [ ] Le contrat UI du jalon est parcourable.
- [ ] Les erreurs et événements critiques du jalon sont visibles et investigables dans l’interface d’audit existante.

### Contrat UI du jalon

- **Écrans concernés :** liste des annonces, fiche annonce, comparaison temporelle.
- **Parcours utilisateur :** filtrer les annonces, ouvrir une fiche, lire pourquoi elle est classée, revenir à la liste avec les mêmes filtres.
- **Données affichées :** impressions, vues, ventes, jours exploitables, disponibilité, changements de prix et de titre, ruptures fournisseur. La marge prévisionnelle est nommée. La marge nette n’apparaît que si les frais sont observés.
- **Source :** `ebayListingMetricDays`, `ebayListingFieldChanges`, `trackings`, `supplierOfferChanges`.
- **Actions :** filtrer, ouvrir la fiche, revenir. Aucun retrait.
- **États à gérer :** chargement, liste vide, zéro observé, donnée manquante, annonce jeune, fournisseur indisponible, erreur de lecture.
- **Permissions et confirmations :** lecture seule. Le calcul reste côté serveur.
- **Tests UI :** `LOW_VISIBILITY`, `LOW_CONVERSION`, `DATA_MISSING` et `PROFIT_PROTECTED` montrent leurs preuves. Un trou ne devient pas un zéro.
- **Critères de sortie :** comprendre le classement sans requête SQL.
- **Événements audités :** uniquement les anomalies calculables, par exemple vues internes supérieures aux impressions correspondantes. Les états attendus `VIEWS_SOURCE_UNKNOWN`, `COHORT_TOO_SMALL`, `AVAILABILITY_UNKNOWN` et couverture insuffisante restent des motifs du résultat, pas des incidents répétés dans l’activité.
- **Parcours d’investigation :** depuis la fiche annonce vers l’événement, puis retour vers l’annonce et la période.
- **Tests d’audit :** une anomalie structurée est rattachée à l’annonce et dédupliquée ; deux exécutions n’écrivent qu’une ligne. Consulter Performance n’écrit rien.
- **Dépendances :** J03-08 peut démarrer avec les séries déjà collectées. J03-10 attend les règles. CP11b attend les frais réels.

## Notes / décisions
- 12 octobre 2026. La liste du jour et la fiche mensuelle sont parcourables. Les diagnostics ne sont pas commencés. La marge nette et les retraits non plus.
- Date de validation :
- Responsable :
- Risques ouverts : une marge prévisionnelle ne doit pas être présentée comme une marge nette. Le dénominateur du jour est l’ensemble éligible. J03-08 reste ouvert pour CP11a.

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
- [ ] **J04-08 [P1]** Revoir les candidats au retrait dans Seller Workspace
  - **Terminé quand :** Conserver, demander une optimisation ou marquer `REMOVE_CANDIDATE` exige une confirmation. Aucune clôture n’est envoyée sans une nouvelle vérification

Une fin normale conserve désormais sa référence fournisseur et son motif afin de produire un avertissement confirmable lors d'un nouvel ajout. Elle ne crée jamais à elle seule un blocage global : ce dernier appartient à Sécurité S6 et exige une violation de policy eBay prouvée.

## Critères de sortie du jalon
- [ ] Tous les éléments P0 ont une preuve de réalisation.
- [ ] Les limites et problèmes non résolus sont documentés.
- [ ] Les livrables sont versionnés et reproductibles.
- [ ] Décision explicite : poursuivre, corriger ou reporter.
- [ ] Le contrat UI du jalon est parcourable.
- [ ] Les erreurs et événements critiques du jalon sont visibles et investigables dans l’interface d’audit existante.

### Contrat UI du jalon

- **Écrans concernés :** file de décisions, dossier de retrait.
- **Parcours utilisateur :** ouvrir un dossier, comparer conserver et retirer, choisir, confirmer. Une clôture eBay n’est proposée qu’après une nouvelle lecture des données.
- **Données affichées :** diagnostic, ventes, coût de maintien, risque fournisseur, changements récents, motif de protection.
- **Source :** métriques et historiques déjà collectés, plus le coût de maintien calculé par J04. Pas d’estimation à la place d’un coût absent.
- **Actions :** conserver, demander une optimisation, marquer candidat au retrait. Une clôture eBay est une action distincte.
- **États à gérer :** dossier vide ou incomplet, données périmées, coût absent, décision déjà prise, accès interdit.
- **Permissions et confirmations :** chaque décision demande une confirmation. La clôture exige une nouvelle vérification côté serveur et une seconde confirmation.
- **Tests UI :** aucune action ne ferme une annonce sans confirmation. Un simple faible trafic ne propose pas le retrait. Un coût absent bloque la décision.
- **Critères de sortie :** la décision est compréhensible et traçable depuis l’interface.
- **Événements audités :** décision bloquée, données périmées, confirmation absente, revalidation ou clôture en échec. Un refus de sécurité est un blocage métier, pas une erreur système.
- **Parcours d’investigation :** depuis le dossier vers l’événement de décision, puis retour vers l’annonce et les données utilisées.
- **Tests d’audit :** une confirmation refusée et une clôture échouée sont deux événements distincts, avec acteur et horodatage.
- **Dépendances :** J04 métier validé. L’écran peut être spécifié avant, pas ouvert aux décisions tant que le coût de maintien n’est pas calculé.

## Notes / décisions
- Date de validation :
- Responsable :
- Risques ouverts : ne pas confondre un diagnostic de fonctionnement et une décision de retrait.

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
- [ ] **J05-09 [P1]** Qualifier un candidat depuis Seller Workspace
  - **Terminé quand :** `PUBLISH`, `TEST`, `REVIEW` et `REJECT` gardent leur justification et les données utilisées

## Critères de sortie du jalon
- [ ] Tous les éléments P0 ont une preuve de réalisation.
- [ ] Les limites et problèmes non résolus sont documentés.
- [ ] Les livrables sont versionnés et reproductibles.
- [ ] Décision explicite : poursuivre, corriger ou reporter.
- [ ] Le contrat UI du jalon est parcourable.
- [ ] Les erreurs et événements critiques du jalon sont visibles et investigables dans l’interface d’audit existante.

### Contrat UI du jalon

- **Écrans concernés :** candidats, fiche de qualification.
- **Parcours utilisateur :** créer un candidat, identifier le produit, vérifier le fournisseur, comparer, calculer la marge, contrôler la conformité, décider, suivre.
- **Données affichées :** identité, offre fournisseur, marge projetée, conformité. Les prix concurrents n’apparaissent que si une source fiable a été validée.
- **Source :** `product_candidates` et snapshots de décision, quand J05 les aura créés. Fournisseur dans `products` et `trackings`.
- **Actions :** `PUBLISH`, `TEST`, `REVIEW`, `REJECT`, chacune avec une justification.
- **États à gérer :** candidat vide ou incomplet, source concurrente absente, décision déjà enregistrée, erreur de conformité.
- **Permissions et confirmations :** la décision est confirmée et conserve les données utilisées. L’affichage ne publie pas.
- **Tests UI :** un rejet et une publication laissent un historique consultable. Une vente concurrente absente n’est pas inventée.
- **Critères de sortie :** qualifier ou rejeter sans sortir de l’interface.
- **Événements audités :** fournisseur invalide, correspondance incertaine, marge impossible, contrôle de conformité échoué.
- **Parcours d’investigation :** depuis la fiche candidat vers l’événement, puis retour vers le candidat et la décision.
- **Tests d’audit :** un rejet conserve la justification. Une marge impossible n’est pas enregistrée comme une publication.
- **Dépendances :** V2. Pas avant une V1 d’observation exploitable.

## Notes / décisions
- Date de validation :
- Responsable :
- Risques ouverts : ne pas afficher des ventes concurrentes inventées.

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
- [ ] **J06-09 [P1]** Examiner une opportunité et la transmettre à V2
  - **Terminé quand :** Aucune publication directe depuis V3. La qualification V2 reste obligatoire

## Critères de sortie du jalon
- [ ] Tous les éléments P0 ont une preuve de réalisation.
- [ ] Les limites et problèmes non résolus sont documentés.
- [ ] Les livrables sont versionnés et reproductibles.
- [ ] Décision explicite : poursuivre, corriger ou reporter.
- [ ] Le contrat UI du jalon est parcourable.
- [ ] Les erreurs et événements critiques du jalon sont visibles et investigables dans l’interface d’audit existante.

### Contrat UI du jalon

- **Écrans concernés :** configuration des recherches, résultats, détail d’opportunité.
- **Parcours utilisateur :** choisir des sources autorisées, une catégorie et un profil, examiner un résultat, l’envoyer à V2.
- **Données affichées :** marge projetée, signaux de demande, incertitude, profil `REGULAR`, `HIGH_MARGIN` ou `BALANCED`.
- **Source :** recherches et candidats de découverte créés par J06. Une source non auditée n’est pas proposée.
- **Actions :** lancer la recherche, comparer, transmettre à V2. Pas de publication.
- **États à gérer :** recherche vide, source non autorisée, incertitude élevée, erreur de recherche.
- **Permissions et confirmations :** la transmission vers V2 est confirmée et journalisée.
- **Tests UI :** un résultat transmis arrive dans la qualification, jamais en annonce publiée.
- **Critères de sortie :** la recherche ne court-circuite pas V2.
- **Événements audités :** source inaccessible, recherche échouée, doublon, transmission vers V2 impossible.
- **Parcours d’investigation :** depuis le résultat vers l’événement, puis retour vers la recherche ou le candidat V2.
- **Tests d’audit :** une transmission échouée ne crée pas d’annonce et reste filtrable.
- **Dépendances :** V2 en place et sources de demande qualifiées.

## Notes / décisions
- Date de validation :
- Responsable :
- Risques ouverts : une opportunité n’est pas une annonce.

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
- [ ] **J07-07 [P1]** Suivre un produit de la découverte jusqu’au profit
  - **Terminé quand :** Les résultats à 30, 60 et 90 jours, l’écart prévision-réel et les décisions prises sont lisibles sur un même parcours

## Critères de sortie du jalon
- [ ] Tous les éléments P0 ont une preuve de réalisation.
- [ ] Les limites et problèmes non résolus sont documentés.
- [ ] Les livrables sont versionnés et reproductibles.
- [ ] Décision explicite : poursuivre, corriger ou reporter.
- [ ] Le contrat UI du jalon est parcourable.
- [ ] Les erreurs et événements critiques du jalon sont visibles et investigables dans l’interface d’audit existante.

### Contrat UI du jalon

- **Écrans concernés :** résultats, vue d’ensemble.
- **Parcours utilisateur :** partir d’une découverte, ouvrir la qualification, l’annonce, la performance, le profit et la décision.
- **Données affichées :** résultats à 30, 60 et 90 jours, écart prévision-réel, taux de survie, décisions.
- **Source :** liens entre découverte, candidat, annonce, métriques et décisions des jalons précédents. Un maillon absent reste vide.
- **Actions :** filtrer par profil et par période, suivre les liens. Aucune clôture propre à cet écran.
- **États à gérer :** maillon absent, prévision sans résultat, résultat sans découverte, période incomplète.
- **Permissions et confirmations :** lecture. Les actions destructives restent celles de J04, avec les mêmes confirmations.
- **Tests UI :** un produit publié se retrouve depuis sa découverte sans requête SQL. Un maillon manquant n’est pas remplacé par une estimation.
- **Critères de sortie :** juger si la sélection a été pertinente.
- **Événements audités :** lien découverte, annonce ou commande rompu, résultat manquant, rapprochement échoué.
- **Parcours d’investigation :** depuis le maillon vide vers l’événement, puis retour vers le produit.
- **Tests d’audit :** un rapprochement échoué est visible sans masquer les jalons qui, eux, ont réussi.
- **Dépendances :** V1, V2 et V3 déjà parcourables dans l’interface. L’audit n’attend pas ce jalon pour exister.

## Notes / décisions
- Date de validation :
- Responsable :
- Risques ouverts : un maillon manquant doit rester visible, pas être comblé par une estimation.
