"""
Reads the text out of a file Ron uploads (chat attachments and the CV in onboarding).

Supported: PDF (needs pypdf), DOCX, and plain-text formats (txt, md, csv, json, code files).
Errors are DocumentError with a Hebrew message to show Ron as is.
"""

import base64
import html
import io
import re
import zipfile

from engine.settings import tr

MAX_UPLOAD_BYTES = 6_000_000
TEXT_SUFFIXES = (
    ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".yaml", ".yml", ".xml", ".html", ".htm", ".log",
    ".py", ".js", ".jsx", ".ts", ".tsx", ".css", ".sql", ".sh", ".ps1", ".bat", ".c", ".h", ".cpp", ".hpp",
    ".java", ".cs", ".go", ".rs", ".php", ".rb", ".kt", ".swift", ".ini", ".toml", ".env.example",
)
ACCEPT = ".pdf,.docx," + ",".join(TEXT_SUFFIXES)


class DocumentError(Exception):
    """A problem to show Ron as is (Hebrew)."""


def decode_upload(data_b64):
    try:
        raw = base64.b64decode(data_b64 or "", validate=True)
    except (ValueError, TypeError):
        raise DocumentError(tr("הקובץ לא הגיע תקין. נסה שוב.", "The file did not arrive intact. Try again."))
    if not raw:
        raise DocumentError(tr("הקובץ ריק.", "The file is empty."))
    if len(raw) > MAX_UPLOAD_BYTES:
        raise DocumentError(tr("הקובץ גדול מ-6MB. נסה קובץ קטן יותר.", "The file is over 6MB. Try a smaller one."))
    return raw


def read_upload(name, data_b64):
    """Text of an uploaded file, tidied. Raises DocumentError."""
    text = extract_text(name, decode_upload(data_b64))
    text = text.replace("\r\n", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not text:
        raise DocumentError(tr("לא מצאתי טקסט בקובץ. אם זה PDF סרוק (תמונה), תעלה DOCX או תעתיק את הטקסט.", "No text found in the file. If it is a scanned PDF (an image), upload a DOCX or copy the text."))
    return text


def extract_text(name, raw):
    lower = (name or "").lower()
    if lower.endswith(".pdf"):
        return _pdf_text(raw)
    if lower.endswith(".docx"):
        return _docx_text(raw)
    if lower.endswith(TEXT_SUFFIXES):
        return _plain_text(raw)
    raise DocumentError(tr("אפשר להעלות PDF, DOCX, או קבצי טקסט וקוד (TXT, MD, CSV, JSON, PY, JS ועוד).", "You can upload PDF, DOCX, or text and code files (TXT, MD, CSV, JSON, PY, JS and more)."))


def _plain_text(raw):
    if b"\x00" in raw[:4000]:
        raise DocumentError(tr("זה לא נראה כמו קובץ טקסט.", "This does not look like a text file."))
    for encoding in ("utf-8-sig", "cp1255"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _docx_text(raw):
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            xml = z.read("word/document.xml").decode("utf-8", errors="replace")
    except (zipfile.BadZipFile, KeyError):
        raise DocumentError(tr("קובץ ה-DOCX לא תקין.", "The DOCX file is damaged."))
    xml = re.sub(r"</w:p>", "\n", xml)
    xml = re.sub(r"<w:tab/>", "\t", xml)
    xml = re.sub(r"</w:tc>", " | ", xml)
    return html.unescape(re.sub(r"<[^>]+>", "", xml))


def _pdf_text(raw):
    try:
        from pypdf import PdfReader
    except ImportError:
        raise DocumentError(tr("כדי לקרוא PDF צריך להתקין ספרייה אחת: python -m pip install pypdf", "Reading PDF needs one library: python -m pip install pypdf"))
    try:
        reader = PdfReader(io.BytesIO(raw))
        return "\n\n".join((page.extract_text() or "") for page in reader.pages)
    except Exception:
        raise DocumentError(tr("לא הצלחתי לקרוא את ה-PDF.", "Could not read the PDF."))
