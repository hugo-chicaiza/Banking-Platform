"""Datos de una sola entidad (AIS-I07.4), sin SQL Server ni MongoDB.

Ida y vuelta sobre SQLite (un esquema por archivo adjunto) con el catálogo dado; lo
propio de SQL Server (`MotorSql`) se sustituye y se prueba aparte.
"""

import copy
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Connection, Engine, create_engine, event, insert, text
from sqlalchemy.dialects import mssql
from sqlalchemy.exc import IntegrityError

from scripts import datos_entidad as d

PERSONA = ("Clientes", "Persona")
CUENTA = ("Clientes", "Cuenta")
TIPO = ("Clientes", "Tipo")
PERFIL = ("Organizacion", "Entidad")
MODULO = ("Organizacion", "EntidadModulo")

ENTIDAD = d.Columna("IdEntidad", "smallint")
COLUMNAS = {
    TIPO: (d.Columna("Id", "int"), d.Columna("Nombre", "nvarchar")),
    PERSONA: (
        d.Columna("Id", "int", identidad=True),
        ENTIDAD,
        d.Columna("IdTipo", "int"),
        d.Columna("IdReferido", "int", nula=True),
        d.Columna("Nombre", "nvarchar"),
        d.Columna("Alta", "datetime2", escala=7),
        d.Columna("Firma", "varbinary", nula=True),
    ),
    CUENTA: (
        d.Columna("Id", "int", identidad=True),
        ENTIDAD,
        d.Columna("IdPersona", "int"),
        d.Columna("Saldo", "decimal", precision=18, escala=2),
    ),
}
COLUMNAS_PERFIL = {
    PERFIL: (
        ENTIDAD,
        d.Columna("RUC", "char"),
        d.Columna("RazonSocial", "varchar"),
    ),
    MODULO: (ENTIDAD, d.Columna("Modulo", "varchar")),
}
FORANEAS = [
    d.Foranea("FK_Persona_Tipo", PERSONA, TIPO, por_entidad=False),
    d.Foranea("FK_Persona_Referido", PERSONA, PERSONA),
    d.Foranea("FK_Cuenta_Persona", CUENTA, PERSONA),
]


class MotorFalso(d.MotorSql):
    aislamiento_lectura = None

    def __init__(self) -> None:
        self.nombres = {"cooperativa": "coop_desechable", "seguridad": "seg_desechable"}
        self.desechable = True
        self.permiso = True
        self.actual_ahora = 0
        self.identidad: dict[int, dict[str, str | None]] = {
            1: {"organizacion": "org-a", "ruc": None},
            2: {"organizacion": "org-b", "ruc": None},
        }
        self.llamadas: list[tuple[Any, ...]] = []
        self.catalogo = d.Catalogo(
            {PERSONA: "Propia", CUENTA: "Propia", TIPO: "Común"},
            dict(COLUMNAS),
            list(FORANEAS),
            {CUENTA: ["trg_activo"]},
            {("Clientes", "Seq"): (5, 1)},
        )

    def _base(self, conn: Any) -> str:
        return conn.engine.url.database.rsplit("/", 1)[-1].split(".")[0]

    def leer_catalogo(self, conn):
        cat = copy.deepcopy(self.catalogo)
        tabla = PERFIL if self._base(conn).startswith("cooperativa") else MODULO
        cat.grupos[tabla] = "Registro de entidades"
        cat.columnas[tabla] = COLUMNAS_PERFIL[tabla]
        return cat

    def comprobar_permisos(self, conn):
        if not self.permiso:
            raise d.ErrorDatos("Permiso insuficiente")

    def secuencia_actual(self, conn, secuencia):
        return self.actual_ahora or self.catalogo.secuencias[secuencia][0]

    def fijar_entidad(self, conn, id_entidad):
        pass

    def base(self, conn):
        return "srv", self.nombres[self._base(conn)], self.desechable

    def entidades(self, conn):
        return sorted(self.identidad)

    def identidad_entidad(self, conn, id_entidad):
        return self.identidad.get(id_entidad)

    def disparador(self, conn, tabla, nombre, activo):
        self.llamadas.append(("disparador", tabla, nombre, activo))

    def foranea(self, conn, fk, modo):
        self.llamadas.append(("foranea", fk.nombre, modo))

    def avanzar_secuencia(self, conn, secuencia, siguiente):
        self.llamadas.append(("secuencia", siguiente))


