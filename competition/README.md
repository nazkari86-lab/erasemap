# Competition defense package

## Current Russian materials

[14 slides, speaker notes, research paper and reproducible experiments](defense/README.md)

## Previous submission

`EraSeMap_Impress_RU.odp` and `EraSeMap_RU.pptx` are the previous editable 18-slide Russian
defense. These synchronized copies come from
`outputs/EraSeMap_РКНП/EraSeMap_Защита.{odp,pptx}` and include speaker notes. Keep these copies for reference.

The older `animated/` and `build_organic_presentation.js` generators remain alternative historical
build paths. They do not recreate the archived 18-slide handout and must not be used to overwrite
it. The earlier `npm run build` path is likewise not a rebuild command for the current presentation.

## Other materials

- `paper/` contains synchronized Russian and English paper sources and generated copies. The
  Markdown files are the authoring sources; the PDF and DOCX copies must be synchronized from the
  approved clean paper before distribution.
- `submission/` contains the public submission copies, bilingual abstract, theses, unsigned review
  draft, registration-data draft, and pre-submission checklist. The signed final supervisor review
  is preserved unchanged.
- `Nurlanuly_Dulat_EraSeMap_Submission.zip` is rebuilt from the submission sources and includes a
  checksum manifest. Run the competition-content check before distributing it.
- `../docs/JURY_DEFENSE_RU.md`, `../docs/JURY_DEFENSE_10_MIN_RU.md`, and `../docs/JUDGE_QA_RU.md`
  are the public spoken defense materials.

## Rebuild and release check

After the approved paper and presentation copies have been synchronized, rebuild the submission
archive from the repository root:

```bash
python3 competition/submission/build_submission_archive.py
```

Then scan competition sources, office documents, notes, PDFs, and nested archives from the
workspace root:

```bash
python3 work/alignment/editorial/competition/check.py
```

The check excludes signed final review copies and raw/reporting source logs from modification. The
release boundary remains the declared local experiments; a hidden independent evaluation and
production deployment are not established.
