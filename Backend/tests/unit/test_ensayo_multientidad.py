"""Ensayo de multientidad: lo que se puede probar sin motor SQL."""

from contextlib import contextmanager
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


_ESTADISTICAS = (
    "User 'u' does not have permission to run DBCC SHOW_STATISTICS for object "
    "'[Credito].[Impuesto]'."
)
_LOGIN = (
    "Error SQL71501: Error validating element [u]: User: [u] has an unresolved "
    "reference to Login [l]."
)
_RLS = (
    "*** The row-level security policies of this database restrict some users' ability "
    "to access data in these tables: '[A].[B], [C].[D]'. Please verify that the "
    "credentials you're using have sufficient privileges to access all the data in "
    "these tables."
)


@pytest.mark.parametrize(
    "salida",
    [
        # apóstrofo dentro del valor
        "*** Error exporting database:Incorrect value 'O'Secreto' for column 'x'.",
        # truncamiento y clave duplicada repartidos en varias líneas
        (
            "Error SQL72014: Msg 2628. String or binary data would be truncated. "
            "Truncated value: 'Secreto\nSecreto dos'."
        ),
        (
            "Msg 2627. Cannot insert duplicate key. The duplicate key value is (1,\n"
            "Secreto)."
        ),
        # guion sin «*** Error» delante
        "The executed script:\nINSERT INTO t VALUES (\n N'Secreto')",
        # texto sin comillas
        "Error importing row Secreto 0102030405 a@secreto.ec",
        # una plantilla con algo más en la misma línea
        _ESTADISTICAS + " Secreto",
    ],
)
def test_de_sqlpackage_no_sale_texto_libre(salida):
    texto = e.mensajes(salida)
    for dato in ("Secreto", "0102030405"):
        assert dato not in texto
    assert e.OMITIDA in texto or "SQL72014" in texto


def test_las_causas_conocidas_salen_antes_que_los_avisos():
    texto = e.mensajes(
        f"{_RLS}\nExporting data\n"
        "*** Error exporting database:Could not export schema and data.\n"
        f"One or more errors occurred. ({_ESTADISTICAS}) ({_ESTADISTICAS})\n"
        f"{_LOGIN}\n"
    )
    assert texto.split(" | ") == [
        "sin permiso de SHOW_STATISTICS sobre [Credito].[Impuesto]",
        "SQL71501 el usuario [u] referencia sin resolver al login [l]",
        "aviso de RLS (tablas omitidas)",
        e.OMITIDA,
    ]


def test_de_un_error_desconocido_quedan_los_codigos():
    texto = e.mensajes("Error SQL72045: Script execution error.\nMsg 547 en Secreto")
    assert texto == "SQL72045 | Msg 547"
    assert e.mensajes("") == "sin salida"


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


# --- El ensayo según el estado de la copia ---

LIMPIA = (False, False)
APLICADA = (True, True)
PREVIA_SIN_POLITICAS = (True, False)


class Falso(e.Ensayo):
    """Sin base: anota en `registro` lo que el guion haría, en orden."""

    def __init__(
        self,
        trabajo: Path,
        estados: dict[str, tuple[bool, bool]],
        rompe: str = "",
        otra_entidad: bool = False,
        sin_aplicar: tuple[str, ...] = (),
    ) -> None:
        self.sin_aplicar = sin_aplicar
        self.trabajo = trabajo
        self.estados = estados
        self.rompe = rompe
        self.otra_entidad = otra_entidad
        self.fallos, self.avisos, self.tiempos = [], [], []
        self.fase4_puesta = False
        self.registro: list[str] = []
        self.sueltas: list[tuple[str, bool]] = []

    @contextmanager
    def paso(self, nombre):
        yield

    def anotar(self, texto):
        self.registro.append(texto)
        if texto == self.rompe:
            raise e.FalloEnsayo("roto")

    def preparar(self):
        self.anotar("preparar")

    def estado(self, base):
        return self.estados[base]

    def pendientes(self, base):
        return [n for n in e.MIGRACIONES[base] if n in self.sin_aplicar]

    def politicas(self, base):
        return self.sueltas

    def orden(self, base, *sentencias, nombre=""):
        self.anotar(f"{base} {sentencias[0]}")
        self.sueltas = []

    def aplicar(self, base, *archivos):
        for archivo in archivos:
            self.anotar(f"{base} {archivo.name}")

    def generar_fase4(self, carpeta):
        for base in e.BASES:
            (carpeta / base).mkdir(parents=True)
            for nombre in (
                "00_base.up",
                "00_base.down",
                "10_politica_A.up",
                "10_politica_A.down",
                "20_rol.up",
                "20_rol.down",
                "activar_A",
                "desactivar_A",
            ):
                (carpeta / base / f"{nombre}.sql").touch()

    def generar_fase3(self, carpeta):
        self.anotar("generar fase 3")

    def fase3_ya_aplicada(self, base):
        return self.estados[base][0]

    def fase3(self, carpeta, sentido):
        self.anotar(f"fase 3 {sentido}")

    def verificar(self, etiqueta, funcion, *args):
        pass

    def esquema(self, base):
        return {}

    def particiones(self, base, nombre=""):
        return {}

    def propias(self, base):
        return ["[a].[t]"]

    def contar(self, base, tablas, entidad, usuario="", donde=""):
        filas = (
            3 if not donde else {"1": 2 if self.otra_entidad else 3, "2": 0}[donde[-1]]
        )
        return dict.fromkeys(tablas, filas)

    def admin_de_la_copia(self, base):
        return "login", "clave"

    def permisos_de(self, base):
        return set()

    def efectivos(self, base):
        return set()

    def exportar_admin(self, base, credencial, momento):
        return None

    def aislamiento(self, reales, por_entidad):
        self.anotar("aislamiento")

    def insercion(self, base, reales):
        pass

    def negaciones(self, base):
        pass

    def respaldar(self, base, credencial):
        pass

    def fuga(self, base):
        self.anotar(f"fuga {base}")


