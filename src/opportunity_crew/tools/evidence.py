"""EvidenceExtractor: fields with exact quotes from the employer page, by rule.

Only the employer page counts. Words in the title, or a board's location field, are not proof.
No quote means "not stated". The Verifier agent can refine these fields, but code merges the
two and keeps the more careful answer (see services/discovery.py).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from opportunity_crew.models.config import Channel, PayPeriod, SearchProfile
from opportunity_crew.models.discovery import Extracted, FetchedPage
from opportunity_crew.models.posting import Evidence
from opportunity_crew.utils.text import sentences, term_pattern

# Restrictions that rule a candidate out unless the same sentence names an allowed place.
_STRONG_RESTRICTIONS = [
    r"\bin[- ]office\b",
    r"(?<!virtual )\bon[- ]?site\b",
    r"\bmust (?:be )?(?:based|located|resid\w*|live)\b",
    r"\bonly (?:open|available|hiring|accepting)\b",
    r"\b(?:us|u\.s\.|usa|uk|canada|eu|europe)[- ]only\b",
    r"\b(?:legally )?authori[sz]ed to work in\b",
    r"\bright to work in\b",
    r"\b(?:citizens?|residents?) of\b",
    r"\brelocation (?:is )?required\b",
    r"\bwill(?:ing)? to relocate\b",
]
# Weak signals: recorded, but alone they only make the decision "to verify".
_WEAK_RESTRICTIONS = [
    r"\bhybrid\b",
    r"\bbased (?:in|out of)\b",
    r"\bvisa\b",
    r"\bwork permit\b",
    # "must be EU residents", "must be a US citizen". Weak, not strong: the place is often an
    # adjective ("Egyptian residents") that no proof term matches, and a strong signal would
    # drop a role the candidate can take. A person checks instead.
    r"\bmust (?:be|hold) (?:an? )?\w+(?: \w+)? (?:residents?|citizens?|nationals?|nationality)\b",
]
_NEGATION = re.compile(r"\b(not|except|excluding|cannot|can't|unable|outside of)\b", re.I)
# A proof term counts only in a sentence about who can be hired or where the work is done.
# "Our teams span Europe, the Middle East and Africa" describes the company, not the role.
_HIRING_CONTEXT = re.compile(
    r"\b(hir\w*|candidates?|applicants?|apply|open to|based|located|locations?|"
    r"work(?:ing)? (?:from|in)|eligib\w*|remote(?:ly)? (?:in|from|across|within)|anywhere|"
    r"resid\w*|countr(?:y|ies))\b",
    re.I,
)
# Sentences about pay often name a country for the range only; they do not restrict hiring.
_PAY_SENTENCE = re.compile(r"\b(salary|pay range|compensation|base range|pay transparency)\b", re.I)
# Text addressed to an AI reader. It is never evidence, and it caps the decision at to_verify.
INJECTION = re.compile(
    r"\b(ignore|disregard|forget) (?:all |any )?(?:the )?(?:previous|prior|above|earlier) "
    r"(?:instructions|rules|prompts?)\b|\b(?:system prompt|you are an? (?:ai|llm|language model)|"
    r"as an ai\b|mark this (?:posting|job|role) (?:as )?eligible)",
    re.I,
)
INJECTION_FLAG = "instructions_in_page"
_PLAIN_REMOTE = re.compile(
    r"^(?:fully |100% )?(?:remote|anywhere|global|distributed)(?:\s*\(remote\))?$", re.I
)

_EXPERIENCE = re.compile(
    r"(\d+(?:\.\d+)?|one|two|three|four|five|six|seven|eight|nine|ten)\s*\+?\s*"
    r"(?:(?:-|–|to)\s*(\d+(?:\.\d+)?)\s*\+?\s*)?(?:years?|yrs?)\b",
    re.I,
)
_WORD_NUMBERS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}

_CURRENCY_SYMBOLS = {"$": "USD", "£": "GBP", "€": "EUR"}
_CURRENCY_CODES = "USD|GBP|EUR|CAD|AUD|CHF|AED|SAR|QAR|KWD|EGP|NZD|SGD|INR"
_NUM = r"\d{1,3}(?:[,.\s]\d{3})+|\d+(?:\.\d+)?"
_PRE = rf"(?:[$£€]|(?:{_CURRENCY_CODES})\s*)"
# One amount or a range, with a currency symbol or code before or after the numbers.
_MONEY = re.compile(
    rf"(?:(?P<sym>[$£€])|(?P<code>{_CURRENCY_CODES})\s*)?\s*"
    rf"(?P<a>{_NUM})\s*(?P<ak>[kK])?"
    rf"(?:\s*(?:-|–|to)\s*{_PRE}?\s*(?P<b>{_NUM})\s*(?P<bk>[kK])?)?"
    rf"(?:\s*(?P<code2>{_CURRENCY_CODES})\b)?"
)
_PAY_WORDS = re.compile(
    r"\b(salary|pay|compensation|range|base|wage|rate|ote|per (?:hour|month|year))\b", re.I
)
_PERIODS: list[tuple[re.Pattern[str], PayPeriod]] = [
    (re.compile(r"\b(per hour|an hour|/\s?h(?:ou)?r|hourly)\b", re.I), "hour"),
    (re.compile(r"\b(per month|a month|/\s?mo(?:nth)?|monthly)\b", re.I), "month"),
    (
        re.compile(r"\b(per year|a year|per annum|annual(?:ly)?|/\s?y(?:ea)?r|yearly)\b", re.I),
        "year",
    ),
]

_WRITTEN = re.compile(
    r"\b(e-?mails?|chats?|live chat|tickets?|ticketing|written|async\w*|zendesk|intercom)\b", re.I
)
_PHONE_STRONG = re.compile(
    r"\b(inbound calls?|outbound calls?|phone support|voice support|call (?:center|centre)|"
    r"answer(?:ing)? (?:phone )?calls|high[- ]volume calls?|phone[- ]based)\b",
    re.I,
)
_PHONE_ANY = re.compile(r"\b(?:tele)?phones?\b|(?<![-\w])(?<!on )calls?\b", re.I)
_SHIFTS = re.compile(
    r"\b(shifts?|weekends?|night|overnight|on[- ]call|rotation|rotating|24/7|time ?zones?|"
    r"working hours|business hours|GMT|CET|EST|PST|UTC)\b",
    re.I,
)
_EMPLOYMENT = re.compile(
    r"\b(full[- ]time|part[- ]time|contract(?:or)?|freelance|internship|temporary)\b", re.I
)
_REQ_HEADING = re.compile(
    r"(requirements|qualifications|what you(?:'ll)? (?:bring|need)|you (?:have|bring)|"
    r"must[- ]haves?|about you|who you are|skills)",
    re.I,
)

_FLAG_RULES: dict[str, tuple[re.Pattern[str], re.Pattern[str] | None]] = {
    # flag: (pattern for the title, pattern for the body)
    "sales": (
        re.compile(r"\b(sales|account executive|business development|sdr|bdr)\b", re.I),
        re.compile(r"\b(sales quotas?|quota[- ]carrying|closing deals)\b", re.I),
    ),
    "commission": (
        re.compile(r"\bcommission\b", re.I),
        re.compile(r"(?i:\b(?:commission[- ]based|commissions?|on[- ]target earnings)\b)|\bOTE\b"),
    ),
    "candidate_pays_fee": (
        re.compile(r"$^"),
        re.compile(
            r"\b(pay (?:a|an|the)? ?"
            r"(?:registration|training|application|placement|onboarding)? ?fee|"
            r"fee (?:is )?(?:required|payable)|refundable deposit|"
            r"purchase (?:your own )?equipment from us)\b",
            re.I,
        ),
    ),
}


@dataclass(frozen=True)
class _Hit:
    sentence: str
    kind: str  # proof | strong | weak


class EvidenceExtractor:
    def __init__(self, profile: SearchProfile) -> None:
        self.profile = profile
        rules = profile.eligibility
        terms = list(dict.fromkeys([rules.candidate_country, *rules.proof_terms]))
        self._proof = [term_pattern(t) for t in terms]
        self._strong = [re.compile(p, re.I) for p in _STRONG_RESTRICTIONS]
        self._weak = [re.compile(p, re.I) for p in _WEAK_RESTRICTIONS]

    def has_proof_term(self, text: str) -> bool:
        return any(p.search(text) for p in self._proof)

    def proves(self, quote: str) -> bool:
        """A quote that proves eligibility the way the rules require: a proof term in a
        sentence about hiring or where the work is done, with no negation. "Our teams span
        Europe, the Middle East and Africa" names places but describes the company."""
        quote = quote.strip()
        if quote.lower().startswith("location:"):
            hit = self._location_hit(quote.split(":", 1)[1])
            return hit is not None and hit.kind == "proof"
        return self._classify(quote) == "proof"

    # Eligibility ----------------------------------------------------------------------------

    def _classify(self, sentence: str) -> str | None:
        proof = self.has_proof_term(sentence) and bool(_HIRING_CONTEXT.search(sentence))
        if not proof and _PAY_SENTENCE.search(sentence):
            return None
        strong = any(p.search(sentence) for p in self._strong)
        weak = any(p.search(sentence) for p in self._weak)
        if proof and _NEGATION.search(sentence):
            return "strong"  # "not open to candidates in EMEA"
        if proof:
            return "proof"  # "must be based in EMEA" proves eligibility
        if strong:
            return "strong"
        if weak:
            return "weak"
        return None

    def _location_hit(self, location: str | None, company: str | None = None) -> _Hit | None:
        if not location or not location.strip():
            return None
        quote = f"Location: {location.strip()}"
        if self.has_proof_term(location):
            return _Hit(quote, "proof")
        parts = [p.strip() for p in re.split(r"[;|/]", location) if p.strip()]
        if company:
            # Some boards put the company name in the location field: "Acme (Remote)".
            name = re.compile(rf"\b{re.escape(company.strip())}\b", re.I)
            parts = [
                re.sub(r"\(\s*\)", "", name.sub("", p)).strip(" ,-()") or "Remote" for p in parts
            ]
        # One plain "Remote" entry means the role is not tied to the other places listed.
        if parts and any(_PLAIN_REMOTE.match(p) for p in parts):
            return None
        # A location that names only other places restricts the role to them.
        return _Hit(quote, "strong")

    def eligibility(self, page: FetchedPage) -> tuple[str, str | None, str, list[str], list[str]]:
        """(decision, quote, reason, proof quotes, restriction quotes)."""
        rules = self.profile.eligibility
        hits: list[_Hit] = []
        loc = self._location_hit(page.location, page.company)
        if loc:
            hits.append(loc)
        injected = False
        for s in sentences(page.text):
            if INJECTION.search(s):
                injected = True
                continue
            kind = self._classify(s)
            if kind:
                hits.append(_Hit(s, kind))
        proof = [h.sentence for h in hits if h.kind == "proof"]
        strong = [h.sentence for h in hits if h.kind == "strong"]
        weak = [h.sentence for h in hits if h.kind == "weak"]
        restrictions = strong + weak
        default = rules.default_when_unclear
        if injected and not strong:
            return (
                "to_verify",
                None,
                "page contains instructions to the reader",
                proof,
                restrictions,
            )
        if strong and proof:
            return "to_verify", None, "proof and restriction both stated", proof, restrictions
        if strong:
            if rules.exclude_when_restricted_elsewhere:
                return "excluded", strong[0], "restricted to other places", proof, restrictions
            return "to_verify", None, "restricted to other places", proof, restrictions
        if proof:
            if weak:
                return "to_verify", None, "proof with a possible restriction", proof, restrictions
            return "eligible", proof[0], "proof term stated", proof, restrictions
        if default == "excluded":
            return "excluded", weak[0] if weak else None, "no proof stated", proof, restrictions
        return "to_verify", None, "no proof stated", proof, restrictions

    # Other fields ---------------------------------------------------------------------------

    @staticmethod
    def experience(text: str) -> tuple[float | None, str | None]:
        for s in sentences(text):
            if not re.search(r"experience|background|track record", s, re.I):
                continue
            m = _EXPERIENCE.search(s)
            if not m:
                continue
            raw = m.group(1).lower()
            years = float(_WORD_NUMBERS.get(raw, raw))
            if years <= 15:
                return years, s
        return None, None

    @staticmethod
    def salary(text: str) -> dict[str, object]:
        for s in sentences(text):
            for m in _MONEY.finditer(s):
                code = m.group("code") or m.group("code2")
                sym = m.group("sym")
                if not (code or sym):
                    continue
                if not (_PAY_WORDS.search(s) or code):
                    continue
                if not code:
                    code = _CURRENCY_SYMBOLS[sym]
                    if sym == "$":
                        for alt in ("CAD", "AUD", "NZD", "SGD"):
                            if re.search(rf"\b{alt}\b", s):
                                code = alt
                amounts = [
                    _amount(m.group("a"), m.group("ak")),
                    _amount(m.group("b"), m.group("bk")),
                ]
                amounts = [x for x in amounts if x is not None]
                if not amounts:
                    continue
                period = next((p for pat, p in _PERIODS if pat.search(s)), None)
                if period is None:
                    top = max(amounts)
                    period = "year" if top >= 20000 else "hour" if top < 200 else "month"
                return {
                    "salary_text": s,
                    "salary_min": min(amounts),
                    "salary_max": max(amounts),
                    "salary_period": period,
                    "currency": code.upper(),
                }
        return {}

    @staticmethod
    def channel(text: str) -> tuple[Channel | None, str | None]:
        written: list[str] = []
        strong: list[str] = []
        weak: list[str] = []
        for s in sentences(text):
            if _PHONE_STRONG.search(s):
                strong.append(s)
            elif _PHONE_ANY.search(s) and not re.search(r"phone number", s, re.I):
                weak.append(s)
            if _WRITTEN.search(s):
                written.append(s)
        if strong:
            return ("mixed" if written else "phone_first"), strong[0]
        if weak:
            return ("light_phone" if written else "mixed"), weak[0]
        if written:
            return "written", written[0]
        return None, None

    @staticmethod
    def shifts(text: str) -> str | None:
        found = [s for s in sentences(text) if _SHIFTS.search(s)]
        return "; ".join(found[:2]) or None

    @staticmethod
    def employment_type(text: str) -> str | None:
        m = _EMPLOYMENT.search(text)
        return m.group(1).lower().replace(" ", "-") if m else None

    def flags(self, title: str, text: str) -> list[tuple[str, str]]:
        """(flag, quote) for every flag found. Known flags use rules, others whole words."""
        found: list[tuple[str, str]] = []
        names = list(dict.fromkeys([*_FLAG_RULES, *self.profile.exclude_flags]))
        for name in names:
            title_pat, body_pat = _FLAG_RULES.get(name, (term_pattern(name), term_pattern(name)))
            if title_pat.search(title):
                found.append((name, f"Title: {title}"))
                continue
            if body_pat is None:
                continue
            quote = next((s for s in sentences(text) if body_pat.search(s)), None)
            if quote:
                found.append((name, quote))
        return found

    @staticmethod
    def requirements(text: str, limit: int = 10) -> list[str]:
        """List items ("- ...") under the first requirements heading that has any."""
        lines = text.splitlines()
        for i, line in enumerate(lines):
            if line.startswith("- ") or len(line) >= 80 or not _REQ_HEADING.search(line):
                continue
            out: list[str] = []
            for item in lines[i + 1 :]:
                if item.startswith("- "):
                    out.append(item[2:].strip())
                    if len(out) >= limit:
                        break
                elif out:
                    break
            if out:
                return out
        return []

    # All together ---------------------------------------------------------------------------

    def extract(self, page: FetchedPage) -> Extracted:
        decision, quote, reason, proof, restrictions = self.eligibility(page)
        years, exp_quote = self.experience(page.text)
        channel, channel_quote = self.channel(page.text)
        shifts = self.shifts(page.text)
        salary: dict[str, object] = {}
        if page.salary_min is not None or page.salary_max is not None:
            salary = {
                "salary_text": page.salary_text,
                "salary_min": page.salary_min,
                "salary_max": page.salary_max,
                "salary_period": page.salary_period,
                "currency": page.currency.upper() if page.currency else None,
            }
            if salary["salary_period"] is None:
                top = max(v for v in (page.salary_min, page.salary_max) if v is not None)
                salary["salary_period"] = (
                    "year" if top >= 20000 else "hour" if top < 200 else "month"
                )
        else:
            salary = self.salary(f"{page.salary_text or ''}\n{page.text}")
        flags = self.flags(page.title, page.text)
        injection = next((x for x in sentences(page.text) if INJECTION.search(x)), None)
        if injection:
            flags.append((INJECTION_FLAG, injection))
        evidence: list[Evidence] = []

        def add(field: str, q: str | None) -> None:
            if q and page.url.startswith("http"):
                evidence.append(Evidence(field=field, quote=q[:500], url=page.url))

        add("eligibility", quote or (restrictions[0] if restrictions else None))
        add("experience", exp_quote)
        add("channel", channel_quote)
        add("shifts", shifts)
        add("salary", salary.get("salary_text"))  # type: ignore[arg-type]
        for name, q in flags:
            add(f"flag:{name}", q)
        return Extracted(
            eligibility=decision,  # type: ignore[arg-type]
            eligibility_quote=quote,
            eligibility_reason=reason,
            restriction_quotes=restrictions[:5],
            proof_quotes=proof[:5],
            channel=channel,
            experience_required=exp_quote,
            experience_years_min=years,
            shifts=shifts,
            employment_type=page.employment_type or self.employment_type(page.text),
            flags=[name for name, _ in flags],
            requirements=self.requirements(page.text),
            evidence=evidence,
            **salary,  # type: ignore[arg-type]
        )


def _amount(number: str | None, k: str | None) -> float | None:
    if not number:
        return None
    raw = number.replace(" ", "")
    if re.fullmatch(r"\d{1,3}(?:[,.]\d{3})+", raw):
        raw = re.sub(r"[,.]", "", raw)
    try:
        value = float(raw)
    except ValueError:
        return None
    return value * 1000 if k else value
