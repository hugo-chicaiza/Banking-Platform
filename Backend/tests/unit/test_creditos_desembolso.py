from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import UUID

import pytest
from fastapi import HTTPException
from starlette.requests import Request
from starlette.responses import Response

from app.core.security.auth import Usuario
from app.modules.creditos import (
    desembolso,
    desembolso_reverso,
    desembolso_sis,
    firmas,
    solicitudes_api,
)
from app.modules.creditos.amortizacion import calcular_plan
from app.modules.creditos.desembolso import plan_final
from app.modules.creditos.schemas import Simulacion, SistemaAmortizacion
from app.modules.transacciones import sistema


@pytest.fixture
def aprobado() -> Simulacion:
    cuotas = calcular_plan(
        monto=Decimal(2500),
        plazo_meses=2,
        tasa_nominal_anual=Decimal(0),
        sistema=SistemaAmortizacion.FRANCES,
        primer_vencimiento=date(2027, 1, 7),
        seguros=[],
        impuestos=[{"tipo_calculo": "Porcentaje", "valor": Decimal("0.50")}],
    )
    return Simulacion(
        tasa_nominal_anual=Decimal(0),
        cuota_referencial=cuotas[0].valor,
        total_intereses=Decimal(0),
        total_seguros=Decimal(0),
        total_impuestos=Decimal("12.50"),
        costo_total=Decimal("2512.50"),
        plan=cuotas,
    )


def test_solca_retenido_se_excluye_de_las_cuotas_del_plan_final():
    principal = Decimal("2500.00")
    impuesto = Decimal("12.50")
    primer_pago = date(2027, 1, 31)
    cuotas = calcular_plan(
        monto=principal,
        plazo_meses=3,
        tasa_nominal_anual=Decimal("0.1"),
        sistema=SistemaAmortizacion.FRANCES,
        primer_vencimiento=date(2027, 1, 1),
        seguros=[],
        impuestos=[{"tipo_calculo": "Porcentaje", "valor": Decimal("0.50")}],
    )
    aprobado = Simulacion(
        tasa_nominal_anual=Decimal("0.1"),
        cuota_referencial=cuotas[0].valor,
        total_intereses=sum((c.interes for c in cuotas), Decimal(0)),
        total_seguros=Decimal(0),
        total_impuestos=impuesto,
        costo_total=sum((c.valor for c in cuotas), Decimal(0)),
        plan=cuotas,
    )

    resultado = plan_final(aprobado, principal, impuesto, primer_pago)
    assert principal - impuesto == Decimal("2487.50")
    assert resultado.plan[0].vencimiento == primer_pago
    assert resultado.plan[1].vencimiento == date(2027, 2, 28)
    assert sum(c.capital for c in resultado.plan) == principal
    assert all(c.total_impuestos == 0 for c in resultado.plan)
    assert resultado.costo_total == aprobado.costo_total - impuesto
    assert aprobado.total_impuestos == impuesto

    with pytest.raises(HTTPException) as error:
        plan_final(aprobado, principal, Decimal("13.00"), primer_pago)
    detalle: object = vars(error.value).get("detail")
    assert isinstance(detalle, dict)
    assert detalle["code"] == "PLAN_DESACTUALIZADO"


def test_cartera_multibanda_cuadra_neto_y_solca(monkeypatch):
    from app.modules.contabilidad import asientos
    from app.modules.creditos.desembolso import repartir_cartera

    imputable = {"Estado": True, "EsImputable": True, "CodigoCuenta": "140205"}
    monkeypatch.setattr(
        asientos.repository, "cuenta_para_plantilla", lambda *_: imputable
    )
    plantilla = [
        {
            "OrigenCuenta": "PRODUCTO",
            "CodigoRol": "CARTERA",
            "TipoMovimiento": "DEBITO",
            "ComponenteImporte": componente,
            "IdCuentaContable": None,
        }
        for componente in ("PRINCIPAL", "IMPUESTO")
    ] + [
        {
            **imputable,
            "TipoMovimiento": "CREDITO",
            "ComponenteImporte": componente,
            "IdCuentaContable": cuenta,
        }
        for componente, cuenta in (("PRINCIPAL", 3), ("IMPUESTO", 4))
    ]
    importes = {"PRINCIPAL": Decimal("2487.50"), "IMPUESTO": Decimal("12.50")}
    distribucion = repartir_cartera(
        {1: Decimal(1000), 2: Decimal(1500)}, Decimal("12.50")
    )
    lineas = asientos.resolver_lineas(
        plantilla, importes, conn=MagicMock(), distribuciones=distribucion
    )
    assert sum(l["monto"] for l in lineas if l["cuenta"] == 1) == 1000
    assert sum(l["monto"] for l in lineas if l["cuenta"] == 2) == 1500
    assert [l["monto"] for l in lineas if l["lado"] == "CREDITO"] == [
        Decimal("2487.50"),
        Decimal("12.50"),
    ]

    with pytest.raises(asientos.ErrorContable, match="no coincide"):
        asientos.resolver_lineas(
            plantilla,
            importes,
            conn=MagicMock(),
            distribuciones={
                ("PRODUCTO", "CARTERA", "PRINCIPAL"): {1: Decimal("2487.49")}
            },
        )


