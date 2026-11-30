# Workflow de l'extension eBay Listing Capture

**État :** actif  
**Dernière modification :** 2026-11-30  
**Périmètre :** `browser_extensions/ebay_listing_capture`, API de capture,
assistant de catégorie/champs et jobs bulk.

Ce document est la référence de l'état actuel. Il décrit le comportement livré,
les points de reprise et les possibilités d'intervention humaine. Les détails
généraux d'installation restent dans
[EBAY_LISTING_CHROME_EXTENSION.md](EBAY_LISTING_CHROME_EXTENSION.md).

## Restauration ciblée des descriptions (2026-11-30)

Le panneau de régénération distingue désormais la description des autres
éléments. Pour restaurer les descriptions fournisseur, conserver uniquement :

- `Reprendre uniquement la description de la fiche fournisseur (sans IA)` : coché ;
- `Actualiser les données depuis la fiche fournisseur` : coché ;
- `Optimiser le titre` : décoché ;
- `Réévaluer la catégorie et les champs associés` : décoché.

Ce mode « description seule » ne lance aucun prompt et n'ouvre aucun onglet
ChatGPT. Le serveur reconstruit directement le HTML avec le même template
fournisseur que lors de la création (VEVOR, Amazon ou AliExpress), puis révise
uniquement la description eBay. Le titre, la catégorie, les caractéristiques,
les images, le prix et le stock restent inchangés. Pour les chauffages, le
filtre des références véhicule est appliqué au DOM avant le rendu et contrôlé
une seconde fois sur le HTML final.

Ce profil démarre ou rejoint une campagne globale propre au shop connecté. Les
extensions se partagent les annonces éligibles par bail serveur. Le write-path
eBay est spécialisé : seule `listingDescription` est écrite. Le titre, la
catégorie, les caractéristiques, les images, le prix et le stock sont conservés,
et aucun payload IA n'est produit.

## Workflow commun pour les nouvelles captures (2026-11-30)

Une nouvelle capture et une régénération avancée partagent désormais le même
contrat léger pour l'étape **FIELDS**. ChatGPT renvoie uniquement :

```json
{"title":"…","aspects":[{"name":"…","value":null,"evidence":null}]}
```

La description, la galerie et l'image principale ne sont jamais générées par
le LLM. Le serveur les reprend du produit canonique issu du DOM fournisseur,
applique le template fournisseur historique et les règles métier, notamment le
filtre de contenu interdit pour les chauffages. La description fournisseur
reste présente dans le contexte comme preuve factuelle pour le titre et les
caractéristiques, mais elle n'est plus recopiée dans la réponse JSON. Une seule
image principale peut être jointe au prompt pour aider à lire une référence ou
une caractéristique visible ; la liste complète des URL reste côté serveur.

Ce partage de responsabilités réduit la taille du prompt et surtout celle de
la réponse, supprime les erreurs de JSON liées au HTML et aux longues listes
d'images, et garantit que le rendu d'une nouvelle annonce est identique à celui
d'une restauration sans IA. Une réponse historique à cinq champs reste acceptée
pour permettre un collage manuel depuis une ancienne extension, mais ses champs
`description`, `images` et `primary_image` sont ignorés puis reconstruits par le
serveur.

## Vue d'ensemble

```mermaid
flowchart TD
    A[URL fournisseur] --> B[Précontrôle et capture]
    B --> C{Catégorie déjà validée ?}
    C -- non --> D[5 réponses exploratoires maximum]
    D --> E[6e prompt : choisir la catégorie la plus proche]
    E --> F[Catégorie validée]
    C -- oui --> F
    F --> G{Champs déjà validés ?}
    G -- non --> H[Génération et validation des champs]
    G -- oui --> I[Brouillon interne]
    H --> I
    I --> J{Brouillon/publication déjà validé ?}
    J -- non --> K[Estimation des frais et confirmation]
    J -- oui --> L[Reprise à l'étape suivante]
    K --> L[Publication et rattachement]
```

Une étape persistée et validée n'est pas rejouée lors d'une reprise. Une nouvelle
catégorie saisie manuellement invalide toutefois les champs générés pour
l'ancienne catégorie : le workflow reprend alors à la génération des champs.

## Capture simple et bulk

- Le bloc initial **Capture** est repliable. Il conserve ses valeurs et masque
  uniquement l'introduction, l'assistant IA, la marketplace de destination et
  le type de produit dans la langue eBay. Les options, les commandes et le
  suivi **Préparation de l'annonce** restent visibles sous ce bloc.
- La capture accepte les fiches fournisseur prises en charge (Amazon et VEVOR).
- La liste bulk accepte une URL HTTPS par ligne, déduplique les entrées et refuse
  plus de **500 URLs**.
