"""Keyword/regex extraction from title + description (diacritics removed, lower case).

extract(text) -> dict with the fields below; None means "not mentioned".
Validated against hand labels with scripts/eval_text_features.py.
"""
import re

from unidecode import unidecode

NUM_WORDS = {"o": 1, "un": 1, "una": 1, "doua": 2, "doi": 2, "trei": 3, "patru": 4, "cinci": 5}
NUM = r"(\d{1,2}|o|un|una|doua|doi|trei|patru|cinci)"


def norm(text):
    t = re.sub(r"<[^>]+>", " ", text or "")  # descriptions contain HTML (<p>, <br/>, <li>)
    t = re.sub(r"&[a-z]+;|&#\d+;", " ", t)
    t = unidecode(t).lower()
    return re.sub(r"\s+", " ", t)


def _num(s):
    return int(s) if s.isdigit() else NUM_WORDS.get(s)


def _neg(t, start, words=("fara", "nu are", "nu exista", "lipsa")):
    pre = t[max(0, start - 20):start]
    return any(w in pre for w in words)


def bathrooms(t):
    m = re.search(NUM + r"\s*(?:bai|bai complete|grupuri sanitare|bai si)\b", t)
    if m:
        n = _num(m.group(1))
        if n and 1 <= n <= 5:
            return n
    if re.search(r"\bbaie (?:si|\+) (?:grup sanitar|wc|toaleta|baie de serviciu)|\bdoua grupuri sanitare|\b2 grupuri", t):
        return 2
    if re.search(r"\b(?:o |1 )?baie\b|grup sanitar", t):
        return 1
    return None


def balcony(t):
    for m in re.finditer(r"\b(balcon\w*|logi[ae]\w*|terasa\w*)", t):
        if not _neg(t, m.start()):
            return 1
    if re.search(r"fara balcon", t):
        return 0
    return None


def parking(t):
    for m in re.finditer(r"loc(?:ul)? de parcare|parcare (?:subterana|privata|proprie|inclusa|in curte|cu bariera)|\bgaraj\w*|boxa si parcare|parcare\s+(?:si|\+)\s+boxa", t):
        if not _neg(t, m.start()):
            return 1
    return None


def heating(t):
    if re.search(r"centrala (?:termica )?(?:proprie|pe gaz|individuala|de apartament)|\bcentrala termica\b|\bct proprie|centrala (?:noua|viessmann|vaillant|ariston|buderus|bosch|immergas|protherm)", t):
        return "gas"
    if re.search(r"termoficare|radet|termoenergetica|\bcet\b|termo ?urban|incalzire centralizata|agent termic", t):
        return "urban"
    if re.search(r"pompa de caldura|incalzire (?:in pardoseala|electrica)|pardoseala incalzita", t):
        return "other"
    return None


def compartimentare(t):
    if re.search(r"semi[- ]?decomandat", t):
        return "semidetached"
    if re.search(r"\bnedecomandat", t):
        return "nondetached"
    if re.search(r"\bcircular", t):
        return "circular"
    if re.search(r"\bdecomandat", t):
        return "detached"
    return None


def year(t):
    for m in re.finditer(r"(?:construi\w*|constructie|bloc(?:ul)?|an(?:ul)?(?: de)? constructie|edificat|din anul|receptionat\w*|finalizat\w*|dat in folosinta)\D{0,25}((?:19[3-9]|20[0-2])\d)\b", t):
        return int(m.group(1))
    m = re.search(r"\b(?:bloc|constructie|cladire)\s+(?:din|construit in)\s+(?:anii\s+)?((?:19[3-9]|20[0-2])\d)", t)
    if m:
        return int(m.group(1))
    return None


def year_band_hint(t):
    """Band words without an exact year: 'bloc vechi/interbelic', 'bloc nou', 'dupa 2000'."""
    if re.search(r"interbelic|antebelic|bloc vechi|inainte de 1977|construit inainte de cutremur", t):
        return "inainte-de-1977"
    if re.search(r"dupa (?:anul )?(?:1977|cutremur)", t):
        return "1977-1990"
    if re.search(r"bloc nou|constructie noua|imobil nou|ansamblu rezidential|dezvoltator|predare la cheie", t):
        return "dupa-2000"
    return None


