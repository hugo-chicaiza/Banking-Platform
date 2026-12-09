"""Registra evidencia verificada de autorizaci?n o revocaci?n del d?bito."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path
from pydantic import ConfigDict, Field, model_validator
from sqlalchemy import Connection, text

from app.core.api.errors import ProblemDetailsRoute, problema
from app.core.api.schemas import CamelModel
from app.core.database.db import cooperativa
from app.core.security.auth import UsuarioActual, require_permiso, require_roles
from app.core.security.operador import (
    encolar_evento,
    exigir_agencia,
    exigir_agencia_autorizada,
    exigir_id_interno,
)

router = APIRouter(
    prefix="/creditos",
    tags=["creditos"],
    route_class=ProblemDetailsRoute,
    dependencies=[
        Depends(require_roles("SUPERVISOR")),
        Depends(require_permiso("cre-documento:validar")),
    ],
)


class Consentimiento(CamelModel):
    model_config = ConfigDict(extra="forbid")
    autorizado: bool
    admite_parcial: bool = Field(
        default=False,
        description="El supervisor verificó que el contrato firmado autoriza cobros parciales.",
    )
    version_plan: int | None = Field(default=None, gt=0, le=32767)

    @model_validator(mode="after")
    def validar_documento(self) -> "Consentimiento":
        if self.autorizado != (self.version_plan is not None):
            raise ValueError(
                "Indique la versi?n del contrato firmado solo para autorizar."
            )
        if self.admite_parcial and not self.autorizado:
            raise ValueError("El cobro parcial requiere una autorización vigente.")
        return self


@router.put("/{idCredito}/debito-automatico", operation_id="CREConsentimientoDebito")
def registrar(
    idCredito: Annotated[int, Path(gt=0, le=9223372036854775807)],
    datos: Consentimiento,
    conn: Annotated[Connection, Depends(cooperativa)],
    usuario: UsuarioActual,
) -> Consentimiento:
    agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
    actor = exigir_id_interno(usuario.interno())
    with conn.begin():
        credito = conn.execute(
            text("""
            SELECT IdSolicitud,IdCuentaDesembolso,Estado
            FROM Credito.Credito WITH (UPDLOCK,HOLDLOCK)
            WHERE IdCredito=:id AND IdAgencia=:agencia
            """),
            {"id": idCredito, "agencia": agencia},
        ).one_or_none()
        if credito is None:
            raise problema(404, "CREDITO_NO_ENCONTRADO", "El cr?dito no existe.")
        if datos.autorizado:
            if credito.Estado not in ("Vigente", "Vencido"):
                raise problema(
                    409, "CREDITO_NO_VIGENTE", "El cr?dito no admite autorizaci?n."
                )
            firma = conn.execute(
                text("""
                SELECT f.RegistradoPor FROM Credito.CreditoFirmaSolicitud f WITH (HOLDLOCK)
                WHERE f.IdSolicitud=:solicitud AND f.VersionPlan=:version AND f.Tipo='CONTRATO'
                """),
                {"solicitud": credito.IdSolicitud, "version": datos.version_plan},
            ).scalar_one_or_none()
            if firma is None:
                raise problema(
                    409,
                    "CONTRATO_NO_VERIFICADO",
                    "Falta el contrato firmado de la versi?n indicada.",
                )
            if firma == actor:
                raise problema(
                    403,
                    "VALIDACION_PROPIA_DENEGADA",
                    "Otra persona debe verificar la autorizaci?n.",
                )
        previo = conn.execute(
            text("""
            SELECT TOP(1) Autorizado,VersionPlan,IdCuenta,AdmiteParcial
            FROM Credito.CreditoDebitoConsentimiento WITH (HOLDLOCK)
            WHERE IdCredito=:id ORDER BY IdConsentimiento DESC
            """),
            {"id": idCredito},
        ).one_or_none()
        if previo is not None and (
            previo.Autorizado,
            previo.VersionPlan,
            previo.IdCuenta,
            previo.AdmiteParcial,
        ) == (
            datos.autorizado,
            datos.version_plan,
            credito.IdCuentaDesembolso,
            datos.admite_parcial,
        ):
            return datos
        conn.execute(
            text("""
            INSERT Credito.CreditoDebitoConsentimiento
                (IdCredito,IdSolicitud,IdCuenta,Autorizado,VersionPlan,Tipo,RegistradoPor,AdmiteParcial)
            VALUES(:id,:solicitud,:cuenta,:autorizado,:version,:tipo,:actor,:parcial);
            UPDATE Credito.Credito SET DebitoAutomatico=:autorizado WHERE IdCredito=:id;
            """),
            {
                "id": idCredito,
                "solicitud": credito.IdSolicitud,
                "cuenta": credito.IdCuentaDesembolso,
                "autorizado": datos.autorizado,
                "parcial": datos.admite_parcial,
                "version": datos.version_plan,
                "tipo": "CONTRATO" if datos.autorizado else None,
                "actor": actor,
            },
        )
        encolar_evento(
            conn,
            codigo="CRE_DEBITO_CONSENTIMIENTO",
            sujeto=usuario.id_usuario,
            organizacion=usuario.id_organizacion,
            roles=list(usuario.roles),
            agencia=agencia,
            sesion=usuario.id_sesion,
            origen="",
            canal="API",
            tabla="Credito.Credito",
            id_objetivo=str(idCredito),
            descripcion="Se registr? la decisi?n de d?bito autom?tico.",
            cambios={
                "autorizado": datos.autorizado,
                "admiteParcial": datos.admite_parcial,
                "versionPlan": datos.version_plan,
                "idUsuarioInterno": actor,
            },
        )
    return datos
