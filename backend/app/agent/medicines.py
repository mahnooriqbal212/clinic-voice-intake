"""Medicine-name normalizer: the agent's tool for turning a medicine name as the patient said it into its
generic name.

No model call: a fixed list of common brand names and their generic names, plus Python's difflib for small
spelling slips ("panadole" -> "panadol"). Instant, free, and it never invents a medicine.

The patient's own words are always kept. A near spelling or a brand family match is marked "close" so the
doctor confirms it; an unknown name stays exactly as said, with no generic name.
The list is synthetic demonstration data: a pharmacist should review it before any real use.
"""

import difflib
import re

from app.agent.schemas import Medicine, MatchKind, MedicineMention

CLOSE_MATCH_CUTOFF = 0.8  # difflib similarity from 0 to 1; 0.8 allows about one slip in a five-letter name
MIN_CLOSE_MATCH_LENGTH = 5  # shorter names are too easy to confuse, so they must match exactly

# Brand names common in Pakistan -> generic name (all keys written the way clean_medicine_name writes them)
BRAND_TO_GENERIC: dict[str, str] = {
    "panadol": "paracetamol",
    "panadol extra": "paracetamol + caffeine",
    "calpol": "paracetamol",
    "brufen": "ibuprofen",
    "disprin": "aspirin",
    "loprin": "aspirin",
    "ponstan": "mefenamic acid",
    "voltral": "diclofenac",
    "synflex": "naproxen",
    "augmentin": "amoxicillin + clavulanic acid",
    "amoxil": "amoxicillin",
    "velosef": "cefradine",
    "klaricid": "clarithromycin",
    "ciproxin": "ciprofloxacin",
    "novidat": "ciprofloxacin",
    "flagyl": "metronidazole",
    "septran": "co-trimoxazole",
    "risek": "omeprazole",
    "nexum": "esomeprazole",
    "motilium": "domperidone",
    "gravinate": "dimenhydrinate",
    "softin": "loratadine",
    "zyrtec": "cetirizine",
    "rigix": "cetirizine",
    "avil": "pheniramine",
    "ventolin": "salbutamol",
    "glucophage": "metformin",
    "lipitor": "atorvastatin",
    "norvasc": "amlodipine",
    "concor": "bisoprolol",
    "lasix": "furosemide",
}
OTHER_NAMES: dict[str, str] = {"acetaminophen": "paracetamol"}  # same medicine, another country's name
EXTRA_GENERICS = frozenset({"insulin", "levothyroxine", "losartan"})
GENERIC_NAMES = frozenset(name for name in BRAND_TO_GENERIC.values() if "+" not in name) | EXTRA_GENERICS
# Every name the normalizer knows -> its generic name (a generic name maps to itself)
KNOWN_NAMES: dict[str, str] = {**{name: name for name in GENERIC_NAMES}, **OTHER_NAMES, **BRAND_TO_GENERIC}

# Words that describe the form or the dose, not the medicine (English and Roman Urdu)
FORM_WORDS = frozenset(
    {"tablet", "tablets", "tab", "tabs", "capsule", "capsules", "cap", "caps", "syrup", "injection", "drops",
     "cream", "ointment", "goli", "goliyan", "dawa", "dawai", "medicine", "mg", "ml", "mcg", "g"}
)
NOT_A_NAME_LETTER = re.compile(r"[^a-z\-]+")  # digits, punctuation and other scripts become spaces


def clean_medicine_name(name: str) -> str:
    """Lower-case Latin letters only, without dose numbers or form words: "Panadol 500mg Tablet" -> "panadol"."""
    words = NOT_A_NAME_LETTER.sub(" ", name.lower()).split()
    return " ".join(word for word in words if word not in FORM_WORDS)


def exact_generic(candidate: str) -> str | None:
    return KNOWN_NAMES.get(candidate)


def close_generic(candidate: str) -> str | None:
    """The generic name of the known name closest in spelling, if it is close enough."""
    if len(candidate) < MIN_CLOSE_MATCH_LENGTH:
        return None
    found = difflib.get_close_matches(candidate, KNOWN_NAMES, n=1, cutoff=CLOSE_MATCH_CUTOFF)
    return KNOWN_NAMES[found[0]] if found else None


def find_generic(cleaned: str) -> tuple[str | None, MatchKind]:
    """The generic name for a cleaned name, and how sure the match is.

    Only the whole name can match exactly. The first word alone ("panadol" in "panadol cf") or a near
    spelling is "close": a brand family can hold products with other ingredients.
    """
    if not cleaned:
        return None, MatchKind.NOT_RECOGNISED
    if generic := exact_generic(cleaned):
        return generic, MatchKind.EXACT
    first_word = cleaned.split()[0]
    candidates = dict.fromkeys((cleaned, first_word))  # keeps order, drops a repeat
    for candidate in candidates:
        if generic := exact_generic(candidate) or close_generic(candidate):
            return generic, MatchKind.CLOSE
    return None, MatchKind.NOT_RECOGNISED


def normalize_medicine(mention: MedicineMention) -> Medicine:
    """The mention with its generic name added, keeping the patient's own words, dose and frequency."""
    generic, match = find_generic(clean_medicine_name(mention.name))
    return Medicine(as_said=mention.name, generic=generic, match=match, dose=mention.dose, how_often=mention.how_often)


def normalize_medicines(mentions: list[MedicineMention]) -> list[Medicine]:
    return [normalize_medicine(mention) for mention in mentions]


def medicine_key(medicine: Medicine) -> str:
    """What makes two mentions the same medicine: the cleaned name, or the words as said when nothing is left."""
    return clean_medicine_name(medicine.as_said) or medicine.as_said.casefold()
