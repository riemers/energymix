# Changelog

## 0.2.85
- De Nu-kaart rekt niet meer mee met de hoge rechterkolom: hij is zo hoog als zijn inhoud en blijft in beeld
  (schuift mee) terwijl je rechts door Bijsturen en Accu gezond houden scrollt. Het diagram mag iets groter.
## 0.2.84
- Onderhoudslading (na 14 dagen een keer vol) wacht nu ook als de bekende prijzen eindigen op hun laagste
  punt en dat minstens 2 ct/kWh onder wat het volladen nu gemiddeld kost. De goedkope nacht loopt dan
  waarschijnlijk door na de bekende prijzen; om ±13:00 kijkt hij opnieuw. Op 26 dec wilde hij vanaf 04:45
  de lege accu à €0,23 vol laden, terwijl het zaterdagavond €0,16 was. Na de extra dagen
  (`maintenance_grace_days`) wacht hij niet meer.
## 0.2.83
- "Wat kon beter (achteraf)" zegt nu bovenaan wat hij doet: een terugblik per voorbije dag met de échte prijzen,
  zon en verbruik, geen planning. Onder "▸ hoe lees ik dit?" staat het verschil met de planning en hoe je de balken leest.
## 0.2.82
- Goedkoop vol laden (onder "Onder deze prijs meteen vol laden") wacht nu als er binnen de bekende prijzen
  duidelijk goedkopere stroom komt (minstens 2 ct/kWh goedkoper) en de accu daar vol kan, of als de bekende
  prijzen eindigen in zo'n goedkoop stuk (dan loopt dat waarschijnlijk door in de nacht erna). Op 26 dec
  wilde hij vannacht de lege accu à €0,23 tot 100% laden en die de hele dag vasthouden, terwijl het
  zaterdagavond €0,16 was. Nu laadt hij die nacht niet en pas in de goedkope avond; de reden staat bij de
  accu ("niet vol geladen à … : om 23:00 is het …"). Loont laden gewoon (dure uren erna), dan doet de
  gewone planning dat nog steeds.
## 0.2.81
- Auto laden op "Goedkoopst": vóór ±13:00 kent hij alleen de prijzen van vandaag. Hij koos dan het
  goedkoopste blok van de rest van de dag, ook als dat duur was. Op 25 dec laadde hij zo om 12:15 de
  iTesla à €0,31, terwijl de nacht ervoor €0,26 was. Nu wacht hij overdag en 's avonds op de prijzen
  van morgen en plant dan opnieuw. Alleen onder `car_opportunistic_price` (€0,15) laadt hij overdag
  meteen; de nacht mag altijd, en "Vannacht", "Nacht" en "Nu" werken zoals eerst. De reden bij de Zappi
  zegt dat hij wacht.
## 0.2.80
- Onderhoudslading wacht op een goede prijs. Na 14 dagen laadt hij de accu alleen vol als dat gemiddeld
  onder €0,25/kWh kan (`maintenance_max_price`). Lukt dat 7 dagen niet (`maintenance_grace_days`), dan
  alsnog in de goedkoopste bekende uren. Op 22 dec wilde hij de dag erna 53 kWh à €0,31 laden, terwijl
  er in de winter meestal binnen een week een goedkope nacht langskomt. De kaart zegt waar hij op wacht.
## 0.2.79
- De exacte berekening plant nu altijd: is zijn planning na narekenen goedkoper, dan wordt die gebruikt.
  De instelling "Planning" (stap voor stap / exact) is weg. Je eigen regels (goedkoop vol laden, bijladen,
  onderhoud) gaan nog steeds voor, en de stap-voor-stap planning blijft als basis en vangnet.
- De kaart "Exacte berekening" (de vergelijking stap voor stap tegen exact) is weg.
- "Wat bewaren oplevert" rekent nu beide kanten met de exacte berekening, zodat het bedrag klopt.
## 0.2.78
- Goedkoop vol laden (onder "Onder deze prijs meteen vol laden"): stond de accu (bijna) leeg, dan laadde
  hij niets. Hij telde alleen wat er aan het eind van de planning nog in de accu zat, en een lege accu
  gebruikt elke portie overdag weer op.
- Nu laadt hij onder de grens wel, en met "Accu bewaren" aan houdt hij die lading vast tot de stroom
  duur genoeg is om het rendementsverlies terug te verdienen (laadprijs ÷ rendement, bv. €0,245 → €0,29).
  In goedkopere uren komt het huis direct van het net. Komt zo'n duur uur niet binnen de bekende prijzen,
  dan blijft de lading gewoon in de accu voor de dagen erna.
## 0.2.77
- Bodem: stond de accu nog onder de bodem (bv. 1% bij een bodem van 10%), dan zette de add-on het
  ESS-minimum meteen op 10% en laadde de Victron direct bij, ook als de stroom duur was. Nu zet hij het
  minimum op de huidige stand en gaat het mee omhoog als de accu voller wordt (in de goedkope uren
  volgens de planning), tot de bodem. Zo ontlaadt hij niet verder, maar laadt hij ook niet duur bij.
## 0.2.76
- Nieuwe kaart "Accu gezond houden" onder Bijsturen.
- **Bijladen**: kies 1, 5 of 10 kWh of "tot 100%", en wanneer: **Nu** (meteen op vol vermogen, wat de
  stroom ook kost), vóór 07:00, binnen 12 of 24 uur. Dan laadt hij in de goedkoopste kwartieren tot dat
  moment. Eenmalig: als het niveau gehaald is (of de tijd om is) gaat hij terug naar het gewone plan.
  Annuleren kan op de kaart. Blijft bewaard over een herstart.
- **Onderhoud**: LiFePO4-cellen balanceren alleen bovenin. Was de accu 14 dagen niet vol (instelling
  `maintenance_days`, 0 = uit), dan laadt hij één keer tot 100% in de goedkoopste uren en houdt hem
  daarna een uur vol (keep charged). Vóór 13:00 wacht hij op de prijzen van morgen, tenzij hij al een
  dag te laat is. De kaart toont wanneer hij laatst vol was en wanneer het weer moet.
- **Bodem** (`battery_floor_pct`, standaard 10%): de add-on zet het ESS-minimum van de Victron hierop
  (als de ESS-stand live staat) en zet het terug als iets anders het verandert. Op 1% stonden de
  cellen dagen op 2,8 V, kwam er een low-battery alarm in VRM en was er geen noodstroom meer.
  0 = de Victron-instelling laten staan.
## 0.2.75
- Nieuwe sensor `sensor.energymix_widget` voor een widget op de iPhone. De waarde is de prijs nu; in de
  attributen staan de uurprijzen van vandaag en morgen, of vandaag en morgen duur, gemiddeld of goedkoop
  zijn (gemiddelde tegenover de mediaan van de afgelopen week, ±8%), het piekuur, de accu in %, en
  wanneer de auto en de accu het eerstvolgend laden (van/tot, tot welk %, gemiddelde prijs), plus
  bewaren, terugleveren en hoe laat de accu leeg is.
