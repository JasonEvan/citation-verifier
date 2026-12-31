# citation-verifier

An offline Agent Skill for **one atomic claim and one local paper per audit**. The agent judges meaning; Python indexes evidence and rejects invalid quotes, locations and verdict combinations. No LLM API, network lookup or external database. This is not automatic manuscript extraction or a guarantee of academic correctness.

## Install

From this repository's root (directory name `citation-verifier`), use Python 3.11+ with SQLite FTS5:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install .
```

This installs dependencies; keep the skill directory intact. To register in a harness that follows skill symlinks, e.g. Codex, choose one discovery directory:

```sh
mkdir -p "$HOME/.agents/skills"
ln -s "$PWD" "$HOME/.agents/skills/citation-verifier"
```

For a single project use that project's `.agents/skills` instead. For other harnesses use their skill discovery directory or point the agent to `SKILL.md`. If copying instead of linking, create the virtual environment **after** copying. Never replace an existing installation blindly. In Codex, check `/skills` and invoke `$citation-verifier` with the exact statement, location, reference and local file. A repository-root SKILL.md alone does not register globally.

## Run the synthetic example

From the repository root, in a POSIX shell:

```sh
skill="$PWD"
cv() { "$skill/.venv/bin/python" "$skill/scripts/verify.py" "$@"; }
example="$skill/examples/single-claim"
work=$(mktemp -d)
cv init --workdir "$work" --source "$example/source.txt" \
  --statement 'Accuracy rose from 70% to 82% on 120 classroom images [1].' \
  --claim 'Accuracy rose from 70% to 82% on 120 classroom images.' \
  --location 'Results, paragraph 1' --citation '[1]' \
  --reference 'A. Example (2025). Classroom accuracy pilot. Synthetic Studies, 1, 1–2.' \
  --identity CONFIRMED --access FULL_TEXT
cv search --workdir "$work" --query 'accuracy 82'
cv search --workdir "$work"
cv submit --workdir "$work" --input "$example/assessment.json"
cv validate --workdir "$work"
cv report --workdir "$work"
```

The example is manually annotated, not a model prediction. Expect `SUPPORTED`, passage 3, and two files in `$work/reports`: `audit-result.json` and `audit-report.md`. For real work choose a fresh persistent private directory outside the installation. `status --workdir DIR` resumes inspection. `init` and successful `submit` are write-once; start a new directory for a revised assessment or changed source. Keep the original file at the same path. The database contains full extracted text and absolute paths; do not commit or share it. Reports include local paths too.

## Conventions and limits

- Supply the manuscript statement and location manually; only reference papers are parsed. Use UTF-8 `.txt` or text-based `.pdf`. No OCR, table reconstruction, publisher page labels, DOI resolution, retraction lookup or review orchestration. Inspect the original for layout, attribution and numerical accuracy. Empty PDF pages downgrade access conservatively, including intentional blanks. Unreadable or encrypted files may require a readable local copy.
- `--identity` defaults to `UNCONFIRMED`, `--access` to `PARTIAL_TEXT`; only reviewer-confirmed full text permits a verdict other than `UNVERIFIABLE`. Add `--identifier` if known. Record discrepancies in limitations. No automated check can establish the truth of these attestations.
- SQLite FTS5 ranks any matching tokens; `--phrase` matches a token sequence, not punctuation. Omit `--query` to inspect all blocks in order. `--offset` starts at 0; `--limit` defaults to 8 (max 100). PDF indices and character offsets start at 0; passage IDs and blank-line block numbers start at 1. Block numbers reset on each page. PDF text may be one block per page. The first exact occurrence within a block is anchored. Quote enough context to disambiguate it.
- Follow [the rubric](references/verification-rubric.md). Submit only the assessment object defined in [the schema](schemas/audit-result.schema.json) under `$defs.assessment`, not a whole report. Limit each quote to 600 characters or less if licensing requires. Locations are derived, not supplied. Use exact extracted text, including line breaks. Validation checks against the trusted local SQLite index and verifies the source SHA-256 before submission and reporting. It does not validate semantic relevance, completeness of searches or handwritten manuscript fields. Do not import another party's database.
- Dependencies: pypdf (BSD-3-Clause) for page text, jsonschema (MIT) for portable contracts. CLI and storage use the standard library. Tests use pytest (MIT), ReportLab (BSD) and skills-ref (Apache-2.0).

## Check the skill

```sh
.venv/bin/python -m pip install '.[test]'
.venv/bin/agentskills validate "$PWD"
.venv/bin/python -m pytest -q tests/test_audit.py
```

Tests cover deterministic behavior, not model accuracy. No benchmark or cross-harness compatibility claim is implied.
