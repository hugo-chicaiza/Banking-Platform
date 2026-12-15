"""CAJ-10: series de billetes en el mismo acto de todo ingreso de efectivo de ventanilla.

Sobre una copia desechable del laboratorio E7 (la de E7-10), con transacciones reales:

- política `CAJ_SERIES_DENOMINACIONES` de 100, sin política y con otra denominación;
- depósito: validación antes de confirmar, registro en la misma transacción, series
  normalizadas, repetidas sin distinguir mayúsculas, tope, idempotencia y concurrencia;
- rollback completo si el registro de series falla después del movimiento de caja;
- aporte (E7-10): rechazado entero sin la migración 202612141900 y registrado con ella;
- reverso (E7-08): las series se conservan y el billete puede volver a circular.

La denominación de 100 se crea solo en la copia; ningún dato del laboratorio cambia.
"""

from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from typing import Any, cast
from uuid import uuid4

import pyodbc
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, text

from app.modules.aprobaciones import identidad
from app.modules.aprobaciones import router as rutas_aprobaciones
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.registro import Objetivo
from app.modules.aprobaciones.servicio import Servicio
from app.modules.caja import service
from app.modules.caja.schemas import Desglose
from app.modules.transacciones import nucleo, reversos
from tests.caja_contexto import usuario
from tests.integration.test_caj10_series_parametrizadas_sql_local import politica
from tests.integration.test_e710_sql_local import (
    CAJERO,
    EntornoReverso,
    _app,
    _copia_desechable,
    _entorno_reverso,
    _pyodbc,
    _script,
    pytestmark,
)
from tests.sesion import simular_sesion

__all__ = ["pytestmark"]

RAIZ = Path(__file__).resolve().parents[2]
CAJ10 = RAIZ / "migrations/cooperativa/202612091800_caj10_series_parametrizadas"
INGRESOS = RAIZ / "migrations/cooperativa/202612141900_caj10_series_ingresos"
HUELLA_CAJ10 = "F8E9BDF229A370E7C84CE06584FE3AF5F5CFB7503F30EEF9758677E4E2DBE32C"
HUELLA_INGRESOS = "81F3BA72A43E06F3633BA9D350D5868B80F97F292F03B541AC6647380A7DD4C5"
# Las mismas versiones tras una importación BACPAC: el módulo pierde el salto de línea
# final (después de END;); el resto del texto es idéntico.
HUELLA_CAJ10_BACPAC = "401CFD69A16302595B035BF7943B6E2FE9B8B1201D97451EC541AB7D18C320CA"
HUELLA_INGRESOS_BACPAC = (
    "20E0E36E9787151F3C3868AC0F252A8CB46063940C6A872C3BDE8AEE556B645D"
)
ESTADO = text("""
    SELECT (SELECT COUNT(*) FROM Transacciones.Transaccion),
           (SELECT COUNT(*) FROM Cuentas.MovimientoTransaccion),
           (SELECT COUNT(*) FROM Caja.MovimientosCaja),
           (SELECT COUNT(*) FROM Caja.MovimientoCajaDenominacion),
           (SELECT COUNT(*) FROM Contabilidad.AsientoContable),
           (SELECT COUNT(*) FROM Contabilidad.MovimientosContables),
           (SELECT COUNT(*) FROM Boveda.BilleteSerie),
           (SELECT ISNULL(SUM(CONVERT(bigint, UltimoNumero)), 0)
              FROM Transacciones.SecuenciaComprobante),
           (SELECT SUM(Saldo) FROM Cuentas.Cuenta)
""")
HUELLA_PROC = text("""
    SELECT CONVERT(char(64), HASHBYTES('SHA2_256', CONVERT(varbinary(max),
        REPLACE(OBJECT_DEFINITION(OBJECT_ID(N'Boveda.usp_RegistrarSeriesBilletes')),
                NCHAR(13), N''))), 2)
""")


@pytest.fixture
def copia() -> Iterator[str]:
    yield from _copia_desechable("CooperativaDB_E7_Actual_Lab", "CooperativaDB_SER_Lab")


@pytest.fixture
def seguridad_copia() -> Iterator[str]:
    yield from _copia_desechable("SeguridadDB_E7_Actual_Lab", "SeguridadDB_SER_Lab")


