import email
import hashlib
import logging
import re
from functools import wraps
from urllib.parse import quote
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db.models import Prefetch, Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from . import avisos, correo
from .models import Evento, Mensaje, Sincronizacion, Solicitud
from .permisos import panel_requerido, puede_ver, responde, sin_indexar
from .sincronizar import sincronizar
from .vigencia import desde as desde_corte, vigentes

logger = logging.getLogger(__name__)

PESTANAS = [
    ("por_responder", "Por responder"),
    ("respondidas", "Respondidas"),
    ("otros", "Otros"),
]
# Direcciones de la primera version (marcadores guardados) siguen sirviendo.
ALIAS = {"en_curso": "respondidas", "cerradas": "respondidas", "todas": "por_responder"}
NOMBRE_PESTANA = dict(PESTANAS)
CERRADOS = Solicitud.ESTADOS_CERRADOS
OTRO = Solicitud.Categoria.OTRO


# ---------------------------------------------------------------- utilidades

def _filtro(ver):
    base = vigentes(Solicitud.objects.all())
    no_otro = ~Q(categoria=OTRO)
    if ver == "por_responder":
        return (
            base.filter(no_otro, esperando_desde__isnull=False)
            .exclude(estado__in=CERRADOS)
            .order_by("esperando_desde")
        )
    if ver == "respondidas":
        return base.filter(no_otro).filter(
            Q(esperando_desde__isnull=True) | Q(estado__in=CERRADOS)
        ).order_by("-actividad_en", "-pk")
    if ver == "otros":
        return base.filter(categoria=OTRO).order_by("-actividad_en", "-pk")
    return base.order_by("-actividad_en", "-pk")


def por_responder():
    """Las que esperan respuesta: el número del menú y del Inicio."""
    return _filtro("por_responder")


def _pestana_de(s):
    if s.categoria == OTRO:
        return "otros"
    if s.esperando_desde and not s.cerrada:
        return "por_responder"
    return "respondidas"


def _hace(fecha, ahora):
    if not fecha:
        return ""
    seg = max(0, (ahora - fecha).total_seconds())
    if seg < 3600:
        return f"hace {max(1, int(seg // 60))} min"
    if seg < 86400:
        return f"hace {int(seg // 3600)} h"
    dias = int(seg // 86400)
    return "ayer" if dias == 1 else f"hace {dias} días"


def _nivel(dias):
    if dias is None:
        return "ok"
    if dias >= avisos.umbral():
        return "rojo"
    if dias >= avisos.umbral() / 2:
        return "ambar"
    return "verde"


def _dias_txt(dias):
    if dias is None:
        return ""
    if dias < 1 / 24:
        return "recién"
    if dias < 1:
        return f"{int(round(dias * 24))} h"
    if abs(dias - round(dias)) < 0.05:
        n = int(round(dias))
        return "1 día" if n == 1 else f"{n} días"
    return f"{dias:.1f} días".replace(".", ",")


def _gmail_url(solicitud):
    if not solicitud.gmail_hilo:
        return ""
    try:
        hilo = format(int(solicitud.gmail_hilo), "x")
    except ValueError:
        return ""
    cuenta = getattr(settings, "PANEL_IMAP_USER", "") or "0"
    return f"https://mail.google.com/mail/u/?authuser={cuenta}#all/{hilo}"


def _whatsapp(telefono):
    digitos = re.sub(r"\D", "", telefono or "")
    if len(digitos) == 9 and digitos.startswith("9"):
        digitos = "56" + digitos
    if len(digitos) == 11 and digitos.startswith("56"):
        return f"https://wa.me/{digitos}"
    return ""


def _sincronizar_si_corresponde(request):
    if not getattr(settings, "PANEL_SINCRONIZAR_AL_ABRIR", True) or not correo.hay_credencial():
        return
    estado = Sincronizacion.actual()
    minutos = getattr(settings, "PANEL_SINCRONIZAR_CADA_MIN", 5)
    if estado.ultima_corrida and timezone.now() - estado.ultima_corrida < timedelta(minutes=minutos):
        return
    try:
        sincronizar(maximo=150)
    except Exception as exc:
        logger.warning("Panel: la sincronizacion al abrir fallo: %s", exc)
        messages.warning(request, "No se pudo leer el correo recién. Se muestra lo último guardado.")


# ---------------------------------------------------------------- vistas

def _entrada_requerida(vista):
    """El Inicio: entra quien ve cotizaciones, obras o las dos (G-03)."""

    @wraps(vista)
    def envoltura(request, *args, **kwargs):
        from obras.permisos import puede_ver_obras  # obras importa de aqui: import tardio

        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), reverse("cotizaciones:entrar"))
        if not (puede_ver(request.user) or puede_ver_obras(request.user)):
            raise PermissionDenied("Esta cuenta no tiene acceso al panel.")
        return sin_indexar(vista(request, *args, **kwargs))

    return envoltura


