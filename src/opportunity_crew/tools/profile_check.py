"""ProfileCheckTool: public signals about a recruiter, from search results only.

The system never opens a LinkedIn or Instagram page and never logs in: it reads the title and
snippet a search engine shows. Checks are signals, not proof, so the strongest answer is
"checked" and a person still reviews before reaching out.

Also holds the rule-based reading of a search result, used when no agent runs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from opportunity_crew.models.config import SearchProfile
from opportunity_crew.models.discovery import QuotedValue
from opportunity_crew.models.posting import Evidence
from opportunity_crew.models.recruiter import (
    RecruiterChecks,
    RecruiterHit,
    RecruiterReading,
    RecruiterStatus,
)
from opportunity_crew.tools.evidence import INJECTION
from opportunity_crew.tools.firecrawl import Firecrawl
from opportunity_crew.utils.text import phrase_in, sentences, term_pattern

ORG_SEARCH_RESULTS = 10
RULES_CANNOT_READ = "rules read only LinkedIn and Instagram result titles; an agent reads others"

# Search result hosts that are not an organisation's own website.
NOT_OWN_SITE = (
    "linkedin.com",
    "instagram.com",
    "facebook.com",
    "twitter.com",
    "x.com",
    "youtube.com",
    "tiktok.com",
    "glassdoor.com",
    "indeed.com",
    "trustpilot.com",
    "wikipedia.org",
    "crunchbase.com",
    "reddit.com",
    "quora.com",
    "medium.com",
    "wuzzuf.net",
    "bayt.com",
    "remotive.com",
    "remoteok.com",
    "wellfound.com",
)
# Words that name the kind of organisation, not the organisation.
_GENERIC_ORG_WORDS = {
    "the", "and", "of", "inc", "ltd", "llc", "limited", "group", "co", "company", "corp",
    "recruitment", "recruiting", "recruiters", "agency", "talent", "hr", "solutions",
    "consulting", "consultancy", "careers", "jobs", "services", "global", "international",
    "partners", "staffing", "people", "team", "search",
}  # fmt: skip
_NOT_A_PERSON = _GENERIC_ORG_WORDS | {"hiring", "remote", "official", "linkedin", "instagram"}
_NOT_AN_ORG = {
    "linkedin", "instagram", "remote", "hiring", "we", "our", "i", "my", "the", "a", "an",
    "this", "your", "us", "you", "please", "apply", "dm", "join", "email",
}  # fmt: skip

_HIRING = re.compile(
    r"\b(hiring|recruit\w*|talent acquisition|talent partner|vacanc\w*|open (roles?|positions?)|"
    r"job openings?|we'?re looking for|we are looking for|join (our|the) team|now open)\b",
    re.I,
)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PERSONAL_DOMAINS = {
    "gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "aol.com", "icloud.com",
    "proton.me", "protonmail.com", "mail.ru", "yandex.com", "live.com",
}  # fmt: skip

# Fees charged to candidates. A sentence that also negates the fee says the opposite.
_FEE = re.compile(
    r"\b(registration|processing|placement|training|application|visa|onboarding|joining|"
    r"security|admin(?:istration)?)\s+(fees?|charges?|deposits?)\b|"
    r"\b(pay|send|transfer)\s+(?:a |an |the |us |our )?(?:small |one-time |refundable )?"
    r"(fees?|deposits?|payment)\b|"
    r"\bcandidates?\s+(?:must|will|need to|have to)\s+pay\b",
    re.I,
)
# Statements that candidates pay nothing.
_NO_FEE = re.compile(
    r"\b(never|not|don'?t|do not|does not|doesn'?t|won'?t|will not)\s+"
    r"(?:ask (?:you |candidates |applicants )?(?:for|to pay)|charge|take)\b|"
    r"\bno (?:fees?|charges?|cost)\b|"
    r"\bfree (?:for|to) (?:candidates|applicants|job seekers)\b|\bfree of charge\b",
    re.I,
)
# A negation shortly before a fee phrase, with no comma between ("we never charge a fee").
_NEGATED_BEFORE = re.compile(r"\b(no|never|not|don'?t|without|zero)\b[^,;]*$", re.I)
# The employer pays, not the candidate ("we cover your visa fee", "we send payment monthly").
_EMPLOYER_BEFORE = re.compile(
    r"\b(we|they|the (?:company|employer|client))\s+(?:will\s+)?(?:also\s+)?"
    r"(?:pay|pays|cover|covers|handle|handles|reimburse|reimburses|refund|refunds)\b[^,;]*$|"
    r"\b(we|they)\s+(?:will\s+)?$",
    re.I,
)
_EMPLOYER_AFTER = re.compile(
    r"^[^,;.]{0,25}\b(covered|paid|sponsored|reimbursed)\b(?:\s+by\s+(?:us|the \w+))?", re.I
)


def fee_statement(sentence: str) -> bool | None:
    """True: the sentence asks candidates to pay. False: it says they pay nothing."""
    for m in _FEE.finditer(sentence):
        before = sentence[max(0, m.start() - 40) : m.start()]
        after = sentence[m.end() :]
        if not (
            _NEGATED_BEFORE.search(before)
            or _EMPLOYER_BEFORE.search(before)
            or _EMPLOYER_AFTER.search(after)
        ):
            return True
    if _FEE.search(sentence) or _NO_FEE.search(sentence):
        return False
    return None


_SOFT_SIGNALS: list[tuple[str, re.Pattern[str]]] = [
    (
        "contact through a messaging app",
        re.compile(r"\b(whats\s?app|telegram|wechat|signal app)\b", re.I),
    ),
    (
        "pay promised per day or week",
        re.compile(
            r"\b(earn|make|get paid|income of)\b[^.]{0,30}?\$?\s?\d[\d,]*\s*(?:usd|\$|dollars)?"
            r"\s*(?:per|a|/|every)\s*(day|week)\b",
            re.I,
        ),
    ),
    (
        "no interview or experience needed",
        re.compile(
            r"\bno (interviews?|experience|qualifications?)\s*(?:is\s+)?"
            r"(needed|required|necessary)\b|\bwithout (?:an? )?interview\b",
            re.I,
        ),
    ),
    ("job guarantee", re.compile(r"\b(guaranteed (job|placement)|job guarantee)\b", re.I)),
    ("text addressed to an AI reader", INJECTION),
]
_REPUTATION = re.compile(r"\b(scam\w*|fraud\w*|fake|complaints?|rip-?off|beware)\b", re.I)

_LI_POST_TITLE = re.compile(r"^(?P<name>.+?) (?:on|posted on) LinkedIn\s*[:|]", re.I)
_LI_PROFILE_TITLE = re.compile(
    r"^(?P<name>[^-|]+?) - (?P<title>[^|]+?) - (?P<org>[^|]+?) \| LinkedIn", re.I
)
_IG_TITLE = re.compile(r"^(?P<name>.+?) \(@(?P<handle>[\w.]+)\)", re.I)
_ORG_AFTER = re.compile(
    r"\b(?:at|@|with|for|join)\s+(?P<org>[A-Z][\w&'-]*(?:\s+(?:[A-Z][\w&'-]*|&))?"
    r"(?:\s+[A-Z][\w&'-]*){0,2})"
)
_ORG_HIRING = re.compile(
    r"(?P<org>[A-Z][\w&'-]*(?:\s+[A-Z][\w&'-]*){0,3})\s+is\s+(?:hiring|recruiting|looking)"
)


def host_of(url: str) -> str:
    return urlsplit(url).netloc.lower().removeprefix("www.")


def _on(host: str, site: str) -> bool:
    return host == site or host.endswith("." + site)


def platform_of(url: str) -> str:
    host = host_of(url)
    if _on(host, "linkedin.com"):
        return "linkedin"
    if _on(host, "instagram.com"):
        return "instagram"
    return "web"


def org_tokens(org: str) -> list[str]:
    """Distinctive words of an organisation's name, for matching its website host."""
    words = re.findall(r"[a-z0-9]+", org.lower())
    return [w for w in words if w not in _GENERIC_ORG_WORDS and len(w) >= 3]


