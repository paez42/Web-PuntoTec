"""Tests del portal. No llaman a Supabase: se reemplaza por datos falsos."""
import base64
import json
import time

import httpx
import pytest

from app import main, supabase
from app.pase import firmar

pytestmark = pytest.mark.asyncio


def token_falso(email="laura@estudio.test"):
    cuerpo = base64.urlsafe_b64encode(json.dumps({"email": email}).encode()).decode().rstrip("=")
    return f"x.{cuerpo}.y"


AT = token_falso()
CONTRATOS = [
    {"id": "c1", "email": "laura@estudio.test", "empresa": "Estudio García", "sistema": "contable",
     "portal_sistemas": {"codigo": "contable", "nombre": "CRM Contadores", "descripcion": "Vencimientos",
                         "url": "https://crm.test/"}},
    {"id": "c2", "email": "laura@estudio.test", "empresa": "", "sistema": "oficina",
     "portal_sistemas": {"codigo": "oficina", "nombre": "CRM Oficina", "descripcion": "", "url": "https://oficina.test"}},
]


@pytest.fixture(autouse=True)
def entorno(monkeypatch):
    monkeypatch.setenv("ENTORNO", "dev")
    monkeypatch.setenv("SUPABASE_URL", "https://sb.test")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "anon")
    monkeypatch.setenv("SSO_CONTABLE", "clave-contable")
    monkeypatch.delenv("SSO_OFICINA", raising=False)

    async def entrar(email, password):
        return {"at": AT, "rt": "r1"} if password == "bien" else None

    async def contratos(at, email=""):
        return [dict(c) for c in CONTRATOS] if at == AT else None

    async def es_admin(at):
        return False

    async def rest(metodo, tabla, at, params=None, json=None):
        return [{"nombre": "Laura García"}] if tabla == "portal_cuentas" else []

    nombres = {}

    async def guardar_nombre(at, nombre):
        nombres[at] = nombre
        return True

    async def refrescar(rt):
        return {"at": AT, "rt": "r2"} if rt == "r-viejo" else None

    monkeypatch.setattr(supabase, "entrar", entrar)
    monkeypatch.setattr(supabase, "contratos", contratos)
    monkeypatch.setattr(supabase, "refrescar", refrescar)
    monkeypatch.setattr(supabase, "es_admin", es_admin)
    monkeypatch.setattr(supabase, "rest", rest)
    monkeypatch.setattr(supabase, "guardar_nombre", guardar_nombre)


def cliente():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test")


def leer_pase(url):
    token = url.split("?t=", 1)[1]
    cuerpo, firma = token.split(".")
    datos = json.loads(base64.urlsafe_b64decode(cuerpo + "=" * (-len(cuerpo) % 4)))
    return datos, token


async def test_sin_login_muestra_el_login():
    async with cliente() as http:
        r = await http.get("/")
        assert r.status_code == 200 and "Entrá a tus sistemas" in r.text
        r = await http.get("/mis-sistemas")
        assert r.headers["location"] == "/"


async def test_contrasena_mal():
    async with cliente() as http:
        r = await http.post("/login", data={"email": "laura@estudio.test", "password": "mal"})
        assert r.status_code == 401 and "no coinciden" in r.text


async def test_login_y_ve_solo_sus_sistemas():
    async with cliente() as http:
        r = await http.post("/login", data={"email": "laura@estudio.test", "password": "bien"})
        assert r.headers["location"] == "/mis-sistemas"
        r = await http.get("/mis-sistemas")
        assert "CRM Contadores" in r.text and "Estudio García" in r.text and "CRM Oficina" in r.text
        assert "laura@estudio.test" in r.text
        assert "Hola, Laura!" in r.text and "Cómo te llamás" not in r.text


async def test_entrar_da_un_pase_firmado_de_un_solo_uso():
    async with cliente() as http:
        await http.post("/login", data={"email": "laura@estudio.test", "password": "bien"})
        r = await http.post("/entrar/c1")
        assert r.status_code == 303
        url = r.headers["location"]
        assert url.startswith("https://crm.test/acceso-portal?t=")
        datos, token = leer_pase(url)
        assert datos["email"] == "laura@estudio.test" and datos["aud"] == "contable"
        assert 0 < datos["exp"] - time.time() <= 60 and len(datos["jti"]) >= 16
        # La firma es la que espera el CRM (mismo secreto que su PORTAL_SSO_SECRETO).
        sin_jti = {k: datos[k] for k in ("email", "aud", "jti", "exp")}
        assert firmar(sin_jti, "clave-contable") == token
        # Cada pase es distinto.
        r2 = await http.post("/entrar/c1")
        assert leer_pase(r2.headers["location"])[0]["jti"] != datos["jti"]


async def test_no_entra_a_un_sistema_que_no_contrato():
    async with cliente() as http:
        await http.post("/login", data={"email": "laura@estudio.test", "password": "bien"})
        r = await http.post("/entrar/c-de-otro")
        assert r.headers["location"] == "/mis-sistemas?aviso=no-encontrado"


async def test_sistema_sin_clave_no_arma_pase():
    async with cliente() as http:
        await http.post("/login", data={"email": "laura@estudio.test", "password": "bien"})
        r = await http.post("/entrar/c2")
        assert r.headers["location"] == "/mis-sistemas?aviso=no-habilitado"
        r = await http.get("/mis-sistemas?aviso=no-habilitado")
        assert "todavía no está listo" in r.text


async def test_cookie_trucha_no_sirve():
    async with cliente() as http:
        trucha = base64.urlsafe_b64encode(json.dumps({"at": token_falso("otro@x.test"), "rt": ""}).encode()).decode()
        http.cookies.set(main.COOKIE, trucha)
        r = await http.post("/entrar/c1")
        assert r.headers["location"] == "/"


async def test_token_vencido_se_renueva_solo():
    async with cliente() as http:
        vieja = base64.urlsafe_b64encode(json.dumps({"at": "vencido", "rt": "r-viejo"}).encode()).decode()
        http.cookies.set(main.COOKIE, vieja)
        r = await http.get("/mis-sistemas")
        assert r.status_code == 200 and "CRM Contadores" in r.text
        assert main.COOKIE in r.headers.get("set-cookie", "")


async def test_salir_borra_la_sesion():
    async with cliente() as http:
        await http.post("/login", data={"email": "laura@estudio.test", "password": "bien"})
        r = await http.post("/salir")
        assert r.headers["location"] == "/"
        assert (await http.get("/mis-sistemas")).headers["location"] == "/"


async def test_sin_nombre_pregunta_como_se_llama(monkeypatch):
    async def rest(metodo, tabla, at, params=None, json=None):
        return []
    monkeypatch.setattr(supabase, "rest", rest)
    async with cliente() as http:
        await http.post("/login", data={"email": "laura@estudio.test", "password": "bien"})
        r = await http.get("/mis-sistemas")
        assert "Cómo te llamás" in r.text and "Hola!" in r.text and "Hola, laura" not in r.text
        r = await http.post("/mi-nombre", data={"nombre": "  Laura  "})
        assert r.headers["location"] == "/mis-sistemas"


async def test_salir_desde_un_sistema_cierra_el_portal():
    async with cliente() as http:
        await http.post("/login", data={"email": "laura@estudio.test", "password": "bien"})
        r = await http.get("/salir")
        assert r.headers["location"] == "/"
        assert (await http.get("/mis-sistemas")).headers["location"] == "/"
