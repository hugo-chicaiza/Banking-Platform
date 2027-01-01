"""Registro de tareas programadas en código (E0-06). Cada código existe también en
`Sistema.Tarea` (descripción, programación, si admite ejecución manual y su ventana)."""

from collections.abc import Callable

from app.core.tareas.cadencia import Cadencia, anual, cada, diaria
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


def _avisar_fin_encargos() -> Conteo:
    from app.modules.organizacion.tareas import avisar_fin

    return avisar_fin()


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


def _debitar_aportes() -> Conteo:
    from app.modules.cuentas.aportes_debito import ejecutar

    return ejecutar()


def _devengar_mora_credito() -> Conteo:
    from sqlalchemy import text

    from app.core.database.db import get_engine
    from app.core.tareas.catalogo import TAREAS_SQL
    from app.core.tareas.ejecutor import ejecutar as ejecutar_tarea
    from app.modules.creditos.mora import ejecutar

    with get_engine("seguridad").connect() as conn:
        activo = conn.execute(
            text(
                f"SELECT 1 FROM {TAREAS_SQL} WHERE Codigo='CRE_DEBITO_AUTOMATICO' AND Estado='A'"  # nosec B608
            )
        ).scalar_one_or_none()
    if activo and ejecutar_tarea(TAREAS["CRE_DEBITO_AUTOMATICO"]).errores:
        raise TareaRechazada(
            "El débito automático debe concluir antes de calcular la mora."
        )
    return ejecutar()


def _devengar_interes_credito() -> Conteo:
    from app.modules.creditos.devengo_cierre import ejecutar

    return ejecutar()


def _verificar_saldos_contables() -> Conteo:
    from app.modules.contabilidad.verificacion_saldos import ejecutar

    return ejecutar()


def _cerrar_sesiones_vencidas() -> Conteo:
    from app.modules.auth.sesiones_tarea import ejecutar

    return ejecutar()


def _despachar_avisos() -> Conteo:
    from app.modules.notificaciones.service import ejecutar

    return ejecutar()


def _vencer_inusuales() -> Conteo:
    from app.modules.transacciones.confirmacion_cliente import vencer_pendientes

    return vencer_pendientes()


def _evaluar_reglas_negocio() -> Conteo:
    from app.modules.notificaciones.alertas_negocio import ejecutar

    return ejecutar()


def _archivos_programados() -> Conteo:
    from app.modules.sistema.lotes.exportacion import ejecutar

    return ejecutar()


def _inactivar_personal() -> Conteo:
    from app.modules.auth.acceso_personal import ejecutar

    return ejecutar()


def _eventos_proveedor() -> Conteo:
    from app.modules.auth.eventos_proveedor import ejecutar

    return ejecutar()


def _directorio_personal() -> Conteo:
    from app.modules.auth.directorio import sincronizar

    return sincronizar()


TAREAS: dict[str, Tarea] = {
    "NOT_DESPACHAR": Tarea("NOT_DESPACHAR", _despachar_avisos),
    "SIS_ARCHIVOS_PROGRAMADOS": Tarea(
        "SIS_ARCHIVOS_PROGRAMADOS", _archivos_programados
    ),
    "NOT_EVALUAR_REGLAS": Tarea("NOT_EVALUAR_REGLAS", _evaluar_reglas_negocio),
    "SEG_DIRECTORIO_PERSONAL": Tarea("SEG_DIRECTORIO_PERSONAL", _directorio_personal),
    "SEG_EVENTOS_PROVEEDOR": Tarea("SEG_EVENTOS_PROVEEDOR", _eventos_proveedor),
    "SEG_INACTIVAR_PERSONAL": Tarea("SEG_INACTIVAR_PERSONAL", _inactivar_personal),
    "SES_CIERRE_VENCIDAS": Tarea("SES_CIERRE_VENCIDAS", _cerrar_sesiones_vencidas),
    **TAREAS_CLIENTES,
    "CRE_VENCER_APROBACIONES": Tarea(
        "CRE_VENCER_APROBACIONES", _vencer_aprobaciones_credito
    ),
    "CRE_CUOTAS_VENCIDAS": Tarea("CRE_CUOTAS_VENCIDAS", _vencer_cuotas_credito),
    "CRE_DEBITO_AUTOMATICO": Tarea("CRE_DEBITO_AUTOMATICO", _debitar_cuota_credito),
    "CRE_MORA": Tarea("CRE_MORA", _devengar_mora_credito),
    "CRE_DEVENGO": Tarea("CRE_DEVENGO", _devengar_interes_credito),
    "CON_VERIFICAR_SALDOS": Tarea("CON_VERIFICAR_SALDOS", _verificar_saldos_contables),
    "CLI_ARCHIVOS_HUERFANOS": Tarea("CLI_ARCHIVOS_HUERFANOS", _archivos_huerfanos),
    "ATM06_RECUPERACION": Tarea("ATM06_RECUPERACION", _atm06_recuperacion),
    "SIS_VIGILANTE": Tarea("SIS_VIGILANTE", _vigilante),
    "CTA_LIBERAR_RETENCIONES": Tarea("CTA_LIBERAR_RETENCIONES", _liberar_retenciones),
    "CTA_APORTE_AUTOMATICO": Tarea("CTA_APORTE_AUTOMATICO", _debitar_aportes),
    "CTA_INACTIVIDAD": Tarea("CTA_INACTIVIDAD", _inactividad_cuentas),
    "AUD_VERIFICAR_INTEGRIDAD": Tarea(
        "AUD_VERIFICAR_INTEGRIDAD", _verificar_integridad
    ),
    "AUD_ARCHIVAR": Tarea("AUD_ARCHIVAR", _archivar_bitacora),
    "AUD_EVALUAR_ALERTAS": Tarea("AUD_EVALUAR_ALERTAS", _evaluar_alertas),
    "TAR_VENCER": Tarea("TAR_VENCER", _vencer_tarjetas),
    "TRX_VENCER_INUSUALES": Tarea("TRX_VENCER_INUSUALES", _vencer_inusuales),
    "ORG_ENCARGO_FIN": Tarea("ORG_ENCARGO_FIN", _avisar_fin_encargos),
    "TAR_ANULAR_NO_RETIRADAS": Tarea(
        "TAR_ANULAR_NO_RETIRADAS", _anular_tarjetas_no_retiradas
    ),
}


