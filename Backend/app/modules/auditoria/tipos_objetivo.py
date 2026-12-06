"""Nombres cortos de los tipos de objetivo de la bitácora.

La bitácora guarda el nombre técnico del objetivo (una tabla como `Clientes.Cliente` o un
tipo de solicitud). Ese nombre no sale de este módulo: la API entrega la clave y la
etiqueta, y el filtro recibe la clave. Varios nombres técnicos pueden compartir clave
(`Clientes.Cliente` y `ClienteEstado` son «Cliente»). Lo que no esté aquí cae en «Otro»,
así una tabla nueva nunca se muestra con su nombre real.
"""

from app.core.api.errors import problema

OTRO = ("otro", "Otro")

# clave -> (etiqueta, nombres técnicos)
_TIPOS: dict[str, tuple[str, tuple[str, ...]]] = {
    "cliente": (
        "Cliente",
        ("Clientes.Cliente", "Cliente", "ClienteEstado", "ClienteReincorporacion"),
    ),
    "riesgo_cliente": (
        "Evaluación de riesgo",
        (
            "Clientes.RiesgoCliente",
            "Clientes.RiesgoReevaluacion",
            "ClienteRiesgo",
            "ClienteReevaluacionRiesgo",
        ),
    ),
    "relacion_cliente": ("Relación de cliente", ("Clientes.ClienteRelacion",)),
    "documento_cliente": (
        "Documento de cliente",
        ("Clientes.ClienteDocumento", "Clientes.ClienteArchivo"),
    ),
    "seguimiento_cliente": ("Seguimiento de cliente", ("Clientes.SeguimientoTarea",)),
    "cuenta": ("Cuenta", ("Cuentas.Cuenta",)),
    "retencion": ("Retención", ("Cuentas.Retencion",)),
    "tarjeta": ("Tarjeta", ("Tarjeta.Tarjeta", "Tarjeta.BIN")),
    "aprobacion": ("Solicitud de aprobación", ("Seguridad.SolicitudAprobacion",)),
    "permisos_rol": (
        "Permisos de rol",
        ("Seguridad.PestanaRol", "Seguridad.AccesoFuncionRol"),
    ),
    "asiento": (
        "Asiento contable",
        ("Contabilidad.AsientoContable", "AsientoContable"),
    ),
    "config_contable": (
        "Configuración contable",
        (
            "Contabilidad.PlantillaAsiento",
            "Contabilidad.CuentaProducto",
            "PeriodoContable",
        ),
    ),
    "boveda": ("Bóveda", ("Boveda.Boveda",)),
    "transaccion": (
        "Transacción",
        (
            "Transacciones.Transaccion",
            "Transacciones.Comisiones",
            "Transacciones.ComisionValor",
            "OperacionVentanilla",
        ),
    ),
    "caja": ("Caja", ("Caja.TipoMovimientoCaja",)),
    "credito": (
        "Crédito",
        (
            "Credito.TasaInteres",
            "Credito.Seguro",
            "Credito.SegmentoCredito",
            "Credito.Configuracion",
            "ConfiguracionCredito",
        ),
    ),
    "producto": (
        "Producto financiero",
        (
            "ProductosFinancieros.SubProducto",
            "ProductosFinancieros.ReglaNumeracion",
            "ProductosFinancieros.Red",
            "ProductosFinancieros.GrupoProducto",
        ),
    ),
    "catalogo": (
        "Catálogo",
        (
            "Catalogo.TipoDocumentoIdentidad",
            "Catalogo.TipoDireccion",
            "Catalogo.TipoAntecedente",
            "Catalogo.SistemaAmortizacion",
            "Catalogo.Paises",
            "Catalogo.Denominacion",
            "Catalogo.Ciudad",
            "Catalogo.ActividadEconomica",
        ),
    ),
    "canal": ("Canal", ("Canal.Canal", "Canal.CanalCupoClienteCustom")),
    "parametro": ("Parámetro", ("Parametros.Parametro", "Parametros.LimiteOperacion")),
    "agencia": ("Agencia", ("Agencia", "Organizacion.Agencia")),
    "tarea": ("Tarea programada", ("Sistema.Tarea", "Sistema.TareaEjecucion")),
    "reporte": ("Reporte", ("Reportes.Ejecucion",)),
    "auditoria": (
        "Auditoría",
        (
            "Auditoria.Auditoria",
            "Auditoria.Alerta",
            "Auditoria.ReglaAlerta",
            "Auditoria.VerificacionIntegridad",
            "Auditoria.EventoPendiente",
            "Auditoria.AuditoriaArchivo",
        ),
    ),
}

_CLAVE_DE: dict[str, str] = {n: k for k, (_, ns) in _TIPOS.items() for n in ns}
_CONOCIDOS: tuple[str, ...] = tuple(_CLAVE_DE)


def describir(nombre_tecnico: str | None) -> tuple[str, str] | None:
    """(clave, etiqueta) de un nombre técnico; None si el evento no tiene objetivo."""
    if not nombre_tecnico:
        return None
    clave = _CLAVE_DE.get(nombre_tecnico)
    return (clave, _TIPOS[clave][0]) if clave else OTRO


def etiqueta(nombre_tecnico: str | None) -> str | None:
    d = describir(nombre_tecnico)
    return d[1] if d else None


def expandir(clave: str | None) -> tuple[int, list[str]]:
    """Filtro SQL para una clave: (modo, nombres). Modo 0 = sin filtro, 1 = el tipo está
    en `nombres`, 2 = el tipo NO está en `nombres` («Otro»: lo que no tiene clave)."""
    if clave is None:
        return 0, [""]
    if clave == OTRO[0]:
        return 2, list(_CONOCIDOS)
    if clave not in _TIPOS:
        raise problema(
            422, "TIPO_OBJETIVO_INVALIDO", "El tipo de objetivo no es válido."
        )
    return 1, list(_TIPOS[clave][1])


def opciones(nombres_tecnicos: list[str]) -> list[dict[str, str]]:
    """Claves y etiquetas distintas de los tipos presentes, ordenadas por etiqueta."""
    vistas = {d for n in nombres_tecnicos if (d := describir(n))}
    return [
        {"codigo": c, "nombre": e}
        for c, e in sorted(vistas, key=lambda x: x[1].lower())
    ]
