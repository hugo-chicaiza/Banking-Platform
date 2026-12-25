"""Multientidad, fase 1: migraciones, comprobación y huellas de aprobación."""

import re
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from app.modules.contabilidad import plantillas
from app.modules.parametros import general
from app.modules.productos import numeracion, programacion
from scripts.verificar_multientidad import revisar

_MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations"


def _ups(base: str) -> list[Path]:
    return sorted((_MIGRACIONES / base).glob("*_multientidad_*.up.sql"))


# 190 + 29 propias más UsuarioAtajoInicio; 275 clasificadas más esa tabla (y el
# registro de SeguridadDB, que se etiqueta aparte: 37 + 1 + 1 = 39)
@pytest.mark.parametrize(
    "base,propias,etiquetadas", [("cooperativa", 190, 238), ("seguridad", 30, 39)]
)
def test_las_migraciones_cubren_la_clasificacion(base, propias, etiquetadas):
    sql = "".join(r.read_text(encoding="ascii") for r in _ups(base))
    etiquetas = re.findall(r"^    \(N'(\w+)', (N'.*?)\)[,;]$", sql, re.MULTILINE)
    registro = sql.count("@value = N'Registro de entidades'")
    assert len(etiquetas) + registro == etiquetadas
    assert sum(g == "N'Propia'" for _, g in etiquetas) == propias
    # Agencia ya tenía la columna: la migración de identidad le cambia el tipo
    altas = re.findall(r"ADD IdEntidad smallint NOT NULL CONSTRAINT \[DF_(\w+)_", sql)
    # Más Credito.Impuesto y Transacciones.CategoriaServicio, reclasificadas después
    reclasificadas = 2 if base == "cooperativa" else 0
    assert len(altas) == propias - (base == "cooperativa") + reclasificadas


@pytest.mark.parametrize("base", ["cooperativa", "seguridad"])
def test_cada_migracion_tiene_reversion(base):
    for ruta in _ups(base):
        assert ruta.with_name(ruta.name.replace(".up.", ".down.")).is_file()


def _fila(**cambios):
    return {
        "esquema": "Caja",
        "tabla": "Jornada",
        "grupo": "Propia",
        "tipo": "smallint",
        "anulable": False,
        "defecto": "DF_Jornada_IdEntidad",
    } | cambios


def test_la_comprobacion_acepta_lo_correcto_y_la_bitacora_del_ejecutor():
    sin_columna = {"tipo": None, "anulable": None, "defecto": None}
    assert (
        revisar(
            [
                _fila(),
                _fila(grupo="Común", **sin_columna),
                _fila(esquema="Migracion", tabla="Bitacora", grupo=None),
            ]
        )
        == []
    )


@pytest.mark.parametrize(
    "cambios",
    [
        {"grupo": None},
        {"grupo": "Otra"},
        {"tipo": None, "anulable": None},
        {"tipo": "tinyint"},
        {"anulable": True},
        {"defecto": None},
    ],
)
def test_la_comprobacion_detecta_fallos(cambios):
    assert len(revisar([_fila(**cambios)])) == 1


def _conexion(filas):
    conn = MagicMock()
    resultado = conn.execute.return_value.mappings.return_value
    resultado.__iter__.side_effect = lambda: iter(filas)
    resultado.all.return_value = filas
    resultado.first.return_value = filas[0]
    resultado.one_or_none.return_value = filas[0]
    return conn


# Las huellas de aprobación deben dar lo mismo antes y después de la columna
@pytest.mark.parametrize(
    "leer",
    [
        lambda c: numeracion.reglas(c, 1),
        lambda c: programacion.filas(c, "cupos", 1),
        lambda c: programacion.subproducto(c, 1),
    ],
    ids=["numeracion", "programacion-filas", "programacion-subproducto"],
)
def test_los_lectores_no_exponen_la_entidad(leer):
    fila = {"IdSubProducto": 1, "EstadoSubProducto": "Activo"}
    assert leer(_conexion([fila | {"IdEntidad": 1}])) == leer(_conexion([fila]))


def test_el_historial_de_parametros_no_expone_la_entidad(monkeypatch):
    monkeypatch.setattr(general, "definicion", lambda *a, **k: {"IdParametro": 1})
    fila = {"IdParametroValor": 1, "Valor": "2"}
    assert general.version(_conexion([fila | {"IdEntidad": 1}]), "X") == (
        general.version(_conexion([fila]), "X")
    )


def test_la_huella_de_plantilla_no_cambia(monkeypatch):
    monkeypatch.setattr(plantillas.repository, "bloquear_contabilizacion", MagicMock())
    monkeypatch.setattr(
        plantillas.repository, "obtener_lineas_plantilla", lambda *a, **k: []
    )
    fila = {"CodigoPlantilla": "X", "Estado": False, "CreadoPor": "sujeto_prueba"}
    objetivo = MagicMock(id="1", agencia=None, tipo="PlantillaAsiento")
    monkeypatch.setattr(plantillas, "_id_objetivo", lambda o: 1)
    antes = plantillas._pendiente(_conexion([fila]), objetivo)
    despues = plantillas._pendiente(_conexion([fila | {"IdEntidad": 1}]), objetivo)
    assert plantillas._huella(antes) == plantillas._huella(despues)
