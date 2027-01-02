# Inventario de tablas por base (AIS-I02.1)

Generado por `scripts/linea_base.py` desde el catálogo de la copia restaurada.

> Actualizado el 01/01/2027 sin copia restaurada: se quitaron las 13 tablas `E201` y se
> agregaron las creadas por migraciones posteriores a la última generación, con el grupo
> que declara cada migración. No está contrastado con un catálogo real; la próxima
> generación de `scripts/linea_base.py` lo reemplaza.

## cooperativa (289 tablas)

| Tabla | Grupo | Motivo |
|---|---|---|
| `ATM.ATM` | Propia | Datos de cada cooperativa |
| `ATM.CuadreATM` | Propia | Datos de cada cooperativa |
| `ATM.Gaveta` | Propia | Datos de cada cooperativa |
| `ATM.GavetaMovimiento` | Propia | Datos de cada cooperativa |
| `ATM.LiquidacionRed` | Propia | Datos de cada cooperativa |
| `ATM.PartidaRed` | Propia | Datos de cada cooperativa |
| `ATM.SolicitudEfectivoATM` | Propia | Datos de cada cooperativa |
| `Auditoria.EventoPendiente` | Propia | Datos de cada cooperativa |
| `Boveda.ArqueoBoveda` | Propia | Datos de cada cooperativa |
| `Boveda.ArqueoBovedaDenominacion` | Propia | Datos de cada cooperativa |
| `Boveda.BilleteSerie` | Propia | Datos de cada cooperativa |
| `Boveda.Boveda` | Propia | Datos de cada cooperativa |
| `Boveda.BovedaDenominacion` | Propia | Datos de cada cooperativa |
| `Boveda.CupoSolicitudMovimiento` | Propia | Datos de cada cooperativa |
| `Boveda.MovimientoBoveda` | Propia | Datos de cada cooperativa |
| `Boveda.MovimientoBovedaDenominacion` | Propia | Datos de cada cooperativa |
| `Boveda.NovedadCajero` | Propia | Datos de cada cooperativa |
| `Boveda.SolicitudMovimientoBoveda` | Propia | Datos de cada cooperativa |
| `Boveda.SolicitudMovimientoBovedaConteo` | Propia | Datos de cada cooperativa |
| `Boveda.SolicitudMovimientoBovedaDenominacion` | Propia | Datos de cada cooperativa |
| `Caja.AtencionSocio` | Propia | Datos de cada cooperativa |
| `Caja.CajaFisica` | Propia | Datos de cada cooperativa |
| `Caja.CajerosAsignadosAgencia` | Propia | Datos de cada cooperativa |
| `Caja.CuadreCaja` | Propia | Datos de cada cooperativa |
| `Caja.DevolucionCajaDenominacion` | Propia | Datos de cada cooperativa |
| `Caja.DevolucionesCaja` | Propia | Datos de cada cooperativa |
| `Caja.DotacionCajaDenominacion` | Propia | Datos de cada cooperativa |
| `Caja.DotacionesCaja` | Propia | Datos de cada cooperativa |
| `Caja.InventarioJornada` | Propia | Datos de cada cooperativa |
| `Caja.JornadasCaja` | Propia | Datos de cada cooperativa |
| `Caja.MovimientoCajaDenominacion` | Propia | Datos de cada cooperativa |
| `Caja.MovimientosCaja` | Propia | Datos de cada cooperativa |
| `Caja.SolicitudDevolucion` | Propia | Datos de cada cooperativa |
| `Caja.SolicitudDotacion` | Propia | Datos de cada cooperativa |
| `Caja.TipoMovimientoCaja` | Común | Tipos usados por el código |
| `Canal.Canal` | Común | Lista de canales del sistema |
| `Canal.CanalCupoClienteCustom` | Propia | Datos de cada cooperativa |
| `Canal.CuposModHis` | Propia | Datos de cada cooperativa |
| `Canal.HorarioAtencion` | Propia | Datos de cada cooperativa |
| `Catalogo.ActividadEconomica` | Común | Catálogo de referencia |
| `Catalogo.Canton` | Común | códigos oficiales INEC comunes a todas las entidades |
| `Catalogo.Ciudad` | Común | Catálogo de referencia |
| `Catalogo.ClaseDocumentoCliente` | Común | Catálogo de referencia |
| `Catalogo.CodigosRespuesta` | Común | Catálogo de referencia |
| `Catalogo.DefinicionEntidad` | Propia | Datos de cada cooperativa |
| `Catalogo.Denominacion` | Común | Catálogo de referencia |
| `Catalogo.EdicionOficial` | Común | ediciones oficiales comunes publicadas por plataforma |
| `Catalogo.Estado` | Común | Catálogo de referencia |
| `Catalogo.EstadoEstandar` | Común | Catálogo de referencia |
| `Catalogo.HomologacionCiiu` | Propia | Datos de cada cooperativa |
| `Catalogo.ImportacionCiiu` | Propia | Datos de cada cooperativa |
| `Catalogo.ImportacionGeografia` | Propia | Datos de cada cooperativa |
| `Catalogo.ImportacionOficial` | Propia | Datos de cada cooperativa |
| `Catalogo.InstitucionFinanciera` | Común | Catálogo de referencia |
| `Catalogo.InterbancariaMotivoRechazo` | Común | Catálogo de referencia |
| `Catalogo.MotivoBloqueoCuenta` | Común | Catálogo de referencia |
| `Catalogo.MotivoEstadoCuenta` | Común | Catálogo de referencia |
| `Catalogo.MotivoEstadoTarjeta` | Común | Catálogo de referencia |
| `Catalogo.Paises` | Común | Catálogo de referencia |
| `Catalogo.Parroquia` | Común | códigos oficiales INEC comunes a todas las entidades |
| `Catalogo.SistemaAmortizacion` | Común | Catálogo de referencia |
| `Catalogo.TipoAntecedente` | Común | Catálogo de referencia |
| `Catalogo.TipoDireccion` | Común | Catálogo de referencia |
| `Catalogo.TipoDocumentoIdentidad` | Común | Catálogo de referencia |
| `Catalogo.TipoRelacionCliente` | Común | Catálogo de referencia |
| `Catalogo.TipoRetencion` | Común | Catálogo de referencia |
| `Catalogo.ValorEntidad` | Propia | Datos de cada cooperativa |
| `Catalogo.ValorOficial` | Común | códigos oficiales comunes publicados por plataforma |
| `Clientes.AdjuntoAlta` | Propia | Datos de cada cooperativa |
| `Clientes.Cliente` | Propia | Datos de cada cooperativa |
| `Clientes.ClienteArchivo` | Propia | Datos de cada cooperativa |
| `Clientes.ClienteDocumento` | Propia | Datos de cada cooperativa |
| `Clientes.ClienteEmail` | Propia | Datos de cada cooperativa |
| `Clientes.ClienteRelacion` | Propia | Datos de cada cooperativa |
| `Clientes.ClientesHis` | Propia | Datos de cada cooperativa |
| `Clientes.ConsentimientoEmpresarial` | Propia | Datos de cada cooperativa |
| `Clientes.ConsentimientoFinalidad` | Propia | Datos de cada cooperativa |
| `Clientes.ConsultaExterna` | Propia | Datos de cada cooperativa |
| `Clientes.ContactoTutor` | Propia | Datos de cada cooperativa |
| `Clientes.Direcciones` | Propia | Datos de cada cooperativa |
| `Clientes.FinalidadConsentimiento` | Común | avisos comunes del DEMO sin datos de clientes |
| `Clientes.PersonaFusion` | Propia | Datos de cada cooperativa |
| `Clientes.RepresentacionEmpresarial` | Propia | Datos de cada cooperativa |
| `Clientes.RepresentanteEmpresarial` | Propia | Datos de cada cooperativa |
| `Clientes.RiesgoCliente` | Propia | Datos de cada cooperativa |
| `Clientes.RiesgoClienteAntecedente` | Propia | Datos de cada cooperativa |
| `Clientes.RiesgoEvaluacionIntento` | Propia | Datos de cada cooperativa |
| `Clientes.RiesgoReevaluacion` | Propia | Datos de cada cooperativa |
| `Clientes.SeguimientoTarea` | Propia | Datos de cada cooperativa |
| `Clientes.TramiteAlta` | Propia | Datos de cada cooperativa |
| `Contabilidad.AprobacionEstados` | Propia | Datos de cada cooperativa |
| `Contabilidad.AsientoContable` | Propia | Datos de cada cooperativa |
| `Contabilidad.AsientoDocumentoSoporte` | Propia | Datos de cada cooperativa |
| `Contabilidad.AsientoManualAnulacion` | Propia | Datos de cada cooperativa |
| `Contabilidad.AsientoManualLinea` | Propia | Datos de cada cooperativa |
| `Contabilidad.CierreDiario` | Propia | Datos de cada cooperativa |
| `Contabilidad.ClaseCuentaProducto` | Propia | Datos de cada cooperativa |
| `Contabilidad.ConceptoContable` | Propia | Datos de cada cooperativa |
| `Contabilidad.CuentaProducto` | Propia | Datos de cada cooperativa |
| `Contabilidad.CuentasContables` | Propia | Datos de cada cooperativa |
| `Contabilidad.ElementoCUC` | Común | Elementos del catálogo único, iguales para todas |
| `Contabilidad.EvidenciaCorteE201` | Propia | Datos de cada cooperativa |
| `Contabilidad.FechaContable` | Propia | Datos de cada cooperativa |
| `Contabilidad.Feriado` | Propia | Datos de cada cooperativa |
| `Contabilidad.FeriadoNacional` | Común | feriados nacionales comunes: los registra plataforma |
| `Contabilidad.ImportacionCatalogo` | Propia | Datos de cada cooperativa |
| `Contabilidad.MovimientosContables` | Propia | Datos de cada cooperativa |
| `Contabilidad.PeriodoContable` | Propia | Datos de cada cooperativa |
| `Contabilidad.PlantillaAsiento` | Propia | Datos de cada cooperativa |
| `Contabilidad.PlantillaAsientoDetalle` | Propia | Datos de cada cooperativa |
| `Contabilidad.PlantillaBoveda` | Propia | Datos de cada cooperativa |
| `Contabilidad.RolCuentaProducto` | Común | Roles contables definidos por el sistema |
| `Contabilidad.TiposAsiento` | Común | Tipos usados por el código |
| `Credito.Configuracion` | Propia | Datos de cada cooperativa |
| `Credito.ConsentimientoSeguroPlan` | Propia | Datos de cada cooperativa |
| `Credito.ConsentimientoSeguroSolicitud` | Propia | Datos de cada cooperativa |
| `Credito.Credito` | Propia | Datos de cada cooperativa |
| `Credito.CreditoAbonoCuotaAnterior` | Propia | Datos de cada cooperativa |
| `Credito.CreditoAbonoPlan` | Propia | Datos de cada cooperativa |
| `Credito.CreditoAprobacion` | Propia | Datos de cada cooperativa |
| `Credito.CreditoCancelacionEfectivo` | Propia | Datos de cada cooperativa |
| `Credito.CreditoCarteraEvento` | Propia | Datos de cada cooperativa |
| `Credito.CreditoClasificacion` | Propia | Datos de cada cooperativa |
| `Credito.CreditoCondicionesAprobacion` | Propia | Datos de cada cooperativa |
| `Credito.CreditoCorteMensual` | Propia | Datos de cada cooperativa |
| `Credito.CreditoCuota` | Propia | Datos de cada cooperativa |
| `Credito.CreditoCuotaAbono` | Propia | Datos de cada cooperativa |
| `Credito.CreditoCuotaMora` | Propia | Datos de cada cooperativa |
| `Credito.CreditoCuotaPago` | Propia | Datos de cada cooperativa |
| `Credito.CreditoCuotaPagoMora` | Propia | Datos de cada cooperativa |
| `Credito.CreditoCuotaPagoReverso` | Propia | Datos de cada cooperativa |
| `Credito.CreditoDebitoConsentimiento` | Propia | Datos de cada cooperativa |
| `Credito.CreditoDebitoIntento` | Propia | Datos de cada cooperativa |
| `Credito.CreditoDesembolso` | Propia | Datos de cada cooperativa |
| `Credito.CreditoDevengo` | Propia | Datos de cada cooperativa |
| `Credito.CreditoDevengoDia` | Propia | Datos de cada cooperativa |
| `Credito.CreditoDocumento` | Propia | Datos de cada cooperativa |
| `Credito.CreditoEvento` | Propia | Datos de cada cooperativa |
| `Credito.CreditoEvidenciaDesembolso` | Propia | Datos de cada cooperativa |
| `Credito.CreditoFirmaSolicitud` | Propia | Datos de cada cooperativa |
| `Credito.CreditoGarante` | Propia | Datos de cada cooperativa |
| `Credito.CreditoMaduracionDetalle` | Propia | Datos de cada cooperativa |
| `Credito.CreditoMaduracionMes` | Propia | Datos de cada cooperativa |
| `Credito.CreditoPlanAmortizacion` | Propia | Datos de cada cooperativa |
| `Credito.CreditoPlanDetalleRubro` | Propia | Datos de cada cooperativa |
| `Credito.CreditoPlanDocumento` | Propia | Datos de cada cooperativa |
| `Credito.CreditoPlanPendiente` | Propia | Datos de cada cooperativa |
| `Credito.CreditoRefinanciacion` | Propia | Datos de cada cooperativa |
| `Credito.CreditoResumen` | Propia | Datos de cada cooperativa |
| `Credito.CreditoRevisionAplicada` | Propia | Datos de cada cooperativa |
| `Credito.CreditoRevisionInteres` | Propia | Datos de cada cooperativa |
| `Credito.CreditoRevisionProvision` | Propia | Datos de cada cooperativa |
| `Credito.CreditoRevisionSolicitud` | Propia | Datos de cada cooperativa |
| `Credito.CreditoRevisionVoto` | Propia | Datos de cada cooperativa |
| `Credito.CreditoSolicitud` | Propia | Datos de cada cooperativa |
| `Credito.CreditoSolicitudHistorialEstado` | Propia | Datos de cada cooperativa |
| `Credito.CuentaPagoRubro` | Propia | Datos de cada cooperativa |
| `Credito.Garante` | Propia | Datos de cada cooperativa |
| `Credito.GaranteBien` | Propia | Datos de cada cooperativa |
| `Credito.Impuesto` | Propia | Datos de cada cooperativa |
| `Credito.ParametroPolitica` | Propia | Datos de cada cooperativa |
| `Credito.ReporteBuro` | Propia | Datos de cada cooperativa |
| `Credito.SegmentoCredito` | Común | Segmentos del regulador |
| `Credito.Seguro` | Propia | Datos de cada cooperativa |
| `Credito.SituacionFinanciera` | Propia | Datos de cada cooperativa |
| `Credito.TasaInteres` | Propia | Datos de cada cooperativa |
| `Credito.TipoCredito` | Propia | Datos de cada cooperativa |
| `Credito.TipoCreditoImpuesto` | Propia | Datos de cada cooperativa |
| `Credito.TipoCreditoSeguro` | Propia | Datos de cada cooperativa |
| `Cuentas.AsignacionRedencion` | Propia | Datos de cada cooperativa |
| `Cuentas.CertificadoAportacion` | Propia | Datos de cada cooperativa |
| `Cuentas.CertificadoMovimiento` | Propia | Datos de cada cooperativa |
| `Cuentas.Cuenta` | Propia | Datos de cada cooperativa |
| `Cuentas.CuentaAutorizado` | Propia | Datos de cada cooperativa |
| `Cuentas.CuentaEvento` | Propia | Datos de cada cooperativa |
| `Cuentas.InteresCapitalizacion` | Propia | Datos de cada cooperativa |
| `Cuentas.InteresCapitalizacionDetalle` | Propia | Datos de cada cooperativa |
| `Cuentas.InteresDevengado` | Propia | Datos de cada cooperativa |
| `Cuentas.InteresDia` | Propia | Datos de cada cooperativa |
| `Cuentas.MovimientoTransaccion` | Propia | Datos de cada cooperativa |
| `Cuentas.PagoJudicial` | Propia | Datos de cada cooperativa |
| `Cuentas.PagoRedencion` | Propia | Datos de cada cooperativa |
| `Cuentas.RedencionAportes` | Propia | Datos de cada cooperativa |
| `Cuentas.Retencion` | Propia | Datos de cada cooperativa |
| `Notificaciones.AlertaNegocio` | Propia | Datos de cada cooperativa |
| `Notificaciones.AlertaNegocioHistorial` | Propia | Datos de cada cooperativa |
| `Notificaciones.Aplazamiento` | Propia | Datos de cada cooperativa |
| `Notificaciones.Envio` | Propia | Datos de cada cooperativa |
| `Notificaciones.EnvioComposicion` | Propia | Datos de cada cooperativa |
| `Notificaciones.EnvioContactoAnterior` | Propia | Datos de cada cooperativa |
| `Notificaciones.EnvioContenido` | Propia | Datos de cada cooperativa |
| `Notificaciones.Intento` | Propia | Datos de cada cooperativa |
| `Notificaciones.OrdenCanal` | Propia | Datos de cada cooperativa |
| `Notificaciones.Plantilla` | Propia | Datos de cada cooperativa |
| `Notificaciones.PlantillaAdjunto` | Propia | Datos de cada cooperativa |
| `Notificaciones.PlantillaVersion` | Propia | Datos de cada cooperativa |
| `Notificaciones.PreferenciaAviso` | Propia | Datos de cada cooperativa |
| `Notificaciones.ReglaNegocio` | Propia | Datos de cada cooperativa |
| `Notificaciones.Suscripcion` | Propia | Datos de cada cooperativa |
| `Organizacion.ActividadOficina` | Propia | Datos de cada cooperativa |
| `Organizacion.Agencia` | Propia | Datos de cada cooperativa |
| `Organizacion.AutorizacionOperacion` | Propia | Datos de cada cooperativa |
| `Organizacion.DignidadGobierno` | Propia | Datos de cada cooperativa |
| `Organizacion.Entidad` | Registro de entidades | registro de entidades: se lee para resolverla |
| `Organizacion.LimiteSegmento` | Común | límites que fija la norma para todo el sector |
| `Organizacion.MiembroGobierno` | Propia | Datos de cada cooperativa |
| `Organizacion.OrganoGobierno` | Propia | Datos de cada cooperativa |
| `Organizacion.SegmentoEntidad` | Propia | Datos de cada cooperativa |
| `Parametros.Ayuda` | Propia | Datos de cada cooperativa |
| `Parametros.CampoAdicional` | Propia | Datos de cada cooperativa |
| `Parametros.CampoRol` | Propia | Datos de cada cooperativa |
| `Parametros.CampoValor` | Propia | Datos de cada cooperativa |
| `Parametros.DisenoComprobante` | Propia | Datos de cada cooperativa |
| `Parametros.Etiqueta` | Propia | Datos de cada cooperativa |
| `Parametros.LimiteOperacion` | Propia | Datos de cada cooperativa |
| `Parametros.Parametro` | Común | Definición del parámetro; el valor es por entidad |
| `Parametros.ParametroValor` | Propia | Datos de cada cooperativa |
| `Parametros.SerieIndice` | Propia | Datos de cada cooperativa |
| `Parametros.SerieIndiceValor` | Propia | Datos de cada cooperativa |
| `Parametros.SerieOficial` | Común | índices oficiales comunes: los publica plataforma |
| `Parametros.SerieOficialValor` | Común | índices oficiales comunes: los publica plataforma |
| `ProductosFinancieros.GrupoProducto` | Propia | Datos de cada cooperativa |
| `ProductosFinancieros.Producto` | Propia | Datos de cada cooperativa |
| `ProductosFinancieros.ProductoCanalCupo` | Propia | Datos de cada cooperativa |
| `ProductosFinancieros.ProductoComision` | Propia | Datos de cada cooperativa |
| `ProductosFinancieros.ProductoRestriccion` | Propia | Datos de cada cooperativa |
| `ProductosFinancieros.ProductoSeguro` | Propia | Datos de cada cooperativa |
| `ProductosFinancieros.ProductoSistemaAmortizacion` | Propia | Datos de cada cooperativa |
| `ProductosFinancieros.ProductoTasaInteres` | Propia | Datos de cada cooperativa |
| `ProductosFinancieros.Red` | Propia | Datos de cada cooperativa |
| `ProductosFinancieros.ReglaNumeracion` | Propia | Datos de cada cooperativa |
| `ProductosFinancieros.SecuenciaCuenta` | Propia | Datos de cada cooperativa |
| `ProductosFinancieros.SubProducto` | Propia | Datos de cada cooperativa |
| `ProductosFinancieros.SubProductoCalendario` | Propia | Datos de cada cooperativa |
| `ProductosFinancieros.SubProductoCondicion` | Propia | Datos de cada cooperativa |
| `ProductosFinancieros.TipoProducto` | Común | Tipos del sistema |
| `ProductosFinancieros.TipoRestriccion` | Común | Tipos del sistema |
| `Reportes.Definicion` | Común | Definiciones en código |
| `Reportes.Ejecucion` | Propia | Datos de cada cooperativa |
| `Seguridad.AprobacionAplicada` | Propia | Datos de cada cooperativa |
| `Seguridad.CodigoVerificacion` | Propia | Datos de cada cooperativa |
| `Sistema.Absorcion` | Propia | Datos de cada cooperativa |
| `Sistema.AbsorcionCarga` | Propia | Datos de cada cooperativa |
| `Sistema.AbsorcionCuadre` | Propia | Datos de cada cooperativa |
| `Sistema.AbsorcionEquivalencia` | Propia | Datos de cada cooperativa |
| `Sistema.AbsorcionNumero` | Propia | Datos de cada cooperativa |
| `Sistema.ArchivoDefinicion` | Propia | Datos de cada cooperativa |
| `Sistema.ArchivoProgramacion` | Propia | Datos de cada cooperativa |
| `Sistema.Lote` | Propia | Datos de cada cooperativa |
| `Sistema.LoteFila` | Propia | Datos de cada cooperativa |
| `Tarjeta.BIN` | Propia | Datos de cada cooperativa |
| `Tarjeta.CambioPINATMAplicado` | Propia | Datos de cada cooperativa |
| `Tarjeta.EnviosTarjeta` | Propia | Datos de cada cooperativa |
| `Tarjeta.SolicitudAprobacionPendiente` | Propia | Datos de cada cooperativa |
| `Tarjeta.Tarjeta` | Propia | Datos de cada cooperativa |
| `Tarjeta.TarjetaHis` | Propia | Datos de cada cooperativa |
| `Tarjeta.TransicionEstado` | Común | Máquina de estados del sistema |
| `Transacciones.CategoriaServicio` | Propia | Datos de cada cooperativa |
| `Transacciones.Comisiones` | Propia | Datos de cada cooperativa |
| `Transacciones.ComisionImpuesto` | Propia | Datos de cada cooperativa |
| `Transacciones.ComisionTipoTransaccion` | Propia | Datos de cada cooperativa |
| `Transacciones.ComisionValor` | Propia | Datos de cada cooperativa |
| `Transacciones.ComprobanteImpresion` | Propia | Datos de cada cooperativa |
| `Transacciones.ExoneracionComision` | Propia | Datos de cada cooperativa |
| `Transacciones.IntencionInterbancaria` | Propia | Datos de cada cooperativa |
| `Transacciones.InterbancariaAuxiliar` | Propia | Datos de cada cooperativa |
| `Transacciones.InterbancariaConciliacion` | Propia | Datos de cada cooperativa |
| `Transacciones.InterbancariaConfiguracion` | Propia | Datos de cada cooperativa |
| `Transacciones.InterbancariaEfecto` | Propia | Datos de cada cooperativa |
| `Transacciones.InterbancariaEvento` | Propia | Datos de cada cooperativa |
| `Transacciones.InterbancariaResolucion` | Propia | Datos de cada cooperativa |
| `Transacciones.InterbancariaResultado` | Propia | Datos de cada cooperativa |
| `Transacciones.InterbancariaTrabajo` | Propia | Datos de cada cooperativa |
| `Transacciones.InterbancariaTransitoAuxiliar` | Propia | Datos de cada cooperativa |
| `Transacciones.InterbancariaTransitoConciliacion` | Propia | Datos de cada cooperativa |
| `Transacciones.InterbancariaTransitoDiferencia` | Propia | Datos de cada cooperativa |
| `Transacciones.LoteInterbancario` | Propia | Datos de cada cooperativa |
| `Transacciones.OperacionInusual` | Propia | Datos de cada cooperativa |
| `Transacciones.OrdenInterbancaria` | Propia | Datos de cada cooperativa |
| `Transacciones.RechazoVentanillaSinCuenta` | Propia | Datos de cada cooperativa |
| `Transacciones.ReintentoVentanilla` | Propia | Datos de cada cooperativa |
| `Transacciones.SecuenciaComprobante` | Propia | Datos de cada cooperativa |
| `Transacciones.SecuenciaDiaria` | Propia | Datos de cada cooperativa |
| `Transacciones.TipoTransaccion` | Común | Códigos usados por el código |
| `Transacciones.TipoTransaccionCanal` | Común | Matriz del sistema (revisar si una entidad puede apagar canales) |
| `Transacciones.Transaccion` | Propia | Datos de cada cooperativa |
| `Transacciones.TransaccionComision` | Propia | Datos de cada cooperativa |
| `Transacciones.TransaccionPersona` | Propia | Datos de cada cooperativa |
| `Transacciones.TransferenciaRecibida` | Propia | Datos de cada cooperativa |

