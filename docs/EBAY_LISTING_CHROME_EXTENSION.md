# Extension Chrome de capture eBay

Le document [EBAY_LISTING_CAPTURE_WORKFLOW.md](EBAY_LISTING_CAPTURE_WORKFLOW.md)
décrit l'état courant du workflow automatisé, ses limites, ses reprises et
l'historique des changements.

## Parcours NO API : import Seller Hub

Quand le shop est enrole en `manual_csv`, l'extension n'utilise pas OAuth et ne
capture pas une fiche fournisseur pour créer une annonce eBay. Elle affiche un
bloc d'import **Import Seller Hub** (le catalogue produits n'est pas affiché
dans le mode capture):

1. dans Seller Hub, exporter les annonces d'une seule plateforme;
2. choisir explicitement `EBAY_FR`, `EBAY_DE`, `EBAY_GB` ou `EBAY_US`;
3. sélectionner le fichier CSV séparé par des points-virgules;
4. cliquer sur **Importer les annonces**.

Le serveur vérifie la colonne `Listing site` sur chaque ligne. Un mélange FR/DE,
par exemple, est refusé: il faut produire deux fichiers. L'import est
idempotent; un nouvel export actualise les lignes déjà connues. Les annonces
avec variations sont refusées dans ce premier palier.

Une annonce dont l'Item ID est déjà rattaché à un `listing` interne est marquée
`linked`. Sinon elle est affichée `source fournisseur à associer`. Le CSV eBay
ne contient pas l'URL fournisseur: l'outil ne crée donc pas une fausse fiche
`products` et ne scrape jamais l'annonce eBay comme si elle était le fournisseur.
Seules les lignes liées peuvent participer à la génération CSV prix/stock
existante.

## Associer une annonce existante à sa source

Après découverte API ou import Seller Hub, l'extension affiche **Associer la
page ouverte** lorsqu'au moins une annonce active n'est pas encore suivie:

1. ouvrir la vraie fiche Amazon ou VEVOR correspondant à l'annonce;
2. sélectionner la marketplace et l'Item ID dans la liste;
3. cliquer **Vérifier la page et l'association**;
4. relire le titre, l'identité fournisseur canonique et l'annonce eBay;
5. cliquer **Confirmer l'association locale** puis accepter la confirmation.

La vérification est strictement en lecture. La confirmation crée le produit
dans le catalogue du shop s'il n'existe pas encore, ou réutilise exactement le
produit canonique existant. Elle programme ensuite un scraping ciblé, exécuté
par le dispatcher au plus tard lors de son prochain passage (toutes les cinq
minutes). L'extension indique `en attente`, `en cours`, `CAPTCHA/retry`,
`réussi` ou `échoué`. Tant que ce premier contrôle n'est pas `réussi`, les
writers CSV et API ignorent cette association. Ni la vérification ni la
confirmation ne modifient eBay.

Si la page change entre l'aperçu et la confirmation, le serveur refuse
l'opération. Une annonce terminée, ignorée, protégée par eBay, déjà associée ou
appartenant à un autre shop est également refusée.

Cette extension capture le DOM d'une fiche fournisseur autorisee et l'envoie
au serveur. Le serveur ne rappelle pas le fournisseur: il selectionne son
adaptateur, extrait les donnees, retire le contenu executable et cree un
brouillon produit interne. Aucun appel LLM et aucune ecriture eBay ne sont
effectues par la capture.

La whitelist active contient Amazon UK/FR/DE et VEVOR UK/FR/DE. Elle est
controlee une premiere fois dans l'extension puis obligatoirement par le
serveur. Un domaine ressemblant, un sous-domaine d'un attaquant ou une URL HTTP
sont refuses. Voir `projects/seller_workspace/docs/EBAY_LISTING_SOURCE_ADAPTERS.md` pour ajouter un
fournisseur.

## Prerequis serveur

1. Le schema listing doit etre initialise avec la commande documentee dans
   `projects/seller_workspace/docs/PYTHON_CLI.md`.
2. Flask doit avoir ete redemarre apres deploiement du code.
3. La configuration Nginx versionnee doit etre appliquee pour transmettre
   `/api/ebay/listing-sources` et accepter le DOM capture:

   ```bash
   bash projects/seller_workspace/scripts/apply-nginx-http.sh
   sudo systemctl restart project-flask.service
   ```

4. Le Shop ID et le token doivent correspondre a une ligne de
   `shopParameters`.

Le contrat HTTP est:

```http
POST /api/ebay/listing-sources
Authorization: Bearer <token-du-shop>
Content-Type: application/json

{
  "shopId": 1,
  "url": "https://www.amazon.co.uk/dp/B0FXG8GV2B",
  "html": "<!doctype html>...",
  "videoUrls": ["https://supplier.example/media/product.mp4"]
}
```

