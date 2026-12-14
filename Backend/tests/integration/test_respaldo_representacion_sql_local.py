"""El cambio de representación enlaza versiones exactas en SQL Server aislado."""

import os
from datetime import date
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.core.migraciones.archivos import lotes
from app.modules.clientes import representacion_empresarial as representacion
from tests.integration.test_vinculos_personales_sql_local import bd  # noqa: F401

pytestmark = pytest.mark.skipif(
    os.getenv("E5387_VINCULOS_SQL_LOCAL") != "1",
    reason="Requiere SQL Server aislado",
)
MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations/cooperativa"


def test_respaldo_limpio_de_la_ficha_persiste_por_version(bd):  # noqa: F811
    with bd.begin() as conn:
        conn.exec_driver_sql("SET NOCOUNT ON;")
        conn.exec_driver_sql(
            "ALTER TABLE Clientes.Cliente ADD IdAgenciaRegistro char(3) NULL;"
        )
        conn.exec_driver_sql("""
            UPDATE Clientes.Cliente SET IdAgenciaRegistro='001' WHERE IdCliente=4;
            CREATE TABLE Clientes.ClienteArchivo (
                IdArchivo bigint PRIMARY KEY, IdCliente int NOT NULL,
                EstadoAnalisis varchar(20) NOT NULL, ClaseDocumento varchar(30) NOT NULL
            );
            INSERT Clientes.ClienteArchivo VALUES
                (101,4,'Limpio','NOMBRAMIENTO'), (102,4,'Limpio','NOMBRAMIENTO'),
                (103,4,'Pendiente','NOMBRAMIENTO'), (104,2,'Limpio','NOMBRAMIENTO'),
                (105,4,'Limpio','DOMICILIO'), (106,4,'Limpio','NOMBRAMIENTO');
        """)
        for migracion in (
            "202612031330_clientes_representacion_empresarial.up.sql",
            "202612140900_clientes_respaldo_representacion.up.sql",
            "202612140900_clientes_respaldo_representacion.up.sql",
        ):
            for lote in lotes((MIGRACIONES / migracion).read_text(encoding="utf-8")):
                conn.exec_driver_sql(lote)
            assert (
                conn.exec_driver_sql(
                    "SELECT OBJECT_ID(N'Clientes.RepresentanteEmpresarial', N'U')"
                ).scalar_one()
                is not None
            ), migracion
        persona = representacion.RepresentanteAcreditado(
            id_cliente=2,
            cargo="Gerente",
            fecha_nombramiento=date(2026, 11, 1),
            respaldo=representacion.RespaldoRepresentacion(
                tipo="Nombramiento", referencia="QA-1"
            ),
        )
        anterior = representacion.insertar_version(
            conn,
            4,
            representacion.ReglaRepresentacion(
                fecha_efectiva=date(2026, 11, 1),
                representantes=[persona],
                minimo_firmantes=1,
            ),
            20,
            date(2026, 11, 1),
        )

    fecha = date(2026, 11, 10)
    nueva_persona = persona.model_copy(
        update={
            "respaldo_continuidad": representacion.RespaldoRepresentacion(
                tipo="Continuidad", referencia="QA-2"
            ),
            "id_archivo_continuidad": 102,
        }
    )
    cambio = representacion.CambioRepresentacion(
        id_version_anterior=anterior,
        fecha_efectiva=fecha,
        representantes=[nueva_persona],
        minimo_firmantes=1,
    )
    for invalido in (103, 104, 105):
        cambio.representantes[0].id_archivo_soporte = invalido
        with pytest.raises(HTTPException) as err, bd.begin() as conn:
            representacion.cambiar_version(conn, 4, "001", cambio, 20, fecha)
        assert err.value.status_code == 422

    cambio.representantes[0].id_archivo_soporte = 101
    with bd.begin() as conn:
        nueva = representacion.cambiar_version(conn, 4, "001", cambio, 20, fecha)
    with bd.connect() as conn:
        vigente, historica = representacion.listar_versiones(conn, 4, "001")
    assert vigente.id_version == nueva
    assert vigente.admite_archivos
    assert vigente.representantes[0].id_archivo_soporte == 101
    assert vigente.representantes[0].id_archivo_continuidad == 102
    assert historica.id_version == anterior
    assert historica.representantes[0].id_archivo_soporte is None

    siguiente = date(2026, 11, 11)
    cambio.id_version_anterior = nueva
    cambio.fecha_efectiva = siguiente
    cambio.representantes[0].id_archivo_soporte = 106
    with bd.begin() as conn:
        representacion.cambiar_version(conn, 4, "001", cambio, 20, siguiente)
    with bd.connect() as conn:
        vigente, anterior, _ = representacion.listar_versiones(conn, 4, "001")
    assert vigente.representantes[0].id_archivo_soporte == 106
    assert anterior.representantes[0].id_archivo_soporte == 101
