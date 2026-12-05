"""E5-05 · Buscar clientes y ver su ficha con datos enmascarados (#49).

Un caso por criterio: datos enmascarados del servidor (AC1), documento fuera de la URL
(AC2), búsqueda sin filtro 400 (AC3), revelación auditada con MFA (AC4) y no-store (AC5).
"""

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import Connection
from workos.exceptions import BadRequestException

from app.core.api.rate_limit import _clasificar
from app.core.database.db import cooperativa
from app.main import app
from app.modules.clientes import correos, repository, service
from app.modules.clientes.schemas import (
    Cliente,
    ClienteBusqueda,
    ClientePerfil,
    Direccion,
    PageCliente,
)
from app.modules.clientes.visibilidad import (
    aplicar_visibilidad,
    enmascarar_email,
    enmascarar_telefono,
)
from tests.sesion import USUARIO, simular_sesion, usuario_con_roles

BASE = "/api/v1/clientes"
FECHA = datetime(2026, 11, 3, 15, tzinfo=UTC)


def _cliente(**cambios: Any) -> Cliente:
    datos: dict[str, Any] = {
        "id_cliente": 10,
        "identificacion": "1710034065",
        "tipo_documento": "C",
        "tipo_cliente": "Natural",
        "nombres": "María José",
        "apellidos": "López",
        "fecha_nacimiento": date(1990, 5, 14),
        "genero": "F",
        "estado_civil": "Soltero",
        "codigo_pais_nacionalidad": "ECU",
        "telefono_convencional": "022345678",
        "telefono_celular": "0991234567",
        "email": "maria.lopez@correo.ec",
        "consentimiento_datos": True,
        "fecha_consentimiento": FECHA,
        "estado": "Activo",
        "fecha_registro": FECHA,
        "creado_por": 1,
        "id_agencia_registro": "001",
        "direcciones": [
            Direccion(
                id_direccion=1,
                tipo_direccion="Domicilio",
                codigo_pais="ECU",
                id_ciudad=1,
                calle_direccion="Av. 1",
                referencia_ubicacion="Parque",
                es_principal=True,
            )
        ],
    }
    return Cliente(**(datos | cambios))


@pytest.fixture
def http() -> Iterator[TestClient]:
    yield TestClient(app)
    app.dependency_overrides.clear()


def _sesion(*roles: str, permisos: tuple[str, ...] = ()) -> None:
    usuario = usuario_con_roles(*roles)
    simular_sesion(app, replace(usuario, permisos=usuario.permisos + permisos))
    app.dependency_overrides[cooperativa] = lambda: MagicMock()


# ---------------------------------------------------------------------------
# AC1 · enmascarado en el servidor y ficha reducida del cajero
# ---------------------------------------------------------------------------


def test_mascaras_dejan_solo_lo_necesario_para_reconocer():
    assert enmascarar_email("maria.lopez@correo.ec") == "m***@correo.ec"
    assert enmascarar_email("a@x.ec") == "***@x.ec"
    assert enmascarar_telefono("0991234567") == "******4567"
    assert enmascarar_telefono(None) is None


@pytest.mark.parametrize(
    "roles", [("ASESOR",), ("SUPERVISOR",), ("ADMIN",), ("CAJERO",)]
)
def test_ningun_rol_recibe_datos_completos(roles, monkeypatch):
    monkeypatch.setattr("app.modules.seguridad.funciones.activa", lambda: False)
    visto = aplicar_visibilidad(_cliente(), usuario_con_roles(*roles))
    assert visto.identificacion == "******4065"
    assert visto.email == "m***@correo.ec"
    assert visto.telefono_celular == "******4567"
    assert visto.telefono_convencional == "*****5678"
    assert "1710034065" not in visto.model_dump_json()


def test_cajero_ve_ficha_reducida_sin_direcciones(monkeypatch):
    monkeypatch.setattr("app.modules.seguridad.funciones.activa", lambda: False)
    assert (
        aplicar_visibilidad(_cliente(), usuario_con_roles("CAJERO")).direcciones == []
    )
    assert aplicar_visibilidad(_cliente(), usuario_con_roles("ASESOR")).direcciones


