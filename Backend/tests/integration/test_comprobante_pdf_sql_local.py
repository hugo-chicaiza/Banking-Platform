"""Regresión QA Azure (traceId deec20fc): GET /transacciones/{id}/comprobante → 500.

La consulta del comprobante unía Organizacion.Usuarios, que vive en SeguridadDB y no en
CooperativaDB: «Invalid object name». Las pruebas SQL anteriores lo ocultaban creando
una tabla ficticia en la copia de Cooperativa; aquí no se crea. Se imprime sobre copias
desechables de las dos bases, con transacciones reales del laboratorio.
"""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace

import pytest
from sqlalchemy import Connection, Engine, text

from app.modules.transacciones import comprobantes
from tests.caja_contexto import usuario
from tests.copias_sql import copia_desechable, motor

pytestmark = pytest.mark.skipif(
    os.getenv("E7_COMPROBANTE_SQL") != "1",
    reason="Requiere SQL Server local con CooperativaDB_E7_Actual_Lab y SeguridadDB_E7_Actual_Lab",
)


@pytest.fixture(scope="module")
def bases() -> Iterator[tuple[Engine, Engine]]:
    with (
        contextmanager(copia_desechable)(
            "CooperativaDB_E7_Actual_Lab", "CooperativaDB_PDF_Lab"
        ) as coop,
        contextmanager(copia_desechable)(
            "SeguridadDB_E7_Actual_Lab", "SeguridadDB_PDF_Lab"
        ) as seg,
    ):
        cooperativa, seguridad = motor(coop), motor(seg)
        with cooperativa.connect() as c:
            assert c.scalar(text("SELECT OBJECT_ID(N'Organizacion.Usuarios')")) is None
        with seguridad.begin() as s:
            s.execute(
                text("""
                SET IDENTITY_INSERT Organizacion.Usuarios ON;
                INSERT Organizacion.Usuarios
                    (UsuarioID, NombreUsuario, Nombres, Apellidos, Email, Estado, Cedula)
                VALUES (7, 'cajero.ficticio', 'Cajero', 'Ficticio', 'cajero@example.invalid',
                        'Activo', '0000000000');
                SET IDENTITY_INSERT Organizacion.Usuarios OFF;
                """)
            )
        yield cooperativa, seguridad
        cooperativa.dispose()
        seguridad.dispose()


def _primera(c: Connection, tipo: str, operacion: str) -> int:
    return int(
        c.scalar(
            text("""
            SELECT MIN(t.IdTransaccion) FROM Transacciones.Transaccion t
            JOIN Caja.JornadasCaja j ON j.IdJornadaCaja = t.IdJornadaCaja
            LEFT JOIN Transacciones.Transaccion o ON o.IdTransaccion = t.IdTransaccionRelacionada
            WHERE t.TipoTransaccion = :tipo AND t.TipoOperacion = :operacion
              AND t.Estado = 'Completada' AND t.IdTarjeta IS NULL
              AND t.NumeroComprobante IS NOT NULL AND t.IdAgencia = '001' AND j.IdUsuario = 7
              AND t.CreadoPor = 7 AND (:operacion = 'Normal' OR o.Estado = 'Reversada')
            """),
            {"tipo": tipo, "operacion": operacion},
        )
    )


@pytest.mark.parametrize(
    ("tipo", "operacion"),
    [
        ("Deposito", "Normal"),
        ("Retiro", "Normal"),
        ("Deposito", "Reverso"),
        ("Retiro", "Reverso"),
    ],
)
def test_comprobante_e_impresion_sin_tablas_de_seguridad_en_cooperativa(
    bases: tuple[Engine, Engine],
    monkeypatch: pytest.MonkeyPatch,
    tipo: str,
    operacion: str,
) -> None:
    cooperativa, seguridad = bases
    monkeypatch.setattr(comprobantes, "get_engine", lambda _base: seguridad)
    nombres: list[str] = []
    original = comprobantes._nombre_cajero
    monkeypatch.setattr(
        comprobantes,
        "_nombre_cajero",
        lambda *a: nombres.append(original(*a)) or nombres[-1],
    )
    cajero = replace(usuario("CAJERO"), id_interno=7)

    def impresiones(id_transaccion: int) -> list[str]:
        with cooperativa.connect() as c:
            return list(
                c.execute(
                    text("""
                    SELECT Tipo FROM Transacciones.ComprobanteImpresion
                    WHERE IdTransaccion = :id ORDER BY IdImpresion
                    """),
                    {"id": id_transaccion},
                ).scalars()
            )

    with cooperativa.connect() as c:
        id_transaccion = _primera(c, tipo, operacion)
    antes = impresiones(id_transaccion)
    for _ in range(2):  # original y reimpresión
        with cooperativa.connect() as c:
            assert comprobantes.imprimir(c, cajero, id_transaccion, "::1").startswith(
                b"%PDF"
            )
    tipos = impresiones(id_transaccion)
    assert len(tipos) == len(antes) + 2
    assert nombres == ["Cajero Ficticio", "Cajero Ficticio"]
    assert tipos[-1] == "Reimpresion"
