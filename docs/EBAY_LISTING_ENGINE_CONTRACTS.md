# eBay Listing Engine - Contrats d'implementation

Ce document transforme la roadmap en interfaces implementables. Les signatures
sont les contrats cibles; elles peuvent etre enrichies, mais leur sens ne doit
pas changer sans mettre a jour les schemas JSON et les tests de contrat.

## 1. Regles transverses

- Une fonction metier ne lit pas directement les variables d'environnement.
- Les clients HTTP ne contiennent aucune regle de validation metier.
- Les repositories sont les seuls composants autorises a lire/ecrire SQLite.
- Le provider LLM ne connait ni SQLite, ni Flask, ni eBay.
- Le mode mock et le mode API retournent exactement les memes types.
- Les validateurs Python sont executes meme lorsque le JSON respecte son
  schema.
- Toute fonction d'ecriture eBay doit etre idempotente ou disposer d'une cle
  d'idempotence locale.
- Aucun token, prompt complet ou payload source brut ne doit etre affiche dans
  les logs.

## 2. Payload de developpement

Schema: `projects/seller_workspace/contracts/ebay_listing/development_input.schema.json`.

Exemple: `projects/seller_workspace/examples/ebay_listing_dev/input.json`.

Le payload manuel contient tout ce qui est normalement produit par les phases
precedentes:

```text
marketplace_id
source
category_candidates
aspects_by_category
```

`aspects_by_category` est volontairement fourni dans le payload de
developpement. En production, ces definitions seront chargees depuis le cache
Taxonomy apres l'appel LLM 1.

## 3. Domaine et parsing

Module cible: `projects/seller_workspace/services/ebay/listing/models.py`.

### `adapt_amazon_response(response, source_url) -> AdaptedAmazonSource`

Module: `projects/seller_workspace/services/ebay/listing/amazon_source.py`.

Input:

- reponse HTTP compatible `requests.Response` deja obtenue par le client Amazon
  existant;
- URL produit Amazon contenant un ASIN.

Output:

- `raw_payload`: titre, description, puces, faits, images et references video
  HLS eventuelles tels qu'extraits, statut HTTP et empreinte SHA-256 du HTML;
- `canonical_product`: `CanonicalProduct` independant d'Amazon, avec URL stable
  et ASIN normalise. Les variantes Amazon d'une meme image sont reduites a
  l'URL originale unique; les URL `blob:` propres a l'onglet sont ignorees au
  profit de leur source HTTPS `.m3u8` lorsqu'elle figure dans le code source.

Erreurs:

- `ListingContractError` pour URL invalide, erreur HTTP, CAPTCHA, contexte UK
  non confirme, titre ou image principale absente.

L'adaptateur ne refait pas de requete, ne lance pas le LLM et n'ecrit ni dans
SQLite ni dans eBay.

Amazon et VEVOR implementent desormais le contrat commun `SourceAdapter`. Le
registre `projects/seller_workspace/services/ebay/listing/source_adapters/registry.py` selectionne
l'adaptateur uniquement apres validation de la whitelist HTTPS. L'adaptateur
VEVOR produit le meme `CanonicalProduct` a partir du JSON-LD, d'OpenGraph et de
l'identifiant stable `p_...`. La procedure d'extension est documentee dans
`projects/seller_workspace/docs/EBAY_LISTING_SOURCE_ADAPTERS.md`.

### `POST /api/ebay/listing-sources`

Module: `projects/seller_workspace/services/ebay/listing/capture_api.py`.

Input:

- entete `Authorization: Bearer <shopParameters.token>`;
- JSON `shopId: int`, `url: str`, `html: str`;
- le DOM HTML est limite a 8 Mio et doit representer une fiche d'un fournisseur
  present dans la whitelist extension et serveur.

Output `201`:

- `captureId` et `productDraftId` persistants;
- identite, titre, nombre d'images et nombre de videos de la source canonique;
- nombres d'octets et d'elements retires lors du nettoyage;
- `nextStep: CATEGORY`.

Le handler ne fait aucune requete fournisseur. Il resout le `SourceAdapter`,
retire scripts, styles, contenu embarque et handlers, puis appelle
`create_product_source`. Le HTML complet et le HTML nettoye ne sont pas
persistes; seuls leurs empreintes et les champs structures le sont.
Le LLM ne recoit ensuite que le `CanonicalProduct`.

Erreurs:

