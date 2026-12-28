"""Panel de administrador del portal: cuentas, sistemas de cada cuenta y registro de cambios.

Seguridad: todo se hace con el token de quien está logueado. La base (RLS, migración 0014
del CRM contable) solo deja leer y cambiar estas tablas a un administrador. Además, cada
pantalla chequea portal_es_admin() antes de mostrar nada. Nada se borra: dar de baja es
poner activo/activa en false, y siempre se puede revertir.
"""
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app import comercios, supabase
from app.main import al_login, con_sesion, datos_token, plantillas, poner_cookie

router = APIRouter(prefix="/admin")
ARGENTINA = timezone(timedelta(hours=-3))
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


async def _solo_admin(at: str):
    """Devuelve True si es admin, False si no. SinSesion si el token venció."""
    return await supabase.es_admin(at)


async def _datos(at: str) -> dict:
    cuentas = await supabase.rest("GET", "portal_cuentas", at, params={"order": "creado.desc"}) or []
    contratos = await supabase.rest("GET", "portal_contratos", at,
                                    params={"select": "email,sistema,empresa,activo"}) or []
    admins = await supabase.rest("GET", "portal_admins", at, params={"activo": "eq.true"}) or []
    sistemas = await supabase.rest("GET", "portal_sistemas", at, params={"order": "nombre"}) or []
    es_admin = {a["email"] for a in admins}
    por_cuenta: dict[str, dict] = {}
    for c in contratos:
        if c["activo"]:
            por_cuenta.setdefault(c["email"].lower(), {})[c["sistema"]] = c["empresa"]
    for c in cuentas:
        c["sistemas"] = por_cuenta.get(c["email"], {})
        c["admin"] = c["email"] in es_admin
    return {"cuentas": cuentas, "sistemas": sistemas}


def _hora_argentina(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso).astimezone(ARGENTINA).strftime("%d/%m/%Y %H:%M")
    except ValueError:
        return iso


def _ir(mensaje: str = "", error: str = "", editar: str = "", nueva: bool = False) -> RedirectResponse:
    q = ["nueva=1"] if nueva else []
    if mensaje:
        q.append(f"ok={quote(mensaje)}")
    if error:
        q.append(f"error={quote(error)}")
    if editar:
        q.append(f"editar={quote(editar)}")
    return RedirectResponse("/admin" + ("?" + "&".join(q) if q else ""), status_code=303)


async def _accion(request: Request, hacer):
    """Corre un cambio del panel solo si la persona es admin. hacer(at) devuelve la respuesta."""
    async def correr(at):
        if not await _solo_admin(at):
            return False
        return await hacer(at)
    try:
        r, _, nuevos = await con_sesion(request, correr)
    except supabase.Rechazado as e:
        return _ir(error=str(e))
    if r is None:
        return al_login()
    if r is False:
        return RedirectResponse("/mis-sistemas", status_code=303)
    if nuevos:
        poner_cookie(r, nuevos)
    return r


@router.get("", response_class=HTMLResponse)
async def panel(request: Request, tab: str = "cuentas", editar: str = "", nueva: str = "", q: str = "",
                ok: str = "", error: str = ""):
    async def ver(at):
        if not await _solo_admin(at):
            return False
        datos = await _datos(at)
        if tab == "registro":
            datos["registro"] = await supabase.rest("GET", "portal_registro", at,
                                                    params={"order": "id.desc", "limit": "300"}) or []
            for r in datos["registro"]:
                r["hora"] = _hora_argentina(r.get("cuando", ""))
        elif nueva or editar:
            datos["comercio"] = await _comercios(at, datos["sistemas"], editar)
        return datos
    datos, at, nuevos = await con_sesion(request, ver)
    if datos is None:
        return al_login()
    if datos is False:                       # no es admin: vuelve a su panel, sin pistas
        return RedirectResponse("/mis-sistemas", status_code=303)
    busca = q.strip().lower()
    cuentas = [c for c in datos["cuentas"] if busca in (c["nombre"] + " " + c["email"]).lower()]
    _, yo = datos_token(at)
    resp = plantillas.TemplateResponse(request, "admin.html", {
        "tab": tab, "cuentas": cuentas, "total": len(datos["cuentas"]), "sistemas": datos["sistemas"],
        "registro": datos.get("registro", []), "q": q, "ok": ok, "error": error, "yo": yo,
        "nueva": bool(nueva), "comercio": datos.get("comercio"), "roles": comercios.ROLES, "editando": next((c for c in datos["cuentas"] if c["email"] == editar), None),
    })
    if nuevos:
        poner_cookie(resp, nuevos)
    return resp


