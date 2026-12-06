# Workflow de relecture et d’optimisation des annonces eBay

Dernière modification : 6 décembre 2026

## But et principe

Ce workflow optimise un catalogue eBay existant sans reconstruire les annonces. Il lit l’état live,
propose uniquement des différences sur le titre, la catégorie et les caractéristiques, fait relire
chaque proposition publiable par un **second agent IA**, puis applique les changements approuvés et
les relit depuis eBay. La description, les images, le prix, le stock et les politiques ne font jamais
partie du payload d’optimisation.

L’agent producteur actuel est ChatGPT Free piloté par l’extension Chrome. L’agent relecteur est un
agent distinct (Codex ou un autre modèle déclaré) qui ne reçoit qu’un dossier de décision compact.
Il n’y a pas de validation humaine dans le workflow cible. Le serveur reste l’autorité finale : une
approbation IA ne contourne jamais les validations déterministes.

## État des référentiels

Les quatre arbres de catégories sont complets dans SQLite et exportés dans
`exports/ebay-taxonomy-reference/` :

| Marketplace | Version | Catégories | Feuilles |
|---|---:|---:|---:|
| EBAY_FR | 120 | 12 036 | 10 674 |
| EBAY_DE | 135 | 17 051 | 14 917 |
| EBAY_GB (UK) | 125 | 15 993 | 14 209 |
| EBAY_US (COM) | 134 | 17 105 | 15 111 |

Les caractéristiques de catégories ne sont pas téléchargées massivement pour les quelque 62 000
catégories. Elles sont mises en cache à la demande pour les catégories utilisées ou proposées. Cela
évite des milliers d’appels API et une forte duplication des valeurs autorisées. Les pays d’origine
sont mutualisés par langue/marketplace dans les exports de référence.

## Séquence

1. **Synchronisation source eBay** : lecture paginée de GetSellerList et Inventory API, avec un
   nombre borné de GetItem de secours. La lecture est faite une seule fois puis regroupée localement.
2. **Instantané durable** : titre, catégorie, description HTML et caractéristiques sont compressés
   et dédupliqués par SHA-256. Une campagne ultérieure ne recopie pas un contenu inchangé.
3. **Découpage** : dix catégories par macro-lot par défaut. Une catégorie volumineuse est elle-même
   découpée en paquets de dix annonces par prompt.
4. **Présélection locale des catégories** : le titre, le premier titre fournisseur, la description
   textuelle et les valeurs des caractéristiques interrogent localement l’arbre complet de la
   marketplace. La catégorie actuelle, ses voisines et les meilleures branches produisent au plus
   vingt catégories feuilles avec score et termes concordants. Ces feuilles sont factorisées en
   un arbre de navigation : l’agent parcourt les niveaux depuis les branches supérieures, peut
   revenir en arrière et ne peut sélectionner qu’un identifiant présent sur une feuille visitée.
   Cette représentation évite de répéter les chemins complets et ne crée aucun appel GPT
   supplémentaire. Il s’agit du mode actuel : le retour arrière reste limité aux vingt feuilles
   présélectionnées. Aucun appel eBay `getCategorySuggestions` n’est effectué par annonce.
5. **Analyse IA** : chaque paquet est loué à un seul agent. Le lease expiré rend automatiquement le
   paquet disponible. Le progrès est durable et reprend au paquet précis après une interruption.
6. **Validation serveur** : titre, catégorie feuille, politique chauffage, caractéristiques
   obligatoires, types et valeurs autorisées doivent être validés de manière déterministe.
   Une catégorie choisie hors des vingt candidats calculés par le serveur est rejetée avant même le
   second passage, puis contrôlée à nouveau lors du dépôt final.
7. **Contre-relecture IA** : un second agent indépendant approuve, corrige ou rejette chaque
   proposition. Les propositions déjà bloquées par le serveur reçoivent normalement un rejet IA
   compact et sont toujours exclues de la file publiable. Aucune écriture eBay n’est effectuée
   pendant cette phase.
8. **Application eBay** : seules les propositions approuvées par l’agent relecteur sont publiées. Le hash de la source est
   revérifié juste avant l’appel ; une annonce modifiée entre-temps est bloquée et doit être relue.
9. **Contrôle final** : relire l’annonce eBay, enregistrer le résultat et terminer la campagne.

## Cycle de vie du catalogue et campagnes incrémentales

### Comportement actuellement implémenté

Une campagne est une photographie immuable du shop au moment de sa création. Ajouter une annonce
pendant son exécution ne modifie donc ni ses paquets, ni son dénominateur, ni les hashes déjà relus.
Cela garantit une reprise déterministe et évite qu’une extension voie une file différente d’une
autre. Le nouvel ajout reste publiable et exploitable normalement sur eBay, mais il n’entre pas dans
la campagne active.

Le bouton **Démarrer / rejoindre** rejoint toujours la campagne active. Une nouvelle synchronisation
eBay et une nouvelle campagne ne sont créées que lorsqu’aucune campagne du shop n’est dans un état
actif (`queued`, `running`, `review` ou `applying`). La campagne suivante est désormais
**incrémentale** par défaut et sélectionne uniquement ce qui mérite réellement une revue, dans cet
ordre :

