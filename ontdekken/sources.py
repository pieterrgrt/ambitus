"""Fetching positions from each kind of source.

Every fetcher returns a list of plain dicts (url, title, company, location,
country, description, posted_at); `store` turns them into Candidates.
"""

import logging
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode, urlsplit

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from . import http
from .models import Candidate, Source, url_key
from .text import clean, html_to_text, links

log = logging.getLogger(__name__)

# Adzuna covers these of our countries (lowercase codes in its API).
ADZUNA_COUNTRIES = {"NL", "BE", "FR", "DE", "AT", "CH", "GB"}
MAX_ITEMS = 100
CAREERS_NEW_LINKS = 5


def _date(value):
    """Parse ISO 8601 or RFC 822 dates; None when it cannot be read."""
    if not value:
        return None
    value = value.strip()
    parsed = parse_datetime(value.replace("Z", "+00:00"))
    if parsed is None:
        try:
            parsed = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, timezone.get_default_timezone())
    return parsed


def _item(url, title, company="", location="", country="", description="", posted_at=None):
    return {
        "url": (url or "").strip()[:1000],
        "title": clean(title)[:300],
        "company": clean(company)[:200],
        "location": clean(location)[:200],
        "country": (country or "").upper()[:2],
        "description": description or "",
        "posted_at": posted_at,
    }


def fetch_adzuna(source):
    if not (settings.ADZUNA_APP_ID and settings.ADZUNA_APP_KEY):
        raise http.FetchError("Adzuna is niet ingesteld")
    country = source.country.upper()
    if country not in ADZUNA_COUNTRIES:
        raise http.FetchError("land niet beschikbaar bij Adzuna")
    params = {
        "app_id": settings.ADZUNA_APP_ID,
        "app_key": settings.ADZUNA_APP_KEY,
        "results_per_page": 50,
        "max_days_old": 14,
        "sort_by": "date",
        "what": source.query,
    }
    if source.where:
        params["where"] = source.where
    data = http.get_json(f"https://api.adzuna.com/v1/api/jobs/{country.lower()}/search/1?{urlencode(params)}")
    items = []
    for job in data.get("results", [])[:MAX_ITEMS]:
        items.append(
            _item(
                job.get("redirect_url"),
                html_to_text(job.get("title", ""), 300),
                (job.get("company") or {}).get("display_name", ""),
                (job.get("location") or {}).get("display_name", ""),
                country,
                html_to_text(job.get("description", "")),
                _date(job.get("created")),
            )
        )
    return items


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _child(element, name):
    for child in element:
        if _local(child.tag) == name:
            return child
    return None


def _text(element, name):
    child = _child(element, name)
    return (child.text or "") if child is not None else ""


def parse_feed(xml_text):
    """RSS 2.0 and Atom, standard library only."""
    if "<!DOCTYPE" in xml_text[:2000].upper() or "<!ENTITY" in xml_text[:5000].upper():
        # Feeds have no business declaring entities; refuse rather than expand them.
        raise http.FetchError("feed met DOCTYPE geweigerd")
    try:
        root = ET.fromstring(xml_text.encode())
    except ET.ParseError:
        raise http.FetchError("geen geldige feed")
    items = []
    for element in root.iter():
        name = _local(element.tag)
        if name == "item":
            link = _text(element, "link")
            body = _text(element, "encoded") or _text(element, "description")
            posted = _date(_text(element, "pubDate") or _text(element, "date"))
        elif name == "entry":
            link = ""
            for child in element:
                if _local(child.tag) == "link" and child.get("rel", "alternate") == "alternate":
                    link = child.get("href", "")
                    break
            body = _text(element, "content") or _text(element, "summary")
            posted = _date(_text(element, "published") or _text(element, "updated"))
        else:
            continue
        if link:
            items.append(_item(link, _text(element, "title"), description=html_to_text(body), posted_at=posted))
        if len(items) >= MAX_ITEMS:
            break
    return items


def fetch_rss(source):
    _final, text = http.get(source.feed_url, {"Accept": "application/rss+xml, application/atom+xml, application/xml"})
    return parse_feed(text)


