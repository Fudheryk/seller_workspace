# Mode opératoire développeur — brouillon eBay avec LLM mocké

Ce parcours part d'une fiche Amazon ouverte dans Chrome et s'arrête à une
`Offer` eBay **non publiée**. Il effectue deux validations LLM manuelles dans un
Chat, une validation Python, une revue humaine, puis crée l'Inventory Item et
l'Offer via l'Inventory API.

À aucun moment ce parcours n'appelle `publishOffer`. Une Offer non publiée est
un objet API eBay, pas une annonce visible par les acheteurs. eBay précise en
outre que les annonces gérées par Inventory API ne sont pas éditables dans
Seller Hub: les corrections doivent donc être faites sur le brouillon interne,
avant la soumission eBay, ou plus tard via `updateOffer`.

Les exemples utilisent le shop 1, `EBAY_FR`, le brouillon produit 2 et le
brouillon listing 2. Remplacer ces identifiants par ceux affichés localement.

L'extension version 0.13 propose aussi un parcours assiste sans fichiers: elle
ouvre un Chat temporaire au premier plan, réutilise le même chat pour les deux
JSON, ferme l'onglet après extraction, puis enchaîne brouillon et frais. Un repli
manuel (copie du prompt) reste disponible si l'UI ChatGPT change. Les sections
4 a 6 ci-dessous restent la procedure CLI equivalente et la reference de
diagnostic.

## 1. Première installation

Depuis `/home/frederic/project`:

```bash
.venv/bin/pip install -r requirements.txt
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/init_ebay_listing_schema.py
sudo systemctl restart project-flask.service
```

Le script de schéma réalise d'abord une sauvegarde SQLite. Il peut être relancé
après un déploiement; ses créations de tables sont idempotentes.

Vérifier la connexion OAuth du shop:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_oauth.py \
  status --shop-id 1
```

Si le compte n'est pas connecté, générer un lien à usage unique, l'ouvrir et
autoriser l'application avec le compte vendeur:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_oauth.py \
  connect-url --shop-id 1
```

Puis contrôler les scopes, policies et emplacements sans écriture eBay:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/check_ebay_seller_readiness.py \
  --shop-id 1
```

Enregistrer les identifiants réellement affichés par cette commande:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/configure_ebay_seller_marketplace.py \
  --shop-id 1 \
  --payment-policy-id PAYMENT_POLICY_ID \
  --fulfillment-policy-id FULFILLMENT_POLICY_ID \
  --return-policy-id RETURN_POLICY_ID \
  --inventory-location-key LOCATION_KEY \
  --enable
```

Marquer l'intégration comme validée après le test eBay de bout en bout:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_listing_shop.py configure \
  --shop-id 1 \
  --integration-validated yes
```

Dans `.env`, conserver le LLM mocké et autoriser explicitement la création
d'objets eBay non publiés:

```dotenv
EBAY_LISTING_LLM_MODE=mock
EBAY_LISTING_CREATION_ENABLED=1
```

La première option empêche tout appel LLM payant. La seconde ne suffit jamais
à publier une annonce: le client de cette phase ne possède aucune opération
`publishOffer`.

## 2. Installer et configurer l'extension Chrome

Sur la machine où Chrome est lancé:

1. ouvrir `chrome://extensions`;
2. activer **Mode développeur**;
3. cliquer **Charger l'extension non empaquetée**;
4. sélectionner `projects/seller_workspace/browser_extensions/ebay_listing_capture/`;
5. épingler **W3Line eBay Listing Capture**.

Dans l'extension, saisir:

- serveur: `https://w3line.pro:2590`;
- Shop ID: `1`;
- token: la valeur `shopParameters.token` déjà attribuée au shop 1.
- marketplace cible;
- type de produit localisé, par exemple `tapis de course`. Ce champ est
  optionnel, mais une valeur courte et stable permet de réutiliser les mappings
  catégorie déjà validés au lieu de rappeler les suggestions Taxonomy.

Le token peut être lu sur le serveur pour ce test d'exploitation sans
l'imprimer dans un ticket ou un commit:

```bash
sqlite3 projects/seller_workspace/data/database.db \
  "SELECT token FROM shopParameters WHERE shopId = 1;"
```

Cliquer **Enregistrer**. Le token reste dans le stockage local du profil
Chrome.

## 3. Rechercher et capturer un produit

Rechercher le produit normalement, ouvrir sa fiche Amazon complète, attendre
le chargement, puis cliquer **Capturer la fiche** dans l'extension.

Réponse attendue:

```text
Brouillon produit #2 créé (B0GGRD8XZ6). Étape suivante : catégorie.
```

