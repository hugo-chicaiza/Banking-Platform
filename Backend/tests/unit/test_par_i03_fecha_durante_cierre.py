"""PAR-I03 (#868): una operación no se rechaza por el cierre, toma el día siguiente.

Sin BD. La carrera contra el cierre real está en `integration/test_e401_matriz_sql.py`.
"""

import ast
from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import cast
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException

from app.core.database.entidad import ENTIDAD_SQL
from app.modules.contabilidad import asientos, repository, service
from app.modules.transacciones import nucleo

_AHORA = datetime(2026, 12, 28, 18, 59)
_MODULOS = Path(service.__file__).parents[1]


def _conexion(*, en_transaccion: bool = True) -> MagicMock:
    conn = MagicMock()
    conn.in_transaction.return_value = en_transaccion
    return conn


def _sql(conn: MagicMock) -> str:
    return " ".join(str(conn.execute.call_args.args[0]).split())


# ---------------------------------------------------------------------------
# Contabilidad: fijar y reservar el día
# ---------------------------------------------------------------------------


def test_fijar_la_fecha_exige_la_transaccion_de_la_operacion(monkeypatch):
    fijar = Mock()
    monkeypatch.setattr(repository, "fijar_dia_contable", fijar)

    with pytest.raises(RuntimeError, match="dentro de la transacción"):
        service.fijar_fecha_contable(_conexion(en_transaccion=False), _AHORA)

    fijar.assert_not_called()


def test_fijar_la_fecha_convierte_la_hora_a_la_de_ecuador(monkeypatch):
    fijar = Mock(return_value=331)
    monkeypatch.setattr(repository, "fijar_dia_contable", fijar)
    conn = _conexion()

    con_zona = datetime(2026, 12, 28, 23, 59, tzinfo=UTC)

    assert service.fijar_fecha_contable(conn, con_zona) == 331
    fijar.assert_called_once_with(conn, _AHORA)


def test_sin_un_dia_abierto_en_el_calendario_responde_500(monkeypatch):
    monkeypatch.setattr(repository, "fijar_dia_contable", lambda *_: None)

    with pytest.raises(HTTPException) as error:
        service.fijar_fecha_contable(_conexion(), _AHORA)

    assert error.value.status_code == 500
    detalle = cast(dict[str, str], error.value.detail)
    assert detalle["code"] == "CALENDARIO_SIN_FECHA"


def test_la_fecha_actual_para_registrar_devuelve_la_fila_del_dia_fijado(monkeypatch):
    monkeypatch.setattr(service, "ahora_ecuador", lambda: _AHORA)
    monkeypatch.setattr(repository, "fijar_dia_contable", lambda *_: 331)
    monkeypatch.setattr(
        repository, "obtener_por_id", lambda _, i: {"id_fecha_contable": i}
    )

    assert service.fijar_fecha_contable_actual(_conexion()) == {
        "id_fecha_contable": 331
    }


def test_la_operacion_y_el_cierre_bloquean_el_mismo_dia():
    operacion, cierre = _conexion(), _conexion()

    repository.fijar_dia_contable(operacion, _AHORA)
    repository.bloquear_dia_contable(cierre, 331)

    # La operación no espera nunca; el cierre espera a las que ya fijaron el día
    assert "@LockMode = 'Shared'" in _sql(operacion)
    assert "@LockTimeout = 0;" in _sql(operacion)
    assert "@LockMode = 'Exclusive'" in _sql(cierre)
    assert "@LockTimeout = 10000;" in _sql(cierre)
    clave = f"CONCAT(N'Contabilidad.DiaContable:', {ENTIDAD_SQL}, N':', @id);"
    for consulta in (_sql(operacion), _sql(cierre)):
        assert clave in consulta.replace("CAST(:id AS int)", "@id")
        assert "@LockOwner = 'Transaction'" in consulta


