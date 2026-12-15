# Ingreso único (portal Punto Tec → cada sistema)

Ya está hecho: ver [portal/README.md](../portal/README.md).

Resumen del pase que manda el portal a `https://<sistema>/acceso-portal?t=<pase>`:

`base64url(json {"email", "aud", "jti", "exp"}) + "." + base64url(HMAC-SHA256(cuerpo, clave))`

- `aud`: código del sistema (`contable`, `oficina`, ...). Cada sistema tiene su propia clave.
- `jti`: id al azar; el sistema no acepta el mismo pase dos veces.
- `exp`: vence a los 60 segundos.

Para sumar otro sistema: que tenga su `/acceso-portal` (copiar `usuario_desde_portal()` de
`paez42/crm-estudio-contable`, `backend/app/core/auth.py`), cargarlo en `portal_sistemas` y
poner su clave en el portal como `SSO_<CODIGO>`.
