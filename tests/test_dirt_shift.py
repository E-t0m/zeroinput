#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""Unit/scenario tests for dirt_shift's pure decision functions.

dirt_shift.py loads its config and touches volkszaehler.org and the grid sources at import time, so
this does NOT import it. It extracts the pure functions (the ones that take
their inputs as arguments and touch nothing external) from the source and runs
them against a stubbed conf, so regressions in the decision logic are caught
automatically.

Run:  python3 tests/test_dirt_shift.py      (exit 0 = all passed)
"""
import ast, sys
from datetime import datetime, timedelta
from os.path import abspath, dirname, join

SRC = join(dirname(dirname(abspath(__file__))), 'dirt_shift', 'dirt_shift.py')

# ── load the pure functions and module constants, without executing main/IO ──

def _load_pure(names, constants):
	src = open(SRC, encoding='utf-8').read()
	tree = ast.parse(src)
	ns = {'datetime': datetime, 'timedelta': timedelta}
	# constants: assignments at module level
	for node in tree.body:
		if isinstance(node, ast.Assign):
			for t in node.targets:
				if isinstance(t, ast.Name) and t.id in constants:
					ns[t.id] = eval(compile(ast.Expression(node.value), SRC, 'eval'), ns)
	# functions: by name
	wanted = {n: None for n in names}
	for node in tree.body:
		if isinstance(node, ast.FunctionDef) and node.name in wanted:
			wanted[node.name] = node
	for name, node in wanted.items():
		if node is None:
			raise SystemExit('FATAL: function %s not found in %s' % (name, SRC))
		exec(compile(ast.Module([node], []), SRC, 'exec'), ns)
	return ns


FUNCS = ['_dirt_rank_pct', 'slot_of_day', 'plan_discharge', 'slot_decision',
         'precharge_divert', 'precharge_round_trip_gap', 'precharge_ac_watts',
         'wallbox_hold_left', 'compose_grid_window', '_last_common_rest', '_last_common', '_migrate_grid_cache',
         '_prune_days', '_grid_cache_line', '_export_dirtiness', '_weather_days', '_day', '_precharge_threshold_line',
         'wallbox_should_be_on', 'wallbox_decide', 'wallbox_energy_ok',
         'wallbox_voltage_ok', '_wind_index', 'emergency_grid_data',
         '_empty_anchor', '_neg_content_diagnosis', '_ampel_days',
         '_valid_day', '_dirt_graph', '_wallbox_dirt_slots']
CONSTS = ['SLOT_MINUTES', 'SLOT_HOURS', 'SLOTS_PER_HOUR', 'SLOTS_PER_DAY',
          'WALLBOX_ENERGY_ON_FACTOR', 'WALLBOX_V_ON_PER_CELL',
          'WALLBOX_V_OFF_PER_CELL',
          'EMERGENCY_WIND_V_CUTIN', 'EMERGENCY_WIND_V_RATED',
          'EMERGENCY_LOAD_PROFILE', 'EMERGENCY_WIND_WEIGHT',
          'EMERGENCY_SOLAR_WEIGHT', 'EMPTY_MIN_DURATION_S',
          'IMPLAUSIBLE_V_PER_CELL', 'NEG_CONTENT_WARN_FRACTION', 'GRID_MIN_HOURS',
          'GRAPH_ROWS', 'GRAPH_STEP', 'GRAPH_LEVELS', 'GRAPH_REAL', 'GRAPH_SUBSTITUTE']

M = _load_pure(FUNCS, CONSTS)
CONF = {
	'wallbox_cleanest_pct': 30, 'wallbox_absolute_max': 50,
	'wallbox_typical_power': 2150, 'precharge_enabled': True,
	'battery_capacity_wh': 5000, 'round_trip_margin': 1.5,
	'PV_to_bat_efficiency': 95, 'bat_to_AC_efficiency': 95, 'cell_count': 16,
}
# inject conf + constants into every extracted function's globals
for _n in FUNCS:
	M[_n].__globals__['conf'] = CONF
	M[_n].__globals__['debug'] = False		# some functions read this module global
	M[_n].__globals__['verbose'] = False
	for _c in CONSTS:
		M[_n].__globals__[_c] = M[_c]




# ── tiny test harness ──────────────────────────────────────────────────────

_fails = []
def check(name, cond, detail=''):
	print('  %s %s%s' % ('PASS' if cond else 'FAIL', name, '' if cond else '  <-- ' + detail))
	if not cond: _fails.append(name)


# ── days measured in the field (dirt% from Energy-Charts, house load and PV
#    in Wh per hour, from volkszaehler.org), hours 0..23 ─────────────────────

# 24.11.2026, a clear November day: clean midday, dirty evening and morning
D24_DIRT = [68.3, 68.9, 70.0, 71.2, 73.0, 75.5, 78.6, 80.6, 76.5, 66.5, 58.1, 53.2,
            52.3, 56.7, 65.4, 75.5, 79.8, 77.6, 75.5, 73.3, 70.8, 68.5, 66.3, 63.0]
D24_LOAD = [1030, 1091, 1104, 1024, 1067, 1078, 1522, 2681, 1698, 1575, 2252, 2860,
            3398, 2470, 1844, 1186, 1039, 1096, 1240, 1036, 1063, 1124, 745, 976]
D24_PV   = [0] * 8 + [26, 144, 316, 535, 1320, 1656, 1614, 1127, 35] + [0] * 7

# 25.11.2026, a hazy day: the precharge charge flowed away at 14:00 (dirt 47.8)
# instead of reaching the dirtier hours 15-17
D25_DIRT = [63.4, 61.2, 59.1, 57.1, 56.0, 54.8, 55.9, 56.7, 52.5, 44.6, 38.5, 36.7,
            37.1, 42.1, 47.8, 54.6, 55.9, 53.1, 51.6, 49.9, 46.3, 44.2, 43.1, 40.1]
D25_LOAD = [824, 874, 902, 833, 830, 834, 1389, 1358, 1142, 1130, 1396, 1734,
            2174, 1557, 1463, 1262, 1189, 1278, 1251, 1270, 1112, 928, 629, 738]
D25_PV   = [0] * 8 + [89, 285, 472, 671, 801, 791, 946, 463, 31] + [0] * 7

# a summer day: small house load, big PV surplus, clean midday
SUM_DIRT = [40, 42, 44, 45, 46, 47, 45, 38, 25, 10, 0, -10, -15, -15, -12, -5, 5, 20, 35, 45, 50, 52, 48, 44]
SUM_LOAD = [300] * 24
SUM_PV   = [0] * 5 + [50, 300, 800, 1500, 2200, 2800, 3200, 3400, 3400, 3200, 2800, 2200, 1500, 800, 300, 50] + [0] * 3

ETA_IN, ETA_OUT = 0.95, 0.95


def window(h0, dirt_h, load_h, pv_h, stale_from=None):
	"""Rolling slot lists from hour h0, as main() builds them: per slot the
	dirt%, stale flag, demand, surplus and divertable PV (Wh)."""
	n = M['SLOTS_PER_HOUR']
	hours, dirt, stale, demand, surplus, div = [], [], [], [], [], []
	for i in range(24):
		h = (h0 + i) % 24
		for q in range(n):
			load, pv = load_h[h] / n, pv_h[h] / n
			hours.append(h)
			dirt.append(dirt_h[h])
			stale.append(stale_from is not None and i >= stale_from)
			demand.append(max(0.0, load - pv))
			surplus.append(max(0.0, pv - load))
			div.append(min(load, pv))
	return hours, dirt, stale, demand, surplus, div


def plan(h0, dirt_h, load_h, pv_h, content, capacity=10500, stale_from=None):
	hours, dirt, stale, demand, surplus, div = window(h0, dirt_h, load_h, pv_h, stale_from)
	alloc, soc, spare = M['plan_discharge'](dirt, stale, demand, surplus, content, capacity, ETA_IN, ETA_OUT)
	by_hour = {}
	for k, x in enumerate(alloc):
		if x > 0.5:
			by_hour[hours[k]] = by_hour.get(hours[k], 0.0) + x
	return dict(hours=hours, dirt=dirt, stale=stale, demand=demand, surplus=surplus, div=div,
	            alloc=alloc, soc=soc, spare=spare, by_hour=by_hour,
	            decision=M['slot_decision'](dirt, alloc, spare))


# ── tests ───────────────────────────────────────────────────────────────────

def test_slots():
	print('slot layout')
	check('96 slots a day at 15 min', M['SLOTS_PER_DAY'] == 96 and M['SLOTS_PER_HOUR'] == 4)
	sod = M['slot_of_day']
	check('00:00 is slot 0', sod(datetime(2026, 11, 28, 0, 0)) == 0)
	check('13:44 is slot 54', sod(datetime(2026, 11, 28, 13, 44)) == 54)
	check('23:59 is the last slot', sod(datetime(2026, 11, 28, 23, 59)) == 95)


def test_rank():
	print('dirt rank percentile')
	d = D24_DIRT
	check('cleanest hour rank 0', M['_dirt_rank_pct'](min(d), d) == 0.0)
	check('None dirt -> None', M['_dirt_rank_pct'](None, d) is None)
	shifted = [x + 100 for x in d]
	r1 = M['_dirt_rank_pct'](d[12], d)
	r2 = M['_dirt_rank_pct'](shifted[12], shifted)
	check('rank invariant under offset', r1 == r2, '%s vs %s' % (r1, r2))


def test_plan_clear_day():
	print('plan, clear November day (24.11.): the charge goes to the dirtiest evening hours')
	# 15:00, ~2.1 kWh in the battery, tomorrow not yet published (stale from 0:00)
	p = plan(15, D24_DIRT, D24_LOAD, D24_PV, 2100, stale_from=9)
	check('15:00 (75.5) gets nothing -> stop', p['decision'][0] == 'stop', str(p['decision']))
	check('hour 16 (79.8) fully served', abs(p['by_hour'].get(16, 0) - 1004) < 2, str(p['by_hour']))
	check('rest goes to hour 17 (77.6)', p['by_hour'].get(17, 0) > 500, str(p['by_hour']))
	check('nothing for 18 (75.5) and later', all(h in (16, 17) for h in p['by_hour']), str(p['by_hour']))
	check('stale night hours get nothing while real ones are unserved',
	      all(not p['stale'][k] for k, x in enumerate(p['alloc']) if x > 0.5))
	# 16:00, the dirtiest planned hour itself -> free
	p = plan(16, D24_DIRT, D24_LOAD, D24_PV, 2050, stale_from=8)
	check('16:00, dirtiest planned slot -> free', p['decision'][0] == 'free', str(p['decision']))


def test_plan_hazy_day():
	print('plan, hazy day (25.11.): no discharge in the in-between hour')
	p = plan(14, D25_DIRT, D25_LOAD, D25_PV, 450, stale_from=10)
	check('14:00 (47.8) -> stop', p['decision'][0] == 'stop', str(p['decision']))
	check('the charge goes to 16:00 (55.9)', set(p['by_hour']) == {16}, str(p['by_hour']))
	p = plan(16, D25_DIRT, D25_LOAD, D25_PV, 450, stale_from=8)
	check('16:00 -> free', p['decision'][0] == 'free', str(p['decision']))


def test_plan_winter_keeps_rest():
	print('plan, no refill in sight: only the dirtiest slots, the rest stays')
	dirt = [50] * 24; dirt[18] = 70; dirt[19] = 65
	p = plan(12, dirt, [1000] * 24, [0] * 24, 1000)
	check('only the two dirtiest hours planned', set(p['by_hour']) <= {18, 19}, str(p['by_hour']))
	check('hour 18 first and in full', abs(p['by_hour'].get(18, 0) - 950) < 1, str(p['by_hour']))
	check('nothing left over', p['spare'] < 1, '%.0f' % p['spare'])


def test_plan_summer_spends_all():
	print('plan, summer: a refill is coming, so the night is served in full')
	p = plan(20, SUM_DIRT, SUM_LOAD, SUM_PV, 4000, capacity=5000)
	night = [20, 21, 22, 23, 0, 1, 2, 3, 4, 5]
	need = {h: max(0, SUM_LOAD[h] - SUM_PV[h]) for h in night}
	check('every night hour served in full', all(abs(p['by_hour'].get(h, 0) - need[h]) < 1 for h in night), str(p['by_hour']))
	check('20:00: limit, budget far above the slot\'s own need (spare added)',
	      p['decision'][0] == 'limit' and p['decision'][1] > 4 * p['demand'][0], str(p['decision']))
	# a full battery at 5:00: the noon refill would clip whatever is kept, so
	# the morning slot is served and the rest counts as spare
	p = plan(5, SUM_DIRT, SUM_LOAD, SUM_PV, 5000, capacity=5000)
	check('morning deficit served from charge the noon would clip', p['by_hour'].get(5, 0) > 0, str(p['by_hour']))
	check('spare above zero when the refill clips anyway', p['spare'] > 100, '%.0f' % p['spare'])


def test_plan_feasibility():
	print('plan never empties the battery before a planned slot')
	p = plan(14, D24_DIRT, D24_LOAD, D24_PV, 1500, capacity=10500, stale_from=10)
	check('simulated content never below empty', min(p['soc']) >= -1e-6, '%.1f' % min(p['soc']))
	check('planned AC energy fits the content', sum(p['alloc']) <= 1500 * ETA_OUT + 1, '%.0f' % sum(p['alloc']))
	p = plan(14, D24_DIRT, D24_LOAD, D24_PV, 0, stale_from=10)
	check('empty battery -> nothing planned, stop', sum(p['alloc']) == 0 and p['decision'][0] == 'stop')
	p = plan(14, D24_DIRT, D24_LOAD, D24_PV, -800, stale_from=10)
	check('negative content counts as empty', sum(p['alloc']) == 0)


def test_slot_decision():
	print('slot decision: free / limit / stop')
	dec = M['slot_decision']
	check('nothing planned, nothing spare -> stop', dec([50, 60], [0.0, 100.0], 0.0) == ('stop', 0))
	check('planned, nothing dirtier planned later -> free', dec([60, 50], [100.0, 100.0], 0.0) == ('free', None))
	m, b = dec([50, 60, 40], [100.0, 100.0, 100.0], 0.0)
	check('planned, a dirtier slot planned later -> limit', m == 'limit')
	check('budget raised by the position between cleanest and dirtiest planned', b == 150, str(b))
	m, b = dec([40, 60, 50], [100.0, 100.0, 100.0], 0.0)
	check('cleanest planned slot gets its plan unraised', (m, b) == ('limit', 100), str((m, b)))
	m, b = dec([40, 60], [0.0, 100.0], 250.0)
	check('nothing planned but spare -> limit with the spare', (m, b) == ('limit', 250), str((m, b)))


def test_precharge():
	print('precharge: divert PV in the cleanest slots for unserved dirtier ones')
	gap = M['precharge_round_trip_gap']()
	check('round-trip gap = (1 - 0.95*0.95) * 100 * 1.5', abs(gap - 14.625) < 1e-6, '%.3f' % gap)
	# 25.11. at 12:00 with an empty battery, tomorrow known: the evening is
	# dirtier than now by more than the gap -> divert
	p = plan(12, D25_DIRT, D25_LOAD, D25_PV, 0)
	dv = M['precharge_divert'](p['dirt'], p['stale'], p['demand'], p['alloc'], p['soc'], p['div'], 0, 10500, ETA_IN, ETA_OUT, gap)
	check('12:00 (37.1) diverts for the dirty night', dv > 0, '%.0f' % dv)
	# the same day with tomorrow not yet published: the evening 15-17 is only
	# 17-19 points dirtier than noon -> still above 14.6
	p = plan(12, D25_DIRT, D25_LOAD, D25_PV, 0, stale_from=12)
	dv2 = M['precharge_divert'](p['dirt'], p['stale'], p['demand'], p['alloc'], p['soc'], p['div'], 0, 10500, ETA_IN, ETA_OUT, gap)
	check('stale slots are never diverted for', dv2 <= dv + 1e-6)
	# a gap above every difference -> nothing
	dv3 = M['precharge_divert'](p['dirt'], p['stale'], p['demand'], p['alloc'], p['soc'], p['div'], 0, 10500, ETA_IN, ETA_OUT, 40.0)
	check('gap larger than any difference -> nothing', dv3 == 0, '%.0f' % dv3)
	# 13:00 (42.1): the cleaner noon slot 12 is already past, the cleanest
	# remaining slots now are 13:xx themselves
	p = plan(14, D25_DIRT, D25_LOAD, D25_PV, 450, stale_from=10)
	dv4 = M['precharge_divert'](p['dirt'], p['stale'], p['demand'], p['alloc'], p['soc'], p['div'], 450, 10500, ETA_IN, ETA_OUT, gap)
	check('14:00 (47.8): evening only 8 points dirtier -> nothing', dv4 == 0, '%.0f' % dv4)
	# never while the slot itself is planned to discharge
	p = plan(16, D25_DIRT, D25_LOAD, D25_PV, 450, stale_from=8)
	dv5 = M['precharge_divert'](p['dirt'], p['stale'], p['demand'], p['alloc'], p['soc'], p['div'], 450, 10500, ETA_IN, ETA_OUT, gap)
	check('planned discharge slot -> no diversion', dv5 == 0)
	# a full battery takes nothing
	p = plan(12, D25_DIRT, D25_LOAD, D25_PV, 10500)
	dv6 = M['precharge_divert'](p['dirt'], p['stale'], p['demand'], p['alloc'], p['soc'], p['div'], 10500, 10500, ETA_IN, ETA_OUT, gap)
	check('full battery -> nothing', dv6 == 0)
	# a surplus that fills the battery between now and the dirty slots would
	# clip whatever is diverted now: nothing to gain
	pd = M['precharge_divert']
	dirt = [10.0, 10.0, 10.0, 10.0, 60.0, 60.0]
	stale = [False] * 6
	demand = [0.0, 0.0, 0.0, 0.0, 3000.0, 3000.0]
	div = [100.0, 0.0, 0.0, 0.0, 0.0, 0.0]
	for surplus, expect, label in (([0.0, 5000.0, 0.0, 0.0, 0.0, 0.0], False, 'battery fills before the dirty slots -> nothing'),
	                               ([0.0, 1000.0, 0.0, 0.0, 0.0, 0.0], True, 'room left all the way -> diverts')):
		alloc, soc, _sp = M['plan_discharge'](dirt, stale, demand, surplus, 0.0, 4000, ETA_IN, ETA_OUT)
		dv7 = pd(dirt, stale, demand, alloc, soc, div, 0.0, 4000, ETA_IN, ETA_OUT, gap)
		check(label, (dv7 > 0) == expect, '%.0f' % dv7)
	# room limits the amount: only what still fits up to the target
	alloc, soc, _sp = M['plan_discharge'](dirt, stale, demand, [0.0, 3900.0, 0.0, 0.0, 0.0, 0.0], 0.0, 4000, ETA_IN, ETA_OUT)
	dv8 = pd(dirt, stale, demand, alloc, soc, div, 0.0, 4000, ETA_IN, ETA_OUT, gap)
	check('only the room left before the target', 0 < dv8 * ETA_IN <= 4000 - 3900 * ETA_IN + 1e-6, '%.1f' % dv8)


def test_capacity_below_content():
	print('content above battery_capacity_wh is still planned')
	dirt = [50.0] * 4
	stale = [False] * 4
	demand = [1000.0] * 4
	alloc, soc, spare = M['plan_discharge'](dirt, stale, demand, [0.0] * 4, 8000.0, 5000, ETA_IN, ETA_OUT)
	check('8000 Wh content with capacity 5000: all 4000 Wh demand served', abs(sum(alloc) - 4000.0) < 1e-6, '%.0f' % sum(alloc))


def test_wallbox_hysteresis():
	print('wallbox energy/voltage hysteresis')
	m = CONF['wallbox_typical_power'] * M['SLOT_HOURS']
	on_needed = M['WALLBOX_ENERGY_ON_FACTOR'] * m
	check('energy OFF just below ON threshold', not M['wallbox_energy_ok'](on_needed - 1, m, engaged=False))
	check('energy ON just above ON threshold', M['wallbox_energy_ok'](on_needed + 1, m, engaged=False))
	check('energy holds on one margin when engaged', M['wallbox_energy_ok'](m + 1, m, engaged=True))
	check('same spare would NOT switch on cold', not M['wallbox_energy_ok'](m + 1, m, engaged=False))
	cells = CONF['cell_count']
	von = M['WALLBOX_V_ON_PER_CELL'] * cells
	voff = M['WALLBOX_V_OFF_PER_CELL'] * cells
	check('voltage ON at threshold', M['wallbox_voltage_ok'](von, engaged=False, pv_surplus=True))
	check('voltage OFF below ON when idle', not M['wallbox_voltage_ok'](von - 0.1, engaged=False, pv_surplus=True))
	check('voltage holds down to OFF when engaged', M['wallbox_voltage_ok'](voff, engaged=True, pv_surplus=True))
	check('voltage None -> False', not M['wallbox_voltage_ok'](None, engaged=False, pv_surplus=True))
	check('hold band stays above the plateau (52.2 V sag releases)',
	      not M['wallbox_voltage_ok'](52.2, engaged=True, pv_surplus=True))
	check('no PV surplus -> off even at full voltage',
	      not M['wallbox_voltage_ok'](von + 1.0, engaged=True, pv_surplus=False))
	check('hysteresis band is narrow: OFF within 0.05 V/cell of ON',
	      M['WALLBOX_V_ON_PER_CELL'] - M['WALLBOX_V_OFF_PER_CELL'] <= 0.05 + 1e-9)


def test_wallbox_spare_without_pv():
	print('wallbox energy path ignores the expected PV surplus')
	# summer evening: with the coming surplus counted there is spare, without
	# it the night needs everything -> the car must not take it
	# 23:00 with 4 kWh: the night is covered, and with the noon refill counted
	# the next evening (20-22, the dirtiest hours) would be covered too
	hours, dirt, stale, demand, surplus, div = window(23, SUM_DIRT, SUM_LOAD, SUM_PV)
	_a, _s, spare = M['plan_discharge'](dirt, stale, demand, surplus, 4000, 5000, ETA_IN, ETA_OUT)
	_a, _s, spare_wb = M['plan_discharge'](dirt, stale, demand, [0.0] * len(demand), 4000, 5000, ETA_IN, ETA_OUT)
	check('without PV the spare is smaller', spare_wb < spare, '%.0f vs %.0f' % (spare_wb, spare))


def test_wallbox_dirt_path():
	print('wallbox dirt path (rank + absolute, no mode coupling)')
	d = [float(x) for x in range(0, 48, 2)]
	check('cleanest slot qualifies', M['wallbox_should_be_on'](0, d))
	check('high-rank slot refused even if under abs-max', not M['wallbox_should_be_on'](40, d))
	check('decide True if any path true', M['wallbox_decide'](0, d, energy_ok=False, voltage_ok=False))
	check('decide True on energy alone', M['wallbox_decide'](40, d, energy_ok=True, voltage_ok=False))
	check('decide False if none', not M['wallbox_decide'](40, d, energy_ok=False, voltage_ok=False))
	check('voltage alone carries', M['wallbox_decide'](40, d, energy_ok=False, voltage_ok=True))


def test_wallbox_downgrade():
	print('wallbox free->limit downgrade')
	# mirrors main(): a running wallbox without spare of its own must not
	# be what spends the plan in a 'free' slot
	def downgraded(mode, wallbox_on, energy_ok, voltage_ok):
		return 'limit' if (wallbox_on and mode == 'free' and not (energy_ok or voltage_ok)) else mode
	check('free + wallbox on grid terms -> limit', downgraded('free', True, False, False) == 'limit')
	check('energy_ok -> stays free', downgraded('free', True, True, False) == 'free')
	check('no wallbox -> stays free', downgraded('free', False, False, False) == 'free')
	check('stop stays stop', downgraded('stop', True, False, False) == 'stop')


def test_emergency():
	print('emergency data (wind makes a windy night cleaner than a dull noon)')
	wi = M['_wind_index']
	check('wind below cut-in -> 0', wi(2.0) == 0.0)
	check('wind at rated -> 1', wi(M['EMERGENCY_WIND_V_RATED']) == 1.0)
	check('wind above rated saturates', wi(20.0) == 1.0)
	check('wind ramp monotonic', wi(6) < wi(8) < wi(10))
	check('load profile has 24 hours', len(M['EMERGENCY_LOAD_PROFILE']) == 24)
	M['emergency_grid_data'].__globals__['read_wind_forecast'] = lambda: [
		13.0 if (h < 7 or h >= 20) else 4.0 for h in range(24)]
	exp = [0.0] * 24
	for h in range(8, 18):
		exp[h] = 200.0 * (1 - abs(h - 13) / 6.0)
	g = M['emergency_grid_data'](exp, [0.0] * 24)
	n = M['SLOTS_PER_HOUR']
	check('returns a dict with one value per slot', g is not None and len(g['ratio']) == M['SLOTS_PER_DAY'])
	check('flagged as emergency', g.get('emergency') is True)
	check('an hour fills its quarter hours alike', len(set(g['ratio'][12 * n:13 * n])) == 1)
	check('windy night (3:00) cleaner than dull midday (12:00)', g['ratio'][3 * n] > g['ratio'][12 * n])
	M['emergency_grid_data'].__globals__['read_wind_forecast'] = lambda: None
	check('no wind data -> None', M['emergency_grid_data'](exp, [0.0] * 24) is None)


def test_empty_anchor():
	print('empty anchor rejects brief dips, keeps sustained valleys')
	t0 = 1789000000000
	# a 2-second dip under the threshold while the battery sits at 52 V
	dip = [(t0 + i * 1000, 52.0, 1) for i in range(100)] \
	    + [(t0 + 100000, 47.0, 1), (t0 + 101000, 46.5, 1)] \
	    + [(t0 + (102 + i) * 1000, 52.0, 1) for i in range(100)]
	check('brief dip is not an anchor', M['_empty_anchor'](dip, 49.0) is None)
	# a sustained valley (well over EMPTY_MIN_DURATION_S) is anchored at its deepest point
	valley = [(t0 + i * 1000, 52.0, 1) for i in range(50)] \
	       + [(t0 + (50 + i) * 1000, 47.5 - (i == 75) * 0.5, 1) for i in range(200)] \
	       + [(t0 + (250 + i) * 1000, 52.0, 1) for i in range(50)]
	a = M['_empty_anchor'](valley, 49.0)
	check('sustained valley is anchored', a is not None)
	check('anchor is the deepest sample of the valley', a == t0 + (50 + 75) * 1000, 'a=%s' % a)
	# threshold never crossed -> no anchor
	check('never-empty series has no anchor',
	      M['_empty_anchor']([(t0 + i * 1000, 52.0, 1) for i in range(100)], 49.0) is None)
	# implausible-voltage filter: below 2.5 V/cell must not survive to anchor.
	# _empty_anchor itself does not filter (that happens on read), but a
	# sustained 0 V outage must be filtered out upstream — mirror that here.
	impl = M['IMPLAUSIBLE_V_PER_CELL'] * 16
	outage = [(t0 + i * 1000, 0.0, 1) for i in range(150)]
	kept = [(ts, v, s) for ts, v, s in outage if v >= impl]
	check('sustained 0 V outage is fully filtered', kept == [])
	check('implausible threshold is 40 V at 16S', impl == 40.0)


def test_neg_content_warn():
	print('negative-content warning threshold + hardware/efficiency diagnosis')
	frac = M['NEG_CONTENT_WARN_FRACTION']
	cap = 10500
	def warns(content):
		return cap > 0 and content < -frac * cap
	check('clear breach warns (RCD case)', warns(-1307))
	check('small noise does not warn', not warns(-100))
	check('positive content does not warn', not warns(53))
	check('exactly at threshold does not warn', not warns(int(-frac * cap)))
	check('no capacity -> no warning', not (0 > 0 and -1307 < -frac * 0))

	diag = M['_neg_content_diagnosis']
	# raw (loss-free) balance also breaches -> channel data itself is wrong
	check('raw also negative -> hardware', diag(-8000, -8000, cap) == 'hardware')
	# raw balance is plausible, only the efficiency-adjusted one breaches ->
	# efficiencies may be set too low (the RCD field case: raw=+1665, vz=-1339)
	check('raw plausible, adjusted negative -> efficiency', diag(-1339, 1665, cap) == 'efficiency')
	# content not actually breaching -> no diagnosis needed
	check('content within bounds -> None', diag(-100, -50, cap) is None)
	check('no capacity configured -> None', diag(-8000, -8000, 0) is None)
	# raw exactly at the limit counts as breaching too (< limit is breach, not <=)
	check('raw exactly at limit -> efficiency (not hardware)',
	      diag(-8000, -frac * cap, cap) == 'efficiency')


def test_ampel_parse():
	print('Energy-Charts signal -> ratio per quarter hour and date')
	days = M['_ampel_days']
	d0 = datetime(2026, 11, 18)
	t0 = int(d0.timestamp())
	# today fully covered (96 quarter hours), tomorrow only 10 hours
	ts = [t0 + 900 * i for i in range(96 + 40)]
	share = [40.0 + (i % 4) * 2 for i in range(96)] + [90.0] * 40
	r = days(ts, share)
	today, tomorrow = r.get('2026-11-18'), r.get('2026-11-19')
	check('one value per slot, ratio = share/100',
	      today is not None and len(today['ratio']) == 96 and abs(today['ratio'][21] - 0.42) < 1e-9,
	      today and str(today['ratio'][21]))
	check('partial tomorrow kept as far as it goes',
	      tomorrow is not None and tomorrow['ratio'][39] == 0.9 and tomorrow['ratio'][40] is None)
	share2 = list(share); share2[4] = None
	t2 = days(ts, share2)['2026-11-18']
	check('a missing quarter stays None', t2['ratio'][4] is None and t2['ratio'][5] is not None)


def test_precharge_ac_watts():
	print('precharge inverter cap in watts, 0 at 100 W or less')
	aw = M['precharge_ac_watts']
	check('PV 1000 W, 500 W diverted -> cap 500 W', aw(250.0, 125.0) == 500, str(aw(250.0, 125.0)))
	check('independent of max_input_power: a small PV gets a small cap', aw(50.0, 10.0) == 160, str(aw(50.0, 10.0)))
	check('cap of 100 W or less -> 0, inverter off', aw(250.0, 230.0) == 0, str(aw(250.0, 230.0)))
	check('exactly 100 W -> 0, not read as 100 %', aw(250.0, 225.0) == 0, str(aw(250.0, 225.0)))
	check('everything diverted -> 0', aw(250.0, 250.0) == 0)
	check('nothing to divert -> no cap', aw(250.0, 0.0) is None)
	check('no PV -> no cap', aw(0.0, 50.0) is None)


def test_compose_window():
	print('two curves: Energy-Charts first, SMARD converted, substitute last')
	cw, lr = M['compose_grid_window'], M['_last_common_rest']
	now = datetime(2026, 11, 29, 20, 0)					# slot 80
	d0, d1 = '2026-11-29', '2026-11-30'
	a0 = {'ratio': [0.40] * 96}
	s0 = {'ratio': [0.30] * 96, 'load': [50000.0] * 96}
	s1 = {'ratio': [0.20] * 96, 'load': [40000.0] * 96}
	check('rest from the last common slot', abs(lr({d0: a0}, {d0: s0, d1: s1}) - 5000.0) < 1e-6, str(lr({d0: a0}, {d0: s0, d1: s1})))
	g = cw({d0: a0}, {d0: s0, d1: s1}, now)
	check('today from Energy-Charts', g['ratio'][80] == 0.40 and g['src'][80] == 'E')
	check('tomorrow from SMARD, converted: 0.20 + 5000/40000', abs(g['ratio'][0] - 0.325) < 1e-9 and g['src'][0] == 'S', str(g['ratio'][0]))
	check('converted slots marked', 0 in g['converted'] and 80 not in g['converted'])
	check('label for a mixed window', g['source'] == 'Energy-Charts + SMARD', g['source'])
	check('no substitutes when SMARD covers tomorrow', not g['stale'])
	# no jump at the junction: Energy-Charts tomorrow until 14:00, SMARD after
	a1 = {'ratio': [0.55] * 56 + [None] * 40}
	s1b = {'ratio': [0.45] * 96, 'load': [50000.0] * 96}; s1b['load'][60] = 60000.0
	g2 = cw({d0: a0, d1: a1}, {d0: s0, d1: s1b}, datetime(2026, 11, 29, 20, 0))
	check('junction exact: first SMARD slot equals last Energy-Charts slot', abs(g2['ratio'][56] - g2['ratio'][55]) < 1e-9,
	      '%s %s' % (g2['ratio'][55], g2['ratio'][56]))
	check('converted with power, not points: other load, other offset', abs(g2['ratio'][60] - (0.45 + 5000.0 / 60000.0)) < 1e-9)
	# Energy-Charts outage, only yesterday's cache: SMARD carries today, joined to yesterday's last values
	dy = '2026-11-28'
	g3 = cw({dy: a0}, {dy: s0, d0: s1}, datetime(2026, 11, 29, 8, 0))
	check('outage: SMARD converted with the last overlap of yesterday', abs(g3['ratio'][32] - (0.20 + 5000.0 / 40000.0)) < 1e-9 and g3['source'] == 'SMARD')
	check('tomorrow missing in both -> substitutes from today', g3['stale'] == set(range(32)))
	g4 = cw({}, {d0: s0}, now)
	check('SMARD alone without any overlap -> unconverted', g4['ratio'][80] == 0.30 and not g4['converted'])
	check('nothing at all -> None', cw({}, {}, now) is None)
	check('stale days of other dates ignored', cw({'2026-11-20': a0}, {}, now) is None)


def test_grid_cache_layout():
	print('grid cache: migration of the one-source layout, pruning')
	mg, pr = M['_migrate_grid_cache'], M['_prune_days']
	day = {'ratio': [0.5] * 96}
	old = {'today': day, 'tomorrow': None, 'source': 'Energy-Charts', 'fetch_date': '2026-11-29', 'timestamp': 1.0, 'attempt': 2.0}
	m = mg(old)
	check('Energy-Charts cache -> ampel days by date', m['ampel']['days'] == {'2026-11-29': day} and m['attempt'] == 2.0)
	m2 = mg(dict(old, source='SMARD', tomorrow=day))
	check('SMARD cache -> smard days, tomorrow dated +1', set(m2['smard']['days']) == {'2026-11-29', '2026-11-30'})
	check('new layout left alone', mg({'ampel': {'days': {}}}) == {'ampel': {'days': {}}})
	p = pr({'2026-11-27': day, '2026-11-28': day, '2026-11-30': day, '2026-11-29': {'ratio': [0.5] * 24}}, datetime(2026, 11, 29, 10))
	check('keeps yesterday onwards, drops older and other layouts', set(p) == {'2026-11-28', '2026-11-30'}, str(sorted(p)))

def test_wallbox_hold():
	print('wallbox minimum on-duration')
	hl = M['wallbox_hold_left']
	t0 = datetime(2026, 11, 29, 12, 0).timestamp()
	q = 15 * 60
	check('2 slots: next slot still held, its last', hl(t0, t0 + q, 2) == 1)
	check('2 slots: slot after that -> free', hl(t0, t0 + 2 * q, 2) == 0)
	check('4 slots: fourth slot still held', hl(t0, t0 + 3 * q, 4) == 1)
	check('4 slots: fifth slot -> free', hl(t0, t0 + 4 * q, 4) == 0)
	check('1 slot: next slot -> free', hl(t0, t0 + q, 1) == 0)
	check('1 slot = no minimum', hl(t0, t0, 1) == 0)
	check('no switch-on time stored -> no hold', hl(None, t0, 4) == 0)

def test_export_once():
	print('dirtiness export: once per slot, closing point with the first value')
	import tempfile, json
	from os.path import join as pjoin, dirname as pdirname
	tmp = tempfile.mkdtemp()
	calls, answer = [], {'ok': True}
	def fake_write(value, ts_ms=None):
		calls.append((round(value, 1), ts_ms))
		return answer['ok']
	M.update({'conf': {'vz_dirtiness_uuid': 'u'}, 'debug': False, 'verbose': False, 'json_load': json.load,
	          'json_dump': json.dump, 'join': pjoin, 'dirname': pdirname, '__file__': pjoin(tmp, 'dirt_shift.py'),
	          'write_dirtiness_to_vz': fake_write})
	ex = M['_export_dirtiness']
	t0 = datetime(2026, 11, 29, 17, 30, 5)
	ms = int(t0.replace(second=0).timestamp() * 1000)
	check('first run writes the slot', ex(t0, 0.46, ms) is True and calls == [(54.0, ms)], str(calls))
	calls.clear()
	check('second run in the same slot writes nothing', ex(t0 + timedelta(minutes=9), 0.40, ms) is True and calls == [], str(calls))
	t1 = t0 + timedelta(minutes=15)
	ms1 = ms + 900000
	ex(t1, 0.50, ms1)
	check('next slot: closing point with the FIRST value, then its own', calls == [(54.0, ms1 - 1000), (50.0, ms1)], str(calls))
	calls.clear(); answer['ok'] = False
	t2 = t1 + timedelta(minutes=15); ms2 = ms1 + 900000
	check('failed write reported', ex(t2, 0.52, ms2) is False)
	calls.clear(); answer['ok'] = True
	ex(t2 + timedelta(minutes=5), 0.53, ms2)
	check('retried by the next run in the slot, both points', calls == [(50.0, ms2 - 1000), (47.0, ms2)], str(calls))
	calls.clear()
	ex(t2 + timedelta(minutes=60), 0.55, ms2 + 3600000)
	check('gap: no closing point for a slot not just ended', calls == [(45.0, ms2 + 3600000)], str(calls))
	M['conf'] = CONF

def test_weather_days():
	print('weather cache matched to the calendar day')
	wd = M['_weather_days']
	today, tomorrow = [1] * 24, [2] * 24
	c = {'fetch_date': '2026-11-30', 'today': today, 'tomorrow': tomorrow, 'wind_today': [3] * 24, 'wind_tomorrow': [4] * 24}
	now = datetime(2026, 11, 30, 9, 0)
	check('fetched today -> as stored', wd(c, now) == (today, tomorrow, [3] * 24, [4] * 24))
	r = wd(c, datetime(2026, 12, 1, 0, 30))
	check('fetched yesterday -> its tomorrow is today, tomorrow unknown', r == (tomorrow, None, [4] * 24, None))
	check('older -> nothing for today', wd(c, datetime(2026, 12, 2, 9)) == (None, None, None, None))
	c2 = {'timestamp': datetime(2026, 11, 30, 23, 10).timestamp(), 'today': today, 'tomorrow': tomorrow}
	check('no fetch_date -> date of the timestamp', wd(c2, datetime(2026, 12, 1, 0, 5))[0] == tomorrow)

def test_day_names():
	print('dates in the output: today, tomorrow, yesterday, else numeric')
	dn = M['_day']
	n = datetime.now().replace(second=0, microsecond=0)
	check('today with time', dn(n.replace(hour=17, minute=7)) == 'today 17:07')
	check('tomorrow from a date string', dn((n + timedelta(days=1)).strftime('%Y-%m-%d')) == 'tomorrow')
	check('yesterday from a date', dn((n - timedelta(days=1)).date()) == 'yesterday')
	d3 = n - timedelta(days=3)
	check('older: numeric', dn(d3) == d3.strftime('%Y-%m-%d %H:%M'))

def test_precharge_threshold_line():
	print('precharge threshold line')
	pl = M['_precharge_threshold_line']
	now = datetime.now().replace(hour=11, minute=5, second=0, microsecond=0)
	dirt = [40.0, 50.0, 71.0, 71.0, 60.0]
	stale = [False, False, False, False, True]
	demand = [100.0, 100.0, 300.0, 300.0, 900.0]
	alloc = [0.0, 0.0, 300.0, 0.0, 0.0]
	line = pl(dirt, stale, demand, alloc, 14.6, now)
	check('bound from the dirtiest unserved real slot', line == 'precharge: gap 14.6 points, pvpt at dirt% <= 56 (dirtiest unserved: 71 today 11:45)', line)
	alloc = [0.0, 100.0, 300.0, 300.0, 0.0]
	check('nothing unserved (substitutes do not count)', pl(dirt, stale, demand, alloc, 14.6, now).endswith('nothing unserved — pvpt untouched'))

def test_dirt_graph():
	print('-g graph: fixed 20 rows, four heights per row for real data, empty square per row for substitutes')
	import io, contextlib
	now = datetime.now().replace(hour=22, minute=50, second=0, microsecond=0)	# slot 91 (22:45)
	ratio = [None] * 96
	ratio[91] = 1 - 0.4625			# 46.25 -> 45 row, 1/4, first column
	ratio[95] = 1 - 0.475			# 47.5 -> 45 row, 1/2
	ratio[89] = 1 - 0.4875			# 48.75 -> 45 row, 3/4, column 94
	ratio[92] = 1 - 0.95			# 95 -> boundary pair between the 90 and the 95 row
	ratio[93] = 1 - 1.20			# above the scale -> upper edge of the top row only
	ratio[94] = 1 + 0.10			# negative dirt% -> lower edge of the bottom row only
	ratio[0] = 1 - 0.30				# 00:00, substitute 30 -> 30 row only
	ratio[1] = 1 - 0.349			# 00:15, substitute 34.9 -> still the 30 row
	ratio[90] = 1 - 0.04			# 22:30, last column, 3/4 of the 0 row
	ratio[2] = 1 - 0.806			# 80.6 -> still the 75/80 boundary
	ratio[3] = 1 - 0.807			# 80.7 -> already 1/4 of the 80 row
	out = io.StringIO()
	with contextlib.redirect_stdout(out):
		M['_dirt_graph'](now, {'ratio': ratio, 'stale': {0, 1}})
	lines = out.getvalue().split('\n')
	check('header from the slot start', lines[0].startswith('dirt% graph from today 22:45'), lines[0])
	rows = lines[1:21]
	check('always 20 rows, 95 down to 0', [int(l[:3]) for l in rows] == list(range(95, -1, -5)))
	col = lambda row, k: (rows[19 - row // 5] + ' ' * 100)[4 + k]
	check('46.25 at 1/4, 47.5 at 1/2, 48.75 at 3/4 of the 45 row', (col(45, 0), col(45, 4), col(45, 94)) == ('▄', '■', '▀'))
	check('95 as the pair on the 90/95 boundary', col(95, 1) == '▁' and col(90, 1) == '▔')
	check('above the scale: upper edge of the top row only', col(95, 2) == '▔' and all(col(r, 2) == ' ' for r in range(0, 95, 5)))
	check('negative: lower edge of the bottom row only', col(0, 3) == '▁' and all(col(r, 3) == ' ' for r in range(5, 100, 5)))
	check('substitutes: empty square in the row of their band, no pair', col(30, 5) == '□' and col(25, 5) == ' ' and col(30, 6) == '□')
	check('nearest height: 80.6 on the edge, 80.7 at 1/4', col(80, 7) == '▁' and col(75, 7) == '▔' and col(80, 8) == '▄')
	check('last column is the slot before now', col(0, 95) == '▀')
	check('empty slot leaves the column empty', all(col(r, 10) == ' ' for r in range(0, 100, 5)))
	check('axis: + at full hours', lines[21][4:10] == '-+---+', lines[21])
	check('hour labels under the +', lines[22][5:7] == '23' and lines[22][9] == '0', lines[22])
	check('no blank line before the graph, no wallbox legend without wallbox', lines[0].endswith('substitute'), lines[0])
	# wallbox marks: the dirt path (rank <= 30 %, dirt% <= 50 in CONF) on the axis
	ratio = [1 - d / 100.0 for d in [60] * 48 + [20] * 8 + [70] * 40]	# 8 clean slots 12:00..13:45
	stale = set(range(52, 56))											# the last four of them substitutes
	wb = M['_wallbox_dirt_slots']({'ratio': ratio, 'stale': stale})
	check('wallbox slots: clean real data only', wb == {48, 49, 50, 51}, sorted(wb))
	out = io.StringIO()
	now = now.replace(hour=11, minute=0)							# slot 44, columns 4..7 = slots 48..51
	with contextlib.redirect_stdout(out):
		M['_dirt_graph'](now, {'ratio': ratio, 'stale': stale}, wb)
	lines = out.getvalue().split('\n')
	check('legend names the wallbox mark', lines[0].endswith('= wallbox (dirt path)'), lines[0])
	check('= on the axis in the wallbox slots', lines[21][4:14] == '+---====+-', lines[21])


for t in (test_slots, test_rank, test_plan_clear_day, test_plan_hazy_day, test_plan_winter_keeps_rest,
          test_plan_summer_spends_all, test_plan_feasibility, test_slot_decision, test_precharge,
          test_wallbox_hysteresis, test_wallbox_spare_without_pv, test_wallbox_dirt_path,
          test_wallbox_downgrade, test_emergency, test_ampel_parse,
          test_empty_anchor, test_neg_content_warn, test_precharge_ac_watts, test_wallbox_hold, test_export_once, test_capacity_below_content, test_weather_days, test_day_names, test_precharge_threshold_line,
          test_compose_window, test_grid_cache_layout, test_dirt_graph):
	t()

print()
if _fails:
	print('FAILED: %d' % len(_fails), ', '.join(_fails))
	sys.exit(1)
print('all tests passed')
