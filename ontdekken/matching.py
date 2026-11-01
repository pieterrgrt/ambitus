"""From found position to ranked list: filters without AI, scoring with AI, learning.

1. `prefilter` runs on every new Candidate: exclude words and keywords, no AI.
2. `score_pending` sends what is left to the cheap model in batches of ten.
3. `apply_hard_filters` uses what the model read from the text (country, kind,
   language, start date, civiel effect, deadline) to drop what cannot work.
4. `learn` nudges Preferences when someone adds or hides a position; the
   weights shift the score of later positions with the same features.
"""

import logging
import re
from datetime import date

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from loopbaan import ai
from loopbaan.models import Application, Profile

from .models import (
    COUNTRY_CHOICES,
    WORK_LANGUAGE_CHOICES,
    Candidate,
    Preference,
    SearchSettings,
)

log = logging.getLogger(__name__)

BATCH = 10
PREFERENCE_CAP = 15  # per feature
ADJUST_CAP = 25  # total shift of a score by learned taste
INTERNSHIP_KINDS = {"stage", "traineeship"}


def search_settings(user):
    found, _created = SearchSettings.objects.get_or_create(user=user)
    return found


def _haystack(candidate):
    return f"{candidate.title}\n{candidate.company}\n{candidate.description}".lower()


def _contains(text, word):
    # Whole words where the term starts/ends with a letter, so "stage" does not match "backstage".
    return re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text) is not None


def _filter(candidate, reason):
    candidate.status = Candidate.Status.FILTERED
    candidate.filter_reason = reason[:300]


def prefilter(candidate, search):
    """Cheap checks before any AI call. Changes the candidate; does not save it."""
    text = _haystack(candidate)
    for word in search.exclude_list:
        if _contains(text, word):
            _filter(candidate, _("Bevat “%(word)s”") % {"word": word})
            return candidate
    keywords = search.keyword_list
    hits = sum(1 for word in keywords if _contains(text, word))
    if keywords and not hits:
        _filter(candidate, _("Geen van je zoekwoorden"))
        return candidate
    if candidate.country and search.country_list and candidate.country not in search.country_list:
        _filter(candidate, _("Ander land (%(country)s)") % {"country": candidate.country})
        return candidate
    candidate.pre_score = min(hits, 5) * 10
    candidate.score = candidate.pre_score
    return candidate


def _parse_date(value):
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def apply_hard_filters(candidate, search, today=None):
    """Filters that need what the model read from the text."""
    today = today or timezone.localdate()
    if candidate.country and search.country_list and candidate.country not in search.country_list:
        return _filter(candidate, _("Ander land (%(country)s)") % {"country": candidate.country})
    if candidate.kind in INTERNSHIP_KINDS and not search.want_internship:
        return _filter(candidate, _("Stage of traineeship"))
    if candidate.kind == "baan" and not search.want_job:
        return _filter(candidate, _("Baan, geen stage"))
    missing = [code for code in candidate.language_list if search.language_list and code not in search.language_list]
    if missing:
        return _filter(candidate, _("Vereist %(languages)s") % {"languages": ", ".join(missing)})
    if candidate.start_date and search.window_end and candidate.start_date > search.window_end:
        return _filter(candidate, _("Begint pas op %(date)s") % {"date": candidate.start_date.isoformat()})
    if candidate.civiel_effect == "ja" and search.hide_civiel_effect:
        return _filter(candidate, _("Civiel effect vereist"))
    if candidate.deadline and candidate.deadline < today:
        return _filter(candidate, _("Deadline verstreken"))


def features(candidate):
    """(feature, label) pairs that learned taste can attach to."""
    found = [(f"topic:{t.lower()}", t.lower()) for t in candidate.topics if t]
    if candidate.kind and candidate.kind != "onbekend":
        found.append((f"kind:{candidate.kind}", candidate.kind))
    if candidate.country:
        found.append((f"country:{candidate.country}", candidate.country))
    if candidate.company:
        found.append((f"org:{candidate.company.lower()}"[:200], candidate.company[:200]))
    return found


def preference_adjustment(candidate, weights):
    total = sum(weights.get(feature, 0) for feature, _label in features(candidate))
    return max(-ADJUST_CAP, min(ADJUST_CAP, total))


def _weights(user):
    return dict(Preference.objects.filter(user=user).values_list("feature", "weight"))


def rescore(candidate, weights):
    base = candidate.ai_score if candidate.ai_score is not None else candidate.pre_score
    candidate.score = max(0, min(100, base + preference_adjustment(candidate, weights)))


