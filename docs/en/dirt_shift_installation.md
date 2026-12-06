# dirt_shift – Installation guide
*v2.2*

## Overview

`dirt_shift` shifts battery discharge into the quarter hours with the highest grid CO₂ intensity by writing the `timer.txt` that zeroinput reads for discharge control; optionally it also switches a wallbox. It runs periodically (every quarter hour via cron), not as a permanent service.

The prerequisites are a working zeroinput installation with the discharge timer enabled and a reachable [volkszaehler.org](https://volkszaehler.org/) installation with the `data.json` HTTP API.

The detailed description of how it works is in the [specification](dirt_shift_spec.md).

---

## Prerequisites

### Software

- Python 3 with the `requests` module (`pip3 install requests` or `apt install python3-requests`)
- a running zeroinput installation
- volkszaehler.org with the `data.json` API enabled, reachable at `http://host:port/`

### On the zeroinput side

In `zeroinput.conf` the discharge timer must be active:

```json
"discharge_timer": true,
"discharge_t_file": "timer.txt",
```

`dirt_shift` reads only the path `discharge_t_file` (resolved relative to `zeroinput.conf`), `cell_count` and `discharge_timer` (only for the "DISABLED timer" warning) from `zeroinput.conf`. This guarantees `dirt_shift` writes exactly the file zeroinput reads. `zeroinput.conf` is only read, never changed. Every `dirt_shift`-specific parameter lives exclusively in `dirt_shift.conf`.

---

## Installation

### 1. Create the configuration

`dirt_shift` lives in the `dirt_shift` subfolder of the zeroinput installation. Your own configuration is created from the starter file:

```bash
cd /opt/zeroinput/dirt_shift
sudo -u vzlogger cp dirt_shift.conf.starter dirt_shift.conf
```

`dirt_shift.conf` and the files written at runtime (caches, wallbox marker, `pv_forecast.json`) are listed in `.gitignore`; an update with `git pull` leaves them untouched.

The default path to the parent `zeroinput.conf` is `../zeroinput.conf` and thus matches this folder structure. If `dirt_shift` lives elsewhere, adjust the `zeroinput_conf` key in `dirt_shift.conf` accordingly.

### 2. Adapt dirt_shift.conf

The `dirt_shift.conf` created from the starter file contains placeholders that must be replaced:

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

- `vz_host_port` — host and port of volkszaehler.org (`data.json` API)
- `vz_chans` — the channel UUIDs of your own installation
- `battery_capacity_wh` — the usable battery capacity in Wh (a rough value is fine); the discharge plan uses it to simulate when the battery will be full, and precharge, the state-of-charge display and the negative-content warning use it too

The remaining keys (`limit_discharge_rate`, `latitude`/`longitude`, `average_days`, `day_weights_pct`, the efficiencies, `max_days_empty_battery`) have usable defaults and can be left unchanged at first.

- The location (`latitude`/`longitude`, default ~centre of Germany) drives the clear-sky model and the radiation forecast.
- `day_weights_pct` weights individual days of the average more heavily (chronological, index −1 = yesterday, index 0 = same weekday of the previous week); the length must match `average_days`, otherwise equal weighting is used.

**Discharge plan.** On every run `dirt_shift` distributes the battery content over the quarter hours of the next 24 hours, the dirtiest first. A simulation of the battery content makes sure no later planned quarter hour is left short, and recognises when the expected PV surplus will fill the battery anyway: whatever it would otherwise curtail is spent before it. No time span needs setting — in summer the battery often lasts the whole night, in winter it goes only into the dirtiest quarter hours. The current quarter hour is then **stopped** (nothing planned), **free** (planned, no dirtier planned quarter hour ahead) or **limited**. The limit consists of two caps that apply at once: a power cap, `limit_discharge_rate` (Watt) in `dirt_shift.conf` — installation-specific, adapt to your own ordinary peak load; set very high, it has practically no effect — and an energy budget from the plan, which needs no configuration entry of its own. The Watt cap alone would let a load through unrestricted as long as it stays permanently below the threshold; the Wh budget alone would still let a brief spike through before it is exhausted. Details are in the [specification](dirt_shift_spec.md), sections "Discharge plan" and "Mode of the current quarter hour".

**`precharge_enabled` (default `false`, optional):** with `false`, PV always goes to the house first (`pvpt` guaranteed). With `true`, `dirt_shift` may deliberately steer PV which would otherwise feed the house via `pvpt` into the battery; the house then draws that share from the grid — the one exception to the `pvpt` guarantee. The trade: a clean grid import in the current quarter hour for more charge for a dirty quarter hour later, paid for with the round-trip loss. It diverts only for quarter hours the discharge plan cannot serve from the battery as it is, only from quarter hours cleaner by at least the round-trip loss × `round_trip_margin`, the cleanest first, and never more than there is room for in the battery until then: if a PV surplus would fill the battery anyway before the dirty quarter hour, precharge diverts nothing. On sunny days, when the plan serves everything, precharge therefore does not engage; it typically does on days with a clean grid but little PV surplus of one's own. Only real grid data counts, and in emergency mode precharge is off. Requires `battery_capacity_wh` (usable capacity in Wh).

**`round_trip_margin` (default `1.5`):** cost-versus-cleanliness setting for precharge. Precharge costs the round-trip loss of the battery detour (from `PV_to_bat_efficiency` and `bat_to_AC_efficiency`) as extra grid import; the quarter hour charged for must be dirtier than the one charged in by at least that loss × `round_trip_margin`. `1.0` = as clean as possible (more grid import, more cycling), larger values = more economical, a very large value effectively turns precharge off. Values below `1.0` count as `1.0`. Has no effect on the discharge plan — there `dirt_shift` only shifts energy already stored, with no extra round trip. Details and formulas are in the [specification](dirt_shift_spec.md), section "Precharge".

**Grid data.** `dirt_shift` pulls real forecasts for today **and** tomorrow and computes a dirtiness value per quarter hour over the rolling 24-hour window from them. The first source is the **Energy-Charts power signal** ("Stromampel", Fraunhofer ISE, licence CC BY 4.0) with quarter-hour values; alongside it `dirt_shift` always keeps **SMARD** (Bundesnetzagentur) with hourly values; both are free and need no registration. Where the power signal has nothing — during an outage once its cached values end, or when SMARD brings the next day first — SMARD fills in, converted to the power signal's scale (which counts all renewables, SMARD only wind and solar), so there is no jump at the junction. If neither source, fresh or cached, covers the window, `dirt_shift` switches to an **emergency mode** that models the dirtiness from the weather forecast (solar plus wind via Open-Meteo) and a fixed nationwide grid-load profile — clearly flagged, never mistaken for real data. Only if the weather cannot be fetched either does `dirt_shift` leave an all-allowed timer behind. Optionally, `vz_dirtiness_uuid` (a channel UUID created in volkszaehler.org beforehand) can be set so `dirt_shift` logs the dirtiness value of every quarter hour to volkszaehler.org via HTTP POST (empty disables it).

The radiation forecast (Open-Meteo, `shortwave_radiation`, free, no registration) scales the empirical PV reference curve to the actual day's weather (today and tomorrow, no API key needed). The same call also fetches and caches `wind_speed_100m`, which only the emergency mode needs — so it adds no extra network request.

### 3. Adapt the basic_load formula to your installation

`basic_load` is the actual house consumption. The default formula in `get_average` is:

```python
hours['basic_load'][i] = (hours['Import'][i] + abs(hours['Inverter'][i])
                     - hours['Auto'][i])
```

This formula reflects one particular installation and must be adapted to your own installation. Only schedulable loads that should not be covered from the battery are subtracted (the car is charged deliberately, independent of the discharge plan); demand-driven loads (e.g. an air conditioner) stay in the consumption. Absent channels are dropped, additional ones are added:

- without a separately metered wallbox the `Auto` term disappears
- a further separately metered load (e.g. a PV-battery charger) would come in as an additional subtraction term

What matters is that `basic_load` ends up as the actual house consumption to be covered. If a channel is removed from the formula, it can also be dropped from `vz_chans`.

**Important regarding the wallbox:** because `Auto` is deliberately excluded from `basic_load`, `dirt_shift` does not see wallbox charging directly. Protection against a wallbox spike draining the battery instead of the grid instead comes from the discharge plan itself — see "Mode of the current quarter hour" in the spec (stopped or limited, except in quarter hours with no dirtier planned one ahead).

**Optional: active wallbox control (`wallbox_enabled`, default `false`).** Independent of the passive exclusion above, `dirt_shift` can actively switch a wallbox's relay via a Tasmota device — switched on once **any one** of three conditions holds: two configurable dirtiness thresholds (`wallbox_cleanest_pct` — the quarter hour must rank among the cleanest that-many percent of the rolling 24-hour window — and `wallbox_absolute_max` as an absolute ceiling) — the discharge mode plays no part; while the wallbox runs, the battery gives only the quarter hour's planned energy, on the energy condition plus the spare energy, so the car otherwise charges from the grid, **or** spare battery energy that no planned quarter hour needs (from a plan without the expected PV surplus), **or** a full battery (voltage has not dropped below 3.375 V/cell over the last 15 minutes, so 54.0 V at 16S — otherwise wasted PV surplus then goes into the car). It only switches off once **all three** fail at the same time. The energy and voltage conditions each carry a hysteresis: they demand more to switch on than to hold, so the wallbox's own load does not immediately undo the condition that switched it on and leave the wallbox flapping at the quarter hour. The energy condition asks for double the buffer (two quarter hours of wallbox draw instead of one), the voltage condition holds down to 3.35 V/cell and only applies while measured PV exceeds the house load — without surplus there is nothing that would otherwise be lost. All of these thresholds are named constants in the code, not configuration; the voltage values scale with `cell_count`. Only ever switches off what it switched on itself (a manual activation is left untouched, however dirty or energy-short it gets, see the spec's "Wallbox" section). Once switched on, the wallbox stays on for at least `wallbox_min_slots` quarter hours (default 2 = 30 minutes, 1 = no minimum), so it does not switch every quarter hour at a threshold. Details, including the retry/verification logic for switching, are in the [specification](dirt_shift_spec.md).

