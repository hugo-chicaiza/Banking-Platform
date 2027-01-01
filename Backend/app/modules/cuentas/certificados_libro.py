"""GOB-I02 · Libro de certificados de aportación: emisión, historial y copia en PDF.

Cada aporte emite un certificado dentro de su propia transacción. Nada se borra: el
reverso lo anula y la redención lo redime, y cada cambio agrega un movimiento.

La firma es simulada: una huella SHA-256 del contenido, sin validez legal.
"""

from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
from hmac import compare_digest
from typing import Any, Final, Literal

from sqlalchemy import (
    Connection,
    Date,
    DateTime,
    LargeBinary,
    Numeric,
    column,
    func,
    insert,
    or_,
    select,
    table,
    update,
)
from sqlalchemy.sql.expression import TableClause

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.core.config.settings import get_settings
from app.core.csv.exportacion import enmascarar_documento
from app.core.database.entidad import id_actual
from app.core.pdf.documento import DocumentoPdf
from app.core.pdf.institucion import institucion_actual
from app.core.security.auth import Usuario
from app.core.security.operador import (
    agencia_de_lectura_de_cuentas,
    auditar,
    exigir_agencia,
    exigir_id_interno,
)
from app.modules.cuentas import aportes_repository as repo
from app.modules.verificacion import codigos
from app.modules.verificacion.contratos import Campo, Contenido

TIPO_DOCUMENTO: Final = "CERTIFICADO_APORTACION"
CATALOGO_MOTIVOS: Final = "seps-tabla-33"
EVENTO_COPIA: Final = "CTA_CERTIFICADO_COPIA"
Estado = Literal["VIGENTE", "ANULADO", "REDIMIDO", "TRANSFERIDO"]
TipoMovimiento = Literal["EMISION", "ANULACION", "REDENCION", "TRANSFERENCIA"]
# Causa de la liquidación (E6-09) y su código en la tabla 33 de la SEPS
MOTIVO_POR_CAUSA: Final = {
    "RetiroVoluntario": "RV",
    "Exclusion": "PE",
    "Fallecimiento": "PF",
    "PerdidaPersonalidad": "PJ",
}

CERTIFICADO = table(
    "CertificadoAportacion",
    column("IdEntidad"),
    column("IdCertificado"),
    column("Numero"),
    column("IdCuenta"),
    column("IdCliente"),
    column("IdTransaccion"),
    column("Motivo"),
    column("Monto", Numeric(18, 2)),
    column("FechaEmision", Date),
    column("Estado"),
    column("Huella", LargeBinary),
    schema="Cuentas",
)
MOVIMIENTO = table(
    "CertificadoMovimiento",
    column("IdEntidad"),
    column("IdMovimiento"),
    column("IdCertificado"),
    column("Tipo"),
    column("Motivo"),
    column("IdTransaccion"),
    column("FechaUtc", DateTime),
    schema="Cuentas",
)
_EDICION = TableClause(
    "EdicionOficial",
    column("Catalogo"),
    column("VigenciaDesde", Date),
    column("VigenciaHasta", Date),
    schema="Catalogo",
)
_VALOR = TableClause(
    "ValorOficial",
    column("Catalogo"),
    column("VigenciaDesde", Date),
    column("Codigo"),
    column("Nombre"),
    schema="Catalogo",
)
_CLIENTE = TableClause(
    "Cliente",
    column("IdCliente"),
    column("IdEntidad"),
    column("Identificacion"),
    column("Nombres"),
    column("Apellidos"),
    column("RazonSocial"),
    schema="Clientes",
)


class CertificadoEmitido(CamelModel):
    id_certificado: int
    numero: str


class MovimientoCertificado(CamelModel):
    tipo: TipoMovimiento
    motivo: str | None
    fecha_utc: datetime


class CertificadoAportacion(CamelModel):
    id_certificado: int
    numero: str
    motivo: str
    monto: Decimal
    fecha_emision: date
    estado: Estado
    movimientos: list[MovimientoCertificado]


def formatear_numero(numero: int) -> str:
    return f"CA-{numero:08d}"


