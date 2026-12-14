"""E7-14 sobre dos copias desechables. Catálogos y auxiliares exclusivamente de QA."""

import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, time
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.modules.aprobaciones import identidad
from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.registro import Registro
from app.modules.aprobaciones.servicio import Servicio, causa
from app.modules.contabilidad import repository as conta
from app.modules.interbancarias import finanzas, ordenes
from app.modules.interbancarias.aprobaciones import OPERACIONES
from app.modules.interbancarias.contratos import AltaOrden
from app.modules.interbancarias.recuperacion import Recuperador
from app.modules.transacciones import nucleo
from tests.copias_sql import motor
from tests.integration.test_e7_interbancarias_infra_sql_local import (
    AGENCIA,
    AUTOR,
    BANDERAS,
    CORRELACION,
    INFRA,
    ORG,
    OTORGA,
    _bases,
    _migrar,
)

pytestmark = pytest.mark.skipif(
    os.getenv("E7_TIB_SQL_LOCAL") != "1", reason="SQL Server local desechable"
)
CREA = replace(
    AUTOR,
    permisos=frozenset(
        {ordenes.CREAR, ordenes.APROBAR_MONETARIA, ordenes.APROBAR_ORDEN}
    ),
)
DECIDE = replace(
    OTORGA, permisos=frozenset({ordenes.APROBAR_MONETARIA, ordenes.APROBAR_ORDEN})
)
CTX = ContextoAuditoria()


@pytest.fixture(scope="module")
def laboratorio():
    with _laboratorio() as entorno:
        yield entorno


