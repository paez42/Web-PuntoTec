"""Todo lo que el portal le pide a Supabase.

El portal NO tiene la clave de administrador de la base: usa la clave pública (anon) y el
token de la propia persona. Así, aunque alguien tocara el portal, Supabase solo devuelve
los contratos de quien está logueado (lo controla la regla RLS de portal_contratos).
"""
import httpx

from app import config


class ErrorIngreso(Exception):
    """El login falló por algo que no es la contraseña (se muestra el motivo)."""


def _headers(token: str | None = None) -> dict:
    h = {"apikey": config.supabase_anon_key()}
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def _tokens(r: httpx.Response) -> dict:
    d = r.json()
    return {"at": d["access_token"], "rt": d.get("refresh_token", "")}


async def entrar(email: str, password: str) -> dict | None:
    """Email y contraseña. Devuelve los tokens, o None si no coinciden."""
    if not config.supabase_url() or not config.supabase_anon_key():
        raise ErrorIngreso("El portal todavía no está configurado (faltan SUPABASE_URL o SUPABASE_ANON_KEY).")
    try:
        async with httpx.AsyncClient(timeout=15) as http:
            r = await http.post(f"{config.supabase_url()}/auth/v1/token?grant_type=password",
                                headers=_headers(), json={"email": email, "password": password})
    except httpx.HTTPError:
        raise ErrorIngreso("No pudimos conectarnos. Probá de nuevo en un momento.")
    if r.status_code == 200:
        return _tokens(r)
    try:
        codigo = r.json().get("error_code") or r.json().get("code") or ""
    except ValueError:
        codigo = ""
    if codigo == "email_not_confirmed":
        raise ErrorIngreso("Tu email todavía no está confirmado. Revisá tu correo.")
    return None


async def refrescar(refresh_token: str) -> dict | None:
    """Renueva la sesión cuando el token venció (dura 1 hora)."""
    if not refresh_token:
        return None
    try:
        async with httpx.AsyncClient(timeout=15) as http:
            r = await http.post(f"{config.supabase_url()}/auth/v1/token?grant_type=refresh_token",
                                headers=_headers(), json={"refresh_token": refresh_token})
    except httpx.HTTPError:
        return None
    return _tokens(r) if r.status_code == 200 else None


async def usuario(access_token: str) -> dict | None:
    """Datos de la persona dueña del token (Supabase verifica el token). None si no es válido."""
    try:
        async with httpx.AsyncClient(timeout=15) as http:
            r = await http.get(f"{config.supabase_url()}/auth/v1/user", headers=_headers(access_token))
    except httpx.HTTPError:
        return None
    return r.json() if r.status_code == 200 else None


async def contratos(access_token: str, email: str = "") -> list[dict] | None:
    """Sistemas contratados por la persona logueada. None si el token no sirve (vencido).
    Se filtra por su email porque un administrador puede leer los contratos de todos."""
    try:
        async with httpx.AsyncClient(timeout=15) as http:
            r = await http.get(
                f"{config.supabase_url()}/rest/v1/portal_contratos",
                headers=_headers(access_token),
                params={"select": "id,email,empresa,sistema,portal_sistemas(codigo,nombre,descripcion,url,activo)",
                        "activo": "eq.true", "order": "creado",
                        **({"email": f"ilike.{_literal(email)}"} if email else {})},
            )
    except httpx.HTTPError:
        return None
    if r.status_code in (401, 403):
        return None
    r.raise_for_status()
    # Si el sistema está dado de baja, Supabase no lo devuelve (portal_sistemas viene vacío).
    # Si el sistema está dado de baja no se muestra.
    return [c for c in r.json() if (c.get("portal_sistemas") or {}).get("activo")]


def _literal(texto: str) -> str:
    """Para comparar un email sin que "_" o "%" funcionen como comodines."""
    return texto.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_").replace("*", "\\*")


# ---------------------------------------------------------------------------
# Consultas genéricas a la base (siempre con el token de la persona: manda RLS)
# ---------------------------------------------------------------------------

class SinSesion(Exception):
    """El token venció o no es válido."""


class Rechazado(Exception):
    """La base no dejó hacer el cambio (por permisos o por datos repetidos)."""


async def rest(metodo: str, tabla: str, access_token: str, params: dict | None = None,
               json: dict | list | None = None) -> list | dict | None:
    headers = _headers(access_token) | {"Prefer": "return=representation"}
    try:
        async with httpx.AsyncClient(timeout=15) as http:
            r = await http.request(metodo, f"{config.supabase_url()}/rest/v1/{tabla}",
                                   headers=headers, params=params, json=json)
    except httpx.HTTPError:
        raise Rechazado("No pudimos conectarnos con la base. Probá de nuevo.")
    if r.status_code == 401:
        raise SinSesion()
    if r.status_code == 409:
        raise Rechazado("Ese dato ya existe.")
    if r.status_code >= 400:
        raise Rechazado("La base no permitió el cambio.")
    return r.json() if r.content else None


async def es_admin(access_token: str) -> bool:
    try:
        return bool(await rest("POST", "rpc/portal_es_admin", access_token, json={}))
    except Rechazado:
        return False     # si la migración del panel todavía no corrió, nadie es admin


async def _auth(ruta: str, json: dict, params: dict | None = None, access_token: str | None = None,
                metodo: str = "POST") -> bool:
    try:
        async with httpx.AsyncClient(timeout=15) as http:
            r = await http.request(metodo, f"{config.supabase_url()}/auth/v1/{ruta}",
                                   headers=_headers(access_token), params=params, json=json)
    except httpx.HTTPError:
        return False
    return r.status_code < 300


async def mandar_link(email: str, nombre: str = "") -> bool:
    """Manda por mail un link para entrar (y crea la cuenta si no existe).
    Al tocarlo, la persona llega al portal y elige su contraseña."""
    cuerpo = {"email": email, "create_user": True}
    if nombre:
        cuerpo["data"] = {"full_name": nombre}          # así ya lo saluda por su nombre
    return await _auth("otp", cuerpo,
                       params={"redirect_to": f"{config.url_publica()}/auth/callback"})


async def recuperar(email: str) -> bool:
    """Mail de "olvidé mi contraseña"."""
    return await _auth("recover", {"email": email},
                       params={"redirect_to": f"{config.url_publica()}/auth/callback"})


async def cambiar_clave(access_token: str, password: str) -> bool:
    return await _auth("user", {"password": password}, access_token=access_token, metodo="PUT")


async def guardar_nombre(access_token: str, nombre: str) -> bool:
    return await _auth("user", {"data": {"full_name": nombre}}, access_token=access_token, metodo="PUT")
