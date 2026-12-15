"""Portal de clientes de Punto Tec: un solo login y, desde ahí, a cada sistema contratado.

Pantallas:
  /                 Login (email y contraseña, o Google).
  /mis-sistemas     Solo los sistemas que contrató la persona.
  /entrar/<id>      Arma un pase de un solo uso y lleva al sistema, ya logueado.
"""
import base64
import json
from pathlib import Path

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
}


@app.middleware("http")
async def cabeceras_seguras(request: Request, call_next):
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

def _leer_cookie(request: Request) -> dict | None:
    try:
        datos = json.loads(base64.urlsafe_b64decode(request.cookies.get(COOKIE, "")))
        return datos if datos.get("at") else None
    except ValueError:
        return None


def _poner_cookie(resp, tokens: dict) -> None:
    valor = base64.urlsafe_b64encode(json.dumps(tokens).encode()).decode()
    resp.set_cookie(COOKIE, valor, httponly=True, samesite="lax", secure=config.cookie_segura(),
                    max_age=config.horas_sesion() * 3600)


def _nombre(access_token: str) -> tuple[str, str]:
    """Nombre y email para mostrar en pantalla (solo para mostrar: no decide permisos)."""
    try:
        cuerpo = access_token.split(".")[1]
        datos = json.loads(base64.urlsafe_b64decode(cuerpo + "=" * (-len(cuerpo) % 4)))
    except (IndexError, ValueError):
        return "", ""
    meta = datos.get("user_metadata") or {}
    email = datos.get("email", "")
    return (meta.get("full_name") or meta.get("name") or email.split("@")[0]), email


async def _mis_contratos(request: Request) -> tuple[list[dict] | None, dict | None]:
    """Contratos de la persona. Si el token venció lo renueva una vez.
    Devuelve (contratos, tokens nuevos si hubo que renovar). contratos None = hay que loguearse."""
    sesion = _leer_cookie(request)
    if not sesion:
        return None, None
    lista = await supabase.contratos(sesion["at"])
    if lista is not None:
        return lista, None
    nuevos = await supabase.refrescar(sesion.get("rt", ""))
    if not nuevos:
        return None, None
    lista = await supabase.contratos(nuevos["at"])
    return lista, (nuevos if lista is not None else None)


def _al_login():
    resp = RedirectResponse("/", status_code=303)
    resp.delete_cookie(COOKIE)
    return resp


# ---------------------------------------------------------------------------
# Pantallas
# ---------------------------------------------------------------------------

@app.get("/salud")
async def salud():
    return {"ok": True}


def _login(request: Request, error: str = "", email: str = "", estado: int = 200):
    url_google = ""
    if config.supabase_url():
        url_google = (f"{config.supabase_url()}/auth/v1/authorize?provider=google"
                      f"&redirect_to={config.url_publica()}/auth/callback")
    return plantillas.TemplateResponse(request, "login.html",
                                       {"error": error, "email": email, "url_google": url_google},
                                       status_code=estado)


@app.get("/", response_class=HTMLResponse)
async def inicio(request: Request):
    if _leer_cookie(request):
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
    _poner_cookie(resp, tokens)
    return resp


@app.get("/auth/callback", response_class=HTMLResponse)
async def auth_callback(request: Request):
    # Google vuelve con los tokens después del "#", que no llega al servidor:
    # esta página los lee con JavaScript y los manda por POST a /auth/sesion.
    return plantillas.TemplateResponse(request, "callback.html", {})


@app.post("/auth/sesion")
async def auth_sesion(access_token: str = Form(""), refresh_token: str = Form("")):
    if not access_token or not await supabase.usuario(access_token):   # Supabase verifica el token
        return _al_login()
    resp = RedirectResponse("/mis-sistemas", status_code=303)
    _poner_cookie(resp, {"at": access_token, "rt": refresh_token})
    return resp


@app.get("/mis-sistemas", response_class=HTMLResponse)
async def mis_sistemas(request: Request, aviso: str = ""):
    lista, nuevos = await _mis_contratos(request)
    if lista is None:
        return _al_login()
    sesion = nuevos or _leer_cookie(request)
    nombre, email = _nombre(sesion["at"])
    resp = plantillas.TemplateResponse(request, "sistemas.html", {
        "contratos": lista, "nombre": nombre, "email": email, "aviso": AVISOS.get(aviso, ""),
    })
    if nuevos:
        _poner_cookie(resp, nuevos)
    return resp


@app.post("/entrar/{contrato_id}")
async def entrar(request: Request, contrato_id: str):
    """Vuelve a consultar en Supabase que el contrato sea de esta persona y esté activo
    (no confía en lo que mande el navegador), arma el pase y lleva al sistema."""
    lista, nuevos = await _mis_contratos(request)
    if lista is None:
        return _al_login()
    contrato = next((c for c in lista if c["id"] == contrato_id), None)
    if not contrato:
        return RedirectResponse("/mis-sistemas?aviso=no-encontrado", status_code=303)
    sistema = contrato["portal_sistemas"]
    secreto = config.secreto_de(sistema["codigo"])
    if not secreto:
        return RedirectResponse("/mis-sistemas?aviso=no-habilitado", status_code=303)
    # El email sale del contrato, que Supabase solo devuelve si es igual al de la persona logueada.
    pase = crear_pase(contrato["email"], sistema["codigo"], secreto)
    resp = RedirectResponse(f"{sistema['url'].rstrip('/')}/acceso-portal?t={pase}", status_code=303)
    if nuevos:
        _poner_cookie(resp, nuevos)
    return resp


@app.post("/salir")
async def salir():
    return _al_login()