def fetch_miniflux(source):
    base = source.miniflux_url.rstrip("/")
    path = f"/v1/categories/{source.miniflux_category}/entries" if source.miniflux_category else "/v1/entries"
    query = urlencode({"status": "unread", "limit": MAX_ITEMS, "order": "published_at", "direction": "desc"})
    data = http.get_json(
        f"{base}{path}?{query}",
        {"X-Auth-Token": source.miniflux_token},
        allow_private=settings.AMBITUS_MINIFLUX_ALLOW_PRIVATE,
    )
    items = []
    for entry in data.get("entries", []):
        items.append(
            _item(
                entry.get("url"),
                entry.get("title", ""),
                description=html_to_text(entry.get("content", "")),
                posted_at=_date(entry.get("published_at")),
            )
        )
    return items


FETCHERS = {
    Source.Kind.ADZUNA: fetch_adzuna,
    Source.Kind.RSS: fetch_rss,
    Source.Kind.MINIFLUX: fetch_miniflux,
}


def store(user, items, origin, source=None, organisation=None):
    """Save new items as Candidates; returns the ones that were new."""
    new = []
    seen = set(Candidate.objects.filter(user=user).values_list("url_key", flat=True))
    for item in items:
        if not item["url"].startswith(("http://", "https://")) or not item["title"]:
            continue
        key = url_key(item["url"])
        if key in seen:
            continue
        seen.add(key)
        try:
            with transaction.atomic():
                candidate = Candidate.objects.create(
                    user=user, origin=origin, source=source, organisation=organisation, url_key=key, **item
                )
        except IntegrityError:
            continue
        new.append(candidate)
    return new


def run_source(source):
    """Fetch one source, store what is new and record how it went."""
    try:
        items = FETCHERS[source.kind](source)
    except http.FetchError as error:
        source.last_error = str(error)[:300]
        source.last_run = timezone.now()
        source.save(update_fields=["last_error", "last_run"])
        return []
    except Exception:
        log.exception("Source %s failed", source.pk)
        source.last_error = "onverwachte fout"
        source.last_run = timezone.now()
        source.save(update_fields=["last_error", "last_run"])
        return []
    new = store(source.user, items, source.kind, source=source)
    source.last_error = ""
    source.last_run = timezone.now()
    source.last_count = len(new)
    source.save(update_fields=["last_error", "last_run", "last_count"])
    return new


def _same_site(url, base):
    host = (urlsplit(url).hostname or "").removeprefix("www.")
    return host == (urlsplit(base).hostname or "").removeprefix("www.")


def check_careers(organisation):
    """Look for new links on a careers page.

    The first check only remembers what is there, so an existing page does not
    flood the list. New links on the same site become Candidates, with the
    linked page's text as description when robots.txt allows reading it.
    """
    url = organisation.careers_url
    organisation.careers_checked_at = timezone.now()
    try:
        if not http.robots_allows(url):
            raise http.FetchError("robots.txt staat het niet toe")
        final_url, html = http.get(url)
    except http.FetchError as error:
        organisation.careers_status = str(error)[:300]
        organisation.save(update_fields=["careers_checked_at", "careers_status"])
        return []

    found = {}
    for link, text in links(html, final_url):
        if link != final_url and _same_site(link, final_url) and len(text) >= 4:
            found.setdefault(link, text)
    first_check = not organisation.careers_seen
    seen = set(organisation.careers_seen)
    fresh = [(link, text) for link, text in found.items() if link not in seen]
    organisation.careers_seen = sorted(seen | set(found))[-500:]

    items = []
    if not first_check:
        for link, text in fresh[:CAREERS_NEW_LINKS]:
            description = ""
            try:
                if http.robots_allows(link):
                    description = html_to_text(http.get(link)[1])
            except http.FetchError:
                pass
            items.append(_item(link, text, organisation.name, organisation.city, organisation.country, description))
    new = store(organisation.user, items, Candidate.Origin.CAREERS, organisation=organisation)
    organisation.careers_status = f"{len(found)} links, {len(new)} nieuw"
    organisation.save(update_fields=["careers_checked_at", "careers_status", "careers_seen"])
    return new


def careers_due(organisation, now=None):
    now = now or timezone.now()
    return organisation.careers_checked_at is None or (now - organisation.careers_checked_at).total_seconds() > 20 * 3600

