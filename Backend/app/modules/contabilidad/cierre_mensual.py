"""E4-07 (#385) · Cierre mensual con aprobación (CON-CIERRE-MENSUAL en E0-08).

- `consultar`: el estado del mes, sus precondiciones y la solicitud en curso, sin
  escribir nada.
- `solicitar`: valida el mes y sus precondiciones y crea la solicitud; 202. Si una
  precondición falla no se crea nada: 409 PERIODO_ANTERIOR_ABIERTO o
  PERIODO_CON_PENDIENTES, con `bloqueos`.
- Al aprobarse (otra persona con con-plantilla-aprobar), `cerrar` corre en la
  transacción de E0-08: toma el applock de contabilización, vuelve a verificar y
  llama a usp_CerrarPeriodo, que verifica todo otra vez en la base. Un mes cerrado no
  se reabre nunca (trigger trg_PeriodoContable_Cierre, 56001).

Precondiciones (registro ampliable, `registrar_paso`; los pasos mensuales de cartera
de E9-14 se agregan aquí):
- MESES_ANTERIORES: ningún mes anterior ABIERTO, salvo los anteriores al sistema (con
  días contables previos al primer día cerrado: nunca se podrán cerrar).
- DIAS_SIN_CERRAR: cada día contable del mes tiene fila CERRADO en CierreDiario.
- ASIENTOS_SIN_CONTABILIZAR: ningún asiento del mes en BORRADOR o PENDIENTE_APROBACION.
- ASIENTOS_DESCUADRADOS: los asientos contabilizados cuadran con sus líneas.
"""

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from fastapi import HTTPException
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.core.api.errors import problema, traducir_error_bd
from app.core.config.settings import get_settings
from app.core.security import audit
from app.core.security.auth import Usuario
from app.core.security.operador import auditar
from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.contabilidad import cierre_mensual_repository as repo
from app.modules.contabilidad import repository
from app.modules.contabilidad.cierre_diario import Resultado, _por_conteo

CODIGO = "CON-CIERRE-MENSUAL"
TIPO_OBJETIVO = "PeriodoContable"
TABLA = "Contabilidad.PeriodoContable"
# Igual que Seguridad.TransaccionesInterfaz (migración seguridad 202612031210)
ROLES = frozenset({"CONTADOR", "ADMIN", "SUPERVISOR"})
# Permiso de aprobación contable ya existente (asientos manuales, CON-PLANTILLA, CON-MAPEO)
PERMISO_APROBACION = "con-plantilla-aprobar"
_PASO_ANTERIORES = "MESES_ANTERIORES"


@dataclass(frozen=True)
class Mes:
    """El mes contable que se evalúa o se cierra."""

    anio: int
    mes: int

    @property
    def id(self) -> str:
        return f"{self.anio:04d}-{self.mes:02d}"

    @property
    def desde(self) -> date:
        return date(self.anio, self.mes, 1)

    @property
    def hasta(self) -> date:
        siguiente = (
            date(self.anio + 1, 1, 1)
            if self.mes == 12
            else date(self.anio, self.mes + 1, 1)
        )
        return date.fromordinal(siguiente.toordinal() - 1)


@dataclass(frozen=True)
class PasoMes:
    codigo: str
    nombre: str
    verificar: Callable[[Connection, Mes], Resultado]


# ---------------------------------------------------------------------------
# Precondiciones
# ---------------------------------------------------------------------------


def _meses_anteriores(conn: Connection, mes: Mes) -> Resultado:
    abiertos = repo.meses_anteriores_abiertos(conn, mes.anio, mes.mes)
    if not abiertos:
        return Resultado("OK", 0, "No hay meses anteriores abiertos.")
    return Resultado(
        "FALLIDO",
        len(abiertos),
        f"{len(abiertos)} mes(es) anterior(es) abierto(s): {', '.join(abiertos)}.",
    )


def _dias_sin_cerrar(conn: Connection, mes: Mes) -> Resultado:
    dias = repo.dias_del_mes(conn, mes.desde, mes.hasta)
    if dias["contables"] == 0:
        return Resultado(
            "FALLIDO", 0, "El calendario no tiene días contables en el mes."
        )
    if dias["sin_cerrar"] == 0:
        return Resultado("OK", 0, "Todos los días contables del mes están cerrados.")
    primero = dias["primero_sin_cerrar"]
    desde = f" (el primero, {primero.isoformat()})" if primero else ""
    return Resultado(
        "FALLIDO",
        dias["sin_cerrar"],
        f"{dias['sin_cerrar']} día(s) contable(s) sin cerrar{desde}.",
    )