- La limite de 500 est contrôlée dans l'interface, dans le précontrôle des URLs
  et lors de la création du job durable côté serveur.
- Le compteur `URL X sur Y chargées` indique la progression dans la file
  courante; `Y` est son nombre réel d'URLs, et non la limite maximale.
- La file traite les items séquentiellement, conserve son état local et peut
  reprendre après réouverture du side panel.
- Une fiche déjà présente dans le shop est ignorée. Un blocage de policy eBay
  est isolé; une confirmation opérateur peut être demandée pour un produit
  précédemment retiré.
- La régénération avancée (catégorie, champs ou actualisation fournisseur)
  reste bornée à 50 annonces par lot. Le powerup **titre uniquement** n'a pas
  de plafond de lot : il utilise une campagne globale du shop.
- L'option **Afficher l'item après publication** contrôle les captures simples
  et chaque publication ou régénération de la file bulk. Dans une file, les
  onglets autorisés par cette option sont ouverts en arrière-plan.

## Choix de catégorie

Le cycle comporte au maximum six réponses de catégorie :

1. Les réponses 1 à 5 servent à explorer la Taxonomy eBay.
2. Les requêtes précédentes sont conservées, sans rappeler la Taxonomy pour une
   requête identique.
3. Le prompt demande des requêtes et des propositions différentes de celles
   déjà vues, lorsque la Taxonomy permet réellement cette diversité.
4. Après la cinquième réponse, le serveur renvoie l'état
   `category_final_selection_required`.
5. Le sixième prompt indique que l'exploration est terminée et impose de choisir
   la catégorie la plus proche parmi l'ensemble dédupliqué des propositions
   déjà obtenues. La réponse finale doit avoir `refined_query: null`.
6. Ce choix de repli est audité, mais n'est pas enregistré comme exemple positif
   dans la mémoire de catégories.

Pour une régénération, la catégorie eBay existante reste épinglée en première
position. Elle peut être conservée si elle convient ou remplacée si une
recatégorisation est justifiée.

## JSON mal formé

La réparation d'un JSON catégorie ou champs suit cette séquence :

1. tentative initiale, puis quatre demandes de correction, soit cinq réponses
   maximum dans la première série;
2. chaque demande rappelle de produire uniquement du JSON valide, d'échapper
   correctement les chaînes et d'éviter les caractères spéciaux inutiles;
3. si les cinq réponses restent inexploitables, l'onglet ChatGPT est actualisé
   une seule fois;
4. une seconde série de cinq réponses maximum est tentée;
5. après épuisement, le workflow s'arrête en attente d'une intervention humaine
   au lieu de recommencer indéfiniment.

Les compteurs de réparation JSON et de raffinements Taxonomy sont séparés : un
JSON invalide ne consomme pas un tour de recherche de catégorie valide.

## Intervention de l'opérateur

Les champs JSON catégorie et champs restent éditables pendant l'automatisation.
L'opérateur peut utiliser une autre IA, puis coller son résultat à tout moment.

- Un collage JSON valide annule la réponse automatique encore en cours et
  devient la réponse de référence.
- Un collage de catégorie seule relance uniquement les étapes qui en dépendent;
  les étapes antérieures validées ne sont pas rejouées.
- Si catégorie et champs sont déjà valides, le workflow reprend directement à
  la validation du brouillon ou à l'étape suivante persistée.
- Pendant l'édition, une synchronisation de stockage ne remplace pas le texte
  saisi par l'opérateur.
- Un JSON manuel invalide reste visible et modifiable; il n'est pas appliqué.

## Reprise et état persistant

L'extension conserve localement l'item courant, la catégorie, les champs, le
brouillon et l'état de la file. À la reprise :

- capture validée : reprise à la catégorie;
- catégorie validée : reprise aux champs;
- champs validés : reprise au brouillon;
- brouillon validé : reprise à l'estimation ou à la publication;
- item bulk terminé : passage à l'item suivant.

Une réinitialisation explicite efface le workflow de l'item courant, mais ne
modifie pas les réglages de publication.

## Régénération modulaire

Le bloc **Régénérer une annonce eBay** est repliable et permet de sélectionner
le périmètre avant de démarrer :

- **Optimiser le titre**, décoché par défaut ;
- **Réévaluer la catégorie et les champs associés**, décoché par défaut ;
- **Reprendre uniquement la description de la fiche fournisseur (sans IA)**,
  coché par défaut ;
- **Actualiser les données depuis la fiche fournisseur**, coché par défaut ;
- **Demander une validation avant application**, désactivé en mode description
  seule.

