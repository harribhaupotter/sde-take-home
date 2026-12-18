"""Match a free-text question to FAQ entries, or say that none answers it.

Deterministic word matching: normalise words (lower case, light stemming, a synonym map
for how teens and parents actually ask), weight rare words higher (IDF), and score each
FAQ by how much of the query its question and answer cover. Below the threshold nothing is
returned: a weak match is not presented as an answer.

Superseded duplicates are never indexed. Internal FAQs are scored but only returned to
coaches; if the best match is one the caller may not read, the search returns nothing rather
than the next-best entry, which would answer a different question. A teen or parent therefore
gets the same "no match" for an internal topic as for an unknown one.
"""

import math
import re
from dataclasses import dataclass

from app.data import Faq

THRESHOLD = 0.5  # share of the query weight a FAQ must cover; chosen by grid search on tests/evals (README)
MIN_EVIDENCE = 2.0  # IDF weight the FAQ's question must share with the query; one common word is not enough
UNKNOWN_WORD_WEIGHT = 2.5
RELATIVE_CUTOFF = 0.75  # further results must score at least this share of the best one
MAX_RESULTS = 3

STOPWORDS = set(
    """a an the is are was were be been am do does did doing done i me my mine we us our you your yours he him
    his she her it its they them their this that these those of to in on at by for with about from as into
    and or but if so than then there here what which who whom whose when where why how can could would should
    will shall may might must have has had get got any some all please tell know want need r u ur pls plz
    just also much many more most one ones thing things way lot actually really basically possible another
    yesterday today tomorrow now till until""".split()
)

PHRASES = {
    "money back": "refund",
    "pay back": "refund",
    "second child": "sibling",
    "more than one child": "sibling",
    "new year": "winter",
    "how long": "duration",
    "how many minutes": "duration",
    "time zone": "timezone",
    "what time": "hour",
    "change the time": "reschedule",
    "change time": "reschedule",
    "change the date": "reschedule",
    "another time": "reschedule",
    "another day": "reschedule",
    "different time": "reschedule",
    "show up": "attend",
    "take a break": "pause",
    "time off": "pause",
    "check in": "checkin",
    "check-in": "checkin",
    "one on one": "session",
    "1on1": "session",
    "1-on-1": "session",
}

SYNONYMS = {
    # rescheduling
    "move": "reschedule",
    "shift": "reschedule",
    "postpone": "reschedule",
    "prepone": "reschedule",
    "rebook": "reschedule",
    "rearrange": "reschedule",
    "reschedul": "reschedule",
    # sessions
    "class": "session",
    "classe": "session",
    "meeting": "session",
    "lesson": "session",
    "meet": "session",
    # length
    "length": "duration",
    "minute": "duration",
    "min": "duration",
    "long": "duration",
    # money
    "reimburse": "refund",
    "reimbursement": "refund",
    "repay": "refund",
    "pay": "payment",
    "paying": "payment",
    "instalment": "payment",
    "installment": "payment",
    "emi": "payment",
    "upi": "payment",
    "card": "payment",
    "concession": "discount",
    "offer": "discount",
    "brother": "sibling",
    "sister": "sibling",
    "twin": "sibling",
    # absence
    "skip": "miss",
    "skipp": "miss",
    "absent": "miss",
    "bunk": "miss",
    "attend": "miss",
    # people
    "mom": "parent",
    "dad": "parent",
    "mother": "parent",
    "father": "parent",
    "child": "student",
    "kid": "student",
    "son": "student",
    "daughter": "student",
    "teen": "student",
    # contact
    "reach": "contact",
    "talk": "contact",
    "text": "contact",
    "ping": "contact",
    "message": "contact",
    # app
    "install": "download",
    # change of mentor
    "different": "change",
    "new": "change",
    "switch": "change",
    "replace": "change",
    "swap": "change",
    # visibility of data
    "see": "visible",
    "access": "visible",
    "view": "visible",
    "open": "hour",
    "timing": "hour",
    # pause
    "freeze": "pause",
    "suspend": "pause",
    "hold": "pause",
    # winter break
    "christmas": "winter",
    "xmas": "winter",
    "holiday": "winter",
    "vacation": "winter",
    # privacy
    "privacy": "data",
    "information": "data",
    "info": "data",
    "secure": "protect",
    "safe": "protect",
    # university
    "college": "university",
    "uni": "university",
    "admission": "application",
    "apply": "application",
    "certification": "certificate",
    "track": "tracked",
    "monitor": "tracked",
    "programme": "program",
}


