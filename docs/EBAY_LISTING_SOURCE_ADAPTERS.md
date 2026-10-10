# Architecture des fournisseurs du moteur de brouillons eBay

## Principe

La capture fournisseur est fermee par defaut. Une URL n'est acceptee que si:

1. elle utilise HTTPS;
2. son hostname correspond exactement a un suffixe autorise ou a l'un de ses
   vrais sous-domaines;
3. le fournisseur possede un adaptateur serveur enregistre;
4. l'adaptateur produit un `CanonicalProduct` dont `source_type` correspond au
   fournisseur selectionne.

La whitelist est presente aux deux frontieres:

- extension: `projects/seller_workspace/browser_extensions/ebay_listing_capture/providers.json`;
- serveur: `projects/seller_workspace/services/ebay/listing/source_providers.json`.

Le test `test_server_and_extension_provider_whitelists_are_identical` interdit
leur divergence. L'extension fournit un retour immediat a l'operateur, tandis
que le serveur reste l'autorite et revalide toujours le domaine.

Fournisseurs actifs:

| ID | Domaines | Adaptateur |
| --- | --- | --- |
| `amazon` | `amazon.co.uk`, `amazon.fr`, `amazon.de` | selecteurs Amazon et ASIN |
| `vevor` | `vevor.co.uk`, `vevor.fr`, `vevor.de`, `vevor.com` | Fil d'Ariane `gPath_mid`, galerie `original_img` / `AGGIMAGEANDVIDEOLIST`, JSON-LD, ID `p_...` |
| `aliexpress` | `aliexpress.com` et sous-domaines pays | `imagePathList`, arguments `seo-sellpoints`, spécifications et ID `/item/...` |

Pour AliExpress, l'extension sélectionne automatiquement le modèle de description
`aliexpress_homelinetool_v1`. Le serveur conserve les URLs originales distinctes de
la galerie, puis le pipeline média existant télécharge, nettoie les métadonnées et
réhéberge les images chez eBay avant publication. Les vidéos AliExpress sont
volontairement ignorées dans cette première version.

## Contrat d'un adaptateur

`projects/seller_workspace/services/ebay/listing/source_adapters/base.py` expose:

```python
class SourceAdapter(Protocol):
    provider_id: str

    def adapt_response(
        self,
        response: object,
        source_url: str,
    ) -> AdaptedSource:
        ...
```

Input:

- une reponse possedant au minimum `status_code` et `text`;
- l'URL HTTPS capturee, deja rattachee au fournisseur par le registre.

Output:

- `raw_payload`: faits extraits, empreintes et bilan du nettoyage, sans HTML
  complet;
- `canonical_product`: `source_type`, identifiant stable, URL canonique, titre,
  description, facts, images HTTPS et references video HTTPS optionnelles.

L'adaptateur ne doit effectuer aucune requete HTTP, aucun appel LLM, aucune
ecriture SQLite et aucune ecriture eBay. Il traite seulement le DOM transmis.

## Ajouter un fournisseur

1. Creer `projects/seller_workspace/services/ebay/listing/<fournisseur>_source.py` avec une fonction
   d'adaptation retournant `AdaptedSource`.
2. Ajouter une petite classe delegante et son instance dans `_ADAPTERS` de
   `projects/seller_workspace/services/ebay/listing/source_adapters/registry.py`.
3. Ajouter le meme ID, label et les memes suffixes de hostname dans les deux
   fichiers `source_providers.json`.
4. Ajouter au minimum les tests suivants:
   - URL produit et URL canonique;
   - fiche normale complete;
   - titre ou image absent;
   - 404/indisponibilite;
   - domaine ressemblant mais non autorise;
   - routage de l'endpoint et persistance du bon `source_type`.
5. Executer:

   ```bash
   .venv/bin/pytest --no-cov -q \
     tests/test_ebay_listing_source_adapters.py \
     tests/test_ebay_listing_capture_api.py
   ```

6. Redemarrer Flask et recharger l'extension depuis `chrome://extensions`.

Un fournisseur ne doit jamais etre ajoute uniquement a la whitelist: le
chargeur serveur refuse au demarrage de resolution tout ID whitelist sans
adaptateur. Inversement, un adaptateur non whitelist ne peut pas etre atteint
depuis l'endpoint public.

## Separation avec le moteur eBay

Une fois le `CanonicalProduct` persiste, aucune couche suivante ne depend du
fournisseur: Taxonomy lazy, deux appels LLM, Validator, review humaine, images,
Inventory Item et Offer non publiee utilisent le meme contrat. Les specificites
prix/stock des scrapers historiques restent separees de cette capture de
contenu destinee a la creation de brouillons.
