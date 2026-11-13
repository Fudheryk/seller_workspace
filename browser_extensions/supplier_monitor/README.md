# W3Line Supplier Monitor

Les erreurs de page, de transmission, de heartbeat et les fermetures d'onglet
sont conservées localement puis auditées côté serveur. Si l'opérateur ferme
l'onglet fournisseur, l'extension le rouvre après 5 secondes. Après trois
réouvertures infructueuses, le produit est reporté de 30 minutes et la queue
passe au suivant. Un seul onglet fournisseur est traité à la fois et il est
fermé automatiquement après transmission acceptée.

Un onglet qui ne signale jamais son chargement est repris après 60 secondes ;
une extraction qui ne répond plus est reprise après 120 secondes. Ces deux cas
utilisent les mêmes trois réouvertures bornées et ne peuvent donc plus immobiliser
la queue jusqu'à l'expiration du lease.

Extension Chrome dédiée au monitoring des produits `amazon.co.uk`, `vevor.de`,
`vevor.fr`, `vevor.com`, `vevor.co.uk`, `aosom.co.uk` et `tbtrade.co.uk`. Elle ne
contient aucun identifiant utilisateur et consomme exclusivement la queue
serveur décrite dans `projects/seller_workspace/docs/SUPPLIER_MONITOR_API.md`.

## Installation locale

1. Ouvrir `chrome://extensions`.
2. Activer le mode développeur.
3. Cliquer sur **Charger l'extension non empaquetée**.
4. Sélectionner `projects/seller_workspace/browser_extensions/supplier_monitor`.
5. Dans **Configuration**, vérifier **Pays Amazon de cette extension**. Cette
   version accepte uniquement `Royaume-Uni — amazon.co.uk`; une future
   installation Amazon DE utilisera sa propre configuration.

L'extension démarre automatiquement. Elle réclame jusqu'à cinq travaux, ouvre
un seul onglet fournisseur à la fois, avec au moins 5 secondes entre deux
produits. Le popup distingue la queue locale de la queue encore en attente sur
le serveur. La synthèse serveur est conservée 60 secondes dans le service worker
afin que les mises à jour locales du popup ne la remplacent pas par zéro. Pour
Amazon, le profil Chrome doit déjà être configuré avec une
destination britannique. L'extension ne modifie jamais les cookies, le pays ou
le code postal Amazon; elle refuse la mesure si le contexte visible n'est pas UK.

Amazon est strictement collecté dans Chrome : le dispatcher et les actions de
scraping du serveur excluent toutes les vitrines `amazon.*`. Le pays configuré
est transmis lors de la réservation afin qu'une installation UK ne puisse pas
prendre en lease un futur travail Amazon DE.

En cas de CAPTCHA, une seule recharge confirme le challenge par une seconde
lecture DOM. Le badge devient alors `!` et l'onglet est détaché comme challenge
opérateur. Le job et les autres leases déjà réservés pour ce même domaine sont
libérés ; la queue continue sur les autres domaines. Le circuit est isolé par
worker et domaine, avec un probe unique après 15, 30 puis 60 minutes. Au
quatrième échec, le popup exige « Reprendre ce domaine ». Résoudre, reprendre ou
fermer le challenge depuis le popup ; il ne participe plus aux heartbeats ni
aux cinq places de la queue locale. Les résultats
sans coût total confirmé ou réservés aux membres Prime ne modifient jamais le
produit. Pour VEVOR, un prix ou un état de stock ambigu est également remonté
comme `UNCONFIRMED` et n'est jamais appliqué. Une alerte de destination
envoie un payload `vevor-ship-to` : l'extension applique le pays de destination
après le chargement du DOM, puis relit le prix et la
disponibilité. Cette lecture ne modifie pas le stock du catalogue.

AOSOM et TBTrade sont lus depuis leurs flux fournisseur officiels. Chaque
traitement tente le flux HTTP courant ; le dernier flux valide en mémoire n'est
utilisé qu'en cas d'indisponibilité HTTP. Une ligne absente ou ambiguë produit
`UNCONFIRMED` et ne modifie jamais le catalogue.

Le serveur par défaut est `https://w3line.pro:2590`. Seules cette origine et
`https://w3line.pro` sont acceptées dans la configuration.
