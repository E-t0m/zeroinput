# dirt_shift – Funktionsspezifikation
*v2.2*

Diese Spezifikation beschreibt, **was** `dirt_shift` tut; sie gilt für die Version, die das Skript als `VERSION` führt. Die ausführliche Begründung einzelner Regeln steht im Docstring der jeweils genannten Funktion in `dirt_shift.py`.

## Zweck

`dirt_shift` verschiebt die Batterieentladung in die Viertelstunden mit der höchsten CO₂-Intensität des Netzes — abends, nachts und früh morgens, wenn kaum PV im Netz ist. Die CO₂-Intensität ist eine Eigenschaft des **Netzes**; die eigene Anlage (PV, Verbrauch, Akkuinhalt) bestimmt nur die verfügbare und benötigte Energiemenge.

Reicht der Akku für alles, was bis zur nächsten Aufladung ansteht, gibt es nichts zu verteilen. Reicht er nicht, geht er nur in die dreckigsten Viertelstunden.

Die Batterie steuert `dirt_shift` nicht selbst, sondern schreibt die `timer.txt`, die zeroinput für die Entladesteuerung liest. Nur die optionale Wallbox schaltet es direkt. Die direkte PV-Durchleitung ins Haus (`pvpt`) bleibt immer unangetastet — einzige Ausnahme ist der optionale Precharge-Pfad. Begrenzt wird ausschließlich die **Batterieentladung**.

---

## Datenquellen

