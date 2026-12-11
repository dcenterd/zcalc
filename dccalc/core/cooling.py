"""Heat load, cooling capacity, airflow, chilled water and psychrometrics."""

from __future__ import annotations

import math

from .report import Result, fmt
from .tables import (AIR_CP, AIR_RHO, KW_PER_TR, LS_TO_GPM, M3S_TO_CFM, W_TO_BTUH,
                     WATER_CP)


# ===========================================================================
# Heat load & cooling
# ===========================================================================
def heat_load(it_kw: float, ups_loss_kw: float, dist_loss_pct: float, area_m2: float,
              lighting_w_m2: float, people: int, envelope_kw: float, margin_pct: float,
              supply_dt_c: float, unit_kw: float, redundant_units: int, chw_dt_c: float,
              cop: float, racks: int, altitude_m: float = 0.0, std: str = "IEC") -> Result:
    if it_kw <= 0 or supply_dt_c <= 0 or unit_kw <= 0:
        raise ValueError("IT load, ΔT and unit capacity must be > 0")
    r = Result("Heat Load, Cooling Capacity, Airflow & Chilled Water", std)
    r.inp("IT load", it_kw, "kW")
    r.inp("UPS losses", ups_loss_kw, "kW")
    r.inp("PDU / transformer / distribution losses", dist_loss_pct, "% of IT")
    r.inp("White-space area", area_m2, "m²")
    r.inp("Lighting density", lighting_w_m2, "W/m²")
    r.inp("Occupants", people)
    r.inp("Envelope / solar / fresh-air gains", envelope_kw, "kW")
    r.inp("Safety margin", margin_pct, "%")
    r.inp("Air ΔT across IT (return − supply)", supply_dt_c, "K")
    r.inp("Cooling unit net sensible capacity", unit_kw, "kW")
    r.inp("Redundant units (N+x)", redundant_units)
    r.inp("Chilled-water ΔT", chw_dt_c, "K")
    r.inp("Whole-plant COP (kW cooling / kW electric, incl. fans, pumps, towers)", cop)
    r.inp("Site altitude", altitude_m, "m")

    r.section("Heat gains (1 kW of electrical power = 1 kW of heat)")
    q_it = r.step("IT equipment", "Q_IT = P_IT", f"Q_IT = {fmt(it_kw)}", it_kw, "kW")
    q_ups = r.step("UPS losses", "Q_UPS", f"Q_UPS = {fmt(ups_loss_kw)}", ups_loss_kw, "kW")
    q_dist = r.step("Distribution losses", "Q_dist = P_IT × d%",
                    f"Q_dist = {fmt(it_kw)} × {dist_loss_pct}/100", it_kw * dist_loss_pct / 100, "kW")
    q_light = r.step("Lighting", "Q_L = A × W/m² / 1000",
                     f"Q_L = {fmt(area_m2)} × {lighting_w_m2} / 1000", area_m2 * lighting_w_m2 / 1000, "kW")
    q_people = r.step("People (≈ 75 W sensible + 55 W latent each)", "Q_P = n × 0.13",
                      f"Q_P = {people} × 0.13", people * 0.13, "kW")
    q_env = r.step("Envelope / solar / fresh air", "Q_env", f"{fmt(envelope_kw)}", envelope_kw, "kW")
    q_tot = r.step("Total heat load", "Q = ΣQ",
                   f"{fmt(q_it)} + {fmt(q_ups)} + {fmt(q_dist)} + {fmt(q_light)} + {fmt(q_people)} + {fmt(q_env)}",
                   q_it + q_ups + q_dist + q_light + q_people + q_env, "kW")
    q_des = r.step("Design cooling load (with margin)", "Q_d = Q × (1 + m)",
                   f"Q_d = {fmt(q_tot)} × (1 + {margin_pct}/100)", q_tot * (1 + margin_pct / 100), "kW")
    btuh = r.step("Design load in BTU/h", "BTU/h = kW × 3412.14", f"{fmt(q_des)} × 3412.14",
                  q_des * 1000 * W_TO_BTUH, "BTU/h")
    tr = r.step("Design load in tons of refrigeration", "TR = kW / 3.517",
                f"TR = {fmt(q_des)} / 3.517", q_des / KW_PER_TR, "TR")

    r.section("Cooling units (CRAC / CRAH / in-row)")
    n = r.step("Units for capacity (N)", "N = ⌈Q_d / Q_unit⌉", f"N = ⌈{fmt(q_des)} / {fmt(unit_kw)}⌉",
               math.ceil(q_des / unit_kw), "units")
    total_units = r.step("Total units installed", "N + x", f"{n} + {redundant_units}",
                         n + redundant_units, "units")
    r.step("Loading of each unit (all running)", "L = Q_d / (units × Q_unit) × 100",
           f"L = {fmt(q_des)} / ({total_units} × {fmt(unit_kw)}) × 100",
           q_des / (total_units * unit_kw) * 100, "%")

    r.section("Airflow (sensible heat equation)")
    sens = q_it + q_ups + q_dist + q_light + people * 0.075 + q_env
    sens = r.step("Design sensible load (with margin)", "Q_s = (ΣQ − latent) × (1 + m)",
                  f"Q_s = {fmt(sens)} × (1 + {margin_pct}/100)", sens * (1 + margin_pct / 100), "kW")
    p_kpa = 101.325 * (1 - 2.25577e-5 * altitude_m) ** 5.2559
    rho = r.step("Air density at site altitude (ASHRAE Fundamentals ch.1 eq. 3)",
                 "ρ = 1.2 × p / 101.325,  p = 101.325 × (1 − 2.25577×10⁻⁵ h)^5.2559",
                 f"ρ = 1.2 × {fmt(p_kpa)} / 101.325", AIR_RHO * p_kpa / 101.325, "kg/m³")
    m3s = r.step("Required airflow (SI)", "V = Q_s / (ρ × cp × ΔT)",
                 f"V = {fmt(sens)} / ({fmt(rho)} × 1.005 × {supply_dt_c})",
                 sens / (rho * AIR_CP * supply_dt_c), "m³/s")
    r.step("Required airflow", "m³/h = m³/s × 3600", f"{fmt(m3s)} × 3600", m3s * 3600, "m³/h")
    dt_f = supply_dt_c * 1.8
    cfm = r.step("Required airflow (actual CFM at site density)", "CFM = m³/s × 2118.88",
                 f"CFM = {fmt(m3s)} × 2118.88", m3s * M3S_TO_CFM, "CFM")
    r.step("Airflow per cooling unit (N+x sharing)", "V_u = V / units",
           f"V_u = {fmt(m3s * 3600)} / {total_units}", m3s * 3600 / total_units, "m³/h")
    if racks > 0:
        r.step("Airflow per rack", "CFM_rack = CFM_IT / racks",
               f"{fmt(q_it * 1000 * W_TO_BTUH / (1.08 * dt_f))} / {racks}",
               q_it * 1000 * W_TO_BTUH / (1.08 * dt_f) / racks * 1.2 / rho, "CFM")
        r.note("Rule of thumb: ≈ 120-160 CFM per kW of IT load at ΔT 11-14 K (sea level).")
        n_tiles = math.ceil(cfm / 500)
        r.step("Perforated floor tiles, raised-floor designs only (estimate ≈ 500 CFM per 25 % "
               "open tile — use the tile maker's flow at the design underfloor pressure)",
               "n = CFM / 500", f"n = {fmt(cfm)} / 500", n_tiles, "tiles")

    r.section("Chilled water")
    ls = r.step("Chilled-water flow", "ṁ = Q / (cp × ΔT_w)  (L/s ≈ kg/s)",
                f"ṁ = {fmt(q_des)} / (4.186 × {chw_dt_c})", q_des / (WATER_CP * chw_dt_c), "L/s")
    r.step("Flow in m³/h", "m³/h = L/s × 3.6", f"{fmt(ls)} × 3.6", ls * 3.6, "m³/h")
    gpm = r.step("Flow in US gpm", "gpm = L/s × 15.85", f"{fmt(ls)} × 15.85", ls * LS_TO_GPM, "gpm")
    r.step("Imperial check", "gpm = TR × 24 / ΔT°F", f"gpm = {fmt(tr)} × 24 / {fmt(chw_dt_c * 1.8)}",
           tr * 24 / (chw_dt_c * 1.8), "gpm")
    v_pipe = 1.5
    d = math.sqrt(4 * ls / 1000 / (math.pi * v_pipe)) * 1000
    r.step("Main pipe inside diameter at 1.5 m/s (velocity limit)", "d = √(4 × Q / (π × v))",
           f"d = √(4 × {fmt(ls / 1000)} / (π × {v_pipe}))", d, "mm")
    dn = next((x for x in (25, 32, 40, 50, 65, 80, 100, 125, 150, 200, 250, 300, 350, 400, 450,
                          500, 600, 700, 800) if x >= d), 800)
    r.step("Nominal pipe size (next DN up)", "DN ≥ d", f"{fmt(d)} mm → DN{dn}", dn, "DN")
    r.note("Check the friction rate too (typically ≤ 400 Pa/m, ≈ 4 ft per 100 ft) — at large "
           "flows the velocity limit, at small flows the friction limit usually governs.")

    r.section("Cooling plant electrical load")
    elec = r.step("Cooling plant electrical input", "P_cool = Q_d / COP", f"P_cool = {fmt(q_des)} / {cop}",
                  q_des / cop, "kW")
    r.step("Design-point cooling load factor (not an annual pPUE)", "CLF = 1 + P_cool / P_IT",
           f"1 + {fmt(elec)} / {fmt(it_kw)}", 1 + elec / it_kw, "")

    r.out("cool_kw", "Design cooling load", q_des, "kW")
    r.out("cool_tr", "Design cooling load", tr, "TR")
    r.out("cool_btuh", "Design cooling load", btuh, "BTU/h")
    r.out("cool_units", "Cooling units installed", total_units, "units")
    r.out("airflow_m3h", "Airflow", m3s * 3600, "m³/h")
    r.out("airflow_cfm", "Airflow", cfm, "CFM")
    r.out("chw_ls", "Chilled-water flow", ls, "L/s")
    r.out("cooling_elec_kw", "Cooling plant electrical load (for generator)", elec, "kW")
    r.add_bom("CRAH / CRAC units", total_units, "pcs",
              f"{fmt(unit_kw)} kW net sensible, EC fans, N+{redundant_units}", "Cooling")
    r.add_bom("Chillers / DX condensers (plant)", max(2, math.ceil(q_des / 1000) + 1), "pcs",
              f"total ≥ {fmt(q_des)} kW + redundancy", "Cooling")
    r.add_bom("Chilled-water pumps (duty/standby)", 2, "pcs", f"{fmt(ls * 3.6)} m³/h each", "Cooling")
    r.add_bom("Temperature/humidity sensors (ASHRAE: 3 per rack front, every 3rd rack)",
              max(1, math.ceil(racks / 3) * 3) if racks else 1, "pcs", "rack inlet top/mid/bottom", "Cooling")
    r.chart("bars", "Heat load by source", unit="kW",
            items=[(lbl, v, "s1") for lbl, v in (("IT equipment", q_it), ("UPS losses", q_ups),
                   ("Distribution losses", q_dist), ("Lighting", q_light), ("People", q_people),
                   ("Envelope / solar / fresh air", q_env)) if v > 0]
            + [("Design load (with margin)", q_des, "s2")])
    r.chart("bars", "Cooling capacity", unit="kW",
            items=[("Design load", q_des, "s1"), (f"N = {n} units", n * unit_kw, "s2"),
                   (f"Installed {total_units} units", total_units * unit_kw, "s3")])
    if q_tot / it_kw > 1.3:
        r.warn("Non-IT heat > 30% of IT load — check envelope gains and UPS efficiency.")
    r.general_note("Return-air ΔT of 10-15 K is typical for contained aisles; low ΔT means "
                   "bypass air and wasted fan energy.")
    return r


