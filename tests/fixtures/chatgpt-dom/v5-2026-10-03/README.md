# Capture ChatGPT DOM v5 — 2026-10-03

Cette fixture conserve le diagnostic réel fourni après la modification du DOM
de ChatGPT. Elle sert à empêcher une régression de la lecture automatique des
réponses de création et de régénération eBay.

Constats vérifiés dans la capture :

- les trois générations se terminent par un objet JSON RFC 8259 valide ;
- le texte final autoritatif se trouve dans
  `[data-markdown-text-style="assistant-message"]` ;
- pendant le streaming, ce nœud peut porter `data-markdown-animated` ;
- le HTML complet n'est ni une source produit ni une réponse à parser.

`analyse-chatgpt-dom-v5-2026-10-03.js` est l'outil ponctuel ayant produit la
capture. Il reste une pièce de diagnostic et n'est pas chargé par l'extension.
Le code de production ne lit que le texte visible du dernier message assistant.