### 4. Dry run to verify

Before activation, a run without writing the timer file is recommended:

```bash
cd /opt/zeroinput/dirt_shift
# temporarily set disable_zeroinput_timer to true in dirt_shift.conf
python3 dirt_shift.py -v -w
```

`disable_zeroinput_timer` only concerns the timer file: with `wallbox_enabled: true` this run switches the wallbox relay too. If the test run should switch nothing, also set `wallbox_enabled` to `false` temporarily.

The verbose output (`-v`) shows the data sources, the battery content, the hourly overview table, the discharge plan (planned energy, number of quarter hours, down to which `dirt%` value it reaches, unserved demand, spare energy) and, for the current quarter hour, `dirt%`, demand, planned energy and the chosen discharge mode:

```
content 3890 Wh (78%)   plan 3412 Wh in 38 slots down to dirt% 61, unserved 2210 Wh, spare 0 Wh
now: dirt% 15   demand 120 Wh   planned 0 Wh   =>  mode: STOP
```

`-w` shows the wallbox control: four lines, each starting with its own verdict — the three paths individually, and below them their OR together with the actual action:

```
wallbox: dirt_ok    True    dirt% 15 <= 50   rank 22% <= cleanest 30%
wallbox: energy_ok  False   spare without PV 0 - headroom 1000 = -1000 Wh (idle)
wallbox: voltage_ok False   min 52.1 V over 15 min (>=54.0 V, idle), PV 840 W vs load 612 W
wallbox: should_on  True    marker(before) True   action: none
```

