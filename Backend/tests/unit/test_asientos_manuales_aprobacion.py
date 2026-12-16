"""E4-04 (#383): aprobar y rechazar un asiento manual (CON-ASIENTO-MANUAL en E0-08).

Sin BD: se monkeypatchea el repositorio. Aplicar corre en la transacción de E0-08 con
el applock: vuelve a validar, asigna el número real sin cambiar la fecha, pasa las
líneas a MovimientosContables y contabiliza con saldos (usp_ContabilizarAsiento y
usp_E401_AplicarSaldos). El rechazo devuelve el asiento a BORRADOR.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import cast
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import Engine
from sqlalchemy.exc import IntegrityError

from app.modules.aprobaciones import repositorio
from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.congelacion import congelar
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.registro import Objetivo
from app.modules.aprobaciones.servicio import Servicio
from app.modules.contabilidad import asientos_manuales, repository, service

_AHORA = datetime(2026, 12, 2, 9, 30)  # se aprueba días después de crearlo
_OBJETIVO = Objetivo("AsientoContable", "7", "001")


def _cabecera(**cambios):
    fila = {
        "id_asiento_contable": 7,
        "numero_asiento": "B12",
        "estado": "PENDIENTE_APROBACION",
        "origen": "MANUAL",
        "concepto": "Provisión de vacaciones",
        "id_agencia": "001",
        "fecha_asiento": date(2026, 11, 30),
        "id_fecha_contable": 330,
    }
    return {**fila, **cambios}


def _linea(id_, cuenta, lado, monto):
    return {
        "id_movimiento_contable": id_,
        "id_cuenta_contable": cuenta,
        "codigo_cuenta": "45010505",
        "tipo_movimiento": lado,
        "monto": Decimal(monto),
        "id_transaccion": None,
        "id_agencia": "001",
    }


def _cuenta(**cambios):
    fila = {
        "Estado": True,
        "EsImputable": True,
        "CodigoCuenta": "45010505",
        "SoloAutomatica": False,
        "TieneHijas": 0,
    }
    return {**fila, **cambios}


def _error_bd(numero: int) -> IntegrityError:
    return IntegrityError(
        "EXEC ...", {}, Exception(f"[42000] mensaje ({numero}) (SQLExecDirectW)")
    )


@pytest.fixture
def repo(monkeypatch):
    """Repositorio falso: registra el orden de las llamadas."""
    estado = {
        "cabecera": _cabecera(),
        "lineas": [
            {**_linea(501, 931, "DEBITO", "150.25"), "glosa": "Vacaciones"},
            _linea(502, 1213, "CREDITO", "150.25"),
        ],
        "agencia_activa": True,
        "dia_contable": True,
        "periodo_abierto": True,
        "cuentas": {931: _cuenta(), 1213: _cuenta(CodigoCuenta="25010505")},
        "llamadas": [],
        "movimientos": [],
        "error": {},
    }
    llamadas = estado["llamadas"]

    def registrar(nombre, resultado=None):
        def funcion(*args):
            llamadas.append((nombre, *args[1:]))
            if nombre in estado["error"]:
                raise estado["error"][nombre]
            return resultado

        return funcion

    monkeypatch.setattr(service, "ahora_ecuador", lambda: _AHORA)
    monkeypatch.setattr(repository, "bloquear_contabilizacion", registrar("applock"))
    monkeypatch.setattr(
        repository,
        "bloquear_asiento",
        lambda c, i: llamadas.append(("bloquear_asiento", i)) or estado["cabecera"],
    )
    monkeypatch.setattr(
        repository, "lineas_borrador_manual", lambda c, i: estado["lineas"]
    )
    monkeypatch.setattr(
        repository, "agencia_activa", lambda c, a: estado["agencia_activa"]
    )
    monkeypatch.setattr(
        repository,
        "obtener_por_id",
        lambda c, i: {
            "id_fecha_contable": i,
            "fecha": date(2026, 11, 30),
            "es_dia_contable": estado["dia_contable"],
        },
    )
    monkeypatch.setattr(
        repository, "periodo_abierto", lambda c, f: estado["periodo_abierto"]
    )
    monkeypatch.setattr(
        repository,
        "cuentas_asiento_manual",
        lambda c, ids: {i: estado["cuentas"][i] for i in ids if i in estado["cuentas"]},
    )
    monkeypatch.setattr(
        repository,
        "generar_numero_asiento",
        registrar("generar_numero", "20261130-001-000005"),
    )
    monkeypatch.setattr(
        repository, "asignar_numero_asiento_manual", registrar("asignar_numero")
    )

    def insertar(conn, lineas):
        llamadas.append(("insertar_lineas",))
        if "insertar_lineas" in estado["error"]:
            raise estado["error"]["insertar_lineas"]
        estado["movimientos"].extend(lineas)

    monkeypatch.setattr(repository, "insertar_lineas_manuales", insertar)
    monkeypatch.setattr(repository, "contabilizar_asiento", registrar("contabilizar"))
    monkeypatch.setattr(
        repository, "volver_a_borrador_manual", registrar("volver_a_borrador", 1)
    )
    return estado


def _escrituras(repo):
    return [
        n[0]
        for n in repo["llamadas"]
        if n[0]
        in {"generar_numero", "asignar_numero", "insertar_lineas", "contabilizar"}
    ]


# ---------------------------------------------------------------------------
# Aplicar: contabilizar
# ---------------------------------------------------------------------------


def test_aprobar_contabiliza_con_numero_real_y_saldos(repo):
    asientos_manuales.contabilizar(MagicMock(), _OBJETIVO, 2)

    nombres = [n[0] for n in repo["llamadas"]]
    # applock antes que la fila; las escrituras, en este orden
    assert nombres[:2] == ["applock", "bloquear_asiento"]
    assert _escrituras(repo) == [
        "generar_numero",
        "asignar_numero",
        "insertar_lineas",
        "contabilizar",
    ]
    # El número usa la fecha del asiento (la que vio el aprobador), no la de hoy
    assert ("generar_numero", date(2026, 11, 30), "001") in repo["llamadas"]
    assert ("asignar_numero", 7, "20261130-001-000005") in repo["llamadas"]
    assert ("contabilizar", 7) in repo["llamadas"]
    assert repo["movimientos"] == [
        {
            "cuenta": 931,
            "transaccion": None,
            "agencia": "001",
            "lado": "DEBITO",
            "monto": Decimal("150.25"),
            "fecha_hora": _AHORA,
            "asiento": 7,
            "glosa": "Vacaciones",
        },
        {
            "cuenta": 1213,
            "transaccion": None,
            "agencia": "001",
            "lado": "CREDITO",
            "monto": Decimal("150.25"),
            "fecha_hora": _AHORA,
            "asiento": 7,
            "glosa": None,
        },
    ]


def test_la_huella_cambia_con_la_glosa_y_sin_ella_es_la_de_antes():
    linea = _linea(501, 931, "DEBITO", "150.25")
    antes = asientos_manuales._huella(_cabecera(), [linea])

    assert asientos_manuales._huella(_cabecera(), [{**linea, "glosa": None}]) == antes
    assert asientos_manuales._huella(_cabecera(), [{**linea, "glosa": "x"}]) != antes


def _codigo(error: pytest.ExceptionInfo) -> str:
    assert isinstance(error.value, HTTPException)
    return cast(dict[str, str], error.value.detail)["code"]


@pytest.mark.parametrize(
    ("cambio", "codigo"),
    [
        (
            {"cuentas": {931: _cuenta(Estado=False), 1213: _cuenta()}},
            "CUENTA_CONTABLE_NO_HABILITADA",
        ),
        (
            {"cuentas": {931: _cuenta(EsImputable=False), 1213: _cuenta()}},
            "CUENTA_CONTABLE_NO_HABILITADA",
        ),
        (
            {"cuentas": {931: _cuenta(TieneHijas=1), 1213: _cuenta()}},
            "CUENTA_CONTABLE_NO_HABILITADA",
        ),
        (
            {"cuentas": {931: _cuenta(SoloAutomatica=True), 1213: _cuenta()}},
            "CUENTA_SOLO_AUTOMATICA",
        ),
        ({"dia_contable": False}, "PERIODO_CONTABLE_NO_ABIERTO"),
        ({"periodo_abierto": False}, "PERIODO_CONTABLE_NO_ABIERTO"),
        ({"agencia_activa": False}, "AGENCIA_INVALIDA"),
        ({"lineas": []}, "ASIENTO_NO_CUADRA"),
    ],
    ids=[
        "cuenta-inactiva",
        "cuenta-no-imputable",
        "cuenta-con-subcuentas",
        "solo-automatica",
        "dia-no-contable",
        "mes-cerrado",
        "agencia-inactiva",
        "sin-lineas",
    ],
)
def test_al_aprobar_se_vuelve_a_validar_todo(repo, cambio, codigo):
    # Lo que cambió mientras el asiento esperaba la aprobación
    repo.update(cambio)

    with pytest.raises(HTTPException) as error:
        asientos_manuales.contabilizar(MagicMock(), _OBJETIVO, 2)

    assert _codigo(error) == codigo
    assert _escrituras(repo) == []


@pytest.mark.parametrize(
    "cabecera",
    [None, _cabecera(estado="BORRADOR"), _cabecera(estado="CONTABILIZADO")],
    ids=["inexistente", "borrador", "contabilizado"],
)
def test_aprobar_un_asiento_que_ya_no_esta_pendiente_es_409(repo, cabecera):
    repo["cabecera"] = cabecera

    with pytest.raises(HTTPException) as error:
        asientos_manuales.contabilizar(MagicMock(), _OBJETIVO, 2)

    assert _codigo(error) == "SOLICITUD_DESACTUALIZADA"
    assert _escrituras(repo) == []


@pytest.mark.parametrize(
    ("paso", "numero", "codigo"),
    [
        ("insertar_lineas", 56008, "CUENTA_CONTABLE_NO_HABILITADA"),
        ("insertar_lineas", 56328, "CUENTA_CONTABLE_NO_HABILITADA"),
        ("insertar_lineas", 56312, "CUENTA_SOLO_AUTOMATICA"),
        ("asignar_numero", 56007, "PERIODO_CONTABLE_NO_ABIERTO"),
        ("asignar_numero", 56110, "DIA_CERRADO"),  # E4-06: día cerrado o en cierre
        ("contabilizar", 56110, "DIA_CERRADO"),
        ("contabilizar", 51403, "ASIENTO_NO_CUADRA"),
        ("generar_numero", 51304, "DB_51304"),  # secuencial diario agotado
    ],
)
def test_errores_de_la_base_al_contabilizar(repo, paso, numero, codigo):
    repo["error"][paso] = _error_bd(numero)

    with pytest.raises(HTTPException) as error:
        asientos_manuales.contabilizar(MagicMock(), _OBJETIVO, 2)

    assert _codigo(error) == codigo


# ---------------------------------------------------------------------------
# Descarte: rechazo o cancelación
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("estado", ["Rechazada", "Cancelada"])
def test_rechazo_devuelve_el_asiento_a_borrador(repo, estado):
    fila = {
        "TipoObjetivo": "AsientoContable",
        "IdObjetivo": "7",
        "IdAgencia": "001",
        "Estado": estado,
        "Comentario": "Falta el soporte de la provisión",
        "IdInternoResolutor": 2,
    }

    asientos_manuales.descartar(MagicMock(), fila)

    assert repo["llamadas"] == [("volver_a_borrador", 7)]


def test_rechazo_de_un_objetivo_invalido_no_toca_asientos(repo):
    fila = {"TipoObjetivo": "Cuenta", "IdObjetivo": "7", "IdAgencia": "001"}

    with pytest.raises(HTTPException):
        asientos_manuales.descartar(MagicMock(), fila)

    assert repo["llamadas"] == []


def test_operacion_aplica_con_aprobador_y_descarta():
    operacion = registro_inicial().obtener("CON-ASIENTO-MANUAL", "AsientoContable")

    assert operacion.aplicar_con_aprobador is asientos_manuales.contabilizar
    assert operacion.validar_aprobador is asientos_manuales.validar_aprobador
    assert operacion.aplicar_descarte is asientos_manuales.descartar
    assert operacion.cancelar_por_revocacion is False
    assert operacion.evento_ejecucion == "CON_ASIENTO_MANUAL_CONTABILIZADO"


# ---------------------------------------------------------------------------
# De punta a punta con el servicio de E0-08: todo o nada
# ---------------------------------------------------------------------------


def _fila_aprobada(version: str) -> dict:
    contenido = congelar(
        {
            "cambio": {"idAsientoContable": 7},
            "antes": {"estado": "PENDIENTE_APROBACION"},
            "despues": {"estado": "CONTABILIZADO"},
            "version": version,
        }
    )
    return {
        "IdSolicitud": 900,
        "IdOrganizacion": "org_prueba",
        "CodigoTransaccion": "CON-ASIENTO-MANUAL",
        "TipoObjetivo": "AsientoContable",
        "IdObjetivo": "7",
        "IdAgencia": "001",
        "Contenido": contenido.texto,
        "HashContenido": contenido.huella,
        "VersionObjetivo": version,
        "Estado": "Aprobada",
        "SolicitadoPor": "user_contador",
        "ResueltoPor": "user_supervisor",
        "NombreResolutor": None,
        "IdInternoResolutor": 2,
    }


_APROBADOR = Actor(
    "user_supervisor",
    "org_prueba",
    None,
    2,
    ("SUPERVISOR",),
    frozenset({"con-plantilla-aprobar"}),
    ("001",),
)
_CONTEXTO = ContextoAuditoria("sesion", "127.0.0.1", "traza")


def _ejecutar(repo, monkeypatch):
    version = asientos_manuales.AprobacionAsientoManual().version(
        MagicMock(), _OBJETIVO
    )
    repo["llamadas"].clear()
    fila = _fila_aprobada(version)
    monkeypatch.setattr(repositorio, "obtener", lambda *a, **k: dict(fila))
    seguridad = MagicMock()
    cooperativa = MagicMock()
    conn = cooperativa.begin.return_value.__enter__.return_value
    conn.execute.return_value.scalar_one.return_value = 0  # applock de E0-08
    conn.execute.return_value.scalar.return_value = None  # sin comprobante previo
    servicio = Servicio(
        cast(Engine, seguridad), cast(Engine, cooperativa), registro_inicial()
    )
    return servicio, cooperativa, conn, seguridad


def _sql(conn) -> list[str]:
    return [" ".join(str(c.args[0]).split()) for c in conn.execute.call_args_list]


def test_e008_ejecuta_la_aprobacion_con_comprobante_y_evento(repo, monkeypatch):
    servicio, cooperativa, conn, _ = _ejecutar(repo, monkeypatch)

    resultado = servicio.ejecutar(900, "org_prueba", _APROBADOR, _CONTEXTO)

    assert resultado == {"idSolicitud": 900, "estado": "Ejecutada"}
    assert _escrituras(repo)[-1] == "contabilizar"
    sql = _sql(conn)
    assert any("INSERT Seguridad.AprobacionAplicada" in s for s in sql)
    evento = [
        c.args[1]
        for c in conn.execute.call_args_list
        if "Auditoria.EventoPendiente" in str(c.args[0])
    ]
    assert evento and evento[0]["codigo"] == "CON_ASIENTO_MANUAL_CONTABILIZADO"
    # Una sola transacción de cooperativa para todo
    assert cooperativa.begin.call_count == 1


def test_si_falla_a_mitad_no_queda_nada_aplicado(repo, monkeypatch):
    # La cuenta se deshabilitó en la base: el trigger rechaza la segunda línea
    repo["error"]["insertar_lineas"] = _error_bd(56008)
    servicio, cooperativa, conn, seguridad = _ejecutar(repo, monkeypatch)

    with pytest.raises(HTTPException) as error:
        servicio.ejecutar(900, "org_prueba", _APROBADOR, _CONTEXTO)

    assert _codigo(error) == "CUENTA_CONTABLE_NO_HABILITADA"
    # El número ya se había asignado dentro de la transacción...
    assert "asignar_numero" in _escrituras(repo)
    assert "contabilizar" not in _escrituras(repo)
    # ...que sale con la excepción: SQLAlchemy la revierte completa
    salida = cooperativa.begin.return_value.__exit__.call_args_list[0].args
    assert salida[0] is HTTPException
    # E0-08 confirma bajo el bloqueo, en otra transacción, que no hay comprobante
    # antes de cerrar la solicitud como Fallida.
    assert cooperativa.begin.call_count == 2
    assert not any("INSERT Seguridad.AprobacionAplicada" in s for s in _sql(conn))
    # La solicitud queda Fallida (EnCurso = 0): el asiento vuelve a BORRADOR al
    # siguiente intento
    fallida = [
        c.args[1]
        for c in seguridad.begin.return_value.__enter__.return_value.execute.call_args_list
        if "Estado='Fallida'" in str(c.args[0])
    ]
    assert fallida == [{"id": 900, "error": "CUENTA_CONTABLE_NO_HABILITADA"}]


def test_e008_rechaza_aplicar_si_el_asiento_cambio(repo, monkeypatch):
    servicio, _, _, _ = _ejecutar(repo, monkeypatch)
    repo["lineas"] = [repo["lineas"][0]]  # cambió después de la solicitud

    with pytest.raises(HTTPException) as error:
        servicio.ejecutar(900, "org_prueba", _APROBADOR, _CONTEXTO)

    assert _codigo(error) == "SOLICITUD_DESACTUALIZADA"
    assert _escrituras(repo) == []


# ---------------------------------------------------------------------------
# Repositorio: número real y saldos
# ---------------------------------------------------------------------------


def test_repositorio_asigna_solo_el_numero():
    conexion = MagicMock()
    conexion.execute.return_value.rowcount = 1

    repository.asignar_numero_asiento_manual(conexion, 7, "20261130-001-000005")

    sql = " ".join(str(conexion.execute.call_args.args[0]).split())
    assert "SET NumeroAsiento = :numero WHERE" in sql
    assert "FechaAsiento" not in sql and "IdFechaContable" not in sql
    assert "Estado = 'PENDIENTE_APROBACION' AND Origen = 'MANUAL'" in sql
    conexion.execute.return_value.rowcount = 0
    with pytest.raises(RuntimeError):
        repository.asignar_numero_asiento_manual(conexion, 7, "x")


def test_repositorio_genera_el_numero_con_el_procedimiento(monkeypatch):
    capturado = {}

    def ejecutar(conn, lote, parametros):
        capturado.update(lote=lote, parametros=parametros)
        return {"numero": "20261130-001-000005"}

    monkeypatch.setattr(repository, "ejecutar_con_salidas", ejecutar)

    numero = repository.generar_numero_asiento(MagicMock(), date(2026, 11, 30), "001")

    assert numero == "20261130-001-000005"
    assert "EXEC Contabilidad.usp_GenerarNumeroAsiento" in capturado["lote"]
    assert capturado["parametros"] == (date(2026, 11, 30), "001")


def test_contabilizar_mueve_los_saldos_como_el_motor():
    # Sin usp_E401_AplicarSaldos el asiento queda CONTABILIZADO sin mover los saldos
    conexion = MagicMock()

    repository.contabilizar_asiento(conexion, 7)

    contabilizar, saldos = conexion.execute.call_args_list
    assert "EXEC Contabilidad.usp_ContabilizarAsiento" in str(contabilizar.args[0])
    assert "EXEC Contabilidad.usp_E401_AplicarSaldos" in str(saldos.args[0])
    assert contabilizar.args[1] == {"id": 7}
    assert saldos.args[1] == {"id": 7}
