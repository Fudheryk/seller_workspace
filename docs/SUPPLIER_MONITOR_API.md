# API de monitoring fournisseur pour extension Chrome

Version du contrat: `1.0`.

Cette API distribue les produits Amazon UK, VEVOR, AOSOM UK et TBTrade UK dus à une extension sans écran de
connexion. L'extension ne choisit jamais le produit à modifier: le serveur lui
remet un travail et un ticket aléatoire limité à ce travail. Aucun cookie, token
Amazon/eBay, DOM complet ou secret ne doit être envoyé.

Le périmètre navigateur couvre `amazon.co.uk` ainsi que `vevor.de`, `vevor.fr`,
`vevor.com` et `vevor.co.uk` (sous-domaines inclus). Les autres vitrines Amazon
ou VEVOR ne sont pas mises en queue. `aosom.co.uk` et `tbtrade.co.uk` sont
contrôlés depuis leurs flux officiels par le navigateur, sans ouvrir leur prix
public. La destination Amazon/AOSOM/TBTrade attendue reste le
Royaume-Uni (`GB`) ; pour VEVOR, le pays et la devise sont dérivés de la vitrine.

## 1. Cycle client

```text
POST /api/supplier-monitor/jobs/claim
→ conserver au maximum 5 travaux visibles
→ ouvrir et contrôler la source
→ heartbeat si nécessaire
→ POST observation
→ retirer le travail local
→ réclamer immédiatement les places libres
```

La pause est locale à l'extension. Elle n'appelle plus `claim`, conserve les
travaux visibles et continue les heartbeats. Pour abandonner proprement un
travail, elle appelle `release`; sinon la lease expire après 30 minutes.

## 2. Lire l'état global

```http
GET /api/supplier-monitor/queue
```

La réponse ne contient aucune URL ou donnée produit:

```json
{"ok":true,"queue":{"counts":{"queued":12,"leased":3},"oldestQueuedAgeSeconds":8120,"maxClientQueue":5,"browserDueSeconds":7200,"contractVersion":"1.0"}}
```

## 3. Réclamer des travaux

```http
POST /api/supplier-monitor/jobs/claim
Content-Type: application/json

{"workerId":"chrome-installation-uuid","limit":5,"amazonCountry":"GB"}
```

`workerId` est un UUID aléatoire généré une fois dans `chrome.storage.local`;
ce n'est ni un compte ni un secret. `limit` vaut de 1 à 5. `amazonCountry`
configure le seul pays Amazon traité par cette installation et filtre les
leases Amazon côté serveur; cette version accepte uniquement `GB`. Ce filtre
n'empêche pas le client mixte de traiter VEVOR, AOSOM et TBTrade. Le filtre
optionnel `provider` (`amazon`, `vevor`, `aosom` ou `tbtrade`) reste disponible
pour un collecteur spécialisé.

Réponse:

```json
{"ok":true,"jobs":[{"id":42,"productId":13512,"shopId":11,"provider":"amazon","targetCountry":"GB","sourceUrl":"https://www.amazon.co.uk/dp/EXAMPLE","lastVerifiedAt":1790580000,"attemptCount":1,"correlationId":"8e0d...","leaseExpiresAt":1790590800,"ticket":"single-use-secret","contractVersion":"1.0"}]}
```

L'ordre est Amazon, VEVOR, AOSOM puis TBTrade. Seuls les produits rattachés à une annonce
d'un shop actif et non vérifiés depuis plus de 2 heures entrent dans cette
file.

## 4. Heartbeat et libération

```http
POST /api/supplier-monitor/jobs/42/heartbeat
Content-Type: application/json

{"ticket":"single-use-secret"}
```

```http
POST /api/supplier-monitor/jobs/42/release
Content-Type: application/json

{"ticket":"single-use-secret"}
```

Un ticket invalide ou une lease expirée retourne `409`. Un résultat confirmé
consomme le ticket. Un état `CAPTCHA_REQUIRED`/`UNCONFIRMED` conserve le ticket
et le travail en `needs_action`: l'extension continue le heartbeat et peut
soumettre une nouvelle observation après intervention de l'opérateur.
Si aucun prix/stock confirmé n'est reçu dans les 30 minutes suivant cet état,
le serveur remet automatiquement le travail en queue, invalide l'ancien ticket
et incrémente `attemptCount` au prochain claim.

## 5. Soumettre une observation

```http
POST /api/supplier-monitor/jobs/42/observations
Content-Type: application/json
```

