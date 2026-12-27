# Reviewed Word RIS and PowerPoint exports

Run `python -m epistat export STUDY --format all --input MANIFEST` with the
project Python. The manifest is written and independently reviewed by Codex;
the exporter does not write scientific claims or infer scientific approval.
Every output has a versioned `studies/STUDY/exports/ID/` directory containing the
reviewed content, resolved text, sources, checks, output hashes and page images.

## Manifest schema version 1

```json
{
  "schema_version": 1,
  "study_id": "survey_missingness",
  "title": "Missing data under complex sampling",
  "evidence_class": "DEMONSTRATION",
  "bibliography": "literature/combined_records.json",
  "inputs": [{"path": "literature/combined_records.json", "sha256": "actual SHA256"}],
  "citations": ["PMID30652356"],
  "numbers": [],
  "document": {
    "subtitle": "Research protocol and demonstration report",
    "sections": [{"heading": "Study purpose", "paragraphs": ["Simulation design follows ADEMP {{cite:PMID30652356}}."]}]
  },
  "slides": [{"title": "研究问题", "paragraphs": ["研究内容"], "citations": ["PMID30652356"]}],
  "review": {
    "status": "accepted", "reviewer": "actual reviewer identity",
    "context": "independent", "content_sha256": "computed fingerprint", "notes": "actual findings"
  }
}
```

The shortened example needs eight slide objects for a PPTX/all export. Citations
are unique source IDs in first-appearance order across the document and slides;
`{{cite:SOURCE}}` becomes its Vancouver number. Slide citations also enter the
speaker notes. Bibliographic metadata comes from the bound study library. Unknown
source IDs, conflicting DOI/PMID identities and duplicate aliases are errors.
Missing volume, issue or pages remain absent. The cited RIS contains the exact
manifest references; the full RIS retains the study bibliography. Plain numbered
references are editable text, without EndNote active fields.

Optional `citation_evidence` maps a cited source ID to `{path, location,
verification_status}`. The path must be a SHA-bound input, and the location
identifies a record, abstract, page or section actually checked by the reviewer.
Without it, provenance identifies the bibliography metadata record only. This
mapping preserves the supplied scope as `declared_verification_status` in the
receipt. Notes use only the resolved `verification_status`. Citing a bibliography
alone is metadata-only. A claim needs a matching reviewed original, its exact
locator and a current, unrevoked decision. An unsubstantiated declaration of
`claim_supported` blocks signed export. No citation binding promotes a review.

Seal reviewed content with `epistat.exports.content_sha256(manifest)`. This hashes
canonical sorted compact JSON excluding only `review`. A changed paragraph,
source fingerprint or binding invalidates content review. `FORMAL` also requires
an explicit `formal_review_id` passing the existing current-protocol review gate;
demonstration runs cannot be relabelled formal.

### Formal numeric evidence

Use canonical study-relative paths. Bind each research number to a completed approved
simulation using its actual run ID, reviewed manifest and exact CSV selector or JSON
pointer. Include the source and manifest in `inputs`. Current formal output requires
the execution file receipt. The exporter checks scheduled checkpoints and rebuilds
summary and paired tables in memory. Historic receipts are never backfilled.

For a number in a derived file, include its own binding, `run_id`, a nonempty
`derivation`, `operation` and `derived_from` containing direct numeric bindings
for that same run. Supported operations are `copy`, `sum`, `mean`, `difference`
and `ratio`. Binary operations use the parent order. A zero divisor fails.
The recorded value must match the operation on the raw parent values. Additional
formulas need an independently tested calculation before formal export.
Formal display uses the native scale or a percentage format. Use number tokens
for values throughout the title, text, tables and captions. Explain constants
in words or bind to a verified field. IDs in citation lists and figure paths
are metadata. Review embedded images and scientific interpretation separately.

The task-review spelling `decision: "accept"` is also accepted when `status` is
absent. Both forms require an independent reviewer and the matching content SHA.
If both fields are present, they must agree; pending, revise and reject records
cannot authorize an export.

## Result bindings

Numbers in scientific text and tables use `{{number:ID}}`. Each numeric binding
has `id`, `path`, reviewed finite `expected`, and `format` such as `.3f` or `.1%`.
CSV bindings have `selector` and `field`:

```json
{"id":"coverage", "run_id":"RUN", "path":"runs/RUN/report/metrics.csv",
 "selector":{"scenario":"MAR_30","method":"mi_design"},
 "field":"coverage", "expected":0.94, "format":".1%"}
```

Selectors match all specified columns and exactly one row. The `where` wrapper
and `{ "column":"method", "equals":"mi_design" }` syntax are also supported.
JSON uses an RFC 6901 `pointer`, including array indices. Optional `scale` changes
only the display value; `expected` binds the unscaled source. Default tolerance
is `1e-12`, with a maximum of `1e-6`. Every binding must be used. Number source
files and their completed run `manifest.json` must appear in `inputs` with SHA256.
Raw participant files cannot supply export numbers. Figures are local bound
PNG/JPEG files, created from actual results by the project's research workflow.

Each document section has `heading`, `paragraphs`, optional `page_break`, `tables`
and `figures`. A table has `caption`, `columns`, `rows`, optional `note` and
`column_widths_inches`. A figure has `path`, `caption`, optional `width_inches`
(1 to 6.5). Slides have `title`, `paragraphs`, optional `table` or `figure` and
`citations`; keep their text concise enough for 16:9 geometry. Tables are editable
native objects. Quantitative result plots can be included as original figures.

## Runtime and acceptance

`config/tool_runtime.json` records the Codex bundled Python, Node, package path,
Word renderer, project-local LibreOffice and Poppler. The statistical interpreter
validates content and invokes these isolated workers. No dependency is installed
into the statistical environment. Native skill authoring markers run immediately
before each builder. Word uses editable python-docx OOXML; PPT uses the native
JavaScript Artifact Tool, its package finalizer and rendering of the final PPTX.
The default Word page is US Letter with one-inch margins, black 11-point prose,
light blue table headers, light gray internal/outer borders, padded vertically
centered cells and centered short numeric values. Column widths are applied to
the grid and every row; row heights expand to fit text.
Spare page width can expand long single-word headers without changing their text.
Explicit section breaks attach to headings, avoiding empty break-only pages;
the demonstration manuscript flows continuously unless a break is needed.

Generation and rendering produce `generated_unverified`. Render failures retain
files and an explicit error. After inspecting every page at full size, an actual
independent Codex/human reviewer can call
`register_visual_review(export_dir, reviewer, {page_path:sha256, ...})`. The function
requires the exact full page set, unchanged output hashes and unchanged study
inputs. A review with any issue stays unverified. Rendering alone never fills this
record. Word/PPT application compatibility is not inferred from image previews.
