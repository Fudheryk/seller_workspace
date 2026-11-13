# Roadmap — Résilience CAPTCHA fournisseurs

**Date :** 2026-11-07

**Statut :** terminé — détection, confirmation bornée, circuit durable, reprise ciblée et tests livrés

**Périmètre :** Supplier Monitor Chrome, capture d’annonce Chrome et scraper fournisseur serveur

## Suivi d’avancement

**Lots terminés : 13/13** — C0 : 4/4, C1 : 6/6, C2 : 3/3.

- [x] C0-01 — Détection commune
- [x] C0-02 — Alerte contextualisée
- [x] C0-03 — Anti-spam email
- [x] C0-04 — Challenge détaché et queue débloquée
- [x] C1-01 — Confirmation CAPTCHA bornée
- [x] C1-02 — Sortir le CAPTCHA de la queue de travail
- [x] C1-03 — Circuit breaker par worker et domaine
- [x] C1-04 — Reprises sans boucle
- [x] C1-05 — Sélection de queue consciente des circuits
- [x] C1-06 — Reprise opérateur
- [x] C2-01 — Projection durable du circuit
- [x] C2-02 — Contrat API
- [x] C2-03 — Audit et métriques

## 1. Objectif

Un CAPTCHA ne doit jamais :

- écraser un prix, un stock ou une disponibilité confirmés ;
- provoquer une boucle rapide de chargements sur le même domaine ;
- immobiliser tout un worker Chrome ;
- bloquer les autres domaines d’un même fournisseur (`vevor.fr` ne doit pas bloquer
  `vevor.de`, `vevor.co.uk` ou `vevor.com`) ;
- produire une rafale d’emails.

La clé d’isolation cible est **worker Chrome + nom d’hôte fournisseur**, et non le
seul fournisseur. Un blocage observé sur `vevor.fr` ne prouve pas que les autres
vitrines VEVOR sont bloquées.

## 2. État vérifié au 7 novembre 2026

### 2.1 Supplier Monitor Chrome

- L’extension réserve jusqu’à cinq jobs, mais n’ouvre qu’un travail fournisseur à
  la fois (`MAX_QUEUE=5`, `openNext()`).
- Une fermeture ou erreur d’onglet est retentée **trois fois**, avec une réouverture
  après 5 secondes. Après épuisement, une observation `UNCONFIRMED` est transmise,
  le job suit la reprise générique de 30 minutes et la queue passe au suivant.
- Ce mécanisme de trois réouvertures concerne les erreurs d’onglet, **pas les
  CAPTCHA confirmés**.
- Un `CAPTCHA_REQUIRED` accepté par le serveur sort désormais le job de la queue
  active et conserve l’onglet dans `captchaChallenges` pour l’opérateur.
- Le challenge détaché ne participe ni à `activeJob()`, ni aux cinq places de la
  queue locale, ni aux heartbeats. Le worker passe au produit suivant.
- La pause manuelle générale reste disponible, mais un CAPTCHA ne l’active plus.
- La première détection provoque une seule recharge après 2 secondes ; seule une
  seconde lecture DOM CAPTCHA confirme le challenge.
- Le circuit serveur durable est isolé par worker et nom d’hôte. Un seul probe
  est autorisé après 15, 30 puis 60 minutes ; le quatrième échec impose une
  reprise opérateur.
- Un seul onglet challenge local est conservé par domaine.

Références :
`browser_extensions/supplier_monitor/background.js`,
`browser_extensions/supplier_monitor/README.md`,
`services/supplier_monitor/repository.py`.

### 2.2 État serveur du Supplier Monitor

- Une observation CAPTCHA est `ignored` et ne modifie aucune donnée métier.
- Le job devient `needs_action` avec le `retryAt` du circuit : 15, 30 puis 60
  minutes ; après le quatrième CAPTCHA, `retryAt` reste nul jusqu’à la reprise
  opérateur.
- Ticket, lease, worker et corrélation sont supprimés atomiquement lors de ce
  passage ; l’extension ne peut plus maintenir artificiellement le job.
- À échéance, un job `needs_action` est remis en `queued` par la maintenance de
  queue, si le worker ne l’a pas maintenu ou repris entre-temps.