Noter `productDraftId=2`. Cette capture envoie le DOM déjà chargé au serveur;
elle ne rappelle pas Amazon, n'appelle aucun LLM et n'écrit rien dans eBay.

Le type de produit est figé avec la capture dans le workflow de l'extension.
Si un mapping exact `fournisseur + type + marketplace` a déjà été validé deux
fois sur la version courante de l'arbre eBay, le prompt catégorie ne contient
que cette feuille confirmée. Le Chat effectue toujours le premier contrôle LLM;
le système n'applique jamais automatiquement une correction humaine.

Pour le parcours extension, poursuivre directement avec les trois boutons de
la section **LLM manuel assiste**. Pour le parcours fichiers/CLI, poursuivre
avec la section suivante.

## 4. Premier passage Chat: choisir la catégorie

Générer le prompt autonome:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/prepare_ebay_product_draft.py \
  --product-draft-id 2 \
  --marketplace EBAY_FR \
  --stage category-prompt \
  --llm-mode mock \
  --output-prompt projects/seller_workspace/var/ebay_listing_dev/product_2_category_prompt.txt
```

Ouvrir le fichier, copier son contenu complet dans un Chat LLM, puis demander
au Chat de répondre uniquement avec le JSON prévu par le prompt. Enregistrer la
réponse, sans balises Markdown:

```bash
nano projects/seller_workspace/var/ebay_listing_dev/product_2_category_response.json
```

Format attendu:

```json
{
  "selected_category_id": "15280",
  "reason": "Short reason grounded in the product",
  "evidence": "Exact evidence from the captured source"
}
```

Relire la syntaxe JSON:

```bash
projects/infra/.venv/bin/python -m json.tool \
  projects/seller_workspace/var/ebay_listing_dev/product_2_category_response.json
```

La commande suivante effectue la vraie validation: l'ID doit appartenir aux
candidats proposés, puis le moteur confirme lazy qu'il s'agit toujours d'une
feuille dans l'arbre eBay. Seule cette catégorie est ensuite chargée avec ses
aspects:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/prepare_ebay_product_draft.py \
  --product-draft-id 2 \
  --marketplace EBAY_FR \
  --stage listing-prompt \
  --llm-mode mock \
  --category-response-json \
    projects/seller_workspace/var/ebay_listing_dev/product_2_category_response.json \
  --output-prompt \
    projects/seller_workspace/var/ebay_listing_dev/product_2_listing_fields_prompt.txt
```

Une erreur ici signifie que la réponse catégorie doit être corrigée; ne pas
modifier l'arbre ou contourner le validateur.

## 5. Second passage Chat: produire les champs structurés

Copier le contenu complet de
`projects/seller_workspace/var/ebay_listing_dev/product_2_listing_fields_prompt.txt` dans le Chat. Ce
prompt contient la source nettoyée, la catégorie confirmée, les aspects eBay,
leurs valeurs autorisées et l'indicateur `required`.

Enregistrer uniquement le JSON retourné:

```bash
nano projects/seller_workspace/var/ebay_listing_dev/product_2_listing_response.json

projects/infra/.venv/bin/python -m json.tool \
  projects/seller_workspace/var/ebay_listing_dev/product_2_listing_response.json
```

Le JSON doit contenir exactement `title`, `description`, `aspects`, `images` et
`primary_image`. La description reste un texte factuel brut; le moteur applique
le modèle HTML eBay. Les URL d'images doivent être des URL HTTPS brutes, jamais
des liens Markdown.

Valider les deux réponses et créer le brouillon interne:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/prepare_ebay_product_draft.py \
  --product-draft-id 2 \
  --shop-id 1 \
  --marketplace EBAY_FR \
  --stage draft \
  --llm-mode mock \
  --category-response-json \
    projects/seller_workspace/var/ebay_listing_dev/product_2_category_response.json \
  --listing-response-json \
    projects/seller_workspace/var/ebay_listing_dev/product_2_listing_response.json
```

Réponse attendue: un `draft_id` et le statut `NEEDS_REVIEW`. Noter ce nouvel ID;
il est distinct du `productDraftId`.

## 6. Relecture, correction et validation humaine

Afficher le snapshot et l'historique:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_listing_draft.py \
  show --draft-id 2
```

Si tout est exact, valider. Le Validator Python est réexécuté avant l'écriture:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_listing_draft.py \
  accept --draft-id 2 \
  --reviewer frederic \
  --comment "Checked against the captured product page"
