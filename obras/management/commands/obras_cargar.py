"""Carga obras, estados de pago y libros de asistencia desde un JSON.

El JSON NO vive en este repositorio (es público): está en la carpeta de Max
Services de Diego. Solo crea lo que falta; lo que ya existe no se toca, para
no pisar lo que María Inés o Felipe hayan corregido en el panel.

    python manage.py obras_cargar ruta/al/archivo.json --ensayo   # no escribe nada
    python manage.py obras_cargar ruta/al/archivo.json

Formato:
    {"obras": [{"nombre": "...", "constructora": "", "inicio": "2026-12-01",
                "requisitos_ingreso": "", "notas": "",
                "estados_pago": [{"numero": 12, "envio_desde": "2026-11-23",
                                  "envio_hasta": "2026-11-27", "pago_previsto": null,
                                  "estado": "por_enviar", "nota": ""}],
                "libros": [{"anio": 2026, "mes": 11, "estado": "aprobado", "nota": ""}]}]}
"""
import json
from datetime import date
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from obras.models import EstadoPago, LibroAsistencia, Obra


def _fecha(valor, donde):
    if not valor:
        return None
    try:
        return date.fromisoformat(valor)
    except (TypeError, ValueError):
        raise CommandError(f"Fecha no válida en {donde}: {valor!r}")


class Command(BaseCommand):
    help = "Crea las obras, estados de pago y libros que falten, desde un JSON."

    def add_arguments(self, parser):
        parser.add_argument("archivo")
        parser.add_argument("--ensayo", action="store_true", help="Solo cuenta lo que crearía.")

    def handle(self, *args, **opts):
        ruta = Path(opts["archivo"])
        if not ruta.is_file():
            raise CommandError(f"No existe el archivo {ruta}")
        try:
            datos = json.loads(ruta.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise CommandError(f"El JSON no se puede leer: {e}")
        obras = datos.get("obras")
        if not isinstance(obras, list):
            raise CommandError('El JSON debe tener una lista "obras".')

        filas = self._validar(obras)
        ensayo = opts["ensayo"]
        cuenta = {"obras": 0, "estados_pago": 0, "libros": 0, "ya_estaban": 0}

        with transaction.atomic():
            for o, eps, libros in filas:
                obra = Obra.objects.filter(nombre=o["nombre"]).first()
                if obra is None:
                    cuenta["obras"] += 1
                    if not ensayo:
                        obra = Obra.objects.create(**o)
                else:
                    cuenta["ya_estaban"] += 1
                for ep in eps:
                    existe = obra is not None and EstadoPago.objects.filter(obra=obra, numero=ep["numero"]).exists()
                    if existe:
                        cuenta["ya_estaban"] += 1
                        continue
                    cuenta["estados_pago"] += 1
                    if not ensayo:
                        EstadoPago.objects.create(obra=obra, **ep)
                for libro in libros:
                    existe = obra is not None and LibroAsistencia.objects.filter(
                        obra=obra, anio=libro["anio"], mes=libro["mes"]
                    ).exists()
                    if existe:
                        cuenta["ya_estaban"] += 1
                        continue
                    cuenta["libros"] += 1
                    if not ensayo:
                        LibroAsistencia.objects.create(obra=obra, **libro)

        verbo = "Crearía" if ensayo else "Creadas/os"
        self.stdout.write(
            f"{verbo}: {cuenta['obras']} obras, {cuenta['estados_pago']} estados de pago, "
            f"{cuenta['libros']} libros. Ya estaban (no se tocaron): {cuenta['ya_estaban']}."
        )

    def _validar(self, obras):
        """Revisa todo antes de escribir: o entra el archivo completo, o nada."""
        filas = []
        estados_ep = set(EstadoPago.Estado.values)
        estados_libro = set(LibroAsistencia.Estado.values)
        nombres = set()
        for i, o in enumerate(obras, 1):
            nombre = (o.get("nombre") or "").strip()
            if not nombre:
                raise CommandError(f"La obra {i} no tiene nombre.")
            if nombre in nombres:
                raise CommandError(f"La obra {nombre} está repetida en el archivo.")
            nombres.add(nombre)
            obra = {
                "nombre": nombre,
                "constructora": (o.get("constructora") or "").strip(),
                "inicio": _fecha(o.get("inicio"), nombre),
                "requisitos_ingreso": (o.get("requisitos_ingreso") or "").strip(),
                "notas": (o.get("notas") or "").strip(),
                "activa": bool(o.get("activa", True)),
            }
            eps, numeros = [], set()
            for ep in o.get("estados_pago", []):
                numero = ep.get("numero")
                if not isinstance(numero, int) or numero < 1:
                    raise CommandError(f"{nombre}: número de EP no válido: {numero!r}")
                if numero in numeros:
                    raise CommandError(f"{nombre}: el EP {numero} está repetido.")
                numeros.add(numero)
                estado = ep.get("estado", EstadoPago.Estado.FALTA_HHRR)
                if estado not in estados_ep:
                    raise CommandError(f"{nombre} EP {numero}: estado desconocido {estado!r}")
                desde = _fecha(ep.get("envio_desde"), f"{nombre} EP {numero}")
                hasta = _fecha(ep.get("envio_hasta"), f"{nombre} EP {numero}")
                if desde and hasta and desde > hasta:
                    raise CommandError(f"{nombre} EP {numero}: el envío termina antes de empezar.")
                eps.append({
                    "numero": numero,
                    "envio_desde": desde,
                    "envio_hasta": hasta,
                    "pago_previsto": _fecha(ep.get("pago_previsto"), f"{nombre} EP {numero}"),
                    "estado": estado,
                    "nota": (ep.get("nota") or "").strip()[:300],
                })
            libros, meses = [], set()
            for libro in o.get("libros", []):
                anio, mes = libro.get("anio"), libro.get("mes")
                if not (isinstance(anio, int) and isinstance(mes, int) and 1 <= mes <= 12):
                    raise CommandError(f"{nombre}: mes de libro no válido: {anio!r}-{mes!r}")
                if (anio, mes) in meses:
                    raise CommandError(f"{nombre}: el libro {mes}/{anio} está repetido.")
                meses.add((anio, mes))
                estado = libro.get("estado", LibroAsistencia.Estado.PENDIENTE)
                if estado not in estados_libro:
                    raise CommandError(f"{nombre} libro {mes}/{anio}: estado desconocido {estado!r}")
                libros.append({"anio": anio, "mes": mes, "estado": estado,
                               "nota": (libro.get("nota") or "").strip()[:300]})
            filas.append((obra, eps, libros))
        return filas