class Lab:
    def __init__(self, e: EntornoReverso, copia: str, cliente: TestClient) -> None:
        self.e = e
        self.copia = copia
        self.motor: Engine = e.motor
        self.cliente = cliente
        with self.motor.begin() as conn:
            conn.execute(
                text("""
                INSERT Catalogo.Denominacion (TipoPieza, Valor, Descripcion, Estado,
                                              FechaRegistro)
                VALUES ('Billete', 100, 'Billete de prueba de series', 'A',
                        SYSDATETIME())
            """)
            )
            self.b100 = int(
                conn.scalar(
                    text(
                        "SELECT IdDenominacion FROM Catalogo.Denominacion "
                        "WHERE Valor=100 AND TipoPieza='Billete' AND Estado='A'"
                    )
                )
            )
            self.ahorro = int(
                conn.scalar(
                    text(
                        "SELECT IdCuenta FROM Cuentas.Cuenta "
                        "WHERE NumeroCuenta='E7LAB-CUENTA'"
                    )
                )
            )
        self.b10 = e.denominacion
        with closing(_pyodbc(copia)) as conn:
            _script(conn, Path(f"{CAJ10}.up.sql"))

    def politica(self, valor: str | None) -> None:
        with self.motor.begin() as conn:
            if valor is None:
                conn.execute(
                    text("""
                    UPDATE v SET Estado='C' FROM Parametros.ParametroValor v
                    JOIN Parametros.Parametro p ON p.IdParametro=v.IdParametro
                    WHERE p.Clave='CAJ_SERIES_DENOMINACIONES'
                """)
                )
            else:
                politica(conn, valor, "001")

    def migrar_ingresos(self, direccion: str = "up") -> None:
        with closing(_pyodbc(self.copia)) as conn:
            _script(conn, Path(f"{INGRESOS}.{direccion}.sql"))

    def reescribir_proc(self, transformar: Callable[[str], str]) -> None:
        """Vuelve a crear el procedimiento con su propia definición transformada."""
        with closing(_pyodbc(self.copia)) as conn:
            cursor = conn.cursor()
            actual = cursor.execute(
                "SELECT OBJECT_DEFINITION(OBJECT_ID(N'Boveda.usp_RegistrarSeriesBilletes'))"
            ).fetchval()
            # SQL Server guarda CREATE OR ALTER como «CREATE   PROCEDURE».
            assert actual.startswith("CREATE   PROCEDURE ")
            nuevo = transformar(actual).replace(
                "CREATE   PROCEDURE", "CREATE OR ALTER PROCEDURE", 1
            )
            cursor.execute(nuevo)
            conn.commit()

    def importar_como_bacpac(self) -> None:
        self.reescribir_proc(str.rstrip)

    def huella_proc(self) -> str:
        with self.motor.connect() as conn:
            return str(conn.scalar(HUELLA_PROC))

    def estado(self) -> tuple:
        with self.motor.connect() as conn:
            return tuple(conn.execute(ESTADO).one())

    def series(self, id_transaccion: int) -> list[tuple[int, str, str]]:
        with self.motor.connect() as conn:
            return [
                (int(f.IdDenominacion), f.NumeroSerie, f.Estado)
                for f in conn.execute(
                    text(
                        "SELECT IdDenominacion, NumeroSerie, Estado "
                        "FROM Boveda.BilleteSerie WHERE IdTransaccion=:id "
                        "ORDER BY NumeroSerie"
                    ),
                    {"id": id_transaccion},
                )
            ]

    def cuerpo(
        self,
        desglose: list[tuple[int, int]],
        piezas: list[tuple[int, list[str]]] | None = None,
        *,
        cuenta: int | None = None,
        registro: str | None = None,
        depositante: bool = False,
    ) -> dict[str, Any]:
        valores = {self.b100: 100, self.b10: 10}
        datos: dict[str, Any] = {
            "idCuenta": cuenta or self.ahorro,
            "monto": f"{sum(valores[d] * c for d, c in desglose)}.00",
            "registroUnico": registro or uuid4().hex[:12].upper(),
            "desglose": [{"idDenominacion": d, "cantidad": c} for d, c in desglose],
        }
        if piezas is not None:
            datos["piezas"] = [
                {"idDenominacion": d, "cantidadDeclarada": len(s), "series": s}
                for d, s in piezas
            ]
        if depositante:
            datos["depositante"] = {"rol": "Titular", "idCliente": self.e.titular}
        return datos

    def depositar(self, cuerpo: dict[str, Any]):
        return self.cliente.post(
            f"/caja/jornadas/{self.e.jornada}/depositos", json=cuerpo
        )

    def aportar(self, cuerpo: dict[str, Any]):
        return self.cliente.post(
            f"/caja/jornadas/{self.e.jornada}/aportes", json=cuerpo
        )

    def sin_efectos(self, antes: tuple, respuesta, status: int, codigo: str) -> None:
        assert respuesta.status_code == status, respuesta.text
        assert respuesta.json()["code"] == codigo
        assert self.estado() == antes