def _motor_sqlite(carpeta: Path, base: str) -> Engine:
    motor = create_engine(f"sqlite:///{(carpeta / f'{base}.db').as_posix()}")

    @event.listens_for(motor, "connect")
    def adjuntar(conexion, _registro):
        for esquema in ("Clientes", "Organizacion"):
            ruta = (carpeta / f"{base}_{esquema}.db").as_posix()
            conexion.execute(f"ATTACH '{ruta}' AS {esquema}")

    with motor.begin() as conn:
        conn.execute(
            text("CREATE TABLE Clientes.Tipo (Id int PRIMARY KEY, Nombre text)")
        )
        conn.execute(
            text(
                "CREATE TABLE Clientes.Persona (Id integer PRIMARY KEY, IdEntidad int,"
                " IdTipo int, IdReferido int, Nombre text, Alta text, Firma blob)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE Clientes.Cuenta (Id integer PRIMARY KEY, IdEntidad int,"
                " IdPersona int, Saldo numeric)"
            )
        )
        conn.execute(text("INSERT INTO Clientes.Tipo VALUES (1, 'Natural')"))
        conn.execute(
            text(
                "CREATE TABLE Organizacion.Entidad (IdEntidad int PRIMARY KEY,"
                " RUC text, RazonSocial text)"
            )
        )
        conn.execute(
            text("CREATE TABLE Organizacion.EntidadModulo (IdEntidad int, Modulo text)")
        )
    return motor


def _sembrar(conn: Any, entidad: int, desde: int) -> None:
    persona = d.tabla_core(PERSONA, COLUMNAS[PERSONA])
    cuenta = d.tabla_core(CUENTA, COLUMNAS[CUENTA])
    conn.execute(
        insert(persona),
        [
            {
                "Id": desde + i,
                "IdEntidad": entidad,
                "IdTipo": 1,
                "IdReferido": desde if i else None,
                "Nombre": f"socio\u2028{entidad}-{i}",
                "Alta": "2026-01-02 03:04:05.1234567",
                "Firma": b"\x00\x01" if i else None,
            }
            for i in range(2)
        ],
    )
    conn.execute(
        insert(cuenta),
        [{"Id": desde, "IdEntidad": entidad, "IdPersona": desde, "Saldo": "10.25"}],
    )
    base = conn.engine.url.database.rsplit("/", 1)[-1].split(".")[0]
    tabla = PERFIL if base.startswith(("cooperativa", "origen_coop")) else MODULO
    valores = (
        {"IdEntidad": entidad, "RUC": f"ruc{entidad}", "RazonSocial": f"C{entidad}"}
        if tabla == PERFIL
        else {"IdEntidad": entidad, "Modulo": f"caja{entidad}"}
    )
    conn.execute(insert(d.tabla_core(tabla, COLUMNAS_PERFIL[tabla])), [valores])


class Documentos:
    def __init__(self, *docs: dict[str, Any]) -> None:
        self.docs = {x["_id"]: x for x in docs}

    def find(self, filtro):
        opciones = filtro.get("$or", [filtro])
        return [
            x
            for x in self.docs.values()
            if any(x.get("idEntidad") == o["idEntidad"] for o in opciones)
        ]

    def find_one(self, filtro):
        return self.docs.get(filtro["_id"])

    def insert_one(self, doc):
        assert doc["_id"] not in self.docs
        self.docs[doc["_id"]] = doc

    def delete_one(self, filtro):
        self.docs.pop(filtro["_id"], None)


@pytest.fixture
def mundo(tmp_path):
    """Origen con dos entidades y su archivo exportado de la entidad 2."""
    motor = MotorFalso()
    origen = {}
    for base in d.BASES:
        carpeta = tmp_path / f"origen_{base}"
        carpeta.mkdir()
        origen[base] = _motor_sqlite(carpeta, base)
        with origen[base].begin() as conn:
            _sembrar(conn, 1, 1)
            _sembrar(conn, 2, 101)
    documentos = Documentos(
        {"_id": "a", "idEntidad": 1, "contenido": b"A"},
        {"_id": "b", "idEntidad": 2, "contenido": b"B"},
    )
    archivo = tmp_path / "entidad2.zip"
    d.exportar(motor, origen, archivo, 2, documentos)
    return motor, origen, archivo, documentos