def test_listado_y_perfil_tambien_se_enmascaran(monkeypatch):
    monkeypatch.setattr("app.modules.seguridad.funciones.activa", lambda: False)
    usuario = usuario_con_roles("ASESOR")
    pagina = aplicar_visibilidad(
        PageCliente(items=[_cliente()], page=1, page_size=20, total=1), usuario
    )
    perfil = aplicar_visibilidad(ClientePerfil(cliente=_cliente()), usuario)
    assert pagina.items[0].identificacion == "******4065"
    assert perfil.cliente.email == "m***@correo.ec"


def test_ficha_http_llega_enmascarada_y_sin_cache(http, monkeypatch):
    _sesion("ASESOR")
    monkeypatch.setattr(service, "obtener_cliente", lambda conn, i: _cliente())
    respuesta = http.get(f"{BASE}/10")
    assert respuesta.status_code == 200
    assert respuesta.json()["identificacion"] == "******4065"
    assert respuesta.headers["cache-control"] == "no-store"  # AC5


def test_correos_secundarios_tambien_se_enmascaran(http, monkeypatch):
    _sesion("ASESOR")
    monkeypatch.setattr(
        repository, "obtener_cliente_por_id", lambda c, i: {"id_cliente": 10}
    )
    monkeypatch.setattr(
        correos,
        "listar_activos",
        lambda c, i: [
            {
                "id_cliente_email": 1,
                "email": "otro.correo@example.com",
                "etiqueta": "Trabajo",
                "verificado": False,
                "fecha_verificacion": None,
                "fecha_creacion": FECHA,
            }
        ],
    )
    respuesta = http.get(f"{BASE}/10/emails")
    assert respuesta.json()[0]["email"] == "o***@example.com"
    assert respuesta.headers["cache-control"] == "no-store"


# ---------------------------------------------------------------------------
# AC2 y AC3 · búsqueda por POST y siempre con filtro
# ---------------------------------------------------------------------------


def test_la_busqueda_ya_no_acepta_filtros_en_la_url(http):
    _sesion("ASESOR")
    assert http.get(f"{BASE}?identificacion=1710034065").status_code == 405
    contrato = app.openapi()["paths"][f"{BASE}/busqueda"]
    assert set(contrato) == {"post"}
    assert "parameters" not in contrato["post"]


def test_busqueda_por_documento_va_en_el_cuerpo(http, monkeypatch):
    _sesion("CAJERO")
    llamada = MagicMock(return_value=([], 0))
    monkeypatch.setattr(repository, "consultar_clientes", llamada)
    respuesta = http.post(f"{BASE}/busqueda", json={"identificacion": "1710034065"})
    assert respuesta.status_code == 200
    assert respuesta.json() == {"items": [], "page": 1, "pageSize": 20, "total": 0}
    assert llamada.call_args.kwargs["identificacion"] == "1710034065"
    assert respuesta.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("cuerpo", [{}, {"tipoCliente": "Natural"}, {"page": 2}])
def test_busqueda_sin_filtro_es_400(http, cuerpo):
    _sesion("ASESOR")
    respuesta = http.post(f"{BASE}/busqueda", json=cuerpo)
    assert respuesta.status_code == 400
    assert respuesta.json()["code"] == "FILTRO_REQUERIDO"


@pytest.mark.parametrize(
    "cuerpo",
    [
        {"nombre": "Ma"},
        {"nombre": "Mar\x00ia"},
        {"email": "sin-arroba"},
        {"idAgenciaRegistro": "1"},
        {"identificacion": "1710034065", "extra": 1},
        {"identificacion": "1710034065", "pageSize": 101},
    ],
)
def test_busqueda_valida_el_cuerpo(http, cuerpo):
    _sesion("ASESOR")
    assert (
        http.post(f"{BASE}/busqueda", json=cuerpo).json()["code"] == "DATOS_INVALIDOS"
    )


