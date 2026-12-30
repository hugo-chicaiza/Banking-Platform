"""Multientidad, fase 4: generador, permisos, cobertura y guardas. Sin motor SQL."""

import re
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from sqlalchemy.exc import DBAPIError

from scripts import generar_aislamiento as g
from scripts import probar_fuga
from scripts.probar_fuga import (
    BLOQUEADO,
    CATEGORIAS,
    ESCRITOR,
    USUARIO,
    _intento,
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


def test_respaldos_recibe_db_ddladmin_con_el_ddl_negado_y_se_revierte():
    archivos = g._base()
    alta, baja = archivos["00_base.up.sql"], archivos["00_base.down.sql"]
    guarda = f"IF DATABASE_PRINCIPAL_ID(N'{g.USUARIO_RESPALDOS}') IS NOT NULL\nBEGIN"
    concesiones = alta.split(guarda)[1].split("END;")[0]
    rol = concesiones.index("ALTER ROLE db_ddladmin ADD MEMBER AdminRespaldos;")
    assert {"ALTER", "ALTER ANY SECURITY POLICY"} <= set(g.NEGADOS_RESPALDOS)
    for permiso in g.NEGADOS_RESPALDOS:
        assert concesiones.index(f"DENY {permiso} TO AdminRespaldos;") < rol
    retiro = baja.split(guarda)[1].split("END;")[0]
    assert "ALTER ROLE db_ddladmin DROP MEMBER AdminRespaldos;" in retiro
    for permiso in g.NEGADOS_RESPALDOS:
        assert f"REVOKE {permiso} FROM AdminRespaldos;" in retiro


def test_los_permisos_propios_de_azure_se_niegan_solo_si_existen():
    archivos = g._base()
    alta, baja = archivos["00_base.up.sql"], archivos["00_base.down.sql"]
    rol = alta.index("ALTER ROLE db_ddladmin ADD MEMBER")
    for permiso in g.NEGADOS_SI_EXISTEN:
        condicion = f"WHERE permission_name = N'{permiso}')"
        assert alta.index(condicion) < rol
        assert f"DENY {permiso} TO AdminRespaldos" in alta
        assert condicion in baja
        assert f"REVOKE {permiso} FROM AdminRespaldos" in baja


def test_la_confirmacion_manual_fija_base_y_entidad():
    sql = (
        g._BACKEND / "scripts" / "sql" / "multientidad" / "confirmar_base.sql"
    ).read_text(encoding="utf-8")
    # Leído con otra página de códigos, se detiene antes de confirmar la base
    assert sql.index("IF UNICODE(N'ú') <> 250") < sql.index("sp_set_session_context @")
    assert "-f 65001" in sql
    assert "@key = N'migration_database', @value = N'$(BaseDestino)'" in sql
    assert "DECLARE @e smallint = 1;" in sql
    assert "@key = N'IdEntidad', @value = @e;" in sql


def test_un_esquema_que_no_es_identificador_detiene_el_generador():
    with pytest.raises(ValueError, match="no admitido"):
        g.politicas([_tabla("Caja'--", "Jornada")])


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


@pytest.mark.parametrize(
    "sql,accion",
    [
        ("DELETE TOP (100) FROM A.T WHERE e <= 1", "DELETE"),
        ("DELETE TOP (:n) A.T", "DELETE"),
        ("UPDATE x WITH (UPDLOCK) SET a=1 FROM A.T x", "UPDATE"),
        ("UPDATE TOP (5) x SET a=1 FROM A.T AS x", "UPDATE"),
        ("DELETE x OUTPUT deleted.id INTO @ids FROM A.T x", "DELETE"),
        ("DELETE FROM x FROM A.T x", "DELETE"),
        ("WITH x AS (SELECT TOP (1) * FROM A.T) DELETE FROM x", "DELETE"),
    ],
)
def test_reconoce_las_formas_de_update_y_delete(sql, accion):
    assert g.analizar(sql)[1] == {(accion, "A", "T")}


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE x SET a=1",
        "SET NOCOUNT ON\nUPDATE x SET a=1",
        "DELETE TOP (1) FROM x",
        "UPDATE x WITH (UPDLOCK) SET a=1",
        "DELETE FROM ",
        "UPDATE {tabla} SET a=1",
    ],
)
def test_un_destino_sin_resolver_no_pasa_en_silencio(sql):
    with pytest.raises(ValueError):
        g.analizar(sql)