# ---------------------------------------------------------------------------
# Contabilidad: el asiento contrario de un reverso
# ---------------------------------------------------------------------------


@pytest.fixture
def reverso(monkeypatch) -> dict[str, Mock]:
    """`asientos.reversar` hasta que pide la fila del día, que es donde se detiene."""
    dobles = {
        "fijar_dia_contable": Mock(return_value=332),
        "fecha_de_transaccion": Mock(return_value=331),
        "obtener_por_id": Mock(return_value=None),
    }
    for nombre, doble in dobles.items():
        monkeypatch.setattr(repository, nombre, doble)
    monkeypatch.setattr(repository, "bloquear_contabilizacion", Mock())
    monkeypatch.setattr(repository, "movimientos_asiento", Mock(return_value=[]))
    monkeypatch.setattr(service, "ahora_ecuador", lambda: _AHORA)
    return dobles


@pytest.mark.parametrize(
    ("espejo", "dia"),
    [pytest.param(88, 331, id="con espejo"), pytest.param(None, 332, id="sin espejo")],
)
def test_el_reverso_usa_el_dia_de_su_espejo_o_fija_el_suyo(reverso, espejo, dia):
    conn = _conexion()
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = {
        "IdTipoAsiento": 3,
        "IdAgencia": "001",
        "IdConceptoContable": 1,
        "Origen": "CAJA",
        "Estado": "CONTABILIZADO",
        "IdAsientoReversion": None,
        "IdTransaccion": 87 if espejo else None,
    }

    with pytest.raises(HTTPException) as error:
        asientos.reversar(
            conn,
            10,
            "Error de digitación",
            actor=3,
            id_transaccion_reverso=espejo,
            id_transaccion_original=87 if espejo else None,
        )

    detalle = cast(dict[str, str], error.value.detail)
    assert detalle["code"] == "PERIODO_CONTABLE_NO_ABIERTO"
    reverso["obtener_por_id"].assert_called_once_with(conn, dia)
    assert reverso["fijar_dia_contable"].called is (espejo is None)
    assert reverso["fecha_de_transaccion"].called is (espejo is not None)


# ---------------------------------------------------------------------------
# Núcleo de transacciones
# ---------------------------------------------------------------------------


def _peticion() -> nucleo.Peticion:
    peticion = nucleo.Peticion(Mock(), 7, "ip", "clave", b"huella")
    peticion.fecha_hora = _AHORA
    return peticion


@pytest.mark.parametrize(
    ("prevalidacion", "dia"),
    [
        pytest.param(False, 332, id="al registrar"),
        pytest.param(True, 331, id="al consultar"),
    ],
)
def test_el_nucleo_fija_el_dia_al_registrar_y_solo_lo_lee_al_consultar(
    monkeypatch, prevalidacion, dia
):
    leer, fijar = Mock(return_value=331), Mock(return_value=332)
    monkeypatch.setattr(service, "resolver_id_fecha_contable", leer)
    monkeypatch.setattr(service, "fijar_fecha_contable", fijar)
    # Lo siguiente que hace `_validar` es leer el tipo: ahí se detiene
    monkeypatch.setattr(nucleo, "tipo_configurado", Mock(side_effect=LookupError))
    adaptador = Mock(spec=nucleo.AdaptadorCanal)
    conn, peticion = _conexion(), _peticion()

    with pytest.raises(LookupError):
        nucleo._validar(
            conn,
            adaptador,
            peticion,
            "Deposito",
            3,
            8,
            Decimal("20.00"),
            prevalidacion=prevalidacion,
        )

    assert peticion.id_fecha_contable == dia
    usado, otro = (leer, fijar) if prevalidacion else (fijar, leer)
    usado.assert_called_once_with(conn, _AHORA)
    otro.assert_not_called()


