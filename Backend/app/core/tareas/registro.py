"""Registro de tareas programadas en código (E0-06). Cada código existe también en
`Sistema.Tarea` (descripción, programación, si admite ejecución manual y su ventana)."""

from app.core.tareas.ejecutor import Conteo, Tarea, TareaRechazada
from app.modules.clientes.tareas import TAREAS_CLIENTES

# Las de aprobaciones tienen su propio ejecutor (E0-08) con el mismo bloqueo y registro
APROBACIONES = ("APR_RECUPERACION", "APR_RESUMEN_ANTIGUAS", "APR_AUD_RELEVO")


def _archivos_huerfanos() -> Conteo:
    from app.modules.clientes.archivos_huerfanos import ejecutar

    return ejecutar()


def _atm06_recuperacion() -> Conteo:
    """Recuperación de cambios de PIN ATM-06 pendientes (antes, solo un web job suelto)."""
    from app.core.config.settings import get_settings
    from app.modules.atm.cambio_pin_worker import ejecutar_configurado

    if not get_settings().atm_pin_recovery_enabled:
        return Conteo()  # apagada por configuración: no cuenta como trabajo hecho
    if ejecutar_configurado() != 0:
        raise TareaRechazada("ATM06_RECUPERACION terminó con error")
    return Conteo(procesados=1)


def _vigilante() -> Conteo:
    from app.core.tareas.vigilante import vigilar

    return vigilar()


def _liberar_retenciones() -> Conteo:
    from app.modules.cuentas.retenciones_tarea import liberar_vencidas

    return liberar_vencidas()


def _inactividad_cuentas() -> Conteo:
    from app.modules.cuentas.inactividad import ejecutar

    return ejecutar()


def _verificar_integridad() -> Conteo:
    from app.modules.auditoria.integridad import tarea_verificar

    return tarea_verificar()


def _archivar_bitacora() -> Conteo:
    from app.modules.auditoria.integridad import tarea_archivar

    return tarea_archivar()


def _evaluar_alertas() -> Conteo:
    from app.modules.auditoria.alertas import tarea_evaluar

    return tarea_evaluar()


def _vencer_tarjetas() -> Conteo:
    from app.modules.tarjetas.tareas import vencer

    return vencer()


def _anular_tarjetas_no_retiradas() -> Conteo:
    from app.modules.tarjetas.tareas import anular_no_retiradas

    return anular_no_retiradas()


def _vencer_aprobaciones_credito() -> Conteo:
    from app.modules.creditos.vencimiento import ejecutar

    return ejecutar()


def _vencer_cuotas_credito() -> Conteo:
    from app.modules.creditos.vencimientos_cuotas import ejecutar

    return ejecutar()


def _debitar_cuota_credito() -> Conteo:
    from app.modules.creditos.debito_automatico import ejecutar

    return ejecutar()


def _devengar_mora_credito() -> Conteo:
    from sqlalchemy import text

    from app.core.database.db import get_engine
    from app.core.tareas.ejecutor import ejecutar as ejecutar_tarea
    from app.modules.creditos.mora import ejecutar

    with get_engine("seguridad").connect() as conn:
        activo = conn.execute(
            text(
                "SELECT 1 FROM Sistema.Tarea WHERE Codigo='CRE_DEBITO_AUTOMATICO' AND Estado='A'"
            )
        ).scalar_one_or_none()
    if activo and ejecutar_tarea(TAREAS["CRE_DEBITO_AUTOMATICO"]).errores:
        raise TareaRechazada(
            "El d?bito autom?tico debe concluir antes de calcular la mora."
        )
    return ejecutar()


def _devengar_interes_credito() -> Conteo:
    from app.modules.creditos.devengo_cierre import ejecutar

    return ejecutar()


TAREAS: dict[str, Tarea] = {
    **TAREAS_CLIENTES,
    "CRE_VENCER_APROBACIONES": Tarea(
        "CRE_VENCER_APROBACIONES", _vencer_aprobaciones_credito
    ),
    "CRE_CUOTAS_VENCIDAS": Tarea("CRE_CUOTAS_VENCIDAS", _vencer_cuotas_credito),
    "CRE_DEBITO_AUTOMATICO": Tarea("CRE_DEBITO_AUTOMATICO", _debitar_cuota_credito),
    "CRE_MORA": Tarea("CRE_MORA", _devengar_mora_credito),
    "CRE_DEVENGO": Tarea("CRE_DEVENGO", _devengar_interes_credito),
    "CLI_ARCHIVOS_HUERFANOS": Tarea("CLI_ARCHIVOS_HUERFANOS", _archivos_huerfanos),
    "ATM06_RECUPERACION": Tarea("ATM06_RECUPERACION", _atm06_recuperacion),
    "SIS_VIGILANTE": Tarea("SIS_VIGILANTE", _vigilante),
    "CTA_LIBERAR_RETENCIONES": Tarea("CTA_LIBERAR_RETENCIONES", _liberar_retenciones),
    "CTA_INACTIVIDAD": Tarea("CTA_INACTIVIDAD", _inactividad_cuentas),
    "AUD_VERIFICAR_INTEGRIDAD": Tarea(
        "AUD_VERIFICAR_INTEGRIDAD", _verificar_integridad
    ),
    "AUD_ARCHIVAR": Tarea("AUD_ARCHIVAR", _archivar_bitacora),
    "AUD_EVALUAR_ALERTAS": Tarea("AUD_EVALUAR_ALERTAS", _evaluar_alertas),
    "TAR_VENCER": Tarea("TAR_VENCER", _vencer_tarjetas),
    "TAR_ANULAR_NO_RETIRADAS": Tarea(
        "TAR_ANULAR_NO_RETIRADAS", _anular_tarjetas_no_retiradas
    ),
}


def codigos() -> list[str]:
    return sorted([*TAREAS, *APROBACIONES])
