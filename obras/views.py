from datetime import date, timedelta

from django.contrib import messages
from django.db.models import Prefetch
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .forms import EstadoPagoForm, ObraForm, TrabajadorForm
from .models import DIAS_AVISO_DOCUMENTO, DocumentoTrabajador, EstadoPago, LibroAsistencia, Obra, Trabajador
from .permisos import obras_requerido

ORDEN_NIVEL = {"rojo": 0, "ambar": 1, "verde": 2, "ok": 3}

# Lo que casi siempre pasa después, como un solo botón por fila. Un cambio
# distinto (volver atrás, marcar trabado) queda en "Otro cambio".
E, L = EstadoPago.Estado, LibroAsistencia.Estado
SIGUIENTE_EP = {
    E.FALTA_HHRR: (E.POR_ENVIAR, "Llegó la hoja de ruta"),
    E.POR_ENVIAR: (E.ENVIADO, "Ya lo envié"),
    E.ENVIADO: (E.PAGADO, "Ya pagaron"),
    E.TRABADO: (E.PAGADO, "Ya pagaron"),
}
SIGUIENTE_LIBRO = {
    L.PENDIENTE: (L.ENVIADO, "Ya lo mandé"),
    L.ENVIADO: (L.APROBADO, "Lo aprobaron"),
    L.CORRECCION: (L.ENVIADO, "Ya lo corregí y mandé"),
}


def _paso(tabla, estado):
    siguiente = tabla.get(estado)
    return {"estado": siguiente[0], "texto": siguiente[1]} if siguiente else None
MESES = ["", "enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
         "septiembre", "octubre", "noviembre", "diciembre"]


# ---------------------------------------------------------------- utilidades

def _mes_anterior(anio, mes):
    return (anio - 1, 12) if mes == 1 else (anio, mes - 1)


def _mes_siguiente(anio, mes):
    return (anio + 1, 1) if mes == 12 else (anio, mes + 1)


def _mes_pedido(request, hoy):
    """El libro que se persigue es el del mes que terminó: en diciembre, el de noviembre."""
    valor = request.GET.get("mes", "")
    try:
        anio, mes = (int(x) for x in valor.split("-"))
        if 2020 <= anio <= 2100 and 1 <= mes <= 12:
            return anio, mes
    except ValueError:
        pass
    return _mes_anterior(hoy.year, hoy.month)


def _volver(request, por_defecto):
    destino = request.POST.get("next", "")
    if destino and url_has_allowed_host_and_scheme(destino, {request.get_host()}, request.is_secure()):
        return redirect(destino)
    return redirect(por_defecto)


def _filas_ep(eps, hoy):
    filas = []
    for ep in eps:
        nivel, texto = ep.semaforo(hoy)
        filas.append({"ep": ep, "nivel": nivel, "texto": texto, "paso": _paso(SIGUIENTE_EP, ep.estado)})
    filas.sort(key=lambda f: (
        ORDEN_NIVEL[f["nivel"]],
        f["ep"].envio_hasta or f["ep"].pago_previsto or date.max,
        f["ep"].obra.nombre,
    ))
    return filas


def _filas_libro(obras, anio, mes):
    libros = {l.obra_id: l for l in LibroAsistencia.objects.filter(anio=anio, mes=mes)}
    filas = []
    for obra in obras:
        if not obra.pide_libro(anio, mes):
            continue
        libro = libros.get(obra.pk)
        estado = libro.estado if libro else LibroAsistencia.Estado.PENDIENTE
        filas.append({
            "obra": obra,
            "libro": libro,
            "estado": estado,
            "estado_txt": LibroAsistencia.Estado(estado).label,
            "listo": estado in LibroAsistencia.LISTOS,
            "paso": _paso(SIGUIENTE_LIBRO, estado),
        })
    filas.sort(key=lambda f: (f["listo"], f["obra"].nombre))
    return filas