Sans actualisation fournisseur, la régénération repart du produit canonique
déjà enregistré : aucun onglet fournisseur n'est ouvert. Un traitement sélectif
du titre ou de la catégorie conserve la description et les photos actuellement
publiées et ne retéléverse pas les médias. La description et les photos ne sont
remplacées que lorsque leur option dédiée ou l'actualisation fournisseur le
demande ; elles sont alors reconstruites côté serveur sans demander au LLM de
les renvoyer.

La validation humaine affiche la comparaison avant écriture sur eBay et place
la file bulk en pause jusqu'à confirmation. Elle peut être décochée pour un
traitement du titre seul. Une réévaluation de catégorie impose toujours cette
validation, car elle peut modifier à la fois la catégorie et les caractéristiques
obligatoires de l'annonce. Le mode description seule applique automatiquement
le HTML après les contrôles serveur, puisqu'il n'existe aucun résultat IA à
faire valider.

Le mode **titre uniquement** emploie un contrat LLM distinct qui renvoie
strictement `{ "title": "…" }`. Il ne lance ni recherche Taxonomy, ni prompt de
catégorie, ni génération de caractéristiques, et n'envoie pas d'image à
ChatGPT. La catégorie, les caractéristiques, la description et les médias de
l'annonce active sont repris sans réanalyse avant l'application du seul titre.

Le powerup titre est une file durable détenue par le serveur et partagée entre
toutes les extensions connectées au même shop. L'enqueue retient toutes les
annonces `active` ou `unknown` des marketplaces FR, DE, UK et US, à condition
qu'elles soient liées à un produit interne, possèdent une URL fournisseur et ne
soient pas marquées `ignored`. Il n'applique aucun `LIMIT`. Chaque extension
réclame atomiquement un listing distinct avec un lease; un lease expiré redevient
disponible. Le serveur rescane l'éligibilité quand la file paraît vide et après
le dernier résultat : une annonce devenue éligible pendant la campagne est
ajoutée sans doublon. La campagne ne se termine donc que lorsque ce rescan global
n'ajoute plus rien. Les succès du powerup déjà accomplis le 29 novembre avant
ce mécanisme sont adoptés au premier démarrage et ne sont pas rejoués.

## Relances automatiques

Chaque étape dispose d'une tentative initiale et d'au moins **trois retries**.
Une relance ne démarre qu'après l'échec ou le timeout de la tentative en cours :

| Étape | Timeout / attente | Relances automatiques |
| --- | --- | --- |
| Collecte | chargement fournisseur, 45 s | 3 |
| Catégorie | réponse ChatGPT, 240 s | 3 |
| Champs | réponse ChatGPT, 240 s | 3 |
| Brouillon | réponse ou appel serveur, 240 s | 3 après timeout; les erreurs JSON suivent leur cycle de correction dédié |
| Préparation eBay | appel serveur, 240 s | 3, après 15 s, 30 s puis 60 s |

Les actions **Réessayer la collecte**, **Relancer la catégorie**, **Relancer les
champs**, **Relancer le brouillon** et **Relancer la préparation** restent aussi
disponibles pour une reprise manuelle. Une relance repart de la dernière étape
non validée et ne rejoue pas les étapes déjà persistées.

Les incidents temporaires ChatGPT (`image_upload_timeout`, compositeur
indisponible, prompt non accepté ou génération encore en cours) utilisent ces
trois retries au lieu de passer immédiatement l'étape en rouge. Le fond rouge
et le clic opérateur ne sont demandés qu'après épuisement des trois relances,
ou immédiatement pour une erreur réellement humaine (connexion requise,
confirmation fournisseur/policy, ou JSON définitivement épuisé). Il n'existe
pas de nouvelle boucle après ce rouge : la limite reste bornée à trois.
En particulier, **« ChatGPT n'a pas envoyé le prompt »** (`prompt_not_accepted`)
reste affiché comme une étape active pendant les relances; il ne devient rouge
qu'après leur troisième échec.

## Commentaires d'implémentation

- L'onglet ChatGPT ne peut pas être réellement invisible : Chrome ouvre un
  onglet et `chatgpt.com` ne peut pas être embarqué dans une iframe tierce. Le
  même onglet est réutilisé pour préserver le contexte.
- Le sixième choix est volontairement contraint : il garantit une sortie même
  lorsque la Taxonomy ne fournit aucune correspondance parfaite.
- La diversité des cinq explorations est un objectif, pas une garantie : eBay
  peut renvoyer les mêmes feuilles pour plusieurs requêtes proches.
- Une file de 500 URLs augmente la durée du job, le volume SQLite et le risque
  d'expiration de sessions externes. La persistance et la reprise par item
  limitent l'impact d'une interruption.
- Le mode bulk n'autorise pas 500 traitements simultanés : il augmente la taille
  de la liste, tandis que l'exécution reste séquentielle.
- Une estimation eBay à frais nuls est toujours confirmée automatiquement. Ce
  comportement est une règle fixe du workflow et n'est plus présenté comme un
  réglage facultatif.
