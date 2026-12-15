# Analog check: does I2C work electrically on Metronome's pins?

```bash
python3 verif/analog/run.py            # full sweep, about 3 min on 10 jobs -> results/
python3 verif/analog/run.py --quick    # one case (tt, 4 mA pad, 2.2k, 100 pF), seconds
scripts/detach.sh analog_i2c python3 verif/analog/run.py   # the same, detached
```

Outputs: `results/summary.md` (all tables), `results/results.csv` (every case and measure).
Needs ngspice (system, 45.2 here) and the IHP PDK with its compiled models (`tools/pdk`,
found automatically from a worktree too). The script prints the PDK it used.

## Method

- **The pad.** The PDK's own transistor-level IO cell netlist
  (`libs.ref/sg13cmos5l_io/spice/sg13cmos5l_io.spice`): `sg13cmos5l_IOPadInOut4mA`, `16mA` and
  `30mA`, with all their ESD diodes, level shifters and gate decoders, simulated with the
  PDK's PSP103 transistor models. We drive it the way our ports run open-drain: `c2p` (data)
  tied to 0, `c2p_en` (output enable) toggled. Enable on means the pad's NMOS pulls the pin
  low. Enable off means the pin floats and the pull-up raises it. Its input path (`p2c`) is
  watched too.
- **Which pad Tiny Tapeout uses for `uio` is not documented in anything we have locally**, so
  all three are simulated. The 4 mA pad is the weak case.
- **Bus.** Pull-up R from the bus supply to the pin, and a lumped bus capacitance C on the pin.
  R = 1k, 2.2k, 4.7k, 10k; C = 50, 100, 200, 400 pF. The pull-up rail is the pad's IOVDD
  (3.3 V), so the bus never drives current into the pad's ESD diodes.
- **No series resistance.** The `uio` signals reach the pad through Tiny Tapeout's digital mux
  (logic gates, no resistor). The "< 500 Ohm series resistance" in TT's specs is for the
  analog pins only.
- **Corners.** 144 cases = 3 pads x 3 corners x 4 R x 4 C. Plus a DC point per pad and corner:
  VOL with a 3 mA sink.

  | Corner | Models | Temperature | Core VDD | IOVDD (bus) |
  |---|---|---|---|---|
  | tt | `mos_tt`, resistors typ | 25 C | 1.2 V | 3.3 V |
  | ss | `mos_ss`, resistors wcs | 125 C | 1.08 V | 3.0 V |
  | ff | `mos_ff`, resistors bcs | -40 C | 1.32 V | 3.6 V |

- **One transient per case.** The pin is held low, released, then pulled low again. Measured:
  - rise 30->70 % and fall 70->30 % of the bus VDD (the I2C definitions);
  - the delays from the enable edge to 30 % and 70 % on both edges;
  - the delay until the chip's own input sees the pin high, and the pin voltage at that
    point (input threshold, about 0.5 VDD: 1.54-1.82 V);
  - the static low level at the bus's own pull-up current.
- **Spec checks** (UM10204):
  - tr <= 1000 ns (100 kHz) / 300 ns (400 kHz); tf <= 300 ns;
  - at 400 kHz also tf >= 20 ns x VDD/5.5 (12 ns at 3.3 V);
  - VOL <= 0.4 V, at the bus current and at a 3 mA sink.
- **Driver checks.** The presets now in `sw/lib/i2c.c` (main 5df4287) at 60 MHz:
  - 100 kHz: P = 640, d = 105, t_cond = 372;
  - 400 kHz: P = 164, d = 28, t_cond = 120;
  - SCL 50 % low; S = 3 cycles of input synchroniser.

  Each check uses the *measured* edges, from the enable edge to the 30 %/70 % points:
  tLOW, tHIGH, tSU;DAT, tVD;DAT (max), tSU;STO, tBUF/tSU;STA, our SDA sample point (after
  SCL's 70 % and after tVD;DAT max, before the next fall), the SCL read-back (rule 6 in
  `i2c.c`), and the STOP read-back (rule 8). The checks are written out in `run.py`
  (`driver_checks`).

## Results

