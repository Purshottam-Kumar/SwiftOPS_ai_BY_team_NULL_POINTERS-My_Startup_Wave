from __future__ import annotations

import json
from pathlib import Path

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

ROOT = Path("/Users/keshavkumar/Desktop/codered")
ARTIFACT_PATH = ROOT / "backend" / "final-demo-selective-surge-seeds-91-120.json"
OUT_PATH = ROOT / "presentation" / "SwiftOps_AI_Hackathon_Pitch.pptx"

# Color palette: Dark Navy + Electric Cyan + Restrained Green
BG_DARK = RGBColor(11, 18, 32)       # #0B1220
CARD_BG = RGBColor(20, 30, 51)       # #141E33
CARD_ALT = RGBColor(16, 25, 43)      # #10192B
BORDER = RGBColor(38, 53, 82)        # #263552
CYAN = RGBColor(34, 211, 238)        # #22D3EE
CYAN_DIM = RGBColor(14, 116, 144)    # #0E7490
GREEN = RGBColor(16, 185, 129)       # #10B981
AMBER = RGBColor(245, 158, 11)       # #F59E0B
TEXT_MAIN = RGBColor(248, 250, 252)  # #F8FAFC
TEXT_MUTED = RGBColor(148, 163, 184) # #94A3B8
TEXT_DIM = RGBColor(100, 116, 139)   # #64748B

FONT_FAMILY = "Calibri"


def set_bg(slide, color: RGBColor = BG_DARK) -> None:
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = color


def add_rect(
    slide,
    left: float,
    top: float,
    width: float,
    height: float,
    *,
    fill_color: RGBColor = CARD_BG,
    border_color: RGBColor | None = BORDER,
    border_width: float = 1.0,
    rounded: bool = True,
):
    shape_type = MSO_SHAPE.ROUNDED_RECTANGLE if rounded else MSO_SHAPE.RECTANGLE
    shape = slide.shapes.add_shape(
        shape_type,
        Inches(left),
        Inches(top),
        Inches(width),
        Inches(height),
    )
    if rounded:
        shape.adjustments[0] = 0.04
    shape.fill.solid()
    shape.fill.fore_color.rgb = fill_color
    if border_color is not None:
        shape.line.color.rgb = border_color
        shape.line.width = Pt(border_width)
    else:
        shape.line.fill.background()
    return shape


def add_textbox(
    slide,
    left: float,
    top: float,
    width: float,
    height: float,
    text: str = "",
    *,
    font_size: float = 14,
    bold: bool = False,
    color: RGBColor = TEXT_MAIN,
    align: PP_ALIGN = PP_ALIGN.LEFT,
    valign: MSO_ANCHOR = MSO_ANCHOR.TOP,
    word_wrap: bool = True,
):
    box = slide.shapes.add_textbox(
        Inches(left),
        Inches(top),
        Inches(width),
        Inches(height),
    )
    tf = box.text_frame
    tf.word_wrap = word_wrap
    tf.vertical_anchor = valign
    tf.margin_left = Inches(0.05)
    tf.margin_right = Inches(0.05)
    tf.margin_top = Inches(0.03)
    tf.margin_bottom = Inches(0.03)
    p = tf.paragraphs[0]
    p.alignment = align
    run = p.add_run()
    run.text = text
    run.font.name = FONT_FAMILY
    run.font.size = Pt(font_size)
    run.font.bold = bold
    run.font.color.rgb = color
    return box


def add_bullets(
    slide,
    left: float,
    top: float,
    width: float,
    height: float,
    items: list[tuple[str, str]],
    *,
    title_color: RGBColor = CYAN,
    body_color: RGBColor = TEXT_MAIN,
    font_size: float = 13,
    space_after: float = 8,
):
    box = slide.shapes.add_textbox(
        Inches(left),
        Inches(top),
        Inches(width),
        Inches(height),
    )
    tf = box.text_frame
    tf.word_wrap = True
    tf.margin_left = Inches(0.04)
    tf.margin_right = Inches(0.04)
    tf.margin_top = Inches(0.02)
    tf.margin_bottom = Inches(0.02)

    for idx, (lead, body) in enumerate(items):
        p = tf.paragraphs[0] if idx == 0 else tf.add_paragraph()
        p.space_after = Pt(space_after)
        if lead:
            r1 = p.add_run()
            r1.text = lead + " "
            r1.font.name = FONT_FAMILY
            r1.font.size = Pt(font_size)
            r1.font.bold = True
            r1.font.color.rgb = title_color
        r2 = p.add_run()
        r2.text = body
        r2.font.name = FONT_FAMILY
        r2.font.size = Pt(font_size)
        r2.font.color.rgb = body_color
    return box