Une reponse `201` contient notamment `captureId`, `productDraftId`, les
metadonnees source et le bilan du nettoyage. La limite est de 8 Mio par page.
Le serveur lie aussi la capture au shop authentifie; un autre shop ne peut pas
utiliser son `productDraftId` dans l'assistant.

## Installer l'extension en developpement

1. Ouvrir `chrome://extensions`.
2. Activer **Mode developpeur**.
3. Cliquer **Charger l'extension non empaquetee**.
4. Selectionner le dossier
   `projects/seller_workspace/browser_extensions/ebay_listing_capture/` du projet.
5. Epingler **W3Line eBay Listing Capture** dans la barre Chrome.

## Utilisation

1. Ouvrir une fiche produit complete chez Amazon ou VEVOR.
2. Ouvrir l'extension. A la premiere ouverture, seuls le **Shop ID** et le
   **token** sont demandes. Le serveur reste `https://w3line.pro:2590`.
3. Cliquer **Connecter**. Une fois connecte, Shop ID et token ne sont plus
   affiches; **Déconnecter** les efface de ce navigateur.
4. Le mode **Capture** est affiche par defaut. Le type de produit est
   prerempli avec le dernier noeud du fil d'Ariane Amazon (`LED Streifen`)
   ou VEVOR (`Betonsägen`).
   Le catalogue du shop (titres, SKU, statuts, brouillons) n'est pas listé
   ici: il servira plus tard à l'association d'une fiche à un listing existant.
   L'overview reste interrogé en arrière-plan pour le taux publicitaire et,
   en mode `manual_csv`, pour l'import Seller Hub.
5. L'extension interroge le serveur et remplit la liste avec les marketplaces
   reellement pretes pour ce vendeur. Le diagnostic est deduit des policies
   paiement/livraison/retour eBay; `registrationMarketplaceId` ne donne que le
   site d'inscription et eBay ne fournit pas de liste directe des sites de
   vente d'un compte. Le resultat est cache 15 minutes; reconnecter force
   une nouvelle lecture apres une modification effectuee dans Seller Hub.
6. Choisir la marketplace eBay du futur brouillon.
   La marge par defaut et l'entrepot du shop sont partages entre ses
   marketplaces. Les policies eBay restent propres a chaque marketplace: lors
   de sa premiere utilisation, le serveur recherche les policies de meme nom
   que celles deja selectionnees pour ce vendeur, ou l'unique policy disponible
   de chaque type, puis memorise leurs identifiants locaux. Il ne recopie jamais
   un identifiant de policy FR vers DE/GB/US.
7. Regler le **tarif publicitaire eBay** entre `2.0 %` et `100.0 %`, par
   increments de `0.1`. Si le shop a déjà un taux par défaut côté serveur, il
   est repris au chargement. Le curseur envoie ensuite cette valeur à l'API
   dès la capture et la création du brouillon interne; elle est rattachée au
   produit, réutilisée à la publication, et sert au calcul de profit. Ce taux
   est aussi le `bidPercentage` de la **campagne générale** Promoted Listings
   Standard. Après une publication réussie, le serveur crée ou réutilise la
   campagne CPS `Campagne générale <marketplace>`, puis y ajoute l'annonce
   via `create_ads_by_inventory_reference` (SKU Inventory) au tarif du
   curseur; `createAd` par `listingId` n'est qu'un repli. C'est cet appel
   Marketing, pas Inventory/Trading, qui active le toggle Basis. Si
   l'annonce est déjà dans Basis, elle en est retirée puis inscrite dans
   la campagne générale. L'échec d'inscription n'annule pas l'annonce: un
   avertissement est renvoyé. Le scope OAuth `sell.marketing` est requis;
   sans lui, reconnecter le shop après l'avoir ajouté à `EBAY_OAUTH_SCOPES`.
8. Choisir le **mode de publication** dans les options:
   - **Validation requise**: l'annonce est publiee avec une quantite nulle,
     rattachee avec `Validation req.` et le lien final ouvre `ReviseItem`.
     L'ad Promoted Listings est quand même créée, mais le toggle **Basis**
     du Seller Hub DE peut rester OFF tant que `availableQuantity=0` :
     eBay n'affiche Basis=ON que si l'annonce est vendable/visible.
     Pour vérifier le toggle, publier une fois en **Publication immediate**
     (stock ≥ 1) ;
   - **Publication immediate**: la quantite initiale provient de
     `shopParameters.defaultQuantity`, le rattachement utilise `Suiveur` et le
   lien final ouvre la fiche publique.
   Cocher **Afficher l'item apres publication** pour ouvrir automatiquement ce
   lien apres la reponse eBay, y compris pour chaque item d'une file bulk.
   La campagne générale est appliquée automatiquement selon la policy
   publicitaire du shop; elle n'est pas désactivable depuis l'extension. Un
   total nul renvoyé par `getListingFees` est toujours confirmé
   automatiquement. Choisir le **modèle de description** : **Aucun**
   (défaut, description factuelle épurée), **Récit visuel** (texte d'envie
   intercalé avec les photos), **Visuel d'accroche** (grande photo puis
   arguments) ou **Vitrine photo** (bandeau puis texte). Si un modèle visuel
   est choisi, ChatGPT place des jetons `{{IMAGE:n}}` / `{{GALLERY}}` dans le
   texte ; le serveur applique ensuite le HTML et insère les images eBay.
   Toutes ces options, le mode, le tarif, la marketplace et le mode développeur
   sont conservés localement par Chrome.
