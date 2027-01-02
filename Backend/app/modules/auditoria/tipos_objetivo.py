"""Nombres cortos de los tipos de objetivo de la bitácora.

La bitácora guarda el nombre técnico del objetivo (una tabla como `Clientes.Cliente` o un
tipo de solicitud). Ese nombre no sale de este módulo: la API entrega la clave y la
etiqueta, y el filtro recibe la clave. Varios nombres técnicos pueden compartir clave
(`Clientes.Cliente` y `ClienteEstado` son «Cliente»). Lo que no esté aquí cae en «Otro»,
así una tabla nueva nunca se muestra con su nombre real.
"""

from app.core.api.errors import problema

OTRO = ("otro", "Otro")

# clave -> (etiqueta, nombres técnicos). Cubre las tablas de CooperativaDB y SeguridadDB y los
# tipos que el código registra sin ser tabla; las tablas internas (pruebas, diagramas,
# bitácora de transacciones) quedan en «Otro» a propósito.
_TIPOS: dict[str, tuple[str, tuple[str, ...]]] = {
    "cliente": (
        "Cliente",
        (
            "Cliente",
            "ClienteEstado",
            "ClienteExcepcion",
            "ClienteFusion",
            "ClienteReincorporacion",
            "Clientes.Cliente",
            "Clientes.ClienteEmail",
            "Clientes.ClientesHis",
            "Clientes.ContactoTutor",
            "Clientes.Direcciones",
            "Clientes.ExcepcionRequisito",
            "Clientes.PersonaFusion",
        ),
    ),
    "riesgo_cliente": (
        "Evaluación de riesgo",
        (
            "ClienteReevaluacionRiesgo",
            "ClienteRiesgo",
            "Clientes.RiesgoCliente",
            "Clientes.RiesgoClienteAntecedente",
            "Clientes.RiesgoEvaluacionIntento",
            "Clientes.RiesgoReevaluacion",
        ),
    ),
    "relacion_cliente": (
        "Relación de cliente",
        ("Clientes.ClienteRelacion",),
    ),
    "empresa_cliente": (
        "Representación empresarial",
        (
            "Clientes.ConsentimientoEmpresarial",
            "Clientes.RepresentacionEmpresarial",
            "Clientes.RepresentanteEmpresarial",
        ),
    ),
    "documento_cliente": (
        "Documento de cliente",
        (
            "Clientes.ClienteArchivo",
            "Clientes.ClienteDocumento",
        ),
    ),
    "seguimiento_cliente": (
        "Seguimiento de cliente",
        ("Clientes.SeguimientoTarea",),
    ),
    "cuenta": (
        "Cuenta",
        (
            "Cuentas.Cuenta",
            "Cuentas.CuentaAutorizado",
            "Cuentas.CuentaEvento",
        ),
    ),
    "retencion": (
        "Retención",
        ("Cuentas.Retencion",),
    ),
    "tarjeta": (
        "Tarjeta",
        (
            "Tarjeta.BIN",
            "Tarjeta.CambioPINATMAplicado",
            "Tarjeta.EnviosTarjeta",
            "Tarjeta.SolicitudAprobacionPendiente",
            "Tarjeta.Tarjeta",
            "Tarjeta.TarjetaHis",
            "Tarjeta.TransicionEstado",
            "Tarjetas.CambioPINATMOperacion",
            "Tarjetas.TarjetaDatosSeguros",
            "Tarjetas.TarjetaPIN",
        ),
    ),
    "aprobacion": (
        "Solicitud de aprobación",
        (
            "Seguridad.AprobacionAplicada",
            "Seguridad.SolicitudAprobacion",
            "Seguridad.SolicitudAprobacionEvento",
            "Sistema.ResumenAprobaciones",
            "SolicitudAprobacion",
        ),
    ),
    "permisos_rol": (
        "Roles y permisos",
        (
            "E201.AutorizacionSSMS",
            "E201.AutorizacionWorkOS",
            "E201.ControlCorte",
            "E201.IdentidadCorte",
            "E201.LineaReclasificacion",
            "E201.PermisoWorkOS",
            "E201.PlanCorte",
            "E201.PlanWorkOS",
            "E201.ReciboReal",
            "E201.Reclasificacion",
            "E201.RevocacionSSMS",
            "E201.ValidacionCorte",
            "Seguridad.AccesoFuncionRol",
            "Seguridad.GruposUsuarios",
            "Seguridad.PestanaRol",
            "WorkOS.Permisos",
            "WorkOS.Roles",
        ),
    ),
    "sesion": (
        "Sesión y acceso",
        (
            "Seguridad.Acceso",
            "Seguridad.Bloqueos",
            "Seguridad.ContextoAgenciaSesion",
            "Seguridad.Sesiones",
            "Seguridad.SesionesATMRevocadas",
            "WorkOS.Sesiones",
        ),
    ),
    "usuario": (
        "Usuario",
        (
            "Organizacion.Cargo",
            "Organizacion.Encargo",
            "Organizacion.Ocupacion",
            "Organizacion.Unidad",
            "Organizacion.UsuarioAgencia",
            "Organizacion.UsuarioAgenciaHistorial",
            "Organizacion.Usuarios",
        ),
    ),
    "asiento": (
        "Asiento contable",
        (
            "AsientoContable",
            "Contabilidad.AsientoContable",
            "Contabilidad.AsientoManualAnulacion",
            "Contabilidad.AsientoManualLinea",
            "Contabilidad.MovimientosContables",
        ),
    ),
    "config_contable": (
        "Configuración contable",
        (
            "Contabilidad.CierreDiario",
            "Contabilidad.ClaseCuentaProducto",
            "Contabilidad.ConceptoContable",
            "Contabilidad.CuentaProducto",
            "Contabilidad.CuentasContables",
            "Contabilidad.ElementoCUC",
            "Contabilidad.FechaContable",
            "Contabilidad.Feriado",
            "Contabilidad.ImportacionCatalogo",
            "Contabilidad.PeriodoContable",
            "Contabilidad.PlantillaAsiento",
            "Contabilidad.PlantillaAsientoDetalle",
            "Contabilidad.PlantillaBoveda",
            "Contabilidad.RolCuentaProducto",
            "Contabilidad.TiposAsiento",
            "PeriodoContable",
        ),
    ),
    "boveda": (
        "Bóveda",
        (
            "Boveda.ArqueoBoveda",
            "Boveda.ArqueoBovedaDenominacion",
            "Boveda.BilleteSerie",
            "Boveda.Boveda",
            "Boveda.BovedaDenominacion",
            "Boveda.CupoSolicitudMovimiento",
            "Boveda.MovimientoBoveda",
            "Boveda.MovimientoBovedaDenominacion",
            "Boveda.NovedadCajero",
            "Boveda.SolicitudMovimientoBoveda",
            "Boveda.SolicitudMovimientoBovedaConteo",
            "Boveda.SolicitudMovimientoBovedaDenominacion",
        ),
    ),
    "caja": (
        "Caja",
        (
            "Caja.CajaFisica",
            "Caja.CajerosAsignadosAgencia",
            "Caja.CuadreCaja",
            "Caja.DevolucionCajaDenominacion",
            "Caja.DevolucionesCaja",
            "Caja.DotacionCajaDenominacion",
            "Caja.DotacionesCaja",
            "Caja.JornadasCaja",
            "Caja.MovimientosCaja",
            "Caja.SolicitudDevolucion",
            "Caja.SolicitudDotacion",
            "Caja.TipoMovimientoCaja",
        ),
    ),
    "cajero_automatico": (
        "Cajero automático",
        (
            "ATM.ATM",
            "ATM.CuadreATM",
            "ATM.Gaveta",
            "ATM.GavetaMovimiento",
        ),
    ),
    "transaccion": (
        "Transacción",
        (
            "Cuentas.MovimientoTransaccion",
            "OperacionVentanilla",
            "Transacciones.CategoriaServicio",
            "Transacciones.ComisionImpuesto",
            "Transacciones.ComisionTipoTransaccion",
            "Transacciones.ComisionValor",
            "Transacciones.Comisiones",
            "Transacciones.ExoneracionComision",
            "Transacciones.OperacionInusual",
            "Transacciones.RechazoVentanillaSinCuenta",
            "Transacciones.ReintentoVentanilla",
            "Transacciones.SecuenciaComprobante",
            "Transacciones.SecuenciaDiaria",
            "Transacciones.TipoTransaccion",
            "Transacciones.TipoTransaccionCanal",
            "Transacciones.TipoTransaccionEntidad",
            "Transacciones.Transaccion",
            "Transacciones.TransaccionComision",
            "Transacciones.TransaccionPersona",
        ),
    ),
    "credito": (
        "Crédito",
        (
            "ConfiguracionCredito",
            "Credito.Configuracion",
            "Credito.CreditoAprobacion",
            "Credito.CreditoCondicionesAprobacion",
            "Credito.CreditoCuota",
            "Credito.CreditoCuotaAbono",
            "Credito.CreditoCuotaMora",
            "Credito.CreditoCuotaPago",
            "Credito.CreditoDesembolso",
            "Credito.CreditoDocumento",
            "Credito.CreditoEvidenciaDesembolso",
            "Credito.CreditoFirmaSolicitud",
            "Credito.CreditoGarante",
            "Credito.CreditoPlanAmortizacion",
            "Credito.CreditoPlanDetalleRubro",
            "Credito.CreditoPlanDocumento",
            "Credito.CreditoPlanPendiente",
            "Credito.CreditoRefinanciacion",
            "Credito.CreditoResumen",
            "Credito.CreditoSolicitud",
            "Credito.CreditoSolicitudHistorialEstado",
            "Credito.Garante",
            "Credito.GaranteBien",
            "Credito.Impuesto",
            "Credito.ParametroPolitica",
            "Credito.ReporteBuro",
            "Credito.SegmentoCredito",
            "Credito.Seguro",
            "Credito.SituacionFinanciera",
            "Credito.TasaInteres",
            "Credito.TipoCredito",
            "Credito.TipoCreditoImpuesto",
            "Credito.TipoCreditoSeguro",
        ),
    ),
    "producto": (
        "Producto financiero",
        (
            "ProductosFinancieros.GrupoProducto",
            "ProductosFinancieros.Producto",
            "ProductosFinancieros.ProductoCanalCupo",
            "ProductosFinancieros.ProductoComision",
            "ProductosFinancieros.ProductoRestriccion",
            "ProductosFinancieros.ProductoSeguro",
            "ProductosFinancieros.ProductoSistemaAmortizacion",
            "ProductosFinancieros.ProductoTasaInteres",
            "ProductosFinancieros.Red",
            "ProductosFinancieros.ReglaNumeracion",
            "ProductosFinancieros.SecuenciaCuenta",
            "ProductosFinancieros.SubProducto",
            "ProductosFinancieros.SubProductoCalendario",
            "ProductosFinancieros.SubProductoCondicion",
            "ProductosFinancieros.SubProductoRequisito",
            "ProductosFinancieros.TipoProducto",
            "ProductosFinancieros.TipoRestriccion",
        ),
    ),
    "catalogo": (
        "Catálogo",
        (
            "Catalogo.ActividadEconomica",
            "Catalogo.Ciudad",
            "Catalogo.ClaseDocumentoCliente",
            "Catalogo.CodigosRespuesta",
            "Catalogo.Denominacion",
            "Catalogo.Estado",
            "Catalogo.EstadoEstandar",
            "Catalogo.MotivoBloqueoCuenta",
            "Catalogo.MotivoEstadoCuenta",
            "Catalogo.MotivoEstadoTarjeta",
            "Catalogo.Paises",
            "Catalogo.SistemaAmortizacion",
            "Catalogo.TipoAntecedente",
            "Catalogo.TipoDireccion",
            "Catalogo.TipoDocumentoIdentidad",
            "Catalogo.TipoRelacionCliente",
            "Catalogo.TipoRetencion",
        ),
    ),
    "canal": (
        "Canal",
        (
            "Canal.Canal",
            "Canal.CanalCupoClienteCustom",
            "Canal.CuposModHis",
        ),
    ),
    "parametro": (
        "Parámetro",
        (
            "Parametros.LimiteOperacion",
            "Parametros.Parametro",
            "Parametros.ParametroValor",
            "Parametros.SerieIndice",
            "Parametros.SerieIndiceValor",
            "Parametros.SerieOficial",
            "Parametros.SerieOficialValor",
        ),
    ),
    "agencia": (
        "Agencia",
        (
            "Agencia",
            "Organizacion.Agencia",
            "Organizacion.Entidad",
            "Organizacion.ActividadOficina",
            "Organizacion.AutorizacionOperacion",
            "Organizacion.LimiteSegmento",
            "Organizacion.SegmentoEntidad",
        ),
    ),
    "gobierno": (
        "Consejos y representantes",
        (
            "Organizacion.DignidadGobierno",
            "Organizacion.MiembroGobierno",
            "Organizacion.OrganoGobierno",
        ),
    ),
    "tarea": (
        "Tarea programada",
        (
            "Sistema.Tarea",
            "Sistema.TareaEjecucion",
        ),
    ),
    "alerta_negocio": (
        "Alerta de negocio",
        (
            "Notificaciones.AlertaNegocio",
            "Notificaciones.ReglaNegocio",
            "ReglaNegocio",
        ),
    ),
    "reporte": (
        "Reporte",
        (
            "Reportes.Definicion",
            "Reportes.Ejecucion",
        ),
    ),
    "auditoria": (
        "Auditoría",
        (
            "Auditoria.Alerta",
            "Auditoria.AlertaEvento",
            "Auditoria.Auditoria",
            "Auditoria.AuditoriaArchivo",
            "Auditoria.EventoDetalle",
            "Auditoria.EventoDetalleArchivo",
            "Auditoria.EventoPendiente",
            "Auditoria.ReglaAlerta",
            "Auditoria.TipoEvento",
            "Auditoria.VerificacionIntegridad",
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