1. annonces actives jamais analysées, notamment les nouveaux produits ;
2. annonces dont le hash source a changé depuis leur dernière décision terminale ;
3. annonces précédemment bloquées ou en échec devenues retraitables après une évolution du prompt,
   du validateur, de la taxonomy ou d’une règle métier ;
4. annonces arrivées à leur échéance de relecture périodique, six mois par défaut ;
5. annonces inchangées et encore à jour : exclues de la campagne.

À priorité égale, les annonces sont regroupées par marketplace et catégorie afin de conserver des
prompts homogènes et de ne transmettre les définitions d’aspects qu’une fois. Les nouveaux produits
sont donc prioritaires sans casser la factorisation par catégorie.

Le `0 %` porte sur le périmètre sélectionné : après trois ajouts, une campagne peut commencer à
`0/3` et non à `0/1 574`. Les compteurs de sélection sont enregistrés avec la campagne et exposés
par l’API et l’extension. Il reste à afficher séparément et en permanence :

- la progression de la campagne incrémentale courante ;
- la couverture globale du shop (`à jour`, `nouveau`, `modifié`, `périmé`, `bloqué`) ;
- la date de la dernière synchronisation eBay et celle de la dernière revue réussie.

Une campagne complète reste disponible explicitement avec `mode=full` pour un changement majeur de
règles ou un audit exceptionnel. Elle seule repart volontairement sur l’ensemble du catalogue. Une
simple reprise, un redémarrage du service, une mise à jour de l’extension ou l’ajout d’un produit ne
remet jamais les paquets déjà relus de la campagne active à zéro.

## Navigation dans les catégories

### Mode actuel

Le serveur recherche localement vingt catégories feuilles, factorise leurs chemins sous forme
d’arbre, puis les fournit au premier passage ChatGPT. L’agent doit partir d’un niveau supérieur,
descendre dans les enfants présentés et revenir en arrière si la branche devient incohérente. La
catégorie actuelle est toujours incluse et reste la décision par défaut lorsqu’aucune feuille n’est
démontrablement meilleure.

Ce mode est compact et économique en tokens, mais une feuille absente de la présélection ne peut pas
être choisie. Les améliorations lexicales v9 réduisent ce risque sans le supprimer complètement.

### Mode cible : navigation progressive sans branche fermée

Pour une catégorie incertaine ou lorsqu’un changement est envisagé, la sélection devra fonctionner
comme un explorateur d’arbre local :

1. Le serveur présente les catégories de **niveau 1** de la marketplace, avec la branche actuelle
   identifiée. Aucun identifiant ne vient de la mémoire du LLM.
2. L’agent répond par une action structurée : `DESCEND`, `BACK`, `KEEP_CURRENT` ou `SELECT_LEAF`.
   Avec `DESCEND`, il indique la branche principale et peut conserver des branches alternatives
   ordonnées.
3. Le serveur présente uniquement les enfants directs de la branche choisie. La pile des parents,
   les alternatives non explorées et le chemin de la catégorie actuelle restent disponibles.
4. Si les enfants ne correspondent plus au produit, `BACK` remonte d’un niveau puis permet de
   visiter une alternative. Une branche non choisie n’est donc pas supprimée de l’état de
   navigation.
5. Si un niveau contient trop d’enfants pour un prompt compact, ils sont paginés avec une action
   `MORE`. La pagination ne constitue jamais une exclusion : tous les enfants restent accessibles.
6. La navigation continue jusqu’à `SELECT_LEAF`. Le serveur refuse un nœud non-feuille, un identifiant
   hors de l’arbre local ou une feuille incompatible avec les garde-fous métier.
7. La feuille retenue est comparée une dernière fois à la catégorie actuelle. Sans gain de précision
   étayé par le titre ou la description fournisseur, `KEEP_CURRENT` est imposé.
8. Les définitions d’aspects ne sont chargées qu’après cette décision finale de catégorie.

Le chemin parcouru doit être journalisé (`nœud`, `action`, `alternatives`, `retour arrière`, `feuille`)
afin que l’agent relecteur comprenne la décision sans recevoir l’arbre complet.

Pour limiter les tokens, le mode actuel reste le chemin rapide lorsque la catégorie actuelle est
cohérente ou qu’une feuille locale domine clairement. La navigation progressive est déclenchée pour
les cas ambigus, les changements de branche de niveau 1 et les changements rejetés par un garde-fou.
Elle exploite exclusivement le référentiel SQLite déjà présent et ne déclenche aucun appel Taxonomy
eBay par annonce.

## Traçabilité

Chaque campagne conserve le shop interne, le modèle déclaré, la version du prompt, la date de
synchronisation et l’avancement. Chaque annonce conserve le hash de l’état avant, les seules
différences proposées, la validation, le modèle réellement utilisé, la date de relecture, la date
d’approbation et la date d’application.

Chaque interaction ChatGPT conserve également, avant même l’ouverture de l’onglet :

