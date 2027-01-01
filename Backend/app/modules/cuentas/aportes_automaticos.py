"""GOB-I03 · Autorización del aporte automático desde ahorros (#1027).

Una persona la registra con el documento firmado por el cliente y otra la verifica. Dura
dos años como máximo, no se renueva sola y se suspende al instante. El cobro está en
`aportes_debito`.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Final, Literal, Self

from pydantic import ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import (
    Connection,
    Date,
    DateTime,
    Numeric,
    column,
    insert,
    select,
    table,
    update,
)
from sqlalchemy.sql.expression import TableClause

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel, ValidarDecimal
from app.core.database.entidad import id_actual
from app.core.security.auth import Usuario
from app.core.security.operador import auditar
from app.modules.cuentas import aportes_repository as repo

CLASE_DOCUMENTO: Final = "AUTORIZACION_DEBITO"
MAXIMO_ANIOS: Final = 2
COBROS_VISIBLES: Final = 24
Modalidad = Literal["DIA_FIJO", "CON_CUOTA"]
EstadoAutorizacion = Literal[
    "PENDIENTE", "ACTIVA", "RECHAZADA", "SUSPENDIDA", "VENCIDA"
]
EstadoCobro = Literal["PENDIENTE", "COBRADO", "OMITIDO", "REVERSADO"]
_EN_CURSO = ("PENDIENTE", "ACTIVA")
_TABLA = "Cuentas.AporteAutomatico"
Id = Annotated[int, Field(strict=True, gt=0, le=2147483647)]
IdLargo = Annotated[int, Field(strict=True, gt=0, le=2**53 - 1)]
Motivo = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)
]

AUTORIZACION = table(
    "AporteAutomatico",
    column("IdEntidad"),
    column("IdAporteAutomatico"),
    column("IdCuenta"),
    column("IdCuentaAhorro"),
    column("IdCliente"),
    column("IdAgencia"),
    column("Modalidad"),
    column("Dia"),
    column("IdCredito"),
    column("Monto", Numeric(18, 2)),
    column("VigenciaDesde", Date),
    column("VigenciaHasta", Date),
    column("IdArchivo"),
    column("Estado"),
    column("RegistradoPor"),
    column("RegistradoUtc", DateTime),
    column("VerificadoPor"),
    column("VerificadoUtc", DateTime),
    column("SuspendidoPor"),
    column("SuspendidoUtc", DateTime),
    column("MotivoSuspension"),
    schema="Cuentas",
)
COBRO = table(
    "AporteAutomaticoCobro",
    column("IdEntidad"),
    column("IdCobro"),
    column("IdAporteAutomatico"),
    column("IdCuenta"),
    column("Periodo"),
    column("Monto", Numeric(18, 2)),
    column("Estado"),
    column("CodigoMotivo"),
    column("Intentos"),
    column("PrimerIntento", Date),
    column("UltimoIntento", Date),
    column("IdTransaccion"),
    schema="Cuentas",
)
_CUENTA = TableClause(
    "Cuenta",
    column("IdEntidad"),
    column("IdCuenta"),
    column("NumeroCuenta"),
    column("IdCliente"),
    column("IdAgencia"),
    column("IdSubProducto"),
    column("Estado"),
    column("FechaActivacion", DateTime),
    schema="Cuentas",
)
_SUBPRODUCTO = TableClause(
    "SubProducto",
    column("IdSubProducto"),
    column("IdProducto"),
    column("NombreSubProducto"),
    column("Estado"),
    column("EstadoSubProducto"),
    schema="ProductosFinancieros",
)
_PRODUCTO = TableClause(
    "Producto",
    column("IdProducto"),
    column("TipoCuenta"),
    column("Estado"),
    column("EstadoProducto"),
    schema="ProductosFinancieros",
)
_CREDITO = TableClause(
    "Credito",
    column("IdEntidad"),
    column("IdCredito"),
    column("IdCliente"),
    column("Estado"),
    schema="Credito",
)
_ARCHIVO = TableClause(
    "ClienteArchivo",
    column("IdEntidad"),
    column("IdArchivo"),
    column("IdCliente"),
    column("ClaseDocumento"),
    column("NombreOriginal"),
    column("EstadoAnalisis"),
    column("Reemplazado"),
    column("FechaSubida", DateTime),
    schema="Clientes",
)


class NuevaAutorizacion(CamelModel):
    model_config = ConfigDict(extra="forbid")
    id_cuenta_ahorro: Id
    monto: Annotated[
        Decimal, Field(gt=0, max_digits=18, decimal_places=2), ValidarDecimal
    ]
    modalidad: Modalidad
    dia: Annotated[int, Field(strict=True, ge=1, le=28)] | None = Field(
        default=None, description="Día del mes. Solo en DIA_FIJO."
    )
    id_credito: IdLargo | None = Field(
        default=None, description="Crédito cuya cuota acompaña. Solo en CON_CUOTA."
    )
    vigencia_desde: date
    vigencia_hasta: date
    id_archivo: IdLargo = Field(description="Autorización firmada por el cliente.")

    @model_validator(mode="after")
    def _coherente(self) -> Self:
        fija = self.modalidad == "DIA_FIJO"
        if fija != (self.dia is not None) or fija == (self.id_credito is not None):
            raise ValueError("Indique el día o el crédito, según la modalidad.")
        if (
            not self.vigencia_desde
            <= self.vigencia_hasta
            <= limite(self.vigencia_desde)
        ):
            raise ValueError("La autorización dura como máximo dos años.")
        return self


class AutorizacionCreada(CamelModel):
    id_aporte_automatico: int


class Verificacion(CamelModel):
    model_config = ConfigDict(extra="forbid")
    aprobada: Annotated[bool, Field(strict=True)]


class Suspension(CamelModel):
    model_config = ConfigDict(extra="forbid")
    motivo: Motivo


class AutorizacionAporte(CamelModel):
    id_aporte_automatico: int
    id_cuenta_ahorro: int
    modalidad: Modalidad
    dia: int | None
    id_credito: int | None
    monto: Decimal
    vigencia_desde: date
    vigencia_hasta: date
    id_archivo: int = Field(description="Autorización firmada que se verifica.")
    estado: EstadoAutorizacion
    registrada_por_mi: bool = Field(
        description="Quien la registró no puede verificarla."
    )
    motivo_suspension: str | None


class CobroAporte(CamelModel):
    id_cobro: int
    periodo: int = Field(description="Año y mes: 202701.")
    monto: Decimal
    estado: EstadoCobro
    codigo_motivo: str | None
    intentos: int
    ultimo_intento: date
    id_transaccion: int | None


class AportesAutomaticos(CamelModel):
    autorizaciones: list[AutorizacionAporte]
    cobros: list[CobroAporte]


class CuentaAhorro(CamelModel):
    id_cuenta: int
    terminacion: str
    producto: str


class DocumentoAutorizacion(CamelModel):
    id_archivo: int
    nombre: str


class OpcionesAporte(CamelModel):
    cuentas: list[CuentaAhorro]
    creditos: list[int]
    documentos: list[DocumentoAutorizacion]


def limite(desde: date) -> date:
    """Último día posible de una autorización que empieza en `desde`."""
    try:
        return desde.replace(year=desde.year + MAXIMO_ANIOS)
    except ValueError:  # 29 de febrero
        return date(desde.year + MAXIMO_ANIOS, 2, 28)


def _cuentas_ahorro(id_cliente: int, agencia: str) -> Any:
    return (
        select(
            _CUENTA.c.IdCuenta,
            _CUENTA.c.NumeroCuenta,
            _CUENTA.c.IdSubProducto,
            _CUENTA.c.FechaActivacion,
            _SUBPRODUCTO.c.NombreSubProducto,
        )
        .join(_SUBPRODUCTO, _SUBPRODUCTO.c.IdSubProducto == _CUENTA.c.IdSubProducto)
        .join(_PRODUCTO, _PRODUCTO.c.IdProducto == _SUBPRODUCTO.c.IdProducto)
        .where(
            _CUENTA.c.IdEntidad == id_actual(),
            _CUENTA.c.IdCliente == id_cliente,
            _CUENTA.c.IdAgencia == agencia,
            _CUENTA.c.Estado == "Activa",
            _PRODUCTO.c.TipoCuenta == "Ahorro",
            _PRODUCTO.c.Estado == "A",
            _PRODUCTO.c.EstadoProducto == "Activo",
            _SUBPRODUCTO.c.Estado == "A",
            _SUBPRODUCTO.c.EstadoSubProducto == "Activo",
        )
    )


def cuenta_ahorro(
    conn: Connection, id_cuenta: int, id_cliente: int, agencia: str
) -> dict[str, Any]:
    """Cuenta de ahorro activa del mismo cliente en la agencia, bloqueada."""
    fila = (
        conn.execute(
            _cuentas_ahorro(id_cliente, agencia)
            .where(_CUENTA.c.IdCuenta == id_cuenta)
            .with_hint(_CUENTA, "WITH (UPDLOCK, HOLDLOCK)", "mssql")
        )
        .mappings()
        .first()
    )
    if fila is None:
        raise problema(
            422,
            "CUENTA_AHORRO_INVALIDA",
            "Seleccione una cuenta de ahorro activa del cliente en la agencia.",
        )
    return dict(fila)


def _creditos(id_cliente: int) -> Any:
    return select(_CREDITO.c.IdCredito).where(
        _CREDITO.c.IdEntidad == id_actual(),
        _CREDITO.c.IdCliente == id_cliente,
        _CREDITO.c.Estado.in_(("Vigente", "Vencido")),
    )


def _documentos(id_cliente: int) -> Any:
    return select(_ARCHIVO.c.IdArchivo, _ARCHIVO.c.NombreOriginal).where(
        _ARCHIVO.c.IdEntidad == id_actual(),
        _ARCHIVO.c.IdCliente == id_cliente,
        _ARCHIVO.c.ClaseDocumento == CLASE_DOCUMENTO,
        _ARCHIVO.c.EstadoAnalisis == "Limpio",
        _ARCHIVO.c.Reemplazado == 0,
    )


def _exigir_documento(conn: Connection, id_archivo: int, id_cliente: int) -> None:
    if (
        conn.execute(
            _documentos(id_cliente).where(_ARCHIVO.c.IdArchivo == id_archivo)
        ).first()
        is None
    ):
        raise problema(
            422,
            "DOCUMENTO_AUTORIZACION_INVALIDO",
            "Cargue en la ficha del cliente la autorización de débito firmada.",
        )


def opciones(conn: Connection, id_cuenta: int, agencia: str) -> OpcionesAporte:
    cliente = repo.cuenta(conn, id_cuenta, agencia)["IdCliente"]
    return OpcionesAporte(
        cuentas=[
            CuentaAhorro(
                id_cuenta=f["IdCuenta"],
                terminacion=str(f["NumeroCuenta"]).strip()[-4:],
                producto=f["NombreSubProducto"],
            )
            for f in conn.execute(
                _cuentas_ahorro(cliente, agencia).order_by(_CUENTA.c.IdCuenta)
            ).mappings()
        ],
        creditos=list(
            conn.execute(_creditos(cliente).order_by(_CREDITO.c.IdCredito)).scalars()
        ),
        documentos=[
            DocumentoAutorizacion(id_archivo=f.IdArchivo, nombre=f.NombreOriginal)
            for f in conn.execute(
                _documentos(cliente).order_by(_ARCHIVO.c.IdArchivo.desc())
            )
        ],
    )


def consultar(
    conn: Connection, id_cuenta: int, agencia: str, actor: int | None, hoy: date
) -> AportesAutomaticos:
    repo.cuenta(conn, id_cuenta, agencia)
    autorizaciones = conn.execute(
        select(AUTORIZACION)
        .where(
            AUTORIZACION.c.IdEntidad == id_actual(),
            AUTORIZACION.c.IdCuenta == id_cuenta,
        )
        .order_by(AUTORIZACION.c.IdAporteAutomatico.desc())
    ).mappings()
    cobros = conn.execute(
        select(COBRO)
        .where(COBRO.c.IdEntidad == id_actual(), COBRO.c.IdCuenta == id_cuenta)
        .order_by(COBRO.c.Periodo.desc())
        .limit(COBROS_VISIBLES)
    ).mappings()
    return AportesAutomaticos(
        autorizaciones=[_vista(dict(f), actor, hoy) for f in autorizaciones],
        cobros=[
            CobroAporte(
                id_cobro=f["IdCobro"],
                periodo=f["Periodo"],
                monto=f["Monto"],
                estado=f["Estado"],
                codigo_motivo=f["CodigoMotivo"],
                intentos=f["Intentos"],
                ultimo_intento=f["UltimoIntento"],
                id_transaccion=f["IdTransaccion"],
            )
            for f in cobros
        ],
    )


def _vista(fila: dict[str, Any], actor: int | None, hoy: date) -> AutorizacionAporte:
    vencida = fila["Estado"] in _EN_CURSO and fila["VigenciaHasta"] < hoy
    return AutorizacionAporte(
        id_aporte_automatico=fila["IdAporteAutomatico"],
        id_cuenta_ahorro=fila["IdCuentaAhorro"],
        modalidad=fila["Modalidad"],
        dia=fila["Dia"],
        id_credito=fila["IdCredito"],
        monto=fila["Monto"],
        vigencia_desde=fila["VigenciaDesde"],
        vigencia_hasta=fila["VigenciaHasta"],
        id_archivo=fila["IdArchivo"],
        estado="VENCIDA" if vencida else fila["Estado"],
        registrada_por_mi=actor is not None and fila["RegistradoPor"] == actor,
        motivo_suspension=fila["MotivoSuspension"],
    )


def registrar(
    conn: Connection,
    usuario: Usuario,
    actor: int,
    agencia: str,
    id_cuenta: int,
    datos: NuevaAutorizacion,
    hoy: date,
    ip: str,
) -> int:
    with (
        auditar(
            "CTA_APORTE_AUTORIZACION",
            _TABLA,
            usuario,
            ip,
            f"Registro de aporte automático. cuenta={id_cuenta}",
            solo_fallos=True,
        ) as registro,
        conn.begin(),
    ):
        # Con el cliente bloqueado no se registran dos autorizaciones a la vez
        cuenta = repo.cuenta(conn, id_cuenta, agencia, bloquear_titular=True)
        cliente = cuenta["IdCliente"]
        if (
            cuenta["Estado"] != "Activa"
            or cuenta["EstadoCliente"] != "Activo"
            or repo.redencion(conn, id_cuenta)
        ):
            raise problema(
                409,
                "CUENTA_SIN_APORTES",
                "El aporte automático requiere una cuenta de certificados activa.",
            )
        if datos.vigencia_desde < hoy:
            raise problema(
                422,
                "VIGENCIA_INVALIDA",
                "La autorización no puede empezar antes de hoy.",
            )
        cuenta_ahorro(conn, datos.id_cuenta_ahorro, cliente, agencia)
        if (
            datos.id_credito is not None
            and conn.execute(
                _creditos(cliente).where(_CREDITO.c.IdCredito == datos.id_credito)
            ).first()
            is None
        ):
            raise problema(
                422, "CREDITO_INVALIDO", "Seleccione un crédito vigente del cliente."
            )
        _exigir_documento(conn, datos.id_archivo, cliente)
        de_la_cuenta = (
            AUTORIZACION.c.IdEntidad == id_actual(),
            AUTORIZACION.c.IdCuenta == id_cuenta,
            AUTORIZACION.c.Estado.in_(_EN_CURSO),
        )
        conn.execute(
            update(AUTORIZACION)
            .where(*de_la_cuenta, AUTORIZACION.c.VigenciaHasta < hoy)
            .values(Estado="VENCIDA")
        )
        en_curso = select(AUTORIZACION.c.IdAporteAutomatico).where(*de_la_cuenta)
        if conn.execute(en_curso).first() is not None:
            raise problema(
                409,
                "APORTE_AUTOMATICO_EXISTENTE",
                "La cuenta ya tiene un aporte automático. Suspéndalo antes de crear otro.",
            )
        conn.execute(
            insert(AUTORIZACION).values(
                IdEntidad=id_actual(),
                IdCuenta=id_cuenta,
                IdCuentaAhorro=datos.id_cuenta_ahorro,
                IdCliente=cliente,
                IdAgencia=agencia,
                Modalidad=datos.modalidad,
                Dia=datos.dia,
                IdCredito=datos.id_credito,
                Monto=datos.monto,
                VigenciaDesde=datos.vigencia_desde,
                VigenciaHasta=datos.vigencia_hasta,
                IdArchivo=datos.id_archivo,
                Estado="PENDIENTE",
                RegistradoPor=actor,
            )
        )
        id_ = int(conn.execute(en_curso).scalar_one())
        registro.confirmar(
            conn,
            id_objetivo=str(id_),
            cambios={
                "monto": str(datos.monto),
                "modalidad": datos.modalidad,
                "vigenciaHasta": datos.vigencia_hasta.isoformat(),
                "idArchivo": datos.id_archivo,
            },
        )
        return id_


def _bloquear(
    conn: Connection, id_cuenta: int, id_autorizacion: int, agencia: str
) -> dict[str, Any]:
    fila = (
        conn.execute(
            select(AUTORIZACION)
            .with_hint(AUTORIZACION, "WITH (UPDLOCK, HOLDLOCK)", "mssql")
            .where(
                AUTORIZACION.c.IdEntidad == id_actual(),
                AUTORIZACION.c.IdAporteAutomatico == id_autorizacion,
                AUTORIZACION.c.IdCuenta == id_cuenta,
                AUTORIZACION.c.IdAgencia == agencia,
            )
        )
        .mappings()
        .first()
    )
    if fila is None:
        raise problema(
            404, "APORTE_AUTOMATICO_NO_ENCONTRADO", "No existe el aporte automático."
        )
    return dict(fila)


def _cambiar(conn: Connection, id_autorizacion: int, valores: dict[str, Any]) -> None:
    conn.execute(
        update(AUTORIZACION)
        .where(
            AUTORIZACION.c.IdEntidad == id_actual(),
            AUTORIZACION.c.IdAporteAutomatico == id_autorizacion,
        )
        .values(**valores)
    )


def verificar(
    conn: Connection,
    usuario: Usuario,
    actor: int,
    agencia: str,
    id_cuenta: int,
    id_autorizacion: int,
    datos: Verificacion,
    hoy: date,
    ahora: datetime,
    ip: str,
) -> None:
    with (
        auditar(
            "CTA_APORTE_VERIFICACION",
            _TABLA,
            usuario,
            ip,
            "Verificación de aporte automático.",
            str(id_autorizacion),
            solo_fallos=True,
        ) as registro,
        conn.begin(),
    ):
        fila = _bloquear(conn, id_cuenta, id_autorizacion, agencia)
        if fila["RegistradoPor"] == actor:
            raise problema(
                403,
                "VALIDACION_PROPIA_DENEGADA",
                "Otra persona debe verificar la autorización.",
            )
        if fila["Estado"] != "PENDIENTE" or fila["VigenciaHasta"] < hoy:
            raise problema(
                409, "ESTADO_INVALIDO", "La autorización ya no espera verificación."
            )
        if datos.aprobada:
            _exigir_documento(conn, fila["IdArchivo"], fila["IdCliente"])
        estado = "ACTIVA" if datos.aprobada else "RECHAZADA"
        _cambiar(
            conn,
            id_autorizacion,
            {"Estado": estado, "VerificadoPor": actor, "VerificadoUtc": ahora},
        )
        registro.confirmar(conn, cambios={"estado": estado})


def suspender(
    conn: Connection,
    usuario: Usuario,
    actor: int,
    agencia: str,
    id_cuenta: int,
    id_autorizacion: int,
    datos: Suspension,
    ahora: datetime,
    ip: str,
) -> None:
    """Rige al confirmar: el cobro lee la autorización con el mismo bloqueo."""
    with (
        auditar(
            "CTA_APORTE_SUSPENSION",
            _TABLA,
            usuario,
            ip,
            "Suspensión de aporte automático.",
            str(id_autorizacion),
            solo_fallos=True,
        ) as registro,
        conn.begin(),
    ):
        fila = _bloquear(conn, id_cuenta, id_autorizacion, agencia)
        if fila["Estado"] == "SUSPENDIDA":
            return
        if fila["Estado"] not in _EN_CURSO:
            raise problema(
                409, "ESTADO_INVALIDO", "La autorización ya no está en curso."
            )
        _cambiar(
            conn,
            id_autorizacion,
            {
                "Estado": "SUSPENDIDA",
                "SuspendidoPor": actor,
                "SuspendidoUtc": ahora,
                "MotivoSuspension": datos.motivo,
            },
        )
        registro.confirmar(conn, cambios={"estado": "SUSPENDIDA"})