def correr(tmp_path, estados, **opciones) -> Falso:
    falso = Falso(tmp_path, dict(zip(e.BASES, estados, strict=True)), **opciones)
    falso.correr()
    return falso


def bajadas(registro: list[str]) -> list[str]:
    """Reversiones de migraciones (las de la fase 4 empiezan por 00, 10 o 20)."""
    return [x for x in registro if x.endswith(".down.sql") and " 2026" in x]


def test_copia_limpia_ensaya_todas_las_reversiones(tmp_path):
    f = correr(tmp_path, (LIMPIA, LIMPIA))
    assert not f.fallos and not f.avisos
    # Dos vueltas de cada migración
    assert len(bajadas(f.registro)) == 2 * sum(map(len, e.MIGRACIONES.values()))
    assert [x for x in f.registro if x.startswith("fase 3")] == [
        "fase 3 up",
        "fase 3 down",
        "fase 3 up",
        "fase 3 down",
    ]
    fuga = f.registro.index("fuga seguridad")
    assert (
        f.registro.index("aislamiento") < fuga < f.registro.index("fase 3 down", fuga)
    )


def test_copia_con_todo_aplicado_retira_la_fase_4_y_no_revierte_migraciones(tmp_path):
    f = correr(tmp_path, (APLICADA, APLICADA))
    assert not f.fallos
    assert not bajadas(f.registro)
    primera_subida = next(i for i, x in enumerate(f.registro) if " 2026" in x)
    for base in e.BASES:
        for guion in ("10_politica_A.down", "20_rol.down", "00_base.down"):
            assert f.registro.index(f"{base} {guion}.sql") < primera_subida
        assert f"fuga {base}" in f.registro
        assert any(a.startswith(f"{base}: la copia ya trae") for a in f.avisos)


def test_copia_aplicada_ensaya_la_reversion_de_las_que_no_trae(tmp_path):
    pendientes = (
        "202612281200_sesion_actividad_entidad",
        "202612281201_acceso_sin_entidad",
    )
    f = correr(tmp_path, (APLICADA, APLICADA), sin_aplicar=pendientes)
    assert not f.fallos
    # Solo esas, en orden inverso, y vuelven a subir
    assert bajadas(f.registro) == [
        f"seguridad {n}.down.sql" for n in reversed(pendientes)
    ]
    ultima = f.registro.index(bajadas(f.registro)[-1])
    for nombre in pendientes:
        assert f"seguridad {nombre}.up.sql" in f.registro[ultima:]


def test_pendientes_solo_las_que_la_copia_no_trae(tmp_path, monkeypatch):
    f = e.Ensayo.__new__(e.Ensayo)
    ausente = e.YA_APLICADA["202612281201_acceso_sin_entidad"]
    monkeypatch.setattr(f, "filas", lambda _, sql: [(0 if sql == ausente else 1,)])
    assert f.pendientes("seguridad") == ["202612281201_acceso_sin_entidad"]
    assert f.pendientes("cooperativa") == []