## 0.2.74
- De Nu-grafiek toont nu ook de dagtotalen. Onder elk rondje staat in zijn eigen kleur wat er vandaag
  al was: zon opgewekt, van/naar het net (↓ afgenomen, ↑ teruggeleverd), accu geladen/geleverd en wat
  de auto laadde.
- Om het huis zit een gekleurde ring: waar de stroom vandaag vandaan kwam (zon, net, accu), met de
  procenten eronder en "huis vandaag … kWh" (zonder auto). Ga met de muis over de ring voor de kWh.
## 0.2.73
- Kleine lampen kregen geen fase, ook niet met "zoek fase nu". Oorzaak: het "verbruik per fase" van de
  Victron wordt overdag met zon vaak op 0 afgekapt (L2 stond minutenlang op 0 W) en verspringt mee met
  de trage zonnepanelenmeter. Een lamp van 20 W was daarin onzichtbaar. Voor de fase van stekkers
  gebruikt hij nu net − Multi in + Multi uit per fase (per seconde, niet afgekapt).
- "Zoek fase nu" vergelijkt nu zoals de stekker meet: elke melding is ongeveer het gemiddelde van de
  laatste 10 s, dus dat legt hij naast het fasegemiddelde over dezelfde 10 s. 3 minuten meekijken, en
  pogingen tellen op: lukt het niet in één keer, druk nog een keer. Zet het apparaat steeds ±20 s aan en
  ±20 s uit.
## 0.2.72
- Fase van stekkers per minuut: elke minuut kijkt hij hoeveel een stekker veranderde en hoeveel elke
  fase. De juiste fase verandert steeds ongeveer even veel mee (≈100%), de andere niet. Grote
  veranderingen tellen zwaarder dan kleine. Minuten waarin de auto op of neer ging, of iets veel
  groters schakelde, slaat hij over. Dat de stekkers maar om de ~10 s melden maakt zo niet meer uit.
- Klik een stekker aan: balkjes per fase met hoe zeker hij is, en de knop "🔍 Zoek fase nu". Zet het
  apparaat dan 2 minuten een paar keer aan en uit, hij kijkt per seconde mee en legt de fase vast.
- Fout: stekkers die een paar keer toevallig samen met een stap op een andere fase meesprongen, werden
  als "totaalmeter" geblokkeerd en verdwenen stil uit de lijst. Dat gebeurt niet meer, en eerder
  geblokkeerde stekkers komen terug.
## 0.2.71
- Fase van stekkers ook zonder dat ze aan of uit gaan. Stekkers die hun spanning melden (wasdroger,
  vriezer, koelkast, koffie, airco kantoor, wasmachine, roborock) doen dat als die een paar volt
  verandert. De spanning schommelt per fase anders: hij legt elke melding naast de spanning per fase
  van de Victron (per seconde) en kiest de fase die steeds hetzelfde doet ("fase uit spanning").
- Stekkers die steeds op hetzelfde moment een nieuwe spanning melden, zitten op dezelfde fase. Dat haalt
  hij meteen uit de afgelopen week in HA. Weet hij de fase van één van zo'n groep, dan krijgen de
  andere hem ook ("fase via vriezer"). In de lijst staat "zelfde fase als ...".
## 0.2.70
- Fase van stekkers vindt hij nu ook voor kleine dingen zoals lampen en dimmers. Hij wachtte op een
  stap van minstens 30 W op een fase, en lampen komen daar nooit aan. Nu kijkt hij bij elke verandering
  van een stekker (vanaf 8 W) hoeveel elke fase in dezelfde halve minuut meeveranderde. De juiste fase
  verandert telkens ongeveer even veel mee, de andere fases niet. Na minstens 3 keer en een duidelijk
  verschil krijgt de stekker zijn fase. Tot die tijd zie je "fase nog onbekend (n× gemeten)"
## 0.2.69
- De fase van een stekker werd niet gevonden. Stekkers melden ongeveer elke 10 s en in stapjes: de
  koelkast gaat 0 → 801 (inschakelpiek) → 55 → 49 W, en uit via 49 → 23 → 0. Er werd naar één losse
  sprong gezocht die even groot is als de stap op de fase, en die is er dan nooit. Nu vergelijkt hij de
  stand van de stekker vlak vóór de stap met de stand een minuut erna
- Een toevallige samenloop op een andere fase blokkeert een stekker niet meer: pas als hij vaak (min. 3x en
  30%) op een tweede fase meespringt telt hij als groep/totaalmeter. Anders geldt de fase waar hij het
  vaakst bij hoort
## 0.2.68
- Apparaten met een eigen stroommeter in Home Assistant (slimme stekkers en schakelaars met meting:
  koelkast, vriezer, wasmachine, droger, airco, koffie, lampen, ...) staan nu meteen in de lijst met
  "📡 eigen meter": vermogen nu, verbruik vandaag en gemiddeld per dag. Bij de start haalt hij de
  afgelopen week uit de HA-geschiedenis, zodat de getallen direct kloppen. Voorheen moest een meter eerst
  2 keer samen met een stap op een fase gezien worden, en 0.2.67 had dat geleerde gewist. De fase leert
  hij er nog steeds bij (tot dan "fase nog onbekend"). Meters met (bijna) geen verbruik staan ingeklapt
  onderaan. Laadpalen en de P1-meter tellen niet mee
## 0.2.67
- Apparaten leerde ook van meters die meer meten dan één apparaat, zoals een meter voor het hele huis in
  de meterkast ("Power meter Current power usage"). Die springt bij alles mee. Nu telt een meter alleen
  als de "uit"-kant van de sprong (bijna) nul is, zoals bij een stekker van één apparaat; springt een
  meter mee op meerdere fases, dan wordt hij voortaan genegeerd. Wat 0.2.66 van meters had geleerd wordt
  één keer gewist, zodat de foute namen verdwijnen
## 0.2.66
- Apparaten leert nu zelf van je stroommeters in Home Assistant (slimme stekkers, schakelaars met
  meting). Verspringt zo'n meter op hetzelfde moment ongeveer even veel als een stap op een fase, dan weet
  hij wat het was; na 2 keer staat het apparaat met die naam in de lijst (📡). Totaalmeters (Victron,
  Envoy, Tibber, Zappi, net, zon, accu) tellen niet mee
- Gokken met zekerheid: elke gok krijgt "waarschijnlijk" (groen), "misschien" of "gok", gerekend op
  vermogen, duur en hoe vaak per dag. Meer apparaten in de lijst (vriezer los van koelkast, boiler,
  koffiezetapparaat, strijkijzer, airco/warmtepomp, waterpomp, afzuigkap, computer)
- Heel vaak kort en klein op en neer (minder dan een minuut, onder 300 W, meer dan 40× per dag) staat
  onderaan bij "Wat was dit?" als "Snel op en neer", met uitleg dat het meestal iets is dat bijregelt
  (pomp, ventilator, thermostaat). Het blijft gewoon te benoemen
