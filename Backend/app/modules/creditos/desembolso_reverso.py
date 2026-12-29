"""Efectos del crédito para un reverso autorizado por el módulo de Aprobaciones."""

from dataclasses import replace
from datetime import date
from decimal import Decimal
from secrets import token_hex

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.security.auth import Usuario
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.contabilidad.asientos import reversar_asientos_transaccion
from app.modules.creditos.desembolso import liberar_deposito_garantia
from app.modules.creditos.desembolso_sis import TIPO
from app.modules.transacciones import nucleo, repository, service, sistema
from app.modules.transacciones.dependencias import DatosAsiento, Numeracion
from app.modules.transacciones.numeracion import (
    bloquear_numeracion,
    numerar_transaccion,
)


class ReversoCredito:
    tipo = TIPO

    def __init__(self) -> None:
        self._credito: int | None = None
        self._solicitud: int | None = None

    def preparar(self, conn: Connection, original: nucleo.Fila, actor: int) -> None:
        fila = (
            conn.execute(
                text("""
                SELECT c.IdCredito,c.IdSolicitud,c.Estado,c.CapitalPendiente,c.MontoOriginal
                FROM Credito.CreditoDesembolso d WITH (UPDLOCK,HOLDLOCK)
                JOIN Credito.Credito c WITH (UPDLOCK,HOLDLOCK) ON c.IdCredito=d.IdCredito
                WHERE d.IdTransaccionDesembolso=:id AND d.Estado='DESEMBOLSADO'
            """),
                {"id": original["IdTransaccion"]},
            )
            .mappings()
            .one_or_none()
        )
        if (
            fila is None
            or fila["Estado"] != "Vigente"
            or fila["CapitalPendiente"] != fila["MontoOriginal"]
        ):
            raise problema(
                409, "CREDITO_NO_REVERSABLE", "El crédito ya tiene actividad posterior."
            )
        if original["IdFechaContable"] != nucleo.fijar_fecha_contable(
            conn, nucleo.reloj(conn)
        ):
            raise problema(
                409,
                "REVERSO_FUERA_DEL_DIA",
                "El desembolso solo se reversa en su día contable.",
            )
        if conn.execute(
            text("""
                SELECT 1 FROM Credito.CreditoCuota WITH (UPDLOCK,HOLDLOCK)
                WHERE IdCredito=:id AND
                    (Estado<>'PENDIENTE' OR CapitalAbonado+InteresPagado+SegurosPagados+ImpuestosPagados<>0)
            """),
            {"id": fila["IdCredito"]},
        ).first():
            raise problema(
                409, "CREDITO_NO_REVERSABLE", "El crédito tiene cuotas modificadas."
            )
        self._credito, self._solicitud = fila["IdCredito"], fila["IdSolicitud"]
        liberar_deposito_garantia(conn, int(fila["IdCredito"]), actor)

    def completar(
        self, conn: Connection, original: nucleo.Fila, reverso: int, actor: int
    ) -> None:
        if self._credito is None or self._solicitud is None:
            raise RuntimeError("El reverso requiere credenciales y crédito validados.")
        conn.execute(
            text("""
                SET NOCOUNT ON;
                UPDATE Credito.CreditoDesembolso SET Estado='REVERSADO'
                WHERE IdTransaccionDesembolso=:original AND Estado='DESEMBOLSADO';
                IF @@ROWCOUNT<>1 THROW 57684, 'El desembolso activo no existe.', 1;
                UPDATE Credito.CreditoCuota SET Estado='CANCELADA'
                WHERE IdCredito=:credito AND ReemplazadaDesde IS NULL;
                UPDATE Credito.CreditoPlanAmortizacion SET EsVigente=0 WHERE IdSolicitud=:solicitud AND EsVigente=1;
                UPDATE Credito.CreditoResumen SET EsVigente=0 WHERE IdSolicitud=:solicitud AND EsVigente=1;
                UPDATE Credito.Credito SET Estado='Anulado',CapitalPendiente=:saldo
                WHERE IdCredito=:credito;
                UPDATE Credito.CreditoGarante SET Estado='Liberado'
                WHERE IdSolicitud=:solicitud AND Estado='Activo';
                DECLARE @garantes int = @@ROWCOUNT;
                INSERT Credito.CreditoEvento(IdCredito,TipoEvento,Detalle,UsuarioID)
                VALUES(:credito,'Reverso',
                    CONCAT('Transacción ',:reverso,'; garantes liberados: ',@garantes),:actor);
                SELECT 1;
            """),
            {
                "original": original["IdTransaccion"],
                "reverso": reverso,
                "credito": self._credito,
                "solicitud": self._solicitud,
                "actor": actor,
                "saldo": Decimal(0),
            },
        ).scalar_one()


