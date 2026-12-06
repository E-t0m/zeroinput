# verbose, wallbox and graph console output or logfile
( -v -w -g )

A winter evening with complete grid data: Energy-Charts reaches until tomorrow 18:45 and SMARD has published tomorrow too, so there are no substitute values. The battery is nearly empty: what it holds goes into the current quarter hour (dirt% 86, 233 Wh), the dirtiest of the window. Tomorrow's PV brings a small positive balance in the early afternoon; that energy can only be used after it is charged, so it is planned for 16:00 (dirt% 83, 120 Wh), the first of the dirtiest quarter hours after that (column `plan`). The current quarter hour is planned and nothing dirtier lies ahead, so the mode is FREE.

The graph below the table shows the same window: high in the evening, falling slowly through the night, a clear dip around noon, then rising steeply. Each row holds four heights 1.25 points apart (`▁▄■▀▔`). Two marks of the legend do not appear here: `□` for substitute values, because all data is real, and `=` on the axis for the wallbox, because no quarter hour meets its limits (`dirt% 86 > 45`).

```
=== 2026-12-05 19:00:02 ===
query volkszaehler.org: 7 days consumption 2026-11-28 18:00 .. today 18:00, 7 complete
using cached PV curve from today 04:00
radiation forecast refreshed
Energy-Charts data refreshed
SMARD data refreshed (tomorrow)
grid data: Energy-Charts (fetched today 19:00) until tomorrow 18:45
battery content 253 Wh (volkszaehler.org, min voltage 47.5 V, latest 48.7 V)

dirt% source: Energy-Charts
hr  PV_curve  rad_Wm2  clr%   exp_PV basic_ld  balance  dirt% by quarter       plan
19         0        0     -        0     1784    -1784    *86   86   86   86    233
20         0        0     -        0     1762    -1762     85   85   85   85      -
21         0        0     -        0     1327    -1327     84   84   84   84      -
22         0        0     -        0      854     -854     84   84   83   83      -
23         0        0     -        0      904     -904     83   83   82   82      -
 0         0        0     -        0      960     -960     81   81   80   80      -
 1         0        0     -        0     1056    -1056     80   80   80   80      -
 2         0        0     -        0     1044    -1044     79   79   79   79      -
 3         0        0     -        0     1141    -1141     79   78   78   78      -
 4         0        0     -        0     1094    -1094     78   78   78   78      -
 5         0        0     -        0     1102    -1102     78   77   78   78      -
 6         0        0     -        0     1481    -1481     78   78   78   78      -
 7         1        0     -        1     1237    -1236     78   78   78   78      -
 8       118        0     -      118     1219    -1101     78   77   76   75      -
 9       383       11    14       53     1244    -1191     73   72   70   68      -
10       552       67    38      209     1158     -949     66   65   63   62      -
11       720      137    57      413     1796    -1383     61   60   60   59      -
12      1310      178    69      900     1802     -902     59   59   60   60      -
13      1651      215    91     1506     1385     +121     61   62   63   65      -
14      1210      199   100     1210     1362     -152     67   69   71   74      -
15      1143      128   100     1143     1129      +14     76   78   80   81      -
16        42       48     -       42     1338    -1296     83   83   83   83    120
17         0        2     -        0     1230    -1230     83   83   83   83      -
18         0        0     -        0     1427    -1427     83   83   83   83      -
                            -------- -------- --------                       ------
                                5595    30836   -25241  Ø 77                    353

dirt% graph from today 19:00   ▁▄■▀▔ real data   □ substitute   = wallbox (dirt path)
 95
 90
 85 ▄▄▄▁▁▁▁▁▁▁
 80    ▔▔▔▔▔▔▔▀▀▀▀▀■■■■■▄▁▁▁▁▁▁▁▁                                                     ▁▄■■▀▀▀▀▀▀▀▀▀▀
 75                      ▔▔▔▔▔▔▔▔▀▀▀▀▀▀■■■■■■■■■■■■■■■▀▀■■▄▁                        ▄■▔
 70                                                        ▔▀▄▁                   ▄▀
 65                                                           ▔■▄▁             ▁▄▀
 60                                                              ▔▀■▄▁▁▁  ▁▁▁▄■▔
 55                                                                  ▔▔▔▀▀▔▔▔
 50
 45
 40
 35
 30
 25
 20
 15
 10
  5
  0
    +---+---+---+---+---+---+---+---+---+---+---+---+---+---+---+---+---+---+---+---+---+---+---+---
    19  20  21  22  23  0   1   2   3   4   5   6   7   8   9   10  11  12  13  14  15  16  17  18
wallbox: dirt_ok    False   dirt% 86 > 45   rank 99% > cleanest 25%
wallbox: energy_ok  False   spare without PV 0 - headroom 1075 = -1075 Wh (idle)
wallbox: voltage_ok False   min 48.7 V over 15 min (>=54.0 V, idle), PV 0 W vs load 1784 W
wallbox: should_on  False   marker(before) False   action: none
content 253 Wh (2%)   plan 353 Wh in 2 slots down to dirt% 83, unserved 25023 Wh, spare 0 Wh
now: dirt% 86   demand 446 Wh   planned 233 Wh   =>  mode: FREE
precharge: gap 10.8 points, pvpt at dirt% <= 75 (dirtiest unserved: 86 today 19:15)
timer: 2026-12-05 19:00:00 100 100 -1
dirt_shift 2.2 done. 2026-12-05 19:00:24
```

The lines are explained in the [specification](dirt_shift_spec.md), section "Output: -v, -w, -g and -debug".