@pytest.fixture
def lab(
    copia: str, seguridad_copia: str, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Lab]:
    e = _entorno_reverso(copia, seguridad_copia, monkeypatch)
    try:
        with TestClient(_app(monkeypatch, e.motor)) as cliente:
            yield Lab(e, copia, cliente)
    finally:
        e.motor.dispose()
        e.seguridad.dispose()


def _serie() -> str:
    return f"QA{uuid4().hex[:12]}".lower()


def test_politica_de_100_exige_series_en_el_acto_y_las_registra(lab: Lab) -> None:
    lab.politica('["100.00"]')
    desglose = [(lab.b100, 2), (lab.b10, 1)]

    # La prevalidación informa qué billetes exigen serie y no las pide todavía.
    cuerpo = lab.cuerpo(desglose)
    del cuerpo["registroUnico"]
    previa = lab.cliente.post(
        f"/caja/jornadas/{lab.e.jornada}/operaciones/prevalidacion",
        json={**cuerpo, "tipo": "Deposito"},
    )
    assert previa.status_code == 200, previa.text
    assert previa.json()["denominacionesConSerie"] == [lab.b100]

    antes = lab.estado()
    # Sin series, con series incompletas o de otra denominación: nada se registra.
    lab.sin_efectos(
        antes, lab.depositar(lab.cuerpo(desglose)), 409, "SERIES_EFECTIVO_NO_COINCIDEN"
    )
    lab.sin_efectos(
        antes,
        lab.depositar(lab.cuerpo(desglose, [(lab.b100, [_serie()])])),
        409,
        "SERIES_EFECTIVO_NO_COINCIDEN",
    )
    lab.sin_efectos(
        antes,
        lab.depositar(
            lab.cuerpo(
                desglose, [(lab.b100, [_serie(), _serie()]), (lab.b10, [_serie()])]
            )
        ),
        409,
        "SERIES_EFECTIVO_NO_COINCIDEN",
    )
    # Repetidas sin distinguir mayúsculas: rechazo de entrada.
    repetida = lab.depositar(lab.cuerpo(desglose, [(lab.b100, ["ab12", "AB12"])]))
    assert repetida.status_code == 400, repetida.text
    assert repetida.json()["code"] == "DATOS_INVALIDOS"
    assert lab.estado() == antes

    # Completas: se registran normalizadas en la misma transacción del depósito.
    series = [_serie(), _serie()]
    registro = uuid4().hex[:12].upper()
    cuerpo = lab.cuerpo(desglose, [(lab.b100, series)], registro=registro)
    hecho = lab.depositar(cuerpo)
    assert hecho.status_code == 201, hecho.text
    assert hecho.json()["denominacionesConSerie"] == [lab.b100]
    id_tx = hecho.json()["idTransaccion"]
    assert lab.series(id_tx) == sorted(
        (lab.b100, s.upper(), "REGISTRADO") for s in series
    )
    despues = lab.estado()

    # Reintento con las mismas series (otro orden y mayúsculas): la misma operación.
    otra_forma = lab.cuerpo(
        desglose, [(lab.b100, [s.upper() for s in reversed(series)])], registro=registro
    )
    repetido = lab.depositar(otra_forma)
    assert repetido.status_code == 200, repetido.text
    assert repetido.headers["Idempotent-Replay"] == "true"
    assert repetido.json()["idTransaccion"] == id_tx
    assert lab.estado() == despues
    # Con otras series, la clave ya usada se rechaza.
    distinto = lab.cuerpo(
        desglose, [(lab.b100, [_serie(), _serie()])], registro=registro
    )
    lab.sin_efectos(despues, lab.depositar(distinto), 409, "REGISTRO_UNICO_REUTILIZADO")

    # Los billetes de 10 no exigen serie con esta política.
    solo_diez = lab.depositar(lab.cuerpo([(lab.b10, 3)]))
    assert solo_diez.status_code == 201, solo_diez.text
    assert lab.series(solo_diez.json()["idTransaccion"]) == []


def test_tope_de_series_se_aplica_antes_de_registrar(lab: Lab) -> None:
    lab.politica('["100.00"]')
    antes = lab.estado()
    exceso = lab.cuerpo([(lab.b100, service.MAX_SERIES_BILLETES + 1)], depositante=True)
    r = lab.depositar(exceso)
    assert r.status_code == 422, r.text
    assert r.json()["code"] == "LIMITE_SERIES_SUPERADO"
    # Diseño previo de E7-01: este código se registra como operación Rechazada (05),
    # que toma su número de comprobante. Sin movimientos, desglose, asiento, series
    # ni saldo.
    despues = lab.estado()
    assert despues[0] == antes[0] + 1
    assert despues[7] == antes[7] + 1
    assert despues[1:7] + despues[8:] == antes[1:7] + antes[8:]
    with lab.motor.connect() as conn:
        assert conn.execute(
            text(
                "SELECT TOP (1) Estado, CodigoRespuesta FROM Transacciones.Transaccion "
                "ORDER BY IdTransaccion DESC"
            )
        ).one() == ("Rechazada", "05")


