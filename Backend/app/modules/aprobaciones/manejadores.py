"""Adaptador real del servicio E0-09 para la cola E0-08; sin pantallas E1-10."""

from datetime import date

from pydantic import ConfigDict, Field, ValidationError
from sqlalchemy import Connection

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan, Registro
from app.modules.contabilidad.cuentas_producto import operacion as operacion_mapeo
from app.modules.creditos import configuracion as credito
from app.modules.cuentas.estado_operativo import OPERACION_DESBLOQUEO
from app.modules.organizacion.aprobacion import (
    OPERACION_AUTORIZACION,
    OPERACION_BAJA,
    OPERACION_MATRIZ,
    OPERACION_TERCEROS,
)
from app.modules.parametros import general
from app.modules.parametros.aprobacion_comision import OPERACION_TARIFA
from app.modules.parametros.impuesto_comision import OPERACION_IMPUESTO
from app.modules.productos.estado_aprobacion import operaciones as operaciones_estado
from app.modules.productos.numeracion_aprobacion import (
    operacion as operacion_numeracion,
)
from app.modules.productos.programacion import operacion as operacion_productos
from app.modules.productos.regla_calendario import (
    operacion as operacion_regla_calendario,
)


class PropuestaParametro(CamelModel):
    model_config = ConfigDict(extra="forbid")
    valor: str = Field(max_length=500)
    vigencia_desde: date


class Parametro:
    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict, hoy: date
    ) -> Plan:
        try:
            datos = PropuestaParametro.model_validate(contenido)
        except ValidationError:
            raise problema(
                422,
                "CONTENIDO_INVALIDO",
                "El cambio propuesto no cumple el contrato del parametro.",
            ) from None
        if (
            objetivo.id.startswith("CRE_")
            and general.definicion(conn, objetivo.id)["Modulo"]
            == credito.MODULO_POLITICA
        ):
            hoy = credito.fecha_contable(conn)
        if datos.vigencia_desde < hoy:
            raise problema(
                422, "VIGENCIA_PASADA", "La vigencia no puede iniciar en el pasado."
            )
        definicion = general.validar(
            conn, objetivo.id, datos.valor, datos.vigencia_desde, None, objetivo.agencia
        )
        if not definicion["EsSensible"]:
            raise problema(
                409,
                "APROBACION_NO_REQUERIDA",
                "El parametro no requiere este flujo de aprobacion.",
            )
        valores = [
            v
            for v in general.historial(conn, objetivo.id, objetivo.agencia)
            if v["IdAgencia"] == objetivo.agencia and v["Estado"] == "A"
        ]
        if any(v["VigenciaDesde"] >= datos.vigencia_desde for v in valores):
            raise problema(
                422,
                "VIGENCIA_SOLAPADA",
                "Existe un valor con inicio igual o posterior.",
            )
        antes = {
            "clave": objetivo.id,
            "valores": [
                {
                    "valor": v["Valor"],
                    "vigenciaDesde": v["VigenciaDesde"].isoformat(),
                    "vigenciaHasta": v["VigenciaHasta"].isoformat()
                    if v["VigenciaHasta"]
                    else None,
                }
                for v in valores
            ],
        }
        return Plan(
            datos.model_dump(mode="json", by_alias=True),
            antes,
            {"clave": objetivo.id, **datos.model_dump(mode="json", by_alias=True)},
            self.version(conn, objetivo),
        )

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        return general.version(conn, objetivo.id, objetivo.agencia)

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict,
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        try:
            datos = PropuestaParametro.model_validate(contenido)
        except ValidationError:
            raise problema(
                422,
                "CONTENIDO_INVALIDO",
                "El cambio propuesto no cumple el contrato del parametro.",
            ) from None
        if (
            objetivo.id.startswith("CRE_")
            and general.definicion(conn, objetivo.id)["Modulo"]
            == credito.MODULO_POLITICA
            and datos.vigencia_desde < credito.fecha_contable(conn)
        ):
            raise problema(
                422,
                "VIGENCIA_PASADA",
                "La vigencia debe comenzar desde la fecha contable.",
            )
        general.programar(
            conn,
            objetivo.id,
            datos.valor,
            datos.vigencia_desde,
            agencia=objetivo.agencia,
            actor=solicitante,
            solicitud=id_solicitud,
        )