## 0.2.65
- Nieuw tabblad **Apparaten**: herkent apparaten uit het huisverbruik per fase. De Victron GX stuurt via
  MQTT ongeveer elke seconde het verbruik per fase (accu zit daar niet in). Een sprong naar een nieuw,
  rustig niveau is een stap; een stap omhoog en later een even grote stap omlaag op dezelfde fase is één
  keer aan/uit (vermogen, duur, fase, tijd). Stappen die samenvallen met een sprong van de Zappi zijn de
  auto en tellen niet mee
- Wat vaker terugkomt verschijnt onder "Wat was dit?" met een gok (koelkast, waterkoker, oven, ...).
  Geef je het een naam, dan staat het voortaan bij Herkende apparaten met kWh per dag en kosten per
  maand. Ook een stap die je net zag ("Zojuist") kun je direct benoemen: zet de waterkoker aan en noem hem
- Sluipverbruik (laagste nachtniveau per fase) en "Overig / nog niet herkend" ten opzichte van het
  gemeten huisverbruik zonder auto. Uitleg en de gemeten meetsnelheid onder "Hoe herkent hij dit?"
## 0.2.64
- Melding als de Zappi opdrachten niet aanneemt. Op 7 december om 00:15 bleven alle myenergi-gegevens in
  Home Assistant stilstaan (Zappi/hub offline bij myenergi). Energymix zette de Zappi elke minuut op
  Eco+, HA sprong steeds terug naar Fast, en 's nachts laadde de auto niet, zonder dat het zichtbaar was.
  Na 5 keer dezelfde stand zetten zonder dat hij blijft staan, toont het dashboard nu "Zappi reageert
  niet" en komt er een melding in Home Assistant. Die verdwijnt vanzelf zodra een opdracht weer blijft
  staan
## 0.2.63
- Einde salderen: vanaf 1 januari 2027 rekent de planner teruglevering tegen de kale beursprijs
  (afnameprijs min energiebelasting en inkoopvergoeding), niet meer tegen de afnameprijs. Tot en met
  2026 blijft het salderen. Zo laadt hij in 2027 niet meer goedkoop bij om met verlies terug te leveren:
  bij nacht €0,40 en piek €0,85 levert terugleveren dan €0,71 op en is het niet meer de moeite; bij een
  piek van €1,00 of hoger nog wel. Laden voor eigen gebruik verandert niet
- Instellingen › Net › "Terugleverprijs": standaard Automatisch (salderen t/m 2026, daarna beursprijs),
  of vast Totaalprijs / Kale beursprijs. De opslag op de beursprijs leert hij uit EnergyZero (of vul hem
  zelf in), en er is een veld voor terugleverkosten per kWh (Tibber: 0)
- Dagkaartjes en terugblik rekenen teruggeleverde kWh met dezelfde terugleverprijs
- Zomer na 2027: komt er morgen meer zon dan in de accu past, dan levert hij 's avonds bij de piek terug
  tot de reserve, zodat de zon de accu weer vult in plaats van voor ~€0,04 het net op te gaan (test erbij)
## 0.2.62
- Geschiedenis blijft nu bewaard. De metingen per minuut worden elk uur samengevat per kwartier (zon,
  huis, auto, net in/uit, accu in/uit, accu-%, prijs) in een blijvend archief; pas daarna worden minuten
  ouder dan 90 dagen opgeruimd. Van elke dag blijven twee plannen voor altijd bewaard (gecomprimeerd):
  het eerste van de dag en het eerste met de prijzen van morgen. De terugblik werkt daardoor ook voor
  dagen van maanden geleden. Bij de eerste start worden de plannen van de afgelopen 30 dagen meegenomen
- Nieuw: kaart "Wat kon beter (achteraf)". Per dag rekent het exacte model met de échte prijzen, zon en
  verbruik uit wat de accu had kunnen opleveren, naast wat hij echt opleverde. Bovenaan het totaal en
  hoeveel daarvan op zonnige dagen zat; sorteren op datum, zonnigste of meeste gemist; per dag zon
  echt/verwacht. Klik een dag voor de grafiek (accu echt tegenover achteraf het beste) en de momenten
  waar het verschil zat (meer/minder laden, terugleveren, zon opslaan). Het is een bovengrens: het model
  kent de zon en het verbruik precies, de planner moet het met een verwachting doen

## 0.2.61
- Dagkaartjes: het saldo staat nu als "te betalen" (positief als je betaalt) of "te ontvangen", en
  eronder "hierdoor is je verbruik X ct/kWh": te betalen gedeeld door wat huis en auto die dag gebruiken
  (ook de stroom die uit de accu of van de zon kwam). Zo zie je welke kWh-prijs je dankzij het
  slimme laden, bewaren en terugleveren eigenlijk betaalt

## 0.2.60
- Boven de planning staat per dag wat het net kost (afname x prijs) en wat terugleveren oplevert,
  met de kWh erbij en het saldo. Vandaag telt wat al gemeten is (volle kleur) plus de rest van de
  planning (licht). Morgen verschijnt zodra de prijzen er zijn. De besparing t.o.v. niets doen staat
  er klein onder in plaats van rechtsboven
- Onder de prijsgrafiek een eigen grafiek met kWh per kwartier: van het net (blauw) en terug (geel)
  als staafjes, accu laden/leveren als groen vlak, huis, auto en zon als lijnen. Zo blijft de
  prijsgrafiek rustig. Met de muis zie je de kWh van dat kwartier ook in de tooltip

## 0.2.59
- Nieuw: de exacte berekening. Naast de gewone planner (die stap voor stap kiest) rekent een rekenmodel
  alle kwartieren tegelijk door: laden, bewaren en terugleveren, met dezelfde accu, reserve, marge,
  laad- en terugleververmogens en drempels. Dat vindt combinaties die stap voor stap gemist worden,
  zoals tussen de middag het huis van het net laten draaien, zodat er om 16:45 (€1,02) nog genoeg boven
  de reserve zit om terug te leveren in plaats van alles om 14:45 (€0,93) weg te geven.
- In het dashboard, onder de planning: de kaart "Exacte berekening" met twee balken (nu / exact) en
  wat het scheelt in euro's. Standaard rekent hij alleen mee en stuurt hij niet.
- Instellingen › Strategie › "Planning": op exact zetten en hij gebruikt de exacte planning, maar alleen
  als die na narekenen met dezelfde simulatie minstens €0,05 goedkoper is. De regel "onder de vulprijs
  vol laden" gaat altijd voor.
- Reserve automatisch: de exacte berekening rekent naast jouw reserve ook een paar lagere standen door
  (tot minimum + marge) en laat per stand zien wat het oplevert. Met "Reserve bij de exacte planning" op
  automatisch kiest hij zelf een lagere reserve, maar alleen als dat minstens €0,25 extra oplevert
  (instelbaar). Voorbeeld 4 december: 25% → 15% scheelt ±€1, daaronder nog maar een paar cent, dus 15%