@pytest.mark.parametrize("aprobador_comite", [False, True])
def test_desembolso_revalida_segregacion_y_requisitos(monkeypatch, aprobador_comite):
    conn = MagicMock()
    respuesta = conn.execute.return_value
    fila = {
        "CreadoPor": 1,
        "AprobadoPor": 2,
        "IdCuentaDestino": 8,
        "IdCliente": 3,
        "EstadoCliente": "Activo",
    }
    respuesta.mappings.return_value.one_or_none.return_value = fila
    respuesta.scalar.return_value = aprobador_comite
    evaluar = MagicMock(return_value=[])
    monkeypatch.setattr(desembolso, "evaluar_requisitos", evaluar)
    fecha = date(2026, 12, 7)
    if aprobador_comite:
        with pytest.raises(HTTPException) as error:
            desembolso.validar_desembolso(conn, 4, "001", 9, fecha)
        assert error.value.status_code == 403
        evaluar.assert_not_called()
        return

    assert desembolso.validar_desembolso(conn, 4, "001", 9, fecha) == fila
    evaluar.return_value = [
        SimpleNamespace(codigo="SEGURO_ACEPTADO", estado="FALTANTE")
    ]
    fila["EstadoCliente"] = "Bloqueado"
    with pytest.raises(HTTPException) as error:
        desembolso.validar_desembolso(conn, 4, "001", 9, fecha)
    assert error.value.status_code == 409
    detalle: object = vars(error.value).get("detail")
    assert isinstance(detalle, dict)
    assert detalle["bloqueos"] == ["SEGURO_ACEPTADO", "CLIENTE_HABILITADO"]


def test_productor_sis_registra_credito_cuotas_y_pdf_con_importes_aprobados(
    monkeypatch, aprobado
):
    conn = MagicMock()
    instante = datetime(2026, 12, 7, 10)
    fecha = instante.date()
    orden = desembolso_sis.Orden(1, "001", 6, 7, 8, 1, aprobado, Decimal("12.50"), 90)
    resultado = sistema.ResultadoSistema(
        id_transaccion=33,
        numero_comprobante="SIS-33",
        tipo_transaccion=desembolso_sis.TIPO,
        estado="Completada",
        codigo_respuesta="00",
        monto=orden.neto,
        comision=Decimal(0),
    )
    respuestas = conn.execute.return_value
    respuestas.scalar_one_or_none.return_value = 1
    respuestas.scalar_one.side_effect = [8, 23, 2, 1]
    monkeypatch.setattr(desembolso_sis, "preparar_orden", lambda *_: orden)
    monkeypatch.setattr(desembolso, "cargar_plan_aprobado", lambda *_: aprobado)
    monkeypatch.setattr(
        desembolso,
        "validar_desembolso",
        lambda *_: {"IdCuentaDestino": 6, "VersionPlan": 1, "IdSubProducto": 7},
    )
    monkeypatch.setattr(
        desembolso.contabilidad_repo, "obtener_por_id", lambda *_: {"fecha": fecha}
    )
    monkeypatch.setattr(sistema.AdaptadorSistema, "resultado", lambda *_: resultado)
    guardar = MagicMock()
    monkeypatch.setattr(desembolso_sis.plan_versionado, "guardar_plan", guardar)
    monkeypatch.setattr(desembolso.general, "valor", lambda *_: 0)

    def aplicar(motor, tipo, canal, cuenta, monto, contexto):
        assert (tipo, canal, cuenta, monto) == (
            desembolso_sis.TIPO,
            9,
            6,
            Decimal("2487.50"),
        )
        contexto.peticion.fecha_hora = instante
        contexto.peticion.id_fecha_contable = 10
        assert contexto.peticion.clave == "CRE-DESEMBOLSO:1"
        assert (
            contexto.adaptador.bloquear_contexto(
                motor, contexto.peticion, prevalidacion=False
            )
            is None
        )
        contexto.adaptador.validar(motor, contexto.peticion, ingreso=True)
        return contexto.adaptador.resultado(
            motor, contexto.peticion, {}, "Aprobada"
        ), False

    monkeypatch.setattr(desembolso_sis.nucleo, "ejecutar_operacion", aplicar)
    usuario = Usuario("qa", "", None, "Supervisor QA", "", ("SUPERVISOR",), ())
    assert desembolso_sis.ejecutar(conn, orden, 9, "ECU", usuario, 5, "") == (
        resultado,
        False,
    )

    assert guardar.call_args.args[2].total_impuestos == Decimal(0)
    consultas = conn.execute.call_args_list
    credito = next(c for c in consultas if "INSERT Credito.Credito(" in str(c.args[0]))
    assert credito.args[1]["id"] == 1
    cuotas = next(
        c for c in consultas if "INSERT Credito.CreditoCuota(" in str(c.args[0])
    )
    assert cuotas.args[1] == {"credito": 23, "id": 1, "version": 2}
    desembolsada = consultas[-1].args[1]
    assert desembolsada["transaccion"] == 33
    assert desembolsada["principal"] == Decimal(2500)
    assert desembolsada["neto"] + desembolsada["impuesto"] == Decimal(2500)


