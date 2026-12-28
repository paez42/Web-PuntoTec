"""Comercios del CRM Comercio, manejados desde el panel de administrador.

El CRM Comercio es uno solo para muchos comercios. Acá se crea el comercio o se elige uno, y se dice qué es la persona
adentro. El portal se lo pide al CRM con un pedido firmado con la clave de ese sistema (la misma de los pases), que vence
al minuto y sirve una sola vez. El CRM vuelve a controlar que el administrador sea superadministrador allá.
"""
import secrets
import time

import httpx

from app import config
from app.pase import SEGUNDOS_PASE, firmar

SISTEMA = "comercio"
ROLES = (("dueno", "Dueño"), ("admin", "Administrador"), ("operador", "Empleado"))


class ErrorComercio(Exception):
    """El CRM no hizo lo que se le pidió (el texto se le muestra al administrador)."""


async def pedir(url: str, quien: str, accion: str, **datos) -> dict:
    secreto = config.secreto_de(SISTEMA)
    if not secreto:
        raise ErrorComercio("Falta cargar SSO_COMERCIO en el portal.")
    pedido = firmar({**datos, "accion": accion, "quien": quien, "aud": f"{SISTEMA}:admin",
                     "jti": secrets.token_urlsafe(16), "exp": int(time.time()) + SEGUNDOS_PASE}, secreto)
    try:
        async with httpx.AsyncClient(timeout=30) as http:
            r = await http.post(f"{url.rstrip('/')}/api/portal", content=pedido, headers={"content-type": "text/plain"})
        cuerpo = r.json()
    except (httpx.HTTPError, ValueError):
        raise ErrorComercio("El CRM Comercio no contestó. Probá de nuevo en un momento.")
    if r.status_code != 200:
        raise ErrorComercio((cuerpo.get("error") if isinstance(cuerpo, dict) else "") or "El CRM Comercio no aceptó el pedido.")
    return cuerpo


def lo_elegido(form) -> dict | None:
    """Lo que se eligió en el formulario, listo para mandar. None = no cambiar nada."""
    cual = (form.get("com_cual") or "").strip()
    if not cual:
        return None
    if cual != "nuevo":
        return {"comercio": cual, "rol": form.get("com_rol") or ""}
    nombre = " ".join((form.get("com_nombre") or "").split())
    if not nombre:
        raise ErrorComercio("Escribí el nombre del comercio nuevo.")
    return {"nuevo": {"nombre": nombre, "color_primario": form.get("com_c1") or "", "color_secundario": form.get("com_c2") or ""},
            "rol": "dueno"}
