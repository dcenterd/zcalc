"""Part-number lookup: parsing, mapping, cache and fetch errors. No live network."""

import io
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from dccalc.core import capacity, parts

FIX = Path(__file__).parent / "fixtures"


class ApcDatasheetTests(unittest.TestCase):
    """Real APC AP8868 product data sheet (pdftotext -layout output)."""

    def setUp(self):
        self.spec = parts.parse_pdu((FIX / "AP8868_datasheet.txt").read_text(encoding="utf-8"), "AP8868")

    def test_values(self):
        v = self.spec.values
        self.assertEqual(v["phase"], "3-phase")
        self.assertEqual(v["voltage_v"], 208.0)
        self.assertEqual(v["current_a"], 35.0)
        self.assertEqual(v["capacity_va"], 10000.0)
        self.assertIn("6 IEC 60320 C19", v["outlets"])
        self.assertEqual(v["frequency"], "50/60 Hz")
        self.assertIn("10.0kW", self.spec.title)

    def test_missing_not_guessed(self):
        self.assertIsNone(self.spec.values["plug"])
        self.assertEqual(self.spec.status["plug"], parts.MISSING)

    def test_vi_conflict_flagged(self):
        # √3 × 208 × 35 = 12.6 kVA but the sheet lists 10 kVA
        self.assertEqual(self.spec.status["capacity_va"], parts.CONFLICT)
        self.assertTrue(any("10,000 VA" in n for n in self.spec.notes))

    def test_mapping_and_capacity(self):
        vals, basis = parts.pdu_calc_values(self.spec)
        self.assertEqual(vals["pdu_rated_kva"], 10.0)
        self.assertEqual(vals["pdu_max_loading_pct"], 100.0)   # no double derating
        self.assertIn("load capacity", basis)
        d = capacity.defaults("NEC")
        d.update(vals)
        r = capacity.capacity_plan(**d, std="NEC")
        # A+B, 2 PDUs: one carries the rack → 10 kVA × 0.95 PF × 100 %
        self.assertAlmostEqual(r.value("lim_rack"), 100 * min(10.0, 9.5) * 0.9, places=6)
        self.assertIn("AP8868", r.to_text())


class SyntheticHtmlTests(unittest.TestCase):
    def setUp(self):
        doc = (FIX / "synthetic_pdu_page.html").read_text(encoding="utf-8")
        text, title = parts.html_to_text(doc)
        self.spec = parts.parse_pdu(text, "XPDU400", title)

    def test_wye_uses_line_to_line(self):
        self.assertEqual(self.spec.values["voltage_v"], 400.0)
        self.assertEqual(self.spec.values["phase"], "3-phase")

    def test_kw_capacity_and_script_ignored(self):
        self.assertEqual(self.spec.values["capacity_va"], 22000.0)
        self.assertTrue(any("in W" in n for n in self.spec.notes))
        self.assertEqual(self.spec.values["plug"], "IEC 60309 32A 5P")

    def test_missing_current_blocks_mapping(self):
        self.assertEqual(self.spec.status["current_a"], parts.MISSING)
        with self.assertRaises(ValueError):
            parts.pdu_calc_values(self.spec)


