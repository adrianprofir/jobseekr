"""Spotting a job that is already tracked.

An application is a likely duplicate of another one of the same account when both
link to the same posting, or name the same role at the same company. It is only
ever "likely": applying again later is legitimate, so callers ask the user to
confirm instead of refusing.
"""

import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit

from django.db.models import F

from .capture import normalize_posting_url
from .models import Application, normalize_company_name

SAME_LINK = "same posting link"
SAME_ROLE = "same company and role"

# Query parameters that say how someone got to a posting, not which posting it is.
# Anything not listed is kept, because it may be what identifies the job.
TRACKING_PARAMS = frozenset(
    {
        # Ad and e-mail click identifiers.
        "_ga", "_gl", "_hsenc", "_hsmi", "dclid", "fbclid", "gclid", "gclsrc", "igshid",
        "li_fat_id", "mc_cid", "mc_eid", "mkt_tok", "msclkid", "ttclid", "twclid", "yclid",
        # LinkedIn.
        "ebp", "lipi", "refid", "trackingid", "trk", "trkcampaign", "trkinfo",
        # Where the applicant came from, on company career pages.
        "gh_src", "lever-origin", "lever-source", "source", "src",
    }
)  # fmt: skip


def posting_key(url):
    """What two links to the same posting have in common. For comparing only.

    Ignores the scheme, "www.", a trailing slash, the fragment, tracking
    parameters and the order of the remaining ones.
    """
    url = url.strip()
    if not url:
        return ""
    try:
        # Also turns a job board's search page link into the posting's own address.
        parts = urlsplit(normalize_posting_url(url))
        host = (parts.hostname or "").rstrip(".").removeprefix("www.")
        port = parts.port
    except ValueError:
        return url
    if port not in (None, 80, 443):
        host = f"{host}:{port}"
    path = parts.path.rstrip("/")
    if (host == "linkedin.com" or host.endswith(".linkedin.com")) and path.startswith(
        "/jobs/view/"
    ):
        # Country sites and the title in the address do not change the job number.
        job_id = path.removeprefix("/jobs/view/").rsplit("-", 1)[-1]
        if job_id.isdigit():
            return f"linkedin.com/jobs/view/{job_id}"
    query = urlencode(
        sorted(
            (name, value)
            for name, value in parse_qsl(parts.query, keep_blank_values=True)
            if not name.lower().startswith("utm_") and name.lower() not in TRACKING_PARAMS
        )
    )
    key = f"{host}{path}?{query}" if query else f"{host}{path}"
    # Some career sites route on the fragment (#/jobs/12): that one names the job.
    if parts.fragment.startswith(("/", "!")):
        key += f"#{parts.fragment}"
    return key


def title_key(title):
    """A role title without differences in case, spacing and punctuation.

    "#" and "+" stay, so that C, C# and C++ remain different jobs.
    """
    return "".join(
        char
        for char in unicodedata.normalize("NFKC", title).casefold()
        if char.isalnum() or char in "#+" or unicodedata.category(char).startswith("M")
    )


def find_duplicates(owner, *, url="", company="", role="", exclude_pk=None):
    """The owner's applications that look like the same job, newest first.

    Each one has a `duplicate_reason` saying what matched.
    """
    owned = Application.objects.filter(owner=owner).exclude(pk=exclude_pk)
    reasons = {}
    if wanted := posting_key(url):
        for pk, other in owned.exclude(posting_url="").values_list("pk", "posting_url"):
            if posting_key(other) == wanted:
                reasons[pk] = [SAME_LINK]
    company = normalize_company_name(company)
    if company and (wanted := title_key(role)):
        at_company = owned.filter(company__name__iexact=company)
        for pk, other in at_company.values_list("pk", "role_title"):
            if title_key(other) == wanted:
                reasons.setdefault(pk, []).append(SAME_ROLE)
    if not reasons:
        return []
    matches = list(
        owned.filter(pk__in=reasons)
        .select_related("company")
        .order_by(F("date_applied").desc(nulls_last=True), "-created_at")
    )
    for application in matches:
        application.duplicate_reason = " and ".join(reasons[application.pk])
    return matches
