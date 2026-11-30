# Roadmap technique — optimisation légère des annonces eBay

Dernière mise à jour : **28 novembre 2026**.

Statut : **planifié, aucun lot fonctionnel livré**.

Document parent : [`PERFORMANCE_ADVISOR_ROADMAP.md`](PERFORMANCE_ADVISOR_ROADMAP.md).

## 1. Objectif

Permettre à l'extension `ebay_listing_capture` d'enchaîner, depuis un seul
bouton, des propositions d'amélioration d'annonces existantes via ChatGPT Free,
sans recapturer la page fournisseur et sans rejouer la régénération complète.

Le premier levier est le **titre**. Les aspects eBay viennent ensuite. Le prix
reste en dernier et relève principalement d'un calcul déterministe.

Le système doit :

- sélectionner côté serveur les annonces qui ont réellement besoin d'une optimisation ;
- construire un payload compact à partir des données déjà enregistrées ;
- faire produire par le LLM une proposition JSON stricte ;
- valider toute la proposition côté Python ;
- refuser les titres génériques, artificiellement remplis ou non prouvés ;
- demander une validation humaine avant la première écriture eBay ;
- écrire uniquement le champ ciblé ;
- vérifier la valeur relue depuis eBay ;
- mesurer le résultat après une fenêtre d'observation.

## 2. Décisions figées

- [x] Le bouton de démarrage est dans l'extension, pas dans Listings.
- [x] Listings affiche les états et résultats mais ne constitue pas le moteur de la file.
- [x] Le serveur sélectionne les annonces et construit le payload d'entrée.
- [x] ChatGPT Free renvoie un payload de proposition ; il ne lit ni n'écrit la base et ne reçoit aucun secret eBay.
- [x] Python valide ; le LLM ne décide jamais seul d'une écriture eBay.
- [x] Un seul item ChatGPT est traité à la fois par profil Chrome.
- [x] Le MVP ne modifie qu'une famille de champs par annonce.
- [x] La catégorie est verrouillée dans le workflow léger.
- [x] Un besoin de changement de catégorie provoque une escalade vers la régénération complète.
- [x] Le prix n'est pas confié au LLM.
- [x] Aucune nouvelle collecte du DOM fournisseur n'est effectuée par défaut.
- [x] Le transport réutilise les leases, heartbeats et retries du moteur bulk existant.
- [x] `ebayActivityEvents` reste le journal durable ; une table métier dédiée conserve seulement l'état courant et les snapshots nécessaires.

## 3. Périmètre

### Inclus dans le MVP

- shop et marketplace de l'extension connectée ;
- annonces actives, liées à un produit fournisseur et autorisées en écriture ;
- diagnostic déterministe ;
- proposition de titre localisé ;
- affichage avant/après dans l'extension ;
- approbation, rejet ou modification manuelle ;
- écriture ciblée et vérification eBay ;
- observation J+14 ;
- rollback proposé, jamais automatique.

### Exclus du MVP

- changement de catégorie ;
- remplacement de description ou d'images ;
- modification simultanée du titre, des aspects et du prix ;
- recherche de concurrents non reproductible ;
- appel payant automatique à un LLM ;
- écriture eBay sans confirmation opérateur ;
- plusieurs onglets ChatGPT concurrents dans le même profil ;
- promesse d'amélioration du classement eBay.

## 4. Architecture cible

```text
Extension : Démarrer
        ↓
Serveur : créer un run + sélectionner les annonces éligibles
        ↓
ebayBulkJobs(kind=optimize_title) + items loués séquentiellement
        ↓
Serveur : construire le payload compact et le prompt
        ↓
Extension : soumettre à ChatGPT Free et extraire le JSON
        ↓
Serveur : schéma JSON + validation factuelle + qualité du titre
        ↓
Extension : diff + confirmation humaine
        ↓
Serveur : écriture eBay ciblée + relecture de contrôle
        ↓
ebayActivityEvents + observation J+14
```

| Composant | Responsabilité |
|---|---|
| Sélecteur serveur | Éligibilité, priorité et levier à tester |
| Bulk jobs | Transport, lease, heartbeat, retry et reprise après crash |
| Objet optimisation | Proposition, décision humaine, snapshot, application et observation |
| Extension | Orchestration de ChatGPT Free et interface opérateur |
| LLM | Proposition structurée depuis le seul payload fourni |
| Validateur Python | Schéma, faits, langue, qualité et sécurité |
| Writer eBay | Patch ciblé, protection et vérification distante |
| Performance | Baseline, changements concurrents et bilan J+14 |

