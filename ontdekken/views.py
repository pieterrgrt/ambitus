import re
from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from loopbaan import ai
from loopbaan.views import _ai_error_message, _default_language, _profile

from . import http, matching, sources
from .forms import FactForm, OrganisationForm, SearchSettingsForm, ShareForm, SourceForm, SuggestForm
from .models import Candidate, Organisation, OrganisationFact, Preference, Source
from .text import html_to_text

SHOW = {
    "nieuw": Candidate.Status.NEW,
    "gefilterd": Candidate.Status.FILTERED,
    "verborgen": Candidate.Status.HIDDEN,
}


@login_required
def discover(request):
    show = request.GET.get("toon", "nieuw")
    status = SHOW.get(show, Candidate.Status.NEW)
    search = matching.search_settings(request.user)
    items = request.user.candidates.filter(status=status).select_related("organisation")
    if status == Candidate.Status.NEW:
        items = list(items)
        good = [c for c in items if c.matched_at and c.score >= search.min_score]
        unscored = [c for c in items if not c.matched_at]
        low = [c for c in items if c.matched_at and c.score < search.min_score]
    else:
        good, unscored, low = list(items.order_by("-decided_at", "-found_at")[:100]), [], []
    return render(
        request,
        "ontdekken/discover.html",
        {
            "show": show,
            "good": good,
            "unscored": unscored,
            "low": low,
            "search": search,
            "has_sources": request.user.sources.exists() or request.user.organisations.filter(watch_careers=True).exists(),
            "share_form": ShareForm(),
            "remaining": ai.remaining_this_month(request.user, "match"),
            "today": timezone.localdate(),
        },
    )


def _my_candidate(request, pk):
    return get_object_or_404(Candidate, pk=pk, user=request.user)


@login_required
@require_POST
def candidate_add(request, pk):
    candidate = _my_candidate(request, pk)
    application = matching.add_to_list(candidate)
    matching.rescore_all(request.user)
    messages.success(request, _("Op je lijst gezet. Hier kun je verder met je brief en je gesprek."))
    return redirect(application)


@login_required
@require_POST
def candidate_hide(request, pk):
    candidate = _my_candidate(request, pk)
    if candidate.status == Candidate.Status.NEW:
        matching.hide(candidate)
        matching.rescore_all(request.user)
    return redirect("discover")


@login_required
@require_POST
def candidate_restore(request, pk):
    candidate = _my_candidate(request, pk)
    if candidate.status in (Candidate.Status.HIDDEN, Candidate.Status.FILTERED):
        if candidate.status == Candidate.Status.HIDDEN:
            matching.learn(candidate, +1)  # undo the nudge from hiding
        candidate.status = Candidate.Status.NEW
        candidate.filter_reason = ""
        candidate.save(update_fields=["status", "filter_reason"])
        messages.success(request, _("Staat weer bij Nieuw."))
    back = "verborgen" if request.POST.get("terug") == "verborgen" else "gefilterd"
    return redirect(f"{reverse('discover')}?toon={back}")


def _score_message(request, scored, stopped):
    if stopped == "limit":
        messages.warning(request, _("Je hebt deze maand je scores opgebruikt. Nieuwe posities staan zonder score in de lijst."))
    elif stopped:
        messages.warning(request, _ai_error_message(ai.AIError(stopped)))


@login_required
@require_POST
def run_now(request):
    """Check this person's sources right away, then score a little."""
    user = request.user
    search = matching.search_settings(user)
    new = []
    for source in user.sources.filter(active=True):
        new += sources.run_source(source)
    for organisation in user.organisations.filter(watch_careers=True).exclude(careers_url=""):
        if sources.careers_due(organisation):
            new += sources.check_careers(organisation)
    for candidate in new:
        matching.prefilter(candidate, search)
        candidate.save()
    scored, stopped = matching.score_pending(user, max_batches=3)
    errors = [s.name for s in user.sources.filter(active=True).exclude(last_error="")]
    messages.success(request, _("%(n)s nieuwe posities gevonden.") % {"n": len(new)})
    if errors:
        messages.warning(request, _("Niet gelukt bij: %(names)s. Zie Bronnen.") % {"names": ", ".join(errors)})
    _score_message(request, scored, stopped)
    return redirect("discover")


