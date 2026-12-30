"""Local resume checks and editable, single-column Word export. No network or storage."""
from io import BytesIO
import re
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

import resume_search


_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]{1,64}@[\w.-]{1,180}\.[a-zA-Z]{2,24}\b")
_PHONE = re.compile(r"(?<!\w)\+?\(?\d(?:[ ().-]{0,3}\d){8,14}(?!\w)")
_BULLET = re.compile(r"^(?:[•◦▪●‣·\uf0b7] *|[-*–—] +|\d{1,2}[.)] +)(.+)")
_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
_METRIC = re.compile(
    r"(?:[$₹€£]\s*\d|\b\d[\d,.]*\s*(?:%|(?:x|k|m|ms|seconds?|minutes?|hours?|days?|"
    r"weeks?|months?|users?|clients?|people|customers?|teams?|reports?|requests?|"
    r"records?|rows?|files?|pipelines?|datasets?|projects?|transactions?|sites?|"
    r"dashboards?|jobs?|services?|crores?|lakhs?|GB|TB|USD|INR)\b))", re.I)
_ACTIONS = frozenset("""
    build built create created develop developed lead led manage managed deliver delivered
    improve improved reduce reduced cut increase increased save saved automate automated
    launch launched design designed implement implemented collaborate collaborated deploy deployed
    migrate migrated optimise optimised optimize optimized analyse analysed analyze analyzed
    train trained maintain maintained coordinate coordinated support supported resolve resolved
    write wrote test tested sell sold grow grew drive drove own owned process processed
    mentor mentored publish published research researched organize organized organise organised
""".split())
_HEADINGS = {
    "summary": {"summary", "profile", "professional profile", "professional summary",
                "career summary", "career objective", "objective", "about me"},
    "skills": {"skills", "technical skills", "key skills", "skills and tools", "technologies",
               "core competencies", "technical expertise", "skills and certifications"},
    "work": {"experience", "professional experience", "work experience",
             "relevant experience", "employment history", "work history", "internships",
             "projects", "personal projects", "academic projects", "selected projects",
             "key projects", "project experience", "volunteer experience"},
    "education": {"education", "qualifications", "academic background", "academic qualifications",
                  "education and certifications", "education and training", "academics"},
    "other": {"certifications", "awards", "languages", "interests", "references", "publications"},
}
_SECTION = {label: section for section, labels in _HEADINGS.items() for label in labels}


def _sections(lines):
    sections = {"intro": []}
    current = "intro"
    for line in lines:
        prefix, _, tail = line.partition(":")
        heading = _SECTION.get(prefix.strip().casefold().replace("&", "and"))
        if heading:
            current = heading
            sections.setdefault(current, [])
            line = tail.strip()
        if line:
            sections[current].append(line)
    return sections


