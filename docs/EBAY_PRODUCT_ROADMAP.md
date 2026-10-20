# Roadmap produit eBay — référence d'exécution

Date de référence: 1er septembre 2026.

Ce document est la roadmap active du produit. La roadmap historique
`projects/seller_workspace/docs/EBAY_LISTING_ENGINE_ROADMAP.md` reste disponible pour les décisions
techniques, les migrations et les travaux déjà réalisés.
Le programme ultérieur de mesure, de retrait et de découverte est
`EBAY_PERFORMANCE_ROADMAP.md`. Il ne remplace pas les priorités de ce document.
Son interface est un critère de chacun de ses jalons, pas une phase de celui-ci.

## 1. Promesse produit

Permettre à un vendeur eBay de:

1. reprendre un shop existant sans republier ni casser ses annonces;
2. capturer un produit fournisseur et préparer une annonce fiable;
3. publier après validation humaine ou immédiatement selon le réglage du shop;
4. surveiller ensuite le coût et la disponibilité fournisseur;
5. protéger sa marge et son stock avec le minimum d'actions manuelles.

La promesse courte est:

```text
Grab → Publish → Monitor → Protect
```

Le produit reste centré sur eBay. Le catalogue fournisseur, le fulfillment,
l'auto-order et la recherche de produits ne font pas partie du MVP.

## 2. Principes figés

- Quatre écrans principaux au maximum: `Overview`, `Listings`, `Review` et
  `Activity`; les réglages sont regroupés dans `Settings`.
- Pas d'écran `Sources` au MVP. Une source est une propriété d'un listing.
- API et NO API partagent la même expérience utilisateur. Seul le canal
  d'import et de mise à jour change.
- Un shop existant est découvert/importé, jamais republié pour être enrôlé.
- Une annonce sans source fournisseur est visible mais jamais surveillée ni
  mise à jour automatiquement.
- Un nouveau produit passe toujours par un brouillon interne validé par Python.
- Le LLM propose; Python valide; l'humain décide lorsqu'un risque subsiste.
- Le système n'appelle eBay et les fournisseurs que lorsque nécessaire.
- CSV, Trading API et Inventory API coexistent pendant la migration.
- Aucune migration en masse irréversible. Les bascules se font par shop,
  marketplace et petits lots vérifiés.
- SQLite, Flask, cron et le déploiement actuel sont conservés pour le MVP.
- Pas de variations au premier jalon produit.
- Le GSheet historique est conservé temporairement comme vue de consultation.
  Aucune nouvelle fonctionnalité, colonne, formule, commande ou règle métier ne
  doit y être ajoutée.
- Toute nouvelle fonctionnalité produit utilise la base et les API applicatives
  comme référentiel; elle ne dépend pas d'une saisie GSheet.

## 3. Modèle utilisateur unifié

L'objet central présenté à l'utilisateur est le `Listing`, quelle que soit sa
provenance:

| Situation | Présentation | Action possible |
| --- | --- | --- |
| Nouvelle capture fournisseur | Brouillon à publier | Relire, corriger, publier |
| Annonce existante avec source | Listing suivi | Surveiller, mettre à jour, pauser |
| Annonce existante sans source | Non suivi | Associer une source ou ignorer |
| Marge, stock ou synchronisation à risque | Révision requise | Appliquer, ignorer, réessayer |
| Annonce volontairement hors outil | Ignoré | Réactiver ultérieurement |

Les états techniques ne doivent pas être écrasés dans une seule colonne. Le
modèle conserve séparément:

- `publicationStatus`: brouillon, publié, terminé;
- `monitoringStatus`: non suivi, suivi, pause;
- `reviewStatus`: aucune action, action requise, erreur;
- `stockStrategy`: `Suiveur`, `Toujours`, `Validation req.` ou autre règle
  historique;
- `syncChannel`: CSV, Trading API ou Inventory API;
- `sourceLink`: fournisseur, identifiant source et URL canonique.

## 4. Parcours d'enrôlement

### 4.1 Nouveau shop

