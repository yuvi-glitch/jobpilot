"""Bounded local resume extraction and exact keyword matching for Jobpilot."""
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import re
import subprocess
import sys
from threading import BoundedSemaphore
import unicodedata
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

MAX_UPLOAD = 10_000_000
MAX_XML = 4_000_000
MAX_TEXT = 150_000
MAX_PAGES = 25
PARSER_SLOTS = BoundedSemaphore(2)
INVALID = "Choose a readable, unencrypted PDF or DOCX without macros, scripts or attachments."
COMPLEX = "This document exceeds the resume parser's limits. Export a simpler PDF or DOCX."


class NoSearchableText(ValueError):
    """Valid attachment for an application, with no text available for search."""

# Only return terms from a known vocabulary or the user's local search profile.
# Free-form PDF content, metadata and contact lines never become search terms.
ROLES = (
    "Data Engineer", "Analytics Engineer", "Snowflake Developer", "Snowflake Data Engineer",
    "dbt Developer", "Cloud Data Engineer", "ETL Developer", "SQL Developer", "BI Engineer",
    "Data Analyst", "Business Intelligence Developer", "Data Architect", "Data Scientist",
    "Data Platform Engineer", "Data Warehouse Engineer", "ETL Engineer", "Data Modeler",
    "Azure Data Engineer", "AWS Data Engineer", "GCP Data Engineer", "Power BI Developer",
    "Tableau Developer", "Business Intelligence Analyst", "Database Administrator",
    "Machine Learning Engineer", "AI Engineer", "MLOps Engineer", "DevOps Engineer",
    "Software Engineer", "Software Developer", "Backend Developer", "Frontend Developer",
    "Full Stack Developer", "Full Stack Engineer", "Backend Engineer", "Frontend Engineer",
    "QA Engineer", "Cloud Engineer", "Solutions Architect", "Site Reliability Engineer",
    "Platform Engineer", "Network Engineer", "Security Analyst", "Cybersecurity Analyst",
    "Business Analyst", "Product Analyst", "Project Manager", "Program Manager",
    "Product Manager", "Scrum Master", "Accountant", "Financial Analyst", "Consultant",
    "Marketing Manager", "Digital Marketer", "Performance Marketer", "SEO Specialist",
    "Operations Analyst", "Operations Manager", "Sales Executive", "Customer Support",
    "Technical Support", "UX Designer", "UI Designer", "Graphic Designer", "Recruiter",
)
SKILLS = (
    "SQL", "Snowflake", "dbt", "Python", "AWS", "GCP", "Tableau", "Power BI", "SAS", "ETL",
    "ELT", "data warehousing", "dimensional modeling", "Pandas", "NumPy", "Excel",
    "Airflow", "Spark", "PySpark", "Databricks", "BigQuery", "Redshift", "Kafka",
    "Flink", "Hadoop", "Hive", "Fivetran", "Informatica", "Talend", "DataStage",
    "Looker", "Qlik", "SSIS", "SSRS", "SSAS", "DAX", "Power Query", "data modeling",
    "data governance", "data quality", "data pipelines", "data lakes", "Delta Lake",
    "Iceberg", "Parquet", "Snowpipe", "Snowpark", "SnowSQL", "SnowPro Core", "dbt Cloud",
    "dbt Core", "Streamlit", "Azure", "Azure Data Factory", "Synapse", "Microsoft Fabric",
    "S3", "Glue", "Athena", "Lambda", "DynamoDB", "Kinesis", "EMR", "Dataflow", "Pub/Sub",
    "Cloud Composer", "Cloud Storage", "Google Cloud Associate Cloud Engineer",
    "PostgreSQL", "MySQL", "SQL Server", "Oracle", "PL/SQL", "T-SQL", "MongoDB", "Redis",
    "NoSQL", "Elasticsearch", "SQLite", "Teradata", "Cassandra", "Linux", "Shell scripting",
    "Bash", "PowerShell", "Git", "GitHub", "GitLab", "CI/CD", "Docker", "Kubernetes",
    "Jenkins", "Terraform", "Ansible", "Java", "JavaScript", "TypeScript", "C#", "C++",
    ".NET", "Scala", "Golang", "Rust", "PHP", "Ruby", "Kotlin", "React", "Angular", "Vue",
    "Node.js", "Spring Boot", "Django", "FastAPI", "REST API", "GraphQL", "HTML", "CSS",
    "Selenium", "Playwright", "Cypress", "JUnit", "pytest", "Postman", "machine learning",
    "deep learning", "NLP", "LLM", "TensorFlow", "PyTorch", "scikit-learn", "Generative AI",
    "Jira", "Agile", "Scrum", "Figma", "Salesforce", "SAP", "Google Analytics", "Google Ads",
    "SEO", "PPC", "HubSpot", "financial modeling", "accounting", "project management",
)
ALIASES = {
    "Power BI": ("PowerBI",),
    "AWS": ("Amazon Web Services",),
    "GCP": ("Google Cloud Platform", "Google Cloud"),
    "data warehousing": ("data warehouse", "data warehouses"),
    "data modeling": ("data modelling",),
    "dimensional modeling": ("dimensional modelling",),
    "financial modeling": ("financial modelling",),
    "data pipelines": ("data pipeline",),
    "data lakes": ("data lake",),
    "SQL": ("Structured Query Language",),
    "SQL Server": ("MSSQL",),
    "Spark": ("Apache Spark",),
    "PostgreSQL": ("Postgres",),
    "Azure Data Factory": ("ADF",),
    "Kubernetes": ("K8s",),
    "Golang": ("Go language",),
    "Node.js": ("NodeJS",),
    "React": ("ReactJS",),
    "Vue": ("VueJS",),
    ".NET": ("dotnet",),
    "REST API": ("REST APIs", "RESTful API", "RESTful APIs"),
    "NLP": ("Natural language processing",),
    "LLM": ("LLMs", "large language model", "large language models"),
    "Data Engineer": ("data engineering",),
    "BI Engineer": ("business intelligence engineer",),
    "Business Intelligence Developer": ("BI Developer",),
    "Business Intelligence Analyst": ("BI Analyst",),
    "Data Modeler": ("Data Modeller",),
    "Machine Learning Engineer": ("ML Engineer",),
    "Frontend Developer": ("Front End Developer",),
    "Backend Developer": ("Back End Developer",),
    "Full Stack Developer": ("Fullstack Developer",),
    "Full Stack Engineer": ("Fullstack Engineer",),
}
CONTACT = re.compile(r"(?<!\S)(?:\S+@\S+|(?:https?://|www\.)\S+)", re.I)


