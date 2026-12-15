"""Pruebas de Obras.

Los casos salen del grupo de WhatsApp de Max Services (17-11 al 09-12-2026):
EP con ventana de envío y fecha de pago, un EP trabado por el itemizado, libros
de asistencia que faltan, obras donde nadie trabajó y una obra nueva que recién
parte en diciembre. Los nombres de obra de estas pruebas son inventados.
"""
import json
import tempfile
from io import StringIO
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from cotizaciones.permisos import GRUPO_PANEL

from .forms import EstadoPagoForm, TrabajadorForm
from .models import DocumentoTrabajador, EstadoPago, LibroAsistencia, Obra, Trabajador
from .permisos import GRUPO_OBRAS

HOY = date(2026, 12, 11)
HASH_RAPIDO = override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
CON_HOY = mock.patch("obras.views.timezone.localdate", return_value=HOY)


def usuario(nombre, *grupos, **extra):
    User = get_user_model()
    u = User.objects.create_user(nombre, f"{nombre}@prueba.cl", "clave-segura-123", **extra)
    for g in grupos:
        u.groups.add(Group.objects.get_or_create(name=g)[0])
    return u


# ---------------------------------------------------------------- semáforos

class SemaforoEstadoPagoTests(TestCase):
    def setUp(self):
        self.obra = Obra.objects.create(nombre="Obra Uno")

    def ep(self, **kw):
        datos = {"obra": self.obra, "numero": EstadoPago.objects.count() + 1}
        datos.update(kw)
        return EstadoPago.objects.create(**datos)

    def test_antes_de_la_ventana_todavia_no_toca(self):
        ep = self.ep(envio_desde=date(2026, 12, 14), envio_hasta=date(2026, 12, 18))
        self.assertEqual(ep.semaforo(HOY), ("verde", "Todavía no toca"))

    def test_dentro_de_la_ventana_toca_enviarlo(self):
        ep = self.ep(envio_desde=date(2026, 12, 9), envio_hasta=date(2026, 12, 11))
        self.assertEqual(ep.semaforo(HOY)[0], "ambar")

    def test_pasada_la_ventana_sin_enviar_es_atraso(self):
        ep = self.ep(envio_desde=date(2026, 11, 23), envio_hasta=date(2026, 11, 27),
                     estado=EstadoPago.Estado.POR_ENVIAR)
        self.assertEqual(ep.semaforo(HOY), ("rojo", "Envío atrasado 14 días"))

    def test_un_dia_de_atraso_va_en_singular(self):
        ep = self.ep(envio_hasta=HOY - timedelta(days=1))
        self.assertEqual(ep.semaforo(HOY)[1], "Envío atrasado 1 día")

    def test_enviado_con_pago_vencido_es_rojo(self):
        ep = self.ep(estado=EstadoPago.Estado.ENVIADO, envio_hasta=date(2026, 11, 16),
                     pago_previsto=date(2026, 11, 30))
        self.assertEqual(ep.semaforo(HOY), ("rojo", "Pago atrasado 11 días"))

    def test_enviado_con_pago_futuro_es_verde_aunque_la_ventana_haya_pasado(self):
        ep = self.ep(estado=EstadoPago.Estado.ENVIADO, envio_hasta=date(2026, 12, 9),
                     pago_previsto=date(2026, 12, 18))
        self.assertEqual(ep.semaforo(HOY)[0], "verde")

    def test_trabado_siempre_es_rojo(self):
        ep = self.ep(estado=EstadoPago.Estado.TRABADO, pago_previsto=date(2026, 12, 30))
        self.assertEqual(ep.semaforo(HOY), ("rojo", "Trabado"))

    def test_pagado_queda_fuera_del_semaforo(self):
        ep = self.ep(estado=EstadoPago.Estado.PAGADO, envio_hasta=date(2026, 1, 1))
        self.assertEqual(ep.semaforo(HOY)[0], "ok")


class SemaforoDocumentoTests(TestCase):
    def setUp(self):
        self.t = Trabajador.objects.create(nombre="Juan Pérez")

    def doc(self, tipo, vence):
        return DocumentoTrabajador.objects.create(trabajador=self.t, tipo=tipo, vence=vence)

    def test_vencido(self):
        d = self.doc("afp", date(2026, 12, 1))
        self.assertEqual(d.semaforo(HOY), ("rojo", "Vencido el 01-12-2026"))

    def test_vence_hoy_aun_no_esta_vencido(self):
        self.assertEqual(self.doc("salud", HOY).semaforo(HOY), ("ambar", "Vence hoy"))

    def test_por_vencer_dentro_de_30_dias(self):
        self.assertEqual(self.doc("altura", HOY + timedelta(days=30)).semaforo(HOY)[0], "ambar")

    def test_mas_de_30_dias_es_vigente(self):
        self.assertEqual(self.doc("antecedentes", HOY + timedelta(days=31)).semaforo(HOY)[0], "verde")