L'onboarding visible reste limité à:

1. sélectionner les marketplaces visées;
2. choisir `API` ou `NO API`;
3. définir quantité, marge ou profit minimum par défaut.

Les policies, locations et capacités eBay sont vérifiées en arrière-plan ou
présentées uniquement lorsqu'une action du vendeur est indispensable.

### 4.2 Shop existant en mode API

```text
Consentement OAuth
→ découverte read-only des marketplaces et annonces
→ rapprochement avec les produits déjà connus
→ annonces restantes marquées Non suivies
→ association progressive des sources
→ activation séparée des mises à jour API
```

La découverte ne publie, ne termine et ne migre aucune annonce. Trading ou
Inventory reste enregistré par Item ID afin d'utiliser ensuite la bonne API.

### 4.3 Shop existant en mode NO API

```text
Export Seller Hub d'une marketplace
→ import CSV explicite FR/DE/GB/US
→ rapprochement Item ID / référence interne
→ annonces restantes marquées Non suivies
→ association progressive des sources
→ mises à jour par les exports CSV existants
```

Un fichier correspond à une marketplace. Une ligne d'une autre marketplace est
refusée. Le `Custom Label` peut aider au rapprochement, mais une valeur vide ne
permet jamais d'inventer une source.

### 4.4 Migration NO API vers API

Cette migration change le canal de synchronisation du shop; elle ne recrée pas
les annonces et ne change pas leur Item ID. Elle ne doit pas être confondue
avec une migration Trading vers Inventory: une annonce historique Trading peut
continuer à être révisée par Trading API avec le token OAuth du vendeur.

```text
NO API / CSV actif
→ choix API enregistré, sans activer les écritures
→ consentement OAuth vendeur
→ export Seller Hub récent servant de baseline
→ découverte API read-only
→ rapprochement par shop + marketplace + Item ID
→ résolution des conflits
→ dry-run prix/stock
→ confirmation opérateur
→ arrêt du canal automatique CSV
→ activation API
→ premier lot limité et vérification
```

Pendant la préparation, l'état visible est `api_pending_oauth` puis
`connected_csv`: OAuth peut être opérationnel alors que le CSV reste le canal
effectif. Il ne doit jamais y avoir deux writers automatiques concurrents.
L'export CSV reste générable comme diagnostic ou solution de repli, mais il est
signalé comme non applicable tant que l'API est active.

Pour le MVP, la bascule est atomique au niveau du shop. Toutes les marketplaces
contenant des listings suivis doivent donc être réconciliées avant activation.
Une bascule indépendante par marketplace demandera ultérieurement un état de
canal persistant par marketplace et ne doit pas être simulée par des réglages
implicites.

## 5. Interface cible

Les captures de `projects/seller_workspace/docs/ui-references/` font partie des critères d'acceptation
UX de cette roadmap. Elles définissent la structure, la hiérarchie de
l'information, les états et les actions attendues. La marque `ListShield`, les
données d'exemple et les fonctions classées P1/P2 restent illustratives. La
matrice de couverture et les limites sont documentées dans
`projects/seller_workspace/docs/ui-references/README.md`.

### Authentification

Référence: `projects/seller_workspace/docs/ui-references/auth/auth-reviewed-v2.png`.

Le compte applicatif représente un utilisateur vendeur et peut donner accès à
plusieurs shops. Il reste distinct des consentements OAuth eBay et des tokens
techniques historiques. Au MVP:

- connexion par email et mot de passe;
- session persistante mais révocable;
- déconnexion accessible depuis toutes les vues authentifiées;
- retour à l'écran de connexion après déconnexion;
- déconnexion limitée à la session web: aucun token eBay n'est révoqué, aucun
  shop n'est désactivé et aucune synchronisation serveur n'est interrompue;
- Google Sign-In, inscription libre et récupération de mot de passe restent
  différés tant que leur parcours complet n'est pas implémenté.

### Overview

Référence: `projects/seller_workspace/docs/ui-references/overview/overview-reviewed-v2.png`.