def test_sin_politica_es_compatible_y_no_acepta_series(lab: Lab) -> None:
    lab.politica(None)
    sin = lab.depositar(lab.cuerpo([(lab.b100, 2)]))
    assert sin.status_code == 201, sin.text
    assert "denominacionesConSerie" not in sin.json()
    assert lab.series(sin.json()["idTransaccion"]) == []
    antes = lab.estado()
    lab.sin_efectos(
        antes,
        lab.depositar(lab.cuerpo([(lab.b100, 2)], [(lab.b100, [_serie(), _serie()])])),
        409,
        "SERIES_EFECTIVO_NO_COINCIDEN",
    )


def test_otra_denominacion_parametrizada(lab: Lab) -> None:
    lab.politica('["10.00"]')
    antes = lab.estado()
    lab.sin_efectos(
        antes,
        lab.depositar(lab.cuerpo([(lab.b100, 1), (lab.b10, 2)])),
        409,
        "SERIES_EFECTIVO_NO_COINCIDEN",
    )
    series = [_serie(), _serie()]
    hecho = lab.depositar(
        lab.cuerpo([(lab.b100, 1), (lab.b10, 2)], [(lab.b10, series)])
    )
    assert hecho.status_code == 201, hecho.text
    assert [s for _, s, _ in lab.series(hecho.json()["idTransaccion"])] == sorted(
        s.upper() for s in series
    )


def test_falla_del_registro_de_series_revierte_toda_la_operacion(
    lab: Lab, monkeypatch: pytest.MonkeyPatch
) -> None:
    """El registro de series es lo último antes del comprobante: si falla, nada queda."""
    lab.politica('["100.00"]')
    original = service.repo.registrar_series
    llamadas: list[int] = []

    def fallar_tras_registrar(conn: Connection, id_tx: int, *args: Any) -> None:
        original(conn, id_tx, *args)
        llamadas.append(id_tx)
        raise HTTPException(409, {"code": "FALLA_SIMULADA"})

    monkeypatch.setattr(service.repo, "registrar_series", fallar_tras_registrar)
    antes = lab.estado()
    with lab.motor.connect() as conn:
        efectivo = service.saldo_esperado(service._totales(conn, lab.e.jornada))
    r = lab.depositar(lab.cuerpo([(lab.b100, 2)], [(lab.b100, [_serie(), _serie()])]))
    assert r.status_code == 409, r.text
    assert llamadas, "La serie llegó a registrarse antes de la falla"
    assert lab.estado() == antes
    with lab.motor.connect() as conn:
        assert service.saldo_esperado(service._totales(conn, lab.e.jornada)) == efectivo


def test_concurrencia_con_la_misma_clave_registra_las_series_una_vez(lab: Lab) -> None:
    lab.politica('["100.00"]')
    cuerpo = lab.cuerpo([(lab.b100, 2)], [(lab.b100, [_serie(), _serie()])])
    barrera = Barrier(2)

    def enviar(_: int):
        barrera.wait()
        return lab.depositar(cuerpo)

    with ThreadPoolExecutor(2) as hilos:
        respuestas = list(hilos.map(enviar, range(2)))
    codigos = sorted(r.status_code for r in respuestas)
    exitosas = [r for r in respuestas if r.status_code in (200, 201)]
    assert 201 in codigos, [r.text for r in respuestas]
    assert {r.json()["idTransaccion"] for r in exitosas} == {
        exitosas[0].json()["idTransaccion"]
    }
    for r in respuestas:
        if r.status_code not in (200, 201):
            assert r.status_code == 409, r.text
    assert len(lab.series(exitosas[0].json()["idTransaccion"])) == 2