9. Le mode developpeur est desactive par defaut. S'il est coche, aucun appel
   eBay n'est fait apres le brouillon interne (suite en CLI). Decoche, la
   capture enchaine jusqu'a l'estimation des frais; un second bouton confirme
   la publication, sauf lorsque les frais nuls sont confirmés automatiquement.
10. Cliquer **Capturer la fiche**. **Réinitialiser** vide le workflow, les JSON
   et le type de produit (reprérempli depuis la page), sans toucher aux options
   de publication. Après une publication réussie, le même RAZ est automatique.

Le workflow LLM est automatique apres la capture:

1. le prompt categorie est soumis a ChatGPT (onglet au premier plan, meme chat);
2. le JSON categorie recu declenche immédiatement le prompt des champs;
3. le JSON des champs recu valide le brouillon interne puis estime les frais.
   ChatGPT et le serveur recopient d'abord les faits source justifiés (par
   exemple la taille Amazon). Une preuve hors source (paraphrase, tiret vs
   espace) est réparée ou le champ optionnel est vidé. S'il reste des aspects
   eBay obligatoires vides, l'extension affiche une liste à compléter.

Le rattachement a une annonce eBay existante avec recherche et filtre
« Sans source » n'est pas encore dans ce palier.

En mode direct, verifier le prix et les frais estimes, puis confirmer ou
abandonner. Sans ce second clic, aucune annonce n'est publiee. Suivre ensuite
les etapes affichees: images, Offer, publication selon le mode, rattachement
DB, puis onglets **Produits** et **Listing**. Si **Afficher l'item apres
publication** est coche, l'extension ouvre ensuite soit `ReviseItem`
(validation requise), soit la page publique (publication immediate).

Chrome ne permet pas un onglet réellement invisible, et `chatgpt.com` refuse
d'être embarqué en iframe (`X-Frame-Options: SAMEORIGIN`, cookies de session
absents hors origine). L'extension ouvre donc ChatGPT au premier plan et
réutilise le même chat temporaire pendant tout le traitement d'un item, y
compris les corrections JSON, champs requis et raffinements de catégorie. Un
JSON mal formé déclenche jusqu'à cinq tentatives au total, puis une seule
actualisation de l'onglet et une nouvelle série de cinq tentatives. L'opérateur
peut à tout moment coller un JSON valide dans les zones catégorie ou champs;
ce collage devient prioritaire sur la réponse automatique en cours. L'onglet
reste disponible jusqu'au passage à l'item suivant afin de préserver
l'historique. Ce pont web sert au test ponctuel des prompts; il ne remplace pas
l'API OpenAI / structured output en production.

