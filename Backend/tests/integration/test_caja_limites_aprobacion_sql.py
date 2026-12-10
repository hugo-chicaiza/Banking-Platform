"""Aprobación E1-10 del máximo por caja y del mínimo de apertura en SQL real.

Usa dos bases locales propias (CooperativaDB y SeguridadDB) descritas por el
manifiesto E0-08; identidades sintéticas solo en esta suite. No toca Azure.
"""

import json
import os
import re
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pyodbc
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from app.core.security import identidad_auditoria
from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.registro import Objetivo
from app.modules.aprobaciones.relevo import entregar
from app.modules.aprobaciones.servicio import Servicio
from app.modules.parametros import minimo_apertura
from app.modules.parametros.service import hoy

pytestmark = pytest.mark.skipif(
    not os.environ.get("E008_LOCAL_MANIFEST"),
    reason="Requiere dos bases locales propias y manifiesto E0-08",
)
MIGRACIONES = Path(__file__).parents[2] / "migrations"
MIGRACION = MIGRACIONES / "cooperativa/202612101000_caj_monto_minimo_apertura.up.sql"
CATALOGO = MIGRACIONES / "seguridad/202611180800_aprobaciones_catalogo.up.sql"
EVENTO = MIGRACIONES / "seguridad/202612101001_caj_limite_efectivo_evento.up.sql"
ORG = "org_fixture_cajlim"
CREADOR = Actor(
    "user_fixture_cajlim_maker",
    ORG,
    "Solicitante QA",
    900851,
    ("ADMIN",),
    frozenset(),
    ("001",),
)
APROBADOR = Actor(
    "user_fixture_cajlim_checker",
    ORG,
    "Aprobador QA",
    900852,
    ("SUPERVISOR",),
    frozenset({"parametros:aprobar"}),
    ("001",),
)
SIN_PERMISO = Actor(
    "user_fixture_cajlim_admin2",
    ORG,
    "Administrador QA",
    900853,
    ("ADMIN",),
    frozenset(),
    ("001",),
)
CONTEXTO = ContextoAuditoria(
    "session_fixture", "127.0.0.1", "qa-cajlim", "QA_SQL_LOCAL"
)


@pytest.fixture(scope="module")
def motores():
    m = json.loads(Path(os.environ["E008_LOCAL_MANIFEST"]).read_text(encoding="utf-8"))
    assert m["transporte"] == "lpc:." and m["propias"] is True
    motores = {}
    for k, nombre in m["bases"].items():
        assert re.match(r"^(?:BankingE008_|(?:CooperativaDB|SeguridadDB)_E008)", nombre)

        def conectar(base=nombre):
            c = pyodbc.connect(
                "DRIVER={ODBC Driver 18 for SQL Server};SERVER=lpc:.;Trusted_Connection=yes;Encrypt=no;DATABASE="
                + base,
                autocommit=False,
            )
            assert c.execute("SELECT DB_NAME()").fetchval() == base
            return c

        motores[k] = create_engine(
            "mssql+pyodbc://", creator=conectar, hide_parameters=True
        )
    # Migraciones idempotentes: el mínimo en cooperativa y PAR-EDITAR en seguridad.
    for k, script in (
        ("cooperativa", MIGRACION),
        ("seguridad", CATALOGO),
        ("seguridad", EVENTO),
    ):
        with motores[k].begin() as c:
            c.exec_driver_sql(
                "EXEC sys.sp_set_session_context @key=N'migration_database', @value=?",
                (m["bases"][k],),
            )
            c.exec_driver_sql(script.read_text(encoding="utf-8"))
    # La auditoría exige que los actores sintéticos existan en la base propia.
    with motores["seguridad"].begin() as c:
        c.exec_driver_sql("SET IDENTITY_INSERT Organizacion.Usuarios ON")
        for a in (CREADOR, APROBADOR, SIN_PERMISO):
            c.execute(
                text(
                    "IF NOT EXISTS(SELECT 1 FROM Organizacion.Usuarios WHERE UsuarioID=:id) "
                    "INSERT Organizacion.Usuarios(UsuarioID,NombreUsuario,Nombres,Apellidos,Email,Cedula) "
                    "VALUES(:id,:usuario,'QA','Laboratorio',:correo,:cedula)"
                ),
                {
                    "id": a.id_interno,
                    "usuario": a.sujeto[:50],
                    "correo": f"qa{a.id_interno}@lab.invalid",
                    "cedula": f"{a.id_interno:010d}",
                },
            )
        c.exec_driver_sql("SET IDENTITY_INSERT Organizacion.Usuarios OFF")
    # La copia trae eventos de otras suites cuyos usuarios no existen aquí; el
    # relevo de esta suite solo debe entregar los propios.
    for k in ("cooperativa", "seguridad"):
        with motores[k].begin() as c:
            c.execute(
                text(
                    "UPDATE Auditoria.EventoPendiente SET Enviado=1 WHERE Enviado=0 "
                    "AND ISNULL(JSON_VALUE(Contenido,'$.organizacion'),'')<>:org"
                ),
                {"org": ORG},
            )
    _cancelar_pendientes(motores)
    yield motores
    for e in motores.values():
        e.dispose()


