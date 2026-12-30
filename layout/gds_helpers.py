"""Common KLayout operations for generators using the SG13G2 primitive stream."""

import klayout.db as kdb

from toolchain_pin import require_pdk_cells

DBU_PER_UM = 1000


def read_primitives(pr_gds, required_cells):
    """Load the primitive stream and check the cells needed by this generator."""
    layout = kdb.Layout()
    layout.dbu = 1.0 / DBU_PER_UM
    layout.read(pr_gds)
    require_pdk_cells(layout, required_cells)
    return layout


def label(cell, layer, text, x, y):
    cell.shapes(cell.layout().layer(*layer)).insert(
        kdb.DText(text, kdb.DTrans(kdb.DTrans.R0, kdb.DVector(x, y)))
    )


def inst_at(cell, cell_name, x_um, y_um):
    """Build an instance at a micron position using an integer-DBU transform.

    Passing a DTrans to CellInstArray silently treats microns as DBUs.
    """
    offset = kdb.Vector(int(round(x_um * DBU_PER_UM)), int(round(y_um * DBU_PER_UM)))
    return kdb.CellInstArray(
        cell.layout().cell(cell_name).cell_index(), kdb.Trans(kdb.Trans.R0, offset)
    )


def place_ring_instances(cell, cell_name, left, bottom, n_x, n_y, pitch):
    """Fill the perimeter counterclockwise and return (right, top, count).

    The lower-left and upper-right coordinates refer to instance origins.
    """
    right = left + (n_x - 1) * pitch
    top = bottom + (n_y - 1) * pitch
    origins = []
    for i in range(n_x):  # bottom row, west to east
        origins.append((left + i * pitch, bottom))
    for j in range(1, n_y):  # right column, northwards
        origins.append((right, bottom + j * pitch))
    for i in range(1, n_x):  # top row, east to west
        origins.append((right - i * pitch, top))
    for j in range(1, n_y - 1):  # left column, southwards
        origins.append((left, top - j * pitch))
    for x, y in origins:
        cell.insert(inst_at(cell, cell_name, x, y))
    return right, top, len(origins)


def write_subtree(top, out_path):
    """Prune unused cells in descending index order and write a reproducible GDS."""
    layout = top.layout()
    keep = set(top.called_cells())
    keep.add(top.cell_index())
    unused = [c.cell_index() for c in layout.each_cell() if c.cell_index() not in keep]
    for index in sorted(unused, reverse=True):
        layout.delete_cell(index)

    options = kdb.SaveLayoutOptions()
    options.gds2_write_timestamps = False
    top.write(out_path, options)
