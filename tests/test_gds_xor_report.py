"""Tests for scripts/gds_xor_report.py.

The script needs klayout and matplotlib, which are installed by the workflow at
runtime rather than being dev dependencies of this repo, so the whole module
skips when they are absent.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

kdb = pytest.importorskip("klayout.db", reason="klayout is a runtime-only dependency")
pytest.importorskip("matplotlib", reason="matplotlib is a runtime-only dependency")

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "gds_xor_report.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("gds_xor_report", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["gds_xor_report"] = module
    spec.loader.exec_module(module)
    return module


gds_xor_report = _load_module()


def write_gds(
    path: Path,
    boxes: dict[tuple[int, int], list[tuple[int, int, int, int]]],
    cell_name: str = "TOP",
) -> None:
    """Write a one-cell GDS from ``{(layer, datatype): [(x1, y1, x2, y2), ...]}``.

    Coordinates are in nm, matching the default 0.001 um database unit.
    """
    layout = kdb.Layout()
    layout.dbu = 0.001
    cell = layout.create_cell(cell_name)
    for (layer, datatype), rects in boxes.items():
        index = layout.layer(layer, datatype)
        for x1, y1, x2, y2 in rects:
            cell.shapes(index).insert(kdb.Box(x1, y1, x2, y2))
    path.parent.mkdir(parents=True, exist_ok=True)
    layout.write(str(path))


@pytest.fixture
def roots(tmp_path: Path) -> tuple[Path, Path, Path]:
    old, new, out = tmp_path / "old", tmp_path / "new", tmp_path / "out"
    old.mkdir()
    new.mkdir()
    return old, new, out


def run(module_args: list[str], monkeypatch: pytest.MonkeyPatch) -> int:
    monkeypatch.setattr(sys, "argv", ["gds_xor_report.py", *module_args])
    return gds_xor_report.main()


def compare(old: Path, new: Path, relpath: str = "a.gds"):
    return gds_xor_report.compare_file(old / relpath, new / relpath, relpath)


def test_identical_layouts_report_no_difference(roots):
    old, new, _ = roots
    boxes = {(1, 0): [(0, 0, 1000, 1000)]}
    write_gds(old / "a.gds", boxes)
    write_gds(new / "a.gds", boxes)

    diff, xor_layout, plots = compare(old, new)

    assert not diff.has_diff
    assert xor_layout is None
    assert plots == {}


def test_hierarchy_is_flattened_before_comparison(roots):
    """The same geometry drawn flat and via an instance must compare equal."""
    old, new, _ = roots

    flat = kdb.Layout()
    flat.dbu = 0.001
    top = flat.create_cell("TOP")
    top.shapes(flat.layer(1, 0)).insert(kdb.Box(0, 0, 1000, 1000))
    flat.write(str(old / "a.gds"))

    nested = kdb.Layout()
    nested.dbu = 0.001
    child = nested.create_cell("CHILD")
    child.shapes(nested.layer(1, 0)).insert(kdb.Box(0, 0, 1000, 1000))
    parent = nested.create_cell("TOP")
    parent.insert(kdb.CellInstArray(child.cell_index(), kdb.Trans()))
    nested.write(str(new / "a.gds"))

    diff, _, _ = compare(old, new)

    assert not diff.has_diff


def test_added_geometry_is_reported_with_area(roots):
    old, new, _ = roots
    write_gds(old / "a.gds", {(1, 0): [(0, 0, 1000, 1000)]})
    write_gds(new / "a.gds", {(1, 0): [(0, 0, 2000, 1000)]})

    diff, xor_layout, plots = compare(old, new)

    assert diff.has_diff
    assert diff.status == "modified"
    (layer,) = diff.cells[0].layers
    assert layer.layer == "1/0"
    # 1 um x 1 um of new material, nothing taken away.
    assert layer.added_um2 == pytest.approx(1.0)
    assert layer.removed_um2 == pytest.approx(0.0)
    assert layer.total_um2 == pytest.approx(1.0)
    assert xor_layout is not None
    assert plots


def test_removed_geometry_is_reported_separately_from_added(roots):
    old, new, _ = roots
    write_gds(old / "a.gds", {(1, 0): [(0, 0, 2000, 1000)]})
    write_gds(new / "a.gds", {(1, 0): [(1000, 0, 4000, 1000)]})

    diff, _, _ = compare(old, new)

    (layer,) = diff.cells[0].layers
    assert layer.removed_um2 == pytest.approx(1.0)
    assert layer.added_um2 == pytest.approx(2.0)
    assert layer.total_um2 == pytest.approx(3.0)


def test_layers_without_a_difference_are_omitted(roots):
    old, new, _ = roots
    write_gds(old / "a.gds", {(1, 0): [(0, 0, 1000, 1000)], (2, 0): [(0, 0, 500, 500)]})
    write_gds(new / "a.gds", {(1, 0): [(0, 0, 1000, 2000)], (2, 0): [(0, 0, 500, 500)]})

    diff, _, _ = compare(old, new)

    reported = [layer.layer for layer in diff.cells[0].layers]
    assert reported == ["1/0"]


def test_layer_present_on_only_one_side_is_reported(roots):
    old, new, _ = roots
    write_gds(old / "a.gds", {(1, 0): [(0, 0, 1000, 1000)]})
    write_gds(
        new / "a.gds", {(1, 0): [(0, 0, 1000, 1000)], (5, 3): [(0, 0, 1000, 1000)]}
    )

    diff, _, _ = compare(old, new)

    (layer,) = diff.cells[0].layers
    assert layer.layer == "5/3"
    assert layer.added_um2 == pytest.approx(1.0)


def test_added_file_treats_the_old_side_as_empty(roots):
    old, new, _ = roots
    write_gds(new / "a.gds", {(1, 0): [(0, 0, 1000, 1000)]})

    diff, _, _ = compare(old, new)

    assert diff.status == "added"
    (layer,) = diff.cells[0].layers
    assert layer.added_um2 == pytest.approx(1.0)
    assert layer.removed_um2 == pytest.approx(0.0)


def test_deleted_file_treats_the_new_side_as_empty(roots):
    old, new, _ = roots
    write_gds(old / "a.gds", {(1, 0): [(0, 0, 1000, 1000)]})

    diff, _, _ = compare(old, new)

    assert diff.status == "deleted"
    (layer,) = diff.cells[0].layers
    assert layer.removed_um2 == pytest.approx(1.0)


def test_renamed_lone_top_cell_is_paired_and_noted(roots):
    old, new, _ = roots
    write_gds(old / "a.gds", {(1, 0): [(0, 0, 1000, 1000)]}, cell_name="OLD_TOP")
    write_gds(new / "a.gds", {(1, 0): [(0, 0, 2000, 1000)]}, cell_name="NEW_TOP")

    diff, _, _ = compare(old, new)

    assert "renamed" in diff.note
    assert diff.cells[0].cell == "OLD_TOP -> NEW_TOP"
    # Paired, so only the extra 1 um^2 shows up - not a full delete plus add.
    (layer,) = diff.cells[0].layers
    assert layer.added_um2 == pytest.approx(1.0)
    assert layer.removed_um2 == pytest.approx(0.0)


def test_differing_database_units_are_rescaled(roots):
    """Same physical square, different dbu on each side: no difference."""
    old, new, _ = roots

    coarse = kdb.Layout()
    coarse.dbu = 0.01
    coarse.create_cell("TOP").shapes(coarse.layer(1, 0)).insert(kdb.Box(0, 0, 100, 100))
    coarse.write(str(old / "a.gds"))

    fine = kdb.Layout()
    fine.dbu = 0.001
    fine.create_cell("TOP").shapes(fine.layer(1, 0)).insert(kdb.Box(0, 0, 1000, 1000))
    fine.write(str(new / "a.gds"))

    diff, _, _ = compare(old, new)

    assert "database unit changed" in diff.note
    assert not diff.has_diff


def test_main_writes_report_xor_gds_and_summaries(roots, monkeypatch):
    old, new, out = roots
    write_gds(old / "a.gds", {(1, 0): [(0, 0, 1000, 1000)]})
    write_gds(new / "a.gds", {(1, 0): [(0, 0, 2000, 1000)]})

    assert (
        run(
            [
                "--old-root",
                str(old),
                "--new-root",
                str(new),
                "--outdir",
                str(out),
                "a.gds",
            ],
            monkeypatch,
        )
        == 0
    )

    assert (out / "report.pdf").exists()
    review = out / "xor" / "a.gds"
    assert review.exists()
    assert not (out / "xor" / "a.xor.gds").exists()
    assert not (out / "xor" / "a.old.gds").exists()
    assert not (out / "xor" / "a.new.gds").exists()
    layout = kdb.Layout()
    layout.read(str(review))
    assert sorted(cell.name for cell in layout.top_cells()) == [
        "TOP_NEW",
        "TOP_OLD",
        "TOP_XOR",
    ]
    assert _layer_area(layout, "TOP_OLD") == pytest.approx(1.0)
    assert _layer_area(layout, "TOP_NEW") == pytest.approx(2.0)
    assert _layer_area(layout, "TOP_XOR") == pytest.approx(1.0)

    payload = json.loads((out / "summary.json").read_text())
    assert payload[0]["file"] == "a.gds"
    assert payload[0]["cells"][0]["layers"][0]["added_um2"] == pytest.approx(1.0)

    summary = (out / "summary.md").read_text()
    assert "`a.gds`" in summary
    assert "gds-xor-report" in summary
    assert "`*_OLD`" in summary

    images = sorted(p.name for p in (out / "png").iterdir())
    assert images == ["a__TOP__1_0.png", "a__TOP__1_0__xor.png"]
    comment = (out / "comment.md").read_text()
    assert (
        "![a.gds TOP layer 1/0 old, new, and xor](IMAGE:png/a__TOP__1_0.png)"
        in comment
    )
    assert "![a.gds TOP layer 1/0 xor](IMAGE:png/a__TOP__1_0__xor.png)" in comment
    # The comment carries the table too, so it can be posted on its own.
    assert "`a.gds`" in comment


def test_main_still_writes_an_empty_report_when_nothing_differs(roots, monkeypatch):
    old, new, out = roots
    boxes = {(1, 0): [(0, 0, 1000, 1000)]}
    write_gds(old / "a.gds", boxes)
    write_gds(new / "a.gds", boxes)

    assert (
        run(
            [
                "--old-root",
                str(old),
                "--new-root",
                str(new),
                "--outdir",
                str(out),
                "a.gds",
            ],
            monkeypatch,
        )
        == 0
    )

    assert (out / "report.pdf").exists()
    assert not (out / "xor" / "a.gds").exists()
    assert "No XOR differences found" in (out / "summary.md").read_text()
    assert json.loads((out / "summary.json").read_text()) == []
    assert list((out / "png").iterdir()) == []
    assert "IMAGE:" not in (out / "comment.md").read_text()


def test_main_caps_the_number_of_embedded_images(roots, monkeypatch):
    old, new, out = roots
    write_gds(
        old / "a.gds", {(1, 0): [(0, 0, 1000, 1000)], (2, 0): [(0, 0, 1000, 1000)]}
    )
    # Layer 1/0 gains 1 um^2, layer 2/0 only 0.1: the cap must keep the larger.
    write_gds(
        new / "a.gds", {(1, 0): [(0, 0, 2000, 1000)], (2, 0): [(0, 0, 1100, 1000)]}
    )

    assert (
        run(
            [
                "--old-root",
                str(old),
                "--new-root",
                str(new),
                "--outdir",
                str(out),
                "--max-images",
                "1",
                "a.gds",
            ],
            monkeypatch,
        )
        == 0
    )

    # Both layers are still rendered to the PDF and to png/; only the comment
    # is capped, and it says how many it left out. A shown layer keeps both
    # pictures: the three-panel view and the separate XOR.
    assert len(list((out / "png").iterdir())) == 4
    comment = (out / "comment.md").read_text()
    assert comment.count("IMAGE:") == 2
    assert "IMAGE:png/a__TOP__1_0.png" in comment
    assert "IMAGE:png/a__TOP__1_0__xor.png" in comment
    assert "IMAGE:png/a__TOP__2_0" not in comment
    assert "1 further layer(s)" in comment


def test_capped_comment_keeps_the_largest_differences_in_report_order(tmp_path):
    images = [
        ("a.gds", "TOP", "1/0", "png/one.png", "png/one_xor.png", 0.5),
        ("a.gds", "TOP", "2/0", "png/two.png", "png/two_xor.png", 9.0),
        ("a.gds", "TOP", "3/0", "png/three.png", "png/three_xor.png", 4.0),
    ]
    path = tmp_path / "comment.md"

    assert gds_xor_report.write_comment("## table\n", images, path, 2) == 2

    body = path.read_text()
    # The two largest are kept, and 2/0 still precedes 3/0 as in the table.
    # Both pictures of a kept layer are posted; both of a dropped layer are not.
    assert "png/one.png" not in body
    assert "png/one_xor.png" not in body
    assert body.index("png/two.png") < body.index("png/two_xor.png")
    assert body.index("png/two_xor.png") < body.index("png/three.png")
    assert "The 2 largest differences are shown" in body
    assert "1 further layer(s)" in body


def test_write_comment_embeds_every_image_when_uncapped(tmp_path):
    images = [
        ("a.gds", "TOP", "1/0", "png/a__TOP__1_0.png", "png/a__TOP__1_0__xor.png", 1.0),
        ("b.gds", "TOP", "2/0", "png/b__TOP__2_0.png", "png/b__TOP__2_0__xor.png", 2.0),
    ]
    path = tmp_path / "comment.md"

    assert gds_xor_report.write_comment("## table\n", images, path, -1) == 2

    body = path.read_text()
    assert body.count("<details>") == 2
    assert body.count("IMAGE:") == 4
    assert "(IMAGE:png/b__TOP__2_0.png)" in body
    assert "(IMAGE:png/b__TOP__2_0__xor.png)" in body
    assert "further layer" not in body


def _library_diff(n_cells: int, cell_name: str = "CELL") -> list:
    m = gds_xor_report
    cells = [
        m.CellDiff(
            cell=f"{cell_name}_{i}",
            old_cell=None,
            new_cell=f"{cell_name}_{i}",
            layers=[
                m.LayerDiff(
                    layer="1/0",
                    added_um2=float(i),
                    removed_um2=0.0,
                    added_polygons=1,
                    removed_polygons=0,
                )
            ],
        )
        for i in range(n_cells)
    ]
    return [m.FileDiff(relpath="lib.gds", status="added", cells=cells)]


def test_summary_table_keeps_the_largest_rows_in_report_order(tmp_path):
    path = tmp_path / "summary.md"

    gds_xor_report.write_markdown(_library_diff(5), path, "art", max_rows=2)

    body = path.read_text()
    # CELL_4 and CELL_3 are the largest; CELL_3 still precedes CELL_4.
    assert "`CELL_0`" not in body
    assert "`CELL_2`" not in body
    assert body.index("`CELL_3`") < body.index("`CELL_4`")
    assert "The 2 largest of 5 differing layers are listed" in body


def test_summary_table_uncapped_lists_every_row(tmp_path):
    path = tmp_path / "summary.md"

    gds_xor_report.write_markdown(_library_diff(5), path, "art", max_rows=-1)

    body = path.read_text()
    assert all(f"`CELL_{i}`" in body for i in range(5))
    assert "largest of" not in body


def test_a_whole_new_library_still_fits_in_a_github_comment(tmp_path):
    # A new foundry library is thousands of (cell, layer) rows with long cell
    # names; posting them all made GitHub reject the comment with HTTP 422.
    summary = tmp_path / "summary.md"
    diffs = _library_diff(5000, cell_name="FOUNDRY_BB_" + "X" * 150)
    gds_xor_report.write_markdown(diffs, summary, "art", max_rows=-1)
    images = [
        (
            "lib.gds",
            f"FOUNDRY_BB_{i}",
            "1/0",
            f"png/{'n' * 200}.png",
            f"png/{'x' * 200}.png",
            1.0,
        )
        for i in range(12)
    ]
    comment = tmp_path / "comment.md"
    gds_xor_report.write_comment(summary.read_text(), images, comment, 12)

    assert len(comment.read_text()) < 65536
    assert "differing layers are listed" in comment.read_text()


def test_image_name_is_filesystem_safe():
    assert (
        gds_xor_report.image_name("tests/gds_ref/cross.gds", "TOP", "WG (1/0)")
        == "tests__gds_ref__cross__TOP__WG__1_0_.png"
    )


def test_image_name_caps_long_names():
    old = "die_with_pads_and_edge_couplers_S6200_8700_P250_NNone_NNone_PP100_ETPD150_Ppad_WLTrue_CSni_18be253f"
    new = old.replace("PP100", "PP110").replace("18be253f", "9ffc5be8")
    relpath = "tests/test_pdk.gds/gds_ref/die_with_pads_and_edge_couplers.gds"
    cell = f"{old}_-_{new}"
    names = {
        gds_xor_report.image_name(relpath, cell, "725_727"),
        gds_xor_report.image_name(relpath, cell, "725_727", "xor"),
        gds_xor_report.image_name(relpath, cell, "726_727"),
    }
    assert len(names) == 3
    for name in names:
        assert len(name.encode()) <= 255
        assert name.startswith("tests__test_pdk.gds__gds_ref__die_with_pads")
        assert name.endswith(".png")


def test_image_name_is_ascii_so_cap_holds_in_bytes():
    cell = "ring_µ_é" * 60
    name = gds_xor_report.image_name("a.gds", cell, "1_0")
    assert name.isascii()
    assert len(name.encode()) <= 255


def _layer_area(layout, cell_name: str, layer: int = 1, datatype: int = 0) -> float:
    cell = layout.cell(cell_name)
    region = kdb.Region(cell.begin_shapes_rec(layout.layer(layer, datatype)))
    return region.area() * layout.dbu**2


def test_layer_figures_are_old_new_xor_plus_a_zoomed_xor(roots):
    old, new, _ = roots
    write_gds(old / "a.gds", {(1, 0): [(0, 0, 1000, 1000)]})
    write_gds(new / "a.gds", {(1, 0): [(0, 0, 2000, 1000)]})
    _, _, plots = compare(old, new)
    data = plots[("TOP", "1/0")]

    combined = gds_xor_report.build_layer_figure("a.gds", "TOP", "1/0", data)
    zoomed = gds_xor_report.build_xor_figure("a.gds", "TOP", "1/0", data)
    try:
        assert [axis.get_title() for axis in combined.axes] == ["old", "new", "xor"]
        assert [axis.get_title() for axis in zoomed.axes] == ["xor"]
        # The three panels share a viewport; the separate XOR is zoomed tighter.
        combined_span = combined.axes[2].get_xlim()[1] - combined.axes[2].get_xlim()[0]
        zoomed_span = zoomed.axes[0].get_xlim()[1] - zoomed.axes[0].get_xlim()[0]
        assert zoomed_span < combined_span
    finally:
        gds_xor_report.plt.close(combined)
        gds_xor_report.plt.close(zoomed)


def test_review_gds_scales_an_old_hierarchy_into_the_new_database_unit(roots):
    """A child cell drawn at a coarser dbu still measures 1 um after merging."""
    old, new, _ = roots

    coarse = kdb.Layout()
    coarse.dbu = 0.01
    child = coarse.create_cell("CHILD")
    child.shapes(coarse.layer(1, 0)).insert(kdb.Box(0, 0, 100, 100))
    top = coarse.create_cell("TOP")
    # 100 dbu at 0.01 um is a 1 um placement offset, which must survive the rescale.
    top.insert(kdb.CellInstArray(child.cell_index(), kdb.Trans(kdb.Vector(100, 0))))
    coarse.write(str(old / "a.gds"))

    fine = kdb.Layout()
    fine.dbu = 0.001
    fine.create_cell("TOP").shapes(fine.layer(1, 0)).insert(kdb.Box(0, 0, 2000, 1000))
    fine.write(str(new / "a.gds"))

    _, xor_layout, _ = compare(old, new)
    dest = old.parent / "review.gds"
    gds_xor_report.write_review_gds(dest, old / "a.gds", new / "a.gds", xor_layout)

    layout = kdb.Layout()
    layout.read(str(dest))
    assert layout.dbu == pytest.approx(0.001)
    old_cell = layout.cell("TOP_OLD")
    old_region = kdb.Region(old_cell.begin_shapes_rec(layout.layer(1, 0)))
    assert old_region.area() * layout.dbu**2 == pytest.approx(1.0)
    assert old_region.bbox().left * layout.dbu == pytest.approx(1.0)
    assert _layer_area(layout, "TOP_OLD") == pytest.approx(1.0)
    assert _layer_area(layout, "TOP_NEW") == pytest.approx(2.0)
    # The extra 1 um x 1 um on the new side, and nothing removed.
    assert _layer_area(layout, "TOP_XOR") == pytest.approx(1.0)


def test_added_file_omits_the_old_cell_from_the_review_gds(roots, monkeypatch):
    _old, new, out = roots
    write_gds(new / "a.gds", {(1, 0): [(0, 0, 1000, 1000)]})

    assert (
        run(
            [
                "--old-root",
                str(_old),
                "--new-root",
                str(new),
                "--outdir",
                str(out),
                "a.gds",
            ],
            monkeypatch,
        )
        == 0
    )

    layout = kdb.Layout()
    layout.read(str(out / "xor" / "a.gds"))
    assert sorted(cell.name for cell in layout.top_cells()) == ["TOP_NEW", "TOP_XOR"]


def test_xor_gds_keeps_shapes_on_their_original_layer(roots):
    old, new, _ = roots
    write_gds(old / "a.gds", {(7, 2): [(0, 0, 1000, 1000)]})
    write_gds(new / "a.gds", {(7, 2): [(0, 0, 2000, 1000)]})

    _, xor_layout, _ = compare(old, new)

    assert xor_layout is not None
    assert [str(info) for info in xor_layout.layer_infos()] == ["7/2"]
    (top,) = xor_layout.top_cells()
    assert top.name == "TOP_XOR"
    region = kdb.Region(top.begin_shapes_rec(xor_layout.layer(7, 2)))
    assert region.area() * xor_layout.dbu**2 == pytest.approx(1.0)


def test_slugify_flattens_nested_reference_paths():
    assert (
        gds_xor_report.slugify("tests/test_x.gds/gds_ref/cross.gds")
        == "tests__test_x.gds__gds_ref__cross"
    )


def test_ellipsize_keeps_the_tail():
    assert gds_xor_report.ellipsize("short", 10) == "short"
    assert gds_xor_report.ellipsize("abcdefghij", 6) == "...hij"