def nombre_motivo(conn: Connection, codigo: str, fecha: date) -> str:
    """Nombre del motivo en la edición vigente de la tabla 33 de la SEPS."""
    nombre = conn.execute(
        select(_VALOR.c.Nombre)
        .join(
            _EDICION,
            (_EDICION.c.Catalogo == _VALOR.c.Catalogo)
            & (_EDICION.c.VigenciaDesde == _VALOR.c.VigenciaDesde),
        )
        .where(
            _VALOR.c.Catalogo == CATALOGO_MOTIVOS,
            _VALOR.c.Codigo == codigo,
            _EDICION.c.VigenciaDesde <= fecha,
            or_(
                _EDICION.c.VigenciaHasta.is_(None),
                _EDICION.c.VigenciaHasta >= fecha,
            ),
        )
    ).scalar()
    if nombre is None:
        raise problema(
            503,
            "MOTIVOS_APORTACION_NO_DISPONIBLES",
            "Falta el catálogo oficial de motivos de aportación.",
        )
    return str(nombre)


def _huella(entidad: int, fila: dict[str, Any]) -> bytes:
    contenido = "|".join(
        str(valor)
        for valor in (
            entidad,
            fila["Numero"],
            fila["IdCuenta"],
            fila["IdCliente"],
            fila["IdTransaccion"],
            str(fila["Motivo"]).strip(),
            f"{fila['Monto']:.2f}",
            fila["FechaEmision"].isoformat(),
        )
    )
    return sha256(contenido.encode()).digest()


def _exigir_transaccion(conn: Connection) -> None:
    if not conn.in_transaction():
        raise RuntimeError("El certificado requiere la transacción del aporte.")


def _anotar(
    conn: Connection,
    certificados: list[int],
    tipo: TipoMovimiento,
    id_transaccion: int,
    motivo: str | None,
) -> None:
    conn.execute(
        insert(MOVIMIENTO),
        [
            {
                "IdEntidad": id_actual(),
                "IdCertificado": id_,
                "Tipo": tipo,
                "Motivo": motivo,
                "IdTransaccion": id_transaccion,
            }
            for id_ in certificados
        ],
    )


def emitir(
    conn: Connection,
    *,
    id_cuenta: int,
    id_cliente: int,
    id_transaccion: int,
    motivo: str,
    monto: Decimal,
    fecha: date,
) -> CertificadoEmitido:
    """Emite el certificado del aporte. El número es correlativo por cooperativa."""
    _exigir_transaccion(conn)
    nombre_motivo(conn, motivo, fecha)
    entidad = id_actual()
    # El bloqueo del rango dura hasta el commit: dos aportes no toman el mismo número
    ultimo = conn.execute(
        select(func.max(CERTIFICADO.c.Numero))
        .with_hint(CERTIFICADO, "WITH (UPDLOCK, HOLDLOCK)", "mssql")
        .where(CERTIFICADO.c.IdEntidad == entidad)
    ).scalar()
    fila: dict[str, Any] = {
        "IdEntidad": entidad,
        "Numero": int(ultimo or 0) + 1,
        "IdCuenta": id_cuenta,
        "IdCliente": id_cliente,
        "IdTransaccion": id_transaccion,
        "Motivo": motivo,
        "Monto": monto,
        "FechaEmision": fecha,
        "Estado": "VIGENTE",
    }
    conn.execute(insert(CERTIFICADO).values(**fila, Huella=_huella(entidad, fila)))
    emitido = de_transaccion(conn, id_transaccion)
    if emitido is None:
        raise RuntimeError("El certificado no se encontró tras emitirlo.")
    _anotar(conn, [emitido.id_certificado], "EMISION", id_transaccion, motivo)
    return emitido


def de_transaccion(conn: Connection, id_transaccion: int) -> CertificadoEmitido | None:
    fila = (
        conn.execute(
            select(CERTIFICADO.c.IdCertificado, CERTIFICADO.c.Numero).where(
                CERTIFICADO.c.IdEntidad == id_actual(),
                CERTIFICADO.c.IdTransaccion == id_transaccion,
            )
        )
        .mappings()
        .first()
    )
    if fila is None:
        return None
    return CertificadoEmitido(
        id_certificado=fila["IdCertificado"], numero=formatear_numero(fila["Numero"])
    )