- Toute publication est inscrite dans la campagne générale selon la policy
  publicitaire du shop, actuellement 2 %. L'extension ne permet plus de
  désactiver cette policy par annonce ou par file bulk.

## Fichiers de référence

- `browser_extensions/ebay_listing_capture/background.js` : orchestration du
  chat, tours de catégorie, réparation et priorité du JSON manuel.
- `browser_extensions/ebay_listing_capture/chatgpt_page.js` : interaction DOM
  avec ChatGPT et extraction des réponses.
- `browser_extensions/ebay_listing_capture/popup.js` : état, reprise, file bulk
  et application des JSON opérateur.
- `services/ebay/listing/assisted_chat_api.py` : validation serveur, Taxonomy et
  construction des prompts.
- `services/ebay/listing/bulk_api.py` : jobs durables, campagne globale titre et
  limite des lots avancés.
- `services/ebay/listing/capture_api.py` : capture et précontrôle fournisseur.

## Historique des changements

| Date | Changement | Commentaire |
| --- | --- | --- |
| 2026-11-30 | Workflow commun et réponse FIELDS légère | Nouvelles captures et régénérations avancées demandent seulement `{title, aspects}` à ChatGPT ; description et images sont reconstruites depuis la source fournisseur par le serveur. Les anciennes réponses à cinq champs restent acceptées. |
| 2026-11-30 | Ouverture après restauration sans IA | L'option « Afficher l'item après publication » ouvre aussi chaque annonce dont seule la description vient d'être restaurée, y compris en file bulk. |
| 2026-11-30 | Restauration des descriptions 100 % sans IA | Recapture DOM, rendu par le template fournisseur historique, filtre chauffage, écriture exclusive de `listingDescription`; aucun prompt, onglet ChatGPT ou brouillon IA. |
| 2026-11-29 | Campagne globale de powerup titres | Aucun lot arbitraire de 50 : file serveur partagée, claims atomiques multi-extension, leases, compteurs visibles et rescan jusqu'à épuisement global réel. |
| 2026-11-29 | Prompt réellement léger pour le titre | Contrat `{title}` dédié, sans Taxonomy, catégorie, champs ni image; le contenu actif non sélectionné est conservé. |
| 2026-11-29 | Résolution du brouillon assistant en régénération légère | L'identifiant du produit du catalogue interne est traduit vers le brouillon de capture appartenant au shop avant les prompts; évite le rejet HTTP 401. |
| 2026-11-29 | Régénération modulaire et validation humaine | Périmètre titre/catégorie/source sélectionnable; médias et contenu non cochés préservés; validation forcée pour une recatégorisation. |
| 2026-11-22 | Périmètre du repli Capture réduit | Seuls les trois réglages initiaux sont masqués; le reste du workflow demeure visible. |
| 2026-11-22 | Arrêts rouges temporaires absorbés | Les erreurs ChatGPT transitoires utilisent les trois retries existants; le rouge terminal n'apparaît plus entre deux tentatives. |
| 2026-11-22 | Capture repliable et retries harmonisés | Le bloc Capture peut être plié; collecte, catégorie, champs, brouillon sur timeout et préparation disposent de trois relances automatiques. |
| 2026-11-22 | Campagne générale rendue obligatoire | La case opérateur a été supprimée; chaque publication applique la policy publicitaire du shop, actuellement 2 %. |
| 2026-11-22 | Options de fin de publication clarifiées | « Afficher l'item » contrôle désormais aussi la file bulk; l'ancienne case d'auto-confirmation, sans effet, a été supprimée. |
| 2026-11-22 | Limite de capture bulk portée de 100 à 500 | Interface, précontrôle fournisseur et API de jobs alignés. Les lots de régénération avancée restent limités à 50. |
| 2026-11-22 | Priorité au collage JSON opérateur | Le JSON manuel valide peut interrompre la boucle automatique sans rejouer les étapes validées. |
| 2026-11-22 | Cycle catégorie étendu à six réponses | Cinq explorations, puis choix contraint de la catégorie la plus proche avec `refined_query: null`. |
| 2026-11-22 | Réparation JSON bornée | Cinq tentatives, une actualisation, puis cinq nouvelles tentatives avant arrêt opérateur. |
| Avant 2026-11-22 | Workflow initial catégorie → champs → brouillon → publication | Base du parcours automatisé et de la reprise persistée. |

## Vérification après modification

Après un changement du workflow :

1. exécuter les tests ciblés de l'extension, de l'assistant et des API bulk;
2. recharger l'extension depuis `chrome://extensions`;
3. redémarrer le service Flask si une constante ou une validation serveur a
   changé;
4. tester une reprise après fermeture du side panel et un collage JSON manuel.