## 5. États et invariants

```text
queued → ai_running → validating → awaiting_review
       → applying → observing → evaluated
```

Sorties alternatives : `kept_current`, `full_regeneration_required`,
`rejected`, `failed_retryable`, `failed_terminal`, `cancelled`.

- [ ] Une seule optimisation non terminale par `(shopId, ebayId, operation)`.
- [ ] Un item ne peut être complété que par le worker et le `correlationId` qui possèdent encore son lease.
- [ ] Une approbation porte sur le hash exact du snapshot live et de la proposition validée.
- [ ] Si le titre live change entre validation et application, répondre `409` et reconstruire le job.
- [ ] L'annonce est de nouveau contrôlée par les protections globales juste avant l'appel eBay.
- [ ] Une écriture réussie n'est déclarée qu'après relecture distante conforme.
- [ ] Une proposition `keep_current` ne produit aucune écriture.
- [ ] Une proposition `full_regeneration_required` ne démarre pas automatiquement la régénération complète.

## 6. Contrats JSON

### Payload d'entrée du LLM — version 1

```json
{
  "contract_version": "listing-title-optimization-v1",
  "optimization_id": 123,
  "operation": "optimize_title",
  "marketplace_id": "EBAY_DE",
  "language": "de",
  "current_listing": {
    "ebay_id": "123456789012",
    "title": "VEVOR Aufbewahrungsbox Außenbereich",
    "category_id": "12345",
    "category_name": "Aufbewahrungsboxen"
  },
  "source": {
    "title": "...",
    "reference": "...",
    "facts": {
      "capacity": "380 L",
      "material": "Polypropylen",
      "lockable": "Ja"
    },
    "description_excerpt": "..."
  },
  "performance_context": {
    "period_days": 14,
    "impressions": 850,
    "views": 9,
    "net_units": 0,
    "diagnosis": "low_click_through"
  },
  "constraints": {
    "maximum_length": 80,
    "target_useful_length_min": 65,
    "required_product_type": "Gartenbox",
    "use_only_supported_facts": true
  }
}
```

- [ ] Ne jamais inclure le DOM ou le HTML fournisseur.
- [ ] Borner `description_excerpt` et le nombre/la longueur des facts.
- [ ] Ne jamais inclure token, cookie, adresse acheteur ou donnée personnelle.
- [ ] Enregistrer le hash du payload canonique envoyé au LLM.

### Payload de sortie du LLM — version 1

```json
{
  "contract_version": "listing-title-optimization-v1",
  "optimization_id": 123,
  "decision": "replace_title",
  "proposed_title": "VEVOR Gartenbox 380 L Abschließbar Wetterfest Aufbewahrungsbox Außen",
  "reason": "Le titre actuel omet les principaux critères d'achat disponibles.",
  "facts_used": [
    {"value": "380 L", "evidence": "380 L"},
    {"value": "Abschließbar", "evidence": "abschließbar"}
  ],
  "confidence": "high"
}
```

Décisions autorisées : `replace_title`, `keep_current`,
`full_regeneration_required`.

- [ ] Ajouter `contracts/ebay_listing/listing_title_optimization_response.schema.json`.
- [ ] Refuser toute clé supplémentaire.
- [ ] Exiger `proposed_title=null` pour les décisions sans remplacement.
- [ ] Exiger une preuve pour chaque information discriminante ajoutée.
- [ ] Limiter `reason` et les preuves pour éviter le gonflement de SQLite.

## 7. Politique contre les titres génériques

La longueur n'est pas un score de qualité. Un titre court peut être exact si la
source est pauvre ; un titre de 80 caractères peut rester générique ou contenir
du remplissage inutile.

### Composition attendue

- [ ] Contenir le type de produit explicite dans la langue de la marketplace.
- [ ] Conserver marque, modèle et référence lorsqu'ils sont établis et utiles.
- [ ] Extraire une liste ordonnée de discriminants factuels : capacité,
  dimensions, puissance, quantité, matière, compatibilité, usage,
  fonctionnalité principale et contenu du lot.
- [ ] Lorsque deux discriminants forts ou plus sont disponibles et tiennent dans 80 caractères, en utiliser au moins deux.
- [ ] Viser 65 à 80 caractères utiles lorsque les preuves le permettent, sans imposer de longueur minimale bloquante.
- [ ] Placer le type de produit et les critères d'achat forts avant les termes secondaires.

