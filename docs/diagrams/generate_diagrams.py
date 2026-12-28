#!/usr/bin/env python3
"""
Generates the rendered PNG diagrams under docs/images/ from scratch using matplotlib.
Re-run this after editing the layouts below: `python docs/diagrams/generate_diagrams.py`

Template lineage: automation-design docs/11-project-template.md SS11.3,
templates/docs/diagrams/generate_diagrams.py, following
aws_prefix_update/docs/diagrams/generate_diagrams.py.

The helper functions below (box/diamond/arrow/legend/new_fig/top/bottom/
left/right) are generic - copy this whole file as-is and only add new
draw_*() functions plus new entries in __main__.

IMPORTANT - read before writing a draw_*() function: anchor every arrow
to the actual returned (x, y, w, h) tuple from box()/diamond() via the
top()/bottom()/left()/right() helpers, never hand-typed coordinates
guessed separately from where you placed the box. Always render + look
at the actual image before considering a diagram done.
"""

import os

import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, Polygon

OUT_DIR = os.path.join(os.path.dirname(__file__), "..", "images")
os.makedirs(OUT_DIR, exist_ok=True)

COLORS = {
    "trigger": "#ffe9b3",
    "netauto": "#f4b942",
    "bridge": "#e3c4f0",
    "helper": "#8ab6d6",
    "guard": "#f2a26a",
    "cc": "#c9a6e0",
    "device": "#9fd5a0",
    "data": "#d9d9d9",
    "fail": "#e88a8a",
    "ok": "#7fbf7f",
    "na": "#e8e8e8",
    "start": "#ffffff",
}


def box(
    ax,
    x,
    y,
    w,
    h,
    text,
    color,
    fontsize=9.0,
    weight="normal",
    edgecolor="#333333",
    lw=1.4,
    textcolor="black",
    zorder=3,
):
    patch = FancyBboxPatch(
        (x - w / 2, y - h / 2),
        w,
        h,
        boxstyle="round,pad=0.02,rounding_size=0.08",
        linewidth=lw,
        edgecolor=edgecolor,
        facecolor=color,
        zorder=zorder,
    )
    ax.add_patch(patch)
    ax.text(
        x,
        y,
        text,
        ha="center",
        va="center",
        fontsize=fontsize,
        weight=weight,
        color=textcolor,
        zorder=zorder + 1,
        linespacing=1.35,
    )
    return (x, y, w, h)


def diamond(ax, x, y, w, h, text, color="#fff2cc", fontsize=9.0):
    pts = [(x, y + h / 2), (x + w / 2, y), (x, y - h / 2), (x - w / 2, y)]
    ax.add_patch(
        Polygon(
            pts,
            closed=True,
            facecolor=color,
            edgecolor="#333333",
            linewidth=1.4,
            zorder=3,
        )
    )
    ax.text(
        x,
        y,
        text,
        ha="center",
        va="center",
        fontsize=fontsize,
        zorder=4,
        linespacing=1.3,
    )
    return (x, y, w, h)


def arrow(
    ax,
    p1,
    p2,
    label=None,
    color="#333333",
    lw=1.4,
    style="-|>",
    ls="-",
    label_dx=0.15,
    fontsize=8.0,
):
    ax.annotate(
        "",
        xy=p2,
        xytext=p1,
        arrowprops=dict(
            arrowstyle=style, color=color, lw=lw, linestyle=ls, shrinkA=0, shrinkB=0
        ),
        zorder=2,
    )
    if label:
        mx, my = (p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2
        ax.text(
            mx + label_dx,
            my,
            label,
            fontsize=fontsize,
            color=color,
            ha="left",
            va="center",
            zorder=5,
            bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.85),
        )


def new_fig(w, h, xlim, ylim):
    fig, ax = plt.subplots(figsize=(w, h))
    ax.set_xlim(*xlim)
    ax.set_ylim(*ylim)
    ax.axis("off")
    return fig, ax


def legend(ax, x, y, items, fontsize=8.0, dy=0.4):
    for i, (label, color) in enumerate(items):
        yy = y - i * dy
        ax.add_patch(
            FancyBboxPatch(
                (x, yy - 0.1),
                0.3,
                0.2,
                boxstyle="round,pad=0.01",
                facecolor=color,
                edgecolor="#333333",
                linewidth=1,
            )
        )
        ax.text(x + 0.42, yy, label, fontsize=fontsize, va="center", ha="left")


