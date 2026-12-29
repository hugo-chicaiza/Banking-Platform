"""Apoyo de pruebas de ventanilla (CAJ-09, CAJ-11): dependencias contables falsas."""

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import Mock

from app.modules.caja import persona_ventanilla, reintentos
from app.modules.caja import service as caja_service
from app.modules.clientes import repository as clientes_repo
from app.modules.cuentas import repository as cuentas_repo
from app.modules.transacciones import nucleo
from app.modules.transacciones import repository as trx_repo
from app.modules.transacciones.dependencias import (
    DatosAsiento,
    Numeracion,
    dependencias_operacion,
)
from tests.caja_contexto import JORNADA, TRANSACCION, Contexto

# Retiro presentado por el titular ficticio (125) con su documento ficticio.
PRESENTANTE = {
    "idClientePresentante": 125,
    "tipoDocumentoVerificado": "C",
    "numeroDocumentoVerificado": "0999999999",
}

CUERPO_DEPOSITO = {
    "idCuenta": 501,
    "monto": 150.0,
    "registroUnico": "A1B2C3D4E5F6",
    "desglose": [{"idDenominacion": 1, "cantidad": 3}],
}


class DependenciasFalsas:
    """Configuración de prueba de las brechas G-06/G-11 (no es la real)."""

    def __init__(self) -> None:
        self.asientos: list[DatosAsiento] = []
        self.comisiones: list[tuple[int, Decimal]] = []
        self.revertidas: list[tuple[int, int]] = []

    def verificar_habilitadas(self) -> None:
        return None

    @property
    def id_canal_ventanilla(self) -> int:
        return 4

    @property
    def codigo_pais_origen(self) -> str:
        return "ECU"

    def codigo_tipo_movimiento_caja(
        self, tipo_transaccion: str, naturaleza: str
    ) -> str:
        return f"{tipo_transaccion[:3].upper()}_{naturaleza}"

    def numerar(
        self, conn: Any, tipo_transaccion: str, tipo_operacion: str
    ) -> Numeracion:
        return Numeracion(
            "COMP-000123",
            "000123",
            "210000",
            "000001",
            "000000000001",
            "123456",
            "REV000000001",
        )

    def contabilizar(self, conn: Any, datos: DatosAsiento) -> int | None:
        self.asientos.append(datos)
        return 777

    def registrar_comision(
        self, conn: Any, id_transaccion: int, monto: Decimal
    ) -> None:
        self.comisiones.append((id_transaccion, monto))

    def revertir_comisiones(self, conn: Any, id_original: int, id_reverso: int) -> None:
        self.revertidas.append((id_original, id_reverso))


