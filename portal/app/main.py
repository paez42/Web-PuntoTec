"""Portal de clientes de Punto Tec: un solo login y, desde ahí, a cada sistema contratado.

Pantallas:
  /                 Login (email y contraseña, o Google).
  /mis-sistemas     Solo los sistemas que contrató la persona (el admin ve todos).
  /entrar/<id>      Arma un pase de un solo uso y lleva al sistema, ya logueado.
  /elegir-clave     Elegir o cambiar la contraseña (después de una invitación por mail).
  /admin            Panel de administrador (ver app/admin.py).
"""
import base64
import json
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app import config, supabase
from app.pase import crear_pase

AQUI = Path(__file__).parent
COOKIE = "pt_sesion"

app = FastAPI(title="Portal Punto Tec", docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=AQUI / "static"), name="static")
plantillas = Jinja2Templates(directory=AQUI / "templates")

AVISOS = {
    "no-habilitado": "Ese sistema todavía no está listo para entrar desde acá. Escribinos y lo activamos.",
    "no-encontrado": "No encontramos ese sistema en tu cuenta.",
    "clave-ok": "Listo, tu contraseña quedó guardada.",
}


@app.middleware("http")
async def cabeceras_seguras(request: Request, call_next):
    # Los formularios solo se aceptan si vienen de este mismo portal (contra CSRF).
    # Se compara solo el dominio (Render puede pasar el pedido por http adentro de su red).
    origen = request.headers.get("origin")
    if request.method == "POST" and origen and origen != "null":
        dominio = urlsplit(origen).netloc.lower()
        propios = {request.headers.get("host", "").lower(), urlsplit(config.url_publica()).netloc.lower()}
        if dominio not in propios:
            return HTMLResponse("Pedido rechazado.", status_code=403)
    resp = await call_next(request)
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ---------------------------------------------------------------------------
# Sesión: la cookie guarda los tokens de Supabase (httponly: el navegador no los deja leer
# por JavaScript). Los permisos los decide Supabase con ese token, no la cookie.
# ---------------------------------------------------------------------------

def leer_cookie(request: Request) -> dict | None:
    try:
        datos = json.loads(base64.urlsafe_b64decode(request.cookies.get(COOKIE, "")))
        return datos if datos.get("at") else None
    except ValueError:
        return None


def poner_cookie(resp, tokens: dict) -> None:
    valor = base64.urlsafe_b64encode(json.dumps(tokens).encode()).decode()
    resp.set_cookie(COOKIE, valor, httponly=True, samesite="lax", secure=config.cookie_segura(),
                    max_age=config.horas_sesion() * 3600)


def datos_token(access_token: str) -> tuple[str, str]:
    """Nombre y email del token, para mostrar y para filtrar. NO decide permisos:
    eso lo hace Supabase al validar el token en cada consulta."""
    try:
        cuerpo = access_token.split(".")[1]
        datos = json.loads(base64.urlsafe_b64decode(cuerpo + "=" * (-len(cuerpo) % 4)))
    except (IndexError, ValueError):
        return "", ""
    meta = datos.get("user_metadata") or {}
    email = (datos.get("email") or "").lower()
    return (meta.get("full_name") or meta.get("name") or "").strip(), email


async def con_sesion(request: Request, accion):
    """Corre accion(token). Si el token venció, lo renueva una vez y reintenta.
    Devuelve (resultado, token usado, tokens nuevos o None). resultado None = hay que loguearse."""
    sesion = leer_cookie(request)
    if not sesion:
        return None, "", None
    try:
        r = await accion(sesion["at"])
        if r is not None:
            return r, sesion["at"], None
    except supabase.SinSesion:
        pass
    nuevos = await supabase.refrescar(sesion.get("rt", ""))
    if not nuevos:
        return None, "", None
    try:
        r = await accion(nuevos["at"])
    except supabase.SinSesion:
        return None, "", None
    return r, nuevos["at"], (nuevos if r is not None else None)