def _destino(tmp_path: Path, *, con: tuple[int, ...] = (1,)) -> dict[str, Engine]:
    motores = {}
    for base in d.BASES:
        carpeta = tmp_path / f"destino_{base}"
        carpeta.mkdir()
        motores[base] = _motor_sqlite(carpeta, base)
        with motores[base].begin() as conn:
            for entidad in con:
                _sembrar(conn, entidad, 1 if entidad == 1 else 101)
    return motores


def _contenido(motor: Engine, entidad: int) -> dict[tuple[str, str], Any]:
    with motor.connect() as conn:
        return {
            t: d.huella(d.leer_filas(conn, t, COLUMNAS[t], entidad), COLUMNAS[t])
            for t in (PERSONA, CUENTA)
        }


def _importar(motor, destino, archivo, documentos, **opciones):
    opciones.setdefault("id_entidad", 2)
    opciones.setdefault(
        "confirmar",
        {
            "cooperativa": ("SRV", "coop_desechable"),
            "seguridad": ("srv", "seg_desechable"),
        },
    )
    return d.importar(motor, destino, archivo, documentos, **opciones)


def _perfil(destino, base="cooperativa", entidad=2):
    tabla = PERFIL if base == "cooperativa" else MODULO
    with destino[base].connect() as conn:
        return d.leer_filas(conn, tabla, COLUMNAS_PERFIL[tabla], entidad)


def test_restaura_una_entidad_sin_tocar_la_otra(mundo, tmp_path):
    motor, origen, archivo, _ = mundo
    destino = _destino(tmp_path)
    antes = {b: _contenido(destino[b], 1) for b in d.BASES}
    documentos = Documentos({"_id": "a", "idEntidad": 1, "contenido": b"A"})

    resumen = _importar(motor, destino, archivo, documentos)

    assert resumen.pop("avisos")[0].startswith("cooperativa: no exportadas")
    assert resumen == {"cooperativa": 4, "seguridad": 4, "documentos": 1}
    assert _perfil(destino) == [[2, "ruc2", "C2"]]
    assert _perfil(destino, "seguridad") == [[2, "caja2"]]
    assert _perfil(destino, entidad=1) == [[1, "ruc1", "C1"]]
    for base in d.BASES:
        assert _contenido(destino[base], 1) == antes[base]
        assert _contenido(destino[base], 2) == _contenido(origen[base], 2)
    assert set(documentos.docs) == {"a", "b"}
    assert documentos.docs["b"]["contenido"] == b"B"


def test_respeta_disparadores_y_claves(mundo, tmp_path):
    motor, _, archivo, _ = mundo
    motor.catalogo.foraneas.append(
        d.Foranea("FK_apagada", PERSONA, PERSONA, deshabilitada=True)
    )
    _importar(motor, _destino(tmp_path), archivo, None, sin_documentos=True)
    por_base = [
        ("disparador", CUENTA, "trg_activo", False),
        ("foranea", "FK_Persona_Referido", "quitar"),
        ("foranea", "FK_Persona_Referido", "validar"),
        ("disparador", CUENTA, "trg_activo", True),
    ]
    assert motor.llamadas == por_base * 2


def test_se_niega_si_la_entidad_tiene_datos(mundo, tmp_path):
    motor, _, archivo, documentos = mundo
    destino = _destino(tmp_path, con=(1, 2))
    with destino["cooperativa"].begin() as conn:
        conn.execute(text("UPDATE Clientes.Cuenta SET Saldo = 0 WHERE IdEntidad = 2"))
    antes = _contenido(destino["cooperativa"], 2)
    with pytest.raises(d.ErrorDatos, match="ya tiene datos"):
        _importar(motor, destino, archivo, documentos)
    assert _contenido(destino["cooperativa"], 2) == antes
    assert motor.llamadas == []