Référence : `services/supplier_monitor/repository.py` (`submit_observation()`,
`enqueue_due_browser_jobs()`, `heartbeat_job()`).

### 2.3 Retry du scraper serveur

La séquence durable `5 / 10 / 15 / 30 / 60 minutes` existe dans
`product/scrape_retry.py`. Elle réalise **une tentative par palier**, soit cinq
reprises au maximum, et non dix tentatives à chaque palier. Après le dernier
échec, la reprise passe à `exhausted`.

Cette séquence est distincte de la machine d’états de l’extension Supplier
Monitor et ne protège pas aujourd’hui son worker contre la pause globale.

## 3. Livré

### [x] C0-01 — Détection commune

- VEVOR et Amazon détectés côté extension et côté serveur ;
- `CAPTCHA_REQUIRED` distinct d’une indisponibilité produit ;
- aucun prix/stock courant remplacé par une réponse CAPTCHA ;
- preuves et origine technique conservées dans l’audit.

### [x] C0-02 — Alerte contextualisée

L’email indique notamment : fournisseur, source de détection, date UTC, shop,
produit/job lorsqu’ils sont résolus, worker, IP, proxy, origine, User-Agent, URL
et message.

Référence : `services/captcha_alerts.py`.

### [x] C0-03 — Anti-spam email

- première alerte immédiate ;
- incidents suivants conservés dans l’audit ;
- récapitulatif au plus tôt 30 minutes après le précédent email ;
- aucun email lorsqu’il n’existe aucune nouvelle détection ;
- cron de vidage toutes les 5 minutes ;
- rendu borné à 50 lignes, les autres événements restant consultables dans
  l’audit.

Références : `services/captcha_alerts.py`,
`scripts/maintenance/send_captcha_recap.py`, `ops/root_crontab.txt`.

### [x] C0-04 — Challenge détaché et queue débloquée

- `CAPTCHA_REQUIRED` libère ticket, lease, worker et corrélation côté serveur ;
- le job reste `needs_action` jusqu’à sa reprise différée ;
- l’onglet CAPTCHA est déplacé hors de la queue active et hors des heartbeats ;
- le worker passe au produit suivant après le délai normal de 5 secondes ;
- le popup sépare la queue active des challenges opérateur ;
- un seul onglet challenge est conservé par domaine sur le worker ;
- fermer l’onglet ou utiliser « Fermer le challenge » nettoie la projection locale
  sans réactiver prématurément le job serveur.

Références : `browser_extensions/supplier_monitor/background.js`,
`browser_extensions/supplier_monitor/popup.js`,
`services/supplier_monitor/repository.py`.

## 4. Cible fonctionnelle validable

### [x] C1-01 — Confirmation CAPTCHA bornée

Avant de bloquer un domaine :

1. première lecture CAPTCHA : attendre brièvement puis recharger une seule fois ;
2. seconde lecture indépendante CAPTCHA : considérer le CAPTCHA comme confirmé ;
3. ne jamais lancer dix rechargements successifs sur la même page.

Les deux détections doivent provenir de deux lectures séparées du DOM. Une simple
présence de ressource JavaScript portant le mot `captcha` ne suffit pas.

### [x] C1-02 — Sortir le CAPTCHA de la queue de travail

Après la seconde confirmation :

- transmettre `CAPTCHA_REQUIRED` ;
- faire passer le job serveur en `needs_action` avec une date de reprise ;
- libérer immédiatement ticket, lease, worker et corrélation du job ;
- retirer le job de la queue de travail locale ;
- passer au prochain job éligible ;
- ne plus envoyer de heartbeat pour ce job.

L’onglet de challenge peut être conservé comme **onglet opérateur détaché**, mais
il ne doit plus être considéré par `activeJob()` et ne doit pas empêcher un nouvel
onglet de travail.

### [x] C1-03 — Circuit breaker par worker et domaine

Créer un état borné par :

`(workerId, normalizedSupplierHost)`

Exemples de circuits indépendants :

- `worker-A + vevor.fr` ;
- `worker-A + vevor.com` ;
- `worker-A + amazon.co.uk` ;
- `worker-B + vevor.fr`.

