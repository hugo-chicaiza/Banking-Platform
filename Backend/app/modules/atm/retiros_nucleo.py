"""E10-01: retiro del cajero automático por el núcleo de operaciones (E7-01).

`AdaptadorATM` aporta lo propio del canal: terminal activo, tarjeta vigente y vinculada a
la cuenta, billetes de las gavetas y la plantilla `RET_EFECTIVO_ATM` (débito al CAPITAL del
producto y crédito a `11010515`). El núcleo decide el resto en una sola transacción:
idempotencia por `registroUnico`, bloqueos en orden fijo, autorización (fondos, cupos,
frecuencia), comisión con su asiento, movimiento de cuenta y asiento. El efectivo es el
movimiento de la gaveta del terminal (custodio), igual que la caja lo es en ventanilla.

Decisiones por defecto (ver docs/E10-dudas.md): una plantilla vigente ausente rechaza y no
mueve nada; un umbral de segunda persona no existe en el ATM y rechaza con 409; el límite
de monto del autorizador se informa como `CUPO_DIARIO_EXCEDIDO` porque no distingue entre
máximo por operación y diario.
"""

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel, Money
from app.core.security.auth import Usuario
from app.modules.aprobaciones.congelacion import congelar
from app.modules.atm import repository, retiros_service, saldo_repository, service
from app.modules.atm import retiros_repository as repo_gavetas
from app.modules.atm.schemas import AtmRetiroRequest, AtmTransferenciaRequest
from app.modules.atm.session import SesionATM
from app.modules.atm.terminal_auth import TerminalAutenticado, revalidar_terminal
from app.modules.parametros.general import verificar_funcion
from app.modules.transacciones import nucleo
from app.modules.transacciones import repository as trx_repo
from app.modules.transacciones.contabilidad_ventanilla import (
    ConfiguracionCanal,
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

CODIGO_CANAL = "ATM"
FAMILIA_RETIRO = "RET_EFECTIVO_ATM"
TIPO_ASIENTO_RETIRO = "ATM_RETIRO"
EVENTO_AUDITORIA = "ATM_RETIRO"
FUNCION = "FUNCION_ATM_RETIRO"
PAIS = "ECU"


class DenominacionEntregada(CamelModel):
    id_denominacion: int
    cantidad: int


class ComprobanteRetiro(CamelModel):
    id_transaccion: int
    numero_comprobante: str
    tipo_transaccion: str
    estado: str
    codigo_respuesta: str
    monto: Money
    comision: Money
    saldo_disponible: Money
    denominaciones: list[DenominacionEntregada]
    fecha_hora_sistema: datetime


def usuario_terminal(terminal: TerminalAutenticado, sesion: SesionATM) -> Usuario:
    """Identidad de auditoría del terminal. No es una sesión de persona ni lleva PAN."""
    return Usuario(
        f"atm:{terminal.codigo_atm}",
        sesion.jti,
        None,
        f"Terminal {terminal.codigo_atm}",
        "",
        ("ATM",),
        (),
    )


def huella(sesion: SesionATM, entrada: AtmRetiroRequest) -> bytes:
    """Identidad financiera del reintento. La hora del dispositivo no forma parte."""
    return congelar(
        {
            "operacion": "atm_retiro",
            "cuenta": entrada.id_cuenta,
            "monto": f"{entrada.monto:.2f}",
            "atm": sesion.id_atm,
            "tarjeta": sesion.id_tarjeta,
        }
    ).huella


class DependenciasATM(DependenciasNoConfiguradas):
    """Catálogo del retiro en el canal ATM y su contabilización por plantilla."""

    def __init__(
        self,
        id_canal: int,
        tipo: str = "Retiro",
        asiento: str = TIPO_ASIENTO_RETIRO,
    ) -> None:
        self._canal = id_canal
        self._tipo = tipo
        self._asiento = asiento
        self.config: ConfiguracionCanal | None = None

    @property
    def id_canal(self) -> int:
        return self._canal

    def verificar_habilitadas(self) -> None:
        return None

    @property
    def codigo_pais_origen(self) -> str:
        return PAIS

    def cargar(self, conn: Connection) -> ConfiguracionCanal:
        config = configuracion_canal(
            conn, self._tipo, self._canal, CODIGO_CANAL, sin_jornada=False
        )
        if config.asiento != self._asiento:
            raise problema(
                503, "CONFIGURACION_INCOMPLETA", "El catálogo del canal es inválido."
            )
        self.config = config
        return config

    def contabilizar(self, conn: Connection, datos: DatosAsiento) -> int | None:
        if (datos.tipo_transaccion, datos.tipo_operacion) != ("Retiro", "Normal"):
            return super().contabilizar(conn, datos)
        return contabilizar_por_plantilla(conn, datos, FAMILIA_RETIRO)

    def numerar_retiro(self, conn: Connection, ahora: datetime) -> Numeracion:
        if self.config is None:
            raise RuntimeError("Estado interno incompleto de la operación.")
        if not bloquear_numeracion(conn):
            raise problema(
                503, "NUMERACION_NO_DISPONIBLE", "No se pudo reservar el consecutivo."
            )
        return numerar_transaccion(
            conn, ahora, self.config.prefijo, self.config.procesamiento
        )

    def registrar_comision(
        self, conn: Connection, id_transaccion: int, monto: Decimal
    ) -> None:
        raise problema(
            409,
            "COMISION_RETIRO_NO_DISPONIBLE",
            "La operación requiere una comisión no habilitada.",
        )


def _minimo_billete(gavetas: list[dict[str, Any]]) -> Decimal | None:
    valores = [
        Decimal(str(g["Valor"]))
        for g in gavetas
        if g["Estado"] == "A"
        and g["EstadoDenominacion"] == "A"
        and g["TipoPieza"] == "Billete"
    ]
    return min(valores) if valores else None


class AdaptadorATM(nucleo.AdaptadorCanal[ComprobanteRetiro]):
    codigo_canal = CODIGO_CANAL
    aplica_cupos = True
    # Sin billetes para armar el monto: rechazo registrado, no error técnico.
    codigos_rechazo = frozenset({"ATM_SIN_EFECTIVO"})

    def __init__(
        self,
        deps: DependenciasATM,
        sesion: SesionATM,
        terminal: TerminalAutenticado,
        entrada: AtmRetiroRequest | AtmTransferenciaRequest,
        id_cuenta: int,
    ) -> None:
        super().__init__(deps)
        self.atm_deps = deps
        self.sesion = sesion
        self.terminal = terminal
        self.entrada = entrada
        self.id_cuenta = id_cuenta
        self.gavetas: list[dict[str, Any]] = []
        self.billetes: tuple[retiros_service.BilletesPreparados, ...] = ()

    # --- identidad -----------------------------------------------------------------
    def evento(self, tipo: str) -> str:
        return EVENTO_AUDITORIA

    def detalle(self) -> str:
        # Solo ids; nunca el PAN, el PIN ni la sesión.
        return (
            f"atm={self.sesion.id_atm} tarjeta={self.sesion.id_tarjeta}"
            f" cuenta={self.id_cuenta}"
        )

    # --- fases del núcleo ------------------------------------------------------------
    def preparar(self, conn: Connection, fecha_hora: datetime) -> None:
        # Una credencial revocada cancela la operación antes de tocar saldos.
        revalidar_terminal(self.terminal)
        verificar_funcion(conn, FUNCION, fecha_hora.date(), None)
        self.atm_deps.cargar(conn)

    def validar_repeticion(self, conn: Connection, previa: nucleo.Fila) -> None:
        # Solo el mismo terminal y la misma cuenta pueden repetir (la huella cubre tarjeta).
        if previa["IdCuenta"] != self.id_cuenta:
            raise problema(
                409,
                "REGISTRO_UNICO_REUTILIZADO",
                "El registroUnico ya se usó en otra operación.",
            )

    def resultado_previo(
        self, conn: Connection, previa: nucleo.Fila
    ) -> ComprobanteRetiro:
        fila = trx_repo.obtener_transaccion(conn, previa["IdTransaccion"])
        if fila is None:
            raise RuntimeError("La transacción previa no se encontró.")
        return self._resultado(conn, fila, ())

    def leer_resultado(self, contenido: str) -> ComprobanteRetiro:
        return ComprobanteRetiro.model_validate_json(contenido)

    def escribir_resultado(self, resultado: ComprobanteRetiro) -> str:
        return resultado.model_dump_json()

    def bloquear_contexto(
        self, conn: Connection, peticion: nucleo.Peticion, *, prevalidacion: bool
    ) -> None:
        """Terminal → tarjeta → gavetas, siempre en este orden (antes que cuenta)."""
        saldo_repository.bloquear_contexto(
            conn, self.sesion.id_atm, self.sesion.id_tarjeta
        )
        atm = service.validar_terminal(conn, self.terminal.codigo_atm)
        if atm["id_atm"] != self.sesion.id_atm:
            raise problema(
                403, "TERMINAL_NO_AUTORIZADO", "El terminal no permite operar."
            )
        agencia = conn.execute(
            text("SELECT RTRIM(IdAgencia) FROM ATM.ATM WHERE IdATM = :id"),
            {"id": self.sesion.id_atm},
        ).scalar_one_or_none()
        if not agencia:
            raise problema(
                503, "CONFIGURACION_INCOMPLETA", "El terminal no tiene agencia."
            )
        self.agencia = str(agencia)
        tarjeta = repository.obtener_tarjeta(conn, self.sesion.id_tarjeta)
        if tarjeta is None or tarjeta["id_cuenta"] != self.id_cuenta:
            raise problema(404, "CUENTA_NO_ENCONTRADA", "La cuenta no está disponible.")
        vencimiento = tarjeta.get("fecha_expiracion")
        if isinstance(vencimiento, datetime):
            vencimiento = vencimiento.date()
        hoy = peticion.fecha_hora.date() if peticion.fecha_hora else None
        if (
            tarjeta["estado_tarjeta"] != "Activa"
            or not tarjeta["pin_asignado"]
            or vencimiento is None
            or hoy is None
            or vencimiento < hoy
        ):
            raise problema(403, "TARJETA_NO_ACTIVA", "La tarjeta no permite operar.")
        self.gavetas = repo_gavetas.leer_gavetas(conn, self.sesion.id_atm)

    def validar(
        self, conn: Connection, peticion: nucleo.Peticion, ingreso: bool
    ) -> None:
        minimo = _minimo_billete(self.gavetas)
        if minimo is None:
            raise problema(
                422, "ATM_SIN_EFECTIVO", "No se puede armar el monto solicitado."
            )
        if self.entrada.monto % minimo:
            raise problema(
                400,
                "DATOS_INVALIDOS",
                "El monto no respeta la denominación mínima configurada.",
            )

    def roles_cupo(self, peticion: nucleo.Peticion) -> tuple[str, ...]:
        # El ATM no pertenece a un grupo de personal: aplican los límites sin grupo.
        return ()

    def traducir_autorizacion(
        self, codigo: str, autorizacion: nucleo.Fila, monto: Decimal, ingreso: bool
    ):
        if codigo == "61" and autorizacion.get("CapaLimite") != "INSTITUCION":
            return problema(422, "CUPO_DIARIO_EXCEDIDO", "Supera el límite del canal.")
        if codigo == "65":
            return problema(
                422,
                "LIMITE_FRECUENCIA_EXCEDIDO",
                "Supera el número de operaciones permitido.",
            )
        return super().traducir_autorizacion(codigo, autorizacion, monto, ingreso)

    def verificar_custodio(
        self, conn: Connection, peticion: nucleo.Peticion, monto: Decimal, ingreso: bool
    ) -> None:
        self.billetes = retiros_service.seleccionar_billetes(monto, self.gavetas)

    def numerar(
        self, conn: Connection, peticion: nucleo.Peticion, tipo: str
    ) -> Numeracion:
        if peticion.fecha_hora is None:
            raise RuntimeError("Estado interno incompleto de la operación.")
        return self.atm_deps.numerar_retiro(conn, peticion.fecha_hora)

    def campos_transaccion(self, peticion: nucleo.Peticion) -> dict[str, Any]:
        return {
            "id_jornada": None,
            "codigo_pais": PAIS,
            "ip": peticion.ip or None,
            "id_tarjeta": self.sesion.id_tarjeta,
            "id_atm": self.sesion.id_atm,
        }

    def registrar_efectivo(
        self,
        conn: Connection,
        peticion: nucleo.Peticion,
        tipo: str,
        ingreso: bool,
        id_transaccion: int,
        id_asiento: int,
    ) -> None:
        """Baja las gavetas y deja el movimiento ligado a la transacción y a su asiento."""
        if not self.billetes or peticion.id_fecha_contable is None:
            raise RuntimeError("Estado interno incompleto de la operación.")
        for billete in self.billetes:
            repo_gavetas.descontar_gaveta(
                conn,
                billete.id_gaveta,
                billete.cantidad,
                id_transaccion,
                peticion.id_fecha_contable,
            )

    def resultado(
        self,
        conn: Connection,
        peticion: nucleo.Peticion,
        fila: nucleo.Fila,
        descripcion: str,
    ) -> ComprobanteRetiro:
        return self._resultado(conn, fila, self.billetes)

    def _resultado(
        self,
        conn: Connection,
        fila: nucleo.Fila,
        billetes: tuple[retiros_service.BilletesPreparados, ...],
    ) -> ComprobanteRetiro:
        agrupadas: dict[int, int] = {}
        for b in billetes:
            agrupadas[b.id_denominacion] = (
                agrupadas.get(b.id_denominacion, 0) + b.cantidad
            )
        return ComprobanteRetiro(
            id_transaccion=fila["IdTransaccion"],
            numero_comprobante=str(fila["NumeroComprobante"]).strip(),
            tipo_transaccion=fila["TipoTransaccion"],
            estado=fila["Estado"],
            codigo_respuesta=str(fila["CodigoRespuesta"]).strip(),
            monto=Decimal(str(fila["Monto"])),
            comision=Decimal(
                str(trx_repo.comision_de(conn, fila["IdTransaccion"]) or 0)
            ),
            saldo_disponible=Decimal(
                str(trx_repo.saldo_disponible(conn, fila["IdCuenta"]))
            ),
            denominaciones=[
                DenominacionEntregada(id_denominacion=i, cantidad=n)
                for i, n in sorted(agrupadas.items())
            ],
            fecha_hora_sistema=fila["FechaHoraSistema"],
        )


def ejecutar_retiro(
    conn: Connection,
    sesion: SesionATM,
    terminal: TerminalAutenticado,
    entrada: AtmRetiroRequest,
    ip: str,
) -> tuple[ComprobanteRetiro, bool]:
    """Retiro completo. Devuelve (comprobante, es_repeticion)."""
    # La cuenta debe ser una de la sesión (IDOR): 404 sin revelar si existe.
    retiros_service.exigir_cuenta(sesion, entrada.id_cuenta)
    revalidar_terminal(terminal)
    # Lectura breve y propia: el núcleo abre su transacción y necesita el canal del terminal.
    with conn.begin():
        atm = service.validar_terminal(conn, terminal.codigo_atm)
    if atm["id_atm"] != sesion.id_atm:
        raise problema(403, "TERMINAL_NO_AUTORIZADO", "El terminal no permite operar.")
    adaptador = AdaptadorATM(
        DependenciasATM(atm["id_canal"]), sesion, terminal, entrada, entrada.id_cuenta
    )
    peticion = nucleo.Peticion(
        usuario=usuario_terminal(terminal, sesion),
        id_usuario=terminal.audit_user_id,
        ip=ip,
        clave=entrada.registro_unico,
        huella=huella(sesion, entrada),
    )
    return nucleo.ejecutar_operacion(
        conn,
        "Retiro",
        atm["id_canal"],
        entrada.id_cuenta,
        entrada.monto,
        nucleo.ContextoOperacion(adaptador, peticion),
    )