class CacheTests(unittest.TestCase):
    def test_roundtrip_and_forget(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "parts.json"
            spec = parts.parse_pdu((FIX / "AP8868_datasheet.txt").read_text(encoding="utf-8"), "AP8868")
            parts.save(spec, path)
            got = parts.cached("pdu", "ap8868", path)
            self.assertEqual(got.values, spec.values)
            self.assertEqual([s.part for s in parts.cached_parts("pdu", path)], ["AP8868"])
            parts.forget("pdu", "AP8868", path)
            self.assertIsNone(parts.cached("pdu", "AP8868", path))

    def test_env_override(self):
        with mock.patch.dict(os.environ, {"DCCALC_CACHE": "/x/y.json"}):
            self.assertEqual(parts.cache_path(), Path("/x/y.json"))


class _Resp(io.BytesIO):
    def __init__(self, data, ctype):
        super().__init__(data)
        self.headers = {"Content-Type": ctype}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FetchTests(unittest.TestCase):
    def _http(self, code):
        def opener(req, timeout):
            self.assertIn("dccalc", req.get_header("User-agent"))
            raise urllib.error.HTTPError(req.full_url, code, "x", {}, None)
        return opener

    def test_blocked(self):
        with self.assertRaises(parts.LookupError_) as cm:
            parts.fetch("pdu", "AP8868", opener=self._http(403))
        self.assertIn("refused automated access", str(cm.exception))
        self.assertIn("AP8868", cm.exception.url)

    def test_not_found(self):
        with self.assertRaises(parts.LookupError_) as cm:
            parts.fetch("pdu", "NOPE123", opener=self._http(404))
        self.assertIn("not found", str(cm.exception))

    def test_offline(self):
        def opener(req, timeout):
            raise urllib.error.URLError("Name or service not known")
        with self.assertRaises(parts.LookupError_) as cm:
            parts.fetch("pdu", "AP8868", opener=opener)
        self.assertIn("No connection", str(cm.exception))

    def test_html_page_parsed(self):
        html = (FIX / "synthetic_pdu_page.html").read_bytes()
        spec = parts.fetch("pdu", "XPDU400", opener=lambda req, timeout: _Resp(html, "text/html"))
        self.assertEqual(spec.values["voltage_v"], 400.0)
        self.assertTrue(spec.source.startswith("https://"))

    def test_script_only_page(self):
        page = b"<html><head><title>x</title></head><body><div id=app></div></body></html>"
        with self.assertRaises(parts.LookupError_) as cm:
            parts.fetch("pdu", "AP8868", opener=lambda req, timeout: _Resp(page, "text/html"))
        self.assertIn("Import datasheet", str(cm.exception))

    def test_bad_part_number(self):
        with self.assertRaises(parts.LookupError_):
            parts.fetch("pdu", "a b; rm", opener=self._http(404))


if __name__ == "__main__":
    unittest.main()


def _spec(kind, part, fixture=None):
    return parts.PARSERS[kind]((FIX / (fixture or f"{part}_datasheet.txt")).read_text(encoding="utf-8"), part)


class UpsDatasheetTests(unittest.TestCase):
    """Real Schneider Electric datasheets."""

    def test_galaxy_vs_standalone(self):
        s = _spec("ups", "GVSUPS50KHS")
        self.assertEqual((s.values["rated_kva"], s.values["rated_kw"]), (50.0, 50.0))
        self.assertEqual(s.values["type"], "Standalone")
        self.assertEqual(s.values["input_v"], 400.0)          # first nominal, not 415
        self.assertEqual(s.status["efficiency_pct"], parts.MISSING)
        vals, basis = parts.calc_values(s)
        self.assertEqual(vals, {"ups_part": "GVSUPS50KHS", "ups_pf": 1.0, "ups_type": "Standalone",
                                "ups_unit_kva": 50.0})
        self.assertIn("current value is kept", basis)

    def test_symmetra_modular(self):
        s = _spec("ups", "SY100K100F")
        self.assertEqual(s.values["type"], "Modular")
        self.assertEqual(s.values["modules"], 10)
        # 94.7 % is for battery operation, so it is not used
        self.assertEqual(s.status["efficiency_pct"], parts.MISSING)
        self.assertTrue(any("battery operation" in n for n in s.notes))
        vals, _ = parts.calc_values(s)
        self.assertEqual((vals["ups_unit_kva"], vals["ups_modules_per_frame"], vals["ups_frame_kva"]),
                         (10.0, 10, 100.0))


class CoolingDatasheetTests(unittest.TestCase):
    def test_capacity_not_published(self):
        s = _spec("cooling", "ACRC301S")
        self.assertEqual(s.status["capacity_kw"], parts.MISSING)
        self.assertEqual(s.values["input_kw"], 0.8)
        self.assertEqual(parts.unmet_required("cooling", s.values, s.status), [("capacity_kw",)])
        with self.assertRaises(ValueError):
            parts.calc_values(s)

    def test_capacity_from_title_flagged(self):
        s = _spec("cooling", "ACRD301P")
        self.assertEqual(s.values["capacity_kw"], 30.0)
        self.assertEqual(s.status["capacity_kw"], parts.CONFLICT)
        self.assertEqual(s.values["medium"], "Direct Expansion")
        self.assertEqual(parts.calc_values(s)[0], {"cool_unit_kw": 30.0, "cool_part": "ACRD301P"})


class BatteryDatasheetTests(unittest.TestCase):
    def test_module_voltage_not_used_as_bus(self):
        s = _spec("battery", "SYBT5")
        self.assertEqual(s.values["chemistry"], "VRLA (lead-acid)")
        self.assertEqual(s.status["voltage_v"], parts.CONFLICT)
        vals, basis = parts.calc_values(s)
        self.assertNotIn("dc_bus_v", vals)
        self.assertIn("Ah", basis)
        unmet = parts.unmet_required("battery", s.values, s.status)
        self.assertIn(("voltage_v",), unmet)
        self.assertIn(("capacity_ah",), unmet)

    def test_enclosure(self):
        s = _spec("battery", "SYBFXR8")
        self.assertEqual(s.values["blocks_per_string"], 6)
        self.assertEqual(s.values["slots"], 8)
        self.assertEqual(parts.calc_values(s)[0], {"chemistry": "VRLA (lead-acid)"})

    def test_user_entered_values_used(self):
        s = _spec("battery", "SYBT5")
        s.values.update(voltage_v=480.0, capacity_ah=100.0)
        s.status.update(voltage_v=parts.USER, capacity_ah=parts.USER)
        self.assertEqual(parts.calc_values(s)[0],
                         {"dc_bus_v": 480.0, "chemistry": "VRLA (lead-acid)", "block_ah": 100.0})
        self.assertEqual(parts.unmet_required("battery", s.values, s.status), [])


class GeneratorDatasheetTests(unittest.TestCase):
    def test_prime_preferred_over_standby(self):
        s = _spec("generator", "XG1250", "synthetic_genset_datasheet.txt")
        self.assertEqual((s.values["prime_kva"], s.values["prime_kw"]), (1250.0, 1000.0))
        self.assertEqual(s.values["standby_kva"], 1375.0)
        vals, basis = parts.calc_values(s)
        self.assertEqual(vals, {"gen_unit_kva": 1250.0, "gen_part": "XG1250", "gen_pf": 0.8})
        self.assertIn("prime", basis)
        self.assertIn("0.265 L/kWh", basis)

    def test_standby_only_warns(self):
        s = _spec("generator", "XG2000", "synthetic_standby_only.txt")
        self.assertAlmostEqual(s.values["fuel_lph"], 140 * 3.78541, places=1)
        vals, basis = parts.calc_values(s)
        self.assertAlmostEqual(vals["gen_unit_kva"], 2500.0)      # 2000 kW / 0.8
        self.assertIn("Tier III/IV", basis)

    def test_no_online_source(self):
        with self.assertRaises(parts.LookupError_) as cm:
            parts.fetch("generator", "XG1250", opener=lambda *a, **k: self.fail("must not fetch"))
        self.assertIn("Import datasheet", str(cm.exception))


class RequiredTests(unittest.TestCase):
    def test_pdu_required(self):
        s = parts.parse_pdu((FIX / "AP8868_datasheet.txt").read_text(encoding="utf-8"), "AP8868")
        self.assertEqual(parts.unmet_required("pdu", s.values, s.status), [])
        self.assertEqual(parts.unmet_required("pdu", {"phase": "3-phase"}),
                         [("voltage_v",), ("current_a",)])

    def test_ups_either_rating(self):
        self.assertEqual(parts.unmet_required("ups", {"rated_kw": 50.0}), [])


class HelpCoverageTests(unittest.TestCase):
    def test_every_input_explained(self):
        from dccalc.calculators import CALCS
        from dccalc.help import explain
        missing = [f"{c.id}.{f.key}" for c in CALCS for f in c.fields if not explain(c.id, f.key)]
        missing += [f"capacity.{k}" for k in capacity.defaults() if k != "ups_type"
                    and not explain("capacity", k)]
        self.assertEqual(missing, [])
