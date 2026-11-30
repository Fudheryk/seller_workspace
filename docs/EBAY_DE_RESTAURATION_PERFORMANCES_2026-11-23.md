# Annonces eBay DE supprimées accidentellement — classement de restauration

Dernière analyse : **23 novembre 2026**  
Shop : `1` — marketplace : `EBAY_DE`

## Conclusion opérateur

- **8 annonces à restaurer en priorité** : signal commercial ou période encore trop courte avec engagement.
- **11 annonces à restaurer seulement en test contrôlé de 30 jours** : potentiel possible, mais preuve insuffisante.
- **8 annonces à ne pas restaurer** : indisponibilité ou engagement quasi nul après une période déjà exploitable.
- Ne pas appliquer de baisse de prix ni de hausse publicitaire générale. Les causes ne sont pas les mêmes selon l'annonce.

Les deux suppressions voulues (`398365017844` et `398366267288`, indisponibles 60/59 jours) sont hors de cette analyse.

## Méthode et limites

Les jours observés sont les jours où Analytics possède une ligne `impressions` de qualité `observed` ou `inferred_zero`. Les impressions de la colonne ci-dessous sont les `total_impressions`, plus larges que les seules impressions de recherche. La fenêtre disponible va du **5 septembre au 21 novembre 2026** selon l'annonce. Une absence de métrique n'est pas interprétée comme zéro.

Les prix fournisseur proviennent du dernier état local produit. L'écart brut d'environ 33–36 % affiché par les données n'est **pas une marge nette** : frais eBay, publicité, TVA, retours et transport doivent encore être retranchés. Toute réduction doit rester soumise au plancher de marge existant.

## P1 — restaurer en priorité

| Rang | Ancien Item ID | Produit | Jours observés | Impressions | Vues | Ventes | Décision prix | Promotion |
|---:|---|---|---:|---:|---:|---:|---|---|
| 1 | `920093169139` | Saunaofen 9 kW | 21 (01–21/11) | 3 827 | 46 | **1 / 235 €** | Prix initial `232,90 €`, aucun rabais | Conserver **2 %** |
| 2 | `398366218051` | Coffre-fort 113 L | 77 (06/09–21/11) | 10 700 | 78 | 0 | Tester **−5 %** (`215,55 €`) si le plancher de marge l'autorise | Conserver **2 %** : la visibilité est déjà forte |
| 3 | `398364144737` | Remorque vélo 125 kg | 77 | 1 933 | 16 | 0 | Tester **−5 %** (`223,15 €`) | Conserver **2 %** |
| 4 | `920093172505` | Chauffage diesel 8 kW | 21 | 2 786 | 10 | 0 | Prix initial, puis test **−3 % max.** si toujours aucune vente après 14 jours | Conserver **2 %** ; travailler d'abord image/titre |
| 5 | `398366260051` | Valise rigide étanche | 77 | 361 | 6 | 0 | Aucun rabais initial (CTR 1,66 %) | Tester **4 %** : bon intérêt, faible volume |
| 6 | `920005758420` | Tour de potier 450 W | 49 (04/10–21/11) | 662 | 5 | 0 | Prix initial | Tester **3 %** |
| 7 | `398365614492` | Forge à gaz 15 L | 77 | 644 | 5 | 0 | Prix initial | Tester **3 %** |
| 8 | `920093542369` | Chauffe à induction 1100 W | 21 | 426 | 2 | 0 | Aucun rabais avant davantage de données | Tester **4 %** pendant 30 jours |

## P2 — restaurer seulement comme test de 30 jours

Restaurer par petits lots, conserver le prix initial et appliquer **2 %** par défaut. Passer à **3–4 %** seulement pour les références à faible volume d'impressions; ne pas cumuler hausse publicitaire et rabais au même moment, sinon le test devient illisible.

