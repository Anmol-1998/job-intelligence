"""Conservative, explainable triage for Anmol. Scores are not interview probabilities.

Incomplete evidence is a review queue, never an automatic application recommendation.
"""
import re
from datetime import datetime, timezone
from html.parser import HTMLParser

from job_intelligence.crawler.triage import triage

POLICY_VERSION = "backend-transition-2026-09-09-v1"


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(); self.parts = []; self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"): self.hidden += 1
        if tag in ("p", "li", "br", "div", "h1", "h2", "h3"): self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"): self.hidden = max(0, self.hidden - 1)
        if tag in ("p", "li", "div"): self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden: self.parts.append(data)


def plain_text(value: str) -> str:
    parser = _Text(); parser.feed(value or "")
    return "\n".join(" ".join(line.split()) for line in " ".join(parser.parts).splitlines() if line.strip())


def freshness(posted_at: datetime | None, now: datetime) -> tuple[str, int]:
    if posted_at is None: return "UNKNOWN — posting date unavailable", 0
    if posted_at.tzinfo is None: return "UNKNOWN — source timestamp lacks timezone", 0
    age = (now - posted_at).total_seconds() / 86400
    if age < 0: return "UNKNOWN — source date is in the future", 0
    if age < 1: return "UNDER_24H", 15
    if age <= 3: return "1_TO_3_DAYS", 10
    if age <= 7: return "3_TO_7_DAYS", 5
    return "OLDER_THAN_7_DAYS", -10


def assess(title: str, location: str | None, description: str, *,
           posted_at: datetime | None = None, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    cheap = triage(title, location)
    text = plain_text(description)
    lower = text.casefold()
    age, freshness_score = freshness(posted_at, now)
    result = {"policy_version": POLICY_VERSION, "verdict": "NEEDS_REVIEW", "score": 0,
        "engineering_match": "UNKNOWN", "stack_match": "UNKNOWN", "transition_value": "UNKNOWN",
        "opportunity_quality": "UNKNOWN — compensation and team evidence need review",
        "interview_probability": "Not estimated — no calibrated callback data",
        "freshness": age, "matches": [], "gaps": [], "risks": [],
        "guidance": "Review the full JD and employer before applying", "reason": cheap.reason}
    if not cheap.plausible:
        result.update(verdict="SKIP", reason=cheap.reason)
        result["gaps"].append({"severity": "HARD_BLOCKER", "learning_class": "EXPERIENCE_GAP",
            "reason": "Role family/level outside current target or India eligibility unverified"})
        return result
    if len(text) < 200:
        result["reason"] = "Full job description unavailable; title alone is insufficient"
        return result
    capabilities = {
        "APIs": r"\b(?:apis?|restful|rest|grpc)\b",
        "databases": r"\b(?:sql|postgresql|mysql|databases?|transactions?)\b",
        "backend services": r"\b(?:backend|back-end|server-side|microservices|distributed systems)\b",
        "production ownership": r"\b(?:production|debugging|on.call|reliability|observability)\b",
        "testing": r"\b(?:unit tests?|integration tests?|automated tests?|testing)\b",
    }
    result["matches"] = [name for name, pattern in capabilities.items() if re.search(pattern, lower)]
    # Only numeric requirements adjacent to years; age, graduation dates and salaries do not count.
    requirements = re.findall(r"(?:at least |minimum(?: of)? |min\.? )?(\d{1,2})(?:\s*[-–]\s*\d{1,2})?\+?\s*years?(?:\s+of)?\s+(?:relevant |professional |hands.on |industry |software development |software engineering )?experience", lower)
    minimum = max((int(n) for n in requirements), default=0)
    if minimum >= 6:
        result["gaps"].append({"severity": "SIGNIFICANT", "learning_class": "EXPERIENCE_GAP",
            "reason": f"JD states {minimum}+ years of experience; evidenced tenure is approximately 4.5+ years"})
        result["risks"].append("Experience requirement may block recruiter screening")
    stacks = [name for name, pattern in {"Java/Spring": r"\bjava\b|spring boot", "C#/.NET": r"c#|\.net\b",
        "Go": r"\bgolang\b|\bgo (?:language|programming)\b", "Python": r"\bpython\b", "PHP": r"\bphp\b"}.items() if re.search(pattern, lower)]
    result["stack_match"] = ", ".join(stacks) + " — required professional depth needs review" if stacks else "Language unspecified/flexible; confirm with JD"
    for sentence in re.split(r"[\n.;]", lower):
        if re.search(r"\b(?:must|required|minimum|at least)\b", sentence) and re.search(r"\d+\+?\s*years?", sentence) and re.search(r"\bjava\b|spring|\.net|c#|golang|\bpython\b", sentence):
            result["gaps"].append({"severity": "SIGNIFICANT", "learning_class": "EXPERIENCE_GAP",
                "reason": "Possible mandatory exact-stack tenure: " + sentence.strip()[:250]})
            result["risks"].append("Do not represent secondary stack exposure as professional tenure")
    if stacks and not result["risks"]:
        result["gaps"].append({"severity": "LEARNABLE", "learning_class": "TRANSFERABLE_LEARN_ON_JOB",
            "reason": "Validate transferable backend evidence and prepare for the employer's stack"})
    # Specialist hiring intent, not incidental mentions in a backend JD.
    if re.search(r"(?:develop|build|implement|customiz|administer)\w*\s+(?:\w+\s+){0,3}(?:salesforce|servicenow|abap|firmware|embedded systems)", lower):
        result.update(verdict="SKIP", reason="JD primarily requests specialist platform/embedded implementation")
        return result
    if len(result["matches"]) < 2:
        result["reason"] = "Insufficient evidence of backend responsibilities"
        return result
    result["engineering_match"] = "POTENTIAL_MATCH — " + ", ".join(result["matches"])
    result["transition_value"] = "POTENTIAL_BACKEND_TRANSITION"
    result["score"] = 45 + 5 * len(result["matches"]) + freshness_score
    if "lead" in title.casefold():
        result["risks"].append("Lead scope needs an ownership/level check")
    if stacks == ["PHP"]:
        result["risks"].append("PHP-heavy safety role needs evidence of a meaningful company/responsibility/pay upgrade")
    if result["risks"]:
        result["score"] -= 20
        result["reason"] = "; ".join(result["risks"])
    else:
        result.update(verdict="REVIEW_PRIORITY", reason="Backend responsibilities align; validate candidate evidence and employer quality",
            guidance="Apply promptly after confirming fit; seek a referral in parallel without waiting on fresh roles")
    return result
