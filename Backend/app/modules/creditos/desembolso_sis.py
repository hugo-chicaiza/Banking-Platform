"""Productor de desembolso sobre el canal SIS institucional."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import override

from fastapi import HTTPException
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.security.auth import Usuario
from app.modules.creditos import desembolso, plan_versionado
from app.modules.creditos.schemas import Simulacion
from app.modules.transacciones import nucleo, sistema
from app.modules.transacciones.dependencias import DatosAsiento

TIPO = "Desembolso_Credito"
PLANTILLA = "CREDITO_DESEMBOLSO_CUENTA"


@dataclass(frozen=True)
class Orden:
    solicitud: int
    agencia: str
    cuenta: int
    subproducto_credito: int
    subproducto_destino: int
    version_aprobada: int
    aprobado: Simulacion
    impuesto: Decimal
    auxiliar_solca: int | None

    @property
    def neto(self) -> Decimal:
        return (
            sum((cuota.capital for cuota in self.aprobado.plan), Decimal(0))
            - self.impuesto
        )


class ContabilidadDesembolso(sistema.DependenciasSistema):
    def __init__(self, canal: int, pais: str, orden: Orden, actor: int) -> None:
        super().__init__(canal, pais, TIPO)
        self.orden = orden
        self.actor = actor
        self.instante: datetime | None = None
        self.plan: Simulacion | None = None

    @override
    def cargar(self, conn: Connection) -> None:
        super().cargar(conn)
        if self.evento != PLANTILLA:
            raise problema(
                409, "PLANTILLA_NO_DEFINIDA", "Falta la plantilla de desembolso."
            )

    @override
    def contabilizar(self, conn: Connection, datos: DatosAsiento) -> int:
        if self.plan is None or self.instante is None or datos.monto != self.orden.neto:
            raise RuntimeError("Falta el contexto contable del desembolso.")
        return desembolso.contabilizar_desembolso(
            conn,
            id_transaccion=datos.id_transaccion,
            actor=self.actor,
            agencia=self.orden.agencia,
            id_fecha_contable=datos.id_fecha_contable,
            instante=self.instante,
            subproducto_credito=self.orden.subproducto_credito,
            subproducto_destino=self.orden.subproducto_destino,
            cuenta_solca=self.orden.auxiliar_solca,
            impuesto=self.orden.impuesto,
            plan=self.plan,
        )


class AdaptadorDesembolso(sistema.AdaptadorSistema):
    def __init__(self, deps: ContabilidadDesembolso) -> None:
        super().__init__(deps, "desembolso-credito", deps.orden.cuenta, deps.orden.neto)
        self.credito = deps

    @override
    def bloquear_contexto(
        self, conn: Connection, peticion: nucleo.Peticion, *, prevalidacion: bool
    ) -> HTTPException | None:
        orden = self.credito.orden
        existe = conn.execute(
            text("""
                SELECT IdSolicitud FROM Credito.CreditoSolicitud WITH (UPDLOCK,HOLDLOCK)
                WHERE IdSolicitud=:id AND IdAgencia=:agencia
            """),
            {"id": orden.solicitud, "agencia": orden.agencia},
        ).scalar_one_or_none()
        if existe is None:
            raise problema(404, "SOLICITUD_NO_ENCONTRADA", "La solicitud no existe.")
        return None

    @override
    def validar_repeticion(self, conn: Connection, previa: nucleo.Fila) -> None:
        if (
            previa["CreadoPor"] != self.credito.actor
            or str(previa["IdAgencia"]).strip() != self.credito.orden.agencia
        ):
            raise problema(403, "SIN_PERMISO", "No puede recuperar esta operación.")

    @override
    def validar(
        self, conn: Connection, peticion: nucleo.Peticion, ingreso: bool
    ) -> None:
        orden = self.credito.orden
        instante = peticion.fecha_hora
        if instante is None or peticion.id_fecha_contable is None or not ingreso:
            raise problema(
                409, "DESEMBOLSO_NO_CONFIGURADO", "El tipo debe acreditar la cuenta."
            )
        calendario = desembolso.contabilidad_repo.obtener_por_id(
            conn, peticion.id_fecha_contable
        )
        if calendario is None:
            raise problema(
                409, "FECHA_CONTABLE_NO_DISPONIBLE", "Falta la fecha contable."
            )
        fecha = calendario["fecha"]
        actual = desembolso.validar_desembolso(
            conn, orden.solicitud, orden.agencia, peticion.id_usuario, fecha
        )
        if (
            actual["IdCuentaDestino"] != orden.cuenta
            or actual["VersionPlan"] != orden.version_aprobada
            or actual["IdSubProducto"] != orden.subproducto_credito
            or conn.execute(
                text("SELECT IdSubProducto FROM Cuentas.Cuenta WHERE IdCuenta=:id"),
                {"id": orden.cuenta},
            ).scalar_one()
            != orden.subproducto_destino
            or desembolso.cargar_plan_aprobado(
                conn, orden.solicitud, orden.version_aprobada
            )
            != orden.aprobado
        ):
            raise problema(
                409, "PLAN_DESACTUALIZADO", "El expediente cambió antes del desembolso."
            )
        self.agencia = orden.agencia
        self.credito.instante = instante
        self.credito.plan = desembolso.plan_final(
            orden.aprobado,
            orden.neto + orden.impuesto,
            orden.impuesto,
            desembolso.sumar_meses(fecha, 1),
        )

    @override
    def resultado(
        self,
        conn: Connection,
        peticion: nucleo.Peticion,
        fila: nucleo.Fila,
        descripcion: str,
    ) -> sistema.ResultadoSistema:
        resultado = super().resultado(conn, peticion, fila, descripcion)
        orden = self.credito.orden
        plan, instante = self.credito.plan, self.credito.instante
        if plan is None or instante is None:
            raise RuntimeError("Falta el plan final del desembolso.")
        if resultado.comision:
            raise problema(
                409,
                "DESEMBOLSO_COMISION_INCOMPATIBLE",
                "Revise la configuración monetaria.",
            )
        plan_versionado.guardar_plan(conn, orden.solicitud, plan, instante.date())
        desembolso.confirmar_desembolso(
            conn,
            id_solicitud=orden.solicitud,
            id_transaccion=resultado.id_transaccion,
            actor=peticion.id_usuario,
            comprobante=resultado.numero_comprobante,
            instante=instante,
            neto=orden.neto,
            impuesto=orden.impuesto,
            plan=plan,
        )
        return resultado


def ejecutar(
    conn: Connection,
    orden: Orden,
    canal: int,
    pais: str,
    usuario: Usuario,
    actor: int,
    ip: str,
) -> tuple[sistema.ResultadoSistema, bool]:
    """La clave por solicitud impide abonos duplicados, incluso en reintentos concurrentes."""
    deps = ContabilidadDesembolso(canal, pais, orden, actor)
    adaptador = AdaptadorDesembolso(deps)
    clave = f"CRE-DESEMBOLSO:{orden.solicitud}"
    peticion = nucleo.Peticion(
        usuario=usuario,
        id_usuario=actor,
        ip=ip,
        clave=clave,
        huella=sistema.huella(clave, TIPO, orden.cuenta, orden.neto),
    )
    return nucleo.ejecutar_operacion(
        conn,
        TIPO,
        canal,
        orden.cuenta,
        orden.neto,
        nucleo.ContextoOperacion(adaptador, peticion),
    )
