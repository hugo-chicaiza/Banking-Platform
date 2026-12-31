"""E10-02: reglas de terminales y gavetas, con un repositorio simulado."""
# pyright: reportArgumentType=false, reportCallIssue=false, reportIndexIssue=false, reportOptionalSubscript=false

from contextlib import contextmanager
from datetime import date
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.core.security.auth import Usuario
from app.modules.atm import terminales_service as svc
from app.modules.atm.terminales_schemas import (
    ATMTerminalCreate,
    ATMTerminalEstadoUpdate,
    GavetaConfig,
)


def _usuario(roles=("ADMIN",), agencias=("001",)) -> Usuario:
    return Usuario(
        "user_1", "sid", None, "Admin", "a@x.invalid", roles, (), id_agencias=agencias
    )


class _Conn:
    @contextmanager
    def begin(self):
        yield


class _Aud:
    id_registro = None

    def confirmar(self, conn, **kw):
        self.cambios = kw.get("cambios")


@pytest.fixture
def mundo(monkeypatch):
    estado = SimpleNamespace(
        terminal={
            "id_atm": 1,
            "codigo_atm": "ATM00001",
            "codigo_adquirente": "12345678901",
            "tipo_terminal": "ATM",
            "id_canal": 2,
            "id_agencia": "001",
            "ubicacion": None,
            "numero_serie_atm": None,
            "estado": "A",
            "fecha_instalacion": date(2026, 11, 1),
            "fecha_ultimo_mantenimiento": None,
        },
        piezas=0,
        canal={"id_canal": 2, "requiere_terminal": True, "estado": "A"},
        agencia_activa=True,
        existe=False,
        insertados=[],
        cambios=[],
        gaveta=None,
        gavetas=[],
        denominacion={
            "id_denominacion": 3,
            "valor": 20,
            "tipo_pieza": "Billete",
            "estado": "A",
        },
    )
    r = svc.repo
    monkeypatch.setattr(svc, "auditar_atm", lambda *a, **k: _ctx())
    monkeypatch.setattr(
        r, "obtener", lambda c, i, bloquear=False: estado.terminal if i == 1 else None
    )
    monkeypatch.setattr(r, "canal", lambda c, i: estado.canal)
    monkeypatch.setattr(r, "agencia_activa", lambda c, a: estado.agencia_activa)
    monkeypatch.setattr(r, "codigo_existe", lambda c, cod: estado.existe)
    monkeypatch.setattr(r, "insertar", lambda c, d: estado.insertados.append(d) or 1)
    monkeypatch.setattr(
        r,
        "cambiar_estado",
        lambda c, i, e, f: (
            estado.cambios.append((e, f)),
            estado.terminal.update(estado=e),
        ),
    )
    monkeypatch.setattr(
        r, "denominacion", lambda c, i, *, validar_vigencia: estado.denominacion
    )
    monkeypatch.setattr(r, "gaveta", lambda c, a, n: estado.gaveta)
    monkeypatch.setattr(
        r,
        "insertar_gaveta",
        lambda c, a, n, cfg: estado.gavetas.append(("ins", n, cfg)),
    )
    monkeypatch.setattr(
        r, "actualizar_gaveta", lambda c, i, cfg: estado.gavetas.append(("upd", i, cfg))
    )
    monkeypatch.setattr(r, "gavetas", lambda c, a, bloquear=False: [])
    return estado


@contextmanager
def _ctx():
    yield _Aud()


def _codigo(exc: pytest.ExceptionInfo[HTTPException]) -> str:
    return exc.value.detail["code"]


def test_estado_desconocido_se_rechaza():
    with pytest.raises(ValueError):
        ATMTerminalEstadoUpdate.model_validate({"estado": "X", "motivo": "baja"})


def _retirar():
    return ATMTerminalEstadoUpdate(estado="R", motivo="baja del terminal")


def test_no_se_retira_un_terminal_con_efectivo(mundo, monkeypatch):
    monkeypatch.setattr(
        svc.repo,
        "gavetas",
        lambda c, a, bloquear=False: [
            {"cantidad_actual": 0},
            {"cantidad_actual": 3},
        ],
    )
    with pytest.raises(HTTPException) as e:
        svc.cambiar_estado(_Conn(), _usuario(), 1, _retirar(), "")
    assert e.value.status_code == 409 and _codigo(e) == "TERMINAL_CON_EFECTIVO"
    assert mundo.cambios == []


