"""BPM-I01.1/I01.2 con SQL Server: bases desechables creadas desde la línea base.

    python -m pytest tests/integration/bpm_i01_sql_lab.py

Solo localhost. Datos sintéticos; las bases se borran al terminar.
"""

import json
import re
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import Connection, Engine, Row, create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

from app.core.migraciones.archivos import lotes
from app.modules.creditos import expediente, niveles, resolucion, solicitudes_api
from app.modules.creditos.schemas import Simulacion

BACKEND = Path(__file__).resolve().parents[2]
BASE = (
    "mssql+pyodbc://@localhost/{}?driver=ODBC+Driver+18+for+SQL+Server"
    "&TrustServerCertificate=yes&Trusted_Connection=yes"
)
HOY = date(2026, 12, 31)
MIGRACIONES = (
    "202612310900_bpm_i01_niveles_configuracion",
    "202612310910_bpm_i01_voto_motivos",
)
NIVELES = [
    {"montoDesde": "0", "montoHasta": "5000", "nivelJerarquiaMinimo": 1},
    {"montoDesde": "5000.01", "montoHasta": None, "nivelJerarquiaMinimo": 2},
]
NIVELES_COMPLETOS = [{**fila, "aprobacionesRequeridas": 1} for fila in NIVELES]
# Personas de prueba: cada una con su nivel propio
UNO, DOS, OTRO_DOS, CONSEJERA, CONSEJERO, GERENTE = 11, 12, 13, 14, 15, 16
AJENO = 99  # con el rol, pero sin figurar entre los aprobadores
APROBADORES = [
    {"idUsuario": UNO, "nivelJerarquia": 1},
    {"idUsuario": DOS, "nivelJerarquia": 2},
    {"idUsuario": OTRO_DOS, "nivelJerarquia": 2},
    {"idUsuario": CONSEJERA, "nivelJerarquia": 5, "organo": "ConsejoAdministracion"},
    {"idUsuario": CONSEJERO, "nivelJerarquia": 5, "organo": "ConsejoAdministracion"},
    {
        "idUsuario": GERENTE,
        "nivelJerarquia": 4,
        "organo": "Gerencia",
        "montoMaximo": "4000",
        "sustento": "Reglamento QA",
    },
]
PLAN = Simulacion(
    tasa_nominal_anual=Decimal("0.10"),
    cuota_referencial=Decimal(100),
    total_intereses=Decimal(200),
    total_seguros=Decimal(0),
    total_impuestos=Decimal(0),
    costo_total=Decimal(1200),
    plan=[],
)


