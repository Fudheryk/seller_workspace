# Références d'interface eBay

Cet emplacement conserve les captures et maquettes servant de références à
l'interface produit. Le nom commercial de l'outil n'est pas encore fixé; les
fichiers doivent donc décrire l'écran et non une marque provisoire.

## Classement

- `listings/`: catalogue des annonces et filtres;
- `review/`: anomalies, brouillons et actions opérateur;
- `activity/`: historique des synchronisations et modifications;
- `overview/`: synthèse d'un shop et enrôlement;
- `extension/`: parcours de capture et publication Chrome;
- `onboarding/`: connexion API/CSV, découverte et import initial;
- `settings/`: réglages du shop, protections et connexions;
- `auth/`: connexion au compte applicatif et point de départ de session.

Créer le sous-dossier utile au moment de déposer la première image. Utiliser
des noms explicites, par exemple:

```text
listings/desktop-all-listings.png
review/mobile-migration-conflict.png
extension/publication-confirmation.png
```

Les formats PNG, JPG et WebP sont acceptés. Ajouter si nécessaire un fichier
Markdown du même nom pour expliquer les interactions qui ne sont pas visibles
sur la capture.

## Statut dans le produit

Ces références font partie du contrat UX du MVP et de la roadmap active
`projects/seller_workspace/docs/EBAY_PRODUCT_ROADMAP.md`. Elles fixent en priorité:

- la hiérarchie de navigation;
- les informations visibles et leur regroupement;
- les libellés compréhensibles par le vendeur;
- les états, confirmations et actions opérateur;
- le passage desktop/mobile et le niveau de détail progressif.

Elles ne figent pas:

- le nom provisoire `ListShield`, le logo ou l'identité graphique finale;
- les valeurs, comptes, produits et volumes d'exemple;
- la présence au MVP d'une fonction classée P1, P2 ou hors périmètre dans la
  roadmap;
- une technologie frontend particulière.

En cas d'écart, la sécurité et les règles métier de la roadmap priment. Une
maquette ne peut notamment pas autoriser une publication, une association de
source ou une écriture eBay sans la confirmation prévue par le workflow.

## Matrice de couverture

| Référence | Contrat MVP (P0) | Éléments différés |
| --- | --- | --- |
| `auth/auth-reviewed-v2.png` | Connexion email/mot de passe, session vendeur, erreur claire et déconnexion accessible depuis l'interface authentifiée | Google Sign-In, inscription libre et mot de passe oublié après le socle de session MVP |
| `onboarding/onboarding-reviewed-v2.png` | Choix nouveau/existant, API/NO API, marketplaces, progression d'import, réglages essentiels et état prêt | Profit minimum réellement protecteur en P1 |
| `overview/overview-reviewed-v2.png` | État du shop, dernière synchronisation, compteurs Listings/Review, répartition marketplace et incidents | Ventes et profit consolidés sur 30 jours en P1 |
| `listings/listing-reviewed-v2.png` | Recherche, filtres Tous/Problèmes/Non suivis, source → marketplace, panneau de détail et actions sûres | Profit complet et actions bulk automatiques en P1 |
| `review/review-reviewed-v2.png` | Brouillons, sources à confirmer, ruptures, marges et erreurs dans une file commune avec action explicite | Application groupée de corrections en P1 |
| `activity/activity-reviewed-v2.png` | Journal chronologique filtrable, origine, avant/après, résultat et acteur | Analyses agrégées avancées après le MVP |
| `settings/settings-reviewed-v2.png` | Connexion, marketplaces, quantité/marge/promotion, validation, API/CSV et protections principales | Connecteurs fournisseurs supplémentaires en P2 |
| `extension/extension-reviewed-v2.png` | Une vue nominale: source, destination, coût, prix, frais, quantité, profit estimé, contrôles et confirmation | Automatisation avancée après validation de P0/P1 |

## Règle de validation

Un écran n'est pas considéré terminé parce qu'une maquette statique lui
ressemble. Il doit être alimenté par les contrats serveur, afficher les états
réels API/NO API et être couvert par des tests portant au minimum sur le chemin
nominal, l'état vide, l'erreur et l'action sensible avec confirmation.
