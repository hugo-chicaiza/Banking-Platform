"""Multientidad, fase 4: generador, permisos, cobertura y guardas. Sin motor SQL."""

import re
from pathlib import Path

import pytest

from scripts import generar_aislamiento as g
from scripts.probar_fuga import (
    BLOQUEADO,
    CATEGORIAS,
    es_desechable,
    resolver,
    veredicto,
)
from scripts.verificar_aislamiento import revisar

_MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations"
_GUARDA = "SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()"


def _tabla(esquema, tabla, grupo: str | None = "Propia", tipo: str | None = "smallint"):
    return {"esquema": esquema, "tabla": tabla, "grupo": grupo, "tipo": tipo}


_TABLAS = [
    _tabla("Caja", "Jornada"),
    _tabla("Catalogo", "Paises", "Común", None),
    _tabla("Organizacion", "Entidad", "Registro de entidades"),
]


def test_una_politica_desactivada_por_esquema_con_filtro_y_bloqueo():
    archivos = g.politicas(_TABLAS)
    assert set(archivos) == {
        "10_politica_Caja.up.sql",
        "10_politica_Caja.down.sql",
        "activar_Caja.sql",
        "desactivar_Caja.sql",
    }
    alta = archivos["10_politica_Caja.up.sql"]
    assert "fn_Filtro(IdEntidad) ON [Caja].[Jornada]" in alta
    assert "fn_Bloqueo(IdEntidad) ON [Caja].[Jornada]" in alta
    assert "STATE = OFF" in alta and "STATE = ON," not in alta
    assert "STATE = ON);" in archivos["activar_Caja.sql"]
    assert "STATE = ON" not in "".join(
        v for k, v in archivos.items() if k != "activar_Caja.sql"
    )


def test_todo_el_sql_tiene_guarda_y_es_un_solo_lote():
    archivos = g._base() | g.politicas(_TABLAS) | g.rol([])
    for nombre, sql in archivos.items():
        assert sql.index(_GUARDA) < sql.index("BEGIN TRANSACTION"), nombre
        assert not re.search(r"^\s*GO\s*$", sql, re.MULTILINE), nombre
        assert sql.isascii(), nombre


def test_la_exencion_de_respaldos_es_solo_de_lectura():
    base = g._base()["00_base.up.sql"]
    filtro, bloqueo = base.split("CREATE FUNCTION")[1:]
    assert g.ROL_LECTURA in filtro and g.ROL_LECTURA not in bloqueo
    assert f"ADD MEMBER {g.USUARIO_RESPALDOS}" in base


def test_una_propia_sin_columna_detiene_el_generador():
    with pytest.raises(ValueError, match="sin IdEntidad"):
        g.politicas([_tabla("Caja", "Jornada", tipo=None)])


@pytest.mark.parametrize(
    "sql,esperado",
    [
        ("INSERT A.T (x) VALUES (1)", {"INSERT"}),
        ("UPDATE x SET a=1 FROM A.T AS x", {"UPDATE"}),
        ("WITH x AS (SELECT * FROM A.T) UPDATE x SET a=1", {"UPDATE"}),
        ("DELETE x FROM A.T x", {"DELETE"}),
        (
            (
                "MERGE A.T AS d USING @o ON 1=1 WHEN MATCHED THEN UPDATE SET a=1 "
                "WHEN NOT MATCHED THEN INSERT (a) VALUES (1);"
            ),
            {"INSERT", "UPDATE"},
        ),
    ],
)
def test_reconoce_las_escrituras(sql, esperado):
    assert {a for a, e, t in g.analizar(sql)[1] if (e, t) == ("A", "T")} == esperado


def test_un_alias_sin_resolver_no_pasa_en_silencio():
    with pytest.raises(ValueError):
        g.analizar("UPDATE x SET a=1")


def test_los_permisos_son_por_objeto_y_segun_su_tipo():
    objetos = [
        {"esquema": "A", "nombre": n, "tipo": t}
        for n, t in (("T", "U"), ("V", "V"), ("f", "FN "), ("p", "P"), ("s", "SO"))
    ]
    refs = {("a", "t"), ("A", "V"), ("A", "f"), ("A", "p"), ("A", "s"), ("A", "no")}
    concesiones = g.permisos(objetos, refs, {("INSERT", "A", "T")}, "cooperativa")
    assert [c.split(" TO ")[0].replace("OBJECT::", "") for c in concesiones] == [
        "GRANT INSERT ON [A].[T]",
        "GRANT SELECT ON [A].[T]",
        "GRANT SELECT ON [A].[V]",
        "GRANT EXECUTE ON [A].[f]",
        "GRANT EXECUTE ON [A].[p]",
        "GRANT UPDATE ON [A].[s]",
    ]


def test_el_sql_dinamico_de_un_procedimiento_requiere_permiso():
    definicion = "EXEC sys.sp_executesql N'SELECT 1 FROM A.T WHERE e=''A''';"
    assert ("A", "T") in g.uso_dinamico([definicion])


