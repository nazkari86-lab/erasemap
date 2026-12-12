# EraSeMap bilingual scientific paper

This directory contains two synchronized, submission-ready manuscripts:

- `EraSeMap_scientific_paper_EN.docx` and `.pdf` — English version;
- `EraSeMap_scientific_paper_RU.docx` and `.pdf` — Russian version;
- matching `.md` files — auditable source text;
- `build_papers.py` — deterministic DOCX and figure builder;
- `assets/` — the four generated bilingual figures.

The manuscripts describe one public algorithm, EraSeMap, as three stages (FIND, ERASE, PROVE).
PCUG, GhostGraph, CDC, RSE, and MSC are internal reproducibility labels. The synchronized results
figure compares the unified algorithm's relevant stage with
non-EraSeMap baselines without pooling incompatible experiments into one score.

Both papers use A4 pages, the same research question, synchronized falsifiable hypotheses, the same compact
mathematical model, the same experiment results, and the same limitation boundary. The public title
page contains the verified author, school, class, and supervisor metadata. Private identifiers and
contact details are intentionally excluded.

## Rebuild

Run with the bundled workspace Python containing `python-docx` and Pillow:

```bash
python competition/paper/build_papers.py
```

Convert the DOCX files to PDF with LibreOffice or use the document rendering tool described by the
repository environment. The contents are generated from the manuscript headings. LibreOffice resolves
their page references on export. To prefill the same numbers in a DOCX for distribution, call
`build_from_markdown` with `toc_pages` in the order of the main headings in the rendered PDF, excluding
the contents heading. The committed PDFs were rendered from the committed DOCX files and visually
checked page by page.

## Claim boundary

The paper reports project-authored mechanism evidence, formal Lean results, local real-process
measurements, preregistered sequential-release and temporal results, bounded hidden-path discovery,
and the preregistered 60-case transfer study on digest-pinned stock Keycloak, MLflow, and Qdrant
services as separate evidence layers. The transfer results distinguish confirmed incomplete cases,
insufficient coverage, and confirmed completion. The recovery experiments on published Twitter
trace metadata and a GDPRbench workload subset use project-authored adapters and local runs. The
transfer layer uses public Olivetti vectors but
project-authored identities, mappings, faults, and execution. It does not claim certified privacy,
arbitrary unknown-topology coverage, a completed independently authored hidden challenge, or a production
FaceID/eGov/government deployment.