## seguridad (58 tablas)

| Tabla | Grupo | Motivo |
|---|---|---|
| `Auditoria.AccesoSinEntidad` | Técnica | bitácora de plataforma: accesos sin cooperativa resuelta |
| `Auditoria.Alerta` | Propia | Datos de cada cooperativa |
| `Auditoria.AlertaEvento` | Propia | Datos de cada cooperativa |
| `Auditoria.Auditoria` | Propia | Datos de cada cooperativa |
| `Auditoria.AuditoriaArchivo` | Propia | Datos de cada cooperativa |
| `Auditoria.EventoDetalle` | Propia | Datos de cada cooperativa |
| `Auditoria.EventoDetalleArchivo` | Propia | Datos de cada cooperativa |
| `Auditoria.EventoPendiente` | Propia | Datos de cada cooperativa |
| `Auditoria.ReglaAlerta` | Propia | Datos de cada cooperativa |
| `Auditoria.TipoEvento` | Común | Catálogo de eventos del código |
| `Auditoria.VerificacionIntegridad` | Propia | Datos de cada cooperativa |
| `Organizacion.Cargo` | Propia | Datos de cada cooperativa |
| `Organizacion.Encargo` | Propia | Datos de cada cooperativa |
| `Organizacion.Entidad` | Registro de entidades | registro de entidades: se lee para resolverla |
| `Organizacion.EntidadModulo` | Registro de entidades | módulos contratados, parte del registro |
| `Organizacion.Ocupacion` | Propia | Datos de cada cooperativa |
| `Organizacion.Unidad` | Propia | Datos de cada cooperativa |
| `Organizacion.UsuarioAgencia` | Propia | Datos de cada cooperativa |
| `Organizacion.UsuarioAgenciaHistorial` | Propia | Datos de cada cooperativa |
| `Organizacion.UsuarioAtajoInicio` | Propia | Datos de cada cooperativa |
| `Organizacion.Usuarios` | Propia | Datos de cada cooperativa |
| `Pruebas.PanFicticio` | Técnica | Solo pruebas |
| `Seguridad.AccesoFuncionRol` | Propia | Datos de cada cooperativa |
| `Seguridad.AccesoPorCertificar` | Propia | Datos de cada cooperativa |
| `Seguridad.AdministradorPlataforma` | Común | administra el registro, por encima de las entidades |
| `Seguridad.AprobacionAplicada` | Propia | Datos de cada cooperativa |
| `Seguridad.Bloqueos` | Propia | Datos de cada cooperativa |
| `Seguridad.CampanaCertificacion` | Propia | Datos de cada cooperativa |
| `Seguridad.ContextoAgenciaSesion` | Propia | Datos de cada cooperativa |
| `Seguridad.DirectorioPersonal` | Propia | Datos de cada cooperativa |
| `Seguridad.E607CatalogoPropiedad` | Común | Catálogo de la base |
| `Seguridad.EntregaSiem` | Propia | Datos de cada cooperativa |
| `Seguridad.EventoPersonal` | Propia | Datos de cada cooperativa |
| `Seguridad.HorarioRolPermiso` | Propia | Datos de cada cooperativa |
| `Seguridad.InterbancariaCorrelacion` | Propia | Datos de cada cooperativa |
| `Seguridad.LogTransacciones` | Propia | Datos de cada cooperativa |
| `Seguridad.PermisoCampoRol` | Propia | Datos de cada cooperativa |
| `Seguridad.PermisoIncompatible` | Propia | Datos de cada cooperativa |
| `Seguridad.PestanaRol` | Propia | Datos de cada cooperativa |
| `Seguridad.RevisionCritica` | Propia | Datos de cada cooperativa |
| `Seguridad.RolCritico` | Propia | Datos de cada cooperativa |
| `Seguridad.SesionActividad` | Técnica | Clave: huella de sesión |
| `Seguridad.Sesiones` | Propia | Datos de cada cooperativa |
| `Seguridad.SesionesATMRevocadas` | Técnica | Clave: identificador de token |
| `Seguridad.SesionInvalidada` | Técnica | Clave: huella de sesión |
| `Seguridad.SesionPersonal` | Propia | Datos de cada cooperativa |
| `Seguridad.SincronizacionProveedor` | Propia | Datos de cada cooperativa |
| `Seguridad.SolicitudAprobacion` | Propia | Datos de cada cooperativa |
| `Seguridad.SolicitudAprobacionEvento` | Propia | Datos de cada cooperativa |
| `Seguridad.TransaccionesInterfaz` | Común | Catálogo de transacciones del sistema |
| `Sistema.ResumenAprobaciones` | Propia | Datos de cada cooperativa |
| `Sistema.Tarea` | Común | Definición de tareas; la ejecución sí es por entidad |
| `Sistema.TareaEjecucion` | Propia | Datos de cada cooperativa |
| `Sistema.TareaEntidad` | Propia | Datos de cada cooperativa |
| `Tarjetas.CambioPINATMOperacion` | Propia | Datos de cada cooperativa |
| `Tarjetas.TarjetaDatosSeguros` | Propia | Datos de cada cooperativa |
| `Tarjetas.TarjetaNumeroCifrado` | Propia | Datos de cada cooperativa |
| `Tarjetas.TarjetaPIN` | Propia | Datos de cada cooperativa |
