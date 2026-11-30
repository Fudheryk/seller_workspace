# 32 annonces eBay supprimées à tort — liste de rollback

**Date de l'incident :** 2026-11-22 vers 19:31 CET  
**Shop :** 1  
**Statut :** à restaurer  
**Périmètre :** uniquement les 32 annonces ci-dessous, terminées hors du critère demandé.

## Garde-fous

- Restaurer les **32 annonces** de ce fichier.
- Ne pas restaurer `398365017844` et `398366267288` : ce sont les deux suppressions voulues, documentées dans `EBAY_UNAVAILABLE_59_60_DAYS_2026-11-22.md`.
- Ne pas supprimer ni inclure dans le rollback `396924858985` / offre `290409032011` : la requête DELETE a échoué et ne doit pas être relancée.
- Les anciens Item IDs ci-dessous servent d'identifiants historiques. Une republication eBay créera normalement de nouveaux Item IDs.
- Au dernier contrôle, **31 produits étaient disponibles** chez le fournisseur. Le dernier était indisponible depuis seulement **4 jours**, donc très loin du seuil de 59–60 jours.

## Annonces à restaurer

| # | Ancien Item ID | Marché | Produit | SKU | État fournisseur au contrôle | Titre et source |
| ---: | --- | --- | ---: | --- | --- | --- |
| 1 | `398362501702` | `EBAY_DE` | `54702` | `w3-1-ebay-de-010654961486-697f93afd24f` | Disponible | [VEVOR Kompressor Kühlbox 22 L 12/24V mit App-Steuerung](https://www.vevor.de/kuehlbox-auto-c_10723/vevor-kompressor-kuehlbox-22-l-12-24v-dc-elektrische-gefrierbox-mit-app-steuerung-100-240-v-ac-autokuehlschrank-fuer-camping-reisen-lastkraftwagen-angeln-45-w-thermoelektrische-kuehlbox-tragbar-p_010654961486) |
| 2 | `398364144737` | `EBAY_DE` | `29899` | `w3-1-ebay-de-010848966301-c15d80b73961` | Disponible | [VEVOR Fahrradanhänger 125 kg faltbar mit 50,8 cm Rädern](https://www.vevor.de/fracht-anhaenger-c_12631/vevor-fahrradanhaenger-125-kg-tragkraft-transportanhaenger-faltbar-und-verstaubar-schnellverschluss-mit-universalkupplung-50-8-cm-raeder-passend-fuer-die-meisten-fahrradraeder-rahmen-aus-karbonstahl-p_010848966301) |
| 3 | `398364235663` | `EBAY_DE` | `26815` | `w3-1-ebay-de-010527284750-53a982f9e125` | Disponible | [VEVOR Abbruchhammer 3500 W 60 J Elektro Meißelhammer](https://www.vevor.de/abbruchhammer-c_11014/vevor-hochleistung-betonbrecher-elektro-abbruchhammer-3500w-60j-2-meissel-set-p_010527284750) |
| 4 | `398364765429` | `EBAY_DE` | `54737` | `w3-1-ebay-de-010167585291-9ea4df2bef99` | Disponible | [VEVOR Schiebetürrahmen-Set 610–813 mm Soft-Close verzinkter Stahl](https://www.vevor.de/taschentuer-beschlaege-c_13763/vevor-schiebetuerrahmen-schiebetuer-set-fuer-610-813mm-b-2032mm-h-stahl-p_010167585291) |
| 5 | `398365614492` | `EBAY_DE` | `26136` | `w3-1-ebay-de-010920164485-493a55027578` | Disponible | [VEVOR Gas schmiedeofen 1350 °C Brenner Schmiede 15 L](https://www.vevor.de/propangasschmiede-c_11133/vevor-schmiedeofen-1350-c-schmelzofen-gasschmiede-15-l-drei-brenner-zweituerig-p_010920164485) |
| 6 | `398366218051` | `EBAY_DE` | `49777` | `w3-1-ebay-de-010755238411-b073abf44772` | Disponible | [VEVOR Safe Tresor 113 L mit Fingerabdruck und Schlüssel](https://www.vevor.de/elektronische-tresore-c_10271/vevor-einzeltuer-safe-moebeltresor-schluesselschloss-passwort-42x38x70cm-schwarz-p_010755238411) |
| 7 | `398366260051` | `EBAY_DE` | `54816` | `w3-1-ebay-de-010549513249-781ce0d2c571` | Disponible | [VEVOR wetterfester Hartschalenkoffer wasserdichte Schutzhülle](https://www.vevor.de/gewehrkoffer-c_13335/vevor-5-5-cu-ft-wetterfester-hartschalenkoffer-mit-3-griffen-grossraumkoffer-schwarz-p_010549513249) |
| 8 | `398366262638` | `EBAY_DE` | `33827` | `w3-1-ebay-de-010741763434-9ad37ffdbca5` | Disponible | [VEVOR 305mm Betonsäge Trennschneider Pflasterschneider](https://www.vevor.de/mauerwerkssaege-c_11179/vevor-305mm-betonsaege-trennschneider-pflasterschneider-betonschneider-2800w-p_010741763434) |
| 9 | `398367619282` | `EBAY_DE` | `28621` | `w3-1-ebay-de-010464814576-d17f1121f5bc` | Disponible | [VEVOR Rohrzange Crimpzange Presszange 110 cm](https://www.vevor.de/rohrzange-c_10818/60-zoll-rohrzange-mit-geradem-gusseisengriff-und-robuster-hakenbacke-p_010464814576) |
| 10 | `398369600252` | `EBAY_DE` | `33574` | `w3-1-ebay-de-010832863604-f7e20a945e32` | Disponible | [VEVOR Seitenmarkise 200 x 300 cm Grau](https://www.vevor.de/einziehbare-seitenmarkise-c_10188/vevor-seitenmarkise-200-x-300-cm-seitenwandmarkise-aus-180-g-m2-polyestergewebe-mit-pu-beschichtung-markise-einziehbarer-griff-mit-federmechanismus-sichtschutz-blickschutz-fuer-balkone-innenhoefe-grau-p_010832863604) |
| 11 | `398371423024` | `EBAY_DE` | `54849` | `w3-1-ebay-de-010918615492-981baef20858` | Disponible | [VEVOR 47,32 L Passive Kühlbox für Camping Outdoor, auslaufsicher](https://www.vevor.de/tragbare-rollbare-kuehlbox-c_45114/vevor-47-32-l-passive-kuehlbox-tragbare-isolierbox-fuer-camping-outdoor-sport-auslaufsicher-haelt-48-stunden-kuehl-isolierte-kuehlbox-mit-eisbereich-stabilem-griff-und-getrennten-trocken-und-nasszonen-p_010918615492) |
| 12 | `920003822031` | `EBAY_DE` | `29200` | `W3I-DCWJSCPNFWNXTWXY` | Disponible | [VEVOR Tiefbrunnenpumpe 1100 W 190 L/min 57 m 230 V IP68 Edelstahl](https://www.vevor.de/tiefbrunnenpumpe-c_11104/vevor-4-tiefbrunnenpumpe-rohrpumpe-brunnenpumpe-tauchpumpe-pumpe-1100w-190l-min-p_010699763359) |
| 13 | `920003834700` | `EBAY_DE` | `29153` | `W3I-EBRELYS4BUZLQO7S` | Disponible | [VEVOR 88 mm Tiefbrunnenpumpe 750 W 105 L/min 62 m 230 V IP68](https://www.vevor.de/tiefbrunnenpumpe-c_11104/vevor-750w-tiefbrunnenpumpe-rohrpumpe-brunnenpumpe-sandpumpe-pumpe-105l-min-62m-p_010779379399) |
| 14 | `920003894097` | `EBAY_DE` | `42388` | `W3I-7B26BDKI5ZRCI7DB` | Disponible | [VEVOR Tiefbrunnen-Tauchpumpe 1100 W 230 V 7,1 m³/h 105 m IP68](https://www.vevor.de/tiefbrunnenpumpe-c_11104/vevor-tiefbrunnenpumpe-brunnenpumpe-edelstahl-wasserpumpe-1100w-7-1m3-h-105m-p_010460444764) |
| 15 | `920003988028` | `EBAY_DE` | `29223` | `W3I-SZQ6LEIJL4SMSHMJ` | Disponible | [VEVOR Universal Gabelstaplersitz mit Sicherheitsgurt und Mikroschalter](https://www.vevor.de/traktorsitz-c_11732/vevor-universal-traktorsitz-aus-pvc-kunstleder-und-polyurethanschaum-traktor-schleppersitz-mit-sicherheitsgurt-und-mikro-sicherheitsschalter-fahrersitz-einzelsitz-160-340mm-schlitz-p_010692267483) |
| 16 | `920004167705` | `EBAY_DE` | `55155` | `W3I-HE7PE7L2TFAS4ETQ` | Disponible | [VEVOR 1500W Tauchpumpe 22800l/h Schmutzwasserpumpe](https://www.vevor.de/unterwassermotorpumpen-c_12564/vevor-1500w-tauchpumpe-22800l-h-gusseisen-schwutzwasserpumpe-mit-automatischem-schwimmerschalter-18m-foerderhoehe-zum-abpumpen-von-schmutzwasser-fuer-pools-teiche-ueberflutete-bereiche-p_010276302926) |
| 17 | `920004180714` | `EBAY_DE` | `55157` | `W3I-VSTE4ETNDZDKZRMI` | Disponible | [VEVOR 1500 W Tauchpumpe 21000 l/h Schmutzwasserpumpe](https://www.vevor.de/unterwassermotorpumpen-c_12564/vevor-1500-w-tauchpumpe-21000-l-h-gusseisen-schmutzwasserpumpe-mit-automatischem-schwimmerschalter-18m-foerderhoehe-zum-abpumpen-von-schmutzwasser-fuer-pools-teiche-ueberflutete-bereiche-p_010869986713) |
| 18 | `920004227111` | `EBAY_DE` | `28374` | `W3I-CE3JDCGNZLFNBZA3` | Disponible | [VEVOR Manueller Fliesenschneider 1200 mm für Keramik- & Porzellanfliesen](https://www.vevor.de/manueller-fliesenschneider-c_11186/praezisions-fliesenschneidmaschine-fliesenschneider-1200-mm-mit-extra-schneidrad-p_010972058110) |
| 19 | `920004488455` | `EBAY_DE` | `55175` | `W3I-FVGH5PGVBPQQW7IA` | **Indisponible depuis 4 jours** | [VEVOR manueller Fleischmischer 30 L mit Kippbehälter und Getriebe](https://www.vevor.de/fleischhacker-fleischwoelfe-c_10680/vevor-fleischmischer-60l-kippbehaelter-fleischverarbeitungsgeraet-hackfleisch-p_010547374171) |
| 20 | `920004769498` | `EBAY_DE` | `42377` | `W3I-2MZDGZJAEXHOOVYS` | Disponible | [VEVOR Vakuumpumpe Vakuumkammer-Kit 5 CFM 1/3 PS](https://www.vevor.de/vakuumpumpe-c_11109/vevor-vakuumpumpe-unterdruckpumpe-vakuumkammer-kit-5-gal-5cfm-1-3hp-1-stufig-p_010262724958) |
| 21 | `920005758420` | `EBAY_DE` | `55236` | `W3I-VB3OC6JN42EEVCPN` | Disponible | [VEVOR Töpferscheibe 450 W 35 cm Drehteller](https://www.vevor.de/bandtoepferscheibe-c_44369/vevor-toepferscheibe-450-w-35-cm-drehteller-tonmaschine-drehzahlregelung-60-300-u-min-per-fusspedal-abnehmbares-becken-verstellbarer-hubfuss-keramik-clay-maschine-fuer-diy-projekte-weiss-p_010446589412) |
| 22 | `920006071713` | `EBAY_DE` | `55249` | `W3I-YMMZWIAP7DMBGHVT` | Disponible | [VEVOR 6-in-1 Heckentrimmer Benzin-Heckenschere 33CC](https://www.vevor.de/heckenscheren-c_12670/vevor-6-in-1-heckentrimmer-benzin-heckenschere-33cc-langstielheckenschere-0-8l-p_010445853678) |
| 23 | `920093169139` | `EBAY_DE` | `55381` | `W3I-ZNHNIGDAN5QIYAZW` | Disponible | [VEVOR Saunaofen 9 kW Edelstahl 380-415 V mit externer Steuerung](https://www.vevor.de/sauna-heater-stove-c_10155/vevor-saunaofen-sauna-ofen-elektrisch-saunaheizung-saunaheizgeraet-9kw-380-415v-p_010557028817) |
| 24 | `920093172505` | `EBAY_DE` | `55383` | `W3I-LLGUTZ57BNYLUSD7` | Disponible | [VEVOR Dieselheizung 8 kW 12 V mit Bluetooth und Fernbedienung](https://www.vevor.de/diesel-heater-c_10321/vevor-dieselheizung-8-kw-dc-12-v-tragbarer-all-in-one-diesel-lufterhitzer-mit-bluetooth-app-steuerung-fernbedienung-lcd-bildschirm-4-5-l-kraftstofftank-fuer-fahrzeuge-transporter-wohnmobile-p_010117708967) |
| 25 | `920093542369` | `EBAY_DE` | `55392` | `W3I-62DGN5SYPUU34NAA` | Disponible | [VEVOR Induktionsheizgerät 1100 W 230 V mit 3 Spulen](https://www.vevor.de/magnetic-induction-heater-kit-c_42106/vevor-induktionsheizgeraet-zum-entfernen-von-schrauben-1100-w-magnetisches-induktionsheizgeraet-set-heizgeraet-zum-entfernen-von-rostigen-schrauben-autowerkstatt-reparaturwerkzeuge-mit-3-spulen-p_010646312936) |
| 26 | `920172213152` | `EBAY_DE` | `55638` | `W3I-P53JL2VOYKJMU7TB` | Disponible | [VEVOR Glasfaser-Einziehband Fischband 200 m 7,94 mm Kabelzieher](https://www.vevor.de/fiberglas-kabel-rad-c_10773/vevor-fischband-fiberglas-einziehhilfe-einziehband-einziehspirale-200mx7-9mm-p_010585966088) |
| 27 | `920172318580` | `EBAY_DE` | `55648` | `W3I-FSWP6M3OV3JQCGMR` | Disponible | [VEVOR Wärmebildkamera Smartphone Android 256x192 IR 25 Hz](https://www.vevor.de/taschen-waermebildkamera-c_44553/vevor-waermebildkamera-fuer-android-512x384-super-ir-256x192-ir-aufloesung-thermobildkamera-fuer-smartphone-tablet-mit-usb-c-anschluss-25hz-infrarotkamera-mit-15-farbpaletten-fuer-20-c-550-c-inspektion-p_010861336023) |
| 28 | `920006665191` | `EBAY_FR` | `55268` | `W3I-6JXW5I74RMLLV2FL` | Disponible | [VEVOR Range-bûches Extérieur Toit PVC Housse 185,5 cm](https://www.vevor.fr/porte-buches-c_41330/vevor-range-buches-exterieur-toit-pvc-housse-185-5-cm-porte-buches-noir-pour-cheminee-terrasse-cour-charge-730-kg-structure-acier-carbone-support-a-bois-de-chauffage-metal-avec-accessoires-p_010605331541) |
| 29 | `920006689526` | `EBAY_FR` | `55269` | `W3I-LGSXBLL4MWEXWL3H` | Disponible | [VEVOR Tente Yourte 3 m Tente Cloche Oxford 4 Saisons](https://www.vevor.fr/yourte-c_45129/vevor-tente-yourte-3-m-jusqu-a-3-personnes-tente-cloche-en-tissu-oxford-pour-4-saisons-camping-familial-glamping-chasse-evenements-plein-air-avec-passage-pour-conduit-de-poele-tapis-amovible-p_010422782136) |
| 30 | `920008422494` | `EBAY_FR` | `48789` | `W3I-OZWQK6Z2GTLH5QGG` | Disponible | [VEVOR Compresseur d'air portable 12 V 180 L/min réservoir 6 L](https://www.vevor.fr/compresseurs-d-air-c_11298/vevor-compresseur-d-air-robuste-reservoir-6-l-gonfleur-pneu-180-l-min-10-3-bar-p_010560309644) |
| 31 | `920023891405` | `EBAY_FR` | `15320` | `W3I-3QTYZUHNK47Y3WLM` | Disponible | [VEVOR Marteau-Piqueur Démolition 3500 W 60 J avec 2 Burins](https://www.vevor.fr/marteau-piqueur-electrique-c_11014/vevor-marteau-piqueur-perforateur-burineur-demolition-3500-w-2-burins-1900-bpm-p_010527284750) |
| 32 | `920023975582` | `EBAY_FR` | `13974` | `W3I-MPK5KPRPLPNXHKHW` | Disponible | [VEVOR Friteuse Électrique Commerciale Double Cuve 2 x 11 L 6000 W](https://www.vevor.fr/friteuses-commerciales-c_12012/friteuse-electrique-commerciale-vevor-friteuse-profonde-de-comptoir-avec-deux-reservoirs-3000w-p_010321273510) |

## Liste compacte des anciens Item IDs

Cette liste sert au contrôle du périmètre et non à relancer une suppression :

```text
398362501702
398364144737
398364235663
398364765429
398365614492
398366218051
398366260051
398366262638
398367619282
398369600252
398371423024
920003822031
920003834700
920003894097
920003988028
920004167705
920004180714
920004227111
920004488455
920004769498
920005758420
920006071713
920093169139
920093172505
920093542369
920172213152
920172318580
920006665191
920006689526
920008422494
920023891405
920023975582
```

## Consigne de rollback

Pour chaque ligne, repartir du dernier snapshot complet conservé localement, republier l'annonce, puis enregistrer la correspondance entre l'ancien et le nouvel Item ID. Le rollback doit être exécuté séparément de toute action de suppression et commencer par une prévisualisation sans écriture.
