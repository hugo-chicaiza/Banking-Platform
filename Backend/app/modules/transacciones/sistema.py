"""Canal SIS: operaciones de dinero de procesos internos sobre el núcleo E7-01.

Para las tareas de las etapas 6 y 9 (intereses, cargos, vencimientos). Sin jornada, sin
custodio de efectivo, sin persona presente y sin cupos institucionales. Todo lo demás
(idempotencia, bloqueos, fecha contable, estado de cuenta y cliente, fondos, saldo mínimo,
comisiones, asiento, auditoría y rechazos registrados) lo aplica el núcleo igual que en
ventanilla.

La configuración sale del catálogo, nunca del código: el tipo debe estar permitido para
el canal SIS en `TipoTransaccionCanal` con su código de procesamiento, su plantilla de
asiento y su prefijo de comprobante. `usp_AutorizarOperacion` (202612021400) omite los
cupos de subproducto, cuenta e institución solo para SIS sin jornada y con el tipo permitido;
el núcleo impide que otro adaptador use el Id del canal SIS.
"""

from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel
from sqlalchemy import Connection

from app.core.api.errors import problema
from app.core.security.auth import Usuario
from app.modules.aprobaciones.congelacion import congelar
from app.modules.transacciones import nucleo
from app.modules.transacciones.contabilidad_ventanilla import (
    configuracion_canal,
    contabilizar_por_plantilla,
)
from app.modules.transacciones.dependencias import (
    DatosAsiento,
    DependenciasNoConfiguradas,
    Numeracion,
)
from app.modules.transacciones.numeracion import (
    bloquear_numeracion,
    numerar_transaccion,
)

CODIGO_CANAL = "SIS"
EVENTO = "TRX_OPERACION"


class ResultadoSistema(BaseModel):
    id_transaccion: int
    numero_comprobante: str
    tipo_transaccion: str
    estado: str
    codigo_respuesta: str
    monto: Decimal
    comision: Decimal


def usuario_sistema(proceso: str) -> Usuario:
    """Identidad de auditoría del proceso interno: no es una sesión de persona."""
    return Usuario(
        f"sistema:{proceso}", "", None, f"Proceso {proceso}", "", ("SISTEMA",), ()
    )


class DependenciasSistema(DependenciasNoConfiguradas):
    """Catálogo de un tipo en el canal SIS y su contabilización por plantilla."""

    def __init__(self, id_canal: int, codigo_pais: str, tipo: str) -> None:
        self._canal = id_canal
        self._pais = codigo_pais
        self.tipo = tipo
        self.procesamiento = ""
        self.evento = ""
        self.prefijo = ""

    def verificar_habilitadas(self) -> None:
        return None

    @property
    def codigo_pais_origen(self) -> str:
        return self._pais

    def cargar(self, conn: Connection) -> None:
        config = configuracion_canal(
            conn, self.tipo, self._canal, CODIGO_CANAL, sin_jornada=True
        )
        self.procesamiento, self.evento, self.prefijo = (
            config.procesamiento,
            config.asiento,
            config.prefijo,
        )

    def contabilizar(self, conn: Connection, datos: DatosAsiento) -> int | None:
        return contabilizar_por_plantilla(conn, datos, self.evento)