- le lot, la phase (`category_title` ou `aspects`) et l’identité stable de l’extension ;
- le prompt exact envoyé ;
- la réponse brute finale et le JSON extrait ;
- chaque réponse intermédiaire invalide, son erreur et le prompt de réparation envoyé ;
- les dates de début/fin, la durée, le nombre de relances et l’erreur finale éventuelle.

Les prompts et réponses sont compressés avec zlib et dédupliqués par SHA-256. Les données brutes
d’interaction sont conservées 183 jours, puis la création d’une nouvelle campagne supprime les
interactions expirées et leurs documents devenus orphelins. Les propositions finales et leurs
validations restent dans l’historique de campagne.

Le lot de contre-relecture devra en plus conserver le modèle relecteur, sa version de prompt, le
hash exact de la proposition relue, la décision (`approve`, `correct`, `reject`), un code motif
court, la correction éventuelle et la date. Le modèle producteur et le modèle relecteur ne doivent
jamais être confondus dans les traces.

Si ChatGPT Web ne révèle pas le modèle exact, enregistrer littéralement
`ChatGPT Free (modèle non exposé)` au lieu d’inventer un nom de modèle.

## Périmètre d’écriture strict

Ce workflow ne peut modifier que `title`, `categoryId` et `aspects`. La description HTML peut être
lue comme preuve pendant l’analyse, mais elle est en lecture seule et ne doit jamais être envoyée
dans le payload de mise à jour. Images, prix, stock, livraison, retours, publicité et politiques sont
également hors périmètre. Une proposition contenant un autre champ est rejetée par le serveur avant
approbation, puis contrôlée une seconde fois au moment de prendre le travail d’application.

## Commande de synchronisation

Synchroniser uniquement le shop 1 :

```bash
projects/infra/.venv/bin/python \
  projects/seller_workspace/scripts/sync_ebay_listing_optimization.py 1
```

Synchroniser puis créer la campagne en lots de dix catégories et dix annonces par prompt :

```bash
projects/infra/.venv/bin/python \
  projects/seller_workspace/scripts/sync_ebay_listing_optimization.py 1 \
  --start-campaign \
  --model-name "ChatGPT Free (modèle non exposé)" \
  --categories-per-lot 10 \
  --listings-per-prompt 10
```

La commande abandonne sans persister si les lectures groupées laisseraient plus de 25 appels
GetItem individuels. Cette limite empêche une synchronisation lente ou accidentellement massive.

## API de travail partagé

Les endpoints utilisent le `shopId` et le Bearer token de l’extension :

- `GET /api/ebay/listing-optimization-campaign?shopId=…` : dernière campagne et progrès global ;
- `GET /api/ebay/listing-optimization-campaigns/{id}?shopId=…` : détail d’une campagne ;
- `POST /api/ebay/listing-optimization-campaigns/{id}/claim-analysis` : louer le prochain paquet ;
- `POST /api/ebay/listing-optimization-campaigns/{id}/aspect-prompt` : construire le second passage
  avec les seuls champs des catégories retenues ;
- `POST /api/ebay/listing-optimization-campaigns/{id}/submit-analysis` : rendre toutes les réponses du
  paquet. Le serveur recalcule la validation et ignore les déclarations de validité du LLM ;
- `POST /api/ebay/listing-optimization-campaigns/{id}/release-analysis` : rendre immédiatement un
  paquet après un échec au lieu d’attendre l’expiration du lease ;
- `GET /api/ebay/listing-optimization-campaigns/{id}/proposals` : relecture paginée des différences ;
- `POST /api/ebay/listing-optimization-campaigns/{id}/audit-start` : journaliser le prompt avant
  l’appel ChatGPT ;
- `POST /api/ebay/listing-optimization-campaigns/{id}/audit-complete` : journaliser la réponse,
  les tentatives invalides, la durée et le résultat ;
- `GET /api/ebay/listing-optimization-campaigns/{id}/interactions` : relire les échanges complets
  pour évaluer la qualité du modèle ;
- `POST /api/ebay/listing-optimization-campaigns/{id}/approve` et `/reject` : primitives actuelles
  de changement d’état. Elles ne constituent pas encore une preuve de contre-relecture IA et ne
  doivent pas être utilisées pour une publication autonome avant le lot 2 de la roadmap.

## Extension Chrome

La section **Audit et optimisation du catalogue** de W3Line eBay Listing Capture synchronise le
shop connecté, rejoint la campagne serveur partagée et traite les paquets disponibles. Plusieurs
extensions peuvent travailler en parallèle : un lease exclusif attribue chaque paquet à une seule
machine. Chaque paquet contient une seule marketplace et une seule catégorie eBay actuelle.

ChatGPT est appelé en deux passages dans le même onglet : titre/catégorie, puis caractéristiques de
la catégorie retenue. Cela évite de charger les référentiels inutiles et réduit la taille des
prompts. La file, le modèle déclaré et l’avancement sont conservés côté serveur. En cas d’arrêt, la
reprise repart du premier paquet non relu, sans refaire les paquets validés.

Chaque passage contrôle aussi la couverture sémantique du lot : tous les `ebayId` réclamés doivent
être présents exactement une fois et dans l’ordre attendu. Un JSON syntaxiquement valide mais
incomplet ou dupliqué déclenche jusqu’à quatre corrections dans la conversation courante au lieu
d’arrêter la campagne entière.