async def _mis_sistemas(at: str) -> list[dict] | None:
    """Contratos propios y, si es administrador, además todos los sistemas activos."""
    _, email = datos_token(at)
    lista = await supabase.contratos(at, email)
    if lista is None or not await supabase.es_admin(at):
        return lista
    propios = {c["sistema"] for c in lista}
    for s in await supabase.rest("GET", "portal_sistemas", at, params={"activo": "eq.true", "order": "nombre"}) or []:
        if s["codigo"] not in propios:
            lista.append({"id": f"admin-{s['codigo']}", "email": email, "empresa": "Acceso de administrador",
                          "sistema": s["codigo"], "portal_sistemas": s})
    return lista


def al_login():
    resp = RedirectResponse("/", status_code=303)
    resp.delete_cookie(COOKIE)
    return resp


# ---------------------------------------------------------------------------
# Pantallas
# ---------------------------------------------------------------------------

@app.get("/salud")
async def salud():
    return {"ok": True}


def _login(request: Request, error: str = "", email: str = "", estado: int = 200, aviso: str = ""):
    url_google = ""
    if config.supabase_url():
        url_google = (f"{config.supabase_url()}/auth/v1/authorize?provider=google"
                      f"&redirect_to={config.url_publica()}/auth/callback")
    return plantillas.TemplateResponse(request, "login.html",
                                       {"error": error, "email": email, "url_google": url_google, "aviso": aviso},
                                       status_code=estado)


@app.get("/", response_class=HTMLResponse)
async def inicio(request: Request):
    if leer_cookie(request):
        return RedirectResponse("/mis-sistemas", status_code=303)
    return _login(request)


@app.post("/login")
async def login(request: Request, email: str = Form(""), password: str = Form("")):
    email = email.strip()
    try:
        tokens = await supabase.entrar(email, password)
    except supabase.ErrorIngreso as e:
        return _login(request, str(e), email, 503)
    if not tokens:
        return _login(request, "El email o la contraseña no coinciden.", email, 401)
    resp = RedirectResponse("/mis-sistemas", status_code=303)
    poner_cookie(resp, tokens)
    return resp


@app.post("/recuperar")
async def recuperar(request: Request, email: str = Form("")):
    if email.strip():
        await supabase.recuperar(email.strip())
    # Siempre el mismo mensaje: no se revela si el email tiene cuenta o no.
    return _login(request, aviso="Si ese email tiene cuenta, te mandamos un link para elegir una contraseña nueva.",
                  email=email.strip())


@app.get("/auth/callback", response_class=HTMLResponse)
async def auth_callback(request: Request):
    # Google y los links por mail vuelven con los tokens después del "#", que no llega al
    # servidor: esta página los lee con JavaScript y los manda por POST a /auth/sesion.
    return plantillas.TemplateResponse(request, "callback.html", {})


@app.post("/auth/sesion")
async def auth_sesion(access_token: str = Form(""), refresh_token: str = Form(""), tipo: str = Form("")):
    if not access_token or not await supabase.usuario(access_token):   # Supabase verifica el token
        return al_login()
    # Si vino de una invitación o de "olvidé mi contraseña", que elija su contraseña.
    destino = "/elegir-clave" if tipo in ("invite", "recovery", "magiclink", "signup") else "/mis-sistemas"
    resp = RedirectResponse(destino, status_code=303)
    poner_cookie(resp, {"at": access_token, "rt": refresh_token})
    return resp


@app.get("/mis-sistemas", response_class=HTMLResponse)
async def mis_sistemas(request: Request, aviso: str = ""):
    lista, at, nuevos = await con_sesion(request, _mis_sistemas)
    if lista is None:
        return al_login()
    nombre, email = datos_token(at)
    if not nombre:                      # si no lo eligió todavía, el que cargó el admin al crear la cuenta
        try:
            fila = await supabase.rest("GET", "portal_cuentas", at, params={"email": f"eq.{email}", "select": "nombre"})
            nombre = (fila[0]["nombre"] if fila else "").strip()
        except (supabase.Rechazado, supabase.SinSesion):
            nombre = ""
    resp = plantillas.TemplateResponse(request, "sistemas.html", {
        "contratos": lista, "nombre": nombre.split(" ")[0] if nombre else "", "pedir_nombre": not nombre,
        "email": email, "aviso": AVISOS.get(aviso, ""),
        "es_admin": any(c["id"].startswith("admin-") for c in lista) or await supabase.es_admin(at),
    })
    if nuevos:
        poner_cookie(resp, nuevos)
    return resp


