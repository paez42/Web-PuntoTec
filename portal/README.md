# Portal de clientes de Punto Tec (login único)

El cliente entra **una sola vez** acá, ve **solo los sistemas que contrató** y toca uno para
entrar directo, sin otro login. Python + FastAPI, igual que los CRM.

## Cómo funciona

1. Login con email y contraseña (o Google). Las cuentas son las del Supabase del CRM contable.
2. El portal pide a Supabase la lista de `portal_contratos` con el token de la persona.
   Por la regla RLS, Supabase devuelve **solo los contratos de esa persona**. El portal no tiene
   la clave de administrador de la base.
3. Al tocar un sistema, el portal vuelve a consultar el contrato y arma un **pase**:
   firmado con la clave de ESE sistema (`SSO_<CODIGO>`), vence a los 60 segundos y tiene un id
   al azar. El sistema lo acepta **una sola vez**.
4. El sistema (`/acceso-portal`) revisa firma, vencimiento, que sea para él y que la persona
   sea de su equipo. Recién ahí abre la sesión.

## Cargar quién contrató qué

Supabase del CRM contable → **Table Editor**:

- `portal_sistemas`: un renglón por sistema (ya viene `contable`). Para sumar otro, por ejemplo
  `oficina`, poné su nombre, descripción y dirección.
- `portal_contratos`: un renglón por cliente y sistema: `email` (con el que entra), `sistema`
  (el código) y `empresa` (texto que ve debajo, ej. "Estudio García"). Para dar de baja, poné
  `activo` en `false`: deja de verlo al instante.

## Panel de administrador (`/admin`)

Un administrador ve **todos** los sistemas en su panel (puede entrar a cualquiera) y además el
botón **Administrar**, donde puede:

- Crear cuentas: le llega un mail con un link para elegir su contraseña.
- Dar o quitar sistemas con un tilde (quitar no borra: deja el contrato inactivo).
- Hacer o sacar administradores, desactivar o reactivar cuentas (con confirmación).
- Ver el **Registro de cambios** (quién hizo qué y cuándo; lo anota la base sola).

Los permisos los controla la base (migración `0014` del CRM contable), no el portal: un cliente
común no puede leer ni cambiar nada de esto aunque escriba la dirección a mano.

**CRM Comercio:** al tildarlo se elige un comercio que ya existe (y si la persona es dueña, administradora o empleada) o
se crea uno nuevo con nombre y colores. El portal se lo pide al CRM con un pedido firmado con `SSO_COMERCIO`
(`app/comercios.py`). El administrador tiene que ser superadministrador en el CRM Comercio, con el mismo email.
Quitar el tilde corta la entrada desde el portal; una sesión ya abierta en el CRM puede durar hasta 24 horas.

**Primer administrador:** Supabase → Table Editor → `portal_admins` → Insert row → tu email
(en minúsculas). Desde ahí, los demás admins se crean desde el panel.

**Mails:** los manda Supabase. Con el correo incluido de Supabase gratis el límite es bajo
(pocos mails por hora). Si hace falta mandar muchas invitaciones, se configura un SMTP propio en
Supabase → Authentication → Emails.

**Ingreso a cada CRM:** el portal deja pasar al admin, pero cada CRM igual pide que su email sea
del equipo de algún estudio ahí adentro.

## Publicarlo en Render (gratis)

1. Render → **New → Web Service** → este repo.
2. **Name** `puntotec-portal` · **Branch** `main` · **Root Directory** `portal` · **Runtime** Python
   · **Build** `pip install -r requirements.txt`
   · **Start** `uvicorn app.main:app --host 0.0.0.0 --port $PORT --proxy-headers --forwarded-allow-ips='*'`
   · **Health check** `/salud` · **Plan** Free.
3. **Environment** (nunca escribirlas en el código ni en el chat):

| Variable | Qué poner |
|---|---|
| `PYTHON_VERSION` | `3.12.8` |
| `SUPABASE_URL` | la misma que tiene el CRM contable |
| `SUPABASE_ANON_KEY` | la misma que tiene el CRM contable |
| `URL_PUBLICA` | la dirección que te da Render para el portal, sin barra al final |
| `SSO_CONTABLE` | una clave larga al azar. **La misma** va en el CRM contable como `PORTAL_SSO_SECRETO` |

Para generar la clave: Render → Environment → **Generate** (o `python -c "import secrets; print(secrets.token_urlsafe(48))"`).

4. En el CRM contable (Render → Environment): `PORTAL_SSO_SECRETO` = el mismo valor que
   `SSO_CONTABLE`, y `PORTAL_URL` = la dirección del portal.
5. Para Google, las invitaciones y "olvidé mi contraseña": Supabase → Authentication → URL
   Configuration → **Redirect URLs** → agregar `<URL_PUBLICA>/auth/callback`.
6. En `acceso.html` (raíz del repo) completar `PORTAL_URL`: desde ese momento "Acceso clientes"
   lleva directo al login único.

## Probar en la compu

```bash
cd portal
pip install -r requirements-dev.txt
python -m pytest -q                    # no necesita Supabase
ENTORNO=dev SUPABASE_URL=... SUPABASE_ANON_KEY=... SSO_CONTABLE=... uvicorn app.main:app --port 8001
```
