"""Ejecución de una transferencia de ventanilla que el cliente confirmó (#845).

La orden se recibió con el cajero, la jornada, el horario y el documento ya verificados:
eso no se repite, porque la caja puede estar cerrada. Lo demás se valida otra vez con el
núcleo. La transacción conserva la jornada y el cajero que recibieron la orden, sin mover
efectivo, y lleva la fecha contable del día en que se confirma.
"""

from decimal import Decimal
from typing import Any

from fastapi import HTTPException
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.security.auth import Usuario
from app.modules.aprobaciones.congelacion import verificar
from app.modules.caja import service, transferencias
from app.modules.caja.persona_ventanilla import PersonaVentanilla
from app.modules.caja.schemas import Comprobante, TransferenciaVentanilla
from app.modules.transacciones import inusuales, nucleo
from app.modules.transacciones.contabilidad_ventanilla import dependencias_retiro
from app.modules.transacciones.dependencias import DependenciasNoConfiguradas

Fila = dict[str, Any]


class AdaptadorConfirmacion(transferencias.AdaptadorTransferencia):
    exige_horario = False

    def __init__(
        self,
        operacion: Fila,
        contenido: Fila,
        usuario: Usuario,
        datos: TransferenciaVentanilla,
        ip: str,
    ) -> None:
        super().__init__(
            dependencias_retiro(DependenciasNoConfiguradas()),
            usuario,
            operacion["IdCajero"],
            operacion["IdJornadaCaja"],
            datos,
            bytes(operacion["Huella"]),
            ip,
            destino_aprobado=operacion["IdCuentaDestino"],
        )
        self.operacion = operacion
        self.contenido = contenido

    def evento(self, tipo: str) -> str:
        return inusuales.evento("Confirmada")

    def detalle(self) -> str:
        return f"operacion={self.operacion['IdOperacion']} {super().detalle()}"

    def recuperar_sin_fila(self, conn: Connection) -> None:
        """La clave es la de esta misma operación, ya bloqueada por quien confirma."""

    def bloquear_contexto(
        self, conn: Connection, peticion: nucleo.Peticion, *, prevalidacion: bool
    ) -> HTTPException | None:
        self.fijar_agencia(conn, {"IdAgencia": self.operacion["IdAgencia"]})
        return None

    def validar(
        self, conn: Connection, peticion: nucleo.Peticion, ingreso: bool
    ) -> None:
        if peticion.id_titular != self.operacion["IdCliente"]:
            raise problema(
                409, "TITULAR_CAMBIO", "La cuenta ya no es del cliente que confirma."
            )
        super().validar(conn, peticion, ingreso)

    def identificar_presentante(
        self, conn: Connection, id_titular: int | None, presentante: int
    ) -> PersonaVentanilla:
        """El documento lo revisó el cajero al recibir la orden."""
        return PersonaVentanilla(
            "Titular" if presentante == id_titular else "Autorizado",
            presentante,
            self.contenido["tipo_documento"],
            None,
            None,
            True,
            None,
        )

    def roles_cupo(self, peticion: nucleo.Peticion) -> tuple[str, ...]:
        """Los límites son los del cajero que recibió la orden."""
        return tuple(self.contenido["roles"])

    def retener(
        self,
        conn: Connection,
        peticion: nucleo.Peticion,
        tipo: str,
        monto: Decimal,
        comision: Decimal,
    ) -> None:
        """Ya confirmada, no se retiene otra vez; tampoco se cobra más de lo reservado."""
        if comision > self.operacion["ComisionReservada"]:
            raise problema(
                409,
                "COMISION_SUPERA_RESERVA",
                "La comisión vigente supera la que se reservó.",
            )


def ejecutar(conn: Connection, operacion: Fila, ip: str) -> Comprobante:
    """Mueve el dinero en la transacción de quien llama, con la clave original."""
    contenido = verificar(operacion["Contenido"], bytes(operacion["HashContenido"]))
    if (
        contenido["cuenta"] != operacion["IdCuenta"]
        or contenido["destino"] != operacion["IdCuentaDestino"]
        or Decimal(contenido["monto"]) != operacion["Monto"]
        or Decimal(contenido["comision"]) != operacion["ComisionReservada"]
    ):
        raise problema(
            409, "CONTENIDO_ALTERADO", "La integridad de la operación no es válida."
        )
    numero = conn.scalar(
        text("SELECT NumeroCuenta FROM Cuentas.Cuenta WHERE IdCuenta=:id"),
        {"id": operacion["IdCuentaDestino"]},
    )
    datos = TransferenciaVentanilla(
        id_cuenta=operacion["IdCuenta"],
        monto=operacion["Monto"],
        registro_unico=operacion["ClaveIdempotencia"],
        id_cliente_presentante=contenido["presentante"],
        numero_cuenta_destino=numero,
    )
    usuario = Usuario(
        f"cliente:{operacion['IdCliente']}",
        "",
        None,
        "Cliente",
        "",
        ("CLIENTE",),
        (),
        id_agencia=str(operacion["IdAgencia"]).strip(),
    )
    adaptador = AdaptadorConfirmacion(operacion, contenido, usuario, datos, ip)
    peticion = nucleo.Peticion(
        usuario,
        operacion["IdCajero"],
        ip,
        operacion["ClaveIdempotencia"],
        adaptador.huella,
        id_solicitud_aprobada=operacion["IdSolicitud"],
    )
    resultado, repeticion = nucleo.ejecutar_operacion(
        conn,
        transferencias.ENVIO,
        service.canal_inicial(adaptador.deps),
        operacion["IdCuenta"],
        operacion["Monto"],
        nucleo.ContextoOperacion(adaptador, peticion),
        transaccion_compartida=True,
    )
    if repeticion or not isinstance(resultado, Comprobante):
        raise RuntimeError("La operación pendiente ya tenía una transacción.")
    return resultado