- `400` pour un contrat JSON incomplet;
- `401` lorsque le Shop ID et le token ne correspondent pas;
- `413` lorsque le DOM depasse la limite;
- `422` lorsque la page est invalide, incomplete ou contient un CAPTCHA.

### Assistant Chat manuel de l'extension

Module: `projects/seller_workspace/services/ebay/listing/assisted_chat_api.py`.

Les trois endpoints exigent le meme Bearer token que la capture, ainsi que
`shopId`, `productDraftId` et `marketplaceId`. Le `productDraftId` doit avoir
ete capture par ce shop.

- `POST /api/ebay/listing-assistant/category-prompt`: renvoie le premier prompt
  Chat autonome et ne persiste aucun resultat LLM;
- `POST /api/ebay/listing-assistant/listing-prompt`: recoit
  `categoryResponse`, valide le contrat, le candidat et sa preuve, confirme la
  categorie et renvoie le prompt contenant les aspects de cette seule
  categorie;
- `POST /api/ebay/listing-assistant/complete`: recoit `categoryResponse` et
  `listingResponse`, rejoue les deux contrats et le Validator, audite les runs
  `manual-chat`, puis cree un brouillon interne `NEEDS_REVIEW`.

Ces endpoints n'appellent jamais un LLM et n'ecrivent jamais dans eBay. Le Chat
temporaire `https://chatgpt.com/?temporary-chat=true` est ouvert au premier plan
par l'extension (même chat pour les deux JSON, puis fermeture de l'onglet), qui
soumet le prompt et extraie le JSON du dernier tour
assistant. Cette automation DOM est un pont de test ponctuel: elle ne remplace
pas l'API / structured output en production, et un repli manuel (presse-papiers
+ onglet au premier plan) reste disponible si l'UI ChatGPT change. Les
textarea de l'extension restent la source relue avant `listing-prompt` et
`complete`.

### `create_product_source(raw_payload, product) -> StoredProductSource`

Module: `projects/seller_workspace/services/ebay/listing/repository.py`.

Persiste atomiquement la preuve extraite dans `ebaySourceCaptures`, puis le
produit normalise dans `ebayProductDrafts`. Cette operation doit preceder le
premier appel LLM. Les captures sont immuables; une nouvelle observation cree
une nouvelle capture au lieu d'ecraser la precedente.

### `parse_development_input(payload) -> DevelopmentListingInput`

Input:

- `payload: Mapping[str, object]`, JSON deja decode.

Output:

- `DevelopmentListingInput` immuable contenant marketplace, produit canonique,
  candidats et aspects indexes par categorie.

Erreurs:

- `ListingContractError` si un champ manque, a un mauvais type, si une URL est
  vide, si une categorie est dupliquee ou si une definition d'aspect est
  incoherente.

### `parse_category_resolution(payload) -> CategoryResolution`

Input:

- JSON conforme a `category_response.schema.json`.

Output:

- categorie choisie, raison et preuve.

### `parse_listing_proposal(payload) -> ListingProposal`

Input:

- JSON conforme a `listing_response.schema.json`.

Output:

- titre, description, propositions d'aspects, images ordonnees et image
  principale.

## 4. Provider LLM

Module abstrait: `projects/seller_workspace/services/ebay/llm/base.py`.

### `resolve_category(request) -> CategoryResolution`

Input `CategoryResolutionRequest`:

- marketplace;
- titre, description et faits canoniques;
- candidats categorie limites a leurs identifiants, noms et chemins.

Output:

```json
{
  "selected_category_id": "15709",
  "reason": "...",
  "evidence": "..."
}
```

### `prepare_listing(request) -> ListingProposal`

Input `ListingPreparationRequest`:

- produit canonique;
- categorie deja validee;
- definitions completes de tous les aspects, avec `required`, mode,
  cardinalite et valeurs autorisees;
- URLs d'images candidates.

Les enumerations Taxonomy de plus de cinquante valeurs restent completes dans
le cache et le Validator Python. Le contrat LLM n'expose que les valeurs dont
le libelle est explicitement retrouve dans la source; sans correspondance, le
LLM doit renvoyer `null`. Cette optimisation concerne notamment le pays
d'origine et ne doit jamais etre confondue avec les destinations de livraison
du vendeur, gerees par sa Fulfillment Policy.

Output:

```json
{
  "title": "...",
  "description": "texte factuel brut, sans HTML ni Markdown",
  "aspects": [
    {"name": "Brand", "value": "Nike", "evidence": "NIKE"}
  ],
  "images": ["https://.../main.jpg"],
  "primary_image": "https://.../main.jpg"
}
```

### `category_prompt_contract` / `listing_fields_prompt_contract`

Module: `projects/seller_workspace/services/ebay/llm/prompt_contracts.py`.

Input: la meme requete typee que le provider API. Output:
`ListingPromptContract` contenant instructions versionnees, contexte source
nettoye, schema JSON strict et nom de schema. `render_chat_prompt(contract)`
produit le fichier texte autonome a coller dans un Chat. Le provider API
consomme le meme objet de contrat, ce qui evite toute divergence entre dev et
production.

### `render_ebay_description(proposal, template_name="default_v1") -> str`

Module: `projects/seller_workspace/services/ebay/listing/description_engine.py`.

Input: titre, description factuelle non formatee et aspects deja valides.
Output: HTML deterministe et echappe selon le modele applicatif choisi. Le
Validator refuse HTML et blocs Markdown dans la reponse LLM; seul ce moteur est
autorise a produire la description eBay formatee.

### `MockListingLlmProvider`

Constructeur:

```python
MockListingLlmProvider(category_response_path, listing_response_path)
```

Comportement:

- lit les deux fichiers fournis par le developpeur;
- n'effectue aucun appel reseau;
- parse les reponses avec les memes fonctions que le provider API;
- restaure les liens d'image transformes en Markdown par un Chat uniquement
  lorsqu'ils correspondent exactement a une image candidate de la source;
- ne corrige aucune autre donnee mock invalide et refuse toujours une URL
  d'image etrangere.

### `OpenAiListingLlmProvider`

Constructeur cible:

```python
OpenAiListingLlmProvider(
    api_key: str,
    category_model: str,
    fields_model: str,
    fallback_model: str | None,
    timeout_seconds: float,
)
```

Comportement cible:

- utilise Responses API avec Structured Outputs (implemente);
- un appel stateless pour chaque etape;
- `store=False` par defaut;
- retourne les types metier, jamais la reponse SDK brute;
- refuse de demarrer si `api_key` est vide;
- le fallback est limite a un seul second appel pour l'etape champs, uniquement
  apres une reponse HTTP 2xx dont la sortie structuree est tronquee par
  `max_output_tokens`, non JSON ou invalide pour le contrat type;
- aucun fallback pour la categorie, le reseau, les timeouts, les erreurs HTTP
  (authentification et quota inclus), les refus ou un statut operationnel;
- une valeur vide de `fallback_model`, ou le meme modele que `fields_model`,
  desactive le fallback;
- expose uniquement les metadonnees techniques du dernier run (etape, modele,
  identifiant et tokens), jamais le token ni le prompt dans les logs.

## 5. Validation metier

Module cible: `projects/seller_workspace/services/ebay/listing/validator.py`.

### `validate_category_resolution(request, result) -> None`

Valide que:

- l'identifiant retourne fait partie des candidats;
- le candidat est une categorie leaf;
- raison et preuve ne sont pas vides.

Erreur:

- `ListingValidationError` avec une liste stable de codes d'erreur.

### `validate_listing_proposal(request, proposal) -> None`

Valide que:

- `primary_image` est la premiere valeur de `images`;
- chaque image appartient aux URLs candidates;
- chaque aspect propose existe dans la definition eBay;
- chaque aspect n'apparait qu'une fois;
- `SELECTION_ONLY` respecte `allowed_values`;
- tous les aspects required possedent une valeur non vide;
- une valeur non nulle possede une preuve non vide;
- une valeur nulle possede une preuve nulle;
- les limites du titre et de la description sont respectees.

Pour la creation de `NEEDS_REVIEW`,
`validate_listing_proposal_for_review` applique les memes contraintes mais
conserve en `null` un aspect required absent de la source afin que l'humain le
corrige ou rejette le brouillon. `validate_listing_proposal` reste strict et
doit encore refuser ce brouillon avant toute publication.

Output:

- aucun retour en cas de succes;
- `ListingValidationError` contenant tous les problemes, pas seulement le
  premier.

### `validate_approved_draft(draft, metadata, seller_config) -> ValidationReport`

Input:

- draft corrige par l'humain;
- metadata Taxonomy courantes;
- configuration vendeur/marketplace.

Output:

```python
ValidationReport(valid: bool, errors: tuple[ValidationIssue, ...])
```

