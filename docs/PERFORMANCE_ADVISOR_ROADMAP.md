# Assistant Performance — période de test et pistes d’évolution

## But

Transformer les métriques déjà collectées en décisions prudentes, explicables et
mesurables. L’assistant décrit des **signaux observés sur une annonce**. Il ne
prétend pas mesurer toute la demande du marché et ne modifie jamais un prix ou
une annonce sans une action explicite de l’opérateur.

Cette page est le registre de décision de la V1 jusqu’à la revue de fin de test.
Une case cochée signifie « prouvé ou décidé », pas « idée séduisante ».

## État actuel — V1

- [x] Conseils déterministes : visibilité, fiche, prix, stock limitant, attente.
- [x] Seuils minimaux d’ancienneté, disponibilité, impressions et vues.
- [x] Petits volumes affichés en valeurs brutes, sans pourcentage trompeur.
- [x] Comparaison de deux fenêtres de 14 jours autour d’un changement de prix.
- [x] Exclusion des 48 premières heures suivant le changement.
- [x] Effet déclaré non isolable si titre, catégorie, aspects ou publicité changent.
- [x] Aucun prix appliqué automatiquement et aucune écriture lors de la lecture.
- [x] Feedback explicite `utile`, `pas pertinent`, `incorrect` dans le détail.
- [x] Motifs structurés et commentaire facultatif.
- [x] Événement versionné dans `ebayActivityEvents`, sans journal parallèle.
- [x] Action prévue : suivi préparé à J+14.
- [x] Afficher et enregistrer le résultat réel à J+14.
- [x] Filtrer par type de conseil et trier globalement par priorité, confiance ou type.
- [x] Sélectionner la période par mois, avec trois mois par défaut et préférence
  mémorisée par shop indépendamment de l’annonce consultée.
- [x] Afficher le conseil dans le détail d’une annonce et ouvrir le même dialogue
  de preuve, feedback et suivi que depuis le tableau principal.
- [ ] Revue humaine de fin de période avant toute modification des règles.

## Gel actif de la V1

- [x] `performance-advisor-v1` est gelée à compter du **14 novembre 2026**.
- [ ] Date minimale de revue : **12 décembre 2026**, sous réserve d’avoir aussi
  atteint les seuils d’échantillon ci-dessous.
- [x] Pendant le gel, aucun seuil, poids, groupe, libellé de décision ou logique
  de recommandation ne change.
- [x] Restent autorisés : correction d’un défaut d’affichage, fiabilisation d’une
  donnée sans changer sa signification, sécurité et observabilité.
- [x] Toute évolution sémantique attend la revue humaine et utilisera une nouvelle
  `ruleVersion` ; les événements V1 restent lisibles.

État au démarrage du gel : `0` avis, `0` action prévue et `0` bilan dû. Le délai
de 28 jours est un minimum calendaire, jamais un substitut aux 30 avis requis.

## Protocole de test V1

### Durée et échantillon

- [ ] Conserver la même version de règles pendant au moins 28 jours.
- [ ] Obtenir au moins 30 avis, dont au moins 10 sur des conseils actionnables.
- [ ] Couvrir au moins deux marketplaces et les quatre groupes visibles.
- [ ] Ne pas conclure sur un type de conseil avec moins de 5 retours.
- [ ] Séparer les annonces récentes, saisonnières et à disponibilité instable.

### Signaux à mesurer

- taux d’ouverture du détail ;
- répartition utile / pas pertinent / incorrect ;
- motifs négatifs dominants ;
- part des conseils suivis d’une action ;
- résultat à J+14 : amélioration, neutre, négatif, non mesurable ;
- faux positifs par règle, marketplace et niveau de confiance ;
- couverture des métriques eBay au moment du conseil.

### Règles de décision

| Résultat observé | Décision |
|---|---|
| Retour utile et résultat positif récurrent | Conserver, puis affiner seulement si nécessaire |
| Utile mais résultat généralement neutre | Ajuster le levier ou le seuil |
| Pas pertinent pour une cause récurrente | Ajouter un garde-fou explicite |
| Incorrect ou données insuffisantes récurrentes | Désactiver la règle jusqu’à correction |
| Volume trop faible | Prolonger le test, ne pas extrapoler |
| Effet non isolable | Ne jamais attribuer le résultat au prix |