def test_correo_de_busqueda_se_compara_en_minusculas():
    assert ClienteBusqueda(email="Maria@Correo.EC").email == "maria@correo.ec"


def test_busqueda_por_nombre_escapa_comodines():
    assert repository.patron_inicio("mar_ía%") == "MAR\\_ÍA\\%%"
    assert repository.patron_inicio("a[b]") == "A\\[B]%"


def test_sql_de_nombre_busca_inicio_de_palabra_sin_concatenar_texto():
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value = []
    repository.consultar_clientes(cast(Connection, conn), nombre="lop", estado="Activo")
    sql = str(conn.execute.call_args.args[0])
    params = conn.execute.call_args.args[1]
    assert r"NombreBusqueda LIKE :nombre_inicio ESCAPE '\'" in sql
    assert r"NombreBusqueda LIKE :nombre_palabra ESCAPE '\'" in sql
    assert params["nombre_inicio"] == "LOP%"
    assert params["nombre_palabra"] == "% LOP%"
    assert "lop" not in sql.lower().replace(":nombre", "")


def test_sin_permiso_de_consulta_es_403(http):
    _sesion("CONTADOR")
    assert http.post(f"{BASE}/busqueda", json={"estado": "Activo"}).status_code == 403


# ---------------------------------------------------------------------------
# AC4 · revelación con MFA y auditoría
# ---------------------------------------------------------------------------


class _WorkOS:
    def __init__(
        self, factores=("auth_factor_1",), valido=True, factor_reto="auth_factor_1"
    ):
        self.factores = factores
        self.valido = valido
        self.factor_reto = factor_reto
        self.verificado: list[tuple[str, str]] = []
        self.user_management = SimpleNamespace(list_auth_factors=self._listar)
        self.mfa = SimpleNamespace(
            challenge_factor=self._retar, verify_challenge=self._verificar
        )

    def _listar(self, *, user_id):
        assert user_id == USUARIO.id_usuario
        return [SimpleNamespace(id=f, type="totp") for f in self.factores]

    def _retar(self, *, authentication_factor_id):
        return SimpleNamespace(
            id="auth_challenge_1",
            expires_at=None,
            code="999999",
            authentication_factor_id=authentication_factor_id,
        )

    def _verificar(self, *, authentication_challenge_id, code):
        self.verificado.append((authentication_challenge_id, code))
        if self.valido is None:
            raise BadRequestException(MagicMock(status_code=400), {"message": "x"})
        return SimpleNamespace(
            valid=self.valido,
            challenge=SimpleNamespace(authentication_factor_id=self.factor_reto),
        )


@pytest.fixture
def mfa(monkeypatch):
    def instalar(exige=True, **kw):
        from pydantic import SecretStr

        from app.core.config.settings import get_settings
        from app.core.security import mfa as mfa_core

        monkeypatch.setattr(get_settings(), "revelacion_exige_mfa", exige)
        monkeypatch.setattr(
            get_settings(), "workos_cookie_password", SecretStr("x" * 40)
        )
        falso = _WorkOS(**kw)
        monkeypatch.setattr(mfa_core, "get_workos", lambda: falso)
        monkeypatch.setattr(service, "obtener_cliente", lambda conn, i: _cliente())
        monkeypatch.setattr(
            correos, "listar_activos", lambda c, i: [{"email": "otro@example.com"}]
        )
        return falso

    return instalar


SOLICITUD = {
    "campos": ["identificacion", "email"],
    "idDesafio": "auth_challenge_1",
    "codigo": "123456",
}


def _solicitud(http, campos=("identificacion", "email"), cliente=10) -> dict:
    """Pide el desafío real (con su comprobante) para esos campos y arma la revelación."""
    desafio = http.post(
        f"{BASE}/{cliente}/revelacion/desafio", json={"campos": list(campos)}
    ).json()
    return {
        "campos": list(campos),
        "idDesafio": desafio["idDesafio"],
        "comprobante": desafio["comprobante"],
        "codigo": "123456",
    }


