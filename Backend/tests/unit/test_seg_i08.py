"""El reloj, las entregas y la base pertenecen solamente a la prueba."""

from concurrent.futures import ThreadPoolExecutor
from secrets import token_hex

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.database.entidad import Entidad
from app.modules.socios.api import RUTA, crear_app
from app.modules.socios.canal import Canal, Entrega
from app.modules.socios.credenciales import DIA, Politica, coincide
from app.modules.socios.tablas import acceso, anterior, evento, reto
from scripts.seg_i08_local import laboratorio

ORIGEN = "https://qa.example.invalid"


class Prueba:
    def __init__(self):
        self.ahora = 1700000000
        self.buzon: list[Entrega] = []
        self.canal = laboratorio(self.buzon.append, lambda: self.ahora)
        self.clave = "Luna5" + token_hex(32)
        self.token = self.canal.invitar(
            1, "socio", "111", "+593900000000", "socio@example.invalid"
        )
        self.sesion = ""

    def pedir(self, accion, equipo="pc", **opciones):
        self.ahora += 11
        self.buzon.clear()
        entrada = {
            "usuario": "socio",
            "sesion": self.sesion,
            "clave": self.clave,
            **opciones,
        }
        ref = self.canal.iniciar(accion, equipo, **entrada)
        return {
            "referencia": ref,
            "navegador": equipo,
            "sesion": self.sesion,
            "codigo": self.leer("generador"),
            "extra": next(
                (
                    e.contenido
                    for e in self.buzon
                    if e.tipo not in {"aviso", "generador"}
                ),
                "",
            ),
        }

    def leer(self, tipo):
        return next((e.contenido for e in self.buzon if e.tipo == tipo), "")

    def alta(self):
        assert self.canal.confirmar(
            **self.pedir("alta", invitacion=self.token), nueva=self.clave
        ).ok

    def entrar(self, equipo="pc"):
        r = self.canal.confirmar(**self.pedir("ingreso", equipo))
        assert r.sesion
        self.sesion = r.sesion
        return self.sesion

    def consultar(self, columna):
        with self.canal.transaccion() as (c, _):
            return list(c.scalars(select(columna)))


@pytest.fixture
def qa():
    return Prueba()


def test_alta_aislada_y_secreto_irrecuperable(qa):
    qa.alta()
    assert not qa.pedir("alta", invitacion=qa.token)["codigo"]
    valor = qa.consultar(acceso.c.Clave)[0]
    assert valor.startswith("$argon2id$") and coincide(qa.clave, valor)
    assert not coincide(qa.clave[:-1] + "Ñ", valor)
    assert qa.consultar(acceso.c.Invitacion) == [None]
    assert qa.consultar(acceso.c.Correo)[0] != "socio@example.invalid"
    with pytest.raises(IntegrityError):
        qa.canal.invitar(2, "SOCIO", "222", "+593900000001", "otro@example.invalid")
    otro = Canal(qa.canal.motor, Entidad(2), qa.canal.s, qa.canal.p, qa.buzon.append)
    otro.invitar(2, "socio", "222", "+593900000001", "otro@example.invalid")
    qa.buzon.clear()
    otro.iniciar("ingreso", "pc", usuario="socio", clave=qa.clave)
    assert not qa.buzon
    sesion = qa.entrar()
    assert otro.estado(sesion, "pc") is None
    with pytest.raises(ValueError):
        qa.canal.invitar(3, "3333", "3333", "+593900000001", "otro@example.invalid")


def test_activacion_vence_y_politica(qa):
    qa.ahora += DIA
    assert not qa.pedir("alta", invitacion=qa.token)["codigo"]
    for clave in (
        "123",
        "abcdefghijklmnop",
        "SOCIO123456789",
        "password123456789",
        "enquo099988776",
    ):
        assert qa.canal.p.evaluar(clave, "socio")
    with pytest.raises(ValueError):
        Politica(lambda _: False, minimo=11)
    with pytest.raises(ValueError):
        Politica(lambda _: False, vigencia=601)


def test_reto_usado_vencido_reemplazado_y_ligado(qa):
    qa.alta()
    viejo = qa.pedir("ingreso")
    nuevo = qa.pedir("ingreso")
    assert viejo["codigo"] and nuevo["extra"]
    assert not qa.canal.confirmar(**viejo).ok
    assert not qa.canal.confirmar(**(nuevo | {"navegador": "otro"})).ok
    qa.ahora += qa.canal.p.vigencia
    assert not qa.canal.confirmar(**nuevo).ok
    actual = qa.pedir("ingreso")
    assert qa.consultar(reto.c.CodigoMac)[0] != actual["codigo"]
    with ThreadPoolExecutor(max_workers=2) as hilos:
        assert sum(hilos.map(lambda _: qa.canal.confirmar(**actual).ok, range(2))) == 1
    assert not qa.canal.confirmar(**actual).ok


