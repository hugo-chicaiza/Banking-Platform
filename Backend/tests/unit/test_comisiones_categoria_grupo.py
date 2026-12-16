"""Alta y consulta de comisiones: categoría y grupo (pendiente del frontend, 15/12/2026)."""

from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import DBAPIError

from app.core.api.errors import traducir_error_bd
from app.modules.catalogos import administracion, repository
from app.modules.catalogos.schemas import Comision


def _campo_alta(nombre: str) -> administracion.Campo:
    return next(
        c for c in administracion._ALTA_BAJA["comisiones"].campos if c.nombre == nombre
    )


def test_categoria_y_grupo_del_alta_salen_del_catalogo() -> None:
    assert _campo_alta("categoria").opciones_de == "categorias-servicio"
    assert _campo_alta("grupo").opciones_de == "grupos"
    sql = administracion._OPCIONES_DINAMICAS["categorias-servicio"]
    assert "Transacciones.CategoriaServicio" in sql


def test_descriptor_entrega_las_categorias_del_catalogo() -> None:
    conn = MagicMock()
    conn.execute.return_value.scalars.return_value = ["BASICO", "CARGO_MAXIMO"]
    comisiones = next(
        d for d in administracion.descriptores(conn) if d["clave"] == "comisiones"
    )
    categoria = next(c for c in comisiones["camposAlta"] if c["nombre"] == "categoria")
    assert categoria["opciones"] == ["BASICO", "CARGO_MAXIMO"]


def test_alta_se_revierte_sin_la_version_inicial_de_tarifa() -> None:
    sql = administracion._ALTA_BAJA["comisiones"].insertar or ""
    assert "Transacciones.ComisionValor" in sql and "THROW 57291" in sql
    assert sql.index("THROW 57291") < sql.index("SELECT IdComision FROM @Ids")


@pytest.mark.parametrize(
    ("numero", "status", "codigo"),
    [(57283, 422, "COMISION_FUERA_DE_NORMA"), (57291, 503, "CONFIGURACION_INCOMPLETA")],
)
def test_errores_de_la_base_con_codigo_propio(
    numero: int, status: int, codigo: str
) -> None:
    error = DBAPIError(
        "INSERT", {}, Exception(f"[42000] mensaje ({numero}) (SQLExecDirectW)")
    )
    resultado = traducir_error_bd(error)
    assert isinstance(resultado, HTTPException)
    assert resultado.status_code == status
    assert resultado.detail["code"] == codigo  # type: ignore[index]


def test_consulta_de_comisiones_expone_categoria_y_grupo() -> None:
    conn = MagicMock()
    repository.listar_comisiones(conn)
    sql = str(conn.execute.call_args.args[0])
    assert "c.Categoria AS categoria" in sql and "g.Codigo AS grupo" in sql
    assert "LEFT JOIN ProductosFinancieros.GrupoProducto" in sql
    modelo = Comision.model_validate(
        {
            "id_comision": 1,
            "codigo_comision": "RET-VEN",
            "tipo_comision": "Retiro",
            "tipo_calculo": "Fijo",
            "valor": "0.10",
            "nombre_canal": "Ventanilla",
            "descripcion": "Retiro",
            "categoria": "DIFERENCIADO",
            "grupo": None,
        }
    )
    assert modelo.model_dump(by_alias=True)["categoria"] == "DIFERENCIADO"
    assert modelo.model_dump(by_alias=True)["grupo"] is None
