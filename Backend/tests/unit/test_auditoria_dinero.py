"""E0-05 B: el evento de cada operación de dinero se escribe en la bandeja dentro de su
transacción (ninguno de los dos queda sin el otro)."""

import ast
import json
from pathlib import Path
from typing import cast

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from app.core.config.logs import trace_id_actual
from app.core.security import operador
from app.core.security.auth import Usuario
from app.modules.transacciones.nucleo import _confirmar_auditoria

BACKEND = Path(__file__).resolve().parents[2]
SERVICIOS_DINERO = [
    "app/modules/caja/service.py",
    "app/modules/boveda/service.py",
    "app/modules/boveda/solicitudes/service.py",
]


def test_reverso_transacciones_se_ejecuta_y_audita_en_e008():
    from app.modules.aprobaciones.manejadores import registro_inicial

    operacion = registro_inicial().obtener("TRX-REVERSAR", "Transaccion")
    assert operacion.base == "cooperativa"
    assert not operacion.solicitud_directa
    assert operacion.aplicar_diferido
    assert operacion.evento_solicitud == "TRX_REVERSO_SOLICITADO"
    assert operacion.evento_ejecucion == "TRX_REVERSO_APLICADO"


def _es(item: ast.withitem, nombre: str) -> bool:
    expresion = item.context_expr
    # Ventanilla usa la transacción exterior si está aprobada y `begin()` en el
    # camino habitual; inspeccionar ambas ramas de la expresión condicional.
    opciones = (
        (expresion.body, expresion.orelse)
        if isinstance(expresion, ast.IfExp)
        else (expresion,)
    )
    return any(
        getattr(getattr(opcion, "func", None), "id", None) == nombre
        or getattr(getattr(opcion, "func", None), "attr", None) == nombre
        for opcion in opciones
    )


@pytest.mark.parametrize("ruta", SERVICIOS_DINERO)
def test_cada_operacion_de_dinero_confirma_dentro_de_su_transaccion(ruta):
    # Prueba del pipeline (criterio 6): una operación nueva con auditar() debe llamar
    # registro.confirmar(conn) dentro de su `with conn.begin()`.
    arbol = ast.parse((BACKEND / ruta).read_text(encoding="utf-8"))
    bloques = [
        n
        for n in ast.walk(arbol)
        if isinstance(n, ast.With) and any(_es(i, "auditar") for i in n.items)
    ]
    assert bloques
    sin_confirmar = []
    for bloque in bloques:
        transacciones = [
            m
            for m in ast.walk(bloque)
            if isinstance(m, ast.With) and any(_es(i, "begin") for i in m.items)
        ]
        if not any(".confirmar(" in ast.unparse(m) for m in transacciones):
            sin_confirmar.append(bloque.lineno)
    assert not sin_confirmar, (
        f"{ruta}: auditar() sin confirmar en su transacción, líneas {sin_confirmar}"
    )


class _Filas:
    def __init__(self, filas):
        self.filas = filas

    def mappings(self):
        return self

    def all(self):
        return self.filas


class _Conn:
    def __init__(self, en_transaccion=True, filas=None):
        self.en_transaccion, self.sql, self.params = en_transaccion, "", {}
        self.filas = filas or []

    def in_transaction(self):
        return self.en_transaccion

    def execute(self, sql, params):
        if str(sql).startswith("SELECT"):
            return _Filas(self.filas)
        self.sql, self.params = str(sql), params
        return None


def _usuario() -> Usuario:
    return Usuario(
        id_usuario="user_01",
        id_sesion="session_1",
        id_organizacion="org_1",
        nombre="Cajero",
        email="cajero@example.com",
        roles=("CAJERO",),
        permisos=(),
        id_agencia="001",
    )


