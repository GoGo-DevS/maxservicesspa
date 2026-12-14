import logging
from datetime import timedelta
from smtplib import SMTPException
from urllib.parse import urlparse
from xml.sax.saxutils import escape

from django.conf import settings
from django.contrib import messages
from django.core.mail import BadHeaderError
from django.http import Http404, HttpResponse, HttpResponseGone, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

from core.emailing import send_contact_request_notification
from core.forms import ContactRequestForm
from core.models import ContactRequest
from core.locations import get_city_choices, get_commune_choices
from core.seo import (
    absolute_static_url,
    migas,
    schema_json,
    schema_lista_proyectos,
    schema_preguntas,
    schema_servicio,
    schema_sitio,
)
from core.servicios import (
    POR_SLUG,
    SERVICIOS,
    con_relacionados,
    proyectos_del_servicio,
    secciones_con_obras,
)
from core.sitemaps import StaticViewSitemap
from cotizaciones.sincronizar import registrar_formulario_seguro
from portfolio.catalog import get_project_catalog


logger = logging.getLogger(__name__)


class SitemapSite:
    def __init__(self, domain):
        self.domain = domain


def _procesar_contacto(request, ruta_de_vuelta, servicio_inicial=None):
    """Recibe el formulario de contacto y devuelve (form, respuesta).

    Lo usan /contacto/ y cada pagina de servicio: el formulario es el mismo y
    tiene que comportarse igual en todas, incluido volver a SU propia pagina
    despues de enviar. Si `respuesta` no es None, la vista tiene que devolverla
    tal cual.

    03-11-2026: hasta esta fecha la plantilla mandaba el formulario SIEMPRE a la
    portada, asi que esta funcion nunca recibia nada desde una pagina de
    servicio. `servicio_inicial` deja elegida la opcion del servicio que la
    persona estaba leyendo; puede cambiarla.
    """
    if request.method != "POST":
        inicial = {"service": servicio_inicial} if servicio_inicial else None
        return ContactRequestForm(initial=inicial), None

    contact_form = ContactRequestForm(request.POST)
    if not contact_form.is_valid():
        return contact_form, None

    _recibir_solicitud(request, contact_form)
    # El "#formulario" hace que el navegador baje solo hasta el mensaje de exito:
    # fuera de la portada no hay JavaScript que lea ?focus=formulario.
    return contact_form, redirect(f"{ruta_de_vuelta}?focus=formulario#formulario")


MENSAJE_RECIBIDA = "Solicitud enviada correctamente. El equipo revisará los antecedentes y responderá a la brevedad."
VENTANA_REENVIO = timedelta(minutes=10)


def _es_reenvio(contact_form):
    """La misma persona mandando el mismo mensaje hace un rato: un doble clic, o
    volvio a apretar porque la pagina tardaba en enviar los correos. Paso el
    14-12-2026 y Felipe vio la misma cotizacion dos veces."""
    datos = contact_form.cleaned_data
    return ContactRequest.objects.filter(
        email__iexact=datos["email"],
        message=datos["message"],
        created_at__gte=timezone.now() - VENTANA_REENVIO,
    ).exists()


def _recibir_solicitud(request, contact_form):
    """Guarda el formulario, manda el aviso y la autorespuesta, y deja la
    solicitud en el panel. Lo usan la portada, /contacto/ y cada servicio."""
    if _es_reenvio(contact_form):
        messages.success(request, MENSAJE_RECIBIDA)
        return
    contact_request = contact_form.save()
    # Los Message-ID con que salen los correos: el panel de cotizaciones los usa
    # para reconocerlos despues al leer contacto@ y no duplicar la solicitud.
    ids_correo = {}
    try:
        send_contact_request_notification(contact_request, ids=ids_correo)
        messages.success(request, MENSAJE_RECIBIDA)
    except (OSError, SMTPException, BadHeaderError) as exc:
        logger.exception(
            "Contact form email notification failed. exception_type=%s exception_message=%s password_present=%s",
            exc.__class__.__name__,
            str(exc),
            bool(settings.EMAIL_HOST_PASSWORD),
        )
        messages.warning(
            request,
            "La solicitud fue registrada correctamente, pero el aviso por correo no pudo enviarse en este momento.",
        )
    registrar_formulario_seguro(contact_request, ids_correo)


