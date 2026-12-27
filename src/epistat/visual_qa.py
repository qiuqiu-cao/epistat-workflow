"""Publication-grade figure generator, programmatic image auditor, and pluggable VLM Visual QA.

Closes Gap 4 vs AI-Scientist-v2 (VLM-enhanced figure & layout review):
- Generates publication-grade 300-DPI multi-branch sensitivity forest plots directly from
  verified JSON outputs (zero manually copied coordinates).
- Audits rendered PNGs programmatically via PIL/numpy (resolution, ink density, 4-edge
  clipping check) AND supports an optional pluggable multimodal VLM reviewer runner.
- Explicitly distinguishes `automated_visual_qa` from `human_visual_signoff: "pending"`.
"""
from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from PIL import Image

from . import core, isolation
from .model_runner import ModelRequest, ModelRunRecord, ModelRunner


def render_sensitivity_forest_plot(
    branch_summary: dict[str, Any],
    out_png: Path,
    *,
    title: str = "Primary and Pre-Specified Sensitivity Estimates",
    x_label: str = "Estimate (95% CI)",
    null_value: float | None = None,
    dpi: int = 300,
    pad_inches: float = 0.25,
    font_size: int = 10,
) -> dict[str, Any]:
    """Render a clean 300-DPI forest plot comparing primary and sensitivity branches."""
    out_png = Path(out_png).resolve()
    out_png.parent.mkdir(parents=True, exist_ok=True)

    plottable = [
        b for b in branch_summary.get("branches", [])
        if b.get("passed") and isinstance(b.get("output"), dict)
        and all(b["output"].get(k) is not None for k in ("estimate", "ci_low", "ci_high"))
    ]
    if branch_summary.get("selected_branch_id") is not None:
        from .branch_explorer import compare_sensitivity, selected_index

        selected = branch_summary["branches"][selected_index(branch_summary)]
        plottable = [row for row in plottable if row is selected or (
            row.get("role") == "sensitivity" and selected.get("role") == "primary"
            and compare_sensitivity(selected, row)["status"] == "ok")]
        expected_null = {"ratio": 1, "difference": 0}.get(selected.get("scale"))
        if expected_null is not None:
            if null_value is not None and null_value != expected_null:
                raise ValueError("Forest null value conflicts with selected scale")
            null_value = expected_null
    if not plottable:
        raise ValueError("No passed branches with estimate/ci_low/ci_high available for forest plot.")

    labels = []
    ests, lows, highs, roles = [], [], [], []
    for b in plottable:
        out = b["output"]
        n_val = out.get("n_observed") or out.get("n_total")
        n_tag = f" (n={n_val})" if n_val is not None else ""
        role_tag = "[Primary]" if b["role"] == "primary" else f"[{b['role']}]"
        labels.append(f"{role_tag} {b['branch_id']}{n_tag}")
        ests.append(float(out["estimate"]))
        lows.append(float(out["ci_low"]))
        highs.append(float(out["ci_high"]))
        roles.append(b["role"])

    fig_h = max(3.6, 1.4 + 0.72 * len(plottable))
    fig, ax = plt.subplots(figsize=(8.6, fig_h), dpi=dpi)
    fig.patch.set_facecolor("white")
    ax.set_facecolor("white")

    y_pos = np.arange(len(plottable))[::-1]
    for idx, (y, est, lo, hi, role) in enumerate(zip(y_pos, ests, lows, highs, roles)):
        color = "#0F4C81" if role == "primary" else "#2A7B6F"
        marker = "D" if role == "primary" else "o"
        msize = 7.5 if role == "primary" else 6.0
        ax.errorbar(
            est,
            y,
            xerr=[[max(0.0, est - lo)], [max(0.0, hi - est)]],
            fmt=marker,
            color=color,
            ecolor=color,
            elinewidth=2.0 if role == "primary" else 1.5,
            capsize=4,
            markersize=msize,
            zorder=3,
        )
        # Annotate exact numeric value cleanly to the right of upper bound
        span = max(max(highs) - min(lows), 1e-4)
        ax.text(
            hi + 0.03 * span,
            y,
            f"{est:.3f} [{lo:.3f}, {hi:.3f}]",
            va="center",
            ha="left",
            fontsize=max(8, font_size - 1),
            color="#1E293B",
            family="DejaVu Sans",
        )

    if null_value is not None:
        ax.axvline(null_value, color="#94A3B8", linestyle="--", linewidth=1.1, zorder=1)

    ax.set_yticks(y_pos)
    ax.set_yticklabels(labels, fontsize=font_size, color="#0F172A", family="DejaVu Sans")
    ax.set_xlabel(x_label, fontsize=font_size, color="#0F172A", family="DejaVu Sans", labelpad=8)
    ax.set_title(title, fontsize=font_size + 2, fontweight="bold", color="#0F172A", pad=12, family="DejaVu Sans")

    # Generous right headroom for numeric annotations so nothing clips at image edge
    x_min = min(lows + ([null_value] if null_value is not None else []))
    x_max = max(highs + ([null_value] if null_value is not None else []))
    span = max(x_max - x_min, 0.05)
    ax.set_xlim(x_min - 0.12 * span, x_max + 0.48 * span)
    ax.set_ylim(-0.6, len(plottable) - 0.3)

    ax.grid(axis="x", linestyle=":", alpha=0.5, color="#CBD5E1", zorder=0)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color("#64748B")
    ax.spines["bottom"].set_color("#64748B")

    data_hash = str(branch_summary.get("data_sha256") or "")[:12]
    fig.text(
        0.02,
        0.015,
        f"Source data SHA-256: {data_hash} | Anti-P-hacking lock: ON | Decision: {branch_summary.get('decision', 'unknown')}",
        fontsize=max(7, font_size - 2),
        color="#475569",
        family="DejaVu Sans",
    )

    fig.tight_layout(rect=[0.01, 0.05, 0.99, 0.98])
    fig.savefig(out_png, dpi=dpi, bbox_inches="tight", pad_inches=pad_inches, facecolor="white")
    plt.close(fig)

    return {
        "png_path": str(out_png),
        "png_sha256": core.digest(out_png),
        "plotted_branches": [b["branch_id"] for b in plottable],
        "dpi": dpi,
    }