def test_confirmar_escribe_en_la_bandeja_y_no_duplica(monkeypatch):
    registrados = []
    monkeypatch.setattr(operador.audit, "registrar", registrados.append)
    conn = _Conn()
    token = trace_id_actual.set("traza-9")
    try:
        with operador.auditar(
            "REGISTRAR_DEPOSITO",
            "Transacciones.Transaccion",
            _usuario(),
            "10.0.0.1",
            "monto=10.00",
        ) as registro:
            registro.id_registro = "55"
            registro.confirmar(conn)  # type: ignore[arg-type]
    finally:
        trace_id_actual.reset(token)
    assert (
        "Auditoria.EventoPendiente" in conn.sql
        and conn.params["codigo"] == "REGISTRAR_DEPOSITO"
    )
    contenido = json.loads(conn.params["contenido"])
    assert (
        contenido["idObjetivo"] == "55"
        and contenido["tablaAfectada"] == "Transacciones.Transaccion"
    )
    assert contenido["agencia"] == "001" and contenido["correlacion"] == "traza-9"
    assert "monto=10.00" in contenido["descripcion"]
    assert registrados == []  # el éxito ya quedó en la bandeja: no se escribe dos veces


def test_evento_de_intereses_conserva_el_actor_interno():
    conn = _Conn()
    operador.encolar_evento(
        conn,  # type: ignore[arg-type]
        codigo="CTA_INTERES_PAGADO",
        sujeto="motor-contable",
        organizacion=None,
        roles=[],
        agencia="001",
        sesion="",
        origen="",
        canal="SIS",
        tabla="Cuentas.InteresCapitalizacion",
        id_objetivo="55",
        descripcion="Se pagaron intereses de ahorro.",
        id_interno=7,
    )
    assert json.loads(conn.params["contenido"])["idInterno"] == 7


def test_escritor_no_disponible_impide_confirmar_una_transferencia(monkeypatch):
    def no_disponible():
        raise SQLAlchemyError("detalle interno que no debe salir")

    monkeypatch.setattr(operador.audit, "exigir_escritor_disponible", no_disponible)
    conn = _Conn()
    with (
        pytest.raises(HTTPException) as error,
        operador.auditar(
            "REGISTRAR_TRANSFERENCIA",
            "Transacciones.Transaccion",
            _usuario(),
            "ip",
            "transferencia",
        ) as registro,
    ):
        _confirmar_auditoria(registro, conn)  # type: ignore[arg-type]
    assert error.value.status_code == 503
    detalle = cast(object, error.value.detail)
    assert isinstance(detalle, dict)
    assert detalle["code"] == "AUDITORIA_OPERACION_NO_DISPONIBLE"
    assert "detalle interno" not in str(error.value.detail)
    assert not conn.sql


def test_equipo_y_cambios_quedan_en_la_bandeja_sin_secretos():
    conn = _Conn()
    with operador.auditar(
        "REGISTRAR_TRANSFERENCIA",
        "Transacciones.Transaccion",
        _usuario(),
        "ip",
        "transferencia",
    ) as registro:
        registro.confirmar(
            conn,  # type: ignore[arg-type]
            cambios={
                "equipo": {"canal": "VENT", "idJornada": 8},
                "antes": {"saldo": "250.00", "pin": "1234"},
                "despues": {"saldo": "100.00", "clave": "secreto"},
            },
        )
    assert json.loads(conn.params["contenido"])["cambios"] == {
        "equipo": {"canal": "VENT", "idJornada": 8},
        "antes": {"saldo": "250.00"},
        "despues": {"saldo": "100.00"},
    }


def test_confirmar_apunta_a_la_tabla_de_movimiento():
    conn = _Conn()
    with operador.auditar(
        "REGISTRAR_DOTACION", "Caja.DotacionesCaja", _usuario(), "ip", "x"
    ) as registro:
        registro.id_registro = "7"
        registro.confirmar(
            conn,  # type: ignore[arg-type]
            objetivo="Boveda.MovimientoBoveda",
            id_objetivo="900",
            cambios={"idDotacionCaja": "7"},
        )
    contenido = json.loads(conn.params["contenido"])
    assert (contenido["tablaAfectada"], contenido["idObjetivo"]) == (
        "Boveda.MovimientoBoveda",
        "900",
    )
    assert contenido["cambios"] == {"idDotacionCaja": "7"}


