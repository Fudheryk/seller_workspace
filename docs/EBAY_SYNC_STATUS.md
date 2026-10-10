# Statut global de synchronisation eBay

La table `ebayManualListingSyncJobs` est la source de vérité des synchronisations manuelles. Les exécutions automatiques enregistrées dans `ebaySyncRuns` complètent l’historique. `GET /api/shops/{shopId}/sync/status` sélectionne l’exécution la plus récente et retourne son état, son type, sa progression, son erreur éventuelle et la date de dernière réussite.

Le script commun `web_ui.js` maintient un store indexé par `shopId`. Il recharge le statut à chaque page, interroge l’API toutes les quatre secondes pendant une exécution et toutes les trente secondes au repos. Le dernier état est conservé dans `sessionStorage` afin de détecter une fin de synchronisation après une navigation et d’afficher le toast de confirmation.

Le polling a été retenu car l’application Flask exécute actuellement les jobs dans le processus web et ne dispose pas d’un bus de messages partagé. Un flux SSE ne réduirait pas les accès SQLite sans introduire un broker ou un coordinateur supplémentaire. L’endpoint reste compatible avec une future diffusion SSE.

Le badge commun est visible sur toutes les pages d’une boutique. Il affiche la progression pendant le traitement et un état rouge distinct après un échec. Le bouton de synchronisation globale et le bouton de sélection lisent le même store.