# ===========================================================================
# Psychrometrics — dew point / RH / humidity ratio / enthalpy / wet bulb
# ===========================================================================
A_MAG, B_MAG = 17.625, 243.04  # Alduchov & Eskridge (1996) Magnus coefficients


def sat_vp_hpa(t_c: float) -> float:
    return 6.1094 * math.exp(A_MAG * t_c / (B_MAG + t_c))


def rh_from_dewpoint(t_c: float, td_c: float) -> float:
    return 100 * math.exp(A_MAG * td_c / (B_MAG + td_c)) / math.exp(A_MAG * t_c / (B_MAG + t_c))


def dewpoint_from_rh(t_c: float, rh: float) -> float:
    g = math.log(rh / 100) + A_MAG * t_c / (B_MAG + t_c)
    return B_MAG * g / (A_MAG - g)


# ASHRAE TC 9.9 Thermal Guidelines (5th ed., 2021) allowable envelopes:
# class: (T min, T max, RH min %, RH max %, DP min °C, DP max °C, m per 1 °C derate above 900 m)
ASHRAE_CLASSES = {
    "A1": (15, 32, 8, 80, -12, 17, 300), "A2": (10, 35, 8, 80, -12, 21, 300),
    "A3": (5, 40, 8, 85, -12, 24, 175), "A4": (5, 45, 8, 90, -12, 24, 125),
    "H1": (15, 25, 8, 80, -12, 17, 500),
}
RH_LIMITS = {"Low (coupons < 200 Å Cu / 300 Å Ag per month)": 70.0,
             "High (coupons above those rates)": 50.0,
             "Not measured (2015 limit)": 60.0}


