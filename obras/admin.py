from django.contrib import admin

from .models import DocumentoTrabajador, EstadoPago, LibroAsistencia, Obra, Trabajador


@admin.register(Obra)
class ObraAdmin(admin.ModelAdmin):
    list_display = ("nombre", "constructora", "activa", "inicio")
    list_filter = ("activa",)
    search_fields = ("nombre", "constructora")


@admin.register(EstadoPago)
class EstadoPagoAdmin(admin.ModelAdmin):
    list_display = ("obra", "numero", "estado", "envio_hasta", "pago_previsto")
    list_filter = ("estado",)
    list_select_related = ("obra",)


@admin.register(LibroAsistencia)
class LibroAsistenciaAdmin(admin.ModelAdmin):
    list_display = ("obra", "anio", "mes", "estado")
    list_filter = ("estado", "anio", "mes")
    list_select_related = ("obra",)


class DocumentoInline(admin.TabularInline):
    model = DocumentoTrabajador
    extra = 0


@admin.register(Trabajador)
class TrabajadorAdmin(admin.ModelAdmin):
    list_display = ("nombre", "rut", "cargo", "activo")
    list_filter = ("activo",)
    search_fields = ("nombre", "rut")
    filter_horizontal = ("obras",)
    inlines = [DocumentoInline]
