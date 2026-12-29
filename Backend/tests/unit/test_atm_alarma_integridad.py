"""Alarma de integridad en arqueo de ATM y reingreso vía E0-08."""
# pyright: reportArgumentType=false, reportCallIssue=false, reportIndexIssue=false, reportOptionalSubscript=false

import json
import re
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.core.database.db import cooperativa
from app.core.migraciones.archivos import descubrir
from app.core.security.permisos import PERMISOS, permisos_de
from app.main import app
from app.modules.aprobaciones import identidad as apr_identidad
from app.modules.aprobaciones import repositorio as apr_repo
from app.modules.aprobaciones import router as apr_router
from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.registro import Objetivo
from app.modules.aprobaciones.servicio import Servicio
from app.modules.atm import cuadres
from tests.sesion import simular_sesion, usuario_con_roles

AHORA = datetime(2026, 12, 18, 10, 0)
HOY = date(2026, 12, 18)


def _fila_cuadre(**overrides):
    base = {
        "IdCuadreATM": 55,
        "IdATM": 10,
        "FechaContable": HOY,
        "SaldoInicial": Decimal("1000.00"),
        "TotalDepositos": Decimal("500.00"),
        "TotalRetiros": Decimal("300.00"),
        "SaldoFinalTeorico": Decimal("1200.00"),
        "SaldoFinalFisico": None,
        "Diferencia": None,
        "ConteoMaquina": None,
        "EstadoCuadre": "PENDIENTE_ARQUEO",
        "AlarmaIntegridad": False,
        "SaldoGavetasArqueo": None,
        "SaldoFisicoDeclarado": None,
        "Observaciones": None,
        "IdUsuarioResponsable": 10,
        "IdAutorizadoPor": None,
        "FechaHoraCuadre": AHORA,
        "ResolucionCierre": None,
        "IdCerradoPor": None,
        "FechaHoraCierre": None,
        "IdAgencia": "001",
        "IdFechaContable": 9,
    }
    return {**base, **overrides}


class _Resultado:
    def __init__(self, *, rowcount=1, scalar=None, mapping=None):
        self.rowcount = rowcount
        self._scalar = scalar
        self._mapping = mapping

    def scalar_one_or_none(self):
        return self._scalar

    def all(self):
        return []

    def scalar_one(self):
        return self._scalar

    def scalar(self):
        return self._scalar

    def mappings(self):
        m = MagicMock()
        m.one_or_none.return_value = self._mapping
        m.first.return_value = self._mapping
        m.all.return_value = [] if self._mapping is None else [self._mapping]
        m.__iter__.return_value = iter([] if self._mapping is None else [self._mapping])
        return m


