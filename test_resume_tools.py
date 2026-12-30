"""Offline checks using synthetic resumes and job descriptions only."""
from io import BytesIO
import json
import unittest
from xml.etree import ElementTree
from zipfile import ZipFile

import resume_search
import resume_tools
from test_resume_search import docx, pdf


SAMPLE = {
    "name": "Alex Example",
    "title": "Data Engineer",
    "email": "alex.example@example.org",
    "phone": "+91 00000 00000",
    "location": "Example City",
    "links": "https://example.org/work?one=1&two=2",
    "summary": "Data engineer focused on quality checks for reporting pipelines.",
    "skills": "Python, Structured Query Language, PowerBI, pytest",
    "experience": "Data Engineer | Example Company | 2023 – Present\n"
                  "- Built data checks for 20 reports with Python and SQL.\n"
                  "• Reduced manual review time by 25% with automated tests.",
    "projects": "Transit dashboard\n- Created maps for local bus routes using open data.",
    "education": "BSc in Computer Science, Example University, 2022",
    "certifications": "Example Certificate",
}


class ResumeTools(unittest.TestCase):
    def test_roundtrip_word_export_and_local_checks(self):
        content = resume_tools.build_docx(SAMPLE)
        resume_search.validate_resume(content, "draft.docx")
        report = resume_tools.review(content, "draft.docx")
        self.assertEqual(report["score"], 100)
        self.assertEqual(sum(c["possible"] for c in report["checks"]), 100)
        self.assertTrue(all(c["passed"] is True and c["tip"] for c in report["checks"]))
        self.assertIn("Data Engineer", report["roles"])
        self.assertEqual(report["bullet_count"], 3)
        self.assertGreater(report["word_count"], 50)
        self.assertEqual(report["matched"], [])
        self.assertEqual(report["missing"], [])
        for key in ("name", "phone", "email", "location", "links", "summary"):
            self.assertNotIn(SAMPLE[key], json.dumps(report))

    def test_targeting_uses_aliases_whole_words_and_profile_only_when_present(self):
        profile = {"skills": ["Transit dashboard", "Other Tool", "SQL"], "roles": ["Team Lead"]}
        job = {"role": "SQL Developer", "body": "Power BI, Transit dashboard, AWS, Other Tool and JavaScript"}
        report = resume_tools.review(resume_tools.build_docx(SAMPLE), "cv.docx", job, profile)
        self.assertEqual(report["matched"], ["SQL", "Power BI", "Transit dashboard"])
        self.assertCountEqual(report["missing"], ["AWS", "Other Tool", "JavaScript"])
        self.assertNotIn("Other Tool", report["skills"])
        self.assertNotIn("Team Lead", report["roles"])
        self.assertEqual(report["score"], 100)
        unknown = resume_tools.review(docx("Example Applicant"), "cv.docx", {"body": "No known terms"})
        self.assertEqual((unknown["matched"], unknown["missing"]), ([], []))

    def test_weak_resume_has_actionable_tips_and_no_invented_content(self):
        content = resume_tools.build_docx({"name": "Example Applicant"})
        self.assertEqual(resume_search.read_text(content, "cv.docx").strip(), "Example Applicant")
        report = resume_tools.review(content, "cv.docx")
        self.assertEqual(report["score"], 0)
        self.assertTrue(all(not c["passed"] and c["points"] == 0 and c["tip"] for c in report["checks"]))

    def test_contact_dates_and_skill_lists_do_not_count_as_results(self):
        content = docx("Example Applicant\n+1 000 000 0000\nTechnical Skills: SQL\n• Python\n"
                       "Professional Experience\nExample Company 2021 - 2024\n"
                       "- Built a dashboard in 2022.\nEducation\nOther certificate")
        report = resume_tools.review(content, "cv.docx")
        checks = {c["label"]: c["passed"] for c in report["checks"]}
        self.assertEqual(report["bullet_count"], 1)
        self.assertTrue(checks["Phone"] and checks["Dates"] and checks["Skills section"])
        self.assertFalse(checks["Measurable results"] or checks["Work examples"])
        self.assertEqual(report["score"], sum(c["points"] for c in report["checks"]))

    def test_pdf_review_and_parser_limits(self):
        report = resume_tools.review(pdf("Software Engineer - Python"), "cv.pdf",
                                     {"body": "Python and SQL"})
        self.assertEqual(report["matched"], ["Python"])
        self.assertEqual(report["missing"], ["SQL"])
        with self.assertRaises(resume_search.NoSearchableText):
            resume_tools.review(pdf(), "scan.pdf")
        with self.assertRaises(ValueError):
            resume_tools.review(pdf(active=True), "active.pdf")

    def test_document_is_editable_plain_text_with_native_bullets(self):
        name = "Zoë <Résumé> & नाम"
        text = 'Example </w:t><w:instrText>LINK</w:instrText>'
        content = resume_tools.build_docx({**SAMPLE, "name": name, "summary": text})
        word = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        with ZipFile(BytesIO(content)) as archive:
            for part in archive.namelist():
                root = ElementTree.fromstring(archive.read(part))
                self.assertFalse(any(e.get("TargetMode") == "External" for e in root.iter()))
            document = ElementTree.fromstring(archive.read("word/document.xml"))
            runs = [e.text for e in document.iter(word + "t")]
            self.assertEqual(runs[0], name)
            self.assertIn(text, runs)
            self.assertIn(SAMPLE["links"], runs)
            self.assertEqual(len(list(document.iter(word + "numPr"))), 3)
            self.assertFalse(any(e.tag in {word + "instrText", word + "tbl"} for e in document.iter()))
            self.assertIn("word/numbering.xml", archive.namelist())

    def test_rejects_invalid_or_excessive_drafts(self):
        for draft in (None, {}, {"name": " \t"}, {"name": ["example"]}, {"name": "Example\x00"},
                      {"name": "Example\ud800"}, {"name": "Example", "summary": "a" * 60_001},
                      {"name": "Example", "projects": "- Text\n" * 501}):
            with self.subTest(), self.assertRaises(ValueError):
                resume_tools.build_docx(draft)


if __name__ == "__main__":
    unittest.main()
