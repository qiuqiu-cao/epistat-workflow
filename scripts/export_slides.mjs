// Native editable PPTX authoring worker. Inputs have already been reviewed and
// source-bound by epistat.exports; no scientific claims are generated here.
import fs from "node:fs/promises";
import path from "node:path";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";

const [contentPath, outputPath, qaPath, runtimeModules, skillDir, runtimePython] = process.argv.slice(2);
if (![contentPath, outputPath, qaPath, runtimeModules, skillDir, runtimePython].every(p => p && path.isAbsolute(p))) {
  throw new Error("All export worker paths must be absolute");
}
process.env.RUNTIME_NODE_MODULES = runtimeModules;
const runtimeRequire = createRequire(path.join(runtimeModules, "__epistat__.cjs"));
const { Presentation, PresentationFile, FileBlob } = await import(pathToFileURL(runtimeRequire.resolve("@oai/artifact-tool")).href);
const { resolvePresentationFont, finalizePresentation } = await import(pathToFileURL(
  path.join(skillDir, "container_tools/artifact_tool_utils.mjs")).href);
const content = JSON.parse(await fs.readFile(contentPath, "utf8"));
if (content.slides.length !== 8) throw new Error("Exactly eight slides are required");
await fs.mkdir(qaPath, { recursive: true });
const family = resolvePresentationFont({ fontFamily: "Microsoft YaHei" });
const presentation = Presentation.create({ slideSize: { width: 1280, height: 720 } });

function text(slide, value, left, top, width, height, fontSize = 28, bold = false, color = "#152A37") {
  const object = slide.shapes.add({ geometry: "textbox", position: { left, top, width, height },
    fill: "none", line: { fill: "none", width: 0 } });
  object.text = value;
  object.text.style = { typeface: family, fontSize, bold, color, autoFit: "none", verticalAlignment: "top" };
  return object;
}
const tableOwners = [];
for (let index = 0; index < content.slides.length; index++) {
  const spec = content.slides[index];
  const slide = presentation.slides.add();
  slide.background.fill = "#FFFFFF";
  text(slide, spec.title, 64, 44, 1152, 84, 43, true);
  const paragraphs = spec.paragraphs ?? [];
  if (!Array.isArray(paragraphs) || paragraphs.some(p => typeof p !== "string")) throw new Error("Slide paragraphs must be text");
  let paragraphTop = 160;
  const figure = spec.figure;
  const table = spec.table;
  if (figure && table) throw new Error("Use one main figure or table on each slide");
  const paragraphWidth = figure ? 480 : 1152;
  for (const paragraph of paragraphs) {
    const columns = figure ? 16 : 38;
    const lines = Math.max(1, Math.ceil([...paragraph].length / columns));
    const height = Math.max(52, lines * 38 + 12);
    text(slide, paragraph, 64, paragraphTop, paragraphWidth, height, 28);
    paragraphTop += height + 12;
  }
  if (paragraphTop > 640) throw new Error(`Slide ${index + 1} has too much paragraph text`);
  if (figure) {
    const extension = path.extname(figure.absolute_path).toLowerCase();
    slide.images.add({ blob: new Uint8Array(await fs.readFile(figure.absolute_path)),
      contentType: extension === ".png" ? "image/png" : "image/jpeg", fit: "contain",
      position: { left: 585, top: 160, width: 625, height: 400 }, alt: figure.caption || spec.title });
    if (figure.caption) text(slide, figure.caption, 585, 575, 625, 60, 20, false, "#465860");
  }
  if (table) {
    const values = [table.columns, ...table.rows];
    if (values.length > 9 || table.columns.length > 6) throw new Error("Use at most eight data rows and six columns per slide");
    const top = Math.max(210, paragraphTop + 8);
    const height = Math.min(370, 625 - top);
    if (height < values.length * 42) throw new Error(`Slide ${index + 1} table would be too crowded`);
    const native = slide.tables.add({ rows: values.length, columns: table.columns.length,
      left: 64, top, width: 1152, height, values });
    native.borders.assign({ style: "solid", fill: "#D1D8DC", width: 0.5 });
    for (let row = 0; row < values.length; row++) {
      for (let column = 0; column < table.columns.length; column++) {
        const cell = native.getCell(row, column);
        cell.fill = row === 0 ? "#EBF0F3" : "#FFFFFF";
        cell.text.style = { typeface: family, fontSize: 23, color: "#152A37", bold: row === 0 };
      }
    }
    tableOwners.push(index + 1);
  }
  const notes = [];
  for (const sourceId of spec.citation_ids ?? spec.citations ?? []) {
    const mapping = content.citation_mapping.find(c => c.source_id === sourceId);
    const reference = mapping && content.references.find(r => r.number === mapping.number);
    const source = mapping && content.cited_records.find(r => r.source_id === mapping.canonical_source_id);
    if (!reference) throw new Error(`Citation missing in slide ${index + 1}`);
    const evidence = mapping.source_evidence;
    notes.push(`[${mapping.number}] ${reference.text}\n${source?.url ?? ""}` +
      (evidence ? `\nEvidence: ${evidence.path}; ${evidence.location}; ${evidence.verification_status ?? "unverified"}` : ""));
  }
  for (const binding of content.numbers) {
    if ((spec.numeric_binding_ids ?? []).includes(binding.id)) {
      notes.push(`Result ${binding.id}: run ${binding.run_id ?? binding.path.split("/")[1]}; ${binding.path}; ` +
        `${binding.pointer ?? JSON.stringify(binding.selector) + "/" + binding.field}; SHA256 ${binding.sha256}`);
    }
  }
  slide.speakerNotes.textFrame.setText(notes.join("\n\n"));
  text(slide, content.evidence_class === "DEMONSTRATION" ? "演示研究　结论等待正式实验核验" : "正式研究", 64, 667, 1030, 28, 18, false, "#53646D");
  text(slide, `${index + 1} / 8`, 1110, 667, 100, 28, 18, false, "#53646D");
}
const candidatePath = path.join(path.dirname(contentPath), "candidate.pptx");
await (await PresentationFile.exportPptx(presentation)).save(candidatePath);
await finalizePresentation({
  workspaceDir: path.dirname(path.dirname(contentPath)), candidatePath, finalPath: outputPath,
  pythonExecutable: runtimePython, explicitTotalSlideCount: 8,
  integrityValidatorPath: path.join(skillDir, "container_tools/inspect_presentation_package_integrity.py"),
  layoutValidatorPath: path.join(skillDir, "container_tools/inspect_presentation_layout_geometry.py"),
  layoutArgs: ["--expected-slide-size-emu", "12192000,6858000", "--validate-heading-fit",
    ...tableOwners.flatMap(number => ["--require-native-table-slide", String(number)])],
  requiredNativeTableOwnerSlides: tableOwners,
  fontPolicy: { basis: "design", families: [family] }, verifyArtifactToolImport: true,
  receiptPath: path.join(qaPath, "presentation_validation.json"),
});
const finalPresentation = await PresentationFile.importPptx(await FileBlob.load(outputPath));
for (let index = 0; index < content.slides.length; index++) {
  const slide = finalPresentation.slides.getItem(index);
  const preview = await finalPresentation.export({ slide, format: "png", scale: 1.5 });
  await fs.writeFile(path.join(qaPath, `slide-${index + 1}.png`), new Uint8Array(await preview.arrayBuffer()));
  const layout = await slide.export({ format: "layout" });
  await fs.writeFile(path.join(qaPath, `slide-${index + 1}.layout.json`), await layout.text());
}
console.log(JSON.stringify({ status: "rendered_awaiting_visual_review", slides: 8, output: outputPath }));
