# eBay Listing Engine - Roadmap MVP

> **Document historique.** La roadmap produit active depuis le 1er septembre
> 2026 est `projects/seller_workspace/docs/EBAY_PRODUCT_ROADMAP.md`. Ce document conserve le détail des
> choix techniques, phases et migrations antérieures; ses formulations
> historiques ne remplacent pas les priorités de la nouvelle roadmap.

## 1. Objectif

Construire d'abord un moteur de preparation de brouillons eBay distinct du
workflow actuel de mise a jour des prix et des stocks. La creation effective
d'une annonce eBay appartient a une phase ulterieure.

Le moteur doit:

- preparer environ 30 nouveaux listings par jour;
- gerer EBAY_GB, EBAY_FR, EBAY_DE et EBAY_US;
- gerer plusieurs comptes vendeurs;
- utiliser un LLM en deux appels separes;
- imposer une validation humaine au MVP;
- conserver les corrections humaines comme feedback structure;
- creer un brouillon vendeur eBay avec `createItemDraft`, puis laisser le
  vendeur le relire, le corriger et le publier manuellement;
- reintegrer ensuite le listing publie dans la mise a jour automatique prix/stock.

Le code historique CSV et Trading API reste fonctionnel pendant toute la
construction. Le nouveau moteur est ajoute a cote, sans migration brutale.

## 2. Situation existante au 26 aout 2026

| Brique | Etat |
| --- | --- |
| Calcul prix/stock | Existant dans `projects/seller_workspace/shop/export.py` |
| Publication prix/stock | CSV et Trading API existants |
| OAuth vendeur eBay | Existant, tokens chiffres en SQLite |
| Compte de test, shop 1 | Connecte en Production, API desactivee |
| Shop 11 | Non connecte |
| Shop 12 | Non connecte |
| Webhook suppression compte | Operationnel |
| Taxonomy REST | A construire |
| Inventory REST | A construire |
| Moteur de brouillons | A construire |
| Couche LLM | A construire |

Attention: le consentement OAuth actuel utilise seulement le scope eBay
general. L'Inventory API et l'Account API demandent des scopes Sell dedies. Une
extension des scopes impliquera un nouveau consentement vendeur. Elle sera
testee sur le shop 1 avant les comptes reels.

## 3. Decisions figees

- Le GSheet prix/stock existant n'est pas modifie par ce chantier.
- Le coeur du moteur ne depend pas de Google Sheets. La review humaine est un
  adaptateur externe, donc remplacable sans toucher au pipeline.
- Deux appels LLM obligatoires:
  1. choix de la categorie parmi des candidats locaux;
  2. titre, description, aspects et selection ordonnee des images.
- Le premier lien d'image retourne par le second appel est la photo principale.
- Le LLM propose; Python valide; l'humain valide ou corrige le brouillon.
- Une validation humaine ne declenche jamais une publication dans le MVP.
- La publication future possede une autorisation et un coupe-circuit distincts.
- Toute information non justifiable vaut `null`. Le LLM ne doit rien inventer.
- Pas de variations au MVP.
- Un produit canonique peut avoir plusieurs publications, une par couple
  vendeur et marketplace.
- Les arbres de categories sont partages entre vendeurs.
- Les policies sont propres au couple vendeur/marketplace. L'inventory
  location physique du vendeur est partagee lorsqu'eBay la retourne active;
  ses policies equivalentes sont resolues par nom et cachees par marketplace.
- SQLite, cron et le processus Flask existants sont conserves.
- Pas de Redis, microservice ou queue distribuee au MVP.
- Aucun appel eBay d'ecriture n'est effectue avant `VALIDATED_DRAFT`.
- Le brouillon est toujours prepare, valide et audite en interne avant l'appel
  optionnel a Listing API `createItemDraft`.
- La phase actuelle n'appelle aucune API de publication; le vendeur publie
  manuellement depuis le brouillon eBay.
- Toute publication future, manuelle ou automatique, exige un brouillon interne
  persiste et une validation Python reussie.
- Le full-auto contourne uniquement la review humaine; il ne contourne jamais
  le brouillon, le Validator Python ou les coupe-circuits.
- Les corrections humaines sont conservees comme observations; elles
  n'entrainent aucun apprentissage ni modification de prompt automatique.

## 4. Architecture cible

```text
Source fournisseur whitelist / payload manuel / extension
                         |
                    SourceAdapter
                         |
                  CanonicalProduct
                         |
          candidats categorie depuis SQLite
                         |
               LLM 1: choix categorie
                         |
             aspects eBay depuis SQLite
                         |
       LLM 2: champs + images + photo principale
                         |
                 Validator Python
                         |
                 NEEDS_REVIEW
                         |
            validation/correction humaine
                         |
       feedback + validation/revalidation Python
                         |
                 VALIDATED_DRAFT
                         |
        ===== limite avant toute ecriture eBay =====
                         |
         integration eBay validee + scope item.draft
                         |
             Listing API createItemDraft
                         |
           brouillon visible dans le parcours eBay
                         |
              relecture/correction vendeur
                         |
              publication manuelle dans eBay
```

Le moteur de creation ne doit pas appeler Taxonomy en temps reel dans son
chemin normal. Un manque de cache declenche d'abord son alimentation, puis la
preparation reprend.

## 5. Couche LLM: production et mock

### 5.1 Interface unique

Le code metier depend d'une interface `ListingLlmProvider` et jamais directement
du SDK d'un fournisseur:

```python
class ListingLlmProvider:
    def resolve_category(self, request): ...
    def prepare_listing(self, request): ...
```