Cette validation est obligatoire juste avant le premier appel eBay d'ecriture.

## 6. Orchestration de preparation

Module cible: `projects/seller_workspace/services/ebay/listing/workflow.py`.

### `prepare_listing_draft(source, marketplace_id, provider, taxonomy, repository) -> PublicationDraft`

Sequence:

1. convertir la source en `CanonicalProduct`;
2. charger les candidats locaux;
3. appeler `resolve_category`;
4. valider la categorie;
5. charger les aspects de la categorie;
6. appeler `prepare_listing`;
7. valider la proposition;
8. persister le draft en `NEEDS_REVIEW`.

Output:

- `PublicationDraft` persiste et relisible;
- aucun appel Inventory API.

Implementation persistante actuelle:

### `prepare_persisted_listing_draft(product_draft_id, shop_id, marketplace_id, provider, taxonomy) -> StoredListingDraft`

Input:

- identifiant d'un `ebayProductDrafts` deja canonique;
- shop et marketplace cibles;
- provider mock ou OpenAI respectant le meme contrat;
- resolver Taxonomy lazy.

Output:

- brouillon interne `NEEDS_REVIEW`, relie au produit source;
- un run audite `CATEGORY` et un run audite `FIELDS`;
- aucune ecriture Inventory/Trading eBay.

Budget eBay froid: controle quotidien de version et une suggestion ciblee,
puis un chargement d'aspects pour la seule categorie retenue. Les executions
suivantes reutilisent les caches selon leurs TTL. Dix candidats maximum sont
envoyes au LLM. Une categorie deja validee est egalement reutilisee lorsque
l'empreinte complete de son entree est identique; corriger uniquement le second
payload ne relance donc pas l'appel LLM categorie.

La validation humaine fait passer ce brouillon a `VALIDATED_DRAFT`. Elle ne
declenche aucun appel eBay et ne vaut pas autorisation de publication.

### `build_draft_review_feedback(proposed, final, decision, reviewer, comment) -> DraftReviewFeedback`

Input:

- snapshot du brouillon propose par le moteur;
- snapshot final corrige, obligatoire uniquement pour `CORRECT`;
- decision `ACCEPT`, `CORRECT` ou `REJECT`;
- identifiant du reviewer et commentaire optionnel.

Output:

- decision et reviewer;
- proposition et version finale;
- liste stable des changements par chemin de champ, avec valeur avant/apres;
- horodatage ajoute par la couche de persistance.

Les evenements de review sont immuables. Ils alimentent les mesures et les
futures evolutions de prompts/mappings, mais aucune correction n'est appliquee
automatiquement au moteur.

`ACCEPT` produit `VALIDATED_DRAFT` et `REJECT` produit `REJECTED`. `CORRECT`
produit `NEEDS_REVALIDATION`, sauf lorsque l'adaptateur a deja recharge les
metadata eBay et applique le Validator Python avant l'ecriture atomique; dans
ce cas la review corrigee produit directement `VALIDATED_DRAFT`.

### `create_listing_draft(shop_id, draft) -> StoredListingDraft`

Input:

- shop proprietaire du brouillon;
- `PreparedListingDraft` en etat `NEEDS_REVIEW`.

Output:

- identifiant SQLite du brouillon;
- snapshots original et courant;
- statut et compteur de reviews.

### `record_draft_review(draft_id, feedback) -> StoredDraftReviewEvent`

Input:

- identifiant du brouillon;
- feedback construit sur son snapshot courant.

Output:

- evenement immuable avec sequence, decision, corrections et horodatage;
- mise a jour atomique du snapshot courant et du statut du brouillon.

La fonction refuse une review obsolete si le brouillon a change depuis son
chargement.

### `validate_human_corrected_listing_proposal(request, proposal, corrected_aspect_names)`

Revalide une correction humaine avant `VALIDATED_DRAFT`. Toutes les contraintes
eBay et de provenance restent bloquantes. Une preuve externe est admise
uniquement pour un aspect effectivement modifie par l'humain; le reviewer, son
commentaire, la valeur avant/apres et la preuve restent inscrits dans
`ebayDraftReviewEvents`.

### `build_persisted_listing_review_request(draft_id, taxonomy)`

Recharge la source canonique liee au brouillon, confirme lazy la categorie et
ses aspects, puis reconstruit le contexte du Validator sans appel eBay
d'ecriture.

## 6.1 Passage obligatoire par le draft interne

