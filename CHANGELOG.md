# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com),
and this project adheres to [Semantic Versioning](https://semver.org).

## [Unreleased]

## [0.5.0] - 2026-12-26

### Fixed

- `update_csv` fetches a series that is new to the file from the file's first
  date. Since 0.1.0 it got the look-back window only (two years by default),
  without a warning: a country or an area that the ECB adds under a key with a
  wildcard, or a code added to the key. With `updated_after` it got only the
  latest changes. This takes one more request, on the run in which the series
  appears. With a `start` of your own, the start is kept and a warning names
  the series it cuts. A new series that ended before the look-back window is
  still not noticed.

  **Files to complete:** files kept with a wildcard, or whose key has grown,
  and updated without `start`. Rows missed by an earlier version are not added
  on their own, as the file already holds the series: run `update_csv` once with
  the file's first date as `start`.
- `update_csv` re-reads the whole file when it holds forecasts (dates later than
  today). Since 0.1.0 the two years were counted back from the last forecast, so
  in AMECO (`AME`), which reaches two years ahead, no completed year was read
  again and old values stayed next to new forecasts. It stays one request.

  **Files to fetch again:** none by hand. The next `update_csv` without `start`
  reads an `AME` file in full. A file always updated with a `start` of your own
  needs one run with the file's first date as `start`.
- The look-back of `update_csv` goes back by calendar years: every 365 days are
  one. Since 0.1.0 it started one day late when it crossed a 29 February, and
  the ECB leaves out a period that starts before the day asked for. For annual
  data that end in 2025 the request started on 2 January 2023, and the year 2023
  was not read again; for quarterly and monthly data it was the oldest quarter or
  month of the two years.

  **Files to repair:** the next `update_csv` reads the year 2023 again in an
  annual file that still ends in 2025. In other files updated across a 29
  February one period can lack a revision: run `update_csv` once with an earlier
  `start`, such as `start="2022"`.
- `update_csv` with `updated_after` writes the full extract when the file does
  not exist yet, as documented. Since 0.1.0 it wrote only the changes after that
  time, and later runs added no more than two years.

  **Files to complete:** any CSV first created by a call with `updated_after`
  (`--updated-after`): run `update_csv` once with `start` at the beginning of the
  data, or delete the file and fetch it again.
- In the tidy shape, growth rates and contributions to growth no longer have the
  unit of the level they are computed from. Version 0.4.0 gave the growth of
  GDP the unit `EUR tens`, that of employment `PS` (persons) and that of house
  prices `IX` (index), in dataflows without `UNIT` such as `MNA` and `RESR`.
  Their `unit` is `<NA>` again, as before 0.4.0: the ECB's answer does not say
  per cent. The values were right, and so are the units of levels, averages,
  cumulated sums and differences.

  **Files with the wrong unit:** tidy files of growth rates written or updated
  with 0.4.0. The next `update_csv` clears the unit in every stored row, and
  returns those rows as revised. Fetch other saved files again.
- `series`, `series_info`, `update_csv`, the writers and `info` work for every
  series of a dataflow with three dimensions, such as `EST` (the euro short-term
  rate). They failed with HTTP 404, as the key of two dots was read as a step to
  the parent folder.
- A `start` in the future is asked for. It returned an empty frame without a
  request, although `AME` holds forecasts for the next years. An empty frame
  still comes back when the ECB rejects such a start (HTTP 400).

  **Files to fetch again:** extracts of `AME` made with a `start` in the future
  are empty.
- A CSV without rows, as an export without observations leaves it, counts as no
  file in `update_csv` and `new_observations`. They stopped with
  `EmptyDataError`, or with `SchemaChangeError` for a tidy one.
- `updated_after` reads a year given as a number (`2025`) as that year; it was
  read as 1 January 1970, which asks for every change. A day that can be read
  two ways, such as `01/11/2026` (read as 11 January, while `30/11/2026` was 30
  November), raises a `ValueError`, and so does any other number. If such a day
  was read as a later one than you meant (`05/01/2026` as 1 May), the file
  missed changes: update it once more with the date written year first.
- `--dims` with a dimension named twice (`CURRENCY=USD;CURRENCY=JPY`) is an
  error. Only the last code was asked for; the form for several is
  `CURRENCY=USD+JPY`.

  **Files to fetch again:** files made with such a command lack the other codes.

### Changed

- The development lock file moves to wrapkit 0.11.8. The supported range is the
  same (`wrapkit>=0.11,<0.12`).

## [0.4.0] - 2026-12-24

### Fixed

- `series(..., tidy=True)` gave `<NA>` as `unit` for dataflows whose unit is
  the dimension `UNIT_MEASURE`, such as the balance of payments (`BPS`) and the
  national accounts (`MNA`), so nothing said that the values are in millions.
  The unit is now that code with the multiplier: `EUR millions`. Values are
  unchanged. With `attributes=False` the ECB leaves out the multiplier and the
  unit stays `<NA>`. The CLI prints `unit_measure` next to `unit_mult`.
- What this does to a tidy CSV of such a dataflow kept with `update_csv`: the
  next update gives a unit to the rows of its look-back window (two years by
  default) and returns them all as revised, while older rows keep an empty
  `unit`. To fill the whole file, run `update_csv` once with `start` at or
  before the first stored date.

### Changed

- `update_csv` now runs on wrapkit's shared update,
  `wrapkit.incremental.update_frame`, instead of chaining its steps here. What
  it adds, keeps, removes and returns is unchanged, and so are the look-back
  window, the CLI's status line and, with `updated_after`, the removal of the
  observations the ECB reports as deleted (done on the stored file before the
  update), but:
  - the first run's file is now sorted by the key (series key and date; in the
    tidy shape the dimensions and date), as later runs already were (it used
    to keep the fetch order);
  - a stored file with other columns raises
    `wrapkit.incremental.SchemaChangeError` instead of being merged into a
    mixed file; a file of the other shape keeps its error naming the missing
    `obs_value` or `value` column.
