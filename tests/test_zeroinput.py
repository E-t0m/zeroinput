#!/usr/bin/python3
# -*- coding: utf-8 -*-
# unit test for the pure helpers in zeroinput.py — close_values and check_saw.
#
# zeroinput.py cannot be imported: it reads zeroinput.conf at module level and
# exits when that file is missing, and it parses sys.argv. The three functions
# under test are pure, so their real source is lifted out of the file by name
# and executed in an isolated namespace. Nothing is reimplemented here, so the
# test fails if the shipped code changes behaviour.
import ast
import sys
from os.path import abspath, dirname, join

ROOT = dirname(dirname(abspath(__file__)))					# the modules live in the repository root
SRC  = open(join(ROOT, 'zeroinput.py')).read()
TREE = ast.parse(SRC)

WANTED = ('close_values', 'avg', 'check_saw')
ns = {'verbose': False}										# check_saw prints only when verbose
for node in TREE.body:
	if isinstance(node, ast.FunctionDef) and node.name in WANTED:
		exec(compile(ast.Module(body=[node], type_ignores=[]), 'zeroinput.py', 'exec'), ns)
missing = [n for n in WANTED if n not in ns]
if missing:
	print('FAIL  functions not found in zeroinput.py: %s' % ', '.join(missing))
	sys.exit(1)

close_values = ns['close_values']
check_saw    = ns['check_saw']

fails = []

def check(ok, what):
	print('%-4s %s' % ('ok' if ok else 'FAIL', what))
	if not ok: fails.append(what)


# ── close_values ──────────────────────────────────────────────────────────────
# equal values are close whatever their sign. Zero against zero is the case that
# used to lock the control loop: a fresh send history is all zeros, so the pair
# at position -3/-4 satisfied half of the saw-tooth condition on every cycle.
check(close_values(0, 0, 3) == 1,			'close_values: 0 against 0 is close')
check(close_values(-50, -50, 3) == 1,		'close_values: equal negative values are close')
check(close_values(63, 63, 3) == 1,			'close_values: equal positive values are close')

# negative values: the percentage bounds swap places, so they must be ordered
check(close_values(-50, -49, 3) == 1,		'close_values: -50 against -49 is close (2 %)')
check(close_values(-50, -30, 3) == 0,		'close_values: -50 against -30 is not close (40 %)')

# positive values keep the behaviour the saw detection was tuned on
check(close_values(100, 103, 3) == 1,		'close_values: 100 against 103 is close')
check(close_values(100, 200, 3) == 0,		'close_values: 100 against 200 is not close')
check(close_values(63, 0, 3) == 0,			'close_values: 63 against 0 is not close')

# the comparison is symmetric: whether two consecutive demands count as close
# must not depend on which of them is passed first
check(close_values(103, 100, 3) == close_values(100, 103, 3),	'close_values: symmetric at the 3 % bound')
check(close_values(-206, -200, 3) == close_values(-200, -206, 3),	'close_values: symmetric for negative values')
check(close_values(103, 100, 3) == 1,		'close_values: exactly 3 % apart is close')


# ── check_saw ─────────────────────────────────────────────────────────────────
# A fresh history with one steady new value is NOT an oscillation. This is the
# start-up case: the demand must pass through untouched, otherwise it is replaced
# by a quarter of itself, which lands below the smallest deliverable power, is
# zeroed, and the history falls back to all zeros — the loop never starts.
hist = [0, 0, 0, 63]
check(check_saw(63, hist, False) == 63,		'check_saw: fresh history, steady value passes through')
check(hist == [0, 0, 0, 63],				'check_saw: fresh history is left unchanged')

# a steady value is not an oscillation either
hist = [63, 63, 63, 63]
check(check_saw(63, hist, False) == 63,		'check_saw: steady history passes through')

# a real alternation is still caught and replaced by the average
hist = [0, 600, 0, 600]
check(check_saw(600, hist, False) == 300,	'check_saw: alternating history is averaged')
check(hist[-1] == 300,						'check_saw: alternating history is corrected in place')

# the block flag wins over everything (ramp mode)
hist = [0, 600, 0, 600]
check(check_saw(600, hist, True) == 600,	'check_saw: detection disabled leaves the demand alone')


print('\n%i failure(s)' % len(fails))
sys.exit(1 if fails else 0)