def test_el_rechazo_fija_su_propio_dia(monkeypatch):
    """Al revertir la operación se suelta su día: el rechazo no reutiliza el anterior."""
    pasos: list[str] = []
    adaptador = Mock(spec=nucleo.AdaptadorCanal)
    adaptador.tabla_auditoria = "Transacciones.Transaccion"
    adaptador.detalle.return_value = "canal=CAJA"
    adaptador.recuperar_sin_fila.side_effect = lambda _: pasos.append("recuperar")
    peticion = _peticion()
    peticion.id_canal = 3
    peticion.id_fecha_contable = 331

    def fijar(_conn, fecha_hora):
        assert fecha_hora == _AHORA
        pasos.append("fijar")
        return 332

    def insertar(_conn, _adaptador, recibida, *_):
        pasos.append(f"insertar:{recibida.id_fecha_contable}")
        return 90

    auditoria = MagicMock()
    auditoria.return_value.__exit__.return_value = False
    monkeypatch.setattr(nucleo, "auditar", auditoria)
    monkeypatch.setattr(nucleo, "_confirmar_auditoria", Mock())
    monkeypatch.setattr(nucleo.repository, "buscar_por_clave", lambda *_: None)
    monkeypatch.setattr(nucleo, "fijar_fecha_contable", fijar)
    monkeypatch.setattr(nucleo, "_insertar", insertar)
    monkeypatch.setattr(nucleo.idempotencia, "guardar_rechazo", Mock())
    monkeypatch.setattr(nucleo.eventos, "rechazo", Mock())
    conn = _conexion()
    conn.begin.return_value.__exit__.return_value = False
    error = HTTPException(409, "Fondos insuficientes")

    with (
        pytest.raises(HTTPException) as recibido,
        nucleo._persistir_rechazo(
            conn, adaptador, peticion, "Retiro", 8, Decimal("20.00")
        ),
    ):
        raise nucleo.Rechazo(error, "51")

    assert recibido.value is error
    assert pasos == ["recuperar", "fijar", "insertar:332"]


# ---------------------------------------------------------------------------
# Ningún módulo registra con una fecha solo consultada
# ---------------------------------------------------------------------------

_CONSULTAN = {
    "fecha_contable",
    "id_fecha_contable",
    "obtener_fecha_contable_actual",
    "resolver_id_fecha_contable",
}
_REGISTRAN = {
    "DatosAsiento",
    "OperacionContable",
    "contabilizar",
    "generar_asiento",
    "insertar_movimiento_caja",
    "insertar_transaccion",
    "numerar_transaccion",
    "registrar_dotacion",
}


def _registran_sin_fijar(codigo: str) -> Iterator[str]:
    for funcion in ast.walk(ast.parse(codigo)):
        if not isinstance(funcion, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        llamadas = {
            getattr(nodo.func, "attr", getattr(nodo.func, "id", ""))
            for nodo in ast.walk(funcion)
            if isinstance(nodo, ast.Call)
        }
        if llamadas & _CONSULTAN and llamadas & _REGISTRAN:
            yield funcion.name


def test_quien_registra_en_un_dia_contable_lo_fija():
    pendientes = [
        f"{archivo.relative_to(_MODULOS)}: {funcion}"
        for archivo in sorted(_MODULOS.rglob("*.py"))
        for funcion in _registran_sin_fijar(archivo.read_text(encoding="utf-8"))
    ]

    assert pendientes == [], (
        "Estas funciones registran con una fecha contable solo consultada; usa "
        "fijar_fecha_contable (AC-02-fecha-contable.md)."
    )


@pytest.mark.parametrize(
    ("lectura", "senalada"),
    [("resolver_id_fecha_contable", True), ("fijar_fecha_contable", False)],
)
def test_la_revision_distingue_consultar_de_fijar(lectura, senalada):
    codigo = (
        "def pagar(conn):\n"
        f"    dia = service.{lectura}(conn, ahora)\n"
        "    generar_asiento(conn, OperacionContable(dia))\n"
    )

    assert list(_registran_sin_fijar(codigo)) == (["pagar"] if senalada else [])
