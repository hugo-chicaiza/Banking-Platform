"""Semillas iniciales por entidad para CooperativaDB y SeguridadDB.

Copia desde una entidad plantilla (por defecto la 1) los catálogos y parámetros
propios, el plan de cuentas, la agencia matriz y las numeraciones, sin copiar
socios, cuentas, tarjetas ni movimientos.

Lee dentro de ``en_entidad(plantilla)`` y escribe dentro de ``en_entidad(nueva)``.
Cada tabla declara su clave natural: lo que la entidad ya tiene no se duplica ni
se modifica. En las tablas con vigencias, si ya hay filas para el mismo alcance
no se agrega ninguna de la plantilla. Cada base va en una transacción; si falla
SeguridadDB, se repite el comando.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import (
    Column,
    Connection,
    MetaData,
    Table,
    column,
    func,
    insert,
    inspect,
    select,
    table,
)
from sqlalchemy.dialects.mssql import ROWVERSION, TIMESTAMP

from app.core.database.db import DbName, get_engine
from app.core.database.entidad import Entidad, en_entidad
from app.modules.creditos.configuracion_schemas import POR_SUBPRODUCTO

logger = logging.getLogger(__name__)

PLANTILLA_POR_DEFECTO = 1
# Columnas obligatorias de autoría cuando no se indica un usuario de la entidad
USUARIO_SIEMBRA = 0
PENDIENTE = "PENDIENTE"
FECHA_PENDIENTE = date(1900, 1, 1)

_COLUMNAS_USUARIO = frozenset(
    {"CreadoPor", "AprobadoPor", "ModificadoPor", "RegistradoPor", "AsignadoPor"}
)
# Trazas de la plantilla: nunca se copian
_COLUMNAS_TRAZA = _COLUMNAS_USUARIO | {
    "IdSolicitud",
    "FechaAprobacion",
    "IdValorAnterior",
    "VigenciaHastaAnterior",
}

Clave = tuple[str, str]
Fila = dict[str, Any]


class SemillaError(ValueError):
    """La siembra no puede completarse sin dejar datos incorrectos."""


@dataclass(frozen=True)
class TablaSemilla:
    """Definición de una tabla propia incluida en la siembra inicial."""

    esquema: str
    tabla: str
    clave_natural: tuple[str, ...]
    id: str | None = None
    alcance: tuple[str, ...] = ()
    # (columna, tabla padre); cubre también lo que no tiene FK declarada
    referencias: tuple[tuple[str, Clave], ...] = ()
    filtros: tuple[tuple[str, tuple[Any, ...]], ...] = ()
    sobreescrituras: tuple[tuple[str, Any], ...] = ()

    @property
    def clave(self) -> Clave:
        return (self.esquema, self.tabla)

    @property
    def nombre_completo(self) -> str:
        return f"{self.esquema}.{self.tabla}"


_AGENCIA = ("Organizacion", "Agencia")
_CUENTA = ("Contabilidad", "CuentasContables")
_CONCEPTO = ("Contabilidad", "ConceptoContable")
_FERIADO = ("Contabilidad", "Feriado")
_PLANTILLA = ("Contabilidad", "PlantillaAsiento")
_CLASE = ("Contabilidad", "ClaseCuentaProducto")
_GRUPO = ("ProductosFinancieros", "GrupoProducto")
_RED = ("ProductosFinancieros", "Red")
_BIN = ("Tarjeta", "BIN")
_TIPO_CREDITO = ("Credito", "TipoCredito")
_TASA = ("Credito", "TasaInteres")
_CAMPO = ("Parametros", "CampoAdicional")
_SERIE = ("Parametros", "SerieIndice")
_SEGURO = ("Credito", "Seguro")
_IMPUESTO = ("Credito", "Impuesto")
_CONFIGURACION = ("Credito", "Configuracion")
_PRODUCTO = ("ProductosFinancieros", "Producto")
_SUBPRODUCTO = ("ProductosFinancieros", "SubProducto")
_REGLA = ("ProductosFinancieros", "ReglaNumeracion")
_CATEGORIA = ("Transacciones", "CategoriaServicio")
_COMISION = ("Transacciones", "Comisiones")
_COMISION_VALOR = ("Transacciones", "ComisionValor")
_INTERBANCARIA = ("Transacciones", "InterbancariaConfiguracion")

_REGLA_NEGOCIO = ("Notificaciones", "ReglaNegocio")

_A_PRODUCTO = (("IdProducto", _PRODUCTO), ("IdSubProducto", _SUBPRODUCTO))
_ACTIVO = (("Estado", ("A",)),)


# El orden es el de las dependencias: cada padre va antes que sus hijos.
TABLAS_COOPERATIVA: tuple[TablaSemilla, ...] = (
    TablaSemilla(
        *_AGENCIA,
        ("TipoAgencia",),
        id="IdAgencia",
        filtros=(("TipoAgencia", ("Matriz",)),),
        # Datos de la oficina de la plantilla: la cooperativa nueva registra los suyos
        sobreescrituras=(
            ("Telefono", None),
            ("Direccion", None),
            ("CodigoSeps", None),
            ("Responsable", None),
            ("ResolucionApertura", None),
            ("FechaInformeAsambleaApertura", None),
            ("PermisoFuncionamiento", None),
            ("FechaCierre", None),
            ("ResolucionCierre", None),
            ("FechaAvisoCierre", None),
            ("CierreDispuestoPorControl", None),
            ("FechaInformeAsambleaCierre", None),
        ),
    ),
    TablaSemilla(
        *_CUENTA,
        ("CodigoCuenta",),
        id="IdCuentaContable",
        referencias=(("IdCuentaSuperior", _CUENTA),),
        sobreescrituras=(("Saldo", 0),),
    ),
    TablaSemilla(*_CONCEPTO, ("CodigoConcepto",), id="IdConceptoContable"),
    # Lo que la entidad puede borrar o mover solo se siembra si no tiene nada
    TablaSemilla(
        *_FERIADO,
        ("FechaDesde", "IdCiudad"),
        id="IdFeriado",
        alcance=("IdEntidad",),
    ),
    TablaSemilla(
        "Contabilidad",
        "FechaContable",
        ("Fecha",),
        alcance=("IdEntidad",),
        referencias=(("IdFeriado", _FERIADO),),
    ),
    # Cada entidad abre y cierra sus meses: la nueva los recibe todos abiertos
    TablaSemilla(
        "Contabilidad",
        "PeriodoContable",
        ("Anio", "Mes"),
        sobreescrituras=(
            ("Estado", "ABIERTO"),
            ("FechaCierre", None),
            ("CerradoPor", None),
        ),
    ),
    TablaSemilla(
        *_PLANTILLA,
        ("CodigoPlantilla", "Version"),
        id="IdPlantillaAsiento",
        alcance=("CodigoPlantilla",),
        referencias=(("IdConceptoContable", _CONCEPTO),),
    ),
    TablaSemilla(
        "Contabilidad",
        "PlantillaAsientoDetalle",
        ("IdPlantillaAsiento", "Orden"),
        alcance=("IdPlantillaAsiento",),
        referencias=(
            ("IdPlantillaAsiento", _PLANTILLA),
            ("IdCuentaContable", _CUENTA),
        ),
    ),
    TablaSemilla(
        "Contabilidad",
        "PlantillaBoveda",
        ("IdAgencia", "TipoMovimiento", "Naturaleza"),
        referencias=(("IdCuentaDebito", _CUENTA), ("IdCuentaCredito", _CUENTA)),
    ),
    TablaSemilla(
        "Parametros",
        "ParametroValor",
        ("IdParametro", "IdAgencia", "VigenciaDesde"),
        alcance=("IdParametro", "IdAgencia"),
        filtros=_ACTIVO,
    ),
    TablaSemilla(
        "Parametros",
        "LimiteOperacion",
        ("CodigoTipoTransaccion", "IdCanal", "GrupoID", "IdAgencia", "VigenciaDesde"),
        alcance=("CodigoTipoTransaccion", "IdCanal", "GrupoID", "IdAgencia"),
        filtros=_ACTIVO,
    ),
    # Personalización: definiciones y textos; lo que la entidad puede quitar solo se
    # siembra si no tiene nada
    TablaSemilla(*_CAMPO, ("Ambito", "Clave"), id="IdCampo"),
    TablaSemilla(
        "Parametros",
        "CampoRol",
        ("IdCampo", "Rol"),
        alcance=("IdEntidad",),
        referencias=(("IdCampo", _CAMPO),),
    ),
    TablaSemilla("Parametros", "Etiqueta", ("Clave", "Idioma"), alcance=("IdEntidad",)),
    TablaSemilla(
        "Parametros",
        "Ayuda",
        ("Pantalla", "Idioma", "VersionApp"),
        alcance=("IdEntidad",),
    ),
    # Una serie con algún valor propio no recibe los de la plantilla
    TablaSemilla(*_SERIE, ("Codigo",), id="IdSerie"),
    TablaSemilla(
        "Parametros",
        "SerieIndiceValor",
        ("IdSerie", "Fecha", "Revision"),
        alcance=("IdSerie",),
        referencias=(("IdSerie", _SERIE),),
    ),
    TablaSemilla(*_GRUPO, ("Codigo",), id="IdGrupoProducto"),
    TablaSemilla(*_RED, ("CodigoRed",), id="IdRed"),
    TablaSemilla(*_BIN, ("CodigoBIN",), id="IdBIN", referencias=(("IdRed", _RED),)),
    TablaSemilla(*_TIPO_CREDITO, ("CodigoTipoCredito",), id="IdTipoCredito"),
    TablaSemilla(
        *_CLASE,
        (
            "IdTipoProducto",
            "IdTipoCredito",
            "SegmentoCredito",
            "CodigoRol",
            "Situacion",
            "Condicion",
            "Tramo",
        ),
        id="IdClase",
        referencias=(("IdTipoCredito", _TIPO_CREDITO),),
    ),
    TablaSemilla(
        *_TASA,
        (
            "TipoTasa",
            "IdTipoCredito",
            "PlazoMaximoMeses",
            "MontoMinimo",
            "MontoMaximo",
            "TasaNominalAnual",
            "VigenciaDesde",
        ),
        id="IdTasaInteres",
        alcance=("TipoTasa", "IdTipoCredito"),
        referencias=(("IdTipoCredito", _TIPO_CREDITO),),
    ),
    TablaSemilla(
        *_SEGURO,
        ("CodigoSeguro",),
        id="IdSeguro",
        referencias=(("IdGrupoProducto", _GRUPO), ("IdCuentaContable", _CUENTA)),
    ),
    TablaSemilla(
        *_IMPUESTO,
        ("CodigoImpuesto",),
        id="IdImpuesto",
        referencias=(("IdCuentaContable", _CUENTA),),
    ),
    TablaSemilla(
        "Credito",
        "TipoCreditoImpuesto",
        ("IdTipoCredito", "IdImpuesto"),
        referencias=(("IdTipoCredito", _TIPO_CREDITO), ("IdImpuesto", _IMPUESTO)),
    ),
    TablaSemilla(
        "Credito",
        "TipoCreditoSeguro",
        ("IdTipoCredito", "IdSeguro"),
        referencias=(("IdTipoCredito", _TIPO_CREDITO), ("IdSeguro", _SEGURO)),
    ),
    TablaSemilla(
        *_PRODUCTO,
        ("CodigoProducto",),
        id="IdProducto",
        referencias=(
            ("IdRed", _RED),
            ("IdTipoCredito", _TIPO_CREDITO),
            ("IdGrupoProducto", _GRUPO),
        ),
    ),
    TablaSemilla(
        *_SUBPRODUCTO,
        ("CodigoSubProducto",),
        id="IdSubProducto",
        referencias=(("IdProducto", _PRODUCTO), ("IdBIN", _BIN)),
    ),
    TablaSemilla(
        "ProductosFinancieros",
        "SubProductoCondicion",
        ("IdSubProducto", "VigenciaDesde"),
        alcance=("IdSubProducto",),
        referencias=(("IdSubProducto", _SUBPRODUCTO),),
        # Las pendientes dependen de una solicitud de la plantilla
        filtros=(("Estado", ("Vigente", "Programada")),),
    ),
    TablaSemilla(
        "ProductosFinancieros",
        "SubProductoCalendario",
        ("IdSubProducto", "VigenciaDesde", "Revision"),
        alcance=("IdSubProducto",),
        referencias=(("IdSubProducto", _SUBPRODUCTO),),
    ),
    TablaSemilla(
        "ProductosFinancieros",
        "ProductoCanalCupo",
        ("IdSubProducto", "IdCanal", "VigenciaDesde"),
        alcance=("IdSubProducto", "IdCanal"),
        referencias=(("IdSubProducto", _SUBPRODUCTO),),
        filtros=(("EstadoCupo", ("A",)),),
    ),
    TablaSemilla(
        "ProductosFinancieros",
        "ProductoRestriccion",
        ("IdSubProducto", "TipoRestriccion", "VigenciaDesde"),
        alcance=("IdSubProducto", "TipoRestriccion"),
        referencias=(("IdSubProducto", _SUBPRODUCTO),),
        filtros=_ACTIVO,
    ),
    TablaSemilla(
        "ProductosFinancieros",
        "ProductoSeguro",
        ("IdProducto", "IdSubProducto", "IdSeguro"),
        referencias=_A_PRODUCTO + (("IdSeguro", _SEGURO),),
    ),
    TablaSemilla(
        "ProductosFinancieros",
        "ProductoSistemaAmortizacion",
        ("IdProducto", "IdSubProducto", "CodigoSistema"),
        referencias=_A_PRODUCTO,
    ),
    TablaSemilla(
        "ProductosFinancieros",
        "ProductoTasaInteres",
        ("IdProducto", "IdSubProducto", "IdTasaInteres"),
        referencias=_A_PRODUCTO + (("IdTasaInteres", _TASA),),
    ),
    TablaSemilla(
        "Credito",
        "CuentaPagoRubro",
        ("IdSubProducto", "CodigoRubro", "VigenciaDesde"),
        alcance=("IdSubProducto", "CodigoRubro"),
        referencias=(("IdSubProducto", _SUBPRODUCTO), ("IdCuentaContable", _CUENTA)),
    ),
    TablaSemilla(
        *_CONFIGURACION,
        ("Clase", "Alcance", "VigenciaDesde"),
        alcance=("Clase", "Alcance"),
    ),
    TablaSemilla(
        *_CATEGORIA,
        ("Codigo",),
        id="Codigo",
        referencias=(("IdCuentaContable", _CUENTA),),
    ),
    # ComisionValor no se copia: lo crea el disparador con la tarifa de esta fila
    TablaSemilla(
        *_COMISION,
        ("CodigoComision",),
        id="IdComision",
        referencias=(
            ("Categoria", _CATEGORIA),
            ("IdGrupoProducto", _GRUPO),
            ("IdCuentaContableIngreso", _CUENTA),
        ),
    ),
    TablaSemilla(
        "Transacciones",
        "ComisionTipoTransaccion",
        ("CodigoTipoTransaccion", "IdCanal", "IdComision", "VigenciaDesde"),
        alcance=("CodigoTipoTransaccion", "IdCanal"),
        referencias=(("IdComision", _COMISION),),
        filtros=_ACTIVO,
    ),
    TablaSemilla(
        "Transacciones",
        "ExoneracionComision",
        ("IdComision", "IdProducto", "IdSubProducto", "TipoCliente", "VigenciaDesde"),
        alcance=("IdComision", "IdProducto", "IdSubProducto", "TipoCliente"),
        referencias=_A_PRODUCTO + (("IdComision", _COMISION),),
        filtros=_ACTIVO,
    ),
    TablaSemilla(
        *_INTERBANCARIA,
        ("IdAgencia", "Hito", "VigenciaDesde"),
        alcance=("IdAgencia", "Hito"),
    ),
    TablaSemilla(
        "ProductosFinancieros",
        "ProductoComision",
        ("IdProducto", "IdSubProducto", "IdComision"),
        referencias=_A_PRODUCTO + (("IdComision", _COMISION),),
    ),
    TablaSemilla(
        "Contabilidad",
        "CuentaProducto",
        ("IdClase", "IdProducto", "IdSubProducto", "VigenciaDesde"),
        alcance=("IdClase", "IdProducto", "IdSubProducto"),
        referencias=_A_PRODUCTO + (("IdClase", _CLASE), ("IdCuentaContable", _CUENTA)),
        filtros=_ACTIVO,
    ),
    # Una regla usada no admite otra: si el subproducto ya tiene, no se inserta
    TablaSemilla(
        *_REGLA,
        ("IdSubProducto", "Prefijo", "LongitudSecuencia", "VigenciaDesde"),
        id="IdReglaNumeracion",
        alcance=("IdSubProducto",),
        referencias=(("IdSubProducto", _SUBPRODUCTO), ("IdReglaSecuencia", _REGLA)),
        sobreescrituras=(("Usada", False),),
    ),
    TablaSemilla(
        "ProductosFinancieros",
        "SecuenciaCuenta",
        ("IdReglaNumeracion",),
        referencias=(("IdReglaNumeracion", _REGLA),),
        sobreescrituras=(("UltimoNumero", 0),),
    ),
    TablaSemilla(
        "Transacciones",
        "SecuenciaComprobante",
        ("IdAgencia", "IdCanal"),
        sobreescrituras=(("UltimoNumero", 0),),
    ),
    # Nacen inactivas: cada entidad nombra a su responsable y las activa
    TablaSemilla(
        *_REGLA_NEGOCIO,
        ("Codigo",),
        sobreescrituras=(
            ("IdUsuarioResponsable", None),
            ("IdCargoResponsable", None),
            ("Activa", False),
            ("UltimaEvaluacionUtc", None),
            ("Version", 1),
            ("FechaModificacionUtc", None),
        ),
    ),
)

# De migraciones que un ambiente puede no tener aún: si a un grupo le falta algo se omite
# entero y se siembra todo lo demás
_OPCIONALES: tuple[tuple[str, frozenset[Clave]], ...] = (
    (
        "personalización",
        frozenset(
            ("Parametros", t)
            for t in ("CampoAdicional", "CampoRol", "Etiqueta", "Ayuda")
        ),
    ),
    (
        "calendario y series de índices",
        frozenset(
            {
                ("ProductosFinancieros", "SubProductoCalendario"),
                _SERIE,
                ("Parametros", "SerieIndiceValor"),
            }
        ),
    ),
    ("alertas de negocio", frozenset({_REGLA_NEGOCIO})),
)

# Exigen un usuario de la propia entidad nueva (FK a Organizacion.Usuarios)
TABLAS_CON_USUARIO: frozenset[Clave] = frozenset(
    {("Seguridad", "AccesoFuncionRol"), ("Seguridad", "PestanaRol")}
)

TABLAS_SEGURIDAD: tuple[TablaSemilla, ...] = (
    TablaSemilla(
        "Seguridad", "AccesoFuncionRol", ("Funcion", "Rol"), alcance=("IdEntidad",)
    ),
    TablaSemilla("Seguridad", "PestanaRol", ("Pestana",), alcance=("IdEntidad",)),
    TablaSemilla("Auditoria", "ReglaAlerta", ("Codigo",)),
)

# Se leen de la plantilla y no se copian
TABLAS_SOLO_LEIDAS: tuple[Clave, ...] = (_COMISION_VALOR,)

EXCLUIDAS = {
    "Catalogo.HomologacionCiiu": "equivalencias aprobadas para el integrador de cada entidad",
    "Catalogo.ImportacionCiiu": "archivos revisados por un usuario y una entidad concretos",
    "Catalogo.ImportacionGeografia": "historial de publicación de la entidad y su operador",
    "Catalogo.ImportacionOficial": "historial de publicación de la entidad y su operador",
    "Catalogo.DefinicionEntidad": "catálogos que cada entidad administra por separado",
    "Catalogo.ValorEntidad": "vigencias aprobadas de los catálogos de cada entidad",
    "Sistema.TareaEntidad": "solo guarda cambios; sin fila vale el catálogo",
    "Credito.ParametroPolitica": "es de solo lectura; la política va en Parametros",
    "Transacciones.ComisionImpuesto": (
        "cada tratamiento tributario exige una solicitud aprobada de la entidad"
    ),
    "Parametros.CampoValor": "son valores de los registros de cada entidad",
    "Parametros.DisenoComprobante": "el título y el pie identifican a cada entidad",
    "Canal.HorarioAtencion": "cada entidad define su horario de atención",
    "Transacciones.TipoTransaccionEntidad": "cada entidad crea sus tipos propios",
    "Transacciones.TipoTransaccionEntidadCanal": "depende de los tipos de cada entidad",
    "Transacciones.TipoTransaccionEntidadSubProducto": (
        "depende de los tipos y productos de cada entidad"
    ),
    "Organizacion.ActividadOficina": "cada entidad decide qué permite cada oficina",
    "Organizacion.AutorizacionOperacion": "depende de la autorización de cada entidad",
    "Organizacion.SegmentoEntidad": "se calcula con los activos de cada entidad",
    "ProductosFinancieros.SubProductoRequisito": "cada cooperativa decide qué exige",
    "Notificaciones.Plantilla": "cada entidad escribe y aprueba sus textos",
    "Notificaciones.PlantillaVersion": "cada entidad escribe y aprueba sus textos",
    "Notificaciones.PlantillaAdjunto": "archivos de las plantillas de cada entidad",
}

# Propias que nunca se siembran: datos de socios, operación, historial o estructura
# física que cada cooperativa crea. Toda tabla Propia nueva se declara aquí, en las
# listas de siembra o en EXCLUIDAS (lo exige scripts.revisar_filtro_entidad).
SIN_SIEMBRA: dict[DbName, dict[str, str]] = {
    "cooperativa": {
        "Sistema": (
            "ArchivoDefinicion ArchivoProgramacion Lote LoteFila "
            "Absorcion AbsorcionEquivalencia AbsorcionNumero AbsorcionCuadre "
            "AbsorcionCarga"
        ),
        "ATM": (
            "ATM CuadreATM Gaveta GavetaMovimiento LiquidacionRed PartidaRed "
            "SolicitudEfectivoATM"
        ),
        "Auditoria": "EventoPendiente",
        "Boveda": (
            "ArqueoBoveda ArqueoBovedaDenominacion BilleteSerie Boveda "
            "BovedaDenominacion CupoSolicitudMovimiento MovimientoBoveda "
            "MovimientoBovedaDenominacion NovedadCajero SolicitudMovimientoBoveda "
            "SolicitudMovimientoBovedaConteo "
            "SolicitudMovimientoBovedaDenominacion"
        ),
        "Caja": (
            "AtencionSocio CajaFisica CajerosAsignadosAgencia CuadreCaja "
            "DevolucionCajaDenominacion DevolucionesCaja DotacionCajaDenominacion "
            "DotacionesCaja InventarioJornada JornadasCaja "
            "MovimientoCajaDenominacion MovimientosCaja SolicitudDevolucion "
            "SolicitudDotacion"
        ),
        "Canal": "CanalCupoClienteCustom CuposModHis",
        "Clientes": (
            "AdjuntoAlta Cliente ClienteArchivo ClienteDocumento ClienteEmail "
            "ClienteRelacion ClientesHis ConsentimientoEmpresarial ConsentimientoFinalidad "
            "ConsultaExterna ContactoTutor "
            "Direcciones ExcepcionRequisito PersonaFusion RepresentacionEmpresarial "
            "RepresentanteEmpresarial RiesgoCliente RiesgoClienteAntecedente "
            "RiesgoEvaluacionIntento RiesgoReevaluacion SeguimientoTarea TramiteAlta"
        ),
        "Contabilidad": (
            "AprobacionEstados AsientoContable AsientoDocumentoSoporte "
            "AsientoManualAnulacion AsientoManualLinea CierreDiario "
            "EvidenciaCorteE201 ImportacionCatalogo MovimientosContables"
        ),
        "Credito": (
            "ConsentimientoSeguroPlan ConsentimientoSeguroSolicitud Credito "
            "CreditoAbonoCuotaAnterior CreditoAbonoPlan CreditoAprobacion "
            "CreditoCancelacionEfectivo CreditoCarteraEvento CreditoClasificacion "
            "CreditoCondicionesAprobacion CreditoCorteMensual CreditoCuota "
            "CreditoCuotaAbono CreditoCuotaMora CreditoCuotaPago "
            "CreditoCuotaPagoMora CreditoCuotaPagoReverso "
            "CreditoDebitoConsentimiento CreditoDebitoIntento CreditoDesembolso "
            "CreditoDevengo CreditoDevengoDia CreditoDocumento CreditoEvento "
            "CreditoEvidenciaDesembolso CreditoFirmaSolicitud CreditoGarante "
            "CreditoMaduracionDetalle CreditoMaduracionMes "
            "CreditoPlanAmortizacion CreditoPlanDetalleRubro CreditoPlanDocumento "
            "CreditoPlanPendiente CreditoRefinanciacion CreditoResumen "
            "CreditoRevisionAplicada CreditoRevisionInteres "
            "CreditoRevisionProvision CreditoRevisionSolicitud "
            "CreditoRevisionVoto CreditoSolicitud CreditoSolicitudHistorialEstado "
            "Garante GaranteBien ReporteBuro SituacionFinanciera"
        ),
        "Cuentas": (
            "AsignacionRedencion CertificadoAportacion CertificadoMovimiento "
            "Cuenta CuentaAutorizado CuentaEvento "
            "InteresAjuste InteresAjusteDia InteresCapitalizacion "
            "InteresCapitalizacionDetalle InteresDevengado "
            "InteresDia MovimientoTransaccion PagoJudicial PagoRedencion "
            "RedencionAportes Retencion"
        ),
        "Notificaciones": (
            "AlertaNegocio AlertaNegocioHistorial Aplazamiento Envio "
            "EnvioComposicion EnvioContactoAnterior EnvioContenido "
            "Intento OrdenCanal PreferenciaAviso Suscripcion"
        ),
        "Organizacion": "DignidadGobierno MiembroGobierno OrganoGobierno",
        "Reportes": "Ejecucion",
        "Seguridad": "AprobacionAplicada CodigoVerificacion",
        "Tarjeta": (
            "CambioPINATMAplicado EnviosTarjeta SolicitudAprobacionPendiente "
            "Tarjeta TarjetaHis"
        ),
        "Transacciones": (
            "ComprobanteImpresion IntencionInterbancaria InterbancariaAuxiliar "
            "InterbancariaConciliacion InterbancariaEfecto InterbancariaEvento "
            "InterbancariaResolucion InterbancariaResultado InterbancariaTrabajo "
            "InterbancariaTransitoAuxiliar InterbancariaTransitoConciliacion "
            "InterbancariaTransitoDiferencia LoteInterbancario OperacionInusual OrdenInterbancaria "
            "RechazoVentanillaSinCuenta ReintentoVentanilla ReversoFechaValor SecuenciaDiaria "
            "Transaccion TransaccionComision TransaccionPersona "
            "TransaccionTipoEntidad TransferenciaRecibida"
        ),
    },
    "seguridad": {
        "Auditoria": (
            "Alerta AlertaEvento Auditoria AuditoriaArchivo EventoDetalle "
            "EventoDetalleArchivo EventoPendiente VerificacionIntegridad"
        ),
        "Organizacion": (
            "Cargo Encargo Ocupacion Unidad "
            "UsuarioAgencia UsuarioAgenciaHistorial UsuarioAtajoInicio Usuarios"
        ),
        # Cada cooperativa configura su propia política de segregación.
        "Seguridad": (
            "AccesoPorCertificar AprobacionAplicada Bloqueos CampanaCertificacion ContextoAgenciaSesion "
            "DirectorioPersonal EventoPersonal HorarioRolPermiso RevisionCritica EntregaSiem "
            "InterbancariaCorrelacion LogTransacciones PermisoCampoRol "
            "PermisoIncompatible RolCritico SesionPersonal Sesiones "
            "SincronizacionProveedor SolicitudAprobacion "
            "SolicitudAprobacionEvento"
        ),
        "Sistema": "ResumenAprobaciones TareaEjecucion",
        "Tarjetas": (
            "CambioPINATMOperacion TarjetaDatosSeguros TarjetaNumeroCifrado TarjetaPIN"
        ),
    },
}


@dataclass
class Resumen:
    """Qué se insertó, qué filas se descartaron y qué no se sembró."""

    insertadas: dict[str, int] = field(default_factory=dict)
    omitidas: dict[str, int] = field(default_factory=dict)
    excluidas: dict[str, str] = field(default_factory=lambda: dict(EXCLUIDAS))


@dataclass(frozen=True)
class _Metadatos:
    esquema: str
    tabla: str
    # (nombre, tipo, anulable), sin calculadas ni rowversion
    columnas: tuple[tuple[str, Any, bool], ...]
    identidad: str | None
    # (columna, tabla referida, columna referida)
    foraneas: tuple[tuple[str, Clave, str], ...] = ()

    @property
    def nombres(self) -> frozenset[str]:
        return frozenset(c[0] for c in self.columnas)

    @property
    def propia(self) -> bool:
        return "IdEntidad" in self.nombres

    def anulable(self, nombre: str) -> bool:
        return next(c[2] for c in self.columnas if c[0] == nombre)

    def sql(self) -> Table:
        # Sin OUTPUT: falla en tablas con disparadores; la identidad sale de scope_identity
        return Table(
            self.tabla,
            MetaData(),
            *(
                Column(
                    nombre,
                    tipo,
                    primary_key=nombre == self.identidad,
                    autoincrement=nombre == self.identidad,
                )
                for nombre, tipo, _ in self.columnas
            ),
            schema=self.esquema,
            implicit_returning=False,
        )


_COLUMNAS_SQL = table(
    "columns",
    *(column(c) for c in ("object_id", "name", "is_computed", "generated_always_type")),
    schema="sys",
)


def _generadas(conn: Connection, esquema: str, tabla: str) -> set[str]:
    """Calculadas y GENERATED ALWAYS. El inspector omite las calculadas si no puede
    ver su definición."""
    c = _COLUMNAS_SQL.c
    return set(
        conn.execute(
            select(c.name).where(
                c.object_id == func.object_id(f"[{esquema}].[{tabla}]"),
                (c.is_computed == 1) | (c.generated_always_type != 0),
            )
        ).scalars()
    )


def _leer_metadatos(conn: Connection, esquema: str, tabla: str) -> _Metadatos | None:
    inspector = inspect(conn)
    if not inspector.has_table(tabla, schema=esquema):
        return None
    columnas: list[tuple[str, Any, bool]] = []
    identidad = None
    generadas = _generadas(conn, esquema, tabla)
    for c in inspector.get_columns(tabla, schema=esquema):
        if c["name"] in generadas or isinstance(c["type"], (TIMESTAMP, ROWVERSION)):
            continue
        columnas.append((c["name"], c["type"], bool(c["nullable"])))
        if c.get("identity") or c.get("autoincrement") is True:
            identidad = c["name"]
    foraneas = tuple(
        (col, (fk["referred_schema"] or esquema, fk["referred_table"]), ref)
        for fk in inspector.get_foreign_keys(tabla, schema=esquema)
        for col, ref in zip(
            fk["constrained_columns"], fk["referred_columns"], strict=True
        )
        if col != "IdEntidad"
    )
    return _Metadatos(esquema, tabla, tuple(columnas), identidad, foraneas)


class _Base:
    """Metadatos y filas de la plantilla de una base."""

    def __init__(self, conn: Connection, specs: tuple[TablaSemilla, ...]) -> None:
        self.specs = {s.clave: s for s in specs}
        self.metadatos: dict[Clave, _Metadatos] = {}
        self.origen: dict[Clave, list[Fila]] = {}
        self._conn = conn

    def meta(self, clave: Clave) -> _Metadatos:
        if clave not in self.metadatos:
            meta = _leer_metadatos(self._conn, *clave)
            if meta is None:
                raise SemillaError(f"Falta la tabla {'.'.join(clave)}.")
            self.metadatos[clave] = meta
        return self.metadatos[clave]

    def leer(self, spec: TablaSemilla, plantilla: int) -> None:
        meta = self.meta(spec.clave)
        if not meta.propia:
            return
        pedidas = {*spec.clave_natural, *spec.alcance, *(c for c, _ in spec.filtros)}
        if spec.id:
            pedidas.add(spec.id)
        faltan = sorted(pedidas - meta.nombres)
        if faltan:
            raise SemillaError(
                f"{spec.nombre_completo}: faltan las columnas {', '.join(faltan)}."
            )
        t = meta.sql()
        consulta = select(*t.c).where(t.c.IdEntidad == plantilla)
        for nombre, valores in spec.filtros:
            consulta = consulta.where(t.c[nombre].in_(valores))
        sesion = None
        if spec.nombre_completo == "Parametros.ParametroValor":
            # Una aprobación de la plantilla no autoriza políticas en otra entidad.
            from app.modules.parametros.personal import INACTIVIDAD, LIMITES
            from app.modules.transacciones.inusuales import FUNCION

            defs = table(
                "Parametro", column("IdParametro"), column("Clave"), schema="Parametros"
            )
            claves = dict(
                self._conn.execute(
                    select(defs.c.Clave, defs.c.IdParametro).where(
                        # Retener operaciones exige antes activar su tarea en la entidad.
                        defs.c.Clave.in_([*LIMITES, FUNCION])
                    )
                )
                .tuples()
                .all()
            )
            consulta = consulta.where(t.c.IdParametro.not_in(list(claves.values())))
            sesion = claves.get(INACTIVIDAD)
        orden = spec.id or meta.identidad
        if orden:
            consulta = consulta.order_by(t.c[orden])
        self.origen[spec.clave] = [
            dict(f) for f in self._conn.execute(consulta).mappings()
        ]
        if sesion is not None:
            # Valor inicial E0-09, sin copiar historial ni solicitudes.
            self.origen[spec.clave].append(
                {
                    "IdParametroValor": None,
                    "IdParametro": sesion,
                    "Valor": "15",
                    "IdAgencia": None,
                    "Estado": "A",
                    "VigenciaDesde": date(2026, 1, 1),
                }
            )


def _ordenar_por_autoreferencia(spec: TablaSemilla, filas: list[Fila]) -> list[Fila]:
    propias = [col for col, padre in spec.referencias if padre == spec.clave]
    if not propias or spec.id is None:
        return filas
    todos = {f[spec.id] for f in filas}
    listos: set[Any] = set()
    pendientes = list(filas)
    ordenadas: list[Fila] = []
    while pendientes:
        ahora = [
            f
            for f in pendientes
            if all(f.get(c) not in todos or f[c] in listos for c in propias)
        ]
        if not ahora:
            raise SemillaError(f"{spec.nombre_completo}: referencias circulares.")
        ordenadas += ahora
        listos |= {f[spec.id] for f in ahora}
        pendientes = [f for f in pendientes if f[spec.id] not in listos]
    return ordenadas


def _agencia_sin_choques(fila: Fila, existentes: Iterable[Any]) -> None:
    """La entidad puede tener ya sucursales con el identificador o el código de la
    matriz de la plantilla. Sigue la convención de organización: MAX + 1."""
    ids = {str(f["IdAgencia"]).strip() for f in existentes}
    if str(fila["IdAgencia"]).strip() in ids:
        numero = max((int(i) for i in ids if i.isdigit()), default=0) + 1
        if numero > 999:
            raise SemillaError("No hay identificadores de agencia disponibles.")
        fila["IdAgencia"] = f"{numero:03d}"
    codigo = str(fila.get("Codigo") or "").strip()
    if codigo and codigo.upper() in {
        str(f["Codigo"]).strip().upper() for f in existentes
    }:
        # Codigo es varchar(20)
        fila["Codigo"] = f"{codigo[:16]}-{fila['IdAgencia']}"


class _Siembra:
    """Escritura de una base, con los remapeos de identificadores."""

    def __init__(
        self, base: _Base, nueva: int, usuario: int | None, resumen: Resumen
    ) -> None:
        self.base = base
        self.nueva = nueva
        self.usuario = usuario
        self.resumen = resumen
        self.mapas: dict[Clave, dict[Any, Any]] = {}
        self.descartados: dict[Clave, set[Any]] = {}

    def _remapear(
        self, spec: TablaSemilla, col: str, padre: Clave, valor: Any
    ) -> tuple[bool, Any]:
        """(False, None) si la fila depende de una que no se sembró."""
        if padre in self.base.specs:
            if not self.base.meta(padre).propia:
                return True, valor
            if valor in self.mapas.get(padre, {}):
                return True, self.mapas[padre][valor]
            if valor in self.descartados.get(padre, ()):
                return False, None
        elif not self.base.meta(padre).propia:
            return True, valor
        raise SemillaError(
            f"{spec.nombre_completo}.{col}: sin equivalente en {'.'.join(padre)}."
        )

    def _referencias(
        self, spec: TablaSemilla, meta: _Metadatos
    ) -> Iterable[tuple[str, Clave]]:
        refs: dict[str, Clave] = {}
        for col, padre, ref in meta.foraneas:
            destino = self.base.specs.get(padre)
            # En una FK compuesta solo se remapea la columna que es el id del padre
            if destino is None or ref == destino.id:
                refs[col] = padre
        refs.update(spec.referencias)
        return (
            (col, padre)
            for col, padre in refs.items()
            if col in meta.nombres and col != "IdAgencia" and col not in _COLUMNAS_TRAZA
        )

    def preparar(
        self, spec: TablaSemilla, meta: _Metadatos, origen: Fila
    ) -> Fila | None:
        fila = dict(origen)
        fila["IdEntidad"] = self.nueva
        for col, valor in spec.sobreescrituras:
            if col in meta.nombres:
                fila[col] = valor
        for col in _COLUMNAS_TRAZA & meta.nombres:
            if meta.anulable(col):
                fila[col] = None
            elif col in _COLUMNAS_USUARIO:
                fila[col] = USUARIO_SIEMBRA if self.usuario is None else self.usuario
            else:
                raise SemillaError(f"{spec.nombre_completo}.{col} es obligatoria.")

        agencia = fila.get("IdAgencia")
        if spec.clave != _AGENCIA and agencia is not None:
            matriz = self.mapas.get(_AGENCIA, {})
            if agencia not in matriz:
                return None
            fila["IdAgencia"] = matriz[agencia]

        for col, padre in self._referencias(spec, meta):
            if fila[col] is None:
                continue
            sigue, fila[col] = self._remapear(spec, col, padre, fila[col])
            if not sigue:
                return None

        if spec.clave == _CONFIGURACION and not self._configuracion(spec, fila):
            return None
        return fila

    def _configuracion(self, spec: TablaSemilla, fila: Fila) -> bool:
        """`Alcance` y las cuentas de `Filas` son ids de la plantilla."""
        if fila["Alcance"]:
            padre = _SUBPRODUCTO if fila["Clase"] in POR_SUBPRODUCTO else _TIPO_CREDITO
            sigue, fila["Alcance"] = self._remapear(
                spec, "Alcance", padre, fila["Alcance"]
            )
            if not sigue:
                return False
        filas = json.loads(fila["Filas"])
        con_cuenta = [r for r in filas if r.get("idCuentaContable") is not None]
        for rubro in con_cuenta:
            sigue, rubro["idCuentaContable"] = self._remapear(
                spec, "Filas.idCuentaContable", _CUENTA, rubro["idCuentaContable"]
            )
            if not sigue:
                return False
        if con_cuenta:
            fila["Filas"] = json.dumps(filas, ensure_ascii=False, separators=(",", ":"))
        return True

    def sembrar(self, conn: Connection, spec: TablaSemilla) -> None:
        nombre = spec.nombre_completo
        meta = self.base.meta(spec.clave)
        if not meta.propia:
            self.resumen.excluidas[nombre] = "es un catálogo común"
            return
        t = meta.sql()
        id_col = spec.id or meta.identidad
        # Se lee una vez, antes de insertar: varias versiones de la plantilla entran juntas
        claves: dict[tuple[Any, ...], Any] = {}
        repetidas: set[tuple[Any, ...]] = set()
        alcances: set[tuple[Any, ...]] = set()
        existentes = (
            conn.execute(select(*t.c).where(t.c.IdEntidad == self.nueva))
            .mappings()
            .all()
        )
        for f in existentes:
            clave = tuple(f[c] for c in spec.clave_natural)
            if clave in claves:
                repetidas.add(clave)
            claves[clave] = f[id_col] if id_col else None
            if spec.alcance:
                alcances.add(tuple(f[c] for c in spec.alcance))

        mapa = self.mapas.setdefault(spec.clave, {})
        descartados = self.descartados.setdefault(spec.clave, set())
        insertadas = omitidas = 0
        for origen in _ordenar_por_autoreferencia(spec, self.base.origen[spec.clave]):
            fila = self.preparar(spec, meta, origen)
            if fila is None:
                omitidas += 1
                if id_col:
                    descartados.add(origen[id_col])
                continue
            clave = tuple(fila[c] for c in spec.clave_natural)
            if clave in claves:
                if id_col and clave in repetidas:
                    descartados.add(origen[id_col])
                    continue
                nuevo_id = claves[clave]
            elif spec.alcance and tuple(fila[c] for c in spec.alcance) in alcances:
                if id_col:
                    descartados.add(origen[id_col])
                continue
            else:
                if spec.clave == _AGENCIA:
                    _agencia_sin_choques(fila, existentes)
                valores = {k: v for k, v in fila.items() if k != meta.identidad}
                resultado = conn.execute(insert(t).values(valores))
                insertadas += 1
                if meta.identidad and id_col == meta.identidad:
                    nuevo_id = (resultado.inserted_primary_key or (None,))[0]
                    if nuevo_id is None:
                        raise SemillaError(f"{nombre}: no se obtuvo la identidad.")
                else:
                    nuevo_id = fila[id_col] if id_col else None
            if id_col:
                mapa[origen[id_col]] = nuevo_id

        self.resumen.insertadas[nombre] = insertadas
        if omitidas:
            self.resumen.omitidas[nombre] = omitidas


def _hoy() -> date:
    return datetime.now(timezone(timedelta(hours=-5))).date()


def _tarifas_vigentes(base: _Base, conn: Connection, plantilla: int) -> None:
    """La comisión nueva nace con la tarifa vigente hoy en la plantilla y con la
    vigencia abierta o el último fin de sus versiones."""
    if not base.meta(_COMISION).propia:
        return
    t = base.meta(_COMISION_VALOR).sql()
    hoy = _hoy()
    versiones: dict[Any, list[Fila]] = {}
    for f in conn.execute(select(*t.c).where(t.c.IdEntidad == plantilla)).mappings():
        versiones.setdefault(f["IdComision"], []).append(dict(f))
    for fila in base.origen[_COMISION]:
        propias = versiones.get(fila["IdComision"])
        if not propias:
            continue
        for v in propias:
            if v["VigenciaDesde"] <= hoy and (
                v["VigenciaHasta"] is None or v["VigenciaHasta"] > hoy
            ):
                fila["Valor"] = v["Valor"]
        if "VigenciaHasta" in fila:
            fines = [v["VigenciaHasta"] for v in propias]
            fila["VigenciaHasta"] = None if None in fines else max(fines)


def _con_permiso(conn: Connection, clave: Clave) -> bool:
    nombre = ".".join(clave)
    return all(
        conn.scalar(select(func.has_perms_by_name(nombre, "OBJECT", p))) == 1
        for p in ("SELECT", "INSERT")
    )


def _sin_opcionales(
    conn: Connection, specs: tuple[TablaSemilla, ...], resumen: Resumen
) -> tuple[TablaSemilla, ...]:
    """Quita cada grupo de `_OPCIONALES` si alguna de sus tablas falta, no se ve o no
    se puede leer y escribir."""
    omitidas: set[Clave] = set()
    for nombre, claves in _OPCIONALES:
        if all(
            _leer_metadatos(conn, *clave) is not None and _con_permiso(conn, clave)
            for clave in sorted(claves)
        ):
            continue
        omitidas |= claves
        for clave in claves:
            resumen.excluidas[".".join(clave)] = (
                f"falta la migración de {nombre} o sus permisos; repita después"
            )
    return tuple(s for s in specs if s.clave not in omitidas)


def _cargar(conn: Connection, specs: tuple[TablaSemilla, ...], plantilla: int) -> _Base:
    base = _Base(conn, specs)
    for spec in specs:
        base.leer(spec, plantilla)
        # Los padres se consultan ya, con la conexión abierta
        for _, padre in spec.referencias:
            base.meta(padre)
        for _, padre, _ in base.meta(spec.clave).foraneas:
            base.meta(padre)
    if _COMISION in base.specs:
        _tarifas_vigentes(base, conn, plantilla)
    return base


# Registro de SeguridadDB y perfil de CooperativaDB
_REGISTRO = table(
    "Entidad",
    *(column(c) for c in ("IdEntidad", "Nombre", "RUC", "IdOrganizacionWorkOS")),
    schema="Organizacion",
)
_PERFIL = table(
    "Entidad",
    *(
        column(c)
        for c in (
            "IdEntidad",
            "RUC",
            "RazonSocial",
            "FechaConstitucion",
            "RepresentanteLegal",
            "IdentificacionRepresentante",
            "Estado",
            "ModificadoPor",
        )
    ),
    schema="Organizacion",
)
_USUARIOS = table(
    "Usuarios",
    column("IdEntidad"),
    column("UsuarioID"),
    schema="Organizacion",
)


def _registro(conn: Connection, plantilla: int, nueva: int) -> Fila:
    filas = {
        f["IdEntidad"]: dict(f)
        for f in conn.execute(
            select(_REGISTRO).where(_REGISTRO.c.IdEntidad.in_((plantilla, nueva)))
        ).mappings()
    }
    if plantilla not in filas:
        raise SemillaError(f"La entidad plantilla {plantilla} no existe.")
    if nueva not in filas:
        raise SemillaError(f"La entidad destino {nueva} no existe.")
    return filas[nueva]


def _perfil_nuevo(registro: Fila, nueva: int, usuario: int | None) -> Fila:
    """Perfil mínimo en CooperativaDB; los marcadores se completan editando el perfil."""
    if not registro["Nombre"] or not registro["RUC"]:
        raise SemillaError(f"La entidad {nueva} no tiene nombre o RUC en el registro.")
    return {
        "IdEntidad": nueva,
        "RUC": registro["RUC"],
        "RazonSocial": registro["Nombre"],
        "FechaConstitucion": FECHA_PENDIENTE,
        "RepresentanteLegal": PENDIENTE,
        "IdentificacionRepresentante": PENDIENTE,
        "Estado": "A",
        "ModificadoPor": USUARIO_SIEMBRA if usuario is None else usuario,
    }


def sembrar(
    id_entidad: int,
    *,
    plantilla: int = PLANTILLA_POR_DEFECTO,
    id_usuario: int | None = None,
) -> Resumen:
    """Como `sembrar_entidad`, pero devuelve lo insertado, descartado y excluido.

    `id_usuario` es un usuario de la entidad nueva; sin él no se copian los
    accesos por función ni por pestaña.
    """
    if id_entidad <= 0 or plantilla <= 0:
        raise ValueError("Los identificadores de entidad deben ser positivos.")
    if id_entidad == plantilla:
        raise ValueError("La entidad destino debe ser distinta de la plantilla.")

    resumen = Resumen()
    origen, destino = Entidad(plantilla), Entidad(id_entidad)
    seguridad: DbName = "seguridad"
    cooperativa: DbName = "cooperativa"
    specs_seguridad = TABLAS_SEGURIDAD
    if id_usuario is None:
        specs_seguridad = tuple(
            s for s in TABLAS_SEGURIDAD if s.clave not in TABLAS_CON_USUARIO
        )
        for clave in sorted(TABLAS_CON_USUARIO):
            resumen.excluidas[".".join(clave)] = (
                "falta un usuario de la entidad nueva (--usuario)"
            )

    # Primero se lee y valida todo; recién después se escribe
    with get_engine(seguridad).connect() as conn:
        registro = _registro(conn, plantilla, id_entidad)
    with en_entidad(destino):
        with get_engine(seguridad).connect() as conn:
            if (
                id_usuario is not None
                and conn.execute(
                    select(_USUARIOS.c.UsuarioID).where(
                        _USUARIOS.c.IdEntidad == id_entidad,
                        _USUARIOS.c.UsuarioID == id_usuario,
                    )
                ).first()
                is None
            ):
                raise SemillaError(
                    f"El usuario {id_usuario} no es de la entidad {id_entidad}."
                )
        with get_engine(cooperativa).connect() as conn:
            existe = conn.execute(
                select(_PERFIL.c.IdEntidad).where(_PERFIL.c.IdEntidad == id_entidad)
            ).first()
    perfil = None if existe else _perfil_nuevo(registro, id_entidad, id_usuario)

    organizacion = registro["IdOrganizacionWorkOS"]
    specs_cooperativa = TABLAS_COOPERATIVA
    if not organizacion:
        specs_cooperativa = tuple(
            s for s in TABLAS_COOPERATIVA if s.clave != _INTERBANCARIA
        )
        resumen.excluidas[".".join(_INTERBANCARIA)] = (
            "la entidad no tiene organización vinculada; repita después de crearla"
        )

    with en_entidad(origen):
        with get_engine(cooperativa).connect() as conn:
            specs_cooperativa = _sin_opcionales(conn, specs_cooperativa, resumen)
            base_coop = _cargar(conn, specs_cooperativa, plantilla)
        with get_engine(seguridad).connect() as conn:
            base_seg = _cargar(conn, specs_seguridad, plantilla)
    if base_coop.meta(_AGENCIA).propia and not base_coop.origen[_AGENCIA]:
        raise SemillaError(f"La entidad plantilla {plantilla} no tiene agencia matriz.")
    for fila in base_coop.origen.get(_INTERBANCARIA, []):
        fila["IdOrganizacion"] = organizacion

    with en_entidad(destino):
        with get_engine(cooperativa).begin() as conn:
            if perfil is not None:
                conn.execute(insert(_PERFIL).values(perfil))
                resumen.insertadas["Organizacion.Entidad"] = 1
            siembra = _Siembra(base_coop, id_entidad, id_usuario, resumen)
            for spec in specs_cooperativa:
                siembra.sembrar(conn, spec)
        with get_engine(seguridad).begin() as conn:
            siembra = _Siembra(base_seg, id_entidad, id_usuario, resumen)
            for spec in specs_seguridad:
                siembra.sembrar(conn, spec)

    logger.info(
        "semillas: entidad=%s plantilla=%s insertadas=%s omitidas=%s excluidas=%s",
        id_entidad,
        plantilla,
        sum(resumen.insertadas.values()),
        resumen.omitidas,
        sorted(resumen.excluidas),
    )
    return resumen


def sembrar_entidad(
    id_entidad: int,
    *,
    plantilla: int = PLANTILLA_POR_DEFECTO,
    id_usuario: int | None = None,
) -> None:
    """Siembra catálogos, parámetros, plan de cuentas, matriz y numeraciones.

    Copia desde `plantilla` (por defecto 1) hacia `id_entidad`. No copia datos de
    socios, cuentas, tarjetas ni movimientos. Repetible.
    """
    sembrar(id_entidad, plantilla=plantilla, id_usuario=id_usuario)