def home(request):
    if request.method == "POST":
        contact_form = ContactRequestForm(request.POST)
        if contact_form.is_valid():
            _recibir_solicitud(request, contact_form)
            return redirect(f"{reverse('core:home')}?focus=formulario")
    else:
        contact_form = ContactRequestForm()

    return render(
        request,
        "core/home.html",
        {
            # 07-10-2026: la marca va primero y escrita como la busca la gente
            # ("maxservices" posicion 4,2, "max service" 17,8): compite con
            # maxservice.cl y con HBO Max, asi que el title dice QUE hace.
            "page_title": "Max Services SpA | Climatización y ventilación en Santiago",
            "page_description": (
                "Max Services SpA: climatización, aire acondicionado, ventilación, extracción y "
                "presurización de escaleras en Santiago desde 2011. Instalación y mantención."
            ),
            "canonical_path": "/",
            "schema_json": schema_json(schema_sitio()),
            "hero_preload": "assets/home/hero-main.webp",
            "og_image": absolute_static_url("assets/social/og-default.jpg"),
            "project_catalog": get_project_catalog(),
            "contact_form": contact_form,
            "experience_highlights": [
                {
                    "label": "Inicio de operaciones",
                    "value": "Desde 2011",
                    "description": "Trayectoria continua en climatización, mantención y ejecución técnica.",
                },
                {
                    "label": "Experiencia aplicada",
                    "value": "Retail, salud, universidades, oficinas y edificios",
                    "description": "Proyectos ejecutados en Santiago y regiones para distintos tipos de cliente.",
                },
                {
                    "label": "Tipo de servicio",
                    "value": "Diseño, suministro, montaje y mantención",
                    "description": "Soluciones HVAC para comercio, instituciones, edificios y obras.",
                },
            ],
            "featured_clients": [
                {
                    "name": "Boetsch",
                    "logo": "assets/clients/grid/logo-boetsch-1.webp",
                    "logo_alt": "Logo de Boetsch",
                    "logo_class": "logo-standard-wide",
                    "url": "https://boetsch.cl/",
                },
                {
                    "name": "Echeverría Izquierdo",
                    "logo": "assets/clients/grid/echeverria_izq.webp",
                    "logo_alt": "Logo de Echeverría Izquierdo",
                    "logo_class": "logo-scale-up",
                    "url": "https://eiii.cl/",
                },
                {
                    "name": "Gespania",
                    "logo": "assets/clients/grid/gespania.svg",
                    "logo_alt": "Logo de Gespania",
                    "logo_class": "logo-standard-wide",
                },
                {
                    "name": "Carrán",
                    "logo": "assets/clients/grid/carran.webp",
                    "logo_alt": "Logo de Carrán",
                    "logo_class": "logo-scale-up-sm",
                },
                {
                    "name": "Siena",
                    "logo": "assets/clients/grid/siena.svg",
                    "logo_alt": "Logo de Siena",
                    "logo_class": "logo-scale-up",
                    "url": "https://www.siena.cl/",
                },
                {
                    "name": "Universidad Diego Portales",
                    "logo": "assets/clients/grid/Logo_Universidad_Diego_Portales.webp",
                    "logo_alt": "Logo de Universidad Diego Portales",
                    "logo_class": "logo-scale-up-sm",
                    "url": "https://www.udp.cl/",
                },
                {
                    "name": "Hospital Luis Calvo Mackenna",
                    "logo": "assets/clients/grid/hospital_lcm.webp",
                    "logo_alt": "Logo de Hospital Luis Calvo Mackenna",
                    "logo_class": "logo-scale-up-lg",
                    "url": "https://www.calvomackenna.cl/",
                },
                {
                    "name": "Universidad Autónoma de Chile",
                    "logo": "assets/clients/grid/Universidad-autonoma-de-chile.webp",
                    "logo_alt": "Logo de Universidad Autónoma de Chile",
                    "logo_class": "logo-scale-up-sm",
                    "url": "https://www.uautonoma.cl/",
                },
                {
                    "name": "Inverko",
                    "logo": "assets/clients/grid/inverko.webp",
                    "logo_alt": "Logo de Inverko",
                    "logo_class": "logo-scale-up",
                    "url": "https://www.inverko.cl/",
                },
                {
                    "name": "Desco",
                    "logo": "assets/clients/grid/logo_desco_transparente-1536x428.webp",
                    "logo_alt": "Logo de Desco",
                    "logo_class": "logo-scale-up",
                },
                {
                    "name": "Ormuz",
                    "logo": "assets/clients/grid/ormuz.webp",
                    "logo_alt": "Logo de Ormuz",
                    "logo_class": "logo-scale-up-max",
                },
                {
                    "name": "Moller y Pérez-Cotapos",
                    "logo": "assets/clients/grid/Moller y Pérez-Cotapos.webp",
                    "logo_alt": "Logo de Moller y Pérez-Cotapos",
                    "logo_class": "logo-scale-up",
                    "url": "https://www.mpc.cl/",
                },
            ],
            "additional_clients": [
                {
                    "name": "Ingevec",
                    "logo": "assets/clients/grid/Ingevec.webp",
                    "logo_alt": "Logo de Ingevec",
                    "url": "https://www.ingevec.cl/",
                },
                {
                    "name": "Tasco",
                    "logo": "assets/clients/marquee/logotasco.webp",
                    "logo_alt": "Logo de Tasco",
                },
                {
                    "name": "Cerro Apoquindo",
                    "logo": "assets/clients/marquee/apoq4.webp",
                    "logo_alt": "Logo de Cerro Apoquindo",
                },
                {
                    "name": "Befco",
                    "logo": "assets/clients/marquee/logo-befco-amarillo.webp",
                    "logo_alt": "Logo de Befco",
                },
                {
                    "name": "Patriarca",
                    "logo": "assets/clients/marquee/logopatriarca.webp",
                    "logo_alt": "Logo de Patriarca",
                },
                {
                    "name": "Francisco Lorca",
                    "logo": "assets/clients/marquee/Francisco Lorca.svg",
                    "logo_alt": "Logo de Francisco Lorca",
                },
                {
                    "name": "Pacal",
                    "logo": "assets/clients/marquee/pacal.webp",
                    "logo_alt": "Logo de Pacal",
                    "url": "https://www.pacal.cl/",
                },
                {
                    "name": "Grevia",
                    "logo": "assets/clients/marquee/grevia_logo.webp",
                    "logo_alt": "Logo de Grevia",
                },
                {
                    "name": "Magal",
                    "logo": "assets/clients/marquee/imagotipo-magal.svg",
                    "logo_alt": "Logo de Magal",
                },
                {
                    "name": "Brimac",
                    "logo": "assets/clients/marquee/brimac.svg",
                    "logo_alt": "Logo de Brimac",
                },
                {"name": "ICAAD"},
                {"name": "Paseo Las Condes"},
                {
                    "name": "San Fernando",
                    "logo": "assets/clients/marquee/c_sanfernando.webp",
                    "logo_alt": "Logo de San Fernando",
                },
                {
                    "name": "El Volcán",
                    "logo": "assets/clients/marquee/logo_elvolcan.webp",
                    "logo_alt": "Logo de El Volcán",
                    "url": "https://www.elvolcan.cl/",
                },
                {
                    "name": "DVC",
                    "logo": "assets/clients/marquee/logo-DVC.webp",
                    "logo_alt": "Logo de DVC",
                },
                {"name": "René Corvalán"},
                {"name": "TROI Calvo Mackenna"},
                {"name": "Comunidades residenciales"},
            ],
            "project_sectors": [
                {
                    "title": "Retail y supermercados",
                    "description": "Remodelaciones y habilitaciones técnicas para recintos de alto flujo.",
                    "examples": "Hiper Líder Departamental y Líder General Velásquez.",
                },
                {
                    "title": "Salud y recintos clínicos",
                    "description": "Trabajos donde continuidad y control del aire son clave.",
                    "examples": "Hospital Luis Calvo Mackenna y TROI Calvo Mackenna.",
                },
                {
                    "title": "Universidades e instituciones",
                    "description": "Climatización y aire para recintos educacionales e institucionales.",
                    "examples": "Universidad Diego Portales y Universidad Autónoma de Chile.",
                },
                {
                    "title": "Oficinas y corporativo",
                    "description": "Climatización y confort para espacios de trabajo.",
                    "examples": "Oficinas Inverko y proyectos corporativos.",
                },
                {
                    "title": "Edificios y comunidades",
                    "description": "Montaje, presurización y mantención para operación continua.",
                    "examples": "Comunidades, edificios y proyectos inmobiliarios.",
                },
                {
                    "title": "Constructoras e inmobiliarias",
                    "description": "Apoyo técnico en obra, montaje y proyectos HVAC.",
                    "examples": "Boetsch, Echeverría Izquierdo, Carrán, Gespania, Desco y Ormuz.",
                },
            ],
            "brand_partners": [
                {
                    "name": "CLARK",
                    "logo": "assets/brands/clark.webp",
                    "logo_class": "brand-logo-clark",
                    "url": "https://clark-airconditioning.com/",
                },
                {
                    "name": "LG",
                    "logo": "assets/brands/lg.webp",
                    "logo_class": "brand-logo-lg",
                    "url": "https://www.lg.com/cl/aire-acondicionado/",
                },
                {
                    "name": "BRAVO AIRES",
                    "logo": "assets/brands/bravo-aires.webp",
                    "logo_class": "brand-logo-bravo",
                    "url": "https://bravoclimatizacion.cl/",
                },
                {
                    "name": "FRIGAIR",
                    "logo": "assets/brands/frigair.webp",
                    "logo_class": "brand-logo-frigair",
                },
                {
                    "name": "GREE",
                    "logo": "assets/brands/gree.webp",
                    "logo_class": "brand-logo-gree",
                    "url": "https://www.gree.cl/",
                },
                {
                    "name": "ANWO",
                    "logo": "assets/brands/anwo.webp",
                    "logo_class": "brand-logo-anwo",
                    "url": "https://www.anwo.cl/",
                },
                {
                    "name": "S&P",
                    "logo": "assets/brands/syp.webp",
                    "logo_class": "brand-logo-syp",
                    "url": "https://www.solerpalau.com/",
                },
            ],
            "service_focus_points": [
                {
                    "title": "Ingeniería aplicada",
                    "description": "Levantamiento, criterio técnico y solución según el recinto.",
                },
                {
                    "title": "Montaje y ejecución",
                    "description": "Instalación, coordinación en obra y puesta en marcha.",
                },
                {
                    "title": "Mantención y continuidad",
                    "description": "Soporte, diagnóstico y respuesta para operación sostenida.",
                },
            ],
            "company_profile_points": [
                {
                    "title": "Empresa formal",
                    "description": "MAX SERVICES SpA, operación iniciada en 2011.",
                },
                {
                    "title": "Base de trabajo",
                    "description": "Climatización, ventilación, mantención y ejecución en terreno.",
                },
                {
                    "title": "Tipo de cliente",
                    "description": "Constructoras, instituciones, comercio, oficinas y edificios.",
                },
            ],
            "project_method_points": [
                "Tipo de trabajo y especialidad",
                "Sector y clase de cliente",
                "Ubicación general y referencia",
            ],
            "featured_project_types": [
                "Climatización y aire acondicionado",
                "Ventilación e inyección de aire",
                "Extracción para baños, cocinas y subterráneos",
                "Presurización de caja de escaleras",
                "Mantención preventiva y correctiva",
                "Reparación de sistemas y proyectos de clima",
            ],
        },
    )