@_entrada_requerida
def inicio(request):
    """Lo que toca hoy, en orden: lo rojo primero. Cada tarjeta lleva a donde se resuelve."""
    from obras import resumen
    from obras.permisos import puede_ver_obras

    ahora = timezone.now()
    hoy = timezone.localdate()
    tarjetas = []

    if puede_ver(request.user):
        _sincronizar_si_corresponde(request)
        pendientes = list(por_responder().only("pk", "cliente_nombre", "cliente_empresa", "cliente_email",
                                               "esperando_desde")[:1])
        n = por_responder().count()
        if n:
            mas_antigua = pendientes[0]
            dias = avisos.dias_habiles(mas_antigua.esperando_desde, ahora)
            nivel = _nivel(dias)
            tarjetas.append({
                "clave": "cotizaciones",
                "nivel": nivel,
                "numero": n,
                "titulo": "cliente espera respuesta" if n == 1 else "clientes esperan respuesta",
                "texto": f"El que más espera: {mas_antigua.titulo}, hace {_dias_txt(dias)}.",
                "boton": "Responder",
                "url": reverse("cotizaciones:bandeja") + "?ver=por_responder",
            })
        else:
            tarjetas.append({
                "clave": "cotizaciones", "nivel": "ok", "numero": 0,
                "titulo": "cotizaciones por responder",
                "texto": "Todos los que escribieron tienen respuesta.",
                "boton": "Ver cotizaciones", "url": reverse("cotizaciones:bandeja"),
            })

    if puede_ver_obras(request.user):
        filas = resumen.estados_de_pago(hoy)
        rojos = [f for f in filas if f["nivel"] == "rojo"]
        toca = [f for f in filas if f["nivel"] == "ambar"]
        if rojos:
            primero = rojos[0]
            tarjetas.append({
                "clave": "ep", "nivel": "rojo", "numero": len(rojos),
                "titulo": "estado de pago atrasado" if len(rojos) == 1 else "estados de pago atrasados",
                "texto": f"Parte por {primero['ep'].obra} EP {primero['ep'].numero}: {primero['texto'].lower()}.",
                "boton": "Ver estados de pago", "url": reverse("obras:tablero") + "#ep",
            })
        if toca:
            tarjetas.append({
                "clave": "ep-enviar", "nivel": "ambar", "numero": len(toca),
                "titulo": "estado de pago toca enviar" if len(toca) == 1 else "estados de pago toca enviar",
                "texto": "Ya están en su semana de envío: " + ", ".join(
                    f"{f['ep'].obra} EP {f['ep'].numero}" for f in toca[:3]) + ("…" if len(toca) > 3 else "."),
                "boton": "Ver estados de pago", "url": reverse("obras:tablero") + "#ep",
            })
        if not rojos and not toca:
            tarjetas.append({
                "clave": "ep", "nivel": "ok", "numero": 0, "titulo": "estados de pago atrasados",
                "texto": "Ninguno atrasado ni por enviar esta semana.",
                "boton": "Ver estados de pago", "url": reverse("obras:tablero") + "#ep",
            })

        libros = resumen.libros_que_faltan(hoy)
        n = len(libros["faltan"])
        tarjetas.append({
            "clave": "libros", "nivel": "rojo" if n and hoy.day > 10 else "ambar" if n else "ok",
            "numero": n,
            "titulo": f"libro{'s' if n != 1 else ''} de asistencia de {libros['mes_txt']} "
                      f"{'que faltan' if n != 1 else 'que falta'}",
            "texto": ("Faltan: " + ", ".join(o.nombre for o in libros["faltan"][:4]) + ("…" if n > 4 else "."))
            if n else f"Están todos los de {libros['mes_txt']}.",
            "boton": "Ver libros", "url": reverse("obras:tablero") + "#libros",
        })

        docs = resumen.documentos_por_vencer(hoy)
        vencidos, por_vencer = docs["vencidos"], docs["por_vencer"]
        if vencidos or por_vencer:
            tarjetas.append({
                "clave": "docs", "nivel": "rojo" if vencidos else "ambar",
                "numero": len(vencidos) or len(por_vencer),
                "titulo": (f"documento{'s' if len(vencidos) != 1 else ''} vencido{'s' if len(vencidos) != 1 else ''}"
                           if vencidos else
                           f"documento{'s' if len(por_vencer) != 1 else ''} vence{'n' if len(por_vencer) != 1 else ''} este mes"),
                "texto": "De: " + ", ".join(sorted({d.trabajador.nombre for d in (vencidos or por_vencer)})[:4]) + ".",
                "boton": "Ver trabajadores", "url": reverse("obras:trabajadores"),
            })

    orden = {"rojo": 0, "ambar": 1, "verde": 2, "ok": 3}
    tarjetas.sort(key=lambda t: orden[t["nivel"]])
    urgentes = sum(1 for t in tarjetas if t["nivel"] in ("rojo", "ambar"))
    return render(request, "cotizaciones/inicio.html", {
        "tarjetas": tarjetas,
        "urgentes": urgentes,
    })