def test_aporte_requiere_la_migracion_y_con_ella_registra_las_series(lab: Lab) -> None:
    lab.politica('["100.00"]')
    assert lab.huella_proc() == HUELLA_CAJ10
    antes = lab.estado()
    aporte = lab.cuerpo(
        [(lab.b100, 1)], [(lab.b100, [_serie()])], cuenta=lab.e.cuenta, depositante=True
    )
    # Sin la migración el procedimiento solo acepta depósitos: el aporte se rechaza
    # entero, con un código explícito, sin desactivar el control.
    lab.sin_efectos(antes, lab.aportar(aporte), 422, "SERIES_NO_ADMITIDAS_EN_OPERACION")
    # Sin series tampoco pasa: la política aplica al aporte.
    sin_series = {k: v for k, v in aporte.items() if k != "piezas"}
    lab.sin_efectos(antes, lab.aportar(sin_series), 409, "SERIES_EFECTIVO_NO_COINCIDEN")

    lab.migrar_ingresos()
    lab.migrar_ingresos()  # idempotente
    assert lab.huella_proc() == HUELLA_INGRESOS
    hecho = lab.aportar(aporte)
    assert hecho.status_code == 201, hecho.text
    serie = aporte["piezas"][0]["series"][0].upper()
    assert lab.series(hecho.json()["idTransaccion"]) == [
        (lab.b100, serie, "REGISTRADO")
    ]

    # La reversión restaura exactamente la versión CAJ-10.
    lab.migrar_ingresos("down")
    lab.migrar_ingresos("down")
    assert lab.huella_proc() == HUELLA_CAJ10


def test_reverso_conserva_las_series_y_el_billete_puede_volver_a_circular(
    lab: Lab,
) -> None:
    lab.politica('["100.00"]')
    series = [_serie(), _serie()]
    hecho = lab.depositar(lab.cuerpo([(lab.b100, 2)], [(lab.b100, series)]))
    assert hecho.status_code == 201, hecho.text
    id_tx = hecho.json()["idTransaccion"]
    registradas = lab.series(id_tx)

    e = lab.e
    propuesta = reversos.PropuestaReverso(
        motivo="Depósito registrado por error (prueba ficticia)",
        desglose=[Desglose.model_validate({"idDenominacion": lab.b100, "cantidad": 2})],
        id_solicitante=CAJERO,
        organizacion=e.cajero.organizacion,
        ip="127.0.0.1",
    ).model_dump()
    solicitud = e.cola.solicitar(
        e.cajero,
        reversos.CODIGO,
        Objetivo("Transaccion", str(id_tx), "001"),
        propuesta,
        e.instante.date(),
        e.contexto,
    )
    e.cola.aprobar(e.supervisor, solicitud, None, e.contexto)
    with lab.motor.connect() as conn:
        assert (
            conn.scalar(
                text(
                    "SELECT Estado FROM Transacciones.Transaccion WHERE IdTransaccion=:id"
                ),
                {"id": id_tx},
            )
            != "Completada"
        )
    # Trazabilidad: el reverso no borra ni cambia las series registradas.
    assert lab.series(id_tx) == registradas
    # Los mismos billetes pueden entrar en una operación posterior.
    otra = lab.depositar(lab.cuerpo([(lab.b100, 2)], [(lab.b100, series)]))
    assert otra.status_code == 201, otra.text
    assert [s for _, s, _ in lab.series(otra.json()["idTransaccion"])] == [
        s for _, s, _ in registradas
    ]


def _con_aprobacion(
    lab: Lab, monkeypatch: pytest.MonkeyPatch, tipo: str
) -> tuple[Any, Any, Any]:
    """Circuito E7-06 sobre las copias para la operación bajo prueba."""
    org = f"org-ser-{uuid4().hex[:8]}"
    cajero = replace(usuario("CAJERO"), id_organizacion=org, id_usuario="user_ser_caj")
    supervisor = replace(
        usuario("SUPERVISOR"), id_organizacion=org, id_usuario="user_ser_sup"
    )
    actores = {
        cajero.id_usuario: identidad.Actor(
            cajero.id_usuario, org, "Cajero", CAJERO, ("CAJERO",), frozenset(), ("001",)
        ),
        supervisor.id_usuario: identidad.Actor(
            supervisor.id_usuario,
            org,
            "Supervisor",
            9,
            ("SUPERVISOR",),
            frozenset({"caja:aprobar-monetaria"}),
            ("001",),
        ),
    }
    monkeypatch.setattr(identidad, "vigente", lambda sujeto, _org: actores[sujeto])
    monkeypatch.setattr(
        nucleo, "grupos_limite", lambda roles: (71,) if "CAJERO" in roles else ()
    )
    cola = Servicio(lab.e.seguridad, lab.motor, registro_inicial(), identidad.vigente)
    app = cast(FastAPI, lab.cliente.app)
    app.include_router(rutas_aprobaciones.router)
    app.dependency_overrides[rutas_aprobaciones.servicio] = lambda: cola
    monkeypatch.setattr(rutas_aprobaciones, "servicio", lambda: cola)
    with lab.motor.begin() as conn:
        conn.execute(
            text("""
            INSERT Parametros.LimiteOperacion (
                CodigoTipoTransaccion, IdCanal, IdAgencia, GrupoID,
                MontoRequiereAprobacion, MontoMaximoOperacion, VigenciaDesde)
            SELECT :tipo, IdCanal, '001', 71, 50, 100000, '20200101'
            FROM Canal.Canal WHERE CodigoCanal='VENT'
        """),
            {"tipo": tipo},
        )
    simular_sesion(app, cajero)
    return app, cajero, supervisor


