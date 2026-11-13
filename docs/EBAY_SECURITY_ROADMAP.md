# Roadmap sécurité et conformité eBay : détecter, comprendre, sécuriser, corriger, prévenir, apprendre

Ce programme est distinct de `EBAY_PERFORMANCE_ROADMAP.md` (collecte, diagnostic, retrait, découverte) et de `EBAY_PRODUCT_ROADMAP.md` (Grab, Publish, Monitor, Protect). Il décrit comment encadrer les violations de politique eBay : les repérer, en connaître la raison, protéger le compte, réparer l'existant, bloquer les erreurs à l'ajout d'un produit et conserver la mémoire des incidents.

Le filtre des tâches est `EBAY_SECURITY_TODO.csv`, aligné sur les cases de ce document. Les durées sont indicatives, pas des critères de validation.

Date de rédaction : 20 octobre 2026. Les points marqués **[À VÉRIFIER]** viennent d'une source externe (réponse de GPT, documentation lue par un tiers) et doivent être confirmés par l'agent en lecture avant d'être codés.

---

## 1. Vision

**Détecter → comprendre → sécuriser → corriger → prévenir → apprendre.**

| Capacité | Question à laquelle elle répond | Jalons |
|---|---|---|
| Vérifier | Quelles annonces sont en violation ou à risque, maintenant ? | S1 |
| Identifier | Pourquoi ? Que dit eBay, que déduisons-nous ? | S2, S3 |
| Sécuriser | Comment éviter d'aggraver la situation (suspension, score faussé, republication) ? | S0, S1, S4 |
| Corriger | Que proposer pour réparer l'existant, avec validation humaine ? | S7 |
| Prévenir | Comment empêcher qu'un produit non conforme soit publié ? | S5, S6 |
| Apprendre | Que retenir de chaque incident pour les règles futures ? | S8 |

## 2. Contexte retenu (état au 20 octobre 2026)

- Shop 1, eBay DE principalement, aussi FR. Dropshipping, fournisseur principal VEVOR.
- **14 annonces avec un historique de restriction connu** : 12 retirées (`removed`), 2 corrigeables (`correctable`). 10 en « Product safety », 2 en pesticides (anciennes, déjà terminées).
- **Six restrictions visibles dans Seller Hub** : cinq retraits (`398363048609`, `398364762416`, `398366143818`, `920005600402`, `920005743845`) et un masquage documentaire corrigeable (`920005913545`, ultrasons 3 L). Le relevé `GetItem` du 20 octobre renvoie néanmoins `AdminEnded=true`, `ListingOnHold=true` et `21920397` pour les six ; la preuve Klären/e-mail reste prioritaire pour distinguer le cas corrigeable.
- Code de politique reçu par l'API : `25097`, « Product safety ». Aucun texte de motif détaillé obtenu à ce jour.
- **Population à risque : 53 annonces actives** des familles déjà touchées (ultrasons, crics pneumatiques, garde-corps, presses à chaud), plus une rotation de contrôle `GetItem` sur le reste du catalogue. Les relevés Seller Hub du 20 octobre ont ajouté `398362977202` (« Wärmepresse »), cinq variantes françaises de crics bouteille/moto et deux « pneumatischer Flaschenheber » DE, omis par les expressions initiales trop strictes.
- Livré dans le lot restrictions : signaux administratifs prioritaires sur `ActiveList`, sous-statuts `removed` / `correctable`, historisation sans écrasement de la première détection, levée seulement par `ebay_restriction_cleared`, exclusion des restrictions actives du score de performance.
- `ActiveList` ne renvoie ni `ListingStatus`, ni `ListingOnHold`, ni `AdminEnded`. Le contrôle passe par `GetItem`.

### Ce que l'on sait des API eBay (à relire par l'agent avant usage)

| Sujet | État | Source | Statut |
|---|---|---|---|
| Compliance API | Entièrement décommissionnée le 30 mars 2026, sans remplaçant | Page de statut des dépréciations eBay, rapportée par l'agent et par GPT | Concordant, à relire |
| `GetItem` → `ItemPolicyViolation.PolicyID` / `PolicyText` | Existe. `PolicyText` est une brève description de la politique, pas le motif détaillé | Guide Trading « Administratively ended listings » | [À VÉRIFIER] |
| `GetSellerList` avec `AdminEndedItemsOnly=true` | Renvoie les annonces terminées administrativement | Même guide | [À VÉRIFIER] |
| `GetMyeBaySelling` avec `IncludeNotes=true` | Peut exposer `eBayNotes` et `ItemPolicyViolation` pour des annonces supprimées. Doc ancienne (2012, mise à jour 2022) | KB eBay | [À VÉRIFIER] |
| `GetMyMessages` | Renvoie le corps des messages My Messages. Rien ne prouve que chaque avis de violation y est copié | Référence Trading v1477 | [À VÉRIFIER] par test réel |
| Notifications Platform | Aucun événement dédié aux violations trouvé. `MyMessages` possible si l'avis y existe | Référence des notifications | [À VÉRIFIER] |
| `VerifyAddItem` | Existe. eBay précise que certains contrôles métier de `AddItem` n'y sont pas exécutés | Référence Trading | [À VÉRIFIER] |
| GPSR | Conteneur `Item.Regulatory` (Trading) et `regulatory` de l'offre (Inventory) : fabricant, personnes responsables UE (jusqu'à 5), sécurité produit, documents. Lisible par `GetItem` et `getOffer` | Références Trading et Inventory | [À VÉRIFIER] |
| `Metadata.getRegulatoryPolicies(marketplace, categoryId)` | Indique `OPTIONAL` / `RECOMMENDED` / `REQUIRED` par catégorie feuille | Guide Listing Metadata | [À VÉRIFIER] |
| Erreurs Trading `21920396` / `21920397` / `21920398` | Avertissement de violation / annonce retirée pour violation / action impossible à cause d'une violation | Notes de version Trading | [À VÉRIFIER] |

### Pages officielles eBay (à relire, à stocker avec titre, périmètre, date de relevé)

| Page | URL | Remarque |
|---|---|---|
| Objets interdits ou soumis à restrictions (FR) | https://www.ebay.fr/help/policies/prohibited-restricted-items/objets-interdits-ou-soumis-restrictions?id=4207 | Procédure de masquage, correction, sanctions |
| Règlement sur la sécurité des produits (FR) | https://www.ebay.fr/help/policies/prohibited-restricted-items/recalled-items-policy?id=4300 | Le slug dit « recalled items » mais le titre actuel est « Règlement sur la sécurité des produits » |
| Grundsatz zur Produktsicherheit (DE) | https://www.ebay.de/help/policies/prohibited-restricted-items/recalled-items-policy?id=4300 | Même `id=4300`, c'est la page citée sur les annonces retirées |
| Conditions d'utilisation (FR) | https://www.ebay.fr/help/policies/default/ebay-user-agreement?id=4259 | L'URL `member-behavior-policies/user-agreement` a renvoyé une erreur chez GPT. Nouvelle version au 1er septembre 2026 |
| Informations de sécurité et étiquetage (FR) | https://www.ebay.fr/help/selling/selling/product-safety-disclosures-hazardous-materials-labelling?id=5407 | Pictogrammes, déclarations, documents |
| Hinweise zur Produktsicherheit (DE) | https://www.ebay.de/help/selling/selling/product-safety-disclosures?id=5407 | Équivalent allemand |
| Contacts réglementaires et parties responsables (FR) | https://www.ebay.fr/help/account/regulatory/regulatory-contacts-responsible-parties?id=5480 | Fabricant, personne responsable UE |
| Product safety policy (UK) | https://www.ebay.co.uk/help/policies/prohibited-restricted-items/product-safety-policy?id=4300 | Périmètre UK |
| Conformity markings CE / UKCA / UKNI (UK) | https://www.ebay.co.uk/help/selling/selling/selling-products-ce-symbol-europe?id=5225 | Périmètre UK |

Le périmètre **US** est conservé en donnée, **désactivé et masqué par défaut**.

---

## 3. Règles non négociables

