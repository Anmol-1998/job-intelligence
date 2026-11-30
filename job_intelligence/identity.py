"""Presentation/queue identities; historical company and job rows are never merged."""
import re
from urllib.parse import urlsplit


def workday_host(url: str) -> str | None:
    host = (urlsplit(url).hostname or "").lower()
    return host if re.fullmatch(r"[a-z0-9-]+\.wd\d+\.myworkdayjobs\.com", host) else None


def board_identity(provider: str, tenant: str) -> tuple[str, str]:
    # The CXS endpoint identifies a board; locale in the public URL does not.
    return provider, tenant.split("|", 1)[0].rstrip("/") if provider == "workday" else tenant


def employer_identity(provider: str, url: str, company_key: str) -> str:
    host = workday_host(url) if provider == "workday" else None
    return f"workday:{host.split('.')[0]}" if host else company_key


def job_identity(provider: str, url: str, requisition: str, company_key: str) -> tuple[str, str, str]:
    # Exact ATS requisition only. Never collapse equal titles or strip ID suffixes.
    return employer_identity(provider, url, company_key), provider, requisition


def company_display_name(name: str, url: str) -> str:
    if name.startswith("Workday board:") and (host := workday_host(url)):
        # This is an observed tenant identifier, not an invented legal company name.
        return f"{host.split('.')[0]} (Workday employer)"
    return name