class _TablaEnMemoria:
    """Simula CooperativaDB + SeguridadDB para el flujo completo de alarma y reingreso."""

    def __init__(self, *, saldo_gavetas=Decimal("1250.00")):
        self.fila = _fila_cuadre()
        self.saldo_gavetas = saldo_gavetas
        self.eventos_pendientes_coop: list[tuple[str, dict]] = []
        self.eventos_pendientes_seg: list[tuple[str, dict]] = []
        self.comprobantes: dict[tuple[str, int], bytes] = {}
        self.solicitudes: dict[int, dict] = {}
        self.eventos_solicitud: list[tuple] = []
        self.asientos: list[tuple] = []
        self.siguiente_solicitud = 100
        self.transaccion_abierta_coop = False
        self.commit_coop_count = 0

    def motor_coop(self):
        tabla = self

        class _Conn:
            def in_transaction(self):
                return tabla.transaccion_abierta_coop

            @contextmanager
            def begin(self):
                tabla.transaccion_abierta_coop = True
                snapshot = dict(tabla.fila)
                try:
                    yield self
                except BaseException:
                    tabla.fila = snapshot
                    tabla.transaccion_abierta_coop = False
                    raise
                else:
                    tabla.commit_coop_count += 1
                    tabla.transaccion_abierta_coop = False

            def execute(self, stmt, params=None):
                sql = " ".join(str(stmt).split())
                p = params or {}
                if "FROM ATM.Gaveta" in sql:
                    return _Resultado(scalar=tabla.saldo_gavetas)
                if "SELECT COUNT(*) FROM ATM.CuadreATM c" in sql:
                    return _Resultado(scalar=1)
                if "FROM ATM.CuadreATM c" in sql and (
                    "WHERE c.IdCuadreATM = :id" in sql or "OFFSET :desde_fila" in sql
                ):
                    m = (
                        dict(tabla.fila)
                        if (
                            "WHERE c.IdCuadreATM = :id" not in sql
                            or tabla.fila["IdCuadreATM"] == p["id"]
                        )
                        else None
                    )
                    return _Resultado(mapping=m)
                if "SET EstadoCuadre = 'ALERTA_INTEGRIDAD'" in sql:
                    if (
                        tabla.fila["IdCuadreATM"] == p["id"]
                        and tabla.fila["EstadoCuadre"] == "PENDIENTE_ARQUEO"
                    ):
                        tabla.fila.update(
                            {
                                "EstadoCuadre": "ALERTA_INTEGRIDAD",
                                "AlarmaIntegridad": True,
                                "SaldoGavetasArqueo": p["real"],
                                "SaldoFisicoDeclarado": p["declarado"],
                                "SaldoFinalFisico": None,
                                "Diferencia": None,
                                "ConteoMaquina": None,
                                "IdAutorizadoPor": None,
                            }
                        )
                        return _Resultado(rowcount=1)
                    return _Resultado(rowcount=0)
                if "UPDATE ATM.CuadreATM SET SaldoFinalFisico = :fis" in sql:
                    if (
                        tabla.fila["IdCuadreATM"] == p["id"]
                        and tabla.fila["EstadoCuadre"] == "PENDIENTE_ARQUEO"
                    ):
                        tabla.fila.update(
                            {
                                "SaldoFinalFisico": p["fis"],
                                "Diferencia": p["dif"],
                                "ConteoMaquina": p["maq"],
                                "Observaciones": p["obs"],
                                "EstadoCuadre": p["est"],
                                "IdAutorizadoPor": p["actor"],
                            }
                        )
                        return _Resultado(rowcount=1)
                    return _Resultado(rowcount=0)
                if "SET EstadoCuadre = 'PENDIENTE_ARQUEO', AlarmaIntegridad = 0" in sql:
                    if (
                        tabla.fila["IdCuadreATM"] == p["id"]
                        and tabla.fila["EstadoCuadre"] == "ALERTA_INTEGRIDAD"
                        and tabla.fila["AlarmaIntegridad"]
                    ):
                        tabla.fila.update(
                            {
                                "EstadoCuadre": "PENDIENTE_ARQUEO",
                                "AlarmaIntegridad": False,
                                "SaldoGavetasArqueo": None,
                                "SaldoFisicoDeclarado": None,
                            }
                        )
                        return _Resultado(rowcount=1)
                    return _Resultado(rowcount=0)
                if "sys.sp_getapplock" in sql:
                    return _Resultado(scalar=0)
                if "FROM Seguridad.AprobacionAplicada" in sql:
                    return _Resultado(
                        scalar=tabla.comprobantes.get((p["org"], p["id"]))
                    )
                if "INSERT Seguridad.AprobacionAplicada" in sql:
                    tabla.comprobantes[(p["org"], p["id"])] = bytes(p["hash"])
                    return _Resultado(rowcount=1)
                if "INSERT Auditoria.EventoPendiente" in sql:
                    tabla.eventos_pendientes_coop.append(
                        (p["codigo"], json.loads(p["contenido"]))
                    )
                    return _Resultado(rowcount=1)
                return _Resultado()

        conn = _Conn()
        engine = SimpleNamespace(
            connect=lambda: contextmanager(lambda: (yield conn))(),
            begin=conn.begin,
            conn=conn,
        )
        return engine, conn

    def motor_seg(self, roles_por_sujeto: dict[str, tuple[str, ...]]):
        tabla = self

        class _SegConn:
            def in_transaction(self):
                return True

            @contextmanager
            def begin(self):
                yield self

            def execute(self, stmt, params=None):
                sql = " ".join(str(stmt).split())
                p = params or {}
                if "FROM Seguridad.TransaccionesInterfaz" in sql:
                    return _Resultado(
                        mapping={
                            "CodigoTransaccion": "ATM-CUADRE-REINGRESO",
                            "BaseObjetivo": "cooperativa",
                            "PermisoAprobacion": "atm-aprobar-alerta",
                            "RolesEjecucion": json.dumps(["ADMIN", "SUPERVISOR"]),
                            "Estado": "A",
                        }
                    )
                if "FROM Seguridad.SolicitudAprobacion" in sql and "EnCurso=1" in sql:
                    en_curso = next(
                        (
                            sid
                            for sid, s in tabla.solicitudes.items()
                            if s["IdOrganizacion"] == p["org"]
                            and s["CodigoTransaccion"] in p["codigos"]
                            and s["TipoObjetivo"] == p["tipo"]
                            and s["IdObjetivo"] == p["objetivo"]
                            and s["IdAgencia"] == p["agencia"]
                            and s["EnCurso"] == 1
                        ),
                        None,
                    )
                    return _Resultado(scalar=en_curso)
                if "INSERT Seguridad.SolicitudAprobacion" in sql:
                    sid = tabla.siguiente_solicitud
                    tabla.siguiente_solicitud += 1
                    tabla.solicitudes[sid] = {
                        "IdSolicitud": sid,
                        "IdOrganizacion": p["org"],
                        "CodigoTransaccion": p["codigo"],
                        "TipoObjetivo": p["tipo"],
                        "IdObjetivo": p["objetivo"],
                        "IdAgencia": p["agencia"],
                        "Contenido": p["contenido"],
                        "HashContenido": p["hash"],
                        "Antes": p["antes"],
                        "Despues": p["despues"],
                        "VersionObjetivo": p["version"],
                        "SolicitadoPor": p["actor"],
                        "NombreSolicitante": p["nombre"],
                        "IdInternoSolicitante": p["interno"],
                        "ResueltoPor": None,
                        "NombreResolutor": None,
                        "IdInternoResolutor": None,
                        "Comentario": None,
                        "Estado": "Pendiente",
                        "EnCurso": 1,
                    }
                    return _Resultado(scalar=sid)
                if "UPDATE Seguridad.SolicitudAprobacion SET Estado='Aprobada'" in sql:
                    s = tabla.solicitudes[p["id"]]
                    if s["Estado"] == "Pendiente":
                        s.update(
                            {
                                "Estado": "Aprobada",
                                "ResueltoPor": p["actor"],
                                "NombreResolutor": p["nombre"],
                                "IdInternoResolutor": p["interno"],
                                "Comentario": p["comentario"],
                            }
                        )
                    return _Resultado(rowcount=1)
                if "UPDATE Seguridad.SolicitudAprobacion SET Estado='Ejecutada'" in sql:
                    s = tabla.solicitudes[p["id"]]
                    if s["Estado"] == "Aprobada":
                        s.update({"Estado": "Ejecutada", "EnCurso": 0})
                    return _Resultado(rowcount=1)
                if "INSERT Auditoria.EventoPendiente" in sql:
                    tabla.eventos_pendientes_seg.append(
                        (p["codigo"], json.loads(p["contenido"]))
                    )
                    return _Resultado(rowcount=1)
                return _Resultado()

        conn = _SegConn()

        @contextmanager
        def _ctx():
            yield conn

        return SimpleNamespace(connect=_ctx, begin=_ctx, conn=conn)