1. **Ce qu'eBay dit et ce que nous déduisons restent séparés.** Un champ réglementaire manquant n'est jamais présenté comme la cause d'un retrait. Un état « détecté localement » n'est jamais présenté comme « confirmé par eBay ».
2. **Aucune écriture eBay automatique.** Une correction est une proposition. Toute écriture eBay est une décision séparée, validée par l'opérateur, revérifiée juste avant l'envoi, journalisée.
3. **Restriction active par défaut.** Elle n'est levée que par un événement explicite `ebay_restriction_cleared`, validé par l'opérateur avec une preuve. Du trafic postérieur produit au plus un `restriction_clearance_candidate`. La présence dans `ActiveList` ou `remoteState=active` ne lève jamais rien.
4. **Les règles de prudence** (mots-clés, familles) sont un jugement d'opérateur : versionnées, jamais supprimées (désactivation avec historique), jamais présentées comme une prédiction d'eBay ni comme un avis juridique.
5. **Un contrôle qui bloque** est explicable, contournable avec un motif écrit, et journalisé avec l'acteur.
6. **Un incident clos se conserve** : motif, preuve, correction, résultat.
7. Un trou n'est pas un zéro, une valeur absente reste « non renseigné », jamais un champ vide inventé.
8. L'interface vit dans l'application Flask existante (`/shops/<id>/…`). Pas de projet frontend séparé, pas de logique métier dans les templates ou le JavaScript, pas de clôture automatique.
9. Journal unique : `ebayActivityEvents` via `record_activity_event`. Pas de second journal. L'affichage d'une page n'écrit rien. Aucun secret, jeton ni donnée acheteur dans les événements ni dans les exports.
10. Une nouvelle table n'est créée que si aucune table actuelle ne porte la donnée, et la justification figure dans le plan du jalon.
11. Le quota Analytics `traffic_report` n'est pas concerné par ce programme. Aucun appel `getTrafficReport`. Les appels Trading en lecture sont chiffrés et bornés avant lancement.
12. **Le code décide, l'IA propose.** Une IA peut escalader un produit vers `REVIEW`, jamais le bloquer seule, jamais lever un blocage du code, jamais conclure « conforme ». Toute citation de l'IA est vérifiée par le code contre le corpus. Aucune stratégie « full IA » pour une décision de blocage.

---

## 4. Lexique des états

| État | Sens | Source |
|---|---|---|
| `EBAY_RESTRICTION_ACTIVE / removed` | Annonce retirée par eBay (`AdminEnded`, statut terminal, erreur `21920397`) | Trading `GetItem` |
| `EBAY_RESTRICTION_ACTIVE / correctable` | Annonce masquée jusqu'à correction (`ListingOnHold`, erreur `21920396` ou `21920398`) | Trading `GetItem` |
| `RESTRICTION_CLEARANCE_CANDIDATE` | Du trafic observé après la détection : à présenter à l'opérateur, pas une levée | Analytics |
| `RESTRICTION_CLEARED` | Levée validée par l'opérateur avec preuve (`ebay_restriction_cleared`) | Opérateur |
| `AT_RISK` | Annonce active appartenant à une famille déjà touchée ou à une règle de prudence | Règles locales |
| `UNVERIFIED` | Annonce dont le dernier contrôle `GetItem` est ancien ou absent | Couverture de détection |
| `DOCUMENTED_REASON` | Texte de motif fourni par eBay (message, Klären, e-mail), conservé brut | Messages ou import manuel |
| `INFERRED_GAP` | Écart déduit localement (champ requis absent). Hypothèse, jamais une cause | Audit réglementaire |

Exemple de séparation obligatoire dans un dossier d'incident :

```json
{
  "ebayId": "920005600402",
  "marketplace": "EBAY_DE",
  "ebayPolicy": { "id": "25097", "text": "Product safety" },
  "enforcement": { "listingOnHold": false, "adminEnded": true, "subStatus": "removed" },
  "documentedReason": null,
  "messageEvidence": null,
  "regulatoryAudit": {
    "categoryId": "…",
    "required": { "manufacturer": "REQUIRED", "responsiblePerson": "REQUIRED", "productSafety": "RECOMMENDED" },
    "present": { "manufacturer": false, "responsiblePerson": false, "productSafety": false },
    "inferredGaps": ["manufacturer", "responsiblePerson"],
    "note": "Hypothèse locale. Ne prouve pas la cause du retrait."
  },
  "detection": { "firstDetectedAt": "2026-10-04T14:30:00Z", "lastDetectedAt": "2026-10-10T15:26:55Z", "sources": ["seller_listing_audit", "automatic_sync"] }
}
```

---

## 5. Planning et dépendances

| Jalon | Horizon | Dépendance | Livrable | Interface (même jalon) | État au 20 oct. 2026 |
|---|---|---|---|---|---|
| S0 : Protection immédiate | Cette semaine | Aucune | Motifs réels notés, annonces voisines vérifiées | Aucune (manuel) | À faire par l'opérateur |
| S1 : Détection fiable | Semaines 1-2 | Lot restrictions livré | Rotation configurable, population à risque dynamique, couverture visible | Colonne « dernier contrôle » | Largement livré. Reste la rotation et la couverture |
| S2 : Collecte du motif | Semaines 1-2 | S1 | Texte de motif eBay conservé, ou import manuel | Page Activité (filtre) | Lot lecture seule prêt, non lancé |
| S3 : Diagnostic et dossier de preuves | Semaines 2-4 | S2 | Dossiers, matrice, différentiel, propositions | Fichiers exportés, lecture seule | Non commencé |
| S4 : Rubrique Sécurité | Semaines 3-6 | S1 (S2 et S3 enrichissent) | Écrans Alertes, Historique, Familles, Levée, Couverture | Navigation + 5 écrans | Non commencé |
| S5b : Corpus de conformité | Semaines 4-7 | S4 (S0 pour les motifs) | Corpus de normes et de pages eBay, passages numérotés, export zip reproductible | Écran Corpus (lecture) | Non commencé |
| S5 : Règles préventives | Semaines 5-8 | S4, S5b | Règles mots-clés et familles, référentiel réglementaire, prévisualisation | Écrans Règles, Correspondances | Non commencé |
| S6 : Contrôle à l'ajout de produit | Semaines 8-12 | S4, S5, S5b, audit du flux Publish | Point de contrôle `BLOCK` / `REVIEW`, puis vérification assistée par IA en mode ombre | Écran de revue dans Publish | Non commencé |
| S7 : Correction assistée | Après S3 | S2, S3, accord explicite sur l'écriture | Propositions validées puis, séparément, envoi | Dossier de correction | Non commencé |
| S8 : Apprentissage | En continu après S4 | S4, S5 | Fiches d'incident, règles candidates, mesures | Écran Apprentissage | Non commencé |

```
S0 ──► S1 ──► S2 ──► S3 ──► S4 ──► S5b ──► S5 ──► S6
                      │             │
                      └──► S7 ◄─────┘
                             │
                             ▼
                            S8
```

S5b s'insère entre S4 et S5 : les règles de S5 renvoient à des passages du corpus et S6 s'en sert. S0 et S2 démarrent tout de suite. S4 peut démarrer sur les données déjà en base sans attendre S3. La partie D de la roadmap performance (collecte étendue) est indépendante et ne bloque pas ce programme.

## 6. Gates (décisions GO / NO-GO)

- **G-S1 Détection :** toute annonce du catalogue est contrôlée au moins une fois par semaine, et la couverture est visible. Sans cela, ne pas annoncer « catalogue vérifié ».
- **G-S2 Motif :** par annonce restreinte, un `documentedReason` ou la mention explicite « non disponible ». Si My Messages ne contient pas les avis, l'import manuel devient le mode normal.
- **G-S4 Interface :** un incident se comprend et se traite sans SQL, avec traçabilité de chaque action.
- **G-S5b Corpus :** aucun export `shareable` sans confirmation par l'opérateur du statut de redistribution de chaque document. Aucune norme payante stockée en texte intégral.
- **G-S5 Règles :** aucune règle activée sans prévisualisation et mesure des faux positifs.
- **G-S6 Publish :** point d'accroche prouvé propre dans le flux existant. Sinon, S6 est reporté, pas contourné.
- **G-IA Vérification assistée :** l'IA ne passe du mode ombre à l'escalade vers `REVIEW` qu'après un bilan chiffré du mode ombre validé par l'opérateur. Elle ne bloque jamais seule.
- **G-S7 Écriture :** accord écrit de l'opérateur, périmètre limité, revérification juste avant l'envoi, test sur une seule annonce.

---

## S0 : Protection immédiate (manuel)

**Horizon :** cette semaine
**Priorité :** P0
**Objectif :** limiter le risque de compte et obtenir la vérité de terrain avant tout développement.

**Dossier d'exécution :** `docs/security/s0/README.md`. Il contient les six
relevés Klären et les six e-mails assainis validant S0-01/S0-02, le tableau
prérempli des 53 annonces à contrôler et les registres nécessaires aux tâches
suivantes.

### TODO

- [x] **S0-01 [P0]** Ouvrir « Klären » sur les 6 annonces en violation et copier le texte intégral
  - Annonces : `398363048609`, `398364762416`, `398366143818`, `920005600402`, `920005743845`, `920005913545`
  - **Terminé quand :** un fichier texte par annonce, nommé `<ebayId>_klaeren.txt`, contenant le texte original tel qu'affiché par eBay (libellés allemands, contenu éventuellement anglais), sans le traduire ni l'interpréter.
  - **Preuve :** six fichiers assainis dans `docs/security/s0/evidence/`, relevés le 20/10/2026.
- [x] **S0-02 [P0]** Copier le corps de l'e-mail eBay de chaque violation (au moins `920005913545`)
  - **Terminé quand :** `<ebayId>_email.txt`, sans adresse personnelle ni numéro de commande. Date et objet conservés.
  - **Preuve :** six fichiers assainis dans `docs/security/s0/evidence/`, avec date, objet, identifiant de document et texte eBay utile.
