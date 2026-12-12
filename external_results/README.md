# External evidence registry

This directory intentionally contains no accepted result yet. A submission counts as independent
only after it arrives through a pull request from an externally identifiable evaluator, passes the
cryptographic/statistical workflow, and receives a public identity/conflict-of-interest review.

Each evaluation uses one subdirectory containing:

- `manifest.json`
- `public-package.json`
- `frozen-predictions.json`
- `reveal-key.txt`
- `score.json`
- `attestation.json`

Keep evidence pull requests data-only. Add all six files as ordinary, non-executable files under a
new `external_results/<slug>/` directory. A slug begins with a lowercase ASCII letter or digit and
uses up to 64 lowercase ASCII letters, digits, and hyphens. A pull request can add at most eight
submissions, with a limit of 8 MiB per file and 32 MiB across all files.

For an open evidence pull request targeting the default branch, a maintainer runs
`external-evidence` from the default branch in GitHub Actions and supplies the pull request number.
The workflow reads the files from the resolved pull request head and scores them in an isolated
directory using the trusted base checkout. Its log records both commit IDs. It checks that the
tested commit is an ancestor of the base and that the audit implementation is unchanged between
those revisions.
Technical CI success reports
`PENDING_IDENTITY_AND_CONFLICT_REVIEW`; repository maintainers must verify the evaluator's public
identity, external challenge-repository history, and conflict declaration before accepting the PR.
