"""CLI-I02.3 (#933): unir dos fichas de punta a punta sobre SQL Server, con su aislamiento."""

import json
from collections.abc import Iterator
from datetime import date

import pyodbc
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.engine import URL
from sqlalchemy.pool import NullPool

from app.modules.clientes import (
    aprobacion_fusion,
    correos,
    documentos_identidad,
    fusion,
    repository,
)
from app.modules.clientes.schemas import ConsultaDocumentoBody
from app.modules.creditos import garantes
from app.modules.notificaciones import preferencias_repository
from tests.integration import test_cli_i02_union_enlaces_sql as union
from tests.integration import test_par_i03_calculo_sql as calculo
from tests.integration import test_par_i03_migracion_sql as base

pytestmark = union.pytestmark
laboratorio = base.laboratorio

HOY = date(2026, 12, 30)
SOLICITANTE, APROBADOR = 7, 8


@pytest.fixture
def bd(laboratorio: pyodbc.Connection, monkeypatch) -> Iterator[pyodbc.Connection]:
    union.estructura(laboratorio)
    union.aplicar(laboratorio, union.ENLACES)
    laboratorio.execute("CREATE SCHEMA Seguridad")
    laboratorio.execute("""
        CREATE TABLE Seguridad.SolicitudAprobacion (
            IdSolicitud bigint IDENTITY(500,1) PRIMARY KEY, CodigoTransaccion varchar(40) NOT NULL,
            TipoObjetivo varchar(60) NOT NULL, IdObjetivo varchar(120) NOT NULL,
            Estado varchar(20) NOT NULL, EnCurso bit NOT NULL,
            IdInternoSolicitante int NOT NULL, IdInternoResolutor int NULL)
    """)
    nombre = laboratorio.execute("SELECT DB_NAME()").fetchval()
    engine = create_engine(
        URL.create("mssql+pyodbc", query={"odbc_connect": base._cadena(nombre)}),
        poolclass=NullPool,
    )

    @event.listens_for(engine, "connect")
    def _en_la_cooperativa(conexion, _registro) -> None:
        base._entidad(conexion, 41)

    for modulo in (fusion, aprobacion_fusion):
        monkeypatch.setattr(modulo, "get_engine", lambda _nombre: engine)
    monkeypatch.setattr(aprobacion_fusion, "fecha_contable", lambda: HOY)
    monkeypatch.setattr(correos, "maximo_secundarios", lambda _conn: 2)
    yield laboratorio
    engine.dispose()


def _solicitud(
    conn: pyodbc.Connection,
    tipo: str,
    objetivo: str,
    estado: str = "Pendiente",
    aprobador: int | None = None,
) -> int:
    return conn.execute(
        """
        SET NOCOUNT ON;
        INSERT Seguridad.SolicitudAprobacion (CodigoTransaccion, TipoObjetivo, IdObjetivo, Estado,
            EnCurso, IdInternoSolicitante, IdInternoResolutor)
        VALUES ('CLI-FUSION', ?, ?, ?, ?, ?, ?);
        SELECT CAST(SCOPE_IDENTITY() AS bigint);
        """,
        tipo,
        objetivo,
        estado,
        estado == "Pendiente",
        SOLICITANTE,
        aprobador,
    ).fetchval()


def _pedir(bd: pyodbc.Connection, repetida: int, principal: int):
    with calculo._aplicacion(bd, 41) as conn:
        return aprobacion_fusion.MANEJADOR_FUSION.preparar(
            conn,
            aprobacion_fusion.objetivo(repetida),
            {
                "idClientePrincipal": principal,
                "motivo": "PRUEBA: es la misma persona",
                "modificadoPor": SOLICITANTE,
                "direccionIp": "127.0.0.1",
            },
            HOY,
        )


def _aprobar(
    bd: pyodbc.Connection, repetida: int, contenido: dict, aprobador: int = APROBADOR
) -> int:
    solicitud = _solicitud(bd, "ClienteFusion", str(repetida), "Aprobada", aprobador)
    with calculo._aplicacion(bd, 41) as conn:
        aprobacion_fusion.MANEJADOR_FUSION.aplicar(
            conn,
            aprobacion_fusion.objetivo(repetida),
            contenido,
            str(SOLICITANTE),
            solicitud,
        )
        conn.commit()
    return solicitud


def _unir(bd: pyodbc.Connection, repetida: int, principal: int) -> int:
    return _aprobar(bd, repetida, _pedir(bd, repetida, principal).contenido)


def _impedimentos(bd: pyodbc.Connection, repetida: int, principal: int) -> set[str]:
    with calculo._aplicacion(bd, 41) as conn:
        comparacion = fusion.comparar(conn, repetida, principal, HOY)
    return {i.codigo for i in comparacion.impedimentos}