Les seuils ne sont pas modifiés pendant la période. Toute nouvelle version doit
changer `ruleVersion` et conserver la lecture des retours V1.

## Feedback suivant — résultat à J+14

À proposer seulement si l’opérateur a coché « Je prévois d’appliquer ce conseil ».

- [x] `amélioration observée` ;
- [x] `aucun effet visible` ;
- [x] `résultat négatif` ;
- [x] `non mesurable` ;
- [x] indiquer si l’action a réellement été effectuée et sa date ;
- [x] afficher les volumes avant/après, jamais seulement un pourcentage ;
- [x] détecter les changements concurrents intervenus entre-temps ;
- [x] permettre une note courte ;
- [x] écrire un nouvel événement lié au feedback initial ;
- [x] ne pas modifier automatiquement la recommandation ni les seuils.

Le bilan est proposé par Item ID même si le conseil recalculé ou son identifiant
a changé depuis l’avis initial. Il écrit `performance_advice_follow_up` dans
`ebayActivityEvents`, avec le lien vers l’événement initial, les preuves brutes
avant/après et les changements concurrents détectés côté serveur.

Un second bilan à J+28 ne sera ajouté que si J+14 s’avère trop court pour les
catégories observées. Il ne doit pas être créé par défaut.

## Portefeuille des pistes

### A. Fiabilité et qualité des données — priorité avant toute sophistication

- [ ] **A1 — Fraîcheur explicite.** Montrer le dernier jour finalisé pour trafic,
  ventes, publicité, prix et disponibilité. Bloquer un conseil si une source
  indispensable est trop ancienne.
- [ ] **A2 — Couverture par source.** Distinguer donnée absente, journée non
  finalisée, rapport eBay incomplet et zéro observé.
- [ ] **A3 — Anomalies API.** Relier un conseil fragile aux incidents Health ou
  aux rapports Analytics en erreur, sans dupliquer le Health.
- [ ] **A4 — Historique incomplet.** Expliquer la date réelle de début de chaque
  série et empêcher une comparaison antérieure à cette date.
- [ ] **A5 — Validation des ventes et remboursements.** Utiliser les montants nets
  seulement quand les frais et remboursements sont suffisamment couverts.

**Adopter si :** cela réduit les avis `insufficient_data` ou `incorrect` sans
masquer des opportunités légitimes. **Risque :** rendre trop de conseils
indisponibles ; préférer une explication à un faux zéro.

### B. Effet du prix

- [ ] **B1 — Réponse au dernier changement.** Conserver les deux fenêtres de 14
  jours et calibrer leur longueur avec les retours.
- [ ] **B2 — Plusieurs changements.** Montrer une chronologie courte des trois
  derniers paliers, sans prétendre isoler un effet si les périodes se chevauchent.
- [ ] **B3 — Prix plancher.** Simuler une baisse compatible avec coût fournisseur,
  frais eBay, publicité, frais fixes et marge minimale du shop.
- [ ] **B4 — Fourchette de test.** Proposer une fourchette, jamais un prix présenté
  comme optimal ; exiger confirmation.
- [ ] **B5 — Hausse sans dégradation.** Signaler une hausse de marge si trafic et
  conversion restent stables avec un volume suffisant.
- [ ] **B6 — Baisse inefficace.** Éviter une nouvelle baisse si la précédente n’a
  pas amélioré les signaux avec une puissance suffisante.
- [ ] **B7 — Position concurrentielle.** À étudier seulement si une source fiable
  et licite de prix concurrent livré existe par pays.

**Adopter si :** au moins cinq expériences prix sont mesurables et les retours
confirment le levier. **Risques :** marge détruite, saisonnalité, publicité ou
contenu modifié simultanément.

### C. Visibilité

- [ ] **C1 — Tendance absolue.** Comparer impressions par jour disponible sur des
  fenêtres égales, avec valeurs brutes.