def test_las_posteriores_a_la_multientidad_se_ensayan():
    ensayadas = {n for nombres in e.MIGRACIONES.values() for n in nombres}
    assert set(e.YA_APLICADA) <= ensayadas
    assert {n[:12] for n in e.YA_APLICADA} == {
        "202612281000",
        "202612281100",
        "202612281200",
        "202612281201",
    }


def test_cada_base_segun_su_estado(tmp_path):
    f = correr(tmp_path, (PREVIA_SIN_POLITICAS, LIMPIA))
    assert not f.fallos
    assert {x.split()[0] for x in bajadas(f.registro)} == {"seguridad"}
    assert not any("10_politica_A.down" in x for x in f.registro[:2])


def test_solo_se_retira_la_fase_4_de_la_base_que_la_trae(tmp_path):
    f = correr(tmp_path, (APLICADA, LIMPIA))
    assert not f.fallos
    primera_subida = next(i for i, x in enumerate(f.registro) if " 2026" in x)
    antes = f.registro[:primera_subida]
    assert "cooperativa 00_base.down.sql" in antes
    assert not any(x.startswith("seguridad ") for x in antes)


@pytest.mark.parametrize(
    "rompe", ["seguridad 20_rol.down.sql", "seguridad activar_A.sql"]
)
def test_la_reposicion_retira_las_politicas_antes_de_recrearlas(tmp_path, rompe):
    class RompeUnaVez(Falso):
        def anotar(self, texto):
            roto, self.rompe = self.rompe, "" if texto == self.rompe else self.rompe
            self.registro.append(texto)
            if texto == roto:
                raise e.FalloEnsayo("roto")

    f = RompeUnaVez(tmp_path, dict.fromkeys(e.BASES, APLICADA), rompe=rompe)
    f.correr()
    assert len(f.fallos) == 1
    repuesto = f.registro[f.registro.index(rompe) + 1 :]
    for base in e.BASES:
        assert repuesto.index(f"{base} 10_politica_A.down.sql") < repuesto.index(
            f"{base} 10_politica_A.up.sql"
        )
    assert repuesto[-2:] == ["fuga cooperativa", "fuga seguridad"]


def test_politica_sin_guion_se_retira_antes_de_la_base(tmp_path):
    falso = Falso(tmp_path, dict.fromkeys(e.BASES, APLICADA))
    falso.sueltas = [("[x].[Vieja]", False)]
    falso.correr()
    orden = falso.registro.index("cooperativa DROP SECURITY POLICY [x].[Vieja]")
    assert orden < falso.registro.index("cooperativa 00_base.down.sql")


def test_filas_de_otra_entidad_no_revierten_la_fase_3(tmp_path):
    f = correr(tmp_path, (APLICADA, APLICADA), otra_entidad=True)
    assert not f.fallos
    assert "fase 3 down" not in f.registro
    assert any("otra entidad" in a for a in f.avisos)


@pytest.mark.parametrize(
    "rompe",
    [
        "preparar",
        "cooperativa 00_base.down.sql",
        "cooperativa 202612251201_multientidad_default_contexto.up.sql",
        "fase 3 up",
        "aislamiento",
    ],
)
def test_un_fallo_no_salta_la_prueba_de_fuga(tmp_path, rompe):
    f = correr(tmp_path, (APLICADA, APLICADA), rompe=rompe)
    assert f.fallos[0].startswith("interrumpido: FalloEnsayo")
    assert f.registro[-2:] == ["fuga cooperativa", "fuga seguridad"]
    # Con las políticas puestas: ya activas o repuestas
    assert "cooperativa activar_A.sql" in f.registro or rompe == "preparar"


def test_estado_de_la_copia():
    assert not e.trae_migraciones(40, 0)
    assert not e.trae_migraciones(40, 1)  # una tabla creada ya con contexto
    assert e.trae_migraciones(40, 39)


def test_fase3_completa_solo_si_no_queda_nada_que_cambiar(monkeypatch):
    monkeypatch.setattr(e.multientidad_fase3, "parchear", lambda _: {})

    def catalogo(*columnas):
        clave = g.Clave("a", "t", "PK_t", tuple((c, False) for c in columnas), pk=True)
        return g.Catalogo("cooperativa", {("a", "t"): "Propia"}, claves=[clave])

    assert e.fase3_completa(catalogo("Id", "IdEntidad"))
    assert not e.fase3_completa(catalogo("Id"))