def test_confirmar_exige_transaccion_abierta():
    with (
        pytest.raises(RuntimeError),
        operador.auditar(
            "ABRIR_JORNADA", "Caja.JornadasCaja", _usuario(), "ip", "x"
        ) as registro,
    ):
        registro.confirmar(_Conn(en_transaccion=False))  # type: ignore[arg-type]


def test_si_la_operacion_falla_despues_se_registra_el_fallo(monkeypatch):
    registrados = []
    monkeypatch.setattr(operador.audit, "registrar", registrados.append)
    with (
        pytest.raises(ValueError),
        operador.auditar(
            "CERRAR_JORNADA", "Caja.JornadasCaja", _usuario(), "ip", "x"
        ) as registro,
    ):
        registro.confirmar(_Conn())  # type: ignore[arg-type]
        raise ValueError("la transacción se revierte con el evento")
    assert [e.resultado for e in registrados] == ["Fallido"]


def test_sin_confirmar_sigue_el_registro_directo(monkeypatch):
    registrados = []
    monkeypatch.setattr(operador.audit, "registrar", registrados.append)
    with operador.auditar("LOGIN", "x", _usuario(), "ip", "x"):
        pass
    assert [e.resultado for e in registrados] == ["Exitoso"]


def test_el_evento_lleva_los_montos_del_registro():
    from decimal import Decimal

    conn = _Conn(
        filas=[
            {
                "monto": Decimal("80.00"),
                "rolCuenta": "Origen",
                "tipo": "D",
                "montoCuenta": Decimal("80.00"),
                "saldoAnterior": Decimal("100.00"),
                "saldoPosterior": Decimal("20.00"),
            }
        ]
    )
    with operador.auditar(
        "REGISTRAR_RETIRO", "Transacciones.Transaccion", _usuario(), "ip", "x"
    ) as registro:
        registro.id_registro = "12"
        registro.confirmar(conn)  # type: ignore[arg-type]
    cambios = json.loads(conn.params["contenido"])["cambios"]
    assert cambios["monto"] == "80.00"
    assert cambios["cuentas"] == [
        {
            "rolCuenta": "Origen",
            "tipo": "D",
            "montoCuenta": "80.00",
            "saldoAnterior": "100.00",
            "saldoPosterior": "20.00",
        }
    ]


def test_montos_de_varios_movimientos_y_tabla_sin_montos():
    from decimal import Decimal

    conn = _Conn(filas=[{"monto": Decimal("5.00"), "tipo": "AjusteSobrante"}])
    assert operador.montos(conn, "Boveda.MovimientoBoveda", "1,2") == {  # type: ignore[arg-type]
        "movimientos": [{"monto": "5.00", "tipo": "AjusteSobrante"}] * 2
    }
    assert operador.montos(conn, "Boveda.BilleteSerie", "1") == {}  # type: ignore[arg-type]
    assert operador.montos(conn, "Transacciones.Transaccion", "1;DROP") == {}  # type: ignore[arg-type]


# ── ATM: listo para activar ──────────────────────────────────────────────────

SERVICIOS_ATM = [
    "app/modules/atm/retiros_service.py",
    "app/modules/atm/transferencias_service.py",
    "app/modules/atm/reversos_service.py",
]


@pytest.mark.parametrize("ruta", SERVICIOS_ATM)
def test_atm_al_activarse_exige_evento_en_la_transaccion(ruta):
    """Mientras `solicitar_*` responda «no habilitada» no hay nada que auditar; en cuanto
    se active, el servicio debe llamar confirmar_atm() (dentro de su transacción)."""
    arbol = ast.parse((BACKEND / ruta).read_text(encoding="utf-8"))
    solicitudes = [
        f
        for f in arbol.body
        if isinstance(f, ast.FunctionDef) and f.name.startswith("solicitar_")
    ]
    assert solicitudes
    pendiente = all("raise no_habilitada()" in ast.unparse(f) for f in solicitudes)
    assert pendiente or "confirmar_atm(" in ast.unparse(arbol), (
        f"{ruta}: operación de dinero ATM sin confirmar_atm()"
    )