def floor(t):
    if re.search(r"\bparter(?:ul)?\b", t) and not re.search(r"parter (?:comercial|cu spatii)", t):
        fl = 0
    else:
        fl = None
    tot2 = re.search(r"\b(?:bloc|imobil|cladire)\w*\s+(?:cu|de)\s+(\d{1,2})\s+(?:etaje|nivele|niveluri)", t)
    m = re.search(r"\b(?:etaj(?:ul)?|et\.?)\s*:?\s*(\d{1,2})\s*(?:/|din)\s*(\d{1,2})\b", t)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.search(r"\b(?:etaj(?:ul)?|et\.?)\s*:?\s*(\d{1,2})\b", t)
    tot = re.search(r"\b(?:p|parter|s\+p|d\+p)\s*\+\s*(\d{1,2})\s*(?:e|etaje)?\b", t)
    total = int(tot.group(1)) if tot else (int(tot2.group(1)) if tot2 else None)
    if m:
        return int(m.group(1)), total
    return fl, total


def surface(t):
    m = re.search(r"(\d{2,3}(?:[.,]\d{1,2})?)\s*(?:mp|m2|m²|metri patrati)\s*(?:util|utili|suprafata utila)", t)
    if not m:
        m = re.search(r"suprafata utila\D{0,15}(\d{2,3}(?:[.,]\d{1,2})?)", t)
    if not m:
        m = re.search(r"suprafata(?: totala| construita| de| locuibila)?\s*:?\s*(?:de\s*)?(\d{2,3}(?:[.,]\d{1,2})?)\s*(?:mp|m2|m²)", t)
    if not m:  # first bare "NN mp" that is not a balcony / terrace / plot
        for c in re.finditer(r"(\d{2,3}(?:[.,]\d{1,2})?)\s*(?:mp|m2|m²)\b", t):
            if not re.search(r"(balcon|terasa|teren|curte|gradina|boxa|logie)\w*\W{0,3}(?:de\s*)?$", t[max(0, c.start() - 15):c.start()]):
                m = c
                break
    if m:
        v = float(m.group(1).replace(",", "."))
        return v if 10 <= v <= 500 else None
    return None


def new_build(t):
    if re.search(r"ansamblu\w* rezidential|complex\w* (?:rezidential|nou)|\bresidence\b|\bdezvoltator|(?:bloc|imobil|cladire)\w* nou|constructie noua|in constructie|finalizare (?:in )?202|predare 202|tva inclus|comision 0", t):
        return 1
    y = year(t)
    return 1 if y and y >= 2020 else None


def seismic_mention(t):
    if re.search(r"bulin\w* rosi|risc seismic (?:i|1|clasa i\b)|clasa (?:i|1) de risc", t):
        return "risk"
    if re.search(r"consolidat|fara risc seismic|nu (?:are|este) (?:cu )?bulin|nu are risc", t):
        return "safe_or_consolidated"
    if re.search(r"risc seismic|bulin", t):
        return "mentioned"
    return None


STREET = r"(?:strada|str\.?|bulevardul|bd\.?|bdul\.?|b-dul|calea|cal\.|soseaua|sos\.?|aleea|al\.|splaiul|intrarea|piata)"


def address(t):
    """Street + number when written in the text ('str. Academiei nr. 15'). Used only for seismic matching."""
    m = re.search(STREET + r"\s+([a-z][a-z .\-]{2,40}?)\s*(?:,\s*)?(?:nr\.?|numarul)\s*(\d{1,4}[a-z]?)\b", t)
    if m:
        return f"{m.group(1).strip()} {m.group(2)}"
    return None


def extract(title, description):
    t = norm(f"{title or ''}. {description or ''}")
    fl, tot = floor(t)
    return {
        "txt_n_bathrooms": bathrooms(t),
        "txt_has_balcony": balcony(t),
        "txt_has_parking": parking(t),
        "txt_heating": heating(t),
        "txt_compartimentare": compartimentare(t),
        "txt_year": year(t),
        "txt_year_band": year_band_hint(t),
        "txt_floor": fl,
        "txt_total_floors": tot,
        "txt_surface": surface(t),
        "txt_new_build": new_build(t),
        "txt_seismic": seismic_mention(t),
        "txt_address": address(t),
    }
