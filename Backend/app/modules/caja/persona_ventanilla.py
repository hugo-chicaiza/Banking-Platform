"""Persona presente en ventanilla (E7-03 depositante, E7-04 presentante del retiro).

Todo corre en la transacción monetaria del llamador; nada confirma ni revierte aquí.
La auditoría no recibe nombres ni números de documento: solo la tabla de la operación.
"""

from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal, InvalidOperation
from hmac import compare_digest
from typing import Literal

from fastapi import HTTPException
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.modules.caja.schemas import DepositoVentanilla, OperacionVentanilla
from app.modules.clientes.documentos_identidad import CODIGOS, tipo_vigente
from app.modules.parametros.general import valor

PARAMETRO_ORIGEN_FONDOS = "CAJ_MONTO_ORIGEN_FONDOS"

# Rechazos de datos de la persona que se registran como operación Rechazada (código 05).
CODIGOS_RECHAZO = frozenset(
    {
        "DEPOSITANTE_REQUERIDO",
        "DEPOSITANTE_NO_ES_TITULAR",
        "TIPO_DOCUMENTO_NO_VALIDO",
        "DECLARACION_ORIGEN_FONDOS_REQUERIDA",
        "PERSONA_NO_AUTORIZADA",
        "DOCUMENTO_NO_VERIFICADO",
        "DOCUMENTO_NO_COINCIDE",
    }
)


@dataclass(frozen=True)
class PersonaVentanilla:
    rol: Literal["Titular", "Autorizado", "Tercero"]
    id_cliente: int | None
    tipo_documento: str | None
    numero_documento: str | None
    nombre: str | None
    documento_verificado: bool
    declaracion_origen_fondos: str | None


def umbral_origen_fondos(conn: Connection, fecha: date, agencia: str) -> Decimal:
    """Falla cerrada: sin parámetro vigente no se decide por defecto."""
    try:
        bruto = valor(conn, PARAMETRO_ORIGEN_FONDOS, fecha, agencia)
        umbral = Decimal(str(bruto))
    except (HTTPException, InvalidOperation) as error:
        raise problema(
            503,
            "CONFIGURACION_INCOMPLETA",
            "Falta el monto de declaración de origen de fondos.",
        ) from error
    if not umbral.is_finite() or umbral <= 0:
        raise problema(
            503,
            "CONFIGURACION_INCOMPLETA",
            "El monto de declaración de origen de fondos es inválido.",
        )
    return umbral


def _tipo_documento_activo(conn: Connection, codigo: str) -> bool:
    return (
        conn.execute(
            text("""
            SELECT 1 FROM Catalogo.TipoDocumentoIdentidad
            WHERE Codigo=:codigo AND Activo=1
            """),
            {"codigo": codigo},
        ).scalar_one_or_none()
        is not None
    )


def depositante(
    conn: Connection,
    datos: OperacionVentanilla,
    id_titular: int | None,
    fecha: date,
    agencia: str,
) -> PersonaVentanilla | None:
    """Valida quién trae el dinero y la declaración de origen de fondos.

    El llamador comprueba antes que un autorizado siga vigente (E6-01).
    """
    persona = datos.depositante if isinstance(datos, DepositoVentanilla) else None
    declaracion = (
        datos.declaracion_origen_fondos
        if isinstance(datos, DepositoVentanilla)
        else None
    )
    if datos.monto >= umbral_origen_fondos(conn, fecha, agencia):
        if persona is None:
            raise problema(
                422,
                "DEPOSITANTE_REQUERIDO",
                "El monto exige identificar a quien deposita.",
            )
        if declaracion is None:
            raise problema(
                422,
                "DECLARACION_ORIGEN_FONDOS_REQUERIDA",
                "El monto exige la declaración de origen de fondos.",
            )
    if persona is None:
        return None
    if persona.rol != "Tercero":
        if persona.rol == "Titular" and (
            id_titular is None or persona.id_cliente != id_titular
        ):
            raise problema(
                422,
                "DEPOSITANTE_NO_ES_TITULAR",
                "El cliente indicado no es el titular de la cuenta.",
            )
        if persona.numero_documento is not None and persona.id_cliente is not None:
            return replace(
                presentante_retiro(
                    conn,
                    id_titular,
                    persona.id_cliente,
                    persona.tipo_documento,
                    persona.numero_documento,
                ),
                declaracion_origen_fondos=declaracion,
            )
        return PersonaVentanilla(
            "Titular", id_titular, None, None, None, False, declaracion
        )
    if persona.tipo_documento is None:
        raise RuntimeError("Estado interno incompleto de la operación.")
    if not (
        _tipo_documento_activo(conn, persona.tipo_documento)
        and tipo_vigente(conn, persona.tipo_documento, fecha)
    ):
        raise problema(
            422, "TIPO_DOCUMENTO_NO_VALIDO", "El tipo de documento no es válido."
        )
    return PersonaVentanilla(
        "Tercero",
        None,
        persona.tipo_documento,
        persona.numero_documento,
        persona.nombre,
        True,
        declaracion,
    )


