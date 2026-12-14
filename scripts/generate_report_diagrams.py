"""Generate code-grounded FieldVision AI Phase-II report diagrams (PNG + SVG)."""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
from matplotlib.patches import Circle, Ellipse, FancyArrowPatch, FancyBboxPatch, Polygon, Rectangle


OUT = Path(__file__).resolve().parents[1] / "report_diagrams"
OUT.mkdir(parents=True, exist_ok=True)

NAVY = "#17324D"
BLUE = "#EAF2FA"
TEAL = "#DDF3F0"
GOLD = "#FFF1D1"
LAVENDER = "#EEEAF8"
GREY = "#F1F4F7"
MID = "#627487"
INK = "#1B2938"
WHITE = "#FFFFFF"
TEAL_DARK = "#18877F"
GOLD_DARK = "#B27B12"


def canvas(title: str, subtitle: str, size: tuple[float, float] = (6.5, 6.0)):
    fig, ax = plt.subplots(figsize=size)
    fig.patch.set_facecolor(WHITE)
    ax.set_facecolor(WHITE)
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 100)
    ax.axis("off")
    ax.text(50, 96, title, ha="center", va="center", fontsize=15, weight="bold", color=NAVY)
    ax.text(50, 91, subtitle, ha="center", va="center", fontsize=8.5, color=MID)
    return fig, ax


def node(
    ax,
    x: float,
    y: float,
    w: float,
    h: float,
    title: str,
    body: str = "",
    *,
    fc: str = BLUE,
    ec: str = NAVY,
    title_size: float = 8.2,
    body_size: float = 7.1,
    lw: float = 1.5,
    radius: float = 1.7,
):
    title_size = min(title_size, 8.4)
    body_size = min(body_size, 7.2)
    patch = FancyBboxPatch(
        (x, y),
        w,
        h,
        boxstyle=f"round,pad=0.45,rounding_size={radius}",
        linewidth=lw,
        edgecolor=ec,
        facecolor=fc,
        zorder=2,
    )
    ax.add_patch(patch)
    cx = x + w / 2
    if body:
        ax.text(
            cx,
            y + h * 0.70,
            title,
            ha="center",
            va="center",
            fontsize=title_size,
            weight="bold",
            color=NAVY,
            linespacing=1.08,
            zorder=3,
        )
        ax.text(
            cx,
            y + h * 0.32,
            body,
            ha="center",
            va="center",
            fontsize=body_size,
            color=INK,
            linespacing=1.15,
            zorder=3,
        )
    else:
        ax.text(
            cx,
            y + h / 2,
            title,
            ha="center",
            va="center",
            fontsize=title_size,
            weight="bold",
            color=NAVY,
            linespacing=1.08,
            zorder=3,
        )
    return patch


def arrow(
    ax,
    start: tuple[float, float],
    end: tuple[float, float],
    label: str = "",
    *,
    color: str = NAVY,
    dashed: bool = False,
    label_offset: tuple[float, float] = (0, 2.0),
    rad: float = 0.0,
    lw: float = 1.55,
    label_size: float = 6.6,
):
    label_size = min(label_size, 6.8)
    ax.add_patch(
        FancyArrowPatch(
            start,
            end,
            arrowstyle="-|>",
            mutation_scale=14,
            linewidth=lw,
            color=color,
            linestyle="--" if dashed else "-",
            connectionstyle=f"arc3,rad={rad}",
            shrinkA=3,
            shrinkB=4,
            zorder=4,
        )
    )
    if label:
        mx, my = (start[0] + end[0]) / 2, (start[1] + end[1]) / 2
        ax.text(
            mx + label_offset[0],
            my + label_offset[1],
            label,
            ha="center",
            va="center",
            fontsize=label_size,
            color=INK,
            bbox={"facecolor": WHITE, "edgecolor": "none", "alpha": 0.88, "pad": 1.0},
            zorder=5,
        )


def save(fig, stem: str):
    fig.savefig(OUT / f"{stem}.png", dpi=300, facecolor=WHITE, bbox_inches="tight", pad_inches=0.16)
    fig.savefig(OUT / f"{stem}.svg", facecolor=WHITE, bbox_inches="tight", pad_inches=0.16)
    plt.close(fig)


