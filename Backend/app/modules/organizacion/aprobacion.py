"""Baja de agencias con el registro de operaciones de E0-08."""

import hashlib
import json
import re
from datetime import date, timedelta
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy import Connection
from sqlalchemy.exc import IntegrityError

from app.core.api.errors import problema
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.organizacion import (
    actividades,
    autorizaciones,
    repository,
    service,
    traspaso,
)
from app.modules.organizacion.schemas import (
    AutorizacionRegistrada,
    PropuestaAutorizacion,
    PropuestaBajaAgencia,
    PropuestaCierreAgencia,
    PropuestaEliminacionAgencia,
    PropuestaMatriz,
    PropuestaReasignacion,
    PropuestaTerceros,
    PropuestaTipoOficina,
)
from app.modules.parametros.service import hoy as hoy_contable

CODIGO_BAJA = "ORG-AGENCIA-EDITAR"
TIPO_OBJETIVO = "Agencia"
TIPO_MATRIZ = "MatrizOficina"
TIPO_AUTORIZACION = "AutorizacionOperacion"
TIPO_TERCEROS = "OperacionTerceros"
# Cuánto puede tardar en registrarse el cierre de una oficina que ya dejó de atender
DIAS_REGISTRO_CIERRE = 30
_CONSTANCIA = (
    "fechaCierre",
    "resolucionCierre",
    "fechaAvisoCierre",
    "cierreDispuestoPorControl",
    "fechaInformeAsambleaCierre",
)
DIAS_AVISO = 5