class ObraPideLibroTests(TestCase):
    def test_obra_nueva_no_debe_el_libro_de_meses_anteriores(self):
        obra = Obra.objects.create(nombre="Nueva", inicio=date(2026, 12, 1))
        self.assertFalse(obra.pide_libro(2026, 11))
        self.assertTrue(obra.pide_libro(2026, 12))
        self.assertTrue(obra.pide_libro(2027, 1))

    def test_sin_inicio_siempre_pide(self):
        self.assertTrue(Obra.objects.create(nombre="Vieja").pide_libro(2020, 1))


# ---------------------------------------------------------------- permisos (G-03)

@HASH_RAPIDO
class PermisosTests(TestCase):
    def setUp(self):
        self.obra = Obra.objects.create(nombre="Obra Uno")
        self.ep = EstadoPago.objects.create(obra=self.obra, numero=1)

    def rutas_get(self):
        return [
            reverse("obras:tablero"),
            reverse("obras:obra", args=[self.obra.pk]),
            reverse("obras:obra_nueva"),
            reverse("obras:obra_editar", args=[self.obra.pk]),
            reverse("obras:ep_nuevo", args=[self.obra.pk]),
            reverse("obras:ep_editar", args=[self.ep.pk]),
            reverse("obras:trabajadores"),
            reverse("obras:trabajador_nuevo"),
        ]

    def rutas_post(self):
        return [
            reverse("obras:ep_estado", args=[self.ep.pk]),
            reverse("obras:libro_estado", args=[self.obra.pk, 2026, 11]),
        ]

    def test_sin_sesion_manda_a_entrar(self):
        for ruta in self.rutas_get() + self.rutas_post():
            r = self.client.post(ruta) if ruta in self.rutas_post() else self.client.get(ruta)
            self.assertEqual(r.status_code, 302, ruta)
            self.assertTrue(r["Location"].startswith(reverse("cotizaciones:entrar")), ruta)

    def test_cuenta_sin_grupo_no_entra(self):
        self.client.force_login(usuario("cualquiera"))
        for ruta in self.rutas_get():
            self.assertEqual(self.client.get(ruta).status_code, 403, ruta)
        for ruta in self.rutas_post():
            self.assertEqual(self.client.post(ruta, {"estado": "pagado"}).status_code, 403, ruta)
        self.ep.refresh_from_db()
        self.assertEqual(self.ep.estado, EstadoPago.Estado.FALTA_HHRR)
        self.assertFalse(LibroAsistencia.objects.exists())

    def test_ver_cotizaciones_no_da_acceso_a_obras(self):
        self.client.force_login(usuario("felipe", GRUPO_PANEL))
        self.assertEqual(self.client.get(reverse("obras:tablero")).status_code, 403)

    def test_grupo_obras_entra_y_no_se_indexa(self):
        self.client.force_login(usuario("mari", GRUPO_OBRAS))
        for ruta in self.rutas_get():
            r = self.client.get(ruta)
            self.assertEqual(r.status_code, 200, ruta)
            self.assertIn("noindex", r["X-Robots-Tag"])

    def test_grupo_obras_no_ve_cotizaciones(self):
        self.client.force_login(usuario("mari", GRUPO_OBRAS))
        self.assertEqual(self.client.get(reverse("cotizaciones:bandeja")).status_code, 403)

    def test_superusuario_entra(self):
        self.client.force_login(usuario("diego", is_superuser=True, is_staff=True))
        self.assertEqual(self.client.get(reverse("obras:tablero")).status_code, 200)

    def test_cuenta_desactivada_no_entra(self):
        u = usuario("ex", GRUPO_OBRAS)
        self.client.force_login(u)
        u.is_active = False
        u.save()
        self.assertNotEqual(self.client.get(reverse("obras:tablero")).status_code, 200)


