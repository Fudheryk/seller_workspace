# Tests actuels

- Date du relevé : 2026-10-21
- Commit de code initialement analysé : `295dfdbfcc37f4776e0b25a12d48316abb5e87a9`
- Instantané testé : `574b44a`

## Fichiers consultés

`pytest.ini`, `README.md`, `tests/`, `projects/infra/dev/.coveragerc` et les
manifests/scripts sous `browser_extensions/`.

## Organisation

Le produit contient 206 fichiers `tests/test_*.py`. Les tests couvrent les
modules Python, les routes Flask, SQLite, les contrats eBay et 14 fichiers
portant explicitement sur les extensions. Plusieurs tests d'extension lancent
Node depuis pytest pour exercer le JavaScript
(`tests/test_*extension*.py`, `tests/test_supplier_monitor_extension.py`).

`pytest.ini` ajoute le marqueur `not integration`, exclut deux tests bruts
AliExpress et active normalement la couverture avec un seuil de 90 %. Le
marqueur `gsheet` désigne les E2E Google Sheets ; l'exclusion par défaut porte
sur `integration`, pas sur tous les tests marqués `gsheet` (`pytest.ini`).

## Commandes

Depuis `/home/frederic/project`, exécution fonctionnelle sans contrôle de
couverture :

```bash
projects/infra/.venv/bin/pytest \
  -c projects/seller_workspace/pytest.ini --no-cov -q
```

Pour appliquer aussi la couverture configurée :

```bash
projects/infra/.venv/bin/pytest -c projects/seller_workspace/pytest.ini -q
```

La commande courte affichée dans `projects/seller_workspace/README.md` suppose
elle aussi un lancement depuis la racine du monorepo. Lancée depuis le dossier
`projects/seller_workspace`, la configuration cherche à tort
`projects/seller_workspace/tests` sous ce même dossier et ne collecte rien
(`README.md`, `pytest.ini`, essai du 21 octobre 2026).

## Résultat mesuré

La commande sans couverture a produit : **1 460 tests passés, 45 désélectionnés,
0 échec**, en **95,92 s pytest** et **98,258 s murales**. Aucun appel externe
eBay n'a été demandé par cette suite (`pytest.ini`, sortie pytest du 21 octobre
2026).

Il n'existe donc aucun échec préexistant reproductible sur l'instantané
`574b44a` avec cette commande. Les deux échecs évoqués antérieurement
(fixture shop/listing et inventaire documentaire des CLI) ne se reproduisent
pas dans ce relevé ; les qualifier encore de « préexistants » serait inexact
sans une sortie provenant d'un autre commit.

Le contrôle `--cov-fail-under=90` n'a pas été exécuté dans ce relevé : la
mission demandait de distinguer les échecs fonctionnels du seuil de couverture
et la commande mesurée utilise `--no-cov` (`pytest.ini`).