- [x] **S0-03 [P0]** Contrôler dans Seller Hub les 53 annonces des familles à risque
  - **Terminé quand :** un tableau (ebayId, famille, état Seller Hub : normal / hold / retirée, date de contrôle). Priorité : 5 presses à chaud, 5 ultrasons, puis garde-corps, puis crics.
  - **Preuve au 20/10/2026 :** les 53 annonces ont été contrôlées par `GetItem` (6 restrictions actives, 47 actives sans signal API). Seller Hub affiche exactement six violations sur les 907 offres actives ; les lots détaillés et la confirmation globale de l'opérateur ne signalent aucune autre anomalie. Le bandeau Seller Hub de `920005913545` confirme explicitement un masquage corrigeable jusqu'à résolution, et non un retrait définitif.
- [ ] **S0-04 [P0]** Si le motif est documentaire, corriger d'abord les fiches voisines
  - **Terminé quand :** liste des annonces corrigées à la main, avec date et champ modifié. Aucune correction faite par l'outil.
  - **En attente fournisseur :** demander au support VEVOR la déclaration UE de conformité signée correspondant exactement au produit de l'annonce `920005913545`. Message et livrable attendus dans `docs/security/s0/supplier_document_requests.md`. Ne pas republier avant acceptation explicite d'eBay.
- [x] **S0-05 [P1]** Lire les pages officielles listées en section 2 et noter les exigences par famille de produits
  - **Terminé quand :** une note par famille : ce que la page écrit, ou « rien de spécifique ».
  - **Preuve au 20/10/2026 :** `docs/security/s0/family_requirements.md` distingue les exigences communes publiées par eBay, l'absence d'exigence explicite propre aux quatre familles et les hypothèses locales.
- [ ] **S0-06 [P1]** Redémarrer Flask, attendre le prochain passage cron du dispatcher, puis faire un rechargement forcé
  - **Terminé quand :** les restrictions et la double lecture de quota sont actifs (vérifiables dans Activité).
- [ ] **S0-07 [P1]** Décider qui crée une règle `BLOCK` (un opérateur, ou validation à deux)
  - **Terminé quand :** la décision est écrite dans les notes de ce jalon.

### Exemple de fiche à remplir (un fichier par annonce)

```
ItemID : 920005913545
Marketplace : EBAY_DE
Titre : VEVOR 3 L Verbesserter Ultraschallreiniger 200 W 120 W
Date du relevé : 2026-10-20
Etat Seller Hub : Grundsatzverstoß (corrigeable : réaffiché après correction)
Texte exact du bandeau : <copier tel quel>
Texte exact de Klären : <copier tel quel>
Action demandée : <champ à compléter / document / autre>
Document demandé : <type, si indiqué>
Délai affiché : <si indiqué>
E-mail : date, objet, texte intégral
```

### Critères de sortie
- [ ] Motifs réels connus pour au moins 6 annonces, ou « non indiqué par eBay » écrit explicitement.
- [x] Les 53 annonces à risque sont contrôlées côté eBay.
- [ ] Le risque de compte (avertissement, limitation) est noté.

### Notes / décisions
- Date de validation :
- Responsable :
- Risques ouverts : plusieurs retraits « Product safety » en un mois peuvent mener à une limitation de vente, ce qui touche la limite d'annonces.

---

## S1 : Détection fiable

**Horizon :** semaines 1-2
**Priorité :** P0
**Objectif :** ne plus croire qu'une annonce est saine parce qu'elle figure dans `ActiveList`.

### TODO

- [x] **S1-01 [P0]** Signaux administratifs prioritaires sur `ActiveList`
  - **Terminé quand :** livré dans le lot restrictions (`listing_audit.py`, `listing_restrictions.py`).
- [x] **S1-02 [P0]** Deux sous-statuts `removed` et `correctable`, première détection conservée, aucune levée automatique
  - **Terminé quand :** livré. Backfill local de 12 retirées et 2 corrigeables.
- [x] **S1-03 [P0]** Exclusion des restrictions actives du score de performance
  - **Terminé quand :** livré. Aucun score, percentile, goulot ni `REVIEW_CANDIDATE` sur une restriction active.
- [x] **S1-04 [P0]** Plafond de rotation `GetItem` configurable, défaut 100 par fenêtre glissante de 24 heures
  - **Terminé quand :** livré dans `listing_audit.py`. Variable `EBAY_LISTING_ADMIN_CHECK_DAILY_LIMIT` (défaut 100, bornée de 0 à 1 000), annonces à risque prioritaires dans le même budget, puis annonces les plus anciennes. À 100 appels par jour, 907 annonces sont couvertes en environ 10 jours au premier cycle, soit au plus 2 % du plafond Trading de 5 000 appels par jour. Test de non-dépassement du budget sur deux audits rapprochés.
- [ ] **S1-05 [P0]** Population à risque calculée à l'exécution
  - **Terminé quand :** les familles viennent des restrictions connues (titres, catégories), pas d'une liste en dur. Une nouvelle restriction élargit la population au passage suivant. Test à l'appui.
- [ ] **S1-06 [P1]** Couverture de détection visible : date du dernier `GetItem` par annonce
  - **Terminé quand :** chaque annonce a un `lastPolicyCheckAt` ou « jamais contrôlée ». Une annonce non contrôlée depuis plus de N jours (constante, défaut 7) est `UNVERIFIED`.
- [ ] **S1-07 [P1]** Historiser chaque détection sans écrasement
  - **Terminé quand :** chaque transition (détectée, corrigeable → retirée, levée) est un événement immuable dans `ebayActivityEvents`, `sourceKey` incluant code et empreinte de preuve. `ebayListingHistory` garde première et dernière détection, compteur, sources.
- [ ] **S1-08 [P1]** Conserver `PolicyID` et `PolicyText` à chaque détection
  - **Terminé quand :** les deux valeurs sont dans `detailsJson`, avec la source et la date.

### Exemple d'événement d'audit

```json
{
  "category": "restriction",
  "action": "listing_policy_violation_detected",
  "subjectType": "ebay_listing",
  "subjectId": "398364762416",
  "outcome": "warning",
  "sourceKey": "policy_violation:1:398364762416:25097:<empreinte>",
  "detailsJson": {
    "policyId": "25097",
    "policyText": "Product safety",
    "subStatus": "removed",
    "source": "automatic_sync",
    "evidenceType": "trading_getitem",
    "marketplaceId": "EBAY_DE",
    "ebayWritePerformed": false
  }
}
```

### Critères de sortie
- [ ] Toute annonce est contrôlée au moins une fois par semaine, ou signalée `UNVERIFIED`.
- [ ] La couverture est affichée, jamais présumée.
- [ ] Aucune annonce restreinte n'est classée « active » par défaut.

### Tests
1. Une annonce présente dans `ActiveList` mais en `ListingOnHold` reste restreinte.
2. Une seconde détection du même code n'est pas bloquée par la `sourceKey`.
3. Deux exécutions sur les mêmes données n'ajoutent aucune ligne.
4. Une nouvelle restriction ajoute sa famille à la population à risque.
5. Aucun appel d'écriture eBay.

### Notes / décisions
- Risques ouverts : un contrôle par rotation laisse une violation invisible jusqu'à N jours. C'est acceptable seulement si la couverture est affichée.

---

## S2 : Collecte du motif (lecture seule)

**Horizon :** semaines 1-2
**Priorité :** P0
**Objectif :** savoir si le texte du motif est accessible par l'API, sinon définir l'import manuel.

### TODO

- [ ] **S2-01 [P0]** Test `GetMyMessages` (`ReturnMessages`) du 9 au 21 octobre 2026
  - **Terminé quand :** archive de `MessageID`, `ReceiveDate`, `Subject`, `ItemID`, `HighPriority`, `Flagged`, corps. Réponse explicite : un avis de violation apparaît-il pour chacune des 14 annonces restreintes ?
- [ ] **S2-02 [P0]** Test `GetMyeBaySelling` avec `IncludeNotes=true`
  - **Terminé quand :** `eBayNotes` et `ItemPolicyViolation` relevés pour les 14 annonces, ou « absent ».
- [ ] **S2-03 [P0]** `GetItem` sur les 14 annonces : `PolicyID`, `PolicyText`, `Item.Regulatory`
  - **Terminé quand :** valeurs conservées, « non renseigné » pour tout champ absent.
- [ ] **S2-04 [P0]** `Metadata.getRegulatoryPolicies` pour EBAY_DE et EBAY_FR sur les catégories feuille concernées
  - **Terminé quand :** exigence `OPTIONAL` / `RECOMMENDED` / `REQUIRED` par groupe et par catégorie, stockée avec la date de relevé.
- [ ] **S2-05 [P0]** Décision de la source du motif
  - **Terminé quand :** une des trois issues est consignée : (a) My Messages contient les avis, collecte automatique ; (b) partiellement, collecte automatique plus import manuel ; (c) absent, import manuel seul.
- [ ] **S2-06 [P1]** Format d'import manuel et parseur
  - **Terminé quand :** import d'un fichier texte par `ebayId` (Klären, e-mail, `.eml`). Le texte brut est conservé tel quel avec source (`klaeren`, `email`, `my_messages`), date de capture et opérateur.