def _filas_documento(documentos, hoy):
    filas = []
    for doc in documentos:
        nivel, texto = doc.semaforo(hoy)
        filas.append({"doc": doc, "nivel": nivel, "texto": texto})
    return filas


# ---------------------------------------------------------------- tablero

@obras_requerido
def tablero(request):
    hoy = timezone.localdate()
    anio, mes = _mes_pedido(request, hoy)

    eps = EstadoPago.objects.filter(estado__in=EstadoPago.ABIERTOS).select_related("obra")
    filas_ep = _filas_ep(eps, hoy)

    obras = list(Obra.objects.filter(activa=True))
    filas_libro = _filas_libro(obras, anio, mes)

    documentos = (
        DocumentoTrabajador.objects
        .filter(trabajador__activo=True, vence__lte=hoy + timedelta(days=DIAS_AVISO_DOCUMENTO))
        .select_related("trabajador")
        .prefetch_related(Prefetch("trabajador__obras", queryset=Obra.objects.filter(activa=True)))
    )
    filas_doc = _filas_documento(documentos, hoy)

    contexto = {
        "hoy": hoy,
        "filas_ep": filas_ep,
        "ep_rojos": sum(1 for f in filas_ep if f["nivel"] == "rojo"),
        "ep_toca": sum(1 for f in filas_ep if f["nivel"] == "ambar"),
        "ep_esperando": sum(1 for f in filas_ep if f["ep"].estado == EstadoPago.Estado.ENVIADO
                            and f["nivel"] != "rojo"),
        "filas_libro": filas_libro,
        "libros_faltan": sum(1 for f in filas_libro if not f["listo"]),
        "anio": anio,
        "mes": mes,
        "mes_txt": f"{MESES[mes]} {anio}",
        "mes_antes": "%d-%02d" % _mes_anterior(anio, mes),
        "mes_despues": "%d-%02d" % _mes_siguiente(anio, mes),
        "filas_doc": filas_doc,
        "docs_vencidos": sum(1 for f in filas_doc if f["nivel"] == "rojo"),
        "estados_ep": EstadoPago.Estado.choices,
        "estados_libro": LibroAsistencia.Estado.choices,
        "sin_obras": not obras,
    }
    return render(request, "obras/tablero.html", contexto)


# ---------------------------------------------------------------- acciones rápidas

@require_POST
@obras_requerido
def ep_estado(request, pk):
    ep = get_object_or_404(EstadoPago.objects.select_related("obra"), pk=pk)
    estado = request.POST.get("estado", "")
    if estado not in EstadoPago.Estado.values:
        messages.error(request, "Ese estado no existe.")
        return _volver(request, "obras:tablero")
    ep.estado = estado
    if "nota" in request.POST:
        ep.nota = request.POST["nota"].strip()[:300]
    ep.actualizado_por = request.user
    ep.save(update_fields=["estado", "nota", "actualizado", "actualizado_por"])
    messages.success(request, f"{ep.obra} EP {ep.numero}: {ep.get_estado_display().lower()}.")
    return _volver(request, "obras:tablero")


@require_POST
@obras_requerido
def libro_estado(request, obra_pk, anio, mes):
    obra = get_object_or_404(Obra, pk=obra_pk)
    if not (1 <= mes <= 12 and 2020 <= anio <= 2100):
        raise Http404
    estado = request.POST.get("estado", "")
    if estado not in LibroAsistencia.Estado.values:
        messages.error(request, "Ese estado no existe.")
        return _volver(request, "obras:tablero")
    valores = {"estado": estado, "actualizado_por": request.user}
    if "nota" in request.POST:
        valores["nota"] = request.POST["nota"].strip()[:300]
    LibroAsistencia.objects.update_or_create(obra=obra, anio=anio, mes=mes, defaults=valores)
    messages.success(
        request, f"Libro de {MESES[mes]} de {obra}: {LibroAsistencia.Estado(estado).label.lower()}.",
    )
    return _volver(request, "obras:tablero")


# ---------------------------------------------------------------- obra