def test_se_retira_un_terminal_sin_efectivo_y_es_final(mundo, monkeypatch):
    monkeypatch.setattr(
        svc.repo, "gavetas", lambda c, a, bloquear=False: [{"cantidad_actual": 0}]
    )
    svc.cambiar_estado(_Conn(), _usuario(), 1, _retirar(), "")
    assert mundo.cambios == [("R", None)]
    with pytest.raises(HTTPException) as e:
        svc.cambiar_estado(
            _Conn(), _usuario(), 1, ATMTerminalEstadoUpdate(estado="A", motivo="x"), ""
        )
    assert _codigo(e) == "TERMINAL_RETIRADO"


def test_retirar_exige_motivo(mundo):
    with pytest.raises(HTTPException) as e:
        svc.cambiar_estado(
            _Conn(), _usuario(), 1, ATMTerminalEstadoUpdate(estado="R"), ""
        )
    assert _codigo(e) == "MOTIVO_REQUERIDO"


def test_fuera_de_servicio_con_efectivo_si_se_permite(mundo, monkeypatch):
    monkeypatch.setattr(
        svc.repo, "gavetas", lambda c, a, bloquear=False: [{"cantidad_actual": 9}]
    )
    svc.cambiar_estado(
        _Conn(), _usuario(), 1, ATMTerminalEstadoUpdate(estado="I", motivo="falla"), ""
    )
    assert mundo.cambios == [("I", None)]


def _gavetas_bajas(monkeypatch, umbral):
    monkeypatch.setattr(
        svc.repo,
        "gavetas",
        lambda c, a, bloquear=False: [
            {
                "id_gaveta": 1,
                "numero_gaveta": 1,
                "id_denominacion": 3,
                "valor": 20,
                "capacidad": 100,
                "cantidad_actual": 20,
                "estado": "A",
            },
            {
                "id_gaveta": 2,
                "numero_gaveta": 2,
                "id_denominacion": 3,
                "valor": 20,
                "capacidad": 100,
                "cantidad_actual": 21,
                "estado": "A",
            },
            {
                "id_gaveta": 3,
                "numero_gaveta": 3,
                "id_denominacion": 3,
                "valor": 20,
                "capacidad": 100,
                "cantidad_actual": 0,
                "estado": "I",
            },
        ],
    )
    monkeypatch.setattr(svc.parametros, "valor", lambda c, k, f, a=None: umbral)


def test_alerta_de_efectivo_bajo_por_gaveta(mundo, monkeypatch):
    _gavetas_bajas(monkeypatch, 20)
    g = svc.listar_gavetas(_Conn(), _usuario(), 1)
    assert [(x.minimo_piezas, x.efectivo_bajo) for x in g] == [
        (20, True),
        (20, False),
        (20, False),
    ]


def test_sin_parametro_no_hay_alerta(mundo, monkeypatch):
    _gavetas_bajas(monkeypatch, 20)

    def falta(c, k, f, a=None):
        raise HTTPException(404, "PARAMETRO_NO_ENCONTRADO")

    monkeypatch.setattr(svc.parametros, "valor", falta)
    g = svc.listar_gavetas(_Conn(), _usuario(), 1)
    assert all(x.minimo_piezas is None and not x.efectivo_bajo for x in g)


def test_mantenimiento_exige_motivo_y_fecha(mundo):
    with pytest.raises(HTTPException) as e:
        svc.cambiar_estado(
            _Conn(), _usuario(), 1, ATMTerminalEstadoUpdate(estado="M"), ""
        )
    assert e.value.status_code == 422 and _codigo(e) == "MOTIVO_REQUERIDO"
    svc.cambiar_estado(
        _Conn(),
        _usuario(),
        1,
        ATMTerminalEstadoUpdate(estado="M", motivo="revisión"),
        "",
        hoy=date(2026, 12, 6),
    )
    assert mundo.cambios == [("M", date(2026, 12, 6))]


def test_reactivar_no_registra_mantenimiento(mundo):
    mundo.terminal["estado"] = "I"
    svc.cambiar_estado(
        _Conn(), _usuario(), 1, ATMTerminalEstadoUpdate(estado="A", motivo="x"), ""
    )
    assert mundo.cambios == [("A", None)]


def test_mismo_estado_es_conflicto(mundo):
    with pytest.raises(HTTPException) as e:
        svc.cambiar_estado(
            _Conn(), _usuario(), 1, ATMTerminalEstadoUpdate(estado="A"), ""
        )
    assert _codigo(e) == "ESTADO_SIN_CAMBIO"