@contextmanager
def _laboratorio(*, envio=False):
    with _bases() as (coop, seg):
        for base, script in (
            (coop, INFRA),
            (seg, CORRELACION),
            (coop, BANDERAS),
            (coop, "cooperativa/202612121530_interbancarias_intencion"),
            (seg, "seguridad/202612121540_interbancarias_aprobaciones"),
        ):
            _migrar(base, script)
        if envio:
            for base, script in (
                (coop, "cooperativa/202612121550_interbancarias_envio"),
                (seg, "seguridad/202612121560_interbancarias_tareas"),
            ):
                for accion in ("up", "down", "up", "up"):
                    _migrar(base, script, accion)
        seguridad, cooperativa = motor(seg), motor(coop)
        registro = Registro()
        for operacion in OPERACIONES:
            registro.agregar(operacion)
        actores = {a.sujeto: a for a in (CREA, DECIDE)}

        def vigente(sujeto, org):
            assert org == ORG
            return actores[sujeto]

        try:
            with cooperativa.begin() as conn:
                fecha = conn.scalar(
                    text("""
                    SELECT MAX(f.Fecha) FROM Contabilidad.FechaContable f
                    JOIN Contabilidad.PeriodoContable p ON p.Anio=YEAR(f.Fecha) AND p.Mes=MONTH(f.Fecha) AND p.Estado='ABIERTO'
                    WHERE f.EsDiaContable=1 AND f.Fecha>='20260101' AND NOT EXISTS (
                        SELECT 1 FROM Contabilidad.CierreDiario c WHERE c.IdFechaContable=f.IdFechaContable)
                """)
                )
                assert fecha is not None
                fijo = conta.insertar_cuenta(
                    conn,
                    {
                        "codigo": "29999896",
                        "nombre": "QA TIB",
                        "naturaleza": "ACREEDORA",
                        "id_superior": None,
                        "imputable": 1,
                        "valuacion": 0,
                    },
                )
                conn.execute(
                    text("""
                    INSERT Catalogo.InstitucionFinanciera(Codigo,Nombre) VALUES('QATIB',N'Institución de prueba');
                    INSERT Catalogo.TipoDocumentoIdentidad
                        (Codigo,Nombre,Algoritmo,PatronCaracteres,LongitudMinima,LongitudMaxima,AplicaNatural,
                         AplicaJuridico,RequierePais,RequiereVencimiento,PermitePrincipal,AccionAlVencer)
                    VALUES ('QATIB',N'Documento de prueba','NINGUNO','ALFANUMERICO',5,20,1,0,0,0,0,'Avisar');
                    INSERT Canal.Canal(CodigoCanal,NombreCanal,Descripcion,RequiereTarjeta,RequierePin,RequiereTerminal,RequiereJornadaCaja,Estado)
                        VALUES('TIBQA','QA TIB','QA',0,0,0,0,'A');
                    DECLARE @Canal int=SCOPE_IDENTITY();
                    INSERT Transacciones.TipoTransaccion(CodigoTipo,Nombre,Naturaleza,AfectaSaldo,Estado)
                        VALUES ('QA_TIB_D','QA TIB débito','D',1,'A'),('QA_TIB_C','QA TIB crédito','C',1,'A');
                    INSERT Contabilidad.TiposAsiento(Codigo,Nombre,Descripcion,EsManual,Estado)
                        VALUES('QA_TIB_AS','QA TIB','Ensayo local',0,'A');
                    DECLARE @Tipo int=SCOPE_IDENTITY();
                    INSERT Contabilidad.ConceptoContable(CodigoConcepto,ConceptoDetalle,Estado)
                        VALUES('QA_TIB_CO','QA interbancario','Activo');
                    DECLARE @Concepto int=SCOPE_IDENTITY();
                    INSERT Contabilidad.PlantillaAsiento
                        (CodigoPlantilla,IdConceptoContable,Origen,IdTipoAsiento,Nombre,Estado,Version,VigenciaDesde)
                    VALUES ('QA_TIB_ALTA',@Concepto,'TRANSACCIONES',@Tipo,'QA alta',1,1,'20200101');
                    DECLARE @Alta int=SCOPE_IDENTITY();
                    INSERT Contabilidad.PlantillaAsiento
                        (CodigoPlantilla,IdConceptoContable,Origen,IdTipoAsiento,Nombre,Estado,Version,VigenciaDesde)
                    VALUES ('QA_TIB_ABONO',@Concepto,'TRANSACCIONES',@Tipo,'QA reintegro',1,1,'20200101');
                    DECLARE @Abono int=SCOPE_IDENTITY();
                    INSERT Contabilidad.PlantillaAsientoDetalle
                        (IdPlantillaAsiento,Orden,TipoMovimiento,ComponenteImporte,OrigenCuenta,CodigoRol,IdCuentaContable)
                    VALUES (@Alta,1,'DEBITO','PRINCIPAL','PRODUCTO','CAPITAL',NULL),
                           (@Alta,2,'CREDITO','PRINCIPAL','FIJA',NULL,:fijo),
                           (@Abono,1,'CREDITO','PRINCIPAL','PRODUCTO','CAPITAL',NULL),
                           (@Abono,2,'DEBITO','PRINCIPAL','FIJA',NULL,:fijo);
                    INSERT Transacciones.TipoTransaccionCanal
                      (CodigoTipo,IdCanal,Permitido,CodigoProcesamiento,CodigoTipoAsiento,PrefijoComprobante)
                    VALUES ('QA_TIB_D',@Canal,1,'410001','QA_TIB_AS','TIB'),
                           ('QA_TIB_C',@Canal,1,'410002','QA_TIB_AS','TIB');
                    INSERT Transacciones.InterbancariaConfiguracion
                      (IdOrganizacion,IdAgencia,Hito,VigenciaDesde,CodigoTipo,CodigoCanal,CodigoPlantilla)
                    VALUES (:org,'001','I01','20200101','QA_TIB_D','TIBQA','QA_TIB_ALTA'),
                           (:org,'001','I02','20200101','QA_TIB_D','TIBQA','QA_TIB_ALTA'),
                           (:org,'001','I03','20200101','QA_TIB_C','TIBQA','QA_TIB_ABONO');
                    INSERT Parametros.LimiteOperacion
                      (CodigoTipoTransaccion,IdCanal,IdAgencia,MontoMaximoOperacion,MontoMaximoDiario,MontoRequiereAprobacion,VigenciaDesde)
                    VALUES ('QA_TIB_D',@Canal,'001',90,100,40,'20200101');
                    INSERT ProductosFinancieros.ProductoCanalCupo
                      (IdSubProducto,IdCanal,EstadoCupo,CupoDiarioMaximo,CupoMensualMaximo,MontoMaxTransaccion,MaxTransaccionesDia,VigenciaDesde)
                    SELECT IdSubProducto,@Canal,'A',500,500,100,50,'20200101' FROM Cuentas.Cuenta WHERE NumeroCuenta='E7LAB-CUENTA';
                    UPDATE v SET Valor='true'
                    FROM Parametros.ParametroValor v JOIN Parametros.Parametro p ON p.IdParametro=v.IdParametro
                    WHERE p.Clave='FUNCION_INTERBANCARIA_SALIDA';
                """),
                    {"fijo": fijo, "org": ORG},
                )
            yield (
                Servicio(seguridad, cooperativa, registro, vigente),
                datetime.combine(fecha, time(10)),
            )
        finally:
            seguridad.dispose()
            cooperativa.dispose()