- Require wrapkit 0.11 (`wrapkit>=0.11,<0.12`). Nothing changes for users of this package: 0.11 adds a shared update engine (`wrapkit.incremental.update_frame`) that a later release may use.
- Require wrapkit 0.10 (`wrapkit>=0.10,<0.11`). `EcbClient` subclasses
  `BaseClient`, so every answer is now recorded with its time and hashes and
  the client can record and replay snapshots. Files it writes through
  `wrapkit.io.write_frame` are now the same bytes on every run and operating
  system (CSV with `\n` line endings).
- Require wrapkit 0.9 (`wrapkit>=0.9,<0.10`).
- Require wrapkit 0.8 (`wrapkit>=0.8,<0.9`).
- `EcbClient` is built on wrapkit's `BaseClient` (`wrapkit.client`), which
  now provides the session handling, the User-Agent, the timeout, the
  retries and the throttle. The ECB's error handling is the `_check` hook;
  the "no series" 404 is still read by `_request` (`missing_ok`). No cache
  folder is passed, so nothing is stored on disk. The constructor, methods,
  return values, exceptions and their messages, the limit, `repr` and the
  CLI are unchanged. Small differences:
  - `EcbClient` can be used as a context manager and has `close()`, which
    closes a session the client created; `session` is now a read-only
    property, and the client gains `base_url`, `user_agent` and `retries`
    attributes;
  - a caller's session that still has requests' stock User-Agent
    (`python-requests/...`) now sends the client's instead; a session with
    its own User-Agent keeps it, as before;
  - the User-Agent names the installed version (`pyecb-client/0.3.1`, was
    `pyecb-client/0.1`);
  - a connection error is re-raised as the same `requests` exception type,
    without the original chained to it.