- De planning wordt nu in een aparte thread berekend, zodat de live-waarden blijven lopen
- Nieuwe afhankelijkheid: highspy (de HiGHS-solver), een paar MB

## 0.2.58
- 's Avonds werd soms al geladen in duurdere kwartieren terwijl het later in de nacht goedkoper was,
  en dan was de accu midden in de nacht al vol. Oorzaak: het bijladen "voor de marge". Zakt de accu
  de volgende dag (na terugleveren en verbruik) onder minimum + marge, dan zocht hij nog vrije
  laadkwartieren vóór dat moment, en dat waren alleen nog de duurdere avondkwartieren. Die lading
  komt daar nooit aan: de accu loopt 's nachts toch vol, dus het duwde alleen goedkope nachtstroom
  weg. Nu telt een kwartier voor de marge alleen als de accu op het lage punt ook echt voller is.
  Met de prijzen van 3 december scheelt dat ongeveer €1 per nacht, met dezelfde volle accu om 07:15

## 0.2.57
- Accublokken onder de grafiek konden niet worden aangeklikt. De lichte markering van het kwartier onder
  de muis lag over de blokken heen en ving de klik op. De klik wordt nu op de grafiek zelf afgehandeld,
  dus klikken op Laden of Bewaren opent de uitleg weer

## 0.2.56
- Bij elk bewaarblok zie je nu in één plaatje waarom de accu bewaart. De paarse staaf is wat het huis
  nu van het net betaalt. De groene of oranje staaf is wat dezelfde kWh later uit de accu opleveren,
  door eigen verbruik of terugleveren. De boog ertussen geeft het verschil per kWh, en het grote
  getal ernaast is de netto winst van dat blok. De grijze, gestreepte staaf is wat de lading kostte. Die
  is al betaald en telt niet mee in de afweging: het gaat er alleen om wanneer je de kWh gebruikt.
  Bolletjes eronder laten zien waar de kWh heen gaan (🏠 eigen verbruik, ⚡ terugleveren, 🔋 over).
- Minder tekst in beeld: klik op een accublok onder de grafiek (Laden, Bewaren) en de uitleg komt eronder
  te staan. Nog een keer klikken of × sluit hem. In de accu-lijst staat per blok alleen de kern (winst,
  nu → later), en "▸ waarom?" klapt de uitleg open. De tooltip bij hover blijft kort
- De reden bij een bewaarblok (ook in de sensor "Energymix accu") rekent het voor: huis X kWh van het
  net à €nu, de accu bewaart die voor eigen verbruik of terugleveren om …, later €… − nu €… = +€…/kWh,
  netto +€…

## 0.2.55
- Prijzen van morgen eerder: de Tibber-app toont ze rond 13:05, maar de Tibber-API geeft ze pas rond
  13:30 à 13:45. Heb je de EnergyZero-integratie in Home Assistant, dan plant hij na 13:00 alvast met
  die beursprijzen plus de opslag die Tibber erbovenop zet (geleerd uit de uren van vandaag, als die
  stabiel is). In de grafiek heten die uren "voorlopig". Zodra Tibber de echte prijzen heeft, worden ze
  vervangen. Uitzetten met de optie `early_prices: false`
- Tibber vraagt hij na 13:00 elke minuut (was elke 5 minuten) tot de nieuwe dag er is

## 0.2.54
- Geen "Error: api/status: 401" meer als je na een tijdje terugkomt op het dashboard. De ingress-sessie
  van Home Assistant is dan verlopen en wordt binnen een paar seconden vernieuwd; het dashboard probeert
  het bij een 401 nu stil opnieuw (tot ±20 s) en toont pas een fout als het daarna nog steeds mislukt.
  De live-waarden stapelen tijdens dat wachten ook geen verzoeken meer op

## 0.2.53
- Planning: alles na de volgende prijsupdate (±13:00, als de prijzen van de dag erna komen) is
  gearceerd en heet "voorlopig". Accu-blokken daarna staan gestippeld met een label "voorlopig": dat kan
  nog veranderen als de nieuwe prijzen binnen zijn. Zijn de prijzen al te laat, dan staat er dat alles
  vanaf nu kan veranderen
- Per laadblok zie je waarom hij laadt: een balk met hoeveel kWh voor eigen verbruik (later duurder),
  hoeveel om terug te leveren en hoeveel er in de accu blijft voor na de bekende prijzen (met de prijs
  waartegen hij dat rekent). In de grafiek bij mouse-over op een laadblok, en in de lijst eronder. Ook
  in de accu-balk zelf een dun streepje met die verdeling
- De reden per kwartier ("bespaart om 09:00") noemde maar één moment, ook als de stroom eigenlijk voor
  na de bekende prijzen was; nu staat daar de echte verdeling
- Nieuw blok "Terugblik: plan en werkelijkheid" op het overzicht, per dag (gisteren, vandaag, terug
  bladeren): het echte accu-% naast wat het plan van 00:00 verwachtte, en onderin wat de accu echt deed
  (laden/ontladen) met de geplande blokken erachter. Erboven: wat de accu die dag opleverde (wat het
  net zonder accu gekost had min wat het kostte, plus het verschil in accu-inhoud), hoeveel kWh geladen
  en ontladen en tegen welke gemiddelde prijs

## 0.2.52
- "Accu-inhoud na de bekende prijzen waarderen: zoals de afgelopen week" laadt niet meer vol voor een
  kleine dip. De weekprijs (mediaan) is een gok over de dagen na morgen, die ook goedkoper kunnen zijn
  (weekend). Nieuwe instelling "zoveel % onder de weekprijs rekenen" (standaard 10%): alleen als stroom
  nu duidelijk goedkoper is dan normaal laadt hij vol. Voorbeeld 11 nov: weekprijs €0,46, vannacht
  €0,35. Eerst 55 kWh tot 99% voor een berekende €2,58 die bijna helemaal uit de weekprijs kwam (met
  alleen de bekende prijzen €0,04); nu ±13 kWh in de goedkoopste kwartieren van morgen (€0,31)
- Op 0% werkt het zoals voorheen

## 0.2.51
- Auto laden "Nacht" betekent nu altijd deze nacht: vanavond 22:00 tot morgen 07:00, of de lopende
  nacht als het al na middernacht is. Hij schuift niet meer door naar een latere nacht omdat die
  goedkoper is. Binnen deze nacht kiest hij nog wel het goedkoopste blok. Past het laden niet in deze
  nacht, dan meldt hij dat
- Wil je dat hij zelf de goedkoopste dag of nacht kiest, kies dan "Goedkoopst"

## 0.2.50
- Dashboard "Nu" ververst sneller: de live waarden (zon, net, accu, huis, fases) werden maar eens per
  `regulator_seconds` (standaard 30 s) opnieuw uitgelezen, ook al vroeg het scherm elke 3 s. Nu leest
  de add-on de metingen elke 2 s opnieuw uit Home Assistant en de Victron, en vraagt het scherm ze elke
  2 s op. De regelaar en het aansturen van de Victron blijven op hun eigen tempo
