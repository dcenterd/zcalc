"""Equipment part-number lookup: fetch or import a manufacturer's datasheet,
read the ratings the calculators need, and cache them locally.

Pipeline for ``lookup(kind, part)``::

    cache  →  manufacturer URL (product page / datasheet)  →  error with next steps

and, when the site refuses automated access, ``import_file(kind, part, path)``
reads a datasheet the user downloaded in a browser (PDF via poppler's
``pdftotext``, or saved HTML / text).

Nothing is guessed: a value that is not found is reported as ``missing``, and
values that disagree (for example V × I vs. the listed load capacity) are
reported as ``conflict`` with the conservative value chosen and explained.

Supported kinds: ``pdu``, ``ups``, ``cooling`` (in-row / CRAH), ``battery``
(battery cabinet / module) and ``generator``.  Adding another kind: list its
fields in ``FIELDS``, write ``parse_<kind>(text, part, title) -> PartSpec`` using
:func:`label_values`, a mapper ``<kind>_calc_values(spec) -> (inputs, basis)``,
and register them in ``PARSERS`` / ``MAPPERS``; add URL patterns to ``SOURCES``
if the manufacturer serves datasheets to automated clients.
"""

from __future__ import annotations

import datetime as _dt
import html as _html
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable

USER_AGENT = "dccalc/0.9 (datacenter engineering calculator)"
TIMEOUT_S = 15

# Status of one field
FOUND, MISSING, CONFLICT, USER = "found", "missing", "conflict", "user-entered"


class LookupError_(Exception):
    """Lookup failed; ``url`` is a page the user can open in a browser."""

    def __init__(self, message: str, url: str = ""):
        super().__init__(message)
        self.url = url


@dataclass
class PartSpec:
    kind: str
    part: str
    title: str = ""
    values: dict[str, Any] = field(default_factory=dict)
    status: dict[str, str] = field(default_factory=dict)
    raw: dict[str, str] = field(default_factory=dict)       # verbatim datasheet text
    notes: list[str] = field(default_factory=list)
    source: str = ""
    retrieved: str = ""

    def set(self, key: str, value: Any, raw: str = "", status: str = FOUND) -> None:
        self.values[key] = value
        self.status[key] = status
        if raw:
            self.raw[key] = raw

    def missing(self, key: str) -> None:
        self.values.setdefault(key, None)
        self.status.setdefault(key, MISSING)

    def to_json(self) -> dict:
        return asdict(self)

    @classmethod
    def from_json(cls, d: dict) -> "PartSpec":
        return cls(**d)