@app.post("/entrar/{contrato_id}")
async def entrar(request: Request, contrato_id: str):
    """Vuelve a consultar en Supabase que el contrato sea de esta persona y esté activo
    (no confía en lo que mande el navegador), arma el pase y lleva al sistema."""
    lista, at, nuevos = await con_sesion(request, _mis_sistemas)
    if lista is None:
        return al_login()
    contrato = next((c for c in lista if c["id"] == contrato_id), None)
    if not contrato:
        return RedirectResponse("/mis-sistemas?aviso=no-encontrado", status_code=303)
    email = contrato["email"]
    if contrato_id.startswith("admin-"):
        # Acceso de administrador: el email sale de Supabase, verificado.
        u = await supabase.usuario(at)
        if not u or not u.get("email"):
            return al_login()
        email = u["email"]
    sistema = contrato["portal_sistemas"]
    secreto = config.secreto_de(sistema["codigo"])
    if not secreto:
        return RedirectResponse("/mis-sistemas?aviso=no-habilitado", status_code=303)
    pase = crear_pase(email, sistema["codigo"], secreto)
    resp = RedirectResponse(f"{sistema['url'].rstrip('/')}/acceso-portal?t={pase}", status_code=303)
    if nuevos:
        poner_cookie(resp, nuevos)
    return resp


@app.post("/mi-nombre")
async def mi_nombre(request: Request, nombre: str = Form("")):
    """La persona elige cómo saludarla. Se guarda en su cuenta de Supabase (no hace falta tabla)."""
    sesion = leer_cookie(request)
    if not sesion:
        return al_login()
    nombre = " ".join(nombre.split())[:60]
    if not nombre:
        return RedirectResponse("/mis-sistemas", status_code=303)
    if not await supabase.guardar_nombre(sesion["at"], nombre):
        return RedirectResponse("/mis-sistemas", status_code=303)
    resp = RedirectResponse("/mis-sistemas", status_code=303)
    # El token nuevo ya trae el nombre.
    nuevos = await supabase.refrescar(sesion.get("rt", ""))
    if nuevos:
        poner_cookie(resp, nuevos)
    return resp


@app.get("/elegir-clave", response_class=HTMLResponse)
async def elegir_clave(request: Request):
    if not leer_cookie(request):
        return al_login()
    return plantillas.TemplateResponse(request, "elegir_clave.html", {"error": ""})


@app.post("/elegir-clave")
async def guardar_clave(request: Request, password: str = Form(""), repetir: str = Form("")):
    sesion = leer_cookie(request)
    if not sesion:
        return al_login()
    error = ""
    if len(password) < 8:
        error = "La contraseña tiene que tener al menos 8 caracteres."
    elif password != repetir:
        error = "Las dos contraseñas no coinciden."
    elif not await supabase.cambiar_clave(sesion["at"], password):
        error = "No se pudo guardar. Volvé a entrar desde el link del mail y probá de nuevo."
    if error:
        return plantillas.TemplateResponse(request, "elegir_clave.html", {"error": error}, status_code=400)
    return RedirectResponse("/mis-sistemas?aviso=clave-ok", status_code=303)


@app.post("/salir")
async def salir():
    return al_login()


@app.get("/salir")
async def salir_desde_sistema():
    """Cada CRM manda acá al tocar "Salir": se cierra también la sesión del portal."""
    return al_login()


from app import admin  # noqa: E402  (registra las pantallas del panel de administrador)
app.include_router(admin.router)