`idle` or `engaged` at the end of the energy and voltage lines shows which of that path's two hysteresis thresholds currently applies — both demand more to switch on than to hold; `marker(before)` is the owner marker as it stood before this run. The hourly overview table under `-v` shows PV reference curve, radiation forecast, clear-sky index, expected PV, `basic_load`, balance, dirtiness of the four quarter hours and planned energy per hour; it is followed by the timer lines written. `-debug` additionally shows the raw data (queries per day, hourly values, grid data lists, the timer file's path). The table runs **chronologically from the current hour** (first row) and across midnight into the next day. It is therefore not a calendar day but the rolling 24-hour window every calculation reads forward through — from the wrap of `23` to `0` onward, the rows are tomorrow's forecast. `-avgnew` discards every cache (7-day average, PV curve, radiation forecast, grid data) and refetches all of them.

A complete run with `-v -w -g`: [Console output](dirt_shift_console_output.md). The individual lines are explained in the [specification](dirt_shift_spec.md).

If the values look plausible (plan in the dirty quarter hours, battery content in the expected range), `disable_zeroinput_timer` can be set back to `false`.

### 5. Cron entry

`dirt_shift` should run every quarter hour, **on** the quarter-hour marks (`0,15,30,45`), not shortly before them:

```bash
sudo crontab -u vzlogger -e
```