### Rejets déterministes

- [ ] `title_too_long` : plus de 80 caractères Unicode.
- [ ] `missing_product_type` : type attendu ou synonyme validé absent.
- [ ] `unsupported_title_fact` : fait ajouté sans preuve dans le payload.
- [ ] `generic_title` : marque + type seulement alors qu'au moins deux discriminants forts sont disponibles.
- [ ] `keyword_repetition` : répétition injustifiée du même concept normalisé.
- [ ] `supplier_noise` : promotion, livraison, interface ou slogan fournisseur.
- [ ] `unsupported_superlative` : meilleur, premium, professionnel ou équivalent sans preuve.
- [ ] `wrong_locale` : langue dominante incorrecte, hors marque, modèle et unités.
- [ ] `not_an_improvement` : aucune information utile ajoutée, aucun défaut corrigé et aucun meilleur ordre des termes.

### Score explicable

```text
type produit présent
+ discriminants prouvés et distincts
+ marque/modèle/référence utiles
+ localisation correcte
+ ordre des termes
- répétitions
- bruit fournisseur
- faits non prouvés
- troncature ou remplissage
```

- [ ] Retourner les composantes du score dans `validationJson`.
- [ ] Conserver le titre live si la proposition n'obtient pas un résultat strictement meilleur.
- [ ] Partager la même politique avec la première capture et la régénération complète.

## 8. Sélection et ordre des annonces

### Éligibilité obligatoire

- [ ] Shop égal au shop de l'extension authentifiée.
- [ ] Marketplace supportée et annonce active.
- [ ] `linkStatus=linked` et produit fournisseur existant.
- [ ] Titre live et route API disponibles.
- [ ] Annonce non protégée, non retirée et non restreinte.
- [ ] Pas d'optimisation identique déjà ouverte.
- [ ] Pas d'application de titre dans les 14 derniers jours.
- [ ] Données fournisseur suffisantes pour prouver une proposition.

### Ordre de priorité du lot titre

1. Impressions observées suffisantes et faible passage impression vers vue.
2. Titre live générique malgré des discriminants disponibles.
3. Titre manifestement mal localisé pour la marketplace.
4. Titre omettant plusieurs critères d'achat forts présents dans les facts.
5. Titre ancien jamais évalué par le nouveau contrat.

À priorité égale : qualité des données décroissante, ancienneté de la dernière
modification décroissante, puis Item ID pour garantir un ordre stable.

- [ ] Expliquer les exclusions avec `already_good`, `insufficient_source`,
  `insufficient_traffic`, `recent_change`, `protected`, `not_linked` ou
  `unsupported_marketplace`.
- [ ] Ne pas appeler ChatGPT pour `already_good`.

## 9. API cible

Toutes les routes extension utilisent le bearer token du shop et vérifient que
chaque run, item et optimisation appartient à ce shop.

```text
POST /api/ebay/listing-optimizations/runs
GET  /api/ebay/listing-optimizations/runs/<run_id>
POST /api/ebay/listing-optimizations/runs/<run_id>/claim
POST /api/ebay/listing-optimizations/items/<item_id>/heartbeat
POST /api/ebay/listing-optimizations/<optimization_id>/proposal
POST /api/ebay/listing-optimizations/<optimization_id>/approve
POST /api/ebay/listing-optimizations/<optimization_id>/reject
POST /api/ebay/listing-optimizations/<optimization_id>/apply
POST /api/ebay/listing-optimizations/<optimization_id>/retry
GET  /api/ebay/listing-optimizations/<optimization_id>
```

- [ ] `POST runs` accepte `shopId`, `operation`, `limit` et une `requestId` idempotente.
- [ ] Le serveur sélectionne les annonces ; le client n'envoie pas une liste libre d'Item IDs au MVP.
- [ ] `claim` renvoie l'item, l'optimisation, le prompt et le payload canonique.
- [ ] `proposal` exige lease courant, `correlationId` et JSON brut du LLM.
- [ ] `approve` enregistre le hash approuvé et la décision opérateur.
- [ ] `apply` revalide snapshot, protection, route et approbation avant écriture.
- [ ] Toutes les mutations sont idempotentes ou répondent `409` sans double écriture.
- [ ] Les erreurs utilisent un code stable, un message opérateur et `retryable`.