def _asientos_sin_contabilizar(conn: Connection, mes: Mes) -> Resultado:
    return _por_conteo(
        repo.asientos_sin_contabilizar(conn, mes.anio, mes.mes),
        "No hay asientos del mes en borrador ni pendientes de aprobación.",
        lambda n: f"{n} asiento(s) del mes en borrador o pendiente(s) de aprobación.",
    )


def _asientos_descuadrados(conn: Connection, mes: Mes) -> Resultado:
    return _por_conteo(
        repo.asientos_descuadrados(conn, mes.anio, mes.mes),
        "Los asientos contabilizados del mes cuadran con sus líneas.",
        lambda n: f"{n} asiento(s) contabilizado(s) que no cuadran con sus líneas.",
    )


def _cartera_completada(conn: Connection, mes: Mes) -> Resultado:
    completo = conn.execute(
        text("""
        SELECT 1 FROM Credito.CreditoCorteMensual
        WHERE Anio=:anio AND Mes=:mes
    """),
        {"anio": mes.anio, "mes": mes.mes},
    ).scalar_one_or_none()
    if not completo:
        return Resultado(
            "FALLIDO", 1, "Falta completar bandas y calificación de cartera."
        )
    return Resultado("OK", 0, "El corte de cartera está conciliado.")


PASOS: list[PasoMes] = [
    PasoMes(_PASO_ANTERIORES, "Meses anteriores cerrados", _meses_anteriores),
    PasoMes("DIAS_SIN_CERRAR", "Días contables cerrados", _dias_sin_cerrar),
    PasoMes(
        "ASIENTOS_SIN_CONTABILIZAR",
        "Asientos en borrador o pendientes",
        _asientos_sin_contabilizar,
    ),
    PasoMes(
        "ASIENTOS_DESCUADRADOS",
        "Asientos que no cuadran con sus líneas",
        _asientos_descuadrados,
    ),
]


if get_settings().e914_cierre_mensual:
    PASOS.append(
        PasoMes(
            "CRE_CORTE_MENSUAL", "Bandas y provisión de cartera", _cartera_completada
        )
    )


def registrar_paso(paso: PasoMes) -> None:
    """Agrega una precondición al cierre mensual (por ejemplo, un paso de cartera de
    E9-14). Se ejecuta después de las existentes, en el orden de registro."""
    if any(p.codigo == paso.codigo for p in PASOS):
        raise ValueError(f"El paso {paso.codigo} ya está registrado.")
    PASOS.append(paso)


def ejecutar_pasos(conn: Connection, mes: Mes) -> list[dict[str, Any]]:
    """Corre todas las precondiciones (no se detiene en la primera que falla, para
    informar la lista completa), en el orden del registro."""
    resultados = []
    for paso in PASOS:
        resultado = paso.verificar(conn, mes)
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


