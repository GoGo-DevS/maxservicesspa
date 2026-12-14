"""Lo que dice el Inicio y los números del menú, en un solo lugar.

El tablero de Obras arma sus filas con las mismas reglas (semáforo de cada EP,
libro del mes que terminó, documentos a 30 días): aquí solo se cuentan.
Son consultas fijas, no una por fila (criterio G-04).
"""
from datetime import timedelta

from .models import DIAS_AVISO_DOCUMENTO, DocumentoTrabajador, EstadoPago, LibroAsistencia, Obra

MESES = ["", "enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
         "septiembre", "octubre", "noviembre", "diciembre"]
ORDEN_NIVEL = {"rojo": 0, "ambar": 1, "verde": 2, "ok": 3}


def mes_que_termino(hoy):
    return (hoy.year - 1, 12) if hoy.month == 1 else (hoy.year, hoy.month - 1)


def estados_de_pago(hoy):
    """Los EP abiertos con su semáforo, lo más urgente primero."""
    filas = []
    for ep in EstadoPago.objects.filter(estado__in=EstadoPago.ABIERTOS).select_related("obra"):
        nivel, texto = ep.semaforo(hoy)
        filas.append({"ep": ep, "nivel": nivel, "texto": texto})
    filas.sort(key=lambda f: (
        ORDEN_NIVEL[f["nivel"]],
        f["ep"].envio_hasta or f["ep"].pago_previsto or hoy.max,
        f["ep"].obra.nombre,
    ))
    return filas


def libros_que_faltan(hoy):
    anio, mes = mes_que_termino(hoy)
    listos = set(
        LibroAsistencia.objects.filter(anio=anio, mes=mes, estado__in=LibroAsistencia.LISTOS)
        .values_list("obra_id", flat=True)
    )
    faltan = [o for o in Obra.objects.filter(activa=True) if o.pide_libro(anio, mes) and o.pk not in listos]
    return {"faltan": faltan, "mes_txt": MESES[mes], "anio": anio, "mes": mes}


def documentos_por_vencer(hoy):
    docs = list(
        DocumentoTrabajador.objects
        .filter(trabajador__activo=True, vence__lte=hoy + timedelta(days=DIAS_AVISO_DOCUMENTO))
        .select_related("trabajador")
    )
    return {"vencidos": [d for d in docs if d.vence < hoy], "por_vencer": [d for d in docs if d.vence >= hoy]}


def obras_rojas(hoy):
    """Para el número rojo del menú: EP atrasados o trabados."""
    return sum(1 for f in estados_de_pago(hoy) if f["nivel"] == "rojo")