async def _comercios(at: str, sistemas: list[dict], email: str) -> dict | None:
    """Los comercios del CRM Comercio para elegir, y en cuáles está esa persona. None = ese sistema no está en la lista."""
    sistema = next((s for s in sistemas if s["codigo"] == comercios.SISTEMA and s["activo"]), None)
    if not sistema:
        return None
    try:
        return await comercios.pedir(sistema["url"], datos_token(at)[1], "comercios", email=email)
    except comercios.ErrorComercio as e:
        return {"error": str(e)}


async def _guardar_comercio(at: str, email: str, form, obligatorio: bool = False) -> tuple[str, str]:
    """Crea o asigna el comercio elegido. Devuelve (nombre para el contrato, qué se hizo); vacíos si no se eligió nada."""
    if form.get(f"sis_{comercios.SISTEMA}") != "1":
        return "", ""
    elegido = comercios.lo_elegido(form)
    if not elegido:
        if obligatorio:
            raise comercios.ErrorComercio("Elegí a qué comercio entra, o creá uno nuevo.")
        return "", ""
    s = await supabase.rest("GET", "portal_sistemas", at, params={"codigo": f"eq.{comercios.SISTEMA}"}) or []
    if not s:
        raise comercios.ErrorComercio("El CRM Comercio no está en la lista de sistemas.")
    _, yo = datos_token(at)
    r = await comercios.pedir(s[0]["url"], yo, "guardar", email=email, **elegido)
    nombre = r["comercio"]["nombre"]
    que = f"Creó el comercio {nombre}, con {email} de dueño" if "nuevo" in elegido else f"Puso a {email} como {r['rol']} de {nombre}"
    await supabase.rest("POST", "portal_registro", at, json={"quien": yo, "accion": que})
    return " · ".join(c["nombre"] for c in r["comercios"] if c["rol"])[:120], que


async def _guardar_sistemas(at: str, email: str, form, comercio: str = "") -> None:
    """Deja a la cuenta exactamente con los sistemas tildados (sin borrar: activa/desactiva)."""
    actuales = await supabase.rest("GET", "portal_contratos", at,
                                   params={"email": f"eq.{email}", "select": "sistema,empresa,activo"}) or []
    tiene = {c["sistema"]: c["empresa"] for c in actuales}
    activos = {c["sistema"] for c in actuales if c["activo"]}
    sistemas = await supabase.rest("GET", "portal_sistemas", at, params={"select": "codigo"}) or []
    for s in (x["codigo"] for x in sistemas):
        marcado = form.get(f"sis_{s}") == "1"
        empresa = (form.get(f"emp_{s}") or "").strip()[:120]
        if s == comercios.SISTEMA:                         # el nombre sale del CRM, no se escribe a mano
            empresa = comercio or tiene.get(s, "")
        filtro = {"email": f"eq.{email}", "sistema": f"eq.{s}"}
        if marcado and s in tiene:
            await supabase.rest("PATCH", "portal_contratos", at, params=filtro, json={"activo": True, "empresa": empresa})
        elif marcado:
            await supabase.rest("POST", "portal_contratos", at, json={"email": email, "sistema": s, "empresa": empresa})
        elif s in activos:
            await supabase.rest("PATCH", "portal_contratos", at, params=filtro, json={"activo": False})


