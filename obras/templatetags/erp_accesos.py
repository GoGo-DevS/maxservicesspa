"""Para el menú del panel: qué secciones ve cada cuenta, sus números y el saludo."""
from django import template
from django.utils import timezone

from cotizaciones.permisos import puede_ver, responde
from obras.permisos import puede_ver_obras

register = template.Library()


@register.filter
def ve_cotizaciones(user):
    return puede_ver(user)


@register.filter
def ve_obras(user):
    return puede_ver_obras(user)


def nombre_corto(user):
    """Felipe, María Inés... nunca el correo entero."""
    nombre = (user.first_name or user.get_full_name() or "").strip()
    if nombre:
        return nombre
    return user.get_username().split("@")[0].replace(".", " ").title()


@register.simple_tag(takes_context=True)
def menu_panel(context):
    """Lo que el menú necesita, calculado una vez por página.

    Los números son los mismos del Inicio: cotizaciones que esperan respuesta y
    estados de pago en rojo. Una cuenta que no ve una sección no recibe su número.
    """
    request = context.get("request")
    if request is None or not request.user.is_authenticated:
        return {}
    guardado = getattr(request, "_menu_panel", None)
    if guardado is not None:
        return guardado

    user = request.user
    hora = timezone.localtime().hour
    saludo = "Buenos días" if 5 <= hora < 12 else "Buenas tardes" if 12 <= hora < 20 else "Buenas noches"
    nombre = nombre_corto(user)
    datos = {
        "saludo": saludo,
        "nombre": nombre,
        "inicial": nombre[:1].upper(),
        "hoy": timezone.localdate(),
        "ve_cot": puede_ver(user),
        "ve_obras": puede_ver_obras(user),
        "cot": 0,
        "obras_rojo": 0,
    }
    if responde(user):
        datos["rol"] = "Responde cotizaciones"
    elif user.is_superuser:
        datos["rol"] = "Administrador"
    elif datos["ve_obras"] and not datos["ve_cot"]:
        datos["rol"] = "Obras"
    else:
        datos["rol"] = "Panel"

    if datos["ve_cot"]:
        from cotizaciones.views import por_responder  # import tardío: views importa este módulo

        datos["cot"] = por_responder().count()
    if datos["ve_obras"]:
        from obras.resumen import obras_rojas

        datos["obras_rojo"] = obras_rojas(datos["hoy"])

    request._menu_panel = datos
    return datos
