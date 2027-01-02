"""Ensayo de multientidad: lo que se puede probar sin motor SQL."""

import re
import subprocess
import sys
from contextlib import contextmanager, nullcontext
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from httpx import Response

from scripts import ensayo_multientidad as e
from scripts import multientidad_fase3 as g

_RAIZ = Path(__file__).resolve().parents[2]


def test_reportes_del_ensayo_usan_el_dia_contable_de_los_asientos(monkeypatch):
    from scripts import probar_criterios_ais as criterios

    conexion = MagicMock()
    conn = conexion.connect.return_value.__enter__.return_value
    dia_liquidado = date(2026, 12, 31)
    conn.execute.return_value.scalars.return_value = [12]
    # Rango de B y, por cada balance, (líneas, débitos, créditos) en la base
    movimientos = (2, "10.00", "10.00")
    conn.execute.return_value.one.side_effect = [
        (dia_liquidado, dia_liquidado),
        movimientos,
        movimientos,
    ]
    monkeypatch.setattr(criterios, "get_engine", lambda _: conexion)
    monkeypatch.setattr(criterios, "_en", lambda _: nullcontext())
    monkeypatch.setattr(criterios, "hoy", lambda: date(2026, 12, 30))

    pedir = MagicMock(
        return_value=Response(
            200,
            json={
                "totales": {"cuadra": True, "debitos": "10.00", "creditos": "10.00"},
                "items": [],
            },
        )
    )
    informe = criterios.Informe()
    criterios.reportes(pedir, informe)

    assert informe.fallos == 0
    assert pedir.call_count == 6
    for llamada in pedir.call_args_list:
        assert llamada.kwargs["params"]["fechaDesde"] == "2026-12-31"
        assert llamada.kwargs["params"]["fechaHasta"] == "2026-12-31"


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
    for base, nombre, _ in e.POSTERIORES:
        for sentido in ("up", "down"):
            assert (_RAIZ / "migrations" / base / f"{nombre}.{sentido}.sql").is_file()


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
        self.nombres = {b: f"{b}_desechable" for b in e.BASES}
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

    def filas(self, base, sql, *params, nombre=""):
        # La copia que trae las migraciones trae también las posteriores
        return [(int(self.estados[base][0]),)]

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

    b_real = False

    def b_es_real(self, id_entidad):
        return self.b_real

    def guardar(self, base):
        self.anotar(f"guardar {base}")

    def devolver(self, base):
        self.anotar(f"devolver {base}")

    def retiro_e201(self):
        self.anotar("retiro E201")
        return True

    def preparar_datos(self):
        self.anotar("preparar datos")

    def semillas_dos_veces(self):
        self.anotar("semillas")

    def sinteticos_dos_veces(self):
        self.anotar("sinteticos")

    def consultar_desde_cada_una(self):
        self.anotar("consultar")

    def restaurar_b(self):
        self.anotar("restaurar b")

    def fuga_por_api(self):
        self.anotar("fuga por API")

    def criterios(self):
        self.anotar("criterios")

    def lotes(self):
        self.anotar("lotes")


def correr(tmp_path, estados, **opciones) -> Falso:
    falso = Falso(tmp_path, dict(zip(e.BASES, estados, strict=True)), **opciones)
    falso.correr()
    return falso


def bajadas(registro: list[str]) -> list[str]:
    """Reversiones de migraciones (las de la fase 4 empiezan por 00, 10 o 20). Las de
    ida y vuelta corren en toda copia y se comprueban aparte."""
    propias = {f"{base} {n}.down.sql" for base, n in e.IDA_Y_VUELTA}
    return [
        x
        for x in registro
        if re.search(r" \d{12}_\w+\.down\.sql$", x) and x not in propias
    ]


