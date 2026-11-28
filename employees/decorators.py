from functools import wraps

from django.http import HttpResponseForbidden
from django.shortcuts import redirect


def role_required(*roles):
    """Пускает только вошедших пользователей с одной из указанных ролей."""
    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect('panel_login')
            if not request.user.has_role(*roles):
                return HttpResponseForbidden('Недостаточно прав.')
            return view(request, *args, **kwargs)
        return wrapper
    return decorator


def permission_required(permission):
    """Пускает только вошедших пользователей, у которых есть указанное право."""
    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect('panel_login')
            if not request.user.can(permission):
                return HttpResponseForbidden('Недостаточно прав.')
            return view(request, *args, **kwargs)
        return wrapper
    return decorator