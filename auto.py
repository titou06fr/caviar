"""Propositions de caviardage d'un document, préférences comprises.

Réunit, pour un PDF ouvert :
  - la détection automatique (detect.py), corrigée par les préférences apprises
    (catégories activées/désactivées, valeurs ignorées) ;
  - les mots que l'utilisateur veut toujours caviarder ;
  - les zones des modèles de rapport reconnus (même mise en page) ;
  - les images (signatures, tampons, codes-barres…), proposées sans être activées.

Utilisé par l'interface et par le traitement par lot automatique, pour que les
deux appliquent exactement les mêmes règles.
"""
import hashlib
import re
from datetime import date

import pymupdf

from detect import detect, norm

EXTRA_LABELS = {"perso": "Mot personnel", "modele": "Modèle", "image": "Image"}

# texte écrit à la place de la zone en mode « étiquettes » (pseudonymisation)
TAGS = {
    "nom": "[NOM]", "nom_possible": "[NOM]", "praticien": "[MÉDECIN]", "naissance": "[DATE NAISS.]",
    "adresse": "[ADRESSE]", "nir": "[N° SÉCU]", "id": "[IDENTIFIANT]", "tel": "[TÉL.]",
    "email": "[E-MAIL]", "image": "[IMAGE]",
}
MANUAL_TAG = "[MASQUÉ]"

MONTHS = {"janvier": 1, "février": 2, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6,
          "juillet": 7, "août": 8, "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11,
          "décembre": 12, "decembre": 12}

TEMPLATE_MIN_SIMILARITY = 0.5
IMAGE_MAX_PAGE_SHARE = 0.6     # au-delà, c'est la page scannée elle-même, pas une image à masquer
IMAGE_MIN_SIZE = 8             # points


def age_from(value, today=None):
    """Âge en années à partir d'une date de naissance (« 12/03/1958 », « 12 mars 1958 »)."""
    today = today or date.today()
    m = re.fullmatch(r"(\d{1,2})\s?[/.\-]\s?(\d{1,2})\s?[/.\-]\s?(\d{2,4})", value.strip())
    if m:
        d, mo, y = (int(x) for x in m.groups())
    else:
        m = re.fullmatch(r"(\d{1,2})(?:er)?\s+(\w+)\s+(\d{4})", value.strip())
        if not m or m.group(2).lower() not in MONTHS:
            return None
        d, mo, y = int(m.group(1)), MONTHS[m.group(2).lower()], int(m.group(3))
    if y < 100:
        y += 2000 if y <= today.year % 100 else 1900
    try:
        born = date(y, mo, d)
    except ValueError:
        return None
    age = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
    return age if 0 <= age <= 120 else None


def tag_for(kind, value):
    if kind == "naissance":
        age = age_from(value)
        if age is not None:
            return f"[{age} ans]"
    return TAGS.get(kind, MANUAL_TAG)


def fingerprint(doc, exclude):
    """Empreinte de la mise en page : taille de la 1re page + mots fixes, hachés.

    Les mots contenant un chiffre et ceux détectés comme données personnelles
    (`exclude`) sont écartés ; les autres sont hachés, pour ne jamais stocker
    le texte du document dans les préférences.
    """
    page = doc[0]
    words = set()
    for *_, w, _b, _l, _n in page.get_text("words"):
        key = norm(w)
        if len(key) >= 3 and not re.search(r"\d", key) and key not in exclude:
            words.add(hashlib.sha256(("caviar:" + key).encode()).hexdigest()[:16])
    return {"w": round(page.rect.width), "h": round(page.rect.height), "words": sorted(words)}


def similarity(fp, tpl):
    if abs(fp["w"] - tpl["w"]) > 2 or abs(fp["h"] - tpl["h"]) > 2:
        return 0
    a, b = set(fp["words"]), set(tpl["words"])
    return len(a & b) / len(a | b) if a | b else 0


def detected_tokens(groups):
    return {norm(t) for g in groups for t in g["value"].split()}


def find_images(doc):
    found = []
    for page in doc:
        page_area = page.rect.width * page.rect.height
        for info in page.get_image_info():
            r = pymupdf.Rect(info["bbox"]) & page.cropbox
            if r.is_empty or r.width < IMAGE_MIN_SIZE or r.height < IMAGE_MIN_SIZE:
                continue
            if r.width * r.height > IMAGE_MAX_PAGE_SHARE * page_area:
                continue
            found.append((page, r))
    return found


def build_groups(doc, prefs):
    """Groupes proposés, avec pour chacun : on, def (réglage d'origine), learned, tag."""
    res = detect(doc)
    groups = res["groups"]
    kinds, ignore = prefs.get("kinds", {}), prefs.get("ignore", [])
    for g in groups:
        g["def"], g["learned"] = g["on"], None
        if g["kind"] in kinds:
            g["on"], g["learned"] = kinds[g["kind"]], "kind"
        if any(i["kind"] == g["kind"] and i["value"] == g["value"] for i in ignore):
            g["on"], g["learned"] = False, "value"

    def extra(kind, value, hits, on, default, learned=None):
        groups.append({"kind": kind, "label": EXTRA_LABELS[kind], "value": value, "on": on,
                       "def": default, "learned": learned, "hits": hits})

    for word in prefs.get("words", []):
        hits = [{"page": p.number, "r": list(r * p.rotation_matrix)} for p in doc for r in p.search_for(word)]
        if hits:
            extra("perso", word, hits, True, True, "word")

    image_on = kinds.get("image", False)
    for n, (page, r) in enumerate(find_images(doc), 1):
        value = f"Image {n} · p. {page.number + 1} · {round(r.width)}×{round(r.height)}"
        extra("image", value, [{"page": page.number, "r": list(r * page.rotation_matrix)}],
              image_on, False, "kind" if "image" in kinds else None)

    template = None
    fp = fingerprint(doc, detected_tokens(groups))
    scored = [(similarity(fp, t), t) for t in prefs.get("templates", [])]
    scored = [s for s in scored if s[0] >= TEMPLATE_MIN_SIMILARITY]
    if scored:
        template = max(scored, key=lambda s: s[0])[1]
        hits = []
        for z in template["zones"]:
            pages = range(doc.page_count) if z.get("all") else [z["page"]]
            hits += [{"page": p, "r": z["r"]} for p in pages if p < doc.page_count]
        if hits:
            extra("modele", template["name"], hits, True, True, "template")

    for g in groups:
        g["tag"] = tag_for(g["kind"], g["value"])
    return {"groups": groups, "has_text": res["has_text"],
            "template": template["name"] if template else None}


def template_from(doc, name, zones):
    """Nouveau modèle à partir des zones dessinées : [{page, r, all}]."""
    groups = detect(doc)["groups"]
    return {"name": name, **fingerprint(doc, detected_tokens(groups)), "zones": zones}