@pytest.mark.parametrize("estado", [(LIMPIA, LIMPIA), (APLICADA, APLICADA)])
def test_el_traslado_de_politica_va_y_vuelve_con_la_fase_4(tmp_path, estado):
    registro = correr(tmp_path, estado).registro
    base, nombre = e.IDA_Y_VUELTA[0]
    pasos = [x.split(".")[-2] for x in registro if x.startswith(f"{base} {nombre}.")]
    assert pasos == ["up", "down", "up"]
    activar = next(i for i, x in enumerate(registro) if "activar_" in x)
    assert activar < registro.index(f"{base} {nombre}.down.sql")


def test_copia_limpia_ensaya_todas_las_reversiones(tmp_path):
    f = correr(tmp_path, (LIMPIA, LIMPIA))
    assert not f.fallos and not f.avisos
    # Dos vueltas de cada migración
    assert len(bajadas(f.registro)) == 2 * (
        sum(map(len, e.MIGRACIONES.values())) + len(e.POSTERIORES)
    )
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


def test_el_traslado_de_politica_se_puede_bajar_y_subir():
    carpeta = Path(e.__file__).parents[1] / "migrations"
    for base, nombre in e.IDA_Y_VUELTA:
        for sentido in ("up", "down"):
            assert (carpeta / base / f"{nombre}.{sentido}.sql").is_file()


def test_las_filas_que_siembra_la_aprobacion_de_administrador_se_esperan():
    migracion = "202612291600_admin_segundo_aprobador"
    antes = {"Seguridad.TransaccionesInterfaz": 44}
    despues = {"Seguridad.TransaccionesInterfaz": 46}
    assert not e.filas_distintas(antes, despues, [migracion])
    assert e.filas_distintas(antes, despues, [])