def top(b):
    return (b[0], b[1] + b[3] / 2)


def bottom(b):
    return (b[0], b[1] - b[3] / 2)


def left(b):
    return (b[0] - b[2] / 2, b[1])


def right(b):
    return (b[0] + b[2] / 2, b[1])


# ---------------------------------------------------------------------------
# Diagram 1: system architecture - four independent trigger paths feeding
# one dispatch/guardrail/device/feedback spine. No Ansible role anywhere
# (ADR-0003/0006, python_helper kind) - "roles" in doc 11's generic layer
# list doesn't apply here.
# ---------------------------------------------------------------------------
def draw_architecture():
    fig, ax = new_fig(15, 17.8, (0, 15), (-1.6, 18.3))

    hdr = box(
        ax,
        7.5,
        17.6,
        13.5,
        0.7,
        "Four independent trigger paths, one dispatch/guardrail/device/feedback spine",
        COLORS["na"],
        weight="bold",
        fontsize=10,
    )

    t1 = box(
        ax,
        1.9,
        16.2,
        3.3,
        1.0,
        "Human via netauto\n(list/preview/arm/stop/status)",
        COLORS["trigger"],
        fontsize=7.8,
    )
    t2 = box(
        ax,
        5.7,
        16.2,
        3.3,
        1.0,
        "systemd fire@ timer\nper armed job (gnoc-service)",
        COLORS["trigger"],
        fontsize=7.8,
    )
    t3 = box(
        ax,
        9.5,
        16.2,
        3.3,
        1.0,
        "systemd missed-sweep.timer\nevery 5 min (gnoc-service)",
        COLORS["trigger"],
        fontsize=7.8,
    )
    t4 = box(
        ax,
        13.1,
        16.2,
        3.0,
        1.0,
        "systemd registry-refresh.timer\ndaily (root)",
        COLORS["trigger"],
        fontsize=7.8,
    )
    for b in (t1, t2, t3, t4):
        arrow(ax, bottom(hdr), top(b))

    bridge = box(
        ax,
        1.9,
        14.6,
        3.3,
        0.9,
        "netauto_bridge/translate.py\n(pure reshape, no I/O)",
        COLORS["bridge"],
        fontsize=7.8,
    )
    arrow(ax, bottom(t1), top(bridge))
    sudo = box(
        ax,
        1.9,
        13.3,
        3.3,
        0.7,
        "sudo (arm/stop only)\nelse direct, as netauto-svc",
        COLORS["na"],
        fontsize=7.4,
    )
    arrow(ax, bottom(bridge), top(sudo))

    cli = box(
        ax,
        7.5,
        12.1,
        13.5,
        0.8,
        "helper/cli.py - parse_argv() + build_context()\n$SUDO_USER (arm/stop) or real OS user (fire/sweep/refresh-registry/list/preview/status) attributes every action",
        COLORS["helper"],
        weight="bold",
        fontsize=8.4,
    )
    arrow(ax, bottom(sudo), (3.0, 12.5))
    arrow(ax, bottom(t2), (6.3, 12.5))
    arrow(ax, bottom(t3), (9.0, 12.5))
    arrow(ax, bottom(t4), (11.8, 12.5))

    dispatch = box(
        ax,
        7.5,
        10.6,
        13.5,
        0.9,
        "helper/dispatch.py - fixed ALLOWED_VERBS allowlist (docs/adr/0006)\narm | stop | fire | list-jobs | list-templates | preview | status | refresh-registry | sweep",
        COLORS["helper"],
        weight="bold",
        fontsize=8.4,
    )
    arrow(ax, bottom(cli), top(dispatch))

    guard = box(
        ax,
        7.5,
        9.0,
        11.2,
        1.1,
        "Guardrails (own diagram: guardrail-table.png) -\npydantic JobRequest validation -> registry lookup (docs/adr/0007) ->\ntag-to-single-device resolution (docs/adr/0011, 4 rejection guards)",
        COLORS["guard"],
        fontsize=8.0,
    )
    arrow(ax, bottom(dispatch), top(guard))

    cc = box(
        ax,
        7.5,
        7.3,
        9.4,
        1.0,
        "helper/cc_client.py - RequestsCatalystCenterClient\nauth token -> template/tag GETs -> preview/deploy PUT/POST -> status poll",
        COLORS["cc"],
        weight="bold",
        fontsize=8.2,
    )
    arrow(ax, bottom(guard), top(cc))

    device = box(
        ax,
        7.5,
        5.8,
        7.0,
        0.9,
        "Catalyst Center -> the one resolved switch\n(CLI template pushed, forcePushTemplate=true)",
        COLORS["device"],
        weight="bold",
        fontsize=8.4,
    )
    arrow(ax, bottom(cc), top(device))

    audit = box(
        ax,
        3.0,
        4.2,
        4.6,
        0.9,
        "jobstore/audit_log.py\naudit_log.jsonl (authoritative)",
        COLORS["data"],
        fontsize=7.8,
    )
    syslog = box(
        ax,
        7.5,
        4.2,
        4.0,
        0.9,
        "syslog forward (doc 13)\nRFC 5424/UDP, best-effort",
        COLORS["data"],
        fontsize=7.8,
    )
    webex = box(
        ax,
        12.0,
        4.2,
        4.6,
        0.9,
        "helper/webex_notify.py\nWebex markdown (doc 17/ADR-0007)",
        COLORS["data"],
        fontsize=7.8,
    )
    arrow(ax, bottom(cc), top(audit))
    arrow(ax, bottom(cc), top(syslog))
    arrow(ax, bottom(cc), top(webex))
    arrow(ax, left(guard), (0.9, 9.0), color="#a33")
    arrow(
        ax,
        (0.9, 9.0),
        top(audit),
        color="#a33",
        label="guardrail rejection also logs/notifies",
    )

    note = box(
        ax,
        7.5,
        2.4,
        13.0,
        1.1,
        "`fire` is deliberately excluded from netauto's own action_tags (README's M6 note) - reachable only through its own\n"
        "systemd unit's direct sudo call, never through netauto-svc. `stop` never calls Catalyst Center at all - it only writes\n"
        "the audit event and removes the job's timer unit, reusing the arm-time `resolved_device`/`template_name` snapshot.",
        COLORS["na"],
        fontsize=8.0,
    )

    legend(
        ax,
        0.2,
        1.1,
        [
            ("Trigger", COLORS["trigger"]),
            ("Reshape / sudo boundary", COLORS["bridge"]),
            ("helper (root-mediated verb dispatch)", COLORS["helper"]),
            ("Guardrail chain", COLORS["guard"]),
            ("Catalyst Center HTTP client", COLORS["cc"]),
            ("Target device", COLORS["device"]),
            ("Feedback / audit artifact", COLORS["data"]),
        ],
        fontsize=7.4,
        dy=0.36,
    )

    fig.suptitle(
        "System Architecture: catalyst_job_scheduler",
        fontsize=13,
        weight="bold",
        y=0.998,
    )
    fig.tight_layout()
    fig.savefig(os.path.join(OUT_DIR, "architecture-overview.png"), dpi=170)
    plt.close(fig)


