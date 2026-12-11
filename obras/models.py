"""Obras: lo que hoy se persigue por el grupo de WhatsApp.

Sale de leer el grupo "Maxservices spa" del 17-11 al 09-12-2026:
- el calendario de estados de pago que publica María Inés (EP por obra, ventana
  de envío, fecha de pago), que depende de la hoja de ruta (HHRR) del técnico;
- el libro de asistencia mensual por obra (juntar el de noviembre tomó 9 días y
  unos 30 mensajes);
- los documentos de cada trabajador que vencen y traban el ingreso a obra.

Nada de esto guarda archivos todavía: los archivos de un cliente no viven en una
sola copia, y eso exige R2 antes de la primera subida (regla 12).
"""
from datetime import date, timedelta

from django.conf import settings
from django.db import models
from django.db.models import Q

DIAS_AVISO_DOCUMENTO = 30


class Obra(models.Model):
    nombre = models.CharField(max_length=150, unique=True)
    constructora = models.CharField(max_length=150, blank=True)
    activa = models.BooleanField(default=True)
    inicio = models.DateField(
        null=True, blank=True,
        help_text="Desde este mes se le pide libro de asistencia. Vacío = siempre.",
    )
    requisitos_ingreso = models.TextField(
        blank=True, help_text="Lo que pide esta obra para dejar entrar a un trabajador.",
    )
    notas = models.TextField(blank=True)
    creada = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["nombre"]
        verbose_name = "obra"
        verbose_name_plural = "obras"

    def __str__(self):
        return self.nombre

    def pide_libro(self, anio, mes):
        if not self.inicio:
            return True
        return (anio, mes) >= (self.inicio.year, self.inicio.month)


class EstadoPago(models.Model):
    class Estado(models.TextChoices):
        FALTA_HHRR = "falta_hhrr", "Falta hoja de ruta"
        POR_ENVIAR = "por_enviar", "Listo para enviar"
        ENVIADO = "enviado", "Enviado"
        TRABADO = "trabado", "Trabado"
        PAGADO = "pagado", "Pagado"

    ABIERTOS = (Estado.FALTA_HHRR, Estado.POR_ENVIAR, Estado.ENVIADO, Estado.TRABADO)

    obra = models.ForeignKey(Obra, on_delete=models.PROTECT, related_name="estados_pago")
    numero = models.PositiveSmallIntegerField("N° de EP")
    envio_desde = models.DateField("envío desde", null=True, blank=True)
    envio_hasta = models.DateField("envío hasta", null=True, blank=True)
    pago_previsto = models.DateField("pago previsto", null=True, blank=True)
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.FALTA_HHRR)
    nota = models.CharField(max_length=300, blank=True)
    actualizado = models.DateTimeField(auto_now=True)
    actualizado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )

    class Meta:
        ordering = ["obra__nombre", "-numero"]
        verbose_name = "estado de pago"
        verbose_name_plural = "estados de pago"
        constraints = [
            models.UniqueConstraint(fields=["obra", "numero"], name="ep_unico_por_obra"),
            models.CheckConstraint(
                condition=Q(envio_desde__isnull=True) | Q(envio_hasta__isnull=True)
                | Q(envio_desde__lte=models.F("envio_hasta")),
                name="ep_ventana_ordenada",
            ),
        ]

    def __str__(self):
        return f"{self.obra} · EP {self.numero}"

    def semaforo(self, hoy: date):
        """(nivel, texto). nivel: rojo, ambar, verde u ok."""
        E = self.Estado
        if self.estado == E.PAGADO:
            return "ok", "Pagado"
        if self.estado == E.TRABADO:
            return "rojo", "Trabado"
        if self.estado == E.ENVIADO:
            if self.pago_previsto and hoy > self.pago_previsto:
                dias = (hoy - self.pago_previsto).days
                return "rojo", f"Pago atrasado {dias} día{'s' if dias != 1 else ''}"
            return "verde", "Enviado, esperando pago"
        # Falta hoja de ruta o listo para enviar: manda la ventana de envío.
        if self.envio_hasta and hoy > self.envio_hasta:
            dias = (hoy - self.envio_hasta).days
            return "rojo", f"Envío atrasado {dias} día{'s' if dias != 1 else ''}"
        if self.envio_desde and hoy >= self.envio_desde:
            return "ambar", "Toca enviarlo ahora"
        return "verde", "Todavía no toca"