class BajaAgencia:
    def _leer(self, conn: Connection, objetivo: Objetivo) -> dict[str, Any]:
        if (
            objetivo.agencia != objetivo.id
            or not re.fullmatch(r"[0-9A-Z]{3}", objetivo.id)
            or objetivo.id == "000"
        ):
            raise problema(422, "OBJETIVO_INVALIDO", "Seleccione la agencia objetivo.")
        fila = repository.obtener_agencia(conn, objetivo.id, bloquear=True)
        if fila is None:
            raise problema(404, "AGENCIA_NO_ENCONTRADA", "La agencia no existe.")
        return fila

    def _cambio(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        fila: dict[str, Any],
    ) -> tuple[
        PropuestaBajaAgencia | PropuestaEliminacionAgencia | PropuestaCierreAgencia,
        str,
        str,
    ]:
        try:
            if contenido.get("estado") == "C":
                cierre = PropuestaCierreAgencia.model_validate(contenido)
                service.validar_cierre(conn, objetivo.id, fila)
                return cierre, str(fila["Estado"]).rstrip(), "C"
            if contenido.get("estado") == "E":
                eliminacion = PropuestaEliminacionAgencia.model_validate(contenido)
                service.validar_eliminacion(conn, objetivo.id, fila)
                return eliminacion, "I", "E"
            baja = PropuestaBajaAgencia.model_validate(contenido)
        except ValidationError:
            raise problema(
                422,
                "CONTENIDO_INVALIDO",
                "La solicitud de agencia no cumple el contrato.",
            ) from None
        service.validar_desactivacion(conn, objetivo.id, fila)
        return baja, "A", "I"

    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        fila = self._leer(conn, objetivo)
        if contenido.get("estado") == "R":
            return self._preparar_reasignacion(conn, objetivo, contenido, fila)
        if contenido.get("estado") == "T":
            tipo = self._cambio_tipo(conn, objetivo, contenido, fila)
            actual = service.a_respuesta(fila).model_dump(mode="json", by_alias=True)
            return Plan(
                tipo.model_dump(mode="json", by_alias=True),
                actual,
                {**actual, "tipoAgencia": tipo.tipo_agencia},
                self.version(conn, objetivo),
            )
        datos, _, destino = self._cambio(conn, objetivo, contenido, fila)
        if isinstance(datos, PropuestaBajaAgencia):
            _exigir_aviso_suspension(datos, hoy)
        if isinstance(datos, PropuestaCierreAgencia):
            _exigir_fecha_cierre(datos.fecha_cierre, fila, hoy)
        antes = service.a_respuesta(fila).model_dump(mode="json", by_alias=True)
        if isinstance(datos, PropuestaCierreAgencia):
            # Aviso al aprobador: saldo contable que quedará en la oficina cerrada
            antes["diferenciasSaldo"] = _diferencias(conn, objetivo.id)
        propuesta = datos.model_dump(mode="json", by_alias=True)
        despues = {**antes, "estado": destino}
        # El aprobador ve la constancia que respalda el cierre o la suspensión
        despues |= {k: propuesta[k] for k in _CONSTANCIA if k in propuesta}
        return Plan(propuesta, antes, despues, self.version(conn, objetivo))

    def _reasignacion(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        fila: dict[str, Any],
        *,
        bloquear: bool = False,
    ) -> tuple[PropuestaReasignacion, int, int]:
        datos = _validar(PropuestaReasignacion, contenido)
        service.validar_reasignacion(conn, objetivo.id, fila, datos.id_agencia_destino)
        total_cuentas = len(traspaso.cuentas(conn, objetivo.id, bloquear=bloquear))
        total_creditos = len(traspaso.creditos(conn, objetivo.id, bloquear=bloquear))
        if not total_cuentas and not total_creditos:
            raise problema(
                409, "NADA_QUE_REASIGNAR", "La oficina no tiene cuentas ni créditos."
            )
        traspaso.exigir_plantilla(conn)
        return datos, total_cuentas, total_creditos

    def _preparar_reasignacion(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        fila: dict[str, Any],
    ) -> Plan:
        datos, total_cuentas, total_creditos = self._reasignacion(
            conn, objetivo, contenido, fila
        )
        datos = datos.model_copy(
            update={
                "total_cuentas": total_cuentas,
                "total_creditos": total_creditos,
            }
        )
        # Calcula el traspaso sin asentarlo: un descuadre se conoce antes de aprobar
        traspaso.posicion(
            conn,
            objetivo.id,
            traspaso.cuentas(conn, objetivo.id),
            traspaso.creditos(conn, objetivo.id),
        )
        antes = {
            "idAgencia": objetivo.id,
            "totalCuentas": total_cuentas,
            "totalCreditos": total_creditos,
            "diferenciasSaldo": _diferencias(conn, objetivo.id),
        }
        return Plan(
            datos.model_dump(mode="json", by_alias=True),
            antes,
            {**antes, "idAgencia": datos.id_agencia_destino},
            self.version(conn, objetivo),
        )

    def _cambio_tipo(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        fila: dict[str, Any],
    ) -> PropuestaTipoOficina:
        datos = _validar(PropuestaTipoOficina, contenido)
        service.validar_cambio_tipo(conn, objetivo.id, fila, datos.tipo_agencia)
        return datos

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        version = repository.version_agencia(conn, objetivo.id)
        if version is None:
            raise problema(409, "SOLICITUD_DESACTUALIZADA", "La agencia ya no existe.")
        return version

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        fila = self._leer(conn, objetivo)
        if contenido.get("estado") == "R":
            datos_r, cuentas, creditos = self._reasignacion(
                conn, objetivo, contenido, fila, bloquear=True
            )
            if (cuentas, creditos) != (datos_r.total_cuentas, datos_r.total_creditos):
                raise problema(
                    409,
                    "SOLICITUD_DESACTUALIZADA",
                    "Cambiaron las cuentas o los créditos de la oficina.",
                )
            traspaso.ejecutar(
                conn,
                objetivo.id,
                datos_r.id_agencia_destino,
                actor=datos_r.actor,
                id_solicitud=id_solicitud,
            )
            return
        if contenido.get("estado") == "T":
            tipo = self._cambio_tipo(conn, objetivo, contenido, fila)
            repository.actualizar_agencia(
                conn, objetivo.id, {"tipo_agencia": tipo.tipo_agencia}
            )
            return
        datos, anterior, destino = self._cambio(conn, objetivo, contenido, fila)
        if isinstance(datos, PropuestaCierreAgencia):
            aplicado = repository.cerrar_agencia(
                conn, objetivo.id, anterior, datos.model_dump()
            )
        else:
            aplicado = repository.actualizar_estado(
                conn, objetivo.id, anterior, destino
            )
            if aplicado and isinstance(datos, PropuestaBajaAgencia):
                repository.registrar_aviso_suspension(
                    conn, objetivo.id, datos.model_dump()
                )
        if not aplicado:
            raise problema(
                409, "SOLICITUD_DESACTUALIZADA", "La agencia cambio de estado."
            )


