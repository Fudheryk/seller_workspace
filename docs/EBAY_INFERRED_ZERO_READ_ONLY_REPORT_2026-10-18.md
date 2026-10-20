# Score Performance et test `inferred_zero` — 18 octobre 2026

Périmètre : shop 1, données SQLite lues en mode `query_only`, sans appel eBay, sans relance de collecte, sans écriture de métrique ni d’audit. `inferred_zero` reste désactivé : une absence reste `missing` dans le moteur, l’API et l’écran.

## A. Corrections du moteur

### Existence et statut `NOUVEAU`

Une seule décision datée est désormais utilisée par le dénominateur, le score et cette analyse :

- `ONLINE_PROVEN` : publication eBay datée antérieure au jour, ou trafic déjà observé à cette date ;
- `NOT_ONLINE` : publication prouvée après le jour, ou fin prouvée avant le jour ;
- `EXISTENCE_UNPROVEN` : aucune date fiable.

La date locale `created` n’est plus une date de publication. Les anciennes décisions séparées de présence, de pré-publication et d’éligibilité ont été remplacées par cette fonction. Une existence non prouvée n’entre plus dans le dénominateur.

L’écart sur `NOUVEAU` provient des sources réellement présentes en base : 1 167 offres/publications ont un `publishedAt` compris entre le 30 août et le 10 octobre 2026 ; 1 164 événements `published_live` ont la même origine `pending_offer`. Seules 7 annonces ont actuellement une date de début relue directement depuis eBay, dont 4 anciennes. L’affirmation antérieure « 863 annonces de plus de 90 jours » n’est donc pas étayée par les dates fiables actuellement stockées. Les 772 statuts `NOUVEAU` sont cohérents avec les publications récentes enregistrées ; la courte durée de collecte n’est plus utilisée pour les produire.

Sur les 907 annonces actives, 864 ont une date de début fiable et 43 n’en ont pas. Ces dernières reçoivent maintenant `EXISTENCE_UNPROVEN`, comme statut si le score est calculable, ou comme motif si moins de deux composantes le sont.

### Répartition réelle

Calcul en lecture seule sur la période affichée du 1er au 16 octobre 2026, 1 126 annonces actives ou historiques :

| Résultat | Nombre |
|---|---:|
| `NOUVEAU` | 772 |
| `EXISTENCE_UNPROVEN` (score calculable) | 42 |
| `A_SURVEILLER` | 1 |
| `COVERAGE_LT_50` | 216 |
| `COMPONENTS_INSUFFICIENT` | 73 |
| `NO_IN_STOCK_DAYS` | 17 |
| `AVAILABILITY_UNKNOWN` | 4 |
| `EXISTENCE_UNPROVEN` (score indisponible) | 1 |
| Statut vide | 0 |

Les anciens statuts vides venaient d’un chemin sans valeur finale : score au-dessus du seuil bas, confiance faible, sans autre règle applicable. Le moteur attribue maintenant toujours `SANS_SIGNAL_FORT`, `SCORE_PARTIEL_INFORMATIF` ou `EXISTENCE_UNPROVEN`.

`COMPONENTS_INSUFFICIENT` n’est déclenché que lorsque moins de deux composantes sont calculables. Les 73 cas actuels — 66 dans le relevé antérieur — manquent tous la visibilité et la conversion à cause d’une couverture inférieure à 50 %, tandis que l’attractivité reste indisponible faute de ventilation des sources de vues. L’augmentation vient de la suppression de la déduction implicite de zéros ; elle ne correspond pas au retour d’un seuil global de 70 %.

Le score à deux composantes est affiché « Visibilité (score partiel) » et « pas un score global ». Il ne produit ni goulot, ni `A_CORRIGER`, ni `REVIEW_CANDIDATE`, et n’est pas le tri par défaut.

## B. Test empirique `inferred_zero`

### Rapports admissibles

Les contrôles `status=validated`, `reportEnd` et `lastUpdated` couvrant la fin de journée retiennent 95 rapports consécutifs :

| Marketplace | Jours inclus | Nombre |
|---|---|---:|
| eBay FR | chaque jour du 30 août au 17 octobre 2026 | 49 |
| eBay DE | chaque jour du 2 septembre au 17 octobre 2026 | 46 |

US, GB, rapports incomplets et journées non validées sont exclus. Dans ce périmètre, 25 278 cellules annonce × jour n’ont ni impressions ni vues observées.

### Classification des absences