def servicios_index(request):
    """Indice de servicios: la puerta de entrada a las seis paginas nuevas."""
    return render(
        request,
        "core/servicios.html",
        {
            "current_page": "servicios",
            "page_title": "Servicios de climatización y ventilación | Max Services",
            "page_description": (
                "Servicios HVAC para empresas y edificios en Santiago: aire acondicionado, "
                "ventilación, extracción, presurización de escaleras, mantención y reparación."
            ),
            "canonical_path": "/servicios/",
            "servicios": SERVICIOS,
            "migas_visibles": [("Inicio", "/"), ("Servicios", "/servicios/")],
            "schema_json": schema_json(migas([("Inicio", "/"), ("Servicios", "/servicios/")])),
        },
    )


def servicio_detalle(request, slug):
    servicio = POR_SLUG.get(slug)
    if servicio is None:
        raise Http404("Servicio no encontrado")

    ruta = f"/servicios/{slug}/"
    contact_form, respuesta = _procesar_contacto(
        request, ruta, servicio_inicial=servicio.get("servicio_formulario")
    )
    if respuesta is not None:
        return respuesta

    camino = [("Inicio", "/"), ("Servicios", "/servicios/"), (servicio["nombre"], ruta)]
    proyectos = proyectos_del_servicio(servicio, get_project_catalog()["projects"])
    return render(
        request,
        "core/servicio.html",
        {
            "current_page": "servicios",
            "page_title": servicio["titulo_seo"],
            "page_description": servicio["descripcion_seo"],
            "canonical_path": ruta,
            "og_image": absolute_static_url("assets/social/og-default.jpg"),
            "servicio": servicio,
            "secciones": secciones_con_obras(servicio, get_project_catalog()["projects"]),
            "relacionados": con_relacionados(servicio),
            "proyectos": proyectos,
            "contact_form": contact_form,
            "migas_visibles": camino,
            "schema_json": schema_json(
                schema_servicio(servicio, ruta),
                migas(camino),
                schema_preguntas(servicio["faq"]),
                schema_lista_proyectos(proyectos, servicio["titulo_proyectos"]),
            ),
        },
    )


