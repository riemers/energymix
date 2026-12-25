# Energymix

Energymix plant elk kwartier wat je thuisaccu, zonnepanelen en Zappi moeten doen op basis van de
Tibber-prijzen, je zonprognose en je verbruik. Bij elke beslissing laat hij zien **waarom**.

## Prijzen van morgen

De Tibber-API geeft de prijzen van morgen vaak pas tussen 13:30 en 13:45, terwijl de beurs ze rond
13:00 bekend maakt. Staat de EnergyZero-integratie in Home Assistant, dan gebruikt Energymix na 13:00
alvast die beursprijzen plus de vaste opslag van Tibber (geleerd uit vandaag). Die uren heten
"voorlopig" tot Tibber de echte prijzen heeft. Zet `early_prices: false` om alleen op Tibber te wachten.

## Meekijken of aansturen

Energymix stuurt pas iets aan als twee dingen allebei aan staan:

1. **Per onderdeel** in de add-on-configuratie, onder `control`:

   | Onderdeel  | Wat het doet |
   |------------|--------------|
   | `pv`       | Envoy-productie uit bij negatieve prijs (`pv_switch_entity`) |
   | `ess`      | Victron BatteryLife state 9 (van net laden) of 10 (zelfverbruik) |
   | `dvcc`     | Max laadstroom van de accu, met de regelaar (zie hieronder) |
   | `setpoint` | Victron grid-setpoint: negatief = terugleveren |
   | `zappi`    | Zappi-modus Fast / Eco / Eco+ |
   | `feed_in`  | Victron `Hub4/DisableFeedIn` (0 = accu mag ook naar auto/net) |

2. **De hoofdschakelaar** `input_boolean.energymix_aansturen` in HA (of "Aansturen" in het dashboard).
   Daarmee zet je alles in één keer stil.

Zet je "Aansturen" uit of stop je de add-on, dan zet Energymix de Victron-onderdelen die live
stonden eerst terug naar standaard: ESS zelfverbruik, DVCC max, setpoint normaal en alleen critical
loads. Zo blijft de Victron niet hangen in terugleveren, bewaren of laden van het net.

Advies: begin met `pv`, dan `ess` + `dvcc`, dan `zappi` + `feed_in`, en als laatste `setpoint`.

## Helpers in Home Assistant

Bij de eerste start maakt Energymix deze helpers aan. Je kunt ze op je eigen dashboard zetten of in
automations gebruiken. Ze zijn hetzelfde als de schakelaars in het Energymix-dashboard.

| Helper | Betekenis |
|--------|-----------|
| `input_boolean.energymix_aansturen` | Hoofdschakelaar (uit = alleen meekijken) |
| `input_select.energymix_auto_laden` | Auto laden: Goedkoopst (alle bekende prijzen, na ~13:00 ook morgen), Nacht (22-07), Nu (Fast tot vol, daarna vanzelf terug naar Goedkoopst) of Niet (lader uit, ook bij zon) |
| `input_boolean.energymix_terugleveren` | Terugleveren bij grote prijsverschillen |
| `input_boolean.energymix_accu_van_net_laden` | Accu goedkoop van het net laden |
| `input_boolean.energymix_accu_bewaren` | Accu bewaren voor duurdere momenten (standaard uit) |
| `input_number.energymix_accu_doel` | Accu laden tot (%) |
| `input_number.energymix_accu_reserve` | Reserve die nooit teruggeleverd wordt (%) |
| `input_datetime.energymix_auto_klaar_om` | Met "vannacht" aan: auto vol vóór deze tijd |
| `input_select.energymix_seizoen` | Automatisch / Zomer / Winter |

**HomeKit.** Zet `input_select.energymix_auto_laden` in de HomeKit-bridge van Home Assistant. In de
Woning-app wordt het één tegel "Auto laden" met vier knoppen waarvan er altijd één aan staat. Wat je
daar kiest, zie je ook in het Energymix-dashboard en andersom.

