# Endpoint eBay Marketplace Account Deletion

## Parametres a saisir dans le portail eBay

```text
Notification endpoint: https://w3line.pro/eb/adne
Verification token: valeur de EBAY_MARKETPLACE_DELETION_VERIFICATION_TOKEN dans .env
```

Le token doit contenir entre 32 et 80 caracteres parmi les lettres, chiffres,
le tiret et l'underscore. L'URL saisie dans le portail doit etre strictement
identique a `EBAY_MARKETPLACE_DELETION_ENDPOINT`, y compris le protocole, le
port eventuel, le chemin et l'absence de slash final.

## Fonctionnement

- `GET /eb/adne?challenge_code=...` renvoie un objet JSON `challengeResponse`.
- La valeur est le SHA-256 hexadecimal de
  `challenge_code + verification_token + endpoint`.
- `POST /eb/adne` valide le topic `MARKETPLACE_ACCOUNT_DELETION`, enregistre la
  notification de maniere idempotente et repond immediatement `204 No Content`.
- Les identifiants eBay (`userId`, `username`, `eiasToken`) sont uniquement
  conserves sous forme de condensats SHA-256, jamais en clair.

La table `ebayAccountDeletionNotifications` est creee automatiquement lors de
la premiere notification.

## Retention

Les notifications sont conservees pendant 30 jours a compter de leur date de
reception locale (`received`). Une maintenance opportuniste, limitee a 5 000
lignes et au maximum une fois par heure et par processus, supprime uniquement
les lignes strictement plus anciennes que 30 jours. La ligne situee exactement
a la limite est conservee.

Cette maintenance est best-effort : un echec SQLite ne modifie jamais la
reponse `204` ni l'appel a la suppression du compte. Les doublons recents
restent dedupliques dans la table, mais le traitement de suppression est
toujours execute afin de permettre la reprise d'une tentative precedente.

## Activation

Apres une modification de `.env`, redemarrer Flask:

```bash
sudo systemctl restart project-flask.service
```

Puis verifier le challenge localement:

```bash
curl -sS "http://127.0.0.1:5000/eb/adne?challenge_code=test"
```

L'endpoint public eBay est servi sur le port HTTPS standard 443 par Traefik.
Traefik relaie uniquement le chemin exact `/eb/adne` vers l'endpoint Nginx
existant sur le port 2590. La configuration et le certificat manuel de 2590
restent independants et ne doivent pas etre retires tant que ce relais est
utilise.
