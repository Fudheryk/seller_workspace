# Aspects eBay dynamiques

Le moteur utilise eBay Taxonomy comme source de vérité pour chaque marketplace et catégorie feuille. Il couvre les cas suivants : aspect absent, aspect obligatoire sans valeur, liste fermée sans correspondance, libellé localisé, cardinalité, changement de version de taxonomie, catégorie dépréciée et limitation du nombre d’appels.

## Modèle et cache

Chaque aspect conserve son libellé localisé, `required`, `usage`, `data_type`, `mode`, `cardinality`, `allowed_values`, la limite de longueur et son usage dans les variations. Le cache est indexé par marketplace, catégorie et `categoryTreeVersion`. Une vérification quotidienne légère compare la version distante; les aspects restent en cache tant que cette version ne change pas.

Les imports globaux via `fetchItemAspects` restent une optimisation ultérieure pour les marketplaces comportant assez de catégories actives pour rendre les appels unitaires coûteux.

## Concepts et résolution

Le code traite des concepts génériques. Leurs libellés eBay initiaux se trouvent dans `projects/seller_workspace/services/ebay/listing/aspect_aliases.json`, puis sont copiés dans `ebayAspectConceptAliases`. Cette table peut être enrichie ou désactivée sans redéploiement avec `configure_concept_alias`.

La résolution produit l’un des états suivants :

- `resolved` : aspect et valeur eBay transmis;
- `aspect_absent` : aucun libellé configuré ne correspond aux aspects de la catégorie;
- `value_mismatch` : aspect facultatif trouvé, mais aucune valeur fermée compatible;
- `required_missing` : aspect eBay obligatoire sans valeur compatible.

Les trois premiers états n’interrompent pas la synchronisation du prix et du stock. `required_missing` bloque seulement l’opération de contenu concernée. Les pannes Taxonomy ou compliance sont isolées du flux commercial et enregistrées comme compliance différée.

## Audit

`ebayAspectResolutionEvents` conserve les résolutions pendant un an. Le Journal d’audit affiche, sur 30 jours, le taux d’aspects transmis par marketplace, catégorie et concept. Les libellés Taxonomy non reconnus figurent dans le détail des événements `aspect_absent` pour permettre d’enrichir la table d’alias.