Afficher uniquement:

- état de la connexion et dernière synchronisation;
- nombre total de listings, listings suivis et actions requises;
- changements prix/stock et publications du jour;
- accès direct à `Review`.

### Listings

Référence: `projects/seller_workspace/docs/ui-references/listings/listing-reviewed-v2.png`.

Vue centrale avec recherche et filtres `Tous`, `Problèmes`, `Non suivis`.
Colonnes minimales: produit, marketplace, source, coût, prix eBay, profit,
stock et état. Les actions bulk restent limitées à prix, quantité, suivi,
pause et un menu secondaire.

### Review

Référence: `projects/seller_workspace/docs/ui-references/review/review-reviewed-v2.png`.

Une seule file pour:

- brouillons prêts à publier;
- source absente;
- rupture fournisseur;
- marge sous le plancher;
- hausse de coût significative;
- échec eBay ou scraping nécessitant une décision.

### Activity

Référence: `projects/seller_workspace/docs/ui-references/activity/activity-reviewed-v2.png`.

Journal de confiance et de diagnostic:

- annonce importée ou publiée;
- source associée ou changée;
- prix ou quantité modifié, avec avant/après;
- retry et résultat;
- action opérateur et raison.

### Extension

Référence: `projects/seller_workspace/docs/ui-references/extension/extension-reviewed-v2.png`.

Écran principal minimal: shop, marketplace, coût source, prix eBay, profit,
promotion, quantité, état de préparation et bouton de publication. Les champs
LLM et détails eBay restent derrière `Review` lorsqu'ils nécessitent une action.

Pour un shop existant, l'extension offre un second usage: associer la fiche
fournisseur ouverte à une annonce `Non suivie` sélectionnée.

### Onboarding et Settings

Références:

- `projects/seller_workspace/docs/ui-references/onboarding/onboarding-reviewed-v2.png`;
- `projects/seller_workspace/docs/ui-references/settings/settings-reviewed-v2.png`.

L'onboarding matérialise les parcours nouveau shop et shop existant décrits en
section 4, y compris API/NO API, découverte des marketplaces, import et écran
final récapitulatif. `Settings` regroupe connexion, marketplaces, valeurs par
défaut, mode de validation, protections et compatibilité CSV. Les options
avancées restent repliées et ne bloquent pas le chemin nominal.

### Critères transverses des écrans MVP

- responsive desktop/mobile, sans dépendre du GSheet pour comprendre l'état;
- état de chargement, état vide, erreur récupérable et dernière synchronisation;
- terminologie utilisateur stable: `Non suivi`, `Validation requise`,
  `En pause`, `Protégé`, `Erreur`;
- aucune suggestion visuelle ne doit ressembler à une action déjà appliquée;
- confirmation avant association de source, bascule de writer ou publication;
- les métriques affichées proviennent des mêmes contrats serveur que Listings,
  Review et Activity, sans compteurs recalculés différemment côté client.

## 6. État au 1er septembre 2026

### Fonctionnel

- [x] OAuth vendeur et webhook de suppression de compte;
- [x] mode d'enrôlement persistant `api` ou `manual_csv`;
- [x] découverte read-only des marketplaces et annonces après OAuth;
- [x] import Seller Hub CSV NO API, marketplace obligatoire et idempotence;
- [x] référentiel local unifié alimenté par les imports CSV et la découverte
  API, avec recherche, filtres et pagination;
- [x] génération des exports CSV prix/stock sans scraping synchrone;
- [x] extension fournisseur whitelistée et architecture multi-adaptateurs;
- [x] produit canonique et nettoyage du code source capturé;
- [x] deux étapes LLM: catégorie puis champs eBay;
- [x] validation Python des catégories, aspects, preuves et images;
- [x] estimation des frais eBay et confirmation avant publication;
- [x] publication immédiate ou `Validation req.` selon le choix opérateur;
- [x] routage marketplace et distinction Trading/Inventory pour les listings
  connus;
