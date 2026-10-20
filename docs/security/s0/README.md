# Dossier opérateur S0 — Protection immédiate

Ce dossier exécute uniquement les tâches manuelles `S0-01` à `S0-07` de
`docs/EBAY_SECURITY_ROADMAP.md`. Il ne déclenche aucun appel API et aucune
écriture eBay.

## Ordre d'exécution

1. `S0-01` — **Terminé le 20/10/2026.** Les six relevés Klären assainis sont
   conservés dans `evidence/<ebayId>_klaeren.txt`, sans traduction ni
   interprétation.
2. `S0-02` — **Terminé le 20/10/2026.** Les six e-mails assainis sont conservés
   dans `evidence/<ebayId>_email.txt`. Dates, objets et texte eBay utile sont
   présents ; adresses, en-têtes de transport, identifiants techniques, liens
   et code de présentation ont été retirés.
3. `S0-03` — Compléter `risk_review.csv` directement depuis Seller Hub, dans
   l'ordre déjà trié : presses à chaud, ultrasons, garde-corps, crics.
4. `S0-04` — Si eBay demande un champ ou document précis, noter chaque
   correction humaine dans `manual_corrections.csv`. Ne rien corriger depuis
   l'outil. La demande VEVOR en attente et le message prêt à envoyer sont
   consignés dans `supplier_document_requests.md`.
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

## Avancement S0-03 au 20/10/2026

- Les 53 annonces ont été lues individuellement avec Trading `GetItem`, sans
  écriture eBay : 6 restrictions actives et 47 annonces actives sans signal
  administratif.
- Les colonnes préfixées `api_` conservent ce relevé séparément du contrôle
  Seller Hub. `API_ACTIVE_NO_SIGNAL` ne signifie jamais « aucune violation ».
- Six annonces ont une preuve Klären/e-mail, 28 autres figurent sans bandeau
  dans les extraits détaillés, et les 19 restantes sont couvertes par la
  confirmation globale de l'opérateur. Le total Seller Hub de six violations
  concorde avec les six restrictions retournées par `GetItem`.
- `S0-03` est terminé : 47 annonces `NORMAL`, 5 `RETIREE` et 1
  `HOLD_CORRIGEABLE`.
- Le bandeau Seller Hub de `920005913545` confirme l'état
  `HOLD_CORRIGEABLE` : l'annonce reste masquée jusqu'à correction. Cette
  preuve clôt le classement S0-03 mais ne constitue pas encore la correction
  documentaire attendue en S0-04.


## Validation

Les chemins des preuves sont consignés dans `EBAY_SECURITY_TODO.csv`. Une case
de la roadmap n'est cochée que lorsque son critère « Terminé quand » est étayé
par les fichiers associés.