def audit_figure_programmatic(
    image_path: Path,
    *,
    min_width: int = 800,
    min_height: int = 350,
    border_px: int = 4,
) -> dict[str, Any]:
    """Programmatically verify image readability, resolution, non-blank ink, and zero edge clipping."""
    path = Path(image_path).resolve()
    if not path.is_file():
        return {"passed": False, "issues": [{"code": "MISSING_FILE", "message": f"Image not found: {path}"}]}

    issues: list[dict[str, Any]] = []
    with Image.open(path) as img:
        rgb = img.convert("RGB")
        w, h = rgb.size
        arr = np.asarray(rgb, dtype=np.uint8)

    if w < min_width or h < min_height:
        issues.append({
            "code": "LOW_RESOLUTION",
            "message": f"Image dimensions {w}x{h} below minimum {min_width}x{min_height} for publication/projection clarity.",
        })

    # Compute non-white ink ratio (pixels meaningfully darker than pure white 248)
    non_white = np.any(arr < 248, axis=2)
    ink_ratio = float(non_white.mean())
    if ink_ratio < 0.004:
        issues.append({"code": "NEAR_BLANK_IMAGE", "message": f"Ink coverage too low ({ink_ratio:.4f}); chart may be blank."})
    elif ink_ratio > 0.85:
        issues.append({"code": "OVERFILLED_IMAGE", "message": f"Ink coverage too high ({ink_ratio:.4f}); layout may be flooded."})

    # Edge-clipping heuristic: outer border_px strip should remain clean background (<2% ink)
    top_ink = float(non_white[:border_px, :].mean())
    bot_ink = float(non_white[-border_px:, :].mean())
    left_ink = float(non_white[:, :border_px].mean())
    right_ink = float(non_white[:, -border_px:].mean())
    clipped_edges = [
        edge for edge, val in (("top", top_ink), ("bottom", bot_ink), ("left", left_ink), ("right", right_ink))
        if val > 0.02
    ]
    if clipped_edges:
        issues.append({
            "code": "EDGE_CLIPPING",
            "edges": clipped_edges,
            "message": f"Non-background ink touches outer {border_px}px border on edge(s): {', '.join(clipped_edges)}.",
        })

    return {
        "passed": len(issues) == 0,
        "image_path": str(path),
        "image_sha256": core.digest(path),
        "width": w,
        "height": h,
        "ink_ratio": round(ink_ratio, 5),
        "border_ink": {
            "top": round(top_ink, 5),
            "bottom": round(bot_ink, 5),
            "left": round(left_ink, 5),
            "right": round(right_ink, 5),
        },
        "issues": issues,
    }


