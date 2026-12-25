"""Multientidad, fase 3: generador y comprobador con metadatos de ejemplo (sin base)."""

import re
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from scripts import multientidad_fase3 as g

_MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations" / "seguridad"

_NUMERO_ASIENTO = """CREATE   PROCEDURE Contabilidad.usp_GenerarNumeroAsiento AS
BEGIN
    SET NOCOUNT ON;
    IF NOT EXISTS (SELECT 1 FROM Organizacion.Agencia WHERE IdAgencia = @IdAgencia) THROW 51302, N'x', 1;
    SELECT 1 FROM Contabilidad.AsientoContable WHERE NumeroAsiento LIKE @Prefijo;
END;"""

CAJA, MOV = ("Caja", "Caja"), ("Ventas", "Movimiento")


def _k(tabla, nombre, *columnas, **extra):
    return g.Clave(
        tabla[0], tabla[1], nombre, tuple((c, False) for c in columnas), **extra
    )


def _catalogo() -> g.Catalogo:
    grupos = {
        CAJA: "Propia",
        MOV: "Propia",
        ("Catalogo", "Moneda"): "Común",
        ("Credito", "Impuesto"): "Común",
        ("E201", "Plan"): "Decidir",
        ("Migracion", "Bitacora"): None,
    }
    claves = [
        _k(CAJA, "PK_Caja", "IdCaja", pk=True, restriccion=True, agrupado=True),
        _k(CAJA, "UQ_Caja_Codigo", "Codigo", restriccion=True),
        _k(MOV, "PK_Mov", "IdMov", pk=True, restriccion=True, agrupado=True),
        g.Clave(
            *MOV,
            "UX_Mov_Clave",
            (("Fecha", True), ("Clave", False)),
            ("Monto", "IdEntidad"),
            filtro="([Clave] IS NOT NULL)",
            opciones=("FILLFACTOR = 90",),
        ),
        _k(("Catalogo", "Moneda"), "PK_Moneda", "IdMoneda", pk=True, restriccion=True),
    ]
    fks = [
        g.Foranea(*MOV, "FK_Mov_Caja", ("IdCaja",), CAJA, ("IdCaja",), "CASCADE"),
        g.Foranea(
            *MOV,
            "FK_Mov_CodigoCaja",
            ("CodigoCaja",),
            CAJA,
            ("Codigo",),
            no_confiable=True,
        ),
        g.Foranea(*MOV, "FK_Mov_Padre", ("IdPadre",), MOV, ("IdMov",)),
        g.Foranea(
            *MOV, "FK_Mov_Moneda", ("IdMoneda",), ("Catalogo", "Moneda"), ("IdMoneda",)
        ),
        g.Foranea("Credito", "Impuesto", "FK_Imp_Caja", ("IdCaja",), CAJA, ("IdCaja",)),
        g.Foranea("E201", "Plan", "FK_Plan_Mov", ("IdMov",), MOV, ("IdMov",)),
    ]
    return g.Catalogo(
        "cooperativa",
        grupos,
        claves,
        fks,
        {"Contabilidad.usp_GenerarNumeroAsiento": _NUMERO_ASIENTO},
    )


def _por_nombre(objetos):
    return {o.nombre: o for o in objetos}


def test_las_claves_propias_incluyen_la_entidad():
    claves = _por_nombre(g.transformar(_catalogo())[0])
    assert claves["PK_Caja"].nombres == ("IdCaja", "IdEntidad")
    assert claves["UQ_Caja_Codigo"].nombres == ("IdEntidad", "Codigo")
    indice = claves["UX_Mov_Clave"]
    assert indice.columnas == (("IdEntidad", False), ("Fecha", True), ("Clave", False))
    assert indice.incluidas == ("Monto",)
    assert indice.filtro == "([Clave] IS NOT NULL)"
    assert claves["PK_Moneda"].nombres == ("IdMoneda",)


def test_las_fk_propias_son_compuestas_y_su_padre_tiene_la_clave():
    claves, fks = g.transformar(_catalogo())
    fks, claves = _por_nombre(fks), _por_nombre(claves)
    caja = fks["FK_Mov_Caja"]
    assert caja.columnas == ("IdEntidad", "IdCaja")
    assert caja.ref_columnas == ("IdEntidad", "IdCaja")
    assert caja.al_borrar == "CASCADE"
    assert claves["UQ_Caja_IdEntidad_IdCaja"].nombres == ("IdEntidad", "IdCaja")
    assert claves["UQ_Movimiento_IdEntidad_IdMov"].nombres == ("IdEntidad", "IdMov")
    # La FK a un único que no es PK reutiliza ese único ya convertido
    assert "UQ_Caja_IdEntidad_Codigo" not in claves
    assert fks["FK_Mov_CodigoCaja"].no_confiable
    assert fks["FK_Mov_Moneda"].columnas == ("IdMoneda",)