@panel_requerido
def bandeja(request):
    _sincronizar_si_corresponde(request)
    ahora = timezone.now()
    ver = ALIAS.get(request.GET.get("ver", ""), request.GET.get("ver", "por_responder"))
    if ver not in NOMBRE_PESTANA:
        ver = "por_responder"
    q = (request.GET.get("q") or "").strip()[:80]

    if q:
        # La busqueda mira todo, no solo la pestana abierta.
        qs = _filtro("todas").filter(
            Q(cliente_nombre__icontains=q)
            | Q(cliente_email__icontains=q)
            | Q(cliente_empresa__icontains=q)
            | Q(asunto__icontains=q)
        )
    else:
        qs = _filtro(ver)
    qs = qs.select_related("vista_por").prefetch_related(
        Prefetch("mensajes", queryset=Mensaje.objects.only("id", "solicitud_id", "adjuntos"))
    )
    pagina = Paginator(qs, 40).get_page(request.GET.get("pagina"))
    filas = []
    for s in pagina.object_list:
        dias = avisos.dias_habiles(s.esperando_desde, ahora) if s.esperando_desde else None
        mensajes = list(s.mensajes.all())
        pestana = _pestana_de(s)
        filas.append(
            {
                "s": s,
                "hace": _hace(s.actividad_en or s.recibida_en, ahora),
                "dias_txt": _dias_txt(dias) if pestana == "por_responder" else "",
                "nivel": _nivel(dias) if pestana == "por_responder" else "ok",
                "adjuntos": sum(len(m.adjuntos or []) for m in mensajes),
                "correos": len(mensajes),
                "pestana": pestana,
                "pestana_txt": NOMBRE_PESTANA[pestana],
            }
        )

    conteos = {clave: _filtro(clave).count() for clave in NOMBRE_PESTANA}
    vencidas = sum(
        1
        for desde, cat in _filtro("por_responder").values_list("esperando_desde", "categoria")
        if cat == Solicitud.Categoria.COTIZACION
        and avisos.dias_habiles(desde, ahora) >= avisos.umbral()
    )
    estado = Sincronizacion.actual()
    return render(
        request,
        "cotizaciones/bandeja.html",
        {
            "filas": filas,
            "pagina": pagina,
            "ver": "" if q else ver,
            "q": q,
            "pestanas": [(k, v, conteos[k]) for k, v in PESTANAS],
            "vencidas": vencidas,
            "desde": desde_corte(),
            "sync": estado,
            "sync_hace": _hace(estado.ultima_corrida, ahora) if estado.ultima_corrida else "",
            "hay_credencial": correo.hay_credencial(),
        },
    )


