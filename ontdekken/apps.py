from django.apps import AppConfig


class OntdekkenConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "ontdekken"

    def ready(self):
        from . import signals  # noqa: F401