def test_las_posteriores_a_la_multientidad_se_ensayan():
    ensayadas = {n for nombres in e.MIGRACIONES.values() for n in nombres}
    assert set(e.YA_APLICADA) <= ensayadas
    assert {n[:12] for n in e.YA_APLICADA} == {
        "202612281000",
        "202612281100",
        "202612281200",
        "202612281201",
        "202612291000",
        "202612291100",
        "202612291600",
        "202612310910",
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


# --- Cooperativa 2 con datos -------------------------------------------------------

_DATOS = ["preparar datos", "semillas", "sinteticos", "consultar"]
_DATOS += [
    "fuga cooperativa",
    "fuga seguridad",
    "fuga por API",
    "criterios",
    "lotes",
    "restaurar b",
]


@pytest.fixture(autouse=True)
def _sin_motor(monkeypatch):
    monkeypatch.setattr(e.entidades, "reiniciar_registro", lambda: None)


def test_los_datos_van_antes_de_revertir_y_la_copia_vuelve(tmp_path):
    f = correr(tmp_path, (LIMPIA, LIMPIA))
    assert not f.fallos
    inicio = f.registro.index("guardar cooperativa")
    assert f.registro.index("aislamiento") < inicio
    esperado = ["guardar cooperativa", "guardar seguridad", *_DATOS]
    esperado += ["devolver cooperativa", "devolver seguridad"]
    # Devuelta la copia, la prueba de fuga de siempre y las reversiones
    esperado += ["fuga cooperativa", "fuga seguridad"]
    esperado += ["retiro E201"]
    # Las posteriores a la fase 4 bajan antes que sus políticas
    esperado += [f"{base} {n}.down.sql" for base, n, _ in e.POSTERIORES[::-1]]
    esperado += ["cooperativa desactivar_A.sql"]
    assert f.registro[inicio : inicio + len(esperado)] == esperado


@pytest.mark.parametrize("rompe", _DATOS[:4] + ["restaurar b"])
def test_una_parte_rota_no_salta_las_demas_ni_la_devolucion(tmp_path, rompe):
    f = correr(tmp_path, (APLICADA, APLICADA), rompe=rompe)
    assert len(f.fallos) == 1 and f.fallos[0].startswith("datos en B, ")
    inicio = f.registro.index("preparar datos")
    assert f.registro[inicio : inicio + len(_DATOS)] == _DATOS
    assert "devolver seguridad" in f.registro
    assert "cooperativa desactivar_A.sql" in f.registro


def test_sin_devolver_la_copia_no_se_revierte(tmp_path):
    f = correr(tmp_path, (APLICADA, APLICADA), rompe="devolver cooperativa")
    assert any("devolver cooperativa" in x for x in f.fallos)
    assert "devolver seguridad" in f.registro
    assert not any("desactivar" in x for x in f.registro)


def test_sin_guardar_la_copia_no_se_escribe(tmp_path):
    f = correr(tmp_path, (APLICADA, APLICADA), rompe="guardar seguridad")
    assert any("guardar la copia" in x for x in f.fallos)
    assert "preparar datos" not in f.registro
    assert "cooperativa desactivar_A.sql" in f.registro


def test_devolver_deja_la_base_multiusuario_aunque_falle(tmp_path, monkeypatch):
    motor = MagicMock()
    monkeypatch.setattr(e, "get_engine", motor)
    f = Falso(tmp_path, {})
    sentencias: list[str] = []

    def orden(base, *sql, nombre=""):
        sentencias.extend(sql)
        assert nombre == "master"
        if len(sql) > 1:
            raise e.FalloEnsayo("roto")

    monkeypatch.setattr(f, "orden", orden)
    with pytest.raises(e.FalloEnsayo):
        e.Ensayo.devolver(f, "cooperativa")
    assert "SINGLE_USER" in sentencias[0] and "WITH REPLACE" in sentencias[1]
    assert sentencias[-1].endswith("SET MULTI_USER")
    motor.return_value.dispose.assert_called_once()


@pytest.mark.parametrize(
    "exc",
    [
        HTTPException(422, {"code": "DOCUMENTO_INVALIDO", "message": "Secreto 0102"}),
        HTTPException(409, "Secreto 0102030405"),
        ValueError("invalid literal: 'Secreto 0102030405'"),
        RuntimeError("Secreto 0102030405"),
    ],
)
def test_el_ensayo_con_datos_no_publica_valores(exc):
    texto = e.describir_datos(exc)
    assert "Secreto" not in texto and "0102" not in texto


def test_el_error_con_datos_dice_el_codigo_y_donde_fallo():
    exc = HTTPException(
        409,
        {"code": "CLIENTE_NO_HABILITADO", "bloqueos": ["ARCHIVO_OBLIGATORIO:FOTO"]},
    )
    try:
        e.exigir_desechable(["prod"], ["x"])
    except e.FalloEnsayo as propio:
        assert "scripts/ensayo_multientidad.py:" in e.describir_datos(propio)
    texto = e.describir_datos(exc)
    assert "CLIENTE_NO_HABILITADO, ARCHIVO_OBLIGATORIO:FOTO" in texto


def test_restaurar_que_no_restaura_nada_es_un_fallo(tmp_path, monkeypatch):
    from scripts import datos_entidad

    (tmp_path / "entidad_2.zip").touch()
    monkeypatch.setattr(datos_entidad, "motores_desde", lambda _: {})
    monkeypatch.setattr(datos_entidad, "exportar", MagicMock())
    importar = MagicMock(return_value={"cooperativa": 9, "seguridad": "ya restaurada"})
    monkeypatch.setattr(datos_entidad, "importar", importar)
    f = Falso(tmp_path, {})
    documentos = MagicMock()
    documentos.return_value.comprobar.return_value = []
    monkeypatch.setattr(e, "DocumentosSinteticos", documentos)
    monkeypatch.setattr(f, "documentos", MagicMock())
    huella = {"cooperativa.a": 1, "seguridad.b": 1}
    alterada = dict.fromkeys(huella, 2)
    # a y b antes, b alterada, b y a después
    vistas = iter([huella, huella, alterada, huella, huella])
    monkeypatch.setattr(f, "huellas", lambda _: next(vistas))
    for nombre in ("alterar_b", "destinos"):
        monkeypatch.setattr(f, nombre, dict)
    e.Ensayo.restaurar_b(f)
    assert f.fallos == ["restaurar la entidad B: seguridad no restauró nada"]
    assert importar.call_args.kwargs["reemplazar"] is True
    assert not (tmp_path / "entidad_2.zip").exists()


@pytest.mark.parametrize(
    "modulos",
    [
        "scripts.ensayo_multientidad, scripts.datos_sinteticos",
        "scripts.datos_sinteticos, scripts.ensayo_multientidad",
        "scripts.datos_entidad",
    ],
)
def test_los_modulos_se_importan_en_cualquier_orden(modulos):
    r = subprocess.run(
        [sys.executable, "-c", f"import {modulos}"], cwd=_RAIZ, check=False
    )
    assert r.returncode == 0


def test_con_otra_cooperativa_2_no_se_escribe_y_se_sigue(tmp_path, monkeypatch):
    monkeypatch.setattr(Falso, "b_real", True)
    f = correr(tmp_path, (APLICADA, APLICADA))
    assert len(f.fallos) == 1 and "NO ENSAYADO" in f.fallos[0]
    assert "CON FALLOS" in f.resumen() and "NO ENSAYADO" in f.resumen()
    assert not any(r.startswith(("guardar", "preparar datos")) for r in f.registro)
    assert (
        "fuga seguridad" in f.registro and "cooperativa desactivar_A.sql" in f.registro
    )


def test_copia_con_entidad_2_usa_id_libre_y_ejecuta_el_ensayo(tmp_path, monkeypatch):
    f = Falso(tmp_path, {})
    comprobar = MagicMock(side_effect=lambda id_entidad: id_entidad == 2)
    monkeypatch.setattr(f, "b_es_real", comprobar)
    monkeypatch.setattr(f, "filas", lambda *_: [(2,)])

    assert f.datos_en_b()
    assert f.entidad_b == 3
    assert not f.fallos
    assert [llamada.args for llamada in comprobar.call_args_list] == [(2,), (3,)]
    assert "semillas" in f.registro and "fuga por API" in f.registro
    assert "devolver cooperativa" in f.registro and "devolver seguridad" in f.registro


@pytest.mark.parametrize("real", [True, False])
def test_reconoce_la_cooperativa_2_que_no_es_la_sintetica(tmp_path, monkeypatch, real):
    from scripts import datos_sinteticos
    from scripts.datos_entidad import ErrorDatos

    efecto = ErrorDatos("Negado") if real else None
    monkeypatch.setattr(
        datos_sinteticos, "verificar_entidad_b", MagicMock(side_effect=efecto)
    )
    assert e.Ensayo.b_es_real(Falso(tmp_path, {}), 2) is real


@pytest.mark.parametrize(
    ("segunda", "a_despues", "esperado"),
    [
        (0, 1, []),
        (3, 1, ["semillas: la segunda siembra insertó filas"]),
        (0, 2, ["semillas, entidad 1: cambiaron cooperativa.x"]),
    ],
)
def test_sembrar_dos_veces(tmp_path, monkeypatch, segunda, a_despues, esperado):
    from scripts import datos_sinteticos

    for nombre in ("verificar_requisitos", "registrar_entidad_b"):
        monkeypatch.setattr(datos_sinteticos, nombre, MagicMock())
    resumenes = [MagicMock(insertadas={"t": n}, omitidas={}) for n in (7, segunda)]
    monkeypatch.setattr(e, "sembrar", MagicMock(side_effect=resumenes))
    f = Falso(tmp_path, {})
    # A antes, B sembrada, B repetida, A después
    vistas = iter([1, 5, 5, a_despues])
    monkeypatch.setattr(f, "huellas", lambda _: {"cooperativa.x": next(vistas)})
    e.Ensayo.semillas_dos_veces(f)
    assert f.fallos == esperado


@pytest.mark.parametrize(
    ("nuevos", "filas", "socios", "esperado"),
    [
        (0, 4, 20, 0),
        (2, 4, 20, 1),
        (0, 5, 20, 1),
        (0, 4, 19, 2),
    ],
)
def test_datos_sinteticos_dos_veces(
    tmp_path, monkeypatch, nuevos, filas, socios, esperado
):
    from scripts import datos_sinteticos

    resumen = (MagicMock(movimientos_nuevos=0), MagicMock(movimientos_nuevos=nuevos))
    monkeypatch.setattr(datos_sinteticos, "generar", MagicMock(return_value=resumen))
    f = Falso(tmp_path, {})
    vistas = iter([{"t": 4}, {"t": filas}])
    monkeypatch.setattr(f, "destinos", dict)
    monkeypatch.setattr(f, "particiones", lambda *_: next(vistas))
    monkeypatch.setattr(f, "contar", lambda *a, **k: {"Clientes.Cliente": socios})
    monkeypatch.setattr(f, "esperar_avisos", lambda: None)
    e.Ensayo.sinteticos_dos_veces(f)
    assert len(f.fallos) == esperado


@pytest.mark.parametrize(
    ("pendientes", "esperado"),
    [
        # Por consulta: entidad 1 y entidad 2
        ([3, 1, 0, 1, 0, 0], 0),
        ([1] * 6, 1),
    ],
)
def test_espera_a_que_se_despachen_los_avisos(
    tmp_path, monkeypatch, pendientes, esperado
):
    f = Falso(tmp_path, {})
    cuentas = iter(pendientes)
    consultadas = []

    def contar(base, tablas, entidad, usuario="", donde=""):
        consultadas.append(entidad)
        return {tablas[0]: next(cuentas)}

    reloj = iter([0.0, 1.0, 2.0, e.ESPERA_AVISOS_S + 1.0])
    monkeypatch.setattr(f, "contar", contar)
    monkeypatch.setattr(e.time, "monotonic", lambda: next(reloj))
    monkeypatch.setattr(e.time, "sleep", lambda _: None)
    e.Ensayo.esperar_avisos(f)
    assert len(f.fallos) == esperado
    assert consultadas == [1, e.ENTIDAD_B] * (len(pendientes) // 2)


def test_el_error_directo_de_pyodbc_conserva_el_numero_sin_valores():
    exc = e.pyodbc.ProgrammingError(
        "42000",
        "[42000] [Microsoft][ODBC Driver 18 for SQL Server][SQL Server]"
        "Valor 'Secreto 0102030405' no válido. (3101) (SQLExecDirectW)",
    )
    texto = e.describir_datos(exc)
    assert "3101" in texto
    assert "Secreto" not in texto and "0102" not in texto


def test_la_validacion_dice_modelo_y_campo_sin_valores():
    from app.modules.cuentas.schemas import CuentaPendienteCreate

    with pytest.raises(ValueError) as error:
        CuentaPendienteCreate.model_validate({"idCliente": "Secreto 0102"})
    texto = e.describir_datos(error.value)
    assert "CuentaPendienteCreate: idCliente int_parsing" in texto
    assert "idSubProducto missing" in texto
    assert "Secreto" not in texto and "0102" not in texto


def test_el_rechazo_contable_dice_su_causa():
    from app.modules.contabilidad.asientos import ErrorContable

    exc = HTTPException(409, {"code": "CONTABILIZACION_DEPOSITO_RECHAZADA"})
    exc.__cause__ = ErrorContable("La fecha contable debe ser de un período abierto.")
    assert "período abierto" in e.describir_datos(exc)


def test_solo_se_admiten_las_filas_que_siembran_las_migraciones_que_quedan():
    antes = {"Auditoria.TipoEvento": 230, "Auditoria.Auditoria": 5}
    despues = {"Auditoria.TipoEvento": 232, "Auditoria.Auditoria": 5}
    quedan = ["202612281100_plataforma_alta_eventos"]
    assert e.filas_distintas(antes, despues, quedan) == []
    assert e.filas_distintas(antes, despues, [])
    for otras in (
        {"Auditoria.TipoEvento": 233},
        {"Auditoria.TipoEvento": 230},
        {"Auditoria.Auditoria": 7},
    ):
        assert len(e.filas_distintas(antes, despues | otras, quedan)) == 1


class _ColeccionEnMemoria:
    """Las operaciones de MongoDB que usan el almacén y la exportación."""

    def __init__(self):
        self.docs: dict[str, dict] = {}

    def _coincide(self, doc, filtro):
        if "$or" in filtro and not any(self._coincide(doc, f) for f in filtro["$or"]):
            return False
        return all(doc.get(k) == v for k, v in filtro.items() if k != "$or")

    def find(self, filtro, *_):
        return [d for d in self.docs.values() if self._coincide(d, filtro)]

    def find_one(self, filtro, *_):
        return next(iter(self.find(filtro)), None)

    def insert_one(self, doc):
        self.docs[doc["_id"]] = dict(doc)

    def delete_one(self, filtro):
        if doc := self.find_one(filtro):
            del self.docs[doc["_id"]]


def test_los_documentos_sinteticos_detectan_una_restauracion_mala():
    from scripts import datos_entidad

    coleccion = _ColeccionEnMemoria()
    documentos = e.DocumentosSinteticos(coleccion)
    assert documentos.comprobar() == []
    de_b = datos_entidad.exportar_documentos(coleccion, 2)
    documentos.borrar(2)
    assert documentos.comprobar() == [
        "la entidad 2 no lee el suyo: DocumentoNoEncontrado"
    ]
    datos_entidad.insertar_documentos(coleccion, de_b, 2, [])
    assert documentos.comprobar() == []
    documentos.borrar(1)
    assert "cambiaron los de la entidad 1" in documentos.comprobar()


@pytest.mark.parametrize(
    "uri",
    [
        "",
        "mongodb://mongo.example.com:27017",
        "mongodb://localhost:27017,mongo.example.com:27017",
        "mongodb://mongo.example.com:27017,localhost:27017",
        "mongodb://localhost:27018",
        "mongodb://usuario@localhost:27017",
    ],
)
def test_los_documentos_del_ensayo_solo_van_a_un_mongo_local(
    tmp_path, monkeypatch, uri
):
    monkeypatch.setenv("ENSAYO_MONGO_URI", uri)
    with pytest.raises(e.FalloEnsayo):
        e.Ensayo.documentos(Falso(tmp_path, {}))


def test_el_retiro_del_corte_devuelve_la_copia_aunque_falle(tmp_path):
    class Roto(Falso):
        def probar_retiro_e201(self):
            raise e.FalloEnsayo("roto")

    falso = Roto(tmp_path, dict.fromkeys(e.BASES, APLICADA))
    assert e.Ensayo.retiro_e201(falso)
    assert falso.registro == [
        f"{a} {b}" for a in ("guardar", "devolver") for b in e.BASES
    ]
    assert falso.fallos == ["retiro E201: FalloEnsayo: roto"]


@pytest.mark.parametrize("esquema", [None, 7])
def test_el_retiro_solo_revierte_si_la_copia_traia_el_corte(tmp_path, esquema):
    class Copia(Falso):
        def filas(self, base, sql, *params, nombre="") -> list:
            if "SCHEMA_ID" in sql:
                # Aplicada la subida, el esquema ya no está
                subio = any(x.endswith(".up.sql") for x in self.registro)
                return [(None if subio else esquema,)]
            return []

        def saldos(self):
            return [1]

    falso = Copia(tmp_path, dict.fromkeys(e.BASES, APLICADA))
    falso.probar_retiro_e201()
    assert not falso.fallos
    sentidos = [x.split(".")[-2] for x in falso.registro]
    if esquema is None:
        assert sentidos == ["up"] * 4
    else:
        assert sentidos == ["up"] * 4 + ["down"] * 4 + ["up"] * 2
    # Seguridad sube antes que Cooperativa y baja después
    assert falso.registro[0].startswith("seguridad ")
    assert esquema is None or falso.registro[4].startswith("cooperativa ")