def _codigo(error) -> str:
    return error.value.detail["code"]


def _persona(bd: pyodbc.Connection, documento: str, tipo: str = "Natural") -> int:
    return bd.execute(
        """
        SET NOCOUNT ON;
        INSERT Clientes.Cliente (Identificacion, Nombres, Apellidos, FechaNacimiento, Email, Estado,
            TipoCliente)
        VALUES (?, 'PRUEBA', 'OTRA', '19900101', ?, 'Activo', ?);
        SELECT CAST(SCOPE_IDENTITY() AS int);
        """,
        documento,
        f"{documento}@prueba.invalid",
        tipo,
    ).fetchval()


def _relacion(
    bd: pyodbc.Connection, cliente: int, relacionado: int, tipo: str, fin=None
) -> int:
    return bd.execute(
        """
        SET NOCOUNT ON;
        INSERT Clientes.ClienteRelacion (IdCliente, IdClienteRelacionado, TipoRelacion, FechaInicio,
            FechaFin)
        VALUES (?, ?, ?, '20260101', ?);
        SELECT CAST(SCOPE_IDENTITY() AS int);
        """,
        cliente,
        relacionado,
        tipo,
        fin,
    ).fetchval()


def _autorizar(
    bd: pyodbc.Connection,
    cuenta: int,
    cliente: int,
    rol: str,
    relacion=None,
    version=None,
) -> int:
    return bd.execute(
        """
        SET NOCOUNT ON;
        INSERT Cuentas.CuentaAutorizado (IdCuenta, IdClienteAutorizado, Rol, IdClienteRelacion,
            IdVersionRepresentacion)
        VALUES (?, ?, ?, ?, ?);
        SELECT CAST(SCOPE_IDENTITY() AS int);
        """,
        cuenta,
        cliente,
        rol,
        relacion,
        version,
    ).fetchval()


def _filas(bd: pyodbc.Connection, sql: str, *parametros) -> list[tuple]:
    return [tuple(f) for f in bd.execute(sql, *parametros).fetchall()]


def test_la_principal_recibe_los_productos_y_la_repetida_queda_cerrada(bd):
    principal, repetida = union.ficha(bd, "9900000001"), union.ficha(bd, "9900000002")
    solicitud = _unir(bd, repetida.cliente, principal.cliente)

    titulares = union._titulares(bd, repetida)
    assert titulares.pop("reporte") == repetida.cliente
    assert set(titulares.values()) == {principal.cliente}
    assert _filas(
        bd,
        "SELECT Estado, Email, Identificacion FROM Clientes.Cliente WHERE IdCliente = ?",
        repetida.cliente,
    ) == [
        (
            "Eliminado",
            f"eliminado.{repetida.cliente}@anonimizado.invalid",
            "9900000002",
        )
    ]
    assert _filas(
        bd,
        """SELECT IdClientePrincipal, IdSolicitud, SolicitadoPor, AprobadoPor
           FROM Clientes.PersonaFusion WHERE IdClienteRepetido = ?""",
        repetida.cliente,
    ) == [(principal.cliente, solicitud, SOLICITANTE, APROBADOR)]
    resumen = json.loads(
        bd.execute("SELECT Resumen FROM Clientes.PersonaFusion").fetchval()
    )
    assert resumen["tablas"]["Cuentas.Cuenta"] == {"movido": [str(repetida.cuenta)]}
    assert resumen["tablas"]["Tarjeta.Tarjeta"] == {"movido": [str(repetida.tarjeta)]}
    assert "prueba.invalid" not in json.dumps(resumen)
    assert _filas(
        bd,
        "SELECT IdCliente, CampoModificado FROM Clientes.ClientesHis ORDER BY IdHistorial",
    ) == [
        (repetida.cliente, "Estado"),
        (repetida.cliente, "FichaUnida"),
        (principal.cliente, "FichaUnida"),
    ]
    with calculo._aplicacion(bd, 41) as conn:
        assert repository.ficha_vigente(conn, repetida.cliente) == principal.cliente
        assert repository.ficha_vigente(conn, principal.cliente) is None


def test_los_correos_se_suman_sin_repetir_ni_pasar_del_maximo(bd):
    principal, repetida = _persona(bd, "9900000001"), _persona(bd, "9900000002")
    bd.execute(
        """
        INSERT Clientes.ClienteEmail (IdCliente, Email, Etiqueta, VerificadoPor, FechaVerificacion)
        VALUES (?, 'igual@prueba.invalid', 'Trabajo', NULL, NULL),
               (?, 'igual@prueba.invalid', 'Trabajo', NULL, NULL),
               (?, 'sobra@prueba.invalid', 'Casa', NULL, NULL)
        """,
        principal,
        repetida,
        repetida,
    )
    _unir(bd, repetida, principal)
    assert _filas(
        bd,
        "SELECT Email, Estado, IdCliente FROM Clientes.ClienteEmail ORDER BY Estado, Email, IdClienteEmail",
    ) == [
        ("9900000002@prueba.invalid", "A", principal),
        ("igual@prueba.invalid", "A", principal),
        ("igual@prueba.invalid", "I", principal),
        ("sobra@prueba.invalid", "I", principal),
    ]


