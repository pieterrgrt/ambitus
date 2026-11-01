from django.forms.models import model_to_dict


def user_data(user):
    """Everything Ambitus stores about one person, for the data export."""
    profile = getattr(user, "profile", None)
    return {
        "account": {
            "email": user.email,
            "first_name": user.first_name,
            "language": user.language,
            "date_joined": user.date_joined,
        },
        "profile": model_to_dict(profile, exclude=["id", "user"]) if profile else None,
        "orientations": [
            {"created_at": o.created_at, "answers": o.answers, "summary": o.summary, "directions": o.directions}
            for o in user.orientations.all()
        ],
        "applications": [
            {
                **model_to_dict(a, exclude=["id", "user"]),
                "created_at": a.created_at,
                "history": [{"status": h.status, "changed_at": h.changed_at} for h in a.history.all()],
                "documents": [
                    {"kind": d.kind, "language": d.language, "content": d.content, "created_at": d.created_at}
                    for d in a.documents.all()
                ],
                "interview_preps": [
                    {
                        "created_at": p.created_at,
                        "briefing": p.briefing,
                        "questions": p.questions,
                        "questions_to_ask": p.questions_to_ask,
                        "practice": [
                            {"question_index": r.question_index, "answer": r.answer, "feedback": r.feedback}
                            for r in p.answers.all()
                        ],
                    }
                    for p in a.interview_preps.all()
                ],
            }
            for a in user.applications.all()
        ],
        **discovery_data(user),
    }


def discovery_data(user):
    from ontdekken.models import SearchSettings

    search = SearchSettings.objects.filter(user=user).first()
    secret = ["id", "user", "miniflux_token"]
    return {
        "search": model_to_dict(search, exclude=["id", "user"]) if search else None,
        "sources": [model_to_dict(s, exclude=secret) for s in user.sources.all()],
        "organisations": [
            {
                **model_to_dict(o, exclude=["id", "user", "careers_seen"]),
                "facts": [model_to_dict(f, exclude=["id", "organisation"]) for f in o.facts.all()],
            }
            for o in user.organisations.all()
        ],
        "found_positions": [
            {**model_to_dict(c, exclude=["id", "user", "url_key"]), "found_at": c.found_at}
            for c in user.candidates.all()
        ],
        "learned_preferences": [
            {"label": p.label, "weight": p.weight, "manual": p.manual} for p in user.preferences.all()
        ],
    }
