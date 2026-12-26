# Agent guide

Instructions for AI coding agents working in this repository. Human contributors
may find it useful too.

## What this is

`pyecb-client` is a small, typed Python wrapper for the ECB Data Portal, the
European Central Bank's SDMX 2.1 REST web service
(`https://data-api.ecb.europa.eu/service`). It covers exchange rates, key and
market interest rates, HICP inflation, money, banking, balance of payments and
the other ECB dataflows. The import package is `pyecb`. It mirrors the design
of [`eia-api`](https://github.com/hmorao95/eia-api) and
[`cftc-cot-api`](https://github.com/hmorao95/cftc-cot-api): one client class
(`EcbClient`), typed pandas DataFrames with an opt-in tidy shape and polars
output, CSV/Excel/Parquet/JSON export, incremental CSV updates and a
python-fire CLI. There is no response cache.

Layout:

- `src/pyecb/`: the package.
  - `__init__.py` re-exports the public names and defines `__version__`.
  - `client.py`: the `EcbClient` client, a subclass of wrapkit's
    `BaseClient` (which brings the session, `close` and `with`, the
    User-Agent, the timeout, the retries and the throttle), with the ECB's
    own parts declared as settings and the `_check` hook, the limit and the
    error text; the only module that makes HTTP requests.
  - `exceptions.py`: wrapkit's `RateLimitError`, re-exported.
  - `keys.py`: dataflow references, `KeySpec` and `build_key`.
  - `periods.py`: period labels (`parse_period`), bounds and timestamps.
  - `structure.py`: SDMX-ML structure messages.
  - `frames.py`: `csvdata` answers into the long, wide and tidy shapes.
  - `incremental.py`: the look-back window, deletions and upsert of
    `update_csv`.
  - `cli.py`: the Fire CLI, `main()` and `cli()`, the console-script entry
    point (`pyecb-client = "pyecb.cli:cli"`).
  - `__main__.py` enables `python -m pyecb`.
  `client` may import the helper modules, never `cli`.
- `tests/`: network-mocked pytest suite, one `test_<module>.py` per module,
  shared fakes in `tests/fakes.py` and fixtures in `tests/conftest.py`, plus
  one test marked `live` (in `test_live.py`).
  `tests/fixtures/` holds synthetic answers in the service's layout, with
  made-up values, written by `tests/fixtures/make_synthetic.py` (see its
  `NOTICE.md`):
  - `csvdata` answers at every frequency (daily, business daily, weekly,
    monthly, quarterly and annual, half-yearly), plus a wildcard, an
    `updatedAfter` delta and a `detail=nodata` listing;
  - the dataflow list;
  - the EXR structure with its children and with its descendants (a few
    codes per code list);
  - and two 404 bodies, real error answers kept whole (no statistics).
- `docs/`: Sphinx site (the Docs workflow builds it; Pages deploys only once
  the repo is public).
- `outputs/`: default destination for CLI extracts (contents gitignored).

Shared plumbing comes from [`wrapkit`](https://github.com/hmorao95/wrapkit),
a PyPI dependency (`wrapkit>=0.11,<0.12`). It provides:

- the client base class (`wrapkit.client.BaseClient`);
- the package logger and the CLI log handlers;
- retries, the throttle and the User-Agent;
- the tidy frame and polars conversion;
- the incremental helpers (`read_existing`, `select_new`, `upsert`,
  `key_strings`);
- the file writer, the Fire helpers and the `main()` runner.

Fix shared bugs there, release a tag, then bump the pin here.

What stays here:

- the period-label parser (`parse_period`) and the bound and timestamp checks;
- key building (`build_key`) and key/flow validation;
- the structure-message (SDMX-ML) parser;
- the `csvdata` reader and typing (`_typed`);
- the wide and tidy reshapes and the unit label (`_unit_label`);
- the incremental update: a look-back re-fetch by default (`_lookback_start`,
  `_LOOKBACK_DAYS`), or an explicit `updatedAfter` delta with deletions, and
  the second request for series that are new to the file (`_cut_short`,
  `EcbClient._completed`);
- the ECB error messages and the CLI commands.

## Setup

```bash
uv sync
uv run pyecb-client --help
```

No API key is needed, and the test suite needs no network.

## Quality gate (must pass before every commit)

CI runs exactly these; run them locally first:

```bash
uv run ruff check .
uv run ruff format --check .
uv run codespell src tests README.md CHANGELOG.md
uv run deptry src
uv run interrogate -c pyproject.toml src tests         # docstring coverage >= 95%
uv run mypy                                             # strict
uv run ty check
uv run pytest                                           # also checks pyproject == CITATION
uv run --group docs sphinx-build -W --keep-going -b html docs docs/_build/html
```

`uv run pytest` also enforces test coverage >= 95% (`fail_under` in
`[tool.coverage.report]`). CI runs the checks and the docs build on Python
3.12, the supported floor.

`uv run pytest -m live` runs one smoke test against the real API; CI does not.

`uvx pre-commit run --all-files` runs the hooks in `.pre-commit-config.yaml`
(install them once with `uvx pre-commit install`). Besides ruff, codespell,
mypy and ty, they validate `pyproject.toml` (validate-pyproject), check that
`uv.lock` matches it (uv-lock) and check the workflows (zizmor, actionlint,
check-github-workflows). mypy and ty run through `uv run` at the locked
versions; every other hook is pinned to a commit SHA. Update them with
`uvx pre-commit autoupdate --freeze`, then set ruff and codespell back to the
versions in `uv.lock` if it moved them past those.

Do not weaken the gate to make it pass. Fix the code, or if a rule is genuinely
wrong for a case, add a narrowly-scoped ignore with a comment explaining why.

`.python-version` pins the local environment to Python 3.12, the supported
floor; CI sets `UV_PYTHON` to the same version for the job.

## The API, as found

Checked live in November 2026 with small, sequential requests.

### Endpoints and formats

- **Data:** `data/{flowRef}/{key}`. `flowRef` is `EXR` or `ECB,EXR,1.0`.
- **Data parameters:**
  - `format=csvdata` is the format used here: one row per observation, with
    `KEY`, the dimensions, `TIME_PERIOD`, `OBS_VALUE`, then every attribute.
    The other formats are `jsondata` and `structurespecificdata`/`genericdata`
    (XML, the default).
  - `startPeriod` and `endPeriod`.
  - `updatedAfter`: an ISO timestamp with offset.
  - `firstNObservations` and `lastNObservations`.
  - `detail`: `full` (the default), `dataonly`, `serieskeysonly` or `nodata`.
  - `includeHistory`.
- **Structure:** messages are SDMX-ML 2.1 XML only. Any JSON `Accept` header
  gets a 406, and `format=structurejson` is ignored.
  - `dataflow/ECB` lists the 105 dataflows (40 kB).
  - `dataflow/ECB/{id}/latest?references=children` is the dataflow plus its
    DSD (27 kB for EXR); the client uses it to build keys.
  - `?references=descendants` adds the code lists and concept scheme (480 kB
    for EXR); the client uses it for `dimensions` and `codes`.
  - The code lists belong to the DSD and are not constrained to the
    dataflow.
- **Parsing the DSD:** take only the `str:Dimension` elements under
  `str:DimensionList`; the same tag also appears inside attribute
  relationships. `TIME_PERIOD` is a `str:TimeDimension`.
- **Content-Type:** `text/csv` and the structure XML come without a charset,
  so requests would assume ISO-8859-1. The client decodes the bytes as UTF-8.
- **Compression:** `Accept-Encoding: gzip` was ignored on answers of 5 kB and
  100 kB, which came back uncompressed and chunked. The docs show gzip with
  curl, but the CDN did not apply it.

### Keys and codes

- Keys are case-sensitive: `exr/d.usd.eur.sp00.a` finds nothing (404), and
  the ECB's codes are upper case (none lower case in EXR's 11 code lists, about 2,000
  codes), so keys and flows are upper-cased.
- An empty key part is a wildcard (`M..EUR.SP00.A`), and `+` joins
  alternatives. Long runs of dots are fine (`X...........Z` works).
- **The number of dimensions in the key must match the DSD exactly.** Too few
  or too many give a 400.
- **A key of two dots is a path step.** `requests` turns `data/EST/..` (every
  series of three dimensions) into `data/`, which gives a 404. The client
  leaves out a key of one or two dots: `data/EST` returns every series (live,
  2026-12-25). The data structures `ECB_EST1`, `ECB_EON1` and `ECB_EFS1` have
  three dimensions, none has two.
- Codes keep their leading zeros (`ICP_ITEM=000000`). `NA` is a real code
  (Namibia), so only empty cells are read as missing.
- `KEY` in `csvdata` is `FLOW.dim1.dim2...`, so the number of dimensions is
  the number of dots, which also holds for `detail=nodata` (no `TIME_PERIOD`
  column).

### Periods

| Frequency | `TIME_PERIOD` label | Period start |
|---|---|---|
| `A` | `2025` | 1 January |
| `H` | `2026-S1` | 1 January or 1 July |
| `Q` | `2025-Q3` | first day of the quarter |
| `M` | `2025-12` | first day of the month |
| `W` | `2026-W43` | Monday of the ISO week |
| `D`, `B` | `2026-11-03` | the day |

- `startPeriod`/`endPeriod` take the same syntax. A coarse bound covers its
  period: `endPeriod=2025` returned 2025-Q4.
- **A `startPeriod` after today (even tomorrow) gave a 400** in November 2026
  (the dataflow was not noted). AMECO (`AME`), which holds forecasts, answered
  `startPeriod=2027` with 2027 and 2028 (live, 2026-12-25). So the client asks,
  and reads a 400 to a start in the future as no observations.
- A start after the last observation but not in the future gives 200 with an
  empty body. So does an end before the first observation.

### Attributes and units

- The attributes vary by DSD: HICP has `CONF_STATUS` and `COMMENT_OBS` where
  EXR has `OBS_CONF` and `OBS_COM`.
- Common attributes:
  - `UNIT`: a code from `CL_UNIT`, such as `USD`, `EUR`, `PCPA` (percent per
    annum) or `PCCH` (percentage change);
  - `UNIT_MULT`: a power of ten, such as `6` for millions (ILM weekly balance
    sheet in EUR millions);
  - `DECIMALS`, `TITLE`, `TITLE_COMPL`, `OBS_STATUS` (`A` normal, `E`
    estimated, ...), `TIME_FORMAT` (`P1D`, `P1M`, `P7D`).
- The tidy `unit` is `UNIT`, with the `UNIT_MULT` word appended when it is not
  0 (`EUR millions`). The values are never scaled.
- `BPS` and `MNA` have no `UNIT`; their unit is the dimension `UNIT_MEASURE`,
  next to the attribute `UNIT_MULT` (live, 2026-12-23). The tidy `unit` falls
  back on it, but only when the answer has `UNIT_MULT` (`detail=dataonly` does
  not, and the code alone would hide the multiplier).
- For growth rates and contributions to growth, `UNIT_MEASURE` and `UNIT_MULT`
  describe the level, not the value: `EUR` and `1` for GDP growth in per cent,
  `PS` (persons) for employment growth (`MNA`), `IX` for house-price growth
  (`RESR`; live, 2026-12-25). The tidy `unit` is left missing for the
  `TRANSFORMATION` codes that begin with `F` or `G`, and `ACR` and `C4G`
  (`_GROWTH`). Averages, cumulated sums and differences keep the unit.
- `OBS_COM` can hold long quoted text with commas. The ICP dataflow's
  November 2025 comment announces its replacement by `HICP` in February 2026.
  `ICP` stops at 2025-12; `HICP` (DSD `ECB_ICP3`, with a `DATA_PROVIDER`
  dimension, `4D0` for the euro area) continues it.

### Deltas

- `updatedAfter` adds an `ACTION` column (`Replace`; SDMX also defines
  `Delete`). A timestamp after the last change gives the 404 "no series".
- `includeHistory=true` changed nothing in `csvdata`: there are no version
  columns. It is not exposed.
- A day bound works at every frequency, but a period that starts before it
  is left out: `startPeriod=2026-08-15` on a monthly series starts at
  2026-09, and `2025-11-20` on a quarterly one at 2026-Q1. One day is enough:
  `startPeriod=2023-01-02` on an annual series started at 2024 (live,
  2026-12-26).

### Incremental updates

- `update_csv` re-fetches by default from `lookback_days` (730) before the
  earliest of the series' last stored dates. Every 365 days go back one
  calendar year, so that the start is the first day of a period also across a
  29 February (see the day bound above). Two years covers the ECB's usual
  revisions of monthly and quarterly data, and costs about 500 rows per daily
  series.
- It never uses the file's modification time. A copy, restore, checkout,
  sync or hand edit resets that time and would hide revisions.
- A file with dates later than today holds forecasts (`AME` reaches two years
  ahead) and is re-read from its first date: each edition can revise the past
  years too. The same goes for a series that brings forecasts to a file
  without any.
- A series that the file does not hold is fetched from the file's first date,
  in a second request with a key for the new series only. It is noticed by its
  rows in the window (or in the `updatedAfter` answer), so a new series that
  ended earlier is missed.
- A file without rows (an empty export: a line break, or a tidy header) counts
  as no file, and a first run ignores `updated_after`.
- Files of 0.4.0 have the level's unit on growth rates; `_without_growth_units`
  clears it in every stored row, so that no series has two units. Where the
  dataflow has the attribute `UNIT`, a stored unit can be the ECB's own, so only
  the series in the answer are corrected.
- `updatedAfter` runs only when the caller passes `updated_after`. Only that
  path sees `Delete` actions, so only it removes rows; a plain re-fetch has
  no `ACTION` column.
- An explicit `start` replaces the look-back.

### Errors

- Errors other than 400 are `application/problem+json`:
  `{"type", "title", "status", "detail", "instance"}`.
  - **404, no series matched:** a valid flow with an unknown code, or nothing
    matching. The detail is "No Series was returned for the query:" followed
    by the whole query as XML, which is cut. The client turns this 404 into
    an empty frame.
  - **404, unknown dataflow:** the detail is "No results found." This one is
    raised.
  - **406:** an unsupported representation.
- **400 is an HTML page** from the CDN (myracloud), "Your access has been
  blocked due to security concerns". It covers a wrong number of key
  dimensions, a bad period or a future start (see Periods). Access is not
  actually blocked: the next request works. The client replaces the page with
  a hint. When you get one, check the number of key dimensions first.
- The status-codes page also lists 304 (with `If-Modified-Since`), 500, 501
  (an unimplemented SDMX feature) and 503.
- Limits: none documented (help pages and robots.txt re-read 2026-12-05)
  and none hit. The client keeps to `RATE_LIMIT`, one request per second,
  through a wrapkit `Throttle` keyed on the host; keep every request behind
  it. A wildcard over 44 monthly EXR
  series came back in one answer; there is no paging.
- The help pages at `data.ecb.europa.eu/help/api/...` answered one fetch
  with a 503 and the next with a 200.

Keep live exploration small and polite: a few filtered requests
(`lastNObservations`, narrow keys), one at a time.

## Conventions

- **Docstrings**: Google style with typed `Args:` / `Returns:` / `Raises:`;
  `interrogate` and the ruff `D`/`DOC` rules enforce this.
- **Typing**: `mypy --strict` and `ty` must pass; annotate everything.
- **Exceptions**: assign the message to a `msg` variable, then `raise` (ruff `EM`).
- **HTTP**: every request goes through the single `EcbClient._request` choke
  point. It calls `BaseClient._send`, which waits on the throttle, retries
  (429, 5xx and dropped connections) and runs `EcbClient._check`: every HTTP
  error but the "no series" 404 becomes a short `RuntimeError`. `_request`
  then reads that 404 (`missing_ok`) and decodes the body as UTF-8 itself
  (`response_encoding = None`). The base class adds the User-Agent only when
  the session has none or requests' stock one (`force_user_agent = False`),
  so a caller's session keeps its own; the client's own session carries it.
  No `cache_dir` is passed, so `BaseClient`'s cache stays off. Tests mock that method (or put a
  fake session underneath); never hit the network in the default test run.
- **XML**: structure messages are parsed with the standard library
  (`_xml`); the ignore comments there explain why that is safe.
- **No caching**: the client never stores API answers on disk (provider terms
  restrict storing their content); do not add a response cache back. The only
  memos are in-memory, per client: the dataflow list and structure messages.
- **Imports**: this package never imports fire directly; wrapkit's CLI helpers
  import it lazily.

## Tests

- Feed the fake service in `tests/fakes.py` (`FakeEcb.request`, which
  routes paths to fixtures, answers `updatedAfter` with the delta fixture
  and treats unknown data paths as "no series"; it ignores `startPeriod`, so
  assert on the parameters sent) by monkeypatching
  `EcbClient._request` (the `client` fixture), or pass a `FakeSession`.
- `tests/conftest.py` loads `wrapkit.testing` (`pytest_plugins`); its autouse
  `sleeps` fixture turns on `wrapkit_sleeps` (sleeps recorded, not slept; the
  clock moves only by them) and `wrapkit_fresh_throttles` (fresh throttle
  state); `cli_logger_fixture` undoes any CLI logging setup after each test.
- New fixtures: never trim or edit a live answer (the ECB's usage policy
  asks that statistics and metadata be kept unchanged). Add the answer's
  layout to `tests/fixtures/make_synthetic.py` with made-up values, run it,
  and list the file in `tests/fixtures/NOTICE.md`. Keep them small.
- CLI tests drive fire directly: `fire.Fire(cli._Cli, command=[...])`; they
  patch `pyecb.cli.EcbClient`.
- Add tests for every new behavior; keep coverage healthy.

## Citation and data terms

Keep `CITATION.cff` and the README citation in step with each release (the
author e-mail is the GitHub no-reply address), and keep the README "Data and
terms" section true: the MIT License covers the code only, the ECB's usage
policy and credit line are stated and the statistics are kept unchanged, and
nothing that the ECB's terms forbid redistributing is committed or shipped in the
package.

## Writing for human readers

- Code comments, docstrings, docs, changelog entries, commit messages and PR
  descriptions are read later by someone who was not in the session that
  produced them. Write them for that reader.
- Base public text on the final code and on facts you checked. Lead with the
  behaviour a user sees, or the problem being fixed, then the implementation.
  Spell functions, files and parameters exactly as the code does.
- Leave out discarded approaches, intermediate edits, the tools and local
  commands used, branch or draft status and the session's history, unless the
  reader needs them to follow the change.
- A PR description says what changed and why. It does not list the checks CI
  runs; it does mention what CI cannot show, such as a run against the live
  API or a decision about the source's data terms.
- Keep existing comments that are still useful; change them only when the
  change makes them wrong.
- Before finishing, reread each text you changed as a reader without the
  session's context.

## Code review

- Review thoroughly: report bugs, regressions, missing or weak tests, unclear
  code, needless complexity and departures from this guide.
- Number the findings and order them from most to least severe. Cite the file
  and line for each, and say whether it blocks the merge.
- Review the change itself: leave pre-existing problems in code it does not
  touch out of it, and do not hold human authors to rules meant only for
  agents (committing as the repo owner, for example).

## Git and releases

- Work on a branch (`feature/…`, `fix/…`, `chore/…`), open a PR, and squash-merge
  once CI is green.
- **Commit as the repo owner.** Do not skip hooks or bypass signing.
- **Releasing** (SemVer):
  1. Move the `[Unreleased]` changelog items under a new version.
  2. Bump the version in `pyproject.toml`, `src/pyecb/__init__.py`,
     `CITATION.cff`, the README citation and `uv.lock` (`uv lock`).
  3. Commit, push and wait for CI.
  4. Run `git tag -a vX.Y.Z` and `gh release create vX.Y.Z`.
- Publishing: a published GitHub release runs
  `.github/workflows/publish.yml` (`uv build` + `uv publish` via PyPI Trusted
  Publishing, no token), after checking that the tag, `pyproject.toml`,
  `CITATION.cff` and `__version__` agree. It can also be run by hand. The PyPI
  distribution is `pyecb-client`; wrapkit comes from PyPI. A Trusted Publisher and the
  `pypi` environment must exist before the first release.
