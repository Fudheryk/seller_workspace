#!/bin/bash
# Installe la configuration HTTPS w3line.pro sur le port 2590 (sudo demande).
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CERT_DIR="/etc/letsencrypt/live/w3line.pro"

if ! sudo test -f "$CERT_DIR/fullchain.pem" || ! sudo test -f "$CERT_DIR/privkey.pem"; then
    echo "Erreur: certificat TLS w3line.pro introuvable dans $CERT_DIR." >&2
    echo "Terminez d'abord la validation Certbot DNS." >&2
    exit 1
fi

sudo cp "$DIR/nginx-project-http.conf" /etc/nginx/sites-available/project.conf
sudo nginx -t
sudo systemctl reload nginx
echo "OK: Nginx sert w3line.pro en HTTPS sur le port 2590, sans redirection HTTP."
