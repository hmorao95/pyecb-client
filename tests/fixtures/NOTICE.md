# Test fixtures: source and terms

**Synthetic files.** The `csvdata` answers (`*.csv`) and the structure
messages (`dataflows.xml`, `structure_exr.xml`,
`structure_exr_children.xml`) are made up. They are written by
[`make_synthetic.py`](make_synthetic.py), which reads no ECB answer. They
copy only the layout of the ECB Data Portal's answers (column names, period
labels, quoting, the SDMX 2.1 structure elements); series keys, dimension
and attribute ids and codes are kept as keys. Every observation value,
title, comment and name is made up. They are not ECB statistics.

**ECB error answers, whole.** `error_404.json` and `error_404_flow.json` are
two error answers of the ECB Data Portal web service
(https://data-api.ecb.europa.eu/service), saved in November 2026 and kept
unchanged. They hold no statistics, only the service's "not found" message
for a made-up series key and dataflow. Source: ECB statistics; reused under
the ECB's statistics usage policy
(https://www.ecb.europa.eu/stats/ecb_statistics/governance_and_quality_framework/html/usage_policy.en.html).

The two ECB answers are not covered by the MIT License of the code; the
synthetic files are part of this project and are covered by it.

**Earlier versions.** Commits 9ae2475 (2026-11-03) to f7817c2 (2026-12-05),
and the source archives of the GitHub releases v0.1.0 to v0.1.4, hold real
answers of the ECB Data Portal web service, saved in November 2026: EXR
reference rates, FM key rates, ILM, SAFE, HICP and the structure messages.
The answers were cut to a few rows, and the structure files' code lists to
a few codes; the values in the remaining rows are unchanged. Before
f7817c2 they carried no source credit. Source: ECB statistics; reused under
the ECB's statistics usage policy (link above). The HICP file
(`icp_monthly.csv`) holds data compiled by Eurostat (© European Union,
CC BY 4.0). Commit d2c25c9 replaced all of them with the synthetic files
described above. These versions were never on PyPI, and the ECB and
Eurostat data in them are not covered by the MIT License.