# ---------------------------------------------------------------------------
# Diagram 2: arm - the human-initiated path that creates a recurring job.
# ---------------------------------------------------------------------------
def draw_arm_pipeline():
    fig, ax = new_fig(11.5, 16.4, (0, 11.5), (0.0, 17.8))
    cx = 5.75
    y = 17.0
    start = box(
        ax,
        cx,
        y,
        8.6,
        0.8,
        "Network engineer: arm a new job",
        COLORS["start"],
        weight="bold",
        fontsize=8.4,
    )
    y -= 1.35
    preview = box(
        ax,
        cx,
        y,
        8.6,
        0.9,
        "Look up which real device this would target,\nand show it before asking to confirm",
        COLORS["bridge"],
        fontsize=7.8,
    )
    arrow(ax, bottom(start), top(preview))
    y -= 1.35
    confirm = diamond(
        ax,
        cx,
        y,
        6.6,
        1.3,
        "Confirm: arm this job on the shown\ndevice, running on this schedule\nuntil stopped?",
        fontsize=7.8,
    )
    arrow(ax, bottom(preview), top(confirm))
    y -= 1.9
    abort = box(
        ax,
        1.9,
        y,
        3.0,
        0.8,
        "Declined:\nnothing created",
        COLORS["fail"],
        fontsize=7.6,
    )
    arrow(ax, left(confirm), right(abort), "no")
    y -= 0.1
    sudo = box(
        ax,
        cx,
        y - 1.0,
        8.6,
        0.7,
        "Hand off the confirmed request with elevated access",
        COLORS["na"],
        fontsize=7.8,
    )
    arrow(ax, bottom(confirm), top(sudo), "yes")
    y -= 1.9
    validate = box(
        ax,
        cx,
        y,
        8.6,
        0.8,
        "Check the request is valid, and record who asked for it",
        COLORS["helper"],
        fontsize=7.8,
    )
    arrow(ax, bottom(sudo), top(validate))
    y -= 1.35
    resolve = box(
        ax,
        cx,
        y,
        8.6,
        1.0,
        "Resolve the target device again, independently -\nreject now if it doesn't resolve to exactly one device",
        COLORS["guard"],
        fontsize=7.8,
    )
    arrow(ax, bottom(validate), top(resolve))
    y -= 1.55
    create = box(
        ax,
        cx,
        y,
        8.6,
        1.0,
        "Write the job's own record,\nincluding which device it targets",
        COLORS["data"],
        fontsize=7.6,
    )
    arrow(ax, bottom(resolve), top(create))
    y -= 1.55
    units = box(
        ax,
        cx,
        y,
        8.6,
        0.9,
        "Install and switch on the job's own schedule",
        COLORS["helper"],
        fontsize=7.6,
    )
    arrow(ax, bottom(create), top(units))
    y -= 1.55
    webex = box(
        ax,
        cx,
        y,
        8.6,
        0.7,
        "Send a confirmation notification",
        COLORS["data"],
        fontsize=7.8,
    )
    arrow(ax, bottom(units), top(webex))

    legend(
        ax,
        0.2,
        2.0,
        [
            ("Human / confirmation", COLORS["start"]),
            ("Operator-facing step", COLORS["bridge"]),
            ("Internal processing step", COLORS["helper"]),
            ("Guardrail", COLORS["guard"]),
            ("Record / notification", COLORS["data"]),
            ("Abort, nothing created", COLORS["fail"]),
        ],
        fontsize=7.2,
        dy=0.34,
    )
    fig.suptitle("Pipeline: arm", fontsize=13, weight="bold", y=0.997)
    fig.tight_layout()
    fig.savefig(os.path.join(OUT_DIR, "arm-pipeline-flow.png"), dpi=170)
    plt.close(fig)


