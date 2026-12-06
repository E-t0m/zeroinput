# dirt_shift — Overview
*v2.2*

## Purpose

`dirt_shift` shifts the discharge of a PV home battery into the quarter hours with the highest
CO₂ intensity of the grid. The German electricity mix is dirty in the evening, at night, and in the early
morning (little PV, high load, fossil peaking plants) and clean during the day. Being able to
choose *when* the battery covers consumption instead of the grid saves the most emissions in
the dirtiest quarter hours. `dirt_shift` therefore steers the available battery content into exactly
those quarter hours.

The program does not control the battery itself: every fifteen minutes it writes a `timer.txt`,
which **zeroinput** reads and acts on. PV pass-through to the house is left untouched as a rule
— only battery discharge is limited. The only thing `dirt_shift` switches directly is the
optional wallbox.

## Data basis

Every run brings together: the **house load** (7-day average from [volkszaehler.org](https://volkszaehler.org/)), the current
**battery content** (reconstructed from charge/discharge energy since the last sustained empty
state, hardened against brief voltage outliers and sensor faults), the **PV forecast**
(empirical system curve, scaled by the radiation forecast of [Open-Meteo](https://open-meteo.com/)), and the **grid CO₂
intensity** (the renewable share of load from the [Energy-Charts power signal](https://www.energy-charts.info/)
(Fraunhofer ISE, CC BY 4.0), with the day-ahead forecast of [SMARD](https://www.smard.de/)
(Bundesnetzagentur) always kept alongside). Missing data is cushioned in stages: if the power
signal fails, its cached values keep counting, then SMARD fills in, converted to the power
signal's scale so there is no jump; if SMARD's load forecast is missing, the most recent
available day's profile substitutes for it. If no source covers the window, an
**emergency mode** models a relative dirtiness curve from solar and wind forecasts (Open-Meteo)
together with a fixed nationwide load profile — clearly flagged, never mistaken for real data.
Only when even the weather cannot be fetched does `dirt_shift` leave an "all-allowed" timer
behind, so zeroinput is never blocked by a stale limit. A reconstructed battery content that
falls physically impossibly below "empty" independently triggers a warning that roughly
distinguishes a faulty component (e.g. an inverter that requests power but does not deliver it)
from a conversion efficiency set too low.

## Grid dirtiness per quarter hour

Each quarter hour's ratio of renewable generation to load yields a dirtiness value, over a
rolling 24-hour window starting at the current quarter hour. The Energy-Charts power signal
delivers quarter-hour values, SMARD hourly values that apply to their four quarter hours.

## Discharge plan

On every run `dirt_shift` distributes the battery content over the quarter hours with demand,
the dirtiest first, then the next dirtiest and so on. A simulation of the battery content
checks that no later planned quarter hour is left short, and takes the expected PV surplus
into account: whatever charging beyond the capacity would curtail is spent before it. The time
span follows by itself:

- **battery suffices** (often in summer) → it covers everything up to the next recharge, there
  is nothing to distribute.
- **battery does not suffice** (often in winter) → it goes only into the dirtiest quarter hours;
  the rest of the demand runs on the grid.

The mode for the current quarter hour follows from that:

- **nothing planned** → no discharge, so the content stays available for the dirtier quarter
  hours.
- **planned, no dirtier planned quarter hour ahead** → free discharge.
- **otherwise** → capped to the planned energy, with an allowance that grows with the dirtiness.

The cap works two ways: as a power limit (watts) and as the quarter hour's energy budget from
the plan. That pushes both a brief load spike and a sustained higher load onto the grid instead
of the battery.

## A day in operation

<picture>
	<source media="(prefers-color-scheme: dark)" srcset="../screenshots/dirt_shift_day_dark.png">
	<img src="../screenshots/dirt_shift_day.png" alt="dirt_shift on a December day">
</picture>

A Saturday in December, recorded in volkszaehler.org. Purple is the grid dirtiness (right axis), red the grid import, yellow the PV power and green the feed-in of the inverters; PV and feed-in are plotted downwards. Precharge was active.

- **Morning, dirtiness 84 to 74 %:** The feed-in follows the PV power.
- **11 am to 2 pm, dirtiness 71 to 74 %:** These are the least dirty hours of the day. The feed-in stays at zero (precharge), all of the PV power charges the battery, about 2.6 kWh. During this time the house draws its power from the grid.
- **2 pm to 4 pm, dirtiness rises to 86 %:** The feed-in largely follows the PV again.
- **From 4 pm, dirtiness 86 to 87 %:** The grid is at its dirtiest. The battery discharges, from 4:15 to 4:45 pm at full power (1.8 kW), then limited by the plan. The quarter hour from 5:30 pm was at 86 %, just below the following ones at 87 %; the battery content was not enough for all of them, so it went to the dirtier ones, and the feed-in pauses for a quarter hour. From about 6:30 pm it fades out, and the battery is empty at about 8 pm.

The energy stored in the battery thus replaces grid power in the dirtiest hours of the day instead of the least dirty ones: it was charged at midday at 71 to 74 % and discharged from 4 pm at 86 to 87 %.

## Optional extra features

**Wallbox.** `dirt_shift` can switch a wallbox's relay via a Tasmota device whenever one of
three — mutually independent — conditions holds: the quarter hour ranks among the cleanest of
the window, the battery has energy left over that no planned quarter hour needs, or the battery
is full while PV is producing surplus. If the reading a path needs is missing (e.g. the battery
content), only that path drops out; the others keep deciding. Only if none of the three can
decide is the relay left unchanged. A car has to be charged from the grid one way or another —
the point is to pick the cleanest time for it. While the wallbox charges, the battery gives only
its planned energy, plus any energy left over; the rest of the charging current comes from the
grid rather than using up the plan for the dirty quarter hours. Only a relay `dirt_shift` switched on itself
is switched off again; a manual charge is left alone. The wallbox is controlled even while the
timer is disabled.

**Precharge.** Can be switched off; switched off, PV always goes to the house first. Switched
on, PV can be steered into the battery instead of the house in clean quarter hours; the house
then imports from the grid during that time, so more charge is available for dirty quarter
hours the plan could not serve otherwise. That costs the round-trip loss and only pays off while
the battery would not suffice for everything anyway — on windy, dull days rather than sunny
ones. The `round_trip_margin` setting decides how clear the CO₂ gain must be: close to 1 as
clean as possible, larger more economical. Precharge uses real grid data only and is off in
emergency mode. The inverter cap is written in watts; when nearly all of the PV is to be
diverted, zeroinput switches the inverter off for the quarter hour.

## Operation

Invoked every fifteen minutes via cron. `-v` shows battery level, plan, mode and the hourly
overview table with the quarter-hour values, `-w` the wallbox, `-debug` additionally the raw data. All installation-specific values live in
`dirt_shift.conf`; shared values are read by `dirt_shift` from `zeroinput.conf` without being
changed there. Once a day, `dirt_shift` also writes `pv_forecast.json` with the day's total PV
forecast in kWh — a pure side output for the
[Ortsnetz-Auslastung](https://github.com/thomaslehmann1234/datenerfassung-ortsnetz-auslastung)
project, with no effect on `dirt_shift`'s own control.
