"""Unit fence for the pinned-PDK LVS runset resolver in ``layout/toolchain_pin.py``
(issue #342).

These run in CI (the evidence-formats job collects ``.github/scripts/tests``)
with no PDK, no klt and no klayout: the resolver is standard library only, and
each case builds the piece of a PDK root it needs under a temporary directory.

``layout/lna_stage1/run_checks.sh`` resolves the PDK's own LVS runset through
``toolchain_pin.py --print-lvs-runset`` before it writes any record, because
the runset-engine compare is evidence only if the deck is the pinned
install's. Two silent wrong answers would spoil that: resolving a runset from
some other install on the host, or failing without naming what is missing.
Both paths are pinned here.
"""

from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "layout"))

import toolchain_pin


def runset_in(root):
    """The runset path the resolver should return for a PDK ``root``."""
    return str(root / toolchain_pin.PDK_SUBTREE / toolchain_pin.LVS_RUNSET_RELPATH)


@contextlib.contextmanager
def pdk_root(*relpaths):
    """A temporary PDK root holding an (empty) file at each of ``relpaths``,
    exported as ``$PDK_ROOT`` for the duration of the block."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for rel in relpaths:
            path = root / toolchain_pin.PDK_SUBTREE / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        with mock.patch.dict(os.environ, {"PDK_ROOT": str(root)}):
            yield root


class ResolveLvsRunset(unittest.TestCase):
    def test_resolves_the_runset_inside_the_pinned_root(self):
        with pdk_root(toolchain_pin.LVS_RUNSET_RELPATH) as root:
            self.assertEqual(toolchain_pin.resolve_lvs_runset(), runset_in(root))

    def test_a_root_without_the_runset_is_a_named_error_not_a_fallback(self):
        # The root holds the install subtree and the primitive GDS, so the pin
        # check itself passes, but no runset. The resolver must say so rather
        # than quietly take a runset from a default candidate root.
        with (
            pdk_root(toolchain_pin.PR_GDS_RELPATH),
            self.assertRaises(toolchain_pin.ToolchainError) as caught,
        ):
            toolchain_pin.resolve_lvs_runset()
        self.assertIn("sg13g2.lvs", str(caught.exception))


class PrintLvsRunsetCli(unittest.TestCase):
    def test_prints_the_resolved_path_and_exits_zero(self):
        out = io.StringIO()
        with (
            pdk_root(toolchain_pin.LVS_RUNSET_RELPATH) as root,
            contextlib.redirect_stdout(out),
        ):
            rc = toolchain_pin.main(["--print-lvs-runset"])
        self.assertEqual(rc, 0)
        self.assertEqual(out.getvalue().strip(), runset_in(root))

    def test_names_the_missing_runset_on_stderr_and_exits_one(self):
        out, err = io.StringIO(), io.StringIO()
        with (
            pdk_root(toolchain_pin.PR_GDS_RELPATH),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            rc = toolchain_pin.main(["--print-lvs-runset"])
        self.assertEqual(rc, 1)
        self.assertEqual(out.getvalue(), "")
        self.assertTrue(err.getvalue().startswith("error:"), err.getvalue())
        self.assertIn("sg13g2.lvs", err.getvalue())


if __name__ == "__main__":
    unittest.main()
