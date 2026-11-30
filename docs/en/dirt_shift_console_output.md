# verbose and wallbox console output or logfile
( -v -w )

A winter day: the battery is nearly empty, so its energy goes only into the two dirtiest quarter hours of the window (16:00 and 16:15, column `plan`); every other quarter hour is STOP. Tomorrow is not published yet, so its rows carry substitute values (`.`). The last row is the part of the current hour that belongs to tomorrow.

```
=== 2026-11-30 11:32:09 ===
dirt_shift 2.2
using cached averages from today 11:00
using cached PV curve from today 04:00
using cached radiation forecast from today 11:00, data until tomorrow 23:00
grid data: Energy-Charts (fetched today 11:00) until today 23:45, substitute values for the rest
battery content 534 Wh (volkszaehler.org, min voltage 47.4 V, latest 50.2 V)

dirt% source: Energy-Charts
hr  PV_curve  rad_Wm2  clr%   exp_PV basic_ld  balance  dirt% by quarter       plan
11       917      106    42      388     1873    -1485              *65   65      -
12      1320      132    49      642     1846    -1204     65   65   65   65      -
13      1653      150    60      996     1716     -720     65   65   65   65      -
14      1210      131    71      862     1596     -734     66   66   67   67      -
15      1127       84    99     1116     1299     -183     69   70   70   70      -
16        42       33   100       42     1277    -1235     71   70   70   70    491
17         0        2     -        0     1516    -1516     69   69   68   68      -
18         0        0     -        0     1348    -1348     68   67   66   66      -
19         0        0     -        0     1493    -1493     66   65   64   64      -
20         0        0     -        0     1596    -1596     62   62   61   60      -
21         0        0     -        0     1406    -1406     59   58   57   57      -
22         0        0     -        0      970     -970     56   56   55   54      -
23         0        0     -        0     1045    -1045     53   52   51   50      -
 0         0        0     -        0     1126    -1126    .60  .60  .60  .61      -
 1         0        0     -        0     1138    -1138    .61  .61  .61  .63      -
 2         0        0     -        0     1195    -1195    .62  .63  .63  .64      -
 3         0        0     -        0     1194    -1194    .65  .66  .66  .67      -
 4         0        0     -        0     1189    -1189    .68  .69  .70  .70      -
 5         0        0     -        0     1187    -1187    .71  .72  .72  .73      -
 6         0        0     -        0     1418    -1418    .74  .74  .75  .75      -
 7         1        0     -        1     1471    -1470    .76  .76  .76  .75      -
 8       118        0     0        0     1259    -1259    .76  .75  .75  .74      -
 9       383       11    12       46     1296    -1250    .74  .71  .70  .70      -
10       559       52    27      154     1653    -1499    .69  .68  .68  .67      -
11                                                        .66  .66                -
                            -------- -------- --------                       ------
                                4247    33107   -28860  Ø 66                    491

wallbox: dirt_ok    False   dirt% 65 (<46)   rank 54% (<26)
wallbox: energy_ok  False   spare without PV 0 - headroom 1075 = -1075 Wh (idle)
wallbox: voltage_ok False   min 50.2 V over 15 min (>=54.0 V, idle), PV 128 W vs load 1873 W
wallbox: should_on  False   marker(before) False   action: none
content 534 Wh (5%)   plan 491 Wh in 2 slots down to dirt% 70, unserved 13767 Wh, spare 0 Wh
now: dirt% 65   demand 436 Wh   planned 0 Wh   =>  mode: STOP
precharge: gap 10.8 points, pvpt at dirt% <= 60 (dirtiest unserved: 70 today 16:15)
timer: 2026-11-30 11:30:00 000 100 000
timer: 2026-11-30 12:00:00 100 100 -1
dirt_shift done. 2026-11-30 11:32:13
```

The lines are explained in the [specification](dirt_shift_spec.md), section "Output: -v, -w and -debug".
