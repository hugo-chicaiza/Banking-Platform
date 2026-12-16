"""Alta inicial E4-03 y aprobación E0-08 en copias desechables locales."""

import os
from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import cast

import pytest
from fastapi import HTTPException

from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.registro import Objetivo
from app.modules.aprobaciones.servicio import Servicio
from app.modules.contabilidad import plantillas
from app.modules.contabilidad import service as contabilidad
from tests.copias_sql import conexion_migracion, copia_desechable, ejecutar_lote, motor

pytestmark = pytest.mark.skipif(
    os.getenv("E716_SQL_LOCAL") != "1", reason="Requiere copias E7 locales"
)
MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations"
CODIGO = "CUENTAS_RETENCION_PAGO"


def test_alta_judicial_requiere_permiso_explicito_y_segunda_identidad(monkeypatch):
    copia = contextmanager(copia_desechable)
    with ExitStack() as pila:
        coop_base = pila.enter_context(
            copia("CooperativaDB_E7_Actual_Lab", "CooperativaDB_E403Alta_Lab")
        )
        seg_base = pila.enter_context(
            copia("SeguridadDB_E7_Actual_Lab", "SeguridadDB_E403Alta_Lab")
        )
        for base, ruta in (
            (
                coop_base,
                "cooperativa/202612082000_contabilidad_tipos_asiento_modulo.up.sql",
            ),
            (coop_base, "cooperativa/202612161600_e716_pago_judicial.up.sql"),
            (seg_base, "seguridad/202611191500_plantillas_aprobacion.up.sql"),
            (seg_base, "seguridad/202611291500_contabilidad_plantillas_roles.up.sql"),
        ):
            with closing(conexion_migracion(base)) as conn:
                ejecutar_lote(
                    conn, (MIGRACIONES / ruta).read_text(encoding="utf-8-sig")
                )

        coop, seg = motor(coop_base), motor(seg_base)
        pila.callback(coop.dispose)
        pila.callback(seg.dispose)
        with coop.begin() as conn:
            conn.exec_driver_sql("""
                INSERT Contabilidad.RolCuentaProducto (CodigoRol,Nombre)
                SELECT v.CodigoRol,v.CodigoRol FROM (VALUES ('RESTRINGIDO'),('CAPITAL')) v(CodigoRol)
                WHERE NOT EXISTS (
                    SELECT 1 FROM Contabilidad.RolCuentaProducto r WHERE r.CodigoRol=v.CodigoRol
                );
            """)
        hoy = date(2026, 12, 16)
        desde = hoy + timedelta(days=1)
        monkeypatch.setattr(
            contabilidad, "obtener_fecha_contable_actual", lambda _: {"fecha": hoy}
        )
        con_permiso = frozenset({"con-plantilla-editar", "con-plantilla-aprobar"})
        creador = Actor(
            "fixture-contador",
            "org_e403",
            "Contador QA",
            7,
            ("CONTADOR",),
            con_permiso,
            (),
        )
        admin = Actor(
            "fixture-admin", "org_e403", "Admin QA", 9, ("ADMIN",), frozenset(), ()
        )
        aprobador = replace(admin, permisos=frozenset({"con-plantilla-aprobar"}))
        cola = Servicio(
            seg,
            coop,
            registro_inicial(),
            lambda sujeto, _: creador if sujeto == creador.sujeto else aprobador,
        )
        contexto = ContextoAuditoria("fixture", "127.0.0.1", "e403", "SQL_LOCAL")

        with coop.connect() as conn:
            tipo, concepto = conn.exec_driver_sql("""
                SELECT t.IdTipoAsiento,c.IdConceptoContable
                FROM Contabilidad.TiposAsiento t CROSS JOIN Contabilidad.ConceptoContable c
                WHERE t.Codigo='CUENTAS_RETENCION_PAGO' AND c.CodigoConcepto=t.Codigo
            """).one()
            conn.rollback()
            debe = plantillas.Linea(
                lado="DEBITO", origen="PRODUCTO", base="PRINCIPAL", rol="RESTRINGIDO"
            )
            haber = plantillas.Linea(
                lado="CREDITO", origen="CONTRAPRODUCTO", base="PRINCIPAL", rol="CAPITAL"
            )
            datos = plantillas.Version(
                codigoPlantilla=CODIGO,
                idConceptoContable=concepto,
                soloPrimeraVersion=True,
                nombre="Pago judicial de ensayo",
                vigenciaDesde=desde,
                lineas=[debe, haber],
            )
            with pytest.raises(HTTPException) as matriz:
                plantillas.crear(
                    conn,
                    tipo,
                    datos.model_copy(update={"lineas": [debe, haber, debe, haber]}),
                    7,
                )
            detalle_matriz = cast(object, matriz.value.detail)
            assert isinstance(detalle_matriz, dict)
            assert detalle_matriz["code"] == "MATRIZ_PAGO_JUDICIAL_INVALIDA"
            id_ = plantillas.crear(conn, tipo, datos, 7)["idPlantillaAsiento"]
            with pytest.raises(HTTPException) as existente:
                plantillas.crear(conn, tipo, datos, 7)
            detalle_existente = cast(object, existente.value.detail)
            assert isinstance(detalle_existente, dict)
            assert detalle_existente["code"] == "FAMILIA_EXISTENTE"

        solicitud = cola.solicitar(
            creador,
            "CON-PLANTILLA",
            Objetivo("PlantillaAsiento", str(id_), None),
            {"creador": 7},
            hoy,
            contexto,
        )
        for actor in (creador, admin):
            with pytest.raises(HTTPException) as denegada:
                cola.aprobar(actor, solicitud, None, contexto)
            assert denegada.value.status_code == 403
        assert (
            cola.aprobar(aprobador, solicitud, None, contexto)["estado"] == "Ejecutada"
        )

        with coop.connect() as conn:
            assert plantillas.repository.obtener_plantilla(conn, CODIGO, hoy) is None
            vigente = plantillas.repository.obtener_plantilla(conn, CODIGO, desde)
            assert vigente and vigente["IdPlantillaAsiento"] == id_
            lineas = plantillas.repository.obtener_lineas_plantilla(conn, id_)
            assert [
                (
                    l["TipoMovimiento"],
                    l["OrigenCuenta"],
                    l["CodigoRol"],
                    l["ComponenteImporte"],
                    l["IdCuentaContable"],
                )
                for l in lineas
            ] == [
                ("DEBITO", "PRODUCTO", "RESTRINGIDO", "PRINCIPAL", None),
                ("CREDITO", "CONTRAPRODUCTO", "CAPITAL", "PRINCIPAL", None),
            ]
