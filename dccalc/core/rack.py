"""Rack power capacity from installed equipment, and rack PDU loading on loss of one feed."""

from __future__ import annotations

import math

from .report import Result, fmt

SQRT3 = math.sqrt(3)

POWER_BASIS = ["Typical / measured draw", "Nameplate (PSU rating)"]
ITEM_KINDS = ["Server", "GPU server", "Storage", "Network switch", "Firewall / router",
              "KVM / console", "Other IT"]
PDU_PHASES = ["1-phase", "3-phase"]

# Default rack PDU (input breaker / plug rating) by standard and phase: (voltage, amps)
PDU_DEFAULTS = {("IEC", "1-phase"): (230.0, 32.0), ("IEC", "3-phase"): (400.0, 16.0),
                ("NEC", "1-phase"): (208.0, 30.0), ("NEC", "3-phase"): (208.0, 60.0)}

# Default outlet banks per PDU and bank breaker rating, by standard and phase: (banks, amps)
BANK_DEFAULTS = {("IEC", "1-phase"): (2, 16.0), ("IEC", "3-phase"): (3, 16.0),
                 ("NEC", "1-phase"): (2, 20.0), ("NEC", "3-phase"): (6, 20.0)}


def bank_voltage(phase: str, v: float) -> float:
    """Voltage across one outlet bank: line-to-neutral on a 400/415 V wye 3-phase PDU (230/240 V
    outlets); line-to-line on a 208 V 3-phase PDU (208 V outlets); the PDU voltage on 1-phase."""
    return v / SQRT3 if phase == "3-phase" and v >= 380 else v


# Common rack PDU breaker / plug ratings, used to suggest a larger PDU
PDU_SIZES = {"IEC": [16.0, 32.0, 63.0], "NEC": [20.0, 30.0, 50.0, 60.0]}

STATUS_ORDER = {"OK": 0, "Near limit": 1, "PDU overload": 2, "Oversized": 2}


def _item(name, kind, qty, watts, u):
    return {"name": name, "kind": kind, "qty": qty, "watts": watts, "u": u}


def example_racks(std: str = "IEC") -> list[dict]:
    """Three worked examples: a normal rack, one near its limit, one oversized."""
    def pdu(phase):
        v, a = PDU_DEFAULTS[(std, phase)]
        nb, ba = BANK_DEFAULTS[(std, phase)]
        return {"pdu_phase": phase, "pdu_voltage": v, "pdu_amps": a, "pdu_banks": nb, "bank_amps": ba}
    return [
        {"name": "A01", "capacity_kw": 10.0, "rack_u": 42, "pdus_per_feed": 1, "dual_feed": True,
         **pdu("1-phase"),
         "items": [_item("1U compute server", "Server", 8, 350.0, 1),
                   _item("Top-of-rack switch", "Network switch", 2, 150.0, 1)]},
        {"name": "A02", "capacity_kw": 9.0, "rack_u": 42, "pdus_per_feed": 1, "dual_feed": True,
         **pdu("3-phase"),
         "items": [_item("2U server", "Server", 14, 520.0, 2),
                   _item("Top-of-rack switch", "Network switch", 2, 150.0, 1)]},
        {"name": "A03", "capacity_kw": 15.0, "rack_u": 42, "pdus_per_feed": 1, "dual_feed": True,
         **pdu("3-phase"),
         "items": [_item("4U GPU server", "GPU server", 5, 3200.0, 4),
                   _item("Spine switch", "Network switch", 2, 200.0, 1)]},
    ]


def _num(rack: str, what: str, v, positive=True, integer=False) -> float:
    try:
        x = float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        raise ValueError(f"Rack {rack}: '{what}' must be a number (got '{v}').") from None
    if integer and x != int(x):
        raise ValueError(f"Rack {rack}: '{what}' must be a whole number.")
    if (positive and x <= 0) or x < 0:
        raise ValueError(f"Rack {rack}: '{what}' must be {'> 0' if positive else '≥ 0'}.")
    return x