def test_documentos_direcciones_y_archivos_pasan_sin_quitar_los_principales(bd):
    principal, repetida = _persona(bd, "9900000001"), _persona(bd, "9900000002")
    for cliente, numero in ((principal, "9900000001"), (repetida, "9900000002")):
        bd.execute(
            """
            SET NOCOUNT ON;
            DECLARE @cliente int = ?, @numero varchar(20) = ?, @anterior bigint;
            INSERT Clientes.ClienteDocumento (IdCliente, TipoDocumento, Numero, Principal)
            VALUES (@cliente, 'CED', @numero, 1);
            INSERT Clientes.Direcciones (IdCliente, EsPrincipal) VALUES (@cliente, 1);
            INSERT Clientes.ClienteArchivo (IdCliente, ClaseDocumento, ClaveAlmacenamiento, Reemplazado)
            VALUES (@cliente, 'IDENTIDAD', @numero + '-1', 1);
            SET @anterior = SCOPE_IDENTITY();
            INSERT Clientes.ClienteArchivo (IdCliente, ClaseDocumento, ClaveAlmacenamiento, Version,
                IdArchivoAnterior)
            VALUES (@cliente, 'IDENTIDAD', @numero + '-2', 2, @anterior);
            """,
            cliente,
            numero,
        )
    _unir(bd, repetida, principal)
    assert _filas(
        bd,
        "SELECT IdCliente, Numero, Principal FROM Clientes.ClienteDocumento ORDER BY Numero",
    ) == [(principal, "9900000001", True), (principal, "9900000002", False)]
    assert _filas(
        bd,
        "SELECT IdCliente, EsPrincipal FROM Clientes.Direcciones ORDER BY IdDireccion",
    ) == [(principal, True), (principal, False)]
    assert _filas(
        bd, "SELECT IdCliente, COUNT(*) FROM Clientes.ClienteArchivo GROUP BY IdCliente"
    ) == [(principal, 4)]


def test_las_relaciones_repetidas_se_cierran_y_las_demas_pasan(bd):
    principal, repetida = union.ficha(bd, "9900000001"), union.ficha(bd, "9900000002")
    tutor, amigo = _persona(bd, "9900000003"), _persona(bd, "9900000004")
    vigente = _relacion(bd, principal.cliente, tutor, "Tutor")
    choque = _relacion(bd, repetida.cliente, tutor, "Tutor")
    pasa = _relacion(bd, amigo, repetida.cliente, "Referencia")
    entre = _relacion(bd, repetida.cliente, principal.cliente, "Referencia", "20260601")
    autorizado = _autorizar(bd, repetida.cuenta, tutor, "Tutor", choque)
    bd.execute(
        "INSERT Clientes.ContactoTutor (IdCliente, IdRelacion) VALUES (?, ?)",
        repetida.cliente,
        choque,
    )
    _unir(bd, repetida.cliente, principal.cliente)
    assert _filas(
        bd,
        """SELECT IdRelacion, IdCliente, IdClienteRelacionado, FechaFin
           FROM Clientes.ClienteRelacion ORDER BY IdRelacion""",
    ) == [
        (vigente, principal.cliente, tutor, None),
        (choque, repetida.cliente, tutor, HOY),
        (pasa, amigo, principal.cliente, None),
        (entre, repetida.cliente, principal.cliente, date(2026, 6, 1)),
    ]
    assert _filas(
        bd,
        "SELECT IdClienteRelacion, RevocadoEn FROM Cuentas.CuentaAutorizado WHERE IdCuentaAutorizado = ?",
        autorizado,
    ) == [(vigente, None)]
    assert _filas(bd, "SELECT IdCliente, MotivoFin FROM Clientes.ContactoTutor") == [
        (repetida.cliente, "FICHAS_UNIDAS")
    ]