def run_visual_qa(
    image_path: Path,
    *,
    caption: str = "",
    expected_numbers: dict[str, Any] | None = None,
    vlm_runner: ModelRunner | None = None,
) -> dict[str, Any]:
    """Run programmatic visual audit + optional multimodal VLM layout/readability review."""
    prog = audit_figure_programmatic(image_path)
    vlm_result: dict[str, Any] = {
        "status": "not_configured",
        "decision": None,
        "issues": [],
    }
    if vlm_runner is not None and Path(image_path).is_file():
        b64 = base64.b64encode(Path(image_path).read_bytes()).decode("ascii")
        req = ModelRequest(
            env_id="writing_defense",
            role="vlm_visual_reviewer",
            system_prompt=(
                "You are an independent scientific journal visual QA reviewer. Inspect the supplied figure "
                "for label overlap, truncated text, unreadable fonts, missing units, and numerical alignment "
                "with expected_numbers. Return JSON: {\"decision\": \"accept\"|\"revise\", \"issues\": [...]}."
            ),
            user_payload={
                "caption": caption,
                "expected_numbers": expected_numbers or {},
                "image_sha256": prog.get("image_sha256"),
                "image_dimensions": {"width": prog.get("width"), "height": prog.get("height")},
                "image_data_uri": f"data:image/png;base64,{b64}",
            },
            allowed_tools=(),
        )
        rec: ModelRunRecord = vlm_runner.invoke(req)
        if rec.exit_status == "ok" and isinstance(rec.output, dict):
            vlm_result = {
                "status": "reviewed",
                "model": rec.model,
                "decision": rec.output.get("decision", "revise"),
                "issues": list(rec.output.get("issues", [])),
                "elapsed_seconds": rec.elapsed_seconds,
            }
        else:
            vlm_result = {
                "status": f"vlm_{rec.exit_status}",
                "model": rec.model,
                "decision": "revise",
                "issues": [rec.error or f"VLM runner failed with {rec.exit_status}"],
            }

    vlm_ok = (vlm_result["status"] == "not_configured") or (vlm_result["decision"] == "accept" and not vlm_result["issues"])
    return {
        "schema_version": 1,
        "audited_at": core.now(),
        "automated_visual_qa_passed": bool(prog["passed"] and vlm_ok),
        "human_visual_signoff": "pending",
        "programmatic_audit": prog,
        "vlm_review": vlm_result,
    }


def audit_directory_programmatic(
    folder: Path,
    *,
    pattern: str = "*.png",
    report_path: Path | None = None,
    min_width: int = 800,
    min_height: int = 350,
) -> dict[str, Any]:
    """Batch-audit all rendered figure/slide/page PNGs in a directory before visual reading."""
    if Path(pattern).anchor or ".." in Path(pattern).parts:
        raise isolation.WriteBoundary("Figure search must stay inside its directory")
    isolation.check_io(core.ROOT, folder)
    folder = Path(folder).resolve()
    images = sorted(p for p in folder.glob(pattern) if p.is_file())
    if any(not p.resolve().is_relative_to(folder) for p in images):
        raise isolation.WriteBoundary("Image redirects outside its figure directory")
    isolation.check_io(core.ROOT, folder, *images, output=report_path)
    results = [audit_figure_programmatic(p, min_width=min_width, min_height=min_height) for p in images]
    failed = [r["image_path"] for r in results if not r["passed"]]
    return {
        "schema_version": 1,
        "audited_at": core.now(),
        "directory": str(folder),
        "images_checked": len(results),
        "all_passed": len(results) > 0 and len(failed) == 0,
        "failed_images": failed,
        "human_visual_signoff": "pending",
        "results": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="epistat visual-qa", description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--image", type=Path, help="Single rendered PNG image to audit")
    group.add_argument("--dir", type=Path, help="Directory of rendered PNG figures/slides/pages to batch-audit")
    parser.add_argument("--glob", default="*.png", help="Glob pattern when using --dir")
    parser.add_argument("--min-width", type=int, default=800)
    parser.add_argument("--min-height", type=int, default=350)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    isolation.check_io(core.ROOT, args.image, args.dir, output=args.out)
    if args.image is not None:
        res = audit_figure_programmatic(args.image, min_width=args.min_width, min_height=args.min_height)
        ok = res["passed"]
    else:
        res = audit_directory_programmatic(args.dir, pattern=args.glob, report_path=args.out,
                                           min_width=args.min_width, min_height=args.min_height)
        ok = res["all_passed"]
    if args.out is not None:
        core.json_write(args.out, res)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