En deze sensoren: `sensor.energymix_status` (het verhaal), `sensor.energymix_prijs_nu`,
`sensor.energymix_accu_modus`, `sensor.energymix_zappi_plan`, `sensor.energymix_seizoen`,
`sensor.energymix_besparing`, `sensor.energymix_accu_vol_om`, `sensor.energymix_accu_leeg_om`
(wanneer de accu leeg is als er geen auto laadt; attributen `krap` en `ruim` geven de marge), `sensor.energymix_auto_vol_om` en
`binary_sensor.energymix_terugleveren`.

Voor een widget op je telefoon is er `sensor.energymix_widget`: alles in één sensor. De waarde is de
prijs nu; de attributen hebben `prijzen_vandaag` en `prijzen_morgen` (24 uurprijzen, of leeg als morgen
nog niet bekend is), `vandaag` en `morgen` (duur, gemiddeld of goedkoop tegenover de mediaan van de
afgelopen week), `piek_uur`, `accu_soc`, `auto` (eerstvolgende laadblok van de auto) en `accu` met
`laden`, `bewaren`, `terugleveren` en `leeg_om`.

## Hoe hij beslist

**Auto (gaat altijd voor).** Net als in de Node-RED-flow: de auto die aan de Zappi hangt wordt herkend
aan de kabel en locatie van de Tesla. Wat er mist tot de max-actieradius (`cars[].max_range_km`),
gedeeld door de laadsnelheid (`charge_speed_km_per_hour`, standaard 65 km per uur), is de laadtijd.
Die wordt ingepland als één aaneengesloten blok op het goedkoopste moment binnen de bekende prijzen
(vandaag en, na ±13:00, morgen). Zijn de prijzen van morgen er nog niet (vóór ±13:00), dan laadt hij
overdag en 's avonds niet maar wacht hij op die prijzen: anders kiest hij alleen "het goedkoopste van
vandaag", terwijl de komende nacht meestal goedkoper is. Alleen onder `car_opportunistic_price`
(standaard €0,15) laadt hij dan toch al overdag; de nacht (22-07) mag altijd. Laadt de auto al, dan laadt hij door tenzij een later blok meer dan
1 ct/kWh goedkoper is; zo pendelt de Zappi niet tussen Fast en Eco+.
Staat `vannacht` aan, dan moet de auto vol zijn vóór "Vannacht: auto vol om"
(`input_datetime.energymix_auto_klaar_om`).

**Auto's leren.** Energymix leest per auto het accu % en de laadlimiet van de Tesla (zoekt zelf
`sensor.<auto>_battery_level`, `number.<auto>_charge_limit`, `sensor.<auto>_time_to_full_charge` en
`sensor.<auto>_charge_rate`). Daaruit leert hij de max actieradius bij de laadlimiet en de echte
laadsnelheid, en die gebruikt hij in plaats van de ingestelde waarden. Laadt de auto op Fast, dan
gebruikt de planning de "tijd tot vol" die de auto zelf opgeeft. Andere namen? Vul ze in bij `cars`
(`battery_level_entity`, `charge_limit_entity`, `time_to_full_entity`, `charge_rate_entity`).

**Ochtend-eco.** Is de accu al behoorlijk vol (`eco_battery_soc_min`, standaard 60%) én wordt het
een echte zonnedag (`eco_solar_min`, standaard 35 kWh volgens de prognose voor vandaag), dan laadt
de auto 's ochtends (5–12u) op Eco, met de Victron op all loads zodat de accu meehelpt. Wat dat
oplevert gaat af van de laadtijd; alleen de rest gaat naar de goedkoopste uren (Fast). Later op de
dag laadt de accu weer bij met zon of, als dat loont, met goedkope netstroom. In het winterpatroon
is er geen ochtend-eco. De drempels pas je aan onder Instellingen → Auto.

**Accu.** Energymix simuleert per kwartier het laadniveau, met de zonprognose en het gemiddelde
huisverbruik per uur (dat leert hij zelf uit je metingen). Hij laadt alleen van het net als die
energie later duurdere stroom vervangt, met minstens `arbitrage_min_spread` winst per kWh na
verliezen. Vult de zon de accu toch al, dan laadt hij niet. Bij een negatieve prijs laadt hij altijd.
Staat "Accu bewaren" aan, dan rekent hij ook laden én bewaren samen door: 's nachts goedkoop laden
en de accu pas gebruiken bij de dure piek, met net zoveel kWh als tot het eind van de bekende prijzen
loont (na ±13:00 dus tot en met morgen). In de herfst levert dat vaak 4 à 6 ct/kWh op, wat onder de
drempel `arbitrage_min_spread` kan vallen (standaard 3 ct; dat dekt ongeveer de slijtage van de accu); dan staat bij de planning hoeveel het zou
opleveren en waarom hij niet laadt.

