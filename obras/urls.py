from django.urls import path

from . import views

app_name = "obras"

urlpatterns = [
    path("", views.tablero, name="tablero"),
    path("nueva/", views.obra_form, name="obra_nueva"),
    path("<int:pk>/", views.obra_detalle, name="obra"),
    path("<int:pk>/editar/", views.obra_form, name="obra_editar"),
    path("<int:obra_pk>/ep/nuevo/", views.ep_form, name="ep_nuevo"),
    path("ep/<int:pk>/editar/", views.ep_form, name="ep_editar"),
    path("ep/<int:pk>/estado/", views.ep_estado, name="ep_estado"),
    path("<int:obra_pk>/libro/<int:anio>/<int:mes>/", views.libro_estado, name="libro_estado"),
    path("trabajadores/", views.trabajadores, name="trabajadores"),
    path("trabajadores/nuevo/", views.trabajador_form, name="trabajador_nuevo"),
    path("trabajadores/<int:pk>/", views.trabajador_form, name="trabajador_editar"),
]
