"""Détection automatique des données personnelles (100 % locale, par règles).

Repère noms, dates de naissance, adresses, n° de sécurité sociale, téléphones,
e-mails et identifiants dans le texte du PDF. Les noms et dates de naissance
trouvés près d'une étiquette (« Nom : », « né le »…) sont ensuite recherchés
partout ailleurs dans le document.

Le résultat est une liste de groupes (une valeur détectée + ses emplacements),
proposés à l'utilisateur qui les valide ou non.
"""
import re

import pymupdf

KINDS = {
    "nom": "Nom",
    "nom_possible": "Nom possible",
    "naissance": "Date de naissance",
    "adresse": "Adresse",
    "nir": "N° de sécurité sociale",
    "id": "Identifiant",
    "tel": "Téléphone",
    "email": "E-mail",
    "praticien": "Médecin",
}

# mots qui ne peuvent pas faire partie d'un nom (et arrêtent sa lecture)
STOP = ("nom|prénoms?|prenoms?|née?|nee|date|adresse|domicile|sexe|âge|age|tél|tel|téléphone|"
        "telephone|le|la|les|de|du|des|et|dr|docteur|pr|professeur|madame|monsieur|mme|mlle|m|"
        "mr|patient|patiente|service|médecin|medecin|assurée?|naissance|ville|code|ipp|ins|nir|"
        "lieu|épouse|epouse|ép|veuve|fils|fille|mail|e-mail|email|n°|motif|objet|courrier|"
        "compte|rendu|ordonnance|consultation|hôpital|hopital|clinique|cabinet|centre|identité|"
        "identite|concerne|usuel|famille|référence|reference|réf|ref|dossier|sejour|séjour|"
        "entrée|entree|sortie|hospitalisation|examen|prescripteur|correspondant|chu|ch")
STOP_RX = re.compile(rf"(?:{STOP}|d|van|von|ben|el)", re.I)

NAME_WORD = rf"(?!(?i:{STOP})\b)[A-ZÀ-Ý][\wÀ-ÿ'’\-]+"
PARTICLE = r"(?:de|du|des|de\s+la|d['’]|van|von|ben|el|le|la)"
# mots d'un nom séparés par des espaces simples (une tabulation = autre colonne)
NAME = rf"((?:{PARTICLE} *)?{NAME_WORD}(?:(?: +{PARTICLE})? +{NAME_WORD}){{0,3}})"
NAME_LABELS = (r"nom(?:\s+(?:de\s+naissance|d['’]usage|usuel|de\s+famille|marital|patronymique))?"
               r"(?:\s*[/,\-]\s*prénoms?)?|prénoms?|prenoms?|identité|identite|concerne|"
               r"patiente?|patient\(e\)|assurée?|assuré\(e\)|bénéficiaire|beneficiaire|enfant|"
               r"madame|mademoiselle|monsieur|mme|mlle|mr|épouse|epouse|ép|veuve|née|nee|né\(e\)")
MONTHS = ("janvier|février|fevrier|mars|avril|mai|juin|juillet|août|aout|septembre|"
          "octobre|novembre|décembre|decembre")
DATE = rf"(\d{{1,2}}\s?[/.\-]\s?\d{{1,2}}\s?[/.\-]\s?\d{{2,4}}|\d{{1,2}}(?:er)?\s+(?i:{MONTHS})\s+\d{{4}})"
AGE_DOB = rf"{DATE}[ \t]*\([ \t]*\d{{1,3}}[ \t]*(?i:ans)?[ \t]*\)"
STREET = ("rue|avenue|av\\.?|boulevard|bd|chemin|allée|allee|impasse|place|route|rte|quai|cours|"
          "square|résidence|residence|lotissement|lieu-dit|hameau|voie|passage|promenade|traverse|"
          "montée|faubourg|cité|cite|domaine|parc|sentier|clos")