def test_asiento_desembolso_valida_cartera_neto_y_solca(monkeypatch, aprobado):
    instante = datetime(2026, 12, 7, 10)
    fecha = instante.date()
    monkeypatch.setattr(
        desembolso.contabilidad_repo, "obtener_por_id", lambda *_: {"fecha": fecha}
    )
    monkeypatch.setattr(
        desembolso.configuracion,
        "vigente",
        lambda *_, **__: [
            {
                "estadoCartera": "PorVencer",
                "diasDesde": 1,
                "diasHasta": 31,
                "nombre": "Primer tramo",
            },
            {"estadoCartera": "PorVencer", "diasDesde": 32, "nombre": "Segundo tramo"},
        ],
    )
    monkeypatch.setattr(
        desembolso,
        "cuenta_contable",
        lambda *args: 70 + args[-1] if len(args) > 4 else 80,
    )
    generar = MagicMock(return_value=99)
    monkeypatch.setattr(desembolso, "generar_asiento", generar)
    movimientos = [
        {"tipo_movimiento": "DEBITO", "id_cuenta_contable": 71, "monto": Decimal(1250)},
        {"tipo_movimiento": "DEBITO", "id_cuenta_contable": 72, "monto": Decimal(1250)},
        {
            "tipo_movimiento": "CREDITO",
            "id_cuenta_contable": 80,
            "monto": Decimal("2487.50"),
        },
        {
            "tipo_movimiento": "CREDITO",
            "id_cuenta_contable": 90,
            "monto": Decimal("12.50"),
        },
    ]
    monkeypatch.setattr(
        desembolso.contabilidad_repo, "movimientos_asiento", lambda *_: movimientos
    )
    campos = {
        "id_transaccion": 33,
        "actor": 5,
        "agencia": "001",
        "id_fecha_contable": 10,
        "instante": instante,
        "subproducto_credito": 7,
        "subproducto_destino": 8,
        "cuenta_solca": 90,
        "impuesto": Decimal("12.50"),
        "plan": aprobado,
    }
    assert desembolso.contabilizar_desembolso(MagicMock(), **campos) == 99
    assert generar.call_args.args[1].importes["PRINCIPAL"] == Decimal("2487.50")
    movimientos.pop()
    with pytest.raises(HTTPException) as error:
        desembolso.contabilizar_desembolso(MagicMock(), **campos)
    detalle: object = vars(error.value).get("detail")
    assert isinstance(detalle, dict)
    assert detalle["code"] == "ASIENTO_DESEMBOLSO_INVALIDO"


