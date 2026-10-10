# Procedure token AliExpress

## Quand l'humain doit intervenir

Le `refresh_token` AliExpress a une date d'expiration absolue (`refresh_token_valid_time`).
Les refresh successifs renouvellent l'`access_token`, mais ne prolongent pas cette date absolue.

Quand le log affiche `IllegalRefreshToken`, le refresh automatique est impossible: il faut
reautoriser l'application avec le compte vendeur AliExpress.

## Generer un nouveau token

1. Afficher l'URL d'autorisation:

```bash
projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.aliexpress_token_cli --auth-url
```

2. Ouvrir l'URL dans un navigateur.

3. Se connecter au compte vendeur AliExpress et autoriser l'application.

4. Copier l'URL finale de redirection, ou uniquement le parametre `code`.

5. Creer les nouveaux tokens:

```bash
projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.aliexpress_token_cli --code 'CODE_OU_URL_DE_REDIRECTION'
```

Le script met a jour `projects/seller_workspace/data/aliexpress_tokens.json` de facon atomique.

## Verifier le refresh automatique

```bash
projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.refresh_aliexpress_token
```

Le log doit afficher:

```text
Tokens AliExpress mis a jour
Access token expire: ...
Refresh token valide jusqu'a: ...
```

## Important

Quand `refresh_expires_in` devient bas, le refresh token affiche l'URL d'autorisation
et la commande a lancer. Il faut reautoriser avant la date `refresh_token_valid_time`,
sinon AliExpress refusera definitivement le refresh.

Le script cree aussi `logs/ae_token_action_required.txt` quand une reautorisation est
necessaire ou imminente. Ce fichier est supprime automatiquement apres un refresh reussi
si le refresh token n'est plus proche de son expiration absolue.

Une alerte email est envoyee une seule fois par incident a `ALIEXPRESS_ALERT_EMAIL`, ou a
`HEALTHCHECK_ALERT_EMAIL` si la premiere variable n'est pas definie. Les executions cron
suivantes ne renvoient pas l'alerte tant que l'incident reste ouvert. Apres creation ou
refresh reussi des tokens, un email de retablissement est envoye et l'incident est ferme.

Le service Flask n'a pas besoin d'etre redemarre: le scraper relit le token depuis le
fichier avant chaque appel AliExpress. Le prochain export ou scrape planifie reprend donc
automatiquement avec la nouvelle autorisation.

Quand le token AE est invalide, le scraper ignore les mises a jour AliExpress concernees:
il ne doit pas remplacer les prix/quantites en base par `0` a cause d'une panne technique
ou d'une autorisation expiree.

## Diagnostic incident

Pour analyser un incident depuis le `2026-07-08`:

```bash
projects/seller_workspace/scripts/diagnostics/diagnose_ae_token.sh 2026-07-08
```

Voir aussi `projects/seller_workspace/docs/ALIEXPRESS_TOKEN_DIAGNOSTIC.md` pour les points de controle et le prompt
IA dedie.
