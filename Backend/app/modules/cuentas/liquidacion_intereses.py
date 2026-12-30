"""Liquidación previa al cierre, con aprobación por un segundo usuario."""

from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection

from app.core.api.errors import problema
from app.core.database.db import get_engine
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.contabilidad import repository as contabilidad
from app.modules.contabilidad.service import (
    fijar_fecha_contable_actual,
    obtener_fecha_contable_actual,
)
from app.modules.cuentas import cierre, intereses
from app.modules.cuentas import intereses_pago as pago
from app.modules.cuentas import intereses_repository as repo

CODIGO = "CTA-LIQ-INTERES"


def _liquidacion(
    conn: Connection, objetivo: Objetivo, *, excluir: int | None = None
) -> tuple[date, dict[int, Decimal]]:
    cuenta = int(objetivo.id)
    agencia = cierre._agencia(objetivo)
    lista = cierre.lista_cierre(
        conn,
        cuenta,
        agencia,
        seguridad=get_engine("seguridad"),
        excluir_solicitud=excluir,
    )
    if not lista.puede_liquidar_intereses:
        raise problema(
            409,
            "LIQUIDACION_INTERESES_NO_DISPONIBLE",
            "La cuenta debe tener el interés al día y cumplir los demás requisitos de cierre.",
            bloqueos=cierre._impedimentos(lista),
        )
    resumen = intereses.resumen(conn, cuenta, agencia, incluir_periodos=False)
    corte = resumen.procesado_hasta
    if corte is None:
        raise problema(
            409, "LIQUIDACION_INTERESES_NO_DISPONIBLE", "Aún no hay devengo procesado."
        )
    pasivos = {
        f.IdPasivo: f.Contabilizado
        for f in repo.pendientes(conn, corte, cuenta)
        if f.Contabilizado > 0
    }
    if not pasivos or sum(pasivos.values()) != resumen.pendiente:
        raise problema(
            409,
            "INTERES_NO_CONCILIADO",
            "El interés pendiente no coincide con sus auxiliares.",
        )
    return corte, pasivos


def _datos_aprobados(
    corte: date, pasivos: dict[int, Decimal], retencion: Decimal
) -> dict[str, str]:
    bruto = sum(pasivos.values(), Decimal(0))
    return {
        "fechaCorte": corte.isoformat(),
        "bruto": f"{bruto:.2f}",
        "retencion": f"{retencion:.2f}",
        "neto": f"{bruto - retencion:.2f}",
    }


class LiquidacionIntereses:
    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        return cierre._version(
            cierre._cuenta(conn, int(objetivo.id), cierre._agencia(objetivo))
        )

    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        datos = cierre.SolicitarCierre.model_validate(contenido)
        corte, pasivos = _liquidacion(conn, objetivo)
        fecha = obtener_fecha_contable_actual(conn)["fecha"]
        retencion = pago.retencion_para(
            conn, fecha, cierre._agencia(objetivo), sum(pasivos.values(), Decimal(0))
        )
        calculo = _datos_aprobados(corte, pasivos, retencion)
        return Plan(
            {**datos.model_dump(), **calculo},
            {"estado": "Pendiente"},
            {"estado": "Capitalizado", **calculo},
            self.version(conn, objetivo),
        )

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        actor = cierre.aprobador(objetivo, id_solicitud, CODIGO)
        contabilidad.bloquear_contabilizacion(conn)
        cuenta_id = int(objetivo.id)
        agencia = cierre._agencia(objetivo)
        cierre._cuenta(conn, cuenta_id, agencia, bloquear=True)
        corte, pasivos = _liquidacion(conn, objetivo, excluir=id_solicitud)
        fecha = fijar_fecha_contable_actual(conn)
        retencion = pago.retencion_para(
            conn, fecha["fecha"], agencia, sum(pasivos.values(), Decimal(0))
        )
        calculo = _datos_aprobados(corte, pasivos, retencion)
        corte_solicitado = contenido.get("fechaCorte")
        if (
            not isinstance(corte_solicitado, str)
            or corte_solicitado > calculo["fechaCorte"]
            or any(
                contenido.get(campo) != calculo[campo]
                for campo in ("bruto", "retencion", "neto")
            )
        ):
            raise problema(
                409,
                "SOLICITUD_DESACTUALIZADA",
                "Cambió el cálculo de intereses; solicite una nueva liquidación.",
            )
        cuenta = repo.cuenta(conn, cuenta_id, agencia)
        if cuenta is None:
            raise problema(
                404, "CUENTA_NO_ENCONTRADA", "La cuenta no existe en la agencia."
            )
        pago.capitalizar(
            conn,
            cuenta,
            corte,
            fecha["fecha"],
            fecha["id_fecha_contable"],
            actor,
            None,
            pasivos,
            retencion_aprobada=retencion,
        )


OPERACION = Operacion(
    CODIGO,
    cierre.TIPO,
    "cooperativa",
    cierre.ROLES,
    cierre.PERMISO_APROBACION,
    LiquidacionIntereses(),
    tabla_auditada="Cuentas.InteresCapitalizacion",
    solicitud_directa=False,
    codigos_excluyentes=frozenset({cierre.CODIGO}),
)