class MatrizActividades:
    """La matriz decide qué se puede operar en cada oficina: la aprueban dos personas."""

    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        datos = _validar(PropuestaMatriz, contenido)
        _exigir_autorizadas(conn, datos)
        antes = actividades.listar(conn, objetivo.id)
        # Las transacciones y productos se comprueban al pedirlo, sin guardar nada
        punto = conn.begin_nested()
        try:
            actividades.reemplazar(
                conn,
                objetivo.id,
                [a.model_dump() for a in datos.actividades],
                datos.actor,
            )
        except IntegrityError:
            raise problema(
                422, "ACTIVIDAD_INVALIDA", "Alguna transacción o producto no existe."
            ) from None
        finally:
            punto.rollback()
        cambio = datos.model_dump(mode="json", by_alias=True)
        return Plan(
            cambio,
            {"tipoAgencia": objetivo.id, "actividades": antes},
            {"tipoAgencia": objetivo.id, "actividades": cambio["actividades"]},
            self.version(conn, objetivo),
        )

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        filas = actividades.listar(conn, objetivo.id)
        return hashlib.sha256(json.dumps(filas).encode()).hexdigest()[:32]

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        datos = _validar(PropuestaMatriz, contenido)
        _exigir_autorizadas(conn, datos)
        actividades.reemplazar(
            conn,
            objetivo.id,
            [a.model_dump() for a in datos.actividades],
            datos.actor,
        )


def _exigir_autorizadas(conn: Connection, datos: PropuestaMatriz) -> None:
    """La matriz no habilita lo que la cooperativa no tiene autorizado."""
    for actividad in datos.actividades:
        if actividad.permitida:
            autorizaciones.exigir(conn, actividad.codigo_transaccion)


class AutorizacionSegmento:
    """Autorizar o suspender una operación: la aprueban dos personas, sin desplegar."""

    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        datos = _validar(PropuestaAutorizacion, contenido)
        if datos.vigente_desde < hoy:
            raise problema(
                422,
                "VIGENCIA_PASADA",
                "La autorización no puede regir desde una fecha anterior a hoy.",
            )
        cambio = datos.model_dump(mode="json", by_alias=True)
        # La transacción se comprueba al pedirlo, sin guardar nada
        punto = conn.begin_nested()
        try:
            autorizaciones.registrar(conn, datos.model_dump(), datos.actor)
        except IntegrityError:
            raise problema(
                422, "ACTIVIDAD_INVALIDA", "La transacción no existe."
            ) from None
        finally:
            punto.rollback()
        # El aprobador ve lo que rige hoy frente a lo que se pide
        rige = autorizaciones.rige(
            conn, datos.segmento, datos.codigo_transaccion, datos.vigente_desde
        )
        antes = (
            AutorizacionRegistrada.model_validate(rige).model_dump(
                mode="json", by_alias=True
            )
            if rige
            else {}
        )
        return Plan(cambio, antes, cambio, self.version(conn, objetivo))

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        # Solo esta operación: aprobar otra no desactualiza la solicitud
        segmento_, codigo = objetivo.id.split("-", 1)
        filas = autorizaciones.listar(conn, int(segmento_), codigo)
        return hashlib.sha256(json.dumps(filas, default=str).encode()).hexdigest()[:32]

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        datos = _validar(PropuestaAutorizacion, contenido)
        # Aprobada días después: rige desde que se aprueba, nunca hacia atrás
        fila = datos.model_dump()
        fila["vigente_desde"] = max(datos.vigente_desde, hoy_contable())
        autorizaciones.registrar(conn, fila, datos.actor)


def _diferencias(conn: Connection, id_agencia: str) -> list[dict[str, str]]:
    return [
        {"codigoCuenta": d["codigo_cuenta"], "importe": str(d["importe"])}
        for d in traspaso.diferencias(conn, id_agencia)
    ]


def _exigir_aviso_suspension(datos: PropuestaBajaAgencia, hoy: date) -> None:
    """Suspender exige el mismo aviso que cerrar, salvo que lo disponga el control."""
    if datos.cierre_dispuesto_por_control:
        return
    aviso = datos.fecha_aviso_cierre
    if aviso is None or (hoy - aviso).days < DIAS_AVISO:
        raise problema(
            422,
            "AVISO_SUSPENSION_REQUERIDO",
            "El aviso a la Superintendencia y al público exige 5 días de anticipación.",
        )