Quand l’analyse est terminée, l’extension affiche les propositions et leurs erreurs bloquantes.
L’ancienne approbation manuelle n’est pas le workflow cible. La contre-relecture IA et le worker
d’écriture contrôlée restent les lots suivants ; aucun bouton actuel ne doit être interprété comme
une autorisation de publication globale.

L’état de campagne affiche aussi le nombre d’interactions GPT terminées, en erreur ou encore en
cours. Deux interactions réussies sont normalement attendues par paquet relu.

## Export pour revue qualitative

Exporter toute une campagne, avec les sources, propositions, validations, prompts, réponses brutes
et tentatives intermédiaires :

```bash
projects/infra/.venv/bin/python \
  projects/seller_workspace/scripts/export_ebay_listing_optimization_audit.py CAMPAGNE_ID
```

Le fichier JSON est créé dans `projects/seller_workspace/exports/`. Il permet de comparer la réponse
de GPT Free aux candidats Taxonomy, aux données source et à la validation serveur sans interroger à
nouveau eBay ou ChatGPT.

L’application vers eBay n’est volontairement pas exposée par ces endpoints d’extension. Le worker
d’écriture doit relire l’annonce live, vérifier le hash/source, appliquer seulement les champs
approuvés, relire eBay et enregistrer le résultat. Cette dernière intégration est le lot suivant.

## Roadmap de passation

Les cases cochées décrivent le code ou les données déjà disponibles. Les cases non cochées sont des
travaux restant à réaliser ; une commande marquée **cible** n’existe donc pas encore.

### Lot 1 — Socle d’analyse et qualité des propositions

- [x] Référentiels complets des catégories feuilles FR, DE, UK et US, interrogés localement.
- [x] Chargement à la demande et cache des définitions d’aspects ; aucune collecte massive des
  aspects des 62 000 catégories.
- [x] Synchronisation paginée des annonces live, instantanés zlib dédupliqués par SHA-256 et source
  immuable par campagne.
- [x] Campagne durable par marketplace/catégorie, paquets loués, reprise précise et travail parallèle
  par plusieurs extensions.
- [x] Deux passages ChatGPT : titre/catégorie, puis uniquement les aspects de la catégorie retenue.
- [x] Navigation locale compacte dans vingt feuilles candidates, avec chemins hiérarchiques et
  retour arrière à l’intérieur de cette sélection ; aucune suggestion eBay par annonce.
- [x] Prompt v10 : préservation des mesures/matériaux utiles, titre factuel 70–80 caractères,
  catégorie feuille et interdiction de déplacer un produit motorisé vers les outils à main.
- [x] Rappel lexical renforcé pour les singuliers/pluriels et les cas métier contrôlés, notamment
  `Mauernutfräse` vers `Betonsägen` et `Heißluftpistole` vers `Heißluftpistolen`.
- [x] Garde serveur motorisé/outils à main avec distinction entre un outil alimenté et une simple
  mention de « câble de batterie » ; les trois pinces à sertir manuelles ne sont plus bloquées.
- [x] Exception chauffage : catégorie imposée et vocabulaire véhicule interdit, sans assimiler les
  distributeurs d’eau chaude aux chauffages concernés.
- [x] Validation déterministe des titres, catégories, aspects requis, cardinalités, valeurs permises,
  unités commerciales et champs interdits.
- [x] Description HTML strictement en lecture seule dans l’analyse et dans le contrat de changement.
- [x] Journal complet et export JSON des prompts/réponses pour audit qualité.
- [x] Extension `0.13.186` : un second passage sans modification d’aspect est accepté, les changements
  titre/catégorie du premier passage sont fusionnés côté extension et un JSON valide ne boucle plus
  jusqu’au timeout parce que `aspects` est absent. Elle affiche également le périmètre incrémental
  et gère explicitement le cas « catalogue à jour » sans lancer de worker.
- [x] Garde des dimensions composées corrigé : `4,48x1,97x1,97 m` et
  `4,48 x 1,97 x 1,97 m` sont équivalents et une décimale n’est plus lue comme `97 m`.
- [x] Prompt aspects renforcé : le matériau d’un composant isolé n’est pas le matériau du produit et
  la référence propre du produit n’est pas une compatibilité de modèle.
- [x] Campagne 1 migrée sans remise à zéro vers
  `listing-optimization-v10-incremental-scope`, tout en conservant `mode=full` puisqu’elle avait été
  créée avant le planificateur incrémental. Instantané au 6 décembre à 07:41 : 110/582 paquets,
  185 propositions, 105 inchangées et 1 281 annonces encore en attente. Aucun paquet n’était loué ;
  les dix dernières interactions contrôlées avaient toutes abouti.
- [ ] Redémarrer `project-flask.service` et recharger l’extension `0.13.186` pour charger les derniers
  correctifs ; la campagne 1 et ses paquets relus restent inchangés.
- [ ] Laisser tourner une campagne longue et contrôler un échantillon à chaque nouveau groupe de
  50 propositions, en priorité les changements de catégorie.