def test_reverso_libera_retencion_y_cancela_cuotas_en_la_transaccion(monkeypatch):
    conn = MagicMock()
    filas = conn.execute.return_value
    filas.mappings.return_value.one_or_none.return_value = {
        "IdCredito": 23,
        "IdSolicitud": 1,
        "Estado": "Vigente",
        "CapitalPendiente": Decimal(2500),
        "MontoOriginal": Decimal(2500),
    }
    filas.first.return_value = None
    monkeypatch.setattr(
        desembolso_reverso.nucleo, "reloj", lambda _: datetime(2026, 12, 7, 12)
    )
    monkeypatch.setattr(desembolso_reverso.nucleo, "fecha_contable", lambda *_: 10)
    liberar = MagicMock()
    monkeypatch.setattr(desembolso_reverso, "liberar_deposito_garantia", liberar)
    origen = desembolso_reverso.ReversoCredito()
    original = {"IdTransaccion": 33, "IdFechaContable": 10}
    origen.preparar(conn, original, 5)
    origen.completar(conn, original, 34, 5)

    liberar.assert_called_once_with(conn, 23, 5)
    sentencia, parametros = conn.execute.call_args.args
    assert "Estado='CANCELADA'" in str(sentencia)
    assert "Estado='Anulado'" in str(sentencia)
    assert parametros["original"] == 33
    assert parametros["saldo"] == Decimal(0)

    with pytest.raises(HTTPException) as error:
        origen.preparar(conn, {**original, "IdFechaContable": 9}, 5)
    detalle: object = vars(error.value).get("detail")
    assert isinstance(detalle, dict)
    assert detalle["code"] == "REVERSO_FUERA_DEL_DIA"


def test_orden_recupera_plan_y_auxiliar_solca_y_protege_el_comprobante(
    monkeypatch, aprobado
):
    conn = MagicMock()
    resultado = conn.execute.return_value
    resultado.mappings.return_value.one_or_none.side_effect = [
        {
            "IdCuentaDestino": 6,
            "IdSubProducto": 7,
            "IdTipoCredito": 2,
            "Monto": Decimal(2500),
            "Destino": 8,
            "Aprobacion": date(2026, 12, 7),
            "VersionPlan": 1,
        },
        {
            "actor": 5,
            "principal": Decimal(2500),
            "solca": Decimal("12.50"),
            "neto": Decimal("2487.50"),
        },
        {"actor": 5},
    ]
    resultado.scalar_one_or_none.side_effect = [aprobado.model_dump_json(), 90]
    monkeypatch.setattr(
        desembolso_sis.service,
        "_rubros",
        lambda *_: (
            [],
            [
                {
                    "codigo": "SOLCA",
                    "tipo_calculo": "Porcentaje",
                    "valor": Decimal("0.50"),
                }
            ],
        ),
    )
    orden = desembolso_sis.preparar_orden(conn, 1, "001")
    assert orden.auxiliar_solca == 90
    assert orden.neto == Decimal("2487.50")
    assert desembolso_sis.comprobante(conn, 1, "001", 5) == {
        "principal": "2500.00",
        "solca": "12.50",
        "neto": "2487.50",
    }
    with pytest.raises(HTTPException) as error:
        desembolso_sis.comprobante(conn, 1, "001", 4)
    assert error.value.status_code == 403


def test_garantia_usa_porcentaje_vigente_y_referencia_validada(monkeypatch):
    fecha = date(2026, 12, 7)
    conn = MagicMock()
    resultado = conn.execute.return_value
    referencia = "5e2cee3e-2e86-40da-9fe7-f3644c737ccd"
    resultado.scalar_one_or_none.side_effect = [None, referencia]
    resultado.mappings.return_value.one_or_none.return_value = {
        "IdCuentaDesembolso": 6,
        "IdRetencionGarantia": 88,
    }
    monkeypatch.setattr(desembolso.general, "valor", lambda *_: Decimal(5))
    monkeypatch.setattr(desembolso.retenciones, "cuenta", lambda *_: {"IdCuenta": 6})
    monkeypatch.setattr(
        desembolso.retenciones, "retencion", lambda *_: {"IdRetencion": 88}
    )
    crear = MagicMock(return_value=88)
    liberar = MagicMock(return_value=88)
    monkeypatch.setattr(desembolso.retenciones, "crear_retencion", crear)
    monkeypatch.setattr(desembolso.retenciones, "liberar_retencion", liberar)
    campos = {
        "solicitud": 1,
        "version": 1,
        "credito": 23,
        "cuenta": 6,
        "agencia": "001",
        "actor": 5,
        "fecha": fecha,
        "principal": Decimal(2500),
    }
    with pytest.raises(HTTPException) as error:
        desembolso.constituir_deposito_garantia(conn, **campos)
    detalle: object = vars(error.value).get("detail")
    assert isinstance(detalle, dict)
    assert detalle["bloqueos"] == ["GARANTIA_CONSTITUIDA"]
    crear.assert_not_called()
    assert desembolso.constituir_deposito_garantia(conn, **campos) == 88
    assert crear.call_args.args[2].monto == Decimal(125)
    assert crear.call_args.kwargs["clave"] == "CRE-GARANTIA:1"
    assert desembolso.liberar_deposito_garantia(conn, 23, 5) == 88
    assert liberar.call_args.kwargs["clave"] == "CRE-GARANTIA-REVERSO:23"