@panel_requerido
def detalle(request, pk):
    s = get_object_or_404(Solicitud.objects.select_related("vista_por"), pk=pk)
    ahora = timezone.now()
    if responde(request.user) and s.vista_en is None:
        s.vista_en = ahora
        s.vista_por = request.user
        campos = ["vista_en", "vista_por", "actualizada_en"]
        if s.estado == Solicitud.Estado.NUEVA:
            s.estado = Solicitud.Estado.VISTA
            campos.append("estado")
        s.save(update_fields=campos)
        s.registrar(Evento.Tipo.VISTA, f"La abrió {_nombre(request.user)}", request.user)
    dias = avisos.dias_habiles(s.esperando_desde, ahora) if s.esperando_desde else None
    mensajes = []
    for m in s.mensajes.all():
        m.lista_adjuntos = [
            {
                "nombre": nombre,
                "imagen": nombre.lower().endswith(correo.EXT_IMAGEN),
                "url": reverse("cotizaciones:adjunto", args=[m.pk, i]),
            }
            for i, nombre in enumerate(m.adjuntos or [])
        ]
        mensajes.append(m)
    return render(
        request,
        "cotizaciones/detalle.html",
        {
            "s": s,
            "mensajes": mensajes,
            "eventos": s.eventos.select_related("usuario").order_by("-creado_en", "-pk"),
            "dias": dias,
            "dias_txt": _dias_txt(dias),
            "nivel": _nivel(dias),
            "hace": _hace(s.recibida_en, ahora),
            "gmail_url": _gmail_url(s),
            "whatsapp_url": _whatsapp(s.cliente_telefono),
            "etapas": [
                (v, l)
                for v, l in Solicitud.Estado.choices
                if v not in (Solicitud.Estado.NUEVA, Solicitud.Estado.VISTA)
            ],
            "pestana": _pestana_de(s),
            "hace_actividad": _hace(s.actividad_en, ahora) if s.actividad_en else "",
        },
    )


TOPE_CACHE_ADJUNTOS = 15 * 1024 * 1024


def _adjuntos_del_correo(message_id):
    """Trae el correo completo desde Gmail y devuelve sus adjuntos. Queda 10
    minutos en memoria para que las miniaturas de un mismo correo no abran una
    conexion cada una."""
    clave = "panel-adj:" + hashlib.sha1(message_id.encode()).hexdigest()
    partes = cache.get(clave)
    if partes is not None:
        return partes
    with correo.LectorImap(timeout=30) as lector:
        crudo = lector.buscar_por_message_id(message_id)
    if crudo is None:
        raise LookupError("El correo ya no está en la casilla.")
    partes = correo.adjuntos_de(email.message_from_bytes(crudo))
    if sum(len(p["datos"]) for p in partes) <= TOPE_CACHE_ADJUNTOS:
        cache.set(clave, partes, 600)
    return partes


def _texto(contenido, estado):
    return HttpResponse(contenido, status=estado, content_type="text/plain; charset=utf-8")


