"""E7-10 · Pago en efectivo de una redención de certificados aprobada (#406, criterio 3).

El pago es un retiro en la jornada del cajero sobre la cuenta de certificados, permitido
solo con la redención aprobada en E6-09. Reutiliza sin cambios:

- E7-01: núcleo monetario (idempotencia, bloqueos, autorización, numeración, auditoría).
- E7-04: persona presente con documento verificado (titular o autorizado vigente) y el
  efectivo de la caja.
- E7-06: umbral de segunda persona con la cola E0-08.
- E6-09: ``aportes.preparar_pago`` (redención aprobada, asamblea, deudas, tope anual y
  monto autorizado bajo los bloqueos del año y del titular) y ``aportes.confirmar_pago``
  (marca la redención pagada tras verificar el movimiento y el asiento contabilizado).

Lo propio de E7-10 es el tipo ``Redencion_Certificado`` en VENT, su bandera, el evento
``CAJ_PAGO_REDENCION`` y la plantilla ``APORTE_REDENCION_CAJA``.
"""

from typing import Final

from sqlalchemy import Connection

from app.core.api.errors import problema
from app.core.security.auth import Usuario
from app.modules.caja import service
from app.modules.caja.schemas import Comprobante, RetiroVentanilla
from app.modules.contabilidad.repository import obtener_por_id
from app.modules.cuentas import aportes as certificados
from app.modules.transacciones import nucleo
from app.modules.transacciones.dependencias import DependenciasOperacion

TIPO: Final = "Redencion_Certificado"


class AdaptadorPagoRedencion(service.AdaptadorVentanilla):
    codigos_rechazo = service.AdaptadorVentanilla.codigos_rechazo | {
        "REDENCION_NO_APROBADA",
        "REDENCION_NO_COINCIDE",
        "REDENCION_SIN_MONTO_AUTORIZADO",
        "MONTO_REDENCION_DISTINTO",
    }
    # E6-09 verifica en `validar` la cuenta de certificados y su redención aprobada.
    motivos_tolerados = frozenset({"CERTIFICADO_REQUIERE_APORTE_ESPECIALIZADO"})

    pago: certificados.PagoRedencion | None = None

    def validar(
        self, conn: Connection, peticion: nucleo.Peticion, ingreso: bool
    ) -> None:
        datos = self.datos
        if ingreso or not isinstance(datos, RetiroVentanilla):
            raise problema(
                503,
                "CONFIGURACION_INCOMPLETA",
                "El pago de redención debe ser un débito.",
            )
        if datos.id_redencion is None:
            raise RuntimeError("El pago de redención requiere idRedencion.")
        super().validar(conn, peticion, ingreso)
        if peticion.id_fecha_contable is None:
            raise RuntimeError("Estado interno incompleto de la operación.")
        dia = obtener_por_id(conn, peticion.id_fecha_contable)
        if dia is None:
            raise problema(
                409, "FECHA_CONTABLE_NO_CONFIGURADA", "Falta la fecha contable."
            )
        pago = certificados.preparar_pago(
            conn, datos.id_cuenta, self.agencia, dia["fecha"]
        )
        if pago.redencion != datos.id_redencion:
            raise problema(
                409,
                "REDENCION_NO_COINCIDE",
                "La redención indicada no es la aprobada para la cuenta.",
            )
        if datos.monto != pago.monto:
            raise problema(
                422,
                "MONTO_REDENCION_DISTINTO",
                "El pago debe ser el monto autorizado de la redención.",
                bloqueos=[f"Monto autorizado: USD {pago.monto:.2f}"],
            )
        self.pago = pago

    def registrar_efectivo(
        self,
        conn: Connection,
        peticion: nucleo.Peticion,
        tipo: str,
        ingreso: bool,
        id_transaccion: int,
        id_asiento: int,
    ) -> None:
        super().registrar_efectivo(
            conn, peticion, tipo, ingreso, id_transaccion, id_asiento
        )
        if self.pago is None:
            raise RuntimeError("Estado interno incompleto de la operación.")
        # Misma transacción: E6-09 exige el movimiento y el asiento ya contabilizado.
        certificados.confirmar_pago(conn, self.pago, id_transaccion)


def pagar(
    conn: Connection,
    usuario: Usuario,
    id_interno: int | None,
    id_jornada: int,
    datos: RetiroVentanilla,
    ip: str,
    deps: DependenciasOperacion,
    *,
    id_solicitud_aprobada: int | None = None,
) -> tuple[Comprobante, bool]:
    """Paga la redención. Devuelve (comprobante, es_repeticion)."""
    return service.operacion_ventanilla(
        conn,
        usuario,
        id_interno,
        id_jornada,
        datos,
        ip,
        deps,
        TIPO,
        id_solicitud_aprobada=id_solicitud_aprobada,
        clase=AdaptadorPagoRedencion,
    )