def test_no_queda_autorizado_en_su_propia_cuenta_ni_dos_veces_en_otra(bd):
    principal, repetida = union.ficha(bd, "9900000001"), union.ficha(bd, "9900000002")
    otra = union.ficha(bd, "9900000003")
    propia = _autorizar(bd, repetida.cuenta, principal.cliente, "Firmante")
    queda = _autorizar(bd, otra.cuenta, principal.cliente, "Firmante")
    doble = _autorizar(bd, otra.cuenta, repetida.cliente, "Firmante")
    pasa = _autorizar(bd, otra.cuenta, repetida.cliente, "Tutor")
    _unir(bd, repetida.cliente, principal.cliente)
    assert _filas(
        bd,
        """SELECT IdCuentaAutorizado, IdClienteAutorizado, IIF(RevocadoEn IS NULL, 1, 0)
           FROM Cuentas.CuentaAutorizado ORDER BY IdCuentaAutorizado""",
    ) == [
        (propia, principal.cliente, 0),
        (queda, principal.cliente, 1),
        (doble, principal.cliente, 0),
        (pasa, principal.cliente, 1),
    ]


def _representacion(
    bd: pyodbc.Connection, empresa: int, *representantes: int, inicio: str = "20260101"
) -> int:
    version = bd.execute(
        """
        SET NOCOUNT ON;
        INSERT Clientes.RepresentacionEmpresarial (IdCliente, FechaInicio) VALUES (?, ?);
        SELECT CAST(SCOPE_IDENTITY() AS int);
        """,
        empresa,
        inicio,
    ).fetchval()
    for persona in representantes:
        bd.execute(
            """
            SET NOCOUNT ON;
            DECLARE @version int = ?, @persona int = ?;
            INSERT Clientes.RepresentanteEmpresarial (IdVersion, IdRepresentante) VALUES (@version, @persona);
            INSERT Clientes.ConsentimientoEmpresarial (IdVersion, IdFirmante) VALUES (@version, @persona);
            """,
            version,
            persona,
        )
    return version


def test_quien_representa_a_una_empresa_la_sigue_representando(bd):
    principal, repetida = _persona(bd, "9900000001"), _persona(bd, "9900000002")
    empresa = union.ficha(bd, "9900000003")
    version = _representacion(bd, empresa.cliente, repetida)
    autorizado = _autorizar(
        bd, empresa.cuenta, repetida, "RepresentanteLegal", version=version
    )
    _unir(bd, repetida, principal)
    assert _filas(
        bd,
        """SELECT a.IdCuentaAutorizado, r.IdRepresentante, c.IdFirmante, a.RevocadoEn
           FROM Cuentas.CuentaAutorizado AS a
           JOIN Clientes.RepresentanteEmpresarial AS r ON r.IdVersion = a.IdVersionRepresentacion
           JOIN Clientes.ConsentimientoEmpresarial AS c ON c.IdVersion = r.IdVersion""",
    ) == [(autorizado, principal, principal, None)]


def test_entre_dos_empresas_manda_la_representacion_de_la_principal(bd):
    principal, repetida = union.ficha(bd, "1790000001"), union.ficha(bd, "1790000002")
    bd.execute("UPDATE Clientes.Cliente SET TipoCliente = 'Juridico'")
    comun, saliente = _persona(bd, "9900000001"), _persona(bd, "9900000002")
    vigente = _representacion(bd, principal.cliente, comun)
    anterior = _representacion(bd, repetida.cliente, comun, saliente)
    sigue = _autorizar(
        bd, repetida.cuenta, comun, "RepresentanteLegal", version=anterior
    )
    termina = _autorizar(
        bd, repetida.cuenta, saliente, "RepresentanteLegal", version=anterior
    )
    _unir(bd, repetida.cliente, principal.cliente)
    assert _filas(
        bd,
        """SELECT IdCuentaAutorizado, IdVersionRepresentacion, FechaFin
           FROM Cuentas.CuentaAutorizado ORDER BY IdCuentaAutorizado""",
    ) == [(sigue, vigente, None), (termina, anterior, HOY)]
    assert _filas(
        bd,
        "SELECT IdCliente, FechaFin FROM Clientes.RepresentacionEmpresarial ORDER BY IdVersion",
    ) == [(principal.cliente, None), (repetida.cliente, HOY)]


@pytest.mark.parametrize(
    ("de_principal", "de_repetida", "queda"),
    [(100, 300, 100), (300, 100, 100), (None, 100, 100), (100, None, 100)],
)
def test_queda_el_limite_mas_estricto(bd, de_principal, de_repetida, queda):
    principal, repetida = _persona(bd, "9900000001"), _persona(bd, "9900000002")
    for cliente, monto in ((principal, de_principal), (repetida, de_repetida)):
        bd.execute(
            """INSERT Parametros.LimiteOperacion (CodigoTipoTransaccion, MontoMaximoDiario,
                   VigenciaDesde, IdClienteLimite) VALUES ('RETIRO', ?, '20260101', ?)""",
            monto,
            cliente,
        )
    _unir(bd, repetida, principal)
    assert _filas(
        bd,
        "SELECT IdClienteLimite, MontoMaximoDiario FROM Parametros.LimiteOperacion WHERE Estado = 'A'",
    ) == [(principal, queda)]