def _cancelar_pendientes(motores) -> None:
    with motores["seguridad"].begin() as c:
        c.execute(
            text(
                "UPDATE Seguridad.SolicitudAprobacion SET Estado='Cancelada', EnCurso=0, "
                "FechaResolucion=SYSUTCDATETIME() WHERE IdOrganizacion=:org AND EnCurso=1"
            ),
            {"org": ORG},
        )


def _limpiar(c) -> None:
    c.execute(
        text(
            "DELETE v FROM Parametros.ParametroValor v JOIN Parametros.Parametro p ON p.IdParametro=v.IdParametro WHERE p.Clave=:clave"
        ),
        {"clave": minimo_apertura.CLAVE},
    )
    c.execute(
        text(
            "UPDATE Caja.CajaFisica SET Estado=0, DescripcionEstado='QA cerrada' WHERE CodigoCaja LIKE 'QAL-%' AND Estado=1"
        )
    )


@pytest.fixture
def caso(motores, monkeypatch):
    # El relevo completa la agencia matriz con el motor de la app: aquí, la base propia.
    monkeypatch.setattr(identidad_auditoria, "get_engine", lambda base: motores[base])
    monkeypatch.setattr(identidad_auditoria, "_matriz", None)
    with motores["cooperativa"].begin() as c:
        _limpiar(c)
        id_caja = c.execute(
            text(
                "INSERT Caja.CajaFisica(IdAgencia,CodigoCaja,Estado,LimiteEfectivoCaja) OUTPUT inserted.IdCajaFisica VALUES('001',:codigo,1,4000)"
            ),
            {"codigo": "QAL-" + uuid4().hex[:8].upper()},
        ).scalar_one()
    actores = {a.sujeto: a for a in (CREADOR, APROBADOR, SIN_PERMISO)}
    servicio = Servicio(
        motores["seguridad"],
        motores["cooperativa"],
        registro_inicial(),
        lambda sujeto, org: actores[sujeto],
    )
    yield servicio, id_caja
    _cancelar_pendientes(motores)
    with motores["cooperativa"].begin() as c:
        _limpiar(c)


def limite(motores, id_caja) -> Decimal:
    with motores["cooperativa"].connect() as c:
        return c.execute(
            text(
                "SELECT LimiteEfectivoCaja FROM Caja.CajaFisica WHERE IdCajaFisica=:id"
            ),
            {"id": id_caja},
        ).scalar_one()


def valores_minimo(motores) -> list[tuple]:
    with motores["cooperativa"].connect() as c:
        return [
            tuple(r)
            for r in c.execute(
                text(
                    "SELECT v.IdAgencia, v.Valor, v.VigenciaDesde FROM Parametros.ParametroValor v JOIN Parametros.Parametro p ON p.IdParametro=v.IdParametro WHERE p.Clave=:clave AND v.Estado='A' ORDER BY v.VigenciaDesde"
                ),
                {"clave": minimo_apertura.CLAVE},
            )
        ]


def estado(motores, id_) -> dict:
    with motores["seguridad"].connect() as c:
        return dict(
            c.execute(
                text(
                    "SELECT Estado, ResueltoPor, CodigoError FROM Seguridad.SolicitudAprobacion WHERE IdSolicitud=:id"
                ),
                {"id": id_},
            )
            .mappings()
            .one()
        )


CONSULTAS_EVENTOS = {
    (tabla, campo): (
        f"SELECT Contenido FROM Auditoria.{tabla} "
        f"WHERE JSON_VALUE(Contenido,'$.{campo}')=:valor "
        "AND (:codigo IS NULL OR CodigoEvento=:codigo)"
    )
    for tabla in ("EventoPendiente", "EventoDetalle")
    for campo in ("idObjetivo", "idSolicitud")
}


def eventos(motores, tabla, codigo=None, **filtro) -> list[str]:
    """Contenido de los eventos cuyo JSON tiene ``campo == valor`` (un solo filtro)."""
    ((campo, valor),) = filtro.items()
    with motores["seguridad"].connect() as c:
        return list(
            c.execute(
                text(CONSULTAS_EVENTOS[tabla, campo]),
                {"valor": str(valor), "codigo": codigo},
            ).scalars()
        )


def pedir_maximo(servicio, id_caja, monto) -> int:
    return servicio.solicitar(
        CREADOR,
        "PAR-EDITAR",
        Objetivo("CajaFisica", str(id_caja), "001"),
        {"limiteEfectivoCaja": monto},
        hoy(),
        CONTEXTO,
    )