def test_terminal_de_otra_agencia_no_es_accesible(mundo):
    sup = _usuario(("SUPERVISOR",), agencias=("002",))
    with pytest.raises(HTTPException) as e:
        svc.obtener_terminal(_Conn(), sup, 1)
    assert e.value.status_code == 403


def test_terminal_inexistente(mundo):
    with pytest.raises(HTTPException) as e:
        svc.obtener_terminal(_Conn(), _usuario(), 99)
    assert e.value.status_code == 404


def _alta(**kw):
    base = {
        "codigoATM": "ATM00002",
        "codigoAdquirente": "12345678901",
        "tipoTerminal": "ATM",
        "idCanal": 2,
        "idAgencia": "001",
        "fechaInstalacion": "2026-12-01",
    }
    return ATMTerminalCreate.model_validate({**base, **kw})


def test_alta_correcta(mundo):
    svc.crear_terminal(_Conn(), _usuario(), _alta(), "")
    assert mundo.insertados[0]["codigo_atm"] == "ATM00002"


def test_alta_codigo_duplicado(mundo):
    mundo.existe = True
    with pytest.raises(HTTPException) as e:
        svc.crear_terminal(_Conn(), _usuario(), _alta(), "")
    assert e.value.status_code == 409 and _codigo(e) == "CODIGO_ATM_DUPLICADO"


def test_alta_canal_sin_terminal(mundo):
    mundo.canal = {"id_canal": 2, "requiere_terminal": False, "estado": "A"}
    with pytest.raises(HTTPException) as e:
        svc.crear_terminal(_Conn(), _usuario(), _alta(), "")
    assert _codigo(e) == "CANAL_NO_REQUIERE_TERMINAL"


def test_alta_agencia_inactiva(mundo):
    mundo.agencia_activa = False
    with pytest.raises(HTTPException) as e:
        svc.crear_terminal(_Conn(), _usuario(), _alta(), "")
    assert _codigo(e) == "AGENCIA_NO_ACTIVA"


def test_alta_rechaza_campos_desconocidos_y_codigo_invalido():
    with pytest.raises(ValueError):
        _alta(rol="ADMIN")
    with pytest.raises(ValueError):
        _alta(codigoATM="corto")


def test_gaveta_cambio_de_denominacion_con_efectivo(mundo):
    mundo.gaveta = {
        "id_gaveta": 7,
        "id_denominacion": 1,
        "capacidad": 100,
        "cantidad_actual": 4,
        "estado": "A",
    }
    with pytest.raises(HTTPException) as e:
        svc.configurar_gaveta(
            _Conn(),
            _usuario(),
            1,
            1,
            GavetaConfig.model_validate({"idDenominacion": 3, "capacidad": 100}),
            "",
        )
    assert _codigo(e) == "GAVETA_CON_EFECTIVO"


def test_gaveta_capacidad_menor_al_efectivo(mundo):
    mundo.gaveta = {
        "id_gaveta": 7,
        "id_denominacion": 3,
        "capacidad": 100,
        "cantidad_actual": 40,
        "estado": "A",
    }
    with pytest.raises(HTTPException) as e:
        svc.configurar_gaveta(
            _Conn(),
            _usuario(),
            1,
            1,
            GavetaConfig.model_validate({"idDenominacion": 3, "capacidad": 10}),
            "",
        )
    assert _codigo(e) == "CAPACIDAD_MENOR_AL_EFECTIVO"


def test_gaveta_denominacion_no_billete(mundo):
    mundo.denominacion = {
        "id_denominacion": 3,
        "valor": 0.5,
        "tipo_pieza": "Moneda",
        "estado": "A",
    }
    with pytest.raises(HTTPException) as e:
        svc.configurar_gaveta(
            _Conn(),
            _usuario(),
            1,
            1,
            GavetaConfig.model_validate({"idDenominacion": 3, "capacidad": 10}),
            "",
        )
    assert _codigo(e) == "DENOMINACION_NO_VALIDA"


def test_gaveta_nueva_se_inserta(mundo):
    svc.configurar_gaveta(
        _Conn(),
        _usuario(),
        1,
        2,
        GavetaConfig.model_validate({"idDenominacion": 3, "capacidad": 500}),
        "",
    )
    assert mundo.gavetas[0][0] == "ins"
