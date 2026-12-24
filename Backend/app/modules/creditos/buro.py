"""E9-03: consultar y conservar el reporte de crédito entregado por el proveedor."""

from datetime import UTC, date, timedelta
from decimal import Decimal
from typing import Annotated, Literal, Protocol

from fastapi import HTTPException
from pydantic import AwareDatetime, ConfigDict, Field, ValidationError
from sqlalchemy import Connection, RowMapping, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel, ValidarDecimal
from app.core.config.settings import get_settings
from app.modules.clientes.habilitacion import consentimiento_registrado
from app.modules.parametros import general
from app.modules.parametros.service import hoy

ID_MAXIMO = 2147483647
TABLA = "Credito.ReporteBuro"
EVENTO = "CRE_BURO_CONSULTADO"


class ConsultaBuro(CamelModel):
    model_config = ConfigDict(extra="forbid")

    id_cliente: Annotated[int, Field(strict=True, gt=0, le=ID_MAXIMO)]
    consentimiento_titular: Annotated[bool, Field(strict=True)]


class DatosProveedor(CamelModel):
    score: Annotated[int, Field(ge=0, le=32767)]
    dias_mora_maxima: Annotated[int, Field(ge=0, le=32767)]
    operaciones_castigadas: Annotated[int, Field(ge=0, le=32767)]
    deuda_sistema: Annotated[
        Decimal, Field(ge=0, max_digits=18, decimal_places=2), ValidarDecimal
    ]
    historial_positivo: Annotated[int, Field(ge=0, le=32767)]
    historial_fraude: bool
    fecha_reporte: date
    origen: Literal["Simulado", "Servicio"]
    referencia_proveedor: Annotated[str, Field(max_length=60)] | None = None


class ReporteBuro(DatosProveedor):
    referencia_proveedor: str | None = Field(default=None, max_length=60, exclude=True)
    id_reporte: int
    id_cliente: int
    fecha_consulta: AwareDatetime
    vigente_hasta: date


class ProveedorNoDisponible(Exception):
    """El adaptador traduce los errores de comunicación o de respuesta."""


class ProveedorBuro(Protocol):
    def consultar(self, tipo_documento: str, numero: str) -> DatosProveedor: ...


class ProveedorSimulado:
    def consultar(self, tipo_documento: str, numero: str) -> DatosProveedor:
        return DatosProveedor(
            score=720,
            dias_mora_maxima=15,
            operaciones_castigadas=0,
            deuda_sistema=Decimal("1250.00"),
            historial_positivo=24,
            historial_fraude=False,
            fecha_reporte=hoy(),
            origen="Simulado",
        )


_PROVEEDORES: dict[str, ProveedorBuro] = {"simulado": ProveedorSimulado()}
_DATOS_CLIENTE = """
    SELECT TipoDocumento, Identificacion, ConsentimientoDatos, FechaConsentimiento
    FROM Clientes.Cliente
"""
_ALCANCE = """
    WHERE IdCliente=:cliente AND Estado<>'Eliminado'
      AND (CAST(:agencia AS char(3)) IS NULL OR IdAgenciaRegistro=:agencia)
"""
_CLIENTE = text(_DATOS_CLIENTE + " WITH (HOLDLOCK)" + _ALCANCE)
_CLIENTE_CON_BLOQUEO = text(_DATOS_CLIENTE + " WITH (UPDLOCK,HOLDLOCK)" + _ALCANCE)
_VIGENTE = text("""
    SELECT TOP (1) IdReporte AS id_reporte, IdCliente AS id_cliente, Score AS score,
        DiasMoraMaxima AS dias_mora_maxima, OperacionesCastigadas AS operaciones_castigadas,
        DeudaSistema AS deuda_sistema, HistorialPositivo AS historial_positivo,
        HistorialFraude AS historial_fraude, FechaConsulta AS fecha_consulta,
        FechaReporte AS fecha_reporte, VigenteHasta AS vigente_hasta, Origen AS origen
    FROM Credito.ReporteBuro AS r
    WHERE IdCliente=:cliente AND VigenteHasta>=:fecha AND FechaReporte<=:fecha
      AND (r.Origen='Servicio' OR (:permitir_simulado=1 AND r.Origen='Simulado'))
      AND EXISTS (
          SELECT 1 FROM Clientes.Cliente AS c
          WHERE c.IdCliente=r.IdCliente AND c.FechaConsentimiento=r.FechaConsentimiento
      )
    ORDER BY VigenteHasta DESC, IdReporte DESC
""")
_INSERTAR = text("""
    DECLARE @RestaurarNoCount bit = CASE WHEN (512 & @@OPTIONS)=0 THEN 1 ELSE 0 END;
    IF @RestaurarNoCount=1 SET NOCOUNT ON;
    DECLARE @Nuevo TABLE (IdReporte bigint);
    INSERT Credito.ReporteBuro (
        IdCliente, Score, DiasMoraMaxima, OperacionesCastigadas, DeudaSistema,
        HistorialPositivo, HistorialFraude, FechaConsulta, ConsentimientoTitular,
        FechaReporte, VigenteHasta, Origen, ReferenciaProveedor, FechaConsentimiento,
        ConsultadoPor
    )
    OUTPUT INSERTED.IdReporte INTO @Nuevo
    SELECT
        :cliente, :score, :dias_mora_maxima, :operaciones_castigadas, :deuda_sistema,
        :historial_positivo, :historial_fraude, SYSUTCDATETIME(), 1,
        :fecha_reporte, :vigente_hasta, :origen, :referencia_proveedor, FechaConsentimiento,
        :actor
    FROM Clientes.Cliente WHERE IdCliente=:cliente;
    SELECT IdReporte AS id_reporte, IdCliente AS id_cliente, Score AS score,
        DiasMoraMaxima AS dias_mora_maxima, OperacionesCastigadas AS operaciones_castigadas,
        DeudaSistema AS deuda_sistema, HistorialPositivo AS historial_positivo,
        HistorialFraude AS historial_fraude, FechaConsulta AS fecha_consulta,
        FechaReporte AS fecha_reporte, VigenteHasta AS vigente_hasta, Origen AS origen
    FROM Credito.ReporteBuro WHERE IdReporte=(SELECT IdReporte FROM @Nuevo);
    IF @RestaurarNoCount=1 SET NOCOUNT OFF;
""")