def test_un_bloqueo_y_un_riesgo_mayor_no_se_pierden(bd):
    principal, repetida = _persona(bd, "9900000001"), _persona(bd, "9900000002")
    for cliente, nivel in ((principal, "Bajo"), (repetida, "Alto")):
        bd.execute(
            "INSERT Clientes.RiesgoCliente (IdCliente, NivelRiesgoLAFT) VALUES (?, ?)",
            cliente,
            nivel,
        )
    bd.execute(
        "INSERT Clientes.RiesgoEvaluacionIntento (IdCliente, Evaluador) VALUES (?, 1)",
        principal,
    )
    bd.execute(
        "UPDATE Clientes.Cliente SET Estado = 'Bloqueado' WHERE IdCliente = ?", repetida
    )
    plan = _pedir(bd, repetida, principal)
    assert plan.despues["estadoPrincipal"] == "Bloqueado"
    assert plan.despues["reevaluarRiesgo"] is True
    solicitud = _aprobar(bd, repetida, plan.contenido)
    assert _filas(
        bd, "SELECT Estado FROM Clientes.Cliente WHERE IdCliente = ?", principal
    ) == [("Bloqueado",)]
    assert _filas(
        bd, "SELECT IdCliente, IdSolicitud FROM Clientes.RiesgoReevaluacion"
    ) == [(principal, solicitud)]
    assert _filas(
        bd, "SELECT IdCliente FROM Clientes.RiesgoCliente WHERE EsVigente = 1"
    ) == [(repetida,)]


def _numeros_anteriores(bd, ficha: union.Ficha, estado: str = "CONFIRMADA") -> None:
    """Los números de cliente y de cuenta que tenía en la entidad absorbida."""
    bd.execute(
        """
        SET NOCOUNT ON;
        DECLARE @cliente int = ?, @cuenta int = ?;
        INSERT Sistema.Absorcion (Estado) VALUES (?);
        INSERT Sistema.AbsorcionNumero (IdAbsorcion, CodigoOrigen, Tipo, NumeroAnterior, IdCliente, IdCuenta)
        VALUES (SCOPE_IDENTITY(), 'PRUEBA', 'CLIENTE', CONCAT('S-', @cliente), @cliente, NULL),
               (SCOPE_IDENTITY(), 'PRUEBA', 'CUENTA', CONCAT('C-', @cuenta), @cliente, @cuenta);
        """,
        ficha.cliente,
        ficha.cuenta,
        estado,
    )


def _cargo(bd, cliente: int, cargo: str, organo: int = 1, cese=None) -> None:
    bd.execute(
        "INSERT Organizacion.MiembroGobierno (IdOrgano, IdCliente, Cargo, FechaCese) VALUES (?, ?, ?, ?)",
        organo,
        cliente,
        cargo,
        cese,
    )


def _secretario(bd, cliente: int, organo: int = 1) -> None:
    bd.execute(
        "INSERT Organizacion.DignidadGobierno (IdOrgano, IdCliente, Dignidad) VALUES (?, ?, 'Secretario')",
        organo,
        cliente,
    )


def _suscripcion(bd, cliente: int, accion: str, tipo: str = "COMERCIAL") -> None:
    bd.execute(
        """
        INSERT Notificaciones.Suscripcion (IdCliente, TipoEnvio, Accion, Medio, Referencia, VersionTexto,
            Otorgante, RegistradoPor)
        VALUES (?, ?, ?, 'OFICINA', N'PRUEBA', N'v1', 'TITULAR', 1)
        """,
        cliente,
        tipo,
        accion,
    )


def test_los_numeros_de_la_entidad_absorbida_llevan_a_la_principal(bd):
    principal, repetida = union.ficha(bd, "9900000001"), union.ficha(bd, "9900000002")
    for ficha in (principal, repetida):
        _numeros_anteriores(bd, ficha)
    solicitud = _unir(bd, repetida.cliente, principal.cliente)
    assert _filas(bd, "SELECT DISTINCT IdCliente FROM Sistema.AbsorcionNumero") == [
        (principal.cliente,)
    ]
    resumen = bd.execute(
        "SELECT Resumen FROM Clientes.PersonaFusion WHERE IdSolicitud = ?",
        solicitud,
    ).fetchval()
    assert json.loads(resumen)["tablas"]["Sistema.AbsorcionNumero"] == {
        "movido": [
            f"PRUEBA/CLIENTE/S-{repetida.cliente}",
            f"PRUEBA/CUENTA/C-{repetida.cuenta}",
        ]
    }