def review(content: bytes, filename: str, job: dict | None = None, profile: dict | None = None) -> dict:
    """Score visible, English-language cues. Job keywords are a separate comparison."""
    text = resume_search.read_text(content, filename)
    profile = profile or {}
    roles = (*resume_search.ROLES, *profile.get("roles", []))
    vocabulary = (*resume_search.SKILLS, *profile.get("skills", []), *profile.get("certifications", []))
    document = {"body": text}
    titles = resume_search.match_keywords(document, roles)
    skills = resume_search.match_keywords(document, vocabulary)
    job_skills = resume_search.match_keywords(job or {}, vocabulary)

    lines = [" ".join(line.split()) for line in text.splitlines() if line.strip()]
    sections = _sections(lines)
    work = sections.get("work", [])
    examples = [m[1] for line in work if (m := _BULLET.match(line))]
    intro = "\n".join(sections["intro"][:10])
    checks = []

    def check(label, passed, points, success, tip):
        checks.append({"label": label, "passed": bool(passed), "points": points if passed else 0,
                       "possible": points, "tip": success if passed else tip})

    check("Email", _EMAIL.search(text), 10, "An email address is readable.",
          "Include a professional email address as plain text.")
    check("Phone", _PHONE.search(intro), 5, "A phone number appears near the top.",
          "If you want phone contact, add your number with the country code near your name.")
    check("Professional focus", sections.get("summary") or resume_search.match_keywords({"body": intro}, roles),
          10, "A role or summary is visible.",
          "Add a short Summary describing the role you want and what you bring to it.")
    check("Skills section", sections.get("skills"), 10, "A labeled skills section has content.",
          "Add a Skills heading and list tools or techniques you have used.")
    check("Experience or projects", work, 15, "Experience or project details are readable.",
          "Add an Experience or Projects heading and describe your contributions.")
    check("Dates", any(_YEAR.search(line) for line in work), 10, "A year appears in your work or projects.",
          "Include dates for each role or project so the timeline is clear.")
    check("Education", sections.get("education"), 10, "An education section has content.",
          "If applicable, list your degree, institution or training under Education.")
    check("Work examples", len(examples) >= 2, 10, "At least two work or project bullets are visible.",
          "Use two or more short bullets under Experience or Projects to show what you did.")
    check("Action verbs", any(s.partition(" ")[0].casefold() in _ACTIONS for s in examples), 10,
          "At least one bullet starts with a recognized action verb.",
          "Start a work or project bullet with a specific action such as Built, Led or Improved.")
    check("Measurable results", any(_METRIC.search(s) for s in examples), 10,
          "A work or project bullet includes a quantity with a unit.",
          "If you can verify it, show scale or impact in a bullet, such as users served or hours saved.")

    return {
        "score": sum(c["points"] for c in checks), "checks": checks,
        "roles": titles, "skills": skills,
        "matched": [s for s in job_skills if s in skills],
        "missing": [s for s in job_skills if s not in skills],
        "word_count": len(re.findall(r"\b\w+", text)), "bullet_count": len(examples),
    }


