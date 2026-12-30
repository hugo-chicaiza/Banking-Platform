"""E7-10 · Aporte a certificados en ventanilla.

El aporte es un ingreso de efectivo en la jornada del cajero sobre la cuenta de
certificados del cliente. Reutiliza sin cambios:

- E7-01: núcleo monetario (idempotencia, bloqueos, autorización, numeración, auditoría).
- E7-03: desglose, series, persona que trae el dinero y origen de fondos.
- E7-06: umbral de segunda persona con la cola E0-08.
- E6-09: ``aportes.preparar_aporte`` (cuenta de certificados de la agencia, tope
  individual bajo el bloqueo del titular y activación con el primer aporte).

Lo propio de E7-10 es el tipo ``Aporte_Certificado``, su bandera, su evento ``CAJ_APORTE``
(``service._EVENTO_VENTANILLA``) y la plantilla ``APORTE_CERTIFICADO`` del catálogo VENT.
"""

from datetime import date
from typing import Any, Final

from sqlalchemy import Connection

from app.core.api.errors import problema
from app.core.security.auth import Usuario
from app.core.security.operador import exigir_agencia
from app.modules.caja import service
from app.modules.caja.schemas import (
    AporteVentanilla,
    CertificadoComprobante,
    CertificadosVentanilla,
    Comprobante,
    DepositoVentanilla,
    MotivoAporteVentanilla,
    RedencionPorPagar,
)
from app.modules.contabilidad.repository import obtener_por_id
from app.modules.cuentas import aportes as certificados
from app.modules.cuentas import aportes_repository as repo_certificados
from app.modules.cuentas import certificados_libro as libro
from app.modules.transacciones import nucleo
from app.modules.transacciones.dependencias import DependenciasOperacion

TIPO: Final = "Aporte_Certificado"


class AdaptadorAporte(service.AdaptadorVentanilla):
    codigos_rechazo = service.AdaptadorVentanilla.codigos_rechazo | {
        "TOPE_APORTES_EXCEDIDO",
        "CUENTA_SIN_APORTES",
    }
    # E6-09 verifica en `validar` que la cuenta sea de certificados de la agencia.
    motivos_tolerados = frozenset({"CERTIFICADO_REQUIERE_APORTE_ESPECIALIZADO"})
    aporte: certificados.AporteValidado | None = None
    fecha_contable: date | None = None

    def validar(
        self, conn: Connection, peticion: nucleo.Peticion, ingreso: bool
    ) -> None:
        if not ingreso:
            raise problema(
                503, "CONFIGURACION_INCOMPLETA", "El aporte debe ser un crédito."
            )
        super().validar(conn, peticion, ingreso)
        if peticion.id_fecha_contable is None:
            raise RuntimeError("Estado interno incompleto de la operación.")
        dia = obtener_por_id(conn, peticion.id_fecha_contable)
        if dia is None:
            raise problema(
                409, "FECHA_CONTABLE_NO_CONFIGURADA", "Falta la fecha contable."
            )
        if self.prevalidacion:
            # Misma validación de E6-09, sin auditar un rechazo ni activar la cuenta:
            # la prevalidación no deja rastro (la transacción se revierte de todos modos).
            self._exigir_motivo(
                certificados.validar_aporte(
                    conn,
                    self.datos.id_cuenta,
                    self.agencia,
                    self.datos.monto,
                    dia["fecha"],
                )
            )
            return
        self.fecha_contable = dia["fecha"]
        self.aporte = certificados.preparar_aporte(
            conn,
            self.datos.id_cuenta,
            self.agencia,
            self.datos.monto,
            dia["fecha"],
            usuario=self.usuario,
            actor=peticion.id_usuario,
            ip=self.ip,
        )
        self._exigir_motivo(self.aporte)

    def _exigir_motivo(self, aporte: certificados.AporteValidado) -> None:
        if (
            isinstance(self.datos, AporteVentanilla)
            and self.datos.motivo is not None
            and self.datos.motivo != aporte.motivo
        ):
            raise problema(
                422,
                "MOTIVO_NO_CORRESPONDE",
                "El motivo no corresponde a los aportes del cliente. Vuelva a consultar.",
            )

    def despues_de_registrar(
        self, conn: Connection, peticion: nucleo.Peticion, id_transaccion: int
    ) -> None:
        super().despues_de_registrar(conn, peticion, id_transaccion)
        if self.aporte is None or self.fecha_contable is None:
            raise RuntimeError("Estado interno incompleto de la operación.")
        libro.emitir(
            conn,
            id_cuenta=self.datos.id_cuenta,
            id_cliente=self.aporte.cliente,
            id_transaccion=id_transaccion,
            motivo=self.aporte.motivo,
            monto=self.datos.monto,
            fecha=self.fecha_contable,
        )

    def resultado(
        self,
        conn: Connection,
        peticion: nucleo.Peticion,
        fila: dict[str, Any],
        descripcion: str,
    ) -> Comprobante:
        return _con_certificado(
            conn, super().resultado(conn, peticion, fila, descripcion)
        )

    def resultado_previo(self, conn: Connection, previa: dict[str, Any]) -> Comprobante:
        return _con_certificado(conn, super().resultado_previo(conn, previa))


def _con_certificado(conn: Connection, comprobante: Comprobante) -> Comprobante:
    emitido = libro.de_transaccion(conn, comprobante.id_transaccion)
    if emitido is None:
        return comprobante
    return comprobante.model_copy(
        update={
            "certificado": CertificadoComprobante(
                id_certificado=emitido.id_certificado, numero=emitido.numero
            )
        }
    )


def aportar(
    conn: Connection,
    usuario: Usuario,
    id_interno: int | None,
    id_jornada: int,
    datos: DepositoVentanilla,
    ip: str,
    deps: DependenciasOperacion,
    *,
    id_solicitud_aprobada: int | None = None,
) -> tuple[Comprobante, bool]:
    """Registra el aporte. Devuelve (comprobante, es_repeticion)."""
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
        clase=AdaptadorAporte,
    )


def certificados_ventanilla(
    conn: Connection, usuario: Usuario, id_cuenta: int
) -> CertificadosVentanilla:
    """Tope del aporte y redención por pagar, en la agencia del cajero (E6-09 `resumen`)."""
    agencia = exigir_agencia(usuario)
    resumen = certificados.resumen(conn, id_cuenta, agencia)
    por_pagar = None
    liquidacion = resumen.liquidacion
    if liquidacion is not None and liquidacion.monto_autorizado > 0:
        fila = repo_certificados.redencion(conn, id_cuenta)
        if fila is not None:
            por_pagar = RedencionPorPagar(
                id_redencion=fila["IdRedencion"],
                monto_autorizado=liquidacion.monto_autorizado,
            )
    motivo = certificados.motivo_aporte(resumen.total_aportes_cliente)
    return CertificadosVentanilla(
        estado=resumen.estado,
        minimo_primer_aporte=resumen.minimo_primer_aporte,
        monto_adicional_permitido=resumen.monto_adicional_permitido,
        redencion_por_pagar=por_pagar,
        motivo=MotivoAporteVentanilla(
            codigo=motivo,
            nombre=libro.nombre_motivo(conn, motivo, certificados.fecha_contable(conn)),
        ),
    )