- [ ] Ajouter une routine persistante de revalidation de campagne afin de rejouer les règles serveur
  après chaque évolution sans script ponctuel.
- [ ] Ajouter des synonymes métier seulement à partir d’erreurs observées et testées ; ne pas créer
  un dictionnaire général non auditable.
- [ ] Implémenter le mode ambigu de navigation progressive décrit plus haut : niveau 1, enfants
  directs, `DESCEND/BACK/MORE/KEEP_CURRENT/SELECT_LEAF`, sans limite silencieuse de candidats.
- [ ] Persister la pile, les alternatives et les nœuds visités par annonce afin qu’une interruption
  reprenne au niveau exact et qu’une autre extension puisse poursuivre le même parcours.
- [ ] Déclencher ce mode uniquement quand le chemin rapide est incertain, change de branche majeure
  ou rencontre un garde-fou ; mutualiser une navigation validée entre produits réellement
  homogènes de la même catégorie pour économiser les tokens.
- [ ] Tester les retours arrière, la pagination complète des enfants, le maintien permanent de la
  catégorie actuelle et le refus des identifiants inventés ou non-feuilles.

### Lot 1B — Planification incrémentale et priorité aux nouveaux produits

- [x] Une campagne existante conserve déjà un instantané immuable et dédupliqué par hash ; un ajout
  au shop ne peut ni modifier ses paquets ni remettre son avancement à zéro.
- [x] Le démarrage rejoint déjà une campagne active au lieu d’en créer une seconde par erreur.
- [x] Introduire un état de revue durable par `(shopId, ebayId)` ou une vue indexée équivalente :
  dernier `sourceHash` terminal, campagne/item d’origine, statut terminal, date de revue, version du
  prompt et décision. L’implémentation dérive cet état de l’historique terminal indexé sans dupliquer
  une table d’état mutable ; les versions taxonomy/règles restent à enrichir.
- [x] Ajouter `mode=incremental|full` à la campagne. `incremental` devient le défaut ; `full` exige
  une demande explicite et ne doit jamais être déclenché par un simple redémarrage.
- [x] Construire le plan incrémental après la synchronisation eBay en comparant chaque annonce active
  à son dernier état terminal. Classer chaque ligne `NEW`, `CHANGED`, `RETRYABLE`, `STALE` ou
  `UP_TO_DATE`, avec un code motif audit-able.
- [x] Définir quatre empreintes normalisées : titre, catégorie, aspects et texte utile extrait de la
  description. Les changements purement visuels du HTML, l’ordre des aspects, le prix, le stock, la
  publicité et les politiques ne déclenchent pas une nouvelle analyse.
- [x] Après une publication, comparer la source suivante à l’état final attendu
  (`source avant + changements appliqués`) et non au seul snapshot avant ; une optimisation publiée
  ne se reclasse donc pas immédiatement comme modification externe.
- [x] Prioriser `NEW`, puis `CHANGED`, `RETRYABLE`, `STALE`. À l’intérieur d’une priorité, regrouper
  par marketplace/catégorie et découper selon le poids du prompt afin de préserver la factorisation.
- [x] Ne pas recopier une annonce `UP_TO_DATE` dans les items de la nouvelle campagne. Conserver son
  historique et la compter dans la couverture globale du shop.
- [x] Ne jamais intégrer un ajout dans une campagne déjà créée. Le prendre comme `NEW` en tête de la
  prochaine campagne incrémentale après clôture de la campagne active. L’affichage explicite
  « nouveau en attente » pendant la campagne active reste à ajouter.
- [x] Marquer un nouveau listing `COMPACT_REVIEW` : la consigne vérifie la capture récente et interdit
  les réécritures sans défaut concret. Marquer une source modifiée `TARGETED_ANALYSIS` et transmettre
  les seules portées modifiées (`title`, `category`, `aspects`, `evidence`) aux deux prompts.
- [ ] Ajouter une véritable contre-relecture indépendante ultra-compacte des nouveaux produits ; le
  mode actuel réduit le contexte mais utilise encore l’agent producteur ChatGPT de l’extension.
- [ ] Exposer dans l’API et l’extension deux progressions distinctes : campagne courante `x/N` et
  couverture shop (`nouveaux`, `modifiés`, `périmés`, `bloqués`, `à jour`). Les compteurs de sélection
  de la campagne sont déjà exposés ; il reste la couverture live hors campagne.
- [ ] Afficher avant création le plan calculé dans l’extension. Le CLI `--plan` et la réponse API
  fournissent déjà les compteurs ; une campagne vide répond déjà « catalogue à jour » sans créer de
  lots ni ouvrir ChatGPT.
- [x] Prévoir une échéance configurable, 183 jours par défaut, et un quota de 100 annonces périmées
  par campagne. Le surplus est compté `STALE_DEFERRED`, ce qui répartit la revue dans le temps.
- [ ] Lors d’une évolution de prompt/règle/taxonomy, sélectionner seulement les annonces concernées
  par la version ou le garde-fou modifié lorsque ce périmètre est calculable. Les propositions
  invalides dont la version de prompt change sont déjà `RETRYABLE` ; le ciblage métier fin reste à
  implémenter.
