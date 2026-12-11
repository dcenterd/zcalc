"""Engineering reference tables.

IMPORTANT: These are condensed values from the referenced standards, included
for preliminary design.  Always verify against the current edition of the
standard / local code and the manufacturer's data before construction.
"""

from __future__ import annotations

import math

# ---------------------------------------------------------------------------
# Physical constants / conversions
# ---------------------------------------------------------------------------
W_TO_BTUH = 3.412142          # 1 W = 3.412 BTU/h
KW_PER_TR = 3.516853          # 1 ton of refrigeration = 3.517 kW = 12,000 BTU/h
M3S_TO_CFM = 2118.88          # 1 m³/s = 2118.88 CFM
LS_TO_GPM = 15.850            # 1 L/s = 15.85 US gpm
AIR_RHO = 1.2                 # kg/m³ (approx. at 20 °C, sea level)
AIR_CP = 1.005                # kJ/kg·K
WATER_CP = 4.186              # kJ/kg·K
SQRT3 = math.sqrt(3)

RHO_CU_20 = 0.017241          # Ω·mm²/m (IEC 60028 annealed copper)
ALPHA_CU = 0.00393            # 1/K
CABLE_X_MOHM_PER_M = 0.08     # typical reactance of multicore LV cable, mΩ/m

# ---------------------------------------------------------------------------
# IEC 60364-5-52 — Copper, XLPE/EPR (90 °C), 3 loaded conductors, 30 °C ambient
# Method C = clipped direct (Table B.52.5 col. C)
# Method E = multicore cable in free air / perforated tray (Table B.52.12)
# ---------------------------------------------------------------------------
IEC_SIZES_MM2 = [1.5, 2.5, 4, 6, 10, 16, 25, 35, 50, 70, 95, 120, 150, 185, 240, 300]
IEC_AMPACITY_CU_XLPE = {
    "C": [22, 30, 40, 51, 70, 94, 119, 148, 180, 232, 282, 328, 379, 434, 514, 593],
    "E": [23, 32, 42, 54, 75, 100, 127, 158, 192, 246, 298, 346, 399, 456, 538, 621],
}
IEC_TABLE_REF = ("IEC 60364-5-52 Cu XLPE 90 °C, 3 loaded conductors, 30 °C ambient "
                 "(Method C: Table B.52.5, Method E: Table B.52.12)")

# Grouping factors IEC 60364-5-52 Table B.52.17
#   row 1: bunched in air / on a surface (used for method C)
#   row 4: single layer on perforated tray, touching (used for method E)
IEC_GROUP_BUNCHED = {1: 1.0, 2: 0.80, 3: 0.70, 4: 0.65, 5: 0.60, 6: 0.57, 7: 0.54,
                     8: 0.52, 9: 0.50, 12: 0.45, 16: 0.41, 20: 0.38}
IEC_GROUP_TRAY = {1: 1.0, 2: 0.88, 3: 0.82, 4: 0.77, 5: 0.75, 6: 0.73, 7: 0.73,
                  8: 0.72, 9: 0.72}

# ---------------------------------------------------------------------------
# NEC Table 310.16 — Copper, 75 °C column (THWN/XHHW), 30 °C ambient,
# not more than 3 current-carrying conductors in raceway/cable.
# ---------------------------------------------------------------------------
NEC_SIZES = ["14", "12", "10", "8", "6", "4", "3", "2", "1", "1/0", "2/0", "3/0",
             "4/0", "250", "300", "350", "400", "500", "600", "700", "750", "800",
             "900", "1000"]
NEC_AMPACITY_CU_75 = [20, 25, 35, 50, 65, 85, 100, 115, 130, 150, 175, 200, 230, 255,
                      285, 310, 335, 380, 420, 460, 475, 490, 520, 545]
NEC_AREA_MM2 = {"14": 2.08, "12": 3.31, "10": 5.26, "8": 8.37, "6": 13.3, "4": 21.2,
                "3": 26.7, "2": 33.6, "1": 42.4, "1/0": 53.5, "2/0": 67.4,
                "3/0": 85.0, "4/0": 107.2}
for _k in ["250", "300", "350", "400", "500", "600", "700", "750", "800", "900", "1000"]:
    NEC_AREA_MM2[_k] = int(_k) * 0.5067
NEC_TABLE_REF = "NEC Table 310.16, Cu, 75 °C column, 30 °C ambient, ≤3 current-carrying conductors"
# NEC Table 310.16, Cu, 60 °C column (TW/UF) — used for terminations on circuits ≤ 100 A or
# 14-1 AWG conductors, NEC 110.14(C)(1)(a).
NEC_AMPACITY_CU_60 = {"14": 15, "12": 20, "10": 30, "8": 40, "6": 55, "4": 70, "3": 85,
                      "2": 95, "1": 110}