@HASH_RAPIDO
class EntrarYBarraTests(TestCase):
    def entrar(self, nombre):
        return self.client.post(reverse("cotizaciones:entrar"),
                                {"username": nombre, "password": "clave-segura-123"})

    def test_quien_solo_ve_obras_entra_al_inicio(self):
        usuario("mari", GRUPO_OBRAS)
        self.assertRedirects(self.entrar("mari"), reverse("cotizaciones:inicio"), fetch_redirect_response=False)

    def test_quien_ve_cotizaciones_tambien_entra_al_inicio(self):
        usuario("felipe", GRUPO_PANEL, GRUPO_OBRAS)
        self.assertRedirects(self.entrar("felipe"), reverse("cotizaciones:inicio"),
                             fetch_redirect_response=False)

    def test_la_barra_muestra_obras_solo_a_quien_puede(self):
        self.client.force_login(usuario("solo_cot", GRUPO_PANEL))
        r = self.client.get(reverse("cotizaciones:bandeja"))
        self.assertNotContains(r, reverse("obras:tablero"))
        self.client.force_login(usuario("ambos", GRUPO_PANEL, GRUPO_OBRAS))
        r = self.client.get(reverse("cotizaciones:bandeja"))
        self.assertContains(r, f'href="{reverse("obras:tablero")}"')

    def test_en_obras_la_barra_no_ofrece_cotizaciones_a_quien_no_las_ve(self):
        self.client.force_login(usuario("mari", GRUPO_OBRAS))
        r = self.client.get(reverse("obras:tablero"))
        self.assertNotContains(r, f'href="{reverse("cotizaciones:bandeja")}"')


# ---------------------------------------------------------------- tablero