def pedir_minimo(servicio, valor, agencia=None) -> int:
    return servicio.solicitar(
        CREADOR,
        "PAR-EDITAR",
        Objetivo("Parametro", minimo_apertura.CLAVE, agencia),
        {"valor": valor, "vigenciaDesde": (hoy() + timedelta(days=1)).isoformat()},
        hoy(),
        CONTEXTO,
    )


def test_maximo_pendiente_autoaprobacion_y_sin_permiso_no_cambian_nada(motores, caso):
    servicio, id_caja = caso
    id_ = pedir_maximo(servicio, id_caja, "6000.00")
    assert estado(motores, id_)["Estado"] == "Pendiente"
    assert limite(motores, id_caja) == Decimal("4000.00")
    with pytest.raises(HTTPException, match="APROBADOR_ES_SOLICITANTE") as e:
        servicio.aprobar(CREADOR, id_, None, CONTEXTO)
    assert e.value.status_code == 403
    assert eventos(
        motores, "EventoPendiente", "APR_AUTOAPROBACION_INTENTO", idSolicitud=id_
    )
    with pytest.raises(HTTPException, match="SIN_PERMISO"):
        servicio.aprobar(SIN_PERMISO, id_, None, CONTEXTO)
    assert estado(motores, id_)["Estado"] == "Pendiente"
    assert limite(motores, id_caja) == Decimal("4000.00")


def test_maximo_aprobacion_independiente_aplica_y_audita(motores, caso):
    servicio, id_caja = caso
    id_ = pedir_maximo(servicio, id_caja, "6000.00")
    assert servicio.aprobar(APROBADOR, id_, None, CONTEXTO)["estado"] == "Ejecutada"
    assert limite(motores, id_caja) == Decimal("6000.00")
    assert estado(motores, id_)["ResueltoPor"] == APROBADOR.sujeto
    entregar(motores["cooperativa"], motores["seguridad"])
    entregar(motores["seguridad"], motores["seguridad"])
    detalle = eventos(motores, "EventoDetalle", idSolicitud=id_)
    assert any(CREADOR.sujeto in e for e in detalle)
    assert any(APROBADOR.sujeto in e for e in detalle)
    assert any("6000.00" in e and "4000.00" in e for e in detalle)
    # El efecto en cooperativa deja su propio evento sobre la caja.
    assert eventos(
        motores, "EventoDetalle", "CAJ_LIMITE_EFECTIVO_ACTUALIZADO", idObjetivo=id_caja
    )


def test_maximo_bajo_un_minimo_registrado_despues_no_se_aplica(motores, caso):
    servicio, id_caja = caso
    id_ = pedir_maximo(servicio, id_caja, "3000.00")
    # Mínimo aprobado mientras la solicitud del máximo esperaba.
    id_min = pedir_minimo(servicio, "3500.00")
    servicio.aprobar(APROBADOR, id_min, None, CONTEXTO)
    with pytest.raises(HTTPException) as e:
        servicio.aprobar(APROBADOR, id_, None, CONTEXTO)
    assert "LIMITE_INFERIOR_AL_MINIMO" in str(e.value.detail)
    assert limite(motores, id_caja) == Decimal("4000.00")
    fallo = estado(motores, id_)
    assert (fallo["Estado"], fallo["CodigoError"]) == (
        "Fallida",
        "LIMITE_INFERIOR_AL_MINIMO",
    )


def test_minimo_pendiente_autoaprobacion_y_sin_permiso_no_cambian_nada(motores, caso):
    servicio, _ = caso
    id_ = pedir_minimo(servicio, "3000.00")
    assert estado(motores, id_)["Estado"] == "Pendiente"
    with pytest.raises(HTTPException, match="APROBADOR_ES_SOLICITANTE") as e:
        servicio.aprobar(CREADOR, id_, None, CONTEXTO)
    assert e.value.status_code == 403
    assert eventos(
        motores, "EventoPendiente", "APR_AUTOAPROBACION_INTENTO", idSolicitud=id_
    )
    with pytest.raises(HTTPException, match="SIN_PERMISO"):
        servicio.aprobar(SIN_PERMISO, id_, None, CONTEXTO)
    assert estado(motores, id_)["Estado"] == "Pendiente"
    assert valores_minimo(motores) == []


def test_minimo_de_agencia_aprobacion_independiente_aplica_y_audita(motores, caso):
    servicio, _ = caso
    id_ = pedir_minimo(servicio, "3000.00", "001")
    assert servicio.aprobar(APROBADOR, id_, None, CONTEXTO)["estado"] == "Ejecutada"
    assert [(a.strip(), v) for a, v, _ in valores_minimo(motores)] == [
        ("001", "3000.00")
    ]
    entregar(motores["cooperativa"], motores["seguridad"])
    entregar(motores["seguridad"], motores["seguridad"])
    detalle = eventos(motores, "EventoDetalle", idSolicitud=id_)
    assert any(CREADOR.sujeto in e for e in detalle)
    assert any(APROBADOR.sujeto in e for e in detalle)


