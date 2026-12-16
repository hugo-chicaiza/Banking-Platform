"""Alta de comisiones con categoría y grupo sobre una copia desechable.

- Sin el disparador trg_Comisiones_ValorInicial (E1-12, scripts/sql/e112/004) el alta
  se revierte con 57291 en lugar de confirmarse y responder 500 al releerla.
- Con E1-12 aplicado, el alta guarda la versión inicial y la consulta expone la
  categoría y el grupo.
"""

import os
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.core.api.errors import traducir_error_bd
from app.modules.catalogos import administracion, repository
from tests.copias_sql import conexion_migracion, copia_desechable, motor

pytestmark = pytest.mark.skipif(
    os.getenv("E112_COMISIONES_SQL") != "1",
    reason="Requiere SQL Server local con CooperativaDB_E7_Actual_Lab",
)
_E112 = Path(__file__).resolve().parents[2] / "scripts" / "sql" / "e112"


@pytest.fixture(scope="module")
def base() -> Iterator[str]:
    with contextmanager(copia_desechable)(
        "CooperativaDB_E7_Actual_Lab", "CooperativaDB_COM_Lab"
    ) as copia:
        # La proyección del laboratorio no trae grupos de producto: uno ficticio
        engine = motor(copia)
        with engine.begin() as conn:
            conn.execute(
                text("""
                INSERT ProductosFinancieros.GrupoProducto (Codigo, Nombre, Naturaleza)
                VALUES ('E7COM', N'Grupo ficticio E7', 'Cuenta')
                """)
            )
        engine.dispose()
        yield copia


def _cuerpo(conn: Connection, categoria: str, valor: float) -> dict[str, object]:
    canal = conn.scalar(
        text("SELECT TOP (1) CodigoCanal FROM Canal.Canal WHERE Estado='A'")
    )
    grupo = conn.scalar(
        text(
            "SELECT TOP (1) Codigo FROM ProductosFinancieros.GrupoProducto WHERE Estado='A'"
        )
    )
    return {
        "codigo": f"T{uuid4().hex[:8].upper()}",
        "grupo": grupo,
        "naturaleza": "COMISION",
        "tipoComision": "Otro",
        "tipoCalculo": "Fijo",
        "valor": valor,
        "categoria": categoria,
        "valorMaximo": None,
        "montoMinimo": None,
        "montoMaximo": None,
        "codigoCanal": canal,
        "descripcion": "Prueba de alta E1-12",
        "vigenciaDesde": "2026-12-01",
    }


def _alta(conn: Connection, cuerpo: dict[str, object]) -> str:
    alta, valores = administracion.validar_alta_completa("comisiones", cuerpo)
    try:
        nuevo = administracion.insertar(conn, alta, valores)
        conn.commit()
        return nuevo
    except DBAPIError as exc:
        conn.rollback()
        raise traducir_error_bd(exc) from None


def _categoria_con_cobro(conn: Connection) -> str:
    return str(
        conn.scalar(
            text(
                "SELECT TOP (1) Codigo FROM Transacciones.CategoriaServicio"
                " WHERE PermiteCobro = 1 ORDER BY Codigo"
            )
        )
    )


def test_sin_version_inicial_el_alta_se_revierte(base: str) -> None:
    engine = motor(base)
    try:
        with engine.connect() as conn:
            if conn.scalar(
                text("SELECT OBJECT_ID(N'Transacciones.trg_Comisiones_ValorInicial')")
            ):
                pytest.skip("La copia ya tiene E1-12")
            cuerpo = _cuerpo(conn, _categoria_con_cobro(conn), 0.1)
            antes = conn.scalar(text("SELECT COUNT(*) FROM Transacciones.Comisiones"))
            with pytest.raises(Exception) as error:
                _alta(conn, cuerpo)
            assert error.value.detail["code"] == "CONFIGURACION_INCOMPLETA"  # type: ignore[attr-defined]
            assert (
                conn.scalar(text("SELECT COUNT(*) FROM Transacciones.Comisiones"))
                == antes
            )
    finally:
        engine.dispose()


def test_con_e112_el_alta_expone_categoria_y_grupo(base: str) -> None:
    # Solo el disparador de la versión inicial, tal cual está en el script E1-12: el
    # laboratorio no admite el script completo (su guardia 57287 detecta otra función).
    script = (_E112 / "004_versiones_tarifa.sql").read_text(encoding="utf-8")
    inicio = script.index(
        "CREATE OR ALTER TRIGGER Transacciones.trg_Comisiones_ValorInicial"
    )
    fin = script.index("END;';", inicio) + len("END;")
    with closing(conexion_migracion(base)) as admin:
        admin.execute(script[inicio:fin].replace("''", "'"))
    engine = motor(base)
    try:
        with engine.connect() as conn:
            assert conn.scalar(
                text("SELECT OBJECT_ID(N'Transacciones.trg_Comisiones_ValorInicial')")
            )
            categoria = _categoria_con_cobro(conn)
            cuerpo = _cuerpo(conn, categoria, 0.1)
            id_ = _alta(conn, cuerpo)
            fila = next(
                c
                for c in repository.listar_comisiones(conn)
                if str(c["id_comision"]) == id_
            )
            assert (fila["categoria"], fila["grupo"]) == (categoria, cuerpo["grupo"])
    finally:
        engine.dispose()