# ---------------------------------------------------------------------------
# Diagram 3: fire - the unattended, per-occurrence systemd path, including
# ADR-0002's late-start guard and ADR-0013's post-and-poll completion check.
# ---------------------------------------------------------------------------
def draw_fire_pipeline():
    fig, ax = new_fig(12.5, 21.0, (0, 12.5), (-5.25, 18.3))
    cx = 6.25
    y = 17.6
    start = box(
        ax,
        cx,
        y,
        8.0,
        0.7,
        "Job's own scheduled timer fires\n(runs automatically, no person involved)",
        COLORS["start"],
        weight="bold",
        fontsize=8.2,
    )
    y -= 1.25
    status_chk = diamond(ax, cx, y, 5.6, 1.1, "Is the job still active?", fontsize=8.0)
    arrow(ax, bottom(start), top(status_chk))
    y -= 1.7
    skipped = box(
        ax,
        1.6,
        y,
        2.8,
        0.8,
        "Already stopped/expired:\ndo nothing, no alert",
        COLORS["na"],
        fontsize=7.4,
    )
    arrow(ax, left(status_chk), right(skipped), "no")
    y -= 1.7
    off_interval = diamond(
        ax,
        cx,
        y,
        6.4,
        1.1,
        "Is this an off-week for a\nbiweekly/less-often job?",
        fontsize=7.4,
    )
    arrow(ax, bottom(status_chk), top(off_interval), "yes")
    y -= 1.6
    off_week_skip = box(
        ax,
        1.6,
        y,
        3.0,
        0.9,
        "Off-interval week:\ndo nothing, no alert",
        COLORS["na"],
        fontsize=7.2,
    )
    arrow(ax, left(off_interval), right(off_week_skip), "yes")
    y -= 0.1
    resolve_occ = diamond(
        ax,
        cx,
        y - 1.0,
        6.4,
        1.2,
        "Does this match a real scheduled time\n(a little slack allowed)?",
        fontsize=7.6,
    )
    arrow(ax, bottom(off_interval), top(resolve_occ), "no")
    y -= 2.3
    missed = box(
        ax,
        1.6,
        y,
        3.0,
        1.0,
        "Too late to run on time:\nrecord as missed,\nnever run late as catch-up",
        COLORS["fail"],
        fontsize=7.2,
    )
    arrow(ax, left(resolve_occ), right(missed), "no")
    y -= 0.1
    claim = diamond(
        ax,
        cx,
        y - 1.1,
        6.0,
        1.1,
        "Is this the first attempt to\nclaim this scheduled run?",
        fontsize=7.6,
    )
    arrow(ax, bottom(resolve_occ), top(claim), "yes")
    y -= 2.4
    already = box(
        ax,
        1.6,
        y,
        3.0,
        0.8,
        "Already handled:\ndo nothing further",
        COLORS["na"],
        fontsize=7.4,
    )
    arrow(ax, left(claim), right(already), "no")
    y -= 0.1
    fired = box(
        ax,
        cx,
        y - 1.0,
        6.6,
        0.7,
        "Record that the job has started",
        COLORS["data"],
        fontsize=7.8,
    )
    arrow(ax, bottom(claim), top(fired), "won")
    y -= 2.1
    deploy = box(
        ax,
        cx,
        y,
        7.2,
        0.9,
        "Re-confirm the target device,\nthen push the configured change",
        COLORS["cc"],
        fontsize=7.6,
    )
    arrow(ax, bottom(fired), top(deploy))
    y -= 1.5
    poll = box(
        ax,
        cx,
        y,
        7.2,
        0.9,
        "Wait for, and read, the device's own report -\naccepted is not the same as completed",
        COLORS["cc"],
        fontsize=7.4,
    )
    arrow(ax, bottom(deploy), top(poll))
    y -= 1.5
    outcome = diamond(
        ax,
        cx,
        y,
        6.4,
        1.2,
        "What was the result?",
        fontsize=7.2,
    )
    arrow(ax, bottom(poll), top(outcome))
    y -= 2.0
    cred = box(
        ax,
        1.1,
        y,
        2.5,
        1.0,
        "Credential rejected\n(no retry)",
        COLORS["fail"],
        fontsize=6.8,
    )
    rej = box(
        ax,
        3.9,
        y,
        2.5,
        1.0,
        "Target device could\nnot be resolved",
        COLORS["fail"],
        fontsize=6.6,
    )
    failed = box(
        ax,
        6.6,
        y,
        2.5,
        1.0,
        "Push failed, or\nnot confirmed in time",
        COLORS["fail"],
        fontsize=6.8,
    )
    completed = box(
        ax,
        9.6,
        y,
        2.6,
        1.0,
        "Push confirmed\nsuccessful",
        COLORS["ok"],
        fontsize=6.8,
    )
    for b in (cred, rej, failed, completed):
        arrow(ax, bottom(outcome), top(b))
    y -= 1.5
    final = box(
        ax,
        cx,
        y,
        9.0,
        0.8,
        "Every outcome is recorded, and a notification is sent",
        COLORS["data"],
        fontsize=7.6,
    )
    for b in (cred, rej, failed, completed):
        arrow(ax, bottom(b), top(final))

    legend(
        ax,
        0.1,
        -3.05,
        [
            ("Trigger", COLORS["start"]),
            ("Device-system call", COLORS["cc"]),
            ("Terminal failure", COLORS["fail"]),
            ("Terminal success", COLORS["ok"]),
            ("Nothing happens", COLORS["na"]),
            ("Record / notification", COLORS["data"]),
        ],
        fontsize=7.0,
        dy=0.32,
    )
    fig.suptitle(
        "Pipeline: fire - scheduled device push and confirmation",
        fontsize=12.5,
        weight="bold",
        y=0.997,
    )
    fig.tight_layout()
    fig.savefig(os.path.join(OUT_DIR, "fire-pipeline-flow.png"), dpi=170)
    plt.close(fig)