- [x] mise à jour des seuls prix/stocks modifiés;
- [x] scraping ciblé des produits des shops actifs et retries CAPTCHA;
- [x] refresh GSheet raisonnable et export CSV historique conservé.
- [x] file durable et relançable pour les créations/régénérations en masse,
  indépendante du fournisseur et sans nouvel appel eBay.

### Partiel

- [ ] (partiel) vue produits dans l'extension, mais pas encore de table Listings web
  unifiée;
- [ ] (partiel) journalisation technique répartie entre plusieurs workflows, sans vue
  Activity unique;
- [ ] (partiel) validation humaine disponible dans le workflow de publication, sans file
  Review centrale;
- [ ] (partiel) calcul marge/prix existant, mais profit minimum et garde-fous ne sont pas
  encore présentés uniformément.

## 7. Jalons actifs

### P0-A — Référentiel unifié des listings existants

Objectif: API et CSV alimentent la même liste sans modifier eBay.

- [x] définir le contrat `DiscoveredListing` commun;
- [x] persister les annonces API découvertes au lieu de conserver uniquement
  un rapport d'audit;
- [x] faire converger les imports `ebayManualListings` vers ce contrat;
- [x] conserver shop, compte vendeur, marketplace, Item ID, SKU, titre, prix,
  quantité, modèle API et dates distantes;
- [x] classer chaque ligne `linked`, `untracked`, `conflict`, `ignored` ou
  `ended`;
- [x] ne créer aucune ligne `products` sans URL fournisseur valide;
- [x] exposer une API paginée avec recherche et filtres;
- [x] couvrir la réconciliation et l'idempotence par tests;
- [x] fournir un backfill idempotent des imports et audits déjà persistés.

Critère de sortie: un shop API et un shop NO API produisent la même réponse
Listings, sans écriture eBay.

### P0-B — Migration contrôlée NO API vers API

Objectif: connecter l'API sans republier les annonces ni provoquer de double
mise à jour.

- [x] persister un état de migration: `manual_csv`, `api_pending_oauth`,
  `reconciling`, `ready_for_cutover`, `api` ou `rollback_required`;
- [x] exiger un import Seller Hub récent comme baseline avant réconciliation;
- [x] connecter OAuth sans modifier le canal de mise à jour effectif;
- [x] lancer une découverte API read-only pour toutes les marketplaces suivies;
- [x] rapprocher strictement shop, marketplace et Item ID;
- [x] préserver source, marge, quantité par défaut, stratégie de stock et état
  de monitoring;
- [x] enregistrer le modèle distant `trading` ou `inventory` sans conversion;
- [x] placer dans Review les Item IDs absents, doublons et marketplaces
  incohérentes;
- [x] produire un rapport avant/après et un dry-run des changements attendus;
- [x] empêcher l'activation tant qu'un conflit bloquant subsiste;
- [x] effectuer une bascule transactionnelle du writer CSV vers le writer API;
- [x] limiter le premier run API à une annonce explicitement sélectionnée;
- [x] vérifier prix et quantité sur eBay avant d'élargir progressivement;
- [x] fournir un rollback documenté: désactiver API, attendre la fin du run,
  restaurer `manual_csv`, puis seulement reprendre les exports applicables;
- [ ] journaliser chaque transition et confirmation dans Activity.

Critère de sortie: un shop NO API existant passe en API sans nouvel Item ID,
sans republication, sans perte de source/règle et sans double writer.

### P0-C — Association source ↔ listing

Objectif: transformer explicitement une annonce non suivie en produit suivi.

- [x] réutiliser le lien persistant historique
  `listings.productId -> products.id`, la source fournisseur canonique restant
  portée par `products.url`;
- [x] rapprocher automatiquement un Item ID déjà connu via
  `listings.shopId + listings.ebayId`, puis retrouver sa référence interne via
  `products.reference`;
- [x] réconcilier immédiatement le référentiel Listings unifié après une
  modification du mapping historique, sans attendre la découverte API/CSV
  suivante;
- [x] proposer le `Custom Label` uniquement comme candidat vérifiable, affiché
  explicitement comme non associé et soumis à confirmation;