| Première condition satisfaite | Cellules |
|---|---:|
| `NOT_ONLINE` | 21 294 |
| `EXISTENCE_UNPROVEN` | 199 |
| `OUT_OF_STOCK_OR_UNKNOWN` | 3 785 |
| dont `AVAILABILITY_UNKNOWN` | 3 785 |
| dont `NO_IN_STOCK_DAYS` | 0 |
| `ELIGIBLE_ABSENCE` | **0** |

La classification appelle la fonction d’existence unique et `daily_availability`, avec fraîcheur de 4 h 30 et couverture minimale de 75 %. Elle ne reproduit aucune de ces règles.

### Plausibilité a–f

L’échantillon `ELIGIBLE_ABSENCE` est vide. Les tests de voisinage, ventes contradictoires, lots de 200, concentration par marketplace/catégorie/ancienneté et stabilité ne peuvent donc pas produire un pourcentage significatif : tous leurs effectifs éligibles valent zéro.

Informations descriptives hors échantillon éligible :

- 2 175 cellules contiennent un vrai zéro observé simultanément pour impressions et vues ; 2 172 ont une disponibilité journalière inconnue et 3 une existence non établie ou hors ligne. Aucune ne constitue donc un comparateur « en ligne + disponible » valide.
- Sur ces 2 175 vrais zéros bruts, 842 (38,71 %) ont du trafic positif la veille et le lendemain ; volumes voisins : minimum 1, médiane 2, p90 5, maximum 24. Ce chiffre ne doit pas être extrapolé au périmètre éligible vide.
- L’archive contient 20 journées avec plusieurs instants de lecture, 10 FR et 10 DE. Elle contient 1 235 changements de valeur, tous DE. Cette archive conserve des lignes présentes, pas la liste exhaustive des identifiants absents à chaque lecture : elle ne permet pas de savoir si une annonce omise à la première lecture est apparue ensuite.

### Impact simulé

- Annonces dont la couverture d’impressions est actuellement inférieure à 50 % sur la période : 305, contre 276 dans l’ancien relevé. L’écart vient du dénominateur corrigé et de la suppression du zéro implicite.
- `ELIGIBLE_ABSENCE` disponible pour augmenter cette couverture : 0.
- Annonces franchissant 50 % dans la simulation : 0.
- Histogramme des scores partiels : inchangé, puisqu’aucun zéro ne peut être déduit.
- Blocages de score indépendants de cette hypothèse : 17 `NO_IN_STOCK_DAYS` et 4 `AVAILABILITY_UNKNOWN`.

### Verdict

Les quatre critères de décision sont **indéterminables**, faute d’un seul cas `ELIGIBLE_ABSENCE`. Il ne faut ni activer globalement `inferred_zero`, ni l’activer sur FR ou DE. La recommandation est d’attendre assez de journées où la disponibilité fournisseur atteint réellement 75 % de couverture, puis de rejouer exactement cette analyse. Modifier les seuils pour créer artificiellement un échantillon invaliderait le test.

La compatibilité d’affichage avec un futur état `inferred_zero` est préparée, sans branchement dans le calcul ni dans les règles de couverture. Les tests confirment que `missing`, zéro observé et `not_applicable` restent distincts.

## D. Proposition séparée — collecte des 7 ventilations

À ne pas implémenter avant validation de CP10 et CP06 sur une journée réelle.

- Tester une seule journée juste avant le cron de 6 h 20, sur les mêmes lots de 200, en mesurant taille JSON, temps de téléchargement, temps de parsing et lignes produites.
- Les 7 métriques demandées restent dans le même rapport Analytics : le nombre d’appels ne change pas. Avec les 577 annonces DE et 261 FR actives actuelles, cela représente 3 lots DE + 2 lots FR, soit 5 appels quotidiens.
- Conserver le schéma en lignes avec clé `(shopId, ebayId, day, metric)` et l’index de lecture `(shopId, day, metric)` déjà adaptés à ce modèle.
- Projection prospective : 838 annonces × 365 jours × 7 métriques = 2 141 090 lignes/an. La taille actuellement mesurée de la table et de ses deux index est d’environ 40,1 Mo pour 228 767 lignes, soit environ 175 octets par ligne. Projection : environ 375 Mo/an, avec une réserve opérationnelle de 450 à 550 Mo pour WAL, croissance et maintenance. Mesurer séparément la taille de la sauvegarde compressée lors du test.
- Activation uniquement à partir d’une date de mise en service explicite, sans rattrapage historique.

Arrêt après cette analyse : aucune partie C n’est implémentée.
