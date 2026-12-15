"""Panel de administrador. Supabase se reemplaza por una base falsa en memoria que imita
las reglas RLS de la migración 0014 (solo un admin puede leer y cambiar)."""
import base64
import contextlib
import json

import httpx
import pytest

from app import main, supabase

pytestmark = pytest.mark.asyncio


def token(email):
    cuerpo = base64.urlsafe_b64encode(json.dumps({"email": email}).encode()).decode().rstrip("=")
    return f"x.{cuerpo}.y"


ADMIN, CLIENTE = token("maxi@pt.test"), token("laura@estudio.test")


class BaseFalsa:
    def __init__(self):
        self.t = {
            "portal_sistemas": [{"codigo": "contable", "nombre": "CRM Contadores", "descripcion": "", "url": "https://crm.test", "activo": True},
                                {"codigo": "oficina", "nombre": "CRM Oficina", "descripcion": "", "url": "https://of.test", "activo": True}],
            "portal_cuentas": [{"email": "maxi@pt.test", "nombre": "Maxi", "activa": True, "creado": "2"},
                               {"email": "laura@estudio.test", "nombre": "Laura", "activa": True, "creado": "1"}],
            "portal_contratos": [{"id": "c1", "email": "laura@estudio.test", "sistema": "contable", "empresa": "Estudio García", "activo": True}],
            "portal_admins": [{"email": "maxi@pt.test", "activo": True}],
            "portal_registro": [],
        }
        self.mails = []

    def admin(self, at):
        return at == ADMIN

    async def rest(self, metodo, tabla, at, params=None, json=None):
        if at not in (ADMIN, CLIENTE):
            raise supabase.SinSesion()
        if tabla == "rpc/portal_es_admin":
            return self.admin(at)
        if tabla != "portal_sistemas" and not self.admin(at):
            if metodo != "GET":
                raise supabase.Rechazado("La base no permitió el cambio.")
            return []
        filas = self.t[tabla]
        filtro = {k: v[3:] for k, v in (params or {}).items() if isinstance(v, str) and v.startswith("eq.")}
        def pasa(f):
            return all(str(f.get(k)).lower() == v.lower() for k, v in filtro.items())
        if metodo == "GET":
            return [dict(f) for f in filas if pasa(f)]
        if metodo == "POST":
            if tabla == "portal_cuentas" and any(f["email"] == json["email"] for f in filas):
                raise supabase.Rechazado("Ese dato ya existe.")
            fila = {"activo": True, "activa": True, "creado": "9", "cuando": "2026-12-15T13:00:00+00:00", **json}
            filas.append(fila)
            if tabla == "portal_contratos":
                self.t["portal_registro"].append({"cuando": "2026-12-15T13:00:00+00:00", "quien": "maxi@pt.test", "accion": f"Le dio {json['sistema']} a {json['email']}"})
            return [fila]
        if metodo == "PATCH":
            for f in filas:
                if pasa(f):
                    if tabla == "portal_admins" and f["email"] == "maxi@pt.test":
                        continue                  # RLS: no se saca a sí mismo
                    f.update(json)
            return []


@pytest.fixture
def base(monkeypatch):
    b = BaseFalsa()
    monkeypatch.setenv("ENTORNO", "dev")
    monkeypatch.setenv("SUPABASE_URL", "https://sb.test")
    monkeypatch.setenv("SSO_CONTABLE", "clave-contable")
    monkeypatch.setenv("SSO_OFICINA", "clave-oficina")

    async def entrar(email, password):
        return {"at": token(email), "rt": ""}

    async def contratos(at, email=""):
        if at not in (ADMIN, CLIENTE):
            return None
        return [dict(c, portal_sistemas=next(s for s in b.t["portal_sistemas"] if s["codigo"] == c["sistema"]))
                for c in b.t["portal_contratos"] if c["activo"] and c["email"] == email]

    async def mandar_link(email, nombre=""):
        b.mails.append(email)
        return True

    async def usuario(at):
        return {"email": "maxi@pt.test"} if at == ADMIN else ({"email": "laura@estudio.test"} if at == CLIENTE else None)

    async def es_admin(at):
        return at == ADMIN

    monkeypatch.setattr(supabase, "rest", b.rest)
    monkeypatch.setattr(supabase, "entrar", entrar)
    monkeypatch.setattr(supabase, "contratos", contratos)
    monkeypatch.setattr(supabase, "mandar_link", mandar_link)
    monkeypatch.setattr(supabase, "usuario", usuario)
    monkeypatch.setattr(supabase, "es_admin", es_admin)
    return b


@contextlib.asynccontextmanager
async def como(email):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as http:
        await http.post("/login", data={"email": email, "password": "x"})
        yield http


