"""Exercise the layout generators' PDK preflight without a host PDK or KLayout."""

import runpy
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

LAYOUT = Path(__file__).resolve().parents[3] / "layout"
with patch.object(sys, "path", [str(LAYOUT), *sys.path]):
    import toolchain_pin as pin


def primitive_in(root):
    stream = root / pin.PDK_SUBTREE / pin.PR_GDS_RELPATH
    stream.parent.mkdir(parents=True)
    stream.touch()
    return stream


def test_install_precedence_including_legacy_fallback(tmp_path, monkeypatch):
    home = tmp_path / "home"
    configured = tmp_path / "configured"
    alternate = tmp_path / "alternate"
    system = tmp_path / "system"
    legacy = tmp_path / "legacy"
    roots = [configured, alternate, home / "share/pdk", system, legacy]
    monkeypatch.setenv("PDK_ROOT", str(configured))
    monkeypatch.setenv("PDK_PATH", str(alternate))
    monkeypatch.setenv("HOME", str(home))
    # Relocate absolute defaults into the fixture, preserving the resolver's order.
    relocated = {"/usr/share/pdk": system, "/home/ubuntu/share/pdk": legacy}
    candidates = tuple(relocated.get(path, path) for path in pin.PDK_ROOT_CANDIDATES)
    monkeypatch.setattr(pin, "PDK_ROOT_CANDIDATES", candidates)
    streams = [primitive_in(root) for root in roots]
    for root, stream in zip(roots, streams):
        assert pin.resolve_pr_gds() == str(stream)
        (root / pin.PDK_SUBTREE).rename(root / "removed-install")


def test_missing_selected_stream_is_an_error(tmp_path, monkeypatch):
    root = tmp_path / "configured"
    (root / pin.PDK_SUBTREE).mkdir(parents=True)
    primitive_in(tmp_path / "alternate")
    monkeypatch.setenv("PDK_ROOT", str(root))
    monkeypatch.setenv("PDK_PATH", str(tmp_path / "alternate"))

    with pytest.raises(pin.ToolchainError) as error:
        pin.resolve_pr_gds()
    assert str(root / pin.PDK_SUBTREE / pin.PR_GDS_RELPATH) in str(error.value)


def test_explicit_stream_overrides_configured_install(tmp_path, monkeypatch):
    primitive_in(tmp_path / "configured")
    monkeypatch.setenv("PDK_ROOT", str(tmp_path / "configured"))
    explicit = tmp_path / "override.gds"
    explicit.touch()
    assert pin.resolve_pr_gds(str(explicit)) == str(explicit)
    with pytest.raises(pin.ToolchainError, match="--pr-gds not found"):
        pin.resolve_pr_gds(str(tmp_path / "absent.gds"))


@pytest.mark.parametrize(
    ("script", "missing_cells"),
    [
        ("probe-readiness/generate_probe.py", "npn13G2, cmim, rsil, ptap"),
        ("lna_stage1/generate.py", "npn13G2, ptap"),
    ],
)
def test_generators_read_configured_stream_and_report_missing_cells(
    script, missing_cells, tmp_path, monkeypatch, capsys
):
    stream = primitive_in(tmp_path / "configured")
    primitive_in(tmp_path / "home/share/pdk")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PDK_ROOT", str(tmp_path / "configured"))
    script = LAYOUT / script
    out = tmp_path / "out.gds"
    monkeypatch.setattr(sys, "argv", [str(script), "--out", str(out)])

    layout = Mock()
    layout.cell.return_value = None
    db = SimpleNamespace(Layout=lambda: layout)
    with (
        patch.dict(sys.modules, {"klayout": SimpleNamespace(db=db), "klayout.db": db}),
        patch.object(sys, "path", [str(script.parent), *sys.path]),
        pytest.raises(SystemExit) as exit_status,
    ):
        runpy.run_path(str(script), run_name="__main__")
    layout.read.assert_called_once_with(str(stream))
    assert exit_status.value.code == 1
    assert f"required cell(s): {missing_cells}" in capsys.readouterr().err
    layout.create_cell.assert_not_called()
    assert not out.exists()
