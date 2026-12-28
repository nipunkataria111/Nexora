"""C#-compatible skill contract rules (pure). Ported from C# SkillController / FileConfigCatalog; C# is the source of truth.

Python stores skills with UUID ids; the C# id is ``skill-{guid:N}``, i.e. ``"skill-" + uuid.hex``, so the mapping is lossless.
"""

import hashlib
import uuid
from datetime import UTC, datetime

ALLOWED_DOCUMENT_EXTENSIONS = (".md", ".py", ".json", ".txt", ".zip")
CSHARP_STATUSES = ("Active", "Draft", "Inactive")
ID_PREFIX = "skill-"

# C# message strings (verbatim)
MSG_STATUS = "Status must be Active, Draft, or Inactive."
MSG_DOCUMENTS = "Documents must be non-empty .md, .py, .json, .txt, or .zip files."
# Python additions (Body is optional here; C# requires it): used only when Body is omitted and the body comes from a document.
MSG_MARKDOWN_AMBIGUOUS = "Body was not sent and several .md documents were uploaded: send Body, or name one document SKILL.md."
MSG_MARKDOWN_ENCODING = "The Markdown document used as Body must be UTF-8 text."
SKILL_MARKDOWN_NAME = "skill.md"


def pick_markdown_document(file_names: list[str]) -> int | None:
    """Index of the uploaded document whose content becomes Body when Body is omitted.

    The only .md file; or, among several, the one named SKILL.md (any case). None = no .md file.
    Raises ValueError when several .md files are sent and exactly one SKILL.md cannot be identified.
    """
    leaves = [n.replace("\\", "/").rsplit("/", 1)[-1].lower() for n in file_names]
    md = [i for i, leaf in enumerate(leaves) if leaf.endswith(".md")]
    if len(md) <= 1:
        return md[0] if md else None
    named = [i for i in md if leaves[i] == SKILL_MARKDOWN_NAME]
    if len(named) != 1:
        raise ValueError("ambiguous markdown document")
    return named[0]


def to_csharp_id(skill_id: uuid.UUID) -> str:
    return f"{ID_PREFIX}{skill_id.hex}"


def parse_skill_ref(value: str | uuid.UUID) -> uuid.UUID:
    """Accept a Python UUID or the C# form ``skill-<32 hex>``."""
    if isinstance(value, uuid.UUID):
        return value
    s = str(value).strip()
    if s.lower().startswith(ID_PREFIX) and len(s) == len(ID_PREFIX) + 32:
        return uuid.UUID(hex=s[len(ID_PREFIX) :])
    return uuid.UUID(s)


def normalize_body(body: str) -> str:
    """C# ToDto: Body.Replace("\\r\\n", "\\n").Trim()."""
    return body.replace("\r\n", "\n").strip(_CS_WHITESPACE)


def body_hash(normalized_body: str) -> str:
    """C# SHA256(UTF8(body)) as lowercase hex."""
    return hashlib.sha256(normalized_body.encode("utf-8")).hexdigest()


def is_allowed_document(file_name: str) -> bool:
    """C# Path.GetExtension(name) in the allow-list, case-insensitively."""
    leaf = file_name.replace("\\", "/").rsplit("/", 1)[-1]
    dot = leaf.rfind(".")
    return dot > -1 and leaf[dot:].lower() in ALLOWED_DOCUMENT_EXTENSIONS


def resolve_name(name: str | None, skill_id: str, body: str) -> str:
    """C# ResolveSkillName: explicit name, else a `name:` line in the body, else the id."""
    if name is not None and name.strip(_CS_WHITESPACE):
        return name.strip(_CS_WHITESPACE)
    for line in body.split("\n"):
        value = line.strip(_CS_WHITESPACE)
        if not value.lower().startswith("name:"):
            continue
        parsed = value[5:].strip(_CS_WHITESPACE).strip("\"'")
        return parsed if parsed.strip(_CS_WHITESPACE) else skill_id
    return skill_id


def to_csharp_status(status: str) -> str:
    return status[:1].upper() + status[1:]


def format_datetimeoffset(value: datetime) -> str:
    """System.Text.Json DateTimeOffset format: ISO 8601, trailing fractional zeros trimmed, explicit +00:00 offset."""
    v = value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)
    frac = f".{v.microsecond:06d}".rstrip("0") if v.microsecond else ""
    return f"{v:%Y-%m-%dT%H:%M:%S}{frac}+00:00"


def parse_csharp_bool(raw: str) -> bool | None:
    """bool.TryParse: 'true'/'false', case-insensitive, surrounding whitespace ignored. None = invalid."""
    v = raw.strip(_CS_WHITESPACE + "\x00").lower()
    return True if v == "true" else False if v == "false" else None


# .NET string.Trim() / IsNullOrWhiteSpace use Unicode White_Space; str.isspace() is the closest Python equivalent.
_CS_WHITESPACE = "".join(chr(c) for c in range(0x3000 + 1) if chr(c).isspace())