**Na de bekende prijzen.** Wat aan het eind van de planning nog in de accu zit, waardeert hij standaard
voorzichtig: tegen een goedkope prijs uit de planning. Zo laadt hij niet voor dagen waarvan de prijs nog
onbekend is. Kies je bij "Accu-inhoud na de bekende prijzen waarderen" voor "Zoals de afgelopen week",
dan rekent hij met de mediaanprijs van de afgelopen 7 dagen. Na een windige, goedkope periode laadt hij
dan vol en bewaart het voor als de wind gaat liggen. Dat doet hij pas als de prijzen van morgen bekend
zijn (na ±13:00): is morgen goedkoper, dan laadt hij vandaag alleen wat nodig is en morgen vol.
Omdat de prijzen na morgen een gok zijn (ze kunnen ook verder dalen, bijvoorbeeld in het weekend),
rekent hij standaard 10% onder die weekprijs ("zoveel % onder de weekprijs rekenen"). Een kleine dip
van een paar cent is dan geen reden om vol te laden; een duidelijk goedkope periode wel.

**Goedkoop meteen vol.** Is de prijs lager dan "Onder deze prijs meteen vol laden" (standaard €0,15)
en vult de zon de accu de dag erna niet (zonprognose voor morgen min het huisverbruik overdag), dan
laadt hij meteen tot 100%, ook vóór 13:00. In oktober t/m februari kijkt hij niet naar de zon: dan
altijd vol. Zijn de prijzen van morgen al bekend, dan laadt hij in de
goedkoopste uren: morgen als dat goedkoper is en er genoeg uren zijn, anders vandaag. Op 0 staat het uit.

**Terugleveren.** Alleen als de schakelaar aan staat, het verschil na verliezen minstens
`export_min_spread` per kWh is, de auto niet laadt, en nooit onder de reserve.
Hoeveel er tegelijk terug kan hangt af van de Multi's: die leveren huis en net samen. Ze worden
maximaal tot "Multi's bij terugleveren max belasten" (standaard 80% van het continu vermogen, bij
een MultiPlus-II 48/5000 is dat 3200 W per stuk) belast, want op 100% is het rendement slechter en
worden ze warm. Wat het huis gebruikt gaat daarvan af. Tijdens het terugleveren regelt de add-on elke
`regulator_seconds` bij op wat de Multi's werkelijk leveren, ook per fase. "Max terugleveren aan het
net" is een losse extra grens (0 = geen).

**Terugleverprijs en het einde van salderen.** Tot en met 2026 wordt teruglevering gesaldeerd: een
teruggeleverde kWh levert hetzelfde op als een afgenomen kWh kost (inclusief energiebelasting). Vanaf
1 januari 2027 is salderen voorbij en krijg je alleen de kale beursprijs (incl. btw), zonder
energiebelasting en inkoopvergoeding. Bij afname betaal je die wel gewoon. Met "Terugleverprijs" op
*Automatisch* (standaard) rekent de planner tot 2027 met salderen en daarna met
afnameprijs min de opslag. Die opslag (energiebelasting + inkoopvergoeding incl. btw, ongeveer €0,136
in 2026) leert hij elke dag uit de EnergyZero-integratie; zonder die integratie, of als je zelf een
bedrag invult, geldt dat bedrag. Rekent je leverancier terugleverkosten, vul die dan in bij
"Terugleverkosten per kWh" (Tibber: geen). Laden voor eigen gebruik verandert niet; inkopen om terug te
verkopen loont daarna alleen nog bij een grote piek.