@panel_requerido
def adjunto(request, pk, n):
    """Muestra (imagen o PDF) o descarga (todo lo demas) un adjunto. El archivo
    no se guarda en el sitio: se lee de Gmail cada vez, que es donde vive."""
    msj = get_object_or_404(Mensaje, pk=pk)
    nombres = msj.adjuntos or []
    if n >= len(nombres):
        raise Http404("Ese adjunto no existe.")
    nombre = nombres[n]
    try:
        partes = _adjuntos_del_correo(msj.message_id)
    except correo.FaltaCredencial:
        return _texto("Falta la clave del correo de contacto@.", 503)
    except LookupError as exc:
        return _texto(str(exc), 404)
    except Exception:
        logger.exception("Panel: no se pudo traer el adjunto %s de %s", n, msj.message_id)
        return _texto("No se pudo traer el archivo desde el correo. Prueba de nuevo en un rato.", 502)
    parte = partes[n] if n < len(partes) and partes[n]["nombre"] == nombre else None
    parte = parte or next((p for p in partes if p["nombre"] == nombre), None)
    if parte is None:
        raise Http404("El adjunto no aparece en el correo.")
    en_linea = parte["tipo"] in correo.TIPOS_EN_LINEA
    respuesta = HttpResponse(
        parte["datos"], content_type=parte["tipo"] if en_linea else "application/octet-stream"
    )
    modo = "inline" if en_linea else "attachment"
    respuesta["Content-Disposition"] = modo + "; filename*=UTF-8''" + quote(nombre)
    respuesta["X-Content-Type-Options"] = "nosniff"
    if parte["tipo"].startswith("image/"):
        respuesta["Content-Security-Policy"] = "sandbox; default-src 'none'"
    return respuesta


def _nombre(user):
    return user.get_full_name() or user.get_username()


@require_POST
@panel_requerido
def accion(request, pk):
    s = get_object_or_404(Solicitud, pk=pk)
    tipo = request.POST.get("accion", "")
    valor = request.POST.get("valor", "")
    quien = _nombre(request.user)
    ahora = timezone.now()

    if tipo == "estado" and valor in Solicitud.Estado.values:
        if valor == Solicitud.Estado.RESPONDIDA:
            s.marcar_respondida(ahora, quien, request.user, f"{quien} la marcó como respondida")
            s.refresh_from_db()
            if s.estado != Solicitud.Estado.RESPONDIDA:
                s.estado = Solicitud.Estado.RESPONDIDA
                s.save(update_fields=["estado", "actualizada_en"])
        else:
            anterior = s.get_estado_display()
            s.estado = valor
            campos = ["estado", "actualizada_en"]
            if valor != Solicitud.Estado.VISTA:
                # Cotizada, Ganada o Perdida: el cliente ya no espera nada de Max.
                s.esperando_desde = None
                campos.append("esperando_desde")
            s.save(update_fields=campos)
            s.registrar(
                Evento.Tipo.ESTADO, f"{anterior} → {s.get_estado_display()}", request.user
            )
        messages.success(request, f"Etapa: {s.get_estado_display()}.")
    elif tipo == "categoria" and valor in Solicitud.Categoria.values:
        s.categoria = valor
        campos = ["categoria", "actualizada_en"]
        if valor == Solicitud.Categoria.OTRO:
            s.esperando_desde = None
            campos.append("esperando_desde")
        elif s.esperando_desde is None and s.respondida_en is None and not s.cerrada:
            s.esperando_desde = s.recibida_en
            campos.append("esperando_desde")
        s.save(update_fields=campos)
        s.registrar(Evento.Tipo.CATEGORIA, s.get_categoria_display(), request.user)
        messages.success(request, f"Marcada como: {s.get_categoria_display()}.")
    elif tipo == "pendiente":
        # Para corregir un "Ya la respondi" marcado por error.
        s.esperando_desde = s.actividad_en or s.recibida_en
        s.estado = Solicitud.Estado.VISTA if s.vista_en else Solicitud.Estado.NUEVA
        s.save(update_fields=["esperando_desde", "estado", "actualizada_en"])
        s.registrar(Evento.Tipo.ESTADO, "Volvió a Por responder", request.user)
        messages.success(request, "Volvió a Por responder.")
    elif tipo == "nota":
        texto = (request.POST.get("texto") or "").strip()
        if texto:
            s.registrar(Evento.Tipo.NOTA, texto, request.user)
            messages.success(request, "Nota guardada.")
    else:
        messages.error(request, "Acción no reconocida.")
    return redirect("cotizaciones:detalle", pk=s.pk)