def registro_inicial() -> Registro:
    from app.modules.atm.cuadres import OPERACION_REINGRESO
    from app.modules.atm.redes import OPERACION_LIQUIDACION as OPERACION_LIQUIDACION_RED
    from app.modules.auditoria.alertas import OPERACION_REGLA_ALERTA
    from app.modules.auth.aprobacion_alta import operacion as operacion_alta
    from app.modules.auth.aprobacion_alta import (
        operacion_administrador as alta_administrador,
    )
    from app.modules.auth.aprobacion_roles import operacion as operacion_roles
    from app.modules.auth.aprobacion_roles import (
        operacion_administrador as rol_administrador,
    )
    from app.modules.caja.aprobacion_monetaria import OPERACION as operacion_monetaria
    from app.modules.caja.limite_efectivo import OPERACION as limite_efectivo_caja
    from app.modules.catalogos.aprobacion import operaciones as operaciones_catalogo
    from app.modules.clientes.aprobacion import OPERACION_EDICION
    from app.modules.clientes.aprobacion_documentos import (
        OPERACION_CATALOGO_DOCUMENTOS,
        OPERACION_DOCUMENTOS,
    )
    from app.modules.clientes.aprobacion_estado import OPERACION_ESTADO
    from app.modules.clientes.aprobacion_reevaluacion_riesgo import (
        OPERACION_REEVALUACION,
    )
    from app.modules.clientes.aprobacion_reincorporacion import (
        OPERACION_REINCORPORACION,
    )
    from app.modules.clientes.aprobacion_riesgo import OPERACION_RIESGO
    from app.modules.contabilidad.asientos_manuales import (
        OPERACION_ASIENTO_MANUAL,
        OPERACION_REVERSO,
    )
    from app.modules.contabilidad.cierre_mensual import OPERACION_CIERRE_MENSUAL
    from app.modules.contabilidad.corte_workos import OPERACION_CORTE
    from app.modules.contabilidad.plantillas import OPERACION_PLANTILLA
    from app.modules.creditos.desembolso_reverso import OPERACION as reverso_desembolso
    from app.modules.cuentas.aportes import OPERACION as liquidacion_aportes
    from app.modules.cuentas.aportes_debito import OPERACION_REVERSO as reverso_aporte
    from app.modules.cuentas.cambio_subproducto import OPERACION as cambio_subproducto
    from app.modules.cuentas.cierre import OPERACION as cierre_cuenta
    from app.modules.cuentas.liquidacion_intereses import (
        OPERACION as liquidacion_intereses,
    )
    from app.modules.cuentas.retenciones_aprobacion import (
        operaciones as operaciones_retencion,
    )
    from app.modules.notificaciones.plantillas_service import (
        OPERACION as plantilla_aviso,
    )
    from app.modules.notificaciones.reglas_negocio import OPERACION_REGLA_NEGOCIO
    from app.modules.organizacion.aprobacion_encargo import (
        OPERACION as alta_encargo,
    )
    from app.modules.parametros.cancelacion import OPERACION as cancelacion_parametro
    from app.modules.parametros.limites import OPERACION as operacion_limites
    from app.modules.sistema.absorciones.confirmacion import OPERACION as absorcion
    from app.modules.tarjetas.aprobacion import OPERACION as solicitud_tarjeta
    from app.modules.transacciones.reversos import OPERACION as reverso_transaccion

    registro = Registro()
    from app.modules.auth.directorio import OPERACION_DIRECTORIO
    from app.modules.auth.excepcion_mfa import OPERACION_MFA

    registro.agregar(OPERACION_DIRECTORIO)
    registro.agregar(OPERACION_MFA)
    registro.agregar(operacion_limites)
    registro.agregar(alta_encargo)
    registro.agregar(plantilla_aviso)
    registro.agregar(rol_administrador())
    registro.agregar(alta_administrador())
    registro.agregar(
        Operacion(
            "PAR-EDITAR",
            "Parametro",
            "cooperativa",
            frozenset({"ADMIN"}),
            "parametros:aprobar",
            Parametro(),
            codigos_excluyentes=frozenset({"PAR-CANCELAR"}),
        )
    )
    registro.agregar(cancelacion_parametro)
    registro.agregar(operacion_monetaria)
    registro.agregar(limite_efectivo_caja)
    registro.agregar(reverso_transaccion)
    registro.agregar(OPERACION_BAJA)
    registro.agregar(OPERACION_MATRIZ)
    registro.agregar(OPERACION_AUTORIZACION)
    registro.agregar(OPERACION_TERCEROS)
    registro.agregar(OPERACION_TARIFA)
    registro.agregar(OPERACION_IMPUESTO)
    registro.agregar(OPERACION_DESBLOQUEO)
    registro.agregar(operacion_productos())
    registro.agregar(operacion_regla_calendario())
    registro.agregar(operacion_numeracion())
    registro.agregar(credito.OPERACION)
    registro.agregar(OPERACION_CORTE)
    registro.agregar(OPERACION_PLANTILLA)
    registro.agregar(OPERACION_ASIENTO_MANUAL)
    registro.agregar(OPERACION_REVERSO)
    registro.agregar(OPERACION_CIERRE_MENSUAL)
    registro.agregar(absorcion)
    from app.core.security.exportaciones import OPERACION

    registro.agregar(OPERACION)
    registro.agregar(cambio_subproducto)
    registro.agregar(reverso_desembolso)
    registro.agregar(cierre_cuenta)
    registro.agregar(liquidacion_intereses)
    registro.agregar(liquidacion_aportes)
    registro.agregar(reverso_aporte)
    registro.agregar(operacion_mapeo())
    registro.agregar(OPERACION_EDICION)
    registro.agregar(OPERACION_DOCUMENTOS)
    registro.agregar(OPERACION_CATALOGO_DOCUMENTOS)
    registro.agregar(OPERACION_RIESGO)
    registro.agregar(OPERACION_REEVALUACION)
    registro.agregar(OPERACION_ESTADO)
    registro.agregar(OPERACION_REINCORPORACION)
    registro.agregar(solicitud_tarjeta)
    registro.agregar(OPERACION_REGLA_ALERTA)
    registro.agregar(OPERACION_REGLA_NEGOCIO)
    registro.agregar(OPERACION_LIQUIDACION_RED)
    registro.agregar(OPERACION_REINGRESO)
    for operacion in operaciones_estado():
        registro.agregar(operacion)
    for operacion in operaciones_catalogo():
        registro.agregar(operacion)
    for operacion in operaciones_retencion():
        registro.agregar(operacion)
    if roles := operacion_roles():
        registro.agregar(roles)
    if alta := operacion_alta():
        registro.agregar(alta)
    return registro