# ---------------------------------------------------------------------------
# Diagram 4: stop - audit + unit teardown, no Catalyst Center call at all.
# ---------------------------------------------------------------------------
def draw_stop_pipeline():
    fig, ax = new_fig(10.5, 11.7, (0, 10.5), (0.9, 12.8))
    cx = 5.25
    y = 12.2
    start = box(
        ax,
        cx,
        y,
        8.0,
        0.8,
        "Network engineer: stop one or more running jobs",
        COLORS["start"],
        weight="bold",
        fontsize=8.2,
    )
    y -= 1.5
    sudo = box(
        ax,
        cx,
        y,
        8.0,
        0.7,
        "Hand off the stop request with elevated access",
        COLORS["na"],
        fontsize=7.8,
    )
    arrow(ax, bottom(start), top(sudo))
    y -= 1.35
    load = box(
        ax,
        cx,
        y,
        8.0,
        0.7,
        "Look up the job - unknown job: clean error",
        COLORS["helper"],
        fontsize=7.8,
    )
    arrow(ax, bottom(sudo), top(load))
    y -= 1.35
    audit = box(
        ax,
        cx,
        y,
        8.0,
        0.9,
        "Record that the job is stopped, and who stopped it",
        COLORS["data"],
        fontsize=7.4,
    )
    arrow(ax, bottom(load), top(audit))
    y -= 1.55
    teardown = box(
        ax,
        cx,
        y,
        8.0,
        0.8,
        "Switch off, delete the job's schedule files,\nand make the system forget it completely",
        COLORS["helper"],
        fontsize=7.6,
    )
    arrow(ax, bottom(audit), top(teardown))
    y -= 1.5
    webex = box(
        ax,
        cx,
        y,
        8.0,
        0.7,
        "Send a confirmation notification",
        COLORS["data"],
        fontsize=7.8,
    )
    arrow(ax, bottom(teardown), top(webex))

    note = box(
        ax,
        cx,
        y - 1.4,
        9.0,
        0.9,
        "The job is final the moment it's recorded as stopped - it will never run again,\neven if the schedule cleanup above somehow fails.",
        COLORS["na"],
        fontsize=7.6,
    )

    legend(
        ax,
        0.1,
        2.1,
        [
            ("Operator-facing step", COLORS["start"]),
            ("Internal processing step", COLORS["helper"]),
            ("Record / notification", COLORS["data"]),
        ],
        fontsize=7.2,
        dy=0.34,
    )
    fig.suptitle("Pipeline: stop", fontsize=13, weight="bold", y=0.995)
    fig.tight_layout()
    fig.savefig(os.path.join(OUT_DIR, "stop-pipeline-flow.png"), dpi=170)
    plt.close(fig)