def test_desafio_no_entrega_el_codigo(http, mfa):
    _sesion("ASESOR")
    mfa()
    cuerpo = http.post(
        f"{BASE}/10/revelacion/desafio", json={"campos": ["email"]}
    ).json()
    assert cuerpo["idDesafio"] == "auth_challenge_1"
    assert cuerpo["requiereCodigo"] is True
    assert cuerpo["comprobante"] and "999999" not in cuerpo["comprobante"]


def test_sin_factor_mfa_no_hay_revelacion(http, mfa):
    _sesion("ASESOR")
    mfa(factores=())
    respuesta = http.post(f"{BASE}/10/revelacion/desafio", json={"campos": ["email"]})
    assert (respuesta.status_code, respuesta.json()["code"]) == (
        409,
        "MFA_NO_CONFIGURADO",
    )


def test_revelacion_valida_devuelve_solo_lo_pedido_y_audita(
    http, mfa, eventos_auditados
):
    _sesion("ASESOR")
    falso = mfa()
    respuesta = http.post(f"{BASE}/10/revelacion", json=_solicitud(http))
    assert respuesta.status_code == 200
    cuerpo = respuesta.json()
    assert cuerpo["identificacion"] == "1710034065"
    assert cuerpo["email"] == "maria.lopez@correo.ec"
    assert cuerpo["telefonoCelular"] is None and cuerpo["correosSecundarios"] is None
    assert falso.verificado == [("auth_challenge_1", "123456")]
    assert respuesta.headers["cache-control"] == "no-store"
    (evento,) = eventos_auditados
    assert (evento.accion, evento.resultado, evento.id_registro) == (
        "CLI_DATO_REVELADO",
        "Exitoso",
        "10",
    )
    assert evento.descripcion == "Campos: identificacion, email"
    assert "1710034065" not in evento.descripcion
    assert "maria" not in evento.descripcion


@pytest.mark.parametrize(
    "caso",
    [{"valido": False}, {"valido": None}, {"factor_reto": "auth_factor_de_otro"}],
)
def test_codigo_invalido_o_ajeno_se_rechaza_y_audita(
    http, mfa, eventos_auditados, caso
):
    _sesion("ASESOR")
    mfa(**caso)
    respuesta = http.post(f"{BASE}/10/revelacion", json=_solicitud(http))
    assert (respuesta.status_code, respuesta.json()["code"]) == (422, "MFA_INVALIDO")
    assert "1710034065" not in respuesta.text
    (evento,) = eventos_auditados
    assert (evento.accion, evento.resultado) == ("CLI_DATO_REVELADO", "Fallido")


def test_correos_secundarios_se_revelan_si_se_piden(http, mfa):
    _sesion("SUPERVISOR")
    mfa()
    cuerpo = http.post(
        f"{BASE}/10/revelacion", json=_solicitud(http, ("correosSecundarios",))
    ).json()
    assert cuerpo["correosSecundarios"] == ["otro@example.com"]


@pytest.mark.parametrize("roles", [("CAJERO",), ("AUDITOR",), ("CONTADOR",)])
def test_solo_asesor_supervisor_y_admin_revelan(http, mfa, roles):
    _sesion(*roles)
    mfa()
    assert http.post(f"{BASE}/10/revelacion", json=SOLICITUD).status_code == 403


@pytest.mark.parametrize(
    "cuerpo",
    [
        {**SOLICITUD, "codigo": "12345"},
        {**SOLICITUD, "campos": []},
        {**SOLICITUD, "campos": ["email", "email"]},
        {**SOLICITUD, "campos": ["nombres"]},
        {**SOLICITUD, "idDesafio": "x;drop"},
    ],
)
def test_solicitud_de_revelacion_invalida(cuerpo):
    from app.modules.clientes.schemas import SolicitudRevelacion

    with pytest.raises(ValidationError):
        SolicitudRevelacion.model_validate(cuerpo)


