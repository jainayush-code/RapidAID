"""Warning signs found by a list of words, in English, Hindi and Hindi in Latin letters.

It is quick, free and works without a network, so it runs while the SOS is being saved. It
understands nothing: it misses what is said in other words, which is why a language model can be
added. Measure any change with: python -m app.triage.evaluate
"""

import re
import unicodedata

from app.incidents.domain import Severity
from app.triage.domain import Opinion, Sign

P1, P2 = Severity.P1, Severity.P2

# Said to calm down, not to alarm: "no chest pain", "not unconscious", "behosh nahi".
DENIED = re.compile(
    r"\b(?:no|not|never|without|isn t|is not)\s+(?:any\s+)?"
    r"(?:unconscious|chest pain|bleeding|head injury|breathing (?:problem|trouble)|seizure)\b"
    r"|\bbehosh nahi\b|\b(?:chest pain|seene mein dard|chhati mein dard|khoon)\s*(?:bhi\s+)?nahi\b"
    r"|बेहोश नहीं|(?:सीने|छाती) में दर्द(?: भी)? नहीं"
    r"|\bbreathing is (?:fine|ok|okay|normal)\b|\bsaans (?:bilkul )?theek\b|सांस (?:बिल्कुल )?ठीक"
)

SIGNS: list[tuple[Severity, Sign, str]] = [
    (
        P1,
        Sign.NOT_RESPONDING,
        r"\bunconscious\b|\b(?:not|isn t|stopped|no longer) (?:\w+ )?(?:responding|respond|"
        r"answering|talking|moving|waking)\b|\bno (?:response|pulse)\b|\bdoes not move\b"
        r"|\bbol nahi raha\b|\bcollapsed\b"
        r"|\b(?:cannot|can t|won t|not able to) wake\b|\bfind a pulse\b|\bkeeps fainting\b"
        r"|\bbehosh\b|\bhosh (?:nahi|mein nahi)\b|\b(?:jawab|response) nahi\b|\bpulse nahi\b"
        r"|\bhil nahi\b|\baankhen? nahi khol|\buth nahi raha\b"
        r"|बेहोश|होश (?:में )?नहीं|जवाब नहीं|नब्ज नहीं|हिल नहीं|बोलना बंद|आंखें? नहीं खोल",
    ),
    (
        P1,
        Sign.NOT_BREATHING,
        r"\b(?:not|stopped|isn t) breathing\b|\b(?:can|could) ?(?:not|t|hardly|barely) breathe\b"
        r"|\bgasping\b|\b(?:lips|face|mouth)\b.{0,25}\bblue\b|\bblue\b.{0,20}\b(?:lips|face|mouth)\b"
        r"|\bsaans (?:nahi|ruk|band)|\bnee?l[aei] (?:ho|pad)|\bajeeb saans\b"
        r"|सांस (?:नहीं|रुक|बंद)|नील[ाेी] (?:हो|पड़)",
    ),
    (
        P1,
        Sign.CHOKING,
        r"\bchok(?:ing|ed)\b|\bthroat\b.{0,20}\bclos|\bstuck in (?:his|her|the) throat\b"
        r"|\bgal[ae]\b.{0,25}\b(?:phas|band|suj|sooj)|गल[ाे].{0,25}(?:फंस|सूज|बंद)",
    ),
    (
        P1,
        Sign.SEVERE_BLEEDING,
        r"\bblood\b.{0,15}\b(?:spurting|gushing|pouring)\b|\b(?:stabbed|gunshot|shot in)\b"
        r"|\bkhoon ki dhaar\b|\bchaku\b|\bgoli lag|खून की धार|चाकू|गोली लगी",
    ),
    (
        P1,
        Sign.SEIZURE,
        r"\b(?:seizure|fits?|convulsion)\b.{0,40}\bnot stopp|\b(?:daura|fits)\b.{0,25}\bruk nahi"
        r"|दौरा.{0,30}रुक (?:ही )?नहीं",
    ),
    (
        P2,
        Sign.CHEST_PAIN,
        r"\bchest pain\b|\b(?:pain|pressure|tight\w*|heav\w+)\b.{0,15}\bchest\b"
        r"|\bheart attack\b|\b(?:seene|chhati|chest)\b.{0,20}\b(?:dard|jakdan|bhaari|dabav)"
        r"|(?:सीने|छाती).{0,15}(?:दर्द|जकड़न|भारी|दबाव)",
    ),
    (
        P2,
        Sign.STROKE,
        r"\bstroke\b|\b(?:face|mouth)\b.{0,15}\bdroop|\bslurred\b|\bparaly"
        r"|\b(?:cannot|can t) (?:lift|move)\b.{0,20}\b(?:arm|leg|side)\b|\blakwa\b"
        r"|\bmu[hn]h?\b.{0,20}\btedha\b|\bhaath\b.{0,15}\buth nahi|लकवा|मुंह.{0,15}टेढ़ा"
        r"|हाथ.{0,15}उठ नहीं",
    ),
    (
        P2,
        Sign.SEVERE_BLEEDING,
        r"\b(?:lot of|heavy|heavily|too much)\b.{0,10}\b(?:blood|bleeding)\b|\bbleeding a lot\b"
        r"|\bvomiting blood\b|\bsoaked\b.{0,15}\bblood\b|\bbahut (?:zyada )?(?:khoon|bleeding)\b"
        r"|\bkhoon ki ulti\b|\bkhoon se bh?ee?g|बहुत खून|खून की उल्टी|खून से भीग",
    ),
    (
        P2,
        Sign.SEIZURE,
        r"\bseizure\b|\bhad a fit\b|\bfits\b|\bconvulsion|\bmirgi\b|\bdaura\b|दौरा|मिर्गी",
    ),
    (
        P2,
        Sign.HEAD_INJURY,
        r"\b(?:hit|injur\w+)\b.{0,10}\bhead\b|\bsir ke bal\b|\bsir pe (?:gehri )?chot\b(?! nahi)"
        r"|\bneck\b.{0,20}\b(?:injur|bad pain|dard)|सिर के बल|सिर (?:में|पर) (?:गहरी )?चोट(?! नहीं)"
        r"|\b(?:severe|worst|bhayanak)\b.{0,10}\b(?:headache|sir dard)|भयानक सिरदर्द",
    ),
    (
        P2,
        Sign.SERIOUS_INJURY,
        r"\bbone\b.{0,15}\b(?:sticking|out)\b|\b(?:cut off|amputat)|\bboiling\b|\bsevere burn"
        r"|\bfell from\b.{0,15}\b(?:floor|roof|building)\b|\bdeep cut\b|\btrapped\b"
        r"|\bhaddi bah?ar\b|\bubalta\b|\balag ho gayi\b|\bgehri (?:kat|chot)|\bphasa hai\b"
        r"|हड्डी बाहर|खौलता|उबलता|अलग हो गई|गहरी (?:कट|चोट)|फंसा है",
    ),
    (
        P2,
        Sign.POISONING,
        r"\b(?:snake|scorpion)\b|\bpoison|\boverdose\b|\bsleeping pills\b"
        r"|\b(?:drank|swallowed)\b.{0,20}\b(?:cleaner|acid|bleach|kerosene|phenyl)\b"
        r"|\bsaanp\b|\bzeh?a?r\b|\b(?:phenyl|tezaab|acid)\b.{0,10}\bpee?\b|\bneend ki goli"
        r"|सांप|जहर|नींद की.{0,15}गोली|फिनाइल|तेजाब",
    ),
    (
        P2,
        Sign.PREGNANCY,
        r"\b(?:labou?r pain|water (?:has )?(?:broken|broke|break))"
        r"|\bpregnant\b.{0,30}\b(?:bleed|pain)"
        r"|\bdelivery hone wali\b|प्रसव|पानी टूट",
    ),
    (
        P2,
        Sign.BREATHLESS,
        r"\bbreathless\b|\bshort(?:ness)? of breath\b|\b(?:trouble|difficulty) breathing\b"
        r"|\basthma\b|\bsaans phool|सांस फूल|दम[ेा] का",
    ),
]
# A high fever or not feeding is serious in a small baby, and common in an adult.
SMALL_BABY = re.compile(
    r"\b(?:newborn|(?:baby|infant)\b.{0,20}\b(?:days?|weeks?|months?)|(?:days?|weeks?|months?) old"
    r"|(?:din|hafte|mahine) ka|mahine ke b(?:aby|achch))|नवजात|(?:दिन|हफ्ते|महीने) (?:का|के|की) बच्च"
)
SICK = re.compile(
    r"\bfever\b|\bnot feed|\bwon t feed\b|\bbukhar\b|\bdoodh nahi\b|\bfloppy\b|बुखार|दूध नहीं"
)
COMPILED = [(severity, sign, re.compile(pattern)) for severity, sign, pattern in SIGNS]


def simplify(text: str) -> str:
    """One spelling for what people write in several ways."""
    text = unicodedata.normalize("NFC", text.lower()).replace("ँ", "ं")
    text = re.sub(r"[^\w\s\u0900-\u097f]", " ", text)
    return " ".join(text.split())


def second_opinion(note: str | None) -> Opinion | None:
    if not note:
        return None
    text = DENIED.sub(" ", simplify(note))
    for severity, sign, pattern in COMPILED:  # the most serious signs come first
        if pattern.search(text):
            return Opinion(severity, sign)
    if SMALL_BABY.search(text) and SICK.search(text):
        return Opinion(P2, Sign.SICK_BABY)
    return None