@HASH_RAPIDO
@CON_HOY
class TableroTests(TestCase):
    def setUp(self):
        self.client.force_login(usuario("mari", GRUPO_OBRAS))
        self.fontana = Obra.objects.create(nombre="Fontana")
        self.sierra = Obra.objects.create(nombre="Sierra")
        self.nueva = Obra.objects.create(nombre="Nueva", inicio=date(2026, 12, 1))
        self.cerrada = Obra.objects.create(nombre="Cerrada", activa=False)

    def get(self, **params):
        return self.client.get(reverse("obras:tablero"), params)

    def test_eps_abiertos_ordenados_rojo_primero_y_sin_pagados(self, _hoy):
        EstadoPago.objects.create(obra=self.fontana, numero=13, envio_desde=date(2026, 12, 21),
                                  envio_hasta=date(2026, 12, 24))
        EstadoPago.objects.create(obra=self.sierra, numero=2, estado="trabado", nota="Itemizado del ajuste")
        EstadoPago.objects.create(obra=self.fontana, numero=11, estado="pagado")
        r = self.get()
        filas = r.context["filas_ep"]
        self.assertEqual([(f["ep"].obra.nombre, f["ep"].numero) for f in filas],
                         [("Sierra", 2), ("Fontana", 13)])
        self.assertEqual(r.context["ep_rojos"], 1)
        self.assertContains(r, "Itemizado del ajuste")

    def test_envio_de_un_solo_dia_no_repite_la_fecha(self, _hoy):
        # La Castellana EP 11 (14-12-2026): la constructora lo recibia solo ese dia.
        EstadoPago.objects.create(obra=self.fontana, numero=11, envio_desde=date(2026, 12, 14),
                                  envio_hasta=date(2026, 12, 14))
        EstadoPago.objects.create(obra=self.sierra, numero=2, envio_desde=date(2026, 12, 21),
                                  envio_hasta=date(2026, 12, 24))
        r = self.get()
        self.assertContains(r, "Envío 14-12<")
        self.assertNotContains(r, "14-12 al 14-12")
        self.assertContains(r, "Envío 21-12 al 24-12")

    def test_ep_abierto_de_obra_cerrada_igual_aparece(self, _hoy):
        # La obra puede cerrarse con plata por cobrar: eso no se esconde.
        EstadoPago.objects.create(obra=self.cerrada, numero=5, estado="enviado",
                                  pago_previsto=date(2026, 11, 30))
        self.assertEqual(len(self.get().context["filas_ep"]), 1)

    def test_libro_por_defecto_es_el_del_mes_que_termino(self, _hoy):
        r = self.get()
        self.assertEqual((r.context["anio"], r.context["mes"]), (2026, 11))
        self.assertContains(r, "Libro de asistencia de noviembre 2026")

    def test_obra_sin_libro_registrado_sale_pendiente(self, _hoy):
        LibroAsistencia.objects.create(obra=self.fontana, anio=2026, mes=11, estado="aprobado")
        filas = {f["obra"].nombre: f for f in self.get().context["filas_libro"]}
        self.assertEqual(filas["Sierra"]["estado"], "pendiente")
        self.assertTrue(filas["Fontana"]["listo"])
        self.assertEqual(self.get().context["libros_faltan"], 1)

    def test_obra_que_parte_en_diciembre_no_debe_noviembre(self, _hoy):
        nombres = [f["obra"].nombre for f in self.get().context["filas_libro"]]
        self.assertNotIn("Nueva", nombres)
        self.assertNotIn("Cerrada", nombres)
        nombres_dic = [f["obra"].nombre for f in self.get(mes="2026-12").context["filas_libro"]]
        self.assertIn("Nueva", nombres_dic)

    def test_no_aplica_cuenta_como_listo(self, _hoy):
        LibroAsistencia.objects.create(obra=self.fontana, anio=2026, mes=11, estado="no_aplica")
        LibroAsistencia.objects.create(obra=self.sierra, anio=2026, mes=11, estado="aprobado")
        self.assertEqual(self.get().context["libros_faltan"], 0)

    def test_mes_invalido_vuelve_al_por_defecto(self, _hoy):
        for valor in ["2026-13", "abc", "1999-05", "2026-"]:
            r = self.get(mes=valor)
            self.assertEqual((r.context["anio"], r.context["mes"]), (2026, 11), valor)

    def test_navegar_de_enero_a_diciembre_del_anio_anterior(self, _hoy):
        r = self.get(mes="2027-01")
        self.assertEqual(r.context["mes_antes"], "2026-12")
        self.assertEqual(r.context["mes_despues"], "2027-02")

    def test_documentos_vencidos_y_por_vencer_de_activos(self, _hoy):
        juan = Trabajador.objects.create(nombre="Juan")
        juan.obras.add(self.fontana)
        DocumentoTrabajador.objects.create(trabajador=juan, tipo="afp", vence=date(2026, 12, 1))
        DocumentoTrabajador.objects.create(trabajador=juan, tipo="altura", vence=date(2026, 12, 20))
        DocumentoTrabajador.objects.create(trabajador=juan, tipo="salud", vence=date(2027, 6, 1))
        ex = Trabajador.objects.create(nombre="Ex", activo=False)
        DocumentoTrabajador.objects.create(trabajador=ex, tipo="afp", vence=date(2026, 1, 1))
        r = self.get()
        tipos = [f["doc"].tipo for f in r.context["filas_doc"]]
        self.assertEqual(tipos, ["afp", "altura"])
        self.assertEqual(r.context["docs_vencidos"], 1)
        self.assertContains(r, "Fontana")

    def test_consultas_no_crecen_con_las_filas(self, _hoy):
        """G-04: el tablero hace las mismas consultas con 2 obras que con 12."""
        def poblar(desde, hasta):
            for i in range(desde, hasta):
                o = Obra.objects.create(nombre=f"Obra {i}")
                EstadoPago.objects.create(obra=o, numero=1, envio_hasta=date(2026, 12, 1))
                LibroAsistencia.objects.create(obra=o, anio=2026, mes=11, estado="enviado", nota="x")
                t = Trabajador.objects.create(nombre=f"T {i}")
                t.obras.add(o)
                DocumentoTrabajador.objects.create(trabajador=t, tipo="afp", vence=date(2026, 12, 5))

        poblar(0, 2)
        with CaptureQueriesContext(connection) as pocas:
            self.get()
        poblar(2, 12)
        with CaptureQueriesContext(connection) as muchas:
            r = self.get()
        self.assertEqual(len(r.context["filas_ep"]), 12)
        self.assertEqual(len(muchas), len(pocas))

    def test_sin_obras_lo_dice(self, _hoy):
        Obra.objects.all().delete()
        self.assertContains(self.get(), "Todavía no hay obras")


# ---------------------------------------------------------------- acciones rápidas

