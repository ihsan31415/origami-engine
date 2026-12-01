"""Crease-pattern plotting utilities.

Reference-style line plot of a crease pattern:

- Background sheet rectangle (0,0)-(S,S), light gray fill, black edge
- Mountain folds (angle < 0): crimson dashed lines
- Valley folds (angle > 0): royal blue dash-dot lines
- Passive hinges (angle = 0): faint grey dotted lines (morph bridges)
- Each crease labelled with its fold angle in degrees at its midpoint
- Face indices drawn in gray at each polygon's representative point
- Loop edges marked with black "x" at their midpoints
- Legend at lower centre; axes limited to [-0.05S, 1.05S] with equal aspect
- Title: "{N} creases | {M} faces | {K} loop edges (x)"

Supports two calling conventions:

1. ``plot_pattern(creases)`` — plot from a raw crease list.
2. ``plot_pattern(creases, pat)`` — plot from a validated :class:`Pattern`.
"""

from __future__ import annotations

import numpy as np
from matplotlib import pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Rectangle

from .constants import S
from .types import Crease, Pattern


def plot_creases(
    creases: list[Crease],
    ax: plt.Axes | None = None,
    *,
    pat: Pattern | None = None,
    title: str | None = None,
    show_angles: bool = False,
    show_face_numbers: bool = False,
    show_loop_edges: bool = False,
    fix_axes: bool = False,
    legend: bool = False,
) -> plt.Axes:
    """Draw a crease pattern onto a matplotlib axes.

    Unlike :func:`plot_pattern`, which creates its own figure and calls
    ``plt.show()``, this helper draws onto an existing ``ax`` so several
    patterns can be arranged in one grid (e.g. every individual of a
    population). With ``ax=None`` a new figure is created and returned.

    The style matches the reference plot: the sheet is a light grey square,
    mountain folds are crimson dashed, valley folds are royal blue dash-dot.

    Parameters
    ----------
    creases:
        Creases to draw.
    ax:
        Target axes. A new figure is created when omitted.
    pat:
        Optional validated :class:`~origami_engine.types.Pattern`. Enables the
        face-number and loop-edge overlays when their flags are set.
    title:
        Title for the axes. Defaults to ``"{N} creases"``.
    show_angles:
        Label each crease with its fold angle in degrees at its midpoint.
    show_face_numbers:
        Write each face index at the face's representative point (needs *pat*).
    show_loop_edges:
        Mark loop-edge midpoints with a black ``x`` (needs *pat*).
    fix_axes:
        Apply the reference limits ``[-0.05S, 1.05S]``, equal aspect and hide
        the axis frame. Useful for equal-sized grid cells.
    legend:
        Add the Mountain / Valley legend below the axes.

    Returns
    -------
    matplotlib.axes.Axes
        The axes that were drawn on.
    """
    if ax is None:
        _fig, ax = plt.subplots(figsize=(6, 6))

    ax.add_patch(Rectangle((0, 0), S, S, fc="#f4f4f4", ec="k", lw=2))

    has_passive = False
    for c in creases:
        passive = abs(c.angle) <= 1e-12
        valley = c.angle > 0
        if passive:
            # Passive hinges carry a structural edge but no fold.  Draw them
            # faintly so the moving geometry is visible without competing with
            # the mountain/valley folds that are actually fading.
            has_passive = True
            ax.plot(
                [c.p1[0], c.p2[0]],
                [c.p1[1], c.p2[1]],
                color="0.55",
                ls=":",
                lw=0.9,
                alpha=0.7,
            )
        else:
            ax.plot(
                [c.p1[0], c.p2[0]],
                [c.p1[1], c.p2[1]],
                color="royalblue" if valley else "crimson",
                ls="-." if valley else "--",
                lw=2.5,
            )
        if show_angles:
            m = ((c.p1[0] + c.p2[0]) / 2, (c.p1[1] + c.p2[1]) / 2)
            ax.text(
                m[0],
                m[1],
                f"{np.degrees(abs(c.angle)):.0f}°",
                fontsize=8,
                ha="center",
                bbox={"fc": "white", "ec": "none", "alpha": 0.7, "pad": 1},
            )

    if pat is not None and pat.valid:
        faces = pat.faces or []
        edges = pat.edges or []
        if show_face_numbers:
            for i, f in enumerate(faces):
                p = f.representative_point()
                ax.text(p.x, p.y, str(i), color="gray", ha="center", fontsize=9)
        if show_loop_edges:
            for k in pat.loop_edges or []:
                e = edges[k]
                ax.plot(
                    (e["p"][0] + e["q"][0]) / 2,
                    (e["p"][1] + e["q"][1]) / 2,
                    "kx",
                    ms=9,
                )

    if legend:
        handles = [
            Line2D([], [], color="crimson", ls="--", label="Mountain"),
            Line2D([], [], color="royalblue", ls="-.", label="Valley"),
        ]
        if has_passive:
            handles.append(Line2D([], [], color="0.55", ls=":", lw=0.9, alpha=0.7, label="Passive (0°)"))
        ax.legend(
            handles=handles,
            loc="lower center",
            ncol=len(handles),
            bbox_to_anchor=(0.5, -0.12),
        )

    if fix_axes:
        ax.set_xlim(-0.05 * S, 1.05 * S)
        ax.set_ylim(-0.05 * S, 1.05 * S)
        ax.set_aspect("equal")
        ax.axis("off")

    ax.set_title(title if title is not None else f"{len(creases)} creases", fontsize=10)
    return ax


def plot_pattern(creases: list[Crease], pat: Pattern | None = None) -> None:
    """Plot a crease pattern.

    Parameters
    ----------
    creases:
        List of :class:`~origami_engine.types.Crease` objects describing the
        crease segments.
    pat:
        Optional :class:`~origami_engine.types.Pattern` object returned by
        :func:`~origami_engine.geometry.build_pattern`.  When provided and
        valid, face indices and loop-edge markers are added to the axes and
        the title includes the face/loop-edge counts.

    Returns
    -------
    None
        The figure is displayed with :func:`matplotlib.pyplot.show`.  Under a
        non-interactive backend (e.g. Agg) ``show()`` does not block, so
        callers can still grab the current figure via
        :func:`matplotlib.pyplot.gcf` and save it to PNG.

    Notes
    -----
    The visual style matches the reference plot:

    - **Mountain** folds → crimson dashed lines
    - **Valley** folds → royal blue dash-dot lines
    - Crease labels → actual fold angle in degrees at each midpoint
    - Face numbers → gray at each polygon's representative point
    - Loop edges → black "x" at each edge midpoint
    - Axes → limits [-0.05S, 1.05S] × [-0.05S, 1.05S], equal aspect
    - Legend → Mountain / Valley at lower centre
    - Title → ``"{N} creases | {M} faces | {K} loop edges (x)"`` when *pat*
      is valid, otherwise ``"{N} creases [ | INVALID: reason]"``
    """
    title = f"{len(creases)} creases"
    if pat is not None and pat.valid:
        title += f" | {len(pat.faces or [])} faces | {len(pat.loop_edges or [])} loop edges (x)"
    elif pat is not None:
        title += f" | INVALID: {pat.reason}"

    _fig, ax = plt.subplots(figsize=(6, 6))
    plot_creases(
        creases,
        ax,
        pat=pat,
        title=title,
        show_angles=True,
        show_face_numbers=True,
        show_loop_edges=True,
        fix_axes=True,
        legend=True,
    )
    ax.axis("on")  # plot_pattern shows the axes frame and ticks
    plt.show()