def test_exige_base_desechable_siempre(mundo, tmp_path):
    motor, _, archivo, documentos = mundo
    motor.desechable = False
    destino = _destino(tmp_path)
    with pytest.raises(d.ErrorDatos, match="desechable"):
        _importar(motor, destino, archivo, documentos)
    assert _contenido(destino["cooperativa"], 2)[PERSONA]["filas"] == 0


def test_reemplaza_los_datos_de_la_entidad(mundo, tmp_path):
    motor, origen, archivo, documentos = mundo
    destino = _destino(tmp_path, con=(1, 2))
    with destino["cooperativa"].begin() as conn:
        conn.execute(text("UPDATE Clientes.Cuenta SET Saldo = 0 WHERE IdEntidad = 2"))
        conn.execute(
            text(
                "UPDATE Organizacion.Entidad SET RazonSocial = 'x' WHERE IdEntidad = 2"
            )
        )
    antes = _contenido(destino["cooperativa"], 1)
    _importar(motor, destino, archivo, documentos, reemplazar=True)
    assert _contenido(destino["cooperativa"], 1) == antes
    assert _contenido(destino["cooperativa"], 2) == _contenido(origen["cooperativa"], 2)
    assert _perfil(destino) == [[2, "ruc2", "C2"]]


def test_no_reemplaza_el_perfil_de_otra_cooperativa(mundo, tmp_path):
    motor, _, archivo, documentos = mundo
    destino = _destino(tmp_path, con=(1, 2))
    with destino["cooperativa"].begin() as conn:
        conn.execute(
            text("UPDATE Organizacion.Entidad SET RUC = 'z' WHERE IdEntidad = 2")
        )
    with pytest.raises(d.ErrorDatos, match="otra cooperativa"):
        _importar(motor, destino, archivo, documentos, reemplazar=True)


def test_entidad_indicada_distinta_del_archivo(mundo, tmp_path):
    motor, _, archivo, documentos = mundo
    with pytest.raises(d.ErrorDatos, match="otra entidad"):
        _importar(motor, _destino(tmp_path), archivo, documentos, id_entidad=1)


def test_confirma_tambien_el_servidor(mundo, tmp_path):
    motor, _, archivo, documentos = mundo
    confirmar = {
        "cooperativa": ("otro", "coop_desechable"),
        "seguridad": ("srv", "seg_desechable"),
    }
    with pytest.raises(d.ErrorDatos, match="servidor"):
        _importar(motor, _destino(tmp_path), archivo, documentos, confirmar=confirmar)


def test_sin_permiso_no_exporta(mundo, tmp_path):
    motor, origen, _, documentos = mundo
    motor.permiso = False
    archivo = tmp_path / "incompleta.zip"
    with pytest.raises(d.ErrorDatos, match="Permiso"):
        d.exportar(motor, origen, archivo, 2, documentos)
    assert not archivo.exists()


def test_confirmacion_parcial_se_puede_reintentar(mundo, tmp_path, monkeypatch):
    motor, origen, archivo, _ = mundo
    destino = _destino(tmp_path)
    documentos = Documentos()
    motor.catalogo.secuencias = {("Clientes", "Seq"): (2, 1)}
    original = Connection.commit

    def fallar(conn):
        if "seguridad" in str(conn.engine.url):
            raise OSError("corte")
        original(conn)

    monkeypatch.setattr(Connection, "commit", fallar)
    with pytest.raises(d.ErrorDatos, match="confirmadas: cooperativa"):
        _importar(motor, destino, archivo, documentos)
    assert set(documentos.docs) == {"b"}

    monkeypatch.setattr(Connection, "commit", original)
    resumen = _importar(motor, destino, archivo, documentos)
    assert resumen["cooperativa"] == "ya restaurada"
    assert any("coop_desechable: secuencia" in x for x in resumen["avisos"])
    assert resumen["seguridad"] == 4
    for base in d.BASES:
        assert _contenido(destino[base], 2) == _contenido(origen[base], 2)