@login_required
@require_POST
def share(request):
    """Someone found a position themselves: store it and score it."""
    form = ShareForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("Dat is geen geldige link."))
        return redirect("discover")
    url, text = form.cleaned_data["url"], form.cleaned_data["text"].strip()
    title = url
    if not text:
        try:
            _final, html = http.get(url)
            text = html_to_text(html)
            found = re.search(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
            title = (found and html_to_text(found.group(1), 300)) or url
        except http.FetchError as error:
            messages.error(
                request,
                _("Ambitus kon de pagina niet lezen (%(reason)s). Plak de vacaturetekst erbij.") % {"reason": error},
            )
            return redirect("discover")
    else:
        title = text.splitlines()[0][:300]
    new = sources.store(request.user, [sources._item(url, title, description=text)], Candidate.Origin.SHARED)
    if not new:
        messages.info(request, _("Deze positie stond al in je lijst."))
        return redirect("discover")
    # Shared on purpose, so no keyword filter: only score it.
    scored, stopped = matching.score_pending(request.user, max_batches=1)
    _score_message(request, scored, stopped)
    messages.success(request, _("Toegevoegd."))
    return redirect("discover")


@login_required
def search_settings(request):
    search = matching.search_settings(request.user)
    form = SearchSettingsForm(request.POST or None, instance=search)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, _("Opgeslagen. Nieuwe posities worden hiermee gefilterd."))
        return redirect("discover")
    return render(
        request,
        "ontdekken/search_settings.html",
        {"form": form, "preferences": request.user.preferences.exclude(weight=0, manual=False)},
    )


@login_required
@require_POST
def preference_set(request, pk):
    pref = get_object_or_404(Preference, pk=pk, user=request.user)
    action = request.POST.get("actie")
    if action == "wissen":
        pref.delete()
    else:
        step = {"meer": 5, "minder": -5}.get(action, 0)
        pref.weight = max(-matching.PREFERENCE_CAP, min(matching.PREFERENCE_CAP, pref.weight + step))
        pref.manual = True
        pref.save()
    matching.rescore_all(request.user)
    return redirect("search_settings")


@login_required
def source_list(request):
    return render(
        request,
        "ontdekken/sources.html",
        {"sources": request.user.sources.all(), "kinds": Source.Kind.choices},
    )


@login_required
def source_edit(request, pk=None):
    if pk:
        instance = get_object_or_404(Source, pk=pk, user=request.user)
        kind = instance.kind
    else:
        kind = request.GET.get("soort", "")
        if kind not in Source.Kind.values:
            raise Http404
        instance = Source(user=request.user, kind=kind)
    form = SourceForm(request.POST or None, instance=instance, kind=kind)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, _("Bron opgeslagen."))
        return redirect("source_list")
    return render(request, "ontdekken/source_form.html", {"form": form, "item": instance, "kind": kind})


@login_required
@require_POST
def source_delete(request, pk):
    get_object_or_404(Source, pk=pk, user=request.user).delete()
    messages.success(request, _("Verwijderd."))
    return redirect("source_list")


@login_required
def organisation_list(request):
    form = SuggestForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        known = list(request.user.organisations.values_list("name", flat=True))
        try:
            result = ai.suggest_organisations(
                request.user, _profile(request.user), form.cleaned_data["request"], known, _default_language(request)
            )
        except ai.AIError as error:
            messages.error(request, _ai_error_message(error))
        else:
            added = _save_suggestions(request.user, result, {n.lower() for n in known})
            messages.success(request, _("%(n)s organisaties toegevoegd.") % {"n": added})
            return redirect("organisation_list")
    return render(
        request,
        "ontdekken/organisations.html",
        {
            "organisations": request.user.organisations.prefetch_related("facts"),
            "form": form,
            "remaining": ai.remaining_this_month(request.user),
        },
    )


def _date_or_none(value):
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def _web_url(value):
    value = (value or "").strip()
    return value[:500] if value.startswith(("https://", "http://")) else ""


def _save_facts(organisation, facts, allowed_urls):
    """Store facts the model found. A fact whose source was not in the search results is dropped."""
    saved = 0
    for fact in facts:
        url = _web_url(fact["source_url"])
        if not url or (allowed_urls is not None and url not in allowed_urls):
            continue
        OrganisationFact.objects.create(
            organisation=organisation,
            topic=fact["topic"] if fact["topic"] in OrganisationFact.Topic.values else OrganisationFact.Topic.OTHER,
            text=fact["text"][:1000],
            source_url=url,
            source_date=fact["source_date"][:20],
            opens_on=_date_or_none(fact["opens_on"]),
            closes_on=_date_or_none(fact["closes_on"]),
            recurring=fact["recurring"],
            origin=OrganisationFact.Origin.AI,
            # "Zeker" is for the person to tick after reading the source.
            verified=False,
        )
        saved += 1
    return saved