## 10. Modèle de données

### Réutilisation du moteur bulk

- [ ] Étendre `ebayBulkJobs.kind` avec `optimize_title` via une migration testée.
- [ ] Conserver `ebayBulkJobItems` pour ordinal, lease, heartbeat, retry et reprise.
- [ ] Mettre seulement `optimizationId` et les identifiants minimaux dans `payloadJson`.
- [ ] Utiliser `needs_action` lorsqu'une proposition attend la décision humaine.

### Table métier proposée

```sql
CREATE TABLE ebayListingOptimizations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shopId INTEGER NOT NULL,
    ebayId TEXT NOT NULL,
    marketplaceId TEXT NOT NULL,
    operation TEXT NOT NULL,
    contractVersion TEXT NOT NULL,
    status TEXT NOT NULL,
    reasonCode TEXT,
    inputHash TEXT,
    liveSnapshotHash TEXT,
    snapshotBeforeJson TEXT,
    proposalJson TEXT,
    validationJson TEXT,
    approvedProposalHash TEXT,
    appliedPatchJson TEXT,
    baselineFrom TEXT,
    baselineTo TEXT,
    appliedAt INTEGER,
    observationUntil INTEGER,
    evaluatedAt INTEGER,
    lastErrorCode TEXT,
    lastErrorMessage TEXT,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL
);
```

- [ ] Index partiel : une seule opération ouverte par `(shopId, ebayId, operation)`.
- [ ] Aucun HTML, description complète ou liste Taxonomy exhaustive persistée.
- [ ] Événements durables idempotents dans `ebayActivityEvents` : proposition, approbation, application, évaluation et rollback.
- [ ] Après évaluation, compacter les données redondantes en conservant avant/après, contrat, motifs, scores et résultat.
- [ ] Mesurer l'impact disque avant activation sur plusieurs centaines d'annonces.

## 11. Lots de réalisation

### Lot 1 — Core serveur et contrats

Objectif : produire et valider des propositions de titre sans extension et sans
aucune écriture eBay.

- [ ] Créer `services/ebay/listing/title_quality.py` avec la politique commune capture, régénération et optimisation.
- [ ] Extraire type produit et discriminants supportés dans une structure déterministe.
- [ ] Implémenter les codes de rejet de la section 7.
- [ ] Ajouter le schéma JSON de réponse versionné.
- [ ] Ajouter le constructeur de payload compact et le prompt `listing_title_optimization_v1`.
- [ ] Implémenter le parseur et le validateur du payload LLM.
- [ ] Ajouter `ebayListingOptimizations` et sa migration idempotente.
- [ ] Étendre le kind des bulk jobs avec une migration SQLite sans perdre les jobs existants.
- [ ] Implémenter le sélecteur d'éligibilité et l'ordre stable.
- [ ] Implémenter la création idempotente d'un run borné.
- [ ] Exposer les routes de création, lecture et soumission de proposition.
- [ ] Écrire une CLI dry-run affichant annonces éligibles, priorité, discriminants et exclusions.
- [ ] Partager la politique titre avec les prompts de capture et régénération.
- [ ] Ajouter métriques et logs sans contenu sensible.

Critères de sortie :

- [ ] aucune écriture eBay possible depuis le lot 1 ;
- [ ] payload borné et reproductible pour un même snapshot ;
- [ ] titres génériques détectés avec raisons explicables ;
- [ ] proposition non prouvée rejetée ;
- [ ] sélection limitée au shop authentifié ;
- [ ] migration réexécutable ;
- [ ] tests unitaires, API, migration et isolation shop verts.

### Lot 2 — Runner ChatGPT Free dans l'extension

Objectif : un bouton lance et reprend une file séquentielle de propositions.

- [ ] Ajouter un bloc pliable `Optimisation légère` sans masquer le workflow de capture situé dessous.
- [ ] Ajouter `Démarrer`, `Mettre en pause`, `Reprendre` et `Arrêter après cet item`.
- [ ] Créer le run côté serveur au clic sur `Démarrer`.
- [ ] Réutiliser un seul onglet ChatGPT et le protocole de jobs existant.
- [ ] Afficher `Item n/N`, annonce, marketplace, étape et dernier message.
- [ ] Envoyer prompt et payload sans ouvrir la fiche fournisseur.
- [ ] Réutiliser extraction JSON, corrections de malformation et timeouts existants ; limiter les retries.
- [ ] Envoyer régulièrement le heartbeat du lease.
- [ ] Rendre toute réponse au mauvais `optimization_id` invalide.
- [ ] Reprendre après fermeture du popup sans rejouer un item déjà validé.
- [ ] Autoriser le collage manuel du JSON à tout moment.
- [ ] Ne jamais lancer deux jobs ChatGPT concurrents dans le même profil.