def _words(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    if ".net" in text:
        text = re.sub(r"(?<!\w)\.net\b", "dotnet", text)
    return " ".join(re.findall(r"\w+(?:\+\+|#)?", text.replace("_", " ")))


VARIANTS = {}
for canonical, names in ALIASES.items():
    variants = tuple(dict.fromkeys(_words(name) for name in (canonical, *names)))
    for key in variants:
        VARIANTS[key] = variants


@lru_cache(maxsize=512)
def _phrases(keyword):
    name = _words(keyword)
    return tuple(f" {phrase} " for phrase in VARIANTS.get(name, (name,)) if phrase)


def _matches(text, keywords):
    if "@" in text or "://" in text or "www." in text.casefold():
        text = CONTACT.sub(" ", text)
    haystack = f" {_words(text)} "
    found = {}
    for keyword in keywords:
        phrases = _phrases(keyword)
        if phrases not in found and any(phrase in haystack for phrase in phrases):
            found[phrases] = keyword
    return list(found.values())


def match_keywords(job, selected_skills):
    """Match whole terms and contiguous phrases in a job's title or description."""
    if not selected_skills:
        return []
    # Match separately so title and body fragments cannot form an accidental phrase.
    title = _matches(job.get("role") or "", selected_skills)
    body = _matches(job.get("body") or "", selected_skills)
    return list(dict.fromkeys([*title, *body]))


def _extract_docx(content, want_text):
    from defusedxml.ElementTree import fromstring

    with ZipFile(BytesIO(content)) as archive:
        parts = archive.infolist()
        if len(parts) > 512 or sum(part.file_size for part in parts) > 30_000_000:
            raise ValueError(COMPLEX)
        seen = set()
        chunks = []
        total = 0
        for part in parts:
            name = part.filename.casefold()
            if (name in seen or name.startswith("/") or ".." in name.split("/") or "\\" in name
                    or part.flag_bits & 1 or part.compress_type not in {ZIP_STORED, ZIP_DEFLATED}
                    or name.endswith((".exe", ".vbs", ".js", ".dll"))
                    or name.endswith(".bin") and not re.fullmatch(r"word/printersettings/printersettings\d+\.bin", name)
                    or name.startswith(("word/embeddings/", "word/activex/"))):
                raise ValueError(INVALID)
            seen.add(name)
            if not name.endswith((".rels", ".xml")):
                continue
            if part.file_size > MAX_XML or total + part.file_size > 2 * MAX_XML:
                raise ValueError(COMPLEX)
            data = archive.read(part)
            total += len(data)
            root = fromstring(data, forbid_dtd=True)
            if name.endswith(".rels"):
                for rel in root:
                    if (rel.get("TargetMode", "").casefold() == "external"
                            and not rel.get("Type", "").endswith("/hyperlink")):
                        raise ValueError(INVALID)
            elif name == "[content_types].xml":
                if any("macroenabled" in node.get("ContentType", "").casefold() for node in root):
                    raise ValueError(INVALID)
            elif re.fullmatch(r"word/(?:document|header\d+|footer\d+)\.xml", name):
                if name == "word/document.xml" and not root.tag.endswith("}document"):
                    raise ValueError(INVALID)
                if want_text:
                    for element in root.iter():
                        tag = element.tag.rsplit("}", 1)[-1]
                        if tag == "t" and element.text:
                            chunks.append(element.text)
                        elif tag in {"p", "br", "cr"}:
                            chunks.append("\n")
                        elif tag == "numPr":
                            chunks.append("• ")
                        elif tag == "tab":
                            chunks.append(" ")
        if "word/document.xml" not in seen:
            raise ValueError(INVALID)
        return "".join(chunks)


def _validate_pdf_catalog(catalog):
    """Check reachable objects including compressed actions and file attachments."""
    from pypdf.generic import IndirectObject

    forbidden = {"/JS", "/JavaScript", "/Launch", "/EmbeddedFiles", "/EmbeddedFile",
                 "/RichMedia", "/SubmitForm", "/ImportData", "/GoToR", "/XFA", "/AA"}
    pending = [catalog]
    seen = set()
    for _ in range(120_000):
        if not pending:
            return
        obj = pending.pop()
        if isinstance(obj, IndirectObject):
            if obj in seen:
                continue
            seen.add(obj)
            obj = obj.get_object()
        if isinstance(obj, dict):
            if forbidden.intersection(obj):
                raise ValueError(INVALID)
            pending.extend(obj.values())
        elif isinstance(obj, list):
            pending.extend(obj)
        elif isinstance(obj, str) and obj in forbidden:
            raise ValueError(INVALID)
    raise ValueError(COMPLEX)


def _extract_pdf(content, want_text):
    from pypdf import PdfReader, apply_configuration

    with apply_configuration(
        maximum_declared_stream_length=MAX_UPLOAD,
        array_based_stream_maximum_output_length=MAX_UPLOAD,
        zlib_maximum_output_length=MAX_UPLOAD,
        stream_decoding_work_maximum_length=30_000_000,
        page_tree_maximum_entries=200,
        xform_maximum_invocations_per_extraction=500,
    ):
        reader = PdfReader(BytesIO(content), xref_stream_maximum_entries=50_000,
                           xref_rebuild_maximum_entries=50_000)
        if reader.is_encrypted or not reader.pages:
            raise ValueError(INVALID)
        if len(reader.pages) > MAX_PAGES:
            raise ValueError(COMPLEX)
        _validate_pdf_catalog(reader.root_object)
        if not want_text:
            return ""
        chunks = []
        total = 0
        for page in reader.pages:
            stream = page.get_contents()
            if stream is None:
                continue
            total += len(stream.get_data())
            if total > 8_000_000:
                raise ValueError(COMPLEX)
            text = page.extract_text()
            if len(text) > MAX_TEXT:
                raise ValueError(COMPLEX)
            chunks.append(text)
        return "\n".join(chunks)


def _worker(extension, want_text):
    """Use pipes only. Never write document text, parser warnings or tracebacks to disk."""
    content = sys.stdin.buffer.read(MAX_UPLOAD + 1)
    try:
        extract = _extract_pdf if extension == ".pdf" else _extract_docx
        text = extract(content, want_text)
        if len(text) > MAX_TEXT:
            return 2
        sys.stdout.buffer.write(text.encode("utf-8", errors="replace"))
        return 0
    except Exception as exc:
        return 2 if str(exc) == COMPLEX else 1


def _read(content, filename, *, want_text):
    if len(content) > MAX_UPLOAD:
        raise ValueError("Resume must be at most 10 MB.")
    extension = Path(filename).suffix.casefold()
    signature = {".pdf": b"%PDF-", ".docx": b"PK\x03\x04"}.get(extension)
    if not signature or not content.startswith(signature):
        raise ValueError(INVALID)
    if not PARSER_SLOTS.acquire(blocking=False):
        raise ValueError("Another resume is being read. Try again shortly.")
    try:
        # A time-limited child keeps parser failures out of the web server. Its
        # command line contains no user paths, document text or profile data.
        result = subprocess.run(
            [sys.executable, "-I", "-B", str(Path(__file__).resolve()), extension,
             "extract" if want_text else "validate"],
            input=content, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP") if key in os.environ},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=10,
        )
    except subprocess.TimeoutExpired:
        raise ValueError(COMPLEX) from None
    except OSError:
        raise ValueError("The local resume reader could not start.") from None
    finally:
        PARSER_SLOTS.release()
    if result.returncode != 0:
        raise ValueError(COMPLEX if result.returncode == 2 else INVALID)
    return result.stdout.decode("utf-8")


def validate_resume(content: bytes, filename: str) -> None:
    """Validate application attachments, including scans with no searchable text."""
    _read(content, filename, want_text=False)


def read_text(content: bytes, filename: str) -> str:
    """Extract searchable text for local analysis only. Contains private contact details."""
    text = _read(content, filename, want_text=True)
    if not any(char.isalpha() for char in text):
        raise NoSearchableText("No searchable text found. Export a text PDF or DOCX, or run OCR on the scan.")
    return text


def parse_resume(content: bytes, filename: str, profile: dict | None = None) -> dict:
    """Extract local search suggestions. Return no document text or contact fields."""
    text = read_text(content, filename)
    profile = profile or {}
    titles = _matches(text, (*ROLES, *profile.get("roles", [])))
    skills = _matches(text, (*SKILLS, *profile.get("skills", []), *profile.get("certifications", [])))
    return {"roles": titles, "skills": skills, "fingerprint": sha256(content).hexdigest()}


if __name__ == "__main__":
    raise SystemExit(_worker(sys.argv[1], sys.argv[2] == "extract"))