def test_desembolso_http_reutiliza_comprobante_y_deniega_permiso_revocado(monkeypatch):
    conn = MagicMock()
    usuario = MagicMock(id_organizacion="qa", id_usuario="operador-qa")
    request = Request({"type": "http"})
    response = Response()
    comprobante = {"idCredito": 9, "neto": "2487.50"}
    operador = MagicMock(
        id_interno=5, roles=("SUPERVISOR",), permisos={"cre-desembolsar"}
    )
    monkeypatch.setattr(solicitudes_api, "exigir_agencia", lambda _: "001")
    monkeypatch.setattr(
        solicitudes_api, "exigir_agencia_autorizada", lambda _, agencia: agencia
    )
    monkeypatch.setattr(solicitudes_api.identidad, "vigente", lambda *_: operador)
    monkeypatch.setattr(desembolso_sis, "comprobante", lambda *_: comprobante)
    ejecutar = MagicMock()
    monkeypatch.setattr(desembolso_sis, "ejecutar", ejecutar)

    assert (
        solicitudes_api.desembolsar(1, conn, usuario, request, response) == comprobante
    )
    assert response.headers["Cache-Control"] == "no-store"
    ejecutar.assert_not_called()
    operador.permisos = set()
    with pytest.raises(HTTPException) as error:
        solicitudes_api.desembolsar(1, conn, usuario, request, response)
    assert error.value.status_code == 403


def test_validacion_de_evidencia_es_segregada_y_versionada(monkeypatch):
    conn = MagicMock()
    motor = MagicMock()
    motor.begin.return_value.__enter__.return_value = conn
    auditoria = MagicMock()
    evento = auditoria.return_value.__enter__.return_value
    operador = MagicMock(
        id_interno=5, roles=("SUPERVISOR",), permisos={"cre-documento:validar"}
    )
    usuario = MagicMock(id_organizacion="qa", id_usuario="operador-qa")
    respuesta = conn.execute.return_value
    solicitud = {
        "Estado": "APROBADA",
        "CreadoPor": 1,
        "AprobadoPor": 2,
        "PlanActual": 1,
        "Inicio": date(2026, 12, 7),
    }
    respuesta.mappings.return_value.one_or_none.return_value = solicitud
    respuesta.scalar_one_or_none.return_value = "SEGURO_ACEPTADO"
    monkeypatch.setattr(firmas, "_identidad", lambda _: ("001", 5))
    monkeypatch.setattr(firmas.identidad, "vigente", lambda *_: operador)
    monkeypatch.setattr(firmas, "get_engine", lambda _: motor)
    monkeypatch.setattr(firmas, "auditar", auditoria)
    monkeypatch.setattr(firmas, "_vigente", lambda *_: True)
    documento = firmas.ArchivoFisico(referencia=UUID(int=9))
    request = Request({"type": "http"})

    respuesta_http = firmas.validar_evidencia(
        1, 1, "SEGURO_ACEPTADO", documento, usuario, request
    )
    assert respuesta_http.status_code == 204
    assert conn.execute.call_args.args[1]["referencia"] == str(documento.referencia)
    evento.confirmar.assert_called_once_with(
        conn, cambios={"tipo": "SEGURO_ACEPTADO", "version": 1, "validada": True}
    )

    with pytest.raises(HTTPException) as error:
        firmas.validar_evidencia(1, 2, "SEGURO_ACEPTADO", documento, usuario, request)
    detalle: object = vars(error.value).get("detail")
    assert isinstance(detalle, dict)
    assert detalle["code"] == "PLAN_NO_VIGENTE"
    solicitud["AprobadoPor"] = 5
    with pytest.raises(HTTPException) as error:
        firmas.validar_evidencia(1, 1, "SEGURO_ACEPTADO", documento, usuario, request)
    detalle: object = vars(error.value).get("detail")
    assert isinstance(detalle, dict)
    assert detalle["code"] == "SEGREGACION_EVIDENCIA"