- Bij "live" staat nu de tijd van de meting, met seconden, zodat je ziet dat hij bijblijft
- Op een tabblad op de achtergrond vraagt het dashboard niets op; terug op het tabblad ververst hij direct

## 0.2.49
- Terugleveren: de grens geldt nu voor wat de Multi's samen leveren (huis + net), niet alleen voor
  wat naar het net gaat. Nieuwe instelling "Multi's bij terugleveren max belasten" (standaard 80% van
  het continu vermogen: bij 3x MultiPlus-II 48/5000 is dat 3 x 3200 = 9,6 kW). Verbruikt het huis op
  dat moment 1 kW, dan gaat er 8,6 kW naar het net
- Tijdens terugleveren kijkt de add-on elke halve minuut wat de Multi's werkelijk leveren, in totaal en
  per fase. Gaat het huis (of één fase, bv. de oven) meer trekken, dan levert hij minder terug zodat
  geen enkele Multi boven de grens komt; daarna weer omhoog, nooit boven het plan
- "Max terugleveren aan het net" is nu een losse extra grens; op 0 (nieuwe standaard) geldt alleen de
  grens van de Multi's
- Laden om terug te leveren gebeurt alleen als het na laad- en ontlaadverlies minstens
  "Min. winst terugleveren" (standaard €0,15/kWh) oplevert; test erbij die dat vastlegt

## 0.2.48
- Fix: laden óm terug te leveren werd nooit gepland. Bij nacht €0,40 en morgen een piek van €0,85
  laadde de accu alleen wat het huis morgen zelf nodig heeft. Stap voor stap zag de planner de winst
  niet: laden zonder geplande teruglevering levert alleen eigen gebruik op, en terugleveren zonder
  lading kan niet. De startzoektocht (laden + bewaren) probeert nu ook varianten met terugleveren in
  de duurste kwartieren; de teruglevering moet daarbij zelf de drempel voor terugleveren halen
- Statustekst: bij bewaren (laadstroom 0) staat er nu "wordt bewaard" in plaats van "laadt van het
  net", en er staat hoeveel kWh er in totaal van het net geladen wordt en tot welk percentage

## 0.2.47
- Fix: "teruggezet, Victron stond op 11 (iets anders veranderde het)" terwijl er niets anders
  meestuurde. De Victron gaat in zelfverbruik (stand 10) zelf naar 11 als de accu op het minimum zit,
  en naar 12 als hij vanaf het minimum bijlaadt. De add-on zag dat als een ingreep van buiten en zette
  het elke halve minuut terug op 10. Standen 10, 11 en 12 tellen nu als hetzelfde
- Fix: de reden bij terugzetten werd telkens voor de vorige reden geplakt, waardoor de statustekst
  steeds langer werd. Er staat nu één keer wat er gebeurde

## 0.2.46
- Fix: de keuzelijst Auto laden werd aangemaakt als `input_select.auto_laden` in plaats van
  `input_select.energymix_auto_laden` (HA maakt de naam uit de titel). De add-on vond hem daardoor niet,
  zei "1 helper bestaat nog niet" en maakte bij elke herstart een nieuwe aan (`auto_laden_2`). Een keuze
  in HomeKit kwam zo niet in Energymix aan. Nieuwe installaties krijgen nu de goede naam

## 0.2.45
- Nieuw: één keuzelijst **Auto laden** (`input_select.energymix_auto_laden`) met Goedkoopst / Nacht /
  Nu / Niet. Bedoeld voor HomeKit: de bridge toont het als één tegel met vier knoppen, en het
  Energymix-dashboard beweegt mee
  - Goedkoopst: goedkoopste blok binnen alle bekende prijzen (na ~13:00 dus ook morgen)
  - Nacht: goedkoopste blok tussen 22:00 en 07:00
  - Nu: Fast tot de auto vol is (of de stekker eruit gaat), daarna vanzelf terug naar Goedkoopst
  - Niet: de Zappi gaat op Stopped, ook geen zonne-overschot
- Vervangt de schakelaar `input_boolean.energymix_auto_snel_laden` en de keuzelijst
  `input_select.energymix_laadmoment` (de stand Overdag vervalt). De oude helpers worden niet meer
  gelezen; je kunt ze in HA verwijderen

## 0.2.44
- Fix: de prijzen van morgen kwamen soms pas rond 14:00 binnen, of pas na de verversknop. De add-on
  probeerde ontbrekende prijzen maar één keer per uur opnieuw, en de poging van ±13:00 was vaak net te
  vroeg. Vanaf 13:00 probeert hij het nu elke 5 minuten tot morgen binnen is; plan en dashboard
  werken zich daarna vanzelf bij (het dashboard ververst elke 30 seconden)

## 0.2.43
- Fix: de add-on zei "accu laadt" terwijl de accu ontlaadde. Iets anders (waarschijnlijk de Node-RED flow)
  zette de ESS-stand van de Victron terug op zelfverbruik, en de add-on schreef die pas een uur later
  opnieuw. Nu leest de add-on de ESS-stand, laadstroom en het net-setpoint terug van de Victron en zet ze
  binnen een halve minuut weer goed als ze veranderd zijn
- Op het overzicht staat een melding "Victron overschreven" met wat er stond en wanneer; ontlaadt de accu
  toch, dan staat er "accu mag laden met … A, maar levert nu …" in plaats van "accu laadt"

## 0.2.42
- Bewaren wordt na het plannen per uur nagelopen: als de accu later toch goedkoop vol laadt, ontlaadt hij
  in de uren waar dat goedkoper is dan later bijladen (prijs boven ongeveer laadprijs / rendement heen en
  terug). Voorbeeld: vanavond €0,19 en morgen de hele dag €0,13: vanavond uit de accu, niet bewaren. Bewaar-
  restjes korter dan een uur vallen weg

## 0.2.41
- Passthrough: is de accu vol in een goedkoop laadmoment, dan staat er "accu vol: huis direct van het net"
  en blijft de accu staan in plaats van te ontladen en later weer bij te laden. Onder Statistiek een
  grafiek per uur met wat dat scheelt (en wat accustroom later waard is), plus
  `sensor.energymix_passthrough_winst`. `sensor.energymix_accu_modus` zegt dan "Passthrough (huis van net)"
  in plaats van "Laden van net"
- Accu bewaren (huis van het net, accu sparen voor later) loont al vanaf €0,02/kWh: er gaat niets extra de
  accu in en uit, dus de drempel voor laden van het net hoeft daar niet voor te gelden

## 0.2.40
- Rendement accu: met de muis over een punt (of erop tikken) zie je de precieze waarde, in het daggrafiekje
  en in de grafiek per vermogen. De ingebouwde tooltips van de browser kwamen in Home Assistant niet door
