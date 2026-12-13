# External temporal hidden challenge

This kit lets an external person or organization author RSE transition systems and labels without
revealing the answers before EraSeMap predictions are frozen.

## Four phases

1. The external author creates an authored suite containing public case fields plus `expected`
   labels (`verdict` and optional `minimum_cost`).
2. `seal.py` writes public cases, private answers, and SHA-256 commitments. Publish the public cases
   and commitment manifest; keep `answers.private.json` private.
3. Run EraSeMap on only the public cases. Give the prediction SHA-256 printed by the runner to the evaluator before any answers are revealed.
4. Reveal the original answer file and score it against the commitments.

Start from [`example-author-suite.json`](example-author-suite.json). Author metadata is intentionally
strict: name, organization, stable public identifier, external repository and its frozen commit,
plus an explicit independent-authorship declaration. The example declares `false` and is only a
schema demonstration; duplicating it cannot satisfy the official gate.

```bash
python -m external_temporal_challenge.seal authored-suite.json --output sealed
python -m external_temporal_challenge.runner \
  sealed/public-cases.json --output predictions.json
python -m external_temporal_challenge.score \
  --public sealed/public-cases.json \
  --predictions predictions.json \
  --answers sealed/answers.private.json \
  --manifest sealed/commitment-manifest.json \
  --predictions-sha256 "sha256:REPLACE_WITH_FROZEN_HASH" \
  --protocol external_temporal_challenge/protocol-v1.json \
  --output score.json
```

The competition gate requires at least 120 cases, four externally authored families, at least 100
non-verified cases, zero false `RSE_VERIFIED` decisions, verdict accuracy at least 0.95, and exact
control-cost accuracy at least 0.95 on at least 30 labeled-cost cases, including at least 20 positive
optima. Where a minimum is claimed, the scorer replays the submitted plan, checking permissions and
total cost. For zero cost, an empty plan passes only if replay confirms safety. Missing cost labels
yield no accuracy value. Use a newly sealed answer file with a random nonce and freeze the score
protocol alongside the suite and predictions. The runner refuses a dirty
EraSeMap worktree, records the full tested Git commit, and binds predictions to the exact public-suite bytes.
The official scorer also requires `independently_authored: true`; that declaration still needs
human-verifiable repository history and evaluator identity to count as independent evidence.

The kit is executable readiness, not independent evidence. Independence remains pending until an
identifiable external author actually freezes, reveals, and submits a result against an unchanged
EraSeMap commit.

The post-reveal score includes `diagnostics`. Its verdict matrix uses expected verdicts as rows
and predictions as columns. Each family reports case counts, correct verdicts, false verification,
and correct plans among cases with labeled cost. The mismatch list names each case and separates
verdict errors, false verification, missing and incorrect cost, and plans that failed replay
despite a matching reported cost. Multiple reasons may apply to one case. Cases without a cost
label are excluded from cost scoring. Keep this report with the revealed answers because it
contains case-level labels for disagreements.

## Transferable packet

The `handoff` module packages the same protocol as a three-command handoff. Keep all exchange
directories outside the source checkout. The verifier first records the exact EraSeMap commit.

```sh
python -m external_temporal_challenge.handoff prepare authored.json packet --commit AGREED_COMMIT
python -m external_temporal_challenge.handoff predict packet/public blind-run
python -m external_temporal_challenge.handoff grade packet/public blind-run/predictions.json SAVED_RECEIPT.json packet/private/answers.private.json score.json
```

Send only `packet/public` to the person running EraSeMap. The verifier retains the original
`freeze.json` and records its hash and the manifest hash before predictions. The verifier must
receive and save `receipt.json` before releasing the answers. Use that saved file as
`SAVED_RECEIPT.json` when grading. The tool checks the bytes of cases, manifest, protocol,
predictions and answers. These hashes establish agreement with the recorded files and do not
establish who recorded them or when. Confirm the verifier's identity and the order of the exchange
through the agreed independent channel. Each command uses a new output directory or file.
