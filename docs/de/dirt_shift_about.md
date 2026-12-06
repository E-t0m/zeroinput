# dirt_shift — Kurzübersicht
*v2.2*

## Zweck

`dirt_shift` verschiebt die Entladung eines PV-Heimspeichers gezielt in die Viertelstunden mit
der höchsten CO₂-Intensität des Netzes. Der deutsche Strommix ist abends, nachts und früh morgens
ungünstig (wenig PV, hohe Last, fossile Spitzen) und tagsüber sauber. Wer wählen kann, *wann*
die Batterie statt des Netzes den Verbrauch deckt, spart in den dreckigsten Viertelstunden am meisten
Emissionen. `dirt_shift` lenkt den verfügbaren Akkuinhalt daher in genau diese Viertelstunden.

Die Batterie steuert das Programm nicht selbst: Es schreibt viertelstündlich eine
`timer.txt`, die **zeroinput** ausliest und umsetzt. Die PV-Durchleitung ins Haus bleibt dabei
grundsätzlich unangetastet — begrenzt wird nur die Batterieentladung. Direkt schaltet
`dirt_shift` nur die optionale Wallbox.

## Datengrundlage

Bei jedem Lauf werden zusammengeführt: der **Hausverbrauch** (7-Tage-Mittel aus
[volkszaehler.org](https://volkszaehler.org/)), der aktuelle **Akkuinhalt** (aus Lade-/Entladeenergie seit dem letzten
anhaltenden Leerzustand rekonstruiert, gegen kurze Spannungsausreißer und Sensorfehler
abgesichert), die **PV-Prognose** (empirische Anlagenkurve, skaliert mit der
Strahlungsvorhersage von [Open-Meteo](https://open-meteo.com/)) und die **Netz-CO₂-Intensität** (Anteil der Erneuerbaren
an der Last aus der [Stromampel von Energy-Charts](https://www.energy-charts.info/) (Fraunhofer ISE, CC BY 4.0), daneben ständig die Day-Ahead-Prognose von [SMARD](https://www.smard.de/) (Bundesnetzagentur)).
Fehlende Daten werden mehrstufig abgefedert: Fällt die Stromampel aus, gelten ihre
zwischengespeicherten Werte weiter, danach füllt SMARD auf, umgerechnet auf die Skala der
Stromampel, so dass kein Sprung entsteht; fehlt bei SMARD die Verbrauchsprognose, dient das
Profil des letzten verfügbaren Tages als Ersatz. Deckt keine Quelle das Fenster ab, modelliert ein **Notmodus**
aus Solar- und Windprognose (Open-Meteo) sowie einem festen bundesweiten Lastprofil einen
relativen Dreckigkeitsverlauf — deutlich gekennzeichnet, nie mit echten Daten verwechselt. Erst
wenn selbst das Wetter nicht abrufbar ist, hinterlässt `dirt_shift` einen „Alles-erlaubt"-Timer,
sodass zeroinput nie durch veraltete Grenzen blockiert wird. Ein rekonstruierter Akkuinhalt, der
physikalisch unmöglich unter „leer" fällt, löst unabhängig davon eine Warnung aus, die grob
zwischen einer defekten Komponente (z. B. einem Wechselrichter, der Leistung anfordert, aber
nicht liefert) und einer zu niedrig eingestellten Umwandlungseffizienz unterscheidet.

## Netzdreckigkeit je Viertelstunde

Aus dem Verhältnis erneuerbare Erzeugung zu Last entsteht je Viertelstunde ein Dreckigkeitswert,
über ein rollierendes 24-Stunden-Fenster ab der laufenden Viertelstunde. Die Stromampel von
Energy-Charts liefert Viertelstundenwerte, SMARD Stundenwerte, die für ihre vier Viertelstunden gelten.

## Entladeplan

Bei jedem Lauf verteilt `dirt_shift` den Akkuinhalt auf die Viertelstunden mit Bedarf, die
dreckigste zuerst, dann die nächst-dreckige und so weiter. Eine Simulation des Akkuinhalts
prüft dabei, dass keine spätere geplante Viertelstunde leer ausgeht, und rechnet den erwarteten
PV-Überschuss ein: Was er beim Laden über die Kapazität hinaus abregeln würde, wird vorher
ausgegeben. Daraus ergibt sich der Zeitraum von selbst:

- **Akku reicht** (oft im Sommer) → er deckt alles bis zur nächsten Aufladung, es gibt nichts zu
  verteilen.
- **Akku reicht nicht** (oft im Winter) → er geht nur in die dreckigsten Viertelstunden; der Rest
  des Bedarfs läuft über das Netz.

Für die laufende Viertelstunde folgt daraus der Modus:

- **nichts geplant** → kein Entladen, damit der Inhalt für die dreckigeren Viertelstunden
  bereitsteht.
- **geplant, keine dreckigere geplante Viertelstunde voraus** → freie Entladung.
- **sonst** → gedeckelt auf die geplante Energie, mit einem Zuschlag, der mit der Dreckigkeit
  wächst.

Die Deckelung wirkt zweifach: als Leistungsgrenze (Watt) und als Energiebudget der Viertelstunde
aus dem Plan. So wird sowohl eine kurze Lastspitze als auch eine dauerhaft erhöhte Last ins Netz
gedrängt statt in den Akku.

## Ein Tag im Betrieb

<picture>
	<source media="(prefers-color-scheme: dark)" srcset="../screenshots/dirt_shift_day_dark.png">
	<img src="../screenshots/dirt_shift_day.png" alt="dirt_shift an einem Dezembertag">
</picture>

Ein Samstag im Dezember, aufgezeichnet in volkszaehler.org. Lila ist die Netzdreckigkeit (rechte Achse), rot der Netzbezug, gelb die PV-Leistung und grün die Einspeisung der Wechselrichter; PV und Einspeisung sind nach unten aufgetragen. Precharge war aktiv.

- **Vormittag, Dreckigkeit 84 bis 74 %:** Die Einspeisung folgt der PV-Leistung.
- **11 bis 14 Uhr, Dreckigkeit 71 bis 74 %:** Das sind die am wenigsten dreckigen Stunden des Tages. Die Einspeisung steht auf null (Precharge), die ganze PV-Leistung lädt den Akku, rund 2,6 kWh. Das Haus bezieht seinen Strom in dieser Zeit aus dem Netz.
- **14 bis 16 Uhr, Dreckigkeit steigt auf 86 %:** Die Einspeisung folgt wieder weitgehend der PV.
- **Ab 16 Uhr, Dreckigkeit 86 bis 87 %:** Das Netz ist am dreckigsten. Der Akku gibt ab, von 16:15 bis 16:45 mit voller Leistung (1,8 kW), danach begrenzt nach Plan. Die Viertelstunde ab 17:30 lag mit 86 % knapp unter den folgenden mit 87 %; der Akkuinhalt reichte nicht für alle, also ging er an die dreckigeren, und die Einspeisung setzt eine Viertelstunde aus. Ab etwa 18:30 läuft sie aus, gegen 20 Uhr ist der Akku leer.

Die im Akku gespeicherte Energie ersetzt damit Netzstrom in den dreckigsten Stunden des Tages statt in den am wenigsten dreckigen: Geladen wurde mittags bei 71 bis 74 %, abgegeben ab 16 Uhr bei 86 bis 87 %.

## Optionale Zusatzfunktionen

**Wallbox.** `dirt_shift` kann das Relais einer Wallbox über ein Tasmota-Gerät schalten, wenn
eine von drei — voneinander unabhängigen — Bedingungen zutrifft: die Viertelstunde gehört zu den
saubersten des Fensters, der Akku hat Energie übrig, die keine geplante Viertelstunde braucht,
oder der Akku ist voll und PV liefert gerade Überschuss.
Fehlt für einen Pfad die nötige Messung (z. B. der Akkuinhalt), fällt nur dieser Pfad weg, die
übrigen entscheiden weiter; nur wenn keiner der drei entscheidbar ist, bleibt das Relais
unverändert. Ein Auto muss ohnehin aus dem Netz geladen werden — der Zweck ist, die sauberste
Zeit dafür zu wählen. Solange die Wallbox lädt, gibt der Akku nur die geplante Energie ab,
bei übriger Energie auch diese; der übrige Ladestrom kommt aus dem Netz und braucht nicht den
Plan für die dreckigen Viertelstunden auf. Nur selbst eingeschaltete Relais werden auch wieder abgeschaltet;
eine manuelle Ladung bleibt unangetastet. Die Wallbox wird auch gesteuert, wenn der Timer
deaktiviert ist.

**Precharge.** Abschaltbar; ausgeschaltet geht PV immer zuerst ins Haus. Eingeschaltet kann PV in
sauberen Viertelstunden gezielt in den Akku statt ins Haus gelenkt werden; das Haus bezieht in
dieser Zeit aus dem Netz, damit später mehr Ladung für dreckige Viertelstunden bereitsteht, die der
Plan sonst nicht bedienen könnte. Das kostet den Rundlaufverlust und lohnt nur, solange der Akku
nicht ohnehin für alles reicht — also eher an windigen, trüben Tagen als an Sonnentagen. Die
Stellschraube `round_trip_margin` legt fest, wie deutlich der CO₂-Gewinn sein muss: nahe 1 so
sauber wie möglich, größer sparsamer. Precharge rechnet nur mit echten Netzdaten und ist im
Notmodus aus. Die Wechselrichter-Grenze steht in Watt; ist fast die ganze PV umzulenken,
schaltet zeroinput den Wechselrichter für die Viertelstunde ab.

## Betrieb

Aufruf viertelstündlich per cron. `-v` zeigt Akkustand, Plan, Modus und die stündliche
Übersichtstabelle mit den Viertelstundenwerten, `-w` die Wallbox, `-debug` zusätzlich die Rohdaten. Alle anlagenspezifischen Werte stehen in
`dirt_shift.conf`; geteilte Größen liest `dirt_shift` aus `zeroinput.conf`, ohne sie zu ändern.
Einmal täglich schreibt `dirt_shift` zusätzlich `pv_forecast.json` mit der PV-Tagesprognose in
kWh — eine reine Nebenausgabe für das Projekt
[Ortsnetz-Auslastung](https://github.com/thomaslehmann1234/datenerfassung-ortsnetz-auslastung),
ohne Rückwirkung auf die eigene Steuerung.