- [x] Ajouter les index nécessaires au calcul par shop/historique et garantir que le plan est
  construit localement après une seule synchronisation groupée eBay, sans appel API par annonce.
- [x] Tester : ajout après clôture, annonce modifiée, annonce inchangée, HTML seulement reformaté,
  résultat appliqué utilisé comme nouveau baseline, revue échue, quota des périmés, campagne vide,
  mode complet explicite, ordre de priorité et métadonnées de claim.
- [x] Utiliser directement l’historique terminal de la campagne 1 comme backfill : après sa clôture,
  la première campagne incrémentale réutilisera automatiquement ses lignes `unchanged`, `rejected`,
  `applied` et `failed` au lieu de repartir sur tout le shop.
- [ ] Tester explicitement l’ajout pendant une campagne active et l’affichage du compteur d’attente,
  puis la reprise multi-extension de la campagne incrémentale sans doublon.

### Lot 2 — Contre-relecture par un agent IA, sans validation humaine

- [ ] Ajouter une table append-only `ebayListingOptimizationReviewEvents` avec : campagne, annonce,
  hash source, hash proposition, agent/modèle, version du prompt, décision, motif, correction JSON,
  dates et statut. Une décision devient invalide si l’un des deux hashes change.
- [ ] Remplacer la notion d’« approbation humaine » dans le service par une approbation attestée :
  `approve_proposals` doit exiger un événement IA valide et non seulement une liste d’identifiants.
- [ ] Construire un export de relecture compact, regroupé par marketplace et catégorie cible.
- [ ] Créer un prompt relecteur indépendant du prompt producteur. Le relecteur reçoit le titre et la
  catégorie avant/après, seulement les aspects modifiés, les extraits de preuve utiles, le chemin de
  catégorie, le résumé des actions de navigation et les alertes serveur. Il ne reçoit ni HTML
  complet, ni listes de pays, ni prompts bruts.
- [ ] Exiger une réponse JSON minimale par annonce :
  `{"id":"…","d":"A|C|R","r":"CODE","c":{…}}`, où `A` approuve, `C` corrige et `R` rejette.
- [ ] Après une correction `C`, canonicaliser puis rejouer toutes les validations déterministes. Une
  correction invalide est rejetée ; elle n’est jamais auto-approuvée par simple parsing.
- [ ] Écarter les lignes `unchanged`, qui ne sont pas des demandes de changement. Envoyer les
  propositions bloquées dans un lot ultra-compact (identifiant, changements et codes d’erreur) afin
  que le second agent acte leur rejet. Toute demande de changement reçoit donc une décision IA ;
  aucune approbation ou aucun rejet n’est seulement implicite.
- [ ] Grouper les dossiers partageant marketplace et catégorie pour envoyer une seule fois le chemin
  et les définitions communes. Limiter par poids JSON et non par un nombre arbitraire d’annonces.
- [ ] Ajouter leases/reprise à la file de revue, comme pour l’analyse ChatGPT, afin que Codex ou
  plusieurs agents puissent travailler sans collision.
- [ ] Exposer les compteurs `à relire / approuvées / corrigées / rejetées / bloquées` et permettre
  l’export des décisions pour audit.
- [ ] Tester qu’un agent producteur ne peut pas approuver sa propre sortie avec la même identité de
  session, et que description/prix/stock/images restent impossibles à introduire par correction.

#### Budget de tokens de la contre-relecture

L’ordre de réduction est obligatoire : validation déterministe, suppression des no-op, regroupement
par catégorie, puis appel IA. Le dossier compact doit contenir des **différences**, jamais l’annonce
complète. Les valeurs autorisées ne sont incluses que pour un aspect effectivement modifié et
seulement si elles sont courtes ; sinon le serveur valide localement. Un verdict n’explique pas le
produit : il renvoie un code motif stable (`OK`, `TITLE_LOSS`, `WRONG_CATEGORY`, `UNPROVEN_ASPECT`,
etc.). Le HTML ou l’échange ChatGPT d’origine n’est chargé qu’en seconde passe si le relecteur répond
`NEED_EVIDENCE`. Cette stratégie doit permettre la majorité des décisions en un seul passage court.

### Lot 3 — Publication contrôlée eBay

- [x] États et leases d’application déjà présents : `approved`, `applying`, `applied`, `failed`,
  `claim_application_item` et `complete_application_item`.
- [x] Détection de dérive : le hash de la source synchronisée doit encore correspondre au hash relu.
- [ ] Développer un adaptateur d’écriture **sparse** pour Trading et Inventory. Il envoie seulement
  Title, PrimaryCategory et ItemSpecifics nécessaires. Ne pas réutiliser
  `revise_fixed_price_content`, car cette méthode inclut Description et PictureDetails.
- [ ] Revalider catégorie/aspects juste avant chaque appel, puis relire l’annonce live immédiatement
  après et comparer champ par champ.
- [ ] Historiser avant/après, requête logique, réponse eBay, warnings, modèle relecteur et hash de
  décision. Ne jamais journaliser de token OAuth.
- [ ] Ajouter reprise bornée sur erreurs transitoires, arrêt global sur erreur d’authentification ou
  erreur de contrat, et aucune boucle sur erreur métier permanente.