def test_bloqueo_recuperacion_y_aviso(qa):
    qa.alta()
    for _ in range(3):
        assert not qa.pedir("ingreso", clave="incorrecta")["codigo"]
    assert "BLOQUEO" in qa.leer("aviso")
    assert not qa.pedir("ingreso")["codigo"]
    pedido = qa.pedir("recuperar")
    assert qa.leer("recuperación") and "RECUPERAR" in qa.leer("aviso")
    assert not qa.canal.confirmar(**(pedido | {"extra": ""}), nueva=qa.clave).ok
    nueva = "Girasol80" + token_hex()
    assert qa.canal.confirmar(**pedido, nueva=nueva).ok
    assert qa.consultar(acceso.c.Bloqueo) == [None]
    assert coincide(qa.clave, qa.consultar(anterior.c.Clave)[0])
    anterior_clave, qa.clave = qa.clave, nueva
    qa.entrar()
    assert (
        "anteriores"
        in qa.canal.confirmar(**qa.pedir("clave"), nueva=anterior_clave).mensaje
    )
    assert qa.canal.confirmar(**qa.pedir("clave"), nueva="Nueva2" + token_hex()).ok
    assert not qa.canal.estado(qa.sesion, "pc")


def test_reenvio_no_reinicia_fallos(qa):
    qa.alta()
    for _ in range(3):
        pedido = qa.pedir("ingreso")
        assert not qa.canal.confirmar(**(pedido | {"codigo": ""})).ok
    assert qa.consultar(acceso.c.FallosCodigo) == [3]
    assert not qa.pedir("recuperar")["codigo"]
    qa.ahora += 600
    assert qa.pedir("recuperar")["codigo"]


def test_equipo_nuevo_sesion_unica_y_revocacion(qa):
    qa.alta()
    primera = qa.entrar()
    assert not qa.pedir("ingreso")["extra"]
    segunda = qa.entrar("tablet")
    assert not qa.canal.estado(primera, "pc")
    assert "SESION_REEMPLAZADA" in qa.consultar(evento.c.Evento)
    datos = qa.canal.estado(segunda, "tablet")
    equipo = next(d["id"] for d in datos["equipos"] if not d["actual"])
    assert qa.canal.confirmar(**qa.pedir("revocar", "tablet", valor=equipo)).ok
    assert not qa.canal.confirmar(**qa.pedir("ingreso")).ok
    qa.entrar("tablet")
    qa.ahora += 120
    assert not qa.canal.estado(qa.sesion, "tablet")


def test_avisa_a_contactos_previos_y_restringe_24_horas(qa):
    qa.alta()
    qa.entrar()
    pedido = qa.pedir("celular", valor="+593900000001")
    assert qa.leer("contacto")
    assert not qa.canal.confirmar(**(pedido | {"extra": ""})).ok
    assert qa.canal.confirmar(**pedido).ok
    assert {e.destino for e in qa.buzon if e.tipo == "aviso"} == {
        "+593900000000",
        "socio@example.invalid",
    }
    hasta = qa.ahora + DIA
    qa.entrar()
    assert qa.canal.estado(qa.sesion, "pc")["restriccion"] == hasta
    assert not qa.pedir("correo", valor="otra@example.invalid")["codigo"]
    qa.ahora = hasta
    qa.entrar()
    assert qa.canal.confirmar(**qa.pedir("correo", valor="otra@example.invalid")).ok


def test_renovacion_anual(qa):
    qa.alta()
    qa.ahora += 365 * DIA
    assert "Renueva" in qa.canal.confirmar(**qa.pedir("ingreso")).mensaje


def test_api_no_enumera_y_no_devuelve_factores(qa):
    qa.alta()
    with TestClient(crear_app(qa.canal, ORIGEN), base_url=ORIGEN) as cliente:
        datos = {"accion": "ingreso", "usuario": "socio", "clave": qa.clave}
        url = RUTA + "/iniciar"
        assert cliente.post(url, json=datos).status_code == 403
        cliente.headers["Origin"] = ORIGEN
        invalida = cliente.post(url, json={**datos, "IdEntidad": 2})
        assert invalida.status_code == 422 and qa.clave not in invalida.text
        falsa = cliente.post(url, json={**datos, "usuario": "desconocido"})
        qa.ahora += 11
        qa.buzon.clear()
        real = cliente.post(url, json=datos)
        assert real.status_code == falsa.status_code == 200
        assert len(real.content) == len(falsa.content)
        assert set(real.json()) == {"referencia"}
        assert real.headers["cache-control"] == "no-store"
        res = cliente.post(
            RUTA + "/confirmar",
            json={
                **real.json(),
                "codigo": qa.leer("generador"),
                "extra": qa.leer("aprobación de equipo"),
            },
        )
        assert res.status_code == 200
        assert all(
            v in res.headers["set-cookie"]
            for v in ("Secure", "HttpOnly", "SameSite=strict")
        )
        assert cliente.get(RUTA + "/estado").json()["usuario"] == "socio"
        assert cliente.post(RUTA + "/salir").status_code == 200
        assert cliente.get(RUTA + "/estado").status_code == 401