Deux implementations sont prevues:

- `OpenAiListingLlmProvider`: appel reel via Responses API et Structured
  Outputs;
- `MockListingLlmProvider`: lecture de JSON saisis manuellement.

Les deux implementations retournent les memes objets et passent par les memes
schemas et validateurs.

### 5.2 Configuration

```dotenv
EBAY_LISTING_LLM_MODE=mock
OPENAI_API_KEY=
EBAY_LISTING_LLM_CATEGORY_MODEL=gpt-5.4-nano
EBAY_LISTING_LLM_FIELDS_MODEL=gpt-5.4-nano
EBAY_LISTING_LLM_FALLBACK_MODEL=gpt-5.4-mini
```

Regles d'activation:

- developpement et tests: `EBAY_LISTING_LLM_MODE=mock`, aucun appel externe;
- production: `EBAY_LISTING_LLM_MODE=api` et `OPENAI_API_KEY` obligatoire;
- en mode `api`, un token absent ou invalide provoque un echec explicite;
- aucun fallback automatique vers le mock en production;
- les noms de modeles restent configurables afin d'eviter une dependance codee
  en dur.

La documentation OpenAI actuelle confirme que la Responses API accepte des
sorties JSON structurees et que GPT-5.4 nano prend en charge Structured
Outputs. Le nano est adapte a la classification et l'extraction. Le fallback
mini reste une decision du moteur, pas un second appel systematique.

### 5.3 Emplacement du payload manuel

Un espace local, ignore par Git, sera reserve au developpeur:

```text
projects/seller_workspace/var/ebay_listing_dev/
  input.json
  category_response.json
  listing_response.json
```

- `input.json`: produit source manuel;
- `category_response.json`: reponse mock de l'appel 1;
- `listing_response.json`: reponse mock de l'appel 2.

Une commande unique chargera ces fichiers:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/prepare_ebay_listing.py \
  --shop-id 1 \
  --marketplace EBAY_GB \
  --input-json projects/seller_workspace/var/ebay_listing_dev/input.json \
  --category-response-json projects/seller_workspace/var/ebay_listing_dev/category_response.json \
  --listing-response-json projects/seller_workspace/var/ebay_listing_dev/listing_response.json
```

Les fixtures automatiques de test resteront separees dans:

```text
tests/fixtures/ebay_listing_llm/
```

### 5.4 Contrat de l'appel 1: categorie

Entree minimale:

```json
{
  "marketplace_id": "EBAY_GB",
  "source": {
    "title": "...",
    "description": "...",
    "facts": {}
  },
  "category_candidates": [
    {
      "category_id": "15709",
      "name": "Trainers",
      "path": ["Clothes", "Men", "Shoes", "Trainers"]
    }
  ]
}
```

Sortie:

```json
{
  "selected_category_id": "15709",
  "reason": "Le produit est explicitement une paire de baskets pour homme.",
  "evidence": "Men's trainers"
}
```

Python verifie que la categorie existe, est une feuille de l'arbre courant et
fait partie des candidats fournis.

### 5.5 Contrat de l'appel 2: tous les champs et images

L'entree contient:

- le produit canonique;
- la categorie deja retenue;
- tous les aspects required et optionnels de cette categorie;
- leurs modes, cardinalites et valeurs autorisees;
- uniquement les URLs d'images candidates extraites de la source.

Sortie:

```json
{
  "title": "Nike Air Max 90 Men's Trainers White EU 42",
  "description": "<p>...</p>",
  "aspects": [
    {
      "name": "Brand",
      "value": "Nike",
      "evidence": "NIKE Men's Air Max 90"
    },
    {
      "name": "Upper Material",
      "value": null,
      "evidence": null
    }
  ],
  "images": [
    "https://source.example/image-main.jpg",
    "https://source.example/image-side.jpg"
  ],
  "primary_image": "https://source.example/image-main.jpg"
}
```

Invariants valides par Python:

- `primary_image == images[0]`;
- toutes les URLs retournees appartiennent aux candidates d'entree;
- aucune URL ne peut etre inventee par le LLM;
- aucun aspect inconnu ne peut etre ajoute;
- `SELECTION_ONLY` respecte les valeurs eBay;
- chaque valeur respecte `aspectMaxLength` lorsque Taxonomy le fournit, avec
  la limite eBay standard de 65 caracteres lorsqu'il est absent;
- les champs sans preuve sont `null`;
- tous les required doivent etre renseignes avant `READY`;
- titre et description ne peuvent utiliser que des faits sources.

## 6. Modele de donnees cible

Les noms definitifs seront alignes avec les conventions SQLite existantes,
mais les responsabilites sont les suivantes:

```text
ebayCategoryTrees
  marketplaceId, categoryTreeId, version, syncedAt

ebayCategories
  marketplaceId, categoryId, parentCategoryId, name, path, leaf, level

ebayTaxonomyQueries
  marketplaceId, normalizedQuery, categoryTreeVersion,
  categoryIdsJson, resultCount, fetchedAt

ebayCategoryAspects
  marketplaceId, categoryId, name, required, usage, dataType,
  mode, cardinality, allowedValuesJson, variationSpecific, cachedAt

ebayCategoryMappings
  sourceType, sourceProductType, marketplaceId, categoryId,
  validatedCount, lastValidatedAt

ebaySellerMarketplaceConfigs
  ebayAccountId, marketplaceId, paymentPolicyId, returnPolicyId,
  fulfillmentPolicyId, inventoryLocationKey, enabled