- Per vermogen staat er een gestippelde lijn met wat Victron verwacht: een benadering uit de datasheet
  (maximaal rendement en verbruik zonder last per Multi), verdeeld over het aantal Multi's. Met de muis
  erover zie je de verwachte waarde; bij de gemeten punten staat hij ernaast. Kies onder Instellingen ›
  Accu of je 48/3000 of 48/5000 Multi's hebt (standaard 48/5000)

## 0.2.39
- Rendement accu per cyclus: van een accustand weg (minstens 15 procentpunt) en terug op dezelfde stand,
  ook over meerdere dagen. Dan hangt de uitkomst nauwelijks af van een kleine fout in de SoC, wat bij de
  dagpunten wel zo is. Rechtsboven staat nu "per cyclus" naast "per dag"
- Rendement per vermogen: per minuut het AC-vermogen van de Multi's tegen het DC-vermogen van de
  accumonitor, per kW apart voor laden en ontladen. Daarbij het eigenverbruik van de Multi's (W en kWh per
  dag), dat in het rendement heen en terug als verlies meetelt

## 0.2.38
- De marge boven het ESS-minimum is zacht: hij laadt er alleen voor bij als dat na verliezen goedkoper
  is dan het dure uur dat de marge beschermt. Zakt de accu in de dure avond onder de marge, dan laadt
  hij niet meer duur bij maar later in de goedkopere nacht (onder het ESS-minimum komt hij nooit)
- Standaard marge 5% in plaats van 10%

## 0.2.37
- Rendement accu heen en terug bleef leeg: de teller voor laden vanaf de AC-uitgang heet op de GX
  `OutToInverter`, niet `AcOutToInverter`. Zon die via de AC-uitgang de accu in ging telde zo niet mee,
  het rendement kwam boven 100% en elke dag werd afgekeurd. Nu de goede naam, en geven de tellers geen
  geloofwaardige uitkomst dan rekent hij met het gemeten AC-vermogen. Daardoor verschijnen ook de
  afgelopen dagen meteen
- Onder het grafiekje staat per dag wat er gemeten is en waarom een dag (nog) niet meetelt

## 0.2.36
- Goedkoop vol laden stopte als er vanavond terugleveren gepland stond: extra lading ging dan deels
  naar het terugleveren en de regel zag dat als "loopt weg". Bewust terugleveren telt nu als nuttig;
  alleen weglopende zonnestroom of later goedkoper laden houdt het bijladen tegen

## 0.2.35
- Goedkoop vol laden stopte zodra de zon scheen: de zon bezet dan al een deel van de laadstroom, en
  een kwartier waarin maar een deel van het net bij paste viel helemaal af. Nu laadt hij van het net
  bij wat er naast de zon nog in past

## 0.2.34
- Goedkoop meteen vol laden gaat nu echt tot 100%, niet tot het gewone laaddoel
- In oktober t/m februari telt de zonprognose voor morgen niet meer mee: dan laadt hij onder de
  drempel altijd helemaal vol. In de andere maanden laat hij nog ruimte voor de verwachte zon

## 0.2.33
- Nieuwe instelling onder Strategie: "Onder deze prijs meteen vol laden als de zon het niet vult"
  (standaard €0,15; 0 = uit). Is de stroom goedkoper dan dat, en blijft er volgens de zonprognose voor
  morgen (min het huisverbruik overdag) te weinig zon over om de accu te vullen, dan laadt Energymix
  meteen vol, ook vóór 13:00. Hij wacht niet meer op de prijzen van morgen. Na 13:00 kiest hij het
  goedkoopste moment: is morgen goedkoper en zijn er genoeg goedkope uren om vol te laden, dan wacht
  hij; anders laadt hij vandaag al bij. Zonder zonprognose geldt dit alleen in oktober t/m februari

## 0.2.32
- Marge boven het ESS-minimum (Instellingen → Accu, standaard 10%). Zakt de verwachte accustand in de
  dure uren van de komende 24 uur onder minimum + marge (bij 5% minimum dus 15%), dan laadt Energymix
  vooraf in de goedkoopste uren zoveel bij dat die buffer er is, ook als dat volgens de prijzen net niet
  loont. In het echt mag de accu gewoon tot het ESS-minimum zakken: de buffer is voor als de prognose
  tegenvalt (meer verbruik, minder zon). Werkt alleen met "Accu goedkoop van het net laden" aan; 0 = uit

## 0.2.31
- Nieuwe instelling onder Net: "Telt die sensor de auto mee?". Kies je een huisverbruik-sensor die ook
  de auto bevat (zoals een netto-verbruiksensor), zet dit op Ja: Energymix trekt dan het Zappi-vermogen eraf
- Verwacht huisverbruik: uren zonder genoeg metingen krijgen het gemiddelde van de gemeten uren in plaats
  van de vaste 600 W (zodra minstens 6 uur gemeten is)
- Statistiek → Seizoen en planning zegt nu of het huisverbruik geleerd is, en zo niet, waarom
  (geen huiswaarde, of weggevallen omdat de auto laadde). Ook in het logboek

## 0.2.30
- Planning-grafiek: rode stippellijn met het verwachte huisverbruik (zonder auto), op dezelfde kW-schaal
  als de zon. Zo zie je wat er van de zon overblijft voor de accu. De planner rekende hier al mee
  (gemiddelde per uur van de afgelopen 14 dagen), maar de grafiek liet het niet zien
- Tooltip toont per tijdslot ook het huisverbruik en hoeveel zon er over is of tekortkomt
- Accucapaciteit wordt gemeten: telkens als de accu minstens 20 procentpunt achter elkaar laadt of
  ontlaadt, rekent Energymix uit hoeveel kWh er per procent in of uit ging. Het gemiddelde van laden en
  ontladen (30 dagen) vervangt de ingestelde capaciteit in de planning. Uit te zetten met
  Instellingen → Accu → Capaciteit → Vast. Valt de meting buiten de helft tot het dubbele van het
  ingestelde getal, dan blijft het ingestelde getal staan
- Accubolletje in het overzicht toont nu ook hoeveel kWh er in de accu zit en van hoeveel kWh
  (met "(gemeten)" als de capaciteit gemeten is); Statistiek heeft een kaart "Capaciteit accu"

## 0.2.29
- De planner gebruikt het ESS-minimum dat in de Victron is ingesteld (via MQTT) als ondergrens van de
  accu, in plaats van vast 10%. Stond de Victron lager, dan klopte de prognose "accu leeg om" niet
- Zit de accu al op of onder het minimum, dan zegt de uitleg dat ook ("nu al op of onder het minimum")
- Instelling `battery_min_soc` (standaard 10%) voor als de Victron het minimum niet doorgeeft

## 0.2.28
- Nieuwe keuze onder Instellingen → Strategie: "Accu-inhoud na de bekende prijzen waarderen".
  Voorzichtig (standaard, zoals het was) of "Zoals de afgelopen week". Met de tweede rekent hij wat er
  na de bekende prijzen nog in de accu zit tegen de mediaanprijs van de afgelopen 7 dagen (na verlies).
  Na een windige, goedkope periode laadt hij de accu dan vol, in de verwachting dat het daarna weer
  duurder wordt. Dit gebeurt pas als de prijzen van morgen bekend zijn (na ±13:00): dan kiest hij of
  hij vandaag of morgen vol laadt, en laadt hij vandaag alleen wat nodig is als morgen goedkoper is

