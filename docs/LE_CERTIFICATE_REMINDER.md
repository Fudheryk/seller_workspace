# Rappel de renouvellement Let's Encrypt

Le script `projects/seller_workspace/scripts/maintenance/certificate_renewal_reminder.py` controle chaque
jour le certificat HTTPS reellement presente par `w3line.pro:2590`.

Il envoie un email a 30, 14, 7, 3 et 1 jour de l'expiration. Chaque palier n'est
envoye qu'une fois pour un certificat donne. Si le certificat est expire, un
rappel est envoye chaque jour. Les marqueurs anti-doublon sont conserves sous
`cache/certificate-reminders/`.

L'email contient le domaine, l'IP attendue, l'IP resolue, le port, la date
d'expiration et la commande:

```bash
sudo certbot certonly --manual --preferred-challenges dns \
  --cert-name w3line.pro -d w3line.pro \
  --key-type rsa --rsa-key-size 2048 \
  --preferred-chain "ISRG Root X1" --force-renewal
```

Configuration `.env`:

```dotenv
LE_CERT_DOMAIN=w3line.pro
LE_CERT_EXPECTED_IP=193.181.212.109
LE_CERT_PORT=2590
LE_RENEWAL_REMINDER_DAYS=30
LE_RENEWAL_REMINDER_EMAIL=frederic.gilgarcia@gmail.com
```

Execution manuelle sans email:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/certificate_renewal_reminder.py --dry-run
```

Envoi force pour tester l'email:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/certificate_renewal_reminder.py --force
```

La tache cron est executee tous les jours a 09:30 et ecrit dans
`logs/certificate-renewal.log`.