async def _poner_admin(at: str, email: str, quiere: bool) -> None:
    filas = await supabase.rest("GET", "portal_admins", at, params={"email": f"eq.{email}"}) or []
    if quiere and not filas:
        await supabase.rest("POST", "portal_admins", at, json={"email": email})
    elif filas and filas[0]["activo"] != quiere:
        await supabase.rest("PATCH", "portal_admins", at, params={"email": f"eq.{email}"}, json={"activo": quiere})


@router.post("/cuentas")
async def crear_cuenta(request: Request):
    form = await request.form()
    email = (form.get("email") or "").strip().lower()
    nombre = (form.get("nombre") or "").strip()[:120]
    if not EMAIL.match(email):
        return _ir(error="Ese email no parece válido.", nueva=True)

    async def hacer(at):
        existe = await supabase.rest("GET", "portal_cuentas", at, params={"email": f"eq.{email}"})
        if existe:
            return _ir(error="Esa cuenta ya existe: buscala en la lista y tocá Editar.")
        try:                                               # primero el comercio: si algo está mal, no se crea nada
            comercio, _ = await _guardar_comercio(at, email, form, obligatorio=True)
        except comercios.ErrorComercio as e:
            return _ir(error=str(e), nueva=True)
        await supabase.rest("POST", "portal_cuentas", at, json={"email": email, "nombre": nombre})
        await _guardar_sistemas(at, email, form, comercio)
        if form.get("admin") == "1":
            await _poner_admin(at, email, True)
        _, yo = datos_token(at)
        if await supabase.mandar_link(email, nombre):
            await supabase.rest("POST", "portal_registro", at,
                                json={"quien": yo, "accion": f"Le mandó la invitación por mail a {email}"})
            return _ir(f"Cuenta creada. Le mandamos a {email} un mail para que elija su contraseña.")
        return _ir(error=f"La cuenta quedó creada, pero no se pudo mandar el mail. Probá con 'Reenviar invitación'.",
                   editar=email)
    return await _accion(request, hacer)


@router.post("/cuentas/{email}")
async def guardar_cuenta(request: Request, email: str):
    form = await request.form()
    email = email.lower()

    async def hacer(at):
        _, yo = datos_token(at)
        nombre = (form.get("nombre") or "").strip()[:120]
        try:
            comercio, que = await _guardar_comercio(at, email, form)
        except comercios.ErrorComercio as e:
            return _ir(error=str(e), editar=email)
        await supabase.rest("PATCH", "portal_cuentas", at, params={"email": f"eq.{email}"}, json={"nombre": nombre})
        await _guardar_sistemas(at, email, form, comercio)
        if email != yo:                                    # nadie se saca a sí mismo de admin
            await _poner_admin(at, email, form.get("admin") == "1")
        return _ir(f"Cambios guardados. {que}." if que else "Cambios guardados.")
    return await _accion(request, hacer)


@router.post("/cuentas/{email}/estado")
async def cambiar_estado(request: Request, email: str, activa: str = Form(""), confirmo: str = Form("")):
    email = email.lower()

    async def hacer(at):
        _, yo = datos_token(at)
        if activa != "1" and email == yo:
            return _ir(error="No podés desactivar tu propia cuenta.", editar=email)
        if activa != "1" and confirmo != "si":
            return _ir(error="Para desactivar, confirmá tildando la casilla.", editar=email)
        await supabase.rest("PATCH", "portal_cuentas", at, params={"email": f"eq.{email}"},
                            json={"activa": activa == "1"})
        return _ir("Cuenta reactivada." if activa == "1" else "Cuenta desactivada. Se puede reactivar cuando quieras.")
    return await _accion(request, hacer)


@router.post("/cuentas/{email}/invitar")
async def reenviar(request: Request, email: str):
    email = email.lower()

    async def hacer(at):
        _, yo = datos_token(at)
        if not await supabase.mandar_link(email):
            return _ir(error="No se pudo mandar el mail. Supabase limita los mails por hora: probá en un rato.",
                       editar=email)
        await supabase.rest("POST", "portal_registro", at,
                            json={"quien": yo, "accion": f"Le reenvió la invitación a {email}"})
        return _ir(f"Invitación reenviada a {email}.")
    return await _accion(request, hacer)