def _solicitud(lab: Lab, id_solicitud: int) -> tuple:
    with lab.e.seguridad.connect() as seg:
        return tuple(
            seg.execute(
                text(
                    "SELECT Estado, CodigoError FROM Seguridad.SolicitudAprobacion "
                    "WHERE IdSolicitud=:id"
                ),
                {"id": id_solicitud},
            ).one()
        )


@pytest.mark.parametrize("tipo", ["Deposito", "Aporte_Certificado"])
def test_cambio_de_politica_con_aprobacion_pendiente_y_reintentos(
    lab: Lab, monkeypatch: pytest.MonkeyPatch, tipo: str
) -> None:
    app, cajero, supervisor = _con_aprobacion(lab, monkeypatch, tipo)
    es_aporte = tipo == "Aporte_Certificado"
    cantidad = 1 if es_aporte else 2
    desglose = [(lab.b100, cantidad)]
    enviar = lab.aportar if es_aporte else lab.depositar
    if es_aporte:
        lab.migrar_ingresos()

    def cuerpo(series: list[str] | None = None) -> dict:
        return lab.cuerpo(
            desglose,
            [(lab.b100, series)] if series else None,
            cuenta=lab.e.cuenta if es_aporte else lab.ahorro,
            depositante=es_aporte,
        )

    # 1. Pedida sin política y sin series; la política se activa antes de aprobar:
    #    al aplicarse se revalida y se rechaza sin efectos (la solicitud queda Fallida).
    lab.politica(None)
    sin_series = cuerpo()
    pendiente = enviar(sin_series)
    assert pendiente.status_code == 202, pendiente.text
    id_1 = pendiente.json()["idSolicitud"]
    lab.politica('["100.00"]')
    antes = lab.estado()
    simular_sesion(app, supervisor)
    aprobada = lab.cliente.post(f"/aprobaciones/{id_1}/aprobar", json={})
    assert aprobada.status_code == 409, aprobada.text
    assert aprobada.json()["code"] == "SERIES_EFECTIVO_NO_COINCIDEN"
    assert _solicitud(lab, id_1) == ("Fallida", "SERIES_EFECTIVO_NO_COINCIDEN")
    assert lab.estado() == antes

    # 2. Pedida con series y la política se retira antes de aprobar: tampoco se aplica
    #    (sin política no se aceptan series); se revalida contra la política vigente.
    simular_sesion(app, cajero)
    con_series = cuerpo([_serie() for _ in range(cantidad)])
    pendiente = enviar(con_series)
    assert pendiente.status_code == 202, pendiente.text
    id_2 = pendiente.json()["idSolicitud"]
    lab.politica(None)
    antes = lab.estado()
    simular_sesion(app, supervisor)
    aprobada = lab.cliente.post(f"/aprobaciones/{id_2}/aprobar", json={})
    assert aprobada.status_code == 409, aprobada.text
    assert _solicitud(lab, id_2) == ("Fallida", "SERIES_EFECTIVO_NO_COINCIDEN")
    assert lab.estado() == antes

    # 3. Con la política estable se aplica una vez y registra las series de la solicitud.
    lab.politica('["100.00"]')
    simular_sesion(app, cajero)
    series = [_serie() for _ in range(cantidad)]
    aprobable = cuerpo(series)
    pendiente = enviar(aprobable)
    assert pendiente.status_code == 202, pendiente.text
    id_3 = pendiente.json()["idSolicitud"]
    simular_sesion(app, supervisor)
    aprobada = lab.cliente.post(f"/aprobaciones/{id_3}/aprobar", json={})
    assert aprobada.status_code == 200, aprobada.text
    assert aprobada.json()["estado"] == "Ejecutada"
    with lab.motor.connect() as conn:
        id_tx = conn.scalar(
            text(
                "SELECT IdTransaccion FROM Transacciones.Transaccion "
                "WHERE IdSolicitud=:id AND Estado='Completada'"
            ),
            {"id": id_3},
        )
    assert lab.series(id_tx) == sorted(
        (lab.b100, s.upper(), "REGISTRADO") for s in series
    )

    # 4. Reintentos de la operación ejecutada después de cambiar la política: el
    #    resultado original, sin nuevas validaciones ni registros.
    simular_sesion(app, cajero)
    despues = lab.estado()
    for valor in (None, '["10.00"]'):
        lab.politica(valor)
        repetido = enviar(aprobable)
        assert repetido.status_code == 200, repetido.text
        assert repetido.headers["Idempotent-Replay"] == "true"
        assert repetido.json()["idTransaccion"] == id_tx
        assert repetido.json()["seriesRegistradas"] == [
            {"idDenominacion": lab.b100, "cantidad": cantidad}
        ]
        assert repetido.json()["seriesPendientes"] == []
        assert lab.estado() == despues