# NEC Chapter 9 Table 9 — AC resistance (75 °C) and reactance, Ω per 1000 ft, copper,
# three single conductors in conduit: (X_L PVC/Al, X_L steel, R PVC, R Al conduit, R steel).
# 700/800/900 kcmil interpolated (not in Table 9).  Verify against the current NEC.
NEC_TABLE9 = {
    "14": (0.058, 0.073, 3.1, 3.1, 3.1), "12": (0.054, 0.068, 2.0, 2.0, 2.0),
    "10": (0.050, 0.063, 1.2, 1.2, 1.2), "8": (0.052, 0.065, 0.78, 0.78, 0.78),
    "6": (0.051, 0.064, 0.49, 0.49, 0.49), "4": (0.048, 0.060, 0.31, 0.31, 0.31),
    "3": (0.047, 0.059, 0.25, 0.25, 0.25), "2": (0.045, 0.057, 0.19, 0.20, 0.20),
    "1": (0.046, 0.057, 0.15, 0.16, 0.16), "1/0": (0.044, 0.055, 0.12, 0.13, 0.12),
    "2/0": (0.043, 0.054, 0.10, 0.10, 0.10), "3/0": (0.042, 0.052, 0.077, 0.082, 0.079),
    "4/0": (0.041, 0.051, 0.062, 0.067, 0.063), "250": (0.041, 0.052, 0.052, 0.057, 0.054),
    "300": (0.041, 0.051, 0.044, 0.049, 0.045), "350": (0.040, 0.050, 0.038, 0.043, 0.039),
    "400": (0.040, 0.049, 0.033, 0.038, 0.035), "500": (0.039, 0.048, 0.027, 0.032, 0.029),
    "600": (0.039, 0.048, 0.023, 0.028, 0.025), "700": (0.0387, 0.048, 0.0205, 0.0255, 0.0225),
    "750": (0.038, 0.048, 0.019, 0.024, 0.021), "800": (0.0378, 0.0476, 0.0182, 0.0230, 0.0204),
    "900": (0.0374, 0.0468, 0.0166, 0.0210, 0.0192), "1000": (0.037, 0.046, 0.015, 0.019, 0.018),
}
NEC_RACEWAYS = ["Steel conduit", "PVC conduit", "Aluminium conduit"]
# NEC 240.4(D) small conductor OCPD limits
NEC_SMALL_COND_MAX_OCPD = {"14": 15, "12": 20, "10": 30}


def nec_label(size: str) -> str:
    return f"{size} kcmil" if size.isdigit() and int(size) >= 250 else f"{size} AWG"


def nec_grouping_factor(n_conductors: int) -> float:
    """NEC 310.15(C)(1) adjustment for >3 current-carrying conductors."""
    if n_conductors <= 3:
        return 1.0
    if n_conductors <= 6:
        return 0.80
    if n_conductors <= 9:
        return 0.70
    if n_conductors <= 20:
        return 0.50
    if n_conductors <= 30:
        return 0.45
    if n_conductors <= 40:
        return 0.40
    return 0.35


def lookup_group(table: dict[int, float], n: int) -> float:
    """Grouping factor for n circuits (uses the next tabulated count up)."""
    if n <= 1:
        return 1.0
    keys = sorted(table)
    for k in keys:
        if n <= k:
            return table[k]
    return table[keys[-1]]


def ambient_factor(t_amb: float, t_cond: float, t_ref: float = 30.0) -> float:
    """Ambient temperature correction  k = sqrt((Tc - Ta) / (Tc - Tref)).

    This is the basis of IEC 60364-5-52 Table B.52.14 and NEC 310.15(B)(1).
    """
    if t_amb >= t_cond:
        return 0.0
    return math.sqrt((t_cond - t_amb) / (t_cond - t_ref))


# ---------------------------------------------------------------------------
# Protective devices
# ---------------------------------------------------------------------------
IEC_BREAKERS = [6, 10, 13, 16, 20, 25, 32, 40, 50, 63, 80, 100, 125, 160, 200, 250,
                315, 400, 500, 630, 800, 1000, 1250, 1600, 2000, 2500, 3200, 4000,
                5000, 6300]
NEC_BREAKERS = [10, 15, 20, 25, 30, 35, 40, 45, 50, 60, 70, 80, 90, 100, 110, 125, 150,
                175, 200, 225, 250, 300, 350, 400, 450, 500, 600, 700, 800, 1000,
                1200, 1600, 2000, 2500, 3000, 4000, 5000, 6000]  # NEC 240.6(A)

# ---------------------------------------------------------------------------
# Equipment standard ratings
# ---------------------------------------------------------------------------
IEC_TRANSFORMERS_KVA = [100, 160, 200, 250, 315, 400, 500, 630, 800, 1000, 1250, 1600,
                        2000, 2500, 3150, 4000, 5000]
NEC_TRANSFORMERS_KVA = [75, 112.5, 150, 225, 300, 500, 750, 1000, 1500, 2000, 2500,
                        3000, 3750, 5000]