ebayListingShopSettings
  shopId, integrationValidated, integrationValidatedAt

ebaySourceCaptures
  id, sourceType, sourceId, sourceUrl, rawPayloadJson, capturedAt

ebayProductDrafts
  id, sourceCaptureId, canonicalPayloadJson, status, created, updated

ebayListingDrafts
  id, productDraftId, ebayAccountId, marketplaceId, categoryId,
  proposedTitle, proposedDescription, status, validatedAt

ebayPublicationAspects
  publicationDraftId, aspectName, proposedValue, finalValue,
  evidence, humanValidated

ebayPublicationImages
  publicationDraftId, sourceUrl, sourceHash, ebayUrl, position, primaryImage

ebayPublications
  publicationDraftId, sku, offerId, listingId, itemId,
  apiModel, status, lastError, publishedAt

ebayLlmRuns
  publicationDraftId, step, provider, model, mode,
  requestHash, responseJson, inputTokens, outputTokens, status, created

ebayDraftReviewEvents
  id, publicationDraftId, reviewer, decision, proposedSnapshotJson,
  finalSnapshotJson, correctionsJson, comment, created
```

Les prompts complets et les secrets ne sont pas journalises. La reponse JSON
utile est conservee pour comprendre et mesurer les corrections humaines.

## 7. Etats du workflow

```text
PREPARING
  -> NEEDS_CATEGORY_REVIEW si l'appel 1 ne donne pas une categorie valide
  -> NEEDS_REVIEW quand la preparation est terminee

NEEDS_REVIEW
  -> VALIDATED_DRAFT apres acceptation sans correction
  -> NEEDS_REVALIDATION apres correction humaine
  -> REJECTED apres rejet humain
  -> route automatique uniquement si le draft interne est persiste, valide par
     Python et si les trois switches du shop sont actifs

NEEDS_REVALIDATION
  -> VALIDATED_DRAFT apres revalidation Python
  -> NEEDS_REVIEW si la correction reste invalide

VALIDATED_DRAFT
  -> ITEM_DRAFT_CREATED uniquement apres coupe-circuit global, integration
     validee, scope OAuth dedie et confirmation operateur

ITEM_DRAFT_CREATED
  -> brouillon eBay relisible/corrigible par le vendeur, non publie

APPROVED_FOR_PUBLICATION (phase future et activation distincte)
  -> PUBLISHING seulement apres validation Python

PUBLISHING
  -> ACTIVE
  -> RETRYABLE_ERROR

RETRYABLE_ERROR
  -> invalidation/refetch metadata
  -> un seul nouvel essai
  -> ACTIVE ou FAILED_NEEDS_REVIEW
```

Chaque decision de review produit un evenement immuable contenant la
proposition, la version finale et les champs modifies. `createItemDraft` ne
peut etre appele qu'apres `VALIDATED_DRAFT`; la publication reste entierement
hors de l'application dans cette phase.

## 8. Roadmap d'implementation

Etat suivi dans Git:

- `[x]`: implemente et verifie;
- `[ ]`: restant a faire ou seulement prepare par une interface;
- derniere mise a jour: 30 aout 2026.

### Phase 0 - Protection de l'existant

Livrables:

- [x] tests de non-regression du CSV et de la Trading API;
- [x] separation explicite `listing update` / `listing creation`;
- [x] drapeau global `EBAY_LISTING_CREATION_ENABLED=0` par defaut;
- [x] sauvegarde SQLite avant chaque evolution de schema;
- [x] aucun cron de creation/publication de nouveaux listings durant le developpement.
- [x] tests du draft interne sans token, client ou draft eBay;
- [x] publication future impossible sans identifiant de draft interne persiste.

Critere de sortie: le workflow prix/stock produit les memes lignes qu'avant et
les endpoints existants restent operationnels.

### Phase 1 - OAuth REST, vendeurs et marketplaces

Livrables:

- [x] ajouter les scopes `sell.inventory` et `sell.account` au consentement;
- [x] reconnexion controlee du shop 1;
- [x] verifier refresh token et appels REST en lecture seule;
- [x] stocker les policies et inventory locations par vendeur/marketplace;
- [x] diagnostic CLI indiquant les prerequisites manquants;
- [ ] ensuite seulement, connecter les shops 11 et 12 separement.

Critere de sortie: le compte test peut lire ses policies et inventory locations
sans permettre encore de publier.

Cette configuration prepare la publication future mais ne bloque pas la
generation et la review des brouillons internes.

Diagnostic du compte test:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/check_ebay_seller_readiness.py \
  --shop-id 1
```

Etat constate le 26 aout 2026: OAuth REST valide; Business Policies non
activees (`20403`) et aucune inventory location. Le vendeur doit activer les
Business Policies, creer les trois policies pour EBAY_FR et une inventory
location active avant que le critere de sortie soit atteint.

Une fois ces ressources creees, relancer le diagnostic pour obtenir leurs IDs,
puis enregistrer explicitement le choix (sans `--enable` pour le garder
desactive):

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/configure_ebay_seller_marketplace.py \
  --shop-id 1 \
  --payment-policy-id ID_PAIEMENT \
  --fulfillment-policy-id ID_EXPEDITION \
  --return-policy-id ID_RETOUR \
  --inventory-location-key CLE_EMPLACEMENT