```cron
0,15,30,45 * * * * cd /opt/zeroinput/dirt_shift && /usr/bin/python3 dirt_shift.py >/dev/null 2>&1
```

**Why these exact minutes and not e.g. `59,14,29,44`:** `dirt_shift` always rounds the current slot **down** to the running slot when writing the timer line (`now.minute // SLOT_MINUTES * SLOT_MINUTES`). A run one minute before the mark still falls inside the **old** slot and writes its (stale) policy — the new slot would then only get its correct entry 14 minutes after it actually began. With `0,15,30,45`, each run starts exactly at the slot boundary, so the delay shrinks to plain cron dispatch jitter (seconds). The slot length is the named constant `SLOT_MINUTES` (default 15) in the code, and it also drives the per-slot energy budget, the wallbox margin, and the voltage window; changing it means changing the cron entry to match.

On each run the fresh energy content is fetched and `timer.txt` is rewritten with the current slot plus a 30-minute failsafe, each dated with the real calendar date. The other caches (7-day average, PV curve, radiation forecast, grid data) are each served hourly internally and only refetched when needed — the quarter-hourly runs therefore put little load on volkszaehler.org, Open-Meteo, Energy-Charts and SMARD.

---

## Operation

### Command-line options

- `-v` — verbose console output with hourly overview table and timer lines
- `-w` — wallbox output (alone or together with `-v`)
- `-g` — graph of the grid dirtiness over the 96 quarter hours of the window, `▁▄■▀▔` real data at 1.25-point resolution, `□` substitute values per 5-point row, `=` on the axis wallbox times
- `-html` — HTML header/footer around the output (for embedding in a web UI)
- `-debug` — additionally the raw data (includes `-v` and `-w`)
- `-avgnew` — forces a fresh fetch of every cache (7-day average, PV curve, radiation forecast, grid data)
- `-h` — short help with the version number; with `-v` the last output line also gives the version (`dirt_shift 2.2 done.`)

### Interplay with zeroinput

`dirt_shift` writes the `timer.txt` and, if enabled, switches the wallbox. The actual execution — discharge limit, PV pass-through, stage allocation — is done by zeroinput. Direct PV pass-through (`pvpt`) is guaranteed in every timer line with `ac 100%`; `dirt_shift` limits only the battery discharge.

### Side output: pv_forecast.json

Once a day, `dirt_shift` also writes `pv_forecast.json` next to `dirt_shift.py` — a fixed filename, not configurable, always on, unrelated to the actual control. It holds the PV yield forecast summed over the whole calendar day:

```json
{"datum": "2026-09-29", "pv_forecast_kwh": 23.4}
```