GENSET_KVA = [20, 30, 45, 60, 80, 100, 125, 150, 200, 250, 300, 350, 400, 450, 500,
              550, 630, 700, 800, 900, 1000, 1100, 1250, 1400, 1500, 1650, 1875, 2000,
              2250, 2500, 2750, 3000, 3250, 3500]

# Short-circuit ratings of LV switchgear / breakers, kA (rms symmetrical).
# IEC: typical Icu steps of ACB/MCCB ranges (IEC 60947-2).  US: UL 489 / C37.13 ratings.
IEC_BREAKER_KA = [25, 36, 42, 50, 65, 85, 100, 130, 150, 200]
UL_BREAKER_KA = [22, 25, 35, 42, 50, 65, 85, 100, 125, 150, 200]

# ---------------------------------------------------------------------------
# Earthing / grounding
# ---------------------------------------------------------------------------
# Adiabatic k factors, IEC 60364-5-54 Annex A (Cu)
K_FACTORS = {
    "Cu, PVC insulated, separate (k=143)": 143,
    "Cu, XLPE/EPR insulated, separate (k=176)": 176,
    "Cu, core in multicore PVC cable (k=115)": 115,
    "Cu, core in multicore XLPE cable (k=143)": 143,
    "Cu, bare, normal conditions 200 °C (k=159)": 159,
    "Cu, bare, visible/restricted area 500 °C (k=228)": 228,
    "Cu, bare, fire risk 150 °C (k=138)": 138,
}
IEC_EARTH_SIZES = [1.5, 2.5, 4, 6, 10, 16, 25, 35, 50, 70, 95, 120, 150, 185, 240, 300,
                   400]

# NEC Table 250.122 — minimum EGC (Cu) by OCPD rating
NEC_250_122 = [(15, "14"), (20, "12"), (60, "10"), (100, "8"), (200, "6"), (300, "4"),
               (400, "3"), (500, "2"), (600, "1"), (800, "1/0"), (1000, "2/0"),
               (1200, "3/0"), (1600, "4/0"), (2000, "250"), (2500, "350"),
               (3000, "400"), (4000, "500"), (5000, "700"), (6000, "800")]

# NEC Table 250.66 — GEC (Cu) by largest service conductor (Cu, equivalent area)
# (upper limit of service conductor area in mm², GEC size)
NEC_250_66 = [(33.6, "8"), (53.5, "6"), (85.0, "4"), (177.3, "2"), (304.0, "1/0"),
              (557.4, "2/0"), (float("inf"), "3/0")]

# ANSI/TIA-607 Telecommunications Bonding Backbone (TBB) sizing by length
# (max length in m, conductor AWG)
TIA_TBB = [(4, "6"), (6, "4"), (8, "3"), (10, "2"), (13, "1"), (16, "1/0"),
           (20, "2/0"), (float("inf"), "3/0")]


def next_size(value: float, sizes: list[float]) -> float | None:
    for s in sizes:
        if s >= value - 1e-9:
            return s
    return None


def awg_for_area(area_mm2: float) -> str | None:
    """Smallest NEC conductor whose area ≥ area_mm2."""
    for s in NEC_SIZES:
        if NEC_AREA_MM2[s] >= area_mm2 - 1e-9:
            return s
    return None


def iec_for_area(area_mm2: float) -> float | None:
    return next_size(area_mm2, IEC_EARTH_SIZES)


def nec_egc(ocpd_a: float) -> str:
    for limit, size in NEC_250_122:
        if ocpd_a <= limit:
            return size
    return NEC_250_122[-1][1]


def nec_gec(service_area_mm2: float) -> str:
    for limit, size in NEC_250_66:
        if service_area_mm2 <= limit:
            return size
    return "3/0"


def tia_tbb(length_m: float) -> str:
    for limit, size in TIA_TBB:
        if length_m <= limit:
            return size
    return "3/0"


def iec_cpc_table_54_7(phase_mm2: float) -> float:
    """IEC 60364-5-54 Table 54.7 minimum protective conductor (same material)."""
    if phase_mm2 <= 16:
        return phase_mm2
    if phase_mm2 <= 35:
        return 16
    return next_size(phase_mm2 / 2, IEC_EARTH_SIZES) or phase_mm2 / 2


# NFPA 2001 / ISO 14520 altitude correction factor (altitude in ft -> factor)
ALTITUDE_CORRECTION_FT = [(-3000, 1.11), (-2000, 1.07), (-1000, 1.04), (0, 1.00),
                          (1000, 0.96), (2000, 0.93), (3000, 0.89), (4000, 0.86),
                          (5000, 0.82), (6000, 0.78), (7000, 0.75), (8000, 0.72),
                          (9000, 0.69), (10000, 0.66)]


def interp(x: float, table: list[tuple[float, float]]) -> float:
    if x <= table[0][0]:
        return table[0][1]
    for (x0, y0), (x1, y1) in zip(table, table[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return table[-1][1]