@pytest.fixture
def entorno(monkeypatch):
    tabla = _TablaEnMemoria(saldo_gavetas=Decimal("1250.00"))
    coop_engine, coop_conn = tabla.motor_coop()
    actores = {
        "user_abrir": Actor(
            "user_abrir",
            "org_1",
            "Creador",
            10,
            ("SUPERVISOR",),
            frozenset({"atm-operar"}),
            ("001",),
        ),
        "user_operador": Actor(
            "user_operador",
            "org_1",
            "Operador",
            20,
            ("SUPERVISOR",),
            frozenset({"atm-operar", "atm-aprobar-alerta"}),
            ("001",),
        ),
        "user_supervisor": Actor(
            "user_supervisor",
            "org_1",
            "Supervisor",
            30,
            ("SUPERVISOR",),
            frozenset({"atm-operar", "atm-aprobar-alerta"}),
            ("001",),
        ),
        "user_admin": Actor(
            "user_admin",
            "org_1",
            "Admin",
            40,
            ("ADMIN",),
            frozenset({"atm-operar", "atm-aprobar-alerta"}),
            (),
        ),
        "user_cajero": Actor(
            "user_cajero",
            "org_1",
            "Cajero",
            50,
            ("CAJERO",),
            frozenset(permisos_de(("CAJERO",))),
            ("001",),
        ),
    }
    seg_engine = tabla.motor_seg({k: v.roles for k, v in actores.items()})

    monkeypatch.setattr(cuadres, "exigir_agencia_autorizada", lambda u, a: a)
    monkeypatch.setattr(cuadres.nucleo, "reloj", lambda c: AHORA)
    monkeypatch.setattr(
        cuadres,
        "generar_asiento",
        lambda c, op: tabla.asientos.append((op.codigo_plantilla, op.importes)) or 88,
    )
    monkeypatch.setattr(
        apr_repo, "obtener", lambda conn, id_, org, lock=False: tabla.solicitudes[id_]
    )
    monkeypatch.setattr(
        apr_repo, "evento", lambda *a, **k: tabla.eventos_solicitud.append(a)
    )
    servicio = Servicio(
        seg_engine,
        coop_engine,
        registro_inicial(),
        resolver=lambda sujeto, org: actores[sujeto],
    )
    return SimpleNamespace(
        tabla=tabla,
        coop_conn=coop_conn,
        actores=actores,
        servicio=servicio,
    )