def looks_like_person(name: str) -> bool:
    words = name.split()
    if not 2 <= len(words) <= 4 or any(ch.isdigit() for ch in name):
        return False
    return not any(w.lower().strip(".,") in _NOT_A_PERSON for w in words)


@dataclass
class OrgCheck:
    real: bool | None = None
    website: str | None = None
    signals: list[str] = field(default_factory=list)
    evidence: list[Evidence] = field(default_factory=list)
    note: str = ""


@dataclass
class TextSignals:
    charges: bool | None = None
    fee_quote: str | None = None
    signals: list[QuotedValue] = field(default_factory=list)


class ProfileCheckTool:
    def __init__(self, profile: SearchProfile, firecrawl: Firecrawl) -> None:
        self.profile = profile
        self.firecrawl = firecrawl
        rules = profile.eligibility
        self.region_terms = list(dict.fromkeys([rules.candidate_country, *rules.proof_terms]))
        self._region_patterns = [term_pattern(t) for t in self.region_terms]
        self._org_cache: dict[str, OrgCheck] = {}

    # Reading a search result ----------------------------------------------------------------

    def region_quote(self, text: str) -> str | None:
        for s in sentences(text):
            if any(p.search(s) for p in self._region_patterns):
                return s[:300]
        return None

    def region_of(self, quote: str | None) -> str | None:
        for term, pattern in zip(self.region_terms, self._region_patterns, strict=True):
            if quote and pattern.search(quote):
                return term
        return None

    def read_rules(self, hit: RecruiterHit) -> RecruiterReading:
        """Read a result with patterns only. Careful: anything unclear is not a recruiter."""
        text = hit.text

        def no(reason: str) -> RecruiterReading:
            return RecruiterReading(is_recruiter=False, reason=reason)

        if not _HIRING.search(text):
            return no("no hiring or recruiting words")
        region = self.region_quote(text)
        if region is None:
            return no("the target region is not named")
        name = title = org = ""
        platform = platform_of(hit.url)
        if platform == "linkedin":
            m = _LI_PROFILE_TITLE.match(hit.title)
            if m:
                name, title, org = m["name"].strip(), m["title"].strip(), m["org"].strip()
            elif m := _LI_POST_TITLE.match(hit.title):
                name = m["name"].strip()
        elif platform == "instagram" and (m := _IG_TITLE.match(hit.title)):
            name = m["name"].strip()
        else:
            return no(RULES_CANNOT_READ)
        if not name or not looks_like_person(name):
            return no("no named person (a company or job page)")
        if not org:
            org = self.org_from_text(hit.description, name)
        if not org:
            return no("the organisation is not stated")
        emails = _EMAIL.findall(text)
        contact = (
            f"Email stated in the result: {emails[0]}"
            if emails
            else f"Through the public {platform} post, from your own account"
        )
        return RecruiterReading(
            is_recruiter=True,
            name=name,
            title=title,
            org=org,
            region_quote=region,
            why_relevant=f"Public {platform} result about hiring that names "
            f"{self.region_of(region)}.",
            contact_method=contact,
            reason="rules: named person, hiring words, target region and organisation",
        )

    def org_from_text(self, text: str, name: str = "") -> str:
        region = {t.lower() for t in self.region_terms}
        for pattern in (_ORG_HIRING, _ORG_AFTER):
            for m in pattern.finditer(text):
                org = m["org"].strip(" .,&")
                first = org.split()[0].lower() if org else ""
                if (
                    org
                    and first not in _NOT_AN_ORG
                    and org.lower() not in region
                    and org.lower() != name.lower()
                ):
                    return org
        return ""

    @staticmethod
    def is_author(name: str, hit: RecruiterHit) -> bool:
        """On LinkedIn and Instagram the result title names the author ("Name on LinkedIn: ...").

        A person only named in someone else's post is not the author: the post's profile is not
        theirs.
        """
        return platform_of(hit.url) == "web" or phrase_in(name, hit.title)

    def profile_url(self, hit: RecruiterHit, name: str = "") -> str:
        """The author's public profile when the result URL shows it, else the result URL."""
        parts = urlsplit(hit.url)
        host, path = host_of(hit.url), parts.path
        if name and not self.is_author(name, hit):
            return f"{parts.scheme or 'https'}://{host}{path}"
        if platform_of(hit.url) == "linkedin":
            m = re.match(r"^/in/([^/?#]+)", path)
            if m:
                return f"https://www.linkedin.com/in/{m[1]}"
            m = re.match(r"^/posts/([^/?#_]+)_", path)
            if m:
                return f"https://www.linkedin.com/in/{m[1]}"
        if platform_of(hit.url) == "instagram":
            m = _IG_TITLE.match(hit.title)
            if m:
                return f"https://www.instagram.com/{m['handle']}/"
            m = re.match(r"^/([\w.]+)/?$", path)
            if m and m[1] not in {"p", "reel", "explore"}:
                return f"https://www.instagram.com/{m[1]}/"
        return f"{parts.scheme or 'https'}://{host}{path}"

    # Signals in the recruiter's own text ----------------------------------------------------

    @staticmethod
    def text_signals(text: str) -> TextSignals:
        out = TextSignals()
        for s in sentences(text):
            fee = fee_statement(s)
            if fee or (fee is False and out.charges is None):
                out.charges, out.fee_quote = fee, s[:300]
            for name, pattern in _SOFT_SIGNALS:
                if pattern.search(s) and name not in {q.value for q in out.signals}:
                    out.signals.append(QuotedValue(value=name, quote=s[:300]))
        for email in _EMAIL.findall(text):
            if email.split("@", 1)[1].lower() in _PERSONAL_DOMAINS:
                out.signals.append(
                    QuotedValue(value="personal email address for a company recruiter", quote=email)
                )
                break
        return out

    # The organisation -----------------------------------------------------------------------

    def check_org(self, org: str) -> OrgCheck:
        """One paid search for the organisation: its own website, and public complaints."""
        key = org.lower().strip()
        if key in self._org_cache:
            return self._org_cache[key]
        fc = self.firecrawl
        if not fc.available:
            return OrgCheck(note="organisation not searched (no search credits or key)")
        before = len(fc.problems)
        hits = fc.search(f'"{org}"', ORG_SEARCH_RESULTS)
        if len(fc.problems) > before:
            return OrgCheck(note="organisation search failed")
        check = OrgCheck()
        if not hits:
            check.real = False
            check.note = "no public result names the organisation"
        tokens = org_tokens(org)
        for hit in hits:
            host = host_of(hit.url).split(":")[0]
            name_part = host.rsplit(".", 1)[0].replace("-", "")  # without the TLD (".net")
            own = (
                bool(tokens)
                and not any(_on(host, s) for s in NOT_OWN_SITE)
                and all(t in name_part for t in tokens[:2])
            )
            if own and check.website is None:
                check.real, check.website = True, hit.url
                check.evidence.append(
                    Evidence(field="org_website", quote=(hit.title or host)[:300], url=hit.url)
                )
                continue
            if own:
                continue
            text = f"{hit.title}. {hit.description}"
            if not phrase_in(org, text):
                continue
            rep = _REPUTATION.search(text)
            fee = any(fee_statement(x) for x in sentences(text))
            if rep or fee:
                word = rep.group(0).lower() if rep else "fee"
                signal = f"public page links the organisation with '{word}'"
                if signal not in check.signals:
                    check.signals.append(signal)
                    check.evidence.append(
                        Evidence(field="scam_signal", quote=text[:300], url=hit.url)
                    )
        if hits and check.real is None:
            check.note = "results name the organisation but none is its own website"
        self._org_cache[key] = check
        return check

    # All checks -----------------------------------------------------------------------------

    def check(
        self, reading: RecruiterReading, hit: RecruiterHit
    ) -> tuple[RecruiterChecks, list[Evidence]]:
        text = hit.text
        own = self.text_signals(text)
        evidence: list[Evidence] = []
        url = hit.url if hit.url.startswith("http") else None
        signals = list(own.signals)
        for s in reading.scam_signals:  # the agent's quotes were checked by its guardrail
            if s.value not in {x.value for x in signals}:
                signals.append(s)
        if url:
            if reading.region_quote:
                evidence.append(Evidence(field="region", quote=reading.region_quote, url=url))
            if own.fee_quote:
                evidence.append(Evidence(field="fee", quote=own.fee_quote, url=url))
            for s in signals:
                evidence.append(Evidence(field="scam_signal", quote=s.quote, url=url))
        if own.charges or len(signals) >= 2:
            # Already rejected by its own text: do not pay to search the organisation.
            org = OrgCheck(note="organisation not searched: the result shows a fee or scam signals")
        else:
            org = self.check_org(reading.org)
        evidence.extend(org.evidence)
        person = self.person_real(reading, hit, org)
        checks = RecruiterChecks(
            person_real=person,
            org_real=org.real,
            charges_candidates=own.charges,
            scam_signals=[s.value for s in signals] + org.signals,
            org_website=org.website,
            notes=org.note,
        )
        return checks, evidence

    @staticmethod
    def person_real(reading: RecruiterReading, hit: RecruiterHit, org: OrgCheck) -> bool | None:
        """True when a public profile or post by the person names them and their organisation.

        Only results on the person's own profile platform or the organisation's own website
        count. Anything else stays unknown (None), never False: absence is not proof.
        """
        text = hit.text
        if not (phrase_in(reading.name, text) and phrase_in(reading.org, text)):
            return None
        if platform_of(hit.url) in ("linkedin", "instagram"):
            return True if ProfileCheckTool.is_author(reading.name, hit) else None
        if org.website and host_of(org.website) == host_of(hit.url):
            return True
        return None


def decide(checks: RecruiterChecks) -> tuple[RecruiterStatus, str]:
    """Status from the checks. Fees and scam signals reject; checked needs every check to pass."""
    signals = checks.scam_signals
    if checks.charges_candidates:
        return "rejected", "charges candidates a fee"
    if checks.org_real is False:
        return "rejected", "no public trace of the organisation"
    if len(signals) >= 2:
        return "rejected", "scam signals: " + "; ".join(signals)
    if checks.person_real and checks.org_real and not signals:
        return "checked", "person and organisation found in public pages; no fee or scam signals"
    open_points = []
    if not checks.person_real:
        open_points.append("person not confirmed")
    if not checks.org_real:
        open_points.append("organisation website not found")
    if signals:
        open_points.append("signal: " + signals[0])
    return "new", "to verify: " + ", ".join(open_points)