@pytest.mark.parametrize(
    "sql", ["DELETE", "SELECT 1 FROM A.T FOR UPDATE ", "-- update de la fila\nSELECT 1"]
)
def test_lo_que_no_es_una_sentencia_no_estorba(sql):
    assert g.analizar(sql)[1] == set()


def test_la_salida_no_puede_estar_dentro_del_repositorio():
    with pytest.raises(SystemExit):
        g.main(["--salida", str(g._BACKEND.parent / "salida")])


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
        ("DELETE", "Seguridad", "SesionInvalidada"),
    } <= escrituras
    assert ("Contabilidad", "usp_GenerarNumeroAsiento") in refs
    # Tablas declaradas con table(): el analizador exige nombre y esquema literales
    assert ("UPDATE", "Transacciones", "TransferenciaRecibida") in escrituras
    assert ("UPDATE", "Credito", "CreditoSolicitud") in escrituras
    assert ("E201", "LineaReclasificacion") in refs
    # El corte E201 va por su propio principal
    assert not [r for r in refs if r[0] == "E201" and r[1].startswith("usp_")]


def test_lo_que_el_codigo_escribe_esta_clasificado():
    sql = "".join(
        r.read_text(encoding="ascii")
        for r in _MIGRACIONES.glob("*/*_multientidad_*.up.sql")
    )
    clasificadas = set(re.findall(r"\(N'(\w+)', N'", sql)) | {
        "Entidad",
        "EntidadModulo",
    }
    # Las tablas nuevas declaran la propiedad al crearse, fuera de las migraciones AIS.
    for ruta in _MIGRACIONES.glob("*/*.up.sql"):
        ddl = ruta.read_text(encoding="utf-8")
        clasificadas.update(
            re.findall(
                r"sp_addextendedproperty\s+@name=N'multientidad',\s*@value=N'(?:Propia|Común)',"
                r"[^;]+@level1type=N'TABLE',\s*@level1name=N'(\w+)'",
                ddl,
            )
        )
    # Opcionales que no están en la base: la de demostración y una previa a la línea base
    clasificadas |= {"CreditoInstrumentoDemo", "SubProductoComision"}
    # Técnica, sin política: bitácora de plataforma
    clasificadas.add("AccesoSinEntidad")
    _, escrituras = g.uso_del_codigo()
    assert {t for _, _, t in escrituras} - clasificadas == set()


def test_el_rol_cubre_lo_que_la_siembra_inserta():
    nombres = [
        "Contabilidad.FechaContable",
        "Contabilidad.PlantillaBoveda",
        "Contabilidad.ClaseCuentaProducto",
        "Credito.Impuesto",
        "Credito.TipoCreditoImpuesto",
        "Credito.TipoCreditoSeguro",
        "Credito.CuentaPagoRubro",
        "Transacciones.CategoriaServicio",
        "Transacciones.InterbancariaConfiguracion",
        "Auditoria.ReglaAlerta",
        "Parametros.CampoAdicional",
        "Parametros.CampoRol",
        "Parametros.Etiqueta",
        "Parametros.Ayuda",
        "Parametros.SerieIndice",
        "Parametros.SerieIndiceValor",
        "ProductosFinancieros.SubProductoCalendario",
    ]
    sembradas = [s.clave for s in (*g.TABLAS_COOPERATIVA, *g.TABLAS_SEGURIDAD)]
    assert {tuple(n.split(".")) for n in nombres} <= set(sembradas)
    leidas = list(g.TABLAS_SOLO_LEIDAS)
    objetos = [{"esquema": e, "nombre": t, "tipo": "U"} for e, t in sembradas + leidas]
    refs, escrituras = g.uso_del_codigo()
    concesiones = set(g.permisos(objetos, refs, escrituras, "cooperativa"))
    for e, t in sembradas:
        for accion in ("SELECT", "INSERT"):
            assert (
                f"GRANT {accion} ON OBJECT::[{e}].[{t}] TO {g.ROL_APP};" in concesiones
            )
    for e, t in leidas:
        assert f"GRANT SELECT ON OBJECT::[{e}].[{t}] TO {g.ROL_APP};" in concesiones


def test_los_padres_de_lo_sembrado_se_pueden_leer():
    def fk(esquema, tabla, ref_tabla):
        return {
            "esquema": esquema,
            "tabla": tabla,
            "ref_esquema": "Catalogo",
            "ref_tabla": ref_tabla,
        }

    foraneas = [fk("Credito", "Impuesto", "Uno"), fk("Cuentas", "Cuenta", "Dos")]
    assert g.padres_de_semillas(foraneas) == {("Catalogo", "Uno")}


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
        ([*_TODO_OK, ("[A].[U]", "lectura", "sin permiso")], 2),
        ([*_TODO_OK, ("[A].[U]", "control positivo", "sin datos")], 2),
        ([*_TODO_OK, ("[A].[T]", "FK g", "no concluyente")], 2),
        ([], 2),
    ],
)
def test_la_prueba_de_fuga_no_aprueba_sin_haber_probado(resultados, codigo):
    assert resolver(resultados)[0] == codigo


