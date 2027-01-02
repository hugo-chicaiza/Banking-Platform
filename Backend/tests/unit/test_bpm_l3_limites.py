"""BPM-L3.1. Cola y manejador reales de límites con conexiones simuladas."""

from dataclasses import replace
from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.servicio import Delegacion, Servicio, causa
from app.modules.parametros import limites, service

HOY = date(2027, 1, 2)
CONTEXTO = ContextoAuditoria()
AUTOR = Actor("solicita", "A", None, 10, ("ADMIN",), frozenset(), ())
DECIDE = Actor(
    "decide",
    "A",
    None,
    11,
    ("SUPERVISOR",),
    frozenset({"parametros:aprobar"}),
    ("001",),
)


class Almacen:
    """Solo persiste la solicitud, su comprobante, la auditoría y las escrituras de límites."""

    def __init__(self):
        self.fila = {}
        self.eventos = []
        self.escrituras = []
        self.comprobante = None
        self.identidades = {a.sujeto: a for a in (AUTOR, DECIDE)}
        motor = MagicMock()
        conn = MagicMock()
        motor.connect.return_value.__enter__.return_value = conn
        motor.begin.return_value.__enter__.return_value = conn
        conn.execute.side_effect = self.ejecutar
        self.cola = Servicio(
            motor, motor, registro_inicial(), lambda sujeto, _: self.identidades[sujeto]
        )

    def ejecutar(self, sentencia, p):
        sql = " ".join(str(sentencia).split())
        r = MagicMock()
        if "Seguridad.TransaccionesInterfaz" in sql:
            r.mappings.return_value.first.return_value = {
                "BaseObjetivo": "cooperativa",
                "PermisoAprobacion": "parametros:aprobar",
                "RolesEjecucion": '["ADMIN"]',
            }
        elif "SELECT IdSolicitud FROM Seguridad.SolicitudAprobacion" in sql:
            r.scalar.return_value = None
        elif "INSERT Seguridad.SolicitudAprobacion (" in sql:
            self.fila.update(
                IdSolicitud=7,
                IdOrganizacion=p["org"],
                CodigoTransaccion=p["codigo"],
                TipoObjetivo=p["tipo"],
                IdObjetivo=p["objetivo"],
                IdAgencia=p["agencia"],
                Estado="Pendiente",
                SolicitadoPor=p["actor"],
                IdInternoSolicitante=p["interno"],
                Contenido=p["contenido"],
                HashContenido=p["hash"],
                VersionObjetivo=p["version"],
            )
            r.scalar_one.return_value = 7
        elif "SELECT * FROM Seguridad.SolicitudAprobacion" in sql:
            assert "IdOrganizacion=:org" in sql and p["id"] == self.fila["IdSolicitud"]
            r.mappings.return_value.first.return_value = (
                dict(self.fila) if self.fila["IdOrganizacion"] == p["org"] else None
            )
        elif "UPDATE Seguridad.SolicitudAprobacion" in sql:
            if "SET Estado='Aprobada'" in sql:
                self.fila.update(
                    Estado="Aprobada",
                    ResueltoPor=p["actor"],
                    IdInternoResolutor=p["interno"],
                )
            elif "SET Estado='Ejecutada'" in sql:
                self.fila["Estado"] = "Ejecutada"
            else:
                raise AssertionError(sql)
        elif "sp_getapplock" in sql:
            r.scalar_one.return_value = 0
        elif "SELECT HashContenido" in sql:
            r.scalar.return_value = self.comprobante
        elif "INSERT Seguridad.AprobacionAplicada" in sql:
            self.comprobante = p["hash"]
        elif "INSERT Auditoria.EventoPendiente" in sql:
            self.eventos.append(p["codigo"])
        elif "Transacciones.TipoTransaccion" in sql:
            r.scalar.return_value = 1
        elif "Parametros.LimiteOperacion" in sql:
            self.escrituras.append((sql, p))
        elif "INSERT Seguridad.SolicitudAprobacionEvento" not in sql:
            raise AssertionError(sql)
        return r