# (catégorie, expression, n° du groupe à masquer, proposé par défaut)
RULES = [
    ("nom", rf"(?i:\b(?:{NAME_LABELS}))(?![a-zà-ÿ])\.?\s*[:\-]?\s*(?i:(?:de\s+)?(?:mme|mr|m\.|madame|monsieur)\s+)?{NAME}", 1, True),
    ("nom", rf"\bM\.?[ \t]+(?=[A-ZÀ-Ý]{{2}}){NAME}", 1, True),
    # NOM Prénom (nom en majuscules suivi d'un prénom) : proposé mais pas activé
    ("nom_possible", r"\b([A-ZÀ-Ý]{2,}(?:[\-' ][A-ZÀ-Ý]{2,})? +[A-ZÀ-Ý][a-zà-ÿ]+(?:-[A-ZÀ-Ý][a-zà-ÿ]+)?)\b", 1, False),
    ("praticien", rf"(?i:\b(?:dr|docteur|pr|professeur))\.?\s+{NAME}", 1, False),
    ("naissance", rf"(?i:\bn[ée]e?(?:\(e\))?\s+le|date\s+de\s+naissance|\bddn|\bnaissance)"
                  rf"\s*[:\-]?\s*(?i:le\s+)?{DATE}", 1, True),
    # date suivie de l'âge entre parenthèses, ex. « 12/03/1958 (68) » (rapports prisma…)
    ("naissance", AGE_DOB, 1, True),
    ("adresse", rf"(?i:\b(?:(?:adresse|demeurant(?:\s+au)?)\s*[:\-]?|domicile\s*:))\s*([^\n\t]{{3,80}})", 1, True),
    ("adresse", rf"(\b\d{{1,4}}(?:\s?(?i:bis|ter))?\s*,?\s+(?i:{STREET})\b[^\n\t]{{1,60}})", 1, True),
    ("adresse", r"(\b(?:[0-8]\d|9[0-8])\s?\d{3} +[A-ZÀ-Ý][A-Za-zÀ-ÿ'’\- ]{1,40}(?: +(?i:cedex)(?: +\d+)?)?)", 1, True),
    ("nir", r"(\b[12]\s?\d{2}\s?(?:0[1-9]|1[0-2]|[2-9]\d)\s?(?:\d{2}|2[ABab])\s?\d{3}\s?\d{3}(?:\s?\d{2})?\b)", 1, True),
    ("id", r"(?i:\b(?:ipp|nip|iep|ins|matricule|id(?:entifiant)?\s+patient|n°\s*(?:de\s+)?(?:dossier|patient|séjour|sejour|"
           r"adhérent|adherent|assuré|assure|sécurité\s+sociale|securite\s+sociale|ss|ins)))"
           r"\s*[:\-]?\s*([A-Z0-9][A-Z0-9./\-]{3,}(?:[ \t]\d{2,})*)", 1, True),
    ("tel", r"((?:(?:\+|00)33\s?(?:\(0\)\s?)?|\b0)[1-9](?:[\s.\-]?\d{2}){4})\b", 1, True),
    ("email", r"([\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+)", 1, True),
]
RULES = [(k, re.compile(rx), g, d) for k, rx, g, d in RULES]
AGE_DOB_RX = re.compile(AGE_DOB)
NAME_WORD_RX = re.compile(NAME_WORD)


def norm(word):
    return word.strip(".,;:()[]{}\"'«»’").casefold()


def is_stop(word):
    return bool(STOP_RX.fullmatch(norm(word)))


def page_text(page):
    """Texte de la page reconstitué ligne visuelle par ligne visuelle.

    Les mots alignés horizontalement sont réunis même s'ils appartiennent à des
    blocs différents du PDF (tableaux « Nom : | DUPONT »). Un grand espace entre
    deux mots devient une tabulation (changement de colonne).
    Renvoie le texte et la position (début, fin, rectangle, ligne) de chaque mot.
    """
    rows = []
    for x0, y0, x1, y1, w, *_ in sorted(page.get_text("words"), key=lambda t: (t[1] + t[3]) / 2):
        rect = pymupdf.Rect(x0, y0, x1, y1)
        cy = (y0 + y1) / 2
        row = rows[-1] if rows else None
        if row and abs(cy - row["cy"]) < max(rect.height, row["h"]) * 0.45:
            row["words"].append((w, rect))
        else:
            rows.append({"cy": cy, "h": rect.height, "words": [(w, rect)]})
    text, spans = "", []
    for i, row in enumerate(rows):
        if i:
            text += "\n"
        prev = None
        for w, rect in sorted(row["words"], key=lambda t: t[1].x0):
            if prev is not None:
                text += "\t" if rect.x0 - prev.x1 > rect.height * 1.2 else " "
            spans.append((len(text), len(text) + len(w), rect, i))
            text += w
            prev = rect
    return text, spans