def empresa(request):
    camino = [("Inicio", "/"), ("Empresa", "/empresa/")]
    return render(
        request,
        "core/empresa.html",
        {
            "current_page": "empresa",
            "page_title": "Empresa de climatización en Santiago | Max Services",
            "page_description": (
                "MAX SERVICES SpA: climatización, ventilación y proyectos HVAC en Santiago desde "
                "2011, para constructoras, edificios, comercio e instituciones."
            ),
            "canonical_path": "/empresa/",
            "servicios": SERVICIOS,
            "migas_visibles": camino,
            "schema_json": schema_json(migas(camino)),
        },
    )


def contacto(request):
    contact_form, respuesta = _procesar_contacto(request, "/contacto/")
    if respuesta is not None:
        return respuesta

    camino = [("Inicio", "/"), ("Contacto", "/contacto/")]
    return render(
        request,
        "core/contacto.html",
        {
            "current_page": "contacto",
            "page_title": "Contacto y cotizaciones HVAC en Santiago | Max Services",
            "page_description": (
                "Solicita evaluación técnica, cotización o plan de mantención HVAC en Santiago. "
                "Atención de lunes a viernes para empresas, edificios e instituciones."
            ),
            "canonical_path": "/contacto/",
            "contact_form": contact_form,
            "migas_visibles": camino,
            "schema_json": schema_json(migas(camino)),
        },
    )