- [ ] Lancer d’abord un dry-run, puis un pilote de 5 annonces représentatives (titre seul, aspects
  seuls, catégorie + aspects), contrôler sur eBay, puis étendre par lots.
- [ ] Afficher un compteur d’application séparé `0/N → N/N`. La publication ne recommence pas
  l’analyse à 0 % ; elle ne traite que les propositions approuvées par l’agent IA.

### Lot 4 — Exploitation et clôture

- [ ] Resynchroniser le shop juste avant la contre-relecture finale et marquer en dérive les sources
  modifiées depuis l’analyse.
- [ ] Rejouer la revalidation v9 sur toute la campagne et résoudre les erreurs bloquantes.
- [ ] Faire exécuter la contre-relecture IA compacte jusqu’à zéro dossier publiable non relu.
- [ ] Effectuer dry-run, pilote, puis publication graduelle avec contrôle des quotas eBay.
- [ ] Exporter l’audit final avant/après et vérifier que zéro description, image, prix ou stock n’a
  changé.
- [ ] Clôturer la campagne seulement quand chaque annonce est `unchanged`, `rejected`, `applied` ou
  explicitement `failed` avec motif exploitable.

## Commandes d’exploitation et de passation

Les commandes suivantes sont exécutables depuis `/home/frederic/project`.

Charger le correctif serveur :

```bash
sudo systemctl restart project-flask.service
sudo systemctl status project-flask.service --no-pager
```

Voir l’avancement exact de la campagne 1 sans appel réseau :

```bash
watch -n 10 'sqlite3 -header -column projects/seller_workspace/data/database.db "
SELECT
 (SELECT COUNT(*) FROM ebayListingOptimizationBatches WHERE campaignId=1 AND status=\"reviewed\") AS paquets_relus,
 (SELECT COUNT(*) FROM ebayListingOptimizationBatches WHERE campaignId=1) AS paquets_total,
 (SELECT COUNT(*) FROM ebayListingOptimizationItems WHERE campaignId=1 AND status=\"pending\") AS annonces_restantes,
 (SELECT COUNT(*) FROM ebayListingOptimizationItems WHERE campaignId=1 AND status=\"proposed\") AS propositions,
 (SELECT COUNT(*) FROM ebayListingOptimizationItems WHERE campaignId=1 AND status=\"unchanged\") AS inchangees;"'
```

Exporter l’audit complet de la campagne pour un agent de diagnostic :

```bash
projects/infra/.venv/bin/python \
  projects/seller_workspace/scripts/export_ebay_listing_optimization_audit.py 1
```

Créer une **nouvelle** campagne après clôture de la campagne active :

```bash
projects/infra/.venv/bin/python \
  projects/seller_workspace/scripts/sync_ebay_listing_optimization.py SHOP_ID \
  --start-campaign \
  --model-name "ChatGPT Free (modèle non exposé)" \
  --prompt-version "listing-optimization-v10-incremental-scope" \
  --categories-per-lot 10 \
  --listings-per-prompt 10
```

Cette commande utilise maintenant le planificateur incrémental par défaut. Ajouter `--mode full`
uniquement pour un audit global intentionnel.

Commandes incrémentales désormais disponibles après clôture de la campagne active :

```bash
# Prévisualiser le prochain périmètre incrémental sans créer de campagne ni appeler ChatGPT.
projects/infra/.venv/bin/python projects/seller_workspace/scripts/sync_ebay_listing_optimization.py SHOP_ID \
  --plan --mode incremental --stale-after-days 183 --stale-limit 100

# Créer la campagne incrémentale : nouveaux produits d’abord, puis modifiés/à reprendre/périmés.
projects/infra/.venv/bin/python projects/seller_workspace/scripts/sync_ebay_listing_optimization.py SHOP_ID \
  --start-campaign --mode incremental \
  --model-name "ChatGPT Free (modèle non exposé)" \
  --categories-per-lot 10 --listings-per-prompt 10 \
  --stale-after-days 183 --stale-limit 100

# Audit complet exceptionnel ; doit rester une intention explicite.
projects/infra/.venv/bin/python projects/seller_workspace/scripts/sync_ebay_listing_optimization.py SHOP_ID \
  --start-campaign --mode full \
  --model-name "ChatGPT Free (modèle non exposé)"
```

La prévisualisation effectue la synchronisation groupée eBay, mais aucun appel ChatGPT et aucune
écriture d’annonce. Elle refuse de remplacer la source lorsqu’une campagne est encore active.

Commandes **cibles à implémenter au lot 2/3** ; elles documentent le contrat attendu mais ne doivent
pas être lancées avant la présence des scripts et de leurs tests :