def test_confirmacion_incierta_conserva_documentos(mundo, tmp_path, monkeypatch):
    motor, _, archivo, _ = mundo
    documentos = Documentos()

    def fallar(conn):
        raise OSError("sin respuesta")

    destino = _destino(tmp_path)
    monkeypatch.setattr(Connection, "commit", fallar)
    with pytest.raises(d.ErrorDatos, match="ninguna segura"):
        _importar(motor, destino, archivo, documentos)
    assert set(documentos.docs) == {"b"}


def _cambiar_identidad(motor):
    motor.identidad[2] = {"organizacion": "otra", "ruc": None}


def _sin_registro(motor):
    del motor.identidad[2]


def _fk_sin_entidad(motor):
    motor.catalogo.foraneas.append(
        d.Foranea("FK_mala", CUENTA, PERSONA, por_entidad=False)
    )


def _sin_clasificar(motor):
    motor.catalogo.grupos[("Clientes", "Nueva")] = None


def _esquema_distinto(motor):
    motor.catalogo.columnas[CUENTA] += (d.Columna("Nueva", "int"),)


def _otro_nombre(motor):
    motor.nombres["seguridad"] = "otra_desechable"


@pytest.mark.parametrize(
    ("alterar", "mensaje"),
    [
        (_cambiar_identidad, "misma cooperativa"),
        (_sin_registro, "registro del destino"),
        (_fk_sin_entidad, "FK_mala"),
        (_sin_clasificar, "sin clasificar"),
        (_esquema_distinto, "esquema"),
        (_otro_nombre, "base confirmados"),
    ],
)
def test_negativas_no_cambian_nada(mundo, tmp_path, alterar, mensaje):
    motor, _, archivo, documentos = mundo
    destino = _destino(tmp_path)
    alterar(motor)
    documentos = Documentos()
    with pytest.raises(d.ErrorDatos, match=mensaje):
        _importar(motor, destino, archivo, documentos)
    for base in d.BASES:
        assert _contenido(destino[base], 2)[PERSONA]["filas"] == 0
    assert documentos.docs == {}


def test_catalogo_comun_distinto(mundo, tmp_path):
    motor, _, archivo, _ = mundo
    destino = _destino(tmp_path)
    with destino["seguridad"].begin() as conn:
        conn.execute(text("UPDATE Clientes.Tipo SET Nombre = 'Juridica'"))
    with pytest.raises(d.ErrorDatos, match="Clientes.Tipo"):
        _importar(motor, destino, archivo, None, sin_documentos=True)


def test_fallo_en_la_segunda_base_revierte_ambas_y_documentos(mundo, tmp_path):
    motor, _, archivo, _ = mundo
    destino = _destino(tmp_path)
    with destino["seguridad"].begin() as conn:
        # Choque de clave con una fila de otra entidad
        conn.execute(text("INSERT INTO Clientes.Cuenta VALUES (101, 1, 1, 1)"))
    documentos = Documentos()
    with pytest.raises(IntegrityError) as fallo:
        _importar(motor, destino, archivo, documentos)
    for base in d.BASES:
        assert _contenido(destino[base], 2)[PERSONA]["filas"] == 0
    assert documentos.docs == {}
    # El motivo que se imprime no lleva la sentencia ni valores
    assert "socio" not in d.describir(fallo.value)


def test_documento_distinto_con_la_misma_clave(mundo, tmp_path):
    motor, _, archivo, _ = mundo
    destino = _destino(tmp_path)
    ocupada = {"_id": "b", "idEntidad": 1, "contenido": b"otro"}
    documentos = Documentos(dict(ocupada))
    with pytest.raises(d.ErrorDatos, match="misma clave"):
        _importar(motor, destino, archivo, documentos)
    assert documentos.docs == {"b": ocupada}
    assert _contenido(destino["cooperativa"], 2)[PERSONA]["filas"] == 0


def test_detecta_cambios_en_otra_entidad(mundo, tmp_path):
    motor, _, archivo, _ = mundo
    destino = _destino(tmp_path)

    def estropear(conn, secuencia):
        conn.execute(text("UPDATE Clientes.Cuenta SET Saldo = 0 WHERE IdEntidad = 1"))
        return 100

    motor.secuencia_actual = estropear  # type: ignore[method-assign]
    motor.catalogo.secuencias = {("Clientes", "Seq"): (1, 1)}
    antes = _contenido(destino["cooperativa"], 1)
    with pytest.raises(d.ErrorDatos, match="otra entidad"):
        _importar(motor, destino, archivo, None, sin_documentos=True)
    assert _contenido(destino["cooperativa"], 1) == antes