**Rise time** is the pull-up charging C, as expected: tr(30-70 %) = 0.847 RC, the same within
1 ns on every pad and corner (the pad's own capacitance is negligible). Rise is the I2C limit; the chip
does not change it.

**VOL at a 3 mA sink (spec <= 0.4 V):**

| pad | tt | ss | ff |
|---|---|---|---|
| 4 mA | 0.94 V FAIL | cannot sink 3 mA (saturates) FAIL | 0.51 V FAIL |
| 16 mA | 0.165 V | 0.280 V | 0.112 V |
| 30 mA | 0.087 V | 0.142 V | 0.059 V |

The 4 mA pad is not an I2C-compliant output (its pull-down is one 8.8 um / 0.6 um
high-voltage NMOS). It still works when the pull-up current is small. At the bus's own
current the worst VOL is:

| R | 1k | 2.2k | 4.7k | 10k |
|---|---|---|---|---|
| worst VOL | 1.08 V (never below 0.3 VDD) | 0.47 V | 0.22 V | 0.10 V |

So with the 4 mA pad, use **>= 4.7k**. The 16/30 mA pads give VOL <= 0.25 V at any R here
(<= 0.12 V from 2.2k up).

**Pass tables** (worst over tt/ss/ff; "ok" = electrical spec and every driver check pass;
full reasons per cell are in `results/summary.md`):

100 kHz:

| pad | R \ C | 50 pF | 100 pF | 200 pF | 400 pF |
|---|---|---|---|---|---|
| 4 mA | 1k | FAIL VOL | FAIL VOL | FAIL VOL | FAIL VOL |
| 4 mA | 2.2k | FAIL VOL (ss) | FAIL VOL (ss) | FAIL VOL (ss) | FAIL VOL, tf |
| 4 mA | 4.7k | ok (tr 200 ns) | ok (399) | ok (797) | FAIL tr (1594) |
| 4 mA | 10k | ok (425) | ok (848) | FAIL tr (1696) | FAIL tr |
| 16/30 mA | 1k | ok (43) | ok (85) | ok (170) | ok (339) |
| 16/30 mA | 2.2k | ok (94) | ok (187) | ok (373) | ok (746) |
| 16/30 mA | 4.7k | ok (200) | ok (399) | ok (797) | FAIL tr (1594) |
| 16/30 mA | 10k | ok (425) | ok (849) | FAIL tr (1696) | FAIL tr |

At 100 kHz every case whose tr meets the spec also passes every driver check.

400 kHz:

| pad | R \ C | 50 pF | 100 pF | 200 pF | 400 pF |
|---|---|---|---|---|---|
| 4 mA | 1k | FAIL VOL | FAIL VOL | FAIL VOL | FAIL VOL |
| 4 mA | 2.2k | FAIL VOL (ss) | FAIL VOL (ss), tLOW | FAIL VOL, tr, SDA sample | FAIL |
| 4 mA | 4.7k | ok (200 ns) | FAIL tr, SDA sample, tVD | FAIL | FAIL |
| 4 mA | 10k | FAIL tr | FAIL | FAIL | FAIL |
| 16 mA | 1k | ok* (43) | ok* (85) | ok (170) | FAIL tr, SDA sample |
| 16 mA | 2.2k | ok* (94) | ok* (187) | FAIL tr, SDA sample, tVD | FAIL |
| 16 mA | 4.7k | ok* (200) | FAIL tr, SDA sample, tVD | FAIL | FAIL |
| 16 mA | 10k | FAIL tr | FAIL | FAIL | FAIL |
| 30 mA | 1k | ok* (43) | ok* (85) | ok* (170) | FAIL tr, SDA sample, tVD |
| 30 mA | 2.2k | ok* (94) | ok* (187) | FAIL tr, SDA sample, tVD | FAIL |
| 30 mA | 4.7k | ok* (200) | FAIL tr, SDA sample, tVD | FAIL | FAIL |
| 30 mA | 10k | FAIL tr | FAIL | FAIL | FAIL |

`ok*` means everything passes except the Fast-mode **minimum** fall time: the 16 and 30 mA
pads pull down in 2-17 ns, against 11-13 ns minimum. This limit exists to keep EMI and
ringing down. It is not a logic failure: nothing in our receiver or a target depends on a
slow fall. A 100-220 Ohm series resistor at the pin fixes it, but that has not been
simulated; it adds about 0.15-0.3 V to VOL at 2.2k. Standard mode has no minimum.

**Fall time** never limits: 2-89 ns up to 100 pF (all pads), at most 357 ns (4 mA pad, ss,
400 pF).

**Driver RC budget** (R x C up to which each check of the new presets holds, from the sweep;
cases with VOL > 0.4 V left out):

- **100 kHz:** everything holds up to RC = 1.0 us (10k x 100 pF). The tightest checks there
  are:

  | check | margin (ss corner) |
  |---|---|
  | tHIGH | +136 ns |
  | tBUF/tSU;STA | +311 ns |
  | SDA sample | +495 ns |

  First failures are at RC = 1.88 us, a bus that already breaks the 1000 ns tr limit.
- **400 kHz:** everything holds up to RC = 235 ns (2.2k x 100 pF, 4.7k x 50 pF; the 4 mA pad
  at 4.7k x 50 pF only). The binding check is **our own SDA sample point**:
  - margin at 2.2k x 100 pF, ss: +154 ns;
  - next tightest: tVD;DAT +186 ns and tLOW +127 ns;
  - first failure at RC = 400 ns (1k x 400 pF), which is past the 300 ns tr limit
    (RC = 354 ns) anyway.

  That agrees with the analysis in `i2c.c` (budget RC <= 300 ns; tVD;DAT holds to 361 ns).
- **4 mA pad at 400 kHz:** its slow fall at ss eats tLOW's 67 ns design margin at
  2.2k x 100 pF (tLOW 24 ns short). That case already fails VOL.

The old 400 kHz preset (P = 150, d = 50) failed tVD;DAT on a typical bus: SDA reached 70 %
1.19 us after SCL fell, against 0.9 us max. This check found it, and the presets were
re-timed on main (5df4287).

## Recommended pull-up for the demo board

| pad | 100 kHz | 400 kHz |
|---|---|---|
| **4 mA** | **4.7k** (bus <= 200 pF; VOL <= 0.22 V) | 4.7k, bus <= ~50 pF only (short wires, one or two devices) |
| **16 / 30 mA** | **2.2k** (bus <= 400 pF; VOL <= 0.12 V) | **2.2k**, bus <= 100 pF; 1k for up to ~200 pF |

**One answer for the demo, whichever pad TT uses:** 4.7k at 100 kHz on a short board-level bus
(<= 100 pF). With the 16/30 mA pad, 2.2k also gives 400 kHz with margin.

## Assumptions and limits

- Lumped C at the pin, no trace inductance (no ringing). The pull-up rail equals the pad's
  IOVDD. Resistors are exact values (a +/-5 % resistor moves tr by +/-5 %).
- The synchroniser slack S = 3 cycles comes from `i2c.c`.
- Process corners only, no Monte Carlo mismatch.
- The pad type used for `uio` on TT IHP shuttles is not confirmed. It should be checked
  against the TT IHP pad ring before the demo board is built.

## Toolchain provenance

- ngspice 45.2 (system package).
- PDK: `tools/pdk/ihp-sg13cmos5l` (ciel). Its Verilog-A models were compiled to OSDI
  (`libs.tech/ngspice/osdi/*.osdi`) with the PDK's own
  `libs.tech/verilog-a/openvaf-compile-va.sh`, using **openvaf-r (OpenVAF-Reloaded 20260616)**
  from fides.fe.uni-lj.si.
  - Tarball sha256: `bd4854a6e5b55f1c64a0b853d90216d1e3961d2f6d3ac572125597d28b867301`
  - Installed at `tools/bin/openvaf-r` (git-ignored, like all of `tools/`).

## Which pad the uio pins use (checked 2026-12-14)

Tiny Tapeout's public IHP chip top level (github.com/TinyTapeout/tinytapeout-ihp-0p1,
`designs/src/tt-chip/tt_top.v`) instantiates the 8 bidirectional uio pins as
**`sg13g2_IOPadInOut4mA`** (the 4 mA pad; the 8 outputs use `sg13g2_IOPadOut4mA`, the inputs
`sg13g2_IOPadIn`). This is the earlier IHP shuttle; later shuttles are assumed to keep the same
pad ring until shown otherwise. **Use the 4 mA rows of the tables: 4.7 k pull-ups; 100 kHz on a
bus up to ~200 pF, 400 kHz only on a short bus (~50 pF).** 1 k pull-ups never reach a valid low
on this pad, and the spec's VOL <= 0.4 V at 3 mA is not met by the 4 mA pad at any corner.
