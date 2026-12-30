"""Synthetic documents only. All resume processing runs offline."""
from io import BytesIO
import subprocess
import unittest
from unittest.mock import patch
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

import resume_search as resumes


def docx(text, extra=None):
    document = ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:body><w:p><w:r><w:t>' + escape(text) + '</w:t></w:r></w:p></w:body></w:document>')
    file = BytesIO()
    with ZipFile(file, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", document)
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
    return file.getvalue()


def pdf(text="", *, encrypt=False, active=False, pages=1):
    writer = PdfWriter()
    page = writer.add_blank_page(width=600, height=700)
    if text:
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})
        })
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 40 600 Td ({text}) Tj ET".encode("ascii"))
        page.replace_contents(stream)
    for _ in range(pages - 1):
        writer.add_blank_page(width=600, height=700)
    if encrypt:
        writer.encrypt("local-test")
    if active:
        writer.root_object[NameObject("/OpenAction")] = DictionaryObject({
            NameObject("/S"): NameObject("/JavaScript"),
        })
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


class ResumeReader(unittest.TestCase):
    def test_edited_docx_replaces_suggestions_and_ignores_contact(self):
        profile = {"skills": ["Example Warehouse", "Absent Skill"], "roles": ["Warehouse Lead"]}
        first = resumes.parse_resume(
            docx("Warehouse Lead · Example Warehouse · SQL · dbt · power-bi\n"
                 "python@example.org https://example.org/kafka/"), "resume.DOCX", profile)
        edited = docx("Cloud Data Engineer, Python, AWS", {"word/printerSettings/printerSettings1.bin": b"test"})
        second = resumes.parse_resume(edited, "resume.DOCX", profile)
        self.assertIn("Warehouse Lead", first["roles"])
        self.assertCountEqual(first["skills"], ["SQL", "dbt", "Power BI", "Example Warehouse"])
        self.assertEqual(set(first), {"skills", "roles", "fingerprint"})
        self.assertNotEqual(first["fingerprint"], second["fingerprint"])
        self.assertIn("Cloud Data Engineer", second["roles"])
        self.assertCountEqual(second["skills"], ["Python", "AWS"])

    def test_pdf_text_and_pages(self):
        result = resumes.parse_resume(pdf("Data Engineer - SQL / Snowflake / dbt", pages=2), "cv.pdf")
        self.assertIn("Data Engineer", result["roles"])
        self.assertCountEqual(result["skills"], ["SQL", "Snowflake", "dbt"])

    def test_scan_allowed_for_attachment_only(self):
        scan = pdf()
        resumes.validate_resume(scan, "scan.pdf")
        with self.assertRaisesRegex(ValueError, "No searchable text"):
            resumes.parse_resume(scan, "scan.pdf")

    def test_invalid_dangerous_and_oversized_files(self):
        for name, content in (
            ("fake.docx", b"%PDF-1.7"), ("bad.pdf", b"%PDF-invalid"), ("word.doc", docx("Example")),
            ("large.pdf", b"%PDF-" + b"x" * resumes.MAX_UPLOAD),
            ("encrypted.pdf", pdf(encrypt=True)), ("actions.pdf", pdf(active=True)),
            ("macro.docx", docx("Example", {"word/vbaProject.bin": b"test"})),
            ("external.docx", docx("Example", {"word/_rels/document.xml.rels":
                '<Relationships><Relationship Type="image" TargetMode="External"/></Relationships>'})),
            ("entity.docx", docx("Example", {"word/header1.xml": '<!DOCTYPE w><w/>'})),
            ("many.pdf", pdf(pages=resumes.MAX_PAGES + 1)),
            ("large.docx", docx("x" * (resumes.MAX_XML + 1))),
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                resumes.validate_resume(content, name)

    def test_limits_and_timeout(self):
        with self.assertRaisesRegex(ValueError, "limits"):
            resumes.parse_resume(docx("a" * (resumes.MAX_TEXT + 1)), "large.docx")
        with patch("resume_search.subprocess.run", side_effect=subprocess.TimeoutExpired("parser", 10)):
            with self.assertRaisesRegex(ValueError, "limits"):
                resumes.validate_resume(b"%PDF-example", "cv.pdf")

    def test_exact_multiword_and_punctuation_matches(self):
        selected = ["SQL", "Java", "Power BI", "dbt", "C++", "C#", ".NET", "AWS", "PySpark"]
        job = {"role": "C++ developer", "body": "NoSQL, JavaScript, PowerBI, dbt, C#, .NET and Amazon Web Services"}
        self.assertEqual(resumes.match_keywords(job, selected), ["C++", "Power BI", "dbt", "C#", ".NET", "AWS"])
        self.assertEqual(resumes.match_keywords(
            {"role": "Power", "body": "BI and SQLAlchemy with MySQL and powershell."}, selected), [])
        self.assertEqual(resumes.match_keywords({"company": "Snowflake", "location": "AWS"}, selected), [])


if __name__ == "__main__":
    unittest.main()
