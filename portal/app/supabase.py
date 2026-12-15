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


async def contratos(access_token: str) -> list[dict] | None:
    """Sistemas contratados por la persona logueada. None si el token no sirve (vencido)."""
    try:
        async with httpx.AsyncClient(timeout=15) as http:
            r = await http.get(
                f"{config.supabase_url()}/rest/v1/portal_contratos",
                headers=_headers(access_token),
                params={"select": "id,email,empresa,sistema,portal_sistemas(codigo,nombre,descripcion,url)",
                        "activo": "eq.true", "order": "creado"},
            )
    except httpx.HTTPError:
        return None
    if r.status_code in (401, 403):
        return None
    r.raise_for_status()
    # Si el sistema está dado de baja, Supabase no lo devuelve (portal_sistemas viene vacío).
    return [c for c in r.json() if c.get("portal_sistemas")]