- Require wrapkit 0.7 (`wrapkit>=0.7,<0.8`).
- Require wrapkit 0.6 (`wrapkit>=0.6,<0.7`), whose `write_frame`
  refuses Excel output to a `.xls` name instead of writing an `.xlsx`
  workbook under it.
- Every import carries a comment on what the module uses it for, and every
  docstring summary starts with "This module", "This class", "This method"
  or "This function".
- `tests/fixtures/NOTICE.md` now says that commits from 2026-11-03 to
  2026-12-05 and the v0.1.0 to v0.1.4 release archives held real ECB
  answers cut to a few rows, and credits the ECB (and Eurostat for HICP) as
  their source.

## [0.3.1] - 2026-12-14

### Security

- Requires wrapkit 0.5 (was 0.4.0 or later), which carries wrapkit 0.4.1's
  security fixes. Excel output stored text starting with `=` from the API as a
  live formula, which ran when the file was opened; it is now stored as text.
  A key logged by a child logger reached the console and `--log-file`
  unmasked. An unexpected CLI error printed its traceback, with any key in a
  URL, in clear; it is now masked and exits 1.

## [0.3.0] - 2026-12-12

### Changed

- Code moved to the standard wrapper layout: `core.py` is split into `client.py` (`EcbClient` and the limit), `exceptions.py` (wrapkit's `RateLimitError`), `keys.py` (dataflows, `KeySpec`, `build_key`), `periods.py` (`parse_period`), `structure.py` (structure messages), `frames.py` (the long, wide and tidy shapes), `incremental.py` (`update_csv` helpers) and `cli.py` (the Fire CLI). The console script now targets `pyecb.cli:cli`, and `pyecb.__version__` gives the version. Public imports from `pyecb` and the `pyecb-client` command are unchanged.
- Maintenance: pre-commit hooks are pinned to commit SHAs and also check
  `pyproject.toml`, `uv.lock` and the GitHub workflows; `.editorconfig`, a
  pull-request template and "Writing for human readers" and "Code review"
  sections in `AGENTS.md` are added. No change to the package.

### Removed

- The `pyecb.core` module, whose code moved to the modules listed
  above. It was never documented; import from `pyecb` instead.

### Security

- GitHub Actions are pinned to commit SHAs, checkouts no longer keep the
  token, workflows get a read-only token by default (the Pages deploy job
  alone can write), and Dependabot waits seven days before proposing a
  new release.

## [0.2.0] - 2026-12-06

### Added

- A "Data and terms" section in the README (replacing "Data source &
  license"): the MIT License covers the code only; the ECB's usage policy
  governs the data (quote the source, keep the statistics unchanged,
  third-party data excluded). `tests/fixtures/NOTICE.md` states the
  fixtures' source and terms.

### Changed

- Renamed to `pyecb-client` (was `ecb-api`): the PyPI distribution, the repository, the console command. The import package stays `pyecb`.
- Published to PyPI as `pyecb-client`; wrapkit now comes from PyPI
  (`wrapkit>=0.4,<0.5`).
- **Breaking:** Python 3.12 is now the minimum supported version (3.10
  reached end of life in October 2026); 3.10 and 3.11 users keep the last
  release that supports them. CI runs on 3.12.
- Lock refreshed; soupsieve 4.x (security fixes).
- Test fixtures: the shortened ECB answers (every `csvdata` answer, the
  dataflow list and the two EXR structure messages) are replaced by
  synthetic files of the same layout with made-up values, titles and names,
  written by `tests/fixtures/make_synthetic.py`. The two 404 error answers
  stay, whole. `tests/fixtures/NOTICE.md` says which is which. Tests that
  checked a value or name of a replaced file now check the synthetic one.

- Requests now keep to `RATE_LIMIT`, one per second (the ECB publishes no
  limit). The default `requests_per_second` drops from 2 to 1.
- `requests_per_second=None` (or `0`) now means one per second; it used to
  turn the throttle off. A faster rate raises `RateLimitError` when the
  client is built.
- All clients in one process now share one request budget.

### Added

- `RATE_LIMIT` and `RateLimitError` are exported from `pyecb`, and the README
  has a "Request limits" section.

### Removed

- **Breaking:** the on-disk response cache is gone. Provider terms restrict
  storing their content, so the wrapper no longer keeps API answers on disk
  by itself. Removed: the `cache_dir` and `cache_ttl_hours` arguments of
  `EcbClient` (and its `cache_dir` attribute; `repr()` now shows the timeout)
  and the `DEFAULT_CACHE_DIR` constant (no longer exported from `pyecb`).
  Every call now goes to the service; a repeat of the same request is sent
  again. The one-request-per-second limit (`RATE_LIMIT`, enforced by the
  shared throttle) still applies to every request, so repeated calls now take
  longer. The dataflow list and structure messages are still remembered in
  memory for the life of a client. Old cache folders (by default
  `~/.cache/pyecb`) are no longer read and can be deleted by hand.

## [0.1.4] - 2026-12-01

### Fixed

- wrapkit is now pinned at
  [v0.2.10](https://github.com/hmorao95/wrapkit/releases/tag/v0.2.10) (was
  v0.2.9): a cached answer whose file time is ahead of the clock is now
  fetched again instead of being served as fresh.
- A dimension value that is not text, such as the int `5` or a numpy integer,
  is now one code in a key; it used to crash with "'int' object is not
  iterable".
- `first_n` and `last_n` accept numpy integers, not only `int`.
- `new_observations()` now refuses an existing extract in the other shape
  (long versus tidy) with the same message as `update_csv()`, instead of
  failing with a `KeyError`.
- The CLI exits with a one-line `Error: ...` and code 1, not a traceback, when
  the output folder does not exist or an argument has the wrong type (such as
  `--lookback-days a`, which now says it needs a whole number of days).

## [0.1.3] - 2026-11-18

### Fixed

- On Windows, a clone whose path has non-ASCII characters (such as
  `C:\Users\João\...`) left `pyecb` unimportable when `uv sync` built the
  environment on Python 3.10 or 3.11, which read the editable install's `.pth`
  file in the ANSI code page. The development environment now defaults to
  Python 3.12 (`.python-version`), which reads it as UTF-8. CI still runs the
  checks on 3.10. The README gives workarounds for 3.10 and 3.11.

### Security

- wrapkit is now pinned at
  [v0.2.9](https://github.com/hmorao95/wrapkit/releases/tag/v0.2.9) (was
  v0.2.6), which brings these fixes:
  - Cache entries are written through a temp file created exclusively under a
    random name, owner-only on POSIX. Another account that can write the
    cache directory can no longer redirect the write to another file. An
    entry that is not a regular file is ignored.
  - Also from v0.2.8:
    - A failed TLS certificate check now fails at once. It used to be retried
      four times, about 15 s of waiting, before the same error.
    - A cache lifetime of 0 now always refetches. An entry written a moment
      earlier could still be served when its file time was a hair ahead of
      the clock.
    - `--out ./data.csv` now writes to the current directory, as a path with
      a folder should; it used to land in `outputs/data.csv`.

  v0.2.9's key-masking fixes change nothing here: the ECB Data Portal needs
  no key.

## [0.1.2] - 2026-11-04

### Fixed

- A start that falls inside the end's period, such as `start="2024-07",
  end="2024"` or `start="2024-06-15", end="2024-06"`, was rejected with
  "start ... is after end". The end now covers its whole period, as the
  ECB's `endPeriod` does, so these ranges are fetched. A start after the
  last day of the end's period is still rejected.
- wrapkit is now pinned at v0.2.6 (was v0.2.2), which brings these fixes:
  - Codes such as `"NA"` (Namibia) stay text when the stored CSV is read back;
    they used to turn blank, so those rows were re-added as duplicates.
  - Stored numbers read back exactly, so on pandas before 3.1 unchanged values
    no longer count as revisions and rewrite the file on every run.
  - Comparing a column that goes between missing and a value no longer crashes
    the update.
  - A numeric key matches whether it reads `110` or `110.0`, so a revised row
    replaces the stored one instead of being added next to it.
  - A cache entry left half-written by a crash is fetched again instead of
    raising.

## [0.1.1] - 2026-11-03

### Changed

- `.gitignore` now also ignores LaTeX build files (`*.aux`, `*.log`,
  `*.synctex.gz`, `*.fdb_latexmk` and the like) and Jupyter checkpoints
  (`.ipynb_checkpoints/`). No change to the package.

## [0.1.0] - 2026-11-03

### Added

- `EcbClient` for the ECB Data Portal's SDMX 2.1 REST API
  (`data-api.ecb.europa.eu/service`, no key): `dataflows` (with search),
  `dimensions` and `codes` from a dataflow's data structure, `build_key`,
  `series`, `series_info`, the `to_csv`/`to_excel`/`to_parquet`/`to_json`
  writers, `new_observations` and `update_csv`.
- Series keys as strings (wildcards, `+` alternatives) or as mappings of
  dimension values (`build_key`, `KeySpec`), upper-cased because the service
  matches codes exactly.
- The typed long frame (key, dimensions, `time_period`, `date` at the period
  start, `obs_value` and every attribute), a wide frame (`wide=True`, one
  column per series) and the tidy shape (`tidy=True`: `date`, the key's
  dimensions, `value`, and `unit` with `UNIT_MULT` folded in); polars output
  (`as_polars=True`, `polars` extra).
- `parse_period` for every frequency's labels (`2024`, `2024-S1`, `2024-Q2`,
  `2024-06`, `2024-W23`, `2024-06-03`); period bounds, `updated_after`,
  `first_n`/`last_n` and `attributes=False` (`detail=dataonly`).
- "No series" answers (HTTP 404) as empty frames; a hint in place of the HTML
  page the service sends for a malformed query (HTTP 400); a start in the
  future short-circuits to an empty frame.
- Incremental CSV updates (long or tidy) that re-fetch a look-back window
  (`lookback_days`, 730 by default, before the earliest of the series' last
  stored dates) and upsert on series key and date (the dimensions and date in
  the tidy shape); with an explicit `updated_after`, an `updatedAfter` delta
  that also removes deleted observations. The file's modification time is
  never used.
- On-disk cache (6 h), client-side throttle, retries with back-off; answers
  decoded as UTF-8.
- python-fire CLI (`ecb-api`) with `dataflows`, `dimensions`, `codes`,
  `build-key`, `series`, `info` and `update-csv`, `--dims` key building,
  `--out` to CSV/Excel/Parquet/JSON, `--log-level` and `--log-file`.
- Shared plumbing from [wrapkit](https://github.com/hmorao95/wrapkit) v0.2.2
  (logging, cache, retries and throttle, tidy and polars helpers,
  incremental upserts, writers, the CLI runner).
- Network-mocked test suite with fixtures trimmed from live answers, one
  opt-in live test, Sphinx docs.

[Unreleased]: https://github.com/hmorao95/pyecb-client/compare/v0.5.0...HEAD
[0.5.0]: https://github.com/hmorao95/pyecb-client/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/hmorao95/pyecb-client/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/hmorao95/pyecb-client/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/hmorao95/pyecb-client/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/hmorao95/pyecb-client/compare/v0.1.4...v0.2.0
[0.1.4]: https://github.com/hmorao95/pyecb-client/compare/v0.1.3...v0.1.4
[0.1.3]: https://github.com/hmorao95/pyecb-client/compare/v0.1.2...v0.1.3
[0.1.2]: https://github.com/hmorao95/pyecb-client/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/hmorao95/pyecb-client/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/hmorao95/pyecb-client/releases/tag/v0.1.0