def pdu_split(items_kw: list[dict], dual: bool, per_feed: int) -> dict:
    """How each equipment line's load divides over the rack PDUs. Dual-corded equipment on A+B
    draws half from each feed; on a feed with several PDUs that half is spread over them."""
    n_pdu = per_feed * (2 if dual else 1)
    share = 1 / n_pdu
    rows = [{**it, "per_pdu_kw": it["kw"] * share, "per_pdu_w_each": it["w_each"] * share}
            for it in items_kw]
    total = sum(it["kw"] for it in items_kw)
    return {"rows": rows, "n_pdu": n_pdu, "share_pct": share * 100, "total_kw": total,
            "per_pdu_kw": total * share, "fail_kw": total / per_feed}


def failover_explanation(name: str, kw: float, kva: float, pf: float, dual: bool, phase: str,
                         v: float, amps: float, per_feed: int, imb: float, pdu_max_pct: float,
                         allowed: float, i_norm: float, i_fail: float, kw_max: float,
                         cap: float, std: str = "IEC", bank: dict | None = None) -> list[str]:
    """Plain-language account of how the rack PDUs share the load and what one PDU carries
    when a feed fails. Uses the values rack_capacity() already calculated."""
    per = "per phase" if phase == "3-phase" else "per PDU"
    if dual:
        lines = [f"Normal: A + B share {fmt(kva, 1)} kVA → {fmt(i_norm, 1)} A {per} on each PDU.",
                 f"One feed fails: the other carries it all → {fmt(i_fail, 1)} A {per}."]
    else:
        lines = [f"Single feed: the PDU carries all {fmt(kva, 1)} kVA → {fmt(i_fail, 1)} A {per}; "
                 "no failover."]
    verdict = "OVERLOAD" if i_fail > allowed else "OK"
    lines.append(f"Limit: {fmt(amps)} A × {pdu_max_pct:g} % = {fmt(allowed)} A → "
                 f"{fmt(i_fail / allowed * 100, 0)} % used, {verdict}.")
    bank_over = bool(bank) and bank["i_fail"] > bank["allowed"]
    if bank:
        lines.append(f"Banks: {bank['n']} × {fmt(bank['amps'])} A breakers at {fmt(bank['v'], 0)} V "
                     f"(limit {fmt(bank['allowed'])} A) → {fmt(bank['i_norm'], 1)} A each normal, "
                     f"{fmt(bank['i_fail'], 1)} A {'on failover' if dual else 'each'} → "
                     f"{fmt(bank['i_fail'] / bank['allowed'] * 100, 0)} % used, "
                     f"{'OVERLOAD' if bank_over else 'OK'}.")
    lines.append(f"Max load {'on one feed' if dual else 'on the PDU'}: {fmt(kw_max, 1)} kW "
                 f"(rack rated {fmt(cap)} kW)"
                 + (" — set by the banks." if bank and bank["kw_max"] <= kw_max + 1e-9
                    and bank["kw_max"] < bank["kw_max_pdu"] else "."))
    if i_fail > allowed or bank_over:
        fixes = [f"≤ {fmt(kw_max, 1)} kW"]
        if i_fail > allowed:
            need_a = amps * i_fail / allowed
            bigger = next((a for a in PDU_SIZES.get(std, PDU_SIZES["IEC"]) if a >= need_a), None)
            if bigger:
                fixes.append(f"{fmt(bigger)} A PDUs")
        if bank_over and not i_fail > allowed:
            nb = math.ceil(bank["n"] * bank["i_fail"] / bank["allowed"])
            if phase == "3-phase":
                nb = math.ceil(nb / 3) * 3  # banks come in sets of three on a 3-phase PDU
            fixes.append(f"{nb} banks per PDU")
        load_ratio = max(i_fail / allowed, bank["i_fail"] / bank["allowed"] if bank else 0)
        fixes.append(f"{math.ceil(per_feed * load_ratio)} PDUs per feed")
        lines.append("Fix: " + ", or ".join(fixes) + ".")
    return lines


