"""E4-06 (#384), PR 2 · Cierre diario (alcance mínimo).

- `pendiente`: el día que toca cerrar y sus verificaciones, solo lectura.
- `cerrar`: en una sola transacción, con el día reservado (las operaciones nuevas pasan
  al siguiente) y el applock de contabilización tomado, valida el día y su orden, corre
  las verificaciones y, si todas pasan, inserta el día directamente como CERRADO con sus
  totales. Sin EN_CIERRE por ahora: si algo falla, la transacción no deja nada escrito.
  EN_CIERRE (con reintento) llegará con los pasos que escriben asientos (devengos E6-13
  y E9-13).

Orden de los días: con la tabla vacía, el primer cierre puede ser cualquier día
contable pasado; después, cada cierre exige que estén cerrados los días contables
entre el último cerrado y el que se cierra (409 DIA_ANTERIOR_ABIERTO). Los días
anteriores al primer cierre se consideran anteriores al sistema. No se cierra el día
en curso; los días no contables no se cierran ni bloquean el orden.

Las verificaciones forman un registro ampliable (`PASOS`, `registrar_paso`): un paso
recibe la conexión y el día, y devuelve OK, FALLIDO o NO_DISPONIBLE (la vista o tabla
que usa no existe en esta base; no bloquea). Un paso puede traer además `aplicar`, la
parte que escribe (por ejemplo, los asientos del Seguro de Depósitos, E4-09). `aplicar`
solo corre en `cerrar`, nunca en `pendiente`: después de que todas las verificaciones
pasan y antes de calcular los totales del día, dentro de la misma transacción. Si
`aplicar` falla, no queda nada escrito (ni el cierre ni sus asientos). Diferidos: efectivo por custodio,
conciliación de efectivo y solicitudes pendientes (los totales de efectivo quedan
NULL).
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Literal

from fastapi import HTTPException
from sqlalchemy import Connection
from sqlalchemy.exc import DBAPIError

from app.core.api.errors import problema, traducir_error_bd
from app.core.config.settings import get_settings
from app.core.security import audit
from app.core.security.auth import Usuario
from app.core.security.operador import auditar
from app.modules.contabilidad import cierre_diario_repository as repo
from app.modules.contabilidad import repository
from app.modules.contabilidad.service import ahora_ecuador, resolver_id_fecha_contable

_TABLA = "Contabilidad.CierreDiario"
_DB_NUMERO_RE_DUPLICADO = ("(2627)", "(2601)")

Estado = Literal["OK", "FALLIDO", "NO_DISPONIBLE"]


@dataclass(frozen=True)
class Dia:
    """El día contable que se evalúa o se cierra."""

    id_fecha_contable: int
    fecha: date


@dataclass(frozen=True)
class Resultado:
    estado: Estado
    cantidad: int | None
    detalle: str


@dataclass(frozen=True)
class ContextoCierre:
    """Quién cierra el día: lo necesitan los pasos que escriben (asientos y eventos)."""

    usuario: Usuario
    actor: int
    ip: str


@dataclass(frozen=True)
class Paso:
    codigo: str
    nombre: str
    verificar: Callable[[Connection, Dia], Resultado]
    # La parte que escribe; solo la corre `cerrar` (ver el docstring del módulo)
    aplicar: Callable[[Connection, Dia, ContextoCierre], None] | None = None


def _por_conteo(
    cantidad: int | None, ok: str, fallido: Callable[[int], str]
) -> Resultado:
    """Resultado de un paso que cuenta filas: 0 = OK; None = NO_DISPONIBLE."""
    if cantidad is None:
        return Resultado(
            "NO_DISPONIBLE", None, "La verificación no está disponible en esta base."
        )
    if cantidad == 0:
        return Resultado("OK", 0, ok)
    return Resultado("FALLIDO", cantidad, fallido(cantidad))


def _transacciones_sin_asiento(conn: Connection, dia: Dia) -> Resultado:
    return _por_conteo(
        repo.transacciones_sin_asiento(conn, dia.id_fecha_contable),
        "Todas las transacciones del día tienen asiento.",
        lambda n: f"{n} transacción(es) del día sin asiento.",
    )


def _jornadas_abiertas(conn: Connection, dia: Dia) -> Resultado:
    return _por_conteo(
        repo.jornadas_abiertas(conn, dia.fecha),
        "No hay jornadas de caja abiertas del día o anteriores.",
        lambda n: f"{n} jornada(s) de caja abierta(s) del día o de días anteriores.",
    )


def _asientos_sin_contabilizar(conn: Connection, dia: Dia) -> Resultado:
    return _por_conteo(
        repo.asientos_sin_contabilizar(conn, dia.id_fecha_contable),
        "No hay asientos del día en borrador ni pendientes de aprobación.",
        lambda n: f"{n} asiento(s) del día en borrador o pendiente(s) de aprobación.",
    )


def _retenidos(conn: Connection, dia: Dia) -> Resultado:
    return _por_conteo(
        repo.retenidos_descuadrados(conn),
        "El saldo retenido coincide con las retenciones activas.",
        lambda n: (
            f"{n} cuenta(s) con saldo retenido distinto de sus retenciones activas."
        ),
    )


def _cuadre(conn: Connection, dia: Dia) -> Resultado:
    """Los débitos y créditos contabilizados del día suman lo mismo (lo exige también
    CK_CierreDiario_Cuadre al registrar el cierre)."""
    totales = repo.totales_del_dia(conn, dia.id_fecha_contable)
    if totales["total_debitos"] == totales["total_creditos"]:
        return Resultado("OK", 0, "Los débitos y créditos del día cuadran.")
    return Resultado("FALLIDO", 1, "Los débitos y créditos del día no cuadran.")


def _verificar_devengo_creditos(conn: Connection, dia: Dia) -> Resultado:
    from app.modules.creditos.devengo_cierre import verificar

    return verificar(conn, dia)


def _aplicar_devengo_creditos(
    conn: Connection, dia: Dia, contexto: ContextoCierre
) -> None:
    from app.modules.creditos.devengo_cierre import aplicar

    aplicar(conn, dia, contexto)


def _verificar_intereses_ahorro(conn: Connection, dia: Dia) -> Resultado:
    from app.modules.cuentas.intereses import verificar

    return verificar(conn, dia)


def _aplicar_intereses_ahorro(
    conn: Connection, dia: Dia, contexto: ContextoCierre
) -> None:
    from app.modules.cuentas.intereses import aplicar

    aplicar(conn, dia, contexto)


def _aplicar_cartera_mensual(
    conn: Connection, dia: Dia, contexto: ContextoCierre
) -> None:
    from app.modules.creditos.cartera_mensual import completar

    completar(conn, dia.fecha, dia.id_fecha_contable, contexto.actor)


PASOS: list[Paso] = [
    Paso(
        "TRANSACCIONES_SIN_ASIENTO",
        "Transacciones sin asiento",
        _transacciones_sin_asiento,
    ),
    Paso("JORNADAS_ABIERTAS", "Jornadas de caja abiertas", _jornadas_abiertas),
    Paso(
        "ASIENTOS_SIN_CONTABILIZAR",
        "Asientos en borrador o pendientes",
        _asientos_sin_contabilizar,
    ),
    Paso("RETENIDOS", "Saldo retenido (E6-05)", _retenidos),
    Paso("CUADRE_DEL_DIA", "Cuadre de débitos y créditos", _cuadre),
]
if get_settings().e913_devengo_cierre:
    PASOS.append(
        Paso(
            "CRE_DEVENGO",
            "Devengo ordinario de créditos",
            _verificar_devengo_creditos,
            _aplicar_devengo_creditos,
        )
    )

if get_settings().e613_inicio_devengo is not None:
    PASOS.append(
        Paso(
            "CTA_INTERESES_AHORRO",
            "Devengo y capitalización de intereses de ahorro",
            _verificar_intereses_ahorro,
            _aplicar_intereses_ahorro,
        )
    )

if get_settings().e914_cierre_mensual:
    PASOS.append(
        Paso(
            "CRE_CORTE_MENSUAL",
            "Corte de cartera al fin de mes",
            lambda *_: Resultado("OK", 0, "Validación en el corte transaccional."),
            _aplicar_cartera_mensual,
        )
    )


def registrar_paso(paso: Paso) -> None:
    """Agrega una verificación al cierre (por ejemplo, un devengo o el efectivo por
    custodio). Se ejecuta después de las existentes, en el orden de registro."""
    if any(p.codigo == paso.codigo for p in PASOS):
        raise ValueError(f"El paso {paso.codigo} ya está registrado.")
    PASOS.append(paso)


def ejecutar_pasos(conn: Connection, dia: Dia) -> list[dict[str, Any]]:
    """Corre todas las verificaciones (no se detiene en la primera que falla, para
    informar la lista completa) y devuelve su resultado en el orden del registro."""
    resultados = []
    for paso in PASOS:
        resultado = paso.verificar(conn, dia)
        resultados.append(
            {
                "codigo": paso.codigo,
                "nombre": paso.nombre,
                "estado": resultado.estado,
                "cantidad": resultado.cantidad,
                "detalle": resultado.detalle,
            }
        )
    return resultados


def aplicar_pasos(conn: Connection, dia: Dia, contexto: ContextoCierre) -> None:
    """Corre la parte que escribe de cada paso, en el orden del registro. Solo desde
    `cerrar`, con todas las verificaciones en OK o NO_DISPONIBLE."""
    for paso in PASOS:
        if paso.aplicar is not None:
            paso.aplicar(conn, dia, contexto)


# ---------------------------------------------------------------------------
# Día a cerrar y orden
# ---------------------------------------------------------------------------


def _fecha_vigente(conn: Connection) -> date:
    """Fecha del día contable en curso (regla de corte de AC-02)."""
    id_vigente = resolver_id_fecha_contable(conn, ahora_ecuador())
    vigente = repository.obtener_por_id(conn, id_vigente)
    if vigente is None:
        raise problema(
            500,
            "CALENDARIO_SIN_FECHA",
            "El calendario contable no tiene fechas cargadas para este período",
        )
    return vigente["fecha"]


def _inicio_mes_anterior(fecha: date) -> date:
    """El día 1 del mes anterior al de `fecha`."""
    return (fecha.replace(day=1) - timedelta(days=1)).replace(day=1)


def _dia_terminado(conn: Connection, fecha: date) -> Dia:
    """El día pedido, si es contable y ya terminó. No bloquea nada: comprobado antes
    de reservar el día, un intento de cerrar el día en curso no desvía a nadie."""
    fila = repo.dia_por_fecha(conn, fecha)
    if fila is None:
        raise problema(
            404, "FECHA_NO_ENCONTRADA", "La fecha no está en el calendario contable."
        )
    if not fila["es_dia_contable"]:
        raise problema(409, "DIA_NO_CONTABLE", "Los días no contables no se cierran.")
    if fecha >= _fecha_vigente(conn):
        raise problema(
            409, "DIA_EN_CURSO", "Solo se cierran días contables ya terminados."
        )
    return Dia(fila["id_fecha_contable"], fila["fecha"])


def _validar_dia(conn: Connection, fecha: date) -> Dia:
    """Reglas del día pedido y del orden. Raises 404/409 con códigos fijos."""
    dia = _dia_terminado(conn, fecha)
    if repo.bloquear_dia(conn, dia.id_fecha_contable) is not None:
        raise problema(409, "DIA_YA_CERRADO", "El día contable ya está cerrado.")
    ultimo = repo.ultimo_cerrado(conn)
    if ultimo is not None:
        if fecha < ultimo["fecha"]:
            raise problema(
                409,
                "DIA_ANTERIOR_AL_INICIO",
                "El día es anterior al último cierre y ya no se cierra.",
            )
        if repo.hay_dia_abierto_entre(conn, ultimo["fecha"], fecha):
            raise problema(
                409,
                "DIA_ANTERIOR_ABIERTO",
                "Cierre primero los días contables anteriores.",
            )
    return dia


def pendiente(conn: Connection) -> dict[str, Any]:
    """El día que toca cerrar y el resultado de sus verificaciones (solo lectura).

    Con cierres previos: el primer día contable posterior al último cerrado. En el
    primer cierre: el primer día contable del mes anterior al vigente (o del vigente, si
    el anterior no está ABIERTO), porque los días anteriores al primer cierre ya no se
    cierran y el cierre mensual exige todos los del mes. No se parte del mes ABIERTO más
    antiguo: los meses previos al sistema pueden seguir abiertos y no bloquean el cierre
    mensual. Sin meses abiertos: el último día contable anterior al vigente. Ninguno si
    ese día no es anterior al vigente.
    """
    with conn.begin():
        vigente = _fecha_vigente(conn)
        ultimo = repo.ultimo_cerrado(conn)
        candidato = (
            repo.siguiente_dia_contable(conn, ultimo["fecha"])
            if ultimo is not None
            else repo.primer_dia_contable_abierto(
                conn, _inicio_mes_anterior(vigente), vigente
            )
            or repo.ultimo_dia_contable_antes(conn, vigente)
        )
        base = {
            "primer_cierre": ultimo is None,
            "ultimo_cerrado": ultimo["fecha"] if ultimo else None,
        }
        if candidato is None or candidato["fecha"] >= vigente:
            return {
                **base,
                "fecha": None,
                "id_fecha_contable": None,
                "puede_cerrar": False,
                "pasos": [],
            }
        dia = Dia(candidato["id_fecha_contable"], candidato["fecha"])
        pasos = ejecutar_pasos(conn, dia)
    return {
        **base,
        "fecha": dia.fecha,
        "id_fecha_contable": dia.id_fecha_contable,
        "puede_cerrar": not any(p["estado"] == "FALLIDO" for p in pasos),
        "pasos": pasos,
    }


# ---------------------------------------------------------------------------
# Cierre
# ---------------------------------------------------------------------------


def _bloqueos(fallidos: list[dict[str, Any]]) -> list[str]:
    return [f"{p['codigo']}: {p['detalle']}" for p in fallidos]


def _registrar_bloqueo(
    usuario: Usuario, ip: str, dia: Dia, fallidos: list[dict[str, Any]]
) -> None:
    """CON_CIERRE_BLOQUEADO, best-effort: la transacción no escribió nada."""
    codigos = ",".join(p["codigo"] for p in fallidos)
    audit.registrar(
        audit.EventoAuditoria(
            accion="CON_CIERRE_BLOQUEADO",
            tabla=_TABLA,
            id_registro=str(dia.id_fecha_contable),
            resultado="Fallido",
            usuario=None,
            ip=ip,
            descripcion=(
                f"usuario={usuario.id_usuario} fecha={dia.fecha.isoformat()}"
                f" pasos={codigos}"
            ),
            roles=usuario.roles_texto(),
            agencia=usuario.id_agencia,
            sesion=usuario.id_sesion,
            sujeto=usuario.id_usuario,
        )
    )


def _error_bd_cierre(exc: DBAPIError) -> HTTPException:
    """Clave duplicada: otro cierre del mismo día ganó la carrera."""
    original = str(exc.orig)
    if any(numero in original for numero in _DB_NUMERO_RE_DUPLICADO):
        return problema(409, "DIA_YA_CERRADO", "El día contable ya está cerrado.")
    return traducir_error_bd(exc)


def cerrar(
    conn: Connection, usuario: Usuario, actor: int, ip: str, fecha: date
) -> dict[str, Any]:
    """Cierra el día contable `fecha`; 201 con el registro y los pasos.

    Primero reserva el día: espera a las operaciones que ya lo fijaron y las que llegan
    desde ese momento toman el siguiente día contable (`fijar_fecha_contable`). Después,
    el applock de contabilización (exclusivo) espera a que terminen el motor, bóveda y
    las aprobaciones de asientos en curso, y las detiene hasta el commit. Un asiento que
    aun así llegue a este día recibe 56110 del trigger trg_AsientoContable_DiaCerrado.

    Raises:
        HTTPException 404 FECHA_NO_ENCONTRADA
        HTTPException 409 DIA_NO_CONTABLE, DIA_EN_CURSO, DIA_YA_CERRADO,
            DIA_ANTERIOR_AL_INICIO, DIA_ANTERIOR_ABIERTO
        HTTPException 409 CIERRE_BLOQUEADO con `bloqueos` (un paso FALLIDO por línea)
    """
    bloqueo: tuple[Dia, list[dict[str, Any]]] | None = None
    respuesta: dict[str, Any] = {}
    with auditar(
        "CON_CIERRE_DIARIO",
        _TABLA,
        usuario,
        ip,
        f"fecha={fecha.isoformat()}",
        solo_fallos=True,
    ) as auditado:
        try:
            with conn.begin():
                reservado = _dia_terminado(conn, fecha)
                repository.bloquear_dia_contable(conn, reservado.id_fecha_contable)
                repository.bloquear_contabilizacion(conn)
                dia = _validar_dia(conn, fecha)
                auditado.id_registro = str(dia.id_fecha_contable)
                pasos = ejecutar_pasos(conn, dia)
                fallidos = [p for p in pasos if p["estado"] == "FALLIDO"]
                if fallidos:
                    # Nada escrito: la transacción termina sin cambios y suelta el
                    # applock; el 409 se lanza fuera de la auditoría del cierre.
                    bloqueo = (dia, fallidos)
                else:
                    # Lo que escriben los pasos entra en los totales del día
                    aplicar_pasos(conn, dia, ContextoCierre(usuario, actor, ip))
                    totales = repo.totales_del_dia(conn, dia.id_fecha_contable)
                    registro = repo.insertar_cierre(
                        conn,
                        {
                            "id": dia.id_fecha_contable,
                            "actor": actor,
                            "numero_asientos": totales["numero_asientos"],
                            "total_debitos": totales["total_debitos"],
                            "total_creditos": totales["total_creditos"],
                        },
                    )
                    auditado.detalle = (
                        f"asientos={totales['numero_asientos']}"
                        f" debitos={totales['total_debitos']}"
                        f" creditos={totales['total_creditos']}"
                    )
                    auditado.confirmar(conn)
                    respuesta = {
                        "id_fecha_contable": dia.id_fecha_contable,
                        "fecha": dia.fecha,
                        "estado": "CERRADO",
                        "fecha_cierre": registro["fecha_cierre"],
                        "numero_asientos": totales["numero_asientos"],
                        "total_debitos": totales["total_debitos"],
                        "total_creditos": totales["total_creditos"],
                        "pasos": pasos,
                    }
        except DBAPIError as exc:
            raise _error_bd_cierre(exc) from None
    if bloqueo is not None:
        dia, fallidos = bloqueo
        _registrar_bloqueo(usuario, ip, dia, fallidos)
        raise problema(
            409,
            "CIERRE_BLOQUEADO",
            "El día no se puede cerrar: revise las verificaciones fallidas.",
            bloqueos=_bloqueos(fallidos),
        )
    return respuesta