def _arqueo(fisico: str, obs: str | None = None) -> cuadres.CuadreATMArqueo:
    return cuadres.CuadreATMArqueo.model_validate(
        {"saldoFinalFisico": Decimal(fisico), "observaciones": obs}
    )


def test_arqueo_coincidente_con_gavetas_conserva_flujo_normal(entorno):
    # Gavetas reales = 1200.00 coincide con conteo fisico 1200.00 y teorico 1200.00 -> CUADRADO
    entorno.tabla.saldo_gavetas = Decimal("1200.00")
    usuario = usuario_con_roles("SUPERVISOR")

    resultado = cuadres.arquear(
        entorno.coop_conn,
        usuario,
        20,
        55,
        _arqueo("1200.00"),
        "127.0.0.1",
    )

    assert resultado.estado_cuadre == "CUADRADO"
    assert resultado.alarma_integridad is False
    assert resultado.saldo_gavetas_arqueo is None
    assert resultado.saldo_fisico_declarado is None
    assert entorno.tabla.asientos == []


def test_arqueo_discrepante_con_gavetas_dispara_alerta_sin_exponer_montos(entorno):
    # Trampa: teorico es 1200.00, pero las gavetas realmente tienen 1250.00.
    # El operador declara 1200.00 intentando que "cuadre" con el teorico -> ALERTA_INTEGRIDAD.
    usuario = usuario_con_roles("SUPERVISOR")

    with pytest.raises(HTTPException) as exc:
        cuadres.arquear(
            entorno.coop_conn,
            usuario,
            20,
            55,
            _arqueo("1200.00"),
            "127.0.0.1",
        )

    assert exc.value.status_code == 409
    assert exc.value.detail["code"] == "ALERTA_INTEGRIDAD_ATM"
    # La respuesta al operador NUNCA debe contener números ni montos
    texto_error = json.dumps(exc.value.detail, ensure_ascii=False)
    assert not re.search(r"\d", texto_error), f"El error filtró números: {texto_error}"

    # Se persistió en BD (hizo commit antes del 409) y no generó asiento
    assert entorno.tabla.commit_coop_count == 1
    assert entorno.tabla.fila["EstadoCuadre"] == "ALERTA_INTEGRIDAD"
    assert entorno.tabla.fila["AlarmaIntegridad"] is True
    assert entorno.tabla.fila["SaldoGavetasArqueo"] == Decimal("1250.00")
    assert entorno.tabla.fila["SaldoFisicoDeclarado"] == Decimal("1200.00")
    assert entorno.tabla.fila["SaldoFinalFisico"] is None
    assert entorno.tabla.fila["Diferencia"] is None
    assert entorno.tabla.fila["ConteoMaquina"] is None
    assert entorno.tabla.fila["IdAutorizadoPor"] is None
    assert entorno.tabla.asientos == []

    # Auditoría en EventoPendiente sin montos
    codigo, payload = entorno.tabla.eventos_pendientes_coop[-1]
    assert codigo == "ATM_CUADRE"
    assert "1250" not in json.dumps(payload)
    assert "1200" not in json.dumps(payload)
    assert "50" not in json.dumps(payload)
    assert payload["cambios"] == {
        "estado": "ALERTA_INTEGRIDAD",
        "alarmaIntegridad": True,
    }

    # No se puede volver a arquear mientras está en ALERTA_INTEGRIDAD
    with pytest.raises(HTTPException) as exc2:
        cuadres.arquear(
            entorno.coop_conn,
            usuario,
            20,
            55,
            _arqueo("1250.00"),
            "127.0.0.1",
        )
    assert exc2.value.status_code == 409
    assert exc2.value.detail["code"] == "CUADRE_EN_ALERTA_INTEGRIDAD"


