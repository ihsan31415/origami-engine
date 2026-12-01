"""Tests for the crease-pattern plotting helpers."""

from __future__ import annotations

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import pytest

from origami_engine import (
    Crease,
    build_pattern,
    plot_creases,
    plot_pattern,
)


@pytest.fixture(autouse=True)
def _close_figures():
    yield
    plt.close("all")


def test_plot_creases_draws_onto_supplied_axis(default_creases):
    fig, ax = plt.subplots()
    returned = plot_creases(default_creases, ax)
    assert returned is ax
    # One line per crease, on the axis that was passed in.
    assert len(ax.lines) == len(default_creases)
    assert len(fig.axes) == 1


def test_plot_creases_creates_its_own_axes_when_omitted(default_creases):
    ax = plot_creases(default_creases)
    assert ax in plt.gcf().axes
    assert len(ax.lines) == len(default_creases)


def test_plot_creases_leaves_other_axes_untouched(default_creases):
    _fig, axes = plt.subplots(1, 2)
    plot_creases(default_creases, axes[0])
    assert len(axes[0].lines) == len(default_creases)
    assert len(axes[1].lines) == 0
    assert len(axes[1].texts) == 0


def test_plot_creases_colours_by_fold_direction():
    creases = [
        Crease((0.0, 0.0), (1.0, 0.0), 0.5),  # valley
        Crease((0.0, 1.0), (1.0, 1.0), -0.5),  # mountain
    ]
    _fig, ax = plt.subplots()
    plot_creases(creases, ax)
    assert ax.lines[0].get_color() == "royalblue"
    assert ax.lines[1].get_color() == "crimson"


def test_plot_creases_draws_passive_hinges_faintly():
    creases = [
        Crease((0.0, 0.0), (1.0, 0.0), 0.5),  # valley
        Crease((0.0, 0.5), (1.0, 0.5), 0.0),  # passive morph hinge
    ]
    _fig, ax = plt.subplots()
    plot_creases(creases, ax, legend=True)
    passive = ax.lines[1]
    assert passive.get_linestyle() == ":"
    assert passive.get_color() == "0.55"
    assert passive.get_alpha() == pytest.approx(0.7)
    assert passive.get_linewidth() < ax.lines[0].get_linewidth()
    labels = [text.get_text() for text in ax.get_legend().get_texts()]
    assert "Passive (0°)" in labels


def test_plot_creases_overlays_require_pattern(default_creases, default_pattern):
    _fig, (plain, overlay) = plt.subplots(1, 2)
    plot_creases(default_creases, plain, pat=default_pattern)
    plot_creases(
        default_creases,
        overlay,
        pat=default_pattern,
        show_angles=True,
        show_face_numbers=True,
        show_loop_edges=True,
    )
    # Plain: no labels at all. Overlay: angle label + face number per crease/face.
    assert len(plain.texts) == 0
    expected = len(default_creases) + len(default_pattern.faces)
    assert len(overlay.texts) == expected
    # Loop edges are drawn as "x" markers on extra lines.
    loop_lines = [ln for ln in overlay.lines if ln.get_marker() == "x"]
    assert len(loop_lines) == len(default_pattern.loop_edges or [])


def test_plot_creases_title_defaults_and_override(default_creases):
    _fig, (a, b) = plt.subplots(1, 2)
    plot_creases(default_creases, a)
    plot_creases(default_creases, b, title="custom")
    assert a.get_title() == f"{len(default_creases)} creases"
    assert b.get_title() == "custom"


def test_plot_creases_fix_axes_sets_reference_limits(default_creases):
    _fig, (raw, fixed) = plt.subplots(1, 2)
    plot_creases(default_creases, raw)
    plot_creases(default_creases, fixed, fix_axes=True)
    assert fixed.get_xlim() == pytest.approx((-0.05, 1.05))
    assert fixed.get_ylim() == pytest.approx((-0.05, 1.05))
    assert fixed.get_aspect() == pytest.approx(1.0)
    # fix_axes hides the axis frame; without it the frame and ticks are shown.
    assert not fixed.axison
    assert raw.axison
    assert raw.get_aspect() == "auto"


def test_plot_pattern_still_opens_its_own_figure(default_creases, default_pattern):
    plot_pattern(default_creases, default_pattern)
    fig = plt.gcf()
    ax = fig.axes[0]
    title = ax.get_title()
    assert "45 faces" in title or f"{default_pattern.n_faces} faces" in title
    assert "loop edges" in title
    assert len(ax.texts) > len(default_creases)  # angle labels + face numbers

    plot_pattern(default_creases, None)
    assert plt.gcf().axes[0].get_title() == f"{len(default_creases)} creases"


def test_plot_pattern_reports_invalid_pattern():
    # A tiny triangle in the corner leaves a sliver face, which build_pattern rejects.
    bad = [
        Crease((0.0, 0.0), (0.01, 0.0), 0.1),
        Crease((0.01, 0.0), (0.0, 0.01), 0.1),
        Crease((0.0, 0.01), (0.0, 0.0), 0.1),
    ]
    pattern = build_pattern(bad)
    assert not pattern.valid
    plot_pattern(bad, pattern)
    title = plt.gcf().axes[0].get_title()
    assert "INVALID" in title
    assert pattern.reason in title