def add_header(slide, kicker: str, title: str, slide_num: int, total: int = 10) -> None:
    add_textbox(
        slide,
        0.65,
        0.38,
        8.0,
        0.28,
        kicker.upper(),
        font_size=10,
        bold=True,
        color=CYAN,
    )
    add_textbox(
        slide,
        0.65,
        0.64,
        11.8,
        0.55,
        title,
        font_size=26,
        bold=True,
        color=TEXT_MAIN,
    )
    # Thin accent rule
    line = slide.shapes.add_shape(
        MSO_SHAPE.RECTANGLE,
        Inches(0.65),
        Inches(1.22),
        Inches(1.2),
        Inches(0.04),
    )
    line.fill.solid()
    line.fill.fore_color.rgb = CYAN
    line.line.fill.background()

    # Footer
    add_textbox(
        slide,
        0.65,
        7.05,
        8.0,
        0.28,
        "SwiftOps AI  ·  Adaptive Intelligence for Quick Commerce",
        font_size=9.5,
        color=TEXT_DIM,
    )
    add_textbox(
        slide,
        11.2,
        7.05,
        1.48,
        0.28,
        f"{slide_num:02d} / {total:02d}",
        font_size=9.5,
        bold=True,
        color=TEXT_MUTED,
        align=PP_ALIGN.RIGHT,
    )


def add_node(
    slide,
    cx: float,
    cy: float,
    diameter: float,
    label: str,
    *,
    fill_color: RGBColor = CYAN,
    text_color: RGBColor = BG_DARK,
    font_size: float = 9.5,
):
    shape = slide.shapes.add_shape(
        MSO_SHAPE.OVAL,
        Inches(cx - diameter / 2),
        Inches(cy - diameter / 2),
        Inches(diameter),
        Inches(diameter),
    )
    shape.fill.solid()
    shape.fill.fore_color.rgb = fill_color
    shape.line.color.rgb = TEXT_MAIN
    shape.line.width = Pt(1.0)
    tf = shape.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    r = p.add_run()
    r.text = label
    r.font.name = FONT_FAMILY
    r.font.size = Pt(font_size)
    r.font.bold = True
    r.font.color.rgb = text_color
    return shape


def add_connector(
    slide,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    *,
    color: RGBColor = CYAN_DIM,
    width: float = 1.5,
):
    conn = slide.shapes.add_connector(
        MSO_CONNECTOR.STRAIGHT,
        Inches(x1),
        Inches(y1),
        Inches(x2),
        Inches(y2),
    )
    conn.line.color.rgb = color
    conn.line.width = Pt(width)
    return conn