- [ ] **C2 — Organique contre sponsorisé.** Séparer ce qui est réellement fourni
  par eBay ; ne pas déduire l’organique par soustraction si les périmètres divergent.
- [ ] **C3 — Test publicitaire.** Suggérer un test de taux uniquement avec marge
  disponible, historique de dépense et garde-fou budgétaire.
- [ ] **C4 — Perte soudaine.** Signaler une rupture de visibilité après une période
  stable, en excluant indisponibilité et incident de collecte.
- [ ] **C5 — Recherche contre boutique.** Utiliser les canaux détaillés déjà
  collectés pour orienter l’analyse, sans multiplier les colonnes principales.

**Adopter si :** le signal reste stable sur au moins deux fenêtres et n’est pas
expliqué par le stock. **Risque :** confondre évolution eBay globale et problème
propre à l’annonce.

### D. Qualité et attractivité de la fiche

- [ ] **D1 — Titre.** Détecter un faible passage impression → vue et proposer une
  revue, sans générer automatiquement un nouveau titre.
- [ ] **D2 — Image principale.** Comparer uniquement après un changement daté et
  avec suffisamment de trafic.
- [ ] **D3 — Catégorie et aspects.** Réutiliser readiness, restrictions et audit
  existants ; ne pas créer un second moteur de conformité.
- [ ] **D4 — Localisation.** Vérifier langue, unités et vocabulaire propres à la
  marketplace avant de conclure à un problème de prix.
- [ ] **D5 — Contenu concurrent.** Reporter tant qu’aucune source comparable et
  reproductible n’est validée.

**Adopter si :** les retours `wrong_lever` diminuent et une amélioration est
visible après une modification isolée. **Risque :** attribuer au contenu une
variation produite par le classement eBay.

### E. Conversion et demande observée

- [ ] **E1 — Intérêt sans vente.** Conserver le seuil minimal de vues, puis le
  calibrer par catégorie et prix seulement avec assez d’échantillons.
- [ ] **E2 — Demande croissante.** Signaler une progression durable des vues et
  impressions, pas un pic journalier.
- [ ] **E3 — Demande relative.** Cohorte catégorie + tranche de prix + ancienneté,
  avec repli explicite si elle est trop petite.
- [ ] **E4 — Ventes récentes.** Protéger les annonces ayant vendu récemment contre
  un conseil de retrait ou de baisse agressive.
- [ ] **E5 — Délai de conversion.** Étudier le temps entre exposition et vente si
  les données permettent réellement de relier les événements.

Le terme « demande » restera libellé **signal de demande observé sur l’annonce**.
Une annonce seule ne permet pas d’estimer la demande totale du marché.

### F. Disponibilité et fournisseur

- [ ] **F1 — Stock limitant.** Quantifier les jours où une annonce aurait pu être
  évaluée si le fournisseur avait été disponible.
- [ ] **F2 — Instabilité.** Distinguer une rupture ponctuelle d’une disponibilité
  structurellement faible.
- [ ] **F3 — Prix fournisseur.** Relier une variation de coût aux marges et au prix
  eBay sans confondre corrélation et décision automatique.
- [ ] **F4 — Qualité de collecte.** Suspendre la conclusion lors d’un CAPTCHA,
  d’une donnée non confirmée ou d’un fournisseur non relevé.

### G. Saisonnalité et contexte

- [ ] **G1 — Marqueur manuel saisonnier.** Premier garde-fou simple avant tout
  modèle statistique.
- [ ] **G2 — Comparaison année précédente.** Impossible avant un historique annuel
  suffisamment complet ; ne pas simuler cet historique.
- [ ] **G3 — Calendrier marketplace.** Jours fériés et événements commerciaux
  comme contexte, jamais comme preuve causale.
- [ ] **G4 — Nouveauté.** Conserver une phase de maturation et mesurer si 30 jours
  est adapté selon les catégories.

### H. Réexamen et retrait

- [ ] **H1 — Réexaminer, jamais retirer automatiquement.** Ancienneté minimale,
  disponibilité stable, couverture suffisante et aucune vente récente.
- [ ] **H2 — Raisons métier.** Réutiliser l’historique de retrait et les protections
  globales existantes.