Ne jamais utiliser seulement `provider='vevor'` comme clé de blocage.

États persistés : `closed`, `open`, `half_open`.

### [x] C1-04 — Reprises sans boucle

Après un CAPTCHA confirmé, appliquer par domaine :

| Échec consécutif du probe | Attente avant un unique probe |
| --- | ---: |
| 1 | 15 min |
| 2 | 30 min |
| 3 | 60 min |
| 4 et suivants | intervention opérateur / reprise manuelle |

Chaque palier autorise **un seul probe**, jamais une série de dix tentatives. Une
observation confirmée saine ferme le circuit et remet le compteur à zéro.

Les durées sont portées par `CAPTCHA_CONFIRMATION_DELAYS_SECONDS` et testées. Elles ne remplacent pas
la séquence du scraper serveur avant décision explicite d’unification.

### [x] C1-05 — Sélection de queue consciente des circuits

- `claim` ne doit pas attribuer à un worker un job dont le domaine est encore
  ouvert pour ce worker ;
- il doit continuer à chercher des jobs d’autres domaines ;
- un lot local déjà réservé doit parquer les jobs du domaine bloqué et poursuivre
  avec les autres ;
- l’ordre des jobs ne doit pas créer de head-of-line blocking ;
- les jobs alertes et catalogue conservent leurs priorités actuelles parmi les
  domaines éligibles.

### [x] C1-06 — Reprise opérateur

Le popup doit distinguer :

- worker actif ;
- domaine temporairement bloqué avec prochaine tentative ;
- challenge conservé dans un onglet opérateur ;
- reprise manuelle du domaine ;
- libération définitive du job.

« Reprendre » doit cibler un domaine ou un challenge précis et ne plus être un
interrupteur global implicite.

## 5. Modèle et contrats à faire évoluer

### [x] C2-01 — Projection durable du circuit

La table `supplierMonitorCaptchaCircuits` fournit une projection serveur compacte,
sans utiliser l’historique d’audit comme machine d’états. Champs persistés :

- `workerId` ;
- `supplierHost` normalisé ;
- `state` ;
- `consecutiveCaptchas` ;
- `firstCaptchaAt`, `lastCaptchaAt` ;
- `retryAt` ;
- `probeJobId` ;
- `updated`.

La contrainte d’unicité doit porter sur `(workerId, supplierHost)`.

### [x] C2-02 — Contrat API

- la réponse de `claim` doit permettre d’expliquer les domaines ignorés ;
- la soumission CAPTCHA doit fermer le lease du job de façon atomique ;
- un endpoint de probe/reprise doit garantir un seul probe concurrent par circuit ;
- la reprise manuelle doit être auditée ;
- les anciens clients doivent rester compatibles pendant la transition.

### [x] C2-03 — Audit et métriques

Conserver des événements immuables pour :

- première et seconde détection ;
- ouverture du circuit ;
- job parqué et lease libéré ;
- probe planifié, réussi ou échoué ;
- fermeture manuelle ou automatique du circuit.

Mesures à exposer : domaines ouverts, âge du blocage, jobs différés, probes,
workers affectés et temps de reprise.

## 6. Tests obligatoires

### Extension

- [x] une première détection recharge une seule fois ;
- [x] deux détections confirment le CAPTCHA ;
- [x] le job CAPTCHA sort de `activeJob()` ;
- [x] aucun heartbeat n’est envoyé pour le job parqué ;
- [x] le listing suivant est traité ;
- [x] `vevor.fr` ouvert n’empêche pas `vevor.com` ou `vevor.co.uk` ;
- [x] un onglet opérateur conservé ne bloque pas l’onglet de travail ;
- [x] une réussite ferme le circuit ;
- [x] aucun palier ne lance plusieurs probes.

### Serveur/API

- [x] transition atomique `leased -> needs_action` avec lease et ticket supprimés ;
- [x] `claim` ignore uniquement le couple worker/domaine bloqué ;
- [x] un autre worker peut traiter le domaine selon sa propre projection ;
- [x] un seul probe half-open est attribué ;
- [x] les données produit restent inchangées sur CAPTCHA ;
- [x] idempotence des observations et événements ;
- [x] reprise correcte après redémarrage serveur ou extension.