# ---------------------------------------------------------------------------
# Diagram 5: the missed-job sweep (ADR-0015) - proactive detection, alert-
# only, no remediation action of any kind beyond the one Webex message.
# ---------------------------------------------------------------------------
def draw_sweep_pipeline():
    fig, ax = new_fig(11.5, 14.4, (0, 11.5), (0.1, 15.3))
    cx = 5.75
    y = 14.6
    start = box(
        ax,
        cx,
        y,
        8.2,
        0.7,
        "Runs automatically every 5 minutes",
        COLORS["start"],
        weight="bold",
        fontsize=8.2,
    )
    y -= 1.3
    watermark = box(
        ax,
        cx,
        y,
        8.2,
        0.8,
        "Pick up from where the last check left off,\nwith a little slack for a run that's only slightly late",
        COLORS["data"],
        fontsize=7.6,
    )
    arrow(ax, bottom(start), top(watermark))
    y -= 1.5
    loop = box(
        ax,
        cx,
        y,
        8.2,
        0.7,
        "Check every known job - one job's problem\ndoesn't stop the others from being checked",
        COLORS["helper"],
        fontsize=7.4,
    )
    arrow(ax, bottom(watermark), top(loop))
    y -= 1.5
    clamp = box(
        ax,
        cx,
        y,
        8.2,
        0.9,
        "Only consider the time each job was actually\nturned on for",
        COLORS["guard"],
        fontsize=7.4,
    )
    arrow(ax, bottom(loop), top(clamp))
    y -= 1.55
    expected = box(
        ax,
        cx,
        y,
        8.2,
        0.7,
        "List the runs expected in that window",
        COLORS["helper"],
        fontsize=7.8,
    )
    arrow(ax, bottom(clamp), top(expected))
    y -= 1.35
    check = diamond(
        ax,
        cx,
        y,
        6.8,
        1.2,
        "Was anything at all\nrecorded for this run?",
        fontsize=7.6,
    )
    arrow(ax, bottom(expected), top(check))
    y -= 1.9
    has = box(
        ax, 1.7, y, 2.8, 0.8, "Already\naccounted for", COLORS["na"], fontsize=7.4
    )
    arrow(ax, left(check), right(has), "yes")
    y -= 0.1
    alert = box(
        ax,
        cx,
        y - 1.0,
        7.4,
        0.9,
        "Send one alert, and record this run as missed\nso it's never flagged again",
        COLORS["fail"],
        fontsize=7.4,
    )
    arrow(ax, bottom(check), top(alert), "no")
    y -= 2.3
    save = box(
        ax,
        cx,
        y,
        8.2,
        0.7,
        "Move the 'checked up to here' marker forward",
        COLORS["data"],
        fontsize=7.8,
    )
    arrow(ax, bottom(alert), top(save))

    note = box(
        ax,
        cx,
        y - 1.5,
        9.4,
        1.1,
        "No action beyond this one alert - no retry, no automatically stopping the job, no running it late.\n"
        "A missed run is never flagged twice, even if the alert itself failed to send the first time.",
        COLORS["na"],
        fontsize=7.6,
    )

    legend(
        ax,
        0.1,
        1.9,
        [
            ("Trigger", COLORS["start"]),
            ("Internal processing step", COLORS["helper"]),
            ("Boundary check", COLORS["guard"]),
            ("Alert (final for this run)", COLORS["fail"]),
            ("Record / progress marker", COLORS["data"]),
        ],
        fontsize=7.0,
        dy=0.32,
    )
    fig.suptitle(
        "Pipeline: missed-job sweep - alert only",
        fontsize=12.5,
        weight="bold",
        y=0.996,
    )
    fig.tight_layout()
    fig.savefig(os.path.join(OUT_DIR, "sweep-pipeline-flow.png"), dpi=170)
    plt.close(fig)