def codigos() -> list[str]:
    return sorted([*TAREAS, *APROBACIONES])


# Cadencia de cada tarea (unica fuente del planificador). Hora de Ecuador. Las diarias
# de credito van en orden: vencimientos, debito, mora, devengo.
CADENCIAS: dict[str, Cadencia] = {
    "NOT_DESPACHAR": cada(60),
    "SIS_ARCHIVOS_PROGRAMADOS": cada(60),
    "NOT_EVALUAR_REGLAS": cada(300),
    "SES_CIERRE_VENCIDAS": cada(60),
    "TRX_VENCER_INUSUALES": cada(60),
    "SEG_DIRECTORIO_PERSONAL": cada(60),
    "SEG_EVENTOS_PROVEEDOR": cada(60),
    "SEG_INACTIVAR_PERSONAL": cada(60),
    "APR_RECUPERACION": cada(60),
    "APR_AUD_RELEVO": cada(60),
    "APR_RESUMEN_ANTIGUAS": diaria("00:01"),
    "CTA_ANULAR_SIN_DEPOSITO": diaria("00:02"),
    "ORG_ENCARGO_FIN": diaria("00:03"),
    "CTA_INACTIVIDAD": diaria("00:05"),
    "CTA_LIBERAR_RETENCIONES": diaria("00:05"),
    "ATM06_RECUPERACION": cada(60),
    "SIS_VIGILANTE": cada(300),
    "AUD_EVALUAR_ALERTAS": cada(300),
    "AUD_VERIFICAR_INTEGRIDAD": diaria("01:00"),
    "AUD_ARCHIVAR": anual(1, 1, "02:00"),
    "TAR_VENCER": diaria("00:10"),
    "TAR_ANULAR_NO_RETIRADAS": diaria("00:15"),
    "CLI_VENCER_DOCUMENTOS": diaria("00:20"),
    "CLI_RIESGO_POR_VENCER": diaria("00:25"),
    "CLI_MAYORIA_EDAD": diaria("00:30"),
    "CLI_ARCHIVOS_HUERFANOS": diaria("03:00"),
    "CRE_VENCER_APROBACIONES": diaria("00:35"),
    "CRE_CUOTAS_VENCIDAS": diaria("00:40"),
    "CRE_DEBITO_AUTOMATICO": diaria("00:45"),
    "CRE_MORA": diaria("00:50"),
    "CRE_DEVENGO": diaria("00:55"),
    # Despues del debito de la cuota: el aporte no le quita fondos al credito
    "CTA_APORTE_AUTOMATICO": diaria("01:05"),
    # Despues de las de credito, que tambien contabilizan
    "CON_VERIFICAR_SALDOS": diaria("01:15"),
}


def _atm06_encendida() -> bool:
    from app.core.config.settings import get_settings

    return get_settings().atm_pin_recovery_enabled


# Tareas que solo se planifican si esta condicion se cumple (apagadas por configuracion).
CONDICIONES: dict[str, Callable[[], bool]] = {"ATM06_RECUPERACION": _atm06_encendida}