def test_los_cargos_de_gobierno_pasan_con_su_historia(bd):
    principal, repetida = union.ficha(bd, "9900000001"), union.ficha(bd, "9900000002")
    # Representante y vocal a la vez, y un período anterior en el mismo consejo: es válido
    _cargo(bd, principal.cliente, "Representante", organo=3)
    _cargo(bd, principal.cliente, "Vocal", cese="20251231")
    _cargo(bd, repetida.cliente, "Vocal")
    _secretario(bd, repetida.cliente, organo=2)
    _unir(bd, repetida.cliente, principal.cliente)
    for tabla, filas in (("MiembroGobierno", 3), ("DignidadGobierno", 1)):
        assert (
            _filas(bd, f"SELECT IdCliente FROM Organizacion.{tabla}")
            == [(principal.cliente,)] * filas
        )


def test_la_preferencia_de_la_principal_manda_en_cada_canal(bd):
    principal, repetida = union.ficha(bd, "9900000001"), union.ficha(bd, "9900000002")
    for cliente, canal, activo in (
        (principal.cliente, "SMS", 1),
        (repetida.cliente, "SMS", 0),
        (repetida.cliente, "CORREO", 0),
    ):
        bd.execute(
            "INSERT Notificaciones.PreferenciaAviso (IdCliente, Canal, Activo) VALUES (?, ?, ?)",
            cliente,
            canal,
            activo,
        )
    _unir(bd, repetida.cliente, principal.cliente)
    assert _filas(
        bd,
        "SELECT Canal, Activo FROM Notificaciones.PreferenciaAviso WHERE IdCliente = ? ORDER BY Canal",
        principal.cliente,
    ) == [("CORREO", False), ("SMS", True)]


@pytest.mark.parametrize(
    ("acciones", "rige"),
    [
        ([("principal", "ALTA"), ("repetida", "OPOSICION")], "OPOSICION"),
        ([("principal", "ALTA"), ("repetida", "BAJA")], "BAJA"),
        ([("repetida", "OPOSICION"), ("principal", "ALTA")], "ALTA"),
        ([("principal", "BAJA"), ("repetida", "ALTA")], "BAJA"),
        ([("repetida", "BAJA"), ("repetida", "ALTA")], None),
        ([("repetida", "ALTA"), ("repetida", "OPOSICION")], "OPOSICION"),
    ],
)
def test_una_baja_de_envios_vale_para_la_persona_y_un_permiso_no_se_copia(
    bd, acciones, rige
):
    fichas = {
        "principal": union.ficha(bd, "9900000001").cliente,
        "repetida": union.ficha(bd, "9900000002").cliente,
    }
    for quien, accion in acciones:
        _suscripcion(bd, fichas[quien], accion)
    _unir(bd, fichas["repetida"], fichas["principal"])
    with calculo._aplicacion(bd, 41) as conn:
        ultima = preferencias_repository.ultima_accion(
            conn, fichas["principal"], "COMERCIAL"
        )
    assert ultima == rige


def _con_garantia(bd, repetida, principal, _otra) -> None:
    bd.execute(
        """
        SET NOCOUNT ON;
        INSERT Credito.Garante (IdCliente, Identificacion, EsExterno) VALUES (?, '9900000001', 0);
        INSERT Credito.CreditoGarante (IdSolicitud, IdGarante) VALUES (?, SCOPE_IDENTITY());
        """,
        principal.cliente,
        repetida.solicitud,
    )


def _con_tramite(bd, repetida, _principal, _otra) -> None:
    bd.execute(
        "INSERT Credito.CreditoSolicitud (IdCliente, IdSituacion) VALUES (?, ?)",
        repetida.cliente,
        repetida.situacion,
    )


def _con_revision(bd, repetida, _principal, _otra) -> None:
    bd.execute(
        "INSERT Transacciones.OperacionInusual (IdCliente, IdCuenta) VALUES (?, ?)",
        repetida.cliente,
        repetida.cuenta,
    )


def _con_relacion(bd, repetida, principal, _otra) -> None:
    _relacion(bd, principal.cliente, repetida.cliente, "Conyuge")


def _con_tutores(bd, repetida, principal, otra) -> None:
    _relacion(bd, principal.cliente, otra.cliente, "Tutor")
    _relacion(bd, repetida.cliente, _persona(bd, "9900000009"), "Tutor")


def _con_empresa(bd, repetida, principal, otra) -> None:
    _representacion(bd, otra.cliente, repetida.cliente, principal.cliente)


def _con_dos_consejos(bd, repetida, principal, _otra) -> None:
    _cargo(bd, principal.cliente, "Vocal", organo=1)
    _cargo(bd, repetida.cliente, "Vocal", organo=2)