def rack_capacity(racks: list[dict], power_basis: str = POWER_BASIS[0], nameplate_pct: float = 100.0,
                  pf: float = 0.95, pdu_max_pct: float = 80.0, warn_pct: float = 80.0,
                  imbalance_pct: float = 0.0, explain_failover: bool = False,
                  show_pdu_split: bool = False,
                  std: str = "IEC") -> Result:
    r = Result("Rack Capacity & PDU Failover", std)
    if not racks:
        raise ValueError("Add at least one rack.")
    if not 0 < pf <= 1:
        raise ValueError("Power factor must be between 0 and 1.")
    if not 0 < pdu_max_pct <= 100 or not 0 < warn_pct < 100 or imbalance_pct < 0:
        raise ValueError("PDU max loading 0-100 %, near-limit threshold 0-100 %, imbalance ≥ 0 %.")
    nameplate = power_basis == POWER_BASIS[1]
    if nameplate and not 0 < nameplate_pct <= 100:
        raise ValueError("Expected draw must be 0-100 % of nameplate.")
    factor = nameplate_pct / 100 if nameplate else 1.0

    r.inp("Power values entered as", power_basis)
    if nameplate:
        r.inp("Expected actual draw", nameplate_pct, "% of nameplate")
    r.inp("IT load power factor", pf)
    r.inp("PDU maximum continuous loading", pdu_max_pct, "% of breaker / plug rating")
    r.inp("Near-limit threshold", warn_pct, "% of rack capacity")
    r.inp("Phase imbalance allowance (3-phase PDUs)", imbalance_pct, "%")
    r.inp("Racks", len(racks))

    status_list: list[dict] = []
    kind_w: dict[str, float] = {}
    for rk in racks:
        name = str(rk.get("name") or "?")
        cap = _num(name, "Rack capacity", rk["capacity_kw"])
        rack_u = _num(name, "Rack size (U)", rk["rack_u"], integer=True)
        per_feed = int(_num(name, "PDUs per feed", rk["pdus_per_feed"], integer=True))
        dual = bool(rk["dual_feed"])
        phase = rk["pdu_phase"]
        v = _num(name, "PDU voltage", rk["pdu_voltage"])
        amps = _num(name, "PDU breaker / plug rating", rk["pdu_amps"])

        r.section(f"Rack {name}")
        total_w, total_u = 0.0, 0.0
        items_kw: list[dict] = []  # per equipment line, for the A/B split
        for i, it in enumerate(rk["items"], 1):
            label = str(it.get("name") or it.get("kind") or f"item {i}")
            qty = _num(name, f"{label}: quantity", it["qty"], positive=False, integer=True)
            w = _num(name, f"{label}: power per unit", it["watts"], positive=False)
            u = _num(name, f"{label}: height (U)", it.get("u", 0) or 0, positive=False)
            if qty == 0:
                continue
            p = w * qty * factor
            calc = f"{int(qty)} × {fmt(w)} W" + (f" × {nameplate_pct:g} %" if nameplate else "")
            r.step(f"{label} ({it.get('kind', '')})", "P = qty × W" + (" × draw %" if nameplate else ""),
                   calc, p / 1000, "kW")
            total_w += p
            total_u += qty * u
            items_kw.append({"label": label, "qty": int(qty), "w_each": w * factor, "kw": p / 1000})
            kind_w[it.get("kind") or "Other IT"] = kind_w.get(it.get("kind") or "Other IT", 0) + p
        kw = r.step("Rack IT load", "P_rack = ΣP", "", total_w / 1000, "kW")
        load_pct = r.step("Load vs rack capacity", "P_rack / P_cap × 100", f"{fmt(kw)} / {fmt(cap)} × 100",
                          kw / cap * 100, "%")
        r.step("Rack space used", "ΣU", f"{fmt(total_u)} of {int(rack_u)} U", total_u, "U")
        kva = r.step("Rack apparent power", "S = P / PF", f"{fmt(kw)} / {pf}", kw / pf, "kVA")

        # ---- PDUs
        k = SQRT3 if phase == "3-phase" else 1.0
        cf = "I = S×1000 / (√3 × V_LL)" if phase == "3-phase" else "I = S×1000 / V"
        imb = 1 + imbalance_pct / 100 if phase == "3-phase" else 1.0
        imb_txt = f" × {imb:g} (imbalance)" if imb != 1 else ""
        feeds = 2 if dual else 1
        n_pdu = per_feed * feeds
        allowed = r.step("PDU maximum continuous current", "I_max = I_rated × max loading",
                         f"{fmt(amps)} × {pdu_max_pct:g} %", amps * pdu_max_pct / 100, "A")
        i_norm = r.step(f"Current per PDU, normal ({'A+B share the load' if dual else 'single feed'})",
                        f"{cf} with S / {n_pdu} PDUs" + (" × imbalance" if imb != 1 else ""),
                        f"{fmt(kva / n_pdu)}k / ({'1.732 × ' if k > 1 else ''}{fmt(v)}){imb_txt}",
                        kva / n_pdu * 1000 / (k * v) * imb, "A")
        if dual:
            i_fail = r.step("Current per surviving PDU when one feed fails",
                            f"{cf} with S / {per_feed} PDU(s) on the surviving feed",
                            f"{fmt(kva / per_feed)}k / ({'1.732 × ' if k > 1 else ''}{fmt(v)}){imb_txt}",
                            kva / per_feed * 1000 / (k * v) * imb, "A")
            i_norm_max = r.step("Max normal current per PDU so the survivor stays within I_max",
                                "I_norm,max = I_max × (PDUs per feed) / (all PDUs) = I_max / 2",
                                f"{fmt(allowed)} / 2", allowed / 2, "A")
            kw_max = r.step("Max rack load one feed can carry", "P_max = n × I_max × k × V × PF / imbalance",
                            f"{per_feed} × {fmt(allowed)} × {'1.732 × ' if k > 1 else ''}{fmt(v)} × {pf}"
                            f"{f' / {imb:g}' if imb != 1 else ''} / 1000",
                            per_feed * allowed * k * v * pf / imb / 1000, "kW")
        else:
            i_fail = i_norm
            i_norm_max = allowed
            kw_max = r.step("Max rack load on the PDUs", "P_max = n × I_max × k × V × PF / imbalance",
                            f"{per_feed} × {fmt(allowed)} × {'1.732 × ' if k > 1 else ''}{fmt(v)} × {pf}"
                            f"{f' / {imb:g}' if imb != 1 else ''} / 1000",
                            per_feed * allowed * k * v * pf / imb / 1000, "kW")
            r.note(f"Rack {name} has a single feed: losing it drops the rack — no failover.")
        fail_pct = r.step("Failover current vs PDU rating", "I_fail / I_rated × 100",
                          f"{fmt(i_fail)} / {fmt(amps)} × 100", i_fail / amps * 100, "%")

        # ---- outlet banks (optional: 0 banks = not checked)
        n_banks = int(_num(name, "Banks per PDU", rk.get("pdu_banks", 0) or 0, positive=False,
                           integer=True))
        bank = None
        if n_banks:
            bank_a = _num(name, "Bank breaker rating", rk.get("bank_amps", 0))
            vb = bank_voltage(phase, v)
            b_allowed = r.step("Bank maximum continuous current", "I_bank,max = I_bank × max loading",
                               f"{fmt(bank_a)} × {pdu_max_pct:g} %", bank_a * pdu_max_pct / 100, "A")
            b_norm = r.step("Current per bank, normal", "I_bank = S / (PDUs × banks) × 1000 / V_bank"
                            + (" × imbalance" if imb != 1 else ""),
                            f"{fmt(kva / n_pdu / n_banks)}k / {fmt(vb, 0)} V{imb_txt}",
                            kva / n_pdu / n_banks * 1000 / vb * imb, "A")
            b_fail = (r.step("Current per bank when one feed fails",
                             "I_bank = S / (PDUs per feed × banks) × 1000 / V_bank"
                             + (" × imbalance" if imb != 1 else ""),
                             f"{fmt(kva / per_feed / n_banks)}k / {fmt(vb, 0)} V{imb_txt}",
                             kva / per_feed / n_banks * 1000 / vb * imb, "A") if dual else b_norm)
            b_kw = r.step("Max rack load the banks allow" + (" on one feed" if dual else ""),
                          "P_max = PDUs per feed × banks × I_bank,max × V_bank × PF / imbalance",
                          f"{per_feed} × {n_banks} × {fmt(b_allowed)} × {fmt(vb, 0)} × {pf}"
                          f"{f' / {imb:g}' if imb != 1 else ''} / 1000",
                          per_feed * n_banks * b_allowed * vb * pf / imb / 1000, "kW")
            bank = {"n": n_banks, "amps": bank_a, "v": vb, "allowed": b_allowed, "i_norm": b_norm,
                    "i_fail": b_fail, "kw_max": b_kw, "kw_max_pdu": kw_max}
            if b_kw < kw_max:
                kw_max = r.step("Max rack load (PDU and banks)", "P_max = min(PDU, banks)",
                                f"min({fmt(kw_max)}, {fmt(b_kw)})", b_kw, "kW")
            if phase == "3-phase" and n_banks % 3:
                r.note(f"Rack {name}: {n_banks} banks on a 3-phase PDU is not a multiple of 3 — the "
                       "load is assumed evenly spread over the banks.")
        explain = failover_explanation(name, kw, kva, pf, dual, phase, v, amps, per_feed, imb,
                                       pdu_max_pct, allowed, i_norm, i_fail, kw_max, cap, std, bank)
        if explain_failover:
            for line in explain:
                r.note(line)
        split = pdu_split(items_kw, dual, per_feed)
        if show_pdu_split:
            for row in split["rows"]:
                r.note(f"Split: {row['label']} {row['qty']} × {fmt(row['w_each'])} W = {fmt(row['kw'])} kW → "
                       + (f"{fmt(row['per_pdu_kw'])} kW ({row['qty']} × {fmt(row['per_pdu_w_each'])} W) "
                          f"on each {'PDU' if per_feed == 1 else 'of the ' + str(2 * per_feed) + ' PDUs'}"
                          if dual else "100 % on the single feed"))
            if dual:
                r.note(f"Split: each PDU {fmt(split['per_pdu_kw'])} kW ({fmt(split['share_pct'])} %); "
                       f"if a feed fails each surviving PDU takes {fmt(split['fail_kw'])} kW.")

        # ---- status (worst wins)
        reasons, status = [], "OK"

        def worse(s, why):
            nonlocal status
            reasons.append(why)
            if STATUS_ORDER[s] > STATUS_ORDER[status] or (s == "Oversized" and status == "PDU overload"):
                status = s
        if kw >= cap:
            worse("Oversized", f"load {fmt(load_pct)} % of {fmt(cap)} kW")
        elif load_pct >= warn_pct:
            worse("Near limit", f"load {fmt(load_pct)} % of {fmt(cap)} kW")
        if total_u > rack_u:
            worse("Oversized", f"{fmt(total_u)} U in a {int(rack_u)} U rack")
        if i_fail > allowed:
            worse("PDU overload", f"{'failover' if dual else 'PDU'} current {fmt(i_fail)} A > "
                                  f"{fmt(allowed)} A ({pdu_max_pct:g} % of {fmt(amps)} A)")
        elif i_fail > allowed * warn_pct / 100:
            worse("Near limit", f"{'failover' if dual else 'PDU'} current {fmt(i_fail)} A is "
                                f"{fmt(i_fail / allowed * 100)} % of the {fmt(allowed)} A limit")
        # report the banks only where they are stricter than the PDU itself
        bank_stricter = bool(bank) and bank["i_fail"] / bank["allowed"] > i_fail / allowed + 1e-9
        if bank_stricter and bank["i_fail"] > bank["allowed"]:
            worse("PDU overload", f"{'failover ' if dual else ''}bank current {fmt(bank['i_fail'])} A > "
                                  f"{fmt(bank['allowed'])} A ({pdu_max_pct:g} % of {fmt(bank['amps'])} A)")
        elif bank_stricter and bank["i_fail"] > bank["allowed"] * warn_pct / 100:
            worse("Near limit", f"{'failover ' if dual else ''}bank current {fmt(bank['i_fail'])} A is "
                                f"{fmt(bank['i_fail'] / bank['allowed'] * 100)} % of the "
                                f"{fmt(bank['allowed'])} A limit")
        msg = f"Rack {name}: {status.upper() if status != 'OK' else 'OK'}" + (
            f" — {'; '.join(reasons)}." if reasons else
            f" — {fmt(load_pct)} % of capacity, failover {fmt(fail_pct)} % of PDU rating.")
        (r.ok if status == "OK" else r.warn)(msg)
        status_list.append({"name": name, "kw": kw, "capacity_kw": cap, "load_pct": load_pct,
                            "u_used": total_u, "rack_u": rack_u, "i_fail": i_fail, "allowed": allowed,
                            "amps": amps, "fail_pct": fail_pct, "i_norm": i_norm,
                            "i_norm_max": i_norm_max, "kw_max": kw_max, "status": status,
                            "reasons": reasons, "dual": dual, "explain": explain, "split": split,
                            "per_feed": per_feed, "bank": bank})

    # ---- summary
    r.section("Summary")
    total = r.step("Total IT load, all racks", "ΣP_rack", "", sum(s["kw"] for s in status_list), "kW")
    r.step("Total rack capacity", "ΣP_cap", "", sum(s["capacity_kw"] for s in status_list), "kW")
    r.step("Average load per rack", "ΣP / racks", f"{fmt(total)} / {len(status_list)}",
           total / len(status_list), "kW")
    n_over = sum(s["status"] in ("Oversized", "PDU overload") for s in status_list)
    n_near = sum(s["status"] == "Near limit" for s in status_list)
    worst = max(status_list, key=lambda s: s["load_pct"])
    r.out("total_kw", "Total IT load (all racks)", total, "kW")
    r.out("over", "Racks oversized / PDU overload", n_over)
    r.out("near", "Racks near limit", n_near)
    r.out("ok", "Racks OK", len(status_list) - n_over - n_near)
    r.out("worst_load", f"Highest rack load ({worst['name']})", worst["load_pct"], "%")
    wf = max(status_list, key=lambda s: s["fail_pct"])
    r.out("worst_fail", f"Highest failover PDU current ({wf['name']})", wf["i_fail"], "A")
    r.out("avg_kw", "Average load per rack", total / len(status_list), "kW")
    r.out("total_kva", "Total apparent power", total / pf, "kVA")
    r.links["racks"] = len(status_list)
    r.links["avg_kw"] = total / len(status_list)
    r.rack_status = status_list  # type: ignore[attr-defined]  # read by the GUI

    r.note("Failover assumes the load splits evenly between the A and B PDUs (dual-corded "
           "equipment). Single-corded devices sit on one feed only — use a rack ATS or count them on "
           "both PDUs.")
    if nameplate:
        r.general_note("Nameplate (PSU) ratings overstate real draw — typically by 30-60 % for "
                       "servers. Use measured data or the vendor's power calculator where available.")
    r.general_note("PDU limit: NEC 210.19/210.20 and 645 treat IT load as continuous, so a branch "
                   "circuit / PDU plug is loaded to 80 % of its breaker rating. Under IEC this is "
                   "common practice rather than a rule. Many US PDU nameplates already show the "
                   "derated value (e.g. 24 A for a 30 A plug) — enter the breaker / plug rating here.")

    roles = {"OK": "s1", "Near limit": "warning", "PDU overload": "critical", "Oversized": "critical"}
    r.chart("racks", "Rack load vs capacity", racks=status_list, warn_pct=warn_pct)
    r.chart("bars", "Failover PDU current (% of rating)", unit="%",
            items=[(s["name"], s["fail_pct"], roles["Oversized" if s["i_fail"] > s["allowed"] else
                                                  "Near limit" if s["i_fail"] > s["allowed"] * warn_pct / 100
                                                  else "OK"]) for s in status_list],
            limits=[(pdu_max_pct, f"max {pdu_max_pct:g} %"), (100, "rating")])
    r.chart("bars", "IT load by equipment type", unit="kW",
            items=[(k_, w_ / 1000, "s1") for k_, w_ in sorted(kind_w.items(), key=lambda x: -x[1])])
    r.chart("bars", "Rack space used (% of U)", unit="%",
            items=[(s["name"], s["u_used"] / s["rack_u"] * 100,
                    "critical" if s["u_used"] > s["rack_u"] else "s1") for s in status_list],
            limits=[(100, "full")])
    return r
