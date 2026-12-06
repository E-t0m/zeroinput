# dirt_shift – Installationsanleitung
*v2.2*

## Überblick

`dirt_shift` verschiebt die Batterieentladung in die Viertelstunden mit der höchsten Netz-CO₂-Intensität und schreibt dazu die `timer.txt`, die zeroinput für die Entladesteuerung liest; optional schaltet es außerdem eine Wallbox. Es läuft periodisch (viertelstündlich per cron), nicht als Dauerdienst.

Voraussetzung ist eine funktionierende zeroinput-Installation mit aktiviertem Entladetimer und eine erreichbare volkszaehler.org-Installation mit der `data.json`-HTTP-API.

Die ausführliche Beschreibung der Funktionsweise steht in der [Spezifikation](dirt_shift_spec.md).

---

## Voraussetzungen

### Software

- Python 3 mit dem Modul `requests` (`pip3 install requests` oder `apt install python3-requests`)
- eine laufende zeroinput-Installation
- [volkszaehler.org](https://volkszaehler.org/) mit aktivierter `data.json`-API, erreichbar über `http://host:port/`

### zeroinput-seitig

In `zeroinput.conf` muss der Entladetimer aktiv sein:

```json
"discharge_timer": true,
"discharge_t_file": "timer.txt",
```

`dirt_shift` liest aus `zeroinput.conf` nur den Pfad `discharge_t_file` (relativ zur `zeroinput.conf` aufgelöst), `cell_count` und `discharge_timer` (nur für die Warnung „DISABLED timer"). Dadurch schreibt `dirt_shift` garantiert dieselbe Datei, die zeroinput liest. `zeroinput.conf` wird dabei nur gelesen, nie verändert. Alle `dirt_shift`-eigenen Parameter leben ausschließlich in `dirt_shift.conf`.

---

## Installation

### 1. Konfiguration anlegen

`dirt_shift` liegt im Unterordner `dirt_shift` der zeroinput-Installation. Die eigene Konfiguration entsteht aus der Starter-Datei:

```bash
cd /opt/zeroinput/dirt_shift
sudo -u vzlogger cp dirt_shift.conf.starter dirt_shift.conf
```

`dirt_shift.conf` und die zur Laufzeit geschriebenen Dateien (Caches, Wallbox-Merker, `pv_forecast.json`) stehen in der `.gitignore`; eine Aktualisierung per `git pull` lässt sie unberührt.

Der Standardpfad zur übergeordneten `zeroinput.conf` ist `../zeroinput.conf` und passt damit zu dieser Ordnerstruktur. Liegt `dirt_shift` woanders, ist der Schlüssel `zeroinput_conf` in `dirt_shift.conf` entsprechend anzupassen.

### 2. dirt_shift.conf anpassen

Die aus der Starter-Datei erstellte `dirt_shift.conf` enthält Platzhalter, die ersetzt werden müssen:

```json
"zeroinput_conf": "../zeroinput.conf",
"vz_host_port": "192.168.1.10:8080",
"vz_chans": {
    "Inverter": "<UUID>",
    "Import":   "<UUID>",
    "Auto":     "<UUID>",
    "PV":       "<UUID>",
    "Vbat":     "<UUID>"
}
```

- `vz_host_port` — Host und Port von volkszaehler.org (`data.json`-API)
- `vz_chans` — die Kanal-UUIDs der eigenen Anlage
- `battery_capacity_wh` — die nutzbare Akkukapazität in Wh (ein grober Wert genügt); mit ihr simuliert der Entladeplan, wann der Akku voll wird, außerdem nutzen sie Precharge, Füllstandsanzeige und die Warnung bei negativem Inhalt

Die übrigen Schlüssel (`limit_discharge_rate`, `latitude`/`longitude`, `average_days`, `day_weights_pct`, die Wirkungsgrade, `max_days_empty_battery`) haben brauchbare Vorgabewerte und können zunächst unverändert bleiben.

- Der Standort (`latitude`/`longitude`, Standard ~Mitte Deutschland) steuert das Klarhimmel-Modell und die Strahlungsprognose.
- `day_weights_pct` gewichtet einzelne Tage des Mittels stärker (chronologisch, Index −1 = gestern, Index 0 = gleicher Wochentag der Vorwoche); die Länge muss `average_days` entsprechen, sonst wird gleich gewichtet.

**Entladeplan.** Bei jedem Lauf verteilt `dirt_shift` den Akkuinhalt auf die Viertelstunden der nächsten 24 Stunden, die dreckigste zuerst. Eine Simulation des Akkuinhalts sorgt dafür, dass keine spätere geplante Viertelstunde leer ausgeht, und erkennt, wann der erwartete PV-Überschuss den Akku ohnehin füllt: Was er sonst abregeln würde, wird vorher ausgegeben. Einen Zeitraum muss man deshalb nicht einstellen — im Sommer reicht der Akku oft für die ganze Nacht, im Winter geht er nur in die dreckigsten Viertelstunden. Die laufende Viertelstunde wird dann **gestoppt** (nichts geplant), **freigegeben** (geplant, keine dreckigere geplante Viertelstunde voraus) oder **gedeckelt**. Der Deckel besteht aus zwei gleichzeitig geltenden Limits: einem Leistungs-Deckel `limit_discharge_rate` (Watt) in `dirt_shift.conf` — anlagenspezifisch, an die eigene gewöhnliche Spitzenlast anzupassen; sehr hoch gesetzt wirkt er praktisch nicht — und einem Energiebudget aus dem Plan, das keinen eigenen Konfigurationseintrag braucht. Der Watt-Deckel allein ließe eine dauerhaft anliegende, aber unterhalb der Schwelle bleibende Last unbegrenzt durch; das Wh-Budget allein ließe eine kurze Lastspitze noch durch, bevor es aufgebraucht ist. Details stehen in der [Spezifikation](dirt_shift_spec.md), Abschnitte „Entladeplan" und „Modus der laufenden Viertelstunde".

**`precharge_enabled` (Standard `false`, optional):** Mit `false` geht PV immer zuerst ins Haus (`pvpt` garantiert). Mit `true` kann `dirt_shift` PV, die sonst per `pvpt` ins Haus ginge, gezielt in den Akku lenken; das Haus bezieht diesen Anteil dann aus dem Netz — die einzige Ausnahme von der `pvpt`-Garantie. Der Tausch: sauberer Netzbezug in der laufenden Viertelstunde gegen mehr Ladung für eine dreckige Viertelstunde später, bezahlt mit dem Rundlaufverlust. Umgelenkt wird nur für Viertelstunden, die der Entladeplan mit dem vorhandenen Akkuinhalt nicht bedienen kann, nur aus Viertelstunden, die um mindestens den Rundlaufverlust × `round_trip_margin` sauberer sind, die saubersten zuerst, und nie mehr, als bis dahin im Akku Platz hat: Würde der Akku bis zur dreckigen Viertelstunde ohnehin durch einen PV-Überschuss voll, lenkt Precharge nichts um. An Sonnentagen, an denen der Plan alles bedient, greift Precharge deshalb nicht, typischerweise dagegen an Tagen mit sauberem Netz, aber wenig eigenem PV-Überschuss. Es zählen nur echte Netzdaten, im Notmodus ist Precharge aus. Setzt `battery_capacity_wh` (nutzbare Kapazität in Wh) voraus.

**`round_trip_margin` (Standard `1.5`):** Stellschraube zwischen Kosten und Sauberkeit für Precharge. Precharge kostet den Rundlaufverlust des Akkuumwegs (aus `PV_to_bat_efficiency` und `bat_to_AC_efficiency`) als zusätzlichen Netzbezug; die Viertelstunde, für die geladen wird, muss um mindestens diesen Verlust × `round_trip_margin` dreckiger sein als die, in der geladen wird. `1.0` = so sauber wie möglich (mehr Netzbezug, mehr Ladezyklen), größere Werte = sparsamer, ein sehr großer Wert schaltet Precharge praktisch ab. Werte unter `1.0` gelten als `1.0`. Wirkt nicht auf den Entladeplan — dort verschiebt `dirt_shift` nur bereits gespeicherte Energie, ohne zusätzlichen Rundlauf. Details und Formeln stehen in der [Spezifikation](dirt_shift_spec.md), Abschnitt „Precharge".

**Netzdaten.** `dirt_shift` bezieht reale Prognosen für heute **und morgen** und bildet daraus je Viertelstunde einen Dreckigkeitswert über das rollierende 24-Stunden-Fenster. Erste Quelle ist die **Stromampel von Energy-Charts** (Fraunhofer ISE, Lizenz CC BY 4.0) mit Viertelstundenwerten, daneben führt `dirt_shift` ständig **SMARD** (Bundesnetzagentur) mit Stundenwerten; beide sind kostenlos und ohne Anmeldung. Wo die Stromampel nichts hat — bei einem Ausfall, sobald ihre zwischengespeicherten Werte enden, oder wenn SMARD den Folgetag früher bringt —, füllt SMARD auf, umgerechnet auf die Skala der Stromampel (die alle Erneuerbaren zählt, SMARD nur Wind und Solar), so dass am Übergang kein Sprung entsteht. Deckt keine der beiden Quellen, frisch oder aus dem Cache, das Fenster ab, schaltet `dirt_shift` in einen **Notmodus**, der die Dreckigkeit aus der Wetterprognose (Solar plus Wind über Open-Meteo) und einem festen Profil der bundesweiten Netzlast modelliert — deutlich gekennzeichnet, nie mit echten Daten verwechselt. Erst wenn auch das Wetter nicht abrufbar ist, hinterlässt `dirt_shift` einen „Alles-erlaubt"-Timer. Optional kann `vz_dirtiness_uuid` (eine vorher in volkszaehler.org angelegte Kanal-UUID) gesetzt werden, damit `dirt_shift` den Dreckigkeitswert jeder Viertelstunde per HTTP-POST in volkszaehler.org protokolliert (leer = deaktiviert).

Die Strahlungsprognose (Open-Meteo, `shortwave_radiation`, kostenlos, ohne Anmeldung) skaliert die empirische PV-Referenzkurve auf das tatsächliche Tageswetter (heute und morgen, kein API-Key nötig). Im selben Aufruf wird `wind_speed_100m` mitgeholt und gecacht, das nur der Notmodus braucht — so entsteht kein zusätzlicher Netzabruf.

### 3. basic_load-Formel an die eigene Anlage anpassen

`basic_load` ist der tatsächliche Hausverbrauch. Die Standardformel in `get_average` lautet:

```python
hours['basic_load'][i] = (hours['Import'][i] + abs(hours['Inverter'][i])
                     - hours['Auto'][i])
```

Diese Formel bildet eine bestimmte Anlagenkonfiguration ab und muss an die eigene Anlage angepasst werden. Abgezogen werden nur planbare Lasten, die nicht aus dem Akku gedeckt werden sollen (das Auto wird gezielt geladen, unabhängig vom Entladeplan); bedarfsgetriebene Lasten (z. B. eine Klimaanlage) bleiben im Verbrauch. Nicht vorhandene Kanäle werden weggelassen, zusätzliche ergänzt:

- ohne separat erfasste Wallbox entfällt der `Auto`-Term
- ein weiterer gesondert erfasster Verbraucher (etwa ein PV-Akku-Lader) käme als zusätzlicher Abzugsterm hinzu

Maßgeblich ist, dass `basic_load` am Ende den tatsächlich zu deckenden Hausverbrauch ergibt. Wird ein Kanal aus der Formel entfernt, kann er auch aus `vz_chans` gestrichen werden.

**Wichtig zur Wallbox:** Weil `Auto` bewusst aus `basic_load` ausgeklammert ist, sieht `dirt_shift` eine Wallbox-Ladung nicht direkt. Der Schutz davor, dass eine Wallbox-Spitze den Akku statt des Netzes belastet, kommt stattdessen aus dem Entladeplan selbst — siehe „Modus der laufenden Viertelstunde" in der Spec (gestoppt oder gedeckelt, außer in Viertelstunden, für die keine dreckigere geplante voraus liegt).

**Optional: aktive Wallbox-Steuerung (`wallbox_enabled`, Standard `false`).** Unabhängig von der passiven Ausklammerung oben kann `dirt_shift` das Relais einer Wallbox über ein Tasmota-Gerät aktiv schalten — eingeschaltet, sobald **eine** von drei Bedingungen zutrifft: zwei konfigurierbare Sauberkeits-Schwellen (`wallbox_cleanest_pct` — die Viertelstunde muss zu den saubersten so viel Prozent des rollierenden 24-Stunden-Fensters gehören — und `wallbox_absolute_max` als absolute Obergrenze) — der Batteriemodus spielt dabei keine Rolle; läuft die Wallbox, gibt der Akku nur die geplante Energie der Viertelstunde ab, über die Energie-Bedingung dazu die freie Energie, sodass das Auto sonst aus dem Netz lädt, **oder** freie Akkuenergie, die keine geplante Viertelstunde braucht (aus einem Plan ohne erwarteten PV-Überschuss), **oder** ein voller Akku (die Batteriespannung ist über die letzten 15 Minuten nicht unter 3,375 V/Zelle gefallen, bei 16S also 54,0 V — dann geht sonst verschenkter PV-Überschuss ins Auto). Abgeschaltet wird erst, wenn **alle drei** gleichzeitig wegfallen. Die Energie- und die Spannungs-Bedingung haben je eine Hysterese: Sie fordern zum Einschalten mehr als zum Halten, damit die Wallbox-Last die Bedingung nicht sofort selbst wieder aufhebt und die Wallbox im Viertelstundentakt flattert. Die Energie-Bedingung verlangt dazu den doppelten Puffer (zwei statt einer Viertelstunde Wallbox-Bezug), die Spannungs-Bedingung hält bis 3,35 V/Zelle und gilt nur, solange die gemessene PV den Hausverbrauch übersteigt — ohne Überschuss gibt es nichts, was sonst verloren ginge. Alle diese Schwellen sind benannte Konstanten im Code, keine Konfiguration; die Spannungswerte skalieren über `cell_count` mit. Ausgeschaltet wird dabei nur, was `dirt_shift` selbst eingeschaltet hat (manuelle Aktivierung bleibt unangetastet, egal wie dreckig oder energiearm es wird, siehe Spec-Abschnitt „Wallbox"). Einmal eingeschaltet, bleibt die Wallbox mindestens `wallbox_min_slots` Viertelstunden an (Standard 2 = 30 Minuten, 1 = keine Mindestdauer), damit sie an einer Schwelle nicht jede Viertelstunde schaltet. Details, inklusive der Retry-/Verifikationslogik beim Schalten, stehen in der [Spezifikation](dirt_shift_spec.md).

### 4. Trockenlauf zur Prüfung

Vor der Aktivierung empfiehlt sich ein Lauf ohne Schreiben der Timer-Datei:

```bash
cd /opt/zeroinput/dirt_shift
# disable_zeroinput_timer in dirt_shift.conf vorübergehend auf true setzen
python3 dirt_shift.py -v -w
```

`disable_zeroinput_timer` betrifft nur die Timer-Datei: Bei `wallbox_enabled: true` schaltet auch dieser Lauf das Wallbox-Relais. Soll der Probelauf nichts schalten, zusätzlich `wallbox_enabled` vorübergehend auf `false` setzen.

Die ausführliche Ausgabe (`-v`) zeigt die Datenquellen, den Akkuinhalt, die stündliche Übersichtstabelle, den Entladeplan (geplante Energie, Zahl der Viertelstunden, bis zu welchem `dirt%`-Wert er reicht, ungedeckter Bedarf, freie Energie) und für die laufende Viertelstunde `dirt%`, Bedarf, geplante Energie und den gewählten Entlademodus:

```
content 3890 Wh (78%)   plan 3412 Wh in 38 slots down to dirt% 61, unserved 2210 Wh, spare 0 Wh
now: dirt% 15   demand 120 Wh   planned 0 Wh   =>  mode: STOP
```

`-w` zeigt die Wallbox-Steuerung: vier Zeilen, die jeweils mit ihrem Ergebnis beginnen — die drei Pfade einzeln und darunter deren ODER-Verknüpfung mit der tatsächlichen Aktion:

```
wallbox: dirt_ok    True    dirt% 15 <= 50   rank 22% <= cleanest 30%
wallbox: energy_ok  False   spare without PV 0 - headroom 1000 = -1000 Wh (idle)
wallbox: voltage_ok False   min 52.1 V over 15 min (>=54.0 V, idle), PV 840 W vs load 612 W
wallbox: should_on  True    marker(before) True   action: none
```

`idle` bzw. `engaged` am Ende der Energie- und der Spannungszeile zeigt, welche der beiden Hysterese-Schwellen des jeweiligen Pfads gerade gilt — beide fordern zum Einschalten mehr als zum Halten; `marker(before)` ist der Besitzer-Merker vor diesem Lauf. Die stündliche Übersichtstabelle unter `-v` zeigt PV-Referenzkurve, Strahlungsprognose, Klarhimmel-Index, erwartete PV, `basic_load`, Bilanz, Dreckigkeit der vier Viertelstunden und geplante Energie je Stunde; danach folgen die geschriebenen Timer-Zeilen. `-debug` zeigt zusätzlich die Rohdaten (Abfragen je Tag, Stundenwerte, Netzdaten-Listen, Pfad der Timer-Datei). Die Tabelle läuft **chronologisch ab der aktuellen Stunde** (erste Zeile) und über Mitternacht hinweg in den Folgetag. Sie ist also kein Kalendertag, sondern das rollierende 24-Stunden-Fenster, in dem alle Berechnungen vorwärts lesen — ab dem Sprung von `23` auf `0` sind die Zeilen Prognose für morgen. Mit `-avgnew` werden alle Caches (7-Tage-Mittel, PV-Kurve, Strahlungsprognose, Netzdaten) verworfen und neu abgefragt.

Ein vollständiger Lauf mit `-v -w -g`: [Konsolenausgabe](../en/dirt_shift_console_output.md) (englisch). Die einzelnen Zeilen erklärt die [Spezifikation](dirt_shift_spec.md).

Stimmen die Werte plausibel (Plan in den dreckigen Viertelstunden, Akkuinhalt im erwarteten Bereich), kann `disable_zeroinput_timer` wieder auf `false` gesetzt werden.

### 5. Cron-Eintrag

`dirt_shift` soll viertelstündlich laufen, und zwar **zu** den Viertelstunden-Marken (`0,15,30,45`), nicht kurz davor:

```bash
sudo crontab -u vzlogger -e
```

```cron
0,15,30,45 * * * * cd /opt/zeroinput/dirt_shift && /usr/bin/python3 dirt_shift.py >/dev/null 2>&1
```

**Warum genau diese Minuten und nicht z. B. `59,14,29,44`:** `dirt_shift` rundet den aktuellen Slot beim Schreiben der Timer-Zeile immer nach **unten** auf den laufenden Slot (`now.minute // SLOT_MINUTES * SLOT_MINUTES`). Ein Lauf eine Minute vor der Marke liegt noch im **alten** Slot und schreibt dessen (veraltete) Policy — der neue Slot bekäme seinen korrekten Eintrag dann erst 14 Minuten nach seinem eigentlichen Beginn. Mit `0,15,30,45` beginnt jeder Lauf exakt am Slot-Anfang, die Verzögerung schrumpft auf reinen Cron-Dispatch-Jitter (Sekunden). Die Slot-Länge steht als Konstante `SLOT_MINUTES` (Standard 15) im Code und bestimmt zugleich das Energiebudget je Slot, die Wallbox-Marge und das Spannungsfenster; wird sie geändert, muss der Cron-Eintrag entsprechend mitgeändert werden.

Bei jedem Lauf wird der frische Energieinhalt abgefragt und die `timer.txt` mit dem aktuellen Slot plus einer 30-Minuten-Ausfallsicherung neu geschrieben, jeweils mit dem echten Kalenderdatum. Die übrigen Caches (7-Tage-Mittel, PV-Kurve, Strahlungsprognose, Netzdaten) werden intern jeweils stündlich bedient und nur bei Bedarf neu geholt — die viertelstündlichen Läufe belasten volkszaehler.org, Open-Meteo, Energy-Charts und SMARD also gering.

---

## Betrieb

### Kommandozeilenoptionen

- `-v` — ausführliche Konsolenausgabe mit stündlicher Übersichtstabelle und Timer-Zeilen
- `-w` — Ausgabe zur Wallbox (allein oder zusammen mit `-v`)
- `-g` — Grafik der Netzdreckigkeit über die 96 Viertelstunden des Fensters, `▁▄■▀▔` echte Daten mit 1,25 Punkten Auflösung, `□` Ersatzwerte je 5er-Zeile, `=` auf der Achse Wallbox-Zeiten
- `-html` — HTML-Kopf/-Fuß um die Ausgabe (für die Einbindung in eine Weboberfläche)
- `-debug` — zusätzlich die Rohdaten (schließt `-v` und `-w` ein)
- `-avgnew` — erzwingt eine frische Abfrage aller Caches (7-Tage-Mittel, PV-Kurve, Strahlungsprognose, Netzdaten)
- `-h` — Kurzhilfe mit Versionsnummer; mit `-v` nennt außerdem die letzte Ausgabezeile die Version (`dirt_shift 2.2 done.`)

### Zusammenspiel mit zeroinput

`dirt_shift` schreibt die `timer.txt` und schaltet gegebenenfalls die Wallbox. Die eigentliche Umsetzung — Entladegrenze, PV-Durchleitung, Stufenverteilung — macht zeroinput. Die direkte PV-Durchleitung (`pvpt`) wird in jeder Timer-Zeile mit `ac 100%` garantiert; `dirt_shift` begrenzt ausschließlich die Batterieentladung.

### Nebenausgabe: pv_forecast.json

Einmal täglich schreibt `dirt_shift` zusätzlich `pv_forecast.json` neben `dirt_shift.py` — fester Dateiname, nicht konfigurierbar, immer aktiv, kein Bezug zur eigentlichen Steuerung. Sie enthält die für den ganzen Kalendertag summierte PV-Ertragsprognose:

```json
{"datum": "2026-09-29", "pv_forecast_kwh": 23.4}
```

Gedacht als Nebenausgabe für das Projekt [Ortsnetz-Auslastung](https://github.com/thomaslehmann1234/datenerfassung-ortsnetz-auslastung), dessen API-Feld `pv_forecast_kwh` genau diesen Wert erwartet — ein dafür vorgesehenes vzlogger-Cron-Skript soll die Datei einlesen und den Wert zusammen mit den Netzspannungsmessungen übertragen. `dirt_shift` selbst tut nichts mit dieser Datei außer sie zu schreiben.

### Fehlerverhalten

Fehlt der **Akkuenergieinhalt** (volkszaehler.org-Lücke bei der Spannung), lässt sich die Batterie nicht steuern — sie wird freigegeben (Frei-Timer). Die **Wallbox-Steuerung läuft trotzdem weiter**: Ihre drei Pfade sind redundant, ein fehlender Wert lässt nur seinen eigenen Pfad entfallen (ohne Inhalt der Energie-Pfad, ohne Spannungsmessung der Spannungs-Pfad), die übrigen entscheiden normal. Nur wenn **alle** Wallbox-Pfade mangels Daten nicht entscheidbar sind, bleibt das Relais unverändert (kein Ein- oder Ausschalten). Ebenso bei fehlenden Netzdaten: Dort speist der Notmodus den Plan, und der ganze Lauf inklusive Wallbox läuft normal. Ist **volkszaehler.org nicht erreichbar**, arbeitet `dirt_shift` mit den gecachten Verbrauchsmittelwerten und der gecachten PV-Kurve weiter; da dann auch der Akkuinhalt fehlt, wird die Batterie freigegeben, und die Wallbox läuft über den Sauberkeits-Pfad weiter. Jeder folgende Lauf versucht den Abruf erneut.

Nur bei einem wirklich harten Fehler (volkszaehler.org liefert keine vollständigen Tage für die Mittelung, volkszaehler.org nicht erreichbar und keine gecachten Mittelwerte, oder weder Netzdaten noch das Wetter-Modell verfügbar) bricht `dirt_shift` ab, schreibt aber zuvor — sofern der Timer-Pfad bekannt ist und `disable_zeroinput_timer` auf `false` steht — eine „Alles-erlaubt"-Zeile mit dem aktuellen Datum, damit zeroinput nicht durch eine veraltete Begrenzung blockiert wird; das Wallbox-Relais bleibt dabei unangetastet:

```
2026-07-09 00:00:00 100 100 -1
```

Da die Zeile ein echtes Kalenderdatum trägt, bleibt der freie Zustand automatisch dauerhaft bestehen, sobald der Tag vorbei ist — zeroinputs Timer-Parser übernimmt beim Durchlaufen aller bereits vergangenen Zeilen zuletzt genau diese, ohne dass die Datei erneut geschrieben werden müsste.

Ist nicht einmal die `zeroinput.conf` lesbar (Timer-Pfad unbekannt), bleibt nur der Abbruch mit Fehlermeldung. In beiden Fällen schreibt cron nichts ins Log, solange `>/dev/null 2>&1` gesetzt ist — zur Fehlersuche diese Umleitung vorübergehend entfernen oder `dirt_shift.py -v` von Hand starten.

---

## Fehlerbehebung

**Die timer.txt wird nicht geschrieben.** Prüfen, ob `disable_zeroinput_timer` auf `false` steht und der aus `zeroinput.conf` gelesene `discharge_t_file`-Pfad beschreibbar ist. Ein Handlauf mit `-debug` zeigt den aufgelösten Pfad (`timer file: …`).

**„cannot read zeroinput.conf".** Der Pfad in `zeroinput_conf` stimmt nicht. Er wird relativ zum Verzeichnis von `dirt_shift.py` aufgelöst.

**„no complete days returned by volkszaehler.org".** volkszaehler.org hat für den abgefragten Zeitraum keine vollständigen Tage. Erst nach einigen Betriebstagen liefert die Mittelung sinnvolle Werte. Bis dahin greift der Frei-Timer-Fallback.

**„volkszaehler.org consumption query failed" / „keeping cached averages".** volkszaehler.org ist nicht erreichbar oder antwortet nicht verwertbar. `dirt_shift` arbeitet mit den gecachten Werten weiter und gibt die Batterie frei. Prüfen, ob volkszaehler.org läuft und `vz_host_port` stimmt. Steht statt dessen „volkszaehler.org unreachable and no cached averages", gab es noch nie einen erfolgreichen Abruf; dann schreibt `dirt_shift` einen Freigabe-Timer und bricht ab.

**„SMARD load forecast for ... unavailable — using profile from ...".** Kein Fehler: SMARD veröffentlicht Erzeugungs- und Verbrauchsprognose unabhängig, und die Verbrauchsprognose hinkt oft einen Tag hinterher. `dirt_shift` verwendet dann das Lastprofil des zuletzt verfügbaren Tages, damit die Dreckigkeit überhaupt berechnet werden kann — die Erzeugungskurve, die den Tagesgang bestimmt, ist ja aktuell.

**„Energy-Charts signal fetch failed" / „Energy-Charts signal is a substitute" / „Energy-Charts refresh failed — using cached data as far as it reaches".** Die Stromampel ist nicht erreichbar oder liefert nur aus historischen Daten geschätzte Werte; `dirt_shift` nutzt ihre zwischengespeicherten Werte weiter und danach umgerechnetes SMARD. Die Zeile `grid data: ...` zeigt, bis wann welche Quelle gilt; in der Stundentabelle sind umgerechnete Werte mit `~` markiert. Kein Eingriff nötig.

**„no grid data for the window from Energy-Charts or SMARD, fresh or cached".** Keine der beiden Quellen deckt das Fenster ab, auch nicht aus dem Cache; `dirt_shift` geht in den Notmodus.

**Notmodus-Meldung „grid data unavailable (Energy-Charts, SMARD) — MODELLED emergency data".** Beide Quellen schlagen fehl und kein Cache deckt das Fenster ab; `dirt_shift` arbeitet ersatzweise mit einer aus dem Wetter modellierten Dreckigkeit. Das ist eine begründete Schätzung, keine echten Netzdaten — die Nachtwerte sollten nicht überbewertet werden. Sobald eine Quelle wieder liefert, greift automatisch der Normalbetrieb. Bricht `dirt_shift` ganz mit „grid data unavailable" ab, ist zusätzlich das Wetter nicht abrufbar; dann läuft zeroinput über den „Alles-erlaubt"-Timer uneingeschränkt weiter. Netzwerkverbindung sowie Erreichbarkeit von Energy-Charts, SMARD und Open-Meteo prüfen.

**Akku entlädt nicht, wann erwartet.** Mit `-v` zeigt die stündliche Übersichtstabelle je Stunde die `dirt%`-Werte der vier Viertelstunden und in der Spalte `plan` die zugeteilte Energie. Der Plan wird bei jedem Lauf über die 24 Stunden ab der laufenden Viertelstunde neu berechnet, nicht über den Kalendertag; eine Viertelstunde kann deshalb im Lauf des Tages Energie bekommen oder verlieren, ohne dass sich die Netzdaten geändert haben — das Fenster wandert weiter, und neue Daten für morgen kommen hinzu. `STOP` in einer Viertelstunde mit Bedarf heißt: Der Akku reicht nicht für alles, und dreckigere Viertelstunden kommen noch (`plan ... down to dirt% X` in der `-v`-Ausgabe nennt, bis wohin er reicht). Wird dagegen schon vormittags frei entladen, erwartet die Simulation einen PV-Überschuss, der den Akku ohnehin füllt; was sonst abgeregelt würde, wird vorher ausgegeben. Weicht das deutlich von der Erwartung ab, liegt es meist an einer unpassenden `basic_load`-Formel (Schritt 3), einer zu groß oder zu klein angegebenen `battery_capacity_wh` oder einer Strahlungsprognose, die nicht zum tatsächlichen Wetter passt (`-v`-Tabelle, Spalte `clr%`). `-avgnew` erzwingt eine sofortige Neuabfrage aller Daten.

**Wallbox schaltet nicht wie erwartet.** Ein Handlauf mit `-w` zeigt die drei Pfade einzeln (`dirt_ok`, `energy_ok`, `voltage_ok`); eingeschaltet wird, sobald **einer** davon `True` ist, abgeschaltet erst, wenn **alle drei** `False` sind und die Mindestdauer `wallbox_min_slots` abgelaufen ist (`action: held on, minimum 2 slots (1 left)`). Häufige Ursachen: `dirt_ok` bleibt `False`, obwohl `dirt%` niedrig aussieht — maßgeblich ist nicht der Absolutwert allein, sondern der **Rang** im Fenster (`rank`): Auch eine für sich saubere Viertelstunde fällt durch, wenn andere Viertelstunden des Fensters noch sauberer sind; gezählt werden nur Viertelstunden mit echten Daten, keine Ersatzwerte. Oder `action: none` trotz passendem `should_on` — dann steht das Relais bereits im gewünschten Zustand. Wird gar nicht abgeschaltet, obwohl alle drei Pfade `False` sind, ist `marker(before)` `False`: `dirt_shift` schaltet grundsätzlich nur ab, was es selbst eingeschaltet hat.

**Warnung „battery content came out … below empty".** Der rekonstruierte Energieinhalt ist deutlich negativ geworden (unter −5 % der `battery_capacity_wh`), was physikalisch unmöglich ist: Seit dem letzten Leerzustand wurde mehr Entladung als Ladung gezählt. Die Meldung rechnet dieselbe Kanalbilanz zusätzlich **ganz ohne** jeden Wirkungsgrad und unterscheidet danach zwei Fälle:

- **„Efficiency settings cannot explain this … check the inverters."** Selbst ohne jeden angenommenen Umwandlungsverlust bleibt die Bilanz negativ — das kann keine Wirkungsgrad-Einstellung erklären, da Wirkungsgrade den Inhalt nur nach unten drücken können, nie nach oben. Die Kanaldaten selbst sind dann falsch: typischerweise ein Wechselrichter, der Leistung *anfordert*, aber nicht *liefert* — nach einem ausgelösten FI/RCD, einer durchgebrannten Sicherung oder einem defekten Gerät loggt der Inverter-Kanal eine Entladung, die real nie floss.
- **„… PV_to_bat_efficiency / bat_to_AC_efficiency may be set lower than this installation's real losses …"** Ohne Wirkungsgrad wäre die Bilanz plausibel — die konfigurierten Prozentsätze könnten schlicht zu niedrig (zu pessimistisch) für die reale Anlage sein. Gegen einen echten Leer-zu-Leer-Zyklus prüfen und ggf. anheben. Ein Wechselrichter-Fehler bleibt daneben möglich, die Meldung nennt ihn deshalb als Alternative.

In beiden Fällen macht zusätzlich ein zu weit zurückliegender Leer-Anker (kein echter Leerzustand seit vielen Tagen) den Effekt größer, weil sich der Fehler über eine längere Integration stärker aufsummiert. Die Regelung läuft derweil weiter (bei negativem Inhalt plant `dirt_shift` keine Entladung → Batterie geschont); nach dem nächsten echten Leerzustand kalibriert sich der Inhalt von selbst.

**Meldung „DISABLED timer: discharge_timer is disabled in zeroinput.conf".** `dirt_shift` hat die Timer-Zeile wie gewohnt geschrieben, aber in `zeroinput.conf` steht `discharge_timer` auf deaktiviert — zeroinput liest die Datei dann zwar, wendet sie aber nicht an, die Batterie-Entscheidungen von `dirt_shift` bleiben ohne Wirkung. Die Wallbox wird weiter geschaltet, allerdings ohne den Akkuschutz auf der Batterieseite (siehe Spec, „Wallbox ohne wirksamen Timer"). Meist eine bewusste Einstellung (z. B. während Wartungsarbeiten) oder ein Rest aus der Ersteinrichtung. In der Weboberfläche im Timer-Tab erscheint derselbe Hinweis. Abhilfe: `discharge_timer` in `zeroinput.conf` aktivieren.
