"""Contenu d'un ETF : principales lignes publiées par l'émetteur (fiche mensuelle PDF).

Les fiches viennent du fichier d'éligibilité (colonne `preuve_url`). Pour Amundi, la date
de la fiche est remplacée par le dernier mois publié. La liste est celle de l'indice suivi,
avec le poids de chaque ligne et le nombre total de valeurs.
"""

import io
import re
from datetime import date, timedelta

import requests

import catalog

HEADERS = ("principales lignes", "principales positions", "top 10", "10 principales",
           "largest holdings", "top holdings")
LINE = re.compile(r"^(?P<name>.+?)\s+(?P<weight>\d{1,3}(?:[.,]\d{1,2})?)\s*%$")
COUNT = re.compile(r"(?:Nombre de valeurs|Nombre de lignes|Number of holdings)\s*:?\s*(\d[\d ]*)",
                   re.IGNORECASE)
AMUNDI_DATE = re.compile(r"(monthly-factsheet/.+/)(\d{8})$")
CURRENCY_SUFFIX = re.compile(r"\s*\(?\b(GBP|CHF|USD|EUR|DKK|SEK|NOK)\b\)?$")
MAX_LINES = 30


def month_ends(today, count=4):
    """Derniers jours de mois, du plus récent au plus ancien (avant `today`)."""

    ends, day = [], today.replace(day=1) - timedelta(days=1)
    for _ in range(count):
        ends.append(day)
        day = day.replace(day=1) - timedelta(days=1)
    return ends


def candidate_urls(url, today):
    """URL de la fiche : pour Amundi, on essaie d'abord les mois les plus récents."""

    match = AMUNDI_DATE.search(url)
    if not match:
        return [url]
    recent = [AMUNDI_DATE.sub(lambda m: f"{m.group(1)}{d:%Y%m%d}", url)
              for d in month_ends(today)]
    return recent + [url]


def clean_name(name):
    name = re.sub(r"\s+", " ", name).strip()
    name = CURRENCY_SUFFIX.sub("", name)
    return name.title()


def parse_holdings(text):
    """Extrait (lignes, poids total des lignes, nombre de valeurs) d'un texte de fiche."""

    lines = [line.strip() for line in text.splitlines()]
    start = next((i for i, line in enumerate(lines)
                  if any(h in line.lower() for h in HEADERS)), None)
    if start is None:
        return None

    holdings, total = [], None
    for line in lines[start + 1: start + 1 + MAX_LINES]:
        if line.lower().startswith("total"):
            match = re.search(r"(\d{1,3}(?:[.,]\d{1,2})?)\s*%", line)
            total = float(match.group(1).replace(",", ".")) / 100 if match else None
            break
        match = LINE.match(line)
        if match:
            holdings.append({
                "name": clean_name(match["name"]),
                "weight": float(match["weight"].replace(",", ".")) / 100,
            })

    if len(holdings) < 3:
        return None
    top_share = total if total is not None else sum(h["weight"] for h in holdings)
    # Un résultat incohérent (poids total > 100 %, ligne dominante) vient d'un mauvais bloc
    if top_share > 1.01 or max(h["weight"] for h in holdings) > 0.6:
        return None
    count = COUNT.search(text)
    return {
        "holdings": holdings,
        "top_share": top_share,
        "count": int(count.group(1).replace(" ", "")) if count else None,
    }


def _pdf_text(url):
    from pypdf import PdfReader

    response = requests.get(url, timeout=25, headers={"User-Agent": "Mozilla/5.0"})
    if not response.ok or response.content[:4] != b"%PDF":
        return None
    return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(response.content)).pages)


def load(isin, today=None):
    """Principales lignes d'un ETF éligible, ou None si la fiche est indisponible."""

    today = today or date.today()
    rows = catalog.load_catalog()
    rows = rows[rows["isin"] == isin]
    if rows.empty or not isinstance(rows.iloc[0]["factsheet_url"], str):
        return None
    base_url = rows.iloc[0]["factsheet_url"]

    for url in candidate_urls(base_url, today):
        try:
            text = _pdf_text(url)
        except Exception:
            continue
        parsed = parse_holdings(text) if text else None
        if parsed:
            stamp = url.rsplit("/", 1)[-1]
            parsed["as_of"] = (date(int(stamp[:4]), int(stamp[4:6]), int(stamp[6:8]))
                               if stamp.isdigit() and len(stamp) == 8 else None)
            parsed["source"] = url
            return parsed
    return None