class AdaptadorSistema(nucleo.AdaptadorCanal[ResultadoSistema]):
    codigo_canal = CODIGO_CANAL
    aplica_cupos = False
    aplica_matriz = False
    exige_socio = False

    def __init__(
        self, deps: DependenciasSistema, proceso: str, id_cuenta: int, monto: Decimal
    ) -> None:
        super().__init__(deps)
        self.sistema = deps
        self.proceso = proceso
        self.id_cuenta = id_cuenta
        self.monto = monto

    def evento(self, tipo: str) -> str:
        return EVENTO

    def detalle(self) -> str:
        return (
            f"proceso={self.proceso} tipo={self.sistema.tipo} cuenta={self.id_cuenta}"
        )

    def preparar(self, conn: Connection, fecha_hora: datetime) -> None:
        self.sistema.cargar(conn)

    def resultado_previo(
        self, conn: Connection, previa: nucleo.Fila
    ) -> ResultadoSistema:
        return self._resultado(conn, previa)

    def leer_resultado(self, contenido: str) -> ResultadoSistema:
        return ResultadoSistema.model_validate_json(contenido)

    def escribir_resultado(self, resultado: ResultadoSistema) -> str:
        return resultado.model_dump_json()

    def validar(
        self, conn: Connection, peticion: nucleo.Peticion, ingreso: bool
    ) -> None:
        self.agencia = str(peticion.cuenta.get("IdAgencia") or "").strip()

    def numerar(
        self, conn: Connection, peticion: nucleo.Peticion, tipo: str
    ) -> Numeracion:
        if peticion.fecha_hora is None:
            raise RuntimeError("Estado interno incompleto de la operación.")
        if not bloquear_numeracion(conn):
            raise problema(
                503, "NUMERACION_NO_DISPONIBLE", "No se pudo reservar el consecutivo."
            )
        return numerar_transaccion(
            conn, peticion.fecha_hora, self.sistema.prefijo, self.sistema.procesamiento
        )

    def campos_transaccion(self, peticion: nucleo.Peticion) -> dict[str, Any]:
        return {
            "id_jornada": None,
            "codigo_pais": self.sistema.codigo_pais_origen,
            "ip": None,
        }

    def resultado(
        self,
        conn: Connection,
        peticion: nucleo.Peticion,
        fila: nucleo.Fila,
        descripcion: str,
    ) -> ResultadoSistema:
        return self._resultado(conn, fila)

    def _resultado(self, conn: Connection, fila: nucleo.Fila) -> ResultadoSistema:
        from app.modules.transacciones.repository import comision_de

        return ResultadoSistema(
            id_transaccion=fila["IdTransaccion"],
            numero_comprobante=str(fila["NumeroComprobante"]).strip(),
            tipo_transaccion=fila["TipoTransaccion"],
            estado=fila["Estado"],
            codigo_respuesta=str(fila["CodigoRespuesta"]).strip(),
            monto=Decimal(str(fila["Monto"])),
            comision=Decimal(str(comision_de(conn, fila["IdTransaccion"]) or 0)),
        )


def huella(proceso: str, tipo: str, id_cuenta: int, monto: Decimal) -> bytes:
    return congelar(
        {"proceso": proceso, "tipo": tipo, "cuenta": id_cuenta, "monto": f"{monto:.2f}"}
    ).huella


def ejecutar_interna(
    conn: Connection,
    *,
    proceso: str,
    clave: str,
    tipo: str,
    id_cuenta: int,
    monto: Decimal,
    id_canal_sis: int,
    codigo_pais: str,
    id_usuario_sistema: int,
) -> tuple[ResultadoSistema, bool]:
    """Operación de un proceso interno por SIS. Devuelve (resultado, es_repeticion).

    `clave` identifica la operación en el proceso (p. ej. proceso:periodo:cuenta) para
    que una tarea reintentada no duplique el movimiento. Confirma su propia transacción.
    """
    if not clave or len(clave) > 64 or not proceso:
        raise ValueError("Clave o proceso inválidos.")
    if monto <= 0 or monto != monto.quantize(Decimal("0.01")):
        raise ValueError("Monto inválido.")
    adaptador = AdaptadorSistema(
        DependenciasSistema(id_canal_sis, codigo_pais, tipo), proceso, id_cuenta, monto
    )
    peticion = nucleo.Peticion(
        usuario=usuario_sistema(proceso),
        id_usuario=id_usuario_sistema,
        ip="",
        clave=clave,
        huella=huella(proceso, tipo, id_cuenta, monto),
    )
    return nucleo.ejecutar_operacion(
        conn,
        tipo,
        id_canal_sis,
        id_cuenta,
        monto,
        nucleo.ContextoOperacion(adaptador, peticion),
    )