@pytest.fixture
def caso(monkeypatch):
    base = Almacen()
    actual = limites.Limite.model_validate(
        {
            "codigo_tipo_transaccion": "Retiro",
            "id_canal": 1,
            "id_agencia": "001",
            "vigencia_desde": date(2026, 12, 1),
            "monto_maximo_operacion": "500",
            "id_limite_operacion": 15,
            "estado": "A",
        }
    )
    monkeypatch.setattr(limites, "listar", lambda *_: [actual])
    monkeypatch.setattr(service, "hoy", lambda: HOY)
    propuesta = limites.Propuesta.model_validate(
        {
            "id_limite": 15,
            "version_fila": limites._version([actual]),
            "datos": {
                "codigo_tipo_transaccion": "Retiro",
                "id_canal": 1,
                "id_agencia": "001",
                "vigencia_desde": "2027-01-03",
                "monto_maximo_operacion": "750",
            },
        }
    )
    assert (
        base.cola.solicitar(
            AUTOR,
            "PAR-EDITAR",
            limites.objetivo_de(propuesta),
            propuesta.model_dump(mode="json"),
            HOY,
            CONTEXTO,
        )
        == 7
    )
    assert base.fila["Estado"] == "Pendiente" and not base.escrituras
    return base


@pytest.mark.parametrize(
    "actor",
    [
        AUTOR,
        replace(DECIDE, sujeto=AUTOR.sujeto),
        replace(DECIDE, id_interno=AUTOR.id_interno),
        replace(AUTOR, roles=("ADMIN", "SUPERVISOR"), permisos=DECIDE.permisos),
    ],
    ids=["admin", "mismo-sujeto", "misma-persona", "dos-roles"],
)
def test_autor_no_decide_y_otro_aplica_una_vez(caso, actor):
    with pytest.raises(HTTPException) as error:
        caso.cola.aprobar(actor, 7, None, CONTEXTO)
    assert error.value.status_code == 403
    assert caso.eventos[-1] == "APR_AUTOAPROBACION_INTENTO"
    assert caso.fila["Estado"] == "Pendiente" and not caso.escrituras
    assert caso.cola.aprobar(DECIDE, 7, None, CONTEXTO)["estado"] == "Ejecutada"
    assert caso.fila["IdInternoSolicitante"] == 10
    assert caso.fila["IdInternoResolutor"] == 11
    assert caso.comprobante == caso.fila["HashContenido"]
    assert caso.eventos.count("PAR_LIMITE_REGISTRADO") == 1
    (_, cierre), (sql, nuevo) = caso.escrituras
    assert cierre == {"id": 15, "hasta": HOY}
    assert "INSERT Parametros.LimiteOperacion" in sql and nuevo["solicitud"] == 7
    assert nuevo["monto_maximo_operacion"] == Decimal(750)
    assert nuevo["vigencia_desde"] == date(2027, 1, 3)
    with pytest.raises(HTTPException) as repetida:
        caso.cola.aprobar(DECIDE, 7, None, CONTEXTO)
    assert repetida.value.status_code == 409 and len(caso.escrituras) == 2


@pytest.mark.parametrize(
    "actor", [replace(DECIDE, organizacion="B"), replace(DECIDE, agencias=("002",))]
)
def test_otra_organizacion_o_agencia_no_decide(caso, actor):
    with pytest.raises(HTTPException) as error:
        caso.cola.aprobar(actor, 7, None, CONTEXTO)
    assert error.value.status_code == 404
    assert caso.fila["Estado"] == "Pendiente" and not caso.escrituras


def test_autor_no_puede_delegar_la_decision(caso, monkeypatch):
    encargo = Delegacion(2, AUTOR, frozenset({30, 31}))
    monkeypatch.setattr(caso.cola, "delegaciones", lambda _: [encargo])
    with pytest.raises(HTTPException) as error:
        caso.cola.aprobar(replace(DECIDE, permisos=frozenset()), 7, None, CONTEXTO)
    assert error.value.status_code == 403
    assert caso.fila["Estado"] == "Pendiente" and not caso.escrituras


@pytest.mark.parametrize("nuevo_id", [DECIDE.id_interno, 99])
def test_cambio_de_vinculo_del_solicitante_impide_decidir(caso, nuevo_id):
    caso.identidades[AUTOR.sujeto] = replace(AUTOR, id_interno=nuevo_id)
    with pytest.raises(HTTPException) as error:
        caso.cola.aprobar(DECIDE, 7, None, CONTEXTO)
    assert error.value.status_code == 409
    assert causa(error.value)[0] == "VINCULO_CAMBIO"
    assert caso.fila["Estado"] == "Pendiente" and not caso.escrituras