### Alertes

- [x] premier email immédiat ;
- [x] plusieurs incidents regroupés ;
- [x] aucun email vide ;
- [x] pas plus d’un récapitulatif par 30 minutes ;
- [x] le récapitulatif distingue explicitement domaine, worker, IP et source de
  détection.

## 7. Ordre d’implémentation recommandé

- [x] **C1-01** : imposer deux lectures bornées avant confirmation.
- [x] **C2-01 / C1-03** : projection durable par worker + domaine.
- [x] **C1-05** : rendre `claim` et la queue locale conscients des circuits.
- [x] **C1-04** : probes uniques 15/30/60 minutes.
- [x] **C1-06** : UX opérateur ciblée.
- [x] **C2-03** : métriques et intégration Health si un circuit reste ouvert au-delà
   de la fenêtre d’intervention définie.

## 8. Critères de fin

- [x] aucun CAPTCHA ne bloque globalement un worker ;
- [x] aucune boucle non bornée ;
- [x] maximum deux lectures pour confirmer, puis un seul probe par palier ;
- [x] isolation exacte par worker et domaine ;
- [x] passage mesuré au prochain listing pendant l’attente ;
- [x] aucune régression prix/stock, lease, idempotence ou audit sur le périmètre
  livré ;
- [x] alertes email agrégées et non répétitives ;
- [x] tests extension et serveur verts avec une preuve explicite de non-blocage entre
  `vevor.fr` et `vevor.com`.

## 9. Preuves de clôture

- Projection durable : `supplierMonitorCaptchaCircuits`, créée additivement par
  `services/supplier_monitor/repository.py`, clé primaire
  `(workerId, supplierHost)`.
- Contrat : `claim` renvoie les circuits du worker ; les routes GET
  `/api/supplier-monitor/captcha-circuits` et POST
  `/api/supplier-monitor/captcha-circuits/resume` exposent l’état et la reprise
  ciblée.
- Audit : événements immuables `captcha_first_detected`, `captcha_confirmed`,
  `captcha_circuit_opened`, `captcha_job_parked`, `captcha_probe_started`,
  `captcha_probe_failed`, `captcha_circuit_closed` et
  `captcha_circuit_resumed`.
- Métriques : la synthèse de queue expose circuits ouverts, workers affectés,
  âge du plus ancien circuit, probes half-open et jobs différés. Les jobs
  `needs_action` et les CAPTCHA des dernières 24 heures restent visibles dans
  le Health global existant.
- UX : le popup affiche le domaine, le prochain probe ou l’intervention requise,
  et permet « Reprendre ce domaine » sans reprendre globalement le worker.
- Extension : version `0.4.17`; un rechargement dans `chrome://extensions` est
  requis sur chaque poste pour activer le nouveau service worker.
- Garde opérationnelle ajoutée après validation : un onglet muet en
  `opening` (60 secondes) ou `scraping` (120 secondes) emprunte la reprise
  bornée existante. Les étapes de destination restent exclusives et ne laissent
  pas un second produit s'ouvrir en parallèle.
- La synthèse de queue serveur reste mise en cache pendant sa fenêtre de
  rafraîchissement de 60 secondes : une mise à jour de la queue locale ne peut
  plus afficher artificiellement zéro.
- Validation du 7 novembre 2026 :

  ```bash
  projects/infra/.venv/bin/python -m pytest -c pytest.ini -q \
    projects/seller_workspace/tests/test_supplier_monitor_api.py \
    projects/seller_workspace/tests/test_supplier_monitor_extension.py \
    projects/seller_workspace/tests/test_supplier_monitor_retention.py \
    projects/seller_workspace/tests/test_supplier_monitor_compaction.py \
    projects/seller_workspace/tests/test_captcha_alerts.py \
    projects/seller_workspace/tests/test_python_cli_documentation.py
  ```

  Résultat ciblé : **59 passed**. Après correction de l’écart documentaire
  CAPTCHA dans `docs/PYTHON_CLI.md`, la suite complète a produit
  **1 634 passed, 5 deselected**.