```

Pour corriger, exporter, modifier uniquement le snapshot éditable, puis
soumettre la correction avec sa preuve:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_listing_draft.py \
  export --draft-id 2 \
  --output-json projects/seller_workspace/var/ebay_listing_dev/draft_2_review.json

nano projects/seller_workspace/var/ebay_listing_dev/draft_2_review.json

projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_listing_draft.py \
  correct --draft-id 2 \
  --reviewer frederic \
  --comment "MPN checked on the physical product label" \
  --input-json projects/seller_workspace/var/ebay_listing_dev/draft_2_review.json
```

Contrôle final obligatoire:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_listing_draft.py \
  show --draft-id 2
```

Le statut doit être `VALIDATED_DRAFT`. Un brouillon rejeté ou encore en revue
ne peut pas atteindre l'API eBay.

## 7. Prévisualiser le brouillon vendeur et son prix

Le prix n'est pas saisi en CLI. Il est calculé avec le prix capturé sur la page
fournisseur et la marge par défaut du shop importée depuis `Paramètres!B8` par
`RefreshProductsSheet`. La devise de vente vient de `Paramètres!B5`.

Après installation du schéma et un premier refresh du shop, vérifier le calcul
et le payload sans aucune écriture eBay:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/create_ebay_item_draft.py \
  dry-run --draft-id 2 --condition NEW
```

Vérifier `source_price`, `default_margin`, `selling_price`, la devise, le titre,
la catégorie, les aspects et les images. La formule auditée est
`source_price * shop_default_margin` et la sortie contient
`writes_performed: 0`. Aucun taux de change supplémentaire n'est appliqué dans
ce MVP. Si le prix manque, recapturer la page avec l'extension actuelle.

## 8. Créer le brouillon modifiable dans eBay

`createItemDraft` appartient à la Listing API eBay v1 beta en Limited Release.
L'application développeur doit avoir accès à cette API et le RuName doit
autoriser le scope suivant avant de reconnecter le shop:

```dotenv
EBAY_OAUTH_SCOPES=... https://api.ebay.com/oauth/api_scope/sell.listing https://api.ebay.com/oauth/api_scope/sell.listing.read
```

La commande suivante crée un brouillon vendeur relisible dans le parcours eBay.
Elle ne publie jamais l'annonce:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/create_ebay_item_draft.py \
  submit \
  --draft-id 2 \
  --condition NEW \
  --confirm CREATE-EBAY-ITEM-DRAFT-2 \
  --confirm-image-rights
```

Succès attendu:

```json
{
  "status": "CREATED",
  "item_draft_id": "...",
  "sell_flow_url": "https://...",
  "published": false
}
```

Ouvrir `sell_flow_url`, relire ou corriger le brouillon puis publier manuellement
depuis eBay. Le programme ne contient aucune opération de publication. Une
réexécution après succès réutilise l'identifiant local. Après une erreur réseau
incertaine, la relance est bloquée: vérifier d'abord Seller Hub pour ne pas
créer un doublon.

Contrôler l'état local sans écriture eBay:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/create_ebay_item_draft.py \
  status --draft-id 2
```

`CREATED` avec un `item_draft_id` signifie que le brouillon vendeur a été créé.

## 9. Diagnostic rapide

- `invalid JSON`: retirer les blocs `````json`` et tout commentaire du Chat;
- `category ... not a confirmed leaf`: refaire le premier Chat avec les seuls
  candidats du prompt;
- `required aspect`: compléter avec une preuve source ou effectuer une
  correction humaine auditée;
- `VALIDATED_DRAFT`: terminer la revue humaine avant le dry-run;
- `creation is disabled`: définir `EBAY_LISTING_CREATION_ENABLED=1` puis
  relancer la commande, sans besoin de redémarrer Flask pour une CLI;
- `missing ... Listing write scope`: ajouter `sell.listing` au RuName et à `.env`, puis
  générer un nouveau lien OAuth et reconnecter le shop;
- HTTP `insufficient_scope`: `sell.listing` ne donne pas acces a l'ancien
  `createItemDraft`; demander alors explicitement cet acces a eBay;
- HTTP `403` malgré le bon scope: faire confirmer l'accès eBay à la Listing API
  Limited Release pour l'application développeur;
- `shop pricing is missing`: lancer une fois `RefreshProductsSheet` pour le shop;
- `source capture price ... missing`: recapturer la fiche fournisseur;
- erreur image: corriger la liste d'images dans un nouveau brouillon validé;
- erreur réseau après `createItemDraft`: vérifier Seller Hub avant toute action.

L'ancien `submit_ebay_listing_draft.py` (Inventory Item + Offer) reste présent
pour compatibilité, mais il n'est pas le workflow opérateur du brouillon Seller
Hub: les annonces Inventory API ne sont pas modifiables dans Seller Hub.