def location_cities_api(request):
    region = request.GET.get("region", "")
    choices = get_city_choices(region)
    return JsonResponse(
        {
            "results": [{"value": value, "label": label} for value, label in choices],
        }
    )


def location_communes_api(request):
    region = request.GET.get("region", "")
    city = request.GET.get("city", "")
    choices = get_commune_choices(region, city)
    return JsonResponse(
        {
            "results": [
                {"value": value, "label": label}
                for value, label in choices
            ],
        }
    )


def robots_txt(request):
    content = "\n".join(
        [
            "User-agent: *",
            "Disallow: /admin/",
            "Disallow: /panel/",
            f"Sitemap: {settings.SITE_URL}/sitemap.xml",
            "",
        ]
    )
    return HttpResponse(content, content_type="text/plain")


def recurso_retirado(request):
    """410 Gone para las direcciones del sitio anterior.

    /index.rdf y /rss.xml eran feeds del sitio viejo. Search Console los seguia
    rastreando (uno con 404, el otro "rastreada, sin indexar"). Un 404 Google lo
    reintenta por meses porque puede ser un error pasajero; un 410 dice que se
    fue para siempre y deja de gastar rastreo ahi.
    """
    return HttpResponseGone(
        "Este recurso pertenecía al sitio anterior y ya no existe.",
        content_type="text/plain; charset=utf-8",
    )


def sitemap_xml(request):
    parsed_site_url = urlparse(settings.SITE_URL)
    protocol = parsed_site_url.scheme or "https"
    domain = parsed_site_url.netloc
    sitemap = StaticViewSitemap()
    urls = sitemap.get_urls(
        page=1,
        site=SitemapSite(domain),
        protocol=protocol,
    )
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]
    for url in urls:
        lines.extend(
            [
                "  <url>",
                f"    <loc>{escape(url['location'])}</loc>",
                *([f"    <lastmod>{url['lastmod'].isoformat()}</lastmod>"] if url.get("lastmod") else []),
                f"    <changefreq>{escape(url['changefreq'])}</changefreq>",
                f"    <priority>{url['priority']}</priority>",
                "  </url>",
            ]
        )
    lines.append("</urlset>")
    return HttpResponse("\n".join(lines), content_type="application/xml")
