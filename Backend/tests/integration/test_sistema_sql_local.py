"""E7-01: operaciones de procesos internos por el canal SIS, contra SQL Server local.

Configuración ficticia solo del laboratorio: el tipo `Deposito` se permite en SIS con la
plantilla CAJA_DEPOSITO para ejercitar el mecanismo; cada proceso real (E6/E9) define su
propio tipo, plantilla y prefijo en el catálogo.
"""

import os
from decimal import Decimal
from typing import cast
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.modules.transacciones import sistema
from tests.integration.test_persona_ventanilla_sql_local import motor, nueva_cuenta

pytestmark = pytest.mark.skipif(
    os.getenv("E7_CAJ09_EXPORTACION_SQL") != "1",
    reason="Requiere la exportación institucional restaurada y la semilla CAJ-09.",
)

CONTEO = text("""
    SELECT (SELECT COUNT(*) FROM Transacciones.Transaccion),
           (SELECT COUNT(*) FROM Cuentas.MovimientoTransaccion),
           (SELECT COUNT(*) FROM Caja.MovimientosCaja),
           (SELECT COUNT(*) FROM Contabilidad.AsientoContable),
           (SELECT COUNT(*) FROM Auditoria.EventoPendiente)
""")


def test_operacion_interna_sis_sql() -> None:
    engine = motor()
    limite = None
    try:
        with engine.begin() as conn:
            assert conn.scalar(
                text("SELECT CONVERT(int,SERVERPROPERTY('EngineEdition'))")
            ) not in (5, 8), "Solo SQL Server local"
            if not conn.scalar(
                text("""
                SELECT CHARINDEX(N'E7401_AUTORIZADOR_CAPAS',
                    OBJECT_DEFINITION(OBJECT_ID('Transacciones.usp_AutorizarOperacion')))
                """)
            ):
                pytest.skip("Falta 202612021400 en el laboratorio.")
            sis = conn.scalar(
                text("SELECT IdCanal FROM Canal.Canal WHERE CodigoCanal='SIS'")
            )
            conn.execute(
                text("""
                IF NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccionCanal
                               WHERE CodigoTipo='Deposito' AND IdCanal=:sis)
                    INSERT Transacciones.TipoTransaccionCanal
                        (CodigoTipo,IdCanal,Permitido,CodigoProcesamiento,
                         CodigoTipoAsiento,CodigoMovimientoCaja,PrefijoComprobante)
                    VALUES ('Deposito',:sis,1,'210000','CAJA_DEPOSITO',NULL,'SIS');
                """),
                {"sis": sis},
            )
            # Un límite institucional de 1,00 no aplica a SIS (sin cupos).
            limite = conn.scalar(
                text("""
                INSERT Parametros.LimiteOperacion
                    (CodigoTipoTransaccion,IdCanal,MontoMaximoOperacion,VigenciaDesde)
                OUTPUT inserted.IdLimiteOperacion
                VALUES ('Deposito',:sis,1,'20200101')
                """),
                {"sis": sis},
            )
            cuenta = nueva_cuenta(conn, "Activa")
            antes = tuple(conn.execute(CONTEO).one())

        def operar(clave: str, monto: str, tipo: str = "Deposito"):
            with engine.connect() as conn:
                return sistema.ejecutar_interna(
                    conn,
                    proceso="E7LAB",
                    clave=clave,
                    tipo=tipo,
                    id_cuenta=cuenta,
                    monto=Decimal(monto),
                    id_canal_sis=int(sis),
                    codigo_pais="ECU",
                    id_usuario_sistema=7,
                )

        clave = f"E7LAB:{uuid4().hex}"
        resultado, repeticion = operar(clave, "15.00")
        assert not repeticion and resultado.estado == "Completada"
        assert resultado.numero_comprobante.startswith("SIS-")
        with engine.connect() as conn:
            despues = tuple(conn.execute(CONTEO).one())
            # Transacción, movimiento de cuenta, asiento y dos eventos de auditoría (la
            # operación y su asiento, E4-01 #642); sin efectivo de caja.
            assert despues == (
                antes[0] + 1,
                antes[1] + 1,
                antes[2],
                antes[3] + 1,
                antes[4] + 2,
            )
            fila = conn.execute(
                text("""
                SELECT IdCanal, IdJornadaCaja, ClaveIdempotencia, Estado
                FROM Transacciones.Transaccion WHERE IdTransaccion=:id
                """),
                {"id": resultado.id_transaccion},
            ).one()
            assert tuple(fila) == (sis, None, clave, "Completada")
            asientos = (
                conn.execute(
                    text("""
                SELECT IdAsientoContable FROM Contabilidad.AsientoContable
                WHERE IdTransaccion=:id
                """),
                    {"id": resultado.id_transaccion},
                )
                .scalars()
                .all()
            )
            assert len(asientos) == 1
            # Los dos eventos nuevos son exactamente estos y apuntan a la operación.
            eventos = {
                e.CodigoEvento: e
                for e in conn.execute(
                    text("""
                SELECT CodigoEvento,
                       JSON_VALUE(Contenido,'$.tipoObjetivo') AS tipo,
                       JSON_VALUE(Contenido,'$.idObjetivo') AS objetivo,
                       JSON_VALUE(Contenido,'$.cambios.idTransaccion') AS transaccion
                FROM Auditoria.EventoPendiente
                WHERE (JSON_VALUE(Contenido,'$.tipoObjetivo')='Transacciones.Transaccion'
                       AND JSON_VALUE(Contenido,'$.idObjetivo')=:transaccion)
                   OR (JSON_VALUE(Contenido,'$.tipoObjetivo')='Contabilidad.AsientoContable'
                       AND JSON_VALUE(Contenido,'$.idObjetivo')=:asiento)
                """),
                    {
                        "transaccion": str(resultado.id_transaccion),
                        "asiento": str(asientos[0]),
                    },
                )
            }
            assert sorted(eventos) == ["CON_ASIENTO_AUTOMATICO", "TRX_OPERACION"]
            operacion = eventos["TRX_OPERACION"]
            assert (operacion.tipo, operacion.objetivo) == (
                "Transacciones.Transaccion",
                str(resultado.id_transaccion),
            )
            contable = eventos["CON_ASIENTO_AUTOMATICO"]
            assert (contable.tipo, contable.objetivo, contable.transaccion) == (
                "Contabilidad.AsientoContable",
                str(asientos[0]),
                str(resultado.id_transaccion),
            )

        repetido, es_repeticion = operar(clave, "15.00")
        assert es_repeticion and repetido == resultado
        with pytest.raises(HTTPException) as error:
            operar(clave, "16.00")
        assert cast(dict, error.value.detail)["code"] == "REGISTRO_UNICO_REUTILIZADO"
        with engine.connect() as conn:
            assert tuple(conn.execute(CONTEO).one()) == despues

        # Tipo no permitido en SIS: rechazo registrado en su propio commit, sin movimientos.
        otra = f"E7LAB:{uuid4().hex}"
        with pytest.raises(HTTPException) as error:
            operar(otra, "5.00", tipo="Retiro")
        assert error.value.status_code == 503  # sin catálogo SIS para Retiro
        with engine.connect() as conn:
            assert tuple(conn.execute(CONTEO).one()) == despues
    finally:
        with engine.begin() as conn:
            if limite is not None:
                conn.execute(
                    text(
                        "DELETE Parametros.LimiteOperacion WHERE IdLimiteOperacion=:id"
                    ),
                    {"id": limite},
                )
        engine.dispose()