def _fallidos(pasos: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [p for p in pasos if p["estado"] == "FALLIDO"]


def error_precondiciones(fallidos: list[dict[str, Any]]) -> HTTPException:
    """409 con una línea por paso fallido. Si un mes anterior sigue abierto, ese
    código manda (criterio 3 del #385)."""
    bloqueos = [f"{p['codigo']}: {p['detalle']}" for p in fallidos]
    if any(p["codigo"] == _PASO_ANTERIORES for p in fallidos):
        return problema(
            409,
            "PERIODO_ANTERIOR_ABIERTO",
            "Hay un mes anterior abierto: ciérrelo primero.",
            bloqueos=bloqueos,
        )
    return problema(
        409,
        "PERIODO_CON_PENDIENTES",
        "El mes no se puede cerrar: revise las precondiciones pendientes.",
        bloqueos=bloqueos,
    )


# ---------------------------------------------------------------------------
# Mes y objetivo de E0-08
# ---------------------------------------------------------------------------

_ID_RE = re.compile(r"^(\d{4})-(\d{2})$")


def objetivo_periodo(mes: Mes) -> Objetivo:
    """El período es de toda la cooperativa: sin agencia."""
    return Objetivo(TIPO_OBJETIVO, mes.id, None)


def mes_de_objetivo(objetivo: Objetivo) -> Mes:
    coincide = _ID_RE.fullmatch(objetivo.id) if objetivo.tipo == TIPO_OBJETIVO else None
    if coincide is None or not 1 <= int(coincide.group(2)) <= 12:
        raise problema(422, "OBJETIVO_INVALIDO", "El período no es válido.")
    return Mes(int(coincide.group(1)), int(coincide.group(2)))


def _no_encontrado() -> HTTPException:
    return problema(
        404, "PERIODO_NO_ENCONTRADO", "El período contable no está registrado."
    )


def _ya_cerrado() -> HTTPException:
    return problema(409, "PERIODO_YA_CERRADO", "El período contable ya está cerrado.")


def _periodo_abierto(
    conn: Connection, mes: Mes, *, bloquear: bool = False
) -> dict[str, Any]:
    fila = repo.periodo(conn, mes.anio, mes.mes, bloquear=bloquear)
    if fila is None:
        raise _no_encontrado()
    if fila["estado"] != "ABIERTO":
        raise _ya_cerrado()
    return fila


def _exigir_precondiciones(conn: Connection, mes: Mes) -> list[dict[str, Any]]:
    pasos = ejecutar_pasos(conn, mes)
    if fallidos := _fallidos(pasos):
        raise error_precondiciones(fallidos)
    return pasos


def _huella(mes: Mes, periodo: dict[str, Any] | None) -> str:
    estado = periodo["estado"] if periodo else None
    return hashlib.sha256(
        json.dumps({"periodo": mes.id, "estado": estado}, sort_keys=True).encode()
    ).hexdigest()


# ---------------------------------------------------------------------------
# Consulta y solicitud
# ---------------------------------------------------------------------------


def consultar(conn: Connection, mes: Mes, organizacion: str | None) -> dict[str, Any]:
    """GET .../cierre: estado del mes, precondiciones y solicitud en curso.

    Un mes cerrado no muestra precondiciones (ya no aplican)."""
    with conn.begin():
        fila = repo.periodo(conn, mes.anio, mes.mes)
        if fila is None:
            raise _no_encontrado()
        abierto = fila["estado"] == "ABIERTO"
        pasos = ejecutar_pasos(conn, mes) if abierto else []
    solicitud = (
        repo.solicitud_en_curso(organizacion, CODIGO, TIPO_OBJETIVO, mes.id)
        if abierto and organizacion
        else None
    )
    return {
        "anio": mes.anio,
        "mes": mes.mes,
        "estado": fila["estado"],
        "fecha_cierre": fila["fecha_cierre"],
        "puede_solicitar": abierto and not _fallidos(pasos) and solicitud is None,
        "pasos": pasos,
        "solicitud": solicitud,
    }


def _registrar_bloqueo(
    usuario: Usuario, ip: str, mes: Mes, fallidos: list[dict[str, Any]]
) -> None:
    """CON_CIERRE_MENSUAL_BLOQUEADO, best-effort: no se escribió nada."""
    codigos = ",".join(p["codigo"] for p in fallidos)
    audit.registrar(
        audit.EventoAuditoria(
            accion="CON_CIERRE_MENSUAL_BLOQUEADO",
            tabla=TABLA,
            id_registro=mes.id,
            resultado="Fallido",
            usuario=None,
            ip=ip,
            descripcion=f"usuario={usuario.id_usuario} periodo={mes.id} pasos={codigos}",
            roles=usuario.roles_texto(),
            agencia=usuario.id_agencia,
            sesion=usuario.id_sesion,
            sujeto=usuario.id_usuario,
        )
    )


def solicitar(
    conn: Connection,
    mes: Mes,
    usuario: Usuario,
    ip: str,
    contexto: ContextoAuditoria,
) -> dict[str, Any]:
    """POST .../cierre: crea la solicitud CON-CIERRE-MENSUAL; 202.

    Raises:
        HTTPException 404 PERIODO_NO_ENCONTRADO
        HTTPException 403 SIN_PERMISO
        HTTPException 409 PERIODO_YA_CERRADO, PERIODO_ANTERIOR_ABIERTO,
            PERIODO_CON_PENDIENTES (con `bloqueos`), SOLICITUD_YA_PENDIENTE
    """
    from app.modules.aprobaciones import router as aprobaciones
    from app.modules.aprobaciones.servicio import Servicio
    from app.modules.contabilidad.service import ahora_ecuador

    actor = aprobaciones.actual(usuario)
    objetivo = objetivo_periodo(mes)
    with auditar(
        "CON_CIERRE_MENSUAL_SOLICITADO",
        TABLA,
        usuario,
        ip,
        "estado=ABIERTO",
        mes.id,
    ) as auditado:
        Servicio.puede_solicitar(actor, OPERACION_CIERRE_MENSUAL, objetivo)
        with conn.begin():
            _periodo_abierto(conn, mes)
            fallidos = _fallidos(ejecutar_pasos(conn, mes))
        if fallidos:
            # Nada escrito: la solicitud queda auditada como Fallido con el código
            _registrar_bloqueo(usuario, ip, mes, fallidos)
            raise error_precondiciones(fallidos)
        id_solicitud = aprobaciones.servicio().solicitar(
            actor,
            CODIGO,
            objetivo,
            {"anio": mes.anio, "mes": mes.mes},
            ahora_ecuador().date(),
            contexto,
        )
        auditado.detalle = f"solicitud={id_solicitud}"
    return {"id_solicitud": id_solicitud}


# ---------------------------------------------------------------------------
# Aprobación (E0-08)
# ---------------------------------------------------------------------------


class AprobacionCierreMensual:
    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        """Al crear la solicitud: el mes sigue ABIERTO y cumple las precondiciones."""
        mes = mes_de_objetivo(objetivo)
        periodo = _periodo_abierto(conn, mes)
        _exigir_precondiciones(conn, mes)
        return Plan(
            {"anio": mes.anio, "mes": mes.mes},
            {"periodo": mes.id, "estado": "ABIERTO"},
            {"periodo": mes.id, "estado": "CERRADO"},
            _huella(mes, periodo),
        )

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        mes = mes_de_objetivo(objetivo)
        return _huella(mes, repo.periodo(conn, mes.anio, mes.mes))

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        raise RuntimeError("El cierre mensual requiere un aprobador acreditado.")


# Errores de usp_CerrarPeriodo y del trigger del período -> códigos del contrato
_DB_NUMERO_RE = re.compile(r"\((\d+)\) \(SQL\w+\)")
_PENDIENTES_BD = {
    51505: "DIAS_SIN_CERRAR",
    56013: "DIAS_SIN_CERRAR",
    51506: "ASIENTOS_SIN_CONTABILIZAR",
    56002: "ASIENTOS_SIN_CONTABILIZAR",
    51504: "ASIENTOS_DESCUADRADOS",
}


def error_bd(exc: DBAPIError) -> HTTPException:
    numeros = {int(n) for n in _DB_NUMERO_RE.findall(str(exc.orig))}
    if 51501 in numeros:
        return _no_encontrado()
    if numeros & {51502, 56001}:
        return _ya_cerrado()
    if 51503 in numeros:
        return problema(
            409,
            "PERIODO_ANTERIOR_ABIERTO",
            "Hay un mes anterior abierto: ciérrelo primero.",
            bloqueos=[_PASO_ANTERIORES],
        )
    if pendientes := sorted({c for n, c in _PENDIENTES_BD.items() if n in numeros}):
        return problema(
            409,
            "PERIODO_CON_PENDIENTES",
            "El mes no se puede cerrar: revise las precondiciones pendientes.",
            bloqueos=pendientes,
        )
    return traducir_error_bd(exc)


def cerrar(conn: Connection, objetivo: Objetivo, aprobador: int) -> None:
    """Aplica la aprobación en la transacción de E0-08: todo o nada.

    El applock de contabilización (exclusivo) espera a que terminen el motor, bóveda,
    el cierre diario y las aprobaciones de asientos, y los detiene hasta el commit.
    Con él tomado vuelve a verificar el mes (pudo cambiar desde la solicitud) y llama a
    usp_CerrarPeriodo con el aprobador como CerradoPor. Si algo falla, E0-08 revierte
    y la solicitud queda Fallida; el mes sigue ABIERTO y se puede pedir de nuevo.
    """
    mes = mes_de_objetivo(objetivo)
    try:
        repository.bloquear_contabilizacion(conn)
        _periodo_abierto(conn, mes, bloquear=True)
        _exigir_precondiciones(conn, mes)
        repo.cerrar_periodo(conn, mes.anio, mes.mes, aprobador)
    except DBAPIError as exc:
        raise error_bd(exc) from None


OPERACION_CIERRE_MENSUAL = Operacion(
    CODIGO,
    TIPO_OBJETIVO,
    "cooperativa",
    ROLES,
    PERMISO_APROBACION,
    AprobacionCierreMensual(),
    tabla_auditada=TABLA,
    evento_ejecucion="CON_CIERRE_MENSUAL",
    solicitud_directa=False,
    aplicar_con_aprobador=cerrar,
)