@HASH_RAPIDO
class AccionesTests(TestCase):
    def setUp(self):
        self.mari = usuario("mari", GRUPO_OBRAS)
        self.client.force_login(self.mari)
        self.obra = Obra.objects.create(nombre="Fontana")
        self.ep = EstadoPago.objects.create(obra=self.obra, numero=12, nota="nota vieja")

    def test_cambiar_estado_del_ep_guarda_quien(self):
        r = self.client.post(reverse("obras:ep_estado", args=[self.ep.pk]), {"estado": "enviado"})
        self.assertRedirects(r, reverse("obras:tablero"), fetch_redirect_response=False)
        self.ep.refresh_from_db()
        self.assertEqual(self.ep.estado, "enviado")
        self.assertEqual(self.ep.actualizado_por, self.mari)
        self.assertEqual(self.ep.nota, "nota vieja")  # sin campo nota, la nota no se borra

    def test_la_nota_se_cambia_solo_si_viene(self):
        self.client.post(reverse("obras:ep_estado", args=[self.ep.pk]),
                         {"estado": "trabado", "nota": "  No responden  "})
        self.ep.refresh_from_db()
        self.assertEqual(self.ep.nota, "No responden")

    def test_estado_inventado_no_cambia_nada(self):
        self.client.post(reverse("obras:ep_estado", args=[self.ep.pk]), {"estado": "listo"})
        self.ep.refresh_from_db()
        self.assertEqual(self.ep.estado, "falta_hhrr")

    def test_las_acciones_no_aceptan_get(self):
        self.assertEqual(self.client.get(reverse("obras:ep_estado", args=[self.ep.pk])).status_code, 405)
        self.assertEqual(
            self.client.get(reverse("obras:libro_estado", args=[self.obra.pk, 2026, 11])).status_code, 405)

    def test_libro_se_crea_una_vez_y_despues_se_actualiza(self):
        url = reverse("obras:libro_estado", args=[self.obra.pk, 2026, 11])
        self.client.post(url, {"estado": "enviado"})
        self.client.post(url, {"estado": "aprobado"})
        self.assertEqual(LibroAsistencia.objects.count(), 1)
        libro = LibroAsistencia.objects.get()
        self.assertEqual((libro.estado, libro.actualizado_por), ("aprobado", self.mari))

    def test_libro_con_mes_imposible_da_404(self):
        r = self.client.post(reverse("obras:libro_estado", args=[self.obra.pk, 2026, 13]), {"estado": "aprobado"})
        self.assertEqual(r.status_code, 404)
        self.assertFalse(LibroAsistencia.objects.exists())

    def test_vuelve_a_la_pagina_de_origen_pero_nunca_a_otro_sitio(self):
        url = reverse("obras:ep_estado", args=[self.ep.pk])
        r = self.client.post(url, {"estado": "enviado", "next": "/panel/obras/?mes=2026-10"})
        self.assertEqual(r["Location"], "/panel/obras/?mes=2026-10")
        r = self.client.post(url, {"estado": "enviado", "next": "https://estafa.example/"})
        self.assertEqual(r["Location"], reverse("obras:tablero"))


# ---------------------------------------------------------------- formularios