def test_el_codigo_actual_se_analiza_completo():
    refs, escrituras = g.uso_del_codigo()
    assert {
        ("INSERT", "Organizacion", "Entidad"),
        ("UPDATE", "Seguridad", "SesionActividad"),
        ("UPDATE", "Transacciones", "InterbancariaTrabajo"),
        ("UPDATE", "ProductosFinancieros", "ProductoRestriccion"),
    } <= escrituras
    assert ("Contabilidad", "usp_GenerarNumeroAsiento") in refs
    assert ("E201", "LineaReclasificacion") in refs
    # El corte E201 va por su propio principal
    assert not [r for r in refs if r[0] == "E201" and r[1].startswith("usp_")]


def test_lo_que_el_codigo_escribe_esta_clasificado():
    sql = "".join(
        r.read_text(encoding="ascii")
        for r in _MIGRACIONES.glob("*/*_multientidad_*.up.sql")
    )
    clasificadas = set(re.findall(r"\(N'(\w+)', N'", sql)) | {"Entidad"}
    # Opcionales que no están en la base: la de demostración y una previa a la línea base
    clasificadas |= {"CreditoInstrumentoDemo", "SubProductoComision"}
    _, escrituras = g.uso_del_codigo()
    assert {t for _, _, t in escrituras} - clasificadas == set()


def _predicado(clase, funcion, operacion=None, tabla="Jornada", esquema="Caja"):
    return {
        "esquema": esquema,
        "tabla": tabla,
        "clase": clase,
        "operacion": operacion,
        "definicion": f"([Aislamiento].[{funcion}]([IdEntidad]))",
    }


_COMPLETOS = [_predicado("FILTER", "fn_Filtro"), _predicado("BLOCK", "fn_Bloqueo")]


def test_la_cobertura_completa_pasa():
    assert revisar(_TABLAS, _COMPLETOS) == []


@pytest.mark.parametrize(
    "predicados",
    [
        [],
        _COMPLETOS[:1],
        [_COMPLETOS[0], _predicado("BLOCK", "fn_Bloqueo", "AFTER INSERT")],
        [_COMPLETOS[0], _predicado("BLOCK", "fn_Filtro")],
        [
            *_COMPLETOS,
            _predicado("FILTER", "fn_Filtro", tabla="Entidad", esquema="Organizacion"),
        ],
    ],
)
def test_la_cobertura_incompleta_falla(predicados):
    assert revisar(_TABLAS, predicados)


def test_una_tabla_sin_clasificar_falla():
    assert revisar([_tabla("Caja", "Nueva", None)], [])


@pytest.mark.parametrize(
    "nombre,marca,permitida",
    [
        ("Copia_desechable", "1", True),
        ("Copia_desechable", None, False),
        ("CooperativaDB", "1", False),
        ("SeguridadDB", "1", False),
    ],
)
def test_la_prueba_de_fuga_solo_corre_en_una_copia_marcada(nombre, marca, permitida):
    assert es_desechable(nombre, marca) is permitida


@pytest.mark.parametrize(
    "error,esperado",
    [
        (None, "fuga"),
        ("... (33504) ...", "ok"),
        ("... (229) ...", "sin permiso"),
        ("... (515) ...", "no concluyente"),
    ],
)
def test_solo_el_error_esperado_cuenta_como_proteccion(error, esperado):
    assert veredicto(error, BLOQUEADO) == esperado


def test_el_registro_de_entidades_de_seguridad_es_solo_lectura():
    objetos = [{"esquema": "Organizacion", "nombre": "Entidad", "tipo": "U"}]
    refs, escrituras = g.uso_del_codigo()
    seguridad = g.permisos(objetos, refs, escrituras, "seguridad")
    assert [c.split()[1] for c in seguridad] == ["SELECT"]
    cooperativa = g.permisos(objetos, refs, escrituras, "cooperativa")
    assert {c.split()[1] for c in cooperativa} == {"SELECT", "INSERT", "UPDATE"}


_TODO_OK = [("[A].[T]", "control positivo", "ok")] + [
    ("[A].[T]", "FK f" if c == "FK" else c, "ok") for c in CATEGORIAS
]


@pytest.mark.parametrize(
    "resultados,codigo",
    [
        (_TODO_OK, 0),
        ([*_TODO_OK, ("[A].[T]", "lectura cruzada", "fuga")], 1),
        ([*_TODO_OK, ("[A].[T]", "FK g", "requiere fase 3")], 1),
        ([r for r in _TODO_OK if not r[1].startswith("FK")], 2),
        ([*_TODO_OK, ("[A].[U]", "control positivo", "ok")], 2),
        ([("[A].[T]", "control positivo", "ok")], 2),
        ([], 2),
    ],
)
def test_la_prueba_de_fuga_no_aprueba_sin_haber_probado(resultados, codigo):
    assert resolver(resultados)[0] == codigo