def test_reintento_directo_conserva_el_resultado_si_cambia_la_politica(
    lab: Lab,
) -> None:
    lab.politica('["100.00"]')
    cuerpo = lab.cuerpo([(lab.b10, 3), (lab.b100, 1)], [(lab.b100, [_serie()])])
    hecho = lab.depositar(cuerpo)
    assert hecho.status_code == 201, hecho.text
    despues = lab.estado()
    for valor in (None, '["10.00"]', '["100.00"]'):
        lab.politica(valor)
        repetido = lab.depositar(cuerpo)
        assert repetido.status_code == 200, repetido.text
        assert repetido.json() == hecho.json()
        assert lab.estado() == despues


def test_registro_posterior_no_elude_ni_duplica_las_series_del_acto(lab: Lab) -> None:
    """`POST /caja/depositos/{id}/series` (mecanismo anterior) no añade ni repite."""
    lab.politica('["100.00"]')
    series = [_serie(), _serie()]
    hecho = lab.depositar(lab.cuerpo([(lab.b100, 2)], [(lab.b100, series)]))
    assert hecho.status_code == 201, hecho.text
    id_tx = hecho.json()["idTransaccion"]
    registradas = lab.series(id_tx)
    ruta = f"/caja/depositos/{id_tx}/series"

    def posterior(lista: list[str]):
        return lab.cliente.post(
            ruta,
            json={
                "idDenominacion": lab.b100,
                "cantidadDeclarada": len(lista),
                "series": lista,
            },
        )

    for lista, codigo in (
        ([series[0].upper()], "SERIE_YA_REGISTRADA"),
        ([_serie()], "SERIES_SUPERAN_DESGLOSE"),
    ):
        r = posterior(lista)
        assert r.status_code == 422, r.text
        assert r.json()["code"] == codigo
    otra = lab.cliente.post(
        ruta,
        json={"idDenominacion": lab.b10, "cantidadDeclarada": 1, "series": [_serie()]},
    )
    assert otra.status_code == 422, otra.text
    assert otra.json()["code"] == "DENOMINACION_SIN_SERIE"
    assert lab.series(id_tx) == registradas


def test_migracion_admite_las_huellas_equivalentes_de_una_importacion_bacpac(
    lab: Lab,
) -> None:
    """Azure se importó por BACPAC: 202612091800 está instalada como 401CFD69…"""
    lab.politica('["100.00"]')
    lab.importar_como_bacpac()
    assert lab.huella_proc() == HUELLA_CAJ10_BACPAC
    # Equivalente: el depósito con series funciona igual que con F8E9BDF2….
    hecho = lab.depositar(lab.cuerpo([(lab.b100, 1)], [(lab.b100, [_serie()])]))
    assert hecho.status_code == 201, hecho.text
    lab.migrar_ingresos("down")  # ya revertida: no hace nada
    assert lab.huella_proc() == HUELLA_CAJ10_BACPAC

    lab.migrar_ingresos()
    assert lab.huella_proc() == HUELLA_INGRESOS
    aporte = lab.cuerpo(
        [(lab.b100, 1)], [(lab.b100, [_serie()])], cuenta=lab.e.cuenta, depositante=True
    )
    hecho = lab.aportar(aporte)
    assert hecho.status_code == 201, hecho.text

    # 202612141900 importada después por BACPAC: up no hace nada y down la revierte
    # a la versión exacta del repositorio.
    lab.importar_como_bacpac()
    assert lab.huella_proc() == HUELLA_INGRESOS_BACPAC
    lab.migrar_ingresos()
    assert lab.huella_proc() == HUELLA_INGRESOS_BACPAC
    lab.migrar_ingresos("down")
    assert lab.huella_proc() == HUELLA_CAJ10