@HASH_RAPIDO
class FormulariosTests(TestCase):
    def setUp(self):
        self.client.force_login(usuario("mari", GRUPO_OBRAS))
        self.obra = Obra.objects.create(nombre="Fontana")

    def test_nuevo_ep_propone_el_numero_que_sigue(self):
        EstadoPago.objects.create(obra=self.obra, numero=11)
        EstadoPago.objects.create(obra=self.obra, numero=12)
        self.assertEqual(EstadoPagoForm(obra=self.obra).initial["numero"], 13)
        self.assertEqual(EstadoPagoForm(obra=Obra.objects.create(nombre="Otra")).initial["numero"], 1)

    def test_no_deja_repetir_el_numero_de_ep_en_la_misma_obra(self):
        EstadoPago.objects.create(obra=self.obra, numero=12)
        r = self.client.post(reverse("obras:ep_nuevo", args=[self.obra.pk]),
                             {"numero": 12, "estado": "falta_hhrr"})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "La obra ya tiene un EP 12.")
        self.assertEqual(EstadoPago.objects.count(), 1)

    def test_el_mismo_numero_en_otra_obra_si_se_puede(self):
        EstadoPago.objects.create(obra=self.obra, numero=2)
        otra = Obra.objects.create(nombre="Sierra")
        r = self.client.post(reverse("obras:ep_nuevo", args=[otra.pk]), {"numero": 2, "estado": "falta_hhrr"})
        self.assertRedirects(r, reverse("obras:obra", args=[otra.pk]), fetch_redirect_response=False)

    def test_ventana_al_reves_no_se_guarda(self):
        r = self.client.post(reverse("obras:ep_nuevo", args=[self.obra.pk]), {
            "numero": 1, "estado": "falta_hhrr", "envio_desde": "2026-12-10", "envio_hasta": "2026-12-01"})
        self.assertContains(r, "Termina antes de empezar.")
        self.assertFalse(EstadoPago.objects.exists())

    def test_editar_ep_conserva_su_numero(self):
        ep = EstadoPago.objects.create(obra=self.obra, numero=4)
        r = self.client.post(reverse("obras:ep_editar", args=[ep.pk]),
                             {"numero": 4, "estado": "enviado", "pago_previsto": "2026-12-18"})
        self.assertEqual(r.status_code, 302)
        ep.refresh_from_db()
        self.assertEqual((ep.estado, ep.pago_previsto), ("enviado", date(2026, 12, 18)))

    def test_trabajador_guarda_sus_documentos_y_al_borrar_la_fecha_se_va(self):
        datos = {"nombre": "Juan Pérez", "rut": "12.345.678-k", "activo": "on", "obras": [self.obra.pk],
                 "vence_afp": "2026-12-31", "vence_altura": "2027-03-01"}
        self.client.post(reverse("obras:trabajador_nuevo"), datos)
        t = Trabajador.objects.get()
        self.assertEqual(t.rut, "12345678-K")
        self.assertEqual(set(t.documentos.values_list("tipo", flat=True)), {"afp", "altura"})
        datos.pop("vence_altura")
        self.client.post(reverse("obras:trabajador_editar", args=[t.pk]), datos)
        self.assertEqual(list(t.documentos.values_list("tipo", flat=True)), ["afp"])
        self.assertEqual(DocumentoTrabajador.objects.count(), 1)

    def test_rut_repetido_no_crea_otro_trabajador(self):
        Trabajador.objects.create(nombre="Juan", rut="12345678-K")
        form = TrabajadorForm(data={"nombre": "Otro", "rut": "12.345.678-k", "activo": "on"})
        self.assertFalse(form.is_valid())
        self.assertIn("rut", form.errors)

    def test_dos_trabajadores_sin_rut_si_se_pueden(self):
        Trabajador.objects.create(nombre="A")
        Trabajador.objects.create(nombre="B")
        self.assertEqual(Trabajador.objects.count(), 2)

    def test_nueva_obra(self):
        r = self.client.post(reverse("obras:obra_nueva"), {"nombre": "Panorama", "activa": "on"})
        obra = Obra.objects.get(nombre="Panorama")
        self.assertRedirects(r, reverse("obras:obra", args=[obra.pk]), fetch_redirect_response=False)

    def test_ficha_de_obra_muestra_eps_libros_y_trabajadores(self):
        EstadoPago.objects.create(obra=self.obra, numero=12, nota="HHRR entregada")
        LibroAsistencia.objects.create(obra=self.obra, anio=2026, mes=11, estado="aprobado")
        t = Trabajador.objects.create(nombre="Iván")
        t.obras.add(self.obra)
        r = self.client.get(reverse("obras:obra", args=[self.obra.pk]))
        self.assertContains(r, "EP 12")
        self.assertContains(r, "HHRR entregada")
        self.assertContains(r, "11/2026")
        self.assertContains(r, "Iván")


# ---------------------------------------------------------------- carga desde JSON

class CargarTests(TestCase):
    DATOS = {"obras": [
        {"nombre": "Fontana", "estados_pago": [
            {"numero": 12, "envio_desde": "2026-11-23", "envio_hasta": "2026-11-27", "estado": "por_enviar",
             "nota": "HHRR entregada"}],
         "libros": [{"anio": 2026, "mes": 11, "estado": "aprobado"}]},
        {"nombre": "Nueva", "inicio": "2026-12-01", "constructora": "Constructora X"},
    ]}

    def archivo(self, datos):
        carpeta = tempfile.mkdtemp()
        ruta = Path(carpeta) / "carga.json"
        ruta.write_text(json.dumps(datos), encoding="utf-8")
        return str(ruta)

    def cargar(self, datos, *extra):
        salida = StringIO()
        call_command("obras_cargar", self.archivo(datos), *extra, stdout=salida)
        return salida.getvalue()

    def test_ensayo_no_escribe_nada(self):
        salida = self.cargar(self.DATOS, "--ensayo")
        self.assertIn("Crearía: 2 obras, 1 estados de pago, 1 libros", salida)
        self.assertFalse(Obra.objects.exists())
        self.assertFalse(EstadoPago.objects.exists())

    def test_carga_y_segunda_vez_no_duplica_ni_pisa_lo_editado(self):
        self.cargar(self.DATOS)
        self.assertEqual((Obra.objects.count(), EstadoPago.objects.count(), LibroAsistencia.objects.count()),
                         (2, 1, 1))
        ep = EstadoPago.objects.get()
        ep.estado, ep.nota = "enviado", "Mari lo corrigió"
        ep.save()
        salida = self.cargar(self.DATOS)
        self.assertIn("0 obras, 0 estados de pago, 0 libros", salida)
        ep.refresh_from_db()
        self.assertEqual((ep.estado, ep.nota), ("enviado", "Mari lo corrigió"))
        self.assertEqual(Obra.objects.get(nombre="Nueva").inicio, date(2026, 12, 1))

    def test_un_error_en_el_archivo_no_deja_nada_a_medias(self):
        malo = json.loads(json.dumps(self.DATOS))
        malo["obras"][1]["estados_pago"] = [{"numero": 1, "estado": "inventado"}]
        with self.assertRaises(CommandError):
            self.cargar(malo)
        self.assertFalse(Obra.objects.exists())

    def test_ep_repetido_en_el_archivo_se_rechaza(self):
        malo = {"obras": [{"nombre": "A", "estados_pago": [{"numero": 1}, {"numero": 1}]}]}
        with self.assertRaises(CommandError):
            self.cargar(malo)

    def test_archivo_que_no_existe(self):
        with self.assertRaises(CommandError):
            call_command("obras_cargar", "/no/existe.json")

    def test_el_json_real_de_max_si_existe_carga_sin_errores(self):
        """El archivo real vive fuera del repo; si está en este PC, se prueba que entra completo."""
        real = Path(__file__).resolve().parents[2] / "MaxServices" / "erp" / "obras-carga-2026-12-09.json"
        if not real.is_file():
            self.skipTest("El JSON real no está en este equipo.")
        call_command("obras_cargar", str(real), stdout=StringIO())
        self.assertGreaterEqual(Obra.objects.count(), 10)
        self.assertTrue(EstadoPago.objects.filter(estado="trabado").exists())