**Bewaren (schakelaar, standaard uit).** In een goedkoop uur kan het voordeliger zijn om het huis van het net te laten draaien
en de accu te sparen voor de dure avond (vooral in de winter, als de nacht goedkoop is). Energymix
zet de accu dan op "keep batteries charged" met laadstroom 0: niet laden, niet ontladen.
Dat gebeurt alleen als de accu anders vóór dat dure moment leeg (10%) raakt, met de zonprognose
voor vandaag en morgen erbij. Bewaren gaat altijd in blokken van minstens een uur, bij voorkeur één
aaneengesloten blok, zodat de Victron niet per kwartier wisselt. Staat de schakelaar uit, dan rekent
hij toch uit wat het zou schelen: dat zie je bij de schakelaar en in `sensor.energymix_bewaren_waarde`.

**Passthrough.** Is de accu vol in een goedkoop laadmoment, of staat hij op bewaren, dan haalt het huis
zijn stroom direct van het net en blijft de accu staan. Zo gaat er geen stroom met verlies de accu uit om
later weer met verlies te worden bijgeladen, en blijft de lading over voor een duurder uur. Bewaren loont
al vanaf €0,02 per kWh verschil (laden van het net pas boven de ingestelde drempel), omdat er niets extra
de accu in en uit gaat. Wat het scheelt staat onder Statistiek ("Passthrough: huis direct van het net")
en in `sensor.energymix_passthrough_winst`. Valt het net weg, dan neemt de Multi het huis gewoon over uit
de (volle) accu: passthrough zet alleen "keep batteries charged" aan, niets aan de omvormer zelf.

**Laadstroom-regelaar (per fase).** Als de accu van het net laadt, kijkt een snelle regeling elke
30 s **per fase** hoeveel ruimte er is:

    vrij(fase) = zekering (25 A) - marge (2 A) - (stroom op die fase - eigen deel van de accu)

De krapste fase waar de Victron op laadt (`victron_phases`, bv. `1` of `1,2,3`) bepaalt de
laadstroom. Zet iemand op één fase de oven aan, dan krijgt de accu op die fase minder. Zon die
teruglevert telt mee als ruimte; valt de zon weg, dan regelt de Zappi terug en verlaagt de regelaar
direct de laadstroom. Daarbij:
- stappen van `dvcc_step_a` (standaard 10 A);
- direct omlaag; omhoog pas na 2 minuten ruimte, dan met de helft van het verschil;
- in een goedkoop laad-kwartier mag hij tot DVCC max als de fases dat toelaten (sneller vol, zelfde prijs);
- minder ruimte dan de minimale laadstroom: 0 A (dan laadt de accu niet);
- regelt de Zappi zichzelf terug (Fast, maar minder dan `zappi_max_w * 0,85`), dan telt het tekort
  per fase als bezet. De auto gaat voor en de accu neemt die ruimte niet in.

Zonder fasesensoren in HA leest Energymix het netvermogen per fase en het accuvermogen rechtstreeks
van de Victron GX via MQTT (`N/<portal>/system/0/Ac/Grid/L1..L3/Power`), en het aantal fases van de
Multi's (`victron_phases: auto`). Je kunt ook eigen sensoren kiezen onder Instellingen → Net (`grid_l1_entity` t/m `grid_l3_entity`, in W,
kW of A, positief = afname). Zonder fasesensoren neemt de regelaar aan dat het verbruik gelijk over de
fases verdeeld is. Dat is minder veilig, dus stel ze in voordat je `dvcc` live zet.

**Seizoenpatroon.** Energymix vergelijkt de gemiddelde prijs van 11-16u met die van 0-6u over de
afgelopen week. Is de middag goedkoper, dan is het een zomerpatroon; is de nacht goedkoper, een
winterpatroon. In het winterpatroon doet hij geen ochtend-eco uit de accu. De planning zelf volgt
altijd de echte prijzen.

## Victron-instellingen voor terugleveren

Voor `setpoint` moet in de GX bij ESS terugleveren toegestaan zijn (*Grid feed-in*, en
*Limit system feed-in* uit of hoog genoeg). Energymix zet bij terugleveren ook `DisableFeedIn` op 0 en
de ESS-state op 10.

## Instellingen

De meeste instellingen pas je aan onder **Instellingen** in het dashboard. Die worden bewaard in
`/data/settings.json` en gaan boven de add-on-configuratie. Tokens, MQTT en de lijst met auto's
staan alleen in de add-on-configuratie.
