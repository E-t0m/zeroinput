# dirt_shift – Functional Specification
*v2.2*

This specification describes **what** `dirt_shift` does; it applies to the version the script carries as `VERSION`. The detailed rationale for individual rules lives in the docstring of the function named in each case, in `dirt_shift.py`.

## Purpose

`dirt_shift` shifts battery discharge into the quarter hours with the highest CO₂ intensity of the grid — evening, night and early morning, when there is little PV on the grid. CO₂ intensity is a property of the **grid**; the installation itself (PV, consumption, battery content) only determines the energy available and needed.

If the battery suffices for everything due until the next recharge, there is nothing to distribute. If it does not, it goes only into the dirtiest quarter hours.

`dirt_shift` does not control the battery directly; it writes the `timer.txt` that zeroinput reads for discharge control. Only the optional wallbox is switched directly. Direct PV pass-through to the house (`pvpt`) is always left alone — the one exception is the optional precharge path. Only **battery discharge** is limited.

---

## Data sources

- **[volkszaehler.org](https://volkszaehler.org/)** (HTTP API, `vz_host_port`, timeout `VZ_TIMEOUT_S` = 30 s per request):
  - **basic_load** — house consumption per hour, `Import + |Inverter| − Auto`, as a weighted mean over `average_days` days (`get_average`, hourly in `dirt_avg_cache.json`). Each day is a 24-hour window ending one hour before the current one (`VZ_WINDOW_LAG_H`), because volkszaehler.org does not yet return the hour that has just closed; only complete windows count. The same applies to the PV reference curve. The formula must be adapted to the installation: only plannable loads that should not be covered from the battery are subtracted (such as a separately metered wallbox).
  - **Energy content** — reconstructed from PV and inverter energy since the last empty state, with `PV_to_bat_efficiency` and `bat_to_AC_efficiency` (`get_vz_bat_cap`, fresh every run).
  - **PV generation** — basis of the PV reference curve; the mean over the last 15 minutes (`recent_pv_power`) stands for the current quarter hour in the plan and feeds the wallbox voltage condition.
  - **Battery voltage** (`Vbat`) — empty anchor of the energy content and the wallbox voltage condition.
- **Energy-Charts power signal** ("Stromampel", Fraunhofer ISE, licence CC BY 4.0) — forecast share of all renewables in the load, in quarter hours; first source of the grid data (`get_ampel_data`).
- **SMARD** (Bundesnetzagentur) — day-ahead forecasts of wind+solar generation and consumption, in hours; converted, it fills in where the power signal has nothing (`get_smard_data`).
- **Open-Meteo** — radiation and wind forecast (`shortwave_radiation`, `wind_speed_100m`) in one call.

**Empty anchor.** Only a **sustained** empty state counts as the integration's zero point: voltage ≤ 3.0625 V/cell (49 V at 16 cells, scaled by `cell_count`) for at least `EMPTY_MIN_DURATION_S` (120 s); a brief dip under load sets no anchor (`_empty_anchor`). Voltage samples below `IMPLAUSIBLE_V_PER_CELL` (2.5 V/cell, 40 V at 16S) are physically impossible and discarded on read. Both channels are processed sign-independently (magnitude, fixed direction).

**Warning on negative content.** If content falls below −`NEG_CONTENT_WARN_FRACTION` (5 %) of `battery_capacity_wh`, `dirt_shift` always reports it, even without `-v`. `_neg_content_diagnosis` tells two causes apart using the same balance with no efficiency applied: if that is negative too, the channel data is wrong (typically an inverter that requests power but does not deliver it — tripped RCD, fuse, failure); otherwise the efficiencies may be set too low.

---

## CO₂ intensity profile

From the grid forecast `dirt_shift` computes the renewables/load ratio per **quarter hour** and from it the **dirtiness** `dirt% = (1 − ratio) × 100` — negative when renewables exceed load. All quarter-hour lists are indexed by quarter hour of the day (`slot_of_day`, 0–95).

**Two curves** (`compose_grid_window`): `dirt_shift` keeps both sources at all times, cached per calendar day, and assembles the **rolling 24-hour window** from the current quarter hour slot by slot; this keeps quarter hours comparable across midnight. Per quarter hour:

1. **Power signal** (`_ampel_days`), fresh or cached. If it fails, the values fetched last keep counting for their date as far as they reach; a short outage therefore changes nothing. If it reports `substitute: true` (estimated from historical data), the fetch counts as a failure. A partly published next day is used as far as it goes.
2. **SMARD, converted** to the power signal's scale, where that has nothing — during an outage once its cached values end, and whenever SMARD publishes the next day first. SMARD's hourly values fill their four quarter hours alike.
3. **Substitute value:** if a quarter hour of tomorrow is published by neither source, today's value of the same quarter hour applies.

**Conversion.** The power signal counts all renewables, SMARD only wind and solar. The difference, mainly biomass and hydro, is nearly constant over the day as a **power**, not as a share of the load. `_last_common_rest` takes it from the **last** quarter hour in time that both sources cover:

```
rest  = (share_signal − share_SMARD) × load_SMARD
share = share_SMARD + rest / load_SMARD
```

Since the power signal ends exactly where SMARD takes over, the first converted value meets the last value of the power signal exactly: no jump in the curve. When the power signal returns, it replaces the converted values; a jump there cannot be avoided. If the two never overlapped, SMARD applies unconverted (it then has the whole window to itself). Converted values count as real data in the plan and for precharge.

**Fetching** (`read_grid_data`, cache `dirt_grid_cache.json`): hourly; a failed attempt is retried only in the next hour.
- The power signal on every refresh (one request; its forecast changes hourly, the next day usually arrives from about 19:00).
- SMARD only for today and tomorrow while the cache does not hold that day: the day-ahead forecast is published once, and a fetch costs several requests.
- If the SMARD consumption forecast for a day is missing, the profile of the most recent available day is used, up to seven days back (`_smard_load_series`), and the day is fetched again on the next refresh; if the generation forecast is missing or covers fewer than `GRID_MIN_HOURS` (20) hours, the day is dropped.
- Yesterday, today and tomorrow are kept (`_prune_days`). Data counts only for its own date: values fetched yesterday cover today through their next day; older ones cover nothing any more. A cache with a different quarter-hour layout is not read but fetched anew (`_valid_day`).

The sources involved are named in the `-v` output and the hourly table's header (`Energy-Charts`, `SMARD` or `Energy-Charts + SMARD`).

**Failure.** If neither source, fresh or cached, covers the window, an **emergency mode** takes over (`emergency_grid_data`): from the solar and wind forecast and a fixed, normalised profile of the **nationwide** grid load, a relative dirtiness curve is modelled per hour. It is coarse but includes wind; the plan uses only its ranking. Emergency mode is clearly flagged in every output, not cached and **not** exported to volkszaehler.org. If the weather is unavailable too, `dirt_shift` aborts (see Error behaviour).

---

## PV forecast

**Reference curve** (`get_pv_curve`): per hour the 95th percentile (`PV_CURVE_PERCENTILE`) of the measured generation over the last 14 days (`PV_CURVE_DAYS`). It captures the installation's orientation and shading without configuration. Recomputed once a day from 04:00 (`PV_CURVE_REFRESH_HOUR`), cache `dirt_pv_curve_cache.json`.

**Weather scaling** (`scaled_pv_curve`):

```
expected_pv = reference value × min(1, radiation forecast / clear-sky GHI)
```

Clear-sky GHI follows the Haurwitz model from the solar elevation (`clear_sky_ghi`). Radiation and wind are fetched hourly as a 48-hour series (`dirt_weather_cache.json`) and, like the grid data, assembled into a rolling window; missing tomorrow values fall back to today. Without a radiation forecast the unscaled reference curve applies, without a reference curve a zero-PV day.

---

## Discharge plan

On every run `plan_discharge` distributes the battery content over the 96 quarter hours of the window. Per quarter hour `k`:

```
demand[k]   = max(0, basic_load − PV) × ¼ h      (AC Wh the house needs beyond PV)
surplus[k]  = max(0, PV − basic_load) × ¼ h
```

`basic_load` and `expected_pv` are hourly values and apply to all four quarter hours of their hour. For the current quarter hour the PV measured over the last 15 minutes (`recent_pv_power`) replaces the forecast, because an hourly mean is too coarse on the ramp hours.

**Distribution.** Every quarter hour with demand is a candidate. Candidates are served in this order:

1. quarter hours with real data before substitute values before quarter hours without a value,
2. within each, the dirtiest first,
3. on a tie, the earlier one.

Each receives its full demand, or as much of it as the battery can still give at that point without any **later** quarter hour falling below empty.

**Simulation.** A simulation of the battery content runs alongside: surplus charges it (× `PV_to_bat_efficiency`, capped at `battery_capacity_wh` or the content, if higher), a planned discharge empties it (AC Wh ÷ `bat_to_AC_efficiency`). What a quarter hour can still take is the minimum of the simulated content over all later quarter hours, plus whatever would be curtailed in between because the battery is full:

```
takeable[k] = min over j ≥ k of ( content[j] + Σ curtailed[k+1..j] )
```

Energy taken out before a surplus that would otherwise be curtailed costs nothing later.

**Automatic horizon.** This yields the time span without a setting:

- With a recharge in sight, everything it would otherwise curtail is spent before it — on the dirtiest quarter hours first, but on cleaner ones too once the dirty ones are covered. In summer the battery thus often covers the whole night.
- With no recharge in sight (winter), only the dirtiest quarter hours of the known window get anything; the rest stays in the battery for the quarter hours the next day's data will bring.

Without `battery_capacity_wh` (0) the simulation runs without a ceiling; nothing is then recognised as curtailed. If the content exceeds `battery_capacity_wh`, the content counts as the ceiling: the setting is only a rough value, and energy in the battery is never treated as already curtailed.

`plan_discharge` returns the planned energy per quarter hour (`alloc`), the simulated content and the **spare energy** (`spare`): what can be taken out in the current quarter hour on top of the plan without cutting any planned quarter hour short. The plan is recomputed on every run; a deviation in one quarter hour only shifts the remaining plan.

---

## Mode of the current quarter hour

`slot_decision` derives the mode from the plan:

| Condition | Mode | Budget |
|---|---|---|
| planned + spare < 1 Wh | **stop** | 0 |
| planned, no later planned quarter hour dirtier | **free** | — |
| otherwise | **limit** | `planned × (1 + raise) + spare` |

- **Stop:** the battery is held for dirtier quarter hours, the house runs on PV and grid.
- **Free:** whatever the quarter hour draws beyond its plan is missing later only in cleaner quarter hours; that is a gain, not a loss.
- **Limit:** the raise runs from 0 in the cleanest to 1 (+100 %) in the dirtiest planned quarter hour:

  ```
  raise = (dirt%[current] − min dirt% planned) / (max dirt% planned − min dirt% planned)    (0 … 1)
  ```

  House load fluctuates within a quarter hour and around its mean; a budget of exactly the mean would cut the battery off in every above-average quarter hour. The raise is largest where an overrun costs least.

The budget comes with the watt cap `limit_discharge_rate`; both are explained in `write_timer`. If the battery content is unknown, **free** applies.

---

## Precharge (optional, off by default)

With `precharge_enabled: false` PV pass-through (`pvpt`) is guaranteed at all times. With `true`, `dirt_shift` may divert PV that would otherwise go to the house into the battery in clean quarter hours; the house draws that share from the grid. The trade: a clean grid import in the current quarter hour for more charge for a dirty quarter hour later — paid for with the round-trip loss.

`precharge_divert` applies the plan's idea from the charging side:

- **For what:** what the plan cannot serve (`demand − planned`) is what extra charge would be spent on. Converted to PV Wh: `(demand − planned) ÷ (PV_to_bat_efficiency × bat_to_AC_efficiency)`.
- **From where:** divertable per quarter hour is the PV going to the house, `min(PV, basic_load) × ¼ h`; only quarter hours without a planned discharge of their own.
- **Matching:** the dirtiest unserved quarter hours are served first, each from the **cleanest** earlier divertable quarter hours that are cleaner by at least the round-trip gap.
- **Result:** the current quarter hour's share of these matches. It is 0 unless the current quarter hour is among the cleanest ones needed for a dirtier one later. Each match is also limited by the smallest free room in the battery between source and target, from the plan's simulated content: diverted energy raises the content of every quarter hour in between, and where the battery runs full anyway (a surplus that would be curtailed), it would be lost. A morning before a midday that fills the battery therefore diverts nothing.

**Round-trip gap** (`precharge_round_trip_gap`):

```
minimum gap = (1 − PV_to_bat_efficiency × bat_to_AC_efficiency) × 100 × round_trip_margin
```

`round_trip_margin` is the setting between cost and cleanliness. Precharge sends PV that would otherwise go straight into the house through the battery: the house draws grid power for it now, and later less comes back than was stored, because of the round-trip loss. Total grid import therefore rises by that loss; that is the price. It saves CO₂ only if the later quarter hour is dirtier than the current one by more than that loss.

- **1.0:** The minimum gap equals the round-trip loss. Precharge diverts as soon as it saves CO₂ on balance, even if the gain is small and the extra grid import comparatively large.
- **above 1.0:** The gap must be larger by this factor. Precharge diverts less often, only for a clear gain, and less extra grid import arises. With the default 1.5 and the default efficiencies of 98 % and 90 % (round-trip loss 11.8 points), the later quarter hour must be dirtier by at least 17.7 points.
- **very large:** No gap is large enough any more; precharge practically never diverts.
- **below 1.0:** counts as 1.0, because below it precharge would cost CO₂ even with a perfect forecast.

The loss is related to the full scale, as if the later quarter hour sat at dirt% 100. That is the cautious side: for less dirty targets the true minimum gap would be somewhat smaller. `-v` shows the current gap in the line `precharge: gap … points`.

**Inverter cap** (`precharge_ac_watts`):

```
ac = (PV[current] − diversion) ÷ ¼ h      (watts; 100 W or less → 0)
```

`PV[current]` is the PV measured over the last 15 minutes. The cap is written in watts, not percent: zeroinput reads values up to 100 as a percentage of `max_input_power`, not of the PV, and only caps watt values to `max_input_power`; the cap is thus independent of that setting. A cap of 100 W or less cannot be written as watts and becomes 0: zeroinput switches the inverter off, all PV goes into the battery, the house draws from the grid. The cap holds for the whole quarter hour while the PV varies: if it rises, more goes into the battery than planned, if it falls below the cap, nothing is diverted; the next run recomputes.

**Real data only:** substitute values and quarter hours without a value count neither as source nor as target; if the demand lies only in substitute values, the ac field stays at 100. In emergency mode precharge is off. Nothing is diverted in a quarter hour with a planned discharge — charging and discharging at once only costs the round trip. Precharge typically engages on days with a clean grid but little own PV surplus, not on sunny days, since the plan leaves nothing unserved there. It does not affect the wallbox.

---

## Wallbox (optional, off by default)

With `wallbox_enabled: true` `dirt_shift` switches a wallbox relay via a Tasmota device. It knows no charging demand (amount, deadline); if no car is connected, switching on does nothing.

Every run applies the same formula, for switching on as for keeping on (`wallbox_decide`):

```
should_on = cleanliness condition  OR  energy condition  OR  voltage condition
```

| Condition | Check | Charges from |
|---|---|---|
| Cleanliness | rank of the quarter hour ≤ `wallbox_cleanest_pct` % **and** `dirt%` ≤ `wallbox_absolute_max` | grid |
| Energy | spare energy without PV surplus > `headroom` | battery surplus |
| Voltage | minimum of Vbat over 15 min ≥ 3.375 V/cell **and** measured PV > `basic_load` | PV surplus |

- **Cleanliness** is a rank over the window's quarter hours with real data, not a share of the median, because `dirt%` is signed (`_dirt_rank_pct`). Substitute values do not count: they are today's values and say nothing about tomorrow. Before the next day is published, the rank is therefore taken over the rest of today only. The battery mode plays no part in it.
- **Energy** takes the spare energy from a second plan computed **without** the expected PV surplus: a running wallbox would eat exactly that surplus. `headroom` is `WALLBOX_ENERGY_ON_FACTOR` (2) × `margin` for switching on, 1 × for holding (`margin` = `wallbox_typical_power` × ¼ h), against flapping (`wallbox_energy_ok`).
- **Voltage** applies only with actual PV surplus (measured PV of the last 15 min above the hour's house consumption): without surplus nothing is curtailed, so a full battery on the plateau holds the wallbox neither at night nor on dull afternoons. The hysteresis is narrow — switching on from 3.375, holding down to 3.35 V/cell — so the holding band stays above the LiFePO₄ plateau and the 15-minute minimum still detects a real discharge load (`wallbox_voltage_ok`).

**Minimum duration:** once `dirt_shift` has switched the wallbox on, it stays on for at least `wallbox_min_slots` quarter hours (default 2), counted from the start of the quarter hour it was switched on in, even if no condition holds any more (`wallbox_hold_left`). This avoids switching on and off every quarter hour at a threshold. The switch-on time is kept in the owner marker (`on_since`). While held, battery-side protection applies as on the cleanliness condition alone.

**Missing data:** if a path's input is missing (battery content, voltage), only that path drops out; the others keep deciding. If no path can decide, the relay stays as it is.

### Battery-side protection

The wallbox decision is made **before** the timer line is written and feeds into the mode:

```
wallbox running  AND  mode free or limit  AND  not the voltage condition
  →  budget = the quarter hour's planned energy
              + spare energy without PV surplus, if the energy condition holds
     mode limit (stop if the budget is below 1 Wh); a plan budget smaller than that stays
```

In free mode discharge would be unlimited, and a limit budget contains an allowance for the house load's scatter; either would let the car use up the plan. This way the battery gives only the planned share, on the energy condition plus exactly the spare energy it switched on for; the grid carries the rest of the car. This also applies during the hold time (`wallbox_min_slots`) with no condition holding. Only the voltage condition is exempt: the battery is full and PV in surplus, and what the car takes would otherwise be curtailed. Stop stays stop. The `-v` output shows `[wallbox: battery limited to plan, car on the grid]` or `[wallbox: battery limited to plan + spare]`.

### Wallbox without an effective timer

The wallbox is controlled independently of the timer: also with `disable_zeroinput_timer: true` in `dirt_shift.conf` or `discharge_timer: false` in `zeroinput.conf`. Battery-side protection is then missing, though; the car can empty the battery. The energy condition still checks the spare energy.

### Owner marker

`dirt_shift` only switches off what it switched on itself. `dirt_wallbox_marker.json` holds `dirt_shift_on` (own relay) as well as `energy_on` and `voltage_on` (hysteresis states, kept separately so no holding threshold props up a relay switched on by someone else). On the first run a relay that is already on counts as foreign. A manually switched relay is taken over as soon as a quarter hour meets the conditions, and can then be switched off normally. A manual switch while the marker is already set cannot be detected.

### Switching with verification

Direct `Power{output}` command, then a query of the actual relay state: up to 3 attempts 30 s apart (`wallbox_switch`). Only a verified change updates the marker. An unreachable Tasmota device can therefore delay the run by up to ~90 s, including the writing of the timer line.

---

## Output: timer.txt

```
YYYY-MM-DD HH:MM:00 <discharge-W> <ac> <energy-Wh>
```

Fields separated by exactly one space; values > 100 count as watts, ≤ 100 as percent.

| Mode | Line |
|---|---|
| free | `100 <ac> -1` |
| limit | `<limit_discharge_rate> <ac> <budget>` |
| stop | `000 <ac> 000` |

`ac` is 100 (%), except during precharge: then the inverter cap in watts, or 0. `-1` is the "unlimited" sentinel zeroinput recognises. zeroinput resets its energy counter on every new line; since `dirt_shift` writes every quarter hour, each quarter hour gets its own budget. Only the current quarter-hour slot is written (`write_timer`); zeroinput always applies the last line that has already begun.

**DISABLED timer:** if `discharge_timer` is `false` in `zeroinput.conf`, the line is still written, but every run reports that zeroinput does not apply it. The wallbox is still controlled.

---

## Failsafe

If a run limits, stops or throttles, an "all allowed" line (`100 100 -1`) follows 30 minutes later. While `dirt_shift` keeps running, the limit is renewed every 15 minutes; if it fails, the limit lifts itself.

---

## Exporting grid dirtiness

If `vz_dirtiness_uuid` is set, every run writes the `dirt%` value of the current quarter hour into that volkszaehler.org channel via HTTP POST, timestamped at the start of the quarter hour, plus the value of the quarter hour just ended one second before the boundary; the curve thus shows flat steps instead of ramps (`write_dirtiness_to_vz`). That value is the one the ended quarter hour was exported with at its start, even if the hourly fetch has revised it since.

Each of the two points is written **once** (`_export_dirtiness`). What volkszaehler.org already holds, `dirt_shift` knows from its own successful writes, kept in the cache as `exported` (the quarter hour, the value written, whether its value and the closing point of the one before have arrived; kept under `-avgnew` too). Another run in the same quarter hour, a manual run say, does not write again — volkszaehler.org accepts only one value per timestamp — and the closing point at the next boundary carries the value written first. A failed write is retried by the next run in the same quarter hour.

With converted SMARD values the four quarter hours of an hour form a single step. When the power signal returns after an outage, the curve jumps at that boundary. A jump without a matching change in the weather therefore indicates a change from SMARD to the power signal; which sources apply is named in the `-v` output and the logfile. Nothing is exported in emergency mode. A failure is reported only with `-v`.

---

## Output: pv_forecast.json

Once per calendar day `write_daily_pv_forecast` writes next to `dirt_shift.py` (fixed name `PV_FORECAST_FILE`, not configurable):

```json
{"datum": "2026-09-29", "pv_forecast_kwh": 23.4}
```

`pv_forecast_kwh` is the weather-scaled PV forecast summed over the **whole calendar day** (hours 0–23). Its own date serves as the marker whether today has already been written; if data is missing, the next run tries again. `dirt_shift` never reads the file itself. Field name and meaning match the `pv_forecast_kwh` field of the [Ortsnetz-Auslastung](https://github.com/thomaslehmann1234/datenerfassung-ortsnetz-auslastung) API it is meant for; a vzlogger cron script of that project reads the value and transmits it together with the grid voltage values.

---

## Output: -v, -w, -g and -debug

A complete run with `-v -w -g` is shown in the [console output](dirt_shift_console_output.md).

| Switch | Output |
|---|---|
| none | errors and warnings only, including a failed wallbox switch |
| `-v` | data sources, battery content, hourly table, plan and mode, timer lines written |
| `-w` | wallbox: the three conditions, the decision, messages about the Tasmota device; alone or together with `-v` |
| `-g` | graph of the grid dirtiness over the window (see below); alone or together with the others |
| `-debug` | additionally the raw data (see below); includes `-v` and `-w` |

A configured `logfile` enables `-v`, with `wallbox_enabled` also `-w`.

The last line under `-v` names the version (`dirt_shift 2.2 done.` with the time). Dates appear in the output as `today`, `tomorrow` or `yesterday`, relative to the day of the run, otherwise as `YYYY-MM-DD` (`_day`); only the timer lines, the run's own timestamps and the raw data under `-debug` stay numeric.

**Query lines** — when the consumption mean (hourly) and the PV curve (once a day from 04:00) are recomputed, one line each, otherwise `using cached averages from …` or `using cached PV curve from …`:

```
query volkszaehler.org: 7 days consumption 2026-11-22 16:00 .. today 16:00, 7 complete
```

Incomplete days are appended with their start and row count (`incomplete: 2026-11-26 16:00 (24 rows)`).

**Battery content:** `battery content 3792 Wh (volkszaehler.org, min voltage 47.0 V, latest 52.0 V)`.

**Grid data line** — on every run, how the window is composed, e.g.:

```
grid data: Energy-Charts (fetched today 08:00) until today 23:45, SMARD (fetched today 08:00, converted with rest 5.5 GW) until tomorrow 07:45
```

Per source the fetch time and the start of the last quarter hour it supplies in the window, for SMARD `rest`, the power used for the conversion (see "Conversion" in the CO₂ intensity profile section); `substitute values for the rest` following means the window contains substitute values. On a refresh it is preceded by `Energy-Charts data refreshed` or `Energy-Charts refresh failed — using cached data as far as it reaches`, and where applicable `SMARD data refreshed (days)`.

**Plan lines:**

```
content 705 Wh (7%)   plan 635 Wh in 5 slots down to dirt% 80, unserved 14678 Wh, spare 0 Wh
now: dirt% 80   demand 162 Wh   planned 0 Wh   =>  mode: STOP
```

- `plan` — total planned energy, number of planned quarter hours and the lowest `dirt%` value the battery reaches down to (real data only).
- `unserved` — demand the plan does not cover (without substitute values).
- `spare` — spare energy (see Discharge plan).
- `now` — values of the current quarter hour, the mode, with `(budget N Wh)` for limit. Additions in square brackets explain a deviation, e.g. `[wallbox: battery limited to plan, car on the grid]`.

With precharge enabled (except in emergency mode), a line shows where precharge may cap the PV pass-through:

```
precharge: gap 14.6 points, pvpt at dirt% <= 56 (dirtiest unserved: 71 today 16:00)
```

The minimum gap (`precharge_round_trip_gap`) and the ceiling: only a quarter hour cleaner by at least that gap than the dirtiest unserved one with real data can divert (`_precharge_threshold_line`). Whether one below it actually diverts also depends on the room in the battery until then and on its being among the cleanest needed. With nothing unserved: `nothing unserved — pvpt untouched`. If the current quarter hour diverts, `precharge: N Wh into the battery this slot, ac capped to X W` or `inverter off (ac 0)` follows.

**Hourly table** (`_hourly_debug_table`): a header line `dirt% source: ...` with the sources (`Energy-Charts`, `SMARD`, `Energy-Charts + SMARD`, or `model` in emergency mode), then 24 rows chronologically from the current hour, wrapping past midnight. If the current hour has already begun, a 25th row follows: the same hour of tomorrow, with only its quarter hours before the current one (the end of the window) and their plan.

- `balance` = `exp_PV − basic_load`, at night too.
- `dirt% by quarter` — the hour's four quarter-hour values; in the current hour, past quarter hours stay blank.
- Before the current quarter hour's value: `*` exported, `!` export failed.
- A leading `.` on `rad_Wm2` or on a `dirt%` value: no own data for that time of tomorrow yet (substitute value).
- A leading `~` on a `dirt%` value: converted SMARD value.
- `plan` — the energy allotted to the hour in Wh, `-` for none.
- Sum line: sums of `exp_PV`, `basic_load`, their difference, the average `dirt%` and the sum of the plan; the latter equals `plan … Wh` in the plan line.

**Timer lines:** `timer: …` for every line written, two when limiting (current quarter hour and the release 30 minutes later).

**Wallbox (`-w`):** four lines `wallbox: dirt_ok …`, `energy_ok …`, `voltage_ok …`, `should_on … action: …` (example in the installation guide), plus messages such as `tasmota status query failed` or `voltage path skipped`.

**Graph (`-g`):** `dirt%` per quarter hour of the window as a text graph, one column per quarter hour starting with the current one (96 columns). The y axis always has 20 rows on a fixed scale in steps of 5 from 0 to 95, so the level can be read at a glance and compared from run to run. Each row has four evenly spaced heights 1.25 points apart; a value is drawn at the nearest one. Taking the 80 row: around 80 on the lower row boundary (79.375 to below 80.625), drawn as `▁` in this row and `▔` at the top of the 75 row, so the pair reads as one line on the boundary; around 81.25 as `▄`, around 82.5 as `■`, around 83.75 as `▀`. Values below 0 sit on the lower boundary of the bottom row, 100 and above on the upper boundary of the top row. This applies to real grid data (Energy-Charts or converted SMARD). Substitute values are only rough copies and get no finer resolution: `□` (empty square) in the row of their 5-point band (84 in the 80 row), below 0 in the bottom row, 95 and above in the top row. The axis carries a `+` at every full hour with the hour below it. With `wallbox_enabled`, an `=` on the axis marks every quarter hour in which the wallbox's cleanliness path would switch on, judged from this run and over real data only; the energy and voltage paths depend on the battery and PV at that moment and do not appear, nor does the minimum duration `wallbox_min_slots`. A configured `logfile` does not enable `-g`.

**Raw data (`-debug`):** one line `begin … end … rows` per day of the queries, `basic_load by hour`, `PV curve by hour`, on the hourly refresh `Energy-Charts ratio by quarter hour (today)` and `SMARD ratio by hour (date)` or `SMARD: today and tomorrow already cached, not fetched`, the line `grid cache: …` (what the cache of both sources holds for today and tomorrow, Energy-Charts in quarter hours, SMARD in hours, and the `rest` SMARD would be converted with, with the quarter hour it comes from — see "Conversion" in the CO₂ intensity profile section; it is only used where SMARD fills in), `dirtiness: this slot already written …`, and before the timer lines the timer file's path (`timer file: …`).

---

## Error behaviour

Missing data drops only the affected part wherever possible:

| Missing | Consequence |
|---|---|
| Battery content | battery free, wallbox still controlled via the other paths |
| Power signal | cached values as far as they reach, then converted SMARD |
| Power signal and SMARD | both sources' cached values for their date, otherwise emergency mode |
| Radiation forecast | unscaled reference curve |
| SMARD consumption forecast | profile of the most recent available day |
| volkszaehler.org unreachable | cached means and PV curve; since battery content is missing, battery free |

Only if no complete days are available for averaging, volkszaehler.org is unreachable and no cached means exist, or neither grid data nor weather is available, does `dirt_shift` abort. Before that it writes an "all allowed" line with the current date (`write_free_timer`), except with `disable_zeroinput_timer: true`; the wallbox relay is left untouched. If not even `zeroinput.conf` is readable, only the error message remains.

---

## Configuration

`dirt_shift.conf` holds the path to `zeroinput.conf` and its own parameters; `zeroinput.conf` is never modified.

Read from `zeroinput.conf`:

- `discharge_t_file` — path of the timer file (relative to `zeroinput.conf`)
- `cell_count` — number of cells for the voltage thresholds (default 16)
- `discharge_timer` — whether zeroinput applies the timer file; if the key is missing, it counts as active

In `dirt_shift.conf`:

| Key | Meaning | Default |
|---|---|---|
| `zeroinput_conf` | path to `zeroinput.conf` | `../zeroinput.conf` |
| `vz_host_port`, `vz_chans` | volkszaehler.org host and channel UUIDs | — |
| `vz_dirtiness_uuid` | channel for the dirtiness export, empty = off | empty |
| `average_days` | days for the `basic_load` mean | 7 |
| `day_weights_pct` | weight per day, index 0 = oldest; equal weights if the length is wrong | `[200, 100, 100, 100, 100, 150, 200]` |
| `limit_discharge_rate` | watt cap in limited quarter hours | 3000 |
| `latitude`, `longitude` | location for the clear-sky model and weather | 51.0 / 10.0 |
| `PV_to_bat_efficiency`, `bat_to_AC_efficiency` | efficiencies in % for energy content, plan and round-trip loss | 98 / 90 |
| `max_days_empty_battery` | search depth for the empty anchor in days | 7 |
| `battery_capacity_wh` | usable capacity; simulation in the plan, precharge, state of charge, negative warning; 0 = no ceiling | 5000 |
| `disable_zeroinput_timer` | write no timer file (not even after an abort); battery unsteered, wallbox still controlled | `false` |
| `logfile` | mirrors the output into a file and enables `-v`, with `wallbox_enabled` also `-w`; empty = off | empty |
| `precharge_enabled` | precharge path; `false` guarantees `pvpt` | `false` |
| `round_trip_margin` | cost/cleanliness for precharge, ≥ 1.0 | 1.5 |
| `wallbox_enabled` | wallbox control | `false` |
| `wallbox_ip`, `wallbox_output` | Tasmota device and relay number | —, `"1"` |
| `wallbox_cleanest_pct` | rank threshold for the cleanliness condition in % | 30 |
| `wallbox_absolute_max` | absolute `dirt%` ceiling for the wallbox | 50 |
| `wallbox_typical_power` | typical charging power in W for the energy condition | 2000 |
| `wallbox_min_slots` | minimum on-duration in quarter hours, 1 = none | 2 |

The help texts for every key are the `*_help` entries in `dirt_shift.conf`.

---

## Command-line options

- `-v` — verbose output with hourly table and timer lines
- `-w` — wallbox output
- `-g` — graph of the grid dirtiness
- `-debug` — additionally the raw data (includes `-v` and `-w`)
- `-avgnew` — fetch all caches fresh
- `-html` — HTML header/footer around the output
- `-h` — short help with version number