- [x] ajouter l'action extension « Associer à une annonce existante » avec
  aperçu source/Item ID, confirmation explicite et refus si la page change;
- [ ] autoriser la saisie contrôlée d'une URL fournisseur whitelistée;
- [x] empêcher doublons, associations entre vendeurs et associations ambiguës
  lors de la confirmation depuis l'interface Listings;
- [x] permettre `Ignorer`, `Changer la source`, `Mettre en pause` et reprendre
  depuis la fiche Listings, sans appel eBay implicite;
- [x] planifier un premier scraping ciblé après association ou changement de
  source, exposer son état dans Listings et réutiliser les retries CAPTCHA;
- [x] ne jamais activer implicitement les écritures eBay lors d'une association
  locale confirmée.

Critère de sortie: une annonce importée sans source peut être associée depuis
la fiche fournisseur ouverte, puis devient surveillable après confirmation.

Contrat existant à préserver:

- l'onglet `Produits` expose la référence et l'URL fournisseur canonique;
- le fournisseur est résolu par le mapping multi-fournisseur existant
  (`products.providerId`, `providers` et domaines `platforms`); aucune
  association P0-C ne doit dépendre d'Amazon ou d'un parseur particulier;
- l'onglet `Listing` associe cette référence à l'Item ID eBay et aux règles du
  shop (marge, quantité et mode de stock);
- `refreshProductsSheet` résout la référence vers `products.id`, puis écrit ou
  met à jour `listings(shopId, productId, ebayId, ...)`;
- `ebayDiscoveredListings.productId` est une projection de ce lien pour l'UI
  Listings et la découverte API/CSV, pas un second référentiel d'association;
- les futures actions UI/extension doivent utiliser les mêmes routines et
  mettre les deux onglets à jour sans modifier leurs signatures ni leurs
  formules.

### P0-D — Listings, Review et Activity minimaux

Objectif: rendre le moteur compréhensible sans multiplier les écrans.

- [x] construire la table Listings responsive conformément à
  `projects/seller_workspace/docs/ui-references/listings/`;
- [x] ajouter les filtres `Tous`, `Problèmes`, `Non suivis`;
- [x] afficher le détail source → annonce et permettre l'association explicite
  à un produit déjà présent dans le catalogue du shop;
- [x] créer une file Review commune aux brouillons et incidents conformément à
  `projects/seller_workspace/docs/ui-references/review/`;
- [x] créer un événement Activity normalisé avec avant/après et origine;
- [x] enregistrer import, association, publication, prix, stock et erreurs;
- [x] afficher Overview à partir des mêmes données, selon
  `projects/seller_workspace/docs/ui-references/overview/`;
- [x] isoler les annonces terminées ou absentes d'une découverte API réussie
  et les exclure des mises à jour API comme des exports CSV;
- [x] enrichir l'isolement depuis Trading API `GetItem` uniquement lorsque
  `SellingStatus.AdminEnded`, `ListingOnHold` ou les erreurs eBay dédiées
  confirment une violation; conserver `PolicyID` et `PolicyText` sans les
  déduire du titre, du GSheet ou d'une saisie opérateur;
- [x] construire Activity selon `projects/seller_workspace/docs/ui-references/activity/`, avec détail
  avant/après et informations techniques repliées;
- [ ] garder les réglages avancés hors de la navigation principale et suivre
  `projects/seller_workspace/docs/ui-references/settings/` pour leur regroupement.

Critère de sortie: un vendeur comprend l'état de son shop et ses actions à
effectuer sans ouvrir le GSheet ni lire les logs serveur.

### P0-E — Simplification de l'extension

Objectif: masquer la complexité lorsque le produit est prêt.

- [ ] aligner la vue nominale sur `projects/seller_workspace/docs/ui-references/extension/` et afficher
  coût, prix, profit, marketplace, promotion et quantité;
- [ ] remplacer les étapes techniques visibles par `Ready` ou une liste courte
  de points à revoir;
