"""PDF y almacenamiento del plan de crédito (E9-07)."""

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from hashlib import sha256
from hmac import compare_digest
from uuid import UUID

from app.core.documentos import (
    Documento,
    DocumentoNoDisponible,
    Referencia,
    ServicioDocumentos,
)
from app.core.pdf import DocumentoPdf, Institucion
from app.modules.creditos.schemas import CuotaSimulada

_PDF = "application/pdf"


def guardar_plan_pdf(
    documentos: ServicioDocumentos,
    *,
    id_solicitud: int,
    version: int,
    fecha_plan: date,
    cuotas: Sequence[CuotaSimulada],
    institucion: Institucion,
    generado_por: str,
    clave_reservada: UUID | None = None,
    interes_previo_revision: Decimal | None = None,
) -> Referencia:
    """Guarda una copia nueva de los importes calculados por CRE-02.

    El llamador autoriza y bloquea la solicitud. La referencia se vincula al plan
    en la transacción de negocio y se compensa si la transacción revierte.
    """
    if id_solicitud <= 0 or not 1 <= version <= 32767 or not 1 <= len(cuotas) <= 600:
        raise ValueError("Identificador, versión o cantidad de cuotas no válidos.")
    doc = DocumentoPdf(
        "Tabla de amortización",
        institucion=institucion,
        generado_por=generado_por,
        margenes=(10, 20, 10),
    )
    doc.campos(
        [
            ("Solicitud", id_solicitud),
            ("Versión", version),
            ("Fecha del plan", fecha_plan.isoformat()),
            ("Moneda", "USD"),
        ]
    )
    if interes_previo_revision:
        doc.campos(
            [
                (
                    "Interés previo incluido en la primera cuota, sin generar interés adicional",
                    f"USD {interes_previo_revision:.2f}",
                )
            ]
        )
    doc.tabla(
        (
            "N.º",
            "Vence",
            "Saldo inicial",
            "Capital",
            "Interés",
            "Seguro",
            "Impuestos",
            "Cuota",
            "Saldo final",
        ),
        [
            (
                cuota.numero,
                cuota.vencimiento.isoformat(),
                f"{cuota.saldo_inicial:.2f}",
                f"{cuota.capital:.2f}",
                f"{cuota.interes:.2f}",
                f"{cuota.total_seguros:.2f}",
                f"{cuota.total_impuestos:.2f}",
                f"{cuota.valor:.2f}",
                f"{cuota.saldo_final:.2f}",
            )
            for cuota in cuotas
        ],
        anchos=(1, 2.3, 2.2, 2, 2, 2, 2, 2, 2.2),
    )
    return documentos.guardar(
        doc.contenido(),
        origen="creditos",
        generado_por_sistema=True,
        tipos=(_PDF,),
        clave_reservada=clave_reservada,
    )


def leer_plan_pdf(
    documentos: ServicioDocumentos, clave: str, hash_esperado: bytes
) -> Documento:
    """Verifica un plan limpio contra el SHA-256 de la referencia SQL autorizada."""
    documento = documentos.leer(clave)
    if documento.tipo_contenido != _PDF or not compare_digest(
        sha256(documento.contenido).digest(), hash_esperado
    ):
        raise DocumentoNoDisponible()
    return documento
