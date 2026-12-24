"""Synthetic regressions for the QA adapter. No private books or accounts."""
import base64
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
import fitz

spec = importlib.util.spec_from_file_location("qa", "tools/qa.py")
qa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qa)

class BookChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.book = cls.root / "book"
        cls.book.mkdir()
        pdf = fitz.open()
        page = pdf.new_page()
        page.insert_text((60,60), "Synthetic source. Page 1.")
        pdf.save(cls.book / "original.pdf")
        cls.template = Path("templates/book.html").read_text()
        cls.css = Path("templates/book.css").read_text()
        pixel = base64.b64encode(page.get_pixmap(matrix=fitz.Matrix(.1,.1)).tobytes("png")).decode()
        cls.content = '<h2 id="chapter">فصل نمونه</h2><p>متن ساختگی برای آزمون خوانایی و حفظ شکل.</p>' + '<p>' + 'LongSyntheticWord'*18 + '</p><figure><img alt="شکل آزمایشی" src="data:image/png;base64,'+pixel+'"><figcaption>شکل یک</figcaption></figure><div class="table-wrap"><table><thead><tr><th>شاخص</th><th>مقدار</th></tr></thead><tbody><tr><td>آزمون</td><td>۱۲۳</td></tr></tbody></table></div><a href="original.pdf#page=1">منبع</a>'
        cls.parts = dict(TITLE="کتاب ساختگی", AUTHOR="نویسندهٔ ساختگی", REGULAR=base64.b64encode(Path("fonts/Vazirmatn-Regular.ttf").read_bytes()).decode(), BOLD=base64.b64encode(Path("fonts/Vazirmatn-Bold.ttf").read_bytes()).decode(), CSS=cls.css, TOC='<a href="#chapter">فصل</a>', CONTENT=cls.content, OFL=Path("fonts/OFL.txt").read_text().replace("&","&amp;").replace("<","&lt;"))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_case(self, change=None, suffix=""):
        parts = dict(self.parts)
        if change: change(parts)
        data = self.template
        for key,value in parts.items():
            data = data.replace("{{"+key+"}}",value)
        source = self.book / "book.html"
        source.write_text(data)
        out = self.root / (self.id().split(".")[-1] + suffix)
        result = qa.check(source, out)
        self.assertEqual(result["input_sha256"], qa.digest(source))
        self.assertFalse(result["delivery_authorized"])
        self.assertEqual(result["visual_status"], "pending")
        self.assertEqual(len(result["evidence_sha256"]), result["print_pages"]+4)
        return result

    def test_mobile_images_fonts_and_a4(self):
        r=self.run_case()
        self.assertEqual(r["errors"], [])
        self.assertEqual(r["document"]["images"],1)
        self.assertTrue(all(v["width"]==v["scroll"] for v in r["views"]))
        self.assertEqual(r["pages_requiring_attention"],[])

    def test_overflow_detected(self):
        r=self.run_case(lambda p:p.update(CSS=p["CSS"]+"body {min-width:800px}"))
        self.assertIn("horizontal_overflow:390",r["errors"])

    def test_missing_anchor(self):
        self.assertIn("missing_anchor:#lost",self.run_case(lambda p:p.update(TOC='<a href="#lost">فصل</a>'))["errors"])

    def test_missing_source(self):
        r=self.run_case(lambda p:p.update(CONTENT=p["CONTENT"].replace("original.pdf","lost.pdf")))
        self.assertIn("missing_source_pdf_link",r["errors"])

    def test_unfinished_production_metadata(self):
        r=self.run_case(lambda p:p.update(CONTENT=p["CONTENT"]+"<p>pending_qa</p>"))
        self.assertIn("possible_production_metadata:pending_qa",r["warnings"])

    def test_script_is_not_approved(self):
        r=self.run_case(lambda p:p.update(CONTENT=p["CONTENT"]+"<script>throw 1</script>"))
        self.assertIn("scripts",r["errors"])

    def test_external_image_not_approved(self):
        r=self.run_case(lambda p:p.update(CONTENT=p["CONTENT"]+'<img src="https://invalid.example/image.png">'))
        self.assertIn("externalImages",r["errors"])

    def test_changed_version_changes_evidence(self):
        old=self.run_case(suffix="-old")
        r=self.run_case(lambda p:p.update(CONTENT=p["CONTENT"]+"<p>نسخهٔ اصلاح‌شده</p>"))
        self.assertNotEqual(r["input_sha256"],old["input_sha256"])
        self.assertEqual(r["content_review"],"pending")


    def test_valid_minified_css(self):
        r=self.run_case(lambda p:p.update(CSS=p["CSS"]+"@media print{p{color:black}}"))
        self.assertEqual(r["errors"],[])

    def test_invalid_pdf_page(self):
        r=self.run_case(lambda p:p.update(CONTENT=p["CONTENT"].replace("page=1","page=999")))
        self.assertIn("invalid_pdf_page",r["errors"])

    def test_existing_evidence_is_preserved(self):
        self.run_case()
        with self.assertRaises(ValueError):
            self.run_case()

    def test_upstream_extraction(self):
        spec = importlib.util.spec_from_file_location("extract", "tools/extract.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        r=module.extract(self.book/"original.pdf",self.root/"draft")
        self.assertEqual(len(r["pages"]),1)
        self.assertIn("Synthetic source", (self.root/"draft/source.md").read_text())
        self.assertFalse(r["delivery_authorized"])


    def test_wrong_source_role(self):
        (self.book/"otheroriginal.pdf").write_bytes((self.book/"original.pdf").read_bytes())
        r=self.run_case(lambda p:p.update(CONTENT=p["CONTENT"].replace("original.pdf","otheroriginal.pdf")))
        self.assertIn("missing_source_pdf_link",r["errors"])

    def test_missing_image_source(self):
        r=self.run_case(lambda p:p.update(CONTENT=p["CONTENT"]+"<img>"))
        self.assertIn("externalImages",r["errors"])

    def test_print_overflow(self):
        r=self.run_case(lambda p:p.update(CSS=p["CSS"]+"@media print{body{min-width:1200px}}"))
        self.assertIn("print_horizontal_overflow",r["errors"])

    def test_hidden_print_content(self):
        r=self.run_case(lambda p:p.update(CSS=p["CSS"]+"@media print{main{display:none}}"))
        self.assertIn("print_main_hidden_or_missing",r["errors"])

if __name__ == "__main__":
    unittest.main(verbosity=2)
