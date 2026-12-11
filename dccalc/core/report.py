"""Result / report model shared by every calculator.

A calculator builds a :class:`Result` step by step.  Each :class:`Step` keeps

* a description            ("Apparent power")
* the symbolic formula     ("S = P / PF")
* the substituted formula  ("S = 100 / 0.9")
* the value and its unit   (111.11, "kVA")

so the GUI (or an export) can show the full calculation base.
"""

from __future__ import annotations

import html
import math
from dataclasses import dataclass, field
from typing import Any


def fmt(value: Any, nd: int | None = None) -> str:
    """Human friendly number formatting with thousands separators."""
    if isinstance(value, bool) or value is None:
        return str(value)
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return str(value)
        if nd is not None:
            return f"{value:,.{nd}f}"
        a = abs(value)
        if a == 0:
            return "0"
        if a < 0.01:
            return f"{value:.3e}"
        decimals = 1 if a >= 1000 else 2 if a >= 10 else 3 if a >= 1 else 4
        text = f"{value:,.{decimals}f}"
        return text.rstrip("0").rstrip(".") if "." in text else text
    return str(value)


@dataclass
class Step:
    label: str
    formula: str = ""
    subst: str = ""
    value: Any = None
    unit: str = ""


@dataclass
class Section:
    title: str
    steps: list[Step] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class BomItem:
    item: str
    qty: Any
    unit: str
    spec: str = ""
    group: str = ""


class Result:
    """Container for a full calculation with its calculation base."""

    def __init__(self, title: str, standard: str = "IEC"):
        self.title = title
        self.standard = standard
        self.inputs: list[tuple[str, Any, str]] = []
        self.sections: list[Section] = []
        self.outputs: dict[str, tuple[str, Any, str]] = {}
        self.warnings: list[str] = []
        self.oks: list[str] = []
        self.notes: list[str] = []
        self.bom: list[BomItem] = []
        # Chart specs for the GUI (see dccalc/gui/charts.py): dicts with a "type" key.
        self.charts: list[dict] = []
        self.links: dict[str, float] = {}  # machine values for chaining tabs

    # -- building -------------------------------------------------------
    def inp(self, label: str, value: Any, unit: str = "") -> None:
        self.inputs.append((label, value, unit))

    def section(self, title: str) -> Section:
        sec = Section(title)
        self.sections.append(sec)
        return sec

    def _cur(self) -> Section:
        if not self.sections:
            self.section("Calculation")
        return self.sections[-1]

    def step(self, label: str, formula: str = "", subst: str = "",
             value: Any = None, unit: str = "") -> Any:
        self._cur().steps.append(Step(label, formula, subst, value, unit))
        return value

    def note(self, text: str) -> None:
        self._cur().notes.append(text)

    def chart(self, kind: str, title: str, **spec: Any) -> None:
        """Attach a chart: kind = bars | line | triangle | psychro."""
        self.charts.append({"type": kind, "title": title, **spec})

    def out(self, key: str, label: str, value: Any, unit: str = "") -> Any:
        self.outputs[key] = (label, value, unit)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            self.links[key] = float(value)
        return value

    def warn(self, text: str) -> None:
        self.warnings.append(text)

    def ok(self, text: str) -> None:
        self.oks.append(text)

    def general_note(self, text: str) -> None:
        self.notes.append(text)

    def add_bom(self, item: str, qty: Any, unit: str, spec: str = "",
                group: str = "") -> None:
        self.bom.append(BomItem(item, qty, unit, spec, group or self.title))

    def value(self, key: str) -> Any:
        return self.outputs[key][1]

    # -- rendering ------------------------------------------------------
    def segments(self) -> list[tuple[str, str]]:
        """Return a list of (text, tag) pairs for rich rendering.

        Tags: title, h, label, formula, subst, result, warn, ok, note, plain.
        """
        s: list[tuple[str, str]] = []
        add = s.append
        add((f"{self.title}\n", "title"))
        add((f"Standard basis: {self.standard}\n\n", "note"))
        if self.inputs:
            add(("INPUTS\n", "h"))
            for label, val, unit in self.inputs:
                add((f"  {label:<46} {fmt(val)} {unit}\n", "plain"))
            add(("\n", "plain"))
        for n, sec in enumerate(self.sections, 1):
            add((f"{n}. {sec.title.upper()}\n", "h"))
            for st in sec.steps:
                add((f"  • {st.label}\n", "label"))
                if st.formula:
                    add((f"      Formula : {st.formula}\n", "formula"))
                if st.subst:
                    add((f"      Calc    : {st.subst}\n", "subst"))
                if st.value is not None:
                    add((f"      Result  : {fmt(st.value)} {st.unit}\n", "result"))
            for nt in sec.notes:
                add((f"    ℹ {nt}\n", "note"))
            add(("\n", "plain"))
        if self.outputs:
            add(("RESULTS SUMMARY\n", "h"))
            for label, val, unit in self.outputs.values():
                add((f"  {label:<46} {fmt(val)} {unit}\n", "result"))
            add(("\n", "plain"))
        if self.bom:
            add(("MATERIAL / EQUIPMENT LIST\n", "h"))
            add((f"  {'Item':<44} {'Qty':>12}  {'Unit':<6} Specification\n", "label"))
            for b in self.bom:
                add((f"  {b.item:<44} {fmt(b.qty):>12}  {b.unit:<6} {b.spec}\n", "plain"))
            add(("\n", "plain"))
        if self.oks or self.warnings:
            add(("CHECKS\n", "h"))
            for o in self.oks:
                add((f"  ✔ {o}\n", "ok"))
            for w in self.warnings:
                add((f"  ⚠ {w}\n", "warn"))
            add(("\n", "plain"))
        if self.notes:
            add(("NOTES\n", "h"))
            for nt in self.notes:
                add((f"  - {nt}\n", "note"))
        return s

    def to_text(self) -> str:
        return "".join(t for t, _ in self.segments())

    def to_html(self) -> str:
        cls = {"title": "t", "h": "h", "label": "l", "formula": "f", "subst": "s",
               "result": "r", "warn": "w", "ok": "o", "note": "n", "plain": "p"}
        body = "".join(f'<span class="{cls.get(tag, "p")}">{html.escape(t)}</span>'
                       for t, tag in self.segments())
        return f"<section><pre>{body}</pre></section>"


HTML_HEAD = """<!DOCTYPE html><html><head><meta charset="utf-8">
<title>{title}</title><style>
body{{font-family:system-ui,sans-serif;margin:2rem;background:#fafafa;color:#222}}
section{{background:#fff;border:1px solid #ddd;border-radius:8px;padding:1rem;margin:1rem 0}}
pre{{font-family:Consolas,'DejaVu Sans Mono',monospace;font-size:13px;white-space:pre-wrap}}
.t{{font-size:17px;font-weight:bold;color:#0b3d91}}.h{{font-weight:bold;color:#0b3d91}}
.l{{font-weight:bold}}.f{{color:#6a1b9a}}.s{{color:#455a64}}.r{{color:#1b5e20;font-weight:bold}}
.w{{color:#b71c1c;font-weight:bold}}.o{{color:#2e7d32}}.n{{color:#5d4037;font-style:italic}}
</style></head><body><h1>{title}</h1><p>{subtitle}</p>
"""