- [ ] conserver un mode développeur pour les prompts LLM manuels;
- [ ] conserver publication immédiate, validation et ouverture après publication;
- [x] intégrer la sélection d'une annonce non suivie pour l'association source
  et afficher la progression du premier contrôle fournisseur;
- [ ] vérifier que tous les réglages restent persistants par shop/marketplace.

Critère de sortie: le chemin nominal tient dans une vue; les détails sont
ouverts uniquement en cas de review.

### P0-F — Onboarding et Settings utilisables sans CLI

Objectif: rendre l'enrôlement et les réglages essentiels accessibles au
vendeur selon `projects/seller_workspace/docs/ui-references/onboarding/` et
`projects/seller_workspace/docs/ui-references/settings/`.

- [ ] proposer clairement `Nouveau shop` ou `Shop existant`;
- [x] proposer `Connecter eBay (API)` ou `Importer CSV (NO API)` sans mélanger
  les deux canaux;
- [x] afficher les marketplaces découvertes depuis l'état serveur;
- [x] permettre le choix de la marketplace par défaut parmi celles découvertes
  ou importées;
- [x] afficher une progression réelle de découverte/import et autoriser la
  navigation pendant le traitement;
- [ ] enregistrer quantité, marge/profit minimum, promotion et validation avant
  publication dans les contrats persistants existants;
- [ ] terminer par un récapitulatif du shop et l'installation de l'extension;
- [x] permettre ensuite de consulter connexion et marketplaces et de modifier
  les valeurs par défaut et le comportement de publication depuis Settings;
- [ ] permettre de modifier les protections et la compatibilité CSV depuis
  Settings après stabilisation de leurs contrats;
- [ ] garder les réglages techniques avancés repliés et documentés.

Critère de sortie: les shops 1 et 11 peuvent être enrôlés, compris et réglés
depuis l'interface sans commande CLI obligatoire pour le vendeur.

### P0-G — Authentification et sessions web

Objectif: protéger l'interface vendeur selon `projects/seller_workspace/docs/ui-references/auth/` sans
confondre session applicative, token de shop historique et OAuth eBay.

- [x] créer un compte utilisateur applicatif pouvant accéder à plusieurs shops;
- [x] stocker uniquement un hash de mot de passe et des sessions révocables;
- [x] exposer connexion, session courante et déconnexion;
- [x] protéger les endpoints existants Overview, Listings et Review par la
  session tout en conservant le Bearer token de l'extension;
- [x] limiter ces requêtes au shop autorisé pour cet utilisateur;
- [ ] appliquer la même protection aux futures vues Activity et Settings;
- [x] invalider immédiatement la session courante à la déconnexion;
- [x] ne jamais révoquer OAuth eBay ni désactiver un shop lors de la déconnexion;
- [ ] journaliser connexion réussie, échecs limités et déconnexion sans stocker
  de secret dans Activity;
- [x] couvrir cookie expiré/révoqué, mauvais mot de passe et accès inter-shop;
- [ ] rendre la déconnexion accessible depuis toutes les futures vues, au-delà
  du premier dashboard.

Critère de sortie: un utilisateur se connecte, n'accède qu'à ses shops et peut
se déconnecter depuis toute vue sans modifier l'état opérationnel eBay.

### Transition GSheet historique

Le GSheet reste disponible pendant le MVP uniquement pour consulter et
comparer l'historique. Les rafraîchissements existants peuvent continuer à
l'alimenter comme projection tant que cela est nécessaire à la transition,
mais:

- [ ] ne plus ajouter de bouton, endpoint, colonne, formule ou workflow GSheet;
- [ ] porter toutes les nouvelles actions dans l'interface web ou l'extension;
- [ ] rendre la base/API autoritaire pour les nouvelles fonctionnalités;
- [ ] identifier puis retirer progressivement les lectures GSheet encore
  utilisées comme entrée métier;
- [ ] conserver les exports CSV indépendants du GSheet;
- [ ] documenter le moment où le GSheet peut devenir strictement lecture seule,
  puis être retiré sans perte d'historique.