@pytest.mark.parametrize(
    "error,esperado,usados",
    [
        ("(229) sin permiso", "(33504)", [USUARIO, ESCRITOR]),
        ("(33504) bloqueado", "(33504)", [USUARIO]),
    ],
)
def test_sin_permiso_el_bloqueo_se_prueba_con_el_usuario_de_escritura(
    error, esperado, usados
):
    probados, actual = [], [""]

    def ejecutar(sentencia, *_):
        sql = str(sentencia)
        if sql.startswith("EXECUTE AS"):
            actual[0] = sql.split("'")[1]
        elif sql.startswith("INSERT"):
            probados.append(actual[0])
            texto = error if actual[0] == USUARIO else "(33504) bloqueado"
            raise DBAPIError(sql, {}, Exception(texto))
        return MagicMock()

    conn = MagicMock()
    conn.execute.side_effect = ejecutar
    assert (
        veredicto(_intento(conn, 2, "INSERT A.T DEFAULT VALUES")[1], esperado) == "ok"
    )
    assert probados == usados
    assert actual[0] == USUARIO


@pytest.mark.parametrize(
    "fila,error,esperado",
    [
        ((3,), None, "ok"),
        ((0,), None, "no concluyente"),
        (None, "(229)", "no concluyente"),
    ],
)
def test_el_control_sin_filtro_exige_ver_filas_ajenas(
    monkeypatch, fila, error, esperado
):
    llamadas = []

    def intento(conn, entidad, sql, **opciones):
        llamadas.append((entidad, opciones["antes"]))
        return fila, error

    monkeypatch.setattr(probar_fuga, "_intento", intento)
    valor = probar_fuga._control_sin_filtro(MagicMock(), "[s].[t]", "s.[p]")
    assert valor == esperado
    assert llamadas == [
        (2, ["ALTER SECURITY POLICY s.[p] DROP FILTER PREDICATE ON [s].[t]"])
    ]
    # Si la batería no detectara el filtro quitado, no puede dar por buena la base
    codigo, _ = probar_fuga.resolver([("[s].[t]", "control sin filtro", valor)])
    assert codigo == 2


@pytest.mark.parametrize("de_b", [0, 5])
def test_con_datos_en_b_las_escrituras_quitan_sus_filas(monkeypatch, de_b):
    """Sus claves naturales, iguales a las de la 1, taparían la prueba con un 2627."""
    llamadas = []

    def intento(conn, entidad, sql, parametros=None, leer=False, antes=(), muestra=""):
        llamadas.append((entidad, sql, list(antes)))
        if leer:
            filas = {1: 0 if "<> 1" in sql else 3, 2: de_b, None: 0}[entidad]
            return (0 if "<> 2" in sql else filas,), None
        return 0, None

    monkeypatch.setattr(probar_fuga, "_intento", intento)
    casos = probar_fuga._probar_tabla(
        MagicMock(),
        "[s].[hija]",
        ["[IdEntidad]", "[IdPadre]"],
        [("FK_x", ["[IdPadre]", "[IdEntidad]"], ("s", "padre"))],
        ["NOCHECK_HIJA"],
        {("s", "padre"): ["NOCHECK_PADRE"]},
    )
    assert ("lectura cruzada desde A", "ok") in casos if de_b else True
    escrituras = {s.split()[0]: antes for _, s, antes in llamadas if antes}
    actualizar = next(s for _, s, _ in llamadas if "SET IdEntidad = IdEntidad" in s)
    assert actualizar.endswith("WHERE IdEntidad <> 2")
    insertar = escrituras["INSERT"]
    borrados = [x for x in insertar if x.startswith("DELETE")]
    if not de_b:
        assert not borrados
        return
    assert borrados == [
        "DELETE FROM [s].[hija] WHERE IdEntidad = 2",
        "DELETE FROM [s].[padre] WHERE IdEntidad = 2",
    ]
    assert "NOCHECK_PADRE" in insertar
    # La FK probada se vuelve a activar después de borrar
    assert insertar[-1] == "ALTER TABLE [s].[hija] CHECK CONSTRAINT [FK_x]"