def migrar(conn: Connection, nombre: str, sentido: str = "up") -> None:
    conn.exec_driver_sql(
        "DECLARE @b sysname=DB_NAME(); "
        "EXEC sys.sp_set_session_context N'migration_database',@b"
    )
    ruta = BACKEND / "migrations/cooperativa" / f"{nombre}.{sentido}.sql"
    conn.exec_driver_sql(ruta.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def motores() -> Iterator[tuple[Engine, Engine]]:
    sufijo = uuid4().hex[:10]
    coop, seg = f"CooperativaDB_BpmI01_{sufijo}", f"SeguridadDB_BpmI01_{sufijo}"
    master = create_engine(
        BASE.format("master"), isolation_level="AUTOCOMMIT", poolclass=NullPool
    )
    with master.connect() as c:
        assert c.exec_driver_sql(
            "SELECT CONVERT(int,SERVERPROPERTY('EngineEdition'))"
        ).scalar_one() not in (5, 8)
        c.exec_driver_sql(f"CREATE DATABASE {coop}")
        c.exec_driver_sql(f"CREATE DATABASE {seg}")
    try:
        motor = create_engine(BASE.format(coop), poolclass=NullPool)
        seguridad = create_engine(BASE.format(seg), poolclass=NullPool)
        linea_base = (BACKEND / "linea_base/cooperativa.sql").read_text("utf-8-sig")
        with motor.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            for lote in lotes(linea_base):
                # Directivas de sqlcmd y cambio de base: la conexión ya está en ella
                if not re.search(r"\AUSE |^:|\$\(__IsSqlCmd", lote, re.MULTILINE):
                    c.exec_driver_sql(lote)
        with seguridad.begin() as c:
            c.exec_driver_sql("CREATE SCHEMA Organizacion")
            c.exec_driver_sql(
                "CREATE TABLE Organizacion.Usuarios(UsuarioID int PRIMARY KEY,"
                "Cedula varchar(20),Estado varchar(20))"
            )
            for persona in (1, *range(UNO, GERENTE + 1), AJENO):
                c.exec_driver_sql(
                    "INSERT Organizacion.Usuarios VALUES (?,?,'Activo')",
                    (persona, f"QA-USUARIO-{persona}"),
                )
        with motor.begin() as c:
            for tabla in (
                "Credito.CreditoSolicitud",
                "Credito.TipoCredito",
                "Credito.Garante",
                "Credito.Configuracion",
                "Clientes.Cliente",
                "Clientes.RiesgoCliente",
                "Clientes.ClienteRelacion",
                "Organizacion.Entidad",
            ):
                c.exec_driver_sql(f"ALTER TABLE {tabla} NOCHECK CONSTRAINT ALL")
            for _ in range(2):  # repetibles
                for migracion in MIGRACIONES:
                    migrar(c, migracion)
        yield motor, seguridad
    finally:
        with master.connect() as c:
            for base in (coop, seg):
                c.exec_driver_sql(
                    f"ALTER DATABASE {base} SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
                )
                c.exec_driver_sql(f"DROP DATABASE {base}")


class Lab:
    def __init__(self, conn: Connection) -> None:
        self.conn = conn
        self.numero = 0
        self.entidad(1)

    def entidad(self, id_: int) -> None:
        self.conn.exec_driver_sql(
            "EXEC sys.sp_set_session_context N'IdEntidad',?", (id_,)
        )

    def _id(self) -> int:
        return int(
            self.conn.exec_driver_sql(
                "SELECT CONVERT(int,SESSION_CONTEXT(N'ultimo'))"
            ).scalar_one()
        )

    def insertar(self, sql: str, *valores: object) -> int:
        self.conn.exec_driver_sql(
            f"SET NOCOUNT ON; {sql}; DECLARE @i int=SCOPE_IDENTITY(); "
            "EXEC sys.sp_set_session_context N'ultimo',@i",
            valores,
        )
        return self._id()

    def configurar(self, clase: str, filas: object, alcance: int = 0) -> None:
        self.insertar(
            "DELETE Credito.Configuracion WHERE Clase=? AND Alcance=?; "
            "INSERT Credito.Configuracion(Clase,Alcance,VigenciaDesde,Filas,PorConfirmar) "
            "VALUES(?,?,'2026-01-01',?,0)",
            *(clase, alcance, clase, alcance, json.dumps(filas)),
        )

    def cliente(self, documento: str | None = None) -> int:
        self.numero += 1
        return self.insertar(
            "INSERT Clientes.Cliente(Identificacion,TipoDocumento,TipoCliente,Nombres,"
            "Apellidos,CodigoPaisNacionalidad,TelefonoCelular,ConsentimientoDatos,"
            "FechaConsentimiento,Estado,FechaRegistro,CreadoPor,EmailRevision) "
            "VALUES(?,'CED','Natural','QA','QA','ECU','0999999999',1,SYSUTCDATETIME(),"
            "'Activo',SYSUTCDATETIME(),1,NEWID())",
            documento or f"QA-CLIENTE-{self.numero}",
        )

    def relacion(self, uno: int, otro: int, tipo: str, fin: str | None = None) -> None:
        self.insertar(
            "INSERT Clientes.ClienteRelacion(IdCliente,IdClienteRelacionado,TipoRelacion,"
            "FechaInicio,FechaFin,CreadoPor) VALUES(?,?,?,'2026-01-01',?,1)",
            *(uno, otro, tipo, fin),
        )

    def riesgo(self, cliente: int, nivel: str, pep: int = 0) -> None:
        self.insertar(
            "INSERT Clientes.RiesgoCliente(IdCliente,NivelRiesgoLAFT,EsPEP,"
            "ResultadoEvaluacion,FechaEvaluacion,Evaluador,TieneAntecedentes,EsVigente) "
            "VALUES(?,?,?,'Aprobado',SYSUTCDATETIME(),1,0,1)",
            *(cliente, nivel, pep),
        )

    def solicitud(
        self, monto: int, *, cliente: int | None = None, tipo: int = 1
    ) -> int:
        self.numero += 1
        return self.insertar(
            "INSERT Credito.CreditoSolicitud(NumeroSolicitud,IdCliente,IdTipoCredito,"
            "IdProducto,IdAgencia,IdCanal,IdSituacion,Monto,PlazoMeses,"
            "SistemaAmortizacion,TasaNominalAnual,CuotaReferencial,TotalIntereses,"
            "TotalSeguros,TotalImpuestos,CapacidadPago,Estado,ConsienteConsultaBuro,"
            "DeclaraLicitudFondos,FechaSolicitud,FechaHoraSistema,CreadoPor,"
            "IdFechaContable) VALUES(?,?,?,1,'002',1,1,?,12,'FRANCESA',0.10,100,200,0,0,"
            "5000,'REVISION_MANUAL',1,1,'2026-12-01',SYSUTCDATETIME(),1,1)",
            *(f"QA-{self.numero}", cliente or self.cliente(), tipo, monto),
        )

    def decidir(self, solicitud: int, actor: int) -> resolucion.Resultado:
        return resolucion.decidir(
            self.conn,
            solicitud,
            "002",
            actor,
            9,  # el nivel del rol no cuenta si hay aprobadores configurados
            resolucion.Decision(decision="APROBAR", observacion="QA"),
            HOY,
        )

    def rechazo(self, solicitud: int, actor: int) -> str:
        with pytest.raises(HTTPException) as error:
            self.decidir(solicitud, actor)
        detalle = cast(dict[str, str], error.value.detail)
        return detalle["code"]

    def exigencia(
        self,
        solicitud: int,
        monto: int = 3000,
        operacion: niveles.Operacion = "OTORGAMIENTO",
    ) -> niveles.Exigencia:
        return niveles.exigir(
            self.conn, solicitud, Decimal(monto), HOY, "002", operacion
        )


@pytest.fixture
def lab(motores, monkeypatch) -> Iterator[Lab]:
    motor, seguridad = motores
    for modulo in (niveles, expediente):
        monkeypatch.setattr(modulo, "get_engine", lambda _n: seguridad)
    monkeypatch.setattr(expediente, "hoy", lambda: HOY)
    monkeypatch.setattr(resolucion, "_plan", lambda *_: PLAN)
    monkeypatch.setattr(resolucion, "_limite_cuota", lambda *_: Decimal(30))
    monkeypatch.setattr(resolucion.plan_versionado, "guardar_plan", lambda *_: 1)
    with motor.connect() as conn:
        transaccion = conn.begin()
        entorno = Lab(conn)
        entorno.configurar("niveles", NIVELES_COMPLETOS)
        entorno.configurar("aprobadores", APROBADORES)
        try:
            yield entorno
        finally:
            transaccion.rollback()


def test_ocho_mil_exige_nivel_dos(lab: Lab):
    solicitud = lab.solicitud(8000)
    assert lab.rechazo(solicitud, UNO) == "NIVEL_INSUFICIENTE"
    assert lab.rechazo(solicitud, AJENO) == "NIVEL_INSUFICIENTE"
    assert lab.rechazo(solicitud, 1) == "APROBADOR_IGUAL_CREADOR"
    assert lab.decidir(solicitud, DOS).estado == "APROBADA"
    assert lab.decidir(lab.solicitud(5000), UNO).estado == "APROBADA"


def test_sujeto_a_cupo_va_al_consejo_y_guarda_el_motivo(lab: Lab):
    cliente = lab.cliente()
    lab.relacion(cliente, lab.cliente(), "SujetoCupo")
    solicitud = lab.solicitud(3000, cliente=cliente)

    for persona in (DOS, GERENTE):
        assert lab.rechazo(solicitud, persona) == "APROBACION_ORGANO_REQUERIDA"
    resultado = lab.decidir(solicitud, CONSEJERA)

    assert resultado.estado == "APROBADA"
    assert resultado.motivos == ["MONTO", "SUJETO_CUPO"]
    voto = lab.conn.execute(
        text(
            "SELECT Organo,Ponderacion,Motivos,NivelJerarquia FROM Credito.CreditoAprobacion "
            "WHERE IdSolicitud=:id"
        ),
        {"id": solicitud},
    ).one()
    assert (voto.Organo, voto.NivelJerarquia) == ("ConsejoAdministracion", 5)
    assert voto.Ponderacion == 1
    assert json.loads(voto.Motivos) == {
        "nivel": 1,
        "votos": 1,
        "ponderacion": 1,
        "organos": ["ConsejoAdministracion"],
        "motivos": ["MONTO", "SUJETO_CUPO"],
    }


def test_dos_firmas_son_de_personas_distintas(lab: Lab):
    lab.configurar(
        "niveles", [{**fila, "aprobacionesRequeridas": 2} for fila in NIVELES]
    )
    solicitud = lab.solicitud(8000)
    primera = lab.decidir(solicitud, DOS)
    assert (primera.estado, primera.votos, primera.requeridos) == (
        "REVISION_MANUAL",
        1,
        2,
    )
    assert lab.rechazo(solicitud, DOS) == "DECISION_DUPLICADA"
    assert lab.decidir(solicitud, OTRO_DOS).estado == "APROBADA"


def test_la_ponderacion_no_reemplaza_una_firma_y_no_baja(lab: Lab):
    filas = [
        {**fila, "aprobacionesRequeridas": 2, "ponderacionRequerida": 4}
        for fila in NIVELES
    ]
    lab.configurar("niveles", filas)
    lab.configurar(
        "aprobadores",
        [
            {**fila, "ponderacion": 4 if fila["idUsuario"] == DOS else 1}
            for fila in APROBADORES
        ],
    )
    # Quien pondera 4 alcanza la suma, pero falta otra persona
    solicitud = lab.solicitud(8000)
    primera = lab.decidir(solicitud, DOS)
    assert (primera.estado, primera.votos, primera.ponderacion) == (
        "REVISION_MANUAL",
        1,
        4,
    )
    segunda = lab.decidir(solicitud, OTRO_DOS)
    assert (segunda.estado, segunda.ponderacion, segunda.ponderacion_requerida) == (
        "APROBADA",
        5,
        4,
    )
    # Dos personas que suman 2 no bastan, tampoco si luego se baja la exigencia
    otra = lab.solicitud(8000)
    lab.decidir(otra, OTRO_DOS)
    lab.configurar(
        "niveles", [{**fila, "aprobacionesRequeridas": 2} for fila in NIVELES]
    )
    assert lab.decidir(otra, CONSEJERA).estado == "REVISION_MANUAL"
    assert not resolucion.votacion_completa(lab.conn, otra, "002", HOY)
    assert lab.decidir(otra, DOS).estado == "APROBADA"


def test_el_tipo_de_credito_usa_sus_niveles_y_si_no_los_generales(lab: Lab):
    lab.configurar(
        "niveles",
        [
            {
                "montoDesde": "0",
                "montoHasta": None,
                "nivelJerarquiaMinimo": 5,
                "aprobacionesRequeridas": 1,
            }
        ],
        alcance=7,
    )
    assert lab.exigencia(lab.solicitud(3000, tipo=7)).nivel == 5
    assert lab.exigencia(lab.solicitud(3000, tipo=8)).nivel == 1


def test_gana_el_criterio_mas_alto_y_se_anotan_todos(lab: Lab):
    lab.configurar(
        "escalamientos",
        [
            {"criterio": "RIESGO_ALTO", "nivelJerarquiaMinimo": 3},
            {"criterio": "PEP", "nivelJerarquiaMinimo": 4},
            {
                "criterio": "SIN_GARANTIA",
                "nivelJerarquiaMinimo": 2,
                "aprobacionesRequeridas": 2,
                "montoDesde": "3000",
            },
            {"criterio": "OFICINA", "nivelJerarquiaMinimo": 2, "idAgencia": "002"},
            {"criterio": "RIESGO_MEDIO", "nivelJerarquiaMinimo": 9},
        ],
    )
    cliente = lab.cliente()
    lab.riesgo(cliente, "Alto", 1)
    exigencia = lab.exigencia(lab.solicitud(3000, cliente=cliente))
    assert (exigencia.nivel, exigencia.votos) == (4, 2)
    assert exigencia.motivos == (
        "MONTO",
        "RIESGO_ALTO",
        "PEP",
        "SIN_GARANTIA",
        "OFICINA",
    )
    sin_evaluar = lab.exigencia(lab.solicitud(2000), 2000)
    assert (sin_evaluar.nivel, sin_evaluar.motivos) == (
        3,
        ("MONTO", "RIESGO_SIN_EVALUAR", "OFICINA"),
    )


@pytest.mark.parametrize(
    ("caso", "sujeto"),
    [
        ("inversa", True),
        ("termino_despues_de_pedir", True),
        ("termino_antes", False),
        ("es_aprobador", True),
        ("conyuge_de_aprobador", True),
        ("nadie", False),
    ],
)
def test_quien_esta_sujeto_a_cupo(lab: Lab, caso: str, sujeto: bool):
    cliente = lab.cliente(f"QA-USUARIO-{GERENTE}" if caso == "es_aprobador" else None)
    if caso == "inversa":
        lab.relacion(lab.cliente(), cliente, "SujetoCupo")
    elif caso.startswith("termino"):
        fin = "2026-12-15" if caso == "termino_despues_de_pedir" else "2026-11-15"
        lab.relacion(cliente, lab.cliente(), "SujetoCupo", fin)
    elif caso == "conyuge_de_aprobador":
        lab.relacion(lab.cliente(f"QA-USUARIO-{GERENTE}"), cliente, "Conyuge")
    motivos = lab.exigencia(lab.solicitud(3000, cliente=cliente)).motivos
    assert ("SUJETO_CUPO" in motivos) is sujeto


def test_refinanciar_y_novar_segun_quien_aprobo_el_original(lab: Lab):
    por_nivel = lab.solicitud(8000)
    lab.decidir(por_nivel, DOS)
    revision = lab.exigencia(por_nivel, operacion="REFINANCIAMIENTO")
    assert revision.organos == ("ConsejoAdministracion", "Gerencia")
    assert lab.exigencia(por_nivel, operacion="NOVACION").nivel == 2

    cliente = lab.cliente()
    lab.relacion(cliente, lab.cliente(), "Vinculado")
    por_consejo = lab.solicitud(3000, cliente=cliente)
    lab.decidir(por_consejo, CONSEJERO)
    lab.conn.exec_driver_sql(
        "DELETE Clientes.ClienteRelacion WHERE IdCliente=?", (cliente,)
    )
    operaciones: tuple[niveles.Operacion, ...] = (
        "REFINANCIAMIENTO",
        "REESTRUCTURACION",
        "NOVACION",
    )
    for operacion in operaciones:
        exigencia = lab.exigencia(por_consejo, operacion=operacion)
        assert exigencia.organos == ("ConsejoAdministracion",)
        assert "ORIGINAL_CONSEJO" in exigencia.motivos
    contingente = lab.exigencia(por_nivel, 8000, "CONTINGENTE")
    assert contingente == niveles.Exigencia(2, 1)


def test_el_tope_personal_y_una_exigencia_que_sube(lab: Lab):
    lab.configurar(
        "niveles", [{**fila, "aprobacionesRequeridas": 2} for fila in NIVELES]
    )
    assert lab.rechazo(lab.solicitud(4500), GERENTE) == "NIVEL_INSUFICIENTE"
    solicitud = lab.solicitud(3000)
    assert lab.decidir(solicitud, UNO).votos == 1
    lab.configurar(
        "escalamientos",
        [
            {
                "criterio": "SIN_GARANTIA",
                "nivelJerarquiaMinimo": 2,
                "aprobacionesRequeridas": 2,
            }
        ],
    )
    # El voto de nivel 1 queda registrado, pero ya no alcanza
    assert lab.decidir(solicitud, DOS).votos == 1
    assert not resolucion.votacion_completa(lab.conn, solicitud, "002", HOY)
    assert lab.decidir(solicitud, OTRO_DOS).estado == "APROBADA"


def test_otra_entidad_no_influye(lab: Lab):
    cliente = lab.cliente()
    solicitud = lab.solicitud(3000, cliente=cliente)
    lab.entidad(2)
    lab.configurar(
        "niveles",
        [
            {
                "montoDesde": "0",
                "montoHasta": None,
                "nivelJerarquiaMinimo": 9,
                "aprobacionesRequeridas": 9,
            }
        ],
    )
    lab.configurar(
        "escalamientos", [{"criterio": "SIN_GARANTIA", "nivelJerarquiaMinimo": 9}]
    )
    lab.configurar("aprobadores", [{"idUsuario": UNO, "nivelJerarquia": 9}])
    lab.relacion(cliente, cliente + 1, "SujetoCupo")
    assert niveles.aprobador(lab.conn, UNO, 0, HOY).nivel == 9
    assert (
        lab.conn.execute(
            text("SELECT COUNT(*) FROM Credito.CreditoSolicitud WHERE IdSolicitud=:id"),
            {"id": solicitud},
        ).scalar_one()
        == 0
    )

    lab.entidad(1)
    assert lab.exigencia(solicitud) == niveles.Exigencia(1, 1)
    assert niveles.aprobador(lab.conn, UNO, 0, HOY).nivel == 1


def test_expediente_y_lista_muestran_la_exigencia(lab: Lab):
    cliente = lab.cliente()
    lab.relacion(cliente, lab.cliente(), "SujetoCupo")
    solicitud = lab.solicitud(8000, cliente=cliente)
    visto = expediente.consultar(
        lab.conn, solicitud, "002", DOS, 2, ver_financiero=False
    )
    assert (visto.nivel_requerido, visto.aprobaciones_requeridas) == (2, 1)
    assert visto.organos_requeridos == ["ConsejoAdministracion"]
    assert visto.motivos == ["MONTO", "SUJETO_CUPO"]

    def visibles(nivel: int) -> list[int]:
        filas = lab.conn.execute(
            solicitudes_api._SOLICITUDES,
            {
                "id": None,
                "cliente": None,
                "agencia": "002",
                "actor": None,
                "visor": DOS,
                "documento": "QA-USUARIO-12",
                "revisor": 1,
                "propias": 0,
                "nivel": nivel,
                "dia": HOY,
                "desplazamiento": 0,
                "limite": 10,
            },
        ).mappings()
        return [fila["id_solicitud"] for fila in filas]

    assert visibles(1) == []
    assert visibles(2) == [solicitud]
    # Sobre la última banda acotada sigue a la vista del nivel más alto
    lab.configurar("niveles", NIVELES_COMPLETOS[:1])
    assert visibles(1) == [solicitud]


@pytest.mark.parametrize("migracion", MIGRACIONES)
def test_revertir_se_niega_si_hay_datos(lab: Lab, migracion: str):
    lab.decidir(lab.solicitud(3000), UNO)
    with pytest.raises(DBAPIError, match="La reversion eliminaria"):
        migrar(lab.conn, migracion, "down")


def test_revertir_y_volver_a_aplicar(motores):
    motor, _ = motores
    with motor.connect() as conn:
        transaccion = conn.begin()
        for migracion in reversed(MIGRACIONES):
            migrar(conn, migracion, "down")
        assert (
            conn.exec_driver_sql(
                "SELECT COL_LENGTH('Credito.CreditoAprobacion','Motivos')"
            ).scalar_one()
            is None
        )
        for migracion in MIGRACIONES:
            migrar(conn, migracion)
        transaccion.rollback()


def leer(conn: Connection, guion: str) -> list[list[Row]]:
    """Los conjuntos de resultados de un guion que se copia en SSMS."""
    ruta = BACKEND / "scripts/sql/bpm_i01" / guion
    resultados = []
    cursor = conn.exec_driver_sql(ruta.read_text("utf-8")).cursor
    assert cursor is not None
    while True:
        if cursor.description:
            resultados.append(cursor.fetchall())
        if not cursor.nextset():
            return resultados


def test_la_consulta_de_catalogo_ve_lo_instalado(motores):
    motor, _ = motores
    with motor.connect() as conn:
        resultados = leer(conn, "verificar_catalogo.sql")
    clases, columnas, tipos, clasificacion, disparadores, _, detalle = resultados[:7]
    restricciones, modulos, *_ = resultados[7:]
    assert "escalamientos" in clases[0].Clases and not clases[0].SinVerificar
    assert [c.Columna for c in columnas].count("Motivos") == 2
    assert [c.Columna for c in columnas].count("Ponderacion") == 2
    assert {"SujetoCupo", "Vinculado"} <= {t.Codigo for t in tipos}
    assert sum(c.PredicadosActivos > 0 for c in clasificacion) == 3
    assert any(not d.Deshabilitado for d in disparadores)
    assert len(resultados) == 12
    assert detalle and restricciones
    assert "Credito.fn_ConfiguracionVigente" in {m.Objeto for m in modulos}


@pytest.mark.parametrize("esquema_anterior", [False, True])
def test_el_diagnostico_de_operaciones(lab: Lab, esquema_anterior: bool):
    for entidad in (1, 2):
        lab.conn.exec_driver_sql(
            "DELETE Organizacion.Entidad WHERE IdEntidad=?; INSERT Organizacion.Entidad"
            "(IdEntidad,RUC,RazonSocial,TipoOrganizacion,FechaConstitucion,"
            "RepresentanteLegal,IdentificacionRepresentante,Estado,FechaRegistro,"
            "ModificadoPor) VALUES(?,?,'QA','QA','2020-01-01','QA','QA','A',"
            "SYSUTCDATETIME(),1)",
            (entidad, entidad, f"179000000{entidad}001"),
        )
    if esquema_anterior:
        lab.conn.exec_driver_sql(
            "DELETE Credito.Configuracion WHERE Clase='aprobadores'"
        )
        for migracion in reversed(MIGRACIONES):
            migrar(lab.conn, migracion, "down")
    solicitud = lab.solicitud(8000)
    if not esquema_anterior:
        lab.decidir(lab.solicitud(8000), DOS)
    resumen, revisiones, solicitudes, votantes, bandas = leer(
        lab.conn, "diagnosticar_operaciones.sql"
    )
    assert [(f.IdEntidad, f.BandasGenerales) for f in resumen] == [(1, 2), (2, 0)]
    assert resumen[0].Aprobadores == (0 if esquema_anterior else len(APROBADORES))
    assert revisiones == []
    assert [(f.IdSolicitud, f.Nivel, f.Situacion) for f in solicitudes] == [
        (solicitud, 2, "En banda")
    ]
    assert {f.Resultado for f in bandas} == {
        "Sin aprobadores: rige el rol" if esquema_anterior else "Alcanzable"
    }
    if not esquema_anterior:
        assert [(f.IdUsuario, f.EnAprobadores) for f in votantes] == [
            (DOS, "Configurado")
        ]
        lab.configurar("aprobadores", APROBADORES[:1])
        *_, bandas = leer(lab.conn, "diagnosticar_operaciones.sql")
        assert [f.Resultado for f in bandas] == ["Alcanzable", "Inalcanzable"]
    # Deja la entidad de la conexión como estaba
    assert (
        lab.conn.exec_driver_sql(
            "SELECT CONVERT(int,SESSION_CONTEXT(N'IdEntidad'))"
        ).scalar_one()
        == 1
    )
