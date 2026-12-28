"""E0-01: ejecutor de migraciones con bitácora (apagado por defecto)."""

import hashlib
import importlib.util
from pathlib import Path
from unittest.mock import Mock

import pytest

from app.core.config.settings import Settings
from app.core.migraciones.__main__ import ConexionSql
from app.core.migraciones.archivos import ArchivoInvalido, Migracion, descubrir, lotes
from app.core.migraciones.ejecutor import (
    Ejecutor,
    MigracionRechazada,
    entidades_activas,
)

MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations"


class _Sql:
    """Base simulada: bitácora en memoria; un lote con 'FALLA' lanza error."""

    def __init__(
        self, *, base="CooperativaDB", login="admin_migraciones", bitacora=None
    ):
        self.base, self.login = base, login
        self.bitacora: dict[str, bytes] | None = bitacora
        self.pendiente: list[tuple] = []
        self.lotes: list[str] = []
        self.contexto: str | None = None
        self.lotes_entidad: list[int] = []
        self.administrativo: list[str] = []

    def valor(self, sql, **p):
        if "DB_NAME" in sql:
            return self.base
        if "ORIGINAL_LOGIN" in sql:
            return self.login
        if "OBJECT_ID('Migracion.Bitacora'" in sql:
            return 1 if self.bitacora is not None else None
        raise AssertionError(sql)

    def filas(self, sql, **p):
        return list((self.bitacora or {}).items())

    def ejecutar(self, sql, **p):
        if "CREATE TABLE Migracion.Bitacora" in sql:
            self.bitacora = {}
        elif "N'IdEntidad'" in sql:
            self.lotes_entidad.append(p["entidad"])
        elif "sp_set_session_context" in sql:
            self.contexto = p["base"]
        elif sql.startswith("INSERT INTO Migracion.Bitacora"):
            self.pendiente.append((p["archivo"], p["suma"], p["base"]))
        elif "DENY" in sql or "sp_addextendedproperty" in sql:
            self.administrativo.append(sql)
        else:
            if "FALLA" in sql:
                raise RuntimeError("error de SQL")
            self.lotes.append(sql)

    def confirmar(self):
        for archivo, suma, _ in self.pendiente:
            assert self.bitacora is not None
            self.bitacora[archivo] = suma
        self.pendiente.clear()

    def revertir(self):
        self.pendiente.clear()


def _m(archivo: str, contenido: str) -> Migracion:
    return Migracion(archivo, hashlib.sha256(contenido.encode()).digest(), contenido)


def _ejecutor(
    sql: _Sql,
    migraciones: list[Migracion],
    habilitado=True,
    login_app="app_user",
    activas=(1,),
) -> Ejecutor:
    return Ejecutor(
        sql,
        base="cooperativa",
        nombre_base="CooperativaDB",
        login_aplicacion=login_app,
        migraciones=migraciones,
        habilitado=habilitado,
        entidades=lambda: list(activas),
    )


UNO = _m(
    "202611190000_prueba_uno.up.sql",
    "CREATE TABLE A (x int);\nGO\nCREATE TABLE B (y int);",
)
DOS = _m("202611190001_prueba_dos.up.sql", "ALTER TABLE A ADD z int;")


def test_aplica_en_orden_con_bitacora_y_contexto():
    sql = _Sql()
    assert _ejecutor(sql, [UNO, DOS]).aplicar() == [UNO.archivo, DOS.archivo]
    assert sql.lotes == [
        "CREATE TABLE A (x int);",
        "CREATE TABLE B (y int);",
        "ALTER TABLE A ADD z int;",
    ]
    assert sql.bitacora == {UNO.archivo: UNO.sha256, DOS.archivo: DOS.sha256}
    assert (
        sql.contexto == "CooperativaDB"
    )  # las migraciones lo exigen antes de tocar nada


def test_segunda_ejecucion_sin_archivos_nuevos_no_cambia_nada():  # criterio 3
    sql = _Sql()
    _ejecutor(sql, [UNO]).aplicar()
    sql.lotes.clear()
    assert _ejecutor(sql, [UNO]).aplicar() == []
    assert sql.lotes == []


def test_archivo_alterado_detiene_todo_antes_de_aplicar():  # criterio 2
    sql = _Sql(bitacora={UNO.archivo: b"\x00" * 32})
    with pytest.raises(MigracionRechazada, match=UNO.archivo):
        _ejecutor(sql, [UNO, DOS]).aplicar()
    assert sql.lotes == []  # ni siquiera la pendiente DOS
    assert _ejecutor(sql, [UNO, DOS]).estado().alteradas == [UNO.archivo]


