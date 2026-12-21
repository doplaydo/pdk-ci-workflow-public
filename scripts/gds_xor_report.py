"""Compare two revisions of GDS files and report the per-layer XOR differences.

For every ``<relpath>`` passed on the command line the script reads
``<old-root>/<relpath>`` and ``<new-root>/<relpath>``, pairs up their top
cells, and computes a boolean XOR per layer. A missing file on either side is
treated as an empty layout, so added and deleted GDS files are reported too.

Three kinds of output land in ``--outdir``:

* ``xor/<slug>.gds`` - one file a reviewer can load to see all three results.
  Top cells are the old layout (``<cell>_OLD``), the new layout
  (``<cell>_NEW``), and the XOR shapes (``<cell>_XOR``), kept on their original
  layer/datatype. A side that does not exist is omitted.
* ``report.pdf`` - a summary table followed by one page per differing layer,
  with old, new, and the XOR side by side on one shared viewport.
* ``png/<slug>__<cell>__<layer>.png`` - that same three-panel figure.
* ``png/<slug>__<cell>__<layer>__xor.png`` - the XOR on its own, zoomed to the
  difference, so a PR comment can show it separately from the three-panel view.
  Names longer than 200 characters are truncated and suffixed with a hash so
  long PDK cell names stay under the 255-byte filename limit.
* ``summary.md`` / ``summary.json`` - the same numbers for a PR comment or a
  downstream job. ``summary.json`` lists every layer; ``summary.md`` keeps the
  largest differences only, so the PR comment stays under GitHub's size limit.
* ``comment.md`` - ``summary.md`` plus one collapsed section per layer holding
  both images. Each image is written as ``![...](IMAGE:png/<name>.png)``; the
  caller uploads the file and rewrites ``IMAGE:<relative path>`` to the hosted
  URL. Lines whose placeholder is still unresolved are meant to be dropped, so
  a failed upload costs an image rather than the whole comment.

Areas are reported in um^2. Exits 0 whether or not differences are found; the
caller decides what a difference means.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import klayout.db as kdb
import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.backends.backend_pdf import PdfPages  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402
from matplotlib.path import Path as MplPath  # noqa: E402
from matplotlib.patches import PathPatch  # noqa: E402

# Rendering more polygons than this per panel is slow and unreadable; the page
# says so rather than silently dropping them.
MAX_POLYGONS_PER_PANEL = 20000

ADDED_COLOR = "#d62728"
REMOVED_COLOR = "#1f77b4"
GEOMETRY_COLOR = "#444444"

# A comment carrying every image of a large diff scrolls forever and is slow to
# load; past this many the rest stay in the PDF and the comment says so.
DEFAULT_MAX_IMAGES = 12

# GitHub rejects a comment body over 65536 characters (HTTP 422), which fails
# the job. A whole new foundry library is thousands of (cell, layer) rows, so
# the markdown table keeps the largest differences and stays inside a budget
# that leaves room for the image sections; summary.json and report.pdf keep
# every row.
DEFAULT_MAX_TABLE_ROWS = 100
TABLE_CHAR_BUDGET = 40000

# Marker for an image the caller still has to upload. See the module docstring.
IMAGE_PLACEHOLDER_PREFIX = "IMAGE:"


@dataclass
class LayerDiff:
    """XOR result for one (cell, layer) pair."""

    layer: str
    added_um2: float
    removed_um2: float
    added_polygons: int
    removed_polygons: int

    @property
    def total_um2(self) -> float:
        return self.added_um2 + self.removed_um2


@dataclass
class CellDiff:
    """XOR results for one top cell, across all its layers."""

    cell: str
    old_cell: str | None
    new_cell: str | None
    layers: list[LayerDiff] = field(default_factory=list)


@dataclass
class FileDiff:
    """XOR results for one GDS file."""

    relpath: str
    status: str  # "modified" | "added" | "deleted"
    cells: list[CellDiff] = field(default_factory=list)
    note: str = ""

    @property
    def has_diff(self) -> bool:
        return any(cell.layers for cell in self.cells)


def slugify(relpath: str) -> str:
    """Flatten a repo-relative path into a single filename component."""
    return relpath.replace("/", "__").removesuffix(".gds")


MAX_IMAGE_STEM = 200  # well under the 255-byte filename limit, leaving room for ".png"


def image_name(relpath: str, cell: str, layer: str, kind: str = "") -> str:
    """Filename for one layer's figure: unique per (file, cell, layer).

    ``kind`` distinguishes the zoomed XOR image from the three-panel figure.
    """
    parts = [slugify(relpath), cell, layer]
    if kind:
        parts.append(kind)
    stem = "__".join(
        "".join(
            char if (char.isascii() and char.isalnum()) or char in "-_." else "_"
            for char in part
        )
        for part in parts
    )
    # The stem is pure ASCII, so its length in characters is its length in bytes.
    if len(stem) > MAX_IMAGE_STEM:
        # Filesystems cap a filename at 255 bytes, and a renamed top cell shows
        # up as "<old>_-_<new>", so long hashed PDK cell names overflow it.
        # Keep a readable prefix and add a hash of the full stem so names stay
        # unique per (file, cell, layer, kind).
        digest = hashlib.sha256(stem.encode()).hexdigest()[:12]
        stem = f"{stem[: MAX_IMAGE_STEM - len(digest) - 2]}__{digest}"
    return f"{stem}.png"


def load_layout(path: Path) -> kdb.Layout | None:
    """Read a GDS file, or return None when it does not exist on this side."""
    if not path.exists():
        return None
    layout = kdb.Layout()
    layout.read(str(path))
    return layout


def layer_label(info: kdb.LayerInfo) -> str:
    """Human-readable layer name, preferring the name stored in the GDS."""
    if info.name:
        return f"{info.name} ({info.layer}/{info.datatype})"
    return f"{info.layer}/{info.datatype}"


def region_of(
    layout: kdb.Layout | None, cell_name: str | None, info: kdb.LayerInfo
) -> kdb.Region:
    """Merged region for one layer of one cell, flattened through the hierarchy."""
    if layout is None or cell_name is None:
        return kdb.Region()
    cell = layout.cell(cell_name)
    if cell is None:
        return kdb.Region()
    layer_index = layout.find_layer(info)
    if layer_index is None:
        return kdb.Region()
    region = kdb.Region(cell.begin_shapes_rec(layer_index))
    region.merged_semantics = True
    return region.merged()


def scale_region(region: kdb.Region, factor: float) -> kdb.Region:
    """Rescale a region when the two layouts disagree on database units."""
    if math.isclose(factor, 1.0, rel_tol=1e-12):
        return region
    return region.transformed(kdb.ICplxTrans(factor))


def pair_top_cells(
    old: kdb.Layout | None, new: kdb.Layout | None
) -> tuple[list[tuple[str, str | None, str | None]], str]:
    """Pair top cells by name, falling back to position for a lone renamed cell.

    Returns the pairs as ``(label, old_name, new_name)`` plus a note describing
    any fallback that was applied.
    """
    old_tops = sorted(c.name for c in old.top_cells()) if old else []
    new_tops = sorted(c.name for c in new.top_cells()) if new else []

    if len(old_tops) == 1 and len(new_tops) == 1 and old_tops[0] != new_tops[0]:
        label = f"{old_tops[0]} -> {new_tops[0]}"
        return [(label, old_tops[0], new_tops[0])], f"top cell renamed: {label}"

    pairs: list[tuple[str, str | None, str | None]] = []
    for name in sorted(set(old_tops) | set(new_tops)):
        pairs.append(
            (
                name,
                name if name in old_tops else None,
                name if name in new_tops else None,
            )
        )
    only_old = sorted(set(old_tops) - set(new_tops))
    only_new = sorted(set(new_tops) - set(old_tops))
    notes = []
    if only_old:
        notes.append(f"top cells removed: {', '.join(only_old)}")
    if only_new:
        notes.append(f"top cells added: {', '.join(only_new)}")
    return pairs, "; ".join(notes)


def layer_infos(layout: kdb.Layout | None) -> list[kdb.LayerInfo]:
    return list(layout.layer_infos()) if layout else []


def union_layers(old: kdb.Layout | None, new: kdb.Layout | None) -> list[kdb.LayerInfo]:
    """All layers appearing in either layout, deduplicated by layer/datatype."""
    by_key: dict[tuple[int, int], kdb.LayerInfo] = {}
    for info in layer_infos(new) + layer_infos(old):
        key = (info.layer, info.datatype)
        # A named LayerInfo is more useful in the report than an unnamed one.
        if key not in by_key or (info.name and not by_key[key].name):
            by_key[key] = info
    return [by_key[key] for key in sorted(by_key)]


def compare_file(
    old_path: Path, new_path: Path, relpath: str
) -> tuple[FileDiff, kdb.Layout | None, dict]:
    """XOR one GDS file pair; return the diff, the XOR layout, and plot data."""
    old = load_layout(old_path)
    new = load_layout(new_path)

    if old is None and new is None:
        return FileDiff(relpath, "missing", note="file absent on both sides"), None, {}

    status = "modified"
    if old is None:
        status = "added"
    elif new is None:
        status = "deleted"

    reference = new or old
    assert reference is not None
    dbu = reference.dbu
    scale = 1.0
    note = ""
    if (
        old is not None
        and new is not None
        and not math.isclose(old.dbu, new.dbu, rel_tol=1e-12)
    ):
        scale = old.dbu / new.dbu
        note = f"database unit changed {old.dbu} -> {new.dbu}; old geometry rescaled"

    file_diff = FileDiff(relpath, status, note=note)
    xor_layout = kdb.Layout()
    xor_layout.dbu = dbu
    plots: dict[tuple[str, str], dict] = {}

    pairs, pair_note = pair_top_cells(old, new)
    if pair_note:
        file_diff.note = "; ".join(filter(None, [file_diff.note, pair_note]))

    for label, old_name, new_name in pairs:
        cell_diff = CellDiff(cell=label, old_cell=old_name, new_cell=new_name)
        xor_cell: kdb.Cell | None = None

        for info in union_layers(old, new):
            old_region = scale_region(region_of(old, old_name, info), scale)
            new_region = region_of(new, new_name, info)
            added = new_region - old_region
            removed = old_region - new_region
            if added.is_empty() and removed.is_empty():
                continue

            unit_area = dbu * dbu
            cell_diff.layers.append(
                LayerDiff(
                    layer=layer_label(info),
                    added_um2=added.area() * unit_area,
                    removed_um2=removed.area() * unit_area,
                    added_polygons=added.count(),
                    removed_polygons=removed.count(),
                )
            )

            if xor_cell is None:
                xor_cell = xor_layout.create_cell(f"{sanitize_cell_name(label)}_XOR")
            layer_index = xor_layout.layer(info)
            xor_cell.shapes(layer_index).insert(added)
            xor_cell.shapes(layer_index).insert(removed)

            plots[(label, layer_label(info))] = {
                "old": old_region,
                "new": new_region,
                "added": added,
                "removed": removed,
                "dbu": dbu,
            }

        if cell_diff.layers:
            file_diff.cells.append(cell_diff)

    return file_diff, (xor_layout if xor_layout.cells() > 0 else None), plots


def sanitize_cell_name(name: str) -> str:
    """Make a pairing label usable as a GDS cell name."""
    return name.replace(" -> ", "_TO_").replace(" ", "_")


def region_to_patches(
    region: kdb.Region, dbu: float, color: str, alpha: float
) -> tuple[list[PathPatch], bool]:
    """Convert a region to matplotlib patches; also report if it was truncated."""
    patches: list[PathPatch] = []
    truncated = False
    for index, polygon in enumerate(region.each_merged()):
        if index >= MAX_POLYGONS_PER_PANEL:
            truncated = True
            break
        vertices: list[tuple[float, float]] = []
        codes: list[int] = []
        for contour in [list(polygon.each_point_hull())] + [
            list(polygon.each_point_hole(h)) for h in range(polygon.holes())
        ]:
            if not contour:
                continue
            points = [(p.x * dbu, p.y * dbu) for p in contour]
            vertices.extend(points + [points[0]])
            codes.extend(
                [MplPath.MOVETO]
                + [MplPath.LINETO] * (len(points) - 1)
                + [MplPath.CLOSEPOLY]
            )
        if not vertices:
            continue
        patches.append(
            PathPatch(
                MplPath(vertices, codes),
                facecolor=color,
                edgecolor=color,
                alpha=alpha,
                linewidth=0.3,
            )
        )
    return patches, truncated


def bbox_um(
    regions: list[kdb.Region], dbu: float
) -> tuple[float, float, float, float] | None:
    """Combined bounding box of several regions, in um."""
    box = kdb.Box()
    for region in regions:
        if not region.is_empty():
            box += region.bbox()
    if box.empty():
        return None
    return (box.left * dbu, box.bottom * dbu, box.right * dbu, box.top * dbu)


def apply_limits(
    axis, bounds: tuple[float, float, float, float] | None, pad_ratio: float = 0.05
) -> None:
    if bounds is None:
        return
    x0, y0, x1, y1 = bounds
    pad = max(x1 - x0, y1 - y0, 1e-6) * pad_ratio
    axis.set_xlim(x0 - pad, x1 + pad)
    axis.set_ylim(y0 - pad, y1 + pad)


def draw_panel(
    axis, entries: list[tuple[kdb.Region, str, float]], dbu: float, title: str
) -> bool:
    truncated_any = False
    for region, color, alpha in entries:
        patches, truncated = region_to_patches(region, dbu, color, alpha)
        truncated_any = truncated_any or truncated
        for patch in patches:
            axis.add_patch(patch)
    axis.set_title(title, fontsize=9)
    axis.set_aspect("equal")
    axis.tick_params(labelsize=6)
    axis.set_xlabel("x (um)", fontsize=7)
    axis.set_ylabel("y (um)", fontsize=7)
    return truncated_any


def _subtitle(added: kdb.Region, removed: kdb.Region, dbu: float, truncated: bool) -> str:
    added_area = added.area() * dbu * dbu
    removed_area = removed.area() * dbu * dbu
    subtitle = (
        f"added {added_area:.6g} um^2 ({added.count()} polys)   |   "
        f"removed {removed_area:.6g} um^2 ({removed.count()} polys)   |   "
        f"total XOR {added_area + removed_area:.6g} um^2"
    )
    if truncated:
        subtitle += (
            f"\n(only the first {MAX_POLYGONS_PER_PANEL} polygons per panel are drawn)"
        )
    return subtitle


def _finish_figure(figure, relpath: str, cell: str, layer: str, subtitle: str):
    figure.suptitle(f"{relpath}\n{cell} - layer {layer}", fontsize=11)
    figure.tight_layout(rect=(0, 0.12, 1, 0.88))
    figure.text(0.5, 0.02, subtitle, ha="center", va="bottom", fontsize=8)
    return figure


def draw_xor(axis, added: kdb.Region, removed: kdb.Region, dbu: float, bounds) -> bool:
    """Draw the XOR. ``bounds`` is the viewport; None zooms to the XOR itself."""
    truncated = draw_panel(
        axis,
        [(removed, REMOVED_COLOR, 0.85), (added, ADDED_COLOR, 0.85)],
        dbu,
        "xor",
    )
    apply_limits(
        axis,
        bounds if bounds is not None else bbox_um([added, removed], dbu),
        pad_ratio=0.05 if bounds is not None else 0.15,
    )
    axis.legend(
        handles=[
            Patch(facecolor=REMOVED_COLOR, alpha=0.85, label="removed (old only)"),
            Patch(facecolor=ADDED_COLOR, alpha=0.85, label="added (new only)"),
        ],
        fontsize=7,
        loc="upper right",
    )
    return truncated


def build_layer_figure(relpath: str, cell: str, layer: str, data: dict):
    """Render old, new, and the XOR on one shared viewport. The caller closes it."""
    dbu = data["dbu"]
    old_region, new_region = data["old"], data["new"]
    added, removed = data["added"], data["removed"]
    bounds = bbox_um([old_region, new_region], dbu)

    figure, (old_axis, new_axis, xor_axis) = plt.subplots(1, 3, figsize=(15, 5.5))
    truncated = draw_panel(
        old_axis, [(old_region, GEOMETRY_COLOR, 0.9)], dbu, "old"
    )
    apply_limits(old_axis, bounds)
    truncated |= draw_panel(
        new_axis, [(new_region, GEOMETRY_COLOR, 0.9)], dbu, "new"
    )
    apply_limits(new_axis, bounds)
    truncated |= draw_xor(xor_axis, added, removed, dbu, bounds)
    return _finish_figure(
        figure, relpath, cell, layer, _subtitle(added, removed, dbu, truncated)
    )


def build_xor_figure(relpath: str, cell: str, layer: str, data: dict):
    """Render the XOR alone, zoomed to the difference. The caller closes it."""
    dbu = data["dbu"]
    added, removed = data["added"], data["removed"]
    figure, axis = plt.subplots(figsize=(6, 5.5))
    truncated = draw_xor(axis, added, removed, dbu, None)
    return _finish_figure(
        figure, relpath, cell, layer, _subtitle(added, removed, dbu, truncated)
    )


def _scale_vector(vector, factor: float):
    return kdb.Vector(int(round(vector.x * factor)), int(round(vector.y * factor)))


def _scale_to_dbu(layout: kdb.Layout, dbu: float) -> None:
    """Rescale every cell so ``layout`` can share ``dbu`` with another layout.

    Shapes and instance placements are scaled once each. Scaling a whole cell
    with a magnification would also magnify its children, and those children
    are scaled themselves.
    """
    if math.isclose(layout.dbu, dbu, rel_tol=1e-12):
        layout.dbu = dbu
        return
    factor = layout.dbu / dbu
    transform = kdb.ICplxTrans(factor)
    for cell in layout.each_cell():
        for layer_index in layout.layer_indexes():
            cell.shapes(layer_index).transform(transform)
        for inst in list(cell.each_inst()):
            placed = inst.cplx_trans
            scaled = kdb.ICplxTrans(
                placed.mag,
                placed.angle,
                placed.is_mirror(),
                _scale_vector(placed.disp, factor),
            )
            prop_id = inst.prop_id
            inst.cell_inst = kdb.CellInstArray(
                inst.cell_index,
                scaled,
                _scale_vector(inst.a, factor),
                _scale_vector(inst.b, factor),
                inst.na,
                inst.nb,
            )
            inst.prop_id = prop_id
    layout.dbu = dbu


def _prefix_cells(layout: kdb.Layout, suffix: str) -> None:
    for cell in layout.each_cell():
        cell.name = f"{sanitize_cell_name(cell.name)}_{suffix}"


def _copy_tops(dest: kdb.Layout, src: kdb.Layout) -> None:
    """Copy each top cell of ``src`` into ``dest``, hierarchy included."""
    for top in src.top_cells():
        holder = dest.create_cell(top.name)
        holder.copy_tree(top)


def _import_gds(dest: kdb.Layout, path: Path, suffix: str) -> None:
    if not path.is_file():
        return
    src = kdb.Layout()
    src.read(str(path))
    _scale_to_dbu(src, dest.dbu)
    _prefix_cells(src, suffix)
    _copy_tops(dest, src)


def write_review_gds(
    dest: Path, old_path: Path, new_path: Path, xor_layout: kdb.Layout
) -> None:
    """Write old, new, and XOR into one GDS, as ``*_OLD``, ``*_NEW``, ``*_XOR``."""
    combined = kdb.Layout()
    combined.dbu = xor_layout.dbu
    _import_gds(combined, old_path, "OLD")
    _import_gds(combined, new_path, "NEW")
    _copy_tops(combined, xor_layout)
    dest.parent.mkdir(parents=True, exist_ok=True)
    combined.write(str(dest))


def ellipsize(text: str, limit: int) -> str:
    """Trim from the left, keeping the tail - the distinguishing end of a path
    or a parameterised cell name."""
    return text if len(text) <= limit else "..." + text[-(limit - 3) :]


def render_summary_pages(pdf: PdfPages, diffs: list[FileDiff]) -> None:
    """Cover page listing every differing layer, paginated."""
    rows: list[list[str]] = []
    for file_diff in diffs:
        for cell in file_diff.cells:
            for layer in cell.layers:
                rows.append(
                    [
                        ellipsize(file_diff.relpath, 46),
                        ellipsize(cell.cell, 40),
                        ellipsize(layer.layer, 22),
                        f"{layer.added_um2:.6g}",
                        f"{layer.removed_um2:.6g}",
                        f"{layer.total_um2:.6g}",
                    ]
                )

    header = ["file", "cell", "layer", "added um^2", "removed um^2", "total XOR um^2"]
    col_widths = [0.29, 0.25, 0.14, 0.107, 0.107, 0.107]
    per_page = 28
    pages = [rows[i : i + per_page] for i in range(0, len(rows), per_page)] or [[]]

    for page_index, page_rows in enumerate(pages):
        figure = plt.figure(figsize=(11, 8.5))
        figure.suptitle("GDS XOR report", fontsize=16, y=0.96)
        if page_index == 0:
            caption = (
                f"{len(diffs)} changed GDS file(s), {len(rows)} layer(s) with a difference.\n"
                "Added = present in the new GDS only. Removed = present in the old GDS only."
            )
            notes = [f"{d.relpath}: {d.note}" for d in diffs if d.note]
            if notes:
                caption += "\n\nNotes:\n" + "\n".join(notes)
            figure.text(0.5, 0.88, caption, ha="center", va="top", fontsize=9)
        axis = figure.add_axes((0.03, 0.05, 0.94, 0.78 if page_index == 0 else 0.86))
        axis.axis("off")
        if page_rows:
            table = axis.table(
                cellText=page_rows,
                colLabels=header,
                colWidths=col_widths,
                loc="upper center",
                cellLoc="left",
            )
            table.auto_set_font_size(False)
            table.set_fontsize(7)
            table.scale(1, 1.3)
        else:
            axis.text(0.5, 0.5, "No XOR differences found.", ha="center", fontsize=12)
        pdf.savefig(figure)
        plt.close(figure)


def write_markdown(
    diffs: list[FileDiff],
    path: Path,
    artifact_hint: str,
    max_rows: int = DEFAULT_MAX_TABLE_ROWS,
) -> None:
    lines = ["## GDS XOR report", ""]
    rows = [
        (f.relpath, c.cell, layer) for f in diffs for c in f.cells for layer in c.layers
    ]
    if not rows:
        lines.append("No XOR differences found in the changed GDS files.")
    else:
        lines.append(
            "| file | cell | layer | added um^2 | removed um^2 | total XOR um^2 |"
        )
        lines.append("|---|---|---|---:|---:|---:|")
        # Like the images, the rows kept are the largest, shown in report order.
        by_area = sorted(range(len(rows)), key=lambda i: -rows[i][2].total_um2)
        if max_rows >= 0:
            by_area = by_area[:max_rows]
        keep: list[int] = []
        used = 0
        for i in by_area:
            used += len(_table_row(*rows[i])) + 1
            if used > TABLE_CHAR_BUDGET:
                break
            keep.append(i)
        lines += [_table_row(*rows[i]) for i in sorted(keep)]
        hidden = len(rows) - len(keep)
        if hidden:
            lines.append("")
            lines.append(
                f"The {len(keep)} largest of {len(rows)} differing layers are "
                f"listed; all of them are in the artifact's `summary.json` and "
                "`report.pdf`."
            )
        lines.append("")
        lines.append(
            "Each changed file is written as one GDS with `*_OLD`, `*_NEW`, and "
            "`*_XOR` top cells. The per-layer old/new/xor image and a separate "
            f"zoomed XOR image are in the **{artifact_hint}** artifact."
        )
    for file_diff in diffs:
        if file_diff.note:
            lines.append(f"- `{file_diff.relpath}`: {file_diff.note}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _table_row(relpath: str, cell: str, layer: LayerDiff) -> str:
    return (
        f"| `{relpath}` | `{cell}` | `{layer.layer}` | {layer.added_um2:.6g} "
        f"| {layer.removed_um2:.6g} | {layer.total_um2:.6g} |"
    )


def write_comment(
    summary_md: str,
    images: list[tuple[str, str, str, str, str, float]],
    path: Path,
    max_images: int,
) -> int:
    """Write the comment body: the summary table plus the per-layer images.

    ``images`` is ``(relpath, cell, layer, old/new/xor image, zoomed XOR image,
    total XOR area)`` in report order. Both pictures of a layer are posted
    together. Returns how many layers were embedded.
    """
    if 0 <= max_images < len(images):
        # Which layers to keep is decided by area, so a capped comment shows the
        # largest changes rather than whichever came first; the order they are
        # shown in stays the report's, to match the table above.
        keep = sorted(
            sorted(range(len(images)), key=lambda i: -images[i][5])[:max_images]
        )
        shown = [images[i] for i in keep]
    else:
        shown = list(images)
    lines = [summary_md.rstrip("\n")]
    if shown:
        lines += ["", "### Per-layer XOR images", ""]
    for relpath, cell, layer, combined, xor_image, _area in shown:
        lines += [
            (
                f"<details><summary><code>{relpath}</code> - <code>{cell}</code> - "
                f"layer <code>{layer}</code></summary>"
            ),
            "",
            (
                f"![{relpath} {cell} layer {layer} old, new, and xor]"
                f"({IMAGE_PLACEHOLDER_PREFIX}{combined})"
            ),
            "",
            (
                f"![{relpath} {cell} layer {layer} xor]"
                f"({IMAGE_PLACEHOLDER_PREFIX}{xor_image})"
            ),
            "",
            "</details>",
            "",
        ]
    hidden = len(images) - len(shown)
    if hidden:
        lines.append(
            f"The {len(shown)} largest differences are shown, each with an "
            "old/new/xor image and a separate XOR image; "
            f"{hidden} further layer(s) are in the artifact's `report.pdf`."
        )
    path.write_text("\n".join(lines).rstrip("\n") + "\n", encoding="utf-8")
    return len(shown)


def write_json(diffs: list[FileDiff], path: Path) -> None:
    payload = [
        {
            "file": f.relpath,
            "status": f.status,
            "note": f.note,
            "cells": [
                {
                    "cell": c.cell,
                    "layers": [
                        {
                            "layer": layer.layer,
                            "added_um2": layer.added_um2,
                            "removed_um2": layer.removed_um2,
                            "total_um2": layer.total_um2,
                            "added_polygons": layer.added_polygons,
                            "removed_polygons": layer.removed_polygons,
                        }
                        for layer in c.layers
                    ],
                }
                for c in f.cells
            ],
        }
        for f in diffs
    ]
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "relpaths", nargs="*", help="Repo-relative paths of the changed GDS files"
    )
    parser.add_argument(
        "--old-root",
        required=True,
        help="Directory holding the base revision of the GDS files",
    )
    parser.add_argument(
        "--new-root",
        default=".",
        help="Directory holding the head revision (default: cwd)",
    )
    parser.add_argument(
        "--outdir",
        default="build/gds-xor",
        help="Where to write the report and XOR GDS files",
    )
    parser.add_argument(
        "--artifact-name",
        default="gds-xor-report",
        help="Artifact name mentioned in summary.md",
    )
    parser.add_argument(
        "--max-images",
        type=int,
        default=DEFAULT_MAX_IMAGES,
        help=(
            "How many differing layers to illustrate in comment.md. Each layer "
            "includes the old/new/xor image and a separate XOR image (-1 for all)"
        ),
    )
    parser.add_argument(
        "--max-table-rows",
        type=int,
        default=DEFAULT_MAX_TABLE_ROWS,
        help=(
            "How many differing layers to list in the summary.md table, largest "
            "first (-1 for all, still bounded by GitHub's comment size limit)"
        ),
    )
    args = parser.parse_args()

    outdir = Path(args.outdir)
    gds_dir = outdir / "xor"
    png_dir = outdir / "png"
    gds_dir.mkdir(parents=True, exist_ok=True)
    png_dir.mkdir(parents=True, exist_ok=True)

    diffs: list[FileDiff] = []
    all_plots: list[tuple[str, str, str, dict]] = []

    for relpath in args.relpaths:
        old_path = Path(args.old_root) / relpath
        new_path = Path(args.new_root) / relpath
        file_diff, xor_layout, plots = compare_file(old_path, new_path, relpath)

        if not file_diff.has_diff:
            print(f"no XOR difference: {relpath}")
            if file_diff.note:
                print(f"  note: {file_diff.note}")
            continue

        diffs.append(file_diff)
        slug = slugify(relpath)
        if xor_layout is not None:
            write_review_gds(gds_dir / f"{slug}.gds", old_path, new_path, xor_layout)
        for (cell, layer), data in plots.items():
            all_plots.append((relpath, cell, layer, data))
        print(f"XOR differences: {relpath} ({len(plots)} layer(s))")

    outdir.mkdir(parents=True, exist_ok=True)
    areas = {
        (f.relpath, c.cell, layer.layer): layer.total_um2
        for f in diffs
        for c in f.cells
        for layer in c.layers
    }
    images: list[tuple[str, str, str, str, str, float]] = []
    with PdfPages(outdir / "report.pdf") as pdf:
        render_summary_pages(pdf, diffs)
        for relpath, cell, layer, data in all_plots:
            figure = build_layer_figure(relpath, cell, layer, data)
            pdf.savefig(figure)
            # The PDF page and the three-panel image are the same figure, so
            # they cannot disagree. The zoomed XOR image is an extra picture
            # for the PR comment.
            name = image_name(relpath, cell, layer)
            figure.savefig(png_dir / name, dpi=110)
            plt.close(figure)
            xor_figure = build_xor_figure(relpath, cell, layer, data)
            xor_name = image_name(relpath, cell, layer, "xor")
            xor_figure.savefig(png_dir / xor_name, dpi=110)
            plt.close(xor_figure)
            images.append(
                (
                    relpath,
                    cell,
                    layer,
                    f"png/{name}",
                    f"png/{xor_name}",
                    areas[(relpath, cell, layer)],
                )
            )

    write_markdown(
        diffs, outdir / "summary.md", args.artifact_name, args.max_table_rows
    )
    embedded = write_comment(
        (outdir / "summary.md").read_text(encoding="utf-8"),
        images,
        outdir / "comment.md",
        args.max_images,
    )
    write_json(diffs, outdir / "summary.json")

    total_layers = sum(len(c.layers) for f in diffs for c in f.cells)
    print(
        f"{len(diffs)} file(s) with differences across {total_layers} layer(s); report at {outdir / 'report.pdf'}"
    )
    if len(images) > embedded:
        print(
            f"comment.md embeds {embedded} of {len(images)} layer(s) "
            f"(--max-images {args.max_images}); the rest stay in report.pdf"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