def _sources(result):
    urls = result.get("_sources")
    return set(urls) if urls else None


def _save_suggestions(user, result, known):
    allowed = _sources(result)
    added = 0
    for item in result["organisations"]:
        name = item["name"].strip()[:200]
        if not name or name.lower() in known:
            continue
        known.add(name.lower())
        country = item["country"].strip().upper()
        organisation = Organisation.objects.create(
            user=user,
            name=name,
            kind=item["kind"] if item["kind"] in Organisation.Kind.values else Organisation.Kind.OTHER,
            city=item["city"][:100],
            country=country if len(country) == 2 else "",
            website=_web_url(item["website"])[:300],
            notes=item["why"],
            researched_at=timezone.now(),
        )
        _save_facts(organisation, item["facts"], allowed)
        added += 1
    return added


def _my_organisation(request, pk):
    return get_object_or_404(Organisation, pk=pk, user=request.user)


@login_required
def organisation_edit(request, pk=None):
    instance = _my_organisation(request, pk) if pk else Organisation(user=request.user)
    form = OrganisationForm(request.POST or None, instance=instance)
    if request.method == "POST" and form.is_valid():
        if "careers_url" in form.changed_data:
            form.instance.careers_seen = []
        organisation = form.save()
        messages.success(request, _("Opgeslagen."))
        return redirect(organisation)
    return render(request, "ontdekken/organisation_form.html", {"form": form, "item": instance})


@login_required
def organisation_detail(request, pk):
    organisation = _my_organisation(request, pk)
    fact_form = FactForm(request.POST or None)
    if request.method == "POST" and fact_form.is_valid():
        fact = fact_form.save(commit=False)
        fact.organisation = organisation
        fact.origin = OrganisationFact.Origin.MANUAL
        fact.save()
        return redirect(organisation)
    return render(
        request,
        "ontdekken/organisation_detail.html",
        {
            "item": organisation,
            "facts": organisation.facts.all(),
            "candidates": organisation.candidates.order_by("-found_at")[:10],
            "fact_form": fact_form,
            "remaining": ai.remaining_this_month(request.user),
        },
    )


def _organisation_text(organisation):
    lines = [f"Name: {organisation.name}", f"Type: {organisation.get_kind_display()}"]
    for label, value in (
        ("City", organisation.city),
        ("Country", organisation.country),
        ("Website", organisation.website),
        ("Careers page", organisation.careers_url),
        ("Their notes", organisation.notes),
    ):
        if value:
            lines.append(f"{label}: {value}")
    return "\n".join(lines)


@login_required
@require_POST
def organisation_research(request, pk):
    organisation = _my_organisation(request, pk)
    try:
        result = ai.research_organisation(
            request.user, _profile(request.user), _organisation_text(organisation), _default_language(request)
        )
    except ai.AIError as error:
        messages.error(request, _ai_error_message(error))
        return redirect(organisation)
    # New research replaces what Ambitus found before; your own facts stay.
    organisation.facts.filter(origin=OrganisationFact.Origin.AI, verified=False).delete()
    saved = _save_facts(organisation, result["facts"], _sources(result))
    if organisation.takes_interns == Organisation.Interns.UNKNOWN and result["takes_interns"] in Organisation.Interns.values:
        organisation.takes_interns = result["takes_interns"]
    careers = _web_url(result["careers_url"])
    if careers and not organisation.careers_url:
        organisation.careers_url = careers
    organisation.researched_at = timezone.now()
    organisation.save()
    messages.success(request, result["summary"])
    if not saved:
        messages.info(request, _("Ambitus vond geen feiten met een betrouwbare bron."))
    return redirect(organisation)


@login_required
@require_POST
def fact_verify(request, pk, fact_pk):
    fact = get_object_or_404(OrganisationFact, pk=fact_pk, organisation__pk=pk, organisation__user=request.user)
    fact.verified = not fact.verified
    fact.checked_on = timezone.localdate()
    fact.save(update_fields=["verified", "checked_on"])
    return redirect(fact.organisation)


@login_required
@require_POST
def fact_delete(request, pk, fact_pk):
    fact = get_object_or_404(OrganisationFact, pk=fact_pk, organisation__pk=pk, organisation__user=request.user)
    fact.delete()
    return redirect("organisation_detail", pk=pk)


@login_required
@require_POST
def organisation_delete(request, pk):
    _my_organisation(request, pk).delete()
    messages.success(request, _("Verwijderd."))
    return redirect("organisation_list")