def test_revelacion_cuenta_como_ruta_sensible_en_el_limite():
    assert _clasificar("POST", f"{BASE}/10/revelacion") == "sensible"
    assert _clasificar("POST", f"{BASE}/10/revelacion/desafio") == "sensible"


# ---------------------------------------------------------------------------
# Exportación CSV (org-exportar, enmascarada, CLI_EXPORTACION)
# ---------------------------------------------------------------------------


def test_exportar_exige_org_exportar(http):
    _sesion("SUPERVISOR")
    respuesta = http.post(f"{BASE}/busqueda/exportacion", json={"estado": "Activo"})
    assert respuesta.status_code == 403


def test_exportacion_enmascarada_y_auditada(http, monkeypatch):
    from contextlib import nullcontext

    from app.core.csv import exportacion as herramienta

    registrados: list[Any] = []
    # Sin base real: la auditoría de la exportación usa su propia conexión.
    monkeypatch.setattr(
        herramienta,
        "get_engine",
        lambda _: SimpleNamespace(begin=lambda: nullcontext()),
    )
    monkeypatch.setattr(
        herramienta, "registrar_en_transaccion", lambda _, e: registrados.append(e)
    )
    _sesion("SUPERVISOR", permisos=("org-exportar",))
    monkeypatch.setattr(
        service,
        "listar_clientes",
        lambda conn, f: PageCliente(
            items=[_cliente(nombres="=CMD")], page=f.page, page_size=100, total=1
        ),
    )
    respuesta = http.post(f"{BASE}/busqueda/exportacion", json={"estado": "Activo"})
    assert respuesta.status_code == 200
    assert respuesta.headers["content-type"].startswith("text/csv")
    assert respuesta.headers["cache-control"] == "no-store"
    texto = respuesta.text
    assert "1710034065" not in texto and "******4065" in texto
    assert "'=CMD" in texto  # inyección de fórmulas neutralizada
    (evento,) = registrados
    assert evento.accion == "CLI_EXPORTACION"
    assert "1710034065" not in evento.descripcion


def test_exportar_sin_filtro_es_400(http):
    _sesion("ADMIN", permisos=("org-exportar",))
    respuesta = http.post(f"{BASE}/busqueda/exportacion", json={})
    assert respuesta.json()["code"] == "FILTRO_REQUERIDO"


# ---------------------------------------------------------------------------
# MFA apagado por configuración (REVELACION_EXIGE_MFA=false)
# ---------------------------------------------------------------------------


def test_sin_mfa_el_desafio_no_llama_a_workos(http, mfa):
    _sesion("ASESOR")
    falso = mfa(exige=False, factores=())
    cuerpo = http.post(
        f"{BASE}/10/revelacion/desafio", json={"campos": ["email"]}
    ).json()
    assert cuerpo["requiereCodigo"] is False and cuerpo["idDesafio"] is None
    assert falso.verificado == []


def test_sin_mfa_se_revela_con_permiso_y_queda_auditado(http, mfa, eventos_auditados):
    _sesion("SUPERVISOR")
    falso = mfa(exige=False)
    respuesta = http.post(f"{BASE}/10/revelacion", json={"campos": ["telefonoCelular"]})
    assert respuesta.status_code == 200
    assert respuesta.json()["telefonoCelular"] == "0991234567"
    assert falso.verificado == []
    (evento,) = eventos_auditados
    assert (evento.accion, evento.resultado) == ("CLI_DATO_REVELADO", "Exitoso")


def test_con_mfa_activo_falta_el_codigo_es_422(http, mfa):
    _sesion("ASESOR")
    mfa(exige=True)
    respuesta = http.post(f"{BASE}/10/revelacion", json={"campos": ["email"]})
    assert (respuesta.status_code, respuesta.json()["code"]) == (422, "MFA_INVALIDO")


