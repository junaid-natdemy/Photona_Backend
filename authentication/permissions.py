from rest_framework.permissions import BasePermission


class IsSuperAdmin(BasePermission):
    """
    Allow access only to platform super admins (is_superuser=True or role='super_admin').
    """
    message = "Super Admin privileges are required to access this resource."

    def has_permission(self, request, view):
        user = getattr(request, "user", None)
        return bool(
            user
            and user.is_authenticated
            and (user.is_superuser or getattr(user, "role", None) == "super_admin")
        )