- [ ] **S2-07 [P1]** Stockage du motif documenté
  - **Terminé quand :** emplacement choisi et justifié (détails d'événement ou nouvelle table). Le texte brut n'est jamais interprété à cette étape.
- [ ] **S2-08 [P1]** Chiffrer et borner les appels
  - **Terminé quand :** nombre d'appels Trading annoncé avant exécution et validé.

### Prompt pour l'agent (lecture seule)

````
Mission S2 : collecte du motif de violation, lecture seule.
Aucun appel d'écriture eBay. Aucune modification de donnée locale
hors fichiers d'export. Chiffre les appels Trading avant de les
lancer et demande ma validation s'ils dépassent le plafond configuré.

1. GetMyMessages (ReturnMessages) du 2026-10-09 au 2026-10-21 :
   archive MessageID, ReceiveDate, Subject, ItemID, HighPriority,
   Flagged, corps. Dis si un avis apparaît pour les 14 annonces.
2. GetMyeBaySelling avec IncludeNotes=true : eBayNotes et
   ItemPolicyViolation pour ces annonces.
3. GetItem sur les 14 annonces : PolicyID, PolicyText, Item.Regulatory
   (Manufacturer, ResponsiblePersons, ProductSafety, Documents).
   Valeur absente = « non renseigné ».
4. Metadata getRegulatoryPolicies (EBAY_DE, EBAY_FR) pour les
   catégories feuille concernées : exigence par groupe.
5. Rapport par annonce : texte d'avis éventuel, champs présents ou
   manquants, exigence de la catégorie. Ne présente jamais un champ
   manquant comme la cause du retrait.
6. Propose, sans l'implémenter, le format d'import manuel et
   l'emplacement de stockage, avec justification d'une éventuelle
   nouvelle table.
Aucun secret ni donnée acheteur dans les fichiers. Arrêt après rapport.
````

### Critères de sortie
- [ ] Pour chaque annonce restreinte : `documentedReason` (texte eBay, source, date) ou « non disponible ».
- [ ] La source du motif est tranchée (S2-05).
- [ ] Aucune écriture eBay.

### Événements audités
Import d'un motif (une ligne agrégée par import), échec de lecture, réponse inexploitable. Une absence de message n'est pas une erreur.

### Notes / décisions
- Risques ouverts : My Messages peut ne contenir aucun avis. Prévoir l'import manuel comme mode normal.

---

## S3 : Diagnostic et dossier de preuves

**Horizon :** semaines 2-4
**Priorité :** P1
**Objectif :** produire des fichiers explicites que l'opérateur soumet à une analyse (IA ou humaine), sans conclure à la place.

### TODO

- [ ] **S3-01 [P0]** Définir les groupes
  - **Terminé quand :** A = retirées (12), B = corrigeables (2), C = population à risque (45), D = 40 témoins hors familles à risque, tirage reproductible (graine fixée), répartis par marketplace et catégorie.
- [ ] **S3-02 [P0]** Dossier par annonce
  - **Terminé quand :** `dossiers/<ebayId>.md` : identité, état eBay, `documentedReason`, `Item.Regulatory`, aspects renseignés et manquants, marque, EAN, photos, prix, description nettoyée (4 000 caractères maximum).
- [ ] **S3-03 [P0]** Audit réglementaire local
  - **Terminé quand :** pour chaque annonce, champs `Item.Regulatory` présents contre exigence de la catégorie. Résultat nommé `inferredGaps`, jamais `removalReason`.
- [ ] **S3-04 [P1]** Analyse différentielle
  - **Terminé quand :** `differentiel.csv` : fréquence de chaque caractéristique par groupe, écart A+B contre D, effectifs bruts. « Signal faible » sous 5 annonces. Aucune p-value présentée comme preuve.
- [ ] **S3-05 [P1]** Éléments communs aux retirées d'une même famille
  - **Terminé quand :** liste par famille, avec effectifs.
- [ ] **S3-06 [P1]** Propositions documentaires
  - **Terminé quand :** `propositions.csv` : annonce, champ, correction proposée, observation justificative, confiance (`FAIBLE` / `MOYEN` / `ÉLEVÉ`), « à vérifier par l'opérateur ». Rien n'est appliqué.
- [ ] **S3-07 [P1]** Fichier de contexte pour analyse externe
  - **Terminé quand :** `CONTEXTE_POUR_IA.md` : méthode, tailles de groupes, limites, liste des fichiers, question posée.

### Fichiers de sortie (dossier daté, hors dépôt si sensible)

| Fichier | Contenu |
|---|---|
| `dossiers/<ebayId>.md` | Un dossier lisible par annonce |
| `matrice.csv` | Une ligne par annonce, une colonne par caractéristique, colonne `groupe` |
| `differentiel.csv` | Une ligne par caractéristique, fréquences par groupe, effectifs |
| `propositions.csv` | Quick wins par annonce, confiance, statut « non appliqué » |
| `CONTEXTE_POUR_IA.md` | Méthode, limites, question posée |
| `LISEZMOI.md` | Comment relire, quoi ne pas partager |

### Exemple de ligne de `differentiel.csv`

```
caracteristique,type,freq_retirees,n_retirees,freq_temoins,n_temoins,ecart,signal
manufacturer_vide,champ_conformite,0.92,12,0.30,40,+0.62,fort
mot_titre:Heizung,mot,0.50,12,0.10,40,+0.40,moyen
categorie:177000,categorie,0.08,12,0.02,40,+0.06,signal_faible
```

### Exemple de ligne de `propositions.csv`

```
ebayId,champ,proposition,observation,confiance,statut
398364762416,Regulatory.ResponsiblePersons,"Renseigner une personne responsable établie dans l'UE","Champ vide ; REQUIRED pour la catégorie selon getRegulatoryPolicies",MOYEN,non_applique
```

### Question type pour l'analyse externe (dans `CONTEXTE_POUR_IA.md`)

```
Quels éléments documentaires ou textuels distinguent les annonces
retirées des annonces conformes ? Propose des corrections classées
par confiance. Dis explicitement ce qui ne peut pas être conclu avec
12 annonces retirées et 40 témoins. Ne présente aucune corrélation
comme une cause.
```

### Prompt pour l'agent

````
Mission S3 : dossier de preuves, lecture seule, après validation du
rapport S2. Réutilise les données de S2, ne relance des appels Trading
que pour les annonces des groupes C et D (chiffre-les d'abord).
Groupes : A retirées (12), B corrigeables (2), C population à risque
(45), D témoins (40, graine fixée).
Produis les fichiers listés dans la section S3 de la roadmap sécurité.
Règles : inferredGaps jamais présenté comme cause, valeur absente =
« non renseigné », aucune écriture eBay, aucun secret ni donnée
acheteur dans les exports, propositions non appliquées.
Arrêt après le plan des fichiers, puis après la génération.
````

### Critères de sortie
- [ ] Les six fichiers sont générés et relisibles.
- [ ] Les limites (petits effectifs, corrélation) sont écrites en tête.
- [ ] L'opérateur a soumis le dossier à une analyse et consigné la réponse ici.

### Notes / décisions
- Risques ouverts : 14 incidents ne donnent aucune statistique solide, seulement des hypothèses.

---

## S4 : Rubrique Sécurité (interface Flask)

**Horizon :** semaines 3-6
**Priorité :** P0
**Objectif :** un endroit unique pour voir, comprendre et traiter les incidents, en lecture et validation humaine.

### TODO

- [ ] **S4-01 [P0]** Entrée de navigation « Sécurité » dans la barre existante
  - **Terminé quand :** entrée entre Performance et Audit, test d'ordre de navigation mis à jour, 403 si la boutique n'est pas dans la session.
- [ ] **S4-02 [P0]** Écran **Alertes**
  - **Terminé quand :** annonces `removed` et `correctable`, motif eBay (`PolicyText`), `documentedReason` s'il existe, date de première et dernière détection, action requise, provenance (« détecté localement » / « confirmé par eBay »), lien vers l'annonce publique (`ebayItemUrl`).
- [ ] **S4-03 [P0]** Écran **Historique**
  - **Terminé quand :** toutes les détections sans écrasement, filtrables par famille, motif, marketplace, date. Lien vers l'événement dans Activité.
- [ ] **S4-04 [P1]** Écran **Risque par famille**
  - **Terminé quand :** par famille : annonces actives, retirées, corrigeables, taux, date du dernier incident. Le taux affiche son effectif (ex. « 4 / 9 »).
- [ ] **S4-05 [P0]** Écran **Levée de restriction**
  - **Terminé quand :** l'opérateur choisit une preuve (page publique consultée, Seller Hub, trafic observé), saisit un commentaire obligatoire, confirme. L'événement `ebay_restriction_cleared` porte l'acteur et la preuve. Un trafic postérieur n'apparaît que comme candidat.
- [ ] **S4-06 [P1]** Écran **Couverture de détection**
  - **Terminé quand :** nombre d'annonces contrôlées dans les 7 derniers jours, jamais contrôlées, `UNVERIFIED`, avec liste filtrable.
- [ ] **S4-07 [P1]** Import manuel du motif depuis l'écran Alertes
  - **Terminé quand :** dépôt d'un texte Klären / e-mail par annonce, source et date enregistrées, texte brut conservé. Dépend de S2-06.
- [ ] **S4-08 [P1]** États vides, chargement, erreur, boutique non connectée
  - **Terminé quand :** chacun est distinct d'une absence de violation. « Aucune violation » n'est affiché que si la couverture est suffisante.

### Contrat UI du jalon

- **Écrans :** Alertes, Historique, Risque par famille, Levée, Couverture.
- **Parcours :** ouvrir Sécurité → voir une alerte → lire le motif → ouvrir l'annonce publique → importer le texte Klären → (plus tard) valider une levée.
- **Données et source :** `ebayListingHistory`, `ebayActivityEvents`, `ebayDiscoveredListings`, motifs de S2. Pas d'estimation à la place d'une donnée absente.
- **Actions :** filtrer, ouvrir, importer un texte, valider une levée. Aucune écriture eBay.
- **Permissions et confirmations :** session et boutique autorisée ; la levée demande confirmation et un commentaire.
- **Tests UI :** « détecté localement » et « confirmé » sont visuellement distincts ; une annonce `UNVERIFIED` n'est pas affichée comme saine ; 403 hors session.
- **Événements audités :** levée validée, import de motif, levée refusée. L'affichage n'écrit rien.

### Critères de sortie
- [ ] Un incident se comprend et se traite sans requête SQL.
- [ ] Toute action est tracée avec acteur et horodatage.
- [ ] Les liens d'annonces respectent les domaines existants, y compris `EBAY_AU`.

### Notes / décisions
- Risques ouverts : ne pas afficher « aucun problème » si la couverture est incomplète.

---

## S5 : Règles préventives (mots-clés, familles, référentiel réglementaire)

**Horizon :** semaines 5-8
**Priorité :** P1
**Objectif :** coder le retour d'expérience de l'opérateur en règles explicables, testées sur le catalogue avant activation.

### TODO

- [ ] **S5-01 [P0]** Modèle de règle
  - **Terminé quand :** champs : `pattern`, `matchMode` (`substring` pour les composés allemands comme `Geländer`, ou `whole_word`), insensibilité à la casse et aux accents, `fields` (titre, description, catégorie, aspects), `severity` (`BLOCK` / `REVIEW` / `INFO`), `marketplaces`, `family`, motif, exceptions, état `active` / `disabled`, version, auteur, date.
- [ ] **S5-02 [P0]** Référentiel réglementaire attaché à la règle
  - **Terminé quand :** `scope` (`EU`, `NATIONAL` + code pays, `UK`, `EBAY_POLICY`, `OTHER`, `US` désactivé par défaut), `type` (`NORM`, `REGULATION`, `EBAY_POLICY`, `INTERNAL`), `reference` (texte libre), `referenceUrl` optionnel, `note`. Mention affichée : « Information de l'opérateur, sans valeur de conseil juridique. »
- [ ] **S5-03 [P0]** Liste de liens eBay vérifiés proposée à la sélection
  - **Terminé quand :** les pages de la section 2 sont stockées avec titre réel, périmètre, langue, date de relevé. La saisie libre reste possible. Aucune URL non lue.
- [ ] **S5-04 [P0]** Prévisualisation avant activation
  - **Terminé quand :** liste des annonces actives touchées, champ et extrait, faux positifs probables, sans rien enregistrer.
- [ ] **S5-05 [P0]** Versionnage et désactivation
  - **Terminé quand :** jamais de suppression ; chaque modification crée une version ; désactiver conserve l'historique.
- [ ] **S5-06 [P1]** Contrôle rétrospectif
  - **Terminé quand :** exécuté à la demande ou par traitement explicite, jamais au rendu. Résultat agrégé en un événement par exécution.
- [ ] **S5-07 [P1]** Règle « champ réglementaire requis »
  - **Terminé quand :** pour une catégorie, comparer `Item.Regulatory` à `getRegulatoryPolicies`. Sévérité `REVIEW` par défaut. Étiquette « écart déduit », pas « cause ».
- [ ] **S5-08 [P1]** Écrans Règles et Correspondances
  - **Terminé quand :** création, prévisualisation, activation, désactivation, versions ; liste des annonces touchées avec champ et extrait.
- [ ] **S5-09 [P2]** Mesure des faux positifs
  - **Terminé quand :** pour chaque règle, annonces touchées contre annonces réellement restreintes, avec effectifs.

### Exemples de règles

```json
{
  "pattern": "Geländer",
  "matchMode": "substring",
  "fields": ["title", "description"],
  "severity": "REVIEW",
  "marketplaces": ["EBAY_DE"],
  "family": "garde-corps",
  "reason": "Famille déjà retirée en Product safety (1 retrait, 6 annonces actives)",
  "exceptions": ["Treppengeländer Zubehör"],
  "regulatoryRef": {
    "scope": "EU", "type": "REGULATION",
    "reference": "<intitulé saisi par l'opérateur>",
    "referenceUrl": null,
    "note": "Information de l'opérateur, sans valeur de conseil juridique."
  },
  "state": "active", "version": 1
}
```

```json
{
  "pattern": "Ultraschall",
  "matchMode": "substring",
  "fields": ["title"],
  "severity": "REVIEW",
  "marketplaces": ["EBAY_DE", "EBAY_FR"],
  "family": "ultrasons chauffants",
  "reason": "3 retraits ou mises en attente sur 5 annonces de la famille",
  "regulatoryRef": { "scope": "EBAY_POLICY", "type": "EBAY_POLICY",
    "reference": "Grundsatz zur Produktsicherheit (id=4300)",
    "referenceUrl": "https://www.ebay.de/help/policies/prohibited-restricted-items/recalled-items-policy?id=4300" }
}
```

### Tests
1. `Kabelgeländerpfosten` est trouvé par `Geländer` en `substring`, pas en `whole_word`.
2. Insensibilité à la casse et aux accents.
3. Une exception annule la correspondance.
4. Une règle `disabled` n'a aucun effet.
5. La prévisualisation n'écrit ni règle ni événement.
6. Chaque modification crée une nouvelle version ; rien n'est supprimé.
7. Le périmètre US est masqué par défaut.
8. Aucun appel eBay en écriture ; aucun événement à l'affichage.

### Prompt pour l'agent

````
Mission S5 : règles préventives. Lis d'abord la section S5 de la
roadmap sécurité. Phase 1 : plan (où stocker règles, versions et
références ; justifie toute nouvelle table), spécification d'écran,
puis arrêt. Phase 2 après validation : modèle, prévisualisation,
contrôle rétrospectif, écrans, tests, documentation. Les règles sont
des règles de prudence, jamais une prédiction d'eBay ni un avis
juridique. Aucune écriture eBay. Aucun événement à l'affichage.
````

### Critères de sortie
- [ ] Au moins deux règles testées sur le catalogue, faux positifs mesurés.
- [ ] Aucune règle activée sans prévisualisation.

### Notes / décisions
- Risques ouverts : trop de règles bloquantes paralysent la publication. Démarrer en `REVIEW`, passer en `BLOCK` sur preuve.

---

## S5b : Corpus de conformité

**Horizon :** semaines 4-7
**Priorité :** P1
**Objectif :** un corpus de références (règlements, références de normes, pages eBay, alertes) interrogeable par les règles de S5 et par la vérification de S6, avec des passages numérotés, une fraîcheur surveillée et un export zip reproductible pour analyse par un tiers.

### Principe de stockage : ce qui peut sortir, ce qui ne sort pas

| Statut `redistribution` | Ce qu'on stocke | Dans le zip `shareable` |
|---|---|---|
| `FULL` | Texte intégral (règlements et directives de l'UE, sous réserve de confirmation) | Oui |
| `EXCERPT_ONLY` | URL, empreinte, résumé de l'opérateur, courts extraits | Extraits et résumé seulement |
| `REFERENCE_ONLY` | Référence (numéro, titre, date, publication au Journal officiel), note | Référence seule |

Les normes EN harmonisées sont des textes payants : `REFERENCE_ONLY`. Les pages d'aide eBay : `EXCERPT_ONLY`. Ces classements sont une proposition, **à faire confirmer** par l'opérateur (G-S5b).

### TODO

- [ ] **S5b-01 [P0]** Audit des sources et des droits
  - **Terminé quand :** tableau par document candidat : titre réel, émetteur, URL, langue, date de relevé, statut de redistribution proposé. Aucune URL non lue. Aucun texte payant en texte intégral. Le tableau est validé par l'opérateur.
- [ ] **S5b-02 [P0]** Schéma des documents et des passages
  - **Terminé quand :** `meta.json` par document, `chunks.jsonl` par document, identifiants stables `document#passage`. L'emplacement (fichiers versionnés, index SQLite) est justifié dans le plan. Un document inchangé conserve les mêmes identifiants de passages après réimport.
- [ ] **S5b-03 [P0]** Contenu initial
  - **Terminé quand :** les pages eBay `id=4207`, `id=4300` (FR, DE, UK), `id=5407`, `id=5480`, `id=5225` sont dans le corpus avec leur titre réel. Les textes européens suivants sont proposés par l'agent après lecture, **[À VÉRIFIER]** un par un : règlement 2023/988 (GPSR), directive basse tension, directive CEM, directive et règlement machines, règlement produits de construction, RoHS, REACH et CLP selon les familles. La base d'alertes Safety Gate est évaluée comme source de rappels.
- [ ] **S5b-04 [P0]** Import
  - **Terminé quand :** import depuis une URL ou un fichier, calcul du `sha256`, découpage en passages, aucune interprétation. Une page inaccessible est signalée, jamais reconstituée de mémoire.
- [ ] **S5b-05 [P1]** `families.json` : famille → documents applicables
  - **Terminé quand :** chaque famille connue (ultrasons, crics pneumatiques, garde-corps, presses à chaud) renvoie vers ses documents, avec la raison de l'association. Une famille sans document est marquée « sans référence ».
- [ ] **S5b-06 [P1]** Surveillance de la fraîcheur
  - **Terminé quand :** relevé périodique des pages, comparaison des empreintes, événement agrégé dans `ebayActivityEvents` si une page change, ancien document passé en `superseded` sans suppression. Les conditions d'usage et la fréquence de relevé sont vérifiées avant d'activer le traitement. **[À VÉRIFIER]**
- [ ] **S5b-07 [P0]** Export zip reproductible
  - **Terminé quand :** commande `export_corpus` avec deux profils (`shareable`, `internal`). Deux exports successifs sur le même état produisent le même `checksums.sha256` (fichiers triés, horodatages fixes). Le zip contient `manifest.json`, `README.md`, `LICENSES.md`, `checksums.sha256` et la liste des documents exclus avec la raison.
- [ ] **S5b-08 [P1]** Écran Corpus (lecture seule)
  - **Terminé quand :** liste des documents, statut (`current` / `superseded`), date de relevé, empreinte, redistribution, familles liées, affichage des passages. Aucune écriture eBay. L'affichage n'écrit aucun événement.
- [ ] **S5b-09 [P1]** Lien règle → passage
  - **Terminé quand :** le `regulatoryRef` d'une règle de S5 peut pointer vers `document#passage`. La liste de liens eBay de S5-03 est alimentée par le corpus, avec saisie libre conservée.
- [ ] **S5b-10 [P1]** Tests et documentation
  - **Terminé quand :** les tests ci-dessous passent, la structure du corpus est documentée, et la commande d'export est ajoutée à la documentation CLI.

### Structure du corpus

```
corpus/
  manifest.json              index de tous les documents
  documents/
    eu-reg-2023-988/
      meta.json
      text.md                texte intégral si redistribuable
      chunks.jsonl           passages numérotés
    ebay-de-product-safety-4300/
      meta.json
      excerpt.md             extraits courts + résumé de l'opérateur
      chunks.jsonl
  families.json              famille → documents
  CHANGELOG.md               ajouts, changements d'empreinte
  LICENSES.md                statut de redistribution par document
```

### Exemples

```json
{
  "id": "ebay-de-product-safety-4300",
  "title": "Grundsatz zur Produktsicherheit",
  "issuer": "eBay",
  "type": "EBAY_POLICY",
  "scope": "EU",
  "marketplaces": ["EBAY_DE"],
  "language": "de",
  "url": "https://www.ebay.de/help/policies/prohibited-restricted-items/recalled-items-policy?id=4300",
  "retrievedAt": "2026-10-20",
  "inForceFrom": null,
  "sha256": "<calculé à l'import>",
  "status": "current",
  "redistribution": "EXCERPT_ONLY",
  "families": ["ultrasons", "crics", "presses-chaud"],
  "operatorNote": "Le slug dit recalled-items, le titre réel est Grundsatz zur Produktsicherheit."
}
```

```json
{
  "document": "ebay-de-product-safety-4300",
  "passageId": "ebay-de-product-safety-4300#p012",
  "text": "<extrait court>",
  "position": 12,
  "sha256": "<empreinte du passage>"
}
```

```json
{
  "family": "ultrasons chauffants",
  "documents": ["ebay-de-product-safety-4300", "ebay-fr-product-safety-4300", "ebay-fr-safety-disclosures-5407"],
  "reason": "Équipement électrique à chauffage, 3 incidents sur 5 annonces",
  "reviewedBy": "<opérateur>",
  "reviewedAt": "<date>"
}
```

Types de documents : `REGULATION`, `DIRECTIVE`, `HARMONISED_STANDARD_REF`, `EBAY_POLICY`, `GUIDANCE`, `RECALL_ALERT`, `INTERNAL_NOTE`.

### Exemple de commande d'export

```
python scripts/maintenance/export_corpus.py --profile shareable --output exports/corpus_shareable_2026-10-20.zip
```

Contenu attendu du zip `shareable` : documents `FULL`, extraits et résumés des documents `EXCERPT_ONLY`, références des documents `REFERENCE_ONLY`, `families.json`, les règles de S5 en version figée et, si demandé, les dossiers de S3 sans donnée acheteur. Le profil `internal` ajoute le texte intégral stocké localement et l'historique d'incidents, jamais de secret ni de donnée acheteur.

### Tests
1. Deux exports successifs d'un même état ont le même `checksums.sha256`.
2. Le profil `shareable` n'inclut aucun texte `REFERENCE_ONLY` ni texte intégral `EXCERPT_ONLY`.
3. Les identifiants de passages sont stables après réimport d'un document inchangé.
4. Un document dont l'empreinte change passe en `superseded`, l'ancienne version est conservée, un événement agrégé est écrit.
5. Une page inaccessible est signalée, aucun contenu n'est reconstitué.
6. Une famille sans document est affichée « sans référence ».
7. L'affichage de l'écran Corpus n'écrit aucun événement.
8. Aucun secret ni donnée acheteur dans le zip.
9. Aucun appel d'écriture eBay.

### Prompt pour l'agent

````
Mission S5b : corpus de conformité. Lis d'abord la section S5b de la
roadmap sécurité et les sections 3 et 4.
Phase 1, lecture seule : (1) relis chaque source candidate et remplis
le tableau d'audit des droits (titre réel, émetteur, URL, langue,
date, redistribution proposée), sans reconstituer une page
inaccessible ; (2) propose l'emplacement de stockage (fichiers
versionnés et index SQLite) et justifie toute nouvelle table ;
(3) propose la structure meta.json, chunks.jsonl, families.json ;
(4) décris l'export zip reproductible. Arrête-toi pour ma validation,
y compris sur le statut de redistribution de chaque document.
Phase 2 après validation : import, index, surveillance de fraîcheur,
export, écran Corpus en lecture seule, tests, documentation, roadmap
et CSV sans cocher ce qui n'est pas prouvé.
Règles : aucune écriture eBay, aucune norme payante en texte intégral,
aucune URL non lue, pas d'événement à l'affichage, pas de secret.
````

### Critères de sortie
- [ ] Le corpus contient les documents validés, chacun avec empreinte, date et statut de redistribution.
- [ ] Un zip `shareable` est généré, reproductible, et relu par l'opérateur avant tout partage.
- [ ] Chaque famille connue a ses documents ou la mention « sans référence ».

### Notes / décisions
- Date de validation :
- Responsable :
- Risques ouverts : droits d'auteur à faire confirmer ; les pages eBay peuvent changer sans préavis ; un corpus incomplet ne doit jamais être lu comme « aucun écart ».

---

## S6 : Contrôle à l'ajout de produit

**Horizon :** semaines 8-12
**Priorité :** P1
**Objectif :** qu'un produit d'une famille déjà touchée ne soit pas publié sans revue.

### TODO

- [ ] **S6-01 [P0]** Audit du flux Publish
  - **Terminé quand :** rapport indiquant s'il existe un point d'accroche propre avant publication (fichier, fonction, état de l'annonce). Si non, S6 est reporté.
- [ ] **S6-02 [P0]** Composition du contrôle
  - **Terminé quand :** résultat = règles S5 + champs réglementaires requis par la catégorie + historique de la famille (incidents passés). Chaque résultat indique la règle, l'extrait, la sévérité et la raison.
- [ ] **S6-03 [P0]** Comportement par sévérité
  - **Terminé quand :** `BLOCK` empêche la publication ; `REVIEW` exige une justification écrite ; `INFO` affiche seulement.
- [ ] **S6-04 [P0]** Contournement tracé
  - **Terminé quand :** tout contournement d'un `BLOCK` ou `REVIEW` journalise acteur, motif, règle et horodatage. Il n'est jamais silencieux.
- [ ] **S6-05 [P1]** Écran de revue dans Publish
  - **Terminé quand :** résultats du contrôle visibles avant confirmation, avec lien vers la règle et vers l'incident historique de la famille.
- [ ] **S6-06 [P1]** Option `VerifyAddItem` (facultative)
  - **Terminé quand :** si retenue, présentée comme contrôle de structure uniquement. eBay indique qu'il n'exécute pas tous les contrôles de politique : jamais un feu vert « conforme ».
- [ ] **S6-07 [P1]** Mesure d'efficacité
  - **Terminé quand :** nombre de produits bloqués, revus, contournés, et suite donnée à chacun.
- [x] **S6-07A [P0]** Blocage exact d'une référence fournisseur déjà restreinte par eBay
  - **Terminé quand :** l'identité canonique fournisseur est indépendante du domaine pays ; une restriction eBay prouvée bloque cette référence sur tous les shops et marketplaces internes. Une fin manuelle produit seulement un avertissement confirmable. Le contrôle est appliqué à la file, à la capture serveur et juste avant la première publication.
  - **Livré :** `supplier_product_guard.py`, préflight batch de l'extension, contrôle autoritaire de `capture_api.py` et relecture avant `publish_unpublished_offer`. Aucun rapprochement par titre ou catégorie.
- [ ] **S6-07B [P0]** Reprise opérateur des protections produit
  - **Terminé quand :** la simulation puis l'application de `backfill_supplier_product_guards.py` ont été relues ; toute restriction active non rattachable est visible comme anomalie. La levée globale exige opérateur et preuve et ne découle jamais d'`ActiveList` ou du trafic.

### Vérification assistée par IA (après le code, d'abord en mode ombre)

**Stratégie retenue : hybride, le code décide.**

| Couche | Rôle | Exemples |
|---|---|---|
| Code | Règles déterministes, `BLOCK` et `REVIEW` | Mots-clés (S5), famille déjà touchée, champs `Regulatory` requis par la catégorie, historique d'incidents |
| IA ciblée | Interprétation, jamais décision finale | Classer un produit dans une famille, lire une fiche fournisseur (marquage CE, fabricant), rapprocher le produit de passages du corpus, expliquer un écart |
| Humain | Tranche `REVIEW`, valide tout contournement | Écran de revue de S6-05 |

Pas de « full IA » (non reproductible, citations inventées, pas de preuve) ni de « full code » (les familles nouvelles lui échappent). Pas de framework d'orchestration : un module dans l'application Flask.

- [ ] **S6-08 [P0]** Contrat d'entrée et de sortie de l'IA
  - **Terminé quand :** l'entrée est minimale (titre, catégorie, aspects, extraits de description tronqués, passages candidats du corpus via `families.json`), sans secret ni donnée acheteur. La sortie est un JSON validé par un schéma.
- [ ] **S6-09 [P0]** Vérificateur de citations
  - **Terminé quand :** chaque passage cité existe dans le corpus et la citation y figure mot pour mot. Sinon, la réponse est rejetée et un événement agrégé est écrit.
- [ ] **S6-10 [P0]** Garde-fous
  - **Terminé quand :** l'IA peut escalader vers `REVIEW`, jamais bloquer seule, jamais lever un blocage du code, jamais conclure « conforme » (au mieux « aucun écart détecté dans le corpus fourni »). IA indisponible ou réponse rejetée : les règles du code s'appliquent seules. Produit inconnu du code : `REVIEW`, pas « OK ».
- [ ] **S6-11 [P0]** Mode ombre
  - **Terminé quand :** l'IA tourne sur les 14 annonces restreintes et les 40 témoins de S3, sans aucun effet sur une décision. Chaque sortie est conservée avec son verdict de vérification.
- [ ] **S6-12 [P1]** Cache et coût
  - **Terminé quand :** résultat mis en cache par empreinte du produit (un appel par produit modifié, pas par consultation). Nombre d'appels et coût par produit rapportés.
- [ ] **S6-13 [P1]** Lecture structurée d'une fiche fournisseur
  - **Terminé quand :** extraction de champs (marquage CE présent, fabricant, adresse, document de conformité) avec « non renseigné » pour toute valeur absente, jamais une valeur inventée.
- [ ] **S6-14 [P1]** Bilan du mode ombre (gate G-IA)
  - **Terminé quand :** rapport chiffré : ce que l'IA trouve que le code ne trouve pas, faux positifs, citations rejetées, coût. Avec 14 incidents, la conclusion reste indicative : aucun gain n'est présenté comme prouvé. L'opérateur décide de l'activation pour l'escalade.

Exemple de sortie IA attendue :

```json
{
  "productRef": "<ebayId ou id candidat>",
  "family": "ultrasons chauffants",
  "familyConfidence": "MOYEN",
  "findings": [
    {
      "type": "MISSING_FIELD",
      "field": "Regulatory.ResponsiblePersons",
      "evidencePassages": ["ebay-fr-safety-disclosures-5407#p004"],
      "quote": "<citation exacte, courte>",
      "explanation": "Information requise pour la catégorie, absente de la fiche."
    }
  ],
  "suggestedAction": "REVIEW",
  "notConclusive": "Absence d'écart dans le corpus fourni ne vaut pas conformité."
}
```

Exemple d'instruction à l'IA (à adapter par l'agent) :

```
Tu aides un opérateur à relire un produit avant publication sur eBay.
Tu ne décides rien et tu ne dis jamais qu'un produit est conforme.
Réponds uniquement par un JSON conforme au schéma fourni.
Chaque constat cite un identifiant de passage et une citation exacte
issue des passages fournis. Si tu n'as pas de passage, écris
« sans référence » et n'invente aucune norme ni aucun article.
Si une information manque, écris « non renseigné ».
```

Tests :
1. Une citation absente du corpus ou modifiée est rejetée.
2. Une réponse hors schéma est rejetée.
3. IA indisponible : le résultat du code est inchangé.
4. L'IA ne peut ni bloquer seule ni lever un blocage.
5. Produit inconnu : `REVIEW`.
6. Même empreinte de produit : un seul appel (cache).
7. Mode ombre : aucune décision ni écriture modifiée.
8. Aucun secret ni donnée acheteur envoyés au modèle.

Prompt pour l'agent :

````
Mission S6 partie IA : vérification assistée en mode ombre. Lis les
sections S5b et S6 de la roadmap sécurité. Préalable : S5 et S5b
livrés. Phase 1 (plan, arrêt) : choix du modèle laissé à l'opérateur,
schéma JSON, minimisation des données envoyées, vérificateur de
citations, cache, estimation du coût. Phase 2 après validation :
implémentation, mode ombre sur les 14 annonces restreintes et les
40 témoins, rapport chiffré. L'IA n'a aucun effet sur les décisions
tant que G-IA n'est pas validé. Aucune écriture eBay. Aucune
conclusion « conforme ».
````

### Exemple de message à l'opérateur

```
Contrôle avant publication : REVIEW
Produit : VEVOR Ultraschallreiniger 6 L
Règle : « Ultraschall » (v2, REVIEW), famille « ultrasons chauffants »
Historique de la famille : 3 incidents sur 5 annonces (voir Sécurité > Historique)
Champs réglementaires de la catégorie : Manufacturer REQUIRED (absent), ResponsiblePersons REQUIRED (absent)
Action : justification obligatoire pour continuer.
```

### Critères de sortie
- [ ] Un produit d'une famille touchée ne passe pas sans revue tracée.
- [ ] Le mode ombre de l'IA est mesuré et son bilan validé avant toute escalade automatique (G-IA).
- [ ] Un contournement se retrouve dans Activité avec son motif.

### Notes / décisions
- Risques ouverts : un contrôle trop strict bloque des publications légitimes. Prévoir la désactivation d'une règle sans déploiement.

---

## S7 : Correction assistée de l'existant

**Horizon :** après S3
**Priorité :** P1
**Objectif :** réparer ce qui peut l'être, sans jamais écrire chez eBay sans décision explicite.

### TODO

- [ ] **S7-01 [P0]** Dossier de correction par annonce
  - **Terminé quand :** motif eBay, écarts déduits, correction proposée, confiance, données utilisées.
- [ ] **S7-02 [P0]** Validation humaine des propositions
  - **Terminé quand :** « accepter », « refuser », « reporter », avec commentaire et acteur. Aucune écriture eBay à cette étape.
- [ ] **S7-03 [P1]** Complétion des données locales
  - **Terminé quand :** les informations manquantes (fabricant, personne responsable UE, sécurité produit, documents) sont saisies dans la fiche locale, pas encore envoyées.
- [ ] **S7-04 [P0]** Décision d'écriture eBay (gate G-S7)
  - **Terminé quand :** accord écrit de l'opérateur, périmètre défini (une annonce d'essai), canal retenu (Inventory ou Trading), revérification juste avant l'envoi.
- [ ] **S7-05 [P1]** Envoi d'une correction sur une annonce d'essai
  - **Terminé quand :** envoi explicite, résultat enregistré, aucune levée automatique de restriction.
- [ ] **S7-06 [P1]** Observation du résultat
  - **Terminé quand :** nouvel état eBay (`GetItem`), nouveau message éventuel, délai de réaffichage.
- [ ] **S7-07 [P2]** Extension à d'autres annonces
  - **Terminé quand :** seulement après un essai réussi, par lots validés.

### Exemple de proposition

```
Annonce 398364762416 — Kabelgeländerpfosten 4er-Set
Motif eBay : Product safety (25097) ; texte détaillé : non disponible
Écart déduit : Manufacturer absent (REQUIRED pour la catégorie)
Proposition : renseigner le fabricant (nom, adresse, pays, contact)
Confiance : MOYEN (hypothèse, motif non documenté)
Décision : [ ] accepter  [ ] refuser  [ ] reporter    Commentaire : ______
Envoi eBay : NON (étape distincte, gate G-S7)
```

### Critères de sortie
- [ ] Cycle complet sur une annonce : détecté, motif, correction proposée, validée, envoyée, résultat observé.

### Notes / décisions
- Risques ouverts : une correction envoyée ne garantit pas la levée. eBay doit réexaminer l'annonce.

---

## S8 : Apprentissage

**Horizon :** en continu après S4
**Priorité :** P2
**Objectif :** transformer chaque incident en règle mesurée, sans automatiser la décision.

### TODO

- [ ] **S8-01 [P0]** Fiche d'incident clôturée
  - **Terminé quand :** champs : famille, motif documenté, cause retenue (avec statut « établie » ou « hypothèse »), correction, résultat, délai de résolution, récidive oui / non.
- [ ] **S8-02 [P1]** Règle candidate proposée depuis un incident
  - **Terminé quand :** une famille touchée est proposée à l'opérateur, qui accepte, modifie ou refuse. Jamais de création automatique.
- [ ] **S8-03 [P1]** Mesure des règles
  - **Terminé quand :** par règle : correspondances, incidents confirmés, faux positifs, annonces bloquées à tort.
- [ ] **S8-04 [P1]** Tableau de bord d'apprentissage
  - **Terminé quand :** incidents par famille et par mois, délai moyen de résolution, récidives, règles les plus utiles et les plus bruyantes, avec effectifs.
- [ ] **S8-05 [P2]** Revue périodique
  - **Terminé quand :** revue mensuelle des règles : maintenir, ajuster, désactiver, avec décision journalisée.
- [ ] **S8-06 [P2]** Relier aux décisions de retrait de la roadmap performance
  - **Terminé quand :** une annonce `EBAY_RESTRICTION_ACTIVE` n'apparaît pas comme candidate au retrait pour faible performance, et inversement la conformité reste une condition bloquante des décisions J04.

### Exemple de fiche

```
Incident : famille « ultrasons chauffants », 3 annonces, détectées le 2026-10-04 et 2026-10-10
Motif eBay : Product safety (25097) ; texte détaillé : <texte importé le …>
Cause retenue : HYPOTHÈSE — fabricant et personne responsable UE non renseignés
Correction : champs renseignés le …, annonce 920005913545 réaffichée le …
Résultat : 1 réaffichée, 2 toujours retirées
Règle candidate : « Ultraschall » REVIEW (acceptée par l'opérateur le …)
Leçon : vérifier Manufacturer et ResponsiblePersons avant publication de cette famille
```

### Critères de sortie
- [ ] Chaque règle s'appuie sur des incidents documentés.
- [ ] Les effets d'une règle sont mesurés et revus.

---

## 7. Modèle de données minimal (à valider au plan de chaque jalon)

| Objet | Rôle | Emplacement envisagé |
|---|---|---|
| Incident | Violation sur une annonce, cycle de vie | `ebayListingHistory` + `ebayActivityEvents` (existants) |
| Motif documenté | Texte eBay brut, source, date | Détails d'événement ou nouvelle table, à justifier en S2 |
| Contrôle de détection | Date du dernier `GetItem` par annonce | Colonne ou table légère, à justifier en S1 |
| Exigence réglementaire de catégorie | Résultat de `getRegulatoryPolicies`, daté | Cache local à justifier en S2 |
| Règle | Mot-clé ou famille, sévérité, version | Nouvelle table (aucun emplacement existant) |
| Référence réglementaire | Portée, type, texte libre, lien | Liée à la règle |
| Fiche d'apprentissage | Cause retenue, correction, résultat | Liée à l'incident |
| Document du corpus | Métadonnées, empreinte, statut de redistribution | Fichiers versionnés + index SQLite léger, à justifier en S5b |
| Passage du corpus | Texte découpé, identifiant stable `document#passage` | `chunks.jsonl` + index, à justifier en S5b |
| Famille → documents | Association des familles aux documents applicables | `families.json` |
| Sortie IA en mode ombre | Résultat JSON, passages cités, verdict du vérificateur de citations | Fichier JSONL ou table, à justifier en S6 |

## 8. Audit : événements par jalon

| Jalon | Événements | Remarque |
|---|---|---|
| S1 | Détection, transition `correctable → removed`, levée | `sourceKey` avec empreinte de preuve, jamais bloquée par un code déjà vu |
| S2 | Import de motif, échec de lecture, réponse inexploitable | Une absence de message n'est pas une erreur |
| S4 | Levée validée ou refusée, import de motif | L'affichage n'écrit rien |
| S5b | Document ajouté, empreinte modifiée, document `superseded`, export généré (profil, nombre de documents) | Un changement d'empreinte est un signal, pas une erreur |
| S5 | Règle créée, modifiée, désactivée, contrôle rétrospectif (agrégé) | Une correspondance attendue n'est pas une erreur |
| S6 | Contrôle effectué, contournement avec motif, blocage | Un blocage est un événement métier, pas une erreur système |
| S6 (IA) | Réponse IA rejetée (citation invalide), IA indisponible, escalade vers `REVIEW`, bilan du mode ombre | Agrégé par exécution, jamais un événement par produit consulté |
| S7 | Proposition décidée, envoi eBay, échec d'envoi | Acteur et horodatage obligatoires |
| S8 | Fiche close, règle candidate décidée | |

## 9. Indicateurs de pilotage

- Détection : part du catalogue contrôlée dans les 7 derniers jours, délai médian entre retrait eBay et détection locale.
- Incidents : nombre ouvert, par sous-statut, par famille, délai de résolution.
- Motifs : part des incidents avec `documentedReason`.
- Règles : correspondances, faux positifs, contournements.
- Prévention : produits bloqués ou revus avant publication, récidives après règle.

## 10. Risques et points à vérifier

- Le motif détaillé n'est peut-être pas accessible par API : l'import manuel doit être prévu comme mode normal.
- Plusieurs retraits de sécurité produit rapprochés peuvent mener à une limitation de vente : suivre le compte dans Seller Hub.
- Petits effectifs : toute statistique est une hypothèse.
- Une règle trop large bloque des produits sains. Démarrer en `REVIEW`.
- `ActiveList` ne remonte pas les blocages : ne jamais lire « présent dans mes annonces » comme « visible et achetable ».
- Dérive de périmètre : la rubrique n'est pas un outil d'avis juridique.
- Droits sur les textes : les normes EN harmonisées sont payantes et protégées ; les pages d'aide eBay sont protégées. À faire confirmer avant tout export à un tiers. Stocker la référence, l'URL, l'empreinte et une note plutôt que le texte intégral.
- Hallucination de l'IA : normes ou articles inventés. Parade : citations vérifiées mot pour mot par le code, sinon rejet.
- Sur-ingénierie : pas de framework d'orchestration d'agents. Un module dans l'application Flask suffit.
- Les liens eBay peuvent changer : stocker la date de relevé et relire périodiquement.
- Les références API marquées **[À VÉRIFIER]** peuvent être obsolètes (la Compliance API en est la preuve).

## 11. Hors périmètre initial

Écritures eBay automatiques, clôture automatique d'annonces, correction automatique de fiches, avis juridique, périmètre US actif, collecte de trafic, partie D de la roadmap performance, prix concurrents.

---

## 12. Prompts d'ensemble pour l'agent

### Démarrage d'un jalon

````
Lis EBAY_SECURITY_ROADMAP.md, section <Sx>, ainsi que les sections 3
(règles non négociables) et 4 (lexique). Produis un plan court :
fichiers touchés, fonctions, tables éventuelles (justifiées), tests,
risques. N'écris aucun code avant ma validation. Aucune écriture eBay.
````

### Clôture d'un jalon

````
Mets à jour EBAY_SECURITY_ROADMAP.md et EBAY_SECURITY_TODO.csv : coche
une case seulement si son critère « Terminé quand » est prouvé par un
test ou un relevé, et cite la preuve. Laisse les autres cases ouvertes
avec la raison. Ajoute la date, les décisions et les risques ouverts
dans « Notes / décisions ». Ne coche aucun jalon entier sans ma
validation.
````

### Revue d'un rapport

````
Rapport reçu. Pour chaque affirmation, indique : prouvé par le code ou
les données, déduit, ou à vérifier. Liste ce qui contredit la
roadmap. Ne modifie rien.
````

## 13. Ordre d'exécution recommandé

1. **S0** aujourd'hui : motifs réels, contrôle des 53 annonces.
2. **S2** en lecture seule en parallèle, puis **S1** restant (rotation, couverture).
3. **S3** une fois les motifs connus.
4. **S4** sur les données déjà en base, enrichi par S2 et S3.
5. **S5b** (corpus), puis **S5**, puis **S6** si le flux Publish le permet, d'abord avec le code seul, puis l'IA en mode ombre.
6. **S7** après accord explicite sur l'écriture.
7. **S8** en continu.

La partie D de la roadmap performance démarre après la validation de CP10, indépendamment de ce programme.

## 14. Notes / décisions globales

- Date de validation :
- Responsable :
- Décision sur la création des règles `BLOCK` (S0-07) :
- Accord sur l'écriture eBay (G-S7) : non accordé
- Risques ouverts : motif non accessible par API ; limitation de compte possible ; petits effectifs.
