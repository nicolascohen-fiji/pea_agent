"""Analyse du marché : indices, volatilité, climat et actualités."""

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from email.utils import parsedate_to_datetime
from urllib.parse import quote_plus
import xml.etree.ElementTree as ET

import numpy as np
import pandas as pd
import requests

import market_data
from analysis import indicators

INDICES = {
    "CAC 40": "^FCHI",
    "Euro Stoxx 50": "^STOXX50E",
    "STOXX Europe 600": "^STOXX",
    "DAX": "^GDAXI",
    "S&P 500": "^GSPC",
    "Nasdaq": "^IXIC",
    "Nikkei 225": "^N225",
    "Hang Seng": "^HSI",
}
MACRO = {
    "VIX (volatilité US)": "^VIX",
    "EUR/USD": "EURUSD=X",
    "Pétrole Brent": "BZ=F",
    "Or": "GC=F",
    "Taux US 10 ans": "^TNX",
}
CLIMATE_INDICES = ("CAC 40", "Euro Stoxx 50", "STOXX Europe 600", "S&P 500", "Nasdaq")

TOPICS = {
    "global": ("Marchés mondiaux", "bourse mondiale marchés actions"),
    "europe": ("Marchés européens", "CAC 40 OR \"Euro Stoxx\" bourse"),
    "wall_street": ("Wall Street", "Wall Street S&P 500 Nasdaq"),
    "banques_centrales": ("Banques centrales", "BCE Fed taux directeurs"),
    "emergents": ("Émergents et Asie", "bourse Chine marchés émergents Asie"),
    "sante": ("Santé", "santé pharma laboratoires bourse"),
    "defense": ("Défense et autonomie stratégique", "défense Europe budget industrie bourse"),
    "tech": ("Technologie et IA", "intelligence artificielle semi-conducteurs bourse"),
    "banques": ("Banques et assurances", "banques BNP Paribas Société Générale AXA bourse"),
    "energie": ("Énergie et matières premières", "pétrole Brent matières premières"),
}
NEWS_DAYS = 5
NEWS_PER_TOPIC = 8
QUOTE_PAGE = re.compile(r"Cours Action|Cotation Bourse|Cours de l'action", re.IGNORECASE)

POSITIVE = (
    "hausse", "bondit", "rebond", "record", "progresse", "grimpe", "gagne", "rallye",
    "optimisme", "soutenu", "embellie", "accélère", "relève", "surperforme", "reprise",
    "croissance", "apaisement", "détente", "accord", "bénéfices", "rally", "surge",
    "gains", "jump", "upgrade", "strong", "soar", "bullish", "confiance", "rebondit",
)
NEGATIVE = (
    "baisse", "recule", "chute", "plonge", "effondre", "krach", "craintes",
    "inquiétudes", "inquiète", "récession", "tensions", "guerre", "droits de douane",
    "tarifs", "inflation", "crise", "faillite", "avertissement", "avertit", "sell-off",
    "selloff", "plunge", "fear", "downgrade", "tariff", "slump", "bearish", "pression",
    "repli", "dégringole", "dégradation", "alerte", "menace", "incertitude", "risque",
)
RATE_CUT = re.compile(r"baisse des taux|baisse de taux|rate cut", re.IGNORECASE)


def headline_sentiment(text):
    """Score lexical de -1 (négatif) à +1 (positif). Indicatif seulement."""

    lowered = RATE_CUT.sub(" ", text.lower())
    pos = sum(len(re.findall(rf"\b{re.escape(w)}", lowered)) for w in POSITIVE)
    neg = sum(len(re.findall(rf"\b{re.escape(w)}", lowered)) for w in NEGATIVE)
    if RATE_CUT.search(text):
        pos += 1
    return 0.0 if pos + neg == 0 else (pos - neg) / (pos + neg)


def summarize_series(close, year=None):
    """Variations, tendance et mini-courbe d'une série de cours."""

    metrics = indicators(close)
    if not metrics or len(close) < 30:
        return None

    year = year or datetime.now().year
    this_year = close[close.index.year == year]
    ytd = close.iloc[-1] / this_year.iloc[0] - 1 if len(this_year) > 1 else np.nan
    recent = close.tail(60)

    return {
        "last": metrics["price"],
        "d1": close.iloc[-1] / close.iloc[-2] - 1,
        "w1": close.iloc[-1] / close.iloc[-6] - 1,
        "m1": metrics["ret_1m"],
        "m3": metrics["ret_3m"],
        "ytd": ytd,
        "rsi": metrics["rsi"],
        "vs_sma200": metrics["vs_sma200"],
        "from_high": metrics["from_high"],
        "trend": ("Haussière" if metrics["vs_sma200"] > 0 and metrics["sma50"] > metrics["sma200"]
                  else "Baissière" if metrics["vs_sma200"] < 0 else "Neutre"),
        "spark": (recent / recent.iloc[0] * 100).round(2).tolist(),
    }