# ---------------------------------------------------------------------------
# Text extraction
# ---------------------------------------------------------------------------
class _HtmlText(HTMLParser):
    """HTML → text: one line per block / table row, cells separated by 3 spaces,
    so spec tables read like 'Label   value'."""

    BLOCK = {"p", "div", "li", "tr", "br", "h1", "h2", "h3", "h4", "h5", "h6", "dt", "dd",
             "table", "section", "ul", "ol", "title"}
    SKIP = {"script", "style", "noscript", "svg"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in ("td", "th", "dd"):
            self.parts.append("   ")
        elif tag in self.BLOCK:
            self.parts.append("\n")
        self._in_title = tag == "title"

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        elif tag in self.BLOCK:
            self.parts.append("\n")
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self.skip:
            return
        if self._in_title:
            self.title += data
        self.parts.append(re.sub(r"\s+", " ", data))


def html_to_text(doc: str) -> tuple[str, str]:
    """Return (text, title)."""
    p = _HtmlText()
    p.feed(doc)
    lines = [ln.strip() for ln in "".join(p.parts).split("\n")]
    return "\n".join(ln for ln in lines if ln), _html.unescape(p.title.strip())


def pdf_to_text(path: str | Path) -> str:
    exe = shutil.which("pdftotext")
    if not exe:
        raise LookupError_("Reading PDF datasheets needs 'pdftotext' (poppler-utils). Install it "
                           "(e.g. sudo apt install poppler-utils) or save the product page as HTML.")
    out = subprocess.run([exe, "-layout", str(path), "-"], capture_output=True, timeout=60)
    if out.returncode != 0:
        raise LookupError_(f"pdftotext could not read {path}: {out.stderr.decode(errors='replace')[:200]}")
    return out.stdout.decode("utf-8", errors="replace")


_LABEL_LINE = re.compile(r"^\s{0,3}(\S[^\t]*?)(?:\s{2,}|\t+)(\S.*)$")
_CONT_LINE = re.compile(r"^\s{8,}(\S.*)$")


def label_values(text: str) -> list[tuple[str, str]]:
    """Split datasheet text into (label, value) pairs.

    Works for ``pdftotext -layout`` output (label column, value column, wrapped
    values indented) and for :func:`html_to_text` output.
    """
    pairs: list[tuple[str, str]] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        m = _LABEL_LINE.match(line)
        if m and len(m.group(1)) <= 60:
            pairs.append((m.group(1).strip(), m.group(2).strip()))
            continue
        c = _CONT_LINE.match(line)
        if c and pairs and len(c.group(1)) <= 60:   # wrapped value (long lines are page furniture)
            label, value = pairs[-1]
            pairs[-1] = (label, f"{value}; {c.group(1).strip()}")
    return pairs


def _find(pairs, *labels: str) -> list[tuple[str, str]]:
    """All (label, value) whose label matches one of ``labels`` (case-insensitive, exact)."""
    want = {lb.lower() for lb in labels}
    return [(lb, v) for lb, v in pairs if lb.lower().rstrip(":") in want]


def _num(s: str) -> float | None:
    m = re.search(r"(\d+(?:[.,]\d+)?)", s)
    return float(m.group(1).replace(",", ".")) if m else None


# ---------------------------------------------------------------------------
# PDU parser
# ---------------------------------------------------------------------------
PDU_FIELDS = {  # key: (label shown to user, unit)
    "phase": ("Input phase", ""),
    "voltage_v": ("Input voltage (L-L for 3φ)", "V"),
    "current_a": ("Max input current per phase", "A"),
    "capacity_va": ("Load capacity", "VA"),
    "plug": ("Input connection / plug", ""),
    "outlets": ("Outlets", ""),
    "frequency": ("Input frequency", ""),
}

_V_LABELS = ("Main Input Voltage", "Nominal Input Voltage", "Input Voltage", "Rated voltage",
             "Input voltage rating")
_I_LABELS = ("Max line current", "Max current draw", "Input current limits", "Maximum Input Current",
             "Max input current", "Maximum line current", "Max Total Current Draw per Phase",
             "Input current")
_CAP_LABELS = ("Load Capacity", "Maximum Total Power", "Max output power", "Power capacity",
               "Maximum input power", "Load capacity (VA)")
_PLUG_LABELS = ("Input Connections", "Input connection type", "Input plug", "Plug type", "Input")
_OUT_LABELS = ("Number of power socket outlets", "Output Connections", "Outlets", "Output outlets")
_PHASE_LABELS = ("Number of phases", "Input phase", "Phase", "Network number of phases")
_F_LABELS = ("Input Frequency", "Main input frequency", "Frequency")


def _phase_from(s: str) -> str | None:
    s = s.lower()
    if re.search(r"3\s*(?:ph|phase|φ)|three[- ]phase|\b3p\b|3w\s*\+|l1-l2-l3|wye|delta", s):
        return "3-phase"
    if re.search(r"1\s*(?:ph|phase|φ)|single[- ]phase|\b1p\b", s):
        return "1-phase"
    return None


def _va_from(s: str) -> float | None:
    """'10000 VA', '10 kVA', '10.0kW' → VA (W treated as VA, noted by caller)."""
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(k?)\s*(VA|W)\b", s, re.I)
    if not m:
        return None
    v = float(m.group(1).replace(",", "."))
    return v * 1000 if m.group(2).lower() == "k" else v


def _head_title(text: str, part: str) -> str:
    """Product name printed above the part number at the top of a datasheet."""
    lines = [ln.strip() for ln in text.splitlines()[:40] if ln.strip()]
    for i, ln in enumerate(lines):
        if ln.upper() == part.upper():
            start = max((j + 1 for j in range(i) if lines[j].lower() in ("specifications", "product data sheet")),
                        default=max(0, i - 4))
            return " ".join(lines[start:i])
    return ""


def _new(kind: str, part: str, text: str, title: str) -> tuple[PartSpec, list[tuple[str, str]]]:
    spec = PartSpec(kind, part.upper())
    spec.title = re.sub(r"\s+", " ", title or _head_title(text, part)).strip()
    return spec, label_values(text)


def _finish(spec: PartSpec) -> PartSpec:
    for key in FIELDS[spec.kind]:
        spec.missing(key)
    return spec


def parse_pdu(text: str, part: str, title: str = "") -> PartSpec:
    spec, pairs = _new("pdu", part, text, title)

    # --- voltage and phase
    v_hits = _find(pairs, *_V_LABELS)
    phase = None
    for lb, val in _find(pairs, *_PHASE_LABELS) + v_hits:
        phase = phase or _phase_from(val)
    if v_hits:
        lb, val = v_hits[0]
        v, note = _voltage(val, phase)
        if v:
            spec.set("voltage_v", v, f"{lb}: {val}")
            if note:
                spec.notes.append(note)
    if "voltage_v" not in spec.values and spec.title:
        m = re.search(r"(\d{3})\s*V\b", spec.title)
        if m:
            spec.set("voltage_v", float(m.group(1)), f"Title: {spec.title}")
    if phase:
        spec.set("phase", phase, (v_hits[0][0] + ": " + v_hits[0][1]) if v_hits else "")
    elif spec.title and _phase_from(spec.title):
        spec.set("phase", _phase_from(spec.title), f"Title: {spec.title}")

    # --- current: take the lowest of the published limits; flag disagreement
    i_hits = [(lb, val, _num(val)) for lb, val in _find(pairs, *_I_LABELS) if re.search(r"\bA\b", val)]
    i_hits = [h for h in i_hits if h[2]]
    if i_hits:
        lo = min(i_hits, key=lambda h: h[2])
        spec.set("current_a", lo[2], "; ".join(f"{lb}: {val}" for lb, val, _ in i_hits))
        if len({h[2] for h in i_hits}) > 1:
            spec.status["current_a"] = CONFLICT
            spec.notes.append(f"Current limits differ ({', '.join(f'{lb} {n:g} A' for lb, _, n in i_hits)}); "
                              f"using the lowest, {lo[2]:g} A.")

    # --- capacity
    for lb, val in _find(pairs, *_CAP_LABELS):
        va = _va_from(val)
        if va:
            spec.set("capacity_va", va, f"{lb}: {val}")
            if re.search(r"\d\s*k?W\b", val) and not re.search(r"VA\b", val, re.I):
                spec.notes.append("Capacity is published in W; used as VA (PF 1).")
            break
    if "capacity_va" not in spec.values and spec.title:
        va = _va_from(spec.title)
        if va:
            spec.set("capacity_va", va, f"Title: {spec.title}")
            spec.notes.append("Load capacity taken from the product title.")

    # --- plug, outlets, frequency (informational)
    for key, labels in (("plug", _PLUG_LABELS), ("outlets", _OUT_LABELS), ("frequency", _F_LABELS)):
        hits = _find(pairs, *labels)
        if hits:
            spec.set(key, hits[0][1], f"{hits[0][0]}: {hits[0][1]}")

    # --- cross-check V × I against the listed capacity
    v, i, cap = (spec.values.get(k) for k in ("voltage_v", "current_a", "capacity_va"))
    if v and i and cap and spec.values.get("phase"):
        k = math.sqrt(3) if spec.values["phase"] == "3-phase" else 1.0
        vi = k * v * i
        if abs(vi - cap) / cap > 0.05:
            spec.status["capacity_va"] = CONFLICT
            spec.notes.append(
                f"{'√3 × ' if k > 1 else ''}{v:g} V × {i:g} A = {vi:,.0f} VA differs from the listed "
                f"load capacity {cap:,.0f} VA; the calculation uses the lower value, "
                f"{min(vi, cap):,.0f} VA.")

    return _finish(spec)


def pdu_calc_values(spec: PartSpec) -> tuple[dict, str]:
    """Map a PDU spec onto Capacity-tab inputs. Returns (values, basis text).

    Raises ValueError when a value the calculation needs is missing.
    """
    need = [k for k in ("phase", "voltage_v", "current_a") if not spec.values.get(k)]
    if need:
        raise ValueError("Missing for the calculation: " +
                         ", ".join(PDU_FIELDS[k][0] for k in need) + ". Enter them by hand.")
    vals = {"pdu_phase": spec.values["phase"], "pdu_voltage": float(spec.values["voltage_v"]),
            "pdu_amps": float(spec.values["current_a"]), "pdu_part": spec.part,
            "pdu_rated_kva": 0.0}
    cap = spec.values.get("capacity_va")
    if cap:
        vals["pdu_rated_kva"] = float(cap) / 1000
        # The datasheet maximum is already the manufacturer's continuous limit.
        vals["pdu_max_loading_pct"] = 100.0
        basis = (f"Datasheet load capacity {cap / 1000:g} kVA (capped by V × I), loading limit 100 % "
                 "because the manufacturer's maximum is already a continuous rating.")
    else:
        basis = (f"No load capacity published: V × I from {vals['pdu_amps']:g} A; "
                 "keep the PDU max loading (80 %) to derate.")
    return vals, basis



# ---------------------------------------------------------------------------
# Shared value readers
# ---------------------------------------------------------------------------
_NUM = r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"


def _f(x: str) -> float:
    return float(x.replace(",", ""))


def _power(val: str) -> dict[str, float]:
    """Pull kVA and kW out of text like '50 kVA', '100000 W', '1,000 kVA / 800 kWe'."""
    out: dict[str, float] = {}
    for m in re.finditer(_NUM + r"\s*([kKM]?)\s*(VA|W)(?:e|m)?\b", val):
        v = _f(m.group(1)) * {"": 0.001, "k": 1, "K": 1, "M": 1000}[m.group(2)]
        out.setdefault("kva" if m.group(3) == "VA" else "kw", v)
    return out


def _first(pairs, labels, test=None) -> tuple[str, str] | None:
    for lb, val in _find(pairs, *labels):
        if test is None or test(val):
            return lb, val
    return None


def _voltage(val: str, phase: str | None) -> tuple[float | None, str]:
    """Nominal voltage from a datasheet value.

    * Wrapped values ('400 V; 380 V; 415 V') list alternatives: the first is nominal.
    * One segment with two voltages ('230 V L-N / 400 V L-L') is a wye pair: the
      calculator needs line-to-line, the higher one.
    * Ranges ('340...460 V') are tolerances, not a nominal value.
    """
    segments = [seg for seg in val.split(";") if seg.strip()]
    for seg in segments:
        seg = re.sub(r"\d+(?:\.\d+)?\s*(?:\.\.\.|…|-|–|to)\s*\d+(?:\.\d+)?\s*V\w*", " ", seg)
        volts = [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)\s*V(?:AC|DC)?\b", seg)]
        if not volts:
            continue
        note = ""
        if len(segments) > 1:
            note = f"Several voltages listed ({val}); using the first, {max(volts):g} V."
        if len(volts) > 1:
            note = f"Two voltages in '{seg.strip()}'; using the line-to-line value, {max(volts):g} V."
        return max(volts), note
    return None, ""


def _title_power(spec: PartSpec) -> dict[str, float]:
    return _power(spec.title) if spec.title else {}


# ---------------------------------------------------------------------------
# UPS
# ---------------------------------------------------------------------------
def parse_ups(text: str, part: str, title: str = "") -> PartSpec:
    spec, pairs = _new("ups", part, text, title)
    hit = _first(pairs, ("Rated power in VA", "Output power capacity (VA)", "Rated output power (VA)",
                         "Output Power Capacity", "Rated power", "Nominal power"),
                 lambda v: "kva" in _power(v))
    if hit:
        spec.set("rated_kva", _power(hit[1])["kva"], f"{hit[0]}: {hit[1]}")
    hit = _first(pairs, ("Rated power in W", "Output power capacity (W)", "Rated output power (W)",
                         "Output Power Capacity", "Rated power", "Nominal power"),
                 lambda v: "kw" in _power(v))
    if hit:
        spec.set("rated_kw", _power(hit[1])["kw"], f"{hit[0]}: {hit[1]}")
    if "rated_kw" not in spec.values and "kw" in _title_power(spec):
        spec.set("rated_kw", _title_power(spec)["kw"], f"Title: {spec.title}")
        spec.notes.append("kW rating taken from the product title.")
    hit = _first(pairs, ("Maximum configurable power in", "Maximum configurable power",
                         "Scalable to", "Maximum power"), lambda v: "kva" in _power(v))
    if hit:
        spec.set("max_kva", _power(hit[1])["kva"], f"{hit[0]}: {hit[1]}")

    phase = None
    for key, labels in (("input_v", ("Main input voltage", "Nominal input voltage", "Input voltage")),
                        ("output_v", ("Output voltage", "Nominal output voltage"))):
        hit = _first(pairs, labels)
        if hit:
            phase = phase or _phase_from(hit[1])
            v, note = _voltage(hit[1], _phase_from(hit[1]))
            if v:
                spec.set(key, v, f"{hit[0]}: {hit[1]}")
                if note and note not in spec.notes:
                    spec.notes.append(note)
    if phase:
        spec.set("phase", phase)
    hit = _first(pairs, ("Maximum input current", "Max input current", "Input current"),
                 lambda v: re.search(r"\bA\b", v) is not None)
    if hit:
        spec.set("max_input_a", _num(hit[1]), f"{hit[0]}: {hit[1]}")

    # Efficiency: only a figure for normal (double-conversion / online) operation is usable.
    for lb, val in _find(pairs, "Efficiency", "Efficiency at full load", "Efficiency in online mode",
                         "Efficiency in double conversion mode", "Online efficiency",
                         "Efficiency (double conversion)", "Efficiency at 100% load"):
        m = re.search(r"(\d+(?:\.\d+)?)\s*%", val)
        if not m:
            continue
        if re.search(r"battery|eco|bypass|green", val, re.I):
            spec.notes.append(f"Efficiency {m.group(1)} % is stated for another mode ('{val}'); "
                              "not used as the normal (double-conversion) efficiency.")
            continue
        spec.set("efficiency_pct", float(m.group(1)), f"{lb}: {val}")
        break

    hit = _first(pairs, ("Number of power module filled", "Power modules installed",
                         "Number of power modules", "Installed power modules"))
    if hit and _num(hit[1]) is not None:
        spec.set("modules", int(_num(hit[1])), f"{hit[0]}: {hit[1]}")
        free = _first(pairs, ("Number of power module free", "Free power module slots"))
        if free and _num(free[1]) is not None:
            spec.set("module_slots", int(_num(hit[1]) + _num(free[1])),
                     f"{hit[0]}: {hit[1]}; {free[0]}: {free[1]}")
    for key, labels in (("battery_v", ("Battery voltage", "Nominal battery voltage")),
                        ("topology", ("UPS topology", "Topology"))):
        hit = _first(pairs, labels)
        if hit:
            spec.set(key, hit[1], f"{hit[0]}: {hit[1]}")

    pres = " ".join(v for lb, v in _find(pairs, "Presentation")) + " " + spec.title
    spec.set("type", "Modular" if ("modules" in spec.values or re.search(r"modular|scalable", pres, re.I))
             else "Standalone", "Power modules listed" if "modules" in spec.values else
             ("Description: modular / scalable" if re.search(r"modular|scalable", pres, re.I)
              else "No power modules listed"))
    kva, kw = spec.values.get("rated_kva"), spec.values.get("rated_kw")
    if kva and kw and kw > kva * 1.001:
        spec.status["rated_kw"] = CONFLICT
        spec.notes.append(f"kW rating {kw:g} is above the kVA rating {kva:g}; check the datasheet.")
    return _finish(spec)


def ups_calc_values(spec: PartSpec) -> tuple[dict, str]:
    v = spec.values
    kva = v.get("rated_kva") or (v.get("rated_kw") if v.get("rated_kw") else None)
    if not kva:
        raise ValueError("Missing for the calculation: UPS kVA (or kW) rating. Enter it by hand.")
    pf = round(v["rated_kw"] / v["rated_kva"], 3) if v.get("rated_kw") and v.get("rated_kva") else 1.0
    vals = {"ups_part": spec.part, "ups_pf": min(pf, 1.0)}
    if str(v.get("type", "")).lower().startswith("modular") and v.get("modules"):
        n = int(v["modules"])
        vals.update(ups_type="Modular", ups_unit_kva=round(kva / n, 3),
                    ups_modules_per_frame=int(v.get("module_slots") or n),
                    ups_frame_kva=float(v.get("max_kva") or kva))
        basis = (f"Modular: {kva:g} kVA with {n} power modules → {kva / n:g} kVA per module; "
                 f"frame limit {vals['ups_frame_kva']:g} kVA.")
    else:
        vals.update(ups_type="Standalone", ups_unit_kva=float(kva))
        basis = f"Standalone unit {kva:g} kVA."
    basis += f" Output PF (kW/kVA) {vals['ups_pf']:g}."
    if v.get("efficiency_pct"):
        vals["ups_eff_pct"] = float(v["efficiency_pct"])
        basis += f" Efficiency {v['efficiency_pct']:g} %."
    else:
        basis += " Efficiency not published as a number: the current value is kept."
    return vals, basis


# ---------------------------------------------------------------------------
# Cooling (in-row / CRAH)
# ---------------------------------------------------------------------------
def _cool_kw(val: str) -> float | None:
    m = re.search(_NUM + r"\s*kW\b", val)
    if m:
        return _f(m.group(1))
    m = re.search(_NUM + r"\s*BTU/?h", val, re.I)
    if m:
        return _f(m.group(1)) / 3412.14
    m = re.search(_NUM + r"\s*(?:tons?|TR)\b", val, re.I)
    if m:
        return _f(m.group(1)) * 3.516853
    return None


def parse_cooling(text: str, part: str, title: str = "") -> PartSpec:
    spec, pairs = _new("cooling", part, text, title)
    hit = _first(pairs, ("Net sensible cooling capacity", "Net sensible capacity",
                         "Sensible cooling capacity", "Net total cooling capacity",
                         "Total net cooling capacity", "Net cooling capacity", "Cooling capacity",
                         "Nominal cooling capacity", "Total cooling capacity"),
                 lambda v: _cool_kw(v) is not None)
    if hit:
        spec.set("capacity_kw", round(_cool_kw(hit[1]), 3), f"{hit[0]}: {hit[1]}")
        if not re.search(r"sensible", hit[0], re.I):
            spec.notes.append(f"'{hit[0]}' may include latent cooling; IT heat is sensible, so check "
                              "the net sensible figure.")
    elif spec.title and _cool_kw(spec.title):
        spec.set("capacity_kw", _cool_kw(spec.title), f"Title: {spec.title}")
        spec.status["capacity_kw"] = CONFLICT
        spec.notes.append("Cooling capacity taken from the product title; the datasheet gives no rating "
                          "conditions. Confirm the net sensible kW at your return-air and water/refrigerant "
                          "temperatures (manufacturer selection data).")
    for key, labels in (("conditions", ("Rating conditions", "Rated conditions", "Return air temperature",
                                        "Entering air temperature", "Nominal conditions")),
                        ("airflow", ("Air flow", "Airflow", "Nominal air flow", "Maximum airflow")),
                        ("medium", ("Cooling type", "Coolant", "Cooling technology"))):
        hit = _first(pairs, labels)
        if hit:
            spec.set(key, hit[1], f"{hit[0]}: {hit[1]}")
    if "medium" not in spec.values and spec.title:
        m = re.search(r"chilled water|direct expansion|\bDX\b|air[- ]cooled|water[- ]cooled|glycol",
                      spec.title, re.I)
        if m:
            spec.set("medium", m.group(0), f"Title: {spec.title}")
    hit = _first(pairs, ("Input power", "Power consumption", "Nominal input power", "Fan power"),
                 lambda v: "kw" in _power(v))
    if hit:
        spec.set("input_kw", _power(hit[1])["kw"], f"{hit[0]}: {hit[1]}")
    hit = _first(pairs, ("Main Input Voltage", "Nominal input voltage", "Input voltage"))
    if hit:
        spec.set("voltage", hit[1], f"{hit[0]}: {hit[1]}")
    return _finish(spec)


def cooling_calc_values(spec: PartSpec) -> tuple[dict, str]:
    kw = spec.values.get("capacity_kw")
    if not kw:
        raise ValueError("Missing for the calculation: net sensible cooling capacity (kW). APC InRow "
                         "datasheets often do not list it: take it from the manufacturer's selection "
                         "data at your design temperatures and enter it by hand.")
    basis = f"Net sensible capacity {float(kw):g} kW per unit"
    if spec.values.get("conditions"):
        basis += f" at {spec.values['conditions']}"
    if spec.values.get("input_kw"):
        basis += (f". Unit input power {spec.values['input_kw']:g} kW is shown for information; "
                  "the plant COP covers cooling electrical power")
    return {"cool_unit_kw": float(kw), "cool_part": spec.part}, basis + "."


# ---------------------------------------------------------------------------
# Battery cabinet / module
# ---------------------------------------------------------------------------
_CHEM = [(r"LFP|LiFePO|lithium iron", "Li-ion LFP"), (r"NMC|nickel manganese", "Li-ion NMC"),
         (r"NiCd|nickel[- ]cadmium", "NiCd"), (r"VRLA|lead|AGM|gel", "VRLA (lead-acid)")]


def parse_battery(text: str, part: str, title: str = "") -> PartSpec:
    spec, pairs = _new("battery", part, text, title)
    types = [(lb, v) for lb, v in _find(pairs, "Battery Type", "Battery technology", "Chemistry",
                                         "Battery chemistry", "Cell chemistry")]
    for lb, val in types:
        for pat, name in _CHEM:
            if re.search(pat, val, re.I):
                spec.set("chemistry", name, f"{lb}: {val}")
                break
        if "chemistry" in spec.values:
            break
    if "chemistry" not in spec.values and any(re.search(r"li-?ion|lithium", v, re.I) for _, v in types):
        spec.notes.append("Lithium-ion, but the cell type (LFP / NMC) is not stated: choose it by hand.")
    hit = _first(pairs, ("Battery Voltage", "Nominal battery voltage", "Nominal voltage",
                         "Nominal DC voltage", "DC bus voltage", "String voltage"))
    if hit:
        val = hit[1]
        m = re.search(r"\+/-\s*(\d+(?:\.\d+)?)\s*V", val)
        if m:
            spec.set("voltage_v", 2 * float(m.group(1)), f"{hit[0]}: {val}")
            spec.notes.append(f"Split battery ±{m.group(1)} V: the DC bus across the string is "
                              f"{2 * float(m.group(1)):g} V.")
        elif re.search(r"\d\s*(?:\.\.\.|…|-|–)\s*\d", val):
            spec.raw["voltage_v"] = f"{hit[0]}: {val}"
            spec.notes.append(f"Battery voltage is given as a range ('{val}'), not a nominal value: "
                              "enter the nominal string voltage by hand.")
        else:
            v, _ = _voltage(val, None)
            if v:
                spec.set("voltage_v", v, f"{hit[0]}: {val}")
        comp = " ".join(val for _, val in _find(pairs, "Product or Component Type", "Product type"))
        is_module = (re.search(r"battery module", comp, re.I) or
                     (re.search(r"battery module\b(?!s)", spec.title, re.I)
                      and not re.search(r"enclosure|cabinet|frame|rack", spec.title, re.I)))
        if is_module and spec.values.get("voltage_v"):
            spec.status["voltage_v"] = CONFLICT
            spec.notes.append(f"{spec.values['voltage_v']:g} V is the voltage of one battery module, not the "
                              "UPS DC bus (modules are connected in series/parallel in the cabinet). "
                              "It is not used: enter the DC bus voltage from the UPS datasheet.")
    hit = _first(pairs, ("Battery capacity", "Nominal capacity", "Capacity", "Rated capacity",
                         "Capacity (C10)", "Ampere-hour capacity"),
                 lambda v: re.search(r"\bAh\b", v) is not None)
    if hit:
        spec.set("capacity_ah", _f(re.search(_NUM + r"\s*Ah", hit[1]).group(1)), f"{hit[0]}: {hit[1]}")
    hit = _first(pairs, ("Energy", "Battery energy", "Nominal energy", "Rated energy", "Energy capacity"),
                 lambda v: re.search(r"[kM]?Wh\b", v) is not None)
    if hit:
        m = re.search(_NUM + r"\s*([kM]?)Wh", hit[1])
        spec.set("energy_kwh", _f(m.group(1)) * {"": 0.001, "k": 1, "M": 1000}[m.group(2)],
                 f"{hit[0]}: {hit[1]}")
    for key, labels in (("blocks_per_string", ("Battery blocks per string", "Blocks per string",
                                               "Cells per string", "Modules per string")),
                        ("strings", ("Number of strings", "Battery strings", "Strings")),
                        ("modules", ("Included Battery Modules", "Battery modules installed")),
                        ("slots", ("Battery Slots Empty", "Battery slots"))):
        hit = _first(pairs, labels)
        if hit and _num(hit[1]) is not None:
            spec.set(key, int(_num(hit[1])), f"{hit[0]}: {hit[1]}")
    hit = _first(pairs, ("Runtime", "Back-up time", "Backup time", "Runtime at full load"),
                 lambda v: re.search(r"\d\s*(?:min|h)", v) is not None)
    if hit:
        spec.set("runtime", hit[1], f"{hit[0]}: {hit[1]}")
    elif _find(pairs, "Runtime"):
        spec.notes.append("Runtime is published only as a graph: read the minutes at your load from "
                          "the manufacturer's runtime chart.")
    return _finish(spec)


def battery_calc_values(spec: PartSpec) -> tuple[dict, str]:
    v = spec.values
    vals: dict = {}
    parts_used = []
    if v.get("voltage_v") and spec.status.get("voltage_v") in (FOUND, USER):
        vals["dc_bus_v"] = float(v["voltage_v"])
        parts_used.append(f"DC bus {v['voltage_v']:g} V")
    if v.get("chemistry"):
        vals["chemistry"] = v["chemistry"]
        parts_used.append(str(v["chemistry"]))
    if v.get("capacity_ah"):
        vals["block_ah"] = float(v["capacity_ah"])
        parts_used.append(f"{v['capacity_ah']:g} Ah")
    if not vals:
        raise ValueError("Nothing usable for the battery calculation (voltage, chemistry or Ah). "
                         "Enter the values by hand.")
    missing = [n for k, n in (("dc_bus_v", "DC bus voltage"), ("chemistry", "chemistry"),
                              ("block_ah", "Ah")) if k not in vals]
    basis = "Battery tab: " + ", ".join(parts_used)
    if missing:
        basis += f". Not on the datasheet, kept as entered: {', '.join(missing)}"
    return vals, basis + "."


# ---------------------------------------------------------------------------
# Generator (genset) — vendor-neutral; import the manufacturer's PDF
# ---------------------------------------------------------------------------
_RATINGS = [  # (key, labels) in order of preference for a data centre
    ("dcc", ("Data center continuous", "Data centre continuous", "DCC rating", "DCC")),
    ("continuous", ("Continuous rating", "Continuous power", "COP rating", "COP")),
    ("prime", ("Prime rating", "Prime power", "Prime power rating", "PRP", "Prime")),
    ("standby", ("Standby rating", "Standby power", "Standby power rating", "ESP",
                 "Emergency standby power", "Standby")),
]


def parse_generator(text: str, part: str, title: str = "") -> PartSpec:
    spec, pairs = _new("generator", part, text, title)
    for key, labels in _RATINGS:
        hit = _first(pairs, labels, lambda v: bool(_power(v)))
        if hit:
            pw = _power(hit[1])
            if "kva" in pw:
                spec.set(f"{key}_kva", pw["kva"], f"{hit[0]}: {hit[1]}")
            if "kw" in pw:
                spec.set(f"{key}_kw", pw["kw"], f"{hit[0]}: {hit[1]}")
    hit = _first(pairs, ("Power factor", "Rated power factor", "PF", "Cos phi"), lambda v: _num(v) is not None)
    if hit and 0 < _num(hit[1]) <= 1:
        spec.set("pf", _num(hit[1]), f"{hit[0]}: {hit[1]}")
    hit = _first(pairs, ("Voltage", "Rated voltage", "Output voltage", "Nominal voltage"))
    if hit:
        v, _ = _voltage(hit[1], "3-phase")
        if v:
            spec.set("voltage_v", v, f"{hit[0]}: {hit[1]}")
    hit = _first(pairs, ("Fuel consumption at 100% load", "Fuel consumption 100% load",
                         "Fuel consumption at full load", "Fuel consumption (100%)",
                         "Fuel consumption 100%", "Fuel consumption"),
                 lambda v: re.search(r"L/h|l/hr|lph|gal/h|gph", v, re.I) is not None)
    if hit:
        m = re.search(_NUM + r"\s*(L/h|l/hr|lph|gal/h|gph)", hit[1], re.I)
        lph = _f(m.group(1)) * (3.78541 if m.group(2).lower().startswith("g") else 1.0)
        spec.set("fuel_lph", round(lph, 2), f"{hit[0]}: {hit[1]}")
    hit = _first(pairs, ("Frequency", "Rated frequency"))
    if hit:
        spec.set("frequency", hit[1], f"{hit[0]}: {hit[1]}")
    return _finish(spec)


def generator_calc_values(spec: PartSpec) -> tuple[dict, str]:
    v = spec.values
    names = {"dcc": "data-center continuous (DCC)", "continuous": "continuous (COP)",
             "prime": "prime (PRP)", "standby": "standby (ESP)"}
    for key, _labels in _RATINGS:
        kva, kw = v.get(f"{key}_kva"), v.get(f"{key}_kw")
        pf = v.get("pf") or (round(kw / kva, 3) if kva and kw else None)
        if not kva and kw and pf:
            kva = kw / pf
        if kva:
            vals = {"gen_unit_kva": float(kva), "gen_part": spec.part}
            if pf:
                vals["gen_pf"] = float(pf)
            basis = f"Using the {names[key]} rating, {kva:g} kVA" + (f" at PF {pf:g}" if pf else "") + "."
            if key == "standby":
                basis += (" Only a standby rating is used: standby sets may not run continuously; "
                          "Uptime Tier III/IV need a prime, continuous or DCC rating.")
            if v.get("fuel_lph") and (kw or (kva and pf)):
                sfc = v["fuel_lph"] / (kw or kva * pf)
                basis += f" Fuel {v['fuel_lph']:g} L/h at full load ≈ {sfc:.3f} L/kWh."
            return vals, basis
    raise ValueError("Missing for the calculation: genset kVA rating (DCC, continuous, prime or "
                     "standby). Enter it by hand.")


FIELDS: dict[str, dict[str, tuple[str, str]]] = {  # kind: {key: (label, unit)}
    "pdu": PDU_FIELDS,
    "ups": {"rated_kva": ("Rated power (VA)", "kVA"), "rated_kw": ("Rated power (W)", "kW"),
            "type": ("Type (Modular / Standalone)", ""), "modules": ("Power modules installed", ""),
            "module_slots": ("Power module slots", ""), "max_kva": ("Maximum configurable power", "kVA"),
            "efficiency_pct": ("Efficiency, normal (double-conversion) mode", "%"),
            "input_v": ("Input voltage (L-L)", "V"), "output_v": ("Output voltage (L-L)", "V"),
            "phase": ("Phase", ""), "max_input_a": ("Maximum input current", "A"),
            "battery_v": ("Battery voltage", ""), "topology": ("Topology", "")},
    "cooling": {"capacity_kw": ("Net sensible cooling capacity", "kW"),
                "conditions": ("Rating conditions", ""), "medium": ("Cooling type", ""),
                "airflow": ("Airflow", ""), "input_kw": ("Unit input power", "kW"),
                "voltage": ("Supply voltage", "")},
    "battery": {"chemistry": ("Chemistry", ""), "voltage_v": ("Nominal string / DC bus voltage", "V"),
                "capacity_ah": ("Capacity", "Ah"), "energy_kwh": ("Energy", "kWh"),
                "blocks_per_string": ("Blocks / cells per string", ""), "strings": ("Strings", ""),
                "modules": ("Battery modules included", ""), "slots": ("Empty battery slots", ""),
                "runtime": ("Published runtime", "")},
    "generator": {"dcc_kva": ("Data-center continuous rating", "kVA"), "dcc_kw": ("DCC rating", "kW"),
                  "continuous_kva": ("Continuous rating", "kVA"), "continuous_kw": ("Continuous rating", "kW"),
                  "prime_kva": ("Prime rating", "kVA"), "prime_kw": ("Prime rating", "kW"),
                  "standby_kva": ("Standby rating", "kVA"), "standby_kw": ("Standby rating", "kW"),
                  "pf": ("Rated power factor", ""), "voltage_v": ("Voltage (L-L)", "V"),
                  "fuel_lph": ("Fuel consumption at 100 % load", "L/h"), "frequency": ("Frequency", "")},
}
NUMERIC: set[str] = {"voltage_v", "current_a", "capacity_va", "rated_kva", "rated_kw", "modules",
                     "module_slots", "max_kva", "efficiency_pct", "input_v", "output_v", "max_input_a",
                     "capacity_kw", "input_kw", "capacity_ah", "energy_kwh", "blocks_per_string",
                     "strings", "slots", "dcc_kva", "dcc_kw", "continuous_kva", "continuous_kw",
                     "prime_kva", "prime_kw", "standby_kva", "standby_kw", "pf", "fuel_lph"}
CHOICES: dict[str, list[str]] = {"phase": ["1-phase", "3-phase"], "type": ["Modular", "Standalone"],
                                 "chemistry": ["VRLA (lead-acid)", "Li-ion LFP", "Li-ion NMC", "NiCd"]}
KEY_FIELDS: dict[str, tuple[str, ...]] = {
    "pdu": ("voltage_v", "current_a", "capacity_va"), "ups": ("rated_kva", "rated_kw"),
    "cooling": ("capacity_kw", "input_kw", "airflow"), "battery": ("voltage_v", "capacity_ah", "chemistry"),
    "generator": ("prime_kva", "standby_kva", "dcc_kva", "continuous_kva", "prime_kw", "standby_kw")}
# Values the calculation needs: each group is satisfied when any of its keys has a value.
REQUIRED: dict[str, list[tuple[str, ...]]] = {
    "pdu": [("phase",), ("voltage_v",), ("current_a",)],
    "ups": [("rated_kva", "rated_kw")],
    "cooling": [("capacity_kw",)],
    "battery": [("voltage_v",), ("chemistry",), ("capacity_ah",)],
    "generator": [("dcc_kva", "continuous_kva", "prime_kva", "standby_kva",
                   "dcc_kw", "continuous_kw", "prime_kw", "standby_kw")],
}


def required_keys(kind: str) -> set[str]:
    return {k for group in REQUIRED.get(kind, []) for k in group}


def unmet_required(kind: str, values: dict, status: dict | None = None) -> list[tuple[str, ...]]:
    """Required groups with no usable value (empty, or flagged conflict and not edited)."""
    status = status or {}

    def usable(k):
        return values.get(k) not in (None, "") and status.get(k) != CONFLICT
    return [g for g in REQUIRED.get(kind, []) if not any(usable(k) for k in g)]


KIND_NAMES = {"pdu": "Rack PDU", "ups": "UPS", "cooling": "Cooling unit", "battery": "Battery cabinet",
              "generator": "Generator"}

PARSERS: dict[str, Callable[[str, str, str], PartSpec]] = {
    "pdu": parse_pdu, "ups": parse_ups, "cooling": parse_cooling, "battery": parse_battery,
    "generator": parse_generator}
MAPPERS: dict[str, Callable[[PartSpec], tuple[dict, str]]] = {
    "pdu": pdu_calc_values, "ups": ups_calc_values, "cooling": cooling_calc_values,
    "battery": battery_calc_values, "generator": generator_calc_values}


def calc_values(spec: PartSpec) -> tuple[dict, str]:
    return MAPPERS[spec.kind](spec)

# Manufacturer sources tried in order.  Schneider Electric (APC, Galaxy, Symmetra,
# Uniflair InRow): the US datasheet endpoint serves the PDF to automated clients.
_SE = ["https://www.se.com/us/en/product/download-pdf/{part}",
       "https://www.se.com/ww/en/product/download-pdf/{part}",
       "https://www.se.com/us/en/product/{part}/"]
SOURCES: dict[str, list[str]] = {"pdu": _SE, "ups": _SE, "cooling": _SE, "battery": _SE,
                                 "generator": []}
NO_SOURCE = {"generator": "No online datasheet source is set up for generators: genset makers "
                          "(Cummins, Caterpillar, MTU, Kohler, …) publish datasheets that need a browser. "
                          "Download the datasheet PDF and use 'Import datasheet…', or enter the ratings by hand."}


def product_page(kind: str, part: str) -> str:
    return f"https://www.se.com/us/en/product/{part.upper()}/" if SOURCES.get(kind) else ""


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------
def cache_path() -> Path:
    env = os.environ.get("DCCALC_CACHE")
    if env:
        return Path(env)
    base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return base / "dccalc" / "parts.json"


def _load_cache(path: Path | None = None) -> dict:
    p = path or cache_path()
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def cached(kind: str, part: str, path: Path | None = None) -> PartSpec | None:
    d = _load_cache(path).get(f"{kind}:{part.upper()}")
    return PartSpec.from_json(d) if d else None


def cached_parts(kind: str, path: Path | None = None) -> list[PartSpec]:
    return [PartSpec.from_json(v) for k, v in sorted(_load_cache(path).items())
            if k.startswith(kind + ":")]


def save(spec: PartSpec, path: Path | None = None) -> None:
    p = path or cache_path()
    data = _load_cache(p)
    data[f"{spec.kind}:{spec.part.upper()}"] = spec.to_json()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def forget(kind: str, part: str, path: Path | None = None) -> None:
    p = path or cache_path()
    data = _load_cache(p)
    if data.pop(f"{kind}:{part.upper()}", None) is not None:
        p.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")


# ---------------------------------------------------------------------------
# Fetch / import
# ---------------------------------------------------------------------------
def _clean_part(part: str) -> str:
    p = part.strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9._/-]{1,40}", p):
        raise LookupError_(f"'{part}' does not look like a part number.")
    return p


