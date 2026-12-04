"""Daily BEAC reference rate (TIAO), read from the BEAC home page.

Same strategy as the current VerifiScale fetcher: strip the HTML, then take the
first percentage within a short window after the TIAO label. CGI art. 7 B caps
deductible shareholder interest at the central-bank advance rate (TIAO) + 2
points. The URL can be overridden with the system parameter
``verifiscale.beac_url``.
"""

import re

import requests

DEFAULT_URL = "https://www.beac.int/"
TIMEOUT = 20
WINDOW = 80
LABELS = (
    "TIAO",
    "Taux d'Intérêt des Appels d'Offres",
    "Taux d’Intérêt des Appels d’Offres",
    "taux des appels d'offres",
)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_DECIMAL_RE = re.compile(r"(\d{1,2}[.,]\d{1,3})\s*%")
_INTEGER_RE = re.compile(r"\b(\d{1,2})\s*%")


class FetchError(Exception):
    pass


def strip_html(html):
    text = _TAG_RE.sub(" ", html or "")
    text = text.replace("&nbsp;", " ").replace("&#160;", " ")
    return _WS_RE.sub(" ", text)


def find_pct_near(text, labels=LABELS, window=WINDOW):
    """First percentage within ``window`` characters after any label, or None."""
    low = text.lower()
    for label in labels:
        index = low.find(label.lower())
        if index < 0:
            continue
        segment = text[index : index + len(label) + window]
        match = _DECIMAL_RE.search(segment) or _INTEGER_RE.search(segment)
        if match:
            return float(match.group(1).replace(",", "."))
    return None


def parse_rate(html):
    rate = find_pct_near(strip_html(html))
    if rate is None:
        raise FetchError("TIAO not found on the page")
    if not 0 < rate < 50:
        raise FetchError(f"implausible rate {rate}")
    return rate


def fetch_rate(url):
    try:
        response = requests.get(
            url,
            timeout=TIMEOUT,
            headers={"User-Agent": "Mozilla/5.0 (VeriFiscale)"},
            allow_redirects=True,
        )
        response.raise_for_status()
    except requests.RequestException as exc:
        raise FetchError(str(exc)) from exc
    return parse_rate(response.text)
