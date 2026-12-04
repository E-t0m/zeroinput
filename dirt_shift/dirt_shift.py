#!/usr/bin/python3
# -*- coding: utf-8 -*-
# indent size 4, mode Tabs
#
# dirt_shift.py — shift battery discharge into quarter hours of high grid CO2 intensity
#
# Motivation: the CO2 intensity of the German grid mix varies over the day. It is
# higher in the evening and at night (PV gone, evening load high, fossil peaking)
# and in the early morning until enough PV is available; it is lower around midday.
# Where one can choose WHEN the battery covers the load instead of the grid, doing
# so during the high-intensity hours avoids the most CO2. The available battery
# content is therefore directed into those hours, most strongly into the highest-
# intensity ones.
#
# CO2 intensity is a property of the GRID and does not depend on the installation.
# The installation (PV, consumption, battery content) only determines the AMOUNT
# of energy available and required overnight.
#
# This is a standalone tool. It queries volkszaehler.org for basic_load/PV averages
# and battery content, derives the CO2-intensity profile in quarter hours from
# day-ahead grid data (Energy-Charts 'Stromampel', SMARD filling in), and writes the
# same timer.txt interface zeroinput reads for discharge control. Optionally it
# also switches an EV wallbox directly (Tasmota relay), independently of the
# timer.
#
# Concept (see comments at each step):
#   1. intensity profile: the forecast renewable share of load gives a
#      renewables/load ratio per quarter hour over the rolling 24 hours from
#      the current slot; dirt% = (1 - ratio) * 100. Energy-Charts first, fresh
#      or cached; SMARD's wind+solar generation and load, converted to the
#      Energy-Charts scale, wherever that has nothing (see
#      compose_grid_window). If neither covers the window, the profile is
#      modelled from the weather forecast (see emergency_grid_data). Only if
#      that fails too does dirt_shift abort, leaving an all-allowed timer.
#   2. discharge plan (see plan_discharge): every quarter hour with a
#      deficit (basic_load above expected PV) is a candidate; the battery
#      content is handed out to them in order of falling dirt%, dirtiest
#      first, while a simulation of the battery content (charge from
#      expected PV surplus, capped at battery_capacity_wh or the content,
#      whichever is higher) checks that no
#      later quarter hour is left short. The time span needs no setting:
#      energy that a coming PV surplus would refill anyway is spent before
#      it, energy with no refill in sight goes only to the dirtiest quarter
#      hours. Substitute values (tomorrow not yet published) come last.
#   3. current quarter hour (see slot_decision): nothing planned -> 'stop';
#      planned and no dirtier planned quarter hour ahead -> 'free';
#      otherwise 'limit' with the planned energy as its budget, raised the
#      more the closer the slot sits to the dirtiest planned one, plus the
#      spare energy, and the rate cap limit_discharge_rate. A running wallbox
#      bounds the battery to the plan (see main()).
#   4. pvpt (direct PV pass-through) is always granted, except for the
#      optional precharge path (see precharge_divert): PV is diverted into
#      the battery in a quarter hour that is cleaner, by at least the
#      round-trip loss times round_trip_margin, than a quarter hour later on
#      the plan cannot serve — as far as the battery has room until then.
#   5. runs every 1/4h, re-writing timer.txt with fresh battery content and plan.

from json import load as json_load
from json import dump as json_dump
from os.path import join, dirname, isabs, normpath
from datetime import datetime, timedelta
from time import time, sleep
from requests import get, post
from sys import argv as sys_argv
import sys

VERSION = '2.2'	# shown by -h and in the last -v line, so every log records which release ran; the specs and guides carry the same number

if '-h' in sys_argv or '--help' in sys_argv:
	print('dirt_shift %s' % VERSION)
	print(' -v\t\tverbose console output: data sources, plan, mode, hourly table, timer lines\n',
	      '-w\t\twallbox output: the three paths, the decision, Tasmota messages\n',
	      '-g\t\tgraph of dirt% over the 96 quarter hours of the rolling window\n',
	      '-debug\t\tadditionally the raw data (implies -v and -w)\n', '-html\t\thtml header/footer\n',
	      '-avgnew\t\tforce a fresh 7-day average, PV curve, radiation forecast and grid data query')
	exit(0)

PV_CURVE_DAYS       = 14	# days of history for the PV reference curve (see get_pv_curve); independent of average_days
PV_CURVE_PERCENTILE = 95	# percentile of the daily hourly PV values used as the reference (close to the peak without one record day skewing it)
PV_CURVE_REFRESH_HOUR = 4	# local hour from which the once-daily curve refresh may run (quiet, pre-sunrise; no same-day PV data yet to compete with)
CLEAR_SKY_A          = 1098.0	# Haurwitz (1945) clear-sky GHI model coefficient, W/m^2
CLEAR_SKY_B          = 0.059	# Haurwitz clear-sky GHI model exponent coefficient
AMPEL_URL = 'https://api.energy-charts.info/signal?country=de'	# Energy-Charts 'Stromampel' (Fraunhofer ISE, CC BY 4.0): renewable share of load in percent, 15-minute steps, from today's midnight until the forecast ends — the primary grid source (see compose_grid_window)
AMPEL_TIMEOUT_S = 15	# HTTP timeout for the Energy-Charts request
GRID_MIN_HOURS = 20	# a SMARD day counts only with at least this many hours of generation and load data (SMARD publishes whole days; fewer means a broken or partial batch)
SMARD_REGION        = 'DE'		# SMARD region code (see the SMARD API's region parameter)
SMARD_FILTER_WIND_SOLAR = 5097	# 'Prognostizierte Erzeugung: Wind und Photovoltaik' (day-ahead, combined)
SMARD_FILTER_LOAD       = 411	# 'Prognostizierter Verbrauch' (day-ahead) — less firmly confirmed than the generation filter, but the fallback below covers a wrong/broken value
SLOT_MINUTES = 15	# length of one timer slot in minutes — the cadence dirt_shift is meant to run at (cron 0,15,30,45) and the granularity of every quantity below that is 'per slot': the timer line's own timestamp, the energy budget per slot, the wallbox's typical-draw margin and its voltage window. Changing it here changes all of them together; the cron entry has to be changed to match
VZ_TIMEOUT_S = 30	# HTTP timeout (seconds) on every volkszaehler.org request. Without one, requests.get blocks forever if volkszaehler.org accepts the connection but never answers (overloaded, wedged), and dirt_shift hangs with no error — while cron keeps starting a fresh hung process every 15 minutes. 30 s is generous for a slow answer yet well under the run interval, so a stuck query fails the run cleanly instead of hanging it
PV_FORECAST_FILE = 'pv_forecast.json'	# fixed filename (not configurable, no path) for the once-a-day total-PV-forecast side output — see write_daily_pv_forecast. Always resolved relative to dirt_shift.py's own directory
SLOT_HOURS   = SLOT_MINUTES / 60.0	# same value as a fraction of an hour, for the Wh/W conversions
SLOTS_PER_HOUR = 60 // SLOT_MINUTES	# slots per hour; hourly values (basic_load, expected PV, SMARD) fill their slots alike
SLOTS_PER_DAY  = 24 * SLOTS_PER_HOUR	# length of every slot list (grid ratio, plan), indexed by slot of day — see slot_of_day

WALLBOX_V_ON_PER_CELL  = 3.375	# per-cell voltage the battery must not have dropped below over WALLBOX_V_WINDOW_MIN for the voltage path to switch the wallbox ON (54.0 V at 16S) — a full battery under no meaningful discharge load
WALLBOX_V_OFF_PER_CELL = 3.35	# per-cell voltage the voltage path releases at once engaged (53.6 V at 16S) — the lower half of the hysteresis, bridging measurement noise and brief clouds. Deliberately close to the ON threshold: the band must stay ABOVE the LiFePO4 plateau, or the minimum-over-the-window test can no longer see a real discharge load (such as the wallbox drawing from the battery) and the path would hold for as long as the battery sits anywhere in the plateau, i.e. almost until empty
WALLBOX_V_WINDOW_MIN   = SLOT_MINUTES	# minutes of battery voltage history the ON/OFF thresholds are checked against (the minimum over that span, not the latest sample): 'never dropped below' captures a full battery AND the absence of a real discharge load in one test, which a momentary reading taken mid-spike would not. One slot, so each run judges the span it is itself deciding for
VZ_WINDOW_LAG_H = 1	# hours by which every 24-hour volkszaehler.org window of get_average and get_pv_curve ends before the current hour. volkszaehler.org does not yet return the hour that has just closed, so a window ending at the current hour comes back one value short and fails the completeness check — the most recent day, the one day_weights_pct weights as 'yesterday', would never count. Ending one hour earlier keeps every window complete
WALLBOX_ENERGY_ON_FACTOR = 2	# multiple of 'margin' (one slot of wallbox_typical_power, SLOT_HOURS) the energy path demands as headroom to switch the wallbox ON, dropped back to a single margin once it is itself holding — the hysteresis of that path. Without it, switching on with only a few Wh to spare is self-defeating: the wallbox draws roughly one margin plus house load per run, so the next run 15 min later finds the check failed and switches straight back off. Expressed as a factor rather than a fixed Wh value so it scales with the actual wallbox power — the flapping period is the run interval, so the headroom that matters is measured in run-lengths of charging.
EMPTY_MIN_DURATION_S = 120	# how long battery voltage must STAY at/below the empty threshold to count as a real empty state and anchor the content integration. A brief dip — a load spike, an inverter start, a momentary outage — pulls the voltage under the threshold for a second or two while the battery is nowhere near empty; anchoring there would start the integration from a false zero and read content far too low ever after. A genuine empty state persists (the battery really is flat), a dip recovers at once, so the distinguishing feature is duration
IMPLAUSIBLE_V_PER_CELL = 2.5	# any battery voltage below this per cell (2.5 V = 40 V at 16S, the LiFePO4 discharge cut-off where every BMS disconnects) cannot be a real state — it is a sensor fault, a dropped connection, or a read error. Such samples are discarded on read, so they can neither be mistaken for an empty-battery anchor (even a sustained one, which the duration test alone would accept) nor pull latest_voltage down
NEG_CONTENT_WARN_FRACTION = 0.05	# fraction of battery_capacity_wh below zero at which a negative reconstructed content raises a warning. A content below empty is physically impossible, so a clear breach means more discharge was counted than charge since the last empty state — an inverter logging demand it did not deliver (tripped RCD, blown fuse, failed unit), or an anchor too many days back with accumulated efficiency drift. Small negatives just above zero are normal integration noise right after an empty state and must not cry wolf, hence a fraction of capacity rather than a raw 0

# ── emergency data (no grid source covers the window, not even from cache) ──
# When real grid data cannot be had at all, the dirtiness is MODELLED from
# weather instead of left to the free timer: renewables = solar (the radiation forecast)
# + wind (fetched with it, see get_radiation_forecast), load = a fixed normalised profile of
# the GERMAN grid load (not the house — see EMERGENCY_LOAD_PROFILE). Only the
# SHAPE across the day matters, since the plan ranks the slots; absolute
# levels are irrelevant. Always clearly flagged; only ever a fallback.
EMERGENCY_LOAD_PROFILE = [			# normalised German grid load by local hour (0..23), ~0.6 night trough to 1.0 evening peak. Weekday shape; weekends are flatter but the ranking is similar enough for a fallback. Empirical, not site-specific
	0.62, 0.58, 0.56, 0.55, 0.57, 0.63, 0.75, 0.88, 0.95, 0.97, 0.98, 0.99,
	0.97, 0.94, 0.92, 0.91, 0.93, 0.97, 1.00, 0.98, 0.92, 0.83, 0.74, 0.67]
EMERGENCY_WIND_V_CUTIN  = 3.0	# m/s (100 m): below this a turbine produces nothing
EMERGENCY_WIND_V_RATED  = 12.0	# m/s (100 m): at/above this the fleet is treated as saturated (index 1.0); the cubic ramp runs between cut-in and rated
EMERGENCY_WIND_WEIGHT   = 1.0	# how much a saturated wind index counts against a clear-sky solar index of 1.0 — roughly equal annual shares in the German mix, so 1.0. Grid load is normalised to peak 1.0, generation to the same scale
EMERGENCY_SOLAR_WEIGHT  = 1.0	# clear-sky solar index at local noon in high summer ~1.0; wind and solar therefore both range 0..~1 and sum into a generation index compared against the 0..1 load profile

def write_free_timer(path):
	"""On any hard error, write an 'all allowed' timer so zeroinput is never
	blocked by a stale/missing dirt_shift limit: full discharge, full pvpt,
	practically unlimited energy. Dated with today's real date — once the day
	is over, zeroinput's timer parser (which applies every already-past line
	in file order, stopping only at the first future one) simply keeps this
	line's values as the last one it saw, so the free state persists on its
	own without needing to be rewritten daily."""
	try:
		with open(path, 'w') as fo:
			fo.write('# %s  (dirt_shift FALLBACK — config/data error, no limit)\n'
			         % datetime.now().strftime('%Y-%m-%dT%H:%M:%S'))
			fo.write('%s 00:00:00 100 100 -1\n' % datetime.now().strftime('%Y-%m-%d'))
	except Exception:
		pass


def die(msg, timer_path=None):
	"""Hard abort. If the timer path is known, leave an all-allowed timer so
	zeroinput is never blocked by a stale limit. Deliberately does NOT touch
	the wallbox relay: a run that cannot decide (missing data) must leave the
	relay exactly as it is — see main(), where a missing input only drops its
	own wallbox path rather than aborting, so die() is reached only when the
	battery side itself cannot be steered. With disable_zeroinput_timer set,
	no timer file is written here either — that switch applies to every
	write, the fallback included."""
	print('dirt_shift: %s' % msg)
	if timer_path and not conf.get('disable_zeroinput_timer', False):
		write_free_timer(timer_path)
	exit(1)


try:
	with open(join(dirname(__file__), 'dirt_shift.conf'), 'r') as fi:
		conf = json_load(fi)
except Exception:
	# dirt_shift.conf itself is missing/broken — the timer path is unknown,
	# so only a plain abort is possible.
	print('dirt_shift: error reading config file dirt_shift.conf - create it from dirt_shift.conf.starter')
	exit(1)


class _Tee:
	"""File-like object duplicating every write to the console and an
	optional logfile — this is the only place logging is handled, so every
	existing print() (-v, -w, -debug, -html, error messages, all of it) is
	captured automatically without touching any call site. A write that
	fails against the logfile (disk full, permission lost mid-run, ...)
	falls back to the console alone rather than aborting the run — an
	unwritable logfile must never be the reason timer.txt doesn't get
	written."""
	def __init__(self, console, logfile):
		self.console, self.logfile = console, logfile
	def write(self, data):
		self.console.write(data)
		try: self.logfile.write(data)
		except Exception: pass
	def flush(self):
		self.console.flush()
		try: self.logfile.flush()
		except Exception: pass


