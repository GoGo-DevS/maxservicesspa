"""Para la barra del panel: qué secciones ve cada cuenta."""
from django import template

from cotizaciones.permisos import puede_ver
from obras.permisos import puede_ver_obras

register = template.Library()


@register.filter
def ve_cotizaciones(user):
    return puede_ver(user)


@register.filter
def ve_obras(user):
    return puede_ver_obras(user)