@pytest.fixture
def caso(laboratorio, monkeypatch):
    servicio, instante = laboratorio
    monkeypatch.setattr(nucleo, "reloj", lambda _: instante)
    monkeypatch.setattr(identidad, "vigente", servicio.identidad_vigente)
    with servicio.cooperativa.begin() as conn:
        # Cuenta ficticia con el subproducto ya configurado en la copia desechable.
        cuenta = conn.execute(
            text("""
            INSERT Cuentas.Cuenta (NumeroCuenta,IdCliente,IdAgencia,IdProducto,IdSubProducto,Estado,CreadoPor,Saldo)
            OUTPUT INSERTED.IdCuenta
            SELECT :numero,IdCliente,IdAgencia,IdProducto,IdSubProducto,'Activa',CreadoPor,100
            FROM Cuentas.Cuenta WHERE NumeroCuenta='E7LAB-CUENTA'
        """),
            {"numero": uuid4().hex[:15]},
        ).scalar_one()
        institucion = conn.scalar(
            text(
                "SELECT IdInstitucion FROM Catalogo.InstitucionFinanciera WHERE Codigo='QATIB'"
            )
        )
    return servicio, AltaOrden.model_validate(
        {
            "idCuentaOrigen": cuenta,
            "idInstitucion": institucion,
            "cuentaDestino": "00012345",
            "tipoCuentaDestino": "AHORRO",
            "documentoBeneficiario": {
                "numero": "A1234",
                "tipoDocumento": "QATIB",
            },
            "nombreBeneficiario": "Ensayo",
            "concepto": "Prueba local",
            "monto": "40.00",
        }
    )


def _alta(servicio, datos, clave=None):
    with servicio.cooperativa.begin() as conn:
        return ordenes.alta(conn, CREA, AGENCIA, clave or uuid4().hex, datos)


def _saldo(servicio, datos):
    with servicio.cooperativa.connect() as conn:
        return conn.scalar(
            text("SELECT Saldo FROM Cuentas.Cuenta WHERE IdCuenta=:id"),
            {"id": datos.id_cuenta_origen},
        )


def _ciclo(servicio):
    worker = Recuperador(servicio, reintegrar=ordenes.reintegrar)
    for _ in range(40):
        if not worker.procesar_uno(ORG):
            return
    pytest.fail("La cola no se estabilizó")


def _acelerar(servicio):
    with servicio.cooperativa.begin() as conn:
        conn.execute(
            text("""
            UPDATE Transacciones.InterbancariaTrabajo SET ProximaUtc=DATEADD(second,-1,SYSUTCDATETIME())
            WHERE IdOrganizacion=:org AND Estado='Pendiente'
        """),
            {"org": ORG},
        )


def _solicitud(servicio, obj):
    with servicio.seguridad.connect() as conn:
        return conn.scalar(
            text("""
            SELECT IdSolicitud FROM Seguridad.SolicitudAprobacion
            WHERE IdOrganizacion=:org AND IdObjetivo=:obj AND CodigoTransaccion=:codigo
        """),
            {
                "org": ORG,
                "obj": str(obj.id_orden or obj.id_intencion),
                "codigo": ordenes.ORDEN if obj.id_orden else ordenes.MONETARIA,
            },
        )