def methodology():
    fig, ax = canvas(
        "FieldVision AI — Methodology Flowchart",
        "Frame-by-frame processing path reflected in the current implementation",
        size=(6.5, 7.3),
    )
    node(ax, 5, 74, 42, 14, "1. Start a source session", "API saves a pending session\nand queues a worker job", fc=BLUE)
    node(ax, 53, 74, 42, 14, "2. Acquire incoming frames", "Browser JPEG · uploaded video\nor enabled camera source", fc=BLUE)
    node(ax, 53, 53, 42, 14, "3. Read and decode each frame", "Worker reader supplies frames\nbrowser queue is bounded", fc=BLUE)
    node(ax, 5, 53, 42, 14, "4. Detect objects with YOLOv8", "Boxes · class labels\nconfidence scores", fc=TEAL)
    node(ax, 5, 32, 42, 14, "5. Track objects with Deep SORT", "Independent tracker maintains\nIDs for each session", fc=TEAL)
    node(ax, 53, 32, 42, 14, "6. Evaluate configured zones", "Crossing · entry / exit\nintrusion · loitering", fc=TEAL)

    arrow(ax, (47, 81), (53, 81))
    arrow(ax, (74, 74), (74, 67))
    arrow(ax, (53, 60), (47, 60))
    arrow(ax, (26, 53), (26, 46))
    arrow(ax, (47, 39), (53, 39))

    node(ax, 53, 8, 42, 16, "Persist metadata", "PostgreSQL stores detections\ntracks · events · sessions", fc=GOLD)
    node(ax, 5, 8, 42, 16, "Deliver live results", "Redis pub/sub → FastAPI WS\n→ React live monitor", fc=BLUE)
    arrow(ax, (74, 32), (74, 24))
    arrow(ax, (74, 32), (26, 24), rad=0.05)
    ax.text(50, 3, "Repeat for each frame until stop or end-of-stream. Analytics and exports query stored metadata; raw frames are not retained by default.", ha="center", va="center", fontsize=6.7, color=MID)
    save(fig, "01_methodology_flowchart")


def architecture():
    fig, ax = canvas(
        "FieldVision AI — System Architecture",
        "Separated web/API, queue, worker, and persistence responsibilities",
        size=(6.5, 6.4),
    )
    node(ax, 36, 78, 28, 10, "React browser app", "Sign in · live view\nAnalytics · exports", fc=BLUE)
    node(ax, 35, 56, 30, 12, "FastAPI", "REST + WebSockets\nNo AI inference here", fc=TEAL)
    node(ax, 7, 32, 26, 16, "Redis", "Jobs · frame queue\nOwners · stop · pub/sub", fc=LAVENDER)
    node(ax, 38, 32, 27, 16, "Python workers", "OpenCV · YOLOv8\nDeep SORT · zone rules", fc=GOLD)
    node(ax, 71, 32, 23, 16, "PostgreSQL", "Users · sources\nSessions · detections\nTracks · events", fc=BLUE)
    node(ax, 38, 8, 27, 13, "Video inputs", "File · RTSP\nLocal camera (optional)", fc=GREY)

    ax.add_patch(FancyArrowPatch((50, 68), (50, 78), arrowstyle="<|-|>", mutation_scale=12, linewidth=1.35, color=NAVY, zorder=4))
    ax.text(62, 73, "REST / live WS", ha="left", va="center", fontsize=6.4, color=INK, bbox={"facecolor": WHITE, "edgecolor": "none", "pad": 0.8}, zorder=5)
    ax.add_patch(FancyArrowPatch((27, 48), (38, 56), arrowstyle="<|-|>", mutation_scale=11, linewidth=1.3, color=NAVY, zorder=4))
    ax.text(34, 52, "jobs / frames / results", ha="center", va="center", fontsize=6.1, color=INK, bbox={"facecolor": WHITE, "edgecolor": "none", "pad": 0.7}, zorder=5)
    arrow(ax, (45, 56), (81, 48), "queries", label_offset=(2, 3), label_size=6.4)
    arrow(ax, (33, 42), (38, 42))
    arrow(ax, (38, 37), (33, 37))
    arrow(ax, (65, 40), (71, 40))
    arrow(ax, (51.5, 21), (51.5, 32), "reader", label_offset=(5, 0), label_size=6.2)
    ax.text(
        50,
        2.5,
        "PostgreSQL stores metadata. Raw frames are not retained by default; video recording is opt-in and needs server permission.",
        ha="center",
        va="center",
        fontsize=6.4,
        color=MID,
    )
    save(fig, "02_system_architecture")