def _cerrar(
    conn: Connection,
    condicion: Any,
    estado: Estado,
    tipo: TipoMovimiento,
    id_transaccion: int,
    motivo: str | None,
) -> int:
    _exigir_transaccion(conn)
    filtro = (
        CERTIFICADO.c.IdEntidad == id_actual(),
        CERTIFICADO.c.Estado == "VIGENTE",
        condicion,
    )
    ids = list(
        conn.execute(
            select(CERTIFICADO.c.IdCertificado)
            .with_hint(CERTIFICADO, "WITH (UPDLOCK, HOLDLOCK)", "mssql")
            .where(*filtro)
        ).scalars()
    )
    if ids:
        conn.execute(update(CERTIFICADO).where(*filtro).values(Estado=estado))
        _anotar(conn, ids, tipo, id_transaccion, motivo)
    return len(ids)


def anular(conn: Connection, id_aporte: int, id_reverso: int) -> int:
    """El reverso del aporte anula su certificado. 0 si el aporte es anterior al libro."""
    return _cerrar(
        conn,
        CERTIFICADO.c.IdTransaccion == id_aporte,
        "ANULADO",
        "ANULACION",
        id_reverso,
        None,
    )


def redimir(conn: Connection, id_cuenta: int, causa: str, id_transaccion: int) -> int:
    """Al completar el pago de la liquidación se redimen los certificados de la cuenta."""
    return _cerrar(
        conn,
        CERTIFICADO.c.IdCuenta == id_cuenta,
        "REDIMIDO",
        "REDENCION",
        id_transaccion,
        MOTIVO_POR_CAUSA[causa],
    )


def listar(
    conn: Connection, usuario: Usuario, id_cuenta: int
) -> list[CertificadoAportacion]:
    repo.cuenta(
        conn,
        id_cuenta,
        # None: el cajero consulta el libro de cualquier agencia
        agencia_de_lectura_de_cuentas(usuario, None)
        if "CAJERO" in usuario.roles
        else exigir_agencia(usuario),
    )
    entidad = id_actual()
    filas = (
        conn.execute(
            select(CERTIFICADO)
            .where(
                CERTIFICADO.c.IdEntidad == entidad,
                CERTIFICADO.c.IdCuenta == id_cuenta,
            )
            .order_by(CERTIFICADO.c.Numero.desc())
        )
        .mappings()
        .all()
    )
    movimientos: dict[int, list[MovimientoCertificado]] = {}
    for m in conn.execute(
        select(MOVIMIENTO)
        .join(
            CERTIFICADO,
            (CERTIFICADO.c.IdCertificado == MOVIMIENTO.c.IdCertificado)
            & (CERTIFICADO.c.IdEntidad == MOVIMIENTO.c.IdEntidad),
        )
        .where(MOVIMIENTO.c.IdEntidad == entidad, CERTIFICADO.c.IdCuenta == id_cuenta)
        .order_by(MOVIMIENTO.c.IdMovimiento)
    ).mappings():
        movimientos.setdefault(m["IdCertificado"], []).append(
            MovimientoCertificado(
                tipo=m["Tipo"], motivo=m["Motivo"], fecha_utc=m["FechaUtc"]
            )
        )
    return [
        CertificadoAportacion(
            id_certificado=f["IdCertificado"],
            numero=formatear_numero(f["Numero"]),
            motivo=f["Motivo"],
            monto=f["Monto"],
            fecha_emision=f["FechaEmision"],
            estado=f["Estado"],
            movimientos=movimientos.get(f["IdCertificado"], []),
        )
        for f in filas
    ]


def _con_titular(conn: Connection, id_certificado: int) -> dict[str, Any] | None:
    fila = (
        conn.execute(
            select(
                CERTIFICADO,
                _CLIENTE.c.Identificacion,
                _CLIENTE.c.Nombres,
                _CLIENTE.c.Apellidos,
                _CLIENTE.c.RazonSocial,
            )
            .join(
                _CLIENTE,
                (_CLIENTE.c.IdCliente == CERTIFICADO.c.IdCliente)
                & (_CLIENTE.c.IdEntidad == CERTIFICADO.c.IdEntidad),
            )
            .where(
                CERTIFICADO.c.IdEntidad == id_actual(),
                CERTIFICADO.c.IdCertificado == id_certificado,
            )
        )
        .mappings()
        .first()
    )
    return dict(fila) if fila is not None else None