def search_text(search, preferences):
    countries = dict(COUNTRY_CHOICES)
    languages = dict(WORK_LANGUAGE_CHOICES)
    kinds = [k for k, wanted in (("internships and traineeships", search.want_internship), ("jobs", search.want_job)) if wanted]
    lines = [f"In their own words: {search.wishes.strip() or '(not given)'}"]
    if search.keyword_list:
        lines.append("Keywords: " + ", ".join(search.keyword_list))
    lines.append("Countries: " + (", ".join(str(countries.get(c, c)) for c in search.country_list) or "any"))
    if search.language_list:
        lines.append("Can work in: " + ", ".join(str(languages.get(c, c)) for c in search.language_list))
    lines.append("Wants: " + (" and ".join(kinds) or "nothing selected"))
    if search.window_start or search.window_end:
        lines.append(f"Available from {search.window_start or 'now'} until {search.window_end or 'open-ended'}")
    if search.hide_civiel_effect:
        lines.append("Does not have a Dutch law degree with civiel effect.")
    likes = [p.label for p in preferences if p.weight > 0][:8]
    dislikes = [p.label for p in preferences if p.weight < 0][-8:]
    if likes:
        lines.append("Tends to pick: " + ", ".join(likes))
    if dislikes:
        lines.append("Tends to skip: " + ", ".join(dislikes))
    return "\n".join(lines)


def _safe(text):
    # Keep the position text from closing its own tag.
    return re.sub(r"</?\s*positions?\b", "", text or "", flags=re.IGNORECASE)


def _apply_result(candidate, result, search, weights, now):
    candidate.ai_score = max(0, min(100, int(result["score"])))
    candidate.summary = result["summary"][:400]
    candidate.topics = [t.strip().lower()[:60] for t in result["topics"] if t.strip()][:3]
    candidate.kind = result["kind"]
    country = result["country"].strip().upper()
    if len(country) == 2 and country.isalpha():
        candidate.country = country
    candidate.start_date = _parse_date(result["start_date"])
    candidate.deadline = _parse_date(result["deadline"])
    codes = [c.strip().lower()[:2] for c in result["languages_required"] if len(c.strip()) >= 2]
    candidate.languages_required = ",".join(dict.fromkeys(codes))[:60]
    candidate.civiel_effect = result["civiel_effect"]
    candidate.matched_at = now
    rescore(candidate, weights)
    apply_hard_filters(candidate, search)


def score_pending(user, max_batches=None):
    """Score unscored new candidates. Returns (scored, stopped_reason or "")."""
    search = search_settings(user)
    profile, _created = Profile.objects.get_or_create(user=user)
    preferences = list(Preference.objects.filter(user=user))
    weights = {p.feature: p.weight for p in preferences}
    text = search_text(search, preferences)
    language = user.language if user.language in ai.LANGUAGE_NAMES else "nl"
    pending = Candidate.objects.filter(user=user, status=Candidate.Status.NEW, matched_at__isnull=True).order_by(
        "-pre_score", "-found_at"
    )
    scored, batches = 0, 0
    while max_batches is None or batches < max_batches:
        batch = list(pending[:BATCH])
        if not batch:
            return scored, ""
        positions = [
            {
                "id": c.pk,
                "title": _safe(c.title),
                "company": _safe(c.company),
                "location": _safe(c.location),
                "text": _safe(c.description),
            }
            for c in batch
        ]
        try:
            data = ai.match_positions(user, profile, text, positions, language)
        except ai.AILimitReached:
            return scored, "limit"
        except ai.AIError as error:
            log.warning("Matching for user %s stopped: %s", user.pk, error)
            return scored, str(error)
        batches += 1
        results = {r["id"]: r for r in data.get("results", [])}
        now = timezone.now()
        for candidate in batch:
            result = results.get(candidate.pk)
            if result is None:
                # The model skipped it; mark as seen so it is not sent forever.
                candidate.matched_at = now
            else:
                _apply_result(candidate, result, search, weights, now)
            candidate.save()
            scored += result is not None
    return scored, ""


def learn(candidate, delta):
    """Shift taste for this candidate's features. Hand-set preferences stay as they are."""
    with transaction.atomic():
        for feature, label in features(candidate):
            pref, _created = Preference.objects.select_for_update().get_or_create(
                user=candidate.user, feature=feature, defaults={"label": label}
            )
            if pref.manual:
                continue
            pref.weight = max(-PREFERENCE_CAP, min(PREFERENCE_CAP, pref.weight + delta))
            pref.save(update_fields=["weight", "updated_at"])


def rescore_all(user):
    """After taste changed: update scores of what is still on the new list."""
    weights = _weights(user)
    for candidate in Candidate.objects.filter(user=user, status=Candidate.Status.NEW):
        old = candidate.score
        rescore(candidate, weights)
        if candidate.score != old:
            candidate.save(update_fields=["score"])


def add_to_list(candidate):
    """Turn a candidate into an Application on the tracker, and learn from it."""
    if candidate.application_id:
        return candidate.application
    application = Application.objects.create(
        user=candidate.user,
        organisation=(candidate.organisation_name or "?")[:200],
        role=candidate.title[:200],
        url=candidate.url[:500],
        location=candidate.location,
        vacancy_text=candidate.description,
        deadline=candidate.deadline,
    )
    candidate.application = application
    candidate.status = Candidate.Status.ADDED
    candidate.decided_at = timezone.now()
    candidate.save(update_fields=["application", "status", "decided_at"])
    learn(candidate, +3)
    return application


def hide(candidate):
    candidate.status = Candidate.Status.HIDDEN
    candidate.decided_at = timezone.now()
    candidate.save(update_fields=["status", "decided_at"])
    learn(candidate, -1)