async def test_cliente_no_ve_ni_entra_al_panel(base):
    async with como("laura@estudio.test") as http:
        r = await http.get("/mis-sistemas")
        assert "Administrar" not in r.text and "CRM Oficina" not in r.text
        assert (await http.get("/admin")).headers["location"] == "/mis-sistemas"
        r = await http.post("/admin/cuentas", data={"email": "yo@x.test", "nombre": "Yo", "sis_oficina": "1"})
        assert r.headers["location"] == "/mis-sistemas"
        assert not any(c["email"] == "yo@x.test" for c in base.t["portal_cuentas"]) and not base.mails


async def test_admin_ve_todos_los_sistemas_y_entra(base):
    async with como("maxi@pt.test") as http:
        r = await http.get("/mis-sistemas")
        assert "Administrar" in r.text and "CRM Contadores" in r.text and "CRM Oficina" in r.text
        r = await http.post("/entrar/admin-oficina")
        assert r.headers["location"].startswith("https://of.test/acceso-portal?t=")


async def test_admin_crea_cuenta_con_sistemas_y_manda_invitacion(base):
    async with como("maxi@pt.test") as http:
        r = await http.get("/admin")
        assert r.status_code == 200 and "laura@estudio.test" in r.text
        r = await http.post("/admin/cuentas", data={"email": "Carla@Mendez.test", "nombre": "Carla",
                                                     "sis_contable": "1", "emp_contable": "Estudio Méndez"})
        assert "Cuenta+creada" in r.headers["location"] or "Cuenta%20creada" in r.headers["location"]
        assert base.mails == ["carla@mendez.test"]
        assert {"email": "carla@mendez.test", "sistema": "contable", "empresa": "Estudio Méndez"}.items() <= base.t["portal_contratos"][-1].items()
        # Repetida: no la crea de nuevo.
        r = await http.post("/admin/cuentas", data={"email": "carla@mendez.test", "nombre": "Carla"})
        assert "error=" in r.headers["location"]


async def test_admin_da_y_quita_sistemas_sin_borrar(base):
    async with como("maxi@pt.test") as http:
        await http.post("/admin/cuentas/laura%40estudio.test", data={"nombre": "Laura", "sis_oficina": "1", "emp_oficina": "Librería"})
        laura = {c["sistema"]: c["activo"] for c in base.t["portal_contratos"] if c["email"] == "laura@estudio.test"}
        assert laura == {"contable": False, "oficina": True}            # contable quedó inactivo, no borrado
        await http.post("/admin/cuentas/laura%40estudio.test", data={"nombre": "Laura", "sis_contable": "1", "sis_oficina": "1"})
        assert all(c["activo"] for c in base.t["portal_contratos"] if c["email"] == "laura@estudio.test")


async def test_desactivar_pide_confirmacion_y_no_a_si_mismo(base):
    async with como("maxi@pt.test") as http:
        r = await http.post("/admin/cuentas/laura%40estudio.test/estado", data={})
        assert "error=" in r.headers["location"]
        assert all(c["activa"] for c in base.t["portal_cuentas"])
        await http.post("/admin/cuentas/laura%40estudio.test/estado", data={"confirmo": "si"})
        assert next(c for c in base.t["portal_cuentas"] if c["email"] == "laura@estudio.test")["activa"] is False
        r = await http.post("/admin/cuentas/maxi%40pt.test/estado", data={"confirmo": "si"})
        assert "error=" in r.headers["location"]
        await http.post("/admin/cuentas/laura%40estudio.test/estado", data={"activa": "1"})
        assert next(c for c in base.t["portal_cuentas"] if c["email"] == "laura@estudio.test")["activa"] is True


async def test_formulario_de_otro_sitio_se_rechaza(base):
    async with como("maxi@pt.test") as http:
        r = await http.post("/admin/cuentas", data={"email": "x@x.test"}, headers={"origin": "https://malo.test"})
        assert r.status_code == 403


async def test_registro_visible_para_admin(base):
    async with como("maxi@pt.test") as http:
        await http.post("/admin/cuentas", data={"email": "n@n.test", "nombre": "N", "sis_contable": "1"})
        r = await http.get("/admin?tab=registro")
        assert "Le dio contable a n@n.test" in r.text


async def test_formulario_propio_detras_del_proxy_de_render(base):
    async with como("maxi@pt.test") as http:
        # Render entrega el pedido por http, pero el navegador manda origin https del mismo dominio.
        r = await http.post("/admin/cuentas", data={"email": "p@p.test", "nombre": "P"},
                            headers={"origin": "https://test"})
        assert r.status_code == 303
