"""Ensayo de multientidad: lo que se puede probar sin motor SQL."""

from pathlib import Path

import pytest

from scripts import ensayo_multientidad as e
from scripts import multientidad_fase3 as g

_RAIZ = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    "salida",
    [
        (
            "Msg 2627, Level 14, State 1, Server x, Line 3\n"
            "Violation of PRIMARY KEY constraint 'PK_Cliente'. Cannot insert duplicate key in "
            "object 'Clientes.Cliente'. The duplicate key value is (0102030405, 998877)."
        ),
        (
            "[23000] [Microsoft][ODBC Driver 18 for SQL Server][SQL Server]Violation of UNIQUE KEY "
            "constraint 'PK_Cliente'. Cannot insert duplicate key in object 'Clientes.Cliente'. "
            "The duplicate key value is (0102030405). (2627) (SQLExecDirectW)"
        ),
    ],
)
def test_el_resumen_de_un_error_no_lleva_datos(salida):
    texto = e.resumir(salida)
    assert "2627" in texto
    assert "PK_Cliente" in texto
    assert "Clientes.Cliente" in texto
    assert "0102030405" not in texto
    assert "998877" not in texto


def test_el_resumen_muestra_el_texto_de_los_throw_propios():
    salida = "Msg 57996, Level 16, State 1, Server x, Line 9\nAplique antes la fase 2."
    assert "Aplique antes la fase 2." in e.resumir(salida)


def test_el_resumen_muestra_una_opcion_de_sqlcmd_no_admitida():
    assert "'-v'" in e.resumir("Sqlcmd: '-v': Unknown Option. Enter '-?' for help.")


def test_un_valor_entre_parentesis_no_pasa_por_codigo():
    assert "123456" not in e.resumir("The duplicate key value is (123456); fin")
    assert "2627" in e.resumir("... (2627); [23000] [Microsoft] ...")


@pytest.mark.parametrize(
    "salida,admisible",
    [
        ("sin probar: [a].[b] · control positivo: sin datos", True),
        ("sin probar: sin ningún caso de FK", False),
        ("sin probar: [a].[b]: sin bloqueo comprobado", False),
        ("sin probar: [a].[b] · lectura: no concluyente", False),
        ("Negado: x no está marcada como copia desechable.", False),
    ],
)
def test_la_fuga_solo_admite_tablas_sin_datos(salida, admisible):
    assert e.solo_sin_datos(salida) is admisible


def test_los_mensajes_de_sqlpackage_salen_sin_valores():
    salida = (
        "Processing Table '[Clientes].[Cliente]'.\n"
        "*** Error exporting database:The permissions granted to user 'ensayo_respaldo' "
        "are insufficient on table '[Clientes].[Cliente]'.\n"
        "Value 'Juan Perez' 0102030405 a@b.ec; Password=secreta;\n"
        "The duplicate key value is (Juan, 7).\n"
    )
    texto = e.mensajes(salida)
    assert "are insufficient" in texto
    assert "'ensayo_respaldo'" in texto
    assert "[Clientes].[Cliente]" in texto
    for dato in ("Juan", "0102030405", "a@b.ec", "secreta"):
        assert dato not in texto


def test_un_valor_tras_n_comilla_sigue_oculto():
    assert "dato" not in e.mensajes("*** Incorrect value N'dato' here")


def test_un_apostrofo_posesivo_no_oculta_el_resto_del_mensaje():
    texto = e.mensajes("*** Policies restrict some users' ability. Grant X to 'ab cd'.")
    assert "ability. Grant X to" in texto
    assert "ab cd" not in texto


def test_de_una_linea_larga_quedan_el_principio_y_el_final():
    texto = e.mensajes("*** inicio " + "[Esquema].[Tabla], " * 100 + "requisito final")
    assert "inicio" in texto and texto.endswith("requisito final")


def test_sin_lineas_de_error_se_muestra_el_final():
    assert e.mensajes("Connecting\nTime elapsed") == "Connecting | Time elapsed"


def test_una_excepcion_del_motor_se_describe_sin_su_texto():
    exc = RuntimeError("23000", "valor secreto 1712345678 (2627) (SQLExecDirectW)")
    texto = e.describir(exc)
    assert "2627" in texto
    assert "secreto" not in texto


@pytest.mark.parametrize(
    "servidores,nombres",
    [
        (["prod.database.windows.net"], ["A_desechable"]),
        (["localhost"], ["CooperativaDB"]),
    ],
)
def test_solo_corre_contra_copias_locales(servidores, nombres):
    with pytest.raises(e.FalloEnsayo):
        e.exigir_desechable(servidores, nombres)
    e.exigir_desechable(["localhost"], ["CooperativaDB_desechable"])


def test_la_reversion_ignora_create_or_alter_y_detecta_cambios():
    assert e.normalizar_modulo(
        "CREATE   PROCEDURE p AS\r\nSELECT 1;"
    ) == e.normalizar_modulo("CREATE OR ALTER PROCEDURE p AS\nSELECT 1;")
    assert e.diferencias({"clave": {("a", 1)}}, {"clave": {("a", 2)}}) == [
        "clave falta: a",
        "clave sobra: a",
    ]
    assert e.diferencias({"clave": {("a", 1)}}, {"clave": {("a", 1)}}) == []


def test_las_migraciones_del_ensayo_existen_en_las_dos_direcciones():
    for base, nombres in e.MIGRACIONES.items():
        for nombre in nombres:
            for sentido in ("up", "down"):
                assert (
                    _RAIZ / "migrations" / base / f"{nombre}.{sentido}.sql"
                ).is_file()


def test_la_guarda_de_la_fase_3_solo_mira_las_tablas_propias():
    catalogo = g.Catalogo("seguridad", {}, modulos={})
    parches = g.PARCHES["seguridad"]
    g.PARCHES["seguridad"] = {}
    try:
        subida = g.generar(catalogo)[0]
    finally:
        g.PARCHES["seguridad"] = parches
    assert "p.name = N'multientidad'" in subida
    assert "CONVERT(nvarchar(40), p.value) = N'Propia'" in subida


def test_el_default_nuevo_no_dispara_la_guarda_de_la_fase_3():
    sql = (
        _RAIZ
        / "migrations"
        / "seguridad"
        / "202612251201_multientidad_default_contexto.up.sql"
    ).read_text(encoding="ascii")
    assert "SESSION_CONTEXT(N''IdEntidad'')), 1)) FOR IdEntidad" in sql


def test_el_error_real_va_antes_que_los_avisos():
    texto = e.mensajes(
        "*** The row-level security policies restrict some users' ability.\n"
        "Exporting data\n"
        "*** Error exporting database:Could not export schema and data.\n"
        "Error SQL71501: User: [u] has an unresolved reference to Login [l].\n"
    )
    assert texto.startswith("Error SQL71501")
    assert "Could not export" in texto and "row-level" not in texto


def test_tras_el_error_no_se_publica_el_guion_que_fallo():
    texto = e.mensajes(
        "*** Error importing database:Could not import package.\n"
        "Error SQL72014: Msg 547.\n"
        "Error SQL72045: Script execution error.  The executed script:\n"
        "ALTER TABLE [A].[B] ADD CONSTRAINT [C]\n"
        "    CHECK (x <> 'secreto');\n"
        "Error SQL72014: Msg 2627 final.\n"
    )
    assert "ALTER TABLE" not in texto and "CHECK" not in texto
    assert "SQL72045" in texto and "2627 final" in texto