### P0-H — Fiabilité du pipeline de masse

Objectif: une erreur produit ne doit ni perdre un produit ni arrêter les autres
créations/régénérations.

- [x] persister jobs, items, tentatives, étapes, erreurs et `correlationId`;
- [x] réclamer atomiquement un item avec lease et heartbeat;
- [x] récupérer une lease expirée après redémarrage du worker;
- [x] empêcher deux workers de terminer le même item;
- [x] distinguer erreur produit et erreur globale bloquante;
- [x] borner les retries par type avec backoff, notamment les CAPTCHA;
- [x] continuer le lot après une erreur Amazon, VEVOR, AliExpress ou eBay liée
  au produit;
- [x] permettre la relance des `failed` / `needs_action` sans rejouer les succès;
- [x] exposer taux de succès et état KPI sans enregistrer les payloads sensibles
  dans le journal;
- [ ] mesurer un lot représentatif et confirmer un taux de succès `>= 97 %`;
- [ ] déclencher une alerte d'exploitation si le taux mesuré tombe sous `93 %`.

Contrat détaillé: `projects/seller_workspace/docs/EBAY_BULK_RELIABILITY.md`.

### P0-I — Enrôlement et sécurisation prix/stock du shop 11

Objectif: connecter le shop 11 à l'API eBay et monitorer ses 378 produits sans
qu'une panne fournisseur, un token expiré ou un CAPTCHA provoque une fausse
mise à jour.

- [ ] rendre AliExpress, AOSOM et TBTrade fail-safe avant toute activation;
- [ ] enrôler le shop 11 en API read-only et réconcilier toutes ses annonces;
- [ ] décider explicitement quels produits et fournisseurs sont conservés;
- [ ] atteindre 100 % de couverture monitorée ou d'exclusion justifiée;
- [ ] créer une extension Chrome de monitoring Amazon puis VEVOR;
- [ ] planifier côté serveur les vérifications de plus de 4 heures hors Amazon,
  et distribuer aux extensions jusqu'à 5 produits Amazon/VEVOR de plus de 2
  heures;
- [ ] aligner explicitement les contrôles produit AliExpress sur cette cadence
  de 4 heures, indépendamment du refresh de token toutes les 12 heures;
- [ ] envoyer chaque heure un état des produits de shops actifs non vérifiés
  depuis plus de 4 h 30;
- [ ] ingérer ses observations dans une file durable, idempotente et reprise
  après redémarrage avant la mise à jour SQLite;
- [ ] valider le dispositif en shadow mode, puis activer les écritures eBay par
  lots contrôlés.

Contrat détaillé: `projects/seller_workspace/docs/EBAY_SHOP_11_ENROLLMENT_ROADMAP.md`.

Critère de sortie: aucune donnée non confirmée ne modifie prix ou quantité,
toutes les annonces sont classées, et l'activation API est progressive et
réversible.

## 8. Protection du shop — P1

Le moteur de surveillance existe déjà en partie. Le jalon P1 le rend sûr et
visible:

- [ ] définir profit ou marge minimum par shop et marketplace;
- [ ] calculer le profit estimé avec prix source, livraison, promotion et frais
  connus, en affichant clairement ce qui reste estimatif;
- [ ] envoyer toute baisse sous le plancher dans Review;
- [ ] distinguer rupture confirmée, CAPTCHA et disponibilité incertaine;
- [ ] centraliser les retries et leur progression;
- [ ] appliquer automatiquement uniquement les changements autorisés;
- [ ] ajouter actions bulk raisonnables prix, quantité, pause et reprise;
- [ ] enregistrer chaque décision dans Activity;
- [ ] valider un cycle complet sur shop 1 puis shop 11 avant généralisation.

Critère de sortie: aucune hausse de coût, rupture ou erreur de synchronisation
ne peut provoquer silencieusement une vente à perte ou une quantité incorrecte.

## 9. Différenciation — P2

À démarrer seulement après stabilisation de P0 et P1:

- connecteur fournisseur privé par API, CSV, XML, feed ou SFTP;
- contrat `SourceAdapter` documenté pour les intégrations externes;
- plusieurs sources par SKU et source de secours;
- changement manuel puis automatique de fournisseur;
- règles de prix avancées: floor, ceiling, arrondi et buffers;
- audit détaillé et rollback local lorsque l'API distante le permet;
- données de marché eBay uniquement lorsque les API et droits le permettent.

Il n'y aura toujours pas d'écran Sources principal. Les connexions fournisseurs
seront dans `Settings > Integrations`; les sources produit resteront dans
Listings.

## 10. Fulfillment — P3

Hors MVP:

- commandes et exceptions;
- auto-order;
- synchronisation tracking;
- annulations, retours et remboursements;
- wallet ou balance;
- fulfillment managé.

Ces fonctions augmentent fortement les risques financiers, les données
personnelles traitées et le support nécessaire. Elles exigent un chantier et
des autorisations séparés.

## 11. Hors priorité

- marketplace interne de produits;
- product research, winning products ou ads spy;
- POD et branding;
- analytics avancées;
- équipes et permissions complexes;
- multi-marketplace hors eBay;
- auto-publication généralisée;
- migration immédiate de toutes les annonces Trading vers Inventory;
- variations avant stabilisation du produit simple.

## 12. Ordre d'exécution immédiat

1. P0-H: valider le pipeline de masse sur un lot représentatif et son alerte;
2. P0-A: référentiel unifié API/CSV;
3. P0-B: migration NO API vers API en dry-run, sans bascule;
4. P0-C: association d'une annonce non suivie depuis l'extension;
5. P0-G: authentification, contrôle inter-shop et déconnexion;
6. P0-D: endpoint Listings puis table minimale;
7. P0-D: Activity avant/après et Review minimale;
8. P0-F: onboarding et Settings selon les références UI;
9. P0-E: simplification du chemin nominal de l'extension;
10. pilote de bascule API limité à une annonce du shop 1;
11. P1: profit minimum et incidents de surveillance;
12. validation du shop 1 multi-marketplace;
13. pilote puis validation du shop 11 limité à EBAY_GB;
14. seulement ensuite, cadrage P2 BYO Supplier.

Chaque étape doit produire un commit logique, des tests ciblés puis une
validation de non-régression. Les cases ne sont cochées qu'après validation du
comportement, pas après création d'un squelette.

## 13. Définition de terminé du MVP

Le MVP est terminé lorsque:

- un shop API existant et un shop NO API existant affichent tous leurs listings;
- un shop NO API peut migrer vers API sans republier ni changer ses Item IDs;
- le canal CSV et le canal API ne peuvent pas écrire automatiquement en même
  temps pendant cette migration;
- aucune annonce existante n'est republiée pendant l'enrôlement;
- une annonce non suivie peut être liée à une source fournisseur autorisée;
- une nouvelle fiche fournisseur peut devenir un listing eBay après validation;
- prix, stock, profit estimé, marketplace et état sont visibles au même endroit;
- les changements autorisés passent par API ou CSV selon le mode du shop;
- toute décision humaine nécessaire apparaît dans Review;
- chaque import, association, publication et mise à jour apparaît dans Activity;
- CSV, Trading et Inventory restent routés correctement;
- le vendeur peut pauser le suivi sans supprimer son annonce ni sa source;
- les scénarios shop 1 et shop 11 sont validés sans régression de l'existant;
- les parcours onboarding, overview, listings, review, activity, settings et
  extension respectent les contrats de `projects/seller_workspace/docs/ui-references/README.md`;
- un utilisateur authentifié n'accède qu'à ses shops et peut se déconnecter
  sans révoquer OAuth eBay ni arrêter les traitements serveur;
- le GSheet ne reçoit aucune nouvelle fonctionnalité et peut être retiré après
  vérification de la migration de ses dernières entrées métier;
- chaque écran MVP couvre par tests son chemin nominal, son état vide, son
  erreur récupérable et ses confirmations sensibles.