def span_rects(spans, start, end):
    """Rectangles (un par ligne) couvrant les mots touchés par [start, end)."""
    lines = {}
    for s, e, rect, line in spans:
        if s < end and e > start:
            lines[line] = lines[line] | rect if line in lines else pymupdf.Rect(rect)
    return list(lines.values())


def name_above(text, spans, pos):
    """Mots du nom écrit juste au-dessus de la position `pos`, dans la même colonne.

    Pour les rapports sans étiquette où la date de naissance (âge) est écrite
    sous « NOM PRÉNOM ». Renvoie [] si la ligne du dessus ne ressemble pas à un nom.
    """
    first = next((sp for sp in spans if sp[1] > pos), None)
    if not first or first[3] == 0:
        return []
    above = [sp for sp in spans if sp[3] == first[3] - 1]
    segments = []
    for sp in above:   # mots séparés par une tabulation = colonnes différentes
        if segments and text[segments[-1][-1][1]:sp[0]] == " ":
            segments[-1].append(sp)
        else:
            segments.append([sp])
    seg = min(segments, key=lambda s: abs(s[0][2].x0 - first[2].x0))
    words = [text[s:e] for s, e, *_ in seg]
    if not 1 <= len(words) <= 4 or any(not NAME_WORD_RX.fullmatch(w) or re.search(r"\d", w) for w in words):
        return []
    return [w for w in words if not is_stop(w)]


def detect(doc):
    groups = {}

    def add(kind, value, page_no, rect, on):
        g = groups.setdefault((kind, norm(value)),
                              {"kind": kind, "label": KINDS[kind], "value": value, "on": on, "hits": []})
        key = (page_no, round(rect.x0), round(rect.y0), round(rect.x1), round(rect.y1))
        if key not in {h[0] for h in g["hits"]}:
            g["hits"].append((key, page_no, rect))

    names, dates, possible = {}, {}, []
    has_text = False
    for page in doc:
        text, spans = page_text(page)
        has_text = has_text or bool(spans)
        for kind, rx, gi, on in RULES:
            for m in rx.finditer(text):
                value = " ".join(m.group(gi).split())
                if kind == "id" and not re.search(r"\d", value):
                    continue
                if kind == "nom":
                    for tok in value.split():
                        if len(norm(tok)) >= 2 and not is_stop(tok):
                            names.setdefault(norm(tok), tok)
                    continue
                if kind == "nom_possible":
                    if not any(is_stop(t) for t in value.split()):
                        possible.append((value, page.number, span_rects(spans, *m.span(gi))))
                    continue
                if kind == "naissance" and " " not in value:
                    dates.setdefault(norm(value), value)
                for r in span_rects(spans, *m.span(gi)):
                    add(kind, value, page.number, r, on)
        for m in AGE_DOB_RX.finditer(text):
            for tok in name_above(text, spans, m.start()):
                if len(norm(tok)) >= 2:
                    names.setdefault(norm(tok), tok)

    # « NOM Prénom » non étiqueté : proposé seulement s'il n'est pas déjà un nom connu
    for value, page_no, rects in possible:
        if not all(norm(t) in names for t in value.split()):
            for r in rects:
                add("nom_possible", value, page_no, r, False)

    # chaque nom / date de naissance trouvé est cherché partout dans le document
    for page in doc:
        for x0, y0, x1, y1, w, *_ in page.get_text("words"):
            key = norm(w)
            if key in names:
                add("nom", names[key], page.number, pymupdf.Rect(x0, y0, x1, y1), True)
            elif key in dates:
                add("naissance", dates[key], page.number, pymupdf.Rect(x0, y0, x1, y1), True)

    order = list(KINDS)
    result = []
    for g in sorted(groups.values(), key=lambda g: (order.index(g["kind"]), g["value"].casefold())):
        hits = []
        for _, page_no, rect in g["hits"]:
            # coordonnées « affichées » (page tournée) pour l'interface
            hits.append({"page": page_no, "r": list(rect * doc[page_no].rotation_matrix)})
        result.append({"kind": g["kind"], "label": g["label"], "value": g["value"],
                       "on": g["on"], "hits": hits})
    return {"groups": result, "has_text": has_text}