def test_visibilidad_por_rol_oculta_montos_en_cuadreatm_y_permite_endpoint_a_admin_y_supervisor(
    entorno, monkeypatch
):
    # Disparar alarma
    with pytest.raises(HTTPException):
        cuadres.arquear(
            entorno.coop_conn,
            usuario_con_roles("SUPERVISOR"),
            20,
            55,
            _arqueo("1200.00"),
            "127.0.0.1",
        )

    modelo_completo = cuadres._modelo(entorno.tabla.fila)
    assert modelo_completo.saldo_gavetas_arqueo == Decimal("1250.00")
    assert modelo_completo.saldo_fisico_declarado == Decimal("1200.00")

    # Fuera de ADMIN/SUPERVISOR (CONTADOR, AUDITOR, CAJERO): nunca viajan los montos en CuadreATM
    for rol in ("CONTADOR", "AUDITOR", "CAJERO"):
        oculto = cuadres.aplicar_visibilidad(modelo_completo, usuario_con_roles(rol))
        assert oculto.estado_cuadre == "ALERTA_INTEGRIDAD"
        assert oculto.alarma_integridad is True
        assert oculto.saldo_gavetas_arqueo is None
        assert oculto.saldo_fisico_declarado is None

    # En ADMIN y SUPERVISOR sí viajan
    for rol in ("ADMIN", "SUPERVISOR"):
        visible = cuadres.aplicar_visibilidad(modelo_completo, usuario_con_roles(rol))
        assert visible.saldo_gavetas_arqueo == Decimal("1250.00")
        assert visible.saldo_fisico_declarado == Decimal("1200.00")

    # Endpoint GET /api/v1/atm/cuadres/{idCuadreATM}/alerta-integridad
    monkeypatch.setattr(
        cuadres, "_leer", lambda c, i, bloquear=False: entorno.tabla.fila
    )
    app.dependency_overrides[cooperativa] = lambda: entorno.coop_conn
    client = TestClient(app)
    try:
        for rol_denegado in ("CONTADOR", "AUDITOR", "CAJERO"):
            simular_sesion(app, usuario_con_roles(rol_denegado))
            r = client.get("/api/v1/atm/cuadres/55/alerta-integridad")
            assert r.status_code == 403
            assert r.json()["code"] == "SIN_PERMISO"

        for rol_consulta_sin_alarma in ("CONTADOR", "AUDITOR"):
            simular_sesion(app, usuario_con_roles(rol_consulta_sin_alarma))
            r_list = client.get("/api/v1/atm/cuadres")
            assert r_list.status_code == 200
            item = r_list.json()["items"][0]
            assert item["estadoCuadre"] == "ALERTA_INTEGRIDAD"
            assert item["saldoGavetasArqueo"] is None
            assert item["saldoFisicoDeclarado"] is None

        for rol_autorizado in ("ADMIN", "SUPERVISOR"):
            simular_sesion(app, usuario_con_roles(rol_autorizado))
            r_list = client.get("/api/v1/atm/cuadres")
            assert r_list.status_code == 200
            item = r_list.json()["items"][0]
            assert item["saldoGavetasArqueo"] == 1250.0
            assert item["saldoFisicoDeclarado"] == 1200.0

            r = client.get("/api/v1/atm/cuadres/55/alerta-integridad")
            assert r.status_code == 200
            body = r.json()
            assert body["idCuadreATM"] == 55
            assert body["estadoCuadre"] == "ALERTA_INTEGRIDAD"
            assert body["alarmaIntegridad"] is True
            assert Decimal(body["saldoGavetasArqueo"]) == Decimal("1250.00")
            assert Decimal(body["saldoFisicoDeclarado"]) == Decimal("1200.00")
            assert Decimal(body["diferenciaIntegridad"]) == Decimal("-50.00")
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("rol_aprobador", ["SUPERVISOR", "ADMIN"])
def test_reingreso_end_to_end_doble_custodia_y_nuevo_arqueo(entorno, rol_aprobador):
    # 1. Operador (20) intenta arquear 1200 cuando gavetas tienen 1250 -> ALERTA_INTEGRIDAD
    with pytest.raises(HTTPException) as exc:
        cuadres.arquear(
            entorno.coop_conn,
            usuario_con_roles("SUPERVISOR"),
            20,
            55,
            _arqueo("1200.00"),
            "127.0.0.1",
        )
    assert exc.value.detail["code"] == "ALERTA_INTEGRIDAD_ATM"

    ctx = ContextoAuditoria("ses_1", "127.0.0.1", "trace_1", agencia_actor="001")
    operador = entorno.actores["user_operador"]
    cajero = entorno.actores["user_cajero"]

    # CAJERO no puede solicitar reingreso de cuadre ATM (solo roles con atm-operar)
    with pytest.raises(HTTPException) as exc_cajero:
        entorno.servicio.solicitar(
            cajero,
            cuadres.CODIGO_REINGRESO,
            Objetivo(cuadres.TIPO_OBJETIVO_CUADRE, "55", "001"),
            {"motivo": "Reconteo fisico"},
            HOY,
            ctx,
        )
    assert exc_cajero.value.status_code == 403

    # 2. Operador solicita el reingreso
    id_solicitud = entorno.servicio.solicitar(
        operador,
        cuadres.CODIGO_REINGRESO,
        Objetivo(cuadres.TIPO_OBJETIVO_CUADRE, "55", "001"),
        {"motivo": "Error de digitacion en conteo"},
        HOY,
        ctx,
    )
    sol = entorno.tabla.solicitudes[id_solicitud]
    assert sol["CodigoTransaccion"] == "ATM-CUADRE-REINGRESO"
    # Ningún monto de la alarma se congela en la solicitud de aprobación
    assert "1250" not in sol["Contenido"] + sol["Antes"] + sol["Despues"]
    assert "1200" not in sol["Contenido"] + sol["Antes"] + sol["Despues"]

    # 3. El mismo solicitante NO puede aprobar su propia solicitud
    with pytest.raises(HTTPException) as exc_propio:
        entorno.servicio.aprobar(operador, id_solicitud, "Autoaprobacion", ctx)
    assert exc_propio.value.status_code == 403
    assert exc_propio.value.detail["code"] == "APROBADOR_ES_SOLICITANTE"

    # Un CAJERO tampoco puede aprobar
    with pytest.raises(HTTPException) as exc_caj_apr:
        entorno.servicio.aprobar(cajero, id_solicitud, "Intento sin rol", ctx)
    assert exc_caj_apr.value.status_code == 403
    assert exc_caj_apr.value.detail["code"] == "SIN_PERMISO"

    # 4. Otro SUPERVISOR o un ADMIN aprueba -> vuelve a PENDIENTE_ARQUEO
    aprobador = (
        entorno.actores["user_supervisor"]
        if rol_aprobador == "SUPERVISOR"
        else entorno.actores["user_admin"]
    )
    res = entorno.servicio.aprobar(aprobador, id_solicitud, "Autorizado reconteo", ctx)
    assert res == {"idSolicitud": id_solicitud, "estado": "Ejecutada"}

    assert entorno.tabla.fila["EstadoCuadre"] == "PENDIENTE_ARQUEO"
    assert entorno.tabla.fila["AlarmaIntegridad"] is False
    assert entorno.tabla.fila["SaldoGavetasArqueo"] is None
    assert entorno.tabla.fila["SaldoFisicoDeclarado"] is None

    # Auditoría de ejecución registrada con solicitante y aprobador
    codigo_ev, ev = entorno.tabla.eventos_pendientes_coop[-1]
    assert codigo_ev == "ATM_CUADRE_REINGRESO"
    assert ev["cambios"]["solicitante"] == operador.sujeto
    assert ev["cambios"]["aprobador"] == aprobador.sujeto

    # 5. Ahora el cuadre se puede arquear de nuevo cuando coincide con gavetas reales
    entorno.tabla.saldo_gavetas = Decimal("1250.00")
    arqueado = cuadres.arquear(
        entorno.coop_conn,
        usuario_con_roles("SUPERVISOR"),
        20,
        55,
        _arqueo("1250.00", "Sobrante verificado en gavetas"),
        "127.0.0.1",
    )
    assert arqueado.estado_cuadre == "CON_DIFERENCIA"
    assert arqueado.diferencia == Decimal("50.00")
    assert arqueado.alarma_integridad is False