if conf.get('logfile'):
	try:
		_log_path = conf['logfile'] if isabs(conf['logfile']) else join(dirname(__file__), conf['logfile'])
		_log_fh = open(_log_path, 'a', encoding='utf-8')
		_log_fh.write('\n=== %s ===\n' % datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
		sys.stdout = _Tee(sys.stdout, _log_fh)			# from here on every print() is mirrored to the logfile — appended, never rotated or truncated by dirt_shift itself
	except Exception as e:
		print('dirt_shift: warning: cannot open logfile %r (%s) — continuing without it' % (conf['logfile'], e))

# pull shared values from zeroinput.conf (read-only, never duplicated here):
#   discharge_t_file           — the timer file zeroinput reads (we write it)
#   cell_count                 — battery cell count for the empty-voltage anchor
#   discharge_timer             — whether zeroinput actually acts on that file (see write_timer)
# (the discharge cap of a 'limit' slot combines limit_discharge_rate from
# dirt_shift.conf with the slot's energy budget from the plan — unrelated to
# any inverter staging threshold in zeroinput.conf.)
try:
	_zi_path = join(dirname(__file__), conf['zeroinput_conf'])
	with open(_zi_path, 'r') as fi:
		_zi = json_load(fi)
	conf['cell_count'] = _zi.get('cell_count', 16)		# default 16S, as in zeroinput
	conf['timer.txt'] = join(dirname(_zi_path), _zi['discharge_t_file']) \
		if not _zi['discharge_t_file'].startswith('/') else _zi['discharge_t_file']
	conf['discharge_timer_enabled'] = bool(_zi.get('discharge_timer', True))	# zeroinput's own on/off switch for the timer file — a run writes it either way, this only controls the warning below
except Exception as e:
	# zeroinput.conf unreadable or missing the needed keys — timer path unknown.
	print('dirt_shift: cannot read zeroinput.conf (%s): %s' % (conf.get('zeroinput_conf', '?'), e))
	exit(1)

verbose = ('-v' in sys_argv) or bool(conf.get('logfile'))	# a configured logfile is itself the request for the verbose record — no need to also remember -v on every cron line
avgnew  = '-avgnew' in sys_argv
html    = '-html' in sys_argv
if '-debug' in sys_argv: verbose = True; debug = True
else: debug = False
graph   = '-g' in sys_argv
wb_verbose = debug or ('-w' in sys_argv) or bool(conf.get('logfile') and conf.get('wallbox_enabled'))	# wallbox output (-w) is separate from -v; a logfile records it whenever the wallbox is steered

if verbose and html:
	print('<!DOCTYPE html><html><head><meta charset="UTF-8"><style>body {font-size:200%;'
	      'color:#BBBBBB;background-color:#111111;} pre {margin:0px;}</style></head><body><pre>\n')


# ── volkszaehler.org queries ─────────────────────────────────────────────────────

def _day(t, with_time=True):
	"""A date for the console and logfile output: 'today', 'tomorrow' or
	'yesterday' relative to the run, otherwise YYYY-MM-DD; with the clock
	time HH:MM for a datetime. t is a datetime, a date or a 'YYYY-MM-DD'
	string (the last two without time). The timer lines, the run's own
	timestamps and the -debug raw data stay numeric."""
	if isinstance(t, str):
		t, with_time = datetime.strptime(t, '%Y-%m-%d'), False
	elif not isinstance(t, datetime):
		t, with_time = datetime.combine(t, datetime.min.time()), False
	off = (t.date() - datetime.now().date()).days
	name = {0: 'today', 1: 'tomorrow', -1: 'yesterday'}.get(off, t.strftime('%Y-%m-%d'))
	return name + (t.strftime(' %H:%M') if with_time else '')


def _query_summary(n_days, what, oldest_begin, newest_end, complete, incomplete):
	"""The one -v line for a multi-day volkszaehler.org query (get_average,
	get_pv_curve): span, number of complete days and, only if there are
	any, the incomplete ones with their row count. The per-day lines are
	-debug output."""
	line = 'query volkszaehler.org: %d days %s %s .. %s, %d complete' % (
		n_days, what, _day(oldest_begin), _day(newest_end), complete)
	if incomplete:
		line += ', incomplete: ' + ', '.join(incomplete)
	return line


def get_average(n_days):
	"""Hourly weighted average basic_load over n_days days (real home consumption Wh/h) from volkszaehler.org.
	Returns None if volkszaehler.org cannot be reached or answers with unusable data
	(the caller then keeps the cached averages); aborts via die() if it answers
	but has no complete day."""
	hours = {}
	counted_days = 0
	keys = ['Inverter', 'Import', 'Auto']
	for key in keys: hours[key] = [0.0] * 24

	if debug: print('query volkszaehler.org for %i day consumption data:' % n_days)
	incomplete = []
	newest_end = (datetime.today() - timedelta(hours=VZ_WINDOW_LAG_H)).replace(minute=0, second=0, microsecond=0)
	oldest_begin = newest_end - timedelta(days=n_days)
	uuid2key = {conf['vz_chans'][k]: k for k in keys}			# O(1) uuid -> channel name

	# per-day weighting (percent), chronological: index 0 = oldest day, -1 = yesterday.
	# The loop runs day=0 (yesterday) .. day=n_days-1 (oldest), so weights are
	# indexed in reverse: loop day -> weights[n_days-1-day].
	weights_pct = conf.get('day_weights_pct')
	if not weights_pct or len(weights_pct) != n_days:
		if weights_pct is not None and verbose:
			print('day_weights_pct length %s != average_days %i — using equal weights'
			      % (len(weights_pct) if weights_pct else 0, n_days))
		weights_pct = [100] * n_days

	weight_sum = 0.0
	for day in range(0, n_days):
		begin = (datetime.today() - timedelta(days=day, hours=24 + VZ_WINDOW_LAG_H)).replace(minute=0, second=0, microsecond=0)
		end   = (datetime.today() - timedelta(days=day, hours=VZ_WINDOW_LAG_H)).replace(minute=0, second=0, microsecond=0)
		beginstamp = str(int(begin.timestamp())).ljust(13, '0')
		endstamp   = str(int(end.timestamp())).ljust(13, '0')
		url = 'http://' + conf['vz_host_port'] + '/data.json?from=' + beginstamp + '&to=' + endstamp + '&group=hour'
		for key in keys: url += '&uuid[]=' + conf['vz_chans'][key]

		if debug:
			print(day, '\tbegin', begin, '\tend', end, '\t', end='')
		try:
			jresp = get(url=url, timeout=VZ_TIMEOUT_S).json()
			jresp['data'][0]['rows']
		except Exception as e:
			print('dirt_shift: volkszaehler.org consumption query failed: %s' % e)
			return None

		# a complete day reports 26 rows: 24 hourly values + the average + the
		# consumption summary row that volkszaehler.org appends per channel.
		if jresp['data'][0]['rows'] != 26:
			incomplete.append('%s (%s rows)' % (_day(begin), jresp['data'][0]['rows']))
		if jresp['data'][0]['rows'] == 26:				# only complete days
			counted_days += 1
			w = weights_pct[n_days - 1 - day] * 0.01	# this day's weight factor
			weight_sum += w
			for row in jresp['data']:
				chan_n = uuid2key.get(row['uuid'])
				if chan_n is None: continue
				for value in row['tuples']:
					tval = datetime.fromtimestamp(value[0] / 1000)
					if tval > end: continue				# drop next-day spill
					hours[chan_n][tval.hour] += value[1] * w
		if debug: print('rows:', jresp['data'][0]['rows'], ':', counted_days)

	if verbose: print(_query_summary(n_days, 'consumption', oldest_begin, newest_end, counted_days, incomplete))
	if counted_days == 0:
		die('no complete days returned by volkszaehler.org', conf['timer.txt'])

	for i in range(0, 24):
		for key in keys: hours[key][i] /= weight_sum			# weighted mean over the complete days

	hours['basic_load'] = [0.0] * 24
	for i in range(0, 24):
		hours['basic_load'][i] = (hours['Import'][i] + abs(hours['Inverter'][i])
		                     - hours['Auto'][i])		# real consumption Wh; Auto is a separately metered plannable load and removed. Demand-driven loads (e.g. air conditioning) stay in: they are part of the load to cover and captured by the 7-day average.

	if debug: print('basic_load by hour:', [int(round(v)) for v in hours['basic_load']])
	return hours


def get_pv_curve(n_days):
	"""Empirical PV reference curve: for each hour of the day, the
	PV_CURVE_PERCENTILE percentile of that hour's PV power across the last
	n_days days (hourly volkszaehler.org query, same pattern as get_average but a
	single channel, unweighted, and keeping every day's value instead of
	collapsing them into one mean). Because it is built from the installation's
	own measured output, it automatically reflects the real roof geometry
	(several sections with different orientation, seasonal shading) without any
	panel configuration. Returns a 24-value list, or None if no complete day was
	available or volkszaehler.org could not be reached (the caller then keeps the
	previously cached curve)."""
	daily = []			# one 24-value list per complete day
	if debug: print('query volkszaehler.org for %i day PV curve:' % n_days)
	incomplete = []
	newest_end = (datetime.today() - timedelta(hours=VZ_WINDOW_LAG_H)).replace(minute=0, second=0, microsecond=0)
	oldest_begin = newest_end - timedelta(days=n_days)

	for day in range(0, n_days):
		begin = (datetime.today() - timedelta(days=day, hours=24 + VZ_WINDOW_LAG_H)).replace(minute=0, second=0, microsecond=0)
		end   = (datetime.today() - timedelta(days=day, hours=VZ_WINDOW_LAG_H)).replace(minute=0, second=0, microsecond=0)
		beginstamp = str(int(begin.timestamp())).ljust(13, '0')
		endstamp   = str(int(end.timestamp())).ljust(13, '0')
		url = ('http://' + conf['vz_host_port'] + '/data.json?from=' + beginstamp
		       + '&to=' + endstamp + '&group=hour&uuid[]=' + conf['vz_chans']['PV'])

		if debug:
			print(day, '\tbegin', begin, '\tend', end, '\t', end='')
		try:
			row = get(url=url, timeout=VZ_TIMEOUT_S).json()['data'][0]
			row['rows']
		except Exception as e:
			print('dirt_shift: volkszaehler.org PV query failed: %s' % e)
			return None

		if row['rows'] != 26:
			incomplete.append('%s (%s rows)' % (_day(begin), row['rows']))
		if row['rows'] == 26:						# only complete days (24 hours + average + consumption)
			day_hours = [0.0] * 24
			for value in row['tuples']:
				tval = datetime.fromtimestamp(value[0] / 1000)
				if tval > end: continue			# drop next-day spill
				day_hours[tval.hour] = abs(value[1])	# this installation logs PV as negative (see get_vz_bat_cap)
			daily.append(day_hours)
		if debug: print('rows:', row['rows'], ':', len(daily))

	if verbose: print(_query_summary(n_days, 'PV curve', oldest_begin, newest_end, len(daily), incomplete))
	if not daily:
		if verbose: print('PV curve: no complete days available')
		return None

	curve = [0.0] * 24
	for h in range(24):
		values = sorted(day[h] for day in daily)
		idx = min(len(values) - 1, int(round(PV_CURVE_PERCENTILE / 100.0 * (len(values) - 1))))
		curve[h] = values[idx]

	if debug: print('PV curve by hour (p%i over %i days):' % (PV_CURVE_PERCENTILE, len(daily)), [int(round(v)) for v in curve])
	return curve


def read_average():
	"""Cached hourly basic_load average, refreshed once per hour."""
	vz_in = {}
	if not avgnew:
		try:
			with open(join(dirname(__file__), 'dirt_avg_cache.json'), 'r') as fi:
				vz_in = json_load(fi)
		except Exception:
			vz_in['timestamp'] = 1000000.123456
	if avgnew or datetime.fromtimestamp(vz_in['timestamp']).strftime('%Y-%m-%d %H') != datetime.now().strftime('%Y-%m-%d %H'):
		avg = get_average(conf['average_days'])
		if avg is None:							# volkszaehler.org unreachable: keep the cached averages, retry on the next run
			if 'basic_load' not in vz_in:			# -avgnew skipped the cache read above
				try:
					with open(join(dirname(__file__), 'dirt_avg_cache.json'), 'r') as fi:
						vz_in = json_load(fi)
				except Exception:
					pass
			if 'basic_load' not in vz_in:
				die('volkszaehler.org unreachable and no cached averages', conf['timer.txt'])
			print('dirt_shift: keeping cached averages from %s'
			      % _day(datetime.fromtimestamp(vz_in['timestamp'])))
			return vz_in
		vz_in['basic_load'] = avg['basic_load']
		vz_in['timestamp'] = datetime.now().timestamp()
		with open(join(dirname(__file__), 'dirt_avg_cache.json'), 'w') as fo:
			json_dump(vz_in, fo)
	else:
		if verbose: print('using cached averages from',
		                  _day(datetime.fromtimestamp(vz_in['timestamp'])))
	return vz_in


def read_pv_curve():
	"""Cached PV reference curve (see get_pv_curve), in its own cache file and
	on its own schedule: refreshed once a day from PV_CURVE_REFRESH_HOUR on,
	independent of the hourly basic_load/PV averages in read_average(). Returns
	the 24-value curve, or None if it has never been successfully computed."""
	vz_in = {}
	if not avgnew:
		try:
			with open(join(dirname(__file__), 'dirt_pv_curve_cache.json'), 'r') as fi:
				vz_in = json_load(fi)
		except Exception:
			pass

	now = datetime.now()
	last_ts   = vz_in.get('timestamp')
	last_date = datetime.fromtimestamp(last_ts).date() if last_ts else None
	needs_refresh = (avgnew or last_date is None
	                  or (last_date < now.date() and now.hour >= PV_CURVE_REFRESH_HOUR))

	if needs_refresh:
		curve = get_pv_curve(PV_CURVE_DAYS)
		if curve is not None:
			vz_in['curve'] = curve
			vz_in['timestamp'] = now.timestamp()
			with open(join(dirname(__file__), 'dirt_pv_curve_cache.json'), 'w') as fo:
				json_dump(vz_in, fo)
		elif verbose:
			print('PV curve refresh failed (no complete days or volkszaehler.org unreachable) — keeping previous curve')
	elif verbose:
		print('using cached PV curve from',
		      _day(datetime.fromtimestamp(last_ts)) if last_ts else 'never')

	return vz_in.get('curve')


def solar_elevation_deg(d, hour):
	"""Solar elevation angle (degrees) at local clock hour 'hour' (float) on
	date d, for the configured location. Plain astronomical approximation (no
	library, equation of time neglected) — more than accurate enough against the
	hourly resolution of the radiation forecast it feeds (see clear_sky_ghi).
	Negative for a sun below the horizon."""
	import math, time as _t
	lat = conf.get('latitude', 51.0)
	lon = conf.get('longitude', 10.0)
	is_dst = _t.localtime(_t.mktime(d.timetuple())).tm_isdst
	tz = (-_t.altzone if is_dst else -_t.timezone) / 3600.0		# local UTC offset incl. DST
	N = d.timetuple().tm_yday
	decl = math.radians(23.45) * math.sin(math.radians(360.0 / 365.0 * (N - 81)))
	lat_r = math.radians(lat)
	solar_noon = 12.0 - lon / 15.0 + tz
	H = math.radians(15.0 * (hour - solar_noon))
	elevation = math.asin(math.sin(lat_r) * math.sin(decl) + math.cos(lat_r) * math.cos(decl) * math.cos(H))
	return math.degrees(elevation)


def clear_sky_ghi(d, hour):
	"""Modelled clear-sky global horizontal irradiance (W/m^2) at local clock
	hour 'hour' (float) on date d, for the configured location — the Haurwitz
	(1945) clear-sky model: GHI = CLEAR_SKY_A * cos(z) * exp(-CLEAR_SKY_B /
	cos(z)) for zenith angle z while the sun is above the horizon, else 0.
	Needs only the solar position (see solar_elevation_deg), no turbidity/
	aerosol data, so it is computable offline. It is the denominator against which the
	Open-Meteo shortwave_radiation forecast is compared to get a clear-sky
	index (0..1) for scaling the empirical PV curve (see scaled_pv_curve)."""
	import math
	elev = solar_elevation_deg(d, hour)
	if elev <= 0:
		return 0.0
	cos_z = math.cos(math.radians(90.0 - elev))
	return CLEAR_SKY_A * cos_z * math.exp(-CLEAR_SKY_B / cos_z)


def get_radiation_forecast():
	"""Today's and tomorrow's hourly global horizontal irradiance forecast
	(shortwave_radiation, W/m^2) AND wind speed (wind_speed_100m, m/s, ~turbine
	hub height) from Open-Meteo (no API key required for non-commercial use),
	for the configured location. shortwave_radiation is direct plus diffuse —
	what a PV module actually receives, including overcast. Both variables come
	in ONE request (Open-Meteo returns them together), so the wind the emergency
	data needs is fetched and cached alongside the radiation the PV scaling
	needs, rather than in a separate call. Returns (rad_today, rad_tomorrow,
	wind_today, wind_tomorrow), each a 24-value list (an unreported hour stays
	None), or (None, None, None, None) on any error."""
	try:
		url = ('https://api.open-meteo.com/v1/forecast?latitude=%s&longitude=%s'
		       '&hourly=shortwave_radiation,wind_speed_100m&wind_speed_unit=ms&forecast_days=2&timezone=auto'
		       % (conf.get('latitude', 51.0), conf.get('longitude', 10.0)))
		jresp = get(url=url, timeout=10).json()
		times = jresp['hourly']['time']			# 'YYYY-MM-DDTHH:MM', local time (timezone=auto)
		rad   = jresp['hourly']['shortwave_radiation']
		wind  = jresp['hourly']['wind_speed_100m']
		today_str = datetime.now().strftime('%Y-%m-%d')
		rt, rm, wt, wm = [None] * 24, [None] * 24, [None] * 24, [None] * 24
		for t, r, w in zip(times, rad, wind):
			h = int(t[11:13])
			if not (0 <= h < 24):
				continue
			if t[:10] == today_str:
				rt[h], wt[h] = r, w
			else:
				rm[h], wm[h] = r, w
		return rt, rm, wt, wm
	except Exception as e:
		if verbose: print('radiation forecast fetch failed:', e)
		return None, None, None, None


def _weather_days(cache, now):
	"""(rad_today, rad_tomorrow, wind_today, wind_tomorrow) for the calendar
	day of 'now', from the weather cache's arrays, which hold the day of the
	last successful fetch ('today') and the day after ('tomorrow'). The
	fetch date decides what they mean: fetched today, they are taken as they
	are; fetched yesterday (a refresh after midnight failed), yesterday's
	'tomorrow' is today and tomorrow is unknown; older, nothing is known
	for today. Without this, a failed refresh after midnight would pass
	yesterday's forecast off as today's. A cache without 'fetch_date' takes
	the date of its 'timestamp'."""
	none = (None, None, None, None)
	d = cache.get('fetch_date')
	if d is None and cache.get('timestamp'):
		d = datetime.fromtimestamp(cache['timestamp']).strftime('%Y-%m-%d')
	if d == now.strftime('%Y-%m-%d'):
		return cache.get('today'), cache.get('tomorrow'), cache.get('wind_today'), cache.get('wind_tomorrow')
	if d == (now - timedelta(days=1)).strftime('%Y-%m-%d'):
		return cache.get('tomorrow'), None, cache.get('wind_tomorrow'), None
	return none


def read_radiation_forecast():
	"""Rolling 24-hour shortwave-radiation forecast starting at the current
	hour: hours from now until midnight come from today's forecast, hours
	after midnight come from tomorrow's — so a caller reading forward from
	'now' (see plan_discharge) always reads the forecast for
	the calendar day each hour actually falls on, instead of today's value
	being reused for what is really tomorrow morning. Built fresh on every
	call from the cached raw today/tomorrow arrays (see get_radiation_forecast),
	which are refetched together once per hour in their own cache file,
	independent of the averages and the PV curve. An hour missing from
	tomorrow's forecast (not yet published, or the fetch failed) falls back
	to today's value for that same hour — that hour is then really still
	today's data standing in for tomorrow, not tomorrow's own forecast; the
	set of such hours is returned alongside the array (see _hourly_debug_table,
	which marks them with '.'). The cached arrays are matched to the calendar
	day by their fetch date (see _weather_days). Returns (None, set()) if no
	forecast for today is cached."""
	vz_in = {}
	if not avgnew:
		try:
			with open(join(dirname(__file__), 'dirt_weather_cache.json'), 'r') as fi:
				vz_in = json_load(fi)
		except Exception:
			pass

	last_ts = vz_in.get('attempt') or vz_in.get('timestamp')	# see read_grid_data: counted from the last attempt so a failure is retried next hour, not next run
	needs_refresh = (avgnew or last_ts is None or
	                  datetime.fromtimestamp(last_ts).strftime('%Y-%m-%d %H') != datetime.now().strftime('%Y-%m-%d %H'))

	if needs_refresh:
		today, tomorrow, wind_today, wind_tomorrow = get_radiation_forecast()
		vz_in['attempt'] = datetime.now().timestamp()	# recorded either way, so a failure is retried next hour and not next run
		if today is not None:
			vz_in['today'] = today
			vz_in['tomorrow'] = tomorrow
			vz_in['wind_today'] = wind_today		# cached alongside radiation, same source and validity — used by the emergency data
			vz_in['wind_tomorrow'] = wind_tomorrow
			vz_in['timestamp'] = datetime.now().timestamp()
			vz_in['fetch_date'] = datetime.now().strftime('%Y-%m-%d')
			if verbose: print('radiation forecast refreshed')	# said out loud, so a silent absence of any line cannot be mistaken for a cache hit
		elif verbose:
			print('radiation forecast refresh failed — keeping previous forecast')
		try:
			with open(join(dirname(__file__), 'dirt_weather_cache.json'), 'w') as fo:
				json_dump(vz_in, fo)
		except Exception as e:
			if verbose: print('failed to write radiation cache:', e)
	elif verbose:
		_ok_ts = vz_in.get('timestamp')
		# also show how far the forecast reaches. The weather cache stores no
		# date, only 'today'/'tomorrow' 24-value lists, but their meaning is
		# fixed: 'today' is the day of the last fetch, 'tomorrow' the day after.
		# Within the later populated half, the last non-None hour gives the exact
		# clock time it runs out at.
		_tom = vz_in.get('tomorrow')
		if _ok_ts:
			_base = datetime.fromtimestamp(_ok_ts)
			if _tom and any(v is not None for v in _tom):
				_d, _rat = _base + timedelta(days=1), _tom
			else:
				_d, _rat = _base, (vz_in.get('today') or [])
			_last = max((h for h, v in enumerate(_rat) if v is not None), default=None)
			_until = _day(_d.replace(hour=_last, minute=0)) if _last is not None else _day(_d.date())
			print('using cached radiation forecast from %s, data until %s' % (
				_day(_base), _until))
		else:
			print('using cached radiation forecast from never')

	today, tomorrow, _wt, _wm = _weather_days(vz_in, datetime.now())
	if today is None:
		if verbose and vz_in.get('today') is not None: print('cached radiation forecast does not cover today — PV curve unscaled')
		return None, set()
	tomorrow = tomorrow or [None] * 24
	now_hour = datetime.now().hour
	stale = {h for h in range(now_hour) if tomorrow[h] is None}
	return [today[h] if h >= now_hour or tomorrow[h] is None else tomorrow[h] for h in range(24)], stale


def _read_weather_cache_today():
	"""Raw, calendar-day-indexed (0..23) radiation forecast for the day of the
	calendar day, from the cache file (see _weather_days) — unlike
	read_radiation_forecast, NOT rolled to start at the current hour. A
	calendar-day summary (see write_daily_pv_forecast) needs hour 0 of today
	even once it is long past, which the rolling window has already dropped
	by then. Returns None if the cache has never been populated."""
	try:
		with open(join(dirname(__file__), 'dirt_weather_cache.json'), 'r') as fi:
			return _weather_days(json_load(fi), datetime.now())[0]
	except Exception:
		return None


def write_daily_pv_forecast(pv_curve, now):
	"""Write today's total PV forecast (kWh) to PV_FORECAST_FILE, once per
	calendar day. Fixed filename, not read from dirt_shift.conf and not
	exposed in the web config — a local constant, always on, nothing to
	configure or disable. Purely a side output for other tools to read;
	nothing in dirt_shift itself consumes it.

	Deliberately scans calendar hours 0..23 of TODAY, not the rolling window
	the rest of the program uses: the rolling window is anchored at now.hour
	and would give the day's remaining hours plus a slice of TOMORROW, never
	a clean whole-day total. Uses the same clear-sky scaling as
	scaled_pv_curve, but against today's own date throughout (the rolling
	version alternates between today's and tomorrow's date per hour, which
	does not apply to a single calendar day's summary).

	Runs once a day, not every 15-minute cycle: the output file's own 'datum'
	is the record of whether today has already been written, so no separate
	state is needed. If pv_curve or today's radiation is not (yet) available
	the write is skipped and retried on the next run, since the file still
	lacks today's date — self-healing without extra bookkeeping. Never raises
	into main(): a problem here must not interrupt the actual battery
	steering, so any error is caught and reported, not propagated."""
	path = join(dirname(__file__), PV_FORECAST_FILE)
	today_str = now.strftime('%Y-%m-%d')
	try:
		with open(path, 'r') as fi:
			if json_load(fi).get('datum') == today_str:
				return									# already written today
	except Exception:
		pass												# missing/unreadable/first run — fall through and write

	if pv_curve is None:
		if verbose: print('pv forecast file: skipped, no PV curve available yet')
		return
	radiation_today = _read_weather_cache_today()
	total_wh = 0.0
	for h in range(24):
		r = radiation_today[h] if radiation_today is not None and h < len(radiation_today) else None
		if r is None:
			total_wh += pv_curve[h]						# no radiation data for this hour: fall back to the plain reference, as scaled_pv_curve does
			continue
		csghi = clear_sky_ghi(now, h + 0.5)				# today's date throughout — this is a single calendar day, not a rolling window crossing midnight
		if csghi <= 0:
			total_wh += pv_curve[h]
			continue
		total_wh += pv_curve[h] * min(1.0, max(0.0, r / csghi))

	try:
		with open(path, 'w') as fo:
			json_dump({'datum': today_str, 'pv_forecast_kwh': round(total_wh / 1000.0, 1)}, fo)
		if verbose: print('pv forecast file: wrote %s (%.1f kWh)' % (path, total_wh / 1000.0))
	except Exception as e:
		print('dirt_shift: warning: cannot write %s (%s) — continuing without it' % (path, e))


def scaled_pv_curve(pv_curve, radiation, now):
	"""Scale the empirical PV reference curve by a clear-sky index derived from
	the Open-Meteo shortwave_radiation forecast: each hour's expected PV is
	the reference value times min(1.0, forecast_radiation / clear_sky_ghi),
	where clear_sky_ghi is the modelled clear-sky irradiance for the same
	hour (hour-centred, see clear_sky_ghi). 'radiation' is the rolling
	24-hour array from read_radiation_forecast, so an hour before now.hour
	is really tomorrow's occurrence of that hour — clear_sky_ghi is evaluated
	against tomorrow's date for those hours accordingly, today's date for the
	rest. The index is capped at 1.0: brief cloud-edge radiation enhancement
	above the clear-sky model is a real but minor effect, not modelled here,
	to keep the forecast conservative. An hour with no radiation data, or
	where clear_sky_ghi is 0 (sun below the horizon — the empirical pv_curve
	should already be ~0 there), falls back to the plain reference value for
	that hour. Returns None if pv_curve itself is None; returns pv_curve
	unchanged if radiation is None (forecast unavailable)."""
	if pv_curve is None:
		return None
	if radiation is None:
		return pv_curve
	result = [0.0] * 24
	for h in range(24):
		r = radiation[h] if h < len(radiation) else None
		if r is None:
			result[h] = pv_curve[h]
			continue
		d = now if h >= now.hour else now + timedelta(days=1)
		csghi = clear_sky_ghi(d, h + 0.5)			# hour-centred sun position
		if csghi <= 0:
			result[h] = pv_curve[h]
			continue
		index = min(1.0, max(0.0, r / csghi))
		result[h] = pv_curve[h] * index
	return result



SMARD_BATCH_TRIES = 3	# how many published batches back _smard_series will look for a given date before giving up

def _smard_series(filter_id, today):
	"""Fetch one SMARD day-ahead series (hourly resolution) and return
	{local_hour: value} for points that fall on 'today' (a date) in local time.
	SMARD's API is two-step: an index of available batch-start timestamps, then
	the series for one batch. Raises on any request/structure problem — the
	caller treats that as 'no data'.

	Batches are weekly, so the newest one at/before now is NOT reliably the one
	holding the requested date: in the small hours of a Monday the week that
	just began is already indexed but not yet filled, while the values for that
	very day — published day-ahead over the weekend — sit in the batch before
	it. Taking the newest batch alone would return an empty day every Monday
	night. This walks back up to SMARD_BATCH_TRIES batches and keeps the
	first that actually covers the date, which costs an extra request only in
	exactly those cases."""
	base = 'https://www.smard.de/app/chart_data'
	idx = get(url='%s/%i/%s/index_hour.json' % (base, filter_id, SMARD_REGION), timeout=15)
	idx.raise_for_status()
	now_ms = int(datetime.now().timestamp() * 1000)
	candidates = sorted((t for t in idx.json()['timestamps'] if t <= now_ms), reverse=True)[:SMARD_BATCH_TRIES]

	result = {}
	for batch in candidates:
		resp = get(url='%s/%i/%s/%i_%s_hour_%i.json' % (base, filter_id, SMARD_REGION, filter_id, SMARD_REGION, batch),
		           timeout=15)
		resp.raise_for_status()
		found = {}
		for ts_ms, value in resp.json()['series']:
			if value is None: continue
			t_local = datetime.fromtimestamp(ts_ms / 1000)
			if t_local.date() == today:
				found[t_local.hour] = float(value)
		if len(found) > len(result):
			result = found
		if len(result) >= 24:							# full day found, no reason to look further back
			break
	return result


SMARD_LOAD_FALLBACK_DAYS = 7	# how many days back the load forecast may be borrowed from when SMARD has not published it for the requested date

def _smard_load_series(date):
	"""Load forecast for 'date', falling back to the most recent earlier day
	SMARD does have, and returning (series, date_actually_used).

	SMARD publishes the two day-ahead series independently, and the load
	forecast routinely lags the generation forecast by a day or more. Since a
	day is only usable when BOTH series cover it, that lag alone would leave
	no dirtiness at all: generation for today complete, load missing, and
	nothing to rank while the data needed most — the renewables curve — is
	available.

	Substituting an older day is defensible here because the plan only
	ranks the slots by renewables/load, it never reads the absolute level.
	Load profiles repeat closely from day to day, so the ranking survives; an
	unusual day (holiday, heatwave) shifts it slightly, which is a far
	smaller error than having no data at all.

	Walks back a day at a time and stops at the first day with a usable series,
	so the substitute is always the freshest one available."""
	for back in range(SMARD_LOAD_FALLBACK_DAYS + 1):
		d = date - timedelta(days=back)
		series = _smard_series(SMARD_FILTER_LOAD, d)
		if len(series) >= GRID_MIN_HOURS:
			return series, d
	return {}, None


def _smard_day(date):
	"""One calendar date's wind+solar/load ratio from real SMARD day-ahead
	data (Bundesnetzagentur; no API key needed), in quarter hours. SMARD
	publishes hourly values, so each hour's ratio fills its quarter hours
	alike. Returns {'ratio': SLOTS_PER_DAY values (None where SMARD did not
	cover that hour), 'load': the load forecast in MW per slot, 'load_borrowed'
	if that load came from another day}, or None if the query/parse fails or too few hours are
	covered for that date (SMARD's day-ahead data for tomorrow, in
	particular, may simply not be published yet). A day needs BOTH series to
	cover it, so a missing load forecast is borrowed from the most recent day
	that has one (see _smard_load_series) rather than sinking the whole
	date."""
	try:
		renewable = _smard_series(SMARD_FILTER_WIND_SOLAR, date)
		if len(renewable) < GRID_MIN_HOURS:				# no point hunting for a load profile this date cannot use
			raise ValueError('incomplete day (%i/24 generation hours)' % len(renewable))
		load, load_date = _smard_load_series(date)

		hours = [h for h in range(24) if h in load and h in renewable]
		if len(hours) < GRID_MIN_HOURS:
			raise ValueError('incomplete day (%i/24 hours)' % len(hours))
		if verbose and load_date != date:				# reported only once the day is actually usable
			print('SMARD load forecast for %s unavailable — using profile from %s' % (_day(date), _day(load_date)))

		ratio = {h: (renewable[h] / load[h] if load[h] > 0 else 0.0) for h in hours}
		if debug: print('SMARD ratio by hour (%s):' % date, {h: round(ratio[h], 2) for h in hours})
		day = {'ratio': [ratio.get(s // SLOTS_PER_HOUR) for s in range(SLOTS_PER_DAY)],
		       'load': [load.get(s // SLOTS_PER_HOUR) for s in range(SLOTS_PER_DAY)]}	# MW, to convert SMARD to the Energy-Charts scale (see compose_grid_window)
		if load_date != date:
			day['load_borrowed'] = True		# fetched again on the next refresh, until SMARD has published this date's own load forecast
		return day
	except Exception as e:
		if verbose: print('SMARD fetch failed for %s:' % _day(date), e)
		return None


def get_smard_data(dates):
	"""SMARD days for the given dates (see _smard_day), as {date string: day}
	for those that succeed. Called only for dates the cache does not hold
	yet, or holds with a borrowed load profile (see read_grid_data): SMARD
	publishes a day-ahead forecast once and does not revise it, so a day once
	fetched need not be fetched again — and each fetch costs several
	requests (index and weekly batches, for generation and load). A
	tomorrow not published yet is expected and simply missing from the
	result."""
	result = {}
	for d in dates:
		day = _smard_day(d)
		if day is not None:
			result[d.strftime('%Y-%m-%d')] = day
	return result


def _ampel_days(unix_seconds, share):
	"""Turn the Energy-Charts signal arrays into per-day ratios by quarter
	hour: returns {date string: {'ratio': SLOTS_PER_DAY values (None where
	not covered)}} for every date the response touches, however little of it
	— a tomorrow published only up to the afternoon is used as far as it
	goes (see compose_grid_window). Each slot is the mean of the values
	falling into it (one per slot at the signal's own 15-minute step); share
	is the renewable share of load in percent, so ratio = share / 100
	(renewables / load, like SMARD's).

	The scale differs from SMARD's: the share counts every renewable source
	(biomass and hydro too), SMARD only wind and solar. Where SMARD fills in,
	it is converted to this scale first (see compose_grid_window)."""
	acc = {}
	for t, v in zip(unix_seconds, share):
		if v is None:
			continue
		tl = datetime.fromtimestamp(t)
		acc.setdefault((tl.strftime('%Y-%m-%d'), slot_of_day(tl)), []).append(float(v))
	days = {}
	for (d, s), vals in acc.items():
		days.setdefault(d, {'ratio': [None] * SLOTS_PER_DAY})['ratio'][s] = sum(vals) / len(vals) / 100.0
	return days


def get_ampel_data():
	"""The Energy-Charts 'Stromampel' (AMPEL_URL), as days from _ampel_days.
	None if the request fails, covers nothing, or the
	response is flagged 'substitute'. That flag is one value for the whole
	response: Energy-Charts then estimates missing data from history without
	saying which quarter hours, so the whole response is treated as
	unavailable rather than letting an estimate pass as a forecast. The
	signal revises its forecast hourly, also for quarter hours already
	published, and adds tomorrow from about 19:00 — so it is fetched on
	every hourly refresh, a single request."""
	try:
		resp = get(url=AMPEL_URL, timeout=AMPEL_TIMEOUT_S)
		resp.raise_for_status()
		j = resp.json()
		if j.get('substitute'):
			if verbose: print('Energy-Charts signal is a substitute (estimated from history) — not used')
			return None
		if not any(v is not None for v in j['share']):
			if verbose: print('Energy-Charts signal covers nothing')
			return None
		days = _ampel_days(j['unix_seconds'], j['share'])
		if debug:
			today = days.get(datetime.now().strftime('%Y-%m-%d'))
			if today: print('Energy-Charts ratio by quarter hour (today):', [None if r is None else round(r, 2) for r in today['ratio']])
		return days
	except Exception as e:
		if verbose: print('Energy-Charts signal fetch failed:', e)
		return None


def _valid_day(day):
	"""True if a cached day dict has the current slot layout. A cache
	with a different slot layout (another SLOT_MINUTES, or hourly values)
	is not reused: it is refetched instead of being misread."""
	return isinstance(day, dict) and isinstance(day.get('ratio'), list) and len(day['ratio']) == SLOTS_PER_DAY


def _last_common(ampel, smard):
	"""(rest in MW, date string, slot) of the last quarter hour both sources
	cover — see _last_common_rest — or (None, None, None)."""
	for d in sorted(set(ampel) & set(smard), reverse=True):
		a, sm = ampel[d], smard[d]
		if not (_valid_day(a) and _valid_day(sm)):
			continue
		load = sm.get('load') or [None] * SLOTS_PER_DAY
		for s in range(SLOTS_PER_DAY - 1, -1, -1):
			if a['ratio'][s] is not None and sm['ratio'][s] is not None and load[s]:
				return (a['ratio'][s] - sm['ratio'][s]) * load[s], d, s
	return None, None, None


def _last_common_rest(ampel, smard):
	"""The renewables SMARD does not count, in MW, at the LAST quarter hour
	(in time, over every cached day) that both sources cover:
	(Energy-Charts ratio - SMARD ratio) * SMARD load. None if they never
	overlap or SMARD has no load there.

	Taken from that single quarter hour on purpose: Energy-Charts ends right
	there and SMARD takes over in the next one, so SMARD converted with this
	value meets the last Energy-Charts value exactly — no jump in the curve
	at the junction. A wider average would be steadier but leave a step
	there. Energy-Charts outages are expected to be short, so the value need
	not hold for long."""
	return _last_common(ampel, smard)[0]


def compose_grid_window(ampel, smard, now):
	"""The rolling 24-hour grid ratio by quarter hour from the current slot,
	composed slot by slot from both sources' cached days ({date string:
	day} each). Indexed by slot of day (see slot_of_day): a slot before the
	current one is really tomorrow's occurrence of it, taken from tomorrow's
	date. Per slot, in this order:

	  1. Energy-Charts — fresh or cached; a cached day keeps counting for
	     its own date when the signal fails, so a short outage changes
	     nothing until the cached data runs out.
	  2. SMARD, converted to the Energy-Charts scale with the renewables it
	     does not count (see _last_common_rest): ratio + rest / load. SMARD
	     fills in wherever Energy-Charts has nothing — during an outage once
	     its cached data ends, and whenever SMARD has published tomorrow
	     before Energy-Charts. Without any overlap to take rest from, SMARD
	     is used unconverted (it then has the whole window to itself).
	  3. Substitute: for a tomorrow slot neither source covers yet, today's
	     composed value of the same slot ('stale' — see
	     _hourly_debug_table, which marks them with '.', and plan_discharge,
	     which serves them last).

	When Energy-Charts returns, its values replace SMARD's slot by slot: a
	jump in the curve there cannot be avoided.

	Returns {'ratio', 'stale', 'converted' (slots filled from converted
	SMARD), 'src' ('E'/'S'/None per slot), 'rest_mw', 'source' (label)},
	or None if neither source covers any slot of the window."""
	now_slot = slot_of_day(now)
	d_today = now.strftime('%Y-%m-%d')
	d_tomorrow = (now + timedelta(days=1)).strftime('%Y-%m-%d')
	rest = _last_common_rest(ampel, smard)

	def value(d, s):
		a = ampel.get(d)
		if _valid_day(a) and a['ratio'][s] is not None:
			return a['ratio'][s], 'E'
		sm = smard.get(d)
		if _valid_day(sm) and sm['ratio'][s] is not None:
			load = (sm.get('load') or [None] * SLOTS_PER_DAY)[s]
			if rest is not None and load:
				return sm['ratio'][s] + rest / load, 'S'
			return sm['ratio'][s], 'S'
		return None, None

	ratio, src = [None] * SLOTS_PER_DAY, [None] * SLOTS_PER_DAY
	for s in range(SLOTS_PER_DAY):
		ratio[s], src[s] = value(d_today if s >= now_slot else d_tomorrow, s)
	stale = set()
	for s in range(now_slot):
		if ratio[s] is None:
			ratio[s], _src = value(d_today, s)
			if ratio[s] is not None:
				stale.add(s)
	used = set(x for s, x in enumerate(src) if x is not None)
	if not used and not stale:
		return None
	label = {frozenset('E'): 'Energy-Charts', frozenset('S'): 'SMARD'}.get(frozenset(used), 'Energy-Charts + SMARD')
	converted = set(s for s in range(SLOTS_PER_DAY) if src[s] == 'S') if rest is not None else set()
	return {'ratio': ratio, 'stale': stale, 'converted': converted, 'src': src, 'rest_mw': rest, 'source': label}


def _grid_cache_line(ampel, smard, now):
	"""The -debug line on what the grid cache holds for today and tomorrow,
	used in the window or not: Energy-Charts as covered quarter hours, SMARD
	as covered hours ('load borrowed' while its load profile came from
	another day), and the rest power SMARD would be converted with, with the
	quarter hour it comes from (see _last_common_rest)."""
	dates = [now.strftime('%Y-%m-%d'), (now + timedelta(days=1)).strftime('%Y-%m-%d')]
	def cover(days, d, per_hour):
		day = days.get(d)
		if not _valid_day(day):
			return '%s -' % _day(d)
		n = sum(1 for r in day['ratio'] if r is not None)
		txt = ('%s %d h' % (_day(d), n // SLOTS_PER_HOUR)) if per_hour else ('%s %d/%d' % (_day(d), n, SLOTS_PER_DAY))
		return txt + (' (load borrowed)' if day.get('load_borrowed') else '')
	rest, rd, rs = _last_common(ampel, smard)
	rest_s = ('rest %.1f GW (%s %02d:%02d)' % (rest / 1000.0, _day(rd), rs // SLOTS_PER_HOUR, (rs % SLOTS_PER_HOUR) * SLOT_MINUTES)) if rest is not None else 'rest -'
	return 'grid cache: Energy-Charts %s  |  SMARD %s  |  %s' % (
		', '.join(cover(ampel, d, False) for d in dates), ', '.join(cover(smard, d, True) for d in dates), rest_s)


def _prune_days(days, now):
	"""Keep only yesterday, today and tomorrow (by date string): yesterday's
	last quarter hours can still be the last overlap of the two sources (see
	_last_common_rest), anything older is never needed."""
	keep = (now - timedelta(days=1)).strftime('%Y-%m-%d')
	return {d: v for d, v in days.items() if d >= keep and _valid_day(v)}


def _migrate_grid_cache(cache):
	"""A cache in the one-source layout ('today'/'tomorrow'/'source'/
	'fetch_date') becomes the per-source day layout, so its data stays
	usable during an Energy-Charts outage."""
	if 'ampel' in cache or 'smard' in cache or not cache.get('fetch_date'):
		return cache
	d0 = datetime.strptime(cache['fetch_date'], '%Y-%m-%d')
	days = {}
	for off, key in ((0, 'today'), (1, 'tomorrow')):
		if _valid_day(cache.get(key)):
			days[(d0 + timedelta(days=off)).strftime('%Y-%m-%d')] = cache[key]
	part = {'days': days, 'timestamp': cache.get('timestamp')}
	return {('smard' if cache.get('source') == 'SMARD' else 'ampel'): part, 'attempt': cache.get('attempt')}


def read_grid_data():
	"""The rolling 24-hour grid ratio by quarter hour from the current slot
	(see compose_grid_window), from both sources' days in their own cache
	file, dirt_grid_cache.json. Refreshed once per hour: Energy-Charts on
	every refresh (one request; its forecast changes hourly), SMARD only for
	today and tomorrow while the cache does not hold them yet, or holds them
	with a borrowed load profile (see get_smard_data).

	Each source's days count for their own date only: data fetched
	yesterday still covers today through its 'tomorrow', anything older
	covers nothing of the window. If neither source covers anything, None —
	the caller then falls back to the modelled emergency data (see
	emergency_grid_data).

	The same file holds the export record ('exported', see
	_export_dirtiness); it is kept as it is, also under -avgnew."""
	stored = {}
	try:
		with open(join(dirname(__file__), 'dirt_grid_cache.json'), 'r') as fi:
			stored = _migrate_grid_cache(json_load(fi))
	except Exception:
		pass
	cache = {} if avgnew else stored
	if stored.get('exported'):
		cache['exported'] = stored['exported']		# the export record survives -avgnew: it says what volkszaehler.org already holds (see _export_dirtiness)
	now = datetime.now()
	now_slot = slot_of_day(now)
	ampel = cache.get('ampel') or {}
	smard = cache.get('smard') or {}
	ampel['days'] = _prune_days(ampel.get('days') or {}, now)
	smard['days'] = _prune_days(smard.get('days') or {}, now)

	last_ts = cache.get('attempt')					# attempt, not success: a failed fetch must not make every run for the rest of the hour try again
	if avgnew or last_ts is None or datetime.fromtimestamp(last_ts).strftime('%Y-%m-%d %H') != now.strftime('%Y-%m-%d %H'):
		cache['attempt'] = now.timestamp()
		days = get_ampel_data()
		if days:
			ampel['days'] = _prune_days(dict(ampel['days'], **days), now)
			ampel['timestamp'] = now.timestamp()
			if verbose: print('Energy-Charts data refreshed')		# said out loud, so a silent absence of any line cannot be mistaken for a cache hit
		elif verbose:
			print('Energy-Charts refresh failed — using cached data as far as it reaches')
		need = [d for d in (now.date(), now.date() + timedelta(days=1))
		        if d.strftime('%Y-%m-%d') not in smard['days'] or smard['days'][d.strftime('%Y-%m-%d')].get('load_borrowed')]
		if need:
			got = get_smard_data(need)
			if got:
				smard['days'] = _prune_days(dict(smard['days'], **got), now)
				smard['timestamp'] = now.timestamp()
				if verbose: print('SMARD data refreshed (%s)' % ', '.join(_day(d) for d in sorted(got)))
		elif debug:
			print('SMARD: today and tomorrow already cached, not fetched')
	cache['ampel'], cache['smard'] = ampel, smard

	grid = compose_grid_window(ampel['days'], smard['days'], now)
	try:
		with open(join(dirname(__file__), 'dirt_grid_cache.json'), 'w') as fo:
			json_dump(cache, fo)
	except Exception as e:
		if verbose: print('failed to write grid cache:', e)

	if grid is None:
		if verbose: print('no grid data for the window from Energy-Charts or SMARD, fresh or cached')
		return None
	if verbose:
		start = now.replace(minute=(now.minute // SLOT_MINUTES) * SLOT_MINUTES, second=0, microsecond=0)
		parts = []
		for code, name, part in (('E', 'Energy-Charts', ampel), ('S', 'SMARD', smard)):
			ks = [k for k in range(SLOTS_PER_DAY) if grid['src'][(now_slot + k) % SLOTS_PER_DAY] == code
			      and (now_slot + k) % SLOTS_PER_DAY not in grid['stale']]
			if not ks:
				continue
			extra = ''
			if code == 'S' and grid['rest_mw'] is not None:
				extra = ', converted with rest %.1f GW' % (grid['rest_mw'] / 1000.0)
			fetched = _day(datetime.fromtimestamp(part['timestamp'])) if part.get('timestamp') else '?'
			parts.append('%s (fetched %s%s) until %s' % (name, fetched, extra,
			             _day(start + timedelta(minutes=SLOT_MINUTES * max(ks)))))
		if grid['stale']:
			parts.append('substitute values for the rest')
		print('grid data: ' + ', '.join(parts))
	if debug:
		print(_grid_cache_line(ampel['days'], smard['days'], now))
	return grid


def read_wind_forecast():
	"""Rolling 24-hour wind-speed forecast (m/s at ~100 m) from the weather
	cache, same shape and rolling convention as read_radiation_forecast: hours
	from now to midnight from 'wind_today', after midnight from 'wind_tomorrow'.
	Cached together with the radiation in one Open-Meteo call (see
	get_radiation_forecast / read_radiation_forecast), so the emergency data
	needs no separate network request. Returns a 24-value list (None where
	unreported) or None if the cache has no wind data at all."""
	vz_in = {}
	try:
		with open(join(dirname(__file__), 'dirt_weather_cache.json'), 'r') as fi:
			vz_in = json_load(fi)
	except Exception:
		return None
	_rt, _rm, wt, wm = _weather_days(vz_in, datetime.now())
	if wt is None:
		return None
	wm = wm or [None] * 24
	now_hour = datetime.now().hour
	return [wt[h] if h >= now_hour else wm[h] for h in range(24)]


def _wind_index(v):
	"""Turbine-fleet output proxy from wind speed at hub height (m/s), 0..1.
	Zero below cut-in, a cubic ramp to rated (power ~ v^3), flat 1.0 above —
	the standard turbine shape, deliberately simple. Not calibrated to real
	GW; only the daily shape feeds the ranking."""
	if v is None or v <= EMERGENCY_WIND_V_CUTIN:
		return 0.0
	if v >= EMERGENCY_WIND_V_RATED:
		return 1.0
	span = EMERGENCY_WIND_V_RATED - EMERGENCY_WIND_V_CUTIN
	return ((v - EMERGENCY_WIND_V_CUTIN) / span) ** 3


def emergency_grid_data(expected_pv, basic_load):
	"""Grid dirtiness MODELLED from the weather forecast, for when no grid
	source gives anything even from cache — the alternative to the free
	timer, not to real data.

	dirtiness(h) = load_index(h) - generation_index(h), where generation is
	modelled solar + modelled wind and load is a fixed normalised profile of
	the NATIONWIDE grid (EMERGENCY_LOAD_PROFILE), not the house: the CO2 mix
	is a national quantity. The solar shape is taken from expected_pv (the
	radiation-scaled PV curve already computed), reused only for its
	across-the-day SHAPE, normalised to its own peak. Wind comes from
	read_wind_forecast (cached alongside the radiation, one Open-Meteo call).
	Both terms are 0..~1, and the plan only ranks the result, so absolute
	scaling is irrelevant. Modelled per hour, each hour filling its quarter
	hours alike.

	Returns the same dict shape read_grid_data returns (ratio/stale/
	source) so main() is agnostic, plus emergency=True. ratio
	is a pseudo-ratio (1 - dirtiness) purely so the dirt% machinery and the
	-v output keep working; its absolute value is meaningless, only the
	ordering is. None if the wind fetch fails too — then nothing can be
	modelled and main() falls through to the free timer."""
	wind = read_wind_forecast()
	if wind is None:
		return None

	if expected_pv is None:
		expected_pv = [0.0] * 24					# no PV curve yet (fresh install): wind alone carries the generation side
	pv_peak = max([p for p in expected_pv if p is not None] or [0.0]) or 1.0
	ratio_h = [None] * 24
	for h in range(24):								# h is the real hour-of-day
		solar_i = (expected_pv[h] / pv_peak) if expected_pv[h] is not None else 0.0
		wind_i  = _wind_index(wind[h]) or 0.0		# an unreported wind hour contributes nothing rather than breaking the sum
		gen = EMERGENCY_SOLAR_WEIGHT * solar_i + EMERGENCY_WIND_WEIGHT * wind_i
		ratio_h[h] = 1.0 - (EMERGENCY_LOAD_PROFILE[h] - gen)	# dirtier -> lower ratio -> higher dirt%, as with real data
	ratio = [ratio_h[s // SLOTS_PER_HOUR] for s in range(SLOTS_PER_DAY)]
	return {'ratio': ratio, 'stale': set(), 'emergency': True, 'source': 'model'}


def _empty_anchor(tuples, empty_v):
	"""Timestamp of the deepest voltage inside a run that STAYS at/below
	empty_v for at least EMPTY_MIN_DURATION_S — a real empty state, not a
	momentary dip. None if no run qualifies. Scans the raw samples, so a
	one- or two-second excursion under the threshold (load spike, inverter
	start, brief outage) is ignored rather than mistaken for the battery
	being flat and anchoring the integration from a false zero."""
	best_ts, best_v = None, None
	i, n = 0, len(tuples)
	while i < n:
		if tuples[i][1] <= empty_v:
			j = i
			while j < n and tuples[j][1] <= empty_v:
				j += 1
			if (tuples[j - 1][0] - tuples[i][0]) / 1000.0 >= EMPTY_MIN_DURATION_S:
				for ts, v, _s in tuples[i:j]:			# deepest point of this qualifying valley
					if best_v is None or v < best_v:
						best_v, best_ts = v, ts
			i = j
		else:
			i += 1
	return best_ts


def _neg_content_diagnosis(vz_bat_cap, raw_cap, battery_capacity_wh):
	"""Whether a negative reconstructed battery content is severe enough to
	warn about, and which of the two plausible causes it points to. Returns
	None (no warning), 'hardware' (raw_cap — the same channel data with NO
	efficiency loss applied — also breaches the limit, so no efficiency
	retuning could explain it away: the channel data itself must be wrong),
	or 'efficiency' (raw_cap is within bounds, so the configured efficiencies
	may simply be set lower than the installation's real losses — though a
	smaller channel fault remains possible too, see the message text).

	Efficiencies only ever push content DOWN from raw_cap, never up (both
	PV_to_bat_efficiency and bat_to_AC_efficiency are <= 100%), which is what
	makes raw_cap breaching the limit a firm 'not efficiency' signal rather
	than a guess."""
	if battery_capacity_wh <= 0:
		return None
	limit = -NEG_CONTENT_WARN_FRACTION * battery_capacity_wh
	if vz_bat_cap >= limit:
		return None
	return 'hardware' if raw_cap < limit else 'efficiency'


def get_vz_bat_cap():
	"""Reconstruct real battery energy content (Wh) by integrating PV and
	Inverter since the last known 'empty' state (voltage <= 3.0625 V/cell, i.e.
	49 V at 16 cells, scaled by cell_count). Returns (latest_voltage,
	content_Wh), or (None, None) if the data needed is unavailable — the
	caller then frees the battery (it cannot be steered without content) but
	still runs the wallbox paths that do not depend on content (see main()),
	rather than aborting the whole run."""
	days_back = 0
	latest_voltage = 0.0					# guard: set on the first (days_back==0) query below
	end = datetime.today().replace(microsecond=0)
	endstamp = str(int(end.timestamp())).ljust(13, '0')

	_empty_v = 3.0625 * conf.get('cell_count', 16)		# 49 V at 16S (empty-battery anchor)
	anchor_ts = None
	while True:
		begin = (datetime.today() - timedelta(days=days_back)).replace(hour=0, minute=0, second=0, microsecond=0)
		beginstamp = str(int(begin.timestamp())).ljust(13, '0')
		url = 'http://' + conf['vz_host_port'] + '/data.json?from=' + beginstamp + '&to=' + endstamp + '&uuid[]=' + conf['vz_chans']['Vbat']
		try:
			jresp = get(url=url, timeout=VZ_TIMEOUT_S).json()
			tuples = jresp['data'][0]['tuples']
		except Exception:
			print('dirt_shift: battery voltage data unusable'); return None, None
		# drop physically impossible samples (sensor fault / dropped link) before
		# anything reads them — below 2.5 V/cell every BMS has disconnected, so
		# such a value is never a real state and must not anchor or skew anything.
		_impl_v = IMPLAUSIBLE_V_PER_CELL * conf.get('cell_count', 16)
		tuples = [(ts, v, s) for ts, v, s in tuples if v >= _impl_v]
		jresp['data'][0]['tuples'] = tuples
		if not tuples:
			print('dirt_shift: no battery voltage data returned by volkszaehler.org'); return None, None
		if days_back == 0: latest_voltage = tuples[-1][1]
		anchor_ts = _empty_anchor(tuples, _empty_v)		# deepest point of a real (sustained) empty valley, not a momentary dip
		if anchor_ts is not None: break
		if days_back >= conf['max_days_empty_battery']:
			if verbose: print(days_back, '\tno empty battery state found')
			break
		days_back += 1

	if anchor_ts is None:
		# no sustained empty state within the search window: anchor at the
		# deepest sample as a last resort (integration then unbounded)
		min_ts, min_v = None, 999
		for ts, v, s in jresp['data'][0]['tuples']:
			if v <= min_v: min_ts, min_v = ts, v
		anchor_ts = min_ts
	if anchor_ts is None:
		print('dirt_shift: no usable battery voltage samples'); return None, None
	min_ts = anchor_ts
	# voltage at the anchor, for the -v line below — set here so it is defined
	# whichever branch found the anchor (the sustained-valley path returns only
	# a timestamp).
	min_v = next((v for ts, v, s in jresp['data'][0]['tuples'] if ts == anchor_ts), latest_voltage)

	begin = datetime.fromtimestamp(min_ts / 1000)
	end   = datetime.today().replace(microsecond=0)
	beginstamp = str(min_ts).ljust(13, '0')
	endstamp   = str(int(end.timestamp())).ljust(13, '0')
	url = 'http://' + conf['vz_host_port'] + '/data.json?from=' + beginstamp + '&to=' + endstamp
	for key in ['Inverter', 'PV']: url += '&uuid[]=' + conf['vz_chans'][key]

	try:
		jresp = get(url=url, timeout=VZ_TIMEOUT_S).json()
	except Exception:
		print('dirt_shift: battery capacity data unusable'); return None, None

	vz_bat_cap = 0.0
	raw_cap = 0.0		# same balance with NO efficiency applied at all (loss-free reference) — see the warning below
	for row in jresp['data']:
		if row['uuid'] == conf['vz_chans']['PV']:
			vz_bat_cap += abs(row['consumption']) * conf['PV_to_bat_efficiency'] * 0.01		# PV energy into the battery, charge loss applied
			raw_cap += abs(row['consumption'])
		elif row['uuid'] == conf['vz_chans']['Inverter']:
			vz_bat_cap -= abs(row['consumption']) / (conf['bat_to_AC_efficiency'] * 0.01)	# inverter AC output ALWAYS removes battery energy (loss divided back in) — abs+minus so the direction does not depend on the channel's sign convention, matching basic_load's abs(Inverter)
			raw_cap -= abs(row['consumption'])

	vz_bat_cap *= conf['bat_to_AC_efficiency'] * 0.01
	vz_bat_cap = int(vz_bat_cap)						# truncate once, here, so the value printed below is the value returned — a %.0f of the float would round and disagree with it by 1 Wh
	# a content clearly below empty is impossible — warn (always, so it reaches
	# the cron log). raw_cap (the same channel data with NO efficiency loss
	# applied at all) tells the two plausible causes apart (see
	# _neg_content_diagnosis). An anchor too many days back (see
	# EMPTY_MIN_DURATION_S) makes either effect larger by giving it more
	# throughput to accumulate over.
	_diag = _neg_content_diagnosis(vz_bat_cap, raw_cap, conf.get('battery_capacity_wh', 0))
	if _diag == 'hardware':
		print('dirt_shift: WARNING battery content came out %d Wh (below empty, impossible; '
		      'even with NO conversion loss assumed at all, the channel balance is %d Wh — still '
		      'impossible). Efficiency settings cannot explain this: the channel data itself is '
		      'likely wrong, e.g. an inverter logging demand it did not deliver (tripped RCD, '
		      'blown fuse, failed unit). Check the inverters.' % (vz_bat_cap, int(raw_cap)))
	elif _diag == 'efficiency':
		print('dirt_shift: WARNING battery content came out %d Wh (below empty, impossible), '
		      'but with NO conversion loss assumed at all the same channel data gives %d Wh '
		      '(plausible). PV_to_bat_efficiency / bat_to_AC_efficiency may be set lower than '
		      'this installation\'s real losses — check them against a real empty-to-empty '
		      'cycle. Could also be an inverter fault (tripped RCD, blown fuse, failed unit); '
		      'check the inverters too.' % (vz_bat_cap, int(raw_cap)))
	if verbose: print('battery content %d Wh (volkszaehler.org, min voltage %.1f V, latest %.1f V)' % (vz_bat_cap, min_v, latest_voltage))
	return latest_voltage, vz_bat_cap


# ── dirt_shift core logic (verified separately) ───────────────────────────────

def _export_dirtiness(now, r, slot_ms):
	"""Export the current slot's dirt% once per slot, and close the slot that
	just ended 1 s before this slot's boundary with the value it was
	exported with, so volkszaehler.org draws a flat step per quarter hour
	instead of a ramp between two values.

	What has been written is kept in the export record ('exported' in
	dirt_grid_cache.json): the slot, the ratio written at its start, and
	whether its own value ('written') and the closing point of the slot
	before ('closed') have reached volkszaehler.org. dirt_shift knows this
	only from its own successful writes. A second run in the same slot —
	a manual run, say — writes neither point again: volkszaehler.org keeps
	the first value for a timestamp and rejects another one (HTTP 400), and
	the record keeps the first value too, so the closing point at the next
	boundary matches the step as volkszaehler.org shows it. A write that
	failed is tried again by the next run in the same slot.

	Returns what write_dirtiness_to_vz would for the current value (True
	also when it was already written in this slot)."""
	if not conf.get('vz_dirtiness_uuid', ''):
		return None
	path = join(dirname(__file__), 'dirt_grid_cache.json')
	try:
		with open(path, 'r') as fi:
			cache = json_load(fi)
	except Exception:
		cache = {}
	rec = cache.get('exported') or {}
	d_now, s_now = now.strftime('%Y-%m-%d'), slot_of_day(now)
	ended = now.replace(minute=(now.minute // SLOT_MINUTES) * SLOT_MINUTES, second=0, microsecond=0) - timedelta(minutes=SLOT_MINUTES)
	if rec.get('date') == d_now and rec.get('slot') == s_now:
		new = dict(rec)
	else:
		prev = rec.get('ratio') if (rec.get('date') == ended.strftime('%Y-%m-%d') and rec.get('slot') == slot_of_day(ended)
		                            and rec.get('written', True)) else None	# a record without 'written' was stored on export
		new = {'date': d_now, 'slot': s_now, 'ratio': r, 'written': False, 'closed': prev is None, 'prev_ratio': prev}
	if not new.get('closed') and new.get('prev_ratio') is not None:
		new['closed'] = bool(write_dirtiness_to_vz((1.0 - new['prev_ratio']) * 100, slot_ms - 1000))
	written = True if new.get('written') else None
	if new.get('written'):
		if debug: print('dirtiness: this slot already written to volkszaehler.org (%.1f), not written again' % ((1.0 - new['ratio']) * 100))
	elif r is not None:
		written = write_dirtiness_to_vz((1.0 - r) * 100, slot_ms)
		new['written'], new['ratio'] = bool(written), r
	cache['exported'] = new
	try:
		with open(path, 'w') as fo:
			json_dump(cache, fo)
	except Exception as e:
		if verbose: print('failed to write the export record:', e)
	return written


def write_dirtiness_to_vz(value, ts_ms=None):
	"""Best-effort: POST one grid dirtiness value directly to
	volkszaehler.org's middleware API — no local file, no vzlogger meter
	involved: POST http://{vz_host_port}/data/{vz_dirtiness_uuid}.json with
	the value and its timestamp. Requires vz_dirtiness_uuid
	configured (a real channel UUID, created in volkszaehler.org beforehand); the
	host/port is the same vz_host_port dirt_shift already uses for its other
	volkszaehler.org queries. Sign convention matches the installation's existing
	power channels (Import positive = drawing from the grid, Inverter
	negative = feeding in): positive = renewables cover less than the load,
	negative = renewable surplus (renewables exceed the load). Checks the
	HTTP response status (raise_for_status) so a rejected write — wrong or
	unknown UUID, server error — is caught here rather than passing as silent
	success. Never raises further: a failed write must not abort the run.
	Returns True if the value reached volkszaehler.org, False if the write was
	attempted and failed, None if no UUID is configured (nothing attempted).
	The hourly table marks the written slot accordingly (see
	_hourly_debug_table). ts_ms is the volkszaehler.org timestamp in milliseconds;
	defaults to the real current time, but main() calls this with an
	explicit slot-boundary timestamp, plus a second call 1 s before that
	boundary with the previous slot's value, so volkszaehler.org shows a flat
	step at each quarter-hour boundary instead of interpolating a ramp
	between two values — see _export_dirtiness, which calls it at most once
	per point."""
	uuid = conf.get('vz_dirtiness_uuid', '')
	if not uuid:
		return None
	try:
		url = 'http://%s/data/%s.json' % (conf['vz_host_port'], uuid)
		resp = post(url=url, params={'value': value, 'ts': ts_ms if ts_ms is not None else int(time() * 1000)}, timeout=10)
		resp.raise_for_status()
		return True
	except Exception as e:
		if verbose: print('dirtiness write failed:', e)
		return False


def tasmota_power(ip, output):
	"""Query a Tasmota device's current relay state — 'cmnd=Power{output}'
	with no value is a read, not a write (see tasmota_set_power for that).
	'output' is the relay number as Tasmota names it ('1', '2', ... — '' for
	a single-relay device without a number). Returns True (on) / False (off)
	/ None on any request or parse failure — the caller (wallbox_switch) then
	treats it the same as 'didn't take effect yet' and retries."""
	try:
		key = 'POWER%s' % output if output else 'POWER'
		resp = get(url='http://%s/cm?cmnd=Power%s' % (ip, output), timeout=10).json()
		return resp.get(key) == 'ON'
	except Exception as e:
		if wb_verbose: print('tasmota status query failed:', e)
		return None


def tasmota_set_power(ip, output, on):
	"""Send a Tasmota Power Set command ('On'/'Off') for the given relay
	output — a plain HTTP GET, no retry or verification here (see
	wallbox_switch for that). Returns True if the HTTP request itself
	succeeded (status 200); says nothing about whether the relay actually
	changed — Tasmota accepts the command over HTTP independently of whether
	the physical relay responds."""
	try:
		action = 'On' if on else 'Off'
		resp = get(url='http://%s/cm?cmnd=Power%s%%20%s' % (ip, output, action), timeout=10)
		return resp.status_code == 200
	except Exception as e:
		if wb_verbose: print('tasmota set command failed:', e)
		return False


def wallbox_switch(ip, output, on):
	"""Set the wallbox relay to 'on'/'off' and verify it actually took effect
	by re-querying Tasmota's own relay status (tasmota_power) — up to 3
	attempts, 30 s apart, since a relay set command failing silently (device
	briefly unreachable, WiFi hiccup) must not be mistaken for success: the
	owner marker (see main()) is only ever set after a verified state change,
	never after just sending the command. Returns True once the verified
	state matches 'on', False if all 3 attempts failed to produce it."""
	for attempt in range(3):
		tasmota_set_power(ip, output, on)
		actual = tasmota_power(ip, output)
		if actual == on:
			return True
		if attempt < 2:
			sleep(30)
	print('dirt_shift: wallbox switch to %s failed after 3 attempts' % ('on' if on else 'off'))	# always: the relay is left in a state dirt_shift did not want
	return False


def recent_pv_power(minutes=15):
	"""Average PV power volkszaehler.org reports over the last 'minutes' (the PV
	channel already configured in vz_chans). main() uses it for the CURRENT
	slot of the plan — its demand, its surplus and what precharge could
	divert — rather than expected_pv[hour], an hourly mean, and the wallbox
	voltage path uses it for its PV-surplus test.

	The distinction matters on the ramp hours at each end of the day and
	under passing clouds: around sunset the modelled hourly mean can sit
	close to basic_load while real output is already far below it, and on a
	hazy day the forecast can be twice what the array delivers. A
	measurement has no such error for the slot happening right now.

	Returns None on any failure, which makes main() fall back to the
	forecast — never a hard error. The forecast stays in charge of every
	FUTURE slot."""
	end   = datetime.today().replace(microsecond=0)
	begin = end - timedelta(minutes=minutes)
	try:
		url = ('http://' + conf['vz_host_port'] + '/data.json?from='
		       + str(int(begin.timestamp())).ljust(13, '0') + '&to='
		       + str(int(end.timestamp())).ljust(13, '0') + '&uuid[]=' + conf['vz_chans']['PV'])
		row = get(url=url, timeout=VZ_TIMEOUT_S).json()['data'][0]
		if row.get('average') is not None:
			return abs(float(row['average']))		# sign convention varies by channel; production is a magnitude here
		tuples = row['tuples']
		return abs(sum(v for _ts, v, _s in tuples) / len(tuples))
	except Exception as e:
		if verbose: print('measured PV unavailable (%s) — budget falls back to the forecast' % e)
		return None


def battery_min_voltage(minutes):
	"""Lowest battery voltage volkszaehler.org reports over the last 'minutes'
	(the Vbat channel already configured for get_vz_bat_cap). Used only by
	the wallbox voltage path — a failure returns None rather than dying,
	since an unavailable reading must only disable that one optional path,
	never the run itself."""
	end   = datetime.today().replace(microsecond=0)
	begin = end - timedelta(minutes=minutes)
	url = ('http://' + conf['vz_host_port'] + '/data.json?from='
	       + str(int(begin.timestamp())).ljust(13, '0') + '&to='
	       + str(int(end.timestamp())).ljust(13, '0') + '&uuid[]=' + conf['vz_chans']['Vbat'])
	try:
		row = get(url=url, timeout=VZ_TIMEOUT_S).json()['data'][0]
		if row.get('min'):
			return row['min'][1]
		return min(v for _ts, v, _s in row['tuples'])	# no aggregate min: derive it from the raw samples
	except Exception as e:
		if wb_verbose: print('wallbox: battery voltage unavailable (%s) — voltage path skipped' % e)
		return None


def wallbox_energy_ok(spare, margin, engaged):
	"""The energy-based part of the wallbox switch-on decision (see
	wallbox_decide): whether the battery holds energy no planned slot needs
	— 'spare' from plan_discharge, what can be taken out now without cutting
	any planned slot short.

	Two thresholds, like the voltage path: switching ON demands
	WALLBOX_ENERGY_ON_FACTOR margins of spare, holding only one. A single
	margin is exactly one run's worth of wallbox draw, so a switch-on decided
	on less than that is undone by its own consequence at the very next run —
	the wallbox would flap on and off at the quarter hour without ever
	charging anything worth the name.

	'engaged' tracks THIS path only (see read_wallbox_energy_engaged), not
	the shared owner marker: the lower holding threshold must not prop up a
	relay some other path switched on."""
	headroom = margin if engaged else WALLBOX_ENERGY_ON_FACTOR * margin
	return spare > headroom


def wallbox_voltage_ok(min_v, engaged, pv_surplus):
	"""The voltage-based part of the wallbox decision (see wallbox_decide):
	True while the battery is full AND PV is producing more than the house
	uses — surplus that would otherwise be curtailed under zero feed-in,
	which the wallbox can take instead.

	Both halves are needed. 'Full' is the battery voltage not having dropped
	below the threshold over the last WALLBOX_V_WINDOW_MIN minutes; the
	minimum over that span also catches a real discharge load, which pulls
	the voltage down. 'pv_surplus' (measured PV above the hour's basic_load,
	see main()) states the path's purpose directly: without current surplus
	there is nothing to rescue, so at night or on a dull afternoon the path
	is off regardless of voltage — a charged battery resting in the
	plateau must never keep a car charging from the grid in a dirty hour.

	Two thresholds, not one: 'engaged' selects the lower WALLBOX_V_OFF
	value once this path is itself what is holding the wallbox on, so
	measurement noise and a passing cloud do not flip it every quarter hour.
	The band is kept narrow and above the LiFePO4 plateau (see the
	constants): a wide band would hide the discharge load the window is
	there to detect.

	'engaged' deliberately tracks THIS path only (see
	read_wallbox_voltage_engaged), not the shared owner marker: keying the
	lower threshold to the marker would let it hold on a relay the dirt%
	path switched on for a clean grid, long after that grid turned dirty.

	Both thresholds are per-cell and scaled by cell_count, like the
	empty-battery anchor in get_vz_bat_cap — a fixed pack voltage would
	silently mean something different on a battery that is not 16S."""
	if min_v is None or not pv_surplus:
		return False
	per_cell = WALLBOX_V_OFF_PER_CELL if engaged else WALLBOX_V_ON_PER_CELL
	return min_v >= per_cell * conf.get('cell_count', 16)


def _read_marker_file():
	"""Raw contents of the wallbox marker file (see read_wallbox_marker and
	read_wallbox_voltage_engaged, which each read one key out of it).
	Missing/unreadable file returns an empty dict, so every key falls back
	to its own default."""
	try:
		with open(join(dirname(__file__), 'dirt_wallbox_marker.json'), 'r') as fi:
			return json_load(fi)
	except Exception:
		return {}


def read_wallbox_energy_engaged():
	"""Whether the energy path itself is currently what holds the wallbox on
	— the hysteresis state for wallbox_energy_ok, kept separate from the
	ownership marker for the same reason voltage_on is. False when absent, so
	a first run starts on the stricter switch-on headroom."""
	return bool(_read_marker_file().get('energy_on', False))


def read_wallbox_voltage_engaged():
	"""Whether the voltage path itself is currently what holds the wallbox
	on — the hysteresis state for wallbox_voltage_ok, kept separate from the
	ownership marker on purpose (see wallbox_voltage_ok). False when absent,
	so a first run starts on the higher ON threshold."""
	return bool(_read_marker_file().get('voltage_on', False))


def read_wallbox_marker():
	"""Whether dirt_shift itself is the reason the wallbox relay is currently
	on — a small persistent marker (see main()), separate from the relay's
	real state, since dirt_shift may only ever switch off a relay it
	switched on itself: a manual activation must never be undone by
	dirt_shift, no matter how dirty the grid gets. Returns False (foreign,
	untouched) if no marker file exists yet — including on the very first
	run ever, so an already-on relay found with no prior history is treated
	as foreign rather than assumed to be dirt_shift's own."""
	return bool(_read_marker_file().get('dirt_shift_on', False))


def write_wallbox_marker(on=None, voltage_on=None, energy_on=None, on_since=None):
	"""Persist the wallbox marker file — the ownership flag (see
	read_wallbox_marker), the start of the slot it was switched on in
	(on_since, a timestamp — see wallbox_hold_left) and the per-path
	hysteresis states of the energy and voltage paths (see
	read_wallbox_energy_engaged / read_wallbox_voltage_engaged). Any may be
	omitted, in which case its
	stored value is kept: they are written at different points of a run and
	must not clobber one another. Best-effort: a failed write only means the
	next run re-derives the wrong assumption once, not a hard failure —
	never raises further."""
	data = _read_marker_file()
	if on is not None: data['dirt_shift_on'] = bool(on)
	if voltage_on is not None: data['voltage_on'] = bool(voltage_on)
	if energy_on is not None: data['energy_on'] = bool(energy_on)
	if on_since is not None: data['on_since'] = on_since
	try:
		with open(join(dirname(__file__), 'dirt_wallbox_marker.json'), 'w') as fo:
			json_dump(data, fo)
	except Exception as e:
		if wb_verbose: print('failed to write wallbox marker:', e)


def _dirt_rank_pct(dirt_now, all_dirt):
	"""Where dirt_now sits among the covered slots of the rolling window (real
	data only: main() leaves substitute values out of all_dirt), as a
	percentile: 0 means nothing in the window is cleaner, 100 that nothing is
	dirtier. None if dirt_now is None or no slot has a value at all.

	A rank, not a share of the median, because dirt% is a signed quantity
	((1 - renewables/load) * 100) that goes NEGATIVE whenever renewable
	generation exceeds load — routinely so on a windy, sunny day. A
	'percent of the median' test silently assumes the median is positive:
	with a positive median, a factor below 1 lowers the bar under it (the
	intended 'be pickier than average'), but with a negative median the same
	factor RAISES it above the median instead, inverting the whole test and
	locking the wallbox out precisely on the cleanest days. Percentages of a
	signed quantity carry no stable meaning at all.

	A rank has none of that: it is defined on the ordering alone, so it is
	immune to sign, offset and scale. It also gives the threshold a meaning
	that can be set without knowing anything about the data — 'only the
	cleanest N percent of the window' — instead of a factor whose effect
	depends on where the median happens to land.

	Only strictly cleaner slots count against dirt_now, so slots with the
	same value share the same (lower) rank and are treated alike rather
	than one of them being ranked out arbitrarily."""
	valid = [d for d in all_dirt if d is not None]
	if dirt_now is None or not valid:
		return None
	cleaner = sum(1 for d in valid if d < dirt_now)
	return 100.0 * cleaner / len(valid)


def wallbox_should_be_on(dirt_now, all_dirt):
	"""The dirt%-based part of the switch-on decision (see wallbox_decide,
	which combines it with the two battery-based parts): the current quarter
	hour must rank among the cleanest wallbox_cleanest_pct percent of the rolling
	window (see _dirt_rank_pct) AND sit at or below the absolute
	wallbox_absolute_max.

	This path answers exactly one question — is now a good time to charge the
	car from the GRID? — and nothing about the battery enters it. Whether the
	battery could be hurt by the wallbox is a separate question with a
	separate answer: while the wallbox runs, main() bounds battery discharge
	to the slot's planned energy (plus the spare energy on the energy path),
	so the rest of the car's draw is served by the grid by construction. Gating this path on the discharge mode instead
	would get that backwards: 'free' — the one mode that leaves the battery
	fully exposed — would permit the wallbox, while 'stop', where the
	battery cannot be touched at all, would forbid it.

	Precharge (see precharge_divert) never enters this decision — the two
	are fully independent. False if dirt_now or every entry in all_dirt is
	unavailable (no grid-data coverage for that quarter hour)."""
	rank = _dirt_rank_pct(dirt_now, all_dirt)
	if rank is None:
		return False
	return (rank <= conf['wallbox_cleanest_pct']
	        and dirt_now <= conf['wallbox_absolute_max'])

def wallbox_hold_left(on_since, slot_start, min_slots):
	"""Slots the wallbox must still stay on after dirt_shift switched it on,
	the current one included (0 = free to switch off): the relay, once closed, is held for at least
	min_slots slots (wallbox_min_slots), counted from the start of the slot
	it was switched on in — 2 keeps it on through that slot and the next.
	The car's charger and the relay are spared a start-stop every quarter
	hour when the decision flips at a threshold.

	Held, the relay stays on even with no path holding any more; the
	battery is still protected the usual way (main() caps a 'free' mode to
	the slot's planned energy while the wallbox runs without the energy or
	voltage path), so the car then draws from the grid. on_since missing
	(a marker without a switch-on time) holds nothing."""
	if on_since is None or min_slots <= 1:
		return 0
	done = int(round((slot_start - on_since) / (SLOT_MINUTES * 60.0)))
	return max(0, min_slots - done)		# slots still to stay on, the current one included


def wallbox_decide(dirt_now, all_dirt, energy_ok=False, voltage_ok=False):
	"""Whether the wallbox relay should be on right now — the single decision
	main() acts on, both for switching it on and for switching it off again.

	  should_on = wallbox_should_be_on(dirt_now, all_dirt)
	              OR energy_ok OR voltage_ok

	Each path names where the car's energy would come from, and that is the
	whole of what the decision is about:
	  - dirt path (wallbox_should_be_on): the grid is clean right now —
	    charge from the grid.
	  - energy path (wallbox_energy_ok): the battery holds energy no planned
	    slot needs, plus headroom — the car may draw on that. It is taken
	    from a plan computed WITHOUT the expected PV surplus: a running
	    wallbox is exactly the consumer that would eat that surplus before
	    it reaches the battery. Deliberately the stricter of the two, never
	    the laxer — a lower bar for the wallbox than for the battery would
	    let it empty the battery overnight.
	  - voltage path (wallbox_voltage_ok): the battery is full and still fed
	    by PV — surplus that would otherwise go to waste can go into the car.

	Protecting the battery from the car is NOT part of this decision. It is
	handled where battery discharge is actually controlled: while the
	wallbox runs, main() bounds the battery to the slot's planned energy
	(plus the spare energy on the energy path; not at all on the voltage
	path, where the battery is full and PV in surplus), so the grid covers
	the rest of the car. The
	two questions — good time to charge? / may the battery feed it? — are
	kept apart on purpose; folding the second into the first would make a
	mode gate point the wrong way (see wallbox_should_be_on).

	Because all paths run continuously, a relay dirt_shift itself switched
	on stays on as long as ANY path still holds, and switches off only once
	all of them fail at the same time and its minimum duration has passed
	(see wallbox_hold_left). Manual activations are never touched
	(see read_wallbox_marker). energy_ok and voltage_ok are computed by
	main(), which persists their hysteresis state, and only combined here —
	so what main() reports in -v is by construction the value decided on.
	Precharge never enters this decision."""
	return wallbox_should_be_on(dirt_now, all_dirt) or energy_ok or voltage_ok

def slot_of_day(t):
	"""Index of the timer slot a datetime falls into, counted from local
	midnight: 0 .. SLOTS_PER_DAY - 1. All quarter-hour lists (grid ratio,
	plan) are indexed this way, rolling like the hourly ones: a slot before
	the current one is really tomorrow's occurrence of it."""
	return t.hour * SLOTS_PER_HOUR + t.minute // SLOT_MINUTES


def plan_discharge(dirt, stale, demand, surplus, content, capacity, eta_in, eta_out):
	"""Hand out the battery content to the quarter hours of the rolling
	window in order of falling dirt% — the dirtiest first — and return
	(alloc, soc, spare).

	All lists run chronologically from the current slot (index 0) over the
	rolling window. demand[k] is the AC energy (Wh) the house needs in slot k
	beyond what PV covers there, surplus[k] the AC energy PV produces beyond
	the house's need; dirt[k] is that slot's dirt% (None where no grid data),
	stale[k] marks today's value standing in for a tomorrow not yet
	published. content is the battery's energy now (Wh, as get_vz_bat_cap
	reconstructs it), capacity its usable size (0 = unknown, no ceiling; a
	content above it raises the ceiling to the content — battery_capacity_wh
	is only a rough value, and energy actually in the battery is never
	treated as already lost), eta_in the PV-to-battery and eta_out the battery-to-AC efficiency.

	A simulation of the battery content runs alongside: surplus charges it
	(times eta_in, clipped at capacity), a planned discharge empties it (AC
	Wh divided by eta_out). Each candidate slot — every slot with a deficit,
	taken in order (real data before stale before uncovered; within each,
	dirtier first; ties to the earlier slot) — receives its full demand or
	as much of it as the battery can still give at that moment without any
	LATER slot falling below empty. That limit takes the clipping into
	account: energy taken out before a surplus that would otherwise be
	clipped at capacity costs nothing later, so it can be spent freely.

	This is what makes a separate time span unnecessary. With a refill in
	sight, everything that refill would clip is spent before it — on the
	dirtiest slots first, but on cleaner ones too if the dirty ones are
	already covered, since keeping it would only curtail PV. With no refill
	in sight (winter), only the dirtiest slots of the known window get
	anything, and what is left stays in the battery for the slots the next
	day's data will bring.

	alloc[k] is the planned AC energy for slot k, soc[k] the simulated
	content at the end of slot k with the plan in place, and spare the AC
	energy that can be taken out now on top of the plan without cutting any
	planned slot short — what is genuinely left over (see main(), which
	adds it to the current slot's budget, and the wallbox's energy path)."""
	n = len(demand)
	start = max(0.0, content)
	cap = max(capacity, start) if capacity and capacity > 0 else float('inf')	# a content above the configured capacity is real energy, not overflow: the setting is only a rough value
	alloc = [0.0] * n

	def simulate():
		soc, clip = [0.0] * n, [0.0] * n
		s = start
		for k in range(n):
			s += surplus[k] * eta_in
			if s > cap:
				clip[k] = s - cap
				s = cap
			s -= alloc[k] / eta_out
			soc[k] = s
		return soc, clip

	def takeable(k, soc, clip):
		# battery Wh slot k can still take: a cut of x there lowers every later
		# content by x, minus whatever a clip in between would have thrown away
		best, absorbed = float('inf'), 0.0
		for j in range(k, n):
			if j > k:
				absorbed += clip[j]
			best = min(best, soc[j] + absorbed)
		return max(0.0, best)

	def order(k):
		tier = 2 if dirt[k] is None else (1 if stale[k] else 0)
		return (tier, -(dirt[k] if dirt[k] is not None else 0.0), k)

	soc, clip = simulate()
	for k in sorted((k for k in range(n) if demand[k] > 0), key=order):
		x = min(demand[k], takeable(k, soc, clip) * eta_out)
		if x <= 0:
			continue
		alloc[k] = x
		soc, clip = simulate()
	spare = takeable(0, soc, clip) * eta_out if n else 0.0
	return alloc, soc, spare


def slot_decision(dirt, alloc, spare):
	"""Mode and energy budget for the current slot (index 0 of the plan, see
	plan_discharge). Returns (mode, budget_wh); budget_wh is None for 'free'
	and 0 for 'stop'.

	  - nothing planned and nothing spare: 'stop' — the battery is held for
	    dirtier slots, the house runs on PV and grid.
	  - planned, and no later planned slot is dirtier than this one: 'free'.
	    Whatever this slot draws beyond its plan is taken from cleaner slots
	    later on, which is a gain, not a loss — so there is no reason to cap
	    it.
	  - otherwise 'limit': the planned energy plus the spare, the planned
	    part raised by up to 100 % the closer this slot's dirt% sits to the
	    dirtiest planned slot. The house load fluctuates within a quarter
	    hour and around its average; a budget of exactly the average would
	    cut the battery off in every above-average slot. The plan is
	    recomputed every slot, so an overrun only shifts the remaining plan,
	    and the raise is largest where an overrun costs least."""
	a0 = alloc[0] if alloc else 0.0
	if a0 + spare < 1.0:
		return 'stop', 0
	d0 = dirt[0] if dirt else None
	planned = [dirt[k] for k in range(len(alloc)) if alloc[k] > 0 and dirt[k] is not None]
	if a0 > 0 and d0 is not None and not any(dirt[k] is not None and dirt[k] > d0 and alloc[k] > 0
	                                          for k in range(1, len(alloc))):
		return 'free', None
	raise_f = 0.0
	if a0 > 0 and d0 is not None and len(planned) > 1 and max(planned) > min(planned):
		raise_f = (d0 - min(planned)) / (max(planned) - min(planned))
	return 'limit', int(round(a0 * (1.0 + max(0.0, min(1.0, raise_f))) + spare))


def _precharge_threshold_line(dirt, stale, demand, alloc, rt_gap, now):
	"""The -v line on where precharge may cap pvpt: a quarter hour can only be
	diverted from if it is cleaner than the dirtiest unserved later one (real
	data, see precharge_divert) by at least rt_gap, so dirt% at or below
	that slot's dirt% minus the gap is the ceiling. Whether a slot below it
	actually diverts also depends on the room in the battery until then and
	on its being among the cleanest needed — the line shows the bound, not
	the decision."""
	unserved = [k for k in range(1, len(demand))
	            if dirt[k] is not None and not stale[k] and demand[k] - alloc[k] > 0.5]
	if not unserved:
		return 'precharge: gap %.1f points, nothing unserved — pvpt untouched' % rt_gap
	t = max(unserved, key=lambda k: (dirt[k], -k))
	start = now.replace(minute=(now.minute // SLOT_MINUTES) * SLOT_MINUTES, second=0, microsecond=0)
	return 'precharge: gap %.1f points, pvpt at dirt%% <= %.0f (dirtiest unserved: %.0f %s)' % (
		rt_gap, dirt[t] - rt_gap, dirt[t], _day(start + timedelta(minutes=SLOT_MINUTES * t)))


def precharge_ac_watts(pv_wh, divert_wh):
	"""The timer's ac field for a precharge slot, in watts, or None for no
	cap (ac field 100 = 100 %).

	pv_wh is the current slot's PV (measured over the last quarter hour where
	available), divert_wh what precharge_divert wants into the battery; the
	inverter is capped to what is left, PV minus diversion, as an average
	power over the slot. In watts, not percent: zeroinput reads an ac field
	up to 100 as a percentage of its max_input_power, not of the PV, so a
	share of the PV written as percent would cap far above the PV whenever
	the inverter is larger than the PV at that moment, and divert little or
	nothing. A watt value is independent of that setting; zeroinput only
	caps it to max_input_power.

	A cap of 100 W or less cannot be written as watts (it would be read as
	percent), so it becomes 0: zeroinput switches the inverter off, all PV
	goes into the battery and the house draws from the grid — a valid timer
	line, renewed or lifted like any other.

	The cap holds for the whole slot while the PV varies: rising PV puts
	more into the battery than planned, PV below the cap diverts nothing.
	The plan is recomputed every slot and absorbs either."""
	if divert_wh <= 0 or pv_wh <= 0:
		return None
	cap = (pv_wh - divert_wh) / SLOT_HOURS
	return int(round(cap)) if cap > 100 else 0


def precharge_round_trip_gap():
	"""Minimum dirt% gap (in points) between a later slot and the current one
	before precharge diverts PV through the battery for it: the round-trip
	loss of that detour (from PV_to_bat_efficiency and bat_to_AC_efficiency)
	times round_trip_margin, the user's trade-off setting between cost and
	cleanliness.

	Diverting D Wh of PV from the house into the battery means importing D Wh
	now and getting back only about D * eta_rt Wh later, so total grid import
	rises by the round-trip loss — that is the money side. It pays off in CO2
	only while the later slot is dirtier than now by more than that loss. The
	loss is expressed on the full 100-point scale, i.e. as if the later slot
	sat at dirt% 100 — the most it can ever demand — so the threshold stays a
	plain difference and therefore sign-safe (dirt% goes negative on windy
	days, where a multiplicative form would invert). That errs on the
	cautious side. round_trip_margin 1.0 means 'divert as soon as it is a net
	CO2 gain'; larger values demand a clearer gain first, and a very large
	value effectively turns precharge off. Values below 1.0 are raised to
	1.0: below it precharge would cost CO2 even with a perfect forecast."""
	eta_rt = conf['PV_to_bat_efficiency'] * conf['bat_to_AC_efficiency'] * 0.0001
	margin = max(1.0, float(conf.get('round_trip_margin', 1.5)))
	return (1.0 - eta_rt) * 100.0 * margin


def precharge_divert(dirt, stale, demand, alloc, soc, divertable, content, capacity, eta_in, eta_out, rt_gap):
	"""Wh of PV to divert into the battery in the current slot (index 0) — the
	optional precharge path (precharge_enabled). The house draws that share
	from the grid instead; the one deliberate exception to dirt_shift's pvpt
	guarantee (see write_timer).

	The same idea as the plan, from the charging side. What the plan could
	not serve — demand[k] - alloc[k] in real-data slots — is what extra
	charge would be spent on. Each such slot is matched with the CLEANEST
	earlier slot that can divert PV (divertable[k]: the PV feeding the house
	there) and that is cleaner by at least rt_gap (precharge_round_trip_gap);
	the dirtiest unserved slots are matched first. The current slot's share
	of those matches is the answer: 0 unless it is among the cleanest slots
	still needed for a dirtier one later.

	Only real grid data counts: stale and uncovered slots are neither
	diverted from nor diverted for. Nothing is diverted in a slot that has a
	planned discharge of its own (precharging and discharging at once would
	only cost the round trip).

	Diverted energy must also still be in the battery when the target slot
	comes: it raises the content of every slot in between, and wherever the
	battery would run full there anyway (a PV surplus clipped at capacity),
	the extra is clipped instead and lost — more grid import for nothing. So
	each match from source c to target t is limited by the smallest free
	room in the battery over the slots c .. t-1, taken from the plan's
	simulated content (soc, see plan_discharge: level after the slot's
	charge = soc + that slot's planned discharge), and that room is used up
	as matches claim it. Room is battery Wh; a diverted PV Wh puts eta_in
	of it into the battery."""
	n = len(demand)
	if n == 0 or alloc[0] > 0 or dirt[0] is None or stale[0] or divertable[0] <= 0:
		return 0.0
	start = max(0.0, content)
	cap = max(capacity, start) if capacity and capacity > 0 else float('inf')	# as in plan_discharge
	room = [cap - (soc[j] + alloc[j] / eta_out) for j in range(n)]			# battery Wh still free after each slot's charge
	need = {k: (demand[k] - alloc[k]) / (eta_in * eta_out) for k in range(1, n)
	        if dirt[k] is not None and not stale[k] and demand[k] - alloc[k] > 0.5}
	left = {k: divertable[k] for k in range(n)
	        if dirt[k] is not None and not stale[k] and divertable[k] > 0 and alloc[k] <= 0}
	share_now = 0.0
	for t in sorted(need, key=lambda k: (-dirt[k], k)):
		for c in sorted((c for c in left if c < t and dirt[t] - dirt[c] >= rt_gap and left[c] > 0),
		                key=lambda c: (dirt[c], c)):
			if need[t] <= 0:
				break
			fits = min(room[c:t]) / eta_in			# PV Wh that still arrive at t
			x = min(left[c], need[t], max(0.0, fits))
			if x <= 0:
				continue
			left[c] -= x
			need[t] -= x
			for j in range(c, t):
				room[j] -= x * eta_in
			if c == 0:
				share_now += x
	return share_now


GRAPH_ROWS = 20		# fixed dirt% scale of the -g graph: 20 rows of 5 points, 0..95
GRAPH_STEP = 5
GRAPH_LEVELS = 4		# heights per row: the lower row edge, 1/4, 1/2, 3/4 (1.25 points each)
# real grid data per height, index 0 = the lower edge of the row, drawn
# together with the edge mark ([4]) at the top of the row below, so the pair
# reads as one line on the row boundary
GRAPH_REAL = ('▁', '▄', '■', '▀', '▔')
GRAPH_SUBSTITUTE = '□'	# empty square: substitute value, one per 5-point row

def _wallbox_dirt_slots(grid_data):
	"""The quarter hours of the window in which the wallbox's dirt path would
	switch on, judged from this run: real data only, each slot measured
	against the same real-data window as the decision itself (see
	wallbox_should_be_on). The energy and voltage paths depend on the
	battery and PV at that moment and cannot be foreseen; the minimum
	on-duration is not included either."""
	ratio = grid_data['ratio']
	stale = grid_data.get('stale', set())
	all_dirt = [(1.0 - x) * 100 if x is not None and s not in stale else None for s, x in enumerate(ratio)]
	return {s for s, d in enumerate(all_dirt) if d is not None and wallbox_should_be_on(d, all_dirt)}

def _dirt_graph(now, grid_data, wallbox_slots=None):
	"""Print dirt% over the rolling window as a text graph (-g): one column
	per quarter hour, starting with the current one (96 columns), and always
	GRAPH_ROWS rows on a fixed scale of GRAPH_STEP points, 0 at the bottom,
	so the level can be read at a glance and compared from run to run. Each
	row holds GRAPH_LEVELS evenly spaced heights, 1.25 points apart; a value
	is drawn at the nearest one. In the 80 row: around 80 on the lower row
	edge (79.375 <= d < 80.625), drawn as the edge mark [0] in this row plus
	[4] at the top of the 75 row, so the pair reads as one line on the
	boundary; around 81.25 as [1], 82.5 as [2], 83.75 as [3]. Below 0 lands
	on the lower edge of the bottom row, 100 and above on the upper edge of
	the top row. This applies to real grid data (Energy-Charts, or SMARD
	converted), drawn with GRAPH_REAL. A substitute value (today's standing
	in for a tomorrow not yet published, grid_data['stale']) is only a rough
	copy, so it gets no finer resolution: GRAPH_SUBSTITUTE (an empty square)
	in the row of its 5-point band (84 in the 80 row), below 0 in the bottom
	row, 95 and above in the top row. A slot without any value stays empty. The axis carries a '+' at every full
	hour with the hour below it; with wallbox_slots (see _wallbox_dirt_slots)
	an '=' replaces the axis character in each quarter hour the wallbox's
	dirt path would switch on."""
	ratio = grid_data['ratio']
	stale = grid_data.get('stale', set())
	now_slot = slot_of_day(now)
	slots = [(now_slot + k) % SLOTS_PER_DAY for k in range(SLOTS_PER_DAY)]
	grid = [[' '] * SLOTS_PER_DAY for _ in range(GRAPH_ROWS)]		# grid[row][column]
	level_step = GRAPH_STEP / GRAPH_LEVELS
	for col, s in enumerate(slots):
		if ratio[s] is None:
			continue
		d = round((1.0 - ratio[s]) * 100, 6)		# rounded: float noise must not move a value across a level
		if s in stale:
			grid[min(GRAPH_ROWS - 1, max(0, int(d // GRAPH_STEP)))][col] = GRAPH_SUBSTITUTE
			continue
		k = int(d / level_step + 0.5) if d > 0 else 0		# nearest height, counted from 0 at the bottom
		k = min(GRAPH_LEVELS * GRAPH_ROWS, k)
		row, pos = divmod(k, GRAPH_LEVELS)
		if pos:
			grid[row][col] = GRAPH_REAL[pos]
		else:												# on a row boundary: the pair across it
			if row < GRAPH_ROWS:
				grid[row][col] = GRAPH_REAL[0]
			if row > 0:
				grid[row - 1][col] = GRAPH_REAL[GRAPH_LEVELS]
	if grid_data.get('emergency'):
		print('*** dirt% below is MODELLED (grid data unavailable) ***')
	start = now.replace(minute=(now.minute // SLOT_MINUTES) * SLOT_MINUTES, second=0, microsecond=0)
	print('dirt%% graph from %s   %s real data   %s substitute%s' % (_day(start), ''.join(GRAPH_REAL), GRAPH_SUBSTITUTE,
	      '   = wallbox (dirt path)' if wallbox_slots is not None else ''))
	for row in range(GRAPH_ROWS - 1, -1, -1):
		print(('%3d %s' % (row * GRAPH_STEP, ''.join(grid[row]))).rstrip())
	axis = ''.join('=' if wallbox_slots and s in wallbox_slots else '+' if s % SLOTS_PER_HOUR == 0 else '-' for s in slots)
	labels = [' '] * (SLOTS_PER_DAY + 2)
	for k, s in enumerate(slots):
		if s % SLOTS_PER_HOUR == 0:
			for i, ch in enumerate(str(s // SLOTS_PER_HOUR)):
				labels[k + i] = ch
	print('    ' + axis)
	print('    ' + ''.join(labels).rstrip())


def _hourly_debug_table(now, pv_curve, radiation, expected_pv, basic_load, grid_data, plan=None, dirt_written=None, radiation_stale=None):
	"""Print one aligned table (-v; 24 rows, chronological from the current hour,
	wrapping past midnight) combining the PV reference curve, the
	shortwave-radiation forecast, the clear-sky index derived from it (see
	scaled_pv_curve/clear_sky_ghi), expected PV, basic_load, their balance,
	the grid dirtiness of the hour's quarter hours and the energy the plan
	gives the hour (see plan_discharge) — everything the discharge decision
	draws on, in one place.

	If the current hour is partly past, a 25th row closes the table: the
	same hour of tomorrow, with only its quarters before the current slot
	(the window's last slots) and their plan.

	'balance' is expected_pv[h] - basic_load[h] (signed): positive means a
	surplus (charging) hour, negative a deficit hour; at night simply
	-basic_load. 'dirt% by quarter' lists the dirt% of the hour's slots,
	(1 - ratio) * 100 (see write_dirtiness_to_vz); in the current hour, slots
	already past are left out and the current slot carries a marker for the
	volkszaehler.org write of its value: '*' if it reached volkszaehler.org,
	'!' if the write failed, none if no UUID is configured. A leading '.'
	marks a value that is really today's standing in for a tomorrow not yet
	published — on 'rad_Wm2' for the radiation forecast (radiation_stale), on
	the dirt% values for the grid data (grid_data['stale']); the two come
	from separate sources and can differ. A leading '~' marks a dirt% value
	from SMARD converted to the Energy-Charts scale (grid_data['converted'],
	see compose_grid_window). 'plan' is the AC energy (Wh) the
	plan gives the hour's slots ('-' for none).

	A final line sums expected_pv, basic_load, their difference and the plan
	over the 24 hours, and gives the plain average dirt% over every covered
	slot."""
	ratio = grid_data['ratio']
	grid_stale = grid_data.get('stale', set())
	grid_converted = grid_data.get('converted', set())
	radiation_stale = radiation_stale or set()
	now_slot = slot_of_day(now)
	print('')
	if grid_data.get('emergency'):
		print('*** dirt% below is MODELLED (grid data unavailable) — solar+wind forecast vs. a fixed load profile, not real grid data ***')
	print('dirt%% source: %s' % grid_data.get('source', '?'))
	q_w = SLOTS_PER_HOUR * 5
	print('%-3s %8s %8s %5s %8s %8s %8s  %-*s %6s' % ('hr', 'PV_curve', 'rad_Wm2', 'clr%', 'exp_PV', 'basic_ld', 'balance',
	                                                q_w, 'dirt% by quarter', 'plan'))
	plan_sum = 0
	for k in range(24):
		h = (now.hour + k) % 24
		pv  = round(pv_curve[h]) if pv_curve is not None else '-'
		r   = radiation[h] if (radiation is not None and h < len(radiation)) else None
		if r is not None:
			d = now if h >= now.hour else now + timedelta(days=1)		# same rolling-date rule as scaled_pv_curve
			csghi = clear_sky_ghi(d, h + 0.5)
			rad_s = str(round(r))
			clr   = ('%d' % round(min(100.0, 100.0 * r / csghi))) if csghi > 0 else '-'
		else:
			rad_s, clr = '-', '-'
		if h in radiation_stale: rad_s = '.' + rad_s
		exp = round(expected_pv[h]) if expected_pv is not None else '-'
		bl  = round(basic_load[h]) if basic_load is not None else '-'
		if expected_pv is not None and basic_load is not None:
			bal = '%+d' % (exp - bl)	# from the ROUNDED column values, so the row adds up as displayed; at night simply -basic_load
		else:
			bal = '-'
		quarters, plan_h = [], None
		for q in range(SLOTS_PER_HOUR):
			s = h * SLOTS_PER_HOUR + q
			if k == 0 and s < now_slot:
				quarters.append('')							# already past in the current hour
				continue
			rs = ratio[s]
			v = ('%.0f' % ((1.0 - rs) * 100)) if rs is not None else '-'
			if s == now_slot and dirt_written is not None:
				v = ('*' if dirt_written else '!') + v
			if s in grid_stale: v = '.' + v
			elif s in grid_converted: v = '~' + v
			quarters.append(v)
			if plan is not None and plan.get(s, 0) > 0:
				plan_h = (plan_h or 0) + plan[s]
		q_s = ''.join('%5s' % v for v in quarters)
		if plan_h is not None:
			plan_sum += plan_h
		print('%2d  %8s %8s %5s %8s %8s %8s  %-*s %6s' % (h, pv, rad_s, clr, exp, bl, bal, q_w, q_s,
		                                                ('%d' % round(plan_h)) if plan_h is not None else '-'))
	if now_slot % SLOTS_PER_HOUR:
		# The window ends inside the current hour of tomorrow: its quarters before
		# the current slot belong to tomorrow (slot-of-day indexing, see
		# compose_grid_window). One more row, quarters and plan only, so the
		# table shows every slot the plan covers and the plan column sums up
		# to the plan total of the -v line.
		h, quarters, plan_h = now.hour, [], None
		for q in range(SLOTS_PER_HOUR):
			s = h * SLOTS_PER_HOUR + q
			if s >= now_slot:
				quarters.append('')
				continue
			rs = ratio[s]
			v = ('%.0f' % ((1.0 - rs) * 100)) if rs is not None else '-'
			if s in grid_stale: v = '.' + v
			elif s in grid_converted: v = '~' + v
			quarters.append(v)
			if plan is not None and plan.get(s, 0) > 0:
				plan_h = (plan_h or 0) + plan[s]
		if plan_h is not None:
			plan_sum += plan_h
		print('%2d  %8s %8s %5s %8s %8s %8s  %-*s %6s' % (h, '', '', '', '', '', '', q_w, ''.join('%5s' % v for v in quarters),
		                                                ('%d' % round(plan_h)) if plan_h is not None else '-'))
	dash8 = '-' * 8
	print('%-3s %8s %8s %5s %8s %8s %8s  %-*s %6s' % ('', '', '', '', dash8, dash8, dash8, q_w, '', '------'))
	exp_sum = sum(round(x) for x in expected_pv) if expected_pv is not None else None
	bl_sum  = sum(round(x) for x in basic_load) if basic_load is not None else None
	bal_sum = (exp_sum - bl_sum) if (exp_sum is not None and bl_sum is not None) else None
	valid_ratio = [r for r in ratio if r is not None]
	dirt_avg = sum((1.0 - r) * 100.0 for r in valid_ratio) / len(valid_ratio) if valid_ratio else None
	print('%-3s %8s %8s %5s %8s %8s %8s  %-*s %6s' % (
		'', '', '', '',
		('%d' % exp_sum) if exp_sum is not None else '-',
		('%d' % bl_sum) if bl_sum is not None else '-',
		('%+d' % bal_sum) if bal_sum is not None else '-',
		q_w, ('Ø %.0f' % dirt_avg) if dirt_avg is not None else '',
		('%d' % round(plan_sum)) if plan is not None else '-'))	# summed unrounded, rounded once: equals the plan total of the -v line
	print('')


def main():
	vz = read_average()
	basic_load = vz['basic_load']
	now = datetime.now()
	pv_curve = read_pv_curve()
	radiation, radiation_stale = read_radiation_forecast()	# also refreshes the raw weather cache on disk if the hour changed — must run before write_daily_pv_forecast reads that same cache below, or the first run of a new day would still see yesterday's data
	write_daily_pv_forecast(pv_curve, now)
	expected_pv = scaled_pv_curve(pv_curve, radiation, now)
	grid_data = read_grid_data()					# before get_vz_bat_cap, so all cache notices print together
	if grid_data is None:
		# no grid source gives anything, not even from cache: model the
		# dirtiness from the weather forecast rather than dropping straight to
		# the free timer. Clearly a fallback — flagged below and in the table —
		# never mistaken for data.
		grid_data = emergency_grid_data(expected_pv, basic_load)
		if grid_data is not None:
			print('*** grid data unavailable (Energy-Charts, SMARD) — MODELLED emergency data (solar+wind forecast, load profile); not real grid data ***')
	if grid_data is None:
		die('grid data unavailable (Energy-Charts and SMARD failed, no usable cache, weather model unavailable)', conf['timer.txt'])
	_voltage, content = get_vz_bat_cap()
	# content is None means the battery energy could not be reconstructed
	# (volkszaehler.org gap). The battery side genuinely cannot be steered
	# without it — the plan hinges on content — so it goes free. But the
	# wallbox side is redundant: its dirt path needs no content, so the run
	# continues to the wallbox block below rather than aborting, and only the
	# content-dependent wallbox path (energy) drops out there.
	battery_steerable = content is not None

	ratio = grid_data['ratio']
	now_slot = slot_of_day(now)
	r = ratio[now_slot]
	slot = now.replace(second=0, microsecond=0, minute=(now.minute // SLOT_MINUTES) * SLOT_MINUTES)
	slot_ms = int(slot.timestamp() * 1000)
	if grid_data.get('emergency'):
		# modelled values are a relative ranking, not a grid measurement — they
		# must never enter the volkszaehler.org dirtiness history as if they were
		dirt_written = None
	else:
		dirt_written = _export_dirtiness(now, r, slot_ms)

	# ── the plan, in slots from now over the rolling 24 hours ───────────────
	# Per slot: the house's net demand or the PV surplus (AC Wh), the slot's
	# dirt% and whether it is a substitute. Without a PV forecast (curve
	# never successfully computed, e.g. fresh install), a zero-PV day is
	# assumed — conservative, but keeps the plan computable. The current slot
	# uses the PV measured over the last quarter hour where available: an
	# hourly forecast mean is too coarse for the slot happening right now.
	pv_for_plan = expected_pv if expected_pv is not None else [0.0] * 24
	pv_meas = recent_pv_power()
	stale_set = grid_data.get('stale', set())
	slots = [(now_slot + k) % SLOTS_PER_DAY for k in range(SLOTS_PER_DAY)]
	load_s, pv_s, dirt_s, stale_s = [], [], [], []
	for k, s in enumerate(slots):
		h = s // SLOTS_PER_HOUR
		load_s.append(basic_load[h] * SLOT_HOURS)
		pv_w = pv_meas if (k == 0 and pv_meas is not None) else pv_for_plan[h]
		pv_s.append(pv_w * SLOT_HOURS)
		dirt_s.append((1.0 - ratio[s]) * 100.0 if ratio[s] is not None else None)
		stale_s.append(s in stale_set)
	demand = [max(0.0, l - p) for l, p in zip(load_s, pv_s)]
	surplus = [max(0.0, p - l) for l, p in zip(load_s, pv_s)]
	eta_in, eta_out = conf['PV_to_bat_efficiency'] * 0.01, conf['bat_to_AC_efficiency'] * 0.01
	capacity = conf.get('battery_capacity_wh', 0)

	ac_w, budget, alloc, spare, divert = None, None, None, 0.0, 0.0
	if not battery_steerable:
		mode, detail = 'free', ' [battery content unavailable — free]'
	else:
		alloc, soc, spare = plan_discharge(dirt_s, stale_s, demand, surplus, content, capacity, eta_in, eta_out)
		mode, budget = slot_decision(dirt_s, alloc, spare)
		detail = ''
		if conf.get('precharge_enabled', False) and not grid_data.get('emergency'):
			divertable = [min(l, p) for l, p in zip(load_s, pv_s)]	# the PV feeding the house: the part that can be diverted at all
			divert = precharge_divert(dirt_s, stale_s, demand, alloc, soc, divertable, content, capacity,
			                          eta_in, eta_out, precharge_round_trip_gap())
			ac_w = precharge_ac_watts(pv_s[0], divert)
	if verbose:
		plan_by_slot = {s: alloc[k] for k, s in enumerate(slots)} if alloc is not None else None
		_hourly_debug_table(now, pv_curve, radiation, expected_pv, basic_load, grid_data, plan_by_slot, dirt_written, radiation_stale)
	if graph:
		_dirt_graph(now, grid_data, _wallbox_dirt_slots(grid_data) if conf.get('wallbox_enabled', False) else None)

	# ── wallbox, decided BEFORE the timer line is written ────────────────────
	# Its result feeds the discharge mode: while the wallbox runs, the battery
	# is bounded to the slot's plan (see the battery-side cap below), so the
	# car's draw lands on the grid. Deciding
	# the wallbox first is what lets that cap take effect in the same slot the
	# relay closes, rather than one run late.
	wallbox_on = False
	energy_ok = voltage_ok = False
	if conf.get('wallbox_enabled', False):
		dirt_now = (1.0 - r) * 100 if r is not None else None
		_stale = grid_data.get('stale', set())
		all_dirt = [(1.0 - x) * 100 if x is not None and s not in _stale else None	# real data only: a substitute is today's value, it says nothing about tomorrow
		            for s, x in enumerate(ratio)]
		marker = read_wallbox_marker()
		e_engaged = read_wallbox_energy_engaged()
		v_engaged = read_wallbox_voltage_engaged()
		# Each path is independent and redundant: a missing input drops only its
		# own path, the others still decide. energy needs content, voltage needs
		# a battery-voltage reading, dirt needs the (possibly modelled) grid data.
		# Track which paths actually had the data to judge — if NONE did, the
		# relay is left exactly as it is (no switch either way), rather than
		# switching off on an absence of information.
		energy_available = battery_steerable
		if energy_available:
			# the plan once more, WITHOUT the expected PV surplus: a running
			# wallbox is exactly the consumer that would eat that surplus before
			# it ever reached the battery, so it must not be counted here
			_a, _s, spare_wb = plan_discharge(dirt_s, stale_s, demand, [0.0] * len(demand), content, capacity, eta_in, eta_out)
			margin = conf['wallbox_typical_power'] * SLOT_HOURS
			energy_ok = wallbox_energy_ok(spare_wb, margin, e_engaged)
		else:
			margin = spare_wb = None
		min_v = battery_min_voltage(WALLBOX_V_WINDOW_MIN)
		pv_surplus = pv_meas is not None and pv_meas > basic_load[now.hour]
		voltage_available = min_v is not None and pv_meas is not None
		voltage_ok = wallbox_voltage_ok(min_v, v_engaged, pv_surplus)
		dirt_available = dirt_now is not None
		write_wallbox_marker(energy_on=energy_ok, voltage_on=voltage_ok)	# hysteresis states, tracked whether or not the relay itself changes
		should_on = wallbox_decide(dirt_now, all_dirt, energy_ok, voltage_ok)
		slot_start = now.replace(minute=(now.minute // SLOT_MINUTES) * SLOT_MINUTES, second=0, microsecond=0)
		min_slots = max(1, int(conf.get('wallbox_min_slots', 2)))
		hold_left = wallbox_hold_left(_read_marker_file().get('on_since'), slot_start.timestamp(), min_slots) if marker else 0
		any_path_decidable = energy_available or voltage_available or dirt_available
		action = 'none'
		if not any_path_decidable:
			action = 'no data — relay left unchanged'
		elif should_on and not marker:
			action = 'switch on (verified)' if wallbox_switch(conf['wallbox_ip'], conf['wallbox_output'], True) else 'switch on FAILED'
			if action.endswith('(verified)'): write_wallbox_marker(True, on_since=slot_start.timestamp())
		elif not should_on and marker and hold_left > 0:
			action = 'held on, minimum %d slots (%d left)' % (min_slots, hold_left)
		elif not should_on and marker:
			action = 'switch off (verified)' if wallbox_switch(conf['wallbox_ip'], conf['wallbox_output'], False) else 'switch off FAILED'
			if action.endswith('(verified)'): write_wallbox_marker(False)
		# the state the relay is actually in for this slot, after switching:
		# on if we switched it on (verified) or it was ours and stays on
		wallbox_on = read_wallbox_marker()
		if wb_verbose:
			rank_pct = _dirt_rank_pct(dirt_now, all_dirt)
			# each path reports its own verdict first, then the values it was reached from,
			# so the three lines read the same way and should_on below is just their OR
			# each value with the comparison that holds now: '>' marks the condition that keeps dirt_ok False
			def _cmp(v, limit, unit=''):
				if v is None: return '-'
				for digits in (0, 1, 2):	# as many decimals as it takes to never print '46 > 46'
					shown = '%.*f' % (digits, v)
					if v <= limit or float(shown) > limit: break
				return '%s%s %s %s%g%s' % (shown, unit, '<=' if v <= limit else '>', 'cleanest ' if unit else '', limit, unit)
			print('wallbox: dirt_ok    %-5s   dirt%% %s   rank %s' % (
				wallbox_should_be_on(dirt_now, all_dirt),
				_cmp(dirt_now, conf['wallbox_absolute_max']),
				_cmp(rank_pct, conf['wallbox_cleanest_pct'], '%')))
			if energy_available:
				_headroom = margin if e_engaged else WALLBOX_ENERGY_ON_FACTOR * margin
				print('wallbox: energy_ok  %-5s   spare without PV %.0f - headroom %.0f = %.0f Wh (%s)' % (
					energy_ok, spare_wb, _headroom, spare_wb - _headroom, 'engaged' if e_engaged else 'idle'))
			else:
				print('wallbox: energy_ok  %-5s   (battery content unavailable — path skipped)' % energy_ok)
			_v_thr = (WALLBOX_V_OFF_PER_CELL if v_engaged else WALLBOX_V_ON_PER_CELL) * conf.get('cell_count', 16)
			print('wallbox: voltage_ok %-5s   min %s V over %d min (>=%.1f V, %s), PV %s W vs load %.0f W' % (
				voltage_ok, ('%.1f' % min_v) if min_v is not None else '-',
				WALLBOX_V_WINDOW_MIN, _v_thr, 'engaged' if v_engaged else 'idle',
				('%.0f' % pv_meas) if pv_meas is not None else '-', basic_load[now.hour]))
			print('wallbox: should_on  %-5s   marker(before) %s   action: %s' % (should_on, marker, action))

	# ── battery-side cap while the wallbox runs ─────────────────────────────
	# A running car must not be what spends the plan. 'free' would hand it the
	# battery without limit, and the raise in a 'limit' budget (meant for the
	# house load scattering around its mean, see slot_decision) would let it
	# take that too. So while the wallbox is on, the battery gives this slot
	# its planned share only, plus — on the energy path — the spare energy
	# that path was switched on for (spare_wb, from the plan without the PV
	# surplus); the grid carries the rest of the car. This holds whatever
	# keeps the relay on: a path, or the minimum duration (wallbox_min_slots)
	# with no path left, where the plan's share alone applies. Only the
	# voltage path is exempt: the battery is full and PV is in surplus, so
	# whatever the car takes would otherwise be curtailed. 'stop' stays
	# 'stop'.
	if battery_steerable and wallbox_on and not voltage_ok and mode in ('free', 'limit'):
		allowed = alloc[0] + (spare_wb if energy_ok else 0.0)
		cap_budget = int(round(allowed))
		if mode == 'free' or cap_budget < budget:
			mode, budget = ('limit', cap_budget) if cap_budget >= 1 else ('stop', 0)
			detail += (' [wallbox: battery limited to plan + spare]' if energy_ok
			           else ' [wallbox: battery limited to plan, car on the grid]')

	if verbose:
		if battery_steerable:
			_soc_pct = ('%d%%' % round(100.0 * content / capacity)) if capacity > 0 else '?'
			planned = [k for k in range(len(alloc)) if alloc[k] > 0]
			real_planned = [dirt_s[k] for k in planned if dirt_s[k] is not None and not stale_s[k]]
			unserved = sum(demand[k] - alloc[k] for k in range(len(alloc)) if not stale_s[k])
			print('content %d Wh (%s)   plan %.0f Wh in %d slots%s, unserved %.0f Wh, spare %.0f Wh' % (
				content, _soc_pct, sum(alloc), len(planned),
				(' down to dirt%% %.0f' % min(real_planned)) if real_planned else '', unserved, spare))
			print('now: dirt%% %s   demand %.0f Wh   planned %.0f Wh%s   =>  mode: %s%s' % (
				('%.0f' % dirt_s[0]) if dirt_s[0] is not None else '-', demand[0], alloc[0], detail, mode.upper(),
				(' (budget %d Wh)' % budget) if mode == 'limit' else ''))
		else:
			print('content unavailable%s   =>  mode: %s' % (detail, mode.upper()))
		if alloc is not None and conf.get('precharge_enabled', False) and not grid_data.get('emergency'):
			print(_precharge_threshold_line(dirt_s, stale_s, demand, alloc, precharge_round_trip_gap(), now))
		if ac_w is not None:
			print('precharge: %.0f Wh into the battery this slot, %s (see precharge_divert)' % (divert,
				('ac capped to %d W' % ac_w) if ac_w else 'inverter off (ac 0)'))

	if not conf['disable_zeroinput_timer']:
		write_timer(mode, now, budget, ac_w)
		if not conf.get('discharge_timer_enabled', True):
			# the file is written either way — this only warns that zeroinput
			# itself is configured to ignore it, so the battery decisions above
			# have no real-world effect until 'discharge_timer' is turned back on
			# there. The wallbox above is switched regardless.
			# Always printed, not just under -v, so it reaches the cron log.
			print('dirt_shift: DISABLED timer: discharge_timer is disabled in zeroinput.conf — '
			      'timer.txt was written but zeroinput will not act on it')

	if verbose:
		print('dirt_shift %s done.' % VERSION, datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
		if html: print('\n</pre></body></html>')
	return 0


def write_timer(mode, now, budget=None, ac_w=None):
	"""Write timer.txt in the zeroinput format:
	  date time | discharge_W  ac_W  energy_Wh   (<=100 = percent, >100 = watt)
	Each line carries the real calendar date it was written for. pvpt (ac
	field 100, i.e. 100 %) is guaranteed EXCEPT for the one deliberate
	exception: the optional precharge path (precharge_enabled, see
	precharge_ac_watts) may pass ac_w, a watt cap above 100 or 0 (inverter
	off), to divert PV that would otherwise go to pvpt into the battery
	instead. Outside that path, ac_w is None and the field is 100. Battery
	discharge is steered by 'mode':
	  free  -> no discharge limit                            '100 <ac> -1'
	  limit -> rate cap plus energy budget (below)           '<rate> <ac> <budget>'
	  stop  -> no discharge, pvpt as the ac field allows     '000 <ac> 000'
	'limit' combines two caps that each close a gap the other leaves open:
	  - a discharge-RATE cap, limit_discharge_rate (Watt, dirt_shift.conf) —
	    a fixed, installation-specific ceiling on instantaneous power. Set it
	    very high to make this cap effectively unrestricted, leaving only
	    the energy budget below in effect.
	  - an ENERGY budget for the current slot only, 'budget' Wh, from the
	    plan (see slot_decision).
	  A rate cap alone would still let a load that is small but sustained
	  drain the battery over the slot; an energy budget alone would still let
	  a brief high-power spike through before it is exhausted. Together
	  neither gets through.
	A single slot's budget is enough: dirt_shift rewrites timer.txt every slot
	with a fresh budget, and zeroinput's energy counter resets whenever the
	timer file's last line changes (see discharge_times.update() in
	zeroinput.py) — which happens on every run while 'limit' is in effect,
	since the failsafe line 30 min out (below) moves forward with 'now' each
	time. The energy_Wh field is -1 (a sentinel discharge_times.update()
	treats as 'no energy cap at all') only in 'free' mode.
	dirt_shift is optional and must never block normal operation, so the plan is
	a short chain re-written every run:
	  - the current slot in the chosen mode and ac field;
	  - if the mode limits/stops discharge, OR the ac field is capped, an 'all
	    allowed' line (discharge and pvpt both unrestricted) 30 min later as
	    a failsafe — renewed every run while the script lives, self-lifting
	    after 30 min if it dies.
	Should dirt_shift stop running altogether, both lines eventually fall into
	the past; zeroinput's timer parser applies every already-past line in file
	order and only stops at the first future one, so once none is left in the
	future it simply keeps the values of the last line it saw — which is
	always the 'all allowed' failsafe line (or the single free-mode line) — so
	the file settles on the safe, unrestricted state on its own."""
	ac = 100 if ac_w is None else int(ac_w)
	rate   = round(conf['limit_discharge_rate'])
	FREE  = '100 100 -1'									# full discharge, full pvpt, no energy cap — the failsafe line, always fully unrestricted
	# single-space separation, no fixed-width fields: '%3d' pads with spaces
	# (e.g. ac 0 -> '  0'), and zeroinput's parser splits on single
	# whitespace, so padded fields produce empty tokens it rejects.
	payload = {'free': '100 %d -1' % ac,
	           'limit': '%d %d %d' % (rate, ac, max(0, int(budget or 0))),
	           'stop': '000 %d 000' % ac}[mode]

	lines = []
	t = now.replace(second=0, microsecond=0, minute=(now.minute // SLOT_MINUTES) * SLOT_MINUTES)
	lines.append((t, payload))
	if mode != 'free' or ac_w is not None:					# failsafe: lift any limit/stop/ac-cap after 30 min
		t2 = t + timedelta(minutes=30)
		lines.append((t2, FREE))

	if debug: print('timer file:', normpath(conf['timer.txt']))	# the path as resolved from zeroinput.conf, for checking where the lines go
	with open(conf['timer.txt'], 'w') as fo:
		fo.write('# %s  (dirt_shift)\n' % datetime.now().strftime('%Y-%m-%dT%H:%M:%S'))
		fo.write('# real calendar date per line, space or tab separated\n')
		fo.write('#                   battery discharge W if > 100, percentage if <= 100\n')
		fo.write('# date     time     |   ac inverter power W if > 100, percentage if <= 100\n')
		fo.write('# |        |        |   |   energy limit in Wh, -1 = unlimited\n')
		for lt, p in lines:
			line = '%s %02d:%02d:00 %s' % (lt.strftime('%Y-%m-%d'), lt.hour, lt.minute, p)
			fo.write(line + '\n')
			if verbose: print('timer:', line)


exit(main())