@require_POST
@panel_requerido
def sincronizar_ahora(request):
    try:
        r = sincronizar()
    except correo.FaltaCredencial as exc:
        messages.error(request, str(exc))
    except Exception as exc:
        logger.exception("Panel: sincronizacion manual")
        messages.error(request, f"No se pudo leer el correo: {exc.__class__.__name__}.")
    else:
        messages.success(
            request,
            f"Correo leído: {r['nuevas']} nuevas, {r['respuestas']} respuestas detectadas.",
        )
    return redirect("cotizaciones:bandeja")


@csrf_exempt
@require_POST
def tarea(request):
    """La llama el cron de GitHub Actions: lee el correo y manda los avisos."""
    esperado = getattr(settings, "PANEL_CRON_TOKEN", "")
    recibido = request.headers.get("X-Panel-Token", "")
    if not esperado or not constant_time_compare(recibido, esperado):
        return sin_indexar(JsonResponse({"ok": False}, status=403))
    salida = {"ok": True}
    try:
        salida["sincronizacion"] = sincronizar()
    except Exception as exc:
        logger.exception("Panel: sincronizacion del cron")
        salida["ok"] = False
        salida["sincronizacion"] = {"error": exc.__class__.__name__}
    try:
        salida["avisos"] = avisos.enviar_avisos()
    except Exception as exc:
        logger.exception("Panel: avisos del cron")
        salida["ok"] = False
        salida["avisos"] = {"error": exc.__class__.__name__}
    return sin_indexar(JsonResponse(salida, status=200 if salida["ok"] else 500))


# ---------------------------------------------------------------- sesion

INTENTOS_MAX = 8
INTENTOS_VENTANA = 15 * 60


def _ip(request):
    reenviada = request.META.get("HTTP_X_FORWARDED_FOR", "")
    return (reenviada.split(",")[0].strip() if reenviada else "") or request.META.get(
        "REMOTE_ADDR", ""
    )


class Entrar(auth_views.LoginView):
    template_name = "cotizaciones/entrar.html"
    redirect_authenticated_user = True

    def _clave(self):
        return f"panel-entrar:{_ip(self.request)}"

    def post(self, request, *args, **kwargs):
        if cache.get(self._clave(), 0) >= INTENTOS_MAX:
            # Ni siquiera se revisa la clave: el bloqueo corta antes.
            contexto = self.get_context_data(form=self.form_class(request=request), bloqueado=True)
            return sin_indexar(self.render_to_response(contexto, status=429))
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        clave = self._clave()
        cache.set(clave, cache.get(clave, 0) + 1, INTENTOS_VENTANA)
        return sin_indexar(super().form_invalid(form))

    def get_default_redirect_url(self):
        # Todos parten en el Inicio: dice lo que toca hoy, sea cotización u obra.
        return reverse("cotizaciones:inicio")

    def get(self, request, *args, **kwargs):
        return sin_indexar(super().get(request, *args, **kwargs))


class Salir(auth_views.LogoutView):
    next_page = reverse_lazy("cotizaciones:entrar")


class PedirClave(auth_views.PasswordResetView):
    template_name = "cotizaciones/clave_pedir.html"
    email_template_name = "cotizaciones/emails/clave.txt"
    subject_template_name = "cotizaciones/emails/clave_asunto.txt"
    success_url = reverse_lazy("cotizaciones:clave_enviada")
    extra_email_context = {"marca": "Max Services"}


class ClaveEnviada(auth_views.PasswordResetDoneView):
    template_name = "cotizaciones/clave_enviada.html"


class NuevaClave(auth_views.PasswordResetConfirmView):
    template_name = "cotizaciones/clave_nueva.html"
    success_url = reverse_lazy("cotizaciones:clave_lista")


class ClaveLista(auth_views.PasswordResetCompleteView):
    template_name = "cotizaciones/clave_lista.html"