# ---------------------------------------------------------------- invitar

class InvitarTests(TestCase):
    def test_solo_obras(self):
        call_command("panel_invitar", "mari@prueba.cl", "--nombre", "María Inés", "--obras", "--sin-cotizaciones",
                     stdout=mock.MagicMock())
        u = get_user_model().objects.get(username="mari@prueba.cl")
        self.assertEqual(list(u.groups.values_list("name", flat=True)), [GRUPO_OBRAS])
        self.assertEqual(mail.outbox[0].subject, "Tu acceso a Obras de Max Services")
        self.assertIn("/panel/obras/", mail.outbox[0].body)
        self.assertNotIn("contacto@", mail.outbox[0].body)

    def test_cotizaciones_y_obras(self):
        call_command("panel_invitar", "fda@prueba.cl", "--responde", "--obras", "--sin-correo",
                     stdout=mock.MagicMock())
        u = get_user_model().objects.get(username="fda@prueba.cl")
        self.assertEqual(set(u.groups.values_list("name", flat=True)), {"Responde cotizaciones", GRUPO_OBRAS})

    def test_sin_cotizaciones_y_sin_obras_es_un_error(self):
        with self.assertRaises(CommandError):
            call_command("panel_invitar", "x@prueba.cl", "--sin-cotizaciones", stdout=mock.MagicMock())
        self.assertFalse(get_user_model().objects.exists())

    def test_invitar_como_antes_no_cambia(self):
        call_command("panel_invitar", "d@prueba.cl", "--sin-correo", stdout=mock.MagicMock())
        u = get_user_model().objects.get(username="d@prueba.cl")
        self.assertEqual(list(u.groups.values_list("name", flat=True)), [GRUPO_PANEL])


# ---------------------------------------------------------------- inicio y menú (14-12-2026)