def test_secuencia_compartida_no_se_toca(mundo, tmp_path):
    motor, _, archivo, _ = mundo
    motor.catalogo.secuencias = {("Clientes", "Seq"): (2, 1)}
    resumen = _importar(motor, _destino(tmp_path), archivo, None, sin_documentos=True)
    assert not [x for x in motor.llamadas if x[0] == "secuencia"]
    assert any("Clientes.Seq atrasada" in a for a in resumen["avisos"])


@pytest.mark.parametrize(("releida", "esperadas"), [(0, [6, 6]), (9, [])])
def test_secuencia_sola_se_relee_antes_de_avanzar(mundo, tmp_path, releida, esperadas):
    motor, _, archivo, _ = mundo
    motor.catalogo.secuencias = {("Clientes", "Seq"): (2, 1)}
    motor.identidad = {2: motor.identidad[2]}
    motor.actual_ahora = releida
    _importar(motor, _destino(tmp_path, con=()), archivo, None, sin_documentos=True)
    assert [x[1] for x in motor.llamadas if x[0] == "secuencia"] == esperadas


def test_archivo_con_filas_de_otra_entidad(mundo, tmp_path):
    motor, _, archivo, _ = mundo
    manifiesto, bases, documentos = d.leer_paquete(archivo)
    bases["cooperativa"].filas["Clientes.Cuenta"][0][1] = 1
    otro = tmp_path / "alterado.zip"
    d.escribir_paquete(otro, 2, manifiesto["identidad"], bases, documentos)
    with pytest.raises(d.ErrorDatos, match="otra entidad"):
        _importar(motor, _destino(tmp_path), otro, None, sin_documentos=True)


def test_exportar_no_sobrescribe_ni_escribe_en_el_repositorio(mundo):
    motor, origen, archivo, documentos = mundo
    with pytest.raises(FileExistsError):
        d.exportar(motor, origen, archivo, 2, documentos)
    with pytest.raises(d.ErrorDatos, match="fuera del repositorio"):
        d.validar_ruta_fuera_repo(Path(d.__file__).parent / "x.zip")


def test_la_entidad_1_incluye_documentos_sin_entidad():
    col = Documentos({"_id": "v"}, {"_id": "n", "idEntidad": 2})
    assert len(d.exportar_documentos(col, 1)) == 1
    assert d.filtro_documentos(2) == {"idEntidad": 2}


def test_orden_con_ciclos_y_autorreferencias():
    a, b, c = ("s", "a"), ("s", "b"), ("s", "c")
    fks = [
        d.Foranea("ab", a, b),
        d.Foranea("ba", b, a),
        d.Foranea("cc", c, c),
    ]
    orden, suspender = d.ordenar_tablas([a, b, c], fks)
    assert orden == [c, a, b]
    assert {f.nombre for f in suspender} == {"ab", "ba", "cc"}


def test_tipo_no_soportado():
    motor = MotorFalso()
    motor.catalogo.columnas[CUENTA] += (d.Columna("Zona", "sql_variant"),)
    with pytest.raises(d.ErrorDatos, match="Zona"):
        motor.catalogo.propias()


def test_sql_server_nulo_binario_identidad_y_fecha_como_texto():
    dialecto = mssql.pyodbc.dialect()
    persona = d.tabla_core(PERSONA, COLUMNAS[PERSONA])
    # Con la identidad declarada así, el dialecto emite SET IDENTITY_INSERT
    assert persona._autoincrement_column is persona.c.Id
    assert d.tabla_core(TIPO, COLUMNAS[TIPO])._autoincrement_column is None
    implementacion = persona.c.Firma.type.dialect_impl(dialecto)
    assert type(implementacion).__name__ == "_VARBINARY_pyodbc"
    columna = d.Columna("Alta", "datetime2")
    valor = "2026-01-02 03:04:05.1234567"
    assert d.deserializar(d.serializar(valor, columna), columna) == valor