Le serveur valide la categorie avant de produire le second prompt, puis execute
le Validator Python avant de persister `NEEDS_REVIEW`. L'extension n'extrait le
JSON que lorsqu'un objet parseable est present (y compris dans un bloc
`pre`/`code` ou une clôture Markdown `` ```json ``) : un texte d'intro ou une
pensee ChatGPT n'est plus pris pour une reponse. Le token, l'etat
du workflow et les reponses manuelles restent dans le stockage local du profil
Chrome; ils ne sont pas inclus dans le depot. Les reponses validees sont
auditees en SQLite comme runs `manual-chat`.

Le prompt catégorie expose jusqu'à 20 catégories feuilles, dans l'ordre de
pertinence renvoyé par eBay. Les requêtes `refined_query` déjà tentées sont
mémorisées sans répéter l'appel Taxonomy correspondant. Les cinq premières
réponses explorent si possible des requêtes et propositions différentes. Après
la cinquième réponse, un sixième et dernier prompt impose de choisir la catégorie
la plus proche parmi les propositions déjà vues, avec `refined_query: null`.
Pour une régénération, la catégorie actuelle de l'annonce eBay est toujours
épinglée en première position à chaque recherche : elle est conservée si elle
reste compatible, sans empêcher une recatégorisation justifiée.

En mode developpeur, le message final rappelle la sequence `show`,
`accept/correct`, `dry-run`, `submit`. En mode direct, la premiere action
explicite produit une review interne `ACCEPT` apres revalidation Python et
execute `VerifyAddFixedPriceItem`, transfere les medias, puis cree une offre
Inventory non publiee. Les frais de mise en vente sont recuperes avec
`getListingFees`; les frais lies a une vente future ne sont pas inclus. La
confirmation se fait par le bouton de l'extension, pas par une boite de dialogue
navigateur : le popup se ferme lors de la bascule vers ChatGPT, donc `confirm()`
n'apparaitrait plus. L'estimation des frais est relancee a la reouverture du
popup (le service worker ne peut pas la terminer une fois ChatGPT et le popup
fermes). Pendant la validation, le bouton reste visible mais inactif
(« En attente de l'estimation eBay… ») puis s'active. Si le total eBay est nul,
la confirmation part automatiquement sans second clic. En **Validation requise**,
il publie avec `availableQuantity=0`, lie le listing avec `Validation req.` et
propose l'URL eBay `mode=ReviseItem`. En **Publication immediate**, l'Inventory
Item et l'Offer utilisent des la preparation le
`shopParameters.defaultQuantity` de la BDD, puis le listing est lie avec le
stock `Suiveur`; l'URL proposee est sa page publique. Le mode et la quantite
sont inclus dans l'estimation persistee: ils ne peuvent pas etre modifies entre
l'estimation des frais et la confirmation. L'annonce est ensuite inscrite
automatiquement dans `Campagne générale <marketplace>` via la Marketing API
(`create_ads_by_inventory_reference` puis, si besoin, `createAd` par listingId)
au tarif publicitaire défini par la policy du shop, actuellement 2 %.
C'est cet appel qui active le toggle Basis, sauf listing à stock
nul (voir mode Validation requise). Les champs
de capture (type de produit, JSON, workflow) sont ensuite vidés; les
options de publication restent.

L'extension transmet aussi les URL MP4/HLS HTTPS exposees par le lecteur de la
page. Les URL `blob:` ne sont pas transferables hors de l'onglet; elles sont
seulement signalees et le parseur recherche leur source HLS dans le code. eBay
ne permet actuellement l'association d'une video Inventory que sur certaines
marketplaces (notamment `EBAY_GB`, pas `EBAY_FR`): la video reste donc
optionnelle et ne bloque jamais la publication des images.

La CLI `prepare_ebay_product_draft.py` reste disponible comme alternative pour
les developpeurs souhaitant manipuler explicitement les fichiers de prompts et
de reponses.

## Reponses usuelles

- `401 invalid shop credentials`: Shop ID et token ne correspondent pas;
- `413`: le DOM depasse 8 Mio;
- `422 ... domain is not allowed`: domaine absent de la double whitelist;
- `422 ... CAPTCHA`: la page capturee est un challenge et non la fiche;
- `422 ... no usable product title/image`: laisser la fiche finir de charger,
  puis relancer la capture.
- `product draft does not belong to this shop`: refaire une capture avec le
  shop courant; les anciennes captures anterieures au lien de propriete ne sont
  pas reprises automatiquement;
- `categoryResponse...` ou erreur de Validator: corriger le JSON dans
  l'extension; aucun brouillon incomplet n'est persiste.
- `create the missing eBay resources first`: le vendeur n'a pas encore les
  policies paiement/livraison/retour equivalentes sur la marketplace choisie;
  les creer dans eBay, puis relancer la preparation;
- `no unique ... policy equivalent`: plusieurs policies existent et aucune ne
  permet un rapprochement unique avec la policy de reference du shop;
- `source currency ... does not match`: la source n'est pas exprimee dans la
  devise de la marketplace (EUR pour FR/DE, GBP pour GB, USD pour US). Aucun
  taux de change implicite n'est applique;
- `missing ... Listing write scope`: cocher `sell.listing`, mettre a jour le
  RuName et reconnecter le shop;
- `Campagne générale non activée : ... sell.marketing`: ajouter le scope
  `sell.marketing` à `EBAY_OAUTH_SCOPES` et au RuName, reconnecter le shop,
  puis inscrire l'annonce dans Seller Hub ou republier;
- `Campagne générale inscrite ... toggle Basis ... stock est à 0`: normal en
  **Validation requise**. Le toggle Basis DE reste OFF tant que
  `availableQuantity=0`. Tester en **Publication immediate** (stock ≥ 1) ;
- erreur Limited Release: l'application eBay n'a pas encore acces a Listing API
  `createItemDraft`.

Chaque capture reussie est immuable et cree un nouveau brouillon produit. Cela
conserve l'historique des observations au lieu d'ecraser silencieusement une
capture precedente.
