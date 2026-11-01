"""Discovery: where positions come from, what Ambitus found, and what it learned."""

import hashlib
from urllib.parse import urlsplit, urlunsplit

from django.conf import settings
from django.db import models
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from loopbaan.models import Application

COUNTRY_CHOICES = [
    ("NL", _("Nederland")),
    ("BE", _("België")),
    ("LU", _("Luxemburg")),
    ("FR", _("Frankrijk")),
    ("DE", _("Duitsland")),
    ("AT", _("Oostenrijk")),
    ("CH", _("Zwitserland")),
    ("IE", _("Ierland")),
    ("GB", _("Verenigd Koninkrijk")),
]
WORK_LANGUAGE_CHOICES = [
    ("nl", _("Nederlands")),
    ("en", _("Engels")),
    ("fr", _("Frans")),
    ("de", _("Duits")),
    ("es", _("Spaans")),
    ("it", _("Italiaans")),
]


def split_codes(value):
    return [c for c in (value or "").split(",") if c]


class SearchSettings(models.Model):
    """What someone is looking for. The hard filters are applied without AI."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="search")
    wishes = models.TextField(
        _("Wat zoek je?"),
        blank=True,
        help_text=_("In je eigen woorden. Bijvoorbeeld: stage in EU-AI-recht of gegevensbescherming, liefst in Parijs, vanaf maart 2027."),
    )
    keywords = models.TextField(
        _("Zoekwoorden"),
        blank=True,
        help_text=_("Eén per regel, in de talen van de vacatures. Ambitus zoekt hiermee en filtert er vooraf op, zonder AI."),
    )
    exclude_words = models.TextField(
        _("Nooit tonen als dit erin staat"), blank=True, help_text=_("Eén per regel, bijvoorbeeld: senior, 5 jaar ervaring.")
    )
    countries = models.CharField(_("Landen"), max_length=100, blank=True, help_text=_("Leeg is alle landen."))
    work_languages = models.CharField(
        _("Talen waarin je kunt werken"), max_length=100, blank=True, help_text=_("Posities die een andere taal vereisen, vallen af.")
    )
    want_internship = models.BooleanField(_("Stages en traineeships"), default=True)
    want_job = models.BooleanField(_("Banen"), default=True)
    window_start = models.DateField(_("Beschikbaar vanaf"), null=True, blank=True)
    window_end = models.DateField(
        _("Beschikbaar tot"), null=True, blank=True, help_text=_("Een stage die later begint, valt af. Leeg is geen grens.")
    )
    hide_civiel_effect = models.BooleanField(
        _("Verberg posities waarvoor civiel effect vereist is"),
        default=False,
        help_text=_("Bijvoorbeeld de Nederlandse advocatuur of rechterlijke macht."),
    )
    min_score = models.PositiveSmallIntegerField(
        _("Vanaf welke score is iets de moeite waard?"), default=60, help_text=_("Lager scorende posities staan ingeklapt.")
    )

    def __str__(self):
        return f"Zoekprofiel van {self.user}"

    @property
    def country_list(self):
        return split_codes(self.countries)

    @property
    def language_list(self):
        return split_codes(self.work_languages)

    @property
    def keyword_list(self):
        return [w.strip().lower() for w in self.keywords.splitlines() if w.strip()]

    @property
    def exclude_list(self):
        return [w.strip().lower() for w in self.exclude_words.splitlines() if w.strip()]


class Source(models.Model):
    """A place Ambitus checks for new positions."""

    class Kind(models.TextChoices):
        ADZUNA = "adzuna", "Adzuna"
        MINIFLUX = "miniflux", "Miniflux"
        RSS = "rss", _("RSS-feed")

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="sources")
    kind = models.CharField(_("Soort"), max_length=20, choices=Kind.choices)
    name = models.CharField(_("Naam"), max_length=120)
    active = models.BooleanField(_("Actief"), default=True)
    # Adzuna
    country = models.CharField(_("Land"), max_length=2, blank=True)
    query = models.CharField(_("Zoekopdracht"), max_length=200, blank=True, help_text=_("Bijvoorbeeld: stage droit numérique"))
    where = models.CharField(_("Plaats"), max_length=100, blank=True)
    # RSS
    feed_url = models.URLField(_("Adres van de feed"), max_length=500, blank=True)
    # Miniflux
    miniflux_url = models.URLField(_("Adres van je Miniflux"), max_length=300, blank=True)
    miniflux_token = models.CharField(
        _("API-sleutel"), max_length=200, blank=True, help_text=_("Miniflux → Instellingen → API-sleutels.")
    )
    miniflux_category = models.PositiveIntegerField(
        _("Categorie-nummer"), null=True, blank=True, help_text=_("Leeg is alle ongelezen items.")
    )
    last_run = models.DateTimeField(null=True, blank=True)
    last_count = models.PositiveIntegerField(default=0)
    last_error = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["kind", "name"]

    def __str__(self):
        return self.name


class Organisation(models.Model):
    """A place someone might want to work, advertised or not."""

    class Kind(models.TextChoices):
        FIRM = "kantoor", _("Advocatenkantoor")
        REGULATOR = "toezichthouder", _("Toezichthouder")
        EU = "eu", _("EU-instelling")
        GOVERNMENT = "overheid", _("Overheid")
        LEGALTECH = "legaltech", _("Legal tech")
        COMPANY = "bedrijf", _("Bedrijf")
        OTHER = "overig", _("Overig")

    class Interns(models.TextChoices):
        YES = "ja", _("Neemt stagiairs")
        NO = "nee", _("Neemt geen stagiairs")
        UNKNOWN = "onbekend", _("Onbekend")

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="organisations")
    name = models.CharField(_("Naam"), max_length=200)
    kind = models.CharField(_("Soort"), max_length=20, choices=Kind.choices, default=Kind.FIRM)
    city = models.CharField(_("Stad"), max_length=100, blank=True)
    country = models.CharField(_("Land"), max_length=2, blank=True)
    website = models.URLField(_("Website"), max_length=300, blank=True)
    careers_url = models.URLField(
        _("Pagina met vacatures of stages"), max_length=500, blank=True
    )
    watch_careers = models.BooleanField(
        _("Deze pagina in de gaten houden"),
        default=False,
        help_text=_("Ambitus kijkt één keer per dag of er nieuwe links bij komen. Alleen als de site dat toestaat (robots.txt)."),
    )
    takes_interns = models.CharField(_("Stagiairs"), max_length=10, choices=Interns.choices, default=Interns.UNKNOWN)
    connection = models.TextField(_("Ken je er iemand?"), blank=True, help_text=_("Wie, en hoe je die persoon kent."))
    notes = models.TextField(_("Notities"), blank=True)
    careers_seen = models.JSONField(default=list, blank=True)
    careers_checked_at = models.DateTimeField(null=True, blank=True)
    careers_status = models.CharField(max_length=300, blank=True)
    researched_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("organisation_detail", args=[self.pk])


class OrganisationFact(models.Model):
    """One thing we know about an organisation, with where and when it was checked."""

    class Topic(models.TextChoices):
        INTERNS = "stages", _("Stages")
        WINDOW = "aanmeldperiode", _("Aanmeldperiode")
        PRACTICE = "praktijk", _("Praktijk")
        CONTACT = "contact", _("Contact")
        OTHER = "overig", _("Overig")

    class Origin(models.TextChoices):
        AI = "ai", _("Gevonden door Ambitus")
        MANUAL = "handmatig", _("Zelf ingevuld")
        STARTER = "startlijst", _("Startlijst")

    organisation = models.ForeignKey(Organisation, on_delete=models.CASCADE, related_name="facts")
    topic = models.CharField(_("Onderwerp"), max_length=20, choices=Topic.choices, default=Topic.OTHER)
    text = models.TextField(_("Wat"))
    source_url = models.URLField(_("Bron"), max_length=500, blank=True)
    source_date = models.CharField(_("Datum op de bron"), max_length=20, blank=True)
    checked_on = models.DateField(_("Gecontroleerd op"), default=timezone.localdate)
    verified = models.BooleanField(
        _("Zeker"), default=False, help_text=_("Alleen aanvinken als je de bron zelf hebt gelezen.")
    )
    opens_on = models.DateField(_("Aanmelden vanaf"), null=True, blank=True)
    closes_on = models.DateField(_("Aanmelden tot"), null=True, blank=True)
    recurring = models.BooleanField(_("Elk jaar"), default=False)
    origin = models.CharField(max_length=20, choices=Origin.choices, default=Origin.MANUAL)

    class Meta:
        ordering = ["topic", "-checked_on"]


def url_key(url):
    """Normalise a URL so the same position from two feeds is stored once."""
    parts = urlsplit(url.strip())
    query = "&".join(
        q for q in parts.query.split("&") if q and not q.lower().startswith("utm_")
    )
    clean = urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), query, ""))
    return hashlib.sha256(clean.encode()).hexdigest()[:40]


class Candidate(models.Model):
    """A position Ambitus found (or someone shared) that might fit."""

    class Status(models.TextChoices):
        NEW = "nieuw", _("Nieuw")
        ADDED = "toegevoegd", _("Op mijn lijst")
        HIDDEN = "verborgen", _("Niet tonen")
        FILTERED = "gefilterd", _("Weggefilterd")

    class Origin(models.TextChoices):
        ADZUNA = "adzuna", "Adzuna"
        MINIFLUX = "miniflux", "Miniflux"
        RSS = "rss", "RSS"
        CAREERS = "careers", _("Carrièrepagina")
        SHARED = "gedeeld", _("Zelf gedeeld")

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="candidates")
    source = models.ForeignKey(Source, null=True, blank=True, on_delete=models.SET_NULL, related_name="candidates")
    organisation = models.ForeignKey(
        Organisation, null=True, blank=True, on_delete=models.SET_NULL, related_name="candidates"
    )
    origin = models.CharField(max_length=20, choices=Origin.choices)
    url = models.URLField(_("Link"), max_length=1000)
    url_key = models.CharField(max_length=40)
    title = models.CharField(_("Functie"), max_length=300)
    company = models.CharField(_("Organisatie"), max_length=200, blank=True)
    location = models.CharField(_("Plaats"), max_length=200, blank=True)
    country = models.CharField(max_length=2, blank=True)
    description = models.TextField(_("Vacaturetekst"), blank=True)
    posted_at = models.DateTimeField(null=True, blank=True)
    found_at = models.DateTimeField(default=timezone.now)

    # Filled in by matching.
    kind = models.CharField(max_length=20, blank=True)
    start_date = models.DateField(null=True, blank=True)
    deadline = models.DateField(null=True, blank=True)
    languages_required = models.CharField(max_length=60, blank=True)
    civiel_effect = models.CharField(max_length=10, blank=True)
    topics = models.JSONField(default=list, blank=True)
    pre_score = models.SmallIntegerField(default=0)
    ai_score = models.SmallIntegerField(null=True, blank=True)
    score = models.SmallIntegerField(default=0)
    summary = models.CharField(max_length=400, blank=True)
    reasons = models.JSONField(default=list, blank=True)
    filter_reason = models.CharField(max_length=300, blank=True)
    matched_at = models.DateTimeField(null=True, blank=True)

    status = models.CharField(max_length=20, choices=Status.choices, default=Status.NEW)
    decided_at = models.DateTimeField(null=True, blank=True)
    application = models.OneToOneField(
        Application, null=True, blank=True, on_delete=models.SET_NULL, related_name="candidate"
    )

    class Meta:
        ordering = ["-score", "-found_at"]
        constraints = [models.UniqueConstraint(fields=["user", "url_key"], name="candidate_unique_url")]

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        if self.url and not self.url_key:
            self.url_key = url_key(self.url)
        super().save(*args, **kwargs)

    @property
    def language_list(self):
        return split_codes(self.languages_required)

    @property
    def organisation_name(self):
        return self.company or (self.organisation.name if self.organisation_id else "")


class Preference(models.Model):
    """A learned or hand-set taste: positions with this feature score higher or lower."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="preferences")
    feature = models.CharField(max_length=200)
    label = models.CharField(max_length=200)
    weight = models.SmallIntegerField(default=0)
    manual = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-weight", "label"]
        constraints = [models.UniqueConstraint(fields=["user", "feature"], name="preference_unique_feature")]

    def __str__(self):
        return f"{self.label}: {self.weight:+d}"