def test_sql_server_enlaza_nvarchar_como_unicode():
    class Dbapi:
        SQL_VARCHAR, SQL_WVARCHAR = "varchar", "wvarchar"

    dialecto = mssql.pyodbc.dialect()
    columnas = (d.Columna("n", "nvarchar"), d.Columna("v", "varchar"))
    tabla = d.tabla_core(TIPO, columnas)
    enlaces = [
        c.type.dialect_impl(dialecto).get_dbapi_type(Dbapi)  # type: ignore[attr-defined]
        for c in tabla.columns
    ]
    assert enlaces == [("wvarchar", 0, 0), ("varchar", 0, 0)]


def test_cascada_fuera_de_la_entidad_solo_impide_reemplazar(mundo, tmp_path):
    motor, _, archivo, _ = mundo
    motor.catalogo.foraneas.append(
        d.Foranea("FK_cascada", TIPO, CUENTA, al_borrar="CASCADE")
    )
    with pytest.raises(d.ErrorDatos, match="FK_cascada"):
        _importar(
            motor,
            _destino(tmp_path),
            archivo,
            None,
            sin_documentos=True,
            reemplazar=True,
        )
    otro = tmp_path / "vacia"
    otro.mkdir()
    _importar(motor, _destino(otro), archivo, None, sin_documentos=True)


@pytest.mark.parametrize("respuesta", [0, 1])
def test_permiso_del_catalogo(respuesta):
    class Resultado:
        def scalar_one(self):
            return respuesta

    class Conexion:
        def execute(self, sentencia):
            assert "VIEW DEFINITION" in str(sentencia)
            return Resultado()

    conn: Any = Conexion()
    if respuesta:
        d.MotorSql().comprobar_permisos(conn)
    else:
        with pytest.raises(d.ErrorDatos, match="Permiso"):
            d.MotorSql().comprobar_permisos(conn)


def test_el_ddl_es_texto_constante_con_quotename():
    ejecutado: list[tuple[Any, Any]] = []

    class Conexion:
        def execute(self, sentencia, parametros):
            ejecutado.append((sentencia, parametros))

    conn: Any = Conexion()
    motor = d.MotorSql()
    motor.disparador(conn, CUENTA, "trg", False)
    motor.foranea(conn, replace(FORANEAS[1]), "validar")
    for sentencia, parametros in ejecutado:
        assert "QUOTENAME" in str(sentencia)
        assert parametros["tabla"] in ("Cuenta", "Persona")


def _limpiar_entorno(monkeypatch):
    for variable in d._SQL + d._MONGO:
        monkeypatch.delenv(variable, raising=False)


def test_importar_exige_destino_explicito(monkeypatch, capsys):
    _limpiar_entorno(monkeypatch)
    argumentos = ["importar", "--archivo", "x.zip", "--entidad", "2"]
    for base in d.BASES:
        argumentos += [f"--confirmar-servidor-{base}", "s"]
        argumentos += [f"--confirmar-base-{base}", "b"]
    assert d.main(argumentos) == 2
    assert "DATOS_ENTIDAD_MONGO_URI" in capsys.readouterr().err


@pytest.mark.parametrize("variable", [*d._SQL, *d._MONGO])
def test_exportar_no_mezcla_entorno_y_aplicacion(monkeypatch, variable):
    _limpiar_entorno(monkeypatch)
    assert d.leer_entorno(False, False) is None
    monkeypatch.setenv(variable, "x")
    with pytest.raises(d.ErrorDatos, match="Faltan variables"):
        d.leer_entorno(False, False)


@pytest.mark.parametrize(
    ("confirmar", "base", "mensaje"),
    [
        (("otro:1", "x_desechable"), "x_desechable", "Confirme"),
        (("h:1", "real"), "real", "desechable"),
    ],
)
def test_destino_de_documentos(confirmar, base, mensaje):
    uri = "mongodb://u:p@h:1/"
    entorno: dict[str, str] = {d._MONGO[0]: uri, d._MONGO[1]: base}
    with pytest.raises(d.ErrorDatos, match=mensaje):
        d.coleccion_desde(entorno, confirmar)