def presentante_retiro(
    conn: Connection,
    id_titular: int | None,
    id_presentante: int,
    tipo_documento: str | None,
    numero_documento: str | None,
) -> PersonaVentanilla:
    """Documento de QUIEN retira, ya validado como titular o autorizado vigente (E6-01).

    El tipo y el número deben ser los registrados para el presentante, no para el titular:
    un autorizado se identifica con su propio documento. El tipo llega con el código del
    catálogo (CED, RUC, PAS); Clientes.Cliente guarda la letra histórica (C, R, P), por
    eso se comparan ya traducidos. El número se compara y se descarta: no se guarda en
    la operación ni en la auditoría.
    """
    if tipo_documento is None or numero_documento is None:
        raise problema(
            422,
            "DOCUMENTO_NO_VERIFICADO",
            "Registre el tipo y el número del documento que revisó.",
        )
    tipo = _codigo_catalogo(tipo_documento)
    numero = numero_documento.strip().upper().encode()
    # Todos los documentos se recorren con comparación de tiempo constante: la
    # respuesta no revela cuál de ellos estuvo cerca.
    coincide = vigente = False
    for registrado_tipo, registrado_numero, es_vigente in _documentos_registrados(
        conn, id_presentante
    ):
        mismo = (
            compare_digest(registrado_numero.encode(), numero)
            and registrado_tipo == tipo
        )
        coincide |= mismo
        vigente |= mismo and es_vigente
    if not coincide:
        raise problema(
            422,
            "DOCUMENTO_NO_COINCIDE",
            "El documento revisado no corresponde a la persona indicada.",
        )
    if not vigente:
        # Es de la persona, pero Clientes no lo da por VIGENTE: vencido, sin la fecha o
        # el país que su tipo exige, o un tipo que el catálogo ya no admite.
        raise problema(
            422,
            "DOCUMENTO_NO_VIGENTE",
            "El documento presentado no está vigente. Actualícelo en Clientes.",
        )
    return PersonaVentanilla(
        "Titular" if id_presentante == id_titular else "Autorizado",
        id_presentante,
        tipo,
        None,
        None,
        True,
        None,
    )


def _codigo_catalogo(codigo: str) -> str:
    """Código de Catalogo.TipoDocumentoIdentidad; acepta la letra histórica (C, R, P)."""
    normalizado = codigo.strip().upper()
    return CODIGOS.get(normalizado, normalizado)


def _documentos_registrados(
    conn: Connection, id_cliente: int
) -> list[tuple[str, str, bool]]:
    """(tipo, número, vigente) de los documentos con que Clientes identifica a la persona.

    Mismas reglas que documentos_identidad.buscar (CLI documentos):
    - Solo ClienteDocumento en REGISTRADO: POR_CORREGIR y ANULADO no identifican.
    - Una ficha anterior sin documento principal se identifica por Cliente.Identificacion
      con su letra histórica (C, R, P) traducida al catálogo.
    - Vigente = no vencido a la fecha de Ecuador, con la fecha de vencimiento y el país
      emisor que su tipo exige, y tipo activo en Catalogo.TipoDocumentoIdentidad. Es lo
      que Clientes muestra como VIGENTE (y no VENCIDO ni POR_COMPLETAR).
    Vale cualquier documento registrado de la persona, no solo el principal (decisión
    del 15/12/2026).
    """
    filas = conn.execute(
        text("""
            WITH Hoy AS (
                SELECT CONVERT(date, SYSDATETIMEOFFSET()
                    AT TIME ZONE 'SA Pacific Standard Time') AS Fecha
            ), Documentos AS (
                SELECT d.TipoDocumento AS Tipo, d.Numero,
                       d.FechaVencimiento AS Vence, d.CodigoPaisEmision AS Emisor
                FROM Clientes.ClienteDocumento d
                WHERE d.IdCliente = :id AND d.Estado = 'REGISTRADO'
                UNION ALL
                SELECT CASE c.TipoDocumento WHEN 'C' THEN 'CED' WHEN 'R' THEN 'RUC'
                            WHEN 'P' THEN 'PAS' ELSE c.TipoDocumento END,
                       c.Identificacion, NULL, NULL
                FROM Clientes.Cliente c
                WHERE c.IdCliente = :id
                  AND NOT EXISTS (
                      SELECT 1 FROM Clientes.ClienteDocumento d
                      WHERE d.IdCliente = c.IdCliente AND d.Principal = 1
                  )
            )
            SELECT x.Tipo, x.Numero,
                   CASE WHEN t.Activo = 1
                         AND (x.Vence IS NULL OR x.Vence >= h.Fecha)
                         AND NOT (t.RequiereVencimiento = 1 AND x.Vence IS NULL)
                         AND NOT ((t.RequierePais = 1 OR x.Tipo = 'PAS')
                                  AND x.Emisor IS NULL)
                        THEN 1 ELSE 0 END AS Vigente
            FROM Documentos x
            CROSS JOIN Hoy h
            LEFT JOIN Catalogo.TipoDocumentoIdentidad t ON t.Codigo = x.Tipo
        """),
        {"id": id_cliente},
    ).all()
    return [
        (_codigo_catalogo(str(tipo)), str(numero).strip().upper(), bool(vigente))
        for tipo, numero, vigente in filas
        if tipo is not None and numero is not None
    ]


def registrar(
    conn: Connection, id_transaccion: int, persona: PersonaVentanilla
) -> None:
    conn.execute(
        text("""
            INSERT Transacciones.TransaccionPersona (
                IdTransaccion, Rol, IdCliente, CodigoTipoDocumento, NumeroDocumento,
                Nombre, DocumentoVerificado, DeclaraOrigenFondos
            ) VALUES (:id, :rol, :cliente, :tipo, :numero, :nombre, :verificado, :origen)
        """),
        {
            "id": id_transaccion,
            "rol": persona.rol,
            "cliente": persona.id_cliente,
            "tipo": persona.tipo_documento,
            "numero": persona.numero_documento,
            "nombre": persona.nombre,
            "verificado": persona.documento_verificado,
            "origen": persona.declaracion_origen_fondos,
        },
    )
