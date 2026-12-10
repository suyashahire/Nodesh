"""Align explicit, single-sentence claims with their reported scope."""

from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
import re
from unicodedata import normalize

from nodesh_api.schemas.comparison import ComparisonKind
from nodesh_api.services.search import token_values

Term = tuple[str, ...]
MAX_SENTENCE_CHARS = 480
SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+|\n[ \t]*\n")
SCOPE_START = re.compile(r"\s+(?=(?:in|on|for|during|under|among|with|using|across|at|over)\s)", re.I)
COMPOUND = re.compile(r"\b(?:and|or|if|unless|although|because|whereas|but|respectively)\b|[;?!]", re.I)
METRICS = (
    "mean latency", "median latency", "p95 latency", "p99 latency", "latency", "throughput", "accuracy",
    "error rate", "response time", "completion rate", "precision", "recall", "f1 score", "f1",
    "memory usage", "cost", "score",
)
UNITS = {
    "%": "%", "percent": "%", "percentage points": "percentage points",
    "ms": "ms", "milliseconds": "ms", "millisecond": "ms",
    "s": "s", "seconds": "s", "second": "s", "requests/s": "requests/s",
    "requests per second": "requests/s", "mb": "mb", "gb": "gb", "kb": "kb",
    "points": "points", "usd": "usd", "dollars": "usd",
}
METRIC = re.compile(
    rf"(?P<subject>.+?)\s+(?P<metric>{'|'.join(METRICS)})"
    r"\s*(?P<verb>(?P<modal>may be|might be|could be|can be)|was|were|is|measured|=|:)\s*"
    r"(?:(?P<precision>about|around|approximately|at least|at most)\s+)?"
    r"(?P<value>[+-]?\d+(?:\.\d+)?)"
    rf"\s*(?P<unit>{'|'.join(sorted(map(re.escape, UNITS), key=len, reverse=True))})?"
    r"(?P<scope>.*)", re.I,
)
VERBS = {
    "use": "uses", "uses": "uses", "used": "uses", "utilizes": "uses",
    "support": "supports", "supports": "supports", "supported": "supports",
    "require": "requires", "requires": "requires", "required": "requires",
    "improve": "improves", "improves": "improves", "improved": "improves",
    "reduce": "reduces", "reduces": "reduces", "reduced": "reduces",
    "increase": "increases", "increases": "increases", "increased": "increases",
    "power": "powers", "powers": "powers", "powered": "powers",
    "produce": "produces", "produces": "produces", "produced": "produces",
    "evaluate": "analyzes", "evaluates": "analyzes", "evaluated": "analyzes",
    "measure": "analyzes", "measures": "analyzes", "measured": "analyzes",
}
ASSERTION = re.compile(
    r"(?P<subject>.+?)\s+(?:(?P<modal>may|might|could|can|would|should)\s+|(?P<aux>does|do|did)\s+)?"
    rf"(?:(?P<negation>not|never)\s+)?(?P<verb>{'|'.join(VERBS)})\b\s+(?P<object>.+)", re.I,
)
NON_ENTITY = re.compile(r'\b(?:it|they|this|these|there|those|no|not|never|reported|says|claims)\b|[,"“”:]', re.I)


@dataclass(frozen=True, slots=True)
class Claim:
    subject: Term
    predicate: str
    object: Term
    scope: str
    past: bool = False
    value: Decimal | None = None
    unit: str = ""
    positive: bool = True
    qualification: str = ""
    operation: str = ""

    @property
    def key(self) -> tuple[Term, str, Term]:
        return self.subject, self.predicate, self.object


def sentence_spans(text: str) -> Iterator[tuple[int, int]]:
    start = 0
    for boundary in SENTENCE_BREAK.finditer(text):
        yield start, boundary.start()
        start = boundary.end()
    yield start, len(text)


def entity(text: str, aliases: dict[Term, Term]) -> Term:
    value = token_values(text)
    if not 1 <= len(value) <= 8 or NON_ENTITY.search(text):
        return ()
    if any(token in VERBS for token in value):
        return ()
    return aliases.get(value, value)


def canonical_scope(text: str) -> str:
    return normalize("NFKC", text.strip()).casefold()


def parse_claim(quote: str, aliases: dict[Term, Term]) -> Claim | None:
    sentence = " ".join(quote.split()).rstrip(".")
    if COMPOUND.search(sentence):
        return None
    if match := METRIC.fullmatch(sentence):
        subject = entity(match["subject"], aliases)
        scope = match["scope"]
        if subject and (not scope or SCOPE_START.match(scope)):
            return Claim(
                subject=subject, predicate="reports", object=token_values(match["metric"]), scope=canonical_scope(scope),
                past=match["verb"].casefold() in {"was", "were", "measured"},
                value=Decimal(match["value"]), unit=UNITS.get((match["unit"] or "").casefold(), ""),
                qualification=" ".join(part.casefold() for part in (match["modal"], match["precision"]) if part),
            )
        return None
    if match := ASSERTION.fullmatch(sentence):
        # Keep the scope text attached to the claim and out of the object identity.
        parts = SCOPE_START.split(match["object"], maxsplit=1)
        subject, target = entity(match["subject"], aliases), entity(parts[0], aliases)
        verb = match["verb"].casefold()
        if subject and target and subject != target:
            return Claim(
                subject, VERBS[verb], target, canonical_scope(parts[1]) if len(parts) > 1 else "",
                past=(match["aux"] or "").casefold() == "did" or verb.endswith("ed"),
                positive=match["negation"] is None, qualification=(match["modal"] or "").casefold(),
                operation="evaluation" if verb.startswith("evaluat") else "measurement" if verb.startswith("measur") else "",
            )
    return None


def classify_pair(left: Claim, right: Claim) -> tuple[ComparisonKind, str]:
    if left.scope != right.scope or (not left.scope and left.past != right.past):
        return "related", "The excerpts state different scopes or give different amounts of context."
    if left.unit != right.unit:
        return "related", "The reported values use different units."
    if left.operation != right.operation:
        return "related", "The excerpts describe different evaluation actions."
    if left.qualification != right.qualification:
        return "qualification", "The excerpts express different levels of certainty or precision."
    differs = left.positive != right.positive or left.value != right.value
    if left.value is not None and (not left.scope or not left.unit):
        return "related", "A common scope or unit is missing from the excerpts."
    if differs and left.qualification:
        return "related", "The values or wording differ, and the stated context leaves the comparison uncertain."
    if left.value != right.value:
        return "difference", "The excerpts report different values under the same stated scope."
    if left.positive != right.positive:
        return "difference", "One excerpt affirms the relationship and the other denies it."
    return "agreement", "The excerpts make the same claim under the stated scope."