```bash
# Recalcul déterministe de toutes les validations, sans LLM ni eBay.
projects/infra/.venv/bin/python projects/seller_workspace/scripts/revalidate_ebay_listing_optimization.py CAMPAIGN_ID

# Construire les dossiers compacts, puis faire relire les propositions valides par un agent déclaré.
projects/infra/.venv/bin/python projects/seller_workspace/scripts/review_ebay_listing_optimization.py CAMPAIGN_ID \
  --reviewer "Codex/MODELE_EXACT" --dry-run

# Simuler les payloads sparse et vérifier la dérive, sans écriture.
projects/infra/.venv/bin/python projects/seller_workspace/scripts/apply_ebay_listing_optimization.py CAMPAIGN_ID \
  --dry-run

# Pilote explicite ; l’absence de --pilot ne doit jamais signifier « tout publier ».
projects/infra/.venv/bin/python projects/seller_workspace/scripts/apply_ebay_listing_optimization.py CAMPAIGN_ID \
  --pilot 5
```

### Consignes de reprise pour un autre agent

1. Lire ce document, puis vérifier `git status` sans supprimer les modifications existantes.
2. Considérer la campagne 1 comme une donnée d’exploitation : ne pas la recréer et ne pas remettre
   ses paquets relus en attente.
3. Ne pas injecter les nouveaux produits dans la campagne 1. À sa clôture, son historique terminal
   servira automatiquement de baseline et sa campagne successeur sera incrémentale ; vérifier son
   plan avec `--plan` avant de la créer.
4. Exécuter les tests ciblés avec `--no-cov` pendant l’itération ; lancer ensuite la suite adaptée au
   lot modifié.
5. Ne jamais appeler eBay pendant un test de prompt, une revalidation ou une contre-relecture.
6. Ne jamais ajouter `description`, `imageUrls`, prix ou quantité à un contrat de proposition ou à un
   payload sparse.
7. Avant toute première écriture réelle, montrer le dry-run et les cinq identifiants du pilote, puis
   vérifier leur état relu sur eBay.

## Historique

- 4 décembre 2026 : arbres FR, DE, UK et US complets ; stockage source compressé/dédupliqué ;
  campagnes persistantes, macro-lots, chunks, leases, reprise, attribution modèle/prompt, séparation
  analyse/approbation/application et garde-fou contre la dérive de source.
- 4 décembre 2026 : intégration à l’extension, orchestration ChatGPT en deux passages, travail
  parallèle multi-extension, libération immédiate des lots en erreur et interface de relecture.
- 5 décembre 2026 : audit complet des interactions GPT, conservation des réponses mal formées,
  compression/déduplication, rétention de 183 jours et export JSON de revue qualitative.
- 5 décembre 2026 : remplacement des suggestions eBay par le moteur local
  `listing-optimization-v2-local-taxonomy`, vingt candidats feuilles enrichis par annonce,
  stabilité de la catégorie actuelle et double rejet serveur des catégories hors shortlist.
- 5 décembre 2026 : prompt `listing-optimization-v3-taxonomy-navigation` ; les feuilles locales
  sont présentées comme un arbre niveau par niveau avec retour arrière, sans augmenter les deux
  échanges GPT attendus par paquet.
- 5 décembre 2026 : extension `0.13.182`, contrôle et correction bornée des réponses qui omettent
  ou dupliquent un `ebayId` ; factorisation des définitions d’aspects communes à une catégorie et
  clarification de la sémantique de remplacement complet des valeurs d’un aspect modifié.
- 5 décembre 2026 : prompt `listing-optimization-v4-title-quality-guard` ; une proposition de
  titre doit apporter un gain factuel ou SEO mesurable. La marque et les informations utiles déjà
  présentes sont conservées, les réécritures purement cosmétiques sont refusées et un titre déjà
  dans la cible 70–80 caractères ne peut plus régresser sous 70 caractères.
- 5 décembre 2026 : prompt `listing-optimization-v5-quality-guard` ; les métadonnées d’unité
  commerciale eBay sont en lecture seule pendant l’optimisation. Un poids, un volume, une capacité,
  une dimension ou le nombre de composants ne peuvent plus être interprétés comme quantité/unité
  commerciale.
- 5 décembre 2026 : normalisation serveur des propositions ; les champs recopiés à l’identique et
  l’enveloppe obligatoire `aspects: {}` ne créent plus de fausses modifications. Les unités
  commerciales physiques déjà présentes restent inchangées mais sont signalées pour contre-relecture IA.
- 6 décembre 2026 : prompt `listing-optimization-v9-category-guard` ; rappel local renforcé pour
  les variantes lexicales et quelques synonymes métier vérifiés. Les produits alimentés ne peuvent
  plus régresser vers les outils à main. La détection distingue un outil motorisé d’une pince
  manuelle décrivant un câble de batterie. Les 121 résultats existants ont été revalidés.
- 6 décembre 2026 : workflow cible sans validation humaine ; ajout de la roadmap de contre-relecture
  IA compacte, de publication sparse et des commandes de passation.
- 6 décembre 2026 : ajout du lot 1B pour les campagnes incrémentales. Les nouveaux produits devront
  être prioritaires dans la campagne suivante, les annonces inchangées et encore à jour seront
  exclues, et les progressions campagne/catalogue seront séparées. La campagne active reste immuable.
- 6 décembre 2026 : implémentation du planificateur incrémental v10 : quatre empreintes normalisées,
  priorités `NEW/CHANGED/RETRYABLE/STALE`, compact review, analyse ciblée, baseline post-application,
  quota de péremption, mode complet explicite, CLI/API et extension `0.13.186`.
