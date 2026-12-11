# Obras (/panel/obras/)

Primer módulo del sistema de gestión de Max Services (11-12-2026). Reemplaza lo
que hoy se persigue por el grupo de WhatsApp:

- **Estados de pago abiertos**, con semáforo: envío atrasado (pasó la ventana
  sin enviarse), pago atrasado (enviado y pasó la fecha de pago), trabado.
- **Libro de asistencia del mes que terminó**, obra por obra. Una obra sin
  registro aparece como Pendiente. Una obra con fecha de inicio no debe los
  meses anteriores a esa fecha.
- **Documentos que vencen en 30 días** (AFP, salud, antecedentes, examen de
  altura) de los trabajadores activos, con sus obras.

No guarda archivos todavía. Antes de la primera subida hay que configurar R2
(regla 12 de GoGoCRM: ningún archivo de un cliente vive en una sola copia).

## Acceso

Grupo `Obras` o superusuario. Estar en el panel de cotizaciones no da acceso a
Obras, y al revés tampoco. Quien solo ve Obras entra directo a /panel/obras/.

    python manage.py panel_invitar correo@x.cl --nombre "María Inés" --obras --sin-cotizaciones
    python manage.py panel_invitar fda@maxservicesspa.cl --responde --obras --sin-correo

## Cargar los datos

Los datos reales NO van en este repositorio (es público). Están en
`backup-gogodevs/MaxServices/erp/obras-carga-AAAA-MM-DD.json`. El comando crea
solo lo que falta y nunca pisa lo que ya se editó en el panel:

    python manage.py obras_cargar archivo.json --ensayo   # cuenta, no escribe
    python manage.py obras_cargar archivo.json

En Render: Shell del servicio, `cat > /tmp/carga.json` (pegar el contenido,
Ctrl+D), y correr el comando con esa ruta.

## Pruebas

    DJANGO_DEBUG=1 python manage.py test obras

63 pruebas. Se comprobaron al revés el 11-12 rompiendo a propósito el permiso,
el `select_related` del tablero, el borde del semáforo, el modo ensayo, el
filtro de redirección y la fecha de inicio de obra: todas las roturas las
detectan.