@HASH_RAPIDO
@override_settings(PANEL_IMAP_PASSWORD="", PANEL_IMAP_USER="")
class InicioYMenuTests(TestCase):
    """El Inicio dice lo que toca hoy y cada fila de Obras trae un botón con lo que sigue.

    Lo usan Felipe y María Inés, que no son de tecnología: lo que se prueba es que
    cada uno vea solo lo suyo, lo rojo arriba, y que el botón haga lo que dice.
    """

    def setUp(self):
        CON_HOY.start()
        self.addCleanup(CON_HOY.stop)
        self.obra = Obra.objects.create(nombre="Fontana")
        # Enviado con el pago vencido: rojo.
        self.rojo = EstadoPago.objects.create(
            obra=self.obra, numero=12, estado=EstadoPago.Estado.ENVIADO,
            envio_hasta=date(2026, 11, 16), pago_previsto=date(2026, 11, 30),
        )
        # Listo para enviar y dentro de su semana: amarillo.
        self.toca = EstadoPago.objects.create(
            obra=Obra.objects.create(nombre="Sierra"), numero=3, estado=EstadoPago.Estado.POR_ENVIAR,
            envio_desde=date(2026, 12, 9), envio_hasta=date(2026, 12, 15),
        )

    def html(self, ruta):
        r = self.client.get(ruta)
        self.assertEqual(r.status_code, 200, ruta)
        return r.content.decode()

    def test_sin_sesion_va_a_entrar_y_sin_grupo_no_entra(self):
        r = self.client.get(reverse("cotizaciones:inicio"))
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r["Location"].startswith(reverse("cotizaciones:entrar")))
        self.client.force_login(usuario("cualquiera"))
        self.assertEqual(self.client.get(reverse("cotizaciones:inicio")).status_code, 403)

    def test_mari_ve_obras_y_nada_de_cotizaciones(self):
        self.client.force_login(usuario("mari", GRUPO_OBRAS))
        html = self.html(reverse("cotizaciones:inicio"))
        self.assertIn('data-tarjeta="ep"', html)
        self.assertIn("Fontana EP 12", html)
        self.assertNotIn('data-tarjeta="cotizaciones"', html)
        self.assertNotIn(f'href="{reverse("cotizaciones:bandeja")}"', html)

    def test_quien_solo_ve_cotizaciones_no_ve_obras_en_el_inicio(self):
        self.client.force_login(usuario("solo_cot", GRUPO_PANEL))
        html = self.html(reverse("cotizaciones:inicio"))
        self.assertIn('data-tarjeta="cotizaciones"', html)
        self.assertNotIn("Fontana", html)
        self.assertNotIn(reverse("obras:tablero"), html)

    def test_lo_rojo_va_antes_que_lo_que_esta_al_dia(self):
        self.client.force_login(usuario("felipe", GRUPO_PANEL, GRUPO_OBRAS))
        html = self.html(reverse("cotizaciones:inicio"))
        # Sin cotizaciones pendientes esa tarjeta está al día: va después del EP rojo.
        self.assertLess(html.index('data-tarjeta="ep"'), html.index('data-tarjeta="cotizaciones"'))
        self.assertIn('data-tarjeta="ep-enviar"', html)
        self.assertIn("Sierra EP 3", html)

    def test_cotizacion_esperando_aparece_con_el_que_mas_espera(self):
        from django.utils import timezone as tz

        from cotizaciones.models import Solicitud

        hace = tz.now() - timedelta(days=3)
        Solicitud.objects.create(
            origen=Solicitud.Origen.CORREO, cliente_email="cliente@x.cl", cliente_empresa="Clínica Uno",
            asunto="Cotizar mantención", recibida_en=hace, esperando_desde=hace,
        )
        self.client.force_login(usuario("felipe", GRUPO_PANEL))
        html = self.html(reverse("cotizaciones:inicio"))
        self.assertIn("Cliente espera respuesta", html)
        self.assertIn("Clínica Uno", html)

    def test_el_menu_muestra_el_numero_rojo_de_obras(self):
        self.client.force_login(usuario("mari", GRUPO_OBRAS))
        html = self.html(reverse("obras:tablero"))
        self.assertIn('m-num-rojo" title="Estados de pago atrasados">1<', html)

    def test_cada_fila_trae_el_boton_con_lo_que_sigue(self):
        self.client.force_login(usuario("mari", GRUPO_OBRAS))
        html = self.html(reverse("obras:tablero"))
        self.assertIn('value="enviado"', html)
        self.assertIn("Ya lo envié", html)
        self.assertIn("Ya pagaron", html)
        self.assertIn("Ya lo mandé", html)  # libro de noviembre que falta

    def test_el_boton_de_un_toque_cambia_el_estado_y_vuelve_al_tablero(self):
        self.client.force_login(usuario("mari", GRUPO_OBRAS))
        r = self.client.post(reverse("obras:ep_estado", args=[self.toca.pk]),
                             {"estado": "enviado", "next": reverse("obras:tablero") + "#ep"})
        self.assertRedirects(r, reverse("obras:tablero") + "#ep", fetch_redirect_response=False)
        self.toca.refresh_from_db()
        self.assertEqual(self.toca.estado, EstadoPago.Estado.ENVIADO)

    def test_el_inicio_no_hace_una_consulta_por_fila(self):
        self.client.force_login(usuario("felipe", GRUPO_PANEL, GRUPO_OBRAS))
        self.client.get(reverse("cotizaciones:inicio"))  # calienta sesión y grupos
        with CaptureQueriesContext(connection) as pocas:
            self.client.get(reverse("cotizaciones:inicio"))
        for i in range(10):
            o = Obra.objects.create(nombre=f"Obra extra {i}")
            EstadoPago.objects.create(obra=o, numero=1, estado=EstadoPago.Estado.TRABADO)
        with CaptureQueriesContext(connection) as muchas:
            self.client.get(reverse("cotizaciones:inicio"))
        self.assertEqual(len(pocas), len(muchas))