def test_umbral_duro_monetaria_replay_y_envio_separado(caso):
    servicio, datos = caso
    with pytest.raises(HTTPException) as error:
        _alta(servicio, datos.model_copy(update={"monto": Decimal(91)}))
    assert causa(error.value)[0] == "LIMITE_EXCEDIDO"
    assert _saldo(servicio, datos) == 100
    clave = uuid4().hex
    resultado = _alta(servicio, datos, clave)
    assert resultado.estado == "AutorizacionMonetaria" and resultado.id_orden is None
    assert _saldo(servicio, datos) == 100
    _ciclo(servicio)
    id_ = _solicitud(servicio, resultado)
    with pytest.raises(HTTPException) as error:
        servicio.aprobar(CREA, id_, None, CTX)
    assert causa(error.value)[0] == "APROBADOR_ES_SOLICITANTE"
    servicio.aprobar(DECIDE, id_, None, CTX)
    orden = _alta(servicio, datos, clave)
    assert orden.id_orden is not None and _saldo(servicio, datos) == 60
    assert _alta(servicio, datos, clave).id_orden == orden.id_orden
    with pytest.raises(HTTPException):
        _alta(servicio, datos.model_copy(update={"concepto": "otro"}), clave)
    _ciclo(servicio)
    envio = _solicitud(servicio, orden)
    assert envio is not None and envio != id_
    with pytest.raises(HTTPException) as error:
        servicio.aprobar(CREA, envio, None, CTX)
    assert causa(error.value)[0] == "APROBADOR_ES_SOLICITANTE"
    servicio.aprobar(DECIDE, envio, None, CTX)
    with servicio.cooperativa.connect() as conn:
        assert ordenes.detalle(conn, CREA, AGENCIA, orden.id_orden).estado == "Aprobada"
        assert (
            conn.scalar(
                text(
                    "SELECT COUNT(*) FROM Transacciones.InterbancariaEfecto WHERE IdOrden=:id"
                ),
                {"id": orden.id_orden},
            )
            == 1
        )
    assert _saldo(servicio, datos) == 60


def test_revalida_saldo_y_cierre_en_intencion(caso):
    servicio, datos = caso
    resultado = _alta(servicio, datos)
    _ciclo(servicio)
    id_ = _solicitud(servicio, resultado)
    with servicio.cooperativa.begin() as conn:
        conn.execute(
            text("UPDATE Cuentas.Cuenta SET Saldo=20 WHERE IdCuenta=:id"),
            {"id": datos.id_cuenta_origen},
        )
    with pytest.raises(HTTPException) as error:
        servicio.aprobar(DECIDE, id_, None, CTX)
    assert causa(error.value)[0] == "FONDOS_INSUFICIENTES"
    assert _saldo(servicio, datos) == 20


def test_concurrencia_y_cancelacion_con_reintegro(caso):
    servicio, datos = caso
    clave = uuid4().hex
    menor = datos.model_copy(update={"monto": Decimal(20)})
    with ThreadPoolExecutor(2) as pool:
        ordenes_creadas = list(
            pool.map(lambda _: _alta(servicio, menor, clave), range(2))
        )
    id_ = ordenes_creadas[0].id_orden
    assert id_ == ordenes_creadas[1].id_orden and id_ is not None
    assert _saldo(servicio, datos) == 80

    def cancelar(_):
        with servicio.cooperativa.begin() as conn:
            return ordenes.cancelar(conn, CREA, AGENCIA, id_)

    with ThreadPoolExecutor(2) as pool:
        ids = list(pool.map(cancelar, range(2)))
    assert ids[0] == ids[1]
    _ciclo(servicio)
    assert _saldo(servicio, datos) == 100
    with servicio.cooperativa.connect() as conn:
        assert ordenes.detalle(conn, CREA, AGENCIA, id_).estado == "Cancelada"
        assert (
            conn.scalar(
                text("""
            SELECT COUNT(*) FROM Transacciones.InterbancariaEfecto WHERE IdOrden=:id AND Hito='I03'
        """),
                {"id": id_},
            )
            == 1
        )


def test_fallo_contable_revierte_debito_y_perdida_de_respuesta_recuperable(
    caso, monkeypatch
):
    servicio, datos = caso
    datos = datos.model_copy(update={"monto": Decimal(20)})
    clave = uuid4().hex

    def fallar(*args, **kwargs):
        raise SQLAlchemyError("falla inyectada antes del commit contable")

    with monkeypatch.context() as m:
        m.setattr(finanzas, "generar_asiento", fallar)
        with pytest.raises(SQLAlchemyError):
            _alta(servicio, datos, clave)
    assert _saldo(servicio, datos) == 100
    orden = _alta(servicio, datos, clave)
    original = servicio.solicitar

    def perder(*args, **kwargs):
        original(*args, **kwargs)
        raise SQLAlchemyError("respuesta perdida tras commit")

    with monkeypatch.context() as m:
        m.setattr(servicio, "solicitar", perder)
        _ciclo(servicio)
    id_ = _solicitud(servicio, orden)
    assert id_ is not None
    _acelerar(servicio)
    _ciclo(servicio)
    assert _solicitud(servicio, orden) == id_
    assert _saldo(servicio, datos) == 80