def test_migracion_que_falla_no_queda_registrada():  # criterio 4
    sql = _Sql()
    mala = _m("202611190002_prueba_mala.up.sql", "SELECT 1;\nGO\nFALLA")
    with pytest.raises(RuntimeError):
        _ejecutor(sql, [UNO, mala, DOS]).aplicar()
    assert sql.bitacora == {
        UNO.archivo: UNO.sha256
    }  # DOS no se intentó; la mala no quedó


def test_se_niega_con_el_login_de_la_aplicacion():  # criterio 5
    sql = _Sql(login="App_User")
    with pytest.raises(MigracionRechazada, match="login de la aplicación"):
        _ejecutor(sql, [UNO]).aplicar()
    with pytest.raises(MigracionRechazada):
        _ejecutor(sql, [UNO]).estado()


def test_apagado_no_aplica_pero_permite_ver_el_estado():
    sql = _Sql()
    with pytest.raises(MigracionRechazada, match="apagado"):
        _ejecutor(sql, [UNO], habilitado=False).aplicar()
    estado = _ejecutor(sql, [UNO], habilitado=False).estado()
    assert estado.pendientes == [UNO.archivo] and not estado.bitacora_instalada
    assert sql.lotes == []


def test_base_equivocada_se_rechaza():
    with pytest.raises(MigracionRechazada, match="SeguridadDB"):
        _ejecutor(_Sql(base="SeguridadDB"), [UNO]).aplicar()


def test_linea_base_se_marca_sin_ejecutar_en_la_base_compartida():
    base = _m("000000000000_linea_base.up.sql", "CREATE TABLE Todo (x int);")
    sql = _Sql()
    _ejecutor(sql, [base, UNO]).aplicar(marcar_linea_base=True)
    assert "CREATE TABLE Todo (x int);" not in sql.lotes
    assert base.archivo in (sql.bitacora or {})


def test_el_flag_viene_apagado_por_defecto():
    assert Settings.model_fields["migraciones_habilitadas"].default is False


def test_descubrir_valida_nombres_orden_y_sellos(tmp_path):
    (tmp_path / "202611190001_b_dos.up.sql").write_text("SELECT 2;")
    (tmp_path / "202611190000_a_uno.up.sql").write_text("SELECT 1;")
    (tmp_path / "202611190000_a_uno.down.sql").write_text("-- reversión")
    assert [m.archivo for m in descubrir(tmp_path)] == [
        "202611190000_a_uno.up.sql",
        "202611190001_b_dos.up.sql",
    ]
    (tmp_path / "202611190001_c_repetido.up.sql").write_text("SELECT 3;")
    with pytest.raises(ArchivoInvalido, match="repetidos"):
        descubrir(tmp_path)
    (tmp_path / "202611190001_c_repetido.up.sql").unlink()
    (tmp_path / "cambio_suelto.sql").write_text("SELECT 4;")
    with pytest.raises(ArchivoInvalido, match="cambio_suelto.sql"):
        descubrir(tmp_path)


@pytest.mark.parametrize("base", ["cooperativa", "seguridad"])
def test_las_carpetas_del_repositorio_cumplen_la_convencion(base):
    assert descubrir(MIGRACIONES / base)


def test_lotes_parte_por_go():
    assert lotes("A;\nGO\n  go ;\nB;\nGO") == ["A;", "B;"]
    assert lotes("SELECT 'GO';") == ["SELECT 'GO';"]  # GO dentro de un texto no separa


def test_generador_de_linea_base_tipos_y_literales():
    ruta = Path(__file__).resolve().parents[2] / "scripts" / "generar_linea_base.py"
    spec = importlib.util.spec_from_file_location("generar_linea_base", ruta)
    assert spec and spec.loader
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    assert modulo._tipo("nvarchar", 100, 0, 0) == "nvarchar(50)"
    assert modulo._tipo("varchar", -1, 0, 0) == "varchar(max)"
    assert modulo._tipo("decimal", 9, 18, 2) == "decimal(18,2)"
    assert modulo._literal("O'Brien") == "N'O''Brien'"
    assert modulo._literal(None) == "NULL" and modulo._literal(b"\x01\xff") == "0x01ff"