def _validar[T: BaseModel](modelo: type[T], contenido: dict[str, Any]) -> T:
    try:
        return modelo.model_validate(contenido)
    except ValidationError:
        raise problema(
            422, "CONTENIDO_INVALIDO", "La solicitud no cumple el contrato."
        ) from None


def _exigir_fecha_cierre(fecha: date, fila: dict[str, Any], hoy: date) -> None:
    if fecha > hoy:
        raise problema(
            422,
            "FECHA_CIERRE_FUTURA",
            "Solicite el cierre en la fecha en que la oficina deja de atender.",
        )
    minima = max(
        hoy - timedelta(days=DIAS_REGISTRO_CIERRE), fila["FechaCreacion"].date()
    )
    if fecha < minima:
        raise problema(
            422,
            "FECHA_CIERRE_ANTIGUA",
            f"La fecha de cierre no puede ser anterior al {minima.isoformat()}.",
        )


class OperacionTerceros:
    """Cooperativa abierta o cerrada y autorización de terceros (COMF art. 445)."""

    def _actual(self, conn: Connection, objetivo: Objetivo) -> dict[str, Any]:
        entidad = repository.obtener_entidad(conn, bloquear=True)
        if entidad is None or str(entidad["id_entidad"]) != objetivo.id:
            raise problema(404, "ENTIDAD_NO_ENCONTRADA", "La entidad no existe.")
        return {
            "tipoCooperativa": entidad["tipo_cooperativa"],
            "referenciaAutorizacionTerceros": entidad[
                "referencia_autorizacion_terceros"
            ],
        }

    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        datos = _validar(PropuestaTerceros, contenido)
        cambio = datos.model_dump(mode="json", by_alias=True)
        antes = self._actual(conn, objetivo)
        despues = {campo: cambio[campo] for campo in antes}
        if despues == antes:
            raise problema(422, "SIN_CAMBIOS", "No hay ningún cambio que aprobar.")
        return Plan(
            cambio,
            antes,
            {**despues, "motivo": cambio["motivo"]},
            self.version(conn, objetivo),
        )

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        actual = json.dumps(self._actual(conn, objetivo), sort_keys=True)
        return hashlib.sha256(actual.encode()).hexdigest()[:32]

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        datos = _validar(PropuestaTerceros, contenido)
        repository.actualizar_entidad(
            conn,
            {
                "tipo_cooperativa": datos.tipo_cooperativa,
                "referencia_autorizacion_terceros": (
                    datos.referencia_autorizacion_terceros
                ),
            },
            datos.actor,
        )


def _evento(cambio: dict[str, Any]) -> str:
    if cambio.get("estado") in ("R", "T"):
        return "ORG_AGENCIA_EDITADA"
    return "ORG_AGENCIA_ESTADO"


OPERACION_MATRIZ = Operacion(
    CODIGO_BAJA,
    TIPO_MATRIZ,
    "cooperativa",
    frozenset({"ADMIN"}),
    "agencias:aprobar",
    MatrizActividades(),
    tabla_auditada="Organizacion.ActividadOficina",
    evento_ejecucion="ORG_AGENCIA_EDITADA",
    solicitud_directa=False,
)


OPERACION_AUTORIZACION = Operacion(
    CODIGO_BAJA,
    TIPO_AUTORIZACION,
    "cooperativa",
    frozenset({"ADMIN"}),
    "agencias:aprobar",
    AutorizacionSegmento(),
    tabla_auditada="Organizacion.AutorizacionOperacion",
    evento_ejecucion="ORG_AGENCIA_EDITADA",
    solicitud_directa=False,
)


OPERACION_TERCEROS = Operacion(
    CODIGO_BAJA,
    TIPO_TERCEROS,
    "cooperativa",
    frozenset({"ADMIN"}),
    "agencias:aprobar",
    OperacionTerceros(),
    tabla_auditada="Organizacion.Entidad",
    evento_ejecucion="EDITAR_ENTIDAD",
    solicitud_directa=False,
)


OPERACION_BAJA = Operacion(
    CODIGO_BAJA,
    TIPO_OBJETIVO,
    "cooperativa",
    frozenset({"ADMIN"}),
    "agencias:aprobar",
    BajaAgencia(),
    tabla_auditada=service.TABLA,
    evento_ejecucion=_evento,
    solicitud_directa=False,
)