@obras_requerido
def obra_detalle(request, pk):
    obra = get_object_or_404(Obra, pk=pk)
    hoy = timezone.localdate()
    eps = list(obra.estados_pago.select_related("obra").order_by("-numero"))
    filas_ep = [{"ep": ep, "nivel": ep.semaforo(hoy)[0], "texto": ep.semaforo(hoy)[1]} for ep in eps]
    trabajadores = obra.trabajadores.filter(activo=True).prefetch_related("documentos")
    filas_trab = []
    for t in trabajadores:
        docs = _filas_documento(t.documentos.all(), hoy)
        peor = min((d["nivel"] for d in docs), key=ORDEN_NIVEL.get, default="ok")
        filas_trab.append({"t": t, "docs": docs, "nivel": peor})
    contexto = {
        "obra": obra,
        "filas_ep": filas_ep,
        "libros": obra.libros.order_by("-anio", "-mes")[:12],
        "filas_trab": filas_trab,
        "estados_ep": EstadoPago.Estado.choices,
    }
    return render(request, "obras/obra_detalle.html", contexto)


@obras_requerido
def obra_form(request, pk=None):
    obra = get_object_or_404(Obra, pk=pk) if pk else None
    form = ObraForm(request.POST or None, instance=obra)
    if request.method == "POST" and form.is_valid():
        obra = form.save()
        messages.success(request, f"Obra {obra} guardada.")
        return redirect("obras:obra", pk=obra.pk)
    titulo = f"Editar {obra}" if obra else "Nueva obra"
    volver = reverse("obras:obra", args=[obra.pk]) if obra else reverse("obras:tablero")
    return render(request, "obras/form.html", {"form": form, "titulo": titulo, "volver": volver})


@obras_requerido
def ep_form(request, obra_pk=None, pk=None):
    if pk:
        ep = get_object_or_404(EstadoPago.objects.select_related("obra"), pk=pk)
        obra = ep.obra
    else:
        ep = None
        obra = get_object_or_404(Obra, pk=obra_pk)
    form = EstadoPagoForm(request.POST or None, instance=ep, obra=obra)
    if request.method == "POST" and form.is_valid():
        ep = form.save(commit=False)
        ep.obra = obra
        ep.actualizado_por = request.user
        ep.save()
        messages.success(request, f"{obra} EP {ep.numero} guardado.")
        return redirect("obras:obra", pk=obra.pk)
    titulo = f"{obra} · EP {ep.numero}" if ep else f"{obra} · nuevo estado de pago"
    return render(request, "obras/form.html", {
        "form": form, "titulo": titulo, "volver": reverse("obras:obra", args=[obra.pk]),
    })


# ---------------------------------------------------------------- trabajadores

@obras_requerido
def trabajadores(request):
    hoy = timezone.localdate()
    lista = (
        Trabajador.objects.filter(activo=True)
        .prefetch_related("documentos", Prefetch("obras", queryset=Obra.objects.filter(activa=True)))
    )
    filas = []
    for t in lista:
        docs = _filas_documento(t.documentos.all(), hoy)
        peor = min((d["nivel"] for d in docs), key=ORDEN_NIVEL.get, default="ok")
        filas.append({"t": t, "docs": docs, "nivel": peor})
    return render(request, "obras/trabajadores.html", {"filas": filas})


@obras_requerido
def trabajador_form(request, pk=None):
    trabajador = get_object_or_404(Trabajador, pk=pk) if pk else None
    form = TrabajadorForm(request.POST or None, instance=trabajador)
    if request.method == "POST" and form.is_valid():
        trabajador = form.save()
        messages.success(request, f"{trabajador} guardado.")
        return redirect("obras:trabajadores")
    titulo = f"Editar {trabajador}" if trabajador else "Nuevo trabajador"
    return render(request, "obras/form.html", {
        "form": form, "titulo": titulo, "volver": reverse("obras:trabajadores"), "con_documentos": True,
    })