def _con_secretaria(bd, repetida, principal, _otra) -> None:
    _cargo(bd, principal.cliente, "Vocal")
    _secretario(bd, repetida.cliente)


def _con_absorcion(bd, repetida, _principal, _otra) -> None:
    _numeros_anteriores(bd, repetida, "SIMULADA")


def _con_cola_de_cuenta(bd, _repetida, principal, _otra) -> None:
    _solicitud(bd, "Retencion", f"{principal.cuenta}:3")


def _con_cola_de_transaccion(bd, repetida, _principal, _otra) -> None:
    transaccion = bd.execute(
        """
        SET NOCOUNT ON;
        INSERT Transacciones.Transaccion (IdCuenta, TipoTransaccion, Monto) VALUES (?, 'Deposito', 1);
        SELECT CAST(SCOPE_IDENTITY() AS bigint);
        """,
        repetida.cuenta,
    ).fetchval()
    _solicitud(bd, "Transaccion", str(transaccion))


def _otro_tipo(bd, repetida, _principal, _otra) -> None:
    bd.execute(
        "UPDATE Clientes.Cliente SET TipoCliente = 'Juridico' WHERE IdCliente = ?",
        repetida.cliente,
    )


def _con_estados(repetida_en: str, principal_en: str):
    def preparar(bd, repetida, principal, _otra) -> None:
        for ficha, estado in ((repetida, repetida_en), (principal, principal_en)):
            bd.execute(
                "UPDATE Clientes.Cliente SET Estado = ? WHERE IdCliente = ?",
                estado,
                ficha.cliente,
            )

    return preparar


@pytest.mark.parametrize(
    ("preparar", "codigo"),
    [
        (_con_garantia, "GARANTIA_ENTRE_FICHAS"),
        (_con_tramite, "CREDITO_EN_TRAMITE"),
        (_con_revision, "REVISION_PENDIENTE"),
        (_con_relacion, "RELACION_ENTRE_FICHAS"),
        (_con_tutores, "RESPONSABLES_DISTINTOS"),
        (_con_empresa, "MISMA_EMPRESA"),
        (_con_dos_consejos, "MISMO_CARGO"),
        (_con_secretaria, "MISMO_CARGO"),
        (_con_absorcion, "ABSORCION_EN_CURSO"),
        (_con_cola_de_cuenta, "APROBACION_EN_CURSO"),
        (_con_cola_de_transaccion, "APROBACION_EN_CURSO"),
        (_otro_tipo, "TIPOS_DISTINTOS"),
        (_con_estados("Eliminado", "Activo"), "REPETIDA_CERRADA"),
        (_con_estados("Activo", "Eliminado"), "PRINCIPAL_CERRADA"),
        (_con_estados("Activo", "Inactivo"), "PRINCIPAL_MENOS_ACTIVA"),
    ],
    ids=lambda valor: valor if isinstance(valor, str) else "",
)
def test_lo_que_impide_unir_se_dice_antes_y_se_rechaza(bd, preparar, codigo):
    principal, repetida, otra = (union.ficha(bd, f"990000000{n}") for n in (1, 2, 3))
    assert _impedimentos(bd, repetida.cliente, principal.cliente) == set()
    preparar(bd, repetida, principal, otra)
    assert _impedimentos(bd, repetida.cliente, principal.cliente) == {codigo}
    with pytest.raises(HTTPException) as error:
        _pedir(bd, repetida.cliente, principal.cliente)
    assert _codigo(error) == "FICHAS_NO_SE_PUEDEN_UNIR"


def test_si_una_ficha_cambia_hay_que_volver_a_pedir_la_union(bd):
    principal, repetida = union.ficha(bd, "9900000001"), union.ficha(bd, "9900000002")
    contenido = _pedir(bd, repetida.cliente, principal.cliente).contenido
    bd.execute(
        "INSERT Cuentas.Cuenta (NumeroCuenta, IdCliente) VALUES ('nueva', ?)",
        principal.cliente,
    )
    with pytest.raises(HTTPException) as error:
        _aprobar(bd, repetida.cliente, contenido)
    assert _codigo(error) == "SOLICITUD_DESACTUALIZADA"
    assert set(union._titulares(bd, repetida).values()) == {repetida.cliente}


def test_quien_registro_la_principal_no_aprueba(bd):
    principal, repetida = _persona(bd, "9900000001"), _persona(bd, "9900000002")
    bd.execute(
        "UPDATE Clientes.Cliente SET CreadoPor = ? WHERE IdCliente = ?",
        APROBADOR,
        principal,
    )
    contenido = _pedir(bd, repetida, principal).contenido
    with pytest.raises(HTTPException) as error:
        _aprobar(bd, repetida, contenido)
    assert _codigo(error) == "APROBADOR_INCOMPATIBLE"
    assert _filas(bd, "SELECT 1 FROM Clientes.PersonaFusion") == []