def test_las_tablas_no_propias_conservan_su_fk_simple_con_clave_de_apoyo():
    claves, fks = g.transformar(_catalogo())
    fks, claves = _por_nombre(fks), _por_nombre(claves)
    assert fks["FK_Imp_Caja"].columnas == ("IdCaja",)
    assert claves["UQ_Caja_IdCaja_Global"].nombres == ("IdCaja",)
    assert claves["UQ_Movimiento_IdMov_Global"].nombres == ("IdMov",)


def test_la_comprobacion_falla_antes_y_pasa_despues():
    cat = _catalogo()
    fallos, _ = g.revisar_claves(cat)
    assert len(fallos) == 7  # cuatro claves y tres FK propias
    cat.claves, cat.foraneas = g.transformar(cat)
    fallos, avisos = g.revisar_claves(cat)
    assert fallos == []
    assert len(avisos) == 4  # dos claves de apoyo, la FK común y la sin decidir


def test_la_comprobacion_exige_emparejar_entidad_con_entidad():
    cat = _catalogo()
    cat.foraneas = [
        g.Foranea(
            *MOV,
            "FK_Cruzada",
            ("IdEntidad", "IdCaja"),
            CAJA,
            ("IdCaja", "IdEntidad"),
        )
    ]
    assert any("FK_Cruzada" in f for f in g.revisar_claves(cat)[0])


def test_la_comprobacion_falla_con_una_tabla_sin_clasificar():
    cat = _catalogo()
    cat.grupos["Caja", "Nueva"] = None
    assert "Caja.Nueva: sin grupo multientidad válido" in g.revisar_claves(cat)[0]
    with pytest.raises(ValueError, match=r"Caja\.Nueva"):
        g.generar(cat)


def test_el_sql_exige_confirmar_la_base_y_respeta_el_orden():
    subida, bajada = g.generar(_catalogo())
    for sql in (subida, bajada):
        assert sql.index("migration_database") < sql.index("BEGIN TRANSACTION")
        assert sql.count("\nGO\n") == 1
    assert "THROW 57996" in subida
    assert "THROW 57998" in bajada
    pasos = [
        "DROP CONSTRAINT [FK_Mov_Caja]",
        "DROP CONSTRAINT [PK_Caja]",
        "ADD CONSTRAINT [PK_Caja] PRIMARY KEY CLUSTERED ([IdCaja], [IdEntidad])",
        "ADD CONSTRAINT [UQ_Caja_IdEntidad_IdCaja] UNIQUE",
        "ADD CONSTRAINT [FK_Mov_Caja] FOREIGN KEY ([IdEntidad], [IdCaja])",
    ]
    posiciones = [subida.index(p) for p in pasos]
    assert posiciones == sorted(posiciones)
    assert "ON DELETE CASCADE" in subida
    assert (
        "WITH NOCHECK ADD CONSTRAINT [FK_Mov_CodigoCaja]" in subida
        and "WITH CHECK ADD CONSTRAINT [FK_Mov_Caja]" in subida
    )
    assert (
        "CREATE UNIQUE NONCLUSTERED INDEX [UX_Mov_Clave] ON [Ventas].[Movimiento] "
        "([IdEntidad], [Fecha] DESC, [Clave]) INCLUDE ([Monto]) "
        "WHERE ([Clave] IS NOT NULL) WITH (FILLFACTOR = 90)"
    ) in subida
    assert "FK_Mov_Moneda" not in subida
    # La reversión restaura la forma original, con los mismos nombres
    assert "ADD CONSTRAINT [PK_Caja] PRIMARY KEY CLUSTERED ([IdCaja])" in bajada
    assert "DROP CONSTRAINT [UQ_Caja_IdEntidad_IdCaja]" in bajada
    assert "FOREIGN KEY ([IdCaja]) REFERENCES [Caja].[Caja] ([IdCaja])" in bajada
    assert "CREATE OR ALTER   PROCEDURE" in bajada
    assert "@IdEntidad" not in bajada


def test_una_segunda_corrida_no_cambia_nada():
    cat = _catalogo()
    cat.claves, cat.foraneas = g.transformar(cat)
    cat.modulos = {n: nuevo for n, (nuevo, _) in g.parchear(cat).items()}
    assert g.transformar(cat) == (cat.claves, cat.foraneas)
    assert "sp_executesql" not in g.generar(cat)[0]


@pytest.mark.parametrize("accion", ["SET_NULL", "SET_DEFAULT"])
def test_rechaza_acciones_que_cambiarian_la_entidad(accion):
    cat = _catalogo()
    cat.foraneas[0] = replace(cat.foraneas[0], al_borrar=accion)
    with pytest.raises(ValueError, match="FK_Mov_Caja"):
        g.generar(cat)