def _sin_consentimiento():
    return problema(
        422,
        "CONSENTIMIENTO_REQUERIDO",
        "El cliente debe tener consentimiento registrado.",
    )


def _cliente(
    conn: Connection, cliente: int, agencia: str | None, fecha: date, *, bloquear: bool
) -> RowMapping:
    fila = (
        conn.execute(
            _CLIENTE_CON_BLOQUEO if bloquear else _CLIENTE,
            {"cliente": cliente, "agencia": agencia},
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise problema(404, "CLIENTE_NO_ENCONTRADO", "El cliente no existe.")
    if not consentimiento_registrado(
        fila["ConsentimientoDatos"], fila["FechaConsentimiento"], fecha
    ):
        raise _sin_consentimiento()
    return fila


def _reporte(fila: RowMapping) -> ReporteBuro:
    datos = dict(fila)
    datos["fecha_consulta"] = datos["fecha_consulta"].replace(tzinfo=UTC)
    return ReporteBuro.model_validate(datos)


def _vigente(
    conn: Connection, cliente: int, fecha: date, *, permitir_simulado: bool
) -> ReporteBuro | None:
    fila = (
        conn.execute(
            _VIGENTE,
            {
                "cliente": cliente,
                "fecha": fecha,
                "permitir_simulado": permitir_simulado,
            },
        )
        .mappings()
        .one_or_none()
    )
    return _reporte(fila) if fila is not None else None


def exigir_reporte_vigente(
    conn: Connection, cliente: int, agencia: str | None, fecha: date
) -> ReporteBuro:
    """Puerta para operaciones que requieren la evidencia del reporte en su transacción."""
    _cliente(conn, cliente, agencia, fecha, bloquear=False)
    reporte = _vigente(
        conn, cliente, fecha, permitir_simulado=get_settings().permite_buro_simulado
    )
    if reporte is None:
        raise problema(
            404,
            "BURO_SIN_REPORTE_VIGENTE",
            "El cliente no tiene un reporte de buró vigente.",
        )
    return reporte


def _consultar_proveedor(
    conn: Connection, fecha: date, titular: RowMapping, *, permitir_simulado: bool
) -> tuple[DatosProveedor, int]:
    try:
        adaptador = general.valor(conn, "CRE_BURO_ADAPTADOR", fecha)
        if adaptador == "simulado" and not permitir_simulado:
            raise ProveedorNoDisponible()
        dias = general.valor(conn, "CRE_BURO_VIGENCIA_DIAS", fecha)
        proveedor = _PROVEEDORES.get(adaptador) if isinstance(adaptador, str) else None
        if proveedor is None or type(dias) is not int or not 1 <= dias <= 3650:
            raise ProveedorNoDisponible()
        datos = proveedor.consultar(titular["TipoDocumento"], titular["Identificacion"])
        if datos.fecha_reporte > fecha or (
            datos.origen != "Servicio" and not permitir_simulado
        ):
            raise ProveedorNoDisponible()
    except (
        HTTPException,
        ProveedorNoDisponible,
        ValidationError,
        TimeoutError,
        ConnectionError,
    ):
        raise problema(
            503, "BURO_NO_DISPONIBLE", "El proveedor de buró no está disponible."
        ) from None
    return datos, dias


def consultar(
    conn: Connection,
    solicitud: ConsultaBuro,
    agencia: str | None,
    actor: int,
    fecha: date,
) -> tuple[ReporteBuro, bool]:
    cliente = solicitud.id_cliente
    if not solicitud.consentimiento_titular:
        raise _sin_consentimiento()
    # Serializa consultas del mismo cliente y protege el consentimiento hasta guardar.
    titular = _cliente(conn, cliente, agencia, fecha, bloquear=True)
    permitir_simulado = get_settings().permite_buro_simulado
    guardado = _vigente(conn, cliente, fecha, permitir_simulado=permitir_simulado)
    if guardado is not None:
        return guardado, False
    datos, dias = _consultar_proveedor(
        conn, fecha, titular, permitir_simulado=permitir_simulado
    )
    fila = (
        conn.execute(
            _INSERTAR,
            {
                **datos.model_dump(),
                "cliente": cliente,
                "actor": actor,
                "vigente_hasta": fecha + timedelta(days=dias - 1),
            },
        )
        .mappings()
        .one()
    )
    return _reporte(fila), True
