"""Quién entra a Obras.

Iniciar sesión no basta (criterio G-03): entra quien está en el grupo "Obras" o
un superusuario. Estar en el panel de cotizaciones NO da acceso a obras, y al
revés tampoco: María Inés puede ver obras sin ver las cotizaciones.
"""
from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from cotizaciones.permisos import sin_indexar

GRUPO_OBRAS = "Obras"


def puede_ver_obras(user) -> bool:
    if not (user.is_authenticated and user.is_active):
        return False
    if user.is_superuser:
        return True
    if not hasattr(user, "_grupos_obras"):
        user._grupos_obras = set(user.groups.values_list("name", flat=True))
    return GRUPO_OBRAS in user._grupos_obras


def obras_requerido(vista):
    @wraps(vista)
    def envoltura(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), reverse("cotizaciones:entrar"))
        if not puede_ver_obras(request.user):
            raise PermissionDenied("Esta cuenta no tiene acceso a Obras.")
        return sin_indexar(vista(request, *args, **kwargs))

    return envoltura