- [ ] **H3 — Produits restreints.** Les politiques eBay suivent leur workflow de
  protection ; elles ne sont pas une recommandation de performance.
- [ ] **H4 — Coût d’opportunité.** À étudier après preuve que la limite d’annonces
  ou le capital immobilisé rend réellement ce calcul utile.

### I. Expérimentation et apprentissage

- [x] **I1 — Journal des décisions.** Feedback versionné dans le journal existant.
- [x] **I2 — Action effectuée.** Enregistrer date et nature réelle, distinctes de
  l’intention.
- [x] **I3 — Résultat J+14.** Bilan lié au feedback initial, sans modifier la règle.
- [ ] **I4 — Tableau de calibration.** Agréger les résultats par règle, confiance,
  marketplace et motif, avec seuil minimal d’échantillon.
- [ ] **I5 — Versions parallèles.** Reporter tout A/B test avant un volume suffisant.
- [ ] **I6 — Apprentissage automatique.** Non retenu tant que les règles simples
  n’ont pas produit assez d’actions et de résultats fiables.

### J. UX

- [x] **J1 — Rester compact.** Une colonne et une synthèse ; détails au clic.
- [ ] **J2 — Priorisation.** Mettre en avant au maximum trois pistes à la fois,
  classées par confiance et impact potentiel, pas par score brut seulement.
- [x] **J3 — Masquer le bruit.** Les données insuffisantes ne dominent pas la synthèse.
- [x] **J4 — Explication progressive.** Action, preuve courte, puis critères et réserves.
- [x] **J5 — Feedback discret.** Aucun avis demandé au chargement.
- [ ] **J6 — Suivi.** Regrouper les bilans dus seulement si leur nombre justifie un écran.
- [ ] **J7 — Accessibilité.** Valider clavier, états textuels et lecteurs d’écran.
- [x] **J8 — Filtre et tri.** Filtre explicite par groupe et tri avant pagination ;
  les pastilles de synthèse restent synchronisées avec le filtre.
- [x] **J9 — Période mensuelle.** La vue principale et le détail d’une annonce
  utilisent la même plage de mois ; la préférence est conservée dans le mécanisme
  de cookie existant et reste identique lorsqu’on change d’annonce.

## Données disponibles et limites connues au début du test

- trafic détaillé shop 1 : début septembre 2026 ;
- trafic détaillé shop 11 : 16 octobre 2026 ;
- prix quotidien exploitable shop 1 : 10 octobre 2026 ;
- prix quotidien exploitable shop 11 : 16 octobre 2026 ;
- impressions, impressions totales, vues et sources détaillées collectées ;
- disponibilité : `trackings` ;
- prix et shipping fournisseur : `supplierOfferChanges` ;
- ventes : Fulfillment ; frais/remboursements selon leur couverture réelle ;
- dépense publicitaire clairsemée, seulement quand les rapports Marketing la fournissent ;
- pas d’historique annuel pour une saisonnalité robuste ;
- pas de preuve causale lorsqu’un autre champ change en même temps.

## Revue de fin de période

- Rapport agrégé en lecture seule :
  `python -m projects.seller_workspace.scripts.diagnostics.report_performance_advisor_feedback --days 28`.
- [ ] Exporter un bilan agrégé, sans donnée acheteur ni secret.
- [ ] Lister les règles conservées sans modification.
- [ ] Lister les garde-fous à ajouter.
- [ ] Lister les règles à désactiver ou reporter.
- [ ] Choisir au maximum trois améliorations pour la version suivante.
- [ ] Publier une nouvelle `ruleVersion` seulement si la sémantique change.
- [ ] Conserver les retours V1 et leur version pour audit.
- [ ] Vérifier les tests, la couverture API et l’absence d’automatisation implicite.

## Hors périmètre jusqu’à décision explicite

- application automatique d’un prix ;
- retrait automatique d’une annonce ;
- apprentissage automatique sur un petit échantillon ;
- estimation de marché sans données concurrentes validées ;
- nouvel email ou nouveau journal ;
- modification des politiques de rétention existantes.