class LibroAsistencia(models.Model):
    class Estado(models.TextChoices):
        PENDIENTE = "pendiente", "Pendiente"
        ENVIADO = "enviado", "Enviado"
        CORRECCION = "correccion", "En corrección"
        APROBADO = "aprobado", "Aprobado"
        NO_APLICA = "no_aplica", "No aplica"

    LISTOS = (Estado.APROBADO, Estado.NO_APLICA)

    obra = models.ForeignKey(Obra, on_delete=models.PROTECT, related_name="libros")
    anio = models.PositiveSmallIntegerField("año")
    mes = models.PositiveSmallIntegerField()
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.PENDIENTE)
    nota = models.CharField(max_length=300, blank=True)
    actualizado = models.DateTimeField(auto_now=True)
    actualizado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )

    class Meta:
        ordering = ["-anio", "-mes", "obra__nombre"]
        verbose_name = "libro de asistencia"
        verbose_name_plural = "libros de asistencia"
        constraints = [
            models.UniqueConstraint(fields=["obra", "anio", "mes"], name="libro_unico_por_mes"),
            models.CheckConstraint(condition=Q(mes__gte=1, mes__lte=12), name="libro_mes_valido"),
        ]

    def __str__(self):
        return f"{self.obra} · {self.mes:02d}/{self.anio}"


class Trabajador(models.Model):
    nombre = models.CharField(max_length=150)
    rut = models.CharField(max_length=12, blank=True)
    cargo = models.CharField(max_length=100, blank=True)
    activo = models.BooleanField(default=True)
    obras = models.ManyToManyField(Obra, blank=True, related_name="trabajadores")

    class Meta:
        ordering = ["nombre"]
        verbose_name = "trabajador"
        verbose_name_plural = "trabajadores"
        constraints = [
            models.UniqueConstraint(fields=["rut"], condition=~Q(rut=""), name="trabajador_rut_unico"),
        ]

    def __str__(self):
        return self.nombre


class DocumentoTrabajador(models.Model):
    """Solo los documentos que vencen: son los que traban la entrada a obra."""

    class Tipo(models.TextChoices):
        AFP = "afp", "Certificado AFP"
        SALUD = "salud", "Certificado Fonasa o Isapre"
        ANTECEDENTES = "antecedentes", "Certificado de antecedentes"
        ALTURA = "altura", "Examen de altura"

    trabajador = models.ForeignKey(Trabajador, on_delete=models.CASCADE, related_name="documentos")
    tipo = models.CharField(max_length=14, choices=Tipo.choices)
    vence = models.DateField()
    nota = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["vence"]
        verbose_name = "documento de trabajador"
        verbose_name_plural = "documentos de trabajadores"
        constraints = [
            models.UniqueConstraint(fields=["trabajador", "tipo"], name="documento_unico_por_tipo"),
        ]

    def __str__(self):
        return f"{self.trabajador} · {self.get_tipo_display()}"

    def semaforo(self, hoy: date):
        if self.vence < hoy:
            return "rojo", f"Vencido el {self.vence:%d-%m-%Y}"
        if self.vence <= hoy + timedelta(days=DIAS_AVISO_DOCUMENTO):
            dias = (self.vence - hoy).days
            if dias == 0:
                return "ambar", "Vence hoy"
            return "ambar", f"Vence en {dias} día{'s' if dias != 1 else ''}"
        return "verde", f"Vigente hasta el {self.vence:%d-%m-%Y}"