def wet_bulb(t: float, w_kg: float, p_kpa: float) -> float:
    """Thermodynamic wet bulb by bisection on ASHRAE Fundamentals ch.1 eq. 33 (35 below 0 °C)."""
    lo, hi = -40.0, t
    for _ in range(60):
        tw = (lo + hi) / 2
        pws = sat_vp_hpa(tw) / 10
        ws = 0.621945 * pws / (p_kpa - pws)
        if tw >= 0:
            w = ((2501 - 2.326 * tw) * ws - 1.006 * (t - tw)) / (2501 + 1.86 * t - 4.186 * tw)
        else:
            w = ((2830 - 0.24 * tw) * ws - 1.006 * (t - tw)) / (2830 + 1.86 * t - 2.1 * tw)
        if w > w_kg:
            hi = tw
        else:
            lo = tw
    return (lo + hi) / 2


def psychrometrics(mode: str, dry_bulb_c: float, dew_point_c: float, rh_pct: float,
                   altitude_m: float, surface_c: float, ashrae_class: str = "A1",
                   corrosion: str = "Not measured (2015 limit)", std: str = "IEC") -> Result:
    r = Result("Psychrometrics — RH / Dew Point / Humidity (ASHRAE TC 9.9 check)", std)
    r.inp("Mode", mode)
    r.inp("Dry-bulb temperature", dry_bulb_c, "°C")
    if mode.endswith("RH"):
        r.inp("Dew point", dew_point_c, "°C")
    else:
        r.inp("Relative humidity", rh_pct, "%")
    r.inp("Altitude", altitude_m, "m")
    r.inp("Coldest surface (pipe/coil/wall) temperature", surface_c, "°C")
    r.inp("ASHRAE equipment class", ashrae_class)
    r.inp("Gaseous contamination (corrosion coupons)", corrosion)

    r.section("Vapour pressure & humidity (Magnus formula, a = 17.625, b = 243.04 °C)")
    es = r.step("Saturation vapour pressure at T", "es = 6.1094 × exp(a·T / (b + T))",
                f"es = 6.1094 × exp(17.625×{dry_bulb_c} / (243.04 + {dry_bulb_c}))",
                sat_vp_hpa(dry_bulb_c), "hPa")
    if mode.endswith("RH"):
        if dew_point_c > dry_bulb_c:
            raise ValueError("Dew point cannot exceed dry-bulb temperature")
        td = dew_point_c
        e = r.step("Actual vapour pressure", "e = es(Td)",
                   f"e = 6.1094 × exp(17.625×{td} / (243.04 + {td}))", sat_vp_hpa(td), "hPa")
        rh = r.step("Relative humidity", "RH = 100 × exp(a·Td/(b+Td)) / exp(a·T/(b+T)) = 100·e/es",
                    f"RH = 100 × {fmt(e)} / {fmt(es)}", rh_from_dewpoint(dry_bulb_c, td), "%")
    else:
        if not 0 < rh_pct <= 100:
            raise ValueError("RH must be between 0 and 100 %")
        rh = rh_pct
        e = r.step("Actual vapour pressure", "e = RH/100 × es", f"e = {rh}/100 × {fmt(es)}",
                   rh / 100 * es, "hPa")
        g = math.log(rh / 100) + A_MAG * dry_bulb_c / (B_MAG + dry_bulb_c)
        r.step("Intermediate", "γ = ln(RH/100) + a·T/(b+T)",
               f"γ = ln({rh}/100) + 17.625×{dry_bulb_c}/(243.04+{dry_bulb_c})", g, "")
        td = r.step("Dew point", "Td = b·γ / (a − γ)", f"Td = 243.04 × {fmt(g)} / (17.625 − {fmt(g)})",
                    dewpoint_from_rh(dry_bulb_c, rh), "°C")

    p = r.step("Barometric pressure at altitude", "p = 101.325 × (1 − 2.25577×10⁻⁵ × h)^5.2559",
               f"p = 101.325 × (1 − 2.25577e-5 × {altitude_m})^5.2559",
               101.325 * (1 - 2.25577e-5 * altitude_m) ** 5.2559, "kPa")
    e_kpa = e / 10
    w = r.step("Humidity ratio (moisture content)", "W = 0.621945 × e / (p − e)",
               f"W = 0.621945 × {fmt(e_kpa)} / ({fmt(p)} − {fmt(e_kpa)}) × 1000",
               0.621945 * e_kpa / (p - e_kpa) * 1000, "g/kg dry air")
    w_kg = w / 1000
    r.step("Absolute humidity", "AH = 216.7 × e(hPa) / (T + 273.15)",
           f"AH = 216.7 × {fmt(e)} / ({dry_bulb_c} + 273.15)", 216.7 * e / (dry_bulb_c + 273.15), "g/m³")
    h = r.step("Specific enthalpy", "h = 1.006·T + W·(2501 + 1.86·T)",
               f"h = 1.006×{dry_bulb_c} + {fmt(w_kg)}×(2501 + 1.86×{dry_bulb_c})",
               1.006 * dry_bulb_c + w_kg * (2501 + 1.86 * dry_bulb_c), "kJ/kg")
    v = r.step("Specific volume", "v = 0.287042 × (T + 273.15) × (1 + 1.607858·W) / p",
               f"v = 0.287042 × {dry_bulb_c + 273.15:.2f} × (1 + 1.607858×{fmt(w_kg)}) / {fmt(p)}",
               0.287042 * (dry_bulb_c + 273.15) * (1 + 1.607858 * w_kg) / p, "m³/kg")
    T = dry_bulb_c
    tw = r.step("Wet-bulb temperature (ASHRAE Fundamentals ch.1 eq. 33/35, solved at site pressure)",
                "W = ((2501 − 2.326·Tw)·Ws* − 1.006·(T − Tw)) / (2501 + 1.86·T − 4.186·Tw)",
                f"T = {T}, W = {fmt(w_kg)} kg/kg, p = {fmt(p)} kPa", wet_bulb(T, w_kg, p), "°C")

    r.section("Imperial equivalents")
    r.step("Dry bulb", "°F = °C × 9/5 + 32", f"{T} × 1.8 + 32", T * 1.8 + 32, "°F")
    r.step("Dew point", "°F = °C × 9/5 + 32", f"{fmt(td)} × 1.8 + 32", td * 1.8 + 32, "°F")
    r.step("Humidity ratio", "gr/lb = g/kg × 7", f"{fmt(w)} × 7", w * 7, "grains/lb")
    r.step("Enthalpy", "BTU/lb = (kJ/kg) × 0.4299 + 7.687", f"{fmt(h)} × 0.4299 + 7.687",
           h * 0.4299 + 7.687, "BTU/lb")

    r.out("rh", "Relative humidity", rh, "%")
    r.out("dew_point", "Dew point", td, "°C")
    r.out("humidity_ratio", "Humidity ratio", w, "g/kg")
    r.out("enthalpy", "Enthalpy", h, "kJ/kg")
    r.out("wet_bulb", "Wet bulb", tw, "°C")
    r.out("spec_volume", "Specific volume", v, "m³/kg")

    # ASHRAE TC 9.9 Thermal Guidelines, 5th edition (2021), at IT inlet
    rh_max = RH_LIMITS.get(corrosion, 60.0)
    r.section("ASHRAE TC 9.9 (5th ed., 2021) envelope check")

    def t_max_at(cls: str) -> float:
        t_lo, t_hi, *_x, m_per_c = ASHRAE_CLASSES[cls]
        return t_hi - max(0.0, altitude_m - 900) / m_per_c

    for cls in ASHRAE_CLASSES:
        if altitude_m > 900:
            r.step(f"Class {cls} maximum dry bulb at {fmt(altitude_m)} m",
                   f"T_max − (h − 900) / {ASHRAE_CLASSES[cls][6]}", "", t_max_at(cls), "°C")

    def allowable(cls: str) -> bool:
        t_lo, _t_hi, rh_lo, rh_hi, dp_lo, dp_hi, _m = ASHRAE_CLASSES[cls]
        return (t_lo <= T <= t_max_at(cls) and rh_lo <= rh <= rh_hi and dp_lo <= td <= dp_hi)

    rec_t = (18, 22) if ashrae_class == "H1" else (18, 27)
    rec = rec_t[0] <= T <= rec_t[1] and -9 <= td <= 15 and rh <= rh_max
    fits = [c for c in ASHRAE_CLASSES if allowable(c)]
    if rec:
        r.ok(f"Within the RECOMMENDED envelope ({rec_t[0]}-{rec_t[1]} °C, DP −9…15 °C, "
             f"RH ≤ {rh_max:g} %).")
    elif allowable(ashrae_class):
        r.warn(f"Outside RECOMMENDED but within class {ashrae_class} ALLOWABLE.")
    else:
        r.warn(f"Outside the class {ashrae_class} ALLOWABLE envelope — not acceptable for "
               f"class {ashrae_class} IT equipment" + (f" (fits class {', '.join(fits)})." if fits else "."))
    r.out("ashrae_classes", "ASHRAE allowable classes met", ", ".join(fits) or "none")
    if altitude_m > 3050:
        r.warn("Altitude above 3050 m — outside the ASHRAE maximum elevation for IT equipment.")
    if rh > rh_max:
        r.warn(f"RH > {rh_max:g} %: risk of corrosion / conductive anodic filament with gaseous "
               "pollutants (ASHRAE 2021 limit for this contamination level).")
    if td < -9:
        r.warn("Dew point < −9 °C: increased ESD risk — use grounding wrist straps / ESD floor.")
    if surface_c <= td:
        r.warn(f"CONDENSATION: surface {surface_c} °C ≤ dew point {fmt(td)} °C — insulate pipes / "
               "raise chilled-water temperature.")
    else:
        r.ok(f"No condensation: surface {surface_c} °C is {fmt(surface_c - td)} K above the dew point.")
    def dp_at(t_c: float, rh_v: float) -> float:
        return dewpoint_from_rh(t_c, rh_v)

    def envelope(t_lo, t_hi, rh_lo, rh_hi, dp_lo, dp_hi):
        """Allowable region on dew point vs dry bulb: bounded by T, DP and RH limits."""
        ts = [t_lo + (t_hi - t_lo) * k / 30 for k in range(31)]
        upper = [(t, min(dp_hi, dp_at(t, rh_hi))) for t in ts]
        lower = [(t, max(dp_lo, dp_at(t, rh_lo))) for t in reversed(ts)]
        return upper + lower

    lo_t, hi_t, rlo, rhi, dlo, dhi, _m = ASHRAE_CLASSES[ashrae_class]
    envs = [("Recommended", envelope(rec_t[0], rec_t[1], 0.1, rh_max, -9, 15), "good"),
            (f"Class {ashrae_class} allowable", envelope(lo_t, t_max_at(ashrae_class), rlo, rhi, dlo, dhi),
             "s1")]
    rh_lines = {k: [(t, dp_at(t, k)) for t in range(0, 46)] for k in (20, 40, 60, 80, 100)}
    r.chart("psychro", "ASHRAE envelope (dew point vs dry bulb)", t=T, td=td, rh=rh,
            envelopes=envs, rh_lines=rh_lines)
    r.chart("bars", "Condensation margin", unit="°C",
            items=[("Dew point", td, "s1"), ("Coldest surface", surface_c,
                                             "critical" if surface_c <= td else "s3"),
                   ("Wet bulb", tw, "s2"), ("Dry bulb", T, "s2")])
    r.general_note("Also limit the rate of change: 5 °C in 15 min and 20 °C in 1 h at the IT inlet "
                   "(ASHRAE TC 9.9).")
    r.general_note("Data-centre humidity is controlled by dew point (absolute moisture), not RH: "
                   "RH changes with temperature across the hot and cold aisles, dew point does not.")
    return r