def test_endpoint_http_solicitar_reingreso(entorno, monkeypatch):
    entorno.tabla.fila = _fila_cuadre(
        EstadoCuadre="ALERTA_INTEGRIDAD",
        AlarmaIntegridad=True,
        SaldoGavetasArqueo=Decimal("1250.00"),
        SaldoFisicoDeclarado=Decimal("1200.00"),
    )
    monkeypatch.setattr(
        cuadres, "_leer", lambda c, i, bloquear=False: entorno.tabla.fila
    )
    monkeypatch.setattr(
        apr_identidad,
        "vigente",
        lambda sujeto, org: entorno.actores["user_operador"],
    )
    app.dependency_overrides[cooperativa] = lambda: entorno.coop_conn
    app.dependency_overrides[apr_router.servicio] = lambda: entorno.servicio
    client = TestClient(app)
    try:
        simular_sesion(
            app,
            replace(usuario_con_roles("SUPERVISOR"), id_organizacion="org_1"),
        )
        r = client.post(
            "/api/v1/atm/cuadres/55/reingreso",
            json={"motivo": "Reconteo solicitado"},
        )
        assert r.status_code == 202
        body = r.json()
        assert body["estado"] == "Pendiente"
        assert body["requiereAprobacion"] is True
        assert body["idSolicitud"] >= 100

        # También admite solicitud sin cuerpo (motivo opcional)
        entorno.tabla.solicitudes.clear()
        r_vacio = client.post("/api/v1/atm/cuadres/55/reingreso")
        assert r_vacio.status_code == 202
        assert r_vacio.json()["estado"] == "Pendiente"
    finally:
        app.dependency_overrides.clear()


