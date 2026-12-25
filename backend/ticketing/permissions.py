from rest_framework.permissions import BasePermission


class IsOrganizer(BasePermission):
    message = "Organizer role is required."

    def has_permission(self, request, view) -> bool:
        return bool(request.user and request.user.is_authenticated and request.user.role == "organizer")