def test_minimo_sobre_un_maximo_rebajado_despues_no_se_aplica(motores, caso):
    servicio, id_caja = caso
    id_ = pedir_minimo(servicio, "3500.00")
    # Máximo rebajado mientras la solicitud del mínimo esperaba.
    id_max = pedir_maximo(servicio, id_caja, "3000.00")
    servicio.aprobar(APROBADOR, id_max, None, CONTEXTO)
    assert limite(motores, id_caja) == Decimal("3000.00")
    with pytest.raises(HTTPException) as e:
        servicio.aprobar(APROBADOR, id_, None, CONTEXTO)
    assert "MINIMO_SUPERA_LIMITE_CAJA" in str(e.value.detail)
    assert valores_minimo(motores) == []
    fallo = estado(motores, id_)
    assert (fallo["Estado"], fallo["CodigoError"]) == (
        "Fallida",
        "MINIMO_SUPERA_LIMITE_CAJA",
    )


def test_minimo_incompatible_se_rechaza_al_solicitar(motores, caso):
    servicio, _ = caso
    with pytest.raises(HTTPException) as e:
        pedir_minimo(servicio, "5000.00")
    assert e.value.status_code == 422
    assert "MINIMO_SUPERA_LIMITE_CAJA" in str(e.value.detail)
    assert valores_minimo(motores) == []


def _ejecutar(
    motores, script: Path, contexto: bool = True, base: str = "cooperativa"
) -> None:
    with motores[base].connect() as c:
        actual = c.exec_driver_sql("SELECT DB_NAME()").scalar_one()
        c.exec_driver_sql(
            "EXEC sys.sp_set_session_context @key=N'migration_database', @value=?",
            (actual if contexto else None,),
        )
        c.exec_driver_sql(script.read_text(encoding="utf-8"))
        c.commit()


def _clave(motores) -> int:
    with motores["cooperativa"].connect() as c:
        return c.execute(
            text("SELECT COUNT(*) FROM Parametros.Parametro WHERE Clave=:clave"),
            {"clave": minimo_apertura.CLAVE},
        ).scalar_one()


def test_migracion_up_down_up_y_reversion_protegida(motores, caso):
    servicio, _ = caso
    abajo = MIGRACION.with_name(MIGRACION.name.replace(".up.", ".down."))
    _ejecutar(motores, abajo)
    _ejecutar(motores, abajo)
    assert _clave(motores) == 0
    _ejecutar(motores, MIGRACION)
    _ejecutar(motores, MIGRACION)
    assert _clave(motores) == 1
    with pytest.raises(DBAPIError, match="57740"):
        _ejecutar(motores, MIGRACION, contexto=False)
    with pytest.raises(DBAPIError, match="57741"):
        _ejecutar(motores, abajo, contexto=False)
    servicio.aprobar(APROBADOR, pedir_minimo(servicio, "3000.00"), None, CONTEXTO)
    with pytest.raises(DBAPIError, match="57742"):
        _ejecutar(motores, abajo)
    assert _clave(motores) == 1 and len(valores_minimo(motores)) == 1


def _tipo_evento(motores) -> int:
    with motores["seguridad"].connect() as c:
        return c.execute(
            text(
                "SELECT COUNT(*) FROM Auditoria.TipoEvento WHERE CodigoEvento="
                "'CAJ_LIMITE_EFECTIVO_ACTUALIZADO' AND Modulo='caja' AND Severidad='Sensible'"
            )
        ).scalar_one()


def test_migracion_evento_up_down_up(motores):
    abajo = EVENTO.with_name(EVENTO.name.replace(".up.", ".down."))
    assert _tipo_evento(motores) == 1
    with motores["seguridad"].connect() as c:
        usado = c.execute(
            text(
                "SELECT COUNT(*) FROM Auditoria.Auditoria "
                "WHERE CodigoEvento='CAJ_LIMITE_EFECTIVO_ACTUALIZADO'"
            )
        ).scalar_one()
    _ejecutar(motores, abajo, base="seguridad")
    # Con eventos ya registrados el tipo se conserva; sin ellos se retira.
    assert _tipo_evento(motores) == (1 if usado else 0)
    _ejecutar(motores, EVENTO, base="seguridad")
    _ejecutar(motores, EVENTO, base="seguridad")
    assert _tipo_evento(motores) == 1
    with pytest.raises(DBAPIError, match="57743"):
        _ejecutar(motores, EVENTO, contexto=False, base="seguridad")