## 0.2.27
- Laden van het net wordt per kWh afgewogen in plaats van per heel kwartier of uur. Vaak loont alleen de
  eerste kWh (die de avondpiek dekt) en de rest niet (die vervangt goedkopere nachtstroom); per heel
  slot middelde dat weg en laadde hij niets
- Staat "Accu bewaren" uit terwijl het wat zou opleveren, dan staat bij de planning hoeveel. Zonder
  bewaren loopt stroom die je 's middags laadt in de goedkope uren meteen weer weg
- De winst per kWh in de uitleg met drie decimalen, zodat "+€0,037 onder de drempel €0,04" klopt

## 0.2.26
- Getallen in Instellingen kun je nu gewoon typen, ook met een komma (0,04). Eerder verdween de punt
  tijdens het typen, waardoor je makkelijk 0,4 of 4 kreeg in plaats van 0,04
- Standaard drempel voor laden van het net (eigen gebruik) van 8 naar 3 ct/kWh na verliezen. Terugleveren
  (verkopen) houdt zijn eigen, hogere drempel. Een zelf ingestelde waarde blijft staan
- Labels en uitleg zeggen duidelijker "voor eigen gebruik" en "terugleveren/verkopen"

## 0.2.25
- Statistiek: gemeten rendement van de accu heen en terug (wisselstroom erin, wisselstroom eruit), per
  dag als klein grafiekje onderaan, met de ingestelde waarde als stippellijn. Energymix leest daarvoor
  de energietellers van de Multi's via MQTT (of hun AC-vermogen als die tellers er niet zijn) en
  verrekent wat er netto in de accu bijkwam. Alleen dagen die bijna helemaal gemeten zijn en waarop
  minstens 2 kWh geladen en ontladen is tellen mee. De planner blijft de ingestelde waarde gebruiken

## 0.2.23
- Accu: laden én bewaren worden samen doorgerekend. 's Nachts goedkoop laden en de accu sparen tot de
  dure avondpiek, met alleen zoveel kWh als tot het eind van de bekende prijzen loont. Eerder probeerde
  de planner één actie tegelijk, en dan leverde nachtladen niets op omdat de accu in de goedkope ochtend
  alweer leegliep. Bewaren blijft alleen gebeuren als de schakelaar "Accu bewaren" aan staat
- Laadt hij niet van het net omdat het te weinig oplevert, dan staat bij de planning hoeveel het per kWh
  zou opleveren en wat de drempel is
## 0.2.22
- Zon in de planningsgrafiek beter zichtbaar: gele lijn met gloed bovenop de prijsbalken, lichte
  vulling, de piek per dag erbij (☀ 4,4 kW) en "zon verwacht" in de legenda

## 0.2.21
- "Accu bewaren" is nu een schakelaar, standaard uit (`input_boolean.energymix_accu_bewaren`)
- Bij de schakelaar staat wat bewaren in de huidige planning zou schelen, en wanneer: aan of uit, hij
  rekent beide door. Ook als `sensor.energymix_bewaren_waarde` (met de blokken als attribuut)

## 0.2.20
- Geen onnodig "accu bewaren" meer: energie die aan het eind van de planning nog in de accu zit werd te
  hoog gewaardeerd (goedkope prijs + laadverlies), waardoor bewaren 's nachts altijd een beetje winst
  leek. Nu: wat die kWh later echt bespaart (na ontlaadverlies)
- Bewaren of van het net laden om later méér terug te leveren (bv. omdat het terugleveren op de reserve
  stopt) moet nu de drempel voor terugleveren halen (`export_min_spread`), niet die voor laden
- De uitleg zegt dan ook eerlijk "meer terugleveren om ..." in plaats van "accu dekt om ..."

## 0.2.19
- Prognose "accu leeg om" als er geen auto laadt: alleen huis en zon, met marge (krap: 20% meer
  verbruik en 30% minder zon; ruim: 15% minder verbruik en 30% meer zon). Na de bekende prognose
  herhaalt hij het laatste dagpatroon, tot 7 dagen vooruit. Te zien onder "Nu" in het dashboard en als
  `sensor.energymix_accu_leeg_om` (met attributen `krap` en `ruim`)

## 0.2.18
- Geleerd huisverbruik is robuuster: metingen terwijl de auto laadt tellen niet mee, negatieve waarden
  worden 0 en de hoogste 10% per uur (pieken) valt weg. Een opgeblazen nachtverbruik liet de planner
  denken dat de accu leeg zou raken, en dan ging hij 's nachts "bewaren"
- Bij bewaren staat erbij wanneer de accu zonder sturing leeg zou zijn, en met welk verbruik en welke zon
- Statistiek: verwacht huisverbruik en zon voor de komende 24 uur, en wanneer de accu zonder sturing leeg is

## 0.2.17
- "Accu bewaren" gaat nu in blokken van minstens een uur, en liever één lang blok dan een paar losse:
  geen losse kwartiertjes meer verspreid over de nacht
- Uitleg bij bewaren laat de echte winst per kWh zien

## 0.2.16
- Accu laadt sneller als er ruimte is: in een goedkoop laad-kwartier mag de regelaar tot DVCC max als
  de fases het toelaten (was: nooit boven de geplande stroom)
- Omhoog regelen met de helft van het verschil i.p.v. 10 A per 2 minuten; omlaag blijft direct
- Planner rekent de zonprognose mee in de ruimte per fase (zon levert terug op dezelfde fases)

## 0.2.15
- Laadplan vergelijkt het goedkoopste blok 's nachts (22-07) met overdag (07-19), binnen de bekende
  prijzen, en laat zien welke gekozen is. Na ±13:00 telt morgen mee: hang je 's avonds een auto aan en
  is morgenmiddag goedkoper, dan wacht hij tot morgen
- Nieuwe keuze "Laadmoment" (`input_select.energymix_laadmoment`): Automatisch (goedkoopst),
  's Nachts of Overdag
- "Vol vóór" geldt alleen met de schakelaar "vannacht"; dat staat er nu bij

## 0.2.14
- Prijsbalken in de Tibber-kleuren per kwartier (zeer goedkoop → zeer duur), ook in de tooltip en bij "Prijs nu"
- Minigrafiek rechtsboven vervangen door "Vandaag": verbruik, zon, auto, accu (netto +/−) en net in kWh

## 0.2.13
- Fix: kleine laadacties op 20 A (bv. om 16:00 net na het laden van de auto). De planning gebruikte
  het "geleerde" laadvermogen, dat gemeten is terwijl de zon laadde (~3 kW) en dus te laag is; nu het
  echte vermogen (DVCC max, begrensd per fase)
- Geen mini-acties meer: laden onder de minimale laadstroom of terugleveren onder 0,5 kWh per kwartier
  vervalt en het plan wordt opnieuw doorgerekend

