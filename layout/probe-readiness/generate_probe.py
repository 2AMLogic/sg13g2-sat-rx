#!/usr/bin/env python3
"""Generate the layout-chain readiness probe cell (issue #185).

Non-claiming probe: a single throwaway-quality cell (`probe_readiness`)
that instances the PDK's own primitives -- one `npn13G2` HBT, one `cmim`
MIM capacitor, one `rsil` poly resistor -- wires each device pin out to a
labelled Metal1/Metal2/Metal5/TopMetal1 net, and surrounds everything with
a ptap guard ring. It is NOT the LNA layout and cites nothing.

The probe exists to exercise the klt layout chain (drc / extract / lvs /
ring-check / economy) against these device types for the first time in
this repo and record, per tool, what actually happens. See README.md.

Usage:
    python3 generate_probe.py [--pr-gds PATH] [--out PATH]

Only the `klayout` Python module (installed as klayout-tools' dependency)
is required; the script never opens a GUI.
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from toolchain_pin import ToolchainError, resolve_pr_gds

try:
    import klayout.db as kdb
except ImportError:
    sys.exit(
        "error: the `klayout` python module is required (it is a dependency "
        "of klayout-tools); run this script with the interpreter from that "
        "install, e.g. $(which klt)-adjacent venv python"
    )

from gds_helpers import (
    DBU_PER_UM,
    inst_at,
    label,
    place_ring_instances,
    read_primitives,
    write_subtree,
)

# --- SG13G2 drawing/purpose layers (GDS layer/datatype) -----------------
L_ACTIV = (1, 0)  # Activ.drawing
L_METAL1 = (8, 0)  # Metal1.drawing
L_METAL2 = (10, 0)  # Metal2.drawing
L_METAL5 = (67, 0)  # Metal5.drawing
L_TOPMETAL1 = (126, 0)  # TopMetal1.drawing
L_TEXT_M1 = (8, 25)  # Metal1.text   (curated deck's Metal1 label layer)
L_TEXT_M2 = (10, 25)  # Metal2.text
L_TEXT_M5 = (67, 25)  # Metal5.text
L_TEXT_TM1 = (126, 25)  # TopMetal1.text

# PDK primitive cells this probe instances (from sg13g2_pr.gds)
PR_CELLS = ("npn13G2", "cmim", "rsil", "ptap")


def rect(cell, layer, x1, y1, x2, y2):
    cell.shapes(cell.layout().layer(*layer)).insert(
        kdb.DBox(x1, y1, x2, y2)
    )


def place_ring(cell, ptap_cell_name):
    """Guard ring: `ptap` instances abutting along a rectangular path.

    ptap cell local layout (from sg13g2_pr.gds, um): Activ (0,0)-(0.78,0.78),
    Metal1 pin (0.09,0.09)-(0.69,0.69), pSD (-0.03,-0.03)-(0.81,0.81).
    Instance pitch is exactly the Activ width so Activ/pSD squares abut and
    merge into a closed annulus on each layer.
    """
    pitch = 0.78
    # bottom-row ptap origins run x in [-6, -6+55*pitch]; N_X origins
    left = -6.0
    bottom = -12.0
    n_x = 56  # ptaps per horizontal row
    n_y = 41  # ptaps per vertical column
    right, top, count = place_ring_instances(
        cell, ptap_cell_name, left, bottom, n_x, n_y, pitch
    )

    # Metal1 band tying every ptap's Metal1 pin together (4 overlapping
    # rectangles -> one merged ring). Slightly overhangs the ptap row so
    # every pin (0.09..0.69 relative to each origin) is fully covered.
    ov = 0.05
    w_lo = 0.95  # band width
    rect(cell, L_METAL1, left - ov, bottom - ov, right + pitch + ov, bottom + w_lo)
    rect(cell, L_METAL1, left - ov, top + pitch - w_lo, right + pitch + ov, top + pitch + ov)
    rect(cell, L_METAL1, left - ov, bottom - ov, left + w_lo, top + pitch + ov)
    rect(cell, L_METAL1, right + pitch - w_lo, bottom - ov, right + pitch + ov, top + pitch + ov)
    label(cell, L_TEXT_M1, "GND", 2.0, bottom + 0.4)
    return dict(left=left, bottom=bottom, top=top, right=right, n=count)


def build(pr_gds, out_path):
    ly = read_primitives(pr_gds, PR_CELLS)
    top = ly.create_cell("probe_readiness")

    # --- devices ---------------------------------------------------------
    # npn13G2 at origin: pins E=Metal1(-0.965,-1.26..-1.02),
    # B=Metal1(-0.915,1.01..1.25), C=Metal2(-0.745,-0.78..0.77) (local um)
    top.insert(inst_at(top, "npn13G2", 0.0, 0.0))
    # cmim at (14,0): top plate = TopMetal1 (local 0.345..6.645),
    # bottom plate = Metal5 (local -0.6..7.59)
    top.insert(inst_at(top, "cmim", 14.0, 0.0))
    # rsil at (30,0): pins A=Metal1(0.57..0.83), B=Metal1(-0.33..-0.07)
    top.insert(inst_at(top, "rsil", 30.0, 0.0))

    # --- wiring (overlap every device pin with positive area) ------------
    # npn emitter: Metal1 south, labelled net "E"
    rect(top, L_METAL1, -0.965, -6.0, 0.975, -1.0)
    label(top, L_TEXT_M1, "E", 0.0, -5.0)
    # npn base: Metal1 north, net "B"
    rect(top, L_METAL1, -0.915, 1.1, 0.925, 5.0)
    label(top, L_TEXT_M1, "B", 0.0, 4.5)
    # npn collector: Metal2 east, net "C"
    rect(top, L_METAL2, 0.745, -0.3, 6.0, 0.3)
    label(top, L_TEXT_M2, "C", 5.5, 0.15)

    # cmim top plate: extend its TopMetal1 plate east (min TM1 width 2 um)
    rect(top, L_TOPMETAL1, 20.0, 3.0, 26.0, 5.0)
    label(top, L_TEXT_TM1, "CT", 25.0, 4.0)
    # cmim bottom plate: Metal5 route from the plate rim east
    rect(top, L_METAL5, 21.0, 5.5, 26.0, 7.5)
    label(top, L_TEXT_M5, "CB", 25.0, 6.5)

    # rsil terminals: Metal1 north/south
    rect(top, L_METAL1, 29.9, 0.57, 30.6, 3.5)
    label(top, L_TEXT_M1, "RA", 30.3, 3.0)
    rect(top, L_METAL1, 29.9, -3.5, 30.6, -0.07)
    label(top, L_TEXT_M1, "RB", 30.3, -3.0)

    # --- guard ring -------------------------------------------------------
    ring = place_ring(top, "ptap")

    write_subtree(top, out_path)

    bb = top.bbox()
    print(f"pr_gds: {pr_gds}")
    print(f"wrote:  {out_path}")
    print(f"top:    {top.name}  bbox_um: ({bb.left / DBU_PER_UM}, {bb.bottom / DBU_PER_UM})"
          f" .. ({bb.right / DBU_PER_UM}, {bb.top / DBU_PER_UM})")
    print(f"ring:   {ring['n']} ptap instances, x {ring['left']}..{ring['right'] + 0.78},"
          f" y {ring['bottom']}..{ring['top'] + 0.78}")
    print("nets:   E B C CT CB RA RB GND (labels on Metal1/Metal2/Metal5/TopMetal1 text layers)")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--pr-gds", default=None,
                    help="path to sg13g2_pr.gds (default: search PDK_ROOT, "
                         "PDK_PATH, then standard install locations)")
    ap.add_argument("--out", default=None,
                    help="output GDS path (default: probe.gds next to this script)")
    args = ap.parse_args()
    out = args.out or os.path.join(os.path.dirname(os.path.abspath(__file__)), "probe.gds")
    try:
        build(resolve_pr_gds(args.pr_gds), out)
    except ToolchainError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