# ---------------------------------------------------------------------------
# Diagram 6: refresh-registry (ADR-0009) - daily, root, NetBox-sourced.
# ---------------------------------------------------------------------------
def draw_refresh_registry_pipeline():
    fig, ax = new_fig(10.5, 11.2, (0, 10.5), (1.1, 12.3))
    cx = 5.25
    y = 11.6
    start = box(
        ax,
        cx,
        y,
        8.0,
        0.7,
        "Runs automatically once a day",
        COLORS["start"],
        weight="bold",
        fontsize=8.0,
    )
    y -= 1.3
    fetch = box(
        ax,
        cx,
        y,
        8.0,
        0.8,
        "Pull the current list of device systems\nfrom the source of truth",
        COLORS["cc"],
        fontsize=7.6,
    )
    arrow(ax, bottom(start), top(fetch))
    y -= 1.5
    err = diamond(ax, cx, y, 6.4, 1.1, "Did the pull fail?", fontsize=8.0)
    arrow(ax, bottom(fetch), top(err))
    y -= 1.7
    fail = box(
        ax,
        1.5,
        y,
        3.0,
        0.9,
        "Stop here - the existing\nlist is left untouched",
        COLORS["fail"],
        fontsize=7.4,
    )
    arrow(ax, left(err), right(fail), "yes")
    y -= 0.1
    diff = box(
        ax,
        cx,
        y - 1.0,
        8.0,
        0.8,
        "Work out what was added, removed, or changed",
        COLORS["helper"],
        fontsize=7.8,
    )
    arrow(ax, bottom(err), top(diff), "no")
    y -= 1.75
    write = box(
        ax,
        cx,
        y,
        8.0,
        0.8,
        "Replace the stored list -\nany change takes effect immediately",
        COLORS["data"],
        fontsize=7.4,
    )
    arrow(ax, bottom(diff), top(write))

    note = box(
        ax,
        cx,
        y - 1.6,
        9.0,
        0.9,
        "No alert is raised for this check's own outcome yet (tracked as a known gap) -\na summary of what changed is the only record today.",
        COLORS["na"],
        fontsize=7.4,
    )

    legend(
        ax,
        0.1,
        2.9,
        [
            ("Trigger", COLORS["start"]),
            ("Source-of-truth lookup", COLORS["cc"]),
            ("Internal processing step", COLORS["helper"]),
            ("Stored record", COLORS["data"]),
            ("Stops, nothing changed", COLORS["fail"]),
        ],
        fontsize=7.0,
        dy=0.32,
    )
    fig.suptitle(
        "Pipeline: refresh-registry - keep the device-system list current",
        fontsize=13,
        weight="bold",
        y=0.994,
    )
    fig.tight_layout()
    fig.savefig(os.path.join(OUT_DIR, "refresh-registry-pipeline-flow.png"), dpi=170)
    plt.close(fig)


