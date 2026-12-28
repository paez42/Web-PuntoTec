"""Alta de comercios y accesos en el CRM Comercio desde el panel. El CRM se reemplaza por uno falso."""
import json
from urllib.parse import unquote

import httpx
import pytest

from app import comercios
from app.pase import _b64
from tests.test_admin import base, como  # noqa: F401

pytestmark = pytest.mark.asyncio
PALETAS = [["Naranja", "#f7941d", "#1b2a4a"], ["Verde", "#15803d", "#16302a"]]


@pytest.fixture
def crm(base, monkeypatch):  # noqa: F811
    import base64
    import hashlib
    import hmac
    base.t["portal_sistemas"].append({"codigo": "comercio", "nombre": "CRM Comercio", "descripcion": "",
                                      "url": "https://com.test", "activo": True})
    monkeypatch.setenv("SSO_COMERCIO", "clave-comercio")
    estado = {"pedidos": [], "error": None, "caido": False,
              "comercios": [{"id": "t1", "nombre": "Todo Oficina", "activa": True, "rol": ""}]}

    def manejar(req: httpx.Request):
        if estado["caido"]:
            raise httpx.ConnectError("caído")
        assert str(req.url) == "https://com.test/api/portal"
        cuerpo, firma = req.content.decode().split(".")
        assert firma == _b64(hmac.new(b"clave-comercio", cuerpo.encode(), hashlib.sha256).digest())
        p = json.loads(base64.urlsafe_b64decode(cuerpo + "=="))
        assert p["aud"] == "comercio:admin" and p["quien"] == "maxi@pt.test" and p["jti"]
        estado["pedidos"].append(p)
        if p["accion"] == "comercios":
            return httpx.Response(200, json={"comercios": estado["comercios"], "paletas": PALETAS})
        if estado["error"]:
            return httpx.Response(422, json={"error": estado["error"]})
        c = ({"id": "n1", "nombre": p["nuevo"]["nombre"], "activa": True, "rol": "dueno"} if p.get("nuevo")
             else {**estado["comercios"][0], "rol": p["rol"]})
        return httpx.Response(200, json={"comercio": c, "comercios": [c], "rol": "dueño" if p.get("nuevo") else "empleado"})

    orig = httpx.AsyncClient
    monkeypatch.setattr(comercios.httpx, "AsyncClient", lambda **kw: orig(
        **({"transport": httpx.MockTransport(manejar)} | kw)))
    return estado


def _contrato(b, email):
    return next((c for c in b.t["portal_contratos"] if c["email"] == email and c["sistema"] == "comercio"), None)


async def test_crear_comercio_nuevo_con_su_dueno(base, crm):  # noqa: F811
    async with como("maxi@pt.test") as http:
        r = await http.get("/admin?nueva=1")
        assert "Crear un comercio nuevo" in r.text and "Todo Oficina" in r.text and "#15803d" in r.text
        r = await http.post("/admin/cuentas", data={
            "email": "Ana@kiosco.test", "nombre": "Ana", "sis_comercio": "1", "com_cual": "nuevo", "com_nombre": " Kiosco  Ana ",
            "com_c1": "#15803d", "com_c2": "#16302a", "com_rol": "operador"})
        assert "ok=" in r.headers["location"] and base.mails == ["ana@kiosco.test"]
    p = crm["pedidos"][-1]
    assert p["email"] == "ana@kiosco.test" and p["rol"] == "dueno"
    assert p["nuevo"] == {"nombre": "Kiosco Ana", "color_primario": "#15803d", "color_secundario": "#16302a"}
    assert _contrato(base, "ana@kiosco.test")["empresa"] == "Kiosco Ana"
    assert any("Creó el comercio Kiosco Ana" in f["accion"] for f in base.t["portal_registro"])


async def test_si_el_crm_rechaza_no_se_crea_la_cuenta(base, crm):  # noqa: F811
    crm["error"] = "Ya hay una empresa con ese nombre."
    datos = {"email": "ana@kiosco.test", "nombre": "Ana", "sis_comercio": "1", "com_cual": "nuevo", "com_nombre": "Kiosco"}
    async with como("maxi@pt.test") as http:
        r = await http.post("/admin/cuentas", data=datos)
        assert "Ya hay una empresa" in unquote(r.headers["location"]) and "nueva=1" in r.headers["location"]
        r = await http.post("/admin/cuentas", data={**datos, "com_cual": ""})
        assert "Elegí a qué comercio" in unquote(r.headers["location"])
        crm["caido"] = True
        r = await http.post("/admin/cuentas", data=datos)
        assert "no contestó" in unquote(r.headers["location"])
    assert not base.mails and not any(c["email"] == "ana@kiosco.test" for c in base.t["portal_cuentas"])


async def test_sumar_a_un_comercio_y_guardar_sin_tocarlo(base, crm):  # noqa: F811
    url = "/admin/cuentas/laura%40estudio.test"
    async with como("maxi@pt.test") as http:
        await http.post(url, data={"nombre": "Laura", "sis_contable": "1", "emp_contable": "Estudio García",
                                   "sis_comercio": "1", "com_cual": "t1", "com_rol": "operador"})
        assert _contrato(base, "laura@estudio.test")["empresa"] == "Todo Oficina"
        antes = len(crm["pedidos"])
        await http.post(url, data={"nombre": "Laura G", "sis_comercio": "1", "com_cual": ""})
        assert len(crm["pedidos"]) == antes and _contrato(base, "laura@estudio.test")["empresa"] == "Todo Oficina"
        await http.post(url, data={"nombre": "Laura G"})
        assert _contrato(base, "laura@estudio.test")["activo"] is False


async def test_con_el_crm_caido_el_panel_anda_igual(base, crm):  # noqa: F811
    crm["caido"] = True
    async with como("maxi@pt.test") as http:
        r = await http.get("/admin?editar=laura%40estudio.test")
        assert r.status_code == 200 and "no contestó" in r.text
        r = await http.post("/admin/cuentas/laura%40estudio.test", data={"nombre": "Laura", "sis_contable": "1"})
        assert "ok=" in r.headers["location"]


async def test_un_cliente_no_llega_al_crm(base, crm):  # noqa: F811
    async with como("laura@estudio.test") as http:
        await http.get("/admin?nueva=1")
        await http.post("/admin/cuentas", data={"email": "a@a.test", "sis_comercio": "1", "com_cual": "nuevo", "com_nombre": "X"})
    assert not crm["pedidos"]