def stick_actor(ax, x: float, y: float, label: str, side: str = "left"):
    ax.add_patch(Circle((x, y + 5), 1.8, fill=False, edgecolor=NAVY, linewidth=1.7, zorder=3))
    ax.plot([x, x], [y + 3.1, y - 3.8], color=NAVY, lw=1.7, zorder=3)
    ax.plot([x - 3.2, x + 3.2], [y + 1.2, y + 1.2], color=NAVY, lw=1.7, zorder=3)
    ax.plot([x, x - 2.8], [y - 3.8, y - 7.3], color=NAVY, lw=1.7, zorder=3)
    ax.plot([x, x + 2.8], [y - 3.8, y - 7.3], color=NAVY, lw=1.7, zorder=3)
    ax.text(x, y - 10, label, ha="center", va="top", fontsize=8.0, weight="bold", color=NAVY)


def use_case():
    fig, ax = canvas(
        "FieldVision AI — Use Case Diagram",
        "Capabilities exposed by the implemented application roles",
        size=(6.5, 6.5),
    )
    ax.add_patch(Rectangle((17, 8), 70, 80, fill=False, edgecolor=MID, linewidth=1.5, linestyle="--", zorder=1))
    ax.text(52, 86, "FieldVision AI System", ha="center", va="center", fontsize=9.5, weight="bold", color=NAVY)
    stick_actor(ax, 7, 55, "Standard user")
    stick_actor(ax, 96, 55, "Administrator")

    common = [
        ("Sign in / sign out", 73),
        ("Start / stop session", 59),
        ("View live detections / tracks", 45),
        ("View analytics and alerts", 31),
        ("Export metadata", 17),
    ]
    for label, y in common:
        ax.add_patch(Ellipse((38, y), 32, 9.5, facecolor=BLUE, edgecolor=NAVY, linewidth=1.1, zorder=2))
        ax.text(38, y, label, ha="center", va="center", fontsize=7.8, color=INK, zorder=3)
        ax.plot([10, 22.5], [55, y], color=MID, linewidth=1.0, zorder=1)

    admin_cases = [
        ("Manage sources", 71),
        ("Manage users / roles", 53),
        ("Configure zone rules", 35),
        ("Enable video recording", 17),
    ]
    for label, y in admin_cases:
        ax.add_patch(Ellipse((67, y), 28, 9.5, facecolor=GOLD, edgecolor=GOLD_DARK, linewidth=1.1, zorder=2))
        ax.text(67, y, label, ha="center", va="center", fontsize=7.8, color=INK, zorder=3)
        ax.plot([90, 83], [55, y], color=GOLD_DARK, linewidth=1.0, zorder=1)

    ax.text(
        52,
        3.8,
        "Administrators also have standard-user capabilities. Recording additionally requires ALLOW_RECORDING=true on the server.",
        ha="center",
        va="center",
        fontsize=6.7,
        color=MID,
    )
    save(fig, "03_use_case_diagram")


