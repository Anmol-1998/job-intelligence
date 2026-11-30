import re
from dataclasses import dataclass


# This is intentionally broader than the India/backend shortlist gate below.
# It answers a different question: does a live board have at least one role in
# the technical job universe at all? Location and exact target fit are handled
# later by triage().
_TECH_ROLE_TERMS = (
    "software", "developer", "programmer", "backend", "back-end", "full stack", "full-stack",
    "platform", "site reliability", "sre", "devops", "devsecops", "infrastructure", "cloud",
    "data engineer", "analytics engineer", "database", "api", "integration", "web developer",
    "mobile", "android", "ios", "security", "cyber", "automation", "qa", "quality assurance",
    "test engineer", "machine learning", "ml engineer", "artificial intelligence", "ai engineer",
    "embedded", "firmware", "systems engineer", "network engineer", "product engineer",
    "engineering manager", "engineering lead", "engineering director", "software architect",
    "technical architect", "tech lead", "technical lead", "technical support engineer",
)
_TECH_ROLE_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(term) for term in _TECH_ROLE_TERMS) + r")\b", re.IGNORECASE
)
_NON_TECH_ENGINEERING_RE = re.compile(
    r"\b(?:sales|field|mechanical|electrical|civil|chemical|process|industrial|construction|"
    r"environmental|geotechnical|automotive|aerospace|biomedical|facilities|maintenance)\s+engineer\b",
    re.IGNORECASE,
)
_NON_TECH_ROLE_RE = re.compile(
    r"\b(?:recruiter|recruiting|talent acquisition|human resources|hr business partner|"
    r"account executive|account manager|customer success|customer support|sales representative|"
    r"marketing|finance|accounting|legal|paralegal|nurse|nursing|teacher|driver|warehouse)\b",
    re.IGNORECASE,
)


def is_target_tech_role(title: str, description: str | None = None) -> bool:
    """Return whether a title belongs to the broad technical job universe.

    This is a high-recall board-admission gate, not a recommendation engine.
    It accepts adjacent technical roles and global/remote roles; the narrower
    target and location checks remain in ``triage``. Description is accepted
    for callers with richer records, but title-only matching avoids admitting
    a nontechnical role merely because its description mentions software.
    """
    normalized = " ".join((title or "").casefold().split())
    if not normalized or _NON_TECH_ROLE_RE.search(normalized):
        return False
    if _NON_TECH_ENGINEERING_RE.search(normalized):
        return False
    return bool(_TECH_ROLE_RE.search(normalized))


TARGET_TITLE_TERMS = ("software engineer", "software developer", "backend", "back-end", "platform engineer", "developer platform", "cloud software", "java developer", ".net developer", "c# developer", "python developer", "go developer", "golang developer", "full stack", "full-stack", "product engineer")
EXCLUDED_TITLE_TERMS = ("frontend", "front-end", "front end", "qa engineer", "test engineer", "in test", "sdet", "machine learning", "data scientist", "data engineer", "data engineering", "director", "vice president", "salesforce", "servicenow", "embedded", "firmware", "silicon", "layer-1", "layer 1", "5g", "react native", "android", "ios developer", "ai trainer", "workday development", "sap abap")
INDIA_TERMS = ("india", "bengaluru", "bangalore", "hyderabad", "pune", "mumbai", "chennai", "gurugram", "gurgaon", "noida")


@dataclass(frozen=True, slots=True)
class TriageResult:
    plausible: bool
    result_code: str
    reason: str


def triage(title: str, location: str | None) -> TriageResult:
    normalized_title, normalized_location = title.casefold(), (location or "").casefold()
    if any(term in normalized_title for term in EXCLUDED_TITLE_TERMS) or re.search(
        r"\b(?:intern|internship|staff|principal|architect|manager|head|vp)\b", normalized_title
    ):
        return TriageResult(False, "TITLE_EXCLUDED", "Title is outside current backend/platform target archetypes")
    if not any(term in normalized_title for term in TARGET_TITLE_TERMS) and not re.search(r"\bsde\s*[- ]?\s*(?:2|ii)\b", normalized_title):
        return TriageResult(False, "TITLE_NOT_PLAUSIBLE", "Title lacks a target engineering archetype")
    if not re.search(r"\b(?:" + "|".join(INDIA_TERMS) + r")\b", normalized_location):
        return TriageResult(False, "INDIA_UNVERIFIED", "Location does not explicitly establish India eligibility")
    return TriageResult(True, "PLAUSIBLE", "Cheap deterministic India/title gate passed; exact verification still required")