## 0.2.12
- Auto's leren: max actieradius = actieradius / accu% x laadlimiet (Tesla), gemiddeld over metingen en
  bewaard; ook "Complete" van de Zappi telt als meting. Vervangt de vaste max-km in de planning
- Laadsnelheid (km/u) gemeten uit de Tesla-laadsnelheid of uit de stijging van de actieradius
- Tijdens Fast laden gebruikt de planning de "tijd tot vol" van de auto zelf, zodat het laadblok
  korter wordt en in de goedkoopste uren valt
- Tesla-entities worden automatisch gevonden (battery_level, charge_limit, time_to_full_charge,
  charge_rate); laadplan en Instellingen tonen geleerde waarden en wat de auto zegt

## 0.2.11
- Nieuwe schakelaar "Auto nu snel laden" (`input_boolean.energymix_auto_snel_laden`, standaard uit):
  Zappi meteen op Fast tot de auto vol is, boven alle planning. Gaat vanzelf weer uit als de auto vol
  is of de stekker eruit gaat (aanzetten vóór het insteken mag). Handig voor HomeKit

## 0.2.10
- Veiligheid: bij uitzetten van "Aansturen" en bij stoppen/herstarten van de add-on worden de
  Victron-instellingen die live stonden teruggezet naar standaard (ESS zelfverbruik, DVCC max,
  setpoint normaal, critical loads). Zo blijft de Victron nooit hangen in terugleveren,
  bewaren of laden van het net

## 0.2.9
- Fix: Zappi pendelde tussen Fast en Eco+ (losse goedkope kwartieren, zoals 9 minuten in het
  lopende kwartier). De auto laadt nu in één aaneengesloten goedkoopste blok, zoals in Node-RED
- Laadt de auto al, dan laadt hij door, tenzij een later blok meer dan 1 ct/kWh goedkoper is

## 0.2.8
- Fix: laadt de auto, dan gaat de zon eerst naar de auto en pas de rest naar huis en accu.
  De verwachte accu-lijn stijgt dus niet meer tijdens het laden van de auto

## 0.2.7
- Ochtend-eco terug als vaste keuze: accu > 60% en ≥ 35 kWh zon verwacht → auto 's ochtends op Eco
  met de Victron op all loads; wat dat oplevert gaat af van de Fast-laadtijd in de goedkoopste uren
- Tijdens eco wordt de accu nooit bewaard of van het net geladen
- Eco-drempels instelbaar in Instellingen → Auto; laadplan laat zien of eco vandaag doorgaat en waarom

## 0.2.6
- Auto laadt weer zoals in Node-RED: ontbrekende km tot de max-actieradius / laadsnelheid
  (65 km/u) = laadtijd, in de goedkoopste bekende uren. Geen minimum-km meer
  (helper `input_number.energymix_auto_minimum` wordt niet meer gebruikt; mag weg)
- "Klaar om" geldt alleen nog als `vannacht` aan staat
- Zon telt weer mee als ruimte op een fase; de Zappi-terugregeling vangt een wolk op
- Laadplan toont hoeveel km er mist en hoe lang dat laden duurt

## 0.2.5
- Veiligheid: teruglevering (zon) telt niet meer als extra ruimte op een fase; maximaal altijd
  zekering - marge (bv. 23 A), ook als de panelen veel leveren
- Planning: laadsessies van de auto als balken ("Fast 12:00–14:30") en accu-acties
  (laden / bewaren / terug), plus een lijst met van–tot, modus, kWh, gemiddelde prijs en
  actieradius voor en na
- Kortere tooltip: prijs, accu %, auto km en één reden

## 0.2.4
- Kies zelf welke accumonitor de SoC levert (standaard de actieve monitor van de GX, bv. de Lynx);
  Instellingen tonen alle accu's die de GX kent met naam, SoC en vermogen
- Zonnepanelen: de Envoy is leidend (zelf gevonden als het veld leeg is); de PV-omvormer van de
  Victron alleen als reserve wanneer de Envoy niet beschikbaar is

## 0.2.3
- Accuniveau komt nu van de Victron GX zelf (MQTT); de HA-sensor is alleen terugval.
  Wijken ze meer dan 5% af, dan staat dat in het logboek
- Instellingen: waarschuwing als een accu-, net- of fasesensor al 12 uur niet is bijgewerkt

## 0.2.2
- Live waarden rechtstreeks van de Victron GX via MQTT: netvermogen per fase, accuvermogen, SoC.
  Gebruikt als de HA-entity leeg is (geen extra sensoren nodig)
- Victron-fases automatisch uit de Multi's (`victron_phases: auto`)
- Instellingen: suggesties voor bekende entities (Envoy, myenergi) met knop "gebruik",
  en per leeg veld wat er in plaats daarvan gebruikt wordt

## 0.2.1
- Rekenen per fase (3x25A): de krapste fase waar de Victron op laadt bepaalt de laadstroom van de
  accu; fasesensoren instelbaar (W, kW of A), met fasebalken in het dashboard
- Geen ruimte op een fase: laadstroom 0 in plaats van het minimum
- Nieuwe actie "bewaren": in goedkope uren huis van het net en accu sparen voor de dure uren

## 0.2.0
- Nieuwe planner: simuleert het accuniveau per kwartier (zon, huis, auto) en laadt/levert alleen
  als het na verliezen echt iets oplevert; reden per slot ("bespaart om 19:00 …")
- Auto: minimum-actieradius vóór "klaar om" in de goedkoopste slots, daarboven alleen goedkoop;
  ochtend-eco alleen als de zonprognose het gat weer vult
- Terugleveren bij grote prijsverschillen (Victron grid-setpoint), met reserve, nooit als de auto laadt
- Laadstroom-regelaar: ruimte op de aansluiting, stappen, rustig omhoog, Zappi-terugregeling gaat voor
- Seizoenpatroon (zomer: middag goedkoop / winter: nacht goedkoop), automatisch of handmatig
- HA-helpers (hoofdschakelaar, terugleveren, accu doel/reserve, auto minimum/klaar om, seizoen)
  en sensoren (status, prijs, plannen, besparing)
- Statistiek: laagste accustand per dag, geladen/ontladen, gemeten laadvermogen, tijd tot doel
- Dashboard opnieuw ontworpen: live energiestroom, verhaal, bijsturen, planning met accu-verwachting,
  statistiek en instellingen met entity-kiezer

## 0.1.3
- Logboek: geen regel meer per dashboard-refresh

## 0.1.2
- Fix: verbinding met Home Assistant faalde (`auth_invalid`) omdat s6 de SUPERVISOR_TOKEN wiste

## 0.1.1
- Icoon en logo voor de Add-on Store, favicon in het dashboard

## 0.1.0
- Eerste versie: planner met de regels uit de Node-RED "Tibber Strategie" flow (v4.1)
- Shadow mode, per onderdeel live te zetten
- React-dashboard met tijdlijn en "waarom" per beslissing
