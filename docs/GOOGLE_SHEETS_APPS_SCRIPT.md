# Appels du Google Sheet vers le serveur

Les boutons du modele Google Sheet appellent les routes Flask par Apps Script.
Le serveur public utilise exclusivement cette base pour ces actions:

```text
https://w3line.pro:2590
```

Le token propre au shop reste dans le named range `TOKEN`. Il ne doit pas etre
recopie dans le code Apps Script.

## Correctif a installer

Dans **Extensions > Apps Script**, remplacer les fonctions `fetchUrl` et
`callApi` par celles-ci. Les fonctions de bouton, dont
`callGenerateExportShop`, restent inchangees.

```javascript
var API_BASE_URL = 'https://w3line.pro:2590';

function fetchUrl(url) {
  var response = UrlFetchApp.fetch(url, {
    method: 'get',
    followRedirects: true,
    muteHttpExceptions: true,
    validateHttpsCertificates: true
  });

  var status = response.getResponseCode();
  var body = response.getContentText().replace(/(\r\n|\n|\r)/gm, '');
  if (status < 200 || status >= 300) {
    throw new Error('Serveur HTTP ' + status + ': ' + body.substring(0, 300));
  }
  return body;
}

function callApi(endpoint) {
  var spreadsheet = SpreadsheetApp.getActiveSpreadsheet();
  try {
    var token = String(getToken() || '').trim();
    if (!token) {
      throw new Error('Le named range TOKEN est vide.');
    }

    var url = API_BASE_URL + '/' + endpoint + '?token=' + encodeURIComponent(token);
    var message = fetchUrl(url);
    removeApostropheRowQ();
    spreadsheet.toast(message || 'Action terminee.', 'Serveur', 8);
    return message;
  } catch (error) {
    console.error('Erreur pendant l\'appel ' + endpoint + ': ' + error.message);
    spreadsheet.toast(error.message, 'Echec de l\'appel serveur', 12);
    throw error;
  }
}
```

Les fonctions assignees aux boutons restent:

```javascript
function callRefreshProductsSheet() {
  callApi('refreshProductsSheet');
}

function callRefreshCatalogsSheet() {
  callApi('refreshCatalogsSheet');
}

function callGenerateExportShop() {
  callApi('generateExportShop');
}

function callGenerateLinksSheet() {
  callApi('generateLinksSheet');
}
```

## Bouton Listing et marge

Ajouter dans l'onglet `Listing` un bouton nomme **Enregistrer Listing / marge**
et lui attribuer le script existant suivant, sans parentheses:

```text
callRefreshProductsSheet
```

Ce bouton relit le Listing et les parametres, enregistre les ajouts et les
marges en base, puis rafraichit l'onglet Produits. Si la mise a jour automatique
eBay du shop est active, il avance le prochain controle du dispatcher. Le
dispatcher ne contacte eBay que si le prix ou le stock calcule differe du
dernier succes connu. Un nouveau produit dont le scraping a plus de douze heures
est pris en charge par le controle suivant, sous cinq minutes.

Un refresh automatique identique est lance toutes les trois heures pour chaque
shop actif. Les shops sont traites sequentiellement et un verrou `flock` empeche
deux campagnes automatiques de se chevaucher.

## Comportement de l'export

`callGenerateExportShop` attend la reponse HTTP. Le serveur relit la
configuration du shop, genere le CSV depuis les donnees deja presentes dans
SQLite et envoie le fichier par email. Cette route ne declenche ni scraping ni
publication eBay API.

Si le serveur renvoie une erreur, le GSheet affiche maintenant le code HTTP et
le debut du message dans un toast. L'execution Apps Script est egalement marquee
en erreur au lieu de terminer silencieusement.