def test_confirmar_atm_escribe_el_evento_del_terminal():
    from datetime import datetime

    from app.modules.atm.auditoria import confirmar_atm
    from app.modules.atm.session import SesionATM
    from app.modules.atm.terminal_auth import TerminalAutenticado

    sesion = SesionATM(
        jti="jti-1",
        fecha_expiracion=datetime(2030, 1, 1),
        id_atm=3,
        id_tarjeta=44,
        cuentas=(9,),
    )
    terminal = TerminalAutenticado(
        credential_id="c", codigo_atm="ATM00001", audit_user_id=1, digest=b"x"
    )
    conn = _Conn()
    confirmar_atm(conn, "retiro", sesion, terminal, 501)  # type: ignore[arg-type]
    contenido = json.loads(conn.params["contenido"])
    assert conn.params["codigo"] == "ATM_RETIRO"
    assert (contenido["canal"], contenido["sujeto"], contenido["idObjetivo"]) == (
        "ATM",
        "atm:ATM00001",
        "501",
    )
    assert (
        contenido["tablaAfectada"] == "Transacciones.Transaccion"
        and contenido["cambios"]["idAtm"] == 3
    )
    with pytest.raises(RuntimeError):
        confirmar_atm(_Conn(en_transaccion=False), "retiro", sesion, terminal, 501)  # type: ignore[arg-type]


def test_el_reverso_conserva_el_evento_de_la_regla_de_alertas(monkeypatch):
    """E8-09 cuenta REVERSAR_TRANSACCION por operador; E7-08 no puede dejarla ciega."""
    from pathlib import Path
    from unittest.mock import MagicMock, Mock

    from app.modules.aprobaciones.identidad import Actor
    from app.modules.aprobaciones.registro import Objetivo
    from app.modules.transacciones import reversos

    regla = (
        Path(__file__).resolve().parents[2]
        / "migrations/seguridad/202612041400_e809_alertas_seguridad.up.sql"
    ).read_text(encoding="utf-8")
    assert f"'{reversos.EVENTO_OPERADOR}', 'Exitoso'" in regla

    cajero = Actor("user_cajero", "org", None, 7, ("CAJERO",), frozenset(), ("001",))
    original = {"IdTransaccion": 55, "TipoTransaccion": reversos.TRANSFERENCIA}
    encolar = Mock()
    for nombre, valor in {
        "verificar_funcion": None,  # D10: bandera encendida
        "exigir_control_denominaciones": None,
        "_validar_reverso": (original, 8, None, []),
        "_cuenta_activada": None,
        "fecha_contable": 1,
        "bloquear_numeracion": True,
        "_insertar_espejo": 99,
        "_invertir_partidas": 3,
        "_confirmar_estado_original": None,
    }.items():
        monkeypatch.setattr(reversos, nombre, Mock(return_value=valor))
    monkeypatch.setattr(reversos, "encolar", encolar)
    monkeypatch.setattr(reversos.repo, "vincular_solicitud", Mock())
    motivo = Mock()
    monkeypatch.setattr(reversos.repo, "registrar_motivo_reverso", motivo)
    monkeypatch.setattr(reversos.identidad, "vigente", Mock(return_value=cajero))
    conn = MagicMock()
    reversos.Reverso().aplicar(
        conn,
        Objetivo("Transaccion", "55", "001"),
        {"motivo": "x", "id_solicitante": 7, "organizacion": "org", "ip": "127.0.0.1"},
        "user_cajero",
        901,
    )
    motivo.assert_called_once_with(conn, 99, "x")
    encolar.assert_called_once()
    assert encolar.call_args.args[:5] == (
        conn,
        "REVERSAR_TRANSACCION",
        cajero,
        901,
        "001",
    )
    assert encolar.call_args.kwargs["objetivo"] == "55"
