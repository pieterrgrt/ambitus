from django.urls import path

from . import views

urlpatterns = [
    path("", views.discover, name="discover"),
    path("zoeken/", views.run_now, name="discover_run"),
    path("delen/", views.share, name="discover_share"),
    path("instellingen/", views.search_settings, name="search_settings"),
    path("voorkeur/<int:pk>/", views.preference_set, name="preference_set"),
    path("positie/<int:pk>/toevoegen/", views.candidate_add, name="candidate_add"),
    path("positie/<int:pk>/verbergen/", views.candidate_hide, name="candidate_hide"),
    path("positie/<int:pk>/terugzetten/", views.candidate_restore, name="candidate_restore"),
    path("bronnen/", views.source_list, name="source_list"),
    path("bronnen/nieuw/", views.source_edit, name="source_new"),
    path("bronnen/<int:pk>/", views.source_edit, name="source_edit"),
    path("bronnen/<int:pk>/verwijderen/", views.source_delete, name="source_delete"),
    path("organisaties/", views.organisation_list, name="organisation_list"),
    path("organisaties/nieuw/", views.organisation_edit, name="organisation_new"),
    path("organisaties/<int:pk>/", views.organisation_detail, name="organisation_detail"),
    path("organisaties/<int:pk>/bewerken/", views.organisation_edit, name="organisation_edit"),
    path("organisaties/<int:pk>/onderzoeken/", views.organisation_research, name="organisation_research"),
    path("organisaties/<int:pk>/verwijderen/", views.organisation_delete, name="organisation_delete"),
    path("organisaties/<int:pk>/feiten/<int:fact_pk>/zeker/", views.fact_verify, name="fact_verify"),
    path("organisaties/<int:pk>/feiten/<int:fact_pk>/verwijderen/", views.fact_delete, name="fact_delete"),
]