Critères de sortie :

- [ ] une file de 20 propositions peut reprendre après fermeture/réouverture du popup ;
- [ ] aucun mélange de réponses entre deux items ;
- [ ] pause et reprise préservent les propositions validées ;
- [ ] un JSON malformé ne bloque pas définitivement les items suivants.

### Lot 3 — Revue humaine et écriture ciblée du titre

Objectif : appliquer en sécurité une proposition validée.

- [ ] Afficher titre live, proposition, longueur, score, faits utilisés et raisons.
- [ ] Fournir `Appliquer`, `Modifier`, `Conserver l'actuel` et `Régénération complète nécessaire`.
- [ ] Revalider un titre modifié manuellement avec les mêmes règles.
- [ ] Writer Inventory : lire le document courant, changer uniquement `product.title`, préserver le reste et ne pas modifier l'offre.
- [ ] Writer Trading limité à Item ID + Title.
- [ ] Ne pas réutiliser telle quelle la révision complète de régénération.
- [ ] Revalider protection, route API, snapshot et approbation juste avant appel.
- [ ] Relire le listing eBay et comparer le titre exact.
- [ ] Écrire avant/après et résultat dans `ebayActivityEvents`.
- [ ] Sur erreur eBay retryable, reprendre l'écriture sans rappeler le LLM.
- [ ] Sur conflit de snapshot, reconstruire une proposition.

Critères de sortie :

- [ ] catégorie, description, images, aspects, prix, stock et publicité inchangés ;
- [ ] aucune double écriture après retry réseau ;
- [ ] une erreur sur un item ne bloque pas la file ;
- [ ] vérification distante obligatoire avant succès.

### Lot 4 — Observation J+14 et rollback proposé

- [ ] Capturer une baseline qualifiée sur 14 jours.
- [ ] Exiger la couverture minimale du Performance Advisor.
- [ ] Fixer `observationUntil` à J+14 après application.
- [ ] Détecter prix, aspects, catégorie, publicité, indisponibilité et incidents concurrents.
- [ ] Classer : `improved`, `neutral`, `negative`, `insufficient_data`, `not_isolable`.
- [ ] Afficher volumes bruts avant/après.
- [ ] Proposer le rollback si négatif ; exiger confirmation.
- [ ] Ne jamais restaurer automatiquement un titre.
- [ ] Alimenter le suivi Performance Advisor existant.

### Lot 5 — Complétion légère des aspects

- [ ] Ajouter `operation=complete_aspects` et un contrat JSON séparé.
- [ ] Charger la Taxonomy de la catégorie live sans rechercher une autre catégorie.
- [ ] Classer `Required`, `Required soon`, `Recommended`, puis optionnels.
- [ ] Envoyer uniquement aspects candidats, valeurs live et faits pertinents.
- [ ] Exiger un patch `{name,current_value,proposed_value,evidence}`.
- [ ] Refuser suppression, renommage ou modification hors patch.
- [ ] Refuser toute valeur non admise pour `SELECTION_ONLY`.
- [ ] Afficher le diff et demander confirmation.
- [ ] Fusionner le patch sans modifier titre, catégorie, description, images, prix ou stock.
- [ ] Observer séparément de toute optimisation de titre.

### Lot 6 — Conseil de prix déterministe

- [ ] Exiger trafic, vues, disponibilité et historique de prix suffisants.
- [ ] Calculer coût fournisseur, livraison, frais eBay, publicité, frais fixes et marge minimale.
- [ ] Produire une fourchette de test, jamais un prix présenté comme optimal.
- [ ] Limiter le pas de variation et les changements par période.
- [ ] Bloquer toute proposition sous le prix plancher.
- [ ] Expliquer pourquoi titre/aspects/publicité ne sont pas le premier levier.
- [ ] Exiger confirmation et utiliser le writer prix existant.
- [ ] Observer avec la logique Performance Advisor existante.

### Lot 7 — Industrialisation prudente