| Rang test | Ancien Item ID | Produit | Jours | Impressions | Vues | Motif |
|---:|---|---|---:|---:|---:|---|
| 1 | `398364235663` | Marteau-piqueur 3500 W | 77 | 1 736 | 7 | Engagement réel mais faible; test prix `−3 %` possible après 14 jours |
| 2 | `398362501702` | Glacière compresseur 22 L | 78 | 1 484 | 6 | Faible CTR; améliorer titre/photo avant de payer plus de promotion |
| 3 | `398371423024` | Glacière passive 47 L | 75 | 2 246 | 5 | Faible CTR et saison moins favorable; test sans rabais initial |
| 4 | `398366262638` | Scie à béton 305 mm | 77 | 1 573 | 5 | Intérêt limité mais non nul |
| 5 | `920004227111` | Coupe-carreaux 1200 mm | 50 | 694 | 3 | Données moyennes; test à 3 % |
| 6 | `920003894097` | Pompe immergée 1100 W / 105 m | 50 | 369 | 3 | Meilleur signal des pompes; test à 3 % |
| 7 | `920003834700` | Pompe immergée 750 W | 50 | 268 | 3 | CTR correct mais faible volume; test à 4 % |
| 8 | `398369600252` | Store latéral 200 × 300 cm | 76 | 1 109 | 3 | Produit saisonnier; restaurer plutôt au retour de saison |
| 9 | `920003822031` | Pompe immergée 1100 W / 190 L min | 50 | 391 | 2 | Signal faible; test uniquement si assortiment souhaité |
| 10 | `920172318580` | Caméra thermique Android | **0** | — | — | Aucune mesure : impossible de conclure; test 30 jours sans rabais |
| 11 | `920172213152` | Aiguille tire-fil 200 m | **0** | — | — | Aucune mesure : impossible de conclure; test 30 jours sans rabais |

Critère de sortie conseillé au terme du test : laisser supprimée une annonce ayant au moins 30 jours observés, au moins 500 impressions et zéro vue, ou au moins 1 000 impressions avec moins de 0,2 % de vues et aucune vente. Une annonce sans données ne doit jamais être supprimée pour « zéro performance ».

## P3 — laisser supprimées / ne pas restaurer

| Ancien Item ID | Produit | Jours | Impressions | Vues | Motif |
|---|---|---:|---:|---:|---|
| `920004488455` | Mélangeur à viande 30 L | 50 | 2 710 | 10 | **Stock fournisseur 0** et prix eBay sentinelle `9,99 €` inférieur au coût `149,90 €` |
| `920004769498` | Pompe à vide 5 CFM | 50 | 988 | 0 | Aucun clic malgré près de 1 000 impressions |
| `920003988028` | Siège de chariot élévateur | 50 | 466 | 0 | Aucun clic |
| `920006071713` | Taille-haie 6-en-1 | 49 | 2 021 | 2 | CTR 0,10 %, aucune vente |
| `920004180714` | Pompe submersible 21 000 l/h | 50 | 1 302 | 1 | CTR 0,08 %, aucune vente |
| `920004167705` | Pompe submersible 22 800 l/h | 50 | 710 | 1 | CTR 0,14 %, aucune vente |
| `398364765429` | Kit de porte coulissante | 77 | 254 | 1 | 77 jours sans conversion et très faible demande |
| `398367619282` | Clé à tube 110 cm | 76 | 198 | 1 | 76 jours sans conversion et très faible demande |

## Réponse prix et taux promotionnel

1. **Pas de rabais général.** Le coffre-fort et la remorque sont les deux meilleurs candidats à un test `−5 %`, car ils ont de la visibilité et des vues mais aucune conversion.
2. **Pas d'augmentation générale au-delà de la policy 2 %.** Une hausse ne résout pas une annonce déjà très exposée. Elle est pertinente à `3–4 %` seulement pour les produits dont le CTR est correct mais le volume faible (valise rigide, tour de potier, forge, chauffe à induction, certaines pompes du test).
3. **Restaurer le sauna sans modification.** C'est la seule preuve de vente; changer simultanément prix et promotion détruirait ce signal de référence.
4. **Un seul levier à la fois pendant 14 à 30 jours.** Mesurer ensuite impressions, vues, ventes, dépense publicitaire et marge nette avant la décision suivante.

## Historique

- **2026-11-23** — Analyse initiale des 27 suppressions DE accidentelles restantes, classement restauration/test/non-restauration et recommandations prix/publicité.
