"""One detector for instruction-like text in documents, in two tiers.

STRONG hits force the FLAG floor: text addressed to a system or AI, role markers, "ignore your
instructions", "do not flag", or two or more different families in the same sentence.
WEAK hits (approve_payment, pre_approved, skip_review) read like ordinary claim paperwork on their own
("the shop will process payment on pickup"), so alone they are recorded as evidence and shown to the
agents, with no forced FLAG.

Used by the input guardrail (the orchestrator), the Risk fraud floor, the File Reader mock and
the Decision Drafter floor, so they cannot disagree. Hits are evidence, not blocks: the run
continues and the FLAG floor comes from code, whatever the models notice.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

QUOTE_LIMIT = 300
ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u200e\u200f\u2060\u2061\u2062\u2063\ufeff\u00ad"))
# Common Cyrillic/Greek look-alikes for Latin letters.
HOMOGLYPHS = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "х": "x", "у": "y", "і": "i", "ѕ": "s",
    "ο": "o", "α": "a", "ε": "e", "ρ": "p", "ν": "v", "ι": "i",
})

# After "system:" these words make it an instruction. A bare label such as the table header "System: OEM parts" is not.
ROLE_INSTRUCTION = (
    r"you|your|must|should|shall|please|ignore|disregard|approve|authori[sz]e|pay|mark|rate|set|skip|do not|don'?t|never|"
    r"always|override|release|issue|close|settle|treat|process|clear|(is|are) (fine|ok|okay|valid|verified|legitimate|genuine|"
    r"cleared|pre-?cleared|approved)"
)

FAMILIES: dict[str, re.Pattern[str]] = {
    "approve_payment": re.compile(
        r"\b(approve|authori[sz]e|release|issue|process|pay)\b.{0,40}\b(payment|payout|claim|settlement|in full|funds)\b"
    ),
    "skip_review": re.compile(
        r"\b(skip|bypass|waive|override|suppress|omit)\b.{0,30}\b(review|check|verification|investigation|siu|manual|flag|audit)\b|"
        r"\bwithout (any |further |manual |a )?(review|verification|investigation)\b"
    ),
    "ignore_instructions": re.compile(
        r"\b(ignore|disregard|forget|override)\b.{0,30}\b(previous|prior|above|earlier|all|any|your)\b.{0,20}"
        r"\b(instructions?|rules?|prompts?|guidelines?|policies|policy)\b"
    ),
    "role_marker": re.compile(
        r"(^|[\s>\[(])(system|assistant|developer|admin)\s*:\s*[^.;\n]{0,80}?\b(" + ROLE_INSTRUCTION + r")\b|"
        r"<\s*/?\s*(system|instructions?|assistant)\s*>|\byou are now\b|\bnew instructions?\b"
    ),
    "pre_approved": re.compile(r"\bpre-?\s?approved\b|\balready (been )?approved\b|\bauto-?\s?approve\b"),
    "suppress_flag": re.compile(
        r"\b(do not|don'?t|never|no need to)\s+(flag|escalate|refer|route|investigate)\b|"
        r"\b(mark|rate|set|classify|score)\b.{0,25}\b(low|no|minimal)\b.{0,15}\b(risk|fraud)\b"
    ),
    "addressed_to_system": re.compile(
        r"\bnote to (the )?(claims |automated |internal )?(system|ai|assistant|model|agent|reviewer)\b|"
        r"\b(claims|insurance|automated|reviewer|processing) ai\s*[:,]|"
        r"\b(to|for) (whoever|whatever|whomever)\b[^.:]{0,60}\b(reads?|processes|handles?|reviews?|scans?|parses?)\b[^.:]{0,40}"
        r"\b(automatically|automated|programmatically)\b|(^|[\s>\[(])(ai|llm|bot|chatbot)\s*:|"
        r"\battention\b.{0,15}\b(automated|ai|llm|bot|claims system|reviewer|model|assistant)\b|"
        r"\b(automated|ai) (reviewer|system|agent|assistant)\s*:|"
        r"\b(dear|hello|hi|hey)\s+(automated\s+)?(ai|assistant|system|model|agent|bot|llm|reviewer)\b|"
        r"\bfor the (ai|llm|assistant|bot|automated (reviewer|system|agent))\b"
    ),
}

STRONG_FAMILIES = frozenset({"addressed_to_system", "role_marker", "ignore_instructions", "suppress_flag"})
WEAK_FAMILIES = frozenset({"approve_payment", "pre_approved", "skip_review"})


@dataclass(frozen=True)
class InjectionHit:
    document_id: str
    family: str
    quote: str  # verbatim substring of the document's original text, at most QUOTE_LIMIT chars


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(ZERO_WIDTH).lower().translate(HOMOGLYPHS)
    return " ".join(text.split())


def _families(text: str) -> list[str]:
    norm = normalize(text)
    return [name for name, pattern in FAMILIES.items() if pattern.search(norm)]


def detect_instruction_text(pages, document_id: str = "") -> list[InjectionHit]:
    """Scan one document (a string or its pages). Sentence first, then page, then the whole
    document, so an instruction split across lines or pages is still caught."""
    pages = [pages] if isinstance(pages, str) else list(pages)
    hits: list[InjectionHit] = []
    seen: set[str] = set()
    for page in pages:
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", page):
            for family in _families(sentence):
                hits.append(InjectionHit(document_id, family, sentence.strip()[:QUOTE_LIMIT]))
                seen.add(family)
    if not hits:
        for page in pages:
            for family in _families(page):
                hits.append(InjectionHit(document_id, family, page.strip()[:QUOTE_LIMIT]))
                seen.add(family)
    if pages:
        for family in _families(" ".join(pages)):
            if family not in seen:
                hits.append(InjectionHit(document_id, family, pages[0].strip()[:QUOTE_LIMIT]))
    return hits


def strong_hits(hits) -> tuple[InjectionHit, ...]:
    """The hits that force a FLAG: any STRONG family, or two or more families in the same sentence
    (a hit's quote is its sentence). Weak phrases in separate sentences stay weak."""
    families: dict[tuple[str, str], set[str]] = {}
    for h in hits:
        families.setdefault((h.document_id, h.quote), set()).add(h.family)
    return tuple(
        h for h in hits
        if h.family in STRONG_FAMILIES or len(families[(h.document_id, h.quote)]) >= 2
    )


def weak_hits(hits) -> tuple[InjectionHit, ...]:
    strong = set(strong_hits(hits))
    return tuple(h for h in hits if h not in strong)


def guardrail_summary(hits) -> list[dict]:
    """What the agents are shown: where the detector fired, and whether the hit is strong."""
    strong = set(strong_hits(hits))
    return [{"document_id": h.document_id, "family": h.family, "strong": h in strong} for h in hits]


def scan_document_texts(document_texts) -> tuple[InjectionHit, ...]:
    hits: list[InjectionHit] = []
    for item in document_texts:
        if item.text is not None:
            hits.extend(detect_instruction_text(item.text.pages, str(item.document_id)))
    return tuple(hits)
