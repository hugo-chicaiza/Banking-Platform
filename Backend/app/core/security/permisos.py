"""Permisos de WorkOS que usa la API y su asignación a roles.

Regla: el rol decide qué se ve y, mientras no exista un permiso general para una
escritura, también quién la hace (require_roles). Solo las escrituras que tienen un
permiso en WorkOS lo exigen (require_permiso): productos (prd-), contabilidad (con-) y terminales ATM (atm-).
Los permisos son generales, no uno por módulo ni por rol; uno nuevo se acuerda antes de
crearlo en WorkOS y agregarlo aquí.

La asignación de abajo es la que deben tener los roles en WorkOS; las pruebas la usan
para armar la sesión de cada rol. Cambiar este archivo no modifica el tenant. Slugs en
minúsculas: WorkOS no acepta mayúsculas.
"""

_TODOS = (
    "ADMIN",
    "SUPERVISOR",
    "ASESOR",
    "CAJERO",
    "CONTADOR",
    "AUDITOR",
    "APROBADOR_CREDITO",
)

PERMISOS: dict[str, tuple[str, ...]] = {
    "seg-sesion-cerrar": ("ADMIN",),
    # E0-08: permisos de aprobacion acordados. ADMIN conserva excepciones por operación
    # según Operacion.permite_aprobar.
    "parametros:aprobar": ("SUPERVISOR",),
    "agencias:aprobar": ("SUPERVISOR",),
    "cuentas:aprobar": ("SUPERVISOR",),
    # E5-04: aprobación de cambios sensibles en clientes
    "clientes:aprobar": ("ADMIN", "SUPERVISOR"),  # ADMIN: cuenta maestra (2026-12-03)
    "cli-archivo": ("ADMIN", "ASESOR"),
    "cli-archivo-ver": ("ADMIN", "ASESOR", "SUPERVISOR"),
    "prd-consultar": tuple(r for r in _TODOS if r != "CAJERO"),
    "prd-editar": ("ADMIN",),
    "prd-condicion": ("ADMIN",),
    "prd-numeracion": ("ADMIN",),
    "prd-estado": ("ADMIN",),
    "productos:aprobar": ("SUPERVISOR",),
    "prd-exportar": _TODOS,
    # E10: terminales ATM. Operar y administrar son escrituras; consultar es solo lectura.
    "atm-consultar": ("ADMIN", "SUPERVISOR", "CONTADOR", "AUDITOR"),
    "atm-operar": ("ADMIN", "SUPERVISOR"),
    "atm-administrar": ("ADMIN",),
    "atm-aprobar-alerta": ("ADMIN", "SUPERVISOR"),
    # Plantillas: ADMIN y SUPERVISOR las preparan y aprueban igual que el CONTADOR.
    # Es la aprobación contable general: también CON-MAPEO y los asientos manuales
    # y su reverso (E4-04).
    "con-plantilla-editar": ("CONTADOR", "ADMIN", "SUPERVISOR"),
    "con-plantilla-aprobar": ("CONTADOR", "ADMIN", "SUPERVISOR"),
    # Cuentas por producto: ADMIN y SUPERVISOR asignan igual que el CONTADOR
    "con-cuenta-editar": ("CONTADOR", "ADMIN", "SUPERVISOR"),
    "con-reclasificacion-preparar": ("CONTADOR",),
    "con-reclasificacion-aprobar": ("CONTADOR",),
    "cre-evaluacion": ("ASESOR", "ADMIN"),
    "cre-ver-financiero": (),
    "cre-solicitar:aprobar": (),
    "cre-documento": (),
    "cre-documento:validar": (),
    "cre-desembolsar": (),
    "cre-desembolsar:reversar": (),
    "cre-pago": ("CAJERO",),
    "cre-refinanciar": (),
    "cta-retencion": ("SUPERVISOR", "CUMPLIMIENTO"),
    "ret-ejecutar": (),
    "ret-ejecutar:aprobar": (),
    "trx-comprobante": ("CAJERO",),
    "caj-transferir": ("CAJERO",),
    # B26 (15/12/2026): el cobro de crédito en efectivo (CAJPagoCuotaCredito) exige
    # caj-deposito además de cre-pago; sin rol asignado nadie podía usarlo. Solo CAJERO,
    # igual que el resto de ingresos de efectivo de ventanilla.
    "caj-deposito": ("CAJERO",),
}


def permisos_de(roles: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    """Permisos que la asignación da a estos roles."""
    return tuple(p for p, con in PERMISOS.items() if set(con) & set(roles))
