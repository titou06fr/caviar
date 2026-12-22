"""Montre la structure d'un PDF SANS les données personnelles.

Usage : python diagnostic.py "chemin\\vers\\document.pdf" [n° de page]

Les mots commençant par une majuscule sont remplacés par Xxxx / XXXX (sauf les
étiquettes connues comme « Nom », « Patient »…), les chiffres par 9 et les
adresses e-mail par « @ ». Le résultat peut être partagé pour améliorer la
détection sans divulguer d'informations sur le patient.
"""
import re
import sys

import pymupdf

from detect import page_text, detect, is_stop

KEEP = re.compile(r"(?i:nom|prénoms?|prenoms?|patiente?|patient\(e\)|identité|identite|madame|monsieur|"
                  r"mme|mlle|mr|m\.?|né\(e\)|née?|date|naissance|adresse|dr|docteur|pr|concerne|objet|"
                  r"assurée?|tél|tel|ipp|ins|nir|ddn|service|compte|rendu|cher|chère|confrère|consœur|"
                  r"le|la|les|de|du|des|et|à|a|au)[:.,]?")


def mask(word):
    if "@" in word:
        return "@"
    if KEEP.fullmatch(word) or is_stop(word):
        return word
    word = re.sub(r"\d", "9", word)
    if word[:1].isupper():
        return re.sub(r"[A-ZÀ-Ý]", "X", re.sub(r"[a-zà-ÿ]", "x", word))
    return word


def main():
    doc = pymupdf.open(sys.argv[1])
    page = doc[int(sys.argv[2]) - 1 if len(sys.argv) > 2 else 0]
    text, _ = page_text(page)
    print(f"Page {page.number + 1} / {doc.page_count} - {len(page.get_text('words'))} mots\n")
    for line in text.split("\n")[:60]:
        print(re.sub(r"[^\s]+", lambda m: mask(m.group()), line).replace("\t", "  |  "))
    kinds = {}
    for g in detect(doc)["groups"]:
        kinds[g["label"]] = kinds.get(g["label"], 0) + 1
    print("\nDétections :", kinds or "aucune")


if __name__ == "__main__":
    main()
