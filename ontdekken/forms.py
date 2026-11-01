from django import forms
from django.utils.translation import gettext_lazy as _

from loopbaan.forms import DateInput

from .models import COUNTRY_CHOICES, WORK_LANGUAGE_CHOICES, Organisation, OrganisationFact, SearchSettings, Source
from .sources import ADZUNA_COUNTRIES


class CodesField(forms.MultipleChoiceField):
    """Stores a few choices as "NL,BE" in a CharField."""

    widget = forms.CheckboxSelectMultiple

    def prepare_value(self, value):
        return value.split(",") if isinstance(value, str) else value

    def clean(self, value):
        return ",".join(super().clean(value))


class SearchSettingsForm(forms.ModelForm):
    countries = CodesField(label=_("Landen"), choices=COUNTRY_CHOICES, required=False, help_text=_("Leeg is alle landen."))
    work_languages = CodesField(
        label=_("Talen waarin je kunt werken"),
        choices=WORK_LANGUAGE_CHOICES,
        required=False,
        help_text=_("Posities die een andere taal vereisen, vallen af."),
    )

    class Meta:
        model = SearchSettings
        fields = [
            "wishes",
            "keywords",
            "exclude_words",
            "countries",
            "work_languages",
            "want_internship",
            "want_job",
            "window_start",
            "window_end",
            "hide_civiel_effect",
            "min_score",
        ]
        widgets = {
            "wishes": forms.Textarea(attrs={"rows": 3}),
            "keywords": forms.Textarea(attrs={"rows": 4}),
            "exclude_words": forms.Textarea(attrs={"rows": 3}),
            "window_start": DateInput(),
            "window_end": DateInput(),
            "min_score": forms.NumberInput(attrs={"min": 0, "max": 100, "step": 5}),
        }

    def clean_min_score(self):
        return min(100, self.cleaned_data["min_score"])


SOURCE_FIELDS = {
    Source.Kind.ADZUNA: ["name", "country", "query", "where", "active"],
    Source.Kind.RSS: ["name", "feed_url", "active"],
    Source.Kind.MINIFLUX: ["name", "miniflux_url", "miniflux_token", "miniflux_category", "active"],
}


class SourceForm(forms.ModelForm):
    class Meta:
        model = Source
        fields = ["name", "country", "query", "where", "feed_url", "miniflux_url", "miniflux_token", "miniflux_category", "active"]
        widgets = {"miniflux_token": forms.PasswordInput(render_value=False, attrs={"autocomplete": "off"})}

    def __init__(self, *args, kind, **kwargs):
        super().__init__(*args, **kwargs)
        self.kind = kind
        for name in list(self.fields):
            if name not in SOURCE_FIELDS[kind]:
                del self.fields[name]
        if "country" in self.fields:
            self.fields["country"] = forms.ChoiceField(
                label=_("Land"), choices=[(c, n) for c, n in COUNTRY_CHOICES if c in ADZUNA_COUNTRIES]
            )
            self.fields["query"].required = True
        if "feed_url" in self.fields:
            self.fields["feed_url"].required = True
        if "miniflux_url" in self.fields:
            self.fields["miniflux_url"].required = True
            # Keep the stored key when the field is left empty while editing.
            self.fields["miniflux_token"].required = not self.instance.miniflux_token
            if self.instance.miniflux_token:
                self.fields["miniflux_token"].help_text = _("Leeg laten om de huidige sleutel te houden.")

    def clean_miniflux_token(self):
        return self.cleaned_data["miniflux_token"] or self.instance.miniflux_token

    def save(self, commit=True):
        self.instance.kind = self.kind
        return super().save(commit)


class OrganisationForm(forms.ModelForm):
    country = forms.ChoiceField(label=_("Land"), choices=[("", "—"), *COUNTRY_CHOICES], required=False)

    class Meta:
        model = Organisation
        fields = [
            "name",
            "kind",
            "city",
            "country",
            "website",
            "careers_url",
            "watch_careers",
            "takes_interns",
            "connection",
            "notes",
        ]
        widgets = {"connection": forms.Textarea(attrs={"rows": 2}), "notes": forms.Textarea(attrs={"rows": 3})}

    def clean(self):
        data = super().clean()
        if data.get("watch_careers") and not data.get("careers_url"):
            self.add_error("careers_url", _("Vul de pagina in die Ambitus in de gaten moet houden."))
        return data


class FactForm(forms.ModelForm):
    class Meta:
        model = OrganisationFact
        fields = ["topic", "text", "source_url", "opens_on", "closes_on", "recurring", "verified"]
        widgets = {"text": forms.Textarea(attrs={"rows": 2}), "opens_on": DateInput(), "closes_on": DateInput()}


class ShareForm(forms.Form):
    url = forms.URLField(label=_("Link naar de vacature"), max_length=1000, assume_scheme="https")
    text = forms.CharField(
        label=_("Vacaturetekst"),
        required=False,
        widget=forms.Textarea(attrs={"rows": 5}),
        help_text=_("Niet nodig als de pagina openbaar is; Ambitus leest hem dan zelf."),
    )


class SuggestForm(forms.Form):
    request = forms.CharField(
        label=_("Wat voor organisaties zoek je?"),
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text=_("Bijvoorbeeld: kantoren in Parijs met een praktijk in IT-recht die stagiairs nemen."),
    )
