# Diagnostic token AliExpress

Date pivot de reference: `2026-07-08`.

## Commande principale

```bash
projects/seller_workspace/scripts/diagnostics/diagnose_ae_token.sh 2026-07-08
```

La commande accepte aussi:

```bash
projects/seller_workspace/scripts/diagnostics/diagnose_ae_token.sh 08/07/2026
projects/seller_workspace/scripts/diagnostics/diagnose_ae_token.sh 20260708
```

Le script masque les tokens et collecte:

- metadonnees de `projects/seller_workspace/data/aliexpress_tokens.json`
- marqueur `logs/ae_token_action_required.txt`
- entrees cron utiles
- lignes utiles de `projects/seller_workspace/runtime/logs/refresh_token.log`
- lignes utiles des `projects/seller_workspace/runtime/logs/activity_*.txt`
- produits AliExpress en base mis a jour depuis la date demandee
- produits AE potentiellement mis a `price=0`, `quantity=0`, `online=0`
- derniers trackings AE depuis la date demandee

## Points de controle

1. Le `refresh_token_valid_time` doit etre dans le futur.
2. `projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.refresh_aliexpress_token` doit finir avec `EXIT_STATUS=0`.
3. `logs/ae_token_action_required.txt` ne doit pas exister si tout va bien.
4. `projects/seller_workspace/runtime/logs/refresh_token.log` ne doit pas afficher `IllegalRefreshToken` apres la regeneration.
5. `activity_*.txt` ne doit pas afficher de boucle `AE_AUTH_FAILED` ou `AE_API_FAILED`.
6. Les produits `chickenkiller.com` ne doivent pas etre massivement remis a `price=0`, `quantity=0`, `online=0`.
7. Le cron doit toujours lancer `projects.seller_workspace.scripts.maintenance.refresh_aliexpress_token` avant le scrape.

## Commandes de verification rapide

```bash
projects/seller_workspace/scripts/diagnostics/diagnose_ae_token.sh 2026-07-08
projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.refresh_aliexpress_token
tail -n 80 projects/seller_workspace/runtime/logs/refresh_token.log
test -f logs/ae_token_action_required.txt && cat logs/ae_token_action_required.txt || echo "No AE token action marker"
crontab -l | grep -E "refresh_aliexpress_token|scrap_all_products"
```

Afficher l'URL de reautorisation:

```bash
projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.aliexpress_token_cli --auth-url
```

Enregistrer un nouveau code vendeur:

```bash
projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.aliexpress_token_cli --code 'CODE_OU_URL_DE_REDIRECTION'
projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.refresh_aliexpress_token
```

## Prompt IA dedie

```text
Tu es dans /home/frederic/project.

Objectif: diagnostiquer un incident AliExpress token/scraping depuis le 2026-07-08
et determiner si le refresh token, le cron, les logs ou la base expliquent le probleme.

Contraintes:
- Ne jamais afficher access_token ou refresh_token en clair.
- Ne pas modifier la base sans accord explicite.
- Ne pas supprimer/reinitialiser de fichiers.
- Si le refresh token est expire, demander un nouveau code vendeur humain.

Actions:
1. Lire projects/seller_workspace/docs/ALIEXPRESS_TOKEN_PROCEDURE.md et projects/seller_workspace/docs/ALIEXPRESS_TOKEN_DIAGNOSTIC.md.
2. Lancer `projects/seller_workspace/scripts/diagnostics/diagnose_ae_token.sh 2026-07-08`.
3. Identifier la derniere creation/refresh token reussie et le premier echec.
4. Verifier access_expire, refresh_valid_until, refresh_expires_in_seconds.
5. Verifier si logs/ae_token_action_required.txt existe.
6. Verifier les entrees cron `refresh_aliexpress_token` et `scrap_all_products`.
7. Inspecter les lignes AE dans projects/seller_workspace/runtime/logs/refresh_token.log et projects/seller_workspace/runtime/logs/activity_*.txt depuis le 2026-07-08.
8. Verifier dans `projects/seller_workspace/data/database.db` les produits chickenkiller.com mis a jour depuis le 2026-07-08, surtout price=0, quantity=0, online=0.
9. Dire clairement:
   - cause racine probable
   - impact donnees
   - action humaine requise ou non
   - commandes exactes a lancer ensuite
10. Si un nouveau code vendeur est fourni:
   - lancer `projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.aliexpress_token_cli --code 'CODE_OU_URL_DE_REDIRECTION'`
   - lancer `projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.refresh_aliexpress_token`
   - relancer `projects/seller_workspace/scripts/diagnostics/diagnose_ae_token.sh 2026-07-08`
   - confirmer les dates d'expiration et l'absence du marqueur d'action.
```