```

La commande refuse les IDs absents du compte, sauvegarde SQLite avant la
migration et n'active la configuration que si `--enable` est fourni.

### Phase 2 - Client REST et cache Taxonomy

Livrables:

- [x] `EbayRestClient` distinct du client Trading XML actuel;
- [x] provider de token applicatif mutualise pour Taxonomy;
- [x] client Taxonomy limite aux lectures ciblees, sans methode full-tree;
- [x] cache local des suggestions feuilles et de leurs ancetres;
- [x] stockage de `categoryTreeId` et de la version, verification au plus une
  fois par jour et par marketplace;
- [x] `getCategorySuggestions` seulement sur cache miss d'une requete normalisee;
- [x] `getCategorySubtree` seulement si la categorie retenue n'est pas deja une
  feuille confirmee pour la version courante;
- [x] isolation des caches par version: une ancienne version n'est jamais relue;
- [x] prise en charge ciblee des categories expirees avec invalidation des
  categories et requetes de cache qui les referencent;
- [x] coalescence des demandes identiques dans un meme processus/run;
- [x] cache negatif de six heures pour ne pas repeter une recherche sans resultat;
- [x] diagnostic CLI du cache et compteurs persistants des appels REST cibles.

Le full tree n'est pas telecharge dans le chemin normal. Il reste un outil de
maintenance manuel eventuel si les mesures demontrent qu'il reduit reellement
le nombre total d'appels.

Critere de sortie: le chemin chaud utilise zero appel eBay. Une nouvelle
requete utilise au maximum un appel suggestions, plus un appel de version
uniquement si le TTL marketplace est expire. La confirmation d'une suggestion
de la version courante ne rappelle pas le subtree.

| Situation | Appels Taxonomy maximaux |
| --- | ---: |
| Requete deja en cache, tree frais | 0 |
| Nouvelle requete, tree frais | 1 suggestion |
| Nouvelle requete, TTL tree expire | 1 version + 1 suggestion |
| Confirmation d'une suggestion leaf courante | 0 |
| Confirmation d'une categorie inconnue | 1 subtree |

### Phase 3 - Cache lazy des aspects

Livrables:

- [x] recuperation `getItemAspectsForCategory` a la premiere utilisation;
- [x] stockage required et optionnels, mode, cardinalite, type et valeurs;
- [x] TTL de sept jours uniquement pour les categories utilisees;
- [x] invalidation puis refresh sur erreur metadata eBay;
- [x] un seul retry controle;
- [x] aucun `fetchItemAspects` bulk dans le chemin MVP;

Critere de sortie: le Validator dispose localement de toutes les contraintes
necessaires pour une categorie donnee.

### Phase 4 - CanonicalProduct et saisie manuelle

Livrables:

- [x] dataclasses/objets metier independants de la source;
- [x] adaptateur Amazon existant vers `CanonicalProduct`, avec validation sur
  le lot de cinq ASIN UK conserve dans `projects/seller_workspace/examples/ebay_listing_dev/`;
- [x] contrat `SourceAdapter` et registre ferme par defaut;
- [x] double whitelist HTTPS synchronisee dans l'extension et le serveur;
- [x] adaptateur VEVOR vers le meme `CanonicalProduct`;
- [x] import du fichier manuel `projects/seller_workspace/var/ebay_listing_dev/input.json`;
- [x] normalisation mecanique des faits et des URLs d'images du payload manuel;
- [x] persistance du payload source et de son empreinte HTML avant appel LLM,
  separee du produit canonique; le HTML complet n'est pas duplique en SQLite.
- [x] endpoint authentifie recevant `shopId`, URL et DOM depuis le navigateur,
  sans nouvelle requete vers le fournisseur;
- [x] extension Chrome MVP configurable creant le brouillon produit interne;
- [x] mode Chat manuel assiste: ouverture d'un Chat temporaire, copie des deux
  prompts, saisie des deux JSON et validation serveur entre les etapes;
- [x] liaison de chaque capture navigateur au shop authentifie;
- [x] retrait des scripts, styles et handlers avant tout traitement LLM.

Critere de sortie: Amazon, VEVOR et un produit saisi en JSON produisent le meme
objet canonique; un domaine non whitelist est refuse avant persistance.

### Phase 5 - Appel LLM 1, resolution de categorie

Livrables:

- [x] recherche locale et mapping valide en priorite, avec deux validations
  humaines explicites, correspondance exacte fournisseur/type/marketplace et
  invalidation automatique lors d'un changement de version Taxonomy;
- [x] dix candidats maximum avec noms et chemins, sans envoyer tout l'arbre;
- [x] schema JSON strict de l'appel 1;
- [x] provider mock avec saisie manuelle;
- [x] generation d'un prompt Chat autonome partageant le contrat du provider
  API, avec emplacement explicite pour la reponse JSON du developpeur;
- [x] provider Responses API active uniquement par token, avec Structured
  Outputs stricts et `store=false`;
- [x] persistance de la proposition, de la preuve, du modele, de l'empreinte
  de requete et des compteurs de tokens disponibles.

Critere de sortie: le meme test de contrat passe en mock et avec le provider API
sur le compte de developpement.

### Phase 6 - Appel LLM 2, champs et images

Livrables:

- [x] chargement lazy de tous les aspects de la seule categorie retenue depuis
  Taxonomy;
- [x] schema strict titre, description factuelle brute, aspects, images et
  image principale;
- [x] prompt Chat autonome exposant tous les aspects, leurs contraintes et la
  liste explicite des champs requis;
- [x] preuves de facts limitees a leur valeur brute, sans cle ni ponctuation
  JSON, avec exemple de sortie RFC 8259 valide dans le prompt;
- [x] propagation de `aspectMaxLength` de Taxonomy au prompt et au validateur,
  avec fallback standard a 65 caracteres lorsqu'il est omis;
- [x] moteur applicatif de modele HTML pour la description eBay; le LLM ne
  produit aucun formatage HTML ou Markdown;
- [x] `null` obligatoire en l'absence de preuve;
- [x] provider mock avec `listing_response.json` manuel;
- [x] fallback mini uniquement selon une regle mesurable: un seul retry de
  l'etape champs apres HTTP 2xx si la sortie structuree est tronquee par
  `max_output_tokens`, non JSON ou invalide pour le contrat; jamais sur la
  categorie, le reseau, timeout, HTTP/quota, refus ou statut operationnel;
- [x] validation que chaque image provient des candidates sources.

Critere de sortie: un draft complet et reproductible est genere sans aucun
appel eBay de publication.

### Phase 7 - Validator Python et review humaine

Livrables:

- [x] validateur deterministe de categorie, aspects, titre, description et images;
- [x] required, `SELECTION_ONLY`, cardinalite MVP, format et valeurs autorisees;
- [x] interface de review comme adaptateur du moteur;
- [x] premier adaptateur CLI JSON, remplacable ulterieurement par des onglets
  `LISTING_REVIEW` et `LISTING_ERRORS` ou une interface Web;
- [x] commandes afficher, exporter, approuver, corriger et rejeter;
- [x] enregistrement proposition versus valeur finale.
- [x] contrat de feedback structure par champ (avant/apres, decision,
  commentaire, reviewer);
- [x] persistance du feedback structure avec horodatage;
- [x] historique immuable des reviews successives d'un meme brouillon;
- [x] aucune correction appliquee automatiquement au prompt ou aux mappings.

Critere de sortie: aucun draft invalide ne peut atteindre `VALIDATED_DRAFT`,
meme en modifiant directement le support de review, et chaque correction reste
exploitable pour les mesures ulterieures.

### Phase 8 - Images (post-MVP brouillon)

Livrables:

- [x] telechargement backend des images approuvees;
- [x] controle type, taille, doublons et disponibilite;
- [x] extraction de toute la galerie Amazon haute resolution, avec
  deduplication des variantes de taille;
- [x] reencodage JPEG/PNG sans EXIF, profil ICC ni metadonnee fournisseur;
- [x] cache par hash, vendeur et URL eBay, avec non-reutilisation a moins de
  24 heures de l'expiration;
- [x] adaptateur d'upload vers eBay Picture Services via la Media API, teste
  sans appel externe, en multipart binaire (`createImageFromFile`) afin de ne
  jamais transmettre l'URL Amazon; l'ancien appel
  Trading `UploadSiteHostedPictures`, deprecie et annonce en fin de vie au
  30 septembre 2026, ne sera pas introduit;
- [x] ordre stable, avec la premiere image comme photo principale;
- [x] aucun transfert d'image sans validation explicite des droits d'usage.
- [x] detection optionnelle des sources video Amazon HLS dans le code source,
  sans conserver les URL `blob:` temporaires;
- [x] collecte par l'extension des sources MP4/HLS HTTPS exposees par le lecteur
  et persistance dans la capture canonique;
- [ ] telechargement/remux MP4, upload Media API et attente de moderation video
  (optionnel et limite aux marketplaces eBay compatibles; `EBAY_FR` ne l'est
  pas actuellement).

Critere de sortie: la meme image n'est pas uploadee plusieurs fois inutilement
pour les publications d'un meme vendeur.

### Phase 9 - Brouillon vendeur eBay (`createItemDraft`)

Livrables:

- [x] politique de routage exigeant un draft interne persiste pour tous les modes;
- [x] bypass limite a la review humaine, jamais au Validator Python;
- [x] prix calcule depuis le prix fournisseur capture et la marge par defaut
  importee du GSheet du shop;
- [x] payload Listing API pur et testable avec `writes_performed=0`;
- [x] appel unique `createItemDraft` apres `VALIDATED_DRAFT` et confirmation;
- [x] stockage de `itemDraftId`, `sellFlowUrl`, payload et detail du calcul prix;
- [x] aucune methode de publication exposee par le client;
- [x] reutilisation locale apres succes et blocage d'une relance automatique
  apres une issue reseau incertaine;
- [x] case extension `Mode developpeur`: CLI si cochee, validation interne et
  `createItemDraft` direct si decochee;
- [ ] confirmer l'acces Limited Release et reconnecter le shop 1 avec le scope
  OAuth ecrit `sell.listing` et confirmer sa compatibilite `createItemDraft`;
- [ ] creer le premier brouillon reel du shop 1 et le relire dans eBay.

Le flux Inventory API suivant est conserve comme travail precedent et comme
base eventuelle du futur mode automatique; ce n'est pas le workflow operateur
actuel, car ses annonces ne sont pas modifiables dans Seller Hub:

- [x] generation d'un SKU canonique `W3I-…`, stable, idempotent, borne a 50
  caracteres et independant du fournisseur et de la marketplace;
- [x] projection locale uniforme des anciens Custom Labels via
  `ebaySkuIdentities`: le SKU canonique est affiche, l'ancien SKU eBay reste un
  alias technique pour les appels Inventory;
- [x] interdiction de relister pour normaliser un SKU historique (aucun nouvel
  Item ID, aucun frais potentiel et aucune perte d'historique);
- [x] `createOrReplaceInventoryItem`;
- [x] `createOffer` non publiee avec marketplace, location et trois policies;
- [x] controle vendeur des frais via Trading avant publication, avec montant
  total non double-compte et avertissement d'estimation;
- [x] `publishOffer` uniquement apres confirmation explicite dans l'extension;
- [x] stockage de SKU, `offerId`, payloads et hashes pour l'Offer non publiee;
- [x] stockage du `listingId`, de l'`offerId` et de la progression apres publication;
- [x] reprise idempotente apres coupure reseau par SKU et `getOffers`;
- [x] retry unique des GET/PUT Inventory sur 5xx, sans retry automatique des
  POST ambigus, avec pause courte, reconciliation GET du SKU
  (`complete`/`partial`/`absent`/`get_failed`), audit persistant et reprise
  manuelle du meme SKU depuis l'extension;
- [x] reprise lazy d'un payload audite sans rappeler Account, Trading ou Media,
  avec blocage si le brouillon, le prix, les images ou la configuration ont
  diverge;
- [x] dry-run applicatif pur qui construit Inventory Item et Offer avec
  `writes_performed=0` et refuse les drafts/configurations invalides.

Critere de sortie: un produit du compte test apparait dans les brouillons eBay,
avec le prix attendu, puis est relu/corrige par le vendeur sans publication API.

### Phase 9b - Palliatif Production a stock nul

- [x] progression persistante et consultable depuis l'extension;
- [x] estimation des frais avant tout `publishOffer`;
- [x] confirmation distincte et annonce Inventory a quantite zero;
- [x] creation/reutilisation du produit et rattachement de l'ItemID en base;
- [x] ajout cible et idempotent dans **Produits** apres la derniere URL de la
  colonne E, puis **Listing** avec reference, ItemID, marge par defaut et
  `Validation req.`, sans effacer les onglets;
- [x] statut `Validation req.` disponible aux shops actifs et exclu des mises a
  jour prix/stock automatiques et CSV;
- [ ] validation reelle du premier flux complet sur le shop 1.

### Phase 10 - Raccordement prix/stock automatique (post-publication)

Les listings crees avec Inventory API doivent ensuite etre revises avec cette
meme API. Le pipeline actuel ne doit donc pas envoyer aveuglement tous les
ItemID a `ReviseInventoryStatus`.

Livrables:

- [x] stocker `apiModel=inventory` ou `apiModel=trading`, marketplace, compte
  OAuth, SKU et `offerId` pour chaque publication connue;
- [x] reutiliser le calcul canonique de `shop.export.get_shop_update_rows`;
- [x] interrupteur automatique separe par shop, desactive par defaut et soumis a
  une connexion OAuth/API active;
- [x] dispatcher paresseux: controle toutes les 5 minutes les produits listes
  dont la derniere mise a jour depasse 12 heures;
- [x] scraping limite aux produits des listings des shops actifs, avec
  deduplication entre shops, sans dependance OAuth/API et avec crawl global
  nocturne mis en pause;
- [x] reprises CAPTCHA persistantes a 5, 10, 15, 30 et 60 minutes;
- [x] publication Trading filtree sur les seules variations de prix ou stock,
  avec etat du dernier succes par shop et ItemID;
- [x] refresh Produits/Listing des shops actifs toutes les 3 heures, sequentiel
  et protege contre les chevauchements;
- [x] bouton manuel `callRefreshProductsSheet` pour enregistrer immediatement un
  ajout Listing ou une modification de marge;
- [x] endpoint CSV conserve, sans scraping synchrone lors de la requete;
- [x] routeur de publication:
  - listing historique -> Trading API ou CSV existant;
  - listing Inventory -> `bulkUpdatePriceQuantity` par SKU/offer;
- [x] conserver les limites, verrous et audits Trading existants;
- [x] tests mixtes avec les deux types de listings dans un meme shop;
- [x] migration progressive Trading vers Inventory par lots de cinq maximum,
  avec dry-run, confirmation explicite et conservation du fallback Trading en
  cas de refus eBay;
- [x] filtre `--listing-id` pour un pilote unitaire sans toucher aux autres
  annonces du shop.

Critere de sortie: le vendeur n'importe jamais de CSV pour les nouveaux
listings, et l'existant continue a etre mis a jour par son canal actuel.

### Phase 10b - Enrolement, decouverte vendeur et convergence Inventory

La connexion OAuth d'un shop prouve l'autorisation du vendeur, mais ne suffit
pas a connaitre de facon fiable toutes ses annonces. L'enrolement doit donc
construire un inventaire distant en lecture seule avant toute migration. Les
marketplaces sont deduites des annonces et Offers reellement trouves; le
vendeur ne declare manuellement que les marketplaces absentes de cet
historique ou celles qu'il souhaite ouvrir ensuite.

Livrables:

- [x] table de routage persistante par shop, ItemID, compte OAuth et marketplace;
- [x] classification initiale des annonces connues des shops 1 et 11 sans
  modifier leur canal de mise a jour;
- [x] nouvelles publications Inventory enregistrees immediatement avec leur
  marketplace, SKU et `offerId`;
- [x] commande de migration en dry-run et pilote limite a un ItemID;
- [x] initialisation du delta prix/stock depuis le baseline API reconcilie au
  cutover, avec exclusion des annonces protegees ou hors marketplace supportee;
- [x] commande d'audit read-only des annonces actives d'un vendeur connecte,
  paginee et rapprochee des routes locales par marketplace, SKU et ItemID;
- [x] mode operatoire dedie a une IA pour l'enrolement OAuth, marketplace,
  policies/location, audit et activations separees d'un shop;
- [x] planification automatique de la decouverte marketplace et de l'audit des
  annonces apres le callback OAuth, avec trois essais maximum et sans activer
  implicitement les ecritures API;
- [x] endpoint UI authentifie exposant le mode `manual_csv`, `connected_csv` ou
  `api`, les produits internes, les captures de l'extension et la decouverte;
- [x] vue Produits dans l'extension avec export CSV conserve pour les shops
  manuels; aucune route UI generique de creation de produit n'est exposee;
- [x] separation stricte: les annonces eBay decouvertes mais non rattachees
  restent `unknown` et ne deviennent jamais automatiquement des produits;
- [x] rapport de reconciliation `nouveau / connu / termine ou absent /
  incoherent`, sans ecriture eBay ni suppression locale;
- [x] choix d'enrolement persistant `api` / `manual_csv`, avec compatibilite des
  shops OAuth deja connectes;
- [x] import Seller Hub CSV idempotent en mode NO API, avec marketplace
  obligatoire, controle strict de `Listing site` et rejet des variations;
- [x] affichage dans l'extension des annonces manuelles liees ou en attente
  d'association avec une source fournisseur;
- [x] interface extension d'association explicite d'une annonce Seller Hub/API
  non liee a la page fournisseur autorisee ouverte; sans cette association et
  son premier contrôle réussi, aucune mise a jour prix/stock
  ne doit etre generee pour la ligne;
- [ ] enrichissement Inventory des annonces inconnues afin de retrouver leur
  `offerId` sans inferer le modele API a partir du seul SKU;
- [ ] politique explicite de conflit lorsqu'un vendeur modifie directement une
  annonce: eBay fait autorite pour l'identite et l'etat, l'application pour le
  prix/stock seulement lorsqu'un mode automatique est actif;
- [ ] pilote de migration d'une seule annonce allemande du shop 1;
- [ ] observation d'au moins un cycle prix/stock, puis migration des deux autres
  annonces allemandes eligibles du shop 1;
- [ ] connexion OAuth, audit et reconciliation du shop 11, limite a `EBAY_GB`;
- [ ] cadence raisonnable: audit manuel a l'enrolement, puis reconciliation
  quotidienne ou a la demande; le dispatcher cinq minutes ne refait jamais un
  inventaire complet du compte.

Ordre de deploiement retenu:

1. initialiser et inspecter les routes internes, sans appel eBay;
2. livrer l'audit vendeur read-only et corriger les ecarts d'identite;
3. executer le dry-run sur un ItemID allemand du shop 1;
4. migrer cet ItemID uniquement, puis verifier Seller Hub et une mise a jour
   prix/quantite par Inventory API;
5. generaliser au shop 1 uniquement apres ce cycle reussi;
6. repeter l'enrolement complet pour le shop 11 avec son propre consentement
   OAuth avant toute migration UK.

Critere de sortie: chaque annonce active possede une route confirmee, aucune
annonce Inventory ne passe par Trading, seules les variations utiles sont
envoyees et une annonce refusee par la migration reste fonctionnelle via son
canal precedent.

### Phase 11 - Mesures et automatisation progressive

Livrables:

- [x] configuration SQLite par shop: integration validee, publication active,
  publication automatique active;
- [x] tous les switches desactives par defaut et dependances imposees en base;
- [x] route manuelle/full-auto testee sans aucun appel eBay;
- [ ] taux d'acceptation categorie sans correction;
- [ ] taux d'acceptation titre et aspects;
- [ ] required manquants;
- [ ] valeurs rejetees par Python;
- [ ] erreurs eBay et taux de succes apres retry;
- [ ] cout et tokens par appel LLM;
- [ ] mappings categorie valides et reutilisables.
- [ ] corrections par champ et par type de produit;
- [ ] historique du nombre de reviews successives avant validation;

Apres 200 a 500 listings, ces mesures permettront de definir les cas pouvant
eventuellement pre-remplir plus justement les brouillons. La suppression de la
review ou la publication automatique demandera une decision explicite, un seuil
mesurable et un nouveau coupe-circuit; elle n'appartient pas au MVP.

Le passage en full-auto est une option propre a chaque shop. Elle ne devient
possible qu'apres validation explicite de l'integration eBay et activation de
la publication pour ce shop.

Consultation de la configuration interne (cette commande ne publie rien):

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_listing_shop.py \
  status --shop-id 11
```

