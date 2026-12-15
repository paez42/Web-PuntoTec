"""Pase de entrada a un sistema (ingreso único).

Formato (igual al que valida cada CRM en /acceso-portal):
    base64url(json {"email", "aud", "jti", "exp"}) + "." + base64url(HMAC-SHA256(cuerpo, secreto))

  * aud: el código del sistema. Un pase del CRM Contadores no abre otro sistema.
  * jti: id al azar. El sistema lo anota y no lo acepta dos veces.
  * exp: vence a los SEGUNDOS_PASE segundos.
"""
import base64
import hashlib
import hmac
import json
import secrets
import time

SEGUNDOS_PASE = 60


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def firmar(datos: dict, secreto: str) -> str:
    cuerpo = _b64(json.dumps(datos, separators=(",", ":")).encode())
    firma = _b64(hmac.new(secreto.encode(), cuerpo.encode(), hashlib.sha256).digest())
    return f"{cuerpo}.{firma}"


def crear_pase(email: str, sistema: str, secreto: str) -> str:
    if not secreto:
        raise ValueError("Falta la clave del sistema")
    datos = {"email": email, "aud": sistema, "jti": secrets.token_urlsafe(16),
             "exp": int(time.time()) + SEGUNDOS_PASE}
    return firmar(datos, secreto)