- [ ] Afficher dans Listings les statuts et résultats en lecture seule.
- [ ] Ajouter les filtres `à optimiser`, `en revue`, `en observation`, `évalué`.
- [ ] Calibrer priorités et seuils à partir des retours réels.
- [ ] Ajouter quotas par shop, marketplace et jour.
- [ ] Automatiser éventuellement les opérations à très faible risque après décision explicite.
- [ ] Garder titre et prix sous validation humaine tant que la fiabilité n'est pas démontrée.
- [ ] Mesurer volume SQLite, temps de sélection, appels eBay et taux d'échec.

## 12. Tests obligatoires

### Unitaires

- [ ] frontière exacte à 80 caractères Unicode ;
- [ ] titre utile de moins de 65 caractères accepté si la source est pauvre ;
- [ ] titre de 80 caractères rempli de répétitions rejeté ;
- [ ] marque + type rejeté comme générique lorsque plusieurs discriminants existent ;
- [ ] faits non prouvés et superlatifs rejetés ;
- [ ] langues FR, DE et GB reconnues sans rejeter marques et références ;
- [ ] comparaison live/proposition et conservation du meilleur ;
- [ ] payload borné, stable et sans secret.

### Base et concurrence

- [ ] migration depuis une base contenant des bulk jobs actifs ;
- [ ] unicité d'une optimisation ouverte ;
- [ ] expiration et reprise d'un lease ;
- [ ] deux workers ne peuvent pas posséder le même item ;
- [ ] idempotence de `requestId`, proposition, approbation et application ;
- [ ] isolation stricte entre shops 1, 11, 15 et futurs shops.

### API et sécurité

- [ ] bearer absent, incorrect ou appartenant à un autre shop ;
- [ ] mauvais `correlationId` ;
- [ ] clés supplémentaires ou `optimization_id` incorrect ;
- [ ] annonce devenue protégée entre proposition et application ;
- [ ] titre live modifié hors workflow ;
- [ ] aucun secret ou contenu personnel dans logs et événements.

### Extension et écriture eBay

- [ ] pause/reprise et popup fermé puis rouvert ;
- [ ] onglet ChatGPT fermé ;
- [ ] timeout, JSON malformé, mauvais type de JSON et collage manuel ;
- [ ] retries épuisés sans blocage global ;
- [ ] absence de concurrence dans un même profil ;
- [ ] Inventory et Trading ;
- [ ] HTTP 5xx retryable et erreur métier terminale ;
- [ ] relecture différente de la valeur attendue ;
- [ ] preuve que les champs hors patch restent inchangés.

## 13. Déploiement et garde-fous

- [ ] Feature flag global désactivé par défaut.
- [ ] Activation d'abord sur un shop et une marketplace.
- [ ] Pilote limité à 5 annonces, puis 20, puis augmentation explicite.
- [ ] Mode dry-run obligatoire avant la première écriture.
- [ ] Validation humaine obligatoire pendant le pilote.
- [ ] Tableau de bord : queued, proposed, rejected, applied, failed, observing.
- [ ] Alerte si taux de rejet, erreur eBay ou conflit dépasse le seuil défini.
- [ ] Kill switch empêchant toute nouvelle application sans supprimer les jobs.
- [ ] Procédure de reprise après redémarrage du service et du navigateur.
- [ ] Documentation opérateur avant activation.

## 14. Ordre d'exécution résumé

```text
Lot 1  Core, contrats, titres non génériques, dry-run
  → Lot 2  Bouton extension et runner ChatGPT Free
  → Lot 3  Revue humaine et écriture ciblée du titre
  → Lot 4  Observation J+14 et rollback proposé
  → Lot 5  Aspects eBay ciblés
  → Lot 6  Prix déterministe
  → Lot 7  Industrialisation et éventuelle automatisation
```

Le premier jalon utile en production est la fin du **lot 3**. Le lot 1 reste
totalement sans écriture eBay afin de mesurer la qualité des payloads et le taux
de titres génériques détectés avant tout risque externe.

## 15. Historique des décisions

- **28 novembre 2026 — création :** démarrage depuis l'extension, file serveur
  réutilisant les bulk jobs, LLM limité à la proposition JSON, validation Python
  et premier périmètre titre uniquement.
- **28 novembre 2026 — qualité :** refus explicite des titres génériques lorsque
  les données source contiennent des critères d'achat discriminants, sans
  imposer artificiellement une longueur minimale.