def fetch_market():
    """Indices et indicateurs macro (en parallèle)."""

    symbols = {**INDICES, **MACRO}
    with ThreadPoolExecutor(max_workers=8) as pool:
        series = dict(zip(symbols, pool.map(
            lambda s: market_data.get_history(s, "1y"), symbols.values())))

    rows = {}
    for label, close in series.items():
        summary = summarize_series(close) if not close.empty else None
        if summary:
            rows[label] = summary
    return rows


def climate(market):
    """Climat de marché : favorable, neutre ou prudent, avec ses raisons."""

    equities = [market[i] for i in CLIMATE_INDICES if i in market]
    vix = market.get("VIX (volatilité US)")
    if not equities:
        return {"level": "neutre", "reasons": ["Données de marché indisponibles."],
                "implication": "Appliquez le calendrier d'investissement habituel.",
                "score": 50.0}

    above = sum(1 for m in equities if m["vs_sma200"] > 0) / len(equities)
    momentum = float(np.mean([m["m3"] for m in equities]))
    drawdown = float(np.mean([m["from_high"] for m in equities]))
    vix_level = vix["last"] if vix else None

    reasons = [
        f"{above:.0%} des grands indices sont au-dessus de leur moyenne mobile 200 jours.",
        f"Progression moyenne de {momentum:+.1%} sur 3 mois, "
        f"à {drawdown:.1%} de leurs plus hauts.",
    ]
    if vix_level is not None:
        label = ("calme" if vix_level < 16 else "normale" if vix_level < 22
                 else "élevée" if vix_level < 30 else "de stress")
        reasons.append(f"VIX à {vix_level:.1f} : volatilité {label}.")

    stressed = (vix_level is not None and vix_level >= 30) or above < 0.4 or drawdown < -0.12
    calm = above >= 0.8 and (vix_level is None or vix_level < 20) and drawdown > -0.06

    if stressed:
        level = "prudent"
        implication = ("Étalez vos achats sur une tranche de plus et gardez votre "
                       "réserve de liquidités intacte.")
    elif calm:
        level = "favorable"
        implication = "Le calendrier d'investissement habituel peut être appliqué."
    else:
        level = "neutre"
        implication = ("Appliquez le calendrier habituel en restant progressif : "
                       "pas de raison de tout investir d'un coup.")

    trend_part = above * 50
    momentum_part = float(np.clip((momentum + 0.10) / 0.20, 0, 1)) * 25
    vix_part = (float(np.clip((35 - vix_level) / 20, 0, 1)) * 25
                if vix_level is not None else 12.5)
    score = trend_part + momentum_part + vix_part
    # Le score illustre le niveau retenu : il reste dans la zone correspondante
    if level == "prudent":
        score = min(score, 39.0)
    elif level == "favorable":
        score = max(score, 66.0)

    return {"level": level, "reasons": reasons, "implication": implication,
            "trend_share": above, "momentum": momentum, "vix": vix_level,
            "score": float(np.clip(score, 0, 100))}


def _parse_item(item):
    title = (item.findtext("title") or "").strip()
    source = (item.findtext("source") or "").strip()
    if source and title.endswith(f" - {source}"):
        title = title[: -len(source) - 3]
    published = None
    try:
        published = parsedate_to_datetime(item.findtext("pubDate"))
    except (TypeError, ValueError):
        pass
    return {"title": title, "link": item.findtext("link"), "source": source,
            "published": published, "sentiment": headline_sentiment(title)}


def fetch_news(query, days=NEWS_DAYS, limit=NEWS_PER_TOPIC):
    url = (f"https://news.google.com/rss/search?q={quote_plus(query)}+when:{days}d"
           "&hl=fr&gl=FR&ceid=FR:fr")
    try:
        response = requests.get(url, timeout=12, headers={"User-Agent": "Mozilla/5.0"})
        response.raise_for_status()
        items = ET.fromstring(response.content).findall(".//item")
    except (requests.RequestException, ET.ParseError):
        return []

    seen, news = set(), []
    for item in items:
        parsed = _parse_item(item)
        key = parsed["title"].lower()[:60]
        if (parsed["title"] and not QUOTE_PAGE.search(parsed["title"])
                and key not in seen):
            seen.add(key)
            news.append(parsed)
    return news[:limit]


def fetch_all_news():
    """Actualités par thème, avec le sentiment moyen de chaque thème."""

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda t: fetch_news(t[1]), TOPICS.values()))

    topics = {}
    for (key, (label, _)), items in zip(TOPICS.items(), results):
        topics[key] = {
            "label": label, "items": items,
            "sentiment": float(np.mean([i["sentiment"] for i in items])) if items else 0.0,
        }
    return topics


def analyze():
    """Analyse complète du marché au moment de l'appel."""

    market = fetch_market()
    return {
        "generated_at": datetime.now(), "market": market,
        "climate": climate(market), "news": fetch_all_news(),
    }