def preparar_ventanilla(ctx: Contexto, tipo: str = "Deposito") -> DependenciasFalsas:
    deps = DependenciasFalsas()
    ctx.app.dependency_overrides[dependencias_operacion] = lambda: deps
    mp = ctx.monkeypatch
    # Reloj SQL del núcleo: en pruebas, el reloj de caja (que algunas pruebas fijan).
    mp.setattr(nucleo, "reloj", lambda conn: caja_service.ahora_ecuador())
    mp.setattr(caja_service, "verificar_funcion", Mock())
    # Por defecto la ventanilla simulada no tiene tope diario entre canales.
    mp.setattr(nucleo.limites_retiro, "supera_limite", Mock(return_value=False))
    # Comisiones E7-05: sin tarifas; las pruebas que cobran fijan sus cobros.
    mp.setattr(nucleo, "calcular_comisiones", Mock(return_value=[]))
    mp.setattr(nucleo.cobro_ventanilla, "registrar", Mock())
    # Almacén de idempotencia (ReintentoVentanilla): sin resultado previo guardado.
    mp.setattr(nucleo.idempotencia, "recuperar", Mock(return_value=None))
    mp.setattr(nucleo.idempotencia, "guardar", Mock())
    mp.setattr(nucleo.idempotencia, "guardar_rechazo", Mock())
    mp.setattr(reintentos, "recuperar_sin_cuenta", Mock())
    mp.setattr(caja_service, "_excedente_efectivo", Mock(return_value=None))
    mp.setattr(caja_service, "_denominaciones_con_serie", Mock(return_value=None))
    mp.setattr(
        persona_ventanilla,
        "umbral_origen_fondos",
        Mock(return_value=Decimal("10000.00")),
    )
    mp.setattr(
        persona_ventanilla,
        "presentante_retiro",
        Mock(
            return_value=persona_ventanilla.PersonaVentanilla(
                "Titular", 125, "C", None, None, True, None
            )
        ),
    )
    ctx.fake("buscar_por_registro_unico", None, trx_repo)
    ctx.fake("buscar_por_clave", None, trx_repo)
    ctx.fake("vincular_clave", None, trx_repo)
    ctx.fake("rechazo", None, nucleo.eventos)  # el aviso tiene sus propias pruebas
    ctx.fake("vincular_solicitud", None, trx_repo)
    ctx.fake("operacion_permitida_en_canal", True, trx_repo)
    ctx.fake("codigo_canal", "VENT", trx_repo)
    # Fecha contable: la operación la fija una vez; la prevalidación solo la consulta.
    ctx.fake("fijar_fecha_contable", 20261104, nucleo)
    ctx.fake("fecha_contable", 20261104, nucleo)
    ctx.fake("registrar", None, persona_ventanilla)
    # Transacciones.TipoTransaccion: la naturaleza sale de la base, no del nombre
    ctx.fake(
        "tipo_transaccion",
        lambda _conn, codigo: {
            "CodigoTipo": codigo,
            "Naturaleza": "C" if codigo == "Deposito" else "D",
            "AfectaSaldo": True,
            "Estado": "A",
        },
        trx_repo,
    )
    ctx.fake("obtener_jornada", JORNADA)
    ctx.fake("dotacion_inicial_registrada", True)
    ctx.fake(
        "autorizar_operacion",
        {"CodigoRespuesta": "00", "Mensaje": "Aprobada", "Comision": Decimal(0)},
        trx_repo,
    )
    ctx.fake("obtener_cuadre_de_jornada", None)
    ctx.fake("valores_denominaciones", {1: Decimal("50.00")})
    ctx.fake("obtener_titular_cuenta", 125, cuentas_repo)
    ctx.fake("limite_institucional", None, cuentas_repo)
    ctx.fake(
        "bloquear_cliente",
        {
            "estado": "Activo",
            "tipo_cliente": "Natural",
            "fecha_nacimiento": date(1990, 1, 1),
        },
        clientes_repo,
    )
    mp.setattr(caja_service.cuentas_service, "edad_mayoria", lambda *_: 18)
    ctx.fake(
        "obtener_cuenta",
        {
            "IdCuenta": 501,
            "IdAgencia": "001",
            "Saldo": Decimal(1000),
            "SaldoRetenido": Decimal(0),
            "Estado": "Activa",
        },
        trx_repo,
    )
    ctx.fake(
        "restricciones_cuenta",
        {
            "EstadoCuenta": "Activa",
            "EstadoCliente": "Activo",
            "TipoCliente": "Natural",
            "FechaNacimiento": None,
            "PermiteOperacionesPresenciales": True,
        },
        trx_repo,
    )
    ctx.fake("id_fecha_contable", 20261104)
    ctx.fake("insertar_transaccion", 5001, trx_repo)
    ctx.fake("aplicar_movimiento_cuenta", 1, trx_repo)
    ctx.fake("id_tipo_movimiento_caja", 2, trx_repo)
    ctx.fake("insertar_movimiento_caja", None, trx_repo)
    ctx.fake("obtener_transaccion", {**TRANSACCION, "TipoTransaccion": tipo}, trx_repo)
    ctx.fake("comision_de", Decimal(0), trx_repo)
    ctx.fake("saldo_disponible", Decimal("1150.00"), trx_repo)
    return deps


def solo_rechazos(ctx: Contexto) -> None:
    """E7-01 AC5: el rechazo queda como Rechazada y no mueve saldo, efectivo ni asiento."""
    insertadas = [args[0] for args in ctx.llamadas.get("insertar_transaccion", [])]
    assert all(t["estado"] == "Rechazada" for t in insertadas), insertadas
    assert all(t["codigo_respuesta"] != "00" for t in insertadas), insertadas
    assert not ctx.llamadas.get("aplicar_movimiento_cuenta")
    assert not ctx.llamadas.get("insertar_movimiento_caja")
    # Cada rechazo registrado sobre una cuenta deja su aviso (NOT-I03.1)
    avisados = [args[0] for args in ctx.llamadas.get("rechazo", [])]
    assert len(avisados) == len(insertadas), (avisados, insertadas)
