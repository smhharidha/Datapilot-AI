from .models import UserPreference


def profile_photo(request):
    if not request.user.is_authenticated:
        return {"has_profile_photo": False}

    return {
        "has_profile_photo": UserPreference.objects.filter(
            user_id=request.user.pk,
            profile_photo__gt="",
        ).exists()
    }
