# ecb-api

[![CI](https://github.com/hmorao95/ecb-api/actions/workflows/ci.yml/badge.svg)](https://github.com/hmorao95/ecb-api/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![Checked with mypy](https://img.shields.io/badge/mypy-checked-2a6db2.svg)](https://mypy-lang.org/)
[![Keep a Changelog](https://img.shields.io/badge/changelog-Keep%20a%20Changelog-orange.svg)](CHANGELOG.md)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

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
  (which includes deletions).
- Caches raw answers on disk (6 h), keeps to one request per second and
  retries throttled or failed calls.

No API key is needed.

## Quickstart

You need [git](https://git-scm.com/downloads) and
[uv](https://docs.astral.sh/uv/) installed.

```bash
git clone https://github.com/hmorao95/ecb-api.git
cd ecb-api
uv sync

# The US dollar reference rate since 2024
uv run ecb-api series EXR D.USD.EUR.SP00.A --start 2024

# Euro area HICP inflation, tidy, saved to outputs/
uv run ecb-api series HICP M.U2.N.000000.4D0.ANR --start 2015 --tidy --out hicp.csv
```

A bare output filename is written into the repo's `outputs/` folder (its
contents are gitignored). Pass a path with a directory to write elsewhere.

The package is not on PyPI. It depends on
[wrapkit](https://github.com/hmorao95/wrapkit), which is installed from GitHub
by tag. Install it from a clone (as above) or from GitHub. The import name is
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

### Units

Most series carry the attributes `UNIT` (a code: `EUR`, `USD`, `PCPA`
percent per annum, `PCCH` percentage change) and `UNIT_MULT` (a power of ten:
`6` is millions). The values are as published, not scaled. The tidy `unit`
folds the two together: `EUR millions`, `PCPA`, `USD`. `ecb.codes(flow,
"unit")` names the codes.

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
| `unit` | `UNIT` with `UNIT_MULT` folded in (`EUR millions`), or `<NA>` |

Rows are sorted by the dimensions, then date.

### Polars

With the extra installed (`ecb-api[polars]`), `as_polars=True` on `series`
returns a `polars.DataFrame` in any shape.

### Incremental updates

`update_csv(path, flow, key, ...)` keeps a CSV of the long or tidy shape.

- The first run writes the full extract (from `start`, if given).
- Later runs re-fetch a look-back window. It starts `lookback_days` (730 by
  default) before the earliest of the series' last stored dates, so a series
  that lags the others is re-read too. Two years covers the revisions the ECB
  makes to monthly and quarterly data (HICP, MFI rates, balance of payments);
  for a daily series it is about 500 rows per series. Pass `start` to choose
  the window yourself, or a larger `lookback_days` for older revisions.
- Rows are upserted on the series key and date (in the tidy shape, the
  dimensions and date). A file with nothing to change is left untouched.
- With `updated_after=...` a run instead asks the ECB only for what changed
  after that time (`updatedAfter`) and also removes the observations the ECB
  reports as deleted. A plain re-fetch cannot see deletions.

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

## Cache

Raw answers are cached on disk and reused for `cache_ttl_hours` (6 by default).
The ECB publishes most series once a working day, the euro reference rates
around 16:00 CET, so a morning answer does not hide the afternoon's release
for long. `cache_dir` chooses where:

```python
from pyecb import DEFAULT_CACHE_DIR, EcbClient

EcbClient()  # default: ~/.cache/pyecb
EcbClient(cache_dir=DEFAULT_CACHE_DIR)  # the same, spelled out
EcbClient(cache_dir="my_cache")  # a directory of your choice
EcbClient(cache_dir=None)  # no on-disk cache
```

The default directory is resolved when the client is built. The CLI always
caches in the default directory.

## Request limits

The ECB publishes no request limit for its Data Portal API (the
[API help pages](https://data.ecb.europa.eu/help/api/overview) and the
robots.txt give no number, read 5 December 2026). This client keeps to one
request per second, its own choice, defined as `pyecb.RATE_LIMIT`.

- Requests go out one at a time, at least one second apart. Every network
  request waits its turn: data, structure messages, the dataflow list and
  every retry. Cache hits do not wait.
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
period, a start in the future) with HTTP 400. Its body is an HTML "access
blocked" page, so the error message gives a hint instead of repeating it. A
`start` in the future returns an empty frame without asking.

## Command line

Every method of the CLI is a subcommand; run `uv run ecb-api --help`.

```bash
uv run ecb-api dataflows --search interest
uv run ecb-api dimensions EXR
uv run ecb-api codes EXR currency --search krona
uv run ecb-api build-key EXR --dims "freq=M;currency=USD+JPY;currency_denom=EUR"

uv run ecb-api series EXR D.USD.EUR.SP00.A --start 2024 --end 2024-06
uv run ecb-api series EXR --dims "freq=M;currency=USD+GBP;currency_denom=EUR;exr_type=SP00;exr_suffix=A" --wide
uv run ecb-api series FM B.U2.EUR.4F.KR.DFR.LEV --tidy --out deposit_rate.xlsx
uv run ecb-api series EXR M..EUR.SP00.A --last-n 1 --no-attributes
uv run ecb-api info EXR M..EUR.SP00.A

uv run ecb-api update-csv hicp.csv HICP M.U2.N.000000.4D0.ANR --start 2000 --tidy
uv run ecb-api update-csv hicp.csv HICP M.U2.N.000000.4D0.ANR --tidy --lookback-days 1095
uv run ecb-api update-csv usd.csv EXR D.USD.EUR.SP00.A --updated-after 2026-11-01
```

`--dims` takes `DIMENSION=CODE` pairs separated by `;`. Printed long frames
show the key, period, value, status, unit and title; `--out` writes every
column and picks the format from the suffix (`.csv`, `.xlsx`, `.parquet`,
`.json`). A failed command prints a one-line `Error: ...` and exits with
code 1.

## Logging

The library logs to the `pyecb` logger and stays silent until you attach a
handler. Requests, cache hits and throttle sleeps go out at `DEBUG`; retries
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
uv run ecb-api series EXR D.USD.EUR.SP00.A --start 2024 --log-level info

# Also append a full DEBUG log with timestamps (bare names go to outputs/)
uv run ecb-api update-csv usd.csv EXR D.USD.EUR.SP00.A --log-file ecb.log
```

`--log-level` takes `debug`, `info`, `warning` (the default, which keeps the
CLI quiet) or `error`. When a command fails, the full traceback goes to the log
(visible with `--log-level debug`, always kept in `--log-file`).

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

In a clone, `uv sync` uses Python 3.12, set in `.python-version` (uv downloads
it if needed). On Windows, avoid 3.10 and 3.11 in a clone whose path has
non-ASCII characters, such as `C:\Users\João\...`. Those versions read the
editable install's `.pth` file in the ANSI code page, so the path comes out
garbled and `import pyecb` fails with `ModuleNotFoundError`. On 3.10, setting
`PYTHONUTF8=1` fixes it. On 3.11 it does not, so move the clone to an
ASCII-only path or set `PYTHONPATH=src`. A regular, non-editable install is not
affected.

## Citation

If you use this wrapper, please cite it (see [CITATION.cff](CITATION.cff)):

> Morão, H. (2026). *ecb-api* (v0.1.4) [Software].
> https://github.com/hmorao95/ecb-api

Please also credit the data source: European Central Bank, ECB Data Portal
(data.ecb.europa.eu).

## Data and terms

The MIT License ([LICENSE](LICENSE)) covers this code only, not the data.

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
[tests/fixtures/NOTICE.md](tests/fixtures/NOTICE.md). This project is not
affiliated with or endorsed by the European Central Bank.
