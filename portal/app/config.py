"""Configuración del portal, leída de variables de entorno (se cargan en Render).

Ningún secreto va escrito en el código ni en el repo.
"""
import os


def valor(nombre: str, defecto: str = "") -> str:
    return os.environ.get(nombre, defecto).strip()


def supabase_url() -> str:
    """El mismo Supabase del CRM contable: ahí están las cuentas y la lista de contratos."""
    return valor("SUPABASE_URL").rstrip("/")


def supabase_anon_key() -> str:
    return valor("SUPABASE_ANON_KEY")


def url_publica() -> str:
    """Dirección de este portal, sin barra al final (para volver del login con Google)."""
    return valor("URL_PUBLICA", "http://localhost:8001").rstrip("/")


def cookie_segura() -> bool:
    return valor("ENTORNO", "prod") != "dev"


def horas_sesion() -> int:
    return int(valor("HORAS_SESION", "12") or 12)


def secreto_de(sistema: str) -> str:
    """Cada sistema tiene SU clave para los pases: SSO_CONTABLE, SSO_OFICINA, ...
    Es el mismo valor que PORTAL_SSO_SECRETO en ese sistema."""
    return valor(f"SSO_{sistema.upper()}")
