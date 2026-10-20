# Dossier opérateur S0 — Protection immédiate

Ce dossier exécute uniquement les tâches manuelles `S0-01` à `S0-07` de
`docs/EBAY_SECURITY_ROADMAP.md`. Il ne déclenche aucun appel API et aucune
écriture eBay.

## Ordre d'exécution

1. `S0-01` — Ouvrir les six annonces dans Seller Hub, cliquer sur **Klären** et
   remplir les fichiers `evidence/<ebayId>_klaeren.txt`. Copier le texte exact,
   sans traduction ni interprétation. Si aucun motif n'est affiché, écrire
   explicitement `NON INDIQUE PAR EBAY`.
2. `S0-02` — Copier les e-mails correspondants dans
   `evidence/<ebayId>_email.txt`. Supprimer adresses personnelles, noms
   d'acheteurs, numéros de commande, téléphones et adresses postales. Conserver
   la date, l'objet et le texte eBay.
3. `S0-03` — Compléter `risk_review.csv` directement depuis Seller Hub, dans
   l'ordre déjà trié : presses à chaud, ultrasons, garde-corps, crics.
4. `S0-04` — Si eBay demande un champ ou document précis, noter chaque
   correction humaine dans `manual_corrections.csv`. Ne rien corriger depuis
   l'outil.
5. `S0-05` — Lire les sources officielles et remplir
   `family_requirements.md`. Séparer strictement texte officiel et déduction.
6. `S0-06` — Suivre `operations_checklist.md` pour le redémarrage et les
   vérifications en lecture seule.
7. `S0-07` — Faire signer la décision dans `decisions.md`.

## Règles de saisie

- Ne jamais stocker de secret, jeton, donnée acheteur ou adresse personnelle.
- Ne jamais reformuler une preuve eBay dans le champ réservé au texte exact.
- Une cellule inconnue reste `NON_RENSEIGNE`, jamais vide par supposition.
- Utiliser des dates ISO 8601 avec fuseau, par exemple
  `2026-10-20T14:30:00+02:00`.
- Une preuve locale ne devient jamais un motif « confirmé par eBay ».

## Validation

Après remplissage, joindre les chemins des preuves dans `EBAY_SECURITY_TODO.csv`.
Les cases de la roadmap restent ouvertes jusqu'à validation explicite de
l'opérateur.