def test_la_ficha_de_otra_cooperativa_no_existe(bd):
    ajena = union.ficha(bd, "9900000001", entidad=42)
    base._entidad(bd, 41)
    propia = _persona(bd, "9900000001")
    for repetida, principal in ((propia, ajena.cliente), (ajena.cliente, propia)):
        with pytest.raises(HTTPException) as error:
            _pedir(bd, repetida, principal)
        assert _codigo(error) == "CLIENTE_NO_ENCONTRADO"


def test_una_ficha_ya_unida_lleva_a_la_ultima(bd):
    primera, segunda, tercera = (_persona(bd, f"990000000{n}") for n in (1, 2, 3))
    _unir(bd, primera, segunda)
    _unir(bd, segunda, tercera)
    with calculo._aplicacion(bd, 41) as conn:
        assert repository.ficha_vigente(conn, primera) == tercera
        assert repository.fichas_unidas(conn, tercera) == [primera, segunda]
        assert repository.fichas_unidas(conn, segunda) == [primera]


def test_el_documento_de_la_ficha_cerrada_lleva_a_la_vigente(bd):
    principal, repetida = _persona(bd, "9900000001"), _persona(bd, "9900000002")
    bd.execute("UPDATE Clientes.Cliente SET TipoDocumento = 'C'")
    _unir(bd, repetida, principal)
    with calculo._aplicacion(bd, 41) as conn:
        cliente = repository.obtener_cliente_por_identificacion(conn, "9900000002")
        validacion = documentos_identidad.buscar(
            conn,
            ConsultaDocumentoBody(tipo_documento="CED", numero="9900000002"),
            HOY,
            requiere_vencimiento=False,
        )
    assert cliente is not None
    assert (cliente["id_cliente"], cliente["estado"]) == (principal, "Activo")
    assert (validacion.id_cliente, validacion.estado, validacion.reincorporable) == (
        principal,
        "Activo",
        False,
    )


def test_eliminar_la_principal_anonimiza_tambien_lo_que_se_unio(bd):
    principal, repetida, ajena = (_persona(bd, f"990000000{n}") for n in (1, 2, 3))
    _unir(bd, repetida, principal)
    with calculo._aplicacion(bd, 41) as conn:
        repository.anonimizar_cliente(
            conn, principal, "Natural", modificado_por=1, direccion_ip="127.0.0.1"
        )
        conn.commit()
    assert _filas(
        bd, "SELECT IdCliente, Nombres, Email FROM Clientes.Cliente ORDER BY IdCliente"
    ) == [
        (ficha, "CLIENTE ELIMINADO", f"eliminado.{ficha}@anonimizado.invalid")
        for ficha in (principal, repetida)
    ] + [(ajena, "PRUEBA", "9900000003@prueba.invalid")]
    assert _filas(
        bd,
        """SELECT IdCliente FROM Clientes.ClientesHis
           WHERE CampoModificado = 'ANONIMIZACION' ORDER BY IdCliente""",
    ) == [(principal,), (repetida,)]


def test_los_dos_registros_de_garante_de_la_persona_cuentan_juntos(bd):
    principal, repetida = _persona(bd, "9900000001"), _persona(bd, "9900000002")
    credito = union.ficha(bd, "9900000003")
    de_principal, de_repetida = (
        bd.execute(
            """
            SET NOCOUNT ON;
            INSERT Credito.Garante (IdCliente, Identificacion, EsExterno) VALUES (?, ?, 0);
            SELECT CAST(SCOPE_IDENTITY() AS int);
            """,
            cliente,
            documento,
        ).fetchval()
        for cliente, documento in ((principal, "9900000001"), (repetida, "9900000002"))
    )
    bd.execute(
        "INSERT Credito.CreditoGarante (IdSolicitud, IdGarante) VALUES (?, ?)",
        credito.solicitud,
        de_repetida,
    )

    def _cuenta(garante: int) -> tuple[int, bool]:
        with calculo._aplicacion(bd, 41) as conn:
            return (
                conn.execute(
                    garantes._CREDITOS_VIGENTES, {"garante": garante}
                ).scalar_one(),
                conn.execute(
                    garantes._YA_VINCULADO,
                    {"garante": garante, "solicitud": credito.solicitud},
                ).first()
                is not None,
            )

    assert (_cuenta(de_principal), _cuenta(de_repetida)) == ((0, False), (1, True))
    _unir(bd, repetida, principal)
    assert (_cuenta(de_principal), _cuenta(de_repetida)) == ((1, True), (1, True))
