# S0-06 — Redémarrage et validation opérationnelle

Cette checklist ne doit être exécutée que par l'opérateur sur le serveur. Elle
n'autorise aucune écriture eBay supplémentaire au titre du contrôle S0.

Le dispatcher n'est pas un service persistant : le cron d'exploitation le
lance toutes les cinq minutes sous `flock`, avec un délai maximal. Il ne faut
donc ni chercher à redémarrer un service dispatcher inexistant, ni lancer une
seconde instance manuellement.

- [ ] Noter l'heure de départ et l'état des traitements en cours.
- [ ] Attendre la fin d'une synchronisation ou d'une collecte déjà engagée.
- [ ] Redémarrer Flask avec la commande d'exploitation habituelle.
- [ ] Attendre le passage cron suivant du dispatcher et vérifier dans
      `runtime/logs/ebay-sync-dispatcher.log` qu'il a chargé le nouveau code.
- [ ] Faire un rechargement forcé du navigateur.
- [ ] Ouvrir Activité et vérifier qu'une restriction connue reste affichée.
- [ ] Vérifier qu'une annonce restreinte n'a ni score, ni goulot, ni
      `REVIEW_CANDIDATE`.
- [ ] Après le prochain passage Analytics, vérifier deux observations de quota
      distinctes : `before` et `after`.
- [ ] Vérifier que `analytics-quota.log` reçoit les deux lignes correspondantes.
- [ ] Confirmer que les contrôles de restriction S0 n'ont déclenché aucune
      écriture eBay. Les synchronisations ordinaires du dispatcher restent
      suivies séparément.

Résultat : `NON_RENSEIGNE`  
Date/heure : `NON_RENSEIGNE`  
Opérateur : `NON_RENSEIGNE`  
Événements ou captures servant de preuve : `NON_RENSEIGNE`
