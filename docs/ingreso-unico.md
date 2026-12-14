# Ingreso único (portal Punto Tec → CRM)

Hoy `acceso.html` lleva al login de cada CRM. Cuando exista el portal con login central:

1. El cliente se identifica en el portal (servidor de Punto Tec, **nunca** en esta web estática).
2. El servidor del portal arma un token y lo firma con `PORTAL_SSO_SECRETO`.
   El secreto vive solo en variables de entorno del portal y de cada CRM. **No va en este repo.**
3. Redirige a `https://<crm-del-estudio>/acceso-portal?t=<token>`.
4. El CRM valida firma y vencimiento, y solo deja entrar si ese email ya es del equipo del estudio.

## Formato del token

`base64url(json {"email": "...", "exp": <segundos epoch>}) + "." + base64url(HMAC-SHA256(cuerpo, secreto))`
(sin `=` al final). Que venza en pocos segundos. Referencia: `firmar()` en
`backend/app/core/auth.py` de `paez42/crm-estudio-contable`.

## Ejemplo para el servidor del portal (Python)

```python
import base64, hashlib, hmac, json, os, time

def b64(b): return base64.urlsafe_b64encode(b).rstrip(b"=").decode()

def token_ingreso(email: str, segundos: int = 60) -> str:
    secreto = os.environ["PORTAL_SSO_SECRETO"]  # nunca escribirlo en el código
    cuerpo = b64(json.dumps({"email": email, "exp": int(time.time()) + segundos},
                            separators=(",", ":")).encode())
    firma = b64(hmac.new(secreto.encode(), cuerpo.encode(), hashlib.sha256).digest())
    return f"{cuerpo}.{firma}"
```

## Activarlo en la web

En `acceso.html`, completar `PORTAL_URL` con la dirección del portal. El portal debe exponer
`/ingresar?crm=contable`, pedir login y redirigir con el token. Verificá la firma exacta contra
`_firma()` en el CRM antes de producción.