### Produit disponible

```json
{"ticket":"single-use-secret","contractVersion":"1.0","idempotencyKey":"uuid-observation","resultState":"CONFIRMED_AVAILABLE","itemPrice":20.00,"shippingPrice":4.99,"price":24.99,"currency":"GBP","quantity":1,"deliveryCountry":"GB","title":"Product title","observedAt":1790589000,"evidence":{"canonicalUrl":"https://www.amazon.co.uk/dp/EXAMPLE","productId":"EXAMPLE","selectedVariant":"EXAMPLE","priceText":"£20.00","shippingText":"£4.99 delivery","deliveryDestination":"United Kingdom","availabilityText":"In stock","addToCart":true}}
```

Obligatoire: prix article strictement positif, livraison positive ou nulle,
devise ISO sur trois lettres, quantité binaire égale à `1` et pays
de livraison `GB`. `price` est toujours le coût fournisseur total rendu:
`itemPrice + shippingPrice`. Le serveur rejette tout total incohérent (tolérance
d'arrondi de 0,02) et toute capture effectuée pour une autre destination.

### Produit indisponible confirmé

```json
{"ticket":"single-use-secret","contractVersion":"1.0","idempotencyKey":"uuid-observation","resultState":"CONFIRMED_UNAVAILABLE","itemPrice":null,"shippingPrice":null,"price":null,"currency":null,"quantity":0,"deliveryCountry":"GB","title":"Product title","observedAt":1790589000,"evidence":{"canonicalUrl":"https://www.amazon.co.uk/dp/EXAMPLE","productId":"EXAMPLE","deliveryDestination":"United Kingdom","availabilityText":"Currently unavailable","addToCart":false}}
```

Le dernier coût positif connu est conservé lorsque `price` vaut `null`.

### CAPTCHA ou résultat non fiable

```json
{"ticket":"single-use-secret","contractVersion":"1.0","idempotencyKey":"uuid-observation","resultState":"CAPTCHA_REQUIRED","itemPrice":null,"shippingPrice":null,"price":null,"currency":null,"quantity":null,"deliveryCountry":null,"title":null,"observedAt":1790589000,"evidence":{"challenge":"captcha"},"message":"operator action required"}
```

Les états non confirmés doivent toujours envoyer `null` pour prix, devise et
quantité. Ils sont audités mais ne modifient jamais `products`.

Chaque résultat non confirmé est conservé dans
`supplierMonitorObservations` avec sa preuve compacte et projeté dans Activity
pour tous les listings qui suivent le produit. La clé d'idempotence empêche de
dupliquer l'événement lors d'un retry HTTP.

Un `CAPTCHA_REQUIRED` produit aussi l'événement Activity
`supplier_captcha_detected` et une alerte par l'infrastructure email existante.
L'alerte distingue `chrome_supplier_monitor`, `chrome_listing_capture` et
`server_scraper`; elle inclut le worker, l'IP cliente vue derrière le proxy
local, l'Origin, le User-Agent, le produit, le shop et l'URL, mais jamais le
HTML de la page. Les incidents identiques sont regroupés sur une heure afin que
les relances automatiques ne produisent pas une rafale d'emails. Le destinataire
peut être défini par `CAPTCHA_ALERT_EMAIL`; à défaut, la configuration Health
puis la configuration SMTP existantes sont réutilisées.

La file navigateur considère un produit dû après 2 heures. Le fallback serveur
VEVOR utilise sa limite distincte de 4 heures; dans les deux chemins, un CAPTCHA
préserve le prix et la disponibilité déjà connus.

Une soumission invalide accompagnée d'un ticket de travail valide est également
conservée dans `supplierMonitorEvents` avec le motif de rejet. Les requêtes sans
ticket valide ne sont pas auditées afin d'éviter qu'un appel public arbitraire
pollue le journal opérateur.

États acceptés:

- `CONFIRMED_AVAILABLE`;
- `CONFIRMED_UNAVAILABLE`;
- `UNCONFIRMED`;
- `AUTH_REQUIRED`;
- `CAPTCHA_REQUIRED`;
- `NOT_FOUND_CONFIRMED`.

`observedAt` doit dater de moins de 30 minutes et ne peut pas être dans le futur
de plus de 5 minutes. `evidence` est un objet JSON de 8 Kio maximum, sans HTML
complet. Une même `idempotencyKey` rejouée pour le même travail retourne le
résultat existant sans seconde application.

## 6. Application SQLite

L'API écrit d'abord l'observation dans l'inbox durable. Elle ne modifie pas
directement le produit pendant la requête HTTP. Le worker mono-writer applique
les observations confirmées:

```bash
projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.process_supplier_monitor_observations --limit 100
```

Ce worker met à jour prix, disponibilité binaire (`1/0`), `lastVerifiedAt` historique
(`products.updated`) et tracking dans une seule transaction. Il doit être lancé
par l'ordonnanceur après déploiement. Les états non confirmés restent hors de
la file d'application.

## 7. Codes HTTP

- `200`: lecture, claim ou replay idempotent réussi;
- `201`: nouvelle observation acceptée;
- `400`: enveloppe ou paramètres de queue invalides;
- `409`: ticket invalide, lease expirée ou travail qui n'est plus possédé;
- `422`: observation contraire au contrat;
- `500`: incident serveur, à retenter avec la même `idempotencyKey`.

## 8. Fixtures de validation fournisseur

Amazon reste limité à `amazon.co.uk`. VEVOR couvre DE, FR, US et UK. AOSOM et
TBTrade couvrent uniquement leurs flux UK. Un fallback de feed produit toujours
`UNCONFIRMED`: il préserve les données et ne renouvelle pas `lastVerifiedAt`.
Pour durcir un nouveau cas de page, fournir l'URL, le DOM rendu après chargement, une capture
d'écran et le résultat métier attendu. Le minimum utile est:

1. produit disponible avec prix normal et bouton d'ajout au panier;
2. produit explicitement indisponible;
3. produit avec variantes, en indiquant l'ASIN parent et l'ASIN sélectionné;
4. prix remisé/coupon avec prix barré et prix réellement payable;
5. page CAPTCHA ou robot check;
6. offre tierce ou état ambigu que l'outil doit classer `UNCONFIRMED`.

Pour VEVOR, conserver au minimum une fixture disponible et indisponible par
vitrine. Le collecteur accepte les preuves JSON-LD, DOM produit ou état de page
cohérent; tout conflit reste `UNCONFIRMED`.

Pour chaque exemple, indiquer manuellement:

- ASIN et variante attendus;
- prix à retenir, devise et disponibilité attendue;
- pays/code postal de livraison affiché;
- règle souhaitée pour l'offre: neuf uniquement, Featured Offer/Buy Box,
  vendeur tiers accepté ou refusé;
- traitement des frais de port et coupons;
- quantité exacte si Amazon l'affiche, ou simple convention `1/0`.

Le DOM doit provenir de `document.documentElement.outerHTML` une fois la page
stabilisée et la bonne variante sélectionnée. Avant transmission, retirer nom,
adresse, email, identifiants de session, cookies et toute donnée personnelle.
Un fichier MHTML peut aider au diagnostic visuel, mais le DOM rendu et les
valeurs attendues restent la référence des tests.

### Interprétation des fixtures reçues

- les cinq fixtures affichent désormais `Deliver to London SW1A1AA`, signal
  suffisant pour produire `deliveryCountry=GB`;
- `available.html`: offre sélectionnée disponible, prix promotionnel de
  21,24 GBP, livraison UK gratuite et boutons panier/achat. Le coût total est
  donc 21,24 GBP;
- `available2.html`: offre standard disponible à 23,99 GBP avec livraison UK
  gratuite;
- `available3.html`: disponibilité `Available now`, prix de 44,99 GBP et
  bouton panier. Il s'agit cependant d'un code de téléchargement: cette fixture
  valide la diversité du DOM, pas l'éligibilité du produit à la revente;
- `unavailable.html`: message explicite `Currently unavailable` pour Londres,
  sans prix ni bouton d'achat. Il peut produire `CONFIRMED_UNAVAILABLE`,
  quantité zéro, sans écraser le dernier prix connu;
- `member_only.html`: le prix est réservé aux membres Prime (`Prime Member
  Price`, `exclusively for Prime members`). Sans règle commerciale explicite
  autorisant Prime, renvoyer `UNCONFIRMED` avec le code `MEMBER_ONLY_PRICE` et
  ne modifier ni prix ni stock.

La preuve Amazon doit donc inclure `deliveryDestination`, `availabilityText`,
`addToCart`, `buyNow`, `asin`, le texte du prix article et celui de la
livraison. L'extension configure l'adresse de livraison UK; le serveur ne
pilote pas ce réglage, mais fournit `targetCountry=GB` et refuse un résultat
confirmé dont `deliveryCountry` diffère.