# A minimal, self-contained Office Open XML package. Only text runs contain draft data.
_WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PACKAGE = "http://schemas.openxmlformats.org/package/2006"
_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml"
_CONTENT_TYPES = f"""<Types xmlns="{_PACKAGE}/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="{_MIME}.document.main+xml"/>
<Override PartName="/word/styles.xml" ContentType="{_MIME}.styles+xml"/>
<Override PartName="/word/numbering.xml" ContentType="{_MIME}.numbering+xml"/>
</Types>"""
_ROOT_RELS = f"""<Relationships xmlns="{_PACKAGE}/relationships">
<Relationship Id="rId1" Type="{_REL}/officeDocument" Target="word/document.xml"/>
</Relationships>"""
_DOC_RELS = f"""<Relationships xmlns="{_PACKAGE}/relationships">
<Relationship Id="rId1" Type="{_REL}/styles" Target="styles.xml"/>
<Relationship Id="rId2" Type="{_REL}/numbering" Target="numbering.xml"/>
</Relationships>"""
_STYLES = f"""<w:styles xmlns:w="{_WORD}">
<w:style w:type="paragraph" w:default="1" w:styleId="Normal">
 <w:name w:val="Normal"/>
 <w:pPr><w:widowControl/><w:spacing w:after="65" w:line="270" w:lineRule="auto"/></w:pPr>
 <w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri"/><w:color w:val="202C37"/><w:sz w:val="22"/></w:rPr>
</w:style>
<w:style w:type="paragraph" w:styleId="Title">
 <w:name w:val="Title"/><w:basedOn w:val="Normal"/>
 <w:pPr><w:keepNext/><w:spacing w:after="40"/></w:pPr>
 <w:rPr><w:b/><w:color w:val="000000"/><w:sz w:val="46"/></w:rPr>
</w:style>
<w:style w:type="paragraph" w:styleId="Subtitle">
 <w:name w:val="Subtitle"/><w:basedOn w:val="Normal"/>
 <w:pPr><w:keepNext/></w:pPr><w:rPr><w:color w:val="16536B"/><w:sz w:val="27"/></w:rPr>
</w:style>
<w:style w:type="paragraph" w:styleId="Contact">
 <w:name w:val="Contact"/><w:basedOn w:val="Normal"/>
 <w:pPr><w:spacing w:after="30"/></w:pPr><w:rPr><w:sz w:val="20"/></w:rPr>
</w:style>
<w:style w:type="paragraph" w:styleId="Heading1">
 <w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/>
 <w:pPr><w:keepNext/><w:keepLines/><w:spacing w:before="190" w:after="70"/><w:outlineLvl w:val="0"/></w:pPr>
 <w:rPr><w:b/><w:color w:val="16536B"/><w:sz w:val="26"/></w:rPr>
</w:style>
<w:style w:type="paragraph" w:styleId="Heading2">
 <w:name w:val="heading 2"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/>
 <w:pPr><w:keepNext/><w:keepLines/><w:spacing w:before="70"/><w:outlineLvl w:val="1"/></w:pPr>
 <w:rPr><w:b/></w:rPr>
</w:style>
</w:styles>"""
_NUMBERING = f"""<w:numbering xmlns:w="{_WORD}">
<w:abstractNum w:abstractNumId="0"><w:multiLevelType w:val="singleLevel"/>
 <w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="bullet"/><w:lvlText w:val="•"/><w:lvlJc w:val="left"/>
 <w:pPr><w:tabs><w:tab w:val="num" w:pos="340"/></w:tabs><w:ind w:left="340" w:hanging="310"/></w:pPr>
 <w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial"/></w:rPr></w:lvl>
</w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>
</w:numbering>"""
_FIELDS = ("summary", "skills", "experience", "projects", "education", "certifications")
_BAD_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def build_docx(draft: dict) -> bytes:
    """Format only the applicant's own plain text. No personal metadata or active links."""
    if not isinstance(draft, dict):
        raise ValueError("Enter a resume draft.")
    fields = {}
    total = 0
    for field in ("name", "title", "email", "phone", "location", "links", *_FIELDS):
        value = draft.get(field, "")
        if not isinstance(value, str) or _BAD_XML.search(value):
            raise ValueError(f"Use plain text in {field}.")
        total += len(value)
        if total > 60_000 or (field not in _FIELDS and len(value) > 1_000):
            raise ValueError("Shorten your contact fields or resume text before downloading.")
        fields[field] = [" ".join(line.split()) for line in value.splitlines() if line.strip()]
    if not fields["name"]:
        raise ValueError("Add your name before downloading the resume.")
    if sum(map(len, fields.values())) > 500:
        raise ValueError("Use at most 500 lines in the resume.")

    paragraphs = []

    def paragraph(text, style="Normal", bullet=False):
        if not text:
            return
        num = '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>' if bullet else ""
        paragraphs.append(f'<w:p><w:pPr><w:pStyle w:val="{style}"/>{num}</w:pPr>'
                          f'<w:r><w:t>{escape(text)}</w:t></w:r></w:p>')

    paragraph(" ".join(fields["name"]), "Title")
    paragraph(" ".join(fields["title"]), "Subtitle")
    contact = [" ".join(fields[key]) for key in ("email", "phone", "location") if fields[key]]
    paragraph("   |   ".join(contact), "Contact")
    for link in fields["links"]:
        paragraph(link, "Contact")
    for key in _FIELDS:
        lines = fields[key]
        if not lines:
            continue
        paragraph(key.title(), "Heading1")
        for index, line in enumerate(lines):
            bullet = _BULLET.match(line)
            if bullet:
                paragraph(bullet[1], bullet=True)
            elif (key in {"experience", "projects"} and index + 1 < len(lines)
                  and _BULLET.match(lines[index + 1])):
                paragraph(line, "Heading2")
            else:
                paragraph(line)

    document = f"""<w:document xmlns:w="{_WORD}"><w:body>{''.join(paragraphs)}
<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>
<w:pgMar w:top="960" w:right="1080" w:bottom="960" w:left="1080"
 w:header="480" w:footer="480" w:gutter="0"/></w:sectPr>
</w:body></w:document>"""
    output = BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", _CONTENT_TYPES)
        archive.writestr("_rels/.rels", _ROOT_RELS)
        archive.writestr("word/_rels/document.xml.rels", _DOC_RELS)
        archive.writestr("word/styles.xml", _STYLES)
        archive.writestr("word/numbering.xml", _NUMBERING)
        archive.writestr("word/document.xml", document)
    return output.getvalue()
