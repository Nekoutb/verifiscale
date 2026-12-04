"""Daily BEAC reference rate.

PROVISIONAL: the page layout of beac.int is not known here; the URL is the
system parameter ``verifiscale.beac_url`` and the rate is found by the
pattern below. Align with the current VerifiScale fetcher before go-live.
"""

import re

import requests

DEFAULT_URL = "https://www.beac.int/"
TIMEOUT = 20
_PATTERN = re.compile(
    r"(?:TIAO|taux d.int[ée]r[êe]t des appels d.offres)[^0-9]{0,120}?(\d{1,2}[.,]\d{1,3})\s*%",
    re.IGNORECASE | re.DOTALL,
)


class FetchError(Exception):
    pass


def parse_rate(html):
    match = _PATTERN.search(html or "")
    if not match:
        raise FetchError("rate not found on the page")
    rate = float(match.group(1).replace(",", "."))
    if not 0 < rate < 50:
        raise FetchError(f"implausible rate {rate}")
    return rate


def fetch_rate(url):
    try:
        response = requests.get(url, timeout=TIMEOUT)
        response.raise_for_status()
    except requests.RequestException as exc:
        raise FetchError(str(exc)) from exc
    return parse_rate(response.text)