def test_la_suma_no_depende_de_los_fines_de_linea(tmp_path):
    ruta = tmp_path / "202611190000_a_uno.up.sql"
    ruta.write_bytes(b"SELECT 1;\nGO\n")
    lf = descubrir(tmp_path)[0].sha256
    ruta.write_bytes(b"SELECT 1;\r\nGO\r\n")
    assert descubrir(tmp_path)[0].sha256 == lf


def test_fija_la_entidad_y_clasifica_la_bitacora():
    sql = _Sql()
    _ejecutor(sql, [UNO]).aplicar()
    assert sql.lotes_entidad == [1]
    assert any("sp_addextendedproperty" in s for s in sql.administrativo)
    assert any("@u <> N'dbo'" in s for s in sql.administrativo)


def test_varias_entidades_exigen_declarar_el_recorrido_antes_de_ejecutar():
    comun = _m("202611190003_a.up.sql", "-- multientidad: una-vez\nSELECT 1;")
    sql = _Sql()
    with pytest.raises(MigracionRechazada, match=DOS.archivo):
        _ejecutor(sql, [comun, DOS], activas=(1, 2)).aplicar()
    assert sql.lotes == [] and sql.bitacora is None


def test_por_entidad_se_repite_y_una_vez_usa_la_principal():
    comun = _m("202611190003_a.up.sql", "-- multientidad: una-vez\nSELECT 1;")
    cada = _m("202611190004_b.up.sql", "-- multientidad: por-entidad\nSELECT 2;")
    sql = _Sql()
    _ejecutor(sql, [comun, cada], activas=(1, 2)).aplicar()
    assert sql.lotes_entidad == [1, 1, 2]
    assert len(sql.lotes) == 3


def test_registrar_marca_solo_la_lista_sin_ejecutar():
    sql = _Sql()
    assert _ejecutor(sql, [UNO, DOS]).registrar([UNO.archivo]) == [UNO.archivo]
    assert sql.lotes == [] and sql.bitacora == {UNO.archivo: UNO.sha256}
    assert _ejecutor(sql, [UNO, DOS]).estado().pendientes == [DOS.archivo]


@pytest.mark.parametrize(
    "lista",
    [
        [],
        [UNO.archivo, "202611190009_no_existe.up.sql"],
        [UNO.archivo, UNO.archivo],
        ["*"],
    ],
)
def test_registrar_rechaza_toda_la_lista_sin_escribir(lista):
    sql = _Sql()
    with pytest.raises(MigracionRechazada):
        _ejecutor(sql, [UNO, DOS]).registrar(lista)
    assert sql.bitacora is None


class _Registro:
    def __init__(self, columna, filas=()):
        self.columna, self._filas = columna, list(filas)

    def valor(self, sql, **p):
        return "SeguridadDB" if "DB_NAME" in sql else self.columna

    def filas(self, sql, **p):
        return self._filas


def test_entidades_activas_del_registro():
    assert entidades_activas(_Registro(None), "SeguridadDB") == [1]
    assert entidades_activas(_Registro(1, [(1,), (2,)]), "SeguridadDB") == [1, 2]
    with pytest.raises(MigracionRechazada):
        entidades_activas(_Registro(1), "OtraDB")


def test_un_error_en_un_resultado_posterior_del_lote_no_se_pierde():
    class Cursor:
        resultados = 1

        def execute(self, sql):
            pass

        def nextset(self):
            if self.resultados:
                self.resultados -= 1
                raise RuntimeError("segundo resultado")
            return False

        def close(self):
            pass

    conexion = ConexionSql.__new__(ConexionSql)
    conexion._conn = Mock()
    conexion._conn.connection.cursor.return_value = Cursor()
    with pytest.raises(RuntimeError):
        conexion.ejecutar("UPDATE A SET x = 1; SELECT 1/0;")


def test_la_lista_de_registro_no_sale_de_la_carpeta_actual(tmp_path, monkeypatch):
    from app.core.migraciones.__main__ import _nombres

    dentro = tmp_path / "trabajo"
    dentro.mkdir()
    (dentro / "lista.txt").write_text("# nota\na.up.sql\n", encoding="utf-8")
    (tmp_path / "fuera.txt").write_text("b.up.sql\n", encoding="utf-8")
    monkeypatch.chdir(dentro)

    assert _nombres("lista.txt") == ["a.up.sql"]
    with pytest.raises(MigracionRechazada):
        _nombres("../fuera.txt")