CODIGO = "CRE-REVERSO"
PERMISO = "cre-desembolsar:reversar"


def _original(conn: Connection, objetivo: Objetivo) -> nucleo.Fila:
    fila = (
        conn.execute(
            text("""
            SELECT d.IdTransaccionDesembolso AS IdTransaccion,d.Estado,
                   t.IdFechaContable,t.IdCanal,t.CreadoPor
            FROM Credito.CreditoDesembolso d WITH(HOLDLOCK)
            JOIN Transacciones.Transaccion t WITH(HOLDLOCK)
              ON t.IdTransaccion=d.IdTransaccionDesembolso
            WHERE d.IdSolicitud=:id AND d.IdAgencia=:agencia AND d.IdCredito IS NOT NULL
              AND d.Estado='DESEMBOLSADO'
        """),
            {"id": int(objetivo.id), "agencia": objetivo.agencia},
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise problema(404, "DESEMBOLSO_NO_ENCONTRADO", "No hay un desembolso activo.")
    return dict(fila)


class RevisionReverso:
    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        return str(_original(conn, objetivo)["IdTransaccion"])

    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict, hoy: date
    ) -> Plan:
        fila = _original(conn, objetivo)
        if fila["IdFechaContable"] != nucleo.fecha_contable(conn, nucleo.reloj(conn)):
            raise problema(
                409,
                "REVERSO_FUERA_DEL_DIA",
                "El desembolso solo se reversa en su día contable.",
            )
        return Plan(
            {},
            {"estado": "DESEMBOLSADO"},
            {"estado": "REVERSADO"},
            str(fila["IdTransaccion"]),
        )

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict,
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        raise RuntimeError("Se necesita la identidad del aprobador del reverso.")


class DependenciasReverso(sistema.DependenciasSistema):
    def __init__(self, canal: int, actor: int) -> None:
        super().__init__(canal, "ECU", TIPO)
        self.actor = actor

    def numerar(
        self, conn: Connection, tipo_transaccion: str, tipo_operacion: str
    ) -> Numeracion:
        self.cargar(conn)
        if not bloquear_numeracion(conn):
            raise problema(
                503, "NUMERACION_NO_DISPONIBLE", "No se pudo numerar el reverso."
            )
        numeracion = numerar_transaccion(
            conn, nucleo.reloj(conn), self.prefijo, self.procesamiento
        )
        return replace(numeracion, registro_unico=token_hex(6).upper())

    def revertir_comisiones(
        self, conn: Connection, id_original: int, id_reverso: int
    ) -> None:
        if repository.comision_de(conn, id_original):
            raise problema(
                409,
                "REVERSO_COMISION_INCOMPATIBLE",
                "El desembolso tiene una comisión inesperada.",
            )

    def contabilizar(self, conn: Connection, datos: DatosAsiento) -> int:
        if datos.id_transaccion_original is None:
            raise RuntimeError("Falta la transacción original del reverso.")
        revertidos = reversar_asientos_transaccion(
            conn,
            datos.id_transaccion_original,
            datos.id_transaccion,
            "Reverso autorizado de desembolso",
            actor=self.actor,
        )
        return revertidos[0]


def aplicar_reverso(conn: Connection, objetivo: Objetivo, actor: int) -> None:
    original = _original(conn, objetivo)
    usuario = Usuario(
        f"aprobador:{actor}",
        "",
        None,
        "Aprobador de reverso",
        "",
        ("SUPERVISOR",),
        (),
        id_agencia=objetivo.agencia,
        id_interno=actor,
    )
    service.reversar(
        conn,
        usuario,
        actor,
        original["IdTransaccion"],
        "Reverso autorizado de desembolso",
        "",
        DependenciasReverso(original["IdCanal"], actor),
        origen_aprobado=ReversoCredito(),
    )


OPERACION = Operacion(
    CODIGO,
    "DesembolsoCredito",
    "cooperativa",
    frozenset({"SUPERVISOR"}),
    PERMISO,
    RevisionReverso(),
    tabla_auditada="Credito.CreditoDesembolso",
    aplicar_con_aprobador=aplicar_reverso,
    permiso_ejecucion="cre-desembolsar",
)