@pytest.mark.parametrize("direccion", ["up", "down"])
def test_migracion_sigue_rechazando_versiones_desconocidas(
    lab: Lab, direccion: str
) -> None:
    if direccion == "down":
        lab.migrar_ingresos()
    # Un cambio real del cuerpo (no solo el final) no es una huella admitida.
    lab.reescribir_proc(lambda d: d.replace("END;", "END; -- alterado", 1))
    alterada = lab.huella_proc()
    assert alterada not in {
        HUELLA_CAJ10,
        HUELLA_CAJ10_BACPAC,
        HUELLA_INGRESOS,
        HUELLA_INGRESOS_BACPAC,
    }
    with pytest.raises(pyodbc.Error, match="57712"):
        lab.migrar_ingresos(direccion)
    assert lab.huella_proc() == alterada


def test_prevalidacion_del_aporte_informa_la_politica_vigente_sin_efectos(
    lab: Lab, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.security import audit

    eventos: list[str] = []
    monkeypatch.setattr(audit, "registrar", lambda e: eventos.append(e.accion))
    lab.migrar_ingresos()
    ruta = f"/caja/jornadas/{lab.e.jornada}/operaciones/prevalidacion"
    # El certificado del laboratorio admite de 50 (primer aporte) a 100 (tope E6-09).
    desglose = [(lab.b100, 1)]

    def prevalidar(tipo: str, cuenta: int, billetes=desglose):
        cuerpo = lab.cuerpo(billetes, cuenta=cuenta, depositante=True)
        del cuerpo["registroUnico"]
        return lab.cliente.post(ruta, json={**cuerpo, "tipo": tipo})

    antes = lab.estado()
    # La política se resuelve en cada consulta, por agencia y vigencia.
    for valor, billetes, esperado in (
        (None, desglose, None),
        ('["100.00"]', desglose, [lab.b100]),
        ('["10.00"]', desglose, None),
        ('["10.00"]', [(lab.b10, 5)], [lab.b10]),
        ('["10.00", "100.00"]', desglose, [lab.b100]),
    ):
        lab.politica(valor)
        previa = prevalidar("Aporte_Certificado", lab.e.cuenta, billetes)
        assert previa.status_code == 200, previa.text
        assert previa.json()["tipo"] == "Aporte_Certificado"
        assert previa.json().get("denominacionesConSerie") == esperado
    assert lab.estado() == antes

    # Las validaciones de E6-09 son las del envío, sin auditar ni registrar rechazos.
    assert prevalidar("Aporte_Certificado", lab.ahorro).json()["code"] == (
        "CUENTA_NO_ENCONTRADA"
    )
    disponible = lab.cliente.get(f"/caja/cuentas/{lab.e.cuenta}/certificados").json()
    permitido = disponible["montoAdicionalPermitido"]
    if permitido is not None:
        lab.politica(None)
        cuerpo = lab.cuerpo(
            [(lab.b10, int(permitido) // 10 + 1)], cuenta=lab.e.cuenta, depositante=True
        )
        del cuerpo["registroUnico"]
        tope = lab.cliente.post(ruta, json={**cuerpo, "tipo": "Aporte_Certificado"})
        assert tope.status_code == 422, tope.text
        assert tope.json()["code"] == "TOPE_APORTES_EXCEDIDO"
    # El depósito común sigue sin aceptar la cuenta de certificados.
    assert prevalidar("Deposito", lab.e.cuenta).json()["code"] == (
        "CERTIFICADO_REQUIERE_APORTE_ESPECIALIZADO"
    )
    assert "APO_APORTE_RECHAZADO_TOPE" not in eventos
    assert lab.estado() == antes

    # El envío confirma la política vigente y el comprobante dice qué quedó registrado.
    lab.politica('["100.00"]')
    serie = _serie()
    aporte = lab.cuerpo(
        desglose, [(lab.b100, [serie])], cuenta=lab.e.cuenta, depositante=True
    )
    hecho = lab.aportar(aporte)
    assert hecho.status_code == 201, hecho.text
    assert hecho.json()["denominacionesConSerie"] == [lab.b100]
    assert hecho.json()["seriesRegistradas"] == [
        {"idDenominacion": lab.b100, "cantidad": 1}
    ]
    assert hecho.json()["seriesPendientes"] == []
    assert lab.series(hecho.json()["idTransaccion"]) == [
        (lab.b100, serie.upper(), "REGISTRADO")
    ]
    # La repetición devuelve el mismo comprobante aunque la política cambie.
    lab.politica(None)
    repetido = lab.aportar(aporte)
    assert repetido.status_code == 200, repetido.text
    assert repetido.json() == hecho.json()


def test_comprobante_del_deposito_sin_politica_no_informa_series(lab: Lab) -> None:
    lab.politica(None)
    hecho = lab.depositar(lab.cuerpo([(lab.b100, 1)]))
    assert hecho.status_code == 201, hecho.text
    for campo in ("denominacionesConSerie", "seriesRegistradas", "seriesPendientes"):
        assert campo not in hecho.json()