def test_rechazo_con_cuenta_cerrada_preserva_obligacion(caso):
    servicio, datos = caso
    orden = _alta(servicio, datos.model_copy(update={"monto": Decimal(20)}))
    assert orden.id_orden is not None
    _ciclo(servicio)
    solicitud = _solicitud(servicio, orden)
    with servicio.cooperativa.begin() as conn:
        conn.execute(
            text("""
                UPDATE Cuentas.Cuenta SET Estado='Cerrada',Saldo=0,SaldoRetenido=0,FechaCierre=SYSUTCDATETIME()
                WHERE IdCuenta=:id
            """),
            {"id": datos.id_cuenta_origen},
        )
    servicio.resolver(DECIDE, solicitud, "Rechazada", "Control", CTX)
    _acelerar(servicio)
    _ciclo(servicio)
    with servicio.cooperativa.connect() as conn:
        detalle = ordenes.detalle(conn, CREA, AGENCIA, orden.id_orden)
        assert detalle.estado == "Creada"
        assert detalle.estado_reintegro == "Revision"
        assert (
            conn.scalar(
                text(
                    "SELECT COUNT(*) FROM Transacciones.InterbancariaEfecto WHERE IdOrden=:id"
                ),
                {"id": orden.id_orden},
            )
            == 1
        )
    assert _saldo(servicio, datos) == 0


def test_cierre_entre_intencion_y_aprobacion(caso, laboratorio):
    servicio, datos = caso
    _, instante = laboratorio
    resultado = _alta(servicio, datos)
    _ciclo(servicio)
    solicitud = _solicitud(servicio, resultado)
    with servicio.cooperativa.begin() as conn:
        id_dia = nucleo.fecha_contable(conn, instante)
        conn.execute(
            text("""
            INSERT Contabilidad.CierreDiario(IdFechaContable,Estado,IniciadoPor)
            VALUES (:id,'EN_CIERRE',:actor)
        """),
            {"id": id_dia, "actor": CREA.id_interno},
        )
    try:
        with pytest.raises(HTTPException) as error:
            servicio.aprobar(DECIDE, solicitud, None, CTX)
        assert causa(error.value)[0] == "SOLICITUD_DESACTUALIZADA"
        assert _saldo(servicio, datos) == 100
    finally:
        with servicio.cooperativa.begin() as conn:
            conn.execute(
                text("DELETE Contabilidad.CierreDiario WHERE IdFechaContable=:id"),
                {"id": id_dia},
            )


def test_recupera_cierre_de_seguridad_despues_del_debito(caso, monkeypatch):
    servicio, datos = caso
    clave = uuid4().hex
    alta = _alta(servicio, datos, clave)
    _ciclo(servicio)
    solicitud = _solicitud(servicio, alta)

    def perder(*args, **kwargs):
        raise SQLAlchemyError("cierre de SeguridadDB no confirmado")

    with monkeypatch.context() as m:
        m.setattr(servicio, "_terminar", perder)
        with pytest.raises(HTTPException) as error:
            servicio.aprobar(DECIDE, solicitud, None, CTX)
        assert error.value.status_code == 503
    assert _saldo(servicio, datos) == 60
    orden = _alta(servicio, datos, clave)
    assert orden.id_orden is not None
    servicio.ejecutar(solicitud, ORG, None, CTX)
    assert _saldo(servicio, datos) == 60
    assert _alta(servicio, datos, clave).id_orden == orden.id_orden


def test_limite_nuevo_impide_ejecutar_autorizacion_anterior(caso):
    servicio, datos = caso
    alta = _alta(servicio, datos)
    _ciclo(servicio)
    solicitud = _solicitud(servicio, alta)
    with servicio.cooperativa.begin() as conn:
        conn.execute(
            text("""
            UPDATE Parametros.LimiteOperacion SET MontoMaximoOperacion=35,MontoRequiereAprobacion=30
            WHERE CodigoTipoTransaccion='QA_TIB_D'
        """)
        )
    try:
        with pytest.raises(HTTPException) as error:
            servicio.aprobar(DECIDE, solicitud, None, CTX)
        assert causa(error.value)[0] == "LIMITE_EXCEDIDO"
        assert _saldo(servicio, datos) == 100
    finally:
        with servicio.cooperativa.begin() as conn:
            conn.execute(
                text("""
                UPDATE Parametros.LimiteOperacion SET MontoMaximoOperacion=90,MontoRequiereAprobacion=40
                WHERE CodigoTipoTransaccion='QA_TIB_D'
            """)
            )