Le terme `draft` designe exclusivement `ebayListingDrafts` dans SQLite. Aucun
draft eBay n'est cree ou necessaire pour preparer, tester, valider ou corriger
les donnees.

Une integration de publication future ne peut recevoir ni un payload source ni
une proposition LLM directement. Son unique entree metier est un
`StoredListingDraft` possedant un `draft_id` persiste.

### `get_shop_integration_settings(shop_id) -> ShopIntegrationSettings`

Output:

- `integration_validated`;
- date de validation de l'integration.

Sans ligne en base, l'integration est non validee.

### `save_shop_integration_settings(settings) -> ShopIntegrationSettings`

Enregistre uniquement la validation technique de l'integration. Le mode de
publication est choisi annonce par annonce dans l'extension.

L'ancien routage global review/full-auto a ete retire pour ne pas doubler le
choix explicite de l'operateur dans l'extension.

### `prepare_development_draft(input_path, provider) -> PreparedListingDraft`

Variante sans SQLite ni eBay pour le developpement du contrat:

- charge `input.json`;
- utilise les candidats et aspects du fichier;
- execute les deux appels du provider;
- applique tous les validateurs disponibles;
- retourne un objet serialisable sur stdout.

## 7. Taxonomy

Modules cibles: `projects/seller_workspace/services/ebay/taxonomy/`.

Regle generale: cache local d'abord. Le client applicatif ne telecharge pas
l'arbre complet et ne fait aucun appel par produit lorsque les donnees locales
sont encore valides.

### `get_default_tree_metadata(marketplace_id) -> CategoryTreeMetadata`

Output:

- `category_tree_id`;
- `category_tree_version`.

Budget: au plus un appel par marketplace et par periode de 24 heures. Les
produits d'un meme run reutilisent tous le meme resultat.

### `get_category_candidates(marketplace_id, query) -> tuple[CategoryCandidate, ...]`

Sequence:

1. reutiliser un mapping humain deja confirme pour le type produit;
2. sinon chercher dans les suggestions et chemins locaux;
3. uniquement sur cache miss, appeler `getCategorySuggestions`;
4. stocker les feuilles retournees, leurs ancetres, la requete normalisee et la
   version du tree.

Budget chaud: zero appel. Budget froid: un appel suggestions, auquel peut
s'ajouter le controle quotidien de version.

Les requetes sont normalisees (Unicode, casse et espaces), mises en cache 30
jours lorsqu'elles ont des resultats et six heures lorsqu'elles sont vides. Une
version de tree differente rend automatiquement les anciennes suggestions
inaccessibles sans exiger leur suppression immediate.

### Memoire des categories acceptees

Apres validation du premier prompt, la feuille acceptee est memorisee dans
`ebayTaxonomyCategoryMemory`. La categorie eBay est scopee par marketplace et
version de Taxonomy; le terme gagnant et une signature de famille produit sans
dimensions, puissance ni reference de variante servent d'indices de
reutilisation.

Pour le premier cycle d'un produit similaire, la feuille memorisee est
reconfirmee puis devient l'unique candidat prioritaire. Cela evite un appel de
suggestions et les cycles `refined_query`. GPT doit encore verifier sa
compatibilite. S'il demande un raffinement, la memoire n'est plus injectee dans
les cycles suivants et la recherche eBay normale reprend. Une regeneration
conserve toujours la categorie de l'annonce live comme priorite superieure.

Les relances du meme produit ne gonflent pas le score: seules les sources
distinctes augmentent le compteur. Un changement de marketplace ou de version
de Taxonomy isole automatiquement les anciennes associations.

### Categories observees dans les annonces eBay actives

Sans memoire positive, le premier cycle interroge le Browse API eBay sur la
marketplace cible. La recherche utilise, dans l'ordre, un GTIN, la combinaison
marque + MPN, le type produit puis une signature courte du titre. Deux recherches
au maximum sont autorisees. La categorie dominante et les categories des
annonces comparables sont classees, puis trois feuilles au maximum sont
reconfirmees par Taxonomy avant d'etre envoyees au prompt.

Les resultats positifs sont conserves 30 jours dans
`ebayBrowseCategoryDiscoveries`; les recherches vides six heures. Si Browse est
indisponible ou ne fournit aucune feuille exploitable, le flux existant
`getCategorySuggestions` reprend sans bloquer la creation. Lorsqu'une categorie
Browse est acceptee, sa requete devient le terme gagnant de la memoire positive.