def _parse_bytes(kind: str, part: str, data: bytes, ctype: str, source: str) -> PartSpec:
    if data[:5] == b"%PDF-" or "pdf" in ctype:
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as fh:
            fh.write(data)
        try:
            text, title = pdf_to_text(fh.name), ""
        finally:
            os.unlink(fh.name)
    else:
        doc = data.decode("utf-8", errors="replace")
        if "<html" in doc[:2000].lower() or "<!doctype" in doc[:200].lower():
            text, title = html_to_text(doc)
            title = title.split("|")[0].strip()
            title = re.sub(r"^" + re.escape(part) + r"\s*-\s*", "", title, flags=re.I)
        else:
            text, title = doc, ""
    spec = PARSERS[kind](text, part, title)
    spec.source = source
    spec.retrieved = _dt.date.today().isoformat()
    return spec


def _has_ratings(spec: PartSpec) -> bool:
    return any(spec.status.get(k) in (FOUND, CONFLICT) for k in KEY_FIELDS[spec.kind])


def fetch(kind: str, part: str, opener: Callable = urllib.request.urlopen) -> PartSpec:
    """Download and parse the manufacturer's datasheet / product page."""
    part = _clean_part(part)
    page = product_page(kind, part)
    if not SOURCES.get(kind):
        raise LookupError_(NO_SOURCE.get(kind, "No online source is configured."), page)
    last: LookupError_ | None = None
    not_found = 0
    for pattern in SOURCES[kind]:
        url = pattern.format(part=part)
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with opener(req, timeout=TIMEOUT_S) as resp:
                data = resp.read(8_000_000)
                ctype = resp.headers.get("Content-Type", "") if resp.headers else ""
        except urllib.error.HTTPError as e:
            if e.code == 404:
                not_found += 1
                last = LookupError_(f"Part {part} was not found at the manufacturer ({url}).", page)
            elif e.code in (401, 403, 429):
                last = LookupError_(
                    f"The manufacturer's site refused automated access (HTTP {e.code}). Open the "
                    "product page, download the datasheet PDF, then use 'Import datasheet…'.", page)
            else:
                last = LookupError_(f"HTTP {e.code} from {url}.", page)
            continue
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise LookupError_(f"No connection to the manufacturer's site ({getattr(e, 'reason', e)}). "
                               "Previously looked-up parts still work offline.", page) from None
        spec = _parse_bytes(kind, part, data, ctype, url)
        if _has_ratings(spec):
            return spec
        if not_found and "download-pdf" not in url:  # datasheets 404, page is a shell
            last = LookupError_(f"No datasheet was found for {part}. Check the part number; if it is "
                                "right, download the datasheet from the product page and use "
                                "'Import datasheet…'.", page)
            continue
        last = LookupError_(f"{url} has no readable ratings (the page may be rendered by script). "
                            "Download the datasheet PDF and use 'Import datasheet…'.", page)
    raise last or LookupError_("No source configured.", page)


def import_file(kind: str, part: str, path: str | Path) -> PartSpec:
    """Parse a datasheet the user saved (PDF, HTML or text)."""
    part = _clean_part(part)
    p = Path(path)
    data = p.read_bytes()
    spec = _parse_bytes(kind, part, data, "pdf" if p.suffix.lower() == ".pdf" else "", f"file: {p.name}")
    if part not in data.decode("latin-1", errors="ignore").upper() and part not in pdf_text_or_empty(p):
        spec.notes.append(f"Warning: part number {part} does not appear in {p.name}; check it is the right file.")
    return spec


def pdf_text_or_empty(p: Path) -> str:
    if p.suffix.lower() != ".pdf":
        return ""
    try:
        return pdf_to_text(p).upper()
    except LookupError_:
        return ""


def lookup(kind: str, part: str, use_cache: bool = True,
           opener: Callable = urllib.request.urlopen) -> tuple[PartSpec, bool]:
    """Return (spec, from_cache)."""
    part = _clean_part(part)
    if use_cache:
        hit = cached(kind, part)
        if hit:
            return hit, True
    return fetch(kind, part, opener), False