def _integro(fila: dict[str, Any]) -> bool:
    return compare_digest(_huella(fila["IdEntidad"], fila), bytes(fila["Huella"]))


def _titular(fila: dict[str, Any]) -> str:
    razon = (fila["RazonSocial"] or "").strip()
    partes = ((fila["Nombres"] or "").strip(), (fila["Apellidos"] or "").strip())
    return razon or " ".join(p for p in partes if p)


def emitir_copia(
    conn: Connection, usuario: Usuario, id_cuenta: int, id_certificado: int, ip: str
) -> tuple[bytes, str]:
    """PDF del certificado con un código de verificación nuevo. Devuelve (pdf, número)."""
    actor = exigir_id_interno(usuario.interno())
    agencia = exigir_agencia(usuario)
    with (
        conn.begin(),
        auditar(
            EVENTO_COPIA,
            "Cuentas.CertificadoAportacion",
            usuario,
            ip,
            f"cuenta={id_cuenta}",
            id_registro=str(id_certificado),
        ) as registro,
    ):
        repo.cuenta(conn, id_cuenta, agencia)
        fila = _con_titular(conn, id_certificado)
        if fila is None or fila["IdCuenta"] != id_cuenta:
            raise problema(
                404, "CERTIFICADO_NO_ENCONTRADO", "No existe el certificado."
            )
        if fila["Estado"] != "VIGENTE":
            raise problema(
                409, "CERTIFICADO_NO_VIGENTE", "El certificado ya no está vigente."
            )
        if not _integro(fila):
            raise problema(
                409,
                "CERTIFICADO_ALTERADO",
                "El contenido del certificado no coincide con su firma.",
            )
        numero = formatear_numero(fila["Numero"])
        contenido = _pdf(
            conn, fila, numero, codigos.emitir(conn, TIPO_DOCUMENTO, id_certificado)
        )
        registro.confirmar(conn, cambios={"numero": numero, "emitidoPor": actor})
    return contenido, numero


def _pdf(conn: Connection, fila: dict[str, Any], numero: str, codigo: str) -> bytes:
    institucion = institucion_actual(conn)
    doc = DocumentoPdf("Certificado de aportación", institucion=institucion)
    doc.titulo("Certificado de aportación")
    doc.parrafo(
        f"{institucion.nombre} certifica que la persona indicada realizó el aporte "
        "al capital social que se detalla a continuación."
    )
    doc.campos(
        [
            ("Número", numero),
            ("Titular", _titular(fila)),
            ("Identificación", fila["Identificacion"]),
            (
                "Motivo",
                nombre_motivo(conn, str(fila["Motivo"]).strip(), fila["FechaEmision"]),
            ),
            ("Valor del aporte", f"USD {fila['Monto']:.2f}"),
            ("Fecha de emisión", fila["FechaEmision"].strftime("%d/%m/%Y")),
        ]
    )
    doc.subtitulo("Verificación")
    base = get_settings().frontend_url.rstrip("/")
    doc.parrafo(
        "Escriba este código en la página de verificación de documentos"
        + (f": {base}/verificar" if base else " de la cooperativa.")
    )
    doc.parrafo(codigos.agrupar(codigo), negrita=True)
    doc.parrafo(
        "Firma simulada, sin validez legal. Huella SHA-256: "
        + bytes(fila["Huella"]).hex(),
        tamano=8,
    )
    return doc.contenido()


def publicar(conn: Connection, id_certificado: int) -> Contenido | None:
    """Lo único que ve quien verifica: sin nombre y con la identificación enmascarada."""
    fila = _con_titular(conn, id_certificado)
    if fila is None or not _integro(fila):
        return None
    return Contenido(
        nombre="Certificado de aportación",
        fecha=fila["FechaEmision"],
        estado=fila["Estado"],
        valido=fila["Estado"] == "VIGENTE",
        campos=[
            Campo(
                codigo="numero",
                etiqueta="Número",
                valor=formatear_numero(fila["Numero"]),
            ),
            Campo(
                codigo="monto",
                etiqueta="Valor del aporte",
                valor=f"USD {fila['Monto']:.2f}",
            ),
            Campo(
                codigo="identificacion",
                etiqueta="Identificación del titular",
                valor=enmascarar_documento(fila["Identificacion"]),
            ),
        ],
    )
