# S0-06 — Redémarrage et validation opérationnelle

Cette checklist ne doit être exécutée que par l'opérateur sur le serveur. Elle
n'autorise aucune écriture eBay.

- [ ] Noter l'heure de départ et l'état des traitements en cours.
- [ ] Attendre la fin d'une synchronisation ou d'une collecte déjà engagée.
- [ ] Redémarrer Flask avec la commande d'exploitation habituelle.
- [ ] Redémarrer le dispatcher avec la commande d'exploitation habituelle.
- [ ] Faire un rechargement forcé du navigateur.
- [ ] Ouvrir Activité et vérifier qu'une restriction connue reste affichée.
- [ ] Vérifier qu'une annonce restreinte n'a ni score, ni goulot, ni
      `REVIEW_CANDIDATE`.
- [ ] Après le prochain passage Analytics, vérifier deux observations de quota
      distinctes : `before` et `after`.
- [ ] Vérifier que `analytics-quota.log` reçoit les deux lignes correspondantes.
- [ ] Confirmer qu'aucune écriture eBay n'a été déclenchée.

Résultat : `NON_RENSEIGNE`  
Date/heure : `NON_RENSEIGNE`  
Opérateur : `NON_RENSEIGNE`  
Événements ou captures servant de preuve : `NON_RENSEIGNE`

