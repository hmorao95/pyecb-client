# CLAUDE.md

This project's agent instructions live in [AGENTS.md](AGENTS.md). Read and follow
them.

@AGENTS.md

Key reminders for this repo:

- Run the full quality gate before committing (see AGENTS.md).
- Branch, open a PR, squash-merge when CI is green.
- Commit as the repository owner.
- Be polite to the ECB Data Portal: small, filtered, sequential requests
  (narrow keys, `lastNObservations`); the test suite never touches the network.
- A malformed query comes back as HTTP 400 with an HTML "access blocked" page;
  it is not a ban. Check the number of key dimensions first.
- Releases bump the version in `pyproject.toml`, `CITATION.cff`, the README
  citation and `uv.lock` together; publishing a GitHub release uploads to
  PyPI (`publish.yml`).
- Citation and data terms: keep `CITATION.cff`, the README citation and the README
  "Data and terms" section up to date; commit or ship nothing that ECB's terms forbid redistributing.