def test_rechaza_lo_no_soportado():
    cat = _catalogo()
    cat.no_soportado = ["Caja.Caja: índice XML"]
    with pytest.raises(ValueError, match="XML"):
        g.generar(cat)


@pytest.mark.parametrize("modulos", [{}, {"Contabilidad.usp_GenerarNumeroAsiento": ""}])
def test_rechaza_un_modulo_ausente_o_distinto(modulos):
    cat = _catalogo()
    cat.modulos = modulos
    with pytest.raises(ValueError, match="usp_GenerarNumeroAsiento"):
        g.generar(cat)


def test_los_parches_casan_con_los_modulos_de_seguridad_del_repositorio():
    sql = (_MIGRACIONES / "202611271100_auditoria_integridad.up.sql").read_text(
        encoding="utf-8"
    )
    modulos = {}
    for nombre in g.PARCHES["seguridad"]:
        m = re.search(
            rf"EXEC\(N'(CREATE OR ALTER \w+ {re.escape(nombre)}\b.*?END)'\);",
            sql,
            re.DOTALL,
        )
        assert m, nombre
        modulos[nombre] = m[1].replace("''", "'")
    cambios = g.parchear(g.Catalogo("seguridad", {}, modulos=modulos))

    registro = cambios["Auditoria.usp_RegistrarEvento"][0]
    # La entidad 1 conserva el nombre del bloqueo; solo las demás llevan sufijo
    assert (
        "CONCAT(N'Auditoria.Cadena', CASE WHEN @IdEntidad <> 1 "
        "THEN CONCAT(N':', @IdEntidad) END)"
    ) in registro
    assert "WHERE IdEntidad = @IdEntidad AND Secuencia IS NOT NULL" in registro
    assert "VALUES (@IdEntidad, @UsuarioID," in registro
    assert "THROW 57997" in registro
    # La fórmula del hash no cambia: la cadena de la entidad 1 sigue verificando
    assert "fn_HashRegistro(@secuencia, @anterior, @evento," in registro
    for nombre in (
        "Auditoria.trg_Auditoria_SoloInsercion",
        "Auditoria.trg_ED_E008_Inmutable",
    ):
        assert cambios[nombre][0].count("SELECT IdEntidad,") == 2


def test_leer_agrupa_las_columnas_del_catalogo():
    comun = {"esquema": "Caja", "tabla": "Caja"}
    indice = comun | {
        "nombre": "UX_Caja",
        "tipo": 2,
        "pk": False,
        "unica": False,
        "filtro": None,
        "relleno": 80,
        "acolchado": False,
        "ignora": False,
        "deshabilitada": False,
        "descendente": False,
    }
    fk = comun | {
        "nombre": "FK_Caja",
        "ref_esquema": "Caja",
        "ref_tabla": "Caja",
        "al_borrar": "NO_ACTION",
        "al_actualizar": "NO_ACTION",
        "deshabilitada": False,
        "no_confiable": False,
        "no_replicacion": False,
    }
    respuestas = [
        [comun | {"grupo": "Propia"}],
        [
            indice | {"columna": "A", "incluida": False},
            indice | {"columna": "B", "incluida": True},
        ],
        [
            fk | {"columna": "P", "ref_columna": "X"},
            fk | {"columna": "Q", "ref_columna": "Y"},
        ],
        [{"nombre": "Caja.p", "definition": "d"}],
        [],
    ]
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.all.side_effect = respuestas
    cat = g.leer(conn, "cooperativa")
    assert cat.claves == [
        g.Clave(
            "Caja",
            "Caja",
            "UX_Caja",
            (("A", False),),
            ("B",),
            opciones=("FILLFACTOR = 80",),
        )
    ]
    assert cat.foraneas[0].columnas == ("P", "Q")
    assert cat.foraneas[0].ref_columnas == ("X", "Y")
    assert cat.modulos == {"Caja.p": "d"}


def test_la_salida_va_a_una_carpeta_nueva_y_sin_traducir_saltos(tmp_path, monkeypatch):
    monkeypatch.setattr(g, "get_engine", MagicMock())
    monkeypatch.setattr(g, "leer", MagicMock())
    monkeypatch.setattr(g, "generar", MagicMock(return_value=("a\r\nb\n", "c")))
    salida = tmp_path / "sql"
    assert g.main(["--salida", str(salida)]) == 0
    assert (salida / "fase3_seguridad.up.sql").read_bytes().endswith(b"a\r\nb\n")
    with pytest.raises(SystemExit):
        g.main(["--salida", str(salida)])


def test_la_salida_no_puede_quedar_en_migraciones():
    with pytest.raises(SystemExit):
        g.main(["--salida", str(_MIGRACIONES)])