Le retro-apprentissage utilise uniquement les listings `active` et `linked` du
shop qui possedent encore un produit fournisseur et une categorie. Les annonces
terminees ou non suivies sont exclues. Une categorie issue d'une requete deja
rejetee peut terminer le traitement courant, mais n'est jamais promue dans la
memoire positive. La commande est:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/backfill_ebay_category_memory.py --shop-id 1
```

### `confirm_category_leaf(marketplace_id, category_id) -> CategoryRecord`

- une suggestion leaf issue de la version courante est deja confirmee;
- une categorie locale confirmee pour la version courante ne produit aucun appel;
- sinon seulement, appeler `getCategorySubtree` sur cette categorie;
- ne jamais telecharger l'arbre complet pour confirmer une seule categorie.

Les misses concurrents sont regroupes par un verrou de processus et le cache
est relu apres acquisition du verrou. Un meme run ne doit donc pas emettre deux
requetes identiques.

### `get_or_refresh_category_aspects(marketplace_id, category_id) -> tuple[AspectDefinition, ...]`

Comportement:

- cache valide: retourne SQLite;
- cache absent/perime: appelle eBay, remplace les aspects, retourne le cache;
- l'appel n'est permis qu'apres confirmation d'une categorie leaf;
- aucun appel LLM.

Budget: zero appel sur cache valide, un seul `getItemAspectsForCategory` sur
cache miss ou TTL expire. Aucun `fetchItemAspects` bulk au MVP.

### `run_with_category_aspects_retry(marketplace_id, category_id, operation, is_metadata_error)`

Execute `operation` avec les aspects locaux. Si et seulement si l'erreur est
identifiee comme une erreur de metadata eBay par `is_metadata_error`, le cache
de cette categorie est invalide, recharge par un appel cible, puis l'operation
est executee une seconde et derniere fois. Toute autre erreur, ou l'erreur du
second essai, est propagee sans nouveau retry.

## 8. Configuration vendeur

Module cible: `projects/seller_workspace/services/ebay/listing/seller_config.py`.

### `get_seller_marketplace_config(ebay_account_id, marketplace_id) -> SellerMarketplaceConfig | None`

Output:

- payment policy ID;
- return policy ID;
- fulfillment policy ID;
- inventory location key;
- enabled.

### `initialize_seller_marketplace_config_schema(database, backup_dir) -> SchemaChangeResult`

Input:

- chemin de la base SQLite;
- repertoire de sauvegarde.

Output:

- nom de migration;
- chemin de la sauvegarde coherente creee avant le changement de schema.

### `save_seller_marketplace_config(config) -> SellerMarketplaceConfig`

Input:

- identifiant du compte eBay;
- marketplace;
- IDs des policies de paiement, expedition et retour;
- cle de l'inventory location;
- activation explicite, desactivee par defaut.

Output:

- configuration complete enregistree pour le couple compte/marketplace.

La CLI verifie auparavant que chaque ID est retourne par eBay pour ce vendeur
et cette marketplace. Elle ne selectionne et ne cree aucune ressource
automatiquement.

### `validate_seller_marketplace_config(config) -> ValidationReport`

La configuration est invalide si une policy ou la location manque. La fonction
ne cree jamais automatiquement une policy en production.

## 9. Images

Module cible: `projects/seller_workspace/services/ebay/listing/images.py`.

### `download_and_hash_image(url, http) -> SourceImage`

Output:

- contenu reencode, MIME type, dimensions et SHA-256 du contenu nettoye.

Le telechargement est streame et borne a 12 Mio. Le contenu reel est inspecte
avec Pillow; le header HTTP ne suffit pas a valider le format. La somme largeur
et hauteur est bornee a 15 000 pixels. Les variantes de redimensionnement d'une
meme URL Amazon sont normalisees vers l'identite media originale. L'image est
decodee puis reencodee en JPEG ou PNG sans EXIF, profil ICC, commentaire ni
autre metadonnee source avant calcul du hash et transfert.

### `prepare_approved_images(urls, http) -> PreparedImageSet`

Preserve l'ordre approuve, telecharge une seule fois chaque identite media et
omet les doublons d'URL normalisee ou de contenu SHA-256. La premiere image
unique reste la photo principale.

### `get_or_upload_ebay_image(account_id, source_image, client, repository) -> EbayImage`

Comportement:

- retourne le cache pour le meme compte et hash;
- sinon upload EPS avec la Media API puis persiste l'URL eBay;
- ne change jamais l'ordre des images approuvees.

L'appel Trading `UploadSiteHostedPictures` ne doit pas etre implemente: eBay
l'a deprecie au profit de `commerce/media/v1_beta/image` et annonce son arret
au 30 septembre 2026.

### `EbayMediaClient.create_image_from_file(content, filename, mime_type) -> EbayMediaImage`

Effectue `POST /commerce/media/v1_beta/image/create_image_from_file` en
`multipart/form-data` avec le scope vendeur `sell.inventory`. Seuls les octets
reencodes sont transmis: eBay ne recoit jamais l'URL Amazon. Le client capture
`image_id`, URL EPS et expiration, et ne retente qu'une fois apres un HTTP 401
et rafraichissement OAuth. `create_image_from_url` reste disponible pour
compatibilite mais n'est plus utilise par le workflow de publication.

### Videos fournisseur optionnelles

`CanonicalProduct.videos` conserve les sources HTTPS detectees (HLS Amazon ou
MP4 VEVOR). Les playlists HLS ne sont pas uploadees. Un MP4 HTTPS est telecharge,
envoye via `createVideo` + `uploadVideo`, puis attache dans `product.videoIds`.
La moderation eBay peut rester `PROCESSING` au moment de la publication: un
echec video n'empeche jamais le transfert des images. Une URL `blob:` n'est
jamais persistee car elle cesse d'exister avec l'onglet Chrome.

### `EbayImageRepository`

Le cache `ebayListingImageCache` est indexe par compte eBay et SHA-256 source.
Une URL expirant dans moins de 24 heures n'est pas reutilisee. Le meme contenu
peut donc etre partage par plusieurs listings du meme vendeur sans upload
supplementaire, mais jamais entre deux comptes vendeurs.

### `get_or_upload_ebay_image(...) -> CachedEbayImage`

Exige `rights_confirmed=True` avant meme la consultation/upload, reutilise le
cache valide ou appelle la Media API et persiste le resultat. La variante batch
traite les images sequentiellement et conserve l'ordre approuve.

## 10. Brouillon vendeur eBay

### `build_item_draft_preparation(stored, draft, source, pricing, condition="NEW") -> ItemDraftPreparation`

Inputs:

- brouillon interne au statut `VALIDATED_DRAFT`;
- capture fournisseur immuable contenant `source_price` et `source_currency`;
- marge par defaut et devise du shop synchronisees depuis le GSheet;
- condition eBay.

Output:

- payload `createItemDraft` avec categorie, condition, format fixe, titre,
  description HTML generee par l'application, aspects et images;
- prix de vente arrondi a deux decimales selon
  `source_price * shop_default_margin`;
- detail auditable du prix source, de la marge et de la devise cible;
- `writes_performed=0`.

La fonction ne possede aucun client reseau. Une capture ancienne sans prix est
refusee et doit etre refaite.

### `EbayItemDraftClient.create_item_draft(payload, marketplace_id) -> CreatedItemDraft`

Effectue uniquement `POST /sell/listing/v1_beta/item_draft`, rafraichit une
fois le token apres HTTP 401 et renvoie `item_draft_id`, `sell_flow_url` et
`sell_flow_native_uri`. Le client n'expose aucune operation de publication.
Le contrat historique attend `sell.item.draft`. Comme il n'est pas attribue a
l'application, la couche accepte aussi le scope ecrit moderne `sell.listing`
pour un test controle. Cette compatibilite n'est consideree valide qu'apres un
HTTP 201; `403` ou `insufficient_scope` signifie qu'eBay doit activer l'acces.

### `submit_item_draft(...) -> ItemDraftSubmissionResult`

Persiste le payload et le calcul de prix avant l'appel externe, puis l'identifiant
eBay apres HTTP 201. Un succes est reutilise sans nouvel appel. Une erreur a
issue incertaine bloque toute relance automatique afin d'eviter un doublon; un
operateur doit verifier les brouillons eBay.

## 11. Publication future

Module cible: `projects/seller_workspace/services/ebay/listing/publisher.py`.

### `build_inventory_item_payload(draft, images) -> dict`

Output:

- payload JSON pur et testable sans reseau;
- disponibilite, condition, titre, description courte (max 4000 caracteres,
  contrainte Inventory Item), aspects, identifiants marque/MPN disponibles et
  URLs d'images approuvees. Le HTML visuel des modeles n'appartient pas a ce
  champ.

### `build_offer_payload(draft, seller_config) -> dict`

Output:

- marketplace, categorie, prix, devise, quantite, duree GTC, location, trois
  policies et `listingDescription` (HTML applicatif, y compris modeles photos).

### `generate_inventory_sku(identity_key) -> str`

Retourne le SKU canonique opaque `W3I-…`, deterministe et borne a 50
caracteres. `identity_key` designe l'unite vendable interne immuable; le SKU ne
contient jamais le fournisseur, son URL/identifiant, la marketplace, le prix ou
le stock. Une relance reutilise donc le meme Inventory Item et un changement de
fournisseur ne change pas l'identite eBay.

Les annonces historiques conservent leur Custom Label distant comme alias de
routage, car l'Inventory API ne permet pas de renommer un SKU en place.
`ebaySkuIdentities.canonicalSku` est la seule valeur exposee dans le workspace;
`remoteSku` reste reserve aux appels eBay. Il est interdit de relister une
annonce uniquement pour normaliser son SKU: cela pourrait creer des frais,
changer l'Item ID et perdre l'historique de l'annonce.

### `build_publication_dry_run(...) -> PublicationDryRun`

Exige un `VALIDATED_DRAFT` et une configuration vendeur active, reconstruit les
deux payloads complets, ne recoit aucun client HTTP et retourne toujours
`writes_performed=0`. Ce contrat precede obligatoirement le premier futur PUT
Inventory API.

### `publish_approved_draft(draft_id, client, repository) -> PublicationResult`

Contrat post-MVP uniquement. `VALIDATED_DRAFT` ne suffit pas: une transition
separee vers `APPROVED_FOR_PUBLICATION` et le coupe-circuit de publication sont
obligatoires.

Sequence idempotente:

1. verrouiller le draft;
2. revalider;
3. calculer/reutiliser le SKU;
4. uploader/reutiliser les images;
5. createOrReplaceInventoryItem;
6. creer ou reutiliser l'Offer;
7. publier ou relire l'Offer deja publiee;
8. persister les identifiants et passer a `ACTIVE`.

Output:

```python
PublicationResult(
    publication_id: int,
    sku: str,
    offer_id: str,
    listing_id: str,
    item_id: str,
    status: str,
)
```

## 12. Raccordement prix/stock

Module cible: `projects/seller_workspace/services/ebay/update_router.py`.

### `route_shop_updates(shop_id, rows, repository) -> RoutedUpdates`

Input:

- lignes canoniques existantes `(Action, ItemID, quantity, price)`.

Output:

- lot `trading_updates` pour les listings historiques;
- lot `inventory_updates` enrichi du SKU/offer pour les nouveaux listings;
- `unmapped_updates` qui provoquent une erreur visible.

### `publish_inventory_price_quantity(account_id, updates, client) -> UpdateResult`

Utilise `bulkUpdatePriceQuantity`. Les erreurs partielles sont retournees par
SKU et ne doivent pas etre masquees par un succes global.

## 13. Tests et CLI de developpement

Les tests du workflow utilisent uniquement des drafts internes, SQLite
temporaire, des payloads JSON et des doubles locaux. Ils ne dependent ni d'un
draft eBay, ni d'un compte vendeur, ni du reseau. Les tests d'integration eBay
restent une suite separee et doivent eux aussi entrer par un `draft_id` interne.

Module cible: `projects/seller_workspace/scripts/maintenance/prepare_ebay_listing.py`.

Inputs obligatoires en mode mock:

- `--input-json`;
- `--category-response-json`;
- `--listing-response-json`.

Output stdout:

- uniquement le draft JSON final en cas de succes.

Output stderr et code retour:

- erreur de contrat ou validation lisible;
- code `2` pour configuration/contrat;
- code `1` pour erreur technique;
- code `0` pour succes.

La commande ne publie jamais chez eBay.

## 14. Ordre d'implementation des fonctions

1. models et parsing JSON;
2. validateurs categorie et proposition;
3. provider mock;
4. workflow de developpement et CLI;
5. repository des drafts;
6. Taxonomy client/repository/sync;
7. provider OpenAI;
8. review humaine;
9. images;
10. publisher Inventory;
11. routeur prix/stock.

Les quatre premieres etapes forment le premier lot implementable sans token,
sans base de production et sans appel eBay.