def test_sin_mfa_sigue_exigiendo_el_rol(http, mfa):
    _sesion("CAJERO")
    mfa(exige=False)
    assert (
        http.post(f"{BASE}/10/revelacion", json={"campos": ["email"]}).status_code
        == 403
    )


def test_codigo_pedido_para_un_campo_no_revela_otro(http, mfa, eventos_auditados):
    # El desafío se pidió para ver el correo; no autoriza ver el documento.
    _sesion("ASESOR")
    falso = mfa()
    solicitud = _solicitud(http, ("email",))
    solicitud["campos"] = ["identificacion"]
    respuesta = http.post(f"{BASE}/10/revelacion", json=solicitud)
    assert (respuesta.status_code, respuesta.json()["code"]) == (422, "MFA_INVALIDO")
    assert "1710034065" not in respuesta.text
    assert falso.verificado == []  # rechazado antes de consultar a WorkOS


def test_codigo_pedido_para_un_cliente_no_revela_otro(http, mfa):
    _sesion("ASESOR")
    mfa()
    solicitud = _solicitud(http, ("email",), cliente=10)
    respuesta = http.post(f"{BASE}/11/revelacion", json=solicitud)
    assert respuesta.json()["code"] == "MFA_INVALIDO"


# ---------------------------------------------------------------------------
# E5-05: MFA encendido por defecto y enmascarado de fecha, direcciones e historial
# ---------------------------------------------------------------------------


def test_mfa_de_revelacion_viene_encendido():
    from app.core.config.settings import Settings

    assert Settings.model_fields["revelacion_exige_mfa"].default is True


def test_direccion_sale_enmascarada():
    from app.modules.clientes.schemas import Direccion
    from app.modules.clientes.visibilidad import enmascarar_direccion

    direccion = Direccion(
        id_direccion=1,
        tipo_direccion="Domicilio",
        codigo_pais="ECU",
        id_ciudad=1,
        sector="La Floresta",
        calle_direccion="Av. Amazonas N34-12",
        referencia_ubicacion="Frente al parque",
        codigo_postal="170135",
        es_principal=True,
    )
    oculta = enmascarar_direccion(direccion)
    assert oculta.calle_direccion == "Av.***"
    assert (oculta.sector, oculta.referencia_ubicacion) == ("***", "***")
    assert (oculta.id_ciudad, oculta.codigo_postal) == (1, "170135")


@pytest.mark.parametrize(
    ("campo", "valor", "esperado"),
    [
        ("Identificacion", "1712345678", "******5678"),
        ("FechaNacimiento", "1990-05-17", "**/**/1990"),
        ("Email", "maria@correo.ec", "m***@correo.ec"),
        ("TelefonoCelular", "0991234567", "******4567"),
        ("DIRECCION.calle_direccion", "Av. Amazonas", "***"),
        ("DIRECCION.sector", "None", "None"),
        ("DIRECCION.codigo_postal", "170135", "170135"),
        ("Nombres", "Maria", "Maria"),
    ],
)
def test_historial_enmascara_columnas_y_json(campo, valor, esperado):
    import json

    from app.modules.clientes import repository
    from app.modules.clientes.schemas import ClienteHistorial
    from app.modules.clientes.visibilidad import enmascarar_historial

    registro = ClienteHistorial(
        id_historial=1,
        tipo_operacion="U",
        campo_modificado=campo,
        valor_anterior=valor,
        valor_nuevo=valor,
        modificado_por=1,
        direccion_ip="127.0.0.1",
        fecha_modificacion="2026-12-01T00:00:00Z",
        observaciones=repository.observaciones_cambio(valor, valor, "motivo"),
    )
    oculto = enmascarar_historial(registro)
    assert (oculto.valor_anterior, oculto.valor_nuevo) == (esperado, esperado)
    detalle = json.loads(oculto.observaciones)
    assert (detalle["valorAnterior"], detalle["valorNuevo"]) == (esperado, esperado)
    assert detalle["motivo"] == "motivo"