Intended as a side output for the [Ortsnetz-Auslastung](https://github.com/thomaslehmann1234/datenerfassung-ortsnetz-auslastung) project, whose API field `pv_forecast_kwh` expects exactly this value — a vzlogger cron script for that project is meant to read the file and submit the value alongside the grid voltage measurements it already collects. `dirt_shift` itself does nothing with this file beyond writing it.

### Error behaviour

If the **battery energy content** is missing (a volkszaehler.org gap on the voltage), the battery cannot be steered and is freed (all-allowed timer). The **wallbox control still runs**: its three paths are redundant, a missing input drops only its own path (no content → the energy path, no voltage reading → the voltage path), the others decide as usual. Only if **all** wallbox paths are undecidable for lack of data is the relay left unchanged (no switching either way). Likewise for missing grid data: there the emergency mode feeds the plan and the whole run, wallbox included, proceeds normally. If **volkszaehler.org is unreachable**, `dirt_shift` continues with the cached consumption averages and the cached PV curve; as the battery content is then missing too, the battery is freed and the wallbox continues via the cleanliness path. Every following run retries the query.

Only on a genuinely hard error (volkszaehler.org returns no complete days for the average, volkszaehler.org unreachable and no cached averages, or neither grid data nor the weather model is available) does `dirt_shift` abort, but first — if the timer path is known and `disable_zeroinput_timer` is `false` — writes an "all-allowed" line dated with the current date, so zeroinput is not blocked by a stale limit; the wallbox relay is left untouched:

```
2026-07-09 00:00:00 100 100 -1
```

Because the line carries a real calendar date, the free state persists on its own once the day is over — zeroinput's timer parser, walking through every already-past line, ends up keeping exactly this one, without the file needing to be rewritten again.

If not even `zeroinput.conf` is readable (timer path unknown), only the abort with an error message remains. In both cases cron writes nothing to the log as long as `>/dev/null 2>&1` is set — for troubleshooting, remove that redirection temporarily or run `dirt_shift.py -v` by hand.

---

## Troubleshooting

**timer.txt is not written.** Check that `disable_zeroinput_timer` is `false` and that the `discharge_t_file` path read from `zeroinput.conf` is writable. A manual run with `-debug` shows the resolved path (`timer file: …`).

**"cannot read zeroinput.conf".** The path in `zeroinput_conf` is wrong. It is resolved relative to the directory of `dirt_shift.py`.

**"no complete days returned by volkszaehler.org".** volkszaehler.org has no complete days for the requested period. Only after a few days of operation does the average return sensible values. Until then the free-timer fallback applies.

**"volkszaehler.org consumption query failed" / "keeping cached averages".** volkszaehler.org is unreachable or does not answer usefully. `dirt_shift` continues with the cached values and frees the battery. Check that volkszaehler.org is running and that `vz_host_port` is correct. If it says "volkszaehler.org unreachable and no cached averages" instead, there has never been a successful query; `dirt_shift` then writes an all-allowed timer and aborts.

**"SMARD load forecast for ... unavailable — using profile from ...".** Not an error: SMARD publishes the generation and load forecasts independently, and the load forecast often lags by a day. `dirt_shift` then uses the load profile of the most recent available day so the dirtiness can be computed at all — the generation curve, which shapes the daily pattern, is current.

**"Energy-Charts signal fetch failed" / "Energy-Charts signal is a substitute" / "Energy-Charts refresh failed — using cached data as far as it reaches".** The power signal is unreachable or only delivers values estimated from historical data; `dirt_shift` keeps using its cached values and then converted SMARD. The `grid data: ...` line shows which source applies until when; in the hourly table converted values are marked with `~`. No action needed.

**"no grid data for the window from Energy-Charts or SMARD, fresh or cached".** Neither source covers the window, not even from cache; `dirt_shift` goes into emergency mode.

**"grid data unavailable (Energy-Charts, SMARD) — MODELLED emergency data" message.** Both sources fail and no cache covers the window; `dirt_shift` falls back to a dirtiness modelled from the weather. That is a reasoned estimate, not real grid data — the night values in particular should not be over-trusted. Once a source returns, normal operation resumes automatically. If `dirt_shift` aborts outright with "grid data unavailable", the weather cannot be fetched either; zeroinput then keeps running unrestricted on the all-allowed timer. Check the network connection and whether Energy-Charts, SMARD and Open-Meteo are reachable.

**The battery does not discharge when expected.** With `-v`, the hourly overview table shows the `dirt%` values of the four quarter hours of every hour and, in the `plan` column, the energy allotted. The plan is recomputed on every run over the 24 hours from the current quarter hour, not over the calendar day; a quarter hour can therefore gain or lose energy over the day without the grid data changing — the window moves on, and new data for tomorrow arrives. `STOP` in a quarter hour with demand means: the battery does not suffice for everything, and dirtier quarter hours are still to come (`plan ... down to dirt% X` in the `-v` output names how far it reaches). If instead the battery discharges freely already in the morning, the simulation expects a PV surplus that fills the battery anyway; what would otherwise be curtailed is spent before it. If this clearly deviates from expectations, the cause is usually an unsuitable `basic_load` formula (step 3), a `battery_capacity_wh` set too large or too small, or a radiation forecast that does not match the actual weather (`-v` table, column `clr%`). `-avgnew` forces an immediate refetch of all data.

**The wallbox does not switch as expected.** A manual run with `-w` shows the three paths individually (`dirt_ok`, `energy_ok`, `voltage_ok`); it switches on as soon as **one** of them is `True`, and only switches off once **all three** are `False` and the minimum duration `wallbox_min_slots` has passed (`action: held on, minimum 2 slots (1 left)`). Common causes: `dirt_ok` stays `False` even though `dirt%` looks low — what counts is not the absolute value alone but the **rank** within the window (`rank`): a quarter hour that is clean in itself still fails if other quarter hours of the window are cleaner still; only quarter hours with real data count, no substitute values. Or `action: none` despite a matching `should_on` — then the relay is already in the desired state. If it never switches off even with all three paths `False`, `marker(before)` is `False`: `dirt_shift` only ever switches off what it switched on itself.

**"battery content came out … below empty" warning.** The reconstructed energy content has gone clearly negative (below −5 % of `battery_capacity_wh`), which is physically impossible: more discharge than charge has been counted since the last empty state. The message also computes the same channel balance with **no** efficiency applied at all, and distinguishes two cases:

- **"Efficiency settings cannot explain this … check the inverters."** Even with zero assumed conversion loss the balance stays negative — no efficiency setting could explain that away, since efficiencies only ever push content down, never up. The channel data itself must be wrong: typically an inverter that *requests* power but does not *deliver* it — after a tripped RCD, a blown fuse, or a failed unit, the inverter channel logs a discharge that never actually flowed.
- **"… PV_to_bat_efficiency / bat_to_AC_efficiency may be set lower than this installation's real losses …"** Without any efficiency applied the balance would be plausible — the configured percentages may simply be lower (more pessimistic) than the real installation. Check them against a genuine empty-to-empty cycle and raise if needed. An inverter fault remains possible too, which is why the message names it as an alternative.

Either way, an anchor too far back (no real empty state for many days) makes the effect larger, since the error accumulates over a longer integration. The control keeps running meanwhile (with a negative content `dirt_shift` plans no discharge → the battery is spared); once a real empty state recurs, the content self-calibrates.

**"DISABLED timer: discharge_timer is disabled in zeroinput.conf" message.** `dirt_shift` wrote the timer line as usual, but `zeroinput.conf` has `discharge_timer` turned off — zeroinput then reads the file but does not act on it, so `dirt_shift`'s battery decisions have no effect. The wallbox is still switched, but without the battery-side protection (see the spec, "Wallbox without an effective timer"). Usually a deliberate setting (e.g. during maintenance) or a leftover from initial setup. The same notice shows in the web UI's timer tab. Fix: enable `discharge_timer` in `zeroinput.conf`.