- **[volkszaehler.org](https://volkszaehler.org/)** (HTTP-API, `vz_host_port`, Zeitlimit `VZ_TIMEOUT_S` = 30 s je Abfrage):
  - **basic_load** — Hausverbrauch je Stunde, `Import + |Inverter| − Auto`, als gewichtetes Mittel über `average_days` Tage (`get_average`, stündlich in `dirt_avg_cache.json`). Jeder Tag ist ein 24-Stunden-Abschnitt, der eine Stunde vor der aktuellen endet (`VZ_WINDOW_LAG_H`), weil volkszaehler.org die gerade abgeschlossene Stunde noch nicht liefert; gezählt werden nur vollständige Abschnitte. Gleiches gilt für die PV-Referenzkurve. Die Formel ist an die eigene Anlage anzupassen: abgezogen werden nur planbare Lasten, die nicht aus dem Akku gedeckt werden sollen (etwa eine gesondert erfasste Wallbox).
  - **Energieinhalt** — rekonstruiert aus PV- und Inverter-Energie seit dem letzten Leerzustand, mit `PV_to_bat_efficiency` und `bat_to_AC_efficiency` (`get_vz_bat_cap`, bei jedem Lauf frisch).
  - **PV-Erzeugung** — Grundlage der PV-Referenzkurve; der Mittelwert der letzten 15 Minuten (`recent_pv_power`) gilt im Plan für die laufende Viertelstunde und dient der Spannungs-Bedingung der Wallbox.
  - **Batteriespannung** (`Vbat`) — Leer-Anker des Energieinhalts und Spannungs-Bedingung der Wallbox.
- **Energy-Charts-Stromampel** (Fraunhofer ISE, Lizenz CC BY 4.0) — prognostizierter Anteil aller Erneuerbaren an der Last in Viertelstunden, erste Quelle der Netzdaten (`get_ampel_data`).
- **SMARD** (Bundesnetzagentur) — Day-Ahead-Prognosen für Wind+Solar-Erzeugung und Stromverbrauch in Stunden; füllt umgerechnet auf, wo die Stromampel nichts hat (`get_smard_data`).
- **Open-Meteo** — Strahlungs- und Windprognose (`shortwave_radiation`, `wind_speed_100m`) in einem Aufruf.

**Leer-Anker.** Als Nullpunkt der Integration zählt nur ein **anhaltender** Leerzustand: Spannung ≤ 3,0625 V/Zelle (49 V bei 16 Zellen, skaliert mit `cell_count`) für mindestens `EMPTY_MIN_DURATION_S` (120 s); ein kurzer Einbruch unter Last setzt keinen Anker (`_empty_anchor`). Spannungswerte unter `IMPLAUSIBLE_V_PER_CELL` (2,5 V/Zelle, 40 V bei 16S) sind physikalisch unmöglich und werden beim Einlesen verworfen. Beide Kanäle werden vorzeichenunabhängig verarbeitet (Betrag, Richtung fest).

**Warnung bei negativem Inhalt.** Fällt der Inhalt unter −`NEG_CONTENT_WARN_FRACTION` (5 %) der `battery_capacity_wh`, meldet `dirt_shift` das immer, auch ohne `-v`. `_neg_content_diagnosis` unterscheidet anhand derselben Bilanz ohne jeden Wirkungsgrad: Ist auch sie negativ, sind die Kanaldaten falsch (typisch: ein Wechselrichter, der Leistung anfordert, aber nicht liefert — ausgelöster FI, Sicherung, Defekt); sonst könnten die Wirkungsgrade zu niedrig eingestellt sein.

---

## CO₂-Intensitätsprofil

Aus der Netzprognose bildet `dirt_shift` je **Viertelstunde** das Verhältnis Erneuerbare/Last und daraus den **Dreckigkeitswert** `dirt% = (1 − Verhältnis) × 100` — negativ, wenn die Erneuerbaren die Last übersteigen. Alle Viertelstundenlisten sind nach der Viertelstunde des Tages indiziert (`slot_of_day`, 0–95).

**Zwei Kurven** (`compose_grid_window`): `dirt_shift` führt beide Quellen ständig, je Kalendertag zwischengespeichert, und setzt das **rollierende 24-Stunden-Fenster** ab der laufenden Viertelstunde Viertelstunde für Viertelstunde zusammen; so bleiben Viertelstunden über Mitternacht hinweg vergleichbar. Je Viertelstunde gilt:

1. **Stromampel** (`_ampel_days`), frisch oder aus dem Cache. Fällt sie aus, gelten die zuletzt geholten Werte für ihr Datum weiter, so weit sie reichen; ein kurzer Ausfall ändert also nichts. Meldet sie `substitute: true` (aus historischen Daten geschätzt), zählt der Abruf als Ausfall. Ein teilweise veröffentlichter Folgetag wird genutzt, so weit er reicht.
2. **SMARD, umgerechnet** auf die Skala der Stromampel, wo diese nichts hat — bei einem Ausfall, sobald ihre zwischengespeicherten Werte enden, und wenn SMARD den Folgetag früher veröffentlicht. SMARD-Stundenwerte füllen ihre vier Viertelstunden gleich.
3. **Ersatzwert:** Ist eine Viertelstunde von morgen in keiner Quelle veröffentlicht, gilt der heutige Wert derselben Viertelstunde.

**Umrechnung.** Die Stromampel zählt alle Erneuerbaren, SMARD nur Wind und Solar. Die Differenz, vor allem Biomasse und Wasserkraft, ist als **Leistung** über den Tag fast konstant, als Anteil an der Last nicht. `_last_common_rest` bestimmt sie aus der zeitlich **letzten** Viertelstunde, die beide Quellen abdecken:

```
rest = (Anteil_Stromampel − Anteil_SMARD) × Last_SMARD
Anteil = Anteil_SMARD + rest / Last_SMARD
```

Da die Stromampel genau dort endet, wo SMARD übernimmt, trifft der erste umgerechnete Wert den letzten der Stromampel exakt: kein Sprung im Verlauf. Kehrt die Stromampel zurück, ersetzt sie die umgerechneten Werte; dort ist ein Sprung unvermeidlich. Gab es noch nie eine Überschneidung, gilt SMARD unverändert (es hat dann das ganze Fenster für sich). Umgerechnete Werte zählen im Plan und bei Precharge als echte Daten.

**Abruf** (`read_grid_data`, Cache `dirt_grid_cache.json`): stündlich; ein Fehlversuch wird erst zur nächsten Stunde wiederholt.
- Die Stromampel bei jeder Aktualisierung (eine Anfrage; ihre Prognose ändert sich stündlich, der Folgetag kommt meist ab etwa 19 Uhr).
- SMARD nur für heute und morgen, solange der Cache den Tag nicht hat: Die Day-Ahead-Prognose wird einmal veröffentlicht, ein Abruf kostet mehrere Anfragen.
- Fehlt die SMARD-Verbrauchsprognose eines Tages, wird das Profil des letzten verfügbaren Tages verwendet, bis zu sieben Tage zurück (`_smard_load_series`), und der Tag bei der nächsten Aktualisierung erneut abgerufen; fehlt die Erzeugungsprognose oder deckt sie weniger als `GRID_MIN_HOURS` (20) Stunden, entfällt der Tag.
- Gespeichert werden gestern, heute und morgen (`_prune_days`). Daten zählen nur für ihr eigenes Datum: Gestern geholte Werte decken heute über ihren Folgetag ab; ältere decken nichts mehr ab. Ein Cache mit anderer Viertelstunden-Einteilung wird nicht gelesen, sondern neu abgerufen (`_valid_day`).

Die beteiligten Quellen nennen die `-v`-Ausgabe und die Kopfzeile der Stundentabelle (`Energy-Charts`, `SMARD` oder `Energy-Charts + SMARD`).

**Ausfall.** Deckt keine der beiden Quellen, frisch oder aus dem Cache, das Fenster ab, greift ein **Notmodus** (`emergency_grid_data`): Aus Solar- und Windprognose und einem festen, normierten Profil der **bundesweiten** Netzlast wird je Stunde ein relativer Dreckigkeitsverlauf modelliert. Er ist grob, bezieht aber den Wind ein; der Plan nutzt nur seine Rangfolge. Der Notmodus wird in jeder Ausgabe deutlich gekennzeichnet, nicht zwischengespeichert und **nicht** nach volkszaehler.org exportiert. Ist auch das Wetter nicht abrufbar, bricht `dirt_shift` ab (siehe Fehlerverhalten).

---

## PV-Prognose

**Referenzkurve** (`get_pv_curve`): je Stunde das 95. Perzentil (`PV_CURVE_PERCENTILE`) der gemessenen Erzeugung der letzten 14 Tage (`PV_CURVE_DAYS`). Sie bildet Ausrichtung und Verschattung der eigenen Anlage ohne Konfiguration ab. Neuberechnung einmal täglich ab 4 Uhr (`PV_CURVE_REFRESH_HOUR`), Cache `dirt_pv_curve_cache.json`.

**Wetterskalierung** (`scaled_pv_curve`):

```
expected_pv = Referenzwert × min(1, Strahlungsprognose / Klarhimmel-GHI)
```

Das Klarhimmel-GHI folgt dem Haurwitz-Modell aus dem Sonnenstand (`clear_sky_ghi`). Strahlung und Wind werden als 48-Stunden-Reihe stündlich abgerufen (`dirt_weather_cache.json`) und wie die Netzdaten zu einem rollierenden Fenster zusammengesetzt; fehlende Morgen-Werte fallen auf heute zurück. Ohne Strahlungsprognose gilt die unskalierte Referenzkurve, ohne Referenzkurve ein Null-PV-Tag.

---

## Entladeplan

Bei jedem Lauf verteilt `plan_discharge` den Akkuinhalt auf die 96 Viertelstunden des Fensters. Je Viertelstunde `k`:

```
Bedarf[k]      = max(0, basic_load − PV) × ¼ h      (AC-Wh, die das Haus über die PV hinaus braucht)
Überschuss[k]  = max(0, PV − basic_load) × ¼ h
```

`basic_load` und `expected_pv` sind Stundenwerte und gelten für alle vier Viertelstunden ihrer Stunde. Für die laufende Viertelstunde gilt statt der Prognose die gemessene PV der letzten 15 Minuten (`recent_pv_power`), weil ein Stundenmittel an den Rampenstunden zu grob ist.

**Verteilung.** Jede Viertelstunde mit Bedarf ist ein Kandidat. Die Kandidaten werden in dieser Reihenfolge bedient:

1. Viertelstunden mit echten Daten vor Ersatzwerten vor Viertelstunden ohne Wert,
2. innerhalb davon die dreckigste zuerst,
3. bei Gleichstand die frühere.

Jede erhält ihren vollen Bedarf oder so viel davon, wie der Akku zu diesem Zeitpunkt noch hergeben kann, ohne dass eine **spätere** Viertelstunde unter leer fällt.

**Simulation.** Parallel läuft eine Simulation des Akkuinhalts: Überschuss lädt (× `PV_to_bat_efficiency`, begrenzt auf `battery_capacity_wh` oder den Inhalt, wenn er höher ist), geplante Entladung leert (AC-Wh ÷ `bat_to_AC_efficiency`). Was eine Viertelstunde noch entnehmen kann, ist das Minimum des simulierten Inhalts über alle späteren Viertelstunden, zuzüglich dessen, was dazwischen wegen voller Kapazität abgeregelt würde:

```
entnehmbar[k] = min über j ≥ k von ( Inhalt[j] + Σ abgeregelt[k+1..j] )
```

Energie, die vor einem Überschuss entnommen wird, der sonst abgeregelt würde, kostet später nichts.

**Automatischer Zeitraum.** Daraus ergibt sich der Zeitraum ohne Einstellung:

- Ist eine Aufladung in Sicht, wird alles, was sie sonst abregeln würde, vorher ausgegeben — zuerst in den dreckigsten Viertelstunden, aber auch in saubereren, wenn die dreckigen schon gedeckt sind. Im Sommer reicht der Akku so oft für die ganze Nacht.
- Ist keine Aufladung in Sicht (Winter), bekommen nur die dreckigsten Viertelstunden des bekannten Fensters etwas; der Rest bleibt im Akku für die Viertelstunden, die die Daten des nächsten Tages bringen.

Ohne `battery_capacity_wh` (0) läuft die Simulation ohne Obergrenze; dann wird nichts als abgeregelt erkannt. Liegt der Inhalt über `battery_capacity_wh`, gilt der Inhalt als Obergrenze: Der Wert ist nur eine grobe Angabe, und Energie, die im Akku ist, wird nie als schon abgeregelt behandelt.

`plan_discharge` liefert je Viertelstunde die geplante Energie (`alloc`), den simulierten Inhalt und die **freie Energie** (`spare`): was sich in der laufenden Viertelstunde zusätzlich zum Plan entnehmen lässt, ohne eine geplante Viertelstunde zu kürzen. Der Plan wird bei jedem Lauf neu berechnet; eine Abweichung in einer Viertelstunde verschiebt nur den restlichen Plan.

---

## Modus der laufenden Viertelstunde

`slot_decision` leitet aus dem Plan den Modus ab:

| Bedingung | Modus | Budget |
|---|---|---|
| geplant + frei < 1 Wh | **Stopp** | 0 |
| geplant, keine spätere geplante Viertelstunde dreckiger | **frei** | — |
| sonst | **gedeckelt** | `geplant × (1 + Anhebung) + frei` |

- **Stopp:** Der Akku wird für dreckigere Viertelstunden gehalten, das Haus läuft über PV und Netz.
- **Frei:** Was die Viertelstunde über ihren Plan hinaus zieht, fehlt später nur in saubereren Viertelstunden; das ist ein Gewinn, kein Verlust.
- **Gedeckelt:** Die Anhebung reicht von 0 in der saubersten bis 1 (+100 %) in der dreckigsten geplanten Viertelstunde:

  ```
  Anhebung = (dirt%[laufend] − min dirt% geplant) / (max dirt% geplant − min dirt% geplant)    (0 … 1)
  ```

  Der Hausverbrauch schwankt innerhalb einer Viertelstunde und um seinen Mittelwert; ein Budget von genau dem Mittelwert würde den Akku in jeder überdurchschnittlichen Viertelstunde abschneiden. Die Anhebung ist dort am größten, wo eine Überschreitung am wenigsten kostet.

Zum Budget kommt der Watt-Deckel `limit_discharge_rate`; beides ist in `write_timer` begründet. Ist der Akkuinhalt nicht bekannt, gilt **frei**.

---

## Precharge (optional, Standard aus)

Mit `precharge_enabled: false` ist die PV-Durchleitung (`pvpt`) jederzeit garantiert. Mit `true` kann `dirt_shift` in sauberen Viertelstunden PV, die sonst ins Haus ginge, in den Akku lenken; das Haus bezieht diesen Anteil aus dem Netz. Der Tausch: sauberer Netzbezug in der laufenden Viertelstunde gegen mehr Ladung für eine dreckige Viertelstunde später — bezahlt mit dem Rundlaufverlust.

`precharge_divert` wendet die Idee des Plans von der Ladeseite an:

- **Wofür:** Was der Plan nicht bedienen kann (`Bedarf − geplant`), ist das, wofür zusätzliche Ladung ausgegeben würde. Umgerechnet auf PV-Wh: `(Bedarf − geplant) ÷ (PV_to_bat_efficiency × bat_to_AC_efficiency)`.
- **Woraus:** umlenkbar ist je Viertelstunde die PV, die ins Haus geht, `min(PV, basic_load) × ¼ h`; nur Viertelstunden ohne eigene geplante Entladung.
- **Zuordnung:** Die dreckigsten unbedienten Viertelstunden werden zuerst bedient, jeweils aus den **saubersten** früheren umlenkbaren Viertelstunden, die um mindestens den Rundlauf-Abstand sauberer sind.
- **Ergebnis:** Der Anteil der laufenden Viertelstunde an diesen Zuordnungen. Er ist 0, wenn die laufende Viertelstunde nicht zu den saubersten gehört, die für eine dreckigere später gebraucht werden. Jede Zuordnung ist zudem durch den kleinsten freien Platz im Akku zwischen Quelle und Ziel begrenzt, laut simuliertem Akkuinhalt des Plans: Umgelenkte Energie hebt den Inhalt aller Viertelstunden dazwischen an, und wo der Akku ohnehin vollläuft (ein Überschuss, der abgeregelt würde), ginge sie verloren. Ein Morgen vor einem Mittag, der den Akku füllt, lenkt deshalb nichts um.

**Rundlauf-Abstand** (`precharge_round_trip_gap`):

```
Mindestabstand = (1 − PV_to_bat_efficiency × bat_to_AC_efficiency) × 100 × round_trip_margin
```

`round_trip_margin` ist die Stellschraube zwischen Kosten und Sauberkeit. Precharge schickt PV, die sonst direkt ins Haus ginge, über den Akku: Das Haus bezieht dafür jetzt Netzstrom, und später kommt wegen des Rundlaufverlusts weniger zurück, als eingelagert wurde. Der Netzbezug steigt also insgesamt um diesen Verlust, das ist der Preis. CO₂ spart das nur, wenn die spätere Viertelstunde um mehr als diesen Verlust dreckiger ist als die jetzige.

- **1,0:** Der Mindestabstand entspricht genau dem Rundlaufverlust. Precharge lenkt um, sobald es netto CO₂ spart, auch wenn der Gewinn klein und der zusätzliche Netzbezug dafür vergleichsweise groß ist.
- **größer als 1,0:** Der Abstand muss um diesen Faktor größer sein. Precharge lenkt seltener um, nur bei deutlichem Gewinn, und es fällt weniger zusätzlicher Netzbezug an. Mit dem Standard 1,5 und den Standard-Wirkungsgraden 98 % und 90 % (Rundlaufverlust 11,8 Punkte) muss die spätere Viertelstunde um mindestens 17,7 Punkte dreckiger sein.
- **sehr groß:** Kein Abstand reicht mehr, Precharge lenkt praktisch nie um.
- **unter 1,0:** gilt als 1,0, denn darunter würde Precharge auch bei perfekter Prognose CO₂ kosten.

Der Verlust wird auf die volle Skala bezogen, so als läge die spätere Viertelstunde bei dirt% 100. Das ist die vorsichtige Seite: Bei weniger dreckigen Zielen wäre der echte Mindestabstand etwas kleiner. Den aktuellen Abstand zeigt `-v` in der Zeile `precharge: gap … points`.

**Wechselrichter-Grenze** (`precharge_ac_watts`):

```
ac = (PV[laufend] − Umlenkung) ÷ ¼ h      (Watt; 100 W oder weniger → 0)
```

`PV[laufend]` ist die gemessene PV der letzten 15 Minuten. Die Grenze steht in Watt, nicht in Prozent: zeroinput liest Werte bis 100 als Prozent von `max_input_power`, nicht der PV, und deckelt Watt-Angaben nur auf `max_input_power`; die Grenze ist so unabhängig von dieser Einstellung. Eine Grenze von 100 W oder weniger lässt sich nicht als Watt schreiben und wird 0: zeroinput schaltet den Wechselrichter ab, die ganze PV geht in den Akku, das Haus bezieht aus dem Netz. Die Grenze gilt für die ganze Viertelstunde, während die PV schwankt: Steigt sie, geht mehr in den Akku als geplant, fällt sie unter die Grenze, wird nichts umgelenkt; der nächste Lauf rechnet neu.

**Nur echte Daten:** Ersatzwerte und Viertelstunden ohne Wert zählen weder als Quelle noch als Ziel; liegt der Bedarf nur in Ersatzwerten, bleibt das ac-Feld bei 100. Im Notmodus ist Precharge aus. In einer Viertelstunde mit geplanter Entladung wird nicht umgelenkt — gleichzeitig laden und entladen kostet nur den Rundlauf. Precharge greift typischerweise an Tagen mit sauberem Netz, aber wenig eigenem PV-Überschuss, an Sonnentagen nicht, weil der Plan dort nichts unbedient lässt. Es beeinflusst die Wallbox nicht.

---

## Wallbox (optional, Standard aus)

Mit `wallbox_enabled: true` schaltet `dirt_shift` das Relais einer Wallbox über ein Tasmota-Gerät. Einen Ladebedarf (Menge, Frist) kennt es nicht; ist kein Auto angeschlossen, passiert beim Einschalten nichts.

Bei jedem Lauf gilt dieselbe Formel, fürs Ein- wie fürs Weiterlaufen (`wallbox_decide`):

```
should_on = Sauberkeits-Bedingung  ODER  Energie-Bedingung  ODER  Spannungs-Bedingung
```

| Bedingung | Prüfung | Lädt aus |
|---|---|---|
| Sauberkeit | Rang der Viertelstunde ≤ `wallbox_cleanest_pct` % **und** `dirt%` ≤ `wallbox_absolute_max` | Netz |
| Energie | freie Energie ohne PV-Überschuss > `headroom` | Akkuüberschuss |
| Spannung | Minimum von Vbat über 15 min ≥ 3,375 V/Zelle **und** gemessene PV > `basic_load` | PV-Überschuss |

- **Sauberkeit** ist ein Rang über die Viertelstunden des Fensters mit echten Daten, kein Anteil am Median, weil `dirt%` vorzeichenbehaftet ist (`_dirt_rank_pct`). Ersatzwerte zählen nicht: Sie sind Werte von heute und sagen nichts über morgen. Vor der Veröffentlichung des Folgetags wird der Rang daher nur über den Rest von heute gebildet. Der Batteriemodus spielt dabei keine Rolle.
- **Energie** nimmt die freie Energie aus einem zweiten Plan, der **ohne** den erwarteten PV-Überschuss rechnet: Eine laufende Wallbox würde genau diesen Überschuss aufzehren. `headroom` ist beim Einschalten `WALLBOX_ENERGY_ON_FACTOR` (2) × `margin`, beim Halten 1 × (`margin` = `wallbox_typical_power` × ¼ h), gegen Flattern (`wallbox_energy_ok`).
- **Spannung** gilt nur bei tatsächlichem PV-Überschuss (gemessene PV der letzten 15 min über dem Hausverbrauch der Stunde): Ohne Überschuss wird nichts abgeregelt, ein voller Akku im Plateau hält die Wallbox also weder nachts noch an trüben Nachmittagen. Die Hysterese ist schmal — Einschalten ab 3,375, Halten bis 3,35 V/Zelle —, damit das Halteband über dem LiFePO₄-Plateau bleibt und das Minimum über 15 min eine echte Entladelast weiterhin erkennt (`wallbox_voltage_ok`).

**Mindestdauer:** Hat `dirt_shift` die Wallbox eingeschaltet, bleibt sie mindestens `wallbox_min_slots` Viertelstunden an (Standard 2), gezählt ab Beginn der Viertelstunde des Einschaltens, auch wenn keine Bedingung mehr zutrifft (`wallbox_hold_left`). So wird an einer Schwelle nicht jede Viertelstunde ein- und ausgeschaltet. Der Einschaltzeitpunkt steht im Besitzer-Merker (`on_since`). In der Haltezeit gilt der Akkuschutz wie bei der Sauberkeits-Bedingung allein.

**Fehlende Daten:** Fehlt der Eingang eines Pfads (Akkuinhalt, Spannung), fällt nur dieser Pfad weg; die übrigen entscheiden weiter. Ist kein Pfad entscheidbar, bleibt das Relais unverändert.

### Akkuschutz auf der Batterieseite

Die Wallbox-Entscheidung fällt **vor** dem Schreiben der Timer-Zeile und fließt in den Modus ein:

```
Wallbox läuft  UND  Modus frei oder gedeckelt  UND  nicht Spannungs-Bedingung
  →  Budget = geplante Energie der Viertelstunde
             + freie Energie ohne PV-Überschuss, wenn die Energie-Bedingung gilt
     Modus gedeckelt (Stopp, wenn das Budget unter 1 Wh liegt); ein kleineres Budget als das des Plans bleibt
```

Im Modus frei wäre die Entladung unbegrenzt, und im Modus gedeckelt enthält das Budget einen Zuschlag für die Schwankung der Hauslast; beides würde das Auto aufbrauchen. So gibt der Akku nur den geplanten Anteil ab, auf der Energie-Bedingung dazu genau die freie Energie, für die sie eingeschaltet hat; den Rest des Autos trägt das Netz. Das gilt auch in der Haltezeit (`wallbox_min_slots`) ohne zutreffende Bedingung. Ausgenommen ist nur die Spannungs-Bedingung: Der Akku ist voll und PV im Überschuss, was das Auto nimmt, würde sonst abgeregelt. Stopp bleibt Stopp. Die `-v`-Ausgabe zeigt `[wallbox: battery limited to plan, car on the grid]` bzw. `[wallbox: battery limited to plan + spare]`.

### Wallbox ohne wirksamen Timer

Die Wallbox wird unabhängig vom Timer gesteuert: auch mit `disable_zeroinput_timer: true` in `dirt_shift.conf` oder `discharge_timer: false` in `zeroinput.conf`. Dann fehlt allerdings der Akkuschutz auf der Batterieseite; das Auto kann den Akku leeren. Die Energie-Bedingung prüft die freie Energie weiterhin.

### Besitzer-Merker

`dirt_shift` schaltet nur ab, was es selbst eingeschaltet hat. `dirt_wallbox_marker.json` hält dazu `dirt_shift_on` (eigenes Relais) sowie `energy_on` und `voltage_on` (Hysterese-Zustände, getrennt geführt, damit keine Halteschwelle ein fremd eingeschaltetes Relais stützt). Beim ersten Lauf gilt ein bereits eingeschaltetes Relais als fremd. Ein manuell eingeschaltetes Relais wird übernommen, sobald eine Viertelstunde die Bedingungen erfüllt, und kann danach regulär abgeschaltet werden. Eine manuelle Schaltung, während der Merker schon gesetzt ist, lässt sich nicht erkennen.

### Schalten mit Verifikation

Direkter `Power{output}`-Befehl, danach Abfrage des tatsächlichen Relais-Zustands: bis zu 3 Versuche im Abstand von 30 s (`wallbox_switch`). Erst ein verifizierter Wechsel aktualisiert den Merker. Ein nicht erreichbares Tasmota-Gerät kann den Lauf dadurch um bis zu ~90 s verzögern, auch das Schreiben der Timer-Zeile.

---

## Ausgabe: timer.txt

```
YYYY-MM-DD HH:MM:00 <entlade-W> <ac> <energie-Wh>
```

Felder durch genau ein Leerzeichen getrennt; Werte > 100 gelten als Watt, ≤ 100 als Prozent.

| Modus | Zeile |
|---|---|
| frei | `100 <ac> -1` |
| gedeckelt | `<limit_discharge_rate> <ac> <Budget>` |
| Stopp | `000 <ac> 000` |

`ac` ist 100 (%), außer während Precharge: dann die Wechselrichter-Grenze in Watt oder 0. `-1` ist der Sentinel für „unbegrenzt", den zeroinput erkennt. zeroinput setzt seinen Energiezähler bei jeder neuen Zeile zurück; da `dirt_shift` viertelstündlich schreibt, erhält jede Viertelstunde ihr eigenes Budget. Geschrieben wird nur der aktuelle Viertelstunden-Slot (`write_timer`); zeroinput übernimmt jeweils die letzte bereits begonnene Zeile.

**DISABLED timer:** Steht in `zeroinput.conf` `discharge_timer` auf `false`, wird die Zeile trotzdem geschrieben, aber bei jedem Lauf gemeldet, dass zeroinput sie nicht anwendet. Die Wallbox wird weiter gesteuert.

---

## Ausfallsicherung

Begrenzt, stoppt oder drosselt ein Lauf, folgt 30 Minuten später eine „Alles-erlaubt"-Zeile (`100 100 -1`). Läuft `dirt_shift` weiter, wird die Begrenzung alle 15 Minuten erneuert; fällt es aus, hebt sie sich von selbst auf.

---

## Netz-Dreckigkeit exportieren

Ist `vz_dirtiness_uuid` gesetzt, schreibt jeder Lauf den `dirt%`-Wert der laufenden Viertelstunde per HTTP-POST in diesen volkszaehler.org-Kanal, mit dem Beginn der Viertelstunde als Zeitstempel, dazu den Wert der gerade beendeten Viertelstunde eine Sekunde vor der Grenze; so zeigt die Kurve flache Stufen statt Rampen (`write_dirtiness_to_vz`). Dieser Wert ist der, mit dem die beendete Viertelstunde zu Beginn exportiert wurde, auch wenn der stündliche Abruf ihn inzwischen überarbeitet hat.

Jeder der beiden Punkte wird **einmal** geschrieben (`_export_dirtiness`). Was bereits in volkszaehler.org steht, weiß `dirt_shift` aus seinen eigenen erfolgreichen Schreibvorgängen, festgehalten im Cache als `exported` (Viertelstunde, geschriebener Wert, ob ihr Wert und der Schlusspunkt der vorigen angekommen sind; bleibt auch bei `-avgnew` erhalten). Ein weiterer Lauf in derselben Viertelstunde, etwa ein Handlauf, schreibt nicht erneut — volkszaehler.org nimmt für einen Zeitstempel nur einen Wert an —, und der Schlusspunkt an der nächsten Grenze trägt den zuerst geschriebenen Wert. Ein fehlgeschlagener Schreibvorgang wird beim nächsten Lauf in derselben Viertelstunde wiederholt.

Mit umgerechneten SMARD-Werten bilden die vier Viertelstunden einer Stunde eine einzige Stufe. Kehrt die Stromampel nach einem Ausfall zurück, springt der Verlauf an dieser Grenze. Ein Sprung ohne entsprechende Wetteränderung zeigt deshalb einen Wechsel von SMARD zur Stromampel an; welche Quellen gelten, nennen die `-v`-Ausgabe und das Logfile. Im Notmodus wird nichts exportiert. Ein Fehlschlag wird nur mit `-v` gemeldet.

---

## Ausgabe: pv_forecast.json

Einmal pro Kalendertag schreibt `write_daily_pv_forecast` neben `dirt_shift.py` (fester Name `PV_FORECAST_FILE`, nicht konfigurierbar):

```json
{"datum": "2026-09-29", "pv_forecast_kwh": 23.4}
```

`pv_forecast_kwh` ist die über den **ganzen Kalendertag** (Stunden 0–23) summierte, wetterskalierte PV-Prognose. Das eigene Datum dient als Marke, ob heute schon geschrieben wurde; fehlen Daten, wird beim nächsten Lauf erneut versucht. `dirt_shift` liest die Datei selbst nie. Feldname und Bedeutung entsprechen dem Feld `pv_forecast_kwh` der API von [Ortsnetz-Auslastung](https://github.com/thomaslehmann1234/datenerfassung-ortsnetz-auslastung), für die sie gedacht ist; ein vzlogger-Cron-Skript dieses Projekts liest den Wert und überträgt ihn mit den Netzspannungswerten.

---

## Ausgabe: -v, -w, -g und -debug

Ein vollständiger Lauf mit `-v -w -g` steht in der [Konsolenausgabe](../en/dirt_shift_console_output.md) (englisch).

| Schalter | Ausgabe |
|---|---|
| ohne | nur Fehler und Warnungen, darunter ein fehlgeschlagenes Schalten der Wallbox |
| `-v` | Datenquellen, Akkuinhalt, Stundentabelle, Plan und Modus, geschriebene Timer-Zeilen |
| `-w` | Wallbox: die drei Bedingungen, die Entscheidung, Meldungen zum Tasmota-Gerät; allein oder zusammen mit `-v` |
| `-g` | Grafik der Netzdreckigkeit über das Fenster (siehe unten); allein oder zusammen mit den anderen |
| `-debug` | zusätzlich die Rohdaten (siehe unten); schließt `-v` und `-w` ein |

Ein gesetztes `logfile` schaltet `-v` ein, mit `wallbox_enabled` auch `-w`.

Die letzte Zeile unter `-v` nennt die Version (`dirt_shift 2.2 done.` mit Uhrzeit). Daten erscheinen in der Ausgabe als `today`, `tomorrow` oder `yesterday`, bezogen auf den Tag des Laufs, sonst als `JJJJ-MM-TT` (`_day`); numerisch bleiben nur die Timer-Zeilen, die Zeitstempel des Laufs selbst und die Rohdaten unter `-debug`.

**Abfrage-Zeilen** — bei Neuberechnung des Verbrauchsmittels (stündlich) und der PV-Kurve (einmal täglich ab 4 Uhr) je eine Zeile, sonst `using cached averages from …` bzw. `using cached PV curve from …`:

```
query volkszaehler.org: 7 days consumption 2026-11-22 16:00 .. today 16:00, 7 complete
```

Unvollständige Tage werden mit Beginn und Zeilenzahl angehängt (`incomplete: 2026-11-26 16:00 (24 rows)`).

**Akkuinhalt:** `battery content 3792 Wh (volkszaehler.org, min voltage 47.0 V, latest 52.0 V)`.

**Netzdaten-Zeile** — bei jedem Lauf, wie sich das Fenster zusammensetzt, etwa:

```
grid data: Energy-Charts (fetched today 08:00) until today 23:45, SMARD (fetched today 08:00, converted with rest 5.5 GW) until tomorrow 07:45
```

Je Quelle Abrufzeitpunkt und Beginn der letzten Viertelstunde, die sie im Fenster liefert, bei SMARD `rest`, die Leistung der Umrechnung (siehe „Umrechnung“ im Abschnitt CO₂-Intensitätsprofil); folgt `substitute values for the rest`, enthält das Fenster Ersatzwerte. Bei einer Aktualisierung steht davor `Energy-Charts data refreshed` bzw. `Energy-Charts refresh failed — using cached data as far as it reaches` und gegebenenfalls `SMARD data refreshed (Tage)`.

**Plan-Zeilen:**

```
content 705 Wh (7%)   plan 635 Wh in 5 slots down to dirt% 80, unserved 14678 Wh, spare 0 Wh
now: dirt% 80   demand 162 Wh   planned 0 Wh   =>  mode: STOP
```

- `plan` — geplante Energie gesamt, Zahl der geplanten Viertelstunden und der niedrigste `dirt%`-Wert, bis zu dem der Akku reicht (nur echte Daten).
- `unserved` — Bedarf, den der Plan nicht deckt (ohne Ersatzwerte).
- `spare` — freie Energie (siehe Entladeplan).
- `now` — Werte der laufenden Viertelstunde, Modus, bei gedeckelt mit `(budget N Wh)`. Zusätze in eckigen Klammern begründen eine Abweichung, etwa `[wallbox: battery limited to plan, car on the grid]`.

Mit eingeschaltetem Precharge (außer im Notmodus) folgt, wo Precharge die PV-Durchleitung begrenzen darf:

```
precharge: gap 14.6 points, pvpt at dirt% <= 56 (dirtiest unserved: 71 today 16:00)
```

Der Mindestabstand (`precharge_round_trip_gap`) und die Obergrenze: Umlenken kann nur eine Viertelstunde, die um mindestens diesen Abstand sauberer ist als die dreckigste unbediente mit echten Daten (`_precharge_threshold_line`). Ob darunter tatsächlich umgelenkt wird, hängt zusätzlich vom Platz im Akku bis dahin ab und davon, ob die Viertelstunde zu den saubersten gehört, die gebraucht werden. Ist nichts unbedient: `nothing unserved — pvpt untouched`. Lenkt die laufende Viertelstunde um, folgt `precharge: N Wh into the battery this slot, ac capped to X W` bzw. `inverter off (ac 0)`.

**Stundentabelle** (`_hourly_debug_table`): eine Kopfzeile `dirt% source: ...` mit den Quellen (`Energy-Charts`, `SMARD`, `Energy-Charts + SMARD` oder `model` im Notmodus), dann 24 Zeilen chronologisch ab der aktuellen Stunde, über Mitternacht hinweg. Ist die aktuelle Stunde schon angebrochen, folgt eine 25. Zeile: dieselbe Stunde von morgen, nur mit ihren Viertelstunden vor der laufenden (das Ende des Fensters) und deren Plan.

- `balance` = `exp_PV − basic_load`, auch nachts.
- `dirt% by quarter` — die vier Viertelstundenwerte der Stunde; in der aktuellen Stunde bleiben vergangene Viertelstunden leer.
- Vor dem Wert der laufenden Viertelstunde: `*` exportiert, `!` Export fehlgeschlagen.
- Führender `.` bei `rad_Wm2` bzw. einem `dirt%`-Wert: für diese Zeit von morgen liegen noch keine eigenen Daten vor (Ersatzwert).
- Führende `~` bei einem `dirt%`-Wert: umgerechneter SMARD-Wert.
- `plan` — die der Stunde zugeteilte Energie in Wh, `-` für keine.
- Summenzeile: Summen von `exp_PV`, `basic_load`, deren Differenz, `dirt%`-Durchschnitt und Summe des Plans; diese entspricht `plan … Wh` der Plan-Zeile.

**Timer-Zeilen:** `timer: …` für jede geschriebene Zeile, bei Begrenzung zwei (aktuelle Viertelstunde und Freigabe nach 30 Minuten).

**Wallbox (`-w`):** vier Zeilen `wallbox: dirt_ok …`, `energy_ok …`, `voltage_ok …`, `should_on … action: …` (Beispiel in der Installationsanleitung), dazu Meldungen wie `tasmota status query failed` oder `voltage path skipped`.

**Grafik (`-g`):** `dirt%` je Viertelstunde des Fensters als Textgrafik, eine Spalte je Viertelstunde ab der laufenden (96 Spalten). Die y-Achse hat immer 20 Zeilen mit festem Maßstab in 5er-Schritten von 0 bis 95, damit die Lage auf einen Blick lesbar und von Lauf zu Lauf vergleichbar ist. Jede Zeile hat vier gleichmäßig verteilte Höhen im Abstand von 1,25 Punkten; ein Wert steht auf der nächstgelegenen. Am Beispiel der Zeile 80: um 80 auf der unteren Zeilengrenze (79,375 bis unter 80,625), gezeichnet als `▁` in dieser Zeile und `▔` oben in der Zeile 75, sodass das Paar wie eine Linie auf der Grenze wirkt; um 81,25 als `▄`, um 82,5 als `■`, um 83,75 als `▀`. Werte unter 0 stehen auf der unteren Grenze der untersten Zeile, ab 100 auf der oberen Grenze der obersten. Das gilt für echte Netzdaten (Energy-Charts oder umgerechnetes SMARD). Ersatzwerte sind nur grobe Übertragungen und bekommen keine feinere Auflösung: `□` (leeres Quadrat) in der Zeile ihres 5er-Bereichs (84 in der Zeile 80), unter 0 in der untersten, ab 95 in der obersten Zeile. An der Achse steht `+` bei jeder vollen Stunde, darunter die Stunde. Mit `wallbox_enabled` steht `=` auf der Achse in jeder Viertelstunde, in der der Sauberkeits-Pfad der Wallbox einschalten würde, beurteilt aus Sicht dieses Laufs und nur über echte Daten; Energie- und Spannungs-Pfad hängen vom Akku und der PV im jeweiligen Moment ab und erscheinen nicht, die Mindestdauer `wallbox_min_slots` ebenfalls nicht. Ein gesetztes `logfile` schaltet `-g` nicht ein.

**Rohdaten (`-debug`):** je Tag der Abfragen eine Zeile `begin … end … rows`, `basic_load by hour`, `PV curve by hour`, bei der stündlichen Aktualisierung `Energy-Charts ratio by quarter hour (today)` und `SMARD ratio by hour (Datum)` bzw. `SMARD: today and tomorrow already cached, not fetched`, die Zeile `grid cache: …` (was der Cache beider Quellen für heute und morgen hält, Energy-Charts in Viertelstunden, SMARD in Stunden, und der `rest`, mit dem SMARD umgerechnet würde, mit der Viertelstunde, aus der er stammt — siehe „Umrechnung“ im Abschnitt CO₂-Intensitätsprofil; er wird nur gebraucht, wo SMARD auffüllt), `dirtiness: this slot already written …` und vor den Timer-Zeilen der Pfad der Timer-Datei (`timer file: …`).

---

## Fehlerverhalten

Fehlende Daten lassen so weit wie möglich nur den betroffenen Teil entfallen:

| Fehlt | Folge |
|---|---|
| Akkuinhalt | Batterie frei, Wallbox über die übrigen Pfade weiter gesteuert |
| Stromampel | zwischengespeicherte Werte, so weit sie reichen, danach umgerechnetes SMARD |
| Stromampel und SMARD | zwischengespeicherte Werte beider Quellen für ihr Datum, sonst Notmodus |
| Strahlungsprognose | unskalierte Referenzkurve |
| SMARD-Verbrauchsprognose | Profil des letzten verfügbaren Tages |
| volkszaehler.org nicht erreichbar | gecachte Mittelwerte und PV-Kurve; da der Akkuinhalt fehlt, Batterie frei |

Nur wenn für die Mittelung keine vollständigen Tage vorliegen, volkszaehler.org nicht erreichbar ist und keine gecachten Mittelwerte vorhanden sind, oder weder Netzdaten noch Wetter verfügbar sind, bricht `dirt_shift` ab. Zuvor schreibt es eine „Alles-erlaubt"-Zeile mit aktuellem Datum (`write_free_timer`), außer bei `disable_zeroinput_timer: true`; das Wallbox-Relais bleibt unangetastet. Ist nicht einmal `zeroinput.conf` lesbar, bleibt nur die Fehlermeldung.

---

## Konfiguration

`dirt_shift.conf` enthält den Pfad zur `zeroinput.conf` und die eigenen Parameter; `zeroinput.conf` wird nie verändert.

Aus `zeroinput.conf` gelesen:

- `discharge_t_file` — Pfad der Timer-Datei (relativ zur `zeroinput.conf`)
- `cell_count` — Zellenzahl für die Spannungsschwellen (Standard 16)
- `discharge_timer` — ob zeroinput die Timer-Datei anwendet; fehlt der Schlüssel, gilt er als aktiv

In `dirt_shift.conf`:

| Schlüssel | Bedeutung | Standard |
|---|---|---|
| `zeroinput_conf` | Pfad zur `zeroinput.conf` | `../zeroinput.conf` |
| `vz_host_port`, `vz_chans` | volkszaehler.org-Host und Kanal-UUIDs | — |
| `vz_dirtiness_uuid` | Kanal für den Dreckigkeits-Export, leer = aus | leer |
| `average_days` | Tage für das `basic_load`-Mittel | 7 |
| `day_weights_pct` | Gewichtung je Tag, Index 0 = ältester; bei falscher Länge gleich gewichtet | `[200, 100, 100, 100, 100, 150, 200]` |
| `limit_discharge_rate` | Watt-Deckel in gedeckelten Viertelstunden | 3000 |
| `latitude`, `longitude` | Standort für Klarhimmel-Modell und Wetter | 51,0 / 10,0 |
| `PV_to_bat_efficiency`, `bat_to_AC_efficiency` | Wirkungsgrade in % für Energieinhalt, Plan und Rundlaufverlust | 98 / 90 |
| `max_days_empty_battery` | Suchtiefe für den Leer-Anker in Tagen | 7 |
| `battery_capacity_wh` | nutzbare Kapazität; Simulation im Plan, Precharge, Füllstand, Negativwarnung; 0 = ohne Obergrenze | 5000 |
| `disable_zeroinput_timer` | keine Timer-Datei schreiben (auch nicht nach Abbruch); Akku ungesteuert, Wallbox weiter gesteuert | `false` |
| `logfile` | spiegelt die Ausgabe in eine Datei und aktiviert dabei `-v`, mit `wallbox_enabled` auch `-w`; leer = aus | leer |
| `precharge_enabled` | Precharge-Pfad; `false` garantiert `pvpt` | `false` |
| `round_trip_margin` | Kosten/Sauberkeit für Precharge, ≥ 1,0 | 1,5 |
| `wallbox_enabled` | Wallbox-Steuerung | `false` |
| `wallbox_ip`, `wallbox_output` | Tasmota-Gerät und Relais-Nummer | —, `"1"` |
| `wallbox_cleanest_pct` | Rang-Schwelle für die Sauberkeits-Bedingung in % | 30 |
| `wallbox_absolute_max` | absolute `dirt%`-Obergrenze für die Wallbox | 50 |
| `wallbox_typical_power` | typische Ladeleistung in W für die Energie-Bedingung | 2000 |
| `wallbox_min_slots` | Mindest-Einschaltdauer in Viertelstunden, 1 = keine | 2 |

Die Hilfetexte zu jedem Schlüssel stehen als `*_help`-Einträge in `dirt_shift.conf`.

---

## Aufrufoptionen

- `-v` — ausführliche Ausgabe mit Stundentabelle und Timer-Zeilen
- `-w` — Ausgabe zur Wallbox
- `-g` — Grafik der Netzdreckigkeit
- `-debug` — zusätzlich die Rohdaten (schließt `-v` und `-w` ein)
- `-avgnew` — alle Caches frisch abrufen
- `-html` — HTML-Kopf/-Fuß um die Ausgabe
- `-h` — Kurzhilfe mit Versionsnummer
