"""Núcleo de operaciones de dinero (E7-01 #401).

`ejecutar_operacion(conn, tipo, canal, cuenta, monto, contexto)` decide el orden y la
frontera transaccional de toda operación monetaria. El canal entra como argumento y sus
reglas particulares viven en un `AdaptadorCanal` (ventanilla: jornada, desglose, persona
presente, efectivo de la caja). El núcleo controla, en este orden:

1. Reloj SQL único y banderas del canal.
2. Idempotencia por (canal, clave): misma clave y contenido devuelve el primer resultado;
   otro contenido, 409.
3. Bloqueos en orden fijo: contexto del canal (jornada) → cliente titular → cuenta →
   contadores → cuentas contables (motor de asientos).
4. Fecha contable resuelta una sola vez.
5. Validaciones comunes: tipo activo, estado de la cuenta, `cuenta_operable`, tipo permitido
   en el canal, cupos institucionales (salvo canales sin cupos, como SIS), autorización con
   fondos, saldo mínimo, cupos de producto y cuenta y comisiones (`usp_AutorizarOperacion`).
6. Umbral de segunda persona: E0-08 registra la solicitud y no se mueve nada (202).
   Después, el canal puede retener la operación hasta que el cliente la confirme (202).
7. Registro: numeración, transacción, movimiento de cuenta, comisiones, asiento, efectivo.
8. Auditoría en la bandeja dentro de la misma transacción; si falla, nada ocurre.

Un rechazo de negocio (`Rechazo`) revierte todo y queda como `Rechazada`, con su código, en
un commit propio. `prevalidar` recorre las mismas validaciones sin registrar nada.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from secrets import token_hex
from typing import Any, Generic, Never, NoReturn, TypeVar

from fastapi import HTTPException
from sqlalchemy import Connection, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.api.errors import problema
from app.core.security.auth import Usuario
from app.core.security.operador import RegistroAuditado, auditar
from app.modules.clientes import repository as clientes_repo
from app.modules.contabilidad import service as contabilidad_service
from app.modules.contabilidad.repository import obtener_por_id
from app.modules.cuentas import repository as cuentas_repo
from app.modules.cuentas.service import activar_si_corresponde, cuenta_operable
from app.modules.notificaciones import eventos
from app.modules.organizacion import actividades, autorizaciones, socios
from app.modules.parametros import limites, limites_retiro
from app.modules.parametros.schemas import CobroComision
from app.modules.parametros.service import comision as calcular_comisiones
from app.modules.transacciones import (
    cobro_ventanilla,
    idempotencia,
    impuesto_comision,
    inusuales,
    repository,
)
from app.modules.transacciones.dependencias import (
    DatosAsiento,
    DependenciasOperacion,
    Numeracion,
    contabilizar_operacion,
)

Fila = dict[str, Any]
R = TypeVar("R")
# Lo que devuelve un canal que puede retener la operación; los demás no declaran nada.
P = TypeVar("P", bound=inusuales.OperacionPendiente, default=Never)

# Validaciones de la cuenta que se registran como operación Rechazada (código 05).
CODIGOS_RECHAZO_CUENTA = frozenset(
    {
        "CUENTA_NO_ACTIVA",
        "CLIENTE_NO_ACTIVO",
        "PRODUCTO_SIN_OPERACION_PRESENCIAL",
        "CERTIFICADO_REQUIERE_APORTE_ESPECIALIZADO",
        "MENOR_SIN_TUTOR",
        "MONTO_BAJO_APERTURA",
    }
)
# Un crédito llega también a cuentas no movilizables; un débito solo a cuentas Activas.
ESTADOS_ADMITIDOS = {
    "C": frozenset({"Activa", "PendienteDeposito", "Inactiva", "Bloqueada"}),
    "D": frozenset({"Activa"}),
}


class Rechazo(Exception):
    """Rechazo de negocio: se revierte y se registra como Rechazada en commit propio."""

    def __init__(self, error: HTTPException, codigo: str) -> None:
        super().__init__(codigo)
        self.error = error
        self.codigo = codigo


def _codigo(error: HTTPException) -> str | None:
    return error.detail.get("code") if isinstance(error.detail, dict) else None


@dataclass
class Peticion:
    """Datos comunes de la operación. Los fija el sistema, no el cuerpo de la petición."""

    usuario: Usuario
    id_usuario: int
    ip: str
    clave: str
    huella: bytes
    id_solicitud_aprobada: int | None = None
    cambios_auditoria: dict[str, Any] | None = None
    # Se completan durante la ejecución.
    fecha_hora: datetime | None = None
    id_fecha_contable: int | None = None
    id_titular: int | None = None
    cuenta: Fila = field(default_factory=dict)
    # Canal resuelto tras las banderas; con él se registran también los rechazos.
    id_canal: int | None = None


@dataclass(frozen=True)
class Prevalidacion:
    """Resultado de `prevalidar`: lo que pasaría, sin registrar nada."""

    comision: Decimal
    total: Decimal
    requiere_autorizacion: bool
    activa_cuenta: bool
    disponible: Decimal | None
    denominaciones_con_serie: list[int] | None = None


class AdaptadorCanal(Generic[R, P]):
    """Reglas propias de un canal. El núcleo decide cuándo se llama cada fase."""

    codigo_canal: str = ""
    aplica_cupos: bool = True
    tabla_auditoria: str = "Transacciones.Transaccion"
    denominaciones_con_serie: list[int] | None = None
    # Errores HTTP de `validar` que se registran como operación Rechazada (código 05).
    codigos_rechazo: frozenset[str] = frozenset()
    # Motivos de `cuenta_operable` que el adaptador valida por su cuenta en `validar`.
    motivos_tolerados: frozenset[str] = frozenset()
    # Con su función apagada (404 FUNCION_NO_DISPONIBLE en `preparar`), una clave ya
    # registrada devuelve su resultado original: apagar la función no impide reconciliar
    # lo que ya se ejecutó. Una operación nueva sigue respondiendo 404.
    repite_con_funcion_apagada: bool = False
    # PAR-006: la matriz de la oficina rige lo que pide una persona, no los procesos.
    aplica_matriz: bool = True
    # PAR-I01: un abono es intermediación; los procesos automáticos no
    exige_socio: bool = True
    # Con clave de idempotencia fija (una por solicitud), guardar el rechazo impediría
    # reintentar cuando la oficina quede habilitada.
    persiste_rechazo_matriz: bool = True
    # Falso solo si la orden ya se recibió dentro del horario del canal.
    exige_horario: bool = True

    def __init__(self, deps: DependenciasOperacion) -> None:
        self.deps = deps
        self.agencia = ""

    # --- identidad de la operación -------------------------------------------------
    def evento(self, tipo: str) -> str:
        return f"REGISTRAR_{tipo.upper()}"

    def detalle(self) -> str:
        """Ids y estados para la auditoría; nunca datos personales."""
        raise NotImplementedError

    def subproducto_operacion(
        self, conn: Connection, peticion: "Peticion"
    ) -> int | None:
        """Subproducto que la matriz de la oficina evalúa: el de la cuenta."""
        return actividades.subproducto_de_cuenta(conn, peticion.cuenta["IdCuenta"])

    # --- antes de bloquear ---------------------------------------------------------
    def preparar(self, conn: Connection, fecha_hora: datetime) -> None:
        """Banderas o habilitaciones del canal."""

    def resolver_canal(self, conn: Connection, canal: int) -> int:
        """Id del canal. Los canales que lo leen del catálogo lo hacen aquí, siempre
        después de `preparar`: una función apagada responde antes que un catálogo
        incompleto."""
        return canal

    def validar_repeticion(self, conn: Connection, previa: Fila) -> None:
        """Reglas del canal para repetir (actor, jornada...). Tipo, cuenta y monto los
        compara el núcleo; el contenido completo, la huella."""

    def resultado_previo(self, conn: Connection, previa: Fila) -> R:
        """Resultado de una operación previa sin resultado guardado (históricos)."""
        raise NotImplementedError

    def leer_resultado(self, contenido: str) -> R:
        raise NotImplementedError

    def escribir_resultado(self, resultado: R) -> str:
        raise NotImplementedError

    def recuperar_sin_fila(self, conn: Connection) -> P | None:
        """Repite el rechazo guardado de una clave que no llegó a tener transacción, o
        devuelve la operación que espera la confirmación del cliente."""

    def bloquear_contexto(
        self, conn: Connection, peticion: Peticion, *, prevalidacion: bool
    ) -> HTTPException | None:
        """Bloquea el contexto propio (jornada) y fija `agencia`.

        Devuelve un error que se registrará como rechazo cuando la cuenta exista.
        """
        return None

    # --- validaciones ----------------------------------------------------------------
    def validar(self, conn: Connection, peticion: Peticion, ingreso: bool) -> None:
        """Reglas del canal sobre la cuenta ya bloqueada (desglose, persona presente)."""

    def cuentas_relacionadas(self, conn: Connection, cuenta: int) -> tuple[int, ...]:
        return ()

    def contabilizar(self, conn: Connection, datos: DatosAsiento) -> int:
        return contabilizar_operacion(conn, self.deps, datos)

    def roles_cupo(self, peticion: Peticion) -> tuple[str, ...]:
        return peticion.usuario.roles

    def presentante(self) -> int | None:
        """Cliente que opera en persona (débitos); el autorizador exige que esté Activo."""
        return None

    def traducir_autorizacion(
        self, codigo: str, autorizacion: Fila, monto: Decimal, ingreso: bool
    ) -> HTTPException:
        if codigo == "51":
            requerido = (
                f"{monto + Decimal(str(autorizacion['Comision'])):.2f}"
                if not ingreso and autorizacion.get("Comision") is not None
                else None
            )
            return problema(
                422,
                "FONDOS_INSUFICIENTES",
                "El disponible no cubre el monto y la comisión.",
                monto_requerido=requerido,
            )
        if codigo == "61" and autorizacion.get("CapaLimite") == "INSTITUCION":
            return problema(
                422,
                "LIMITE_INSTITUCIONAL_EXCEDIDO",
                str(autorizacion.get("Mensaje") or "Supera el límite institucional."),
            )
        if codigo == "05" and str(autorizacion.get("Mensaje") or "").startswith(
            "Canal sin cupo"
        ):
            return problema(
                422,
                "CUPO_CANAL_NO_CONFIGURADO",
                "El producto de la cuenta no tiene cupo para este canal.",
            )
        if codigo == "05" and not ingreso:
            return problema(409, "CUENTA_NO_ACTIVA", "La cuenta no está Activa.")
        return problema(422, "OPERACION_RECHAZADA", "La operación fue rechazada.")

    def verificar_custodio(
        self, conn: Connection, peticion: Peticion, monto: Decimal, ingreso: bool
    ) -> None:
        """Efectivo del custodio (caja, bóveda, terminal) para la operación."""

    def solicitar_aprobacion(
        self, conn: Connection, peticion: Peticion, tipo: str
    ) -> NoReturn:
        raise problema(
            409, "APROBACION_NO_DISPONIBLE", "El canal no admite aprobación."
        )

    def requiere_aprobacion_adicional(self) -> bool:
        return False

    def retener(
        self,
        conn: Connection,
        peticion: Peticion,
        tipo: str,
        monto: Decimal,
        comision: Decimal,
    ) -> P | None:
        """Operación ya validada y aprobada que debe esperar al cliente. Con un resultado,
        el núcleo la confirma así y no mueve dinero."""
        return None

    # --- registro --------------------------------------------------------------------
    def catalogar(self, conn: Connection) -> None:
        """Configuración del catálogo por canal antes de numerar."""

    def numerar(self, conn: Connection, peticion: Peticion, tipo: str) -> Numeracion:
        raise NotImplementedError

    def campos_transaccion(self, peticion: Peticion) -> dict[str, Any]:
        """Columnas propias del canal (jornada, país, IP...)."""
        raise NotImplementedError

    def despues_de_registrar(
        self, conn: Connection, peticion: Peticion, id_transaccion: int
    ) -> None:
        """Datos del canal ligados a la transacción (persona presente)."""

    def registrar_efectivo(
        self,
        conn: Connection,
        peticion: Peticion,
        tipo: str,
        ingreso: bool,
        id_transaccion: int,
        id_asiento: int,
    ) -> None:
        """Movimiento de efectivo del custodio."""

    def resultado(
        self, conn: Connection, peticion: Peticion, fila: Fila, descripcion: str
    ) -> R:
        raise NotImplementedError

    def guardar_rechazo_sin_cuenta(
        self, conn: Connection, peticion: Peticion, tipo: str, rechazo: Rechazo
    ) -> int:
        raise rechazo.error


# --- fases reutilizables ---------------------------------------------------------------


def reloj(conn: Connection) -> datetime:
    """Hora de Ecuador continental desde SQL Server: una sola lectura por operación."""
    return conn.execute(
        text("""
            SELECT CONVERT(datetime2, SYSDATETIMEOFFSET()
                AT TIME ZONE 'SA Pacific Standard Time')
        """)
    ).scalar_one()


def tipo_configurado(conn: Connection, tipo: str) -> Fila:
    """Tipo de transacción desde la base; sin él (o inactivo) la operación no corre."""
    fila = repository.tipo_transaccion(conn, tipo)
    if fila is None or fila["Estado"] != "A" or fila["Naturaleza"] not in ("C", "D"):
        raise problema(
            503, "CONFIGURACION_INCOMPLETA", "Falta configurar el tipo de transacción."
        )
    return fila


def verificar_operable(
    conn: Connection,
    id_cuenta: int,
    naturaleza: str,
    codigo_canal: str,
    tolerados: frozenset[str] = frozenset(),
) -> None:
    """Titular Activo y producto que admite el canal. Falla cerrada.

    `tolerados` solo omite motivos que el adaptador ya verificó con su propio servicio
    (p. ej. el aporte valida la cuenta de certificados con E6-09).
    """
    operable, motivos = cuenta_operable(conn, id_cuenta, naturaleza, codigo_canal)
    if operable:
        return
    pendientes = [m for m in motivos if m not in tolerados]
    if motivos and not pendientes:
        return
    codigo = (pendientes or motivos)[0]
    if codigo == "CUENTA_NO_ENCONTRADA":
        codigo = "CLIENTE_NO_ACTIVO"
    detalles = {
        "CLIENTE_NO_ACTIVO": "El cliente no está Activo.",
        "PRODUCTO_SIN_OPERACION_PRESENCIAL": "El producto no admite ventanilla.",
        "CERTIFICADO_REQUIERE_APORTE_ESPECIALIZADO": (
            "El certificado requiere el flujo contable de aportes."
        ),
        "CUENTA_NO_ACTIVA": "La cuenta no admite este movimiento.",
        "MENOR_SIN_TUTOR": "La cuenta del menor no tiene un tutor autorizado vigente.",
        "MENOR_REQUIERE_REPRESENTANTE": (
            "La cuenta de un menor se debita en ventanilla, con su representante."
        ),
    }
    raise problema(409, codigo, detalles.get(codigo, "La cuenta no admite el canal."))


def grupos_limite(roles: tuple[str, ...]) -> tuple[int, ...]:
    """GrupoID de los límites institucionales para los roles efectivos.

    E1-11 es propietario del ajuste `E111_GRUPOS_WORKOS` y de esta traducción; E7 la consume.
    """
    return tuple(limites.grupos_autorizados(roles))


def fecha_contable(conn: Connection, fecha_hora: datetime) -> int:
    """IdFechaContable vigente (calendario y hora de corte), solo para consultar."""
    return contabilidad_service.resolver_id_fecha_contable(conn, fecha_hora)


def fijar_fecha_contable(conn: Connection, fecha_hora: datetime) -> int:
    """IdFechaContable en el que se registra la operación; el cierre la espera (#868)."""
    return contabilidad_service.fijar_fecha_contable(conn, fecha_hora)


def validar_repeticion(previa: Fila, tipo: str, cuenta: int, monto: Decimal) -> None:
    """Misma clave en el canal: debe ser el mismo tipo, cuenta y monto."""
    if (
        previa["TipoTransaccion"] != tipo
        or previa["IdCuenta"] != cuenta
        or Decimal(str(previa["Monto"])) != monto
    ):
        raise problema(
            409,
            "REGISTRO_UNICO_REUTILIZADO",
            "El registroUnico ya se usó en otra operación.",
        )


def _canal_habilitado(
    conn: Connection,
    adaptador: AdaptadorCanal[Any, Any],
    peticion: Peticion,
    canal: int,
) -> int:
    """Banderas del canal, luego su catálogo: Id resuelto y verificado contra el código."""
    if peticion.fecha_hora is None:
        raise RuntimeError("Estado interno incompleto de la operación.")
    adaptador.preparar(conn, peticion.fecha_hora)
    canal = adaptador.resolver_canal(conn, canal)
    if canal <= 0:
        raise problema(
            503, "CONFIGURACION_INCOMPLETA", "El canal de la operación no existe."
        )
    verificar_canal(conn, canal, adaptador.codigo_canal)
    peticion.id_canal = canal
    return canal


def _funcion_apagada(error: HTTPException) -> bool:
    detalle = error.detail
    return (
        error.status_code == 404
        and isinstance(detalle, dict)
        and detalle.get("code") == "FUNCION_NO_DISPONIBLE"
    )


def _canal_para_repeticion(
    conn: Connection,
    adaptador: AdaptadorCanal[Any, Any],
    peticion: Peticion,
    canal: int,
    apagada: HTTPException,
) -> int:
    """Canal de una petición cuya función está apagada, solo para buscar su repetición.

    Es de mejor esfuerzo: si el catálogo está incompleto o no se puede leer, responde el
    404 de la función, igual que una operación nueva: una función apagada no da 503.
    """
    try:
        canal = adaptador.resolver_canal(conn, canal)
        if canal <= 0:
            raise apagada
        verificar_canal(conn, canal, adaptador.codigo_canal)
    except (HTTPException, SQLAlchemyError):
        raise apagada from None
    peticion.id_canal = canal
    return canal


def verificar_canal(conn: Connection, canal: int, codigo: str) -> None:
    """El Id de canal debe ser el del adaptador: nadie opera como SIS desde otro canal."""
    if repository.codigo_canal(conn, canal) != codigo:
        raise problema(
            503,
            "CONFIGURACION_INCOMPLETA",
            "El canal configurado no corresponde a la operación.",
        )


def autorizar(
    conn: Connection,
    tipo: str,
    canal: int,
    cuenta: int,
    monto: Decimal,
    fecha_hora: datetime,
    *,
    calcular_cobros: bool = True,
    capas: repository.CapasAutorizacion | None = None,
) -> tuple[Fila, list[CobroComision] | None]:
    """Comisiones y `usp_AutorizarOperacion` con la cuenta ya bloqueada."""
    cobros = (
        calcular_comisiones(
            conn, tipo, canal, cuenta, fecha_hora, monto_operacion=monto
        )
        if calcular_cobros
        else None
    )
    if cobros and any(c.monto_cobrar > 0 for c in cobros):
        dia = obtener_por_id(
            conn, capas.id_fecha_contable if capas else fecha_contable(conn, fecha_hora)
        )
        if dia is None:
            raise problema(
                409, "FECHA_CONTABLE_NO_CONFIGURADA", "Falta la fecha contable."
            )
        cobros = impuesto_comision.aplicar(
            conn, cobros, dia["fecha"], fecha_hora.date()
        )
    total = sum((c.monto_cobrar for c in cobros or []), Decimal(0))
    autorizacion = repository.autorizar_operacion(
        conn,
        cuenta,
        canal,
        tipo,
        monto,
        fecha_hora=fecha_hora,
        capas=capas,
        **({"comision_aplicada": total} if cobros is not None else {}),
    )
    return autorizacion, cobros


def aplicar_movimientos(
    conn: Connection,
    deps: DependenciasOperacion | None,
    datos: DatosAsiento,
    *,
    id_cuenta: int,
    naturaleza: str,
    cobros: list[CobroComision] | None,
    comision: Decimal,
    contabilizar: Callable[[DatosAsiento], int] | None = None,
) -> int:
    """Movimiento de cuenta, comisiones y asiento; no confirma ni revierte."""
    if deps is None and (contabilizar is None or (cobros is None and comision > 0)):
        raise ValueError("Faltan dependencias monetarias.")
    repository.aplicar_movimiento_cuenta(
        conn,
        datos.id_transaccion,
        id_cuenta,
        naturaleza,
        None,
        datos.monto,
        datos.id_fecha_contable,
    )
    if cobros is not None:
        cobro_ventanilla.registrar(conn, datos.id_transaccion, cobros)
    elif comision > 0 and deps is not None:
        deps.registrar_comision(conn, datos.id_transaccion, comision)

    if contabilizar is not None:
        id_asiento = contabilizar(datos)
        if id_asiento <= 0:
            raise ValueError("Asiento no generado.")
        return id_asiento
    if deps is None:
        raise RuntimeError("Estado interno incompleto de la operación.")
    return contabilizar_operacion(conn, deps, datos)


@dataclass(frozen=True)
class ContextoRegistro(Generic[R]):
    """Fase de registro de una operación ya validada (la usa el cobro por SIS)."""

    deps: DependenciasOperacion | None
    agencia: str
    naturaleza: str
    cobros: list[CobroComision] | None
    comision: Decimal
    registrar: Callable[[], tuple[int, int]]
    registrar_efectivo: Callable[[int, int, int], None]
    finalizar: Callable[[int], R]
    contabilizar: Callable[[DatosAsiento], int] | None = None


def registrar_operacion(
    conn: Connection,
    tipo: str,
    canal: int,
    cuenta: int,
    monto: Decimal,
    contexto: ContextoRegistro[R],
) -> R:
    """Registro monetario dentro de la transacción del llamador (sin commit)."""
    if not conn.in_transaction():
        raise RuntimeError("La operación requiere una transacción activa.")
    if canal <= 0 or cuenta <= 0 or monto <= 0:
        raise ValueError("Datos monetarios inválidos.")
    id_transaccion, id_fecha = contexto.registrar()
    id_asiento = aplicar_movimientos(
        conn,
        contexto.deps,
        DatosAsiento(
            id_transaccion=id_transaccion,
            tipo_transaccion=tipo,
            tipo_operacion="Normal",
            monto=monto,
            id_agencia=contexto.agencia,
            id_fecha_contable=id_fecha,
        ),
        id_cuenta=cuenta,
        naturaleza=contexto.naturaleza,
        cobros=contexto.cobros,
        comision=contexto.comision,
        contabilizar=contexto.contabilizar,
    )
    contexto.registrar_efectivo(id_transaccion, id_fecha, id_asiento)
    return contexto.finalizar(id_transaccion)


# --- orquestador ---------------------------------------------------------------------


@dataclass(frozen=True)
class ContextoOperacion(Generic[R, P]):
    adaptador: AdaptadorCanal[R, P]
    peticion: Peticion


def _insertar(
    conn: Connection,
    adaptador: AdaptadorCanal[Any, Any],
    peticion: Peticion,
    tipo: str,
    canal: int,
    cuenta: int,
    monto: Decimal,
    codigo: str,
) -> int:
    if peticion.fecha_hora is None or peticion.id_fecha_contable is None:
        raise RuntimeError("Estado interno incompleto de la operación.")
    numeracion = adaptador.numerar(conn, peticion, tipo)
    for _ in range(5):
        # RegistroUnico lo emite el sistema; la clave del cliente va en ClaveIdempotencia.
        registro_unico = token_hex(6).upper()
        if (
            registro_unico != peticion.clave
            and repository.buscar_por_registro_unico(conn, registro_unico) is None
        ):
            break
    else:
        raise problema(
            503,
            "NUMERACION_NO_DISPONIBLE",
            "No se pudo emitir el registro institucional.",
        )
    id_transaccion = repository.insertar_transaccion(
        conn,
        {
            "numero_comprobante": numeracion.numero_comprobante,
            "secuencial": numeracion.secuencial,
            "registro_unico": registro_unico,
            "numero_autorizacion": numeracion.numero_autorizacion,
            "mti": "0200",
            "codigo_procesamiento": numeracion.codigo_procesamiento,
            "stan": numeracion.stan,
            "rrn": numeracion.rrn,
            "tipo_operacion": "Normal",
            "tipo_transaccion": tipo,
            "id_cuenta": cuenta,
            "id_cuenta_destino": None,
            "id_canal": canal,
            "id_agencia": adaptador.agencia,
            "id_relacionada": None,
            "monto": monto,
            "codigo_respuesta": codigo,
            "estado": "Completada" if codigo == "00" else "Rechazada",
            "creado_por": peticion.id_usuario,
            "id_fecha_contable": peticion.id_fecha_contable,
            "fecha_hora": peticion.fecha_hora,
            **adaptador.campos_transaccion(peticion),
        },
    )
    repository.vincular_clave(conn, id_transaccion, peticion.clave)
    return id_transaccion


@contextmanager
def _persistir_rechazo(
    conn: Connection,
    adaptador: AdaptadorCanal[Any, Any],
    peticion: Peticion,
    tipo: str,
    cuenta: int,
    monto: Decimal,
    *,
    transaccion_compartida: bool = False,
) -> Iterator[None]:
    """Revierte la operación y registra el rechazo en un commit propio."""
    try:
        yield
    except Rechazo as rechazo:
        if (
            transaccion_compartida
            or peticion.id_solicitud_aprobada is not None
            or peticion.fecha_hora is None
        ):
            # Dentro de la transacción de E0-08 no hay commit propio posible.
            raise rechazo.error from None
        canal = peticion.id_canal
        if canal is None:
            raise RuntimeError("Rechazo sin canal resuelto.") from rechazo
        with (
            auditar(
                "TRX_RECHAZADA",
                adaptador.tabla_auditoria,
                peticion.usuario,
                peticion.ip,
                f"{adaptador.detalle()} codigo={rechazo.codigo}",
            ) as auditoria,
            conn.begin(),
        ):
            previa = repository.buscar_por_clave(conn, canal, peticion.clave)
            if previa is not None:
                # Otro intento con la misma clave confirmó primero.
                validar_repeticion(previa, tipo, cuenta, monto)
                adaptador.validar_repeticion(conn, previa)
                idempotencia.recuperar(conn, previa["IdTransaccion"], peticion.huella)
                raise idempotencia.reutilizada()
            if adaptador.recuperar_sin_fila(conn) is not None:
                raise idempotencia.reutilizada()
            # La operación se revirtió y soltó su día: el rechazo fija el suyo.
            peticion.id_fecha_contable = fijar_fecha_contable(conn, peticion.fecha_hora)
            if rechazo.codigo == "14":
                id_registro = adaptador.guardar_rechazo_sin_cuenta(
                    conn, peticion, tipo, rechazo
                )
            else:
                id_registro = _insertar(
                    conn,
                    adaptador,
                    peticion,
                    tipo,
                    canal,
                    cuenta,
                    monto,
                    rechazo.codigo,
                )
                idempotencia.guardar_rechazo(
                    conn, id_registro, peticion.huella, rechazo.error
                )
                eventos.rechazo(conn, id_registro)
            auditoria.id_registro = str(id_registro)
            _confirmar_auditoria(auditoria, conn)
        raise rechazo.error from None


def _confirmar_auditoria(
    registro: RegistroAuditado,
    conn: Connection,
    cambios: dict[str, Any] | None = None,
) -> None:
    try:
        registro.confirmar(conn, cambios=cambios)
    except SQLAlchemyError as error:
        raise problema(
            503,
            "AUDITORIA_OPERACION_NO_DISPONIBLE",
            "No se pudo registrar la auditoría de la operación.",
        ) from error


def _validar(
    conn: Connection,
    adaptador: AdaptadorCanal[Any, Any],
    peticion: Peticion,
    tipo: str,
    canal: int,
    cuenta: int,
    monto: Decimal,
    *,
    prevalidacion: bool,
) -> tuple[Fila, bool, bool, Fila, list[CobroComision] | None]:
    """Bloqueos y validaciones comunes. Devuelve (tipo, ingreso, aprobación, autorización, cobros)."""
    diferido = adaptador.bloquear_contexto(conn, peticion, prevalidacion=prevalidacion)
    if peticion.fecha_hora is None:
        raise RuntimeError("Estado interno incompleto de la operación.")
    resolver = fecha_contable if prevalidacion else fijar_fecha_contable
    peticion.id_fecha_contable = resolver(conn, peticion.fecha_hora)
    configurado = tipo_configurado(conn, tipo)
    naturaleza = configurado["Naturaleza"]
    ingreso = naturaleza == "C"

    # Orden fijo para todos los canales y tipos: cliente titular → cuenta.
    cuentas = sorted({cuenta, *adaptador.cuentas_relacionadas(conn, cuenta)})
    titulares = {id_: cuentas_repo.obtener_titular_cuenta(conn, id_) for id_ in cuentas}
    peticion.id_titular = titulares[cuenta]
    for titular in sorted({id_ for id_ in titulares.values() if id_ is not None}):
        clientes_repo.bloquear_cliente(conn, titular)
    bloqueadas = {id_: repository.obtener_cuenta(conn, id_) for id_ in cuentas}
    fila_cuenta = bloqueadas[cuenta]
    if fila_cuenta is None:
        raise Rechazo(
            problema(422, "CUENTA_NO_ENCONTRADA", "La cuenta no existe."), "14"
        )
    peticion.cuenta = fila_cuenta
    if diferido is not None:
        raise Rechazo(diferido, "05")

    if adaptador.exige_horario and repository.canal_fuera_de_horario(
        conn, canal, peticion.fecha_hora
    ):
        raise Rechazo(
            problema(
                409,
                "CANAL_FUERA_DE_HORARIO",
                "El canal está fuera de su horario de atención.",
            ),
            "05",
        )

    try:
        adaptador.validar(conn, peticion, ingreso)
        if fila_cuenta["Estado"] not in ESTADOS_ADMITIDOS[naturaleza]:
            raise problema(409, "CUENTA_NO_ACTIVA", "La cuenta no está Activa.")
        verificar_operable(
            conn,
            cuenta,
            naturaleza,
            adaptador.codigo_canal,
            adaptador.motivos_tolerados,
        )
        if ingreso and fila_cuenta["Estado"] == "PendienteDeposito":
            # Misma transacción: si algo falla después, la cuenta vuelve a Pendiente.
            if prevalidacion:
                # Servicio de E6 sin cambios: valida y activa en un punto de guardado
                # que se revierte enseguida (y la prevalidación revierte todo al final).
                punto = conn.begin_nested()
                try:
                    activar_si_corresponde(conn, cuenta, monto, peticion.id_usuario)
                finally:
                    punto.rollback()
            else:
                activar_si_corresponde(conn, cuenta, monto, peticion.id_usuario)
    except HTTPException as error:
        if _codigo(error) not in CODIGOS_RECHAZO_CUENTA | adaptador.codigos_rechazo:
            raise
        raise Rechazo(error, "05") from error

    if not repository.operacion_permitida_en_canal(conn, tipo, canal):
        raise Rechazo(
            problema(
                422,
                "OPERACION_NO_PERMITIDA_EN_CANAL",
                "El canal no permite la operación.",
            ),
            "05",
        )
    try:
        if ingreso and adaptador.exige_socio:
            socios.exigir_por_cuenta(conn, cuenta, peticion.id_titular)
        if adaptador.aplica_matriz:
            if adaptador.agencia:
                actividades.verificar(
                    conn,
                    adaptador.agencia,
                    tipo,
                    lambda: adaptador.subproducto_operacion(conn, peticion),
                )
            else:
                autorizaciones.exigir(conn, tipo)
    except HTTPException as error:
        if not adaptador.persiste_rechazo_matriz:
            raise
        raise Rechazo(error, "05") from error
    # Tres capas (institución, subproducto, cuenta) por fecha contable en el autorizador.
    # SIS no tiene cupos: el autorizador lo exime solo si el tipo está permitido en SIS.
    if peticion.id_fecha_contable is None:
        raise RuntimeError("Estado interno incompleto de la operación.")
    capas = repository.CapasAutorizacion(
        id_fecha_contable=peticion.id_fecha_contable,
        aplicar_limite_institucional=adaptador.aplica_cupos,
        grupos_limite=grupos_limite(adaptador.roles_cupo(peticion)),
        id_agencia_limite=adaptador.agencia or None,
        id_cliente_presentante=None if ingreso else adaptador.presentante(),
    )
    autorizacion, cobros = autorizar(
        conn, tipo, canal, cuenta, monto, peticion.fecha_hora, capas=capas
    )
    requiere_aprobacion = bool(autorizacion.get("RequiereAprobacion"))
    codigo = str(autorizacion["CodigoRespuesta"] or "").strip()
    if codigo != "00":
        error = adaptador.traducir_autorizacion(codigo, autorizacion, monto, ingreso)
        if (
            codigo == "14"
            or len(codigo) != 2
            or not codigo.isascii()
            or not codigo.isdecimal()
        ):
            raise error
        raise Rechazo(error, codigo)
    persona = capas.id_cliente_presentante or peticion.id_titular
    if (
        tipo == "Retiro"
        and adaptador.aplica_cupos
        and persona is not None
        and limites_retiro.supera_limite(
            conn, cuenta, persona, peticion.id_fecha_contable, monto
        )
    ):
        if adaptador.codigo_canal == "ATM":
            raise Rechazo(
                problema(
                    422, "CUPO_DIARIO_EXCEDIDO", "Supera el límite diario de retiro."
                ),
                "61",
            )
        requiere_aprobacion = True
    try:
        adaptador.verificar_custodio(conn, peticion, monto, ingreso)
    except HTTPException as error:
        raise Rechazo(error, "05") from error
    return (
        configurado,
        ingreso,
        requiere_aprobacion or adaptador.requiere_aprobacion_adicional(),
        autorizacion,
        cobros,
    )


def ejecutar_operacion(
    conn: Connection,
    tipo: str,
    canal: int,
    cuenta: int,
    monto: Decimal,
    contexto: ContextoOperacion[R, P],
    *,
    transaccion_compartida: bool = False,
) -> tuple[R | P, bool]:
    """Ejecuta la operación completa. Devuelve (resultado, es_repeticion).

    Si el canal la retiene, el resultado es la operación pendiente del cliente: se
    confirma la reserva y no hay movimiento.

    Con `id_solicitud_aprobada`, corre dentro de la transacción del ejecutor de E0-08;
    si no, abre y confirma la suya.
    """
    adaptador = contexto.adaptador
    peticion = contexto.peticion
    aprobada = peticion.id_solicitud_aprobada is not None
    if (aprobada or transaccion_compartida) and not conn.in_transaction():
        raise RuntimeError("La ejecucion aprobada requiere la transaccion de E0-08.")

    with auditar(
        adaptador.evento(tipo),
        adaptador.tabla_auditoria,
        peticion.usuario,
        peticion.ip,
        adaptador.detalle(),
    ) as registro:
        adaptador.deps.verificar_habilitadas()
        if cuenta <= 0 or monto <= 0:
            raise ValueError("Datos monetarios inválidos.")
        with (
            _persistir_rechazo(
                conn,
                adaptador,
                peticion,
                tipo,
                cuenta,
                monto,
                transaccion_compartida=transaccion_compartida,
            ),
            nullcontext() if aprobada or transaccion_compartida else conn.begin(),
        ):
            peticion.fecha_hora = reloj(conn)
            apagada: HTTPException | None = None
            try:
                canal = _canal_habilitado(conn, adaptador, peticion, canal)
            except HTTPException as error:
                if not (
                    adaptador.repite_con_funcion_apagada and _funcion_apagada(error)
                ):
                    raise
                apagada = error
                canal = _canal_para_repeticion(conn, adaptador, peticion, canal, error)

            previa = repository.buscar_por_clave(conn, canal, peticion.clave)
            if previa is not None:
                validar_repeticion(previa, tipo, cuenta, monto)
                adaptador.validar_repeticion(conn, previa)
                registro.id_registro = str(previa["IdTransaccion"])
                guardado = idempotencia.recuperar(
                    conn, previa["IdTransaccion"], peticion.huella
                )
                if guardado is not None:
                    return adaptador.leer_resultado(guardado), True
                return adaptador.resultado_previo(conn, previa), True
            pendiente = adaptador.recuperar_sin_fila(conn)
            if pendiente is not None:
                registro.sustituir(*inusuales.evento_retenida(pendiente))
                return pendiente, True
            if apagada is not None:
                raise apagada

            configurado, ingreso, requiere_aprobacion, autorizacion, cobros = _validar(
                conn,
                adaptador,
                peticion,
                tipo,
                canal,
                cuenta,
                monto,
                prevalidacion=False,
            )
            if requiere_aprobacion and not aprobada:
                if transaccion_compartida:
                    raise problema(
                        409,
                        "OPERACION_REQUIERE_APROBACION",
                        "La operación requiere el circuito de aprobación monetaria.",
                    )
                # E0-08 confirma la solicitud por su cuenta; aquí todo se revierte (202).
                adaptador.solicitar_aprobacion(conn, peticion, tipo)
            comision = Decimal(str(autorizacion["Comision"] or 0))
            pendiente = adaptador.retener(conn, peticion, tipo, monto, comision)
            if pendiente is not None:
                registro.sustituir(*inusuales.evento_retenida(pendiente))
                _confirmar_auditoria(registro, conn)
                return pendiente, False
            adaptador.catalogar(conn)
            descripcion = str(autorizacion["Mensaje"] or "Aprobada")

            def registrar() -> tuple[int, int]:
                id_transaccion = _insertar(
                    conn, adaptador, peticion, tipo, canal, cuenta, monto, "00"
                )
                if peticion.id_solicitud_aprobada is not None:
                    repository.vincular_solicitud(
                        conn, id_transaccion, peticion.id_solicitud_aprobada
                    )
                adaptador.despues_de_registrar(conn, peticion, id_transaccion)
                registro.id_registro = str(id_transaccion)
                if peticion.id_fecha_contable is None:
                    raise RuntimeError("Estado interno incompleto de la operación.")
                return id_transaccion, peticion.id_fecha_contable

            def finalizar(id_transaccion: int) -> R:
                fila = repository.obtener_transaccion(conn, id_transaccion)
                if fila is None:
                    raise RuntimeError("La transacción no se encontró tras registrarla")
                resultado = adaptador.resultado(conn, peticion, fila, descripcion)
                idempotencia.guardar(
                    conn,
                    id_transaccion,
                    peticion.huella,
                    adaptador.escribir_resultado(resultado),
                )
                _confirmar_auditoria(registro, conn, peticion.cambios_auditoria)
                return resultado

            resultado = registrar_operacion(
                conn,
                tipo,
                canal,
                cuenta,
                monto,
                ContextoRegistro(
                    deps=adaptador.deps,
                    agencia=adaptador.agencia,
                    naturaleza=configurado["Naturaleza"],
                    cobros=cobros,
                    comision=comision,
                    contabilizar=lambda datos: adaptador.contabilizar(conn, datos),
                    registrar=registrar,
                    registrar_efectivo=lambda id_tx, _fecha, id_asiento: (
                        adaptador.registrar_efectivo(
                            conn, peticion, tipo, ingreso, id_tx, id_asiento
                        )
                    ),
                    finalizar=finalizar,
                ),
            )
            return resultado, False


def prevalidar(
    conn: Connection,
    tipo: str,
    canal: int,
    cuenta: int,
    monto: Decimal,
    contexto: ContextoOperacion[Any, Any],
) -> Prevalidacion:
    """Las mismas validaciones que `ejecutar_operacion`, sin registrar nada.

    Corre en una transacción que siempre se revierte: no numera, no registra la
    transacción ni rechazos, no mueve saldo ni efectivo, no activa la cuenta y no crea
    solicitudes de aprobación. Los errores son los mismos que devolvería la operación.
    """
    adaptador = contexto.adaptador
    peticion = contexto.peticion
    # Mismo orden que `ejecutar_operacion`: un ambiente sin el canal responde 501/503,
    # nunca 500.
    adaptador.deps.verificar_habilitadas()
    if cuenta <= 0 or monto <= 0:
        raise ValueError("Datos monetarios inválidos.")
    trx = conn.begin()
    try:
        peticion.fecha_hora = reloj(conn)
        canal = _canal_habilitado(conn, adaptador, peticion, canal)
        try:
            _, ingreso, requiere_aprobacion, autorizacion, _ = _validar(
                conn,
                adaptador,
                peticion,
                tipo,
                canal,
                cuenta,
                monto,
                prevalidacion=True,
            )
        except Rechazo as rechazo:
            raise rechazo.error from None
        comision = Decimal(str(autorizacion["Comision"] or 0))
        disponible = None if ingreso else repository.saldo_disponible(conn, cuenta)
        return Prevalidacion(
            comision=comision,
            total=monto if ingreso else monto + comision,
            requiere_autorizacion=requiere_aprobacion,
            activa_cuenta=ingreso
            and peticion.cuenta.get("Estado") == "PendienteDeposito",
            disponible=disponible,
            denominaciones_con_serie=adaptador.denominaciones_con_serie,
        )
    finally:
        trx.rollback()
