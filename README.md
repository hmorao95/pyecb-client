# pyecb-client
*This project is independent and not affiliated with or endorsed by the European Central Bank (ECB).*
*It was built to make research data extraction from the European Central Bank (ECB) less burdensome and more reproducible: every request is rate-limited and logged.*

[![Tests](https://github.com/hmorao95/pyecb-client/actions/workflows/ci.yml/badge.svg)](https://github.com/hmorao95/pyecb-client/actions/workflows/ci.yml)
[![Docs](https://github.com/hmorao95/pyecb-client/actions/workflows/docs.yml/badge.svg)](https://github.com/hmorao95/pyecb-client/actions/workflows/docs.yml)
[![PyPI](https://img.shields.io/pypi/v/pyecb-client.svg)](https://pypi.org/project/pyecb-client/)
[![Downloads](https://static.pepy.tech/badge/pyecb-client/month)](https://pepy.tech/projects/pyecb-client)
[![GitHub release](https://img.shields.io/github/v/release/hmorao95/pyecb-client)](https://github.com/hmorao95/pyecb-client/releases)
[![Python](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/downloads/)
[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![Checked with mypy](https://img.shields.io/badge/mypy-checked-2a6db2.svg)](https://mypy-lang.org/)
[![zizmor](https://img.shields.io/badge/%F0%9F%8C%88-zizmor-white?labelColor=white)](https://zizmor.sh/)
[![Keep a Changelog](https://img.shields.io/badge/changelog-Keep%20a%20Changelog-orange.svg)](https://keepachangelog.com)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](https://opensource.org/licenses/MIT)

A small, typed Python wrapper for the
[ECB Data Portal](https://data.ecb.europa.eu/), the European Central Bank's
statistics web service.

The ECB publishes its statistics through a keyless SDMX 2.1 REST API. They
range from the euro reference exchange rates and the key interest rates to
HICP inflation, money and banking, balance of payments and financial-market
data. The data are grouped in dataflows (`EXR`, `FM`, `HICP`, `MIR`, ...).
Each series has a key, one code per dimension joined by dots: in `EXR`,
`D.USD.EUR.SP00.A` is the daily US dollar reference rate. This wrapper handles
the service's habits for you:

- Lists the dataflows, a dataflow's dimensions in key order and the codes of
  any dimension or coded attribute, with search.
- **Builds keys** from a mapping of dimension values
  (`{"freq": "M", "currency": ["USD", "JPY"]}`), with wildcards and `+`
  alternatives. A raw key string works too.
- Returns series as a **typed long frame**, one row per series and
  observation with every attribute (status, unit, multiplier, title). The
  ECB's period labels (`2024`, `2024-S1`, `2024-Q3`, `2024-07`, `2024-W27`,
  `2024-07-01`) become dates at the period start.
- Also offers a **wide frame** (one column per series) and the **tidy long
  shape** shared by these wrappers (`date`, the key's dimensions, `value`,
  `unit`), plus polars output.
- Treats "no series matched" as an empty frame. It replaces the service's
  unhelpful answer to a malformed query with a hint.
- Exports to CSV/Excel/Parquet/JSON. It keeps a CSV current by re-fetching
  a two-year look-back window, or the service's `updatedAfter` delta
  (which includes deletions). A series that is new to the file gets its whole
  history.
- Keeps to one request per second and retries throttled or failed calls.
  Nothing is cached: every call goes to the service, and nothing is written
  to disk unless you export it.

No API key is needed.

## Quickstart

You need [uv](https://docs.astral.sh/uv/) installed.

```bash
uv add pyecb-client      # in a uv project
pip install pyecb-client  # or with pip
```

For polars output (`as_polars=True`), install the extra:
`uv add "pyecb-client[polars]"` or `pip install "pyecb-client[polars]"`.

Then, from a uv project (with pip, drop the `uv run` prefix):

```bash
# The US dollar reference rate since 2024
uv run pyecb-client series EXR D.USD.EUR.SP00.A --start 2024

# Euro area HICP inflation, tidy, saved to outputs/
uv run pyecb-client series HICP M.U2.N.000000.4D0.ANR --start 2015 --tidy --out hicp.csv
```

A bare output filename is written into an `outputs/` folder under the current
directory (created if needed). Pass a path with a directory to write elsewhere.

It depends on [wrapkit](https://pypi.org/project/wrapkit/), which is
installed with it. The import name is
`pyecb`.

## Usage from Python

```python
from pyecb import EcbClient

ecb = EcbClient()

# What is there
ecb.dataflows(search="rate")  # dataflow ids, names and data structures
ecb.dimensions("EXR")  # FREQ, CURRENCY, CURRENCY_DENOM, EXR_TYPE, EXR_SUFFIX
ecb.codes("EXR", "currency", search="dollar")
ecb.codes("EXR", "unit_mult")  # coded attributes work too

# Keys: a string, or dimension values (missing dimensions are wildcards)
ecb.build_key("EXR", {"freq": "M", "currency": ["USD", "JPY"], "currency_denom": "EUR"})
# 'M.USD+JPY.EUR..'

# Series: the long frame, one row per series and observation
usd = ecb.series("EXR", "D.USD.EUR.SP00.A", start="2024-01", end="2024-06")

# Several series side by side
rates = ecb.series(
    "EXR",
    {
        "freq": "Q",
        "currency": ["USD", "JPY", "GBP"],
        "currency_denom": "EUR",
        "exr_type": "SP00",
        "exr_suffix": "A",
    },
    start="2020",
    wide=True,
)

# The tidy shape: date, the key's dimensions, value, unit
hicp = ecb.series("HICP", "M.U2.N.000000.4D0.ANR", last_n=24, tidy=True)
# The ECB's main refinancing rate, at each change
mro = ecb.series("FM", "B.U2.EUR.4F.KR.MRR_FR.LEV", tidy=True)

# Describe series without their observations
ecb.series_info("EXR", "M..EUR.SP00.A")[["key", "title", "unit"]]

# Export and incremental update
ecb.to_parquet("usd.parquet", "EXR", "D.USD.EUR.SP00.A", start="2000")
ecb.update_csv("hicp.csv", "HICP", "M.U2.N.000000.4D0.ANR", tidy=True)
```

Keys are upper-cased (the service matches codes exactly, and the ECB's codes
are upper case). In a key string an empty part is a wildcard and `+` joins
alternatives: `D+M..EUR.SP00.A`. In a mapping, dimension names ignore case and
a value may be a code, `"USD+JPY"`, a list or `None`.

## Data

### Period labels and dates

`date` is the first day of the period. `time_period` keeps the ECB's label.

| Frequency (`FREQ`) | Label | `date` |
|---|---|---|
| `A` annual | `2025` | 2025-01-01 |
| `H` half-yearly | `2026-S1` | 2026-01-01 |
| `Q` quarterly | `2025-Q3` | 2025-07-01 |
| `M` monthly | `2025-12` | 2025-12-01 |
| `W` weekly | `2026-W43` | 2026-10-19 (the ISO week's Monday) |
| `D` daily, `B` business daily | `2026-11-03` | 2026-11-03 |

`start` and `end` take the same labels (or a `datetime.date`); both are
inclusive, and a coarser label covers its whole period: `end="2025"` includes
2025-Q4 and 2025-12-31. `parse_period(label)` does the conversion on its own.
A `start` in the future gives the forecasts in `AME` (AMECO, the European
Commission's annual database), and an empty frame when the ECB has nothing for
it.

### Units

Most series carry the attributes `UNIT` (a code: `EUR`, `USD`, `PCPA`
percent per annum, `PCCH` percentage change) and `UNIT_MULT` (a power of ten:
`6` is millions). The values are as published, not scaled. The tidy `unit`
folds the two together: `EUR millions`, `PCPA`, `USD`. `ecb.codes(flow,
"unit")` names the codes.

Some dataflows, such as the balance of payments (`BPS`) and the national
accounts (`MNA`), have no `UNIT`: the unit is the key's dimension
`UNIT_MEASURE`. The tidy `unit` then uses that code, also with the multiplier,
and `ecb.codes(flow, "unit_measure")` names it. Growth rates and contributions
to growth in these dataflows (`transformation` codes that begin with `F` or
`G`, such as `GY` for growth over one year, and `ACR` and `C4G`) have no `unit`:
there `UNIT_MEASURE` is that of the level, for example `EUR` for the growth of
GDP, and nothing in the answer says per cent.

### Dataflows worth knowing

| Flow | What | Example key |
|---|---|---|
| `EXR` | Exchange rates (euro reference rates and effective rates) | `D.USD.EUR.SP00.A` |
| `FM` | Financial market data, including the key ECB interest rates | `B.U2.EUR.4F.KR.MRR_FR.LEV` (MRO), `B.U2.EUR.4F.KR.DFR.LEV` (deposit facility) |
| `EST` | Euro short-term rate (€STR) | `B.EU000A2X2A25.WT` |
| `HICP` | Consumer prices (HICP), since February 2026 | `M.U2.N.000000.4D0.ANR` |
| `ICP` | The former HICP dataflow, frozen at December 2025 | `M.U2.N.000000.4.ANR` |
| `MIR` | MFI interest rates on loans and deposits | `M.U2.B.A2C.AM.R.A.2250.EUR.N` |
| `BSI` | MFI balance sheets, monetary aggregates | |
| `ILM` | Eurosystem weekly financial statement | `W.U2.C.T000000.Z5.Z01` |
| `YC` | Euro area yield curves | |

## Output shapes

### Long output (the default)

One row per series and observation, sorted by key, then date. The columns
use the ECB's names in lower case:

| Column | Holds |
|---|---|
| `key` | the series key with the dataflow, `EXR.D.USD.EUR.SP00.A` |
| `freq`, `currency`, ... | one column per dimension, as text (`000000` stays `000000`) |
| `time_period` | the period label as published |
| `date` | the period start (`datetime64[ns]`) |
| `obs_value` | float |
| `obs_status`, `unit`, `unit_mult`, `decimals`, `title`, ... | every attribute, as text |

`attributes=False` asks for observations only (`detail=dataonly`), which
gives smaller answers.

### Wide output

`wide=True` gives `date` plus one float column per series key.

### Tidy output

`tidy=True` returns the long shape shared by these wrappers:

| Column | Holds |
|---|---|
| `date` | the period start (`datetime64[ns]`) |
| the key's dimensions | `freq`, `currency`, `currency_denom`, ... (string) |
| `value` | float |
| `unit` | `UNIT`, or else `UNIT_MEASURE`, with `UNIT_MULT` folded in (`EUR millions`); `<NA>` without a unit, for growth rates that have only `UNIT_MEASURE`, and with `attributes=False`, which leaves out the multiplier |

Rows are sorted by the dimensions, then date.

### Polars

With the extra installed (`pyecb-client[polars]`), `as_polars=True` on `series`
returns a `polars.DataFrame` in any shape.

### Incremental updates

`update_csv(path, flow, key, ...)` keeps a CSV of the long or tidy shape.

- The first run writes the full extract (from `start`, if given), also with
  `updated_after`. A file without rows, as an empty export leaves it, counts as
  no file.
- Later runs re-fetch a look-back window. It starts `lookback_days` (730 by
  default) before the earliest of the series' last stored dates, so a series
  that lags the others is re-read too. Every 365 days are one calendar year, so
  730 days are two whole years. Two years covers the revisions the ECB makes
  to monthly and quarterly data (HICP, MFI rates, balance of payments); for a
  daily series it is about 500 rows per series. Pass `start` to choose the
  window yourself, or a larger `lookback_days` for older revisions.
- A file that holds forecasts (`AME`, for example) is re-read from its first
  stored date, whatever `lookback_days` is: a new edition can revise the
  forecasts and the years before them. That is one request, as large as the
  first. Forecasts are dates later than today, so a value for the running year
  alone is not one. An explicit `start` still wins, and then the years before
  it stay as they are.
- A series that is new in the answer (a country the ECB added, a code added to
  the key) is read from the file's first stored date, in a second request. If you
  chose `start` yourself, it is kept and a warning in the log names the series
  it cuts. A new series that ended before the look-back window is not noticed,
  and nothing says so: after widening the key, run once with the file's first
  date as `start`.
- Rows are upserted on the series key and date (in the tidy shape, the
  dimensions and date). A file with nothing to change is left untouched.
- With `updated_after=...` a later run instead asks the ECB only for what
  changed after that time (`updatedAfter`) and also removes the observations the
  ECB reports as deleted. A plain re-fetch cannot see deletions. It takes a
  date, a timestamp, a period label or text such as `2026-11-01T12:00`; a day
  that can be read two ways, such as `01/11/2026`, raises a `ValueError`.
- The update is wrapkit's `update_frame` (the deletions are removed before
  it): the file is sorted by the key and has the same bytes on every run. A
  stored file with other columns raises `wrapkit.incremental.SchemaChangeError`
  instead of mixing rows.

The window is anchored on the stored data, not on the file's modification
time, so a copied, restored or checked-out file still picks up every revision
in the window.

It returns only the new or revised rows. Use the same key and filters on every
run. `new_observations(existing, flow, key, ...)` returns that delta for a
DataFrame or CSV path without writing anything.

```python
ecb.update_csv("fx.csv", "EXR", "D.USD+JPY+GBP.EUR.SP00.A", start="1999")
ecb.update_csv("fx.csv", "EXR", "D.USD+JPY+GBP.EUR.SP00.A", updated_after="2026-11-01")
delta = ecb.new_observations(
    "fx.csv", "EXR", "D.USD+JPY+GBP.EUR.SP00.A", start="2026-10"
)
```

`series(..., updated_after=...)` gives the raw delta. Its long frame has an
`action` column (`Replace` or `Delete`), and the wide and tidy shapes leave
deletions out.

## Request limits

The ECB publishes no request limit for its Data Portal API (the
[API help pages](https://data.ecb.europa.eu/help/api/overview) and the
robots.txt give no number, read 5 December 2026). This client keeps to one
request per second, its own choice, defined as `pyecb.RATE_LIMIT`.

- Requests go out one at a time, at least one second apart. Every network
  request waits its turn: data, structure messages, the dataflow list and
  every retry.
- All clients in one Python process share this budget (one throttle per
  host). Separate processes do not coordinate, so two scripts running at
  once send twice as many requests.
- To slow down, pass a lower rate: `EcbClient(requests_per_second=0.5)` sends
  one request every two seconds. `None` (the default) or `0` means one per
  second; the throttle cannot be turned off.
- Asking for more than one request per second raises
  `pyecb.RateLimitError` when the client is built.
- There is no daily quota, so wrapkit's `QuotaExhausted` never applies here.
- A 429, 500, 502, 503 or 504 answer or a dropped connection is retried with
  exponential back-off (`max_retries`). A numeric `Retry-After` on a 429 or
  503 is waited out in full up to 120 s; a longer one is not retried and the
  error is raised.

The service documents no row limit, but an unfiltered key over a large
dataflow is a large download: narrow it with a key, `start` or `last_n`.

## Errors

The service answers a malformed query (wrong number of key dimensions, a bad
period) with HTTP 400. Its body is an HTML "access blocked" page, so the error
message gives a hint instead of repeating it. It can answer a `start` in the
future with HTTP 400 as well (`AME`, which holds forecasts, answers it with
data); the client then returns an empty frame, not an error.

## Command line

Every method of the CLI is a subcommand; run `uv run pyecb-client --help`.

```bash
uv run pyecb-client dataflows --search interest
uv run pyecb-client dimensions EXR
uv run pyecb-client codes EXR currency --search krona
uv run pyecb-client build-key EXR --dims "freq=M;currency=USD+JPY;currency_denom=EUR"

uv run pyecb-client series EXR D.USD.EUR.SP00.A --start 2024 --end 2024-06
uv run pyecb-client series EXR --dims "freq=M;currency=USD+GBP;currency_denom=EUR;exr_type=SP00;exr_suffix=A" --wide
uv run pyecb-client series FM B.U2.EUR.4F.KR.DFR.LEV --tidy --out deposit_rate.xlsx
uv run pyecb-client series EXR M..EUR.SP00.A --last-n 1 --no-attributes
uv run pyecb-client info EXR M..EUR.SP00.A

uv run pyecb-client update-csv hicp.csv HICP M.U2.N.000000.4D0.ANR --start 2000 --tidy
uv run pyecb-client update-csv hicp.csv HICP M.U2.N.000000.4D0.ANR --tidy --lookback-days 1095
uv run pyecb-client update-csv usd.csv EXR D.USD.EUR.SP00.A --updated-after 2026-11-01
```

`--dims` takes `DIMENSION=CODE` pairs separated by `;`. A dimension named twice
is an error; join its codes with `+`. Printed long frames
show the key, period, value, status, unit and title; `--out` writes every
column and picks the format from the suffix (`.csv`, `.xlsx`, `.parquet`,
`.json`). A failed command prints a one-line `Error: ...` and exits with
code 1.

## Logging

The library logs to the `pyecb` logger and stays silent until you attach a
handler. Requests and throttle sleeps go out at `DEBUG`; retries
after a 429/5xx answer at `WARNING`; one summary line per fetch, export or
incremental update at `INFO`.

```python
import logging

logging.basicConfig(format="%(asctime)s %(name)s %(levelname)s %(message)s")
logging.getLogger("pyecb").setLevel(logging.INFO)
```

On the command line, two flags work with any command (before or after it):

```bash
# Colored log lines on stderr; stdout keeps only the command's output
uv run pyecb-client series EXR D.USD.EUR.SP00.A --start 2024 --log-level info

# Also append a full DEBUG log with timestamps (bare names go to outputs/)
uv run pyecb-client update-csv usd.csv EXR D.USD.EUR.SP00.A --log-file ecb.log
```

`--log-level` takes `debug`, `info`, `warning` (the default, which keeps the
CLI quiet) or `error`. When a command fails, the full traceback goes to the log
(visible with `--log-level debug`, always kept in `--log-file`).

## Layout

<!-- docs-layout-start -->

The package follows the [layout shared by every wrapkit-based
wrapper](https://github.com/hmorao95/wrapkit#wrapper-layout): `client.py` is
the only module that makes HTTP requests and `cli.py` holds the command line
and its entry point `pyecb.cli:cli`.

```text
src/pyecb/
  __init__.py          Public package interface for `pyecb`.
  __main__.py          Run the command-line interface as `python -m pyecb`.
  cli.py               Command-line interface: the `pyecb-client` console
                       script and `python -m pyecb`.
  client.py            Client for the ECB Data Portal (SDMX 2.1 REST API).
  exceptions.py        Exceptions raised by `pyecb`.
  frames.py            Turning `csvdata` answers into DataFrames: the long,
                       wide and tidy shapes (no HTTP).
  incremental.py       Incremental CSV updates: the look-back window, shape
                       checks, deletions and the update (no HTTP).
  keys.py              Dataflow references and series keys (no HTTP).
  periods.py           ECB period labels: parsing them into dates, period
                       bounds and timestamps (no HTTP).
  structure.py         Reading SDMX-ML 2.1 structure messages: dataflows,
                       dimensions and codes (no HTTP).
tests/
  __init__.py          Tests for pyecb (never the network, but for the
                       live-marked test).
  conftest.py          Shared pytest fixtures.
  fakes.py             Fakes shared by the tests: an in-memory ECB service and
                       a fake HTTP session.
  test_cli.py          Tests for `pyecb.cli`: the Fire commands and the entry
                       point.
  test_client.py       Tests for `pyecb.client`, never on the network.
  test_exceptions.py   Tests for `pyecb.exceptions`.
  test_frames.py       Tests for `pyecb.frames`.
  test_incremental.py  Tests for `pyecb.incremental`.
  test_init.py         Tests for `pyecb` itself: the version and the public
                       names.
  test_keys.py         Tests for `pyecb.keys`.
  test_live.py         One live smoke test (opt in with `-m live`).
  test_main.py         Tests for `pyecb.__main__` (`python -m pyecb`).
  test_periods.py      Tests for `pyecb.periods`.
  test_structure.py    Tests for `pyecb.structure`.
  fixtures/            Recorded or synthetic answers; NOTICE.md gives their
                       source.
docs/                  Sphinx site.
```

<!-- docs-layout-end -->

## Development

```bash
uv sync
uv run pytest               # network-mocked tests + coverage
uv run pytest -m live       # one smoke test against the real API
```

Full quality gate (mirrors CI):

```bash
uv run ruff check . && uv run ruff format --check .
uv run codespell src tests README.md CHANGELOG.md
uv run deptry src
uv run interrogate -c pyproject.toml src tests   # docstring coverage >= 95%
uv run mypy
uv run ty check
uv run pytest
uv run --group docs sphinx-build -W --keep-going -b html docs docs/_build/html
```

The package needs Python 3.12 or later. In a clone, `uv sync` uses Python
3.12, set in `.python-version` (uv downloads it if needed).

## Citation

If you use this wrapper, please cite it (see `CITATION.cff`):

> Morão, H. (2026). *pyecb-client* (v0.4.0) [Software].
> https://pypi.org/project/pyecb-client/

Please also credit the data source: European Central Bank, ECB Data Portal
(data.ecb.europa.eu).

## Data and terms

The MIT License (`LICENSE`) covers this code only, not the data.

Data: [European Central Bank](https://www.ecb.europa.eu/),
[ECB Data Portal](https://data.ecb.europa.eu/). The ECB's
[statistics usage policy](https://www.ecb.europa.eu/stats/ecb_statistics/governance_and_quality_framework/html/usage_policy.en.html)
allows free reuse, commercial or not, on these conditions:

- quote the source, for example "Source: ECB statistics";
- keep the statistics and their metadata unchanged;
- data from third parties need the originator's permission; free reuse does
  not cover them.

Some series are compiled by others and carry their own terms (HICP, for
example, comes from Eurostat).

The test fixtures are synthetic answers with made-up values, except two
ECB error answers kept whole; see
`tests/fixtures/NOTICE.md` in the source repository. This project is not
affiliated with or endorsed by the European Central Bank.