def sequence():
    fig, ax = canvas(
        "FieldVision AI — Sequence Diagram",
        "Session start → frame processing → live results → stop (vision pipeline = YOLOv8 + Deep SORT + zones)",
        size=(6.5, 7.8),
    )
    xs = [7, 24, 41, 58, 75, 93]
    participants = ["Browser", "API", "DB", "Redis", "Worker", "Vision"]
    for x, label in zip(xs, participants, strict=True):
        node(ax, x - 6.5, 80, 13, 7, label, fc=BLUE if x < 50 else TEAL, title_size=7.0, radius=1.0)
        ax.plot([x, x], [14, 79], color="#9AA9B8", linewidth=1.0, linestyle=(0, (3, 3)), zorder=0)

    def msg(i: int, j: int, y: float, label: str, *, reply: bool = False, size: float = 9.5):
        size = min(size, 6.8)
        ax.add_patch(
            FancyArrowPatch(
                (xs[i], y),
                (xs[j], y),
                arrowstyle="-|>" if not reply else "-",
                mutation_scale=12,
                linewidth=1.2,
                color=TEAL_DARK if reply else NAVY,
                linestyle="--" if reply else "-",
                shrinkA=2,
                shrinkB=2,
                zorder=3,
            )
        )
        ax.text(
            (xs[i] + xs[j]) / 2,
            y + 1.0,
            label,
            ha="center",
            va="bottom",
            fontsize=size,
            color=INK,
            bbox={"facecolor": WHITE, "edgecolor": "none", "alpha": 0.94, "pad": 0.8},
            zorder=4,
        )

    # Session creation and worker dispatch.
    msg(0, 1, 76, "POST /api/sessions")
    msg(1, 2, 72, "insert pending session")
    msg(2, 1, 68, "session id", reply=True)
    msg(1, 3, 64, "enqueue start job")
    msg(3, 4, 60, "pop job; claim owner")
    msg(4, 2, 56, "status = running")

    # Repeated per-frame work.
    ax.add_patch(Rectangle((4, 18), 92, 36, fill=False, edgecolor=TEAL_DARK, linewidth=1.0, linestyle="--", zorder=1))
    ax.text(5, 52.8, "loop — each processed frame", ha="left", va="center", fontsize=7.0, weight="bold", color=TEAL_DARK)
    ax.add_patch(FancyArrowPatch((xs[4], 51), (xs[4] + 3.8, 51), connectionstyle="arc3,rad=-1.2", arrowstyle="-|>", mutation_scale=10, linewidth=1.0, color=NAVY, zorder=3))
    ax.text(xs[4] + 5.0, 51, "read frame", ha="left", va="center", fontsize=6.6, color=INK, bbox={"facecolor": WHITE, "edgecolor": "none", "pad": 0.6}, zorder=4)
    msg(4, 5, 42, "detect + track + zones")
    msg(5, 4, 38, "confirmed tracks / boxes", reply=True)
    msg(4, 2, 34, "batch detections, tracks, events")
    msg(4, 3, 30, "publish result")
    msg(3, 1, 26, "Pub/Sub → live WS", reply=True)
    msg(1, 0, 22, "live result WS")
    ax.text(7, 19.2, "Browser renders boxes, IDs and metrics", ha="left", va="center", fontsize=6.6, color=MID)

    # Stop request and graceful flush.
    msg(0, 1, 13.5, "POST /sessions/{id}/stop")
    msg(1, 3, 10.0, "set stop flag")
    msg(3, 4, 6.5, "stop flag observed")
    msg(4, 2, 3.3, "flush + status = stopped")
    # A compact footer note preserves the bottom stop response without crowding the sequence.
    ax.text(
        50,
        1.1,
        "Browser camera: /ws/ingest → FastAPI → bounded Redis frame list.\nVideo / enabled live camera: worker readers; final status is saved to PostgreSQL.",
        ha="center",
        va="center",
        fontsize=6.0,
        color=MID,
    )
    save(fig, "04_sequence_diagram")


def deep_sort():
    fig, ax = canvas(
        "FieldVision AI — Deep SORT Tracking Flow",
        "MobileNet default · optional HSV histogram · one tracker per session · n_init=3 / max_age=30",
        size=(6.5, 6.8),
    )
    node(ax, 3, 68, 22, 18, "YOLOv8 output", "bbox · score\nclass id · label", fc=BLUE)
    node(ax, 31, 68, 22, 18, "Box conversion", "xyxy → xywh\nretain class / score", fc=GREY)
    node(ax, 59, 68, 38, 18, "Appearance feature", "MobileNet (default)\nHSV crop histogram (optional)", fc=TEAL)
    arrow(ax, (25, 77), (31, 77))
    arrow(ax, (53, 77), (59, 77))

    node(ax, 7, 39, 26, 18, "Track prediction", "Kalman motion model", fc=LAVENDER)
    node(ax, 38, 39, 30, 18, "Match detections", "Appearance + motion gating", fc=BLUE)
    node(ax, 73, 39, 24, 18, "Track lifecycle", "Match: retain ID\nNew: tentative\nMiss: age / delete", fc=GOLD)
    arrow(ax, (45, 68), (52, 57))
    arrow(ax, (77, 68), (60, 57))
    arrow(ax, (33, 48), (38, 48))
    arrow(ax, (68, 48), (73, 48))

    node(ax, 27, 12, 28, 17, "Project output filter", "Confirmed tracks only;\nmatched in this frame", fc=TEAL)
    node(ax, 63, 12, 31, 17, "Tracked objects", "track_id · class · confidence\nnormalized box (0–1)", fc=BLUE)
    arrow(ax, (85, 39), (49, 29))
    arrow(ax, (55, 20.5), (63, 20.5))

    ax.text(
        50,
        4,
        "Defaults: n_init = 3 · max_age = 30 frames · tracker state isolated per session",
        ha="center",
        va="center",
        fontsize=6.8,
        color=MID,
    )
    save(fig, "05_deep_sort_diagram")


def main():
    methodology()
    architecture()
    use_case()
    sequence()
    deep_sort()
    print(f"Generated 5 diagram pairs in {OUT}")


if __name__ == "__main__":
    main()