def build_presentation() -> None:
    data = json.loads(ARTIFACT_PATH.read_text(encoding="utf-8"))
    sc_u = data["scenarios"]["uniform_normal"]["aggregate"]
    sc_s30 = data["scenarios"]["surge_30_riders"]["aggregate"]
    sc_s15 = data["scenarios"]["surge_15_riders"]["aggregate"]

    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]

    # ------------------------------------------------------------------
    # SLIDE 1 — Title
    # ------------------------------------------------------------------
    s1 = prs.slides.add_slide(blank)
    set_bg(s1)
    add_rect(s1, 0.65, 1.35, 2.55, 0.36, fill_color=CARD_BG, border_color=CYAN_DIM)
    add_textbox(
        s1, 0.72, 1.38, 2.4, 0.3,
        "SIMULATED NETWORK INTELLIGENCE",
        font_size=10, bold=True, color=CYAN, align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE,
    )
    add_textbox(s1, 0.65, 1.95, 7.2, 1.0, "SwiftOps AI", font_size=52, bold=True, color=TEXT_MAIN)
    add_textbox(
        s1, 0.65, 2.95, 7.2, 0.55,
        "Adaptive Intelligence for Quick Commerce",
        font_size=24, bold=True, color=CYAN,
    )
    add_textbox(
        s1, 0.65, 3.65, 6.8, 0.8,
        "\"Predict demand. Optimize operations. Adapt in real time.\"",
        font_size=18, color=TEXT_MUTED,
    )

    # Bottom highlight chips
    chips = [
        ("3 Dark Stores", "Indiranagar · Koramangala · CBD"),
        ("180 Paired Runs", "Seeds 91–120 Holdout Validation"),
        ("-9.0% to -9.3%", "Avg Delivery Time (30/30 Seeds)"),
    ]
    for idx, (head, sub) in enumerate(chips):
        x = 0.65 + idx * 2.35
        add_rect(s1, x, 5.15, 2.2, 0.95, fill_color=CARD_BG, border_color=BORDER)
        add_textbox(s1, x + 0.14, 5.25, 1.92, 0.35, head, font_size=16, bold=True, color=GREEN if idx == 2 else CYAN)
        add_textbox(s1, x + 0.14, 5.62, 1.92, 0.38, sub, font_size=10, color=TEXT_MUTED)

    # Right-side dark-store network concept visual (editable shapes)
    add_rect(s1, 8.2, 1.25, 4.45, 4.85, fill_color=CARD_ALT, border_color=BORDER)
    add_textbox(
        s1, 8.4, 1.42, 4.05, 0.3,
        "DELIVERY NETWORK DIGITAL TWIN",
        font_size=10, bold=True, color=TEXT_MUTED, align=PP_ALIGN.CENTER,
    )
    # Edges
    add_connector(s1, 11.4, 2.6, 10.4, 4.9, color=CYAN_DIM, width=2.0)
    add_connector(s1, 9.2, 2.9, 11.4, 2.6, color=CYAN_DIM, width=2.0)
    add_connector(s1, 9.2, 2.9, 10.4, 4.9, color=CYAN_DIM, width=2.0)
    # Repositioning dashed/accent indicator
    add_connector(s1, 9.65, 4.25, 11.1, 2.85, color=GREEN, width=2.2)
    # Store nodes
    add_node(s1, 11.4, 2.6, 0.92, "DS-01\nSurge", fill_color=CYAN, text_color=BG_DARK, font_size=9.5)
    add_node(s1, 9.2, 2.9, 0.85, "DS-03\nCBD", fill_color=CARD_BG, text_color=TEXT_MAIN, font_size=9.5)
    add_node(s1, 10.4, 4.9, 0.85, "DS-02\nKRM", fill_color=CARD_BG, text_color=TEXT_MAIN, font_size=9.5)
    # Rider nodes
    add_node(s1, 9.55, 4.35, 0.42, "R", fill_color=GREEN, text_color=BG_DARK, font_size=9)
    add_node(s1, 10.2, 2.25, 0.38, "R", fill_color=TEXT_MAIN, text_color=BG_DARK, font_size=8.5)
    add_node(s1, 11.6, 4.15, 0.38, "R", fill_color=TEXT_MAIN, text_color=BG_DARK, font_size=8.5)
    add_textbox(
        s1, 8.45, 5.55, 3.95, 0.4,
        "Proactive repositioning moves idle riders toward emerging surge zones",
        font_size=10, color=GREEN, align=PP_ALIGN.CENTER,
    )
    add_textbox(s1, 11.2, 7.05, 1.48, 0.28, "01 / 10", font_size=9.5, bold=True, color=TEXT_MUTED, align=PP_ALIGN.RIGHT)

    # ------------------------------------------------------------------
    # SLIDE 2 — The Problem
    # ------------------------------------------------------------------
    s2 = prs.slides.add_slide(blank)
    set_bg(s2)
    add_header(s2, "THE PROBLEM", "Why Nearest-Rider Dispatch Breaks Down", 2)

    problems = [
        ("Localized Demand Surges", "Order bursts concentrate around specific dark stores while idle riders remain stranded at prior drop-off locations.", CYAN),
        ("Uneven Rider Distribution", "Riders drift away from high-demand zones after deliveries, inflating pickup ETAs for incoming orders.", CYAN),
        ("Store Inventory Constraints", "Fixed SKU stocks deplete unevenly; naive store routing triggers avoidable out-of-stock cancellations.", AMBER),
        ("Picker Workload & Queues", "Limited store pickers (2/store) create packing bottlenecks before orders even become ready for dispatch.", AMBER),
        ("Rider Disruptions", "Fleet outages and deferred returns after active deliveries reduce effective capacity without warning.", RGBColor(244, 63, 94)),
    ]
    for idx, (head, body, accent) in enumerate(problems):
        col = idx % 2
        row = idx // 2
        x = 0.65 + col * 6.15
        y = 1.55 + row * 1.48
        w = 5.85 if idx < 4 else 12.0
        add_rect(s2, x, y, w, 1.28, fill_color=CARD_BG, border_color=BORDER)
        bar = s2.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(x), Inches(y), Inches(0.08), Inches(1.28))
        bar.fill.solid()
        bar.fill.fore_color.rgb = accent
        bar.line.fill.background()
        add_textbox(s2, x + 0.24, y + 0.14, w - 0.4, 0.34, head, font_size=15, bold=True, color=TEXT_MAIN)
        add_textbox(s2, x + 0.24, y + 0.50, w - 0.4, 0.68, body, font_size=12, color=TEXT_MUTED)

    add_rect(s2, 0.65, 6.02, 12.0, 0.72, fill_color=CARD_ALT, border_color=CYAN_DIM)
    add_textbox(
        s2, 0.85, 6.12, 11.6, 0.52,
        "Core Failure Mode: Isolated, myopic decisions (random store assignment + nearest-rider dispatch) cascade into longer pickup ETAs, workload imbalance, and stockouts.",
        font_size=13, bold=True, color=CYAN, valign=MSO_ANCHOR.MIDDLE,
    )

    # ------------------------------------------------------------------
    # SLIDE 3 — Our Solution
    # ------------------------------------------------------------------
    s3 = prs.slides.add_slide(blank)
    set_bg(s3)
    add_header(s3, "OUR SOLUTION", "Network-Wide Adaptive Intelligence", 3)

    add_rect(s3, 0.65, 1.5, 12.0, 0.78, fill_color=CARD_ALT, border_color=CYAN_DIM)
    add_textbox(
        s3, 0.85, 1.58, 11.6, 0.62,
        "\"Don't just assign the nearest rider. Optimize the delivery network.\"",
        font_size=20, bold=True, color=CYAN, align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE,
    )

    pillars = [
        (
            "PREDICT",
            "Localized Demand & Store Pressure",
            CYAN,
            [
                ("Rolling Rates:", "Short-window (15m) vs. baseline (60m) arrival rates per store."),
                ("Surge Detection:", "Dimensionless surge_ratio flags emerging store bursts."),
                ("Workload & Stock:", "Combines pending orders, picker queues, and usable SKU fraction."),
            ],
        ),
        (
            "OPTIMIZE",
            "Store, Picker & Rider Decisions",
            GREEN,
            [
                ("Store Selection:", "Inventory-aware and joint store-rider fulfilment estimation."),
                ("Dispatch Policies:", "Baseline, Fairness-aware, Adaptive cost, and Joint store-rider."),
                ("Explainability:", "Deterministic reason codes and candidate comparisons per order."),
            ],
        ),
        (
            "ADAPT",
            "Proactive Repositioning & Resilience",
            CYAN,
            [
                ("Cost-Aware Moves:", "Repositions idle riders only when net pickup benefit justifies travel."),
                ("Herd Prevention:", "Max in-flight caps, cooldowns, and origin-store protection."),
                ("Disruptions:", "Handles rider outages and deferred post-delivery returns safely."),
            ],
        ),
    ]
    for idx, (kicker, sub, accent, bullets) in enumerate(pillars):
        x = 0.65 + idx * 4.1
        add_rect(s3, x, 2.55, 3.8, 4.15, fill_color=CARD_BG, border_color=accent, border_width=1.4)
        add_textbox(s3, x + 0.22, 2.75, 3.36, 0.42, kicker, font_size=22, bold=True, color=accent)
        add_textbox(s3, x + 0.22, 3.20, 3.36, 0.48, sub, font_size=13, bold=True, color=TEXT_MAIN)
        add_bullets(s3, x + 0.2, 3.82, 3.4, 2.7, bullets, title_color=accent, font_size=12, space_after=10)

    # ------------------------------------------------------------------
    # SLIDE 4 — System Architecture
    # ------------------------------------------------------------------
    s4 = prs.slides.add_slide(blank)
    set_bg(s4)
    add_header(s4, "SYSTEM ARCHITECTURE", "End-to-End Codebase Architecture", 4)

    # 3 vertical columns: Frontend, FastAPI + Jobs, SimPy Digital Twin
    cols = [
        (
            0.65, 3.7, "REACT + TYPESCRIPT FRONTEND", CYAN,
            [
                ("OverviewDashboard & Controls", "Simulation config, disruption & repositioning toggles"),
                ("OperationsMap (Leaflet)", "Live & scrubbed snapshots, rider states, target stores"),
                ("OverviewAnalytics (Recharts)", "Status counts, delivery distribution, store pickers"),
                ("OperationsPanel & Explainability", "Assignments, reason codes, store decisions, events"),
                ("PolicyComparisonSection", "Paired 4-policy benchmarking table & baseline deltas"),
            ],
        ),
        (
            4.75, 3.6, "FASTAPI & BOUNDED WORKERS", GREEN,
            [
                ("REST API (routes.py)", "POST/GET /simulations, /snapshots, /results, /comparisons"),
                ("Pydantic Schemas", "Strict validation of config, policies, disruption, repositioning"),
                ("SimulationJobManager", "Bounded ProcessPoolExecutor + Semaphore queue"),
                ("Snapshot Store", "Process-safe bounded frame ring (64/job, 512 global)"),
                ("Policy Comparison Engine", "Paired multi-policy runner with demand fingerprinting"),
            ],
        ),
        (
            8.75, 3.9, "SIMPY DIGITAL TWIN ENGINE", CYAN,
            [
                ("DigitalTwin (engine.py)", "Order arrivals, DemandSurgeConfig, picker queues"),
                ("Store Selection Policies", "BaselineRandom, InventoryAware, JointStoreRider"),
                ("Dispatch Policies", "Baseline, FairnessAware, Adaptive, JointStoreRider"),
                ("Repositioning (repositioning.py)", "Surge scoring, cost-aware gate, REPOSITIONING state"),
                ("ManagedRiderPool & Explainability", "Outages, return-pending, AssignmentExplanation"),
            ],
        ),
    ]
    for x, w, heading, accent, blocks in cols:
        add_rect(s4, x, 1.5, w, 5.2, fill_color=CARD_ALT, border_color=accent, border_width=1.2)
        add_textbox(s4, x + 0.16, 1.62, w - 0.32, 0.32, heading, font_size=11, bold=True, color=accent)
        for b_idx, (b_head, b_sub) in enumerate(blocks):
            by = 2.04 + b_idx * 0.90
            add_rect(s4, x + 0.16, by, w - 0.32, 0.78, fill_color=CARD_BG, border_color=BORDER)
            add_textbox(s4, x + 0.26, by + 0.08, w - 0.52, 0.28, b_head, font_size=11, bold=True, color=TEXT_MAIN)
            add_textbox(s4, x + 0.26, by + 0.36, w - 0.52, 0.36, b_sub, font_size=9.5, color=TEXT_MUTED)

    # Connectors between columns
    add_connector(s4, 4.35, 3.8, 4.75, 3.8, color=CYAN, width=2.0)
    add_connector(s4, 8.35, 3.8, 8.75, 3.8, color=GREEN, width=2.0)

    # ------------------------------------------------------------------
    # SLIDE 5 — How SwiftOps AI Makes Decisions
    # ------------------------------------------------------------------
    s5 = prs.slides.add_slide(blank)
    set_bg(s5)
    add_header(s5, "DECISION PIPELINE", "How SwiftOps AI Repositioning & Explainability Work", 5)

    steps = [
        ("1. Surge Detected", "Orders concentrate near DS-01; short_rate (15m) rises above baseline_rate (60m)."),
        ("2. Store Scored", "score_store_repositioning_needs checks usable inventory, pending orders & supply deficit."),
        ("3. Cost-Aware Gate", "selective_surge verifies surge_ratio >= 1.40, deficit > 1.0, and positive net benefit."),
        ("4. Safe Move", "Eligible idle rider (not busy/outage) transitions AVAILABLE -> REPOSITIONING to DS-01."),
        ("5. Faster Pickup", "Rider returns AVAILABLE at DS-01; next order benefits from reduced pickup ETA."),
    ]
    for idx, (st_title, st_body) in enumerate(steps):
        x = 0.65 + idx * 2.45
        add_rect(s5, x, 1.55, 2.25, 2.25, fill_color=CARD_BG, border_color=CYAN if idx < 4 else GREEN)
        add_textbox(s5, x + 0.14, 1.70, 1.97, 0.34, st_title, font_size=13, bold=True, color=CYAN if idx < 4 else GREEN)
        add_textbox(s5, x + 0.14, 2.12, 1.97, 1.5, st_body, font_size=11, color=TEXT_MUTED)
        if idx < 4:
            add_connector(s5, x + 2.25, 2.68, x + 2.45, 2.68, color=CYAN_DIM, width=1.8)

    # Explainability section
    add_rect(s5, 0.65, 4.10, 12.0, 2.60, fill_color=CARD_ALT, border_color=BORDER)
    add_textbox(s5, 0.85, 4.24, 11.6, 0.34, "BUILT-IN DECISION EXPLAINABILITY (explainability.py)", font_size=12, bold=True, color=GREEN)
    exp_cards = [
        ("Store Selection Evidence", "Preserves preferred_store_id before selection; records preferred_store_insufficient_inventory and longer_delivery_distance_for_fulfillment."),
        ("Policy-Specific Rider Rationale", "Matches decision records by order_id: lowest_pickup_distance (baseline), lower_eligible_workload (fairness_aware), lowest_adaptive_cost (adaptive)."),
        ("Unavailable Rider Audit", "Captures exact rider exclusions at assignment time: busy (with active_order_id), outage_active, and return_pending."),
    ]
    for idx, (eh, eb) in enumerate(exp_cards):
        ex = 0.85 + idx * 3.92
        add_rect(s5, ex, 4.70, 3.72, 1.78, fill_color=CARD_BG, border_color=BORDER)
        add_textbox(s5, ex + 0.15, 4.82, 3.42, 0.32, eh, font_size=12.5, bold=True, color=TEXT_MAIN)
        add_textbox(s5, ex + 0.15, 5.18, 3.42, 1.15, eb, font_size=11, color=TEXT_MUTED)

    # ------------------------------------------------------------------
    # SLIDE 6 — Digital Twin Demonstration
    # ------------------------------------------------------------------
    s6 = prs.slides.add_slide(blank)
    set_bg(s6)
    add_header(s6, "SIMULATED ENVIRONMENT", "SimPy Delivery Network Digital Twin", 6)

    # Left: Specs
    specs = [
        ("3 Bengaluru Dark Stores:", "DS-01 Indiranagar, DS-02 Koramangala, DS-03 CBD."),
        ("Fleet & Pickers:", "Configurable rider_count (15 or 30 riders) and pickers_per_store (2)."),
        ("Order Arrivals:", "Poisson exponential arrivals; 1–3 lines/order across 6 SKUs (18–30 initial stock)."),
        ("Travel Model:", "Straight-line Haversine distance at 18.0 km/h (no road routing or traffic)."),
        ("Localized Surge:", "Optional DemandSurgeConfig (60% of orders near DS-01 during t = 60–120m)."),
        ("Rider Disruptions:", "Deterministic SHA-256 outage cohorts (20% or 40%) with deferred return."),
    ]
    add_rect(s6, 0.65, 1.55, 6.2, 5.15, fill_color=CARD_BG, border_color=BORDER)
    add_textbox(s6, 0.88, 1.72, 5.7, 0.34, "SIMULATION PARAMETERS & CONSTRAINTS", font_size=12, bold=True, color=CYAN)
    add_bullets(s6, 0.85, 2.18, 5.8, 4.3, specs, title_color=TEXT_MAIN, body_color=TEXT_MUTED, font_size=12.5, space_after=11)

    # Right: Visual network diagram
    add_rect(s6, 7.15, 1.55, 5.5, 5.15, fill_color=CARD_ALT, border_color=CYAN_DIM)
    add_textbox(s6, 7.35, 1.72, 5.1, 0.34, "BENGALURU SYNTHETIC NETWORK TOPOLOGY", font_size=11, bold=True, color=CYAN, align=PP_ALIGN.CENTER)
    add_connector(s6, 11.2, 2.75, 8.6, 3.05, color=CYAN_DIM, width=2.0)
    add_connector(s6, 11.2, 2.75, 9.9, 5.25, color=CYAN_DIM, width=2.0)
    add_connector(s6, 8.6, 3.05, 9.9, 5.25, color=CYAN_DIM, width=2.0)
    add_node(s6, 11.2, 2.75, 1.15, "DS-01\nIndiranagar\n(Surge Target)", fill_color=CYAN, text_color=BG_DARK, font_size=9)
    add_node(s6, 8.6, 3.05, 1.05, "DS-03\nCBD", fill_color=CARD_BG, text_color=TEXT_MAIN, font_size=9.5)
    add_node(s6, 9.9, 5.25, 1.1, "DS-02\nKoramangala", fill_color=CARD_BG, text_color=TEXT_MAIN, font_size=9.5)
    add_textbox(
        s6, 7.45, 6.08, 4.9, 0.45,
        "SIMULATED ENVIRONMENT — Synthetic 240-min runs with 30-min SLA target",
        font_size=10, bold=True, color=AMBER, align=PP_ALIGN.CENTER,
    )

    # ------------------------------------------------------------------
    # SLIDE 7 — Experimental Methodology
    # ------------------------------------------------------------------
    s7 = prs.slides.add_slide(blank)
    set_bg(s7)
    add_header(s7, "EXPERIMENTAL METHODOLOGY", "Unseen Holdout Validation Design (Seeds 91–120)", 7)

    stat_cards = [
        ("30 Unseen Seeds", "Seeds 91–120 (excluding 1–20 calibration & 21–30 prior holdout)", CYAN),
        ("180 Total Runs", "3 scenarios × 30 seeds × 2 arms (baseline vs. selective_surge)", GREEN),
        ("90 Matched Pairs", "100% identical 64-char SHA-256 demand_fingerprint per pair", CYAN),
        ("10,000 Resamples", "Paired bootstrap 95% CIs + paired t-test & Wilcoxon signed-rank", GREEN),
    ]
    for idx, (st_h, st_s, accent) in enumerate(stat_cards):
        x = 0.65 + idx * 3.08
        add_rect(s7, x, 1.55, 2.88, 1.35, fill_color=CARD_BG, border_color=accent)
        add_textbox(s7, x + 0.16, 1.70, 2.56, 0.42, st_h, font_size=18, bold=True, color=accent)
        add_textbox(s7, x + 0.16, 2.15, 2.56, 0.65, st_s, font_size=10.5, color=TEXT_MUTED)

    add_rect(s7, 0.65, 3.18, 6.0, 3.50, fill_color=CARD_BG, border_color=BORDER)
    add_textbox(s7, 0.85, 3.34, 5.6, 0.32, "THREE TESTED SCENARIOS (240 MIN, 24 ORDERS/HR)", font_size=11.5, bold=True, color=CYAN)
    add_bullets(
        s7, 0.85, 3.76, 5.6, 2.8,
        [
            ("1. Uniform Normal:", "30 riders, uniform store demand, no surge."),
            ("2. Localized Surge (30 Riders):", "30 riders, 60% of orders near DS-01 during t = 60–120 min."),
            ("3. Localized Surge (15 Riders):", "Reduced 15-rider fleet under the same DS-01 60–120 min surge."),
        ],
        title_color=TEXT_MAIN, body_color=TEXT_MUTED, font_size=12.5, space_after=12,
    )

    add_rect(s7, 6.95, 3.18, 5.7, 3.50, fill_color=CARD_ALT, border_color=BORDER)
    add_textbox(s7, 7.15, 3.34, 5.3, 0.32, "ISOLATED INTERVENTION CONTROL", font_size=11.5, bold=True, color=GREEN)
    add_bullets(
        s7, 7.15, 3.76, 5.3, 2.8,
        [
            ("Identical Policies:", "Both arms use BaselineDispatcher & BaselineRandomStorePolicy."),
            ("Sole Variable:", "Proactive repositioning (OFF vs. calibrated selective_surge)."),
            ("Outcome Hierarchy:", "Average delivery time is primary; SLA & others are secondary (Bonferroni α = 0.0033)."),
        ],
        title_color=TEXT_MAIN, body_color=TEXT_MUTED, font_size=12.5, space_after=12,
    )

    # ------------------------------------------------------------------
    # SLIDE 8 — Results (Editable Native Charts)
    # ------------------------------------------------------------------
    s8 = prs.slides.add_slide(blank)
    set_bg(s8)
    add_header(s8, "RESULTS (SEEDS 91–120)", "Consistent Delivery & Pickup Gains Across All 30 Holdout Seeds", 8)

    # Left chart: Average Delivery Time (min)
    chart1_data = CategoryChartData()
    chart1_data.categories = ["Uniform (30R)", "Surge (30R)", "Surge (15R)"]
    chart1_data.add_series(
        "Baseline (OFF)",
        (
            round(sc_u["repositioning_off"]["average_delivery_time_minutes"]["mean"], 2),
            round(sc_s30["repositioning_off"]["average_delivery_time_minutes"]["mean"], 2),
            round(sc_s15["repositioning_off"]["average_delivery_time_minutes"]["mean"], 2),
        ),
    )
    chart1_data.add_series(
        "selective_surge (ON)",
        (
            round(sc_u["repositioning_on"]["average_delivery_time_minutes"]["mean"], 2),
            round(sc_s30["repositioning_on"]["average_delivery_time_minutes"]["mean"], 2),
            round(sc_s15["repositioning_on"]["average_delivery_time_minutes"]["mean"], 2),
        ),
    )
    add_rect(s8, 0.65, 1.50, 6.0, 3.65, fill_color=CARD_BG, border_color=BORDER)
    add_textbox(s8, 0.85, 1.60, 5.6, 0.30, "Average Delivery Time (min) — Lower is Better", font_size=12, bold=True, color=TEXT_MAIN)
    c1 = s8.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(0.80), Inches(1.95), Inches(5.7), Inches(3.05), chart1_data
    ).chart
    c1.has_legend = True
    c1.legend.position = XL_LEGEND_POSITION.BOTTOM
    c1.legend.font.size = Pt(10)
    c1.legend.font.color.rgb = TEXT_MUTED
    c1.category_axis.tick_labels.font.size = Pt(10)
    c1.category_axis.tick_labels.font.color.rgb = TEXT_MUTED
    c1.value_axis.tick_labels.font.size = Pt(9.5)
    c1.value_axis.tick_labels.font.color.rgb = TEXT_MUTED
    c1.value_axis.maximum_scale = 12.0
    c1.value_axis.minimum_scale = 0.0
    c1.series[0].format.fill.solid()
    c1.series[0].format.fill.fore_color.rgb = RGBColor(100, 116, 139)
    c1.series[1].format.fill.solid()
    c1.series[1].format.fill.fore_color.rgb = CYAN

    # Right chart: Average Pickup ETA (min)
    chart2_data = CategoryChartData()
    chart2_data.categories = ["Uniform (30R)", "Surge (30R)", "Surge (15R)"]
    chart2_data.add_series(
        "Baseline (OFF)",
        (
            round(sc_u["repositioning_off"]["average_pickup_eta_minutes"]["mean"], 2),
            round(sc_s30["repositioning_off"]["average_pickup_eta_minutes"]["mean"], 2),
            round(sc_s15["repositioning_off"]["average_pickup_eta_minutes"]["mean"], 2),
        ),
    )
    chart2_data.add_series(
        "selective_surge (ON)",
        (
            round(sc_u["repositioning_on"]["average_pickup_eta_minutes"]["mean"], 2),
            round(sc_s30["repositioning_on"]["average_pickup_eta_minutes"]["mean"], 2),
            round(sc_s15["repositioning_on"]["average_pickup_eta_minutes"]["mean"], 2),
        ),
    )
    add_rect(s8, 6.85, 1.50, 5.8, 3.65, fill_color=CARD_BG, border_color=BORDER)
    add_textbox(s8, 7.05, 1.60, 5.4, 0.30, "Average Pickup ETA (min) — Lower is Better", font_size=12, bold=True, color=TEXT_MAIN)
    c2 = s8.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(7.00), Inches(1.95), Inches(5.5), Inches(3.05), chart2_data
    ).chart
    c2.has_legend = True
    c2.legend.position = XL_LEGEND_POSITION.BOTTOM
    c2.legend.font.size = Pt(10)
    c2.legend.font.color.rgb = TEXT_MUTED
    c2.category_axis.tick_labels.font.size = Pt(10)
    c2.category_axis.tick_labels.font.color.rgb = TEXT_MUTED
    c2.value_axis.tick_labels.font.size = Pt(9.5)
    c2.value_axis.tick_labels.font.color.rgb = TEXT_MUTED
    c2.value_axis.maximum_scale = 3.5
    c2.value_axis.minimum_scale = 0.0
    c2.series[0].format.fill.solid()
    c2.series[0].format.fill.fore_color.rgb = RGBColor(100, 116, 139)
    c2.series[1].format.fill.solid()
    c2.series[1].format.fill.fore_color.rgb = GREEN

    # Bottom 4 KPI callout cards
    kpis = [
        ("-9.0% to -9.3%", "Avg delivery time (-0.83 to -0.89m)\nImproved in 30/30 seeds (all scenarios)", CYAN),
        ("-33.5% to -45.3%", "Avg pickup ETA (-0.85 to -0.89m)\nSurge window ETA up to -49.6%", GREEN),
        ("-5.0% to -7.5%", "P95 delivery time (-0.68 to -0.98m)\nImproved in 28–30/30 seeds", CYAN),
        ("-16.0% to -23.3%", "Rider busy-time CV (-0.11 to -0.12)\nMore balanced fleet workload", GREEN),
    ]
    for idx, (val, desc, accent) in enumerate(kpis):
        x = 0.65 + idx * 3.05
        add_rect(s8, x, 5.35, 2.88, 1.40, fill_color=CARD_ALT, border_color=accent)
        add_textbox(s8, x + 0.14, 5.46, 2.60, 0.40, val, font_size=19, bold=True, color=accent)
        add_textbox(s8, x + 0.14, 5.90, 2.60, 0.75, desc, font_size=10, color=TEXT_MUTED)

    # ------------------------------------------------------------------
    # SLIDE 9 — Trade-offs and Limitations
    # ------------------------------------------------------------------
    s9 = prs.slides.add_slide(blank)
    set_bg(s9)
    add_header(s9, "TRANSPARENCY", "Measured Trade-offs & Model Limitations", 9)

    add_rect(s9, 0.65, 1.55, 5.85, 5.15, fill_color=CARD_BG, border_color=AMBER)
    add_textbox(s9, 0.85, 1.72, 5.45, 0.34, "OPERATIONAL TRADE-OFFS", font_size=12, bold=True, color=AMBER)
    add_bullets(
        s9, 0.85, 2.18, 5.45, 4.3,
        [
            ("Additional Rider Distance (+5.9% to +6.7%):", "Total rider distance rose by +8.25 to +10.67 km per 4-hour run (30.0–34.0 km repositioning vs. 21.8–23.3 km shorter pickup legs)."),
            ("Modest SLA Gains (+0.25 to +0.57 pp):", "Median SLA difference was 0.00 pp; baseline SLA already exceeded 92.6%. Under 15-rider surge, Wilcoxon p = 0.0801 is not significant."),
            ("Speed vs. Travel Trade-off:", "The system trades modest deadhead repositioning travel for faster deliveries and lower rider workload variation."),
        ],
        title_color=TEXT_MAIN, body_color=TEXT_MUTED, font_size=12.5, space_after=14,
    )

    add_rect(s9, 6.80, 1.55, 5.85, 5.15, fill_color=CARD_ALT, border_color=BORDER)
    add_textbox(s9, 7.00, 1.72, 5.45, 0.34, "SIMULATION MODEL LIMITATIONS", font_size=12, bold=True, color=CYAN)
    add_bullets(
        s9, 7.00, 2.18, 5.45, 4.3,
        [
            ("Synthetic Digital Twin:", "All results come from a SimPy model; they do not establish real-world production performance or cost savings."),
            ("Simplified Travel Geometry:", "Uses straight-line Haversine distances at a fixed 18 km/h without road networks, turns, or traffic congestion."),
            ("Static Initial Inventory:", "No mid-run SKU replenishment occurs; high arrival rates deplete stock rather than saturating riders."),
            ("Non-Interruptible Repositioning:", "Once a rider starts repositioning, the leg completes before the rider becomes available for assignment."),
        ],
        title_color=TEXT_MAIN, body_color=TEXT_MUTED, font_size=12.5, space_after=12,
    )

    # ------------------------------------------------------------------
    # SLIDE 10 — Closing
    # ------------------------------------------------------------------
    s10 = prs.slides.add_slide(blank)
    set_bg(s10)
    add_textbox(s10, 0.65, 1.15, 12.0, 0.85, "SwiftOps AI", font_size=46, bold=True, color=TEXT_MAIN, align=PP_ALIGN.CENTER)
    add_textbox(
        s10, 0.65, 2.02, 12.0, 0.55,
        "\"From reactive delivery assignment to adaptive network intelligence.\"",
        font_size=21, bold=True, color=CYAN, align=PP_ALIGN.CENTER,
    )

    closing_cards = [
        ("PREDICT", "Detect localized store surges from rolling arrival rates, pending queues, and stock."),
        ("OPTIMIZE", "Evaluate store inventory, picker capacity, fairness, and adaptive dispatch costs."),
        ("ADAPT", "Reposition idle riders proactively with cost-aware gates and handle disruptions."),
        ("VALIDATE", "Verify every change with paired demand fingerprints and holdout statistics."),
    ]
    for idx, (ch, cb) in enumerate(closing_cards):
        x = 0.65 + idx * 3.05
        add_rect(s10, x, 3.05, 2.88, 2.35, fill_color=CARD_BG, border_color=CYAN if idx % 2 == 0 else GREEN)
        add_textbox(s10, x + 0.18, 3.25, 2.52, 0.40, ch, font_size=17, bold=True, color=CYAN if idx % 2 == 0 else GREEN)
        add_textbox(s10, x + 0.18, 3.75, 2.52, 1.45, cb, font_size=12, color=TEXT_MUTED)

    add_rect(s10, 1.85, 5.75, 9.6, 0.85, fill_color=CARD_ALT, border_color=GREEN)
    add_textbox(
        s10, 2.05, 5.85, 9.2, 0.65,
        "30 Unseen Holdout Seeds (91–120)  ·  -9.0% to -9.3% Avg Delivery Time  ·  Explainable Decisions  ·  Reproducible Digital Twin",
        font_size=13, bold=True, color=GREEN, align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE,
    )
    add_textbox(s10, 0.65, 7.05, 8.0, 0.28, "SwiftOps AI  ·  Adaptive Intelligence for Quick Commerce", font_size=9.5, color=TEXT_DIM)
    add_textbox(s10, 11.2, 7.05, 1.48, 0.28, "10 / 10", font_size=9.5, bold=True, color=TEXT_MUTED, align=PP_ALIGN.RIGHT)

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(OUT_PATH))
    print(f"Saved {OUT_PATH} ({len(prs.slides)} slides)")


if __name__ == "__main__":
    build_presentation()