# ---------------------------------------------------------------------------
# Diagram 7: every guardrail, in one table. No approval gate exists
# (ADR-0001) - these substitute for it.
# ---------------------------------------------------------------------------
def draw_guardrail_table():
    fig, ax = new_fig(14, 9.5, (0, 14), (0, 9.5))
    headers = ["Guardrail", "Fires when", "What it does", "Known gap"]
    rows = [
        [
            "Request validation",
            "Every time a job is\narmed, before anything\nis created",
            "Closed - an invalid\nrequest never creates\na job",
            "None - this is the one\ncheck already proven\nthoroughly",
        ],
        [
            "Device-system registry\ncheck",
            "Several commands,\nincluding arming and\nfiring a job",
            "Closed - unrecognized\ndevice system, clean\nerror",
            "Firing handles this\nslightly differently -\nreported as a setup\nproblem, not a bare\nfailure",
        ],
        [
            "Exactly-one-device\nresolution",
            "Arm time, and again,\nindependently, at fire\ntime",
            "Closed - four distinct,\nnamed reasons for\nrejecting; never guesses",
            "Hardcoded to exactly one\ndevice; re-checked live\n2026-12-25, holds today",
        ],
        [
            "Push-confirmed-by-\nstatus check",
            "After every push\nattempt",
            "Closed - anything but\nan explicit success is\nfailed, never silently\nsuccessful",
            "The wait time (60s)\nuntested against a\ngenuinely slow response",
        ],
        [
            "One-claim-per-run\nmutex",
            "Every time a job fires,\nbefore anything is\npushed",
            "Closed - the same\nscheduled run can never\nbe carried out twice",
            "None known",
        ],
        [
            "Late-start tolerance",
            "Every time a job fires,\nbefore it's allowed to\nproceed",
            "Closed - a run that's\ntoo late is recorded as\nmissed, never run late",
            "None known",
        ],
    ]
    col_w = [3.4, 3.4, 3.4, 3.6]
    col_x = [1.8, 5.4, 9.0, 12.6]
    row_h = 1.15
    top_y = 8.8

    for cx, w, htext in zip(col_x, col_w, headers):
        box(ax, cx, top_y, w, 0.7, htext, COLORS["guard"], weight="bold", fontsize=9.0)
    for i, row in enumerate(rows):
        yy = top_y - (i + 1) * row_h
        color = COLORS["na"] if i % 2 == 0 else "#f5f5f5"
        for cx, w, cell in zip(col_x, col_w, row):
            box(ax, cx, yy, w, row_h - 0.1, cell, color, fontsize=7.4)

    fig.suptitle(
        "Guardrail summary: catalyst_job_scheduler - no separate approval step",
        fontsize=12.5,
        weight="bold",
        y=0.995,
    )
    fig.tight_layout()
    fig.savefig(os.path.join(OUT_DIR, "guardrail-table.png"), dpi=170)
    plt.close(fig)


if __name__ == "__main__":
    draw_architecture()
    draw_arm_pipeline()
    draw_fire_pipeline()
    draw_stop_pipeline()
    draw_sweep_pipeline()
    draw_refresh_registry_pipeline()
    draw_guardrail_table()
    print(f"Wrote diagrams to {os.path.abspath(OUT_DIR)}")