def test_permiso_y_migraciones_alarma_integridad():
    assert PERMISOS["atm-aprobar-alerta"] == ("ADMIN", "SUPERVISOR")

    raiz = Path(__file__).resolve().parents[2] / "migrations"
    coop = descubrir(raiz / "cooperativa")
    seg = descubrir(raiz / "seguridad")
    assert any(m.archivo == "202612181320_atm_alarma_integridad.up.sql" for m in coop)
    assert any(m.archivo == "202612181320_atm_alarma_integridad.up.sql" for m in seg)

    sql_coop = (
        raiz / "cooperativa" / "202612181320_atm_alarma_integridad.up.sql"
    ).read_text(encoding="utf-8")
    for token in (
        "AlarmaIntegridad",
        "SaldoGavetasArqueo",
        "SaldoFisicoDeclarado",
        "ALERTA_INTEGRIDAD",
        "CK_CuadreATM_DobleCustodia",
    ):
        assert token in sql_coop

    sql_seg = (
        raiz / "seguridad" / "202612181320_atm_alarma_integridad.up.sql"
    ).read_text(encoding="utf-8")
    for token in (
        "ATM-CUADRE-REINGRESO",
        "atm-aprobar-alerta",
        "ATM_CUADRE_REINGRESO",
        "ATM_CUADRE_ALARMA_INTEGRIDAD",
    ):
        assert token in sql_seg