Exemple validant l'intégration eBay:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_listing_shop.py configure \
  --shop-id 11 \
  --integration-validated yes
```

## 9. Arborescence de code proposee

```text
projects/seller_workspace/services/ebay/
  rest_client.py
  app_tokens.py
  taxonomy/
    client.py
    repository.py
    sync.py
  listing/
    models.py
    repository.py
    source_adapters.py
    category_resolver.py
    validator.py
    images.py
    publisher.py
    workflow.py
  llm/
    base.py
    openai_provider.py
    mock_provider.py
    schemas.py
    prompts/
      category_v1.txt
      listing_fields_v1.txt

projects/seller_workspace/scripts/maintenance/
  sync_ebay_taxonomy.py
  prepare_ebay_listing.py
  publish_approved_ebay_listing.py

tests/
  fixtures/ebay_listing_llm/
```

Cette structure complete `projects/seller_workspace/services/ebay/` sans modifier le client Trading XML
qui sert deja aux mises a jour historiques.

## 10. Strategie de tests

- tests unitaires purs pour chaque schema et chaque validation;
- tests de contrat executes contre mock et provider API;
- enregistrements eBay nettoyes de tout token pour les replays;
- tests d'idempotence pour Inventory Item, Offer et publication;
- tests des trois marketplaces;
- tests de deux vendeurs distincts;
- test de concurrence et reprise apres interruption;
- test de non-regression CSV/Trading a chaque phase;
- aucun test CI ne consomme le LLM ou n'ecrit chez eBay par defaut.

Les tests externes doivent porter un marqueur explicite et exiger deux
activations separees, par exemple `RUN_EBAY_LIVE_TESTS=1` et
`EBAY_LISTING_LLM_MODE=api`.

## 11. Ordre recommande pour une premiere tranche verticale

Pour obtenir rapidement une preuve de bout en bout sans surconstruire:

1. etendre les scopes sur le shop 1;
2. configurer une marketplace, EBAY_GB, ses policies et sa location;
3. synchroniser l'arbre EBAY_GB;
4. utiliser une seule categorie test et charger ses aspects;
5. saisir un produit manuellement dans `input.json`;
6. executer les deux appels en mode mock;
7. valider le draft en Python;
8. executer les deux appels avec le token LLM de developpement;
9. approuver manuellement;
10. publier un seul listing de test;
11. verifier sa mise a jour prix/stock via Inventory API;
12. generaliser ensuite a FR, DE et aux comptes vendeurs.

## 12. Hors scope MVP

- variations et InventoryItemGroup;
- auto-publication;
- publication de l'extension Chrome sur le Chrome Web Store;
- embeddings ou moteur vectoriel;
- synchronisation bulk de tous les aspects eBay;
- interface web complete;
- generation libre d'informations sans preuve;
- reutilisation automatique d'images sans verification des droits;
- migration immediate de tous les listings Trading existants vers Inventory.

## 13. Points a trancher au moment de leur phase

- support exact de review: nouveau GSheet dedie ou petite interface interne;
- regle de fallback nano vers mini;
- format final de description eBay;
- politique de conservation des payloads sources;
- droits de reutilisation des images fournisseurs;
- families de produits autorisees pour la premiere tranche verticale;
- activation ou non du calcul prealable des frais eBay.

Ces choix ne bloquent pas les phases 0 a 4.

## 14. Definition de termine du MVP

Le MVP est termine lorsque:

- un produit source devient un `CanonicalProduct`;
- les deux appels LLM fonctionnent en mock et par token API;
- la categorie, les champs et toutes les images, dont la premiere photo, sont
  conserves dans un draft;
- Python refuse toute donnee incompatible avec les metadata eBay;
- un humain peut accepter, corriger ou rejeter chaque brouillon;
- la proposition, la version finale et chaque correction sont conservees;
- un brouillon valide atteint `VALIDATED_DRAFT` sans appel eBay d'ecriture;
- les retours sont mesurables sans modifier automatiquement les prompts;
- le CSV et les listings Trading existants restent operationnels.

La publication, la reprise idempotente et le raccordement automatique
prix/stock constituent le jalon suivant, apres validation repetee de la qualite
des brouillons.

## 15. Palliatif `createItemDraft`: annonce à stock nul

- [x] isoler `publishOffer`, `updateOffer`, `withdrawOffer` et `deleteOffer`
  dans une frontière Inventory API dédiée;
- [x] imposer quantité zéro dans l'Inventory Item et l'Offer avant création;
- [x] persister `offerId`, `listingId`, payloads complets et journal de chaque
  transition;
- [x] bloquer les retries automatiques après une écriture distante ambiguë;
- [x] vérifier Business Policies, policies configurées et Inventory Location
  avant toute création;
- [x] fournir un assistant d'enrôlement qui vérifie les trois scopes OAuth,
  effectue l'opt-in explicite et ne crée policies/location qu'à partir des
  choix et de l'adresse réelle du vendeur;
- [x] calculer le prix avec la marge/devise du shop importées du GSheet;
- [x] fournir les commandes séparées `create`, `publish`, `activate`, `reject`
  et `status`;
- [x] protéger le flux par un flag Sandbox et un second opt-in Production;
- [x] couvrir le cycle de vie avec des doubles d'API Sandbox;
- [x] fournir un contrôle croisé non publiant via Trading
  `VerifyAddFixedPriceItem`, avec `ItemID=0`;
- [x] créer l'offre Inventory non publiée puis utiliser `getListingFees` avant
  confirmation, afin d'intégrer le contexte réel du compte vendeur;
- [ ] exécuter le scénario complet sur un vrai vendeur Sandbox et consigner
  publication zéro, non-achat, activation et retrait;
- [ ] décider explicitement de l'activation Production après revue des frais;
- [ ] remplacer ce mécanisme par `createItemDraft` dès l'accès Limited Release.

Limite structurante: les annonces Inventory API ne sont pas modifiables dans
Seller Hub. La correction humaine reste donc obligatoire dans le brouillon
interne avant `publish`; les mises à jour post-publication passent uniquement
par Inventory API. Voir `projects/seller_workspace/docs/EBAY_PENDING_OFFER_REVIEW.md`.

## 16. References techniques officielles

- eBay Taxonomy API:
  https://developer.ebay.com/develop/api/buy/taxonomy_api
- eBay Inventory API:
  https://developer.ebay.com/api-docs/sell/inventory/static/overview.html
- eBay Business Policies:
  https://developer.ebay.com/api-docs/sell/static/seller-accounts/business-policies.html
- OpenAI Responses API:
  https://developers.openai.com/api/reference/cli/resources/responses/methods/create
- OpenAI GPT-5.4 nano:
  https://developers.openai.com/api/docs/models/gpt-5.4-nano