# Words that say what kind of question is asked, not what it is about ("the ___ policy", "when do
# ___ happen"). They count towards the score but are never a subject (see `subjects` in search):
# sharing only "policy" with an FAQ does not make "scholarship policy" the refund policy.
GENERIC_WORDS = """policy rule happen work detail held available accept allowed allow problem issue question
    option process procedure""".split()


def _stem(word: str) -> str:
    """Crude but idempotent suffix stripping: _stem(_stem(w)) == _stem(w)."""
    if len(word) > 4 and word.endswith("ies"):
        word = word[:-3] + "y"
    elif len(word) > 4 and word.endswith("es") and word[-3] in "sxz":
        word = word[:-2]
    elif len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        word = word[:-1]
    for suffix, min_len in (("ing", 6), ("able", 7), ("ed", 5)):
        if len(word) >= min_len and word.endswith(suffix):
            word = word[: -len(suffix)]
            break
    if len(word) > 3 and word.endswith("e"):  # pause / paused / pauses -> paus
        word = word[:-1]
    return word


def terms(text: str) -> list[str]:
    text = text.lower().replace("’", "'")
    for phrase, replacement in PHRASES.items():
        text = text.replace(phrase, f" {replacement} ")
    out = []
    for word in re.findall(r"[a-z0-9]+", text):
        if len(word) < 2 or word in STOPWORDS:
            continue
        word = _stem(SYNONYMS.get(word) or SYNONYMS.get(_stem(word)) or word)
        if word not in STOPWORDS:
            out.append(word)
    return out


@dataclass(frozen=True)
class _Doc:
    faq: Faq
    question: frozenset[str]
    answer: frozenset[str]


GENERIC = frozenset(_stem(w) for w in GENERIC_WORDS)


class FaqIndex:
    def __init__(self, faqs: list[Faq]):
        live = [f for f in faqs if f.superseded_by is None]
        self.docs = [_Doc(f, frozenset(terms(f.question)), frozenset(terms(f.answer))) for f in live]
        n = len(self.docs) or 1
        df: dict[str, int] = {}
        for d in self.docs:
            for t in d.question | d.answer:
                df[t] = df.get(t, 0) + 1
        self.idf = {t: math.log(1 + n / c) for t, c in df.items()}
        self.question_words = frozenset().union(*(d.question for d in self.docs))
        # A word no FAQ uses says little about which FAQ fits, but it does say the query is about
        # something extra; weigh it like a fairly common word rather than like the rarest one.
        self.unknown_idf = UNKNOWN_WORD_WEIGHT

    def search(self, query: str, audiences: set[str]) -> list[tuple[Faq, float]]:
        q = list(dict.fromkeys(terms(query)))
        if not q:
            return []
        weights = {t: self.idf.get(t, self.unknown_idf) for t in q}
        total = sum(weights.values())
        # Words that are the subject of some FAQ's question ("reschedule", "workshop"). If the query names
        # two such subjects, an FAQ about only one of them answers a different question.
        subjects = {t: w for t, w in weights.items() if t in self.question_words and t not in GENERIC}
        scored = []
        for d in self.docs:
            hit_q = sum(w for t, w in weights.items() if t in d.question)
            hit_a = sum(w for t, w in weights.items() if t in d.answer and t not in d.question)
            if hit_q < MIN_EVIDENCE:
                continue  # an answer that only shares words with the query does not answer it
            score = (hit_q + 0.6 * hit_a) / total
            covered = sum(w for t, w in subjects.items() if t in d.question | d.answer)
            if covered * 2 <= sum(subjects.values()):
                continue  # half or more of the subjects the query names are not in this FAQ
            if score >= THRESHOLD:
                scored.append((d.faq, round(score, 4)))
        scored.sort(key=lambda pair: (-pair[1], pair[0].faq_id))
        if not scored or scored[0][0].audience not in audiences:
            return []
        scored = [p for p in scored if p[0].audience in audiences]
        best = scored[0][1]
        return [p for p in scored if p[1] >= RELATIVE_CUTOFF * best][:MAX_RESULTS]
