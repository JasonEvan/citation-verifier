# citation-verifier

An offline-first Agent Skill for manuscript citation analysis and **one atomic claim against one paper per evidence audit**. Python extracts markers, resolves references, indexes evidence and rejects invalid quotes, locations and verdict combinations. The agent interprets scope and meaning. No LLM API or external database required.

**1.0.0rc6 — release candidate, not stable.** The [benchmark and release decision](#benchmark-and-release-decision) explain why a successful installation does not establish academic accuracy.

## Install

Use Python 3.11+ with SQLite FTS5. The distribution is a skill directory, **not a standalone pip package**. Choose either the ZIP or a source checkout. Dependency installation may require internet access; source retrieval during audits is offline by default.

### ZIP into one project

Download `citation-verifier-1.0.0rc6.zip` and its `.sha256` file from a trusted source. From the target project, with both files in the current directory, verify the checksum before unpacking. A checksum detects corruption, not a malicious distributor. These commands refuse to overwrite an existing skill. Use a fresh directory for upgrades and retain audit workdirs separately.

macOS / Linux:

```sh
(
  set -eu
  file=citation-verifier-1.0.0rc6.zip
  if command -v sha256sum >/dev/null; then sha256sum -c "$file.sha256"; else shasum -a 256 -c "$file.sha256"; fi
  dest=.agents/skills/citation-verifier
  mkdir -p .agents/skills
  mkdir "$dest"
  python3 -m zipfile -e "$file" .agents/skills
  cd "$dest"
  python3 -m venv .venv
  .venv/bin/python -m pip install .
  .venv/bin/python scripts/verify.py --help
)
```

Windows PowerShell (Python launcher; no activation script needed):

```powershell
$file = 'citation-verifier-1.0.0rc6.zip'
$expected = ((Get-Content "$file.sha256" -Raw -ErrorAction Stop) -split '\s+')[0]
if ((Get-FileHash $file -Algorithm SHA256 -ErrorAction Stop).Hash -ne $expected) { throw 'Checksum mismatch' }
$dest = '.agents\skills\citation-verifier'
New-Item -ItemType Directory -Path $dest -ErrorAction Stop | Out-Null
Expand-Archive -LiteralPath $file -DestinationPath '.agents\skills' -ErrorAction Stop
py -3 -m venv "$dest\.venv"
if ($LASTEXITCODE) { throw 'Cannot create environment' }
& "$dest\.venv\Scripts\python.exe" -m pip install $dest
if ($LASTEXITCODE) { throw 'Cannot install dependencies' }
& "$dest\.venv\Scripts\python.exe" "$dest\scripts\verify.py" --help
```

Restart discovery or open a new agent session. Try: “Use citation-verifier to inventory `manuscript.pdf` offline; save the audit in `audit/`.” If not discovered, point the agent at `.agents/skills/citation-verifier/SKILL.md`. On platforms without secure directory-relative file operations, the optional parsed-source cache is disabled; pair databases still persist.

### Source checkout

From the repository root (directory name `citation-verifier`):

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

### Portability and architecture

Project `.agents/skills/citation-verifier` symlink discovery was confirmed in OMP 19.9.0 and Codex CLI 0.160.1. OpenCode 2.4.3 loaded the project-local copy via its skill tool during a real `run` even though a standalone listing had been empty. If discovery fails, ask the agent to read the absolute `SKILL.md` path and use the installation's interpreter. Discovery alone does not demonstrate reviewer performance.

`SKILL.md` routes to task-specific references. The agent owns scope, decomposition, identity and access attestations, semantic judgments and reconciliation. The local Python CLI owns extraction, optional network resolution, evidence indexing, literal anchors, risk checks, checkpointing and report validation. A manuscript inventory links isolated pair databases and blind review packets. Cache reuse is limited to source data, never verdicts. The benchmark is separate from the runtime and never supplies labels to the reviewer.

## Resume a manuscript audit

Example request: “Use citation-verifier to audit every citation in manuscript.pdf against the local files in papers/. Work offline, keep the originals unchanged and save the audit in audit/. Return the Markdown and JSON reports with evidence, limitations and proposed edits.” Identify any supplied complete study texts versus abstracts. In a new session on the same machine, ask the agent to continue the existing audit in that directory. Keep the original paths intact.

The inventory tracks each `init-claim` or `batch` pair. Use `next` to resume, `batch` for bounded preparation after checking the selected sources, and `report` on that inventory to export Markdown and [structured JSON](schemas/manuscript-report.schema.json). See [batch, checkpoint and recovery commands](references/batch.md). No background process, hosted model or vector database is required. **Upgrade:** pre-0.6 pair workdirs are not registered. The new review policy invalidates older tracked pairs; retain historical reports and recheck stale items with fresh attestations and `batch --retry`. Standalone `init` remains independent.

## Finalize and clean up

The skill calls `finalize` at delivery; this is **not** a background deletion service. `report` remains a resumable progress snapshot. If running the CLI directly, use the `cv` shell function below and the same top-level directory used with `extract` or standalone `init`:

```sh
cv finalize --workdir "$work" --dry-run
cv finalize --workdir "$work"
```

Choose one mode **before** delivery:

| `--retention` | What remains |
|---|---|
| `results-only` (default) | Validated final results in `reports/`. No further resume. |
| `keep-sources` | Results plus skill-downloaded PDFs in `.workspace/papers/`. No further resume. |
| `keep-all` | Results and full audit state for later inspection or resume. |

Use `--dry-run` to preview eligible files without exporting or deleting. The CLI rejects pending mappings, missing assessments, stale pairs, unresolved review disagreements and missing required synthesis. Explicit omissions, unavailable texts recorded by resolution and documented human escalations can be terminal without making the manuscript `COMPLETE`. The final JSON records retention, UTC time and skill version. A removed source path is null; use its SHA-256, DOI and acquisition URL to locate and check the original. Keep source copies separately when reproducibility matters.

New audits isolate SQLite, extraction caches, internal pairs, review packets and renderings in `.workspace/`. Prefer `batch`; for a manual pair use `--workdir "$work/.workspace/pairs/unique-name"`. Omit `--output` for managed review packets; use the returned `packet` path. For agent-generated inputs send the contents to `cv scratch --workdir "$work" --name decisions.json` on stdin and use the returned `path`. Files created independently, including arbitrary JSON or scripts, are **not** automatically owned. Keep user inputs outside `.workspace/`. External pair and packet directories, original manuscripts and papers, installations and harness logs are not cleanup targets.

Use one private trusted workdir per audit. CLI operations serialize access; do not edit internal files, move the workspace or open untrusted databases or registries. Cleanup checks registered identities and content before deletion. It leaves unknown or changed files with warnings. This is ordinary deletion, not secure erasure. After an interruption, rerun `finalize` with the same retention; never recursively delete an audit directory. Legacy audits with `audit.sqlite3` directly under the workdir are retained and their delivery goes into a fresh `final-*/reports/` directory. Recheck stale pairs when policy or parser fingerprints change.

## Citation Evidence Matrix

Use `cv report --workdir "$work"` for a preview or `cv finalize --workdir "$work"` for delivery on the **manuscript inventory**, not an individual pair. Retained inventories can regenerate reports without resubmitting assessments. See the [two-claim example](examples/manuscript-audit/matrix.md).

- `reports/manuscript-report.md` puts a comparison table between the summary and claim details. Read the exact manuscript wording alongside numbered source excerpts, their locations, the pair verdict and explanation.
- `reports/manuscript-result.json` uses [manuscript schema 1.1](schemas/manuscript-report.schema.json). The new `citation_matrix` array includes the atomic claim, occurrence, reference, original anchors, suggested revision and review flag. The existing `claims` section retains collective verdicts and provisional readings separately.
- `reports/citation-matrix.csv` is UTF-8 with a BOM. Import as text to preserve identifiers. Spreadsheet exports prefix formula-like strings with an apostrophe and display forbidden XML controls as escapes. Use JSON for verbatim data.
- `reports/citation-matrix.xlsx` is generated automatically when `openpyxl` is installed. From the skill root run `.venv/bin/python -m pip install '.[spreadsheet]'` (Windows: `& .\.venv\Scripts\python.exe -m pip install '.[spreadsheet]'`). Filter by status or review flag. If Excel's limits would truncate a value, use the CSV and JSON instead. Only paths returned by the latest successful `report` are current.

One row represents **one occurrence × one mapped atomic claim × one associated reference**. Repeated citations remain separate. Row counts are not claim or citation counts. Unmapped candidates, including pending or skipped ones, get one row without a guessed reference. Only `NOT_CITATION` is excluded. Sentence boundaries are heuristic; `scope: context` means inspect the larger excerpt. The original extracted block and marker offsets stay in `occurrences`. A page break may be represented by a newline and a page range. PDF evidence indices are zero-based, not printed page numbers. Visual notes are interpretations, not quotations.

`VALID` means `SUPPORTED` for this pair only, subject to `human_review`. `PARTIALLY VALID` and `OVERGENERALIZED` flag scope problems. `INVALID` means `UNSUPPORTED`, `CONTRADICTED` or `MISATTRIBUTED`; check the exact verdict and reason. It does not mean the paper is fabricated. `UNVERIFIABLE` includes blocked access, `AMBIGUOUS` includes unclear scope, and `NOT AUDITED` includes pending, stale or skipped work. A null `verdict` means no final assessment, regardless of the display label. No provisional quotes are used to fill gaps. Check the separate reference issues and overall synthesis before revising the manuscript.

## Inventory a manuscript

Candidate counts include pending markers. Citation occurrence counts include only reviewed dispositions other than `NOT_CITATION`. Re-extract older manuscripts with grouped author-year citations or prose after a LaTeX bibliography: a new parser cannot recover missing targets from old snapshots. Check every listed year when mapping groups.

From the repository root, with the dependencies installed:

```sh
skill="$PWD"
cv() { "$skill/.venv/bin/python" "$skill/scripts/verify.py" "$@"; }
work=$(mktemp -d)
demo="$skill/examples/manuscript-audit"
cv extract --workdir "$work" --manuscript "$demo/manuscript.md"
cv inventory --workdir "$work"
cv claims --workdir "$work" --input "$demo/claims.json"
cv validate --workdir "$work"
cv resolve --workdir "$work" --papers "$skill/examples/single-claim" --offline
cv init-claim --inventory "$work" --workdir "$work/.workspace/pairs/example" \
  --occurrence-id CIT-001 --claim-id CLM-002 --reference-id REF-001 \
  --identity CONFIRMED --access FULL_TEXT
cv search --workdir "$work/.workspace/pairs/example" --query 'accuracy'
cv submit --workdir "$work/.workspace/pairs/example" --input "$skill/examples/single-claim/assessment.json"
cv review-packet --workdir "$work/.workspace/pairs/example" --output "$work/.workspace/reviews/second"
cv search --workdir "$work/.workspace/reviews/second"
cv submit --workdir "$work/.workspace/reviews/second" --input "$skill/examples/single-claim/second-reading.json"
cv review --workdir "$work/.workspace/pairs/example" --packet "$work/.workspace/reviews/second" --mode NON_ISOLATED
cv report --workdir "$work/.workspace/pairs/example"
cv next --workdir "$work" --limit 2
cv report --workdir "$work"   # INCOMPLETE, not a second copy of the pair report
```

One marker, two claims, one cited reference. Only the second claim has an evidence report. Use `inventory --workdir DIR` to export JSON on stdout; narrow with `--section occurrences|references|blocks`, `--limit` and `--offset`. Use `status` for counts. See [manuscript analysis](references/manuscript-analysis.md) for missed citations, ambiguous scope, incremental decisions and validation.

Manuscripts: UTF-8 TXT, Markdown, LaTeX, DOCX and text PDF. Supply `--bib references.bib` explicitly; includes and macros are never executed. Recognizes common IEEE numeric groups/ranges, Vancouver parentheses/superscripts, APA/Harvard author-year and LaTeX citation commands. These are patterns, not proof of a style. Author-year matching uses first surname and year. Check multi-line entries, initials, PDF line wrapping, DOCX automatic numbering, footnotes, code/verbatim and figures manually. Blank PDF pages stop extraction. Manuscript and BibTeX hashes are checked on reuse. Inventories retain extracted text; store privately.

## Resolve references

After `extract`, run `cv resolve --workdir "$work" --papers ./papers --offline`. The command saves per-reference matches, conflicts, duplicate IDs, publication versions, source hashes and provider observations. Use `cv inventory --workdir "$work" --section references` to inspect them. Specify `--reference-id REF-001` for one item.

Optional network access, only with permission:

```sh
cv resolve --workdir "$work" --papers ./papers --online --download --reference-id REF-001
```

`--online` enables [Crossref](https://www.crossref.org/documentation/retrieve-metadata/rest-api/) and [OpenAlex](https://developers.openalex.org/) metadata lookup. Set `OPENALEX_API_KEY` in the environment for OpenAlex; Crossref works independently. `--download` permits explicitly open-access PDFs when no suitable local paper was found. Use `--refresh` to renew cached observations. Network defaults: HTTPS only, 20 seconds per request, 4 MiB per registry response, 50 MiB per paper. Re-supply the local directory on every resolution run. See [resolution policy and limitations](references/reference-resolution.md) for identity checks, privacy, notices, cache and failure handling.

## Run the single-claim synthetic example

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
cv review-packet --workdir "$work" --output "$work/.workspace/reviews/second"
cv search --workdir "$work/.workspace/reviews/second"
cv submit --workdir "$work/.workspace/reviews/second" --input "$example/second-reading.json"
cv review --workdir "$work" --packet "$work/.workspace/reviews/second" --mode NON_ISOLATED
cv validate --workdir "$work"
cv finalize --workdir "$work"
```

The example is manually annotated, not a model prediction. Expect `SUPPORTED`, passage 3, and two files in `$work/reports`: `audit-result.json` and `audit-report.md`. For real work choose a fresh persistent private directory outside the installation. `status --workdir DIR` resumes inspection only before cleanup or with `keep-all`. `init` and successful `submit` are write-once; start a new directory for a revised assessment or changed source. Keep the original file at the same path. The database contains full extracted text and absolute paths; do not commit or share it. Reports include local paths too.

## Semantic review and synthesis

Assessments require a structured `checks` object instead of a self-declared `review` field. Final pair reports use schema 1.1. Retain old reports separately and reassess older submissions in fresh workdirs. Review status is derived from the recorded workflow. The two examples above replay annotated readings, **not** independent model reviews. `NON_ISOLATED` explicitly flags human review even on agreement.

`submit` records a provisional reading. `status` shows risk reasons. When review is `PENDING`, follow [independent review](references/independent-review.md); `validate` and `report` refuse pending or disputed verdicts. If no reviewer is available, record why with `reconcile --workdir DIR --choice human --reason TEXT` to produce an explicit abstention.

After reviewing every reference for an atomic claim, pass one pair directory per distinct mapped reference to the inventory:

```sh
cv collective --workdir "$inventory" --claim-id CLM-001 \
  --pair "$pair_a" --pair "$pair_b" --input synthesis.json
```

Supply [the synthesis fields](schemas/collective.schema.json) with an individual contribution for each reference. JSON retains the revalidated pair reports; Markdown summarizes evidence and contribution by reference. The output is one claim, not a manuscript-wide audit. Missing pairs, changed sources or stale resolution snapshots block synthesis. Conflicting verdicts cannot be converted into collective support by voting. No automatic entailment or guarantee of correctness is implied.

## Search and inspect evidence

Use the directory of a single initialized claim/reference pair. With the `cv` shell function above:

```sh
cv search --workdir "$work" --query 'accuracy' --section Results --context 1
cv search --workdir "$work" --number '82%'
cv search --workdir "$work" --contradictions
cv search --workdir "$work" --table
cv search --workdir "$work" --figure
cv history --workdir "$work"
```

Search combines filters with AND. Results carry passage IDs, section and caption hints, extraction provenance and, for lexical queries, SQLite BM25 scores (lower is better). Context neighbors are not ranked hits. History, including zero-result searches, persists locally with UTC timestamps and result IDs. Old workdirs preserve their anchors; reinitialize in a new directory for richer segmentation. See [retrieval protocol](references/evidence-retrieval.md) for search expansion and numerical limits.

### Optional reference PDF images and OCR

Install `pip install '.[visual]'` in the skill environment for local PDFium rendering, or `pip install '.[ocr]'` for both rendering and Tesseract. Some platforms require native Tesseract and Leptonica for tesserocr. Supply the required [Tesseract language files](https://github.com/tesseract-ocr/tessdata_fast) in `.venv/tessdata` or set `TESSDATA_PREFIX` to their directory. No models are downloaded during an audit.

`init` and `init-claim` accept `--ocr auto` for blank pages, or `--ocr force` to try all pages. Default is `off`. English uses `eng.traineddata`; select another installed model with `--ocr-language`. Auto mode records failures and preserves partial-access restrictions. `cv render --workdir "$work" --page-index 0` exports a PNG of the first PDF page. Rendered images are limited to 40 megapixels and 600 DPI. Inspect the image before supplying a visual note and its hash; unchecked OCR excerpts cannot be submitted. This does not automate chart interpretation or manuscript OCR.

## Conventions and limits

- `init` takes a manual statement and location; `init-claim` imports them from a mapped occurrence. Reference papers must be UTF-8 `.txt` or `.pdf`. No full table reconstruction, publisher page labels or review orchestration. Inspect the original for layout, attribution and numerical accuracy. Remaining empty PDF pages downgrade access conservatively, including intentional blanks. Unreadable or encrypted files may require a readable local copy.
- `--identity` defaults to `UNCONFIRMED`, `--access` to `PARTIAL_TEXT`; only reviewer-confirmed full text permits a verdict other than `UNVERIFIABLE`. Add `--identifier` if known. Record discrepancies in limitations. No automated check can establish the truth of these attestations.
- SQLite FTS5 ranks any matching tokens; `--phrase` matches a token sequence, not punctuation. Omit `--query` to inspect all blocks in order. `--offset` starts at 0; `--limit` defaults to 8 (max 100). PDF indices and character offsets start at 0; passage IDs and extracted block numbers start at 1. Blank lines, detected headings, captions and tabular rows delimit blocks. Block numbers reset on each page. The first exact occurrence within a block is anchored. Quote enough context to disambiguate it.
- Follow [the rubric](references/verification-rubric.md). Submit only the assessment object defined in [the schema](schemas/audit-result.schema.json) under `$defs.assessment`, not a whole report. Limit each quote to 600 characters or less if licensing requires. Locations are derived, not supplied. Use exact extracted text, including line breaks. Validation checks against the trusted local SQLite index and verifies the source SHA-256 before submission and reporting. It does not validate semantic relevance, completeness of searches or handwritten manuscript fields. Do not import another party's database.
- Dependencies: pypdf for page text, python-docx for Word, markdown-it-py for Markdown, bibtexparser for BibTeX and jsonschema for portable contracts. LaTeX citation commands are scanned as source to retain exact markers. CLI and storage use the standard library.

## Benchmark and release decision

**Stable release blocked.** The [120-case development benchmark](tests/evaluation/README.md) scores recorded first readings, not final independent audits. Rerun `python tests/evaluation/evaluate.py --predictions tests/evaluation/predictions.json --strict` in the test environment. A missed gate exits 1. Do not treat this scorer alone as release approval.

| Measure | Result | Required |
|---|---:|---:|
| Numeric citation extraction F1 | 100% | ≥95% |
| Offline reference resolution | 126/126 | ≥95% |
| Evidence Recall@10 | 97/98 | ≥90% |
| Accepted quotation integrity | 98/98 | 100% |
| Verdict macro F1 | 89.29% | ≥85% |
| False support among non-supported cases | **3/91 (3.30%)** | ≤2% |
| Audit coverage | 120/120 | 100% |
| Separate [real-paper workflow replays](tests/evaluation/holdout/README.md) | 30 | ≥30 |

The replays used constructed claims and short JOSS papers with recorded model readings. After mandatory review, 25/30 verdicts matched the annotations, seven went to humans and 0/23 negative cases received false support. Even assuming representative independent negatives, that zero has a one-sided 95% upper bound of about 12.2%. Do not pool these results with the synthetic cases or count escalation as correction. [Autonomous trials](tests/evaluation/agent-trials.md) cover one shared fixture, not 30 independent agent-led manuscript audits. Before promotion, evaluate final verdicts on new, diverse, independently adjudicated claims and report abstentions and uncertainty alongside the error rate.

## Distribution and licensing

From a reviewed Git checkout run `python3 tools/build_release.py`. It writes the versioned ZIP and SHA-256 sidecar under `dist/`, using tracked runtime, documentation, example and test files plus root metadata. Commit new packaged resources before building. It does not tag, upload, include a virtual environment or bundle original PDFs. Use a clean checkout: working-tree edits to tracked files are included. The archive workflow tests the extracted skill on macOS, Linux and Windows; a configured job is not evidence of a successful run.

[MIT](LICENSE) covers original project material. JOSS quotations and their transcriptions remain under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/); see [paper credits and DOIs](tests/evaluation/holdout/citations.json) and [example credits](examples/open-access/readings.json). Extracts may have altered layout or transcription errors; reviewer text and constructed claims are not statements by the original authors. Other papers supplied by users retain their own licenses.

## Check the skill

```sh
.venv/bin/python -m pip install '.[test]'
.venv/bin/agentskills validate "$PWD"
.venv/bin/python -m pytest -q tests/
```

Run `.venv/bin/python -m pytest -q -s tests/test_evidence.py::test_recall_at_ten` for macro Recall@10: the mean fraction of each query's annotated excerpts retrieved in the first ten direct hits. `tests/evaluation/retrieval.json` uses a single synthetic paper and manually selected queries. This is a regression fixture, not a real-paper benchmark or a measure of model accuracy. Optional image/OCR tests skip without the corresponding dependencies and data.
