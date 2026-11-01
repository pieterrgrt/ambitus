"""Check all sources and careers pages, filter, and score what is new.

Meant for cron or a systemd timer, for example every few hours:
    uv run python manage.py ontdekken_run
"""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db.models import Q

from ontdekken import matching, sources
from ontdekken.models import Organisation, Source


class Command(BaseCommand):
    help = "Haal nieuwe posities op uit alle bronnen, filter ze en geef ze een score."

    def add_arguments(self, parser):
        parser.add_argument("--user", help="Alleen voor dit e-mailadres.")
        parser.add_argument("--no-ai", action="store_true", help="Alleen ophalen en filteren, niet scoren.")
        parser.add_argument("--max-batches", type=int, default=None, help="Hoogstens zoveel AI-aanroepen per gebruiker.")

    def handle(self, *args, **options):
        users = get_user_model().objects.filter(is_active=True).filter(
            Q(sources__active=True) | Q(organisations__watch_careers=True)
        )
        if options["user"]:
            users = users.filter(email=options["user"].lower())
        for user in users.distinct():
            self.run_user(user, options)

    def run_user(self, user, options):
        search = matching.search_settings(user)
        new = []
        for source in Source.objects.filter(user=user, active=True):
            found = sources.run_source(source)
            new += found
            status = source.last_error or f"{len(found)} nieuw"
            self.stdout.write(f"{user.email}: {source.name}: {status}")
        watched = Organisation.objects.filter(user=user, watch_careers=True).exclude(careers_url="")
        for organisation in watched:
            if sources.careers_due(organisation):
                new += sources.check_careers(organisation)
                self.stdout.write(f"{user.email}: {organisation.name}: {organisation.careers_status}")
        for candidate in new:
            matching.prefilter(candidate, search)
            candidate.save()
        if options["no_ai"]:
            return
        scored, stopped = matching.score_pending(user, options["max_batches"])
        message = f"{user.email}: {scored} gescoord"
        if stopped:
            message += f" (gestopt: {stopped})"
        self.stdout.write(message)
