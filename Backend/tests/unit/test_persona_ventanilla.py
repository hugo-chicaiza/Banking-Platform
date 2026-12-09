"""E7-03/E7-04: persona en ventanilla, origen de fondos y documento verificado."""

from datetime import date
from decimal import Decimal
from typing import cast
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.modules.aprobaciones.congelacion import congelar
from app.modules.caja import persona_ventanilla as modulo
from app.modules.caja.reintentos import huella_peticion
from app.modules.caja.schemas import (
    DepositoVentanilla,
    Desglose,
    OperacionVentanilla,
    RetiroVentanilla,
)

FECHA = date(2026, 12, 1)
BASE = {"idCuenta": 10, "monto": "100.00", "registroUnico": "ABCDEF123456"}
TERCERO = {
    "rol": "Tercero",
    "tipoDocumento": "C",
    "numeroDocumento": "1712345678",
    "nombre": "Persona Ficticia",
}


def codigo(error: pytest.ExceptionInfo[HTTPException]) -> str:
    return cast(dict[str, str], error.value.detail)["code"]


def conexion(escalar: object) -> Mock:
    conn = Mock()
    conn.execute.return_value.scalar_one_or_none.return_value = escalar
    return conn


@pytest.fixture
def umbral(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        modulo, "umbral_origen_fondos", Mock(return_value=Decimal("10000.00"))
    )


@pytest.mark.parametrize(
    "depositante",
    [
        {"rol": "Titular"},
        {"rol": "Titular", "idCliente": 5, "nombre": "Otro Nombre"},
        {"rol": "Tercero", "tipoDocumento": "C", "nombre": "Sin Numero"},
        {
            "rol": "Tercero",
            "idCliente": 5,
            **{k: v for k, v in TERCERO.items() if k != "rol"},
        },
        {"rol": "Autorizado", "idCliente": 5},
        {"rol": "Titular", "idCliente": 5, "tipoDocumento": "C"},
        {**TERCERO, "numeroDocumento": "17-123"},
    ],
)
def test_depositante_invalido_por_rol(depositante: dict) -> None:
    with pytest.raises(ValidationError):
        DepositoVentanilla.model_validate({**BASE, "depositante": depositante})


def test_declaracion_exige_depositante() -> None:
    with pytest.raises(ValidationError):
        DepositoVentanilla.model_validate(
            {**BASE, "declaracionOrigenFondos": "Venta de vehiculo"}
        )


@pytest.mark.parametrize(
    "campo", ["saldo", "estado", "idAgencia", "cajero", "fechaContable", "comision"]
)
def test_campos_del_sistema_se_rechazan(campo: str) -> None:
    """E7-01 AC7: el cuerpo no fija saldo, estado, agencia, cajero, fecha ni comisión."""
    for modelo in (DepositoVentanilla, RetiroVentanilla):
        with pytest.raises(ValidationError):
            modelo.model_validate({**BASE, campo: "1"})


def test_huella_sin_campos_nuevos_igual_a_la_anterior() -> None:
    """Un reintento guardado antes de E7-03 conserva su huella."""
    datos = DepositoVentanilla.model_validate(BASE)
    previa = OperacionVentanilla.model_validate(BASE).model_dump(
        mode="json", exclude={"registro_unico", "monto"}
    )
    previa["monto"] = "100.00"
    assert huella_peticion(datos) == congelar(previa).huella
    con_tercero = DepositoVentanilla.model_validate({**BASE, "depositante": TERCERO})
    assert huella_peticion(con_tercero) != huella_peticion(datos)


@pytest.mark.usefixtures("umbral")
def test_sobre_umbral_exige_depositante_y_declaracion() -> None:
    grande = {**BASE, "monto": "10000.00"}
    with pytest.raises(HTTPException) as error:
        modulo.depositante(
            conexion(1), DepositoVentanilla.model_validate(grande), 7, FECHA, "001"
        )
    assert codigo(error) == "DEPOSITANTE_REQUERIDO"
    with pytest.raises(HTTPException) as error:
        modulo.depositante(
            conexion(1),
            DepositoVentanilla.model_validate({**grande, "depositante": TERCERO}),
            7,
            FECHA,
            "001",
        )
    assert codigo(error) == "DECLARACION_ORIGEN_FONDOS_REQUERIDA"
    persona = modulo.depositante(
        conexion(1),
        DepositoVentanilla.model_validate(
            {**grande, "depositante": TERCERO, "declaracionOrigenFondos": "Ahorros"}
        ),
        7,
        FECHA,
        "001",
    )
    assert persona is not None
    assert (persona.rol, persona.id_cliente, persona.nombre) == (
        "Tercero",
        None,
        "Persona Ficticia",
    )
    assert persona.declaracion_origen_fondos == "Ahorros"


@pytest.mark.usefixtures("umbral")
def test_bajo_umbral_sin_depositante_es_compatible() -> None:
    assert (
        modulo.depositante(
            conexion(1), DepositoVentanilla.model_validate(BASE), 7, FECHA, "001"
        )
        is None
    )


@pytest.mark.usefixtures("umbral")
def test_titular_debe_ser_el_de_la_cuenta() -> None:
    datos = DepositoVentanilla.model_validate(
        {**BASE, "depositante": {"rol": "Titular", "idCliente": 8}}
    )
    with pytest.raises(HTTPException) as error:
        modulo.depositante(conexion(1), datos, 7, FECHA, "001")
    assert codigo(error) == "DEPOSITANTE_NO_ES_TITULAR"
    persona = modulo.depositante(conexion(1), datos, 8, FECHA, "001")
    assert persona is not None and (persona.rol, persona.id_cliente) == ("Titular", 8)


@pytest.mark.usefixtures("umbral")
@pytest.mark.parametrize(
    ("rol", "cliente", "numero", "esperado"),
    [
        ("Titular", 8, "1712345678", "Titular"),
        ("Autorizado", 9, "1712345678", "Autorizado"),
        ("Titular", 8, "1700000000", None),
    ],
)
def test_documento_revisado_del_depositante(
    rol: str, cliente: int, numero: str, esperado: str | None
) -> None:
    """E7-07: solo un documento que coincide habilita el saldo en el comprobante."""
    conn = Mock()
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = {
        "TipoDocumento": "C",
        "Identificacion": "1712345678",
    }
    persona = {
        "rol": rol,
        "idCliente": cliente,
        "tipoDocumento": "C",
        "numeroDocumento": numero,
    }
    datos = DepositoVentanilla.model_validate({**BASE, "depositante": persona})
    if esperado is None:
        with pytest.raises(HTTPException) as error:
            modulo.depositante(conn, datos, 8, FECHA, "001")
        assert codigo(error) == "DOCUMENTO_NO_COINCIDE"
        return
    resultado = modulo.depositante(conn, datos, 8, FECHA, "001")
    assert resultado is not None
    assert (resultado.rol, resultado.documento_verificado) == (esperado, True)
    assert resultado.numero_documento is None


@pytest.mark.usefixtures("umbral")
def test_tercero_con_tipo_documento_inactivo() -> None:
    datos = DepositoVentanilla.model_validate({**BASE, "depositante": TERCERO})
    with pytest.raises(HTTPException) as error:
        modulo.depositante(conexion(None), datos, 7, FECHA, "001")
    assert codigo(error) == "TIPO_DOCUMENTO_NO_VALIDO"


@pytest.mark.parametrize("valor", ["0", "abc", "-5"])
def test_umbral_falla_cerrado(monkeypatch: pytest.MonkeyPatch, valor: str) -> None:
    monkeypatch.setattr(modulo, "valor", Mock(return_value=valor))
    with pytest.raises(HTTPException) as error:
        modulo.umbral_origen_fondos(Mock(), FECHA, "001")
    assert error.value.status_code == 503


def test_umbral_sin_parametro_es_503(monkeypatch: pytest.MonkeyPatch) -> None:
    falta = HTTPException(404, {"code": "PARAMETRO_NO_ENCONTRADO"})
    monkeypatch.setattr(modulo, "valor", Mock(side_effect=falta))
    with pytest.raises(HTTPException) as error:
        modulo.umbral_origen_fondos(Mock(), FECHA, "001")
    assert error.value.status_code == 503
    assert codigo(error) == "CONFIGURACION_INCOMPLETA"


def persona(tipo: str, identificacion: str) -> Mock:
    conn = Mock()
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = {
        "TipoDocumento": tipo,
        "Identificacion": identificacion,
    }
    return conn


def test_retiro_exige_documento_verificado() -> None:
    for tipo, numero in ((None, "0999999999"), ("C", None)):
        with pytest.raises(HTTPException) as error:
            modulo.presentante_retiro(persona("C", "0999999999"), 7, 7, tipo, numero)
        assert codigo(error) == "DOCUMENTO_NO_VERIFICADO"
    for tipo, numero in (("P", "0999999999"), ("C", "0999999998")):
        with pytest.raises(HTTPException) as error:
            modulo.presentante_retiro(persona("C", "0999999999"), 7, 7, tipo, numero)
        assert codigo(error) == "DOCUMENTO_NO_COINCIDE"


def test_retiro_distingue_titular_y_autorizado() -> None:
    titular = modulo.presentante_retiro(
        persona("C ", "0999999999"), 7, 7, "c", "0999999999"
    )
    autorizado = modulo.presentante_retiro(
        persona("P", "AB12345"), 7, 9, "P", "ab12345"
    )
    assert (titular.rol, titular.tipo_documento, titular.numero_documento) == (
        "Titular",
        "C",
        None,
    )
    assert (autorizado.rol, autorizado.id_cliente, autorizado.numero_documento) == (
        "Autorizado",
        9,
        None,
    )
    assert titular.documento_verificado and autorizado.documento_verificado


def test_autorizado_no_retira_con_el_documento_del_titular() -> None:
    """E7-04: el documento debe ser el de quien retira, no el del titular."""
    conn = persona("P", "AB12345")  # datos registrados del autorizado (id 9)
    with pytest.raises(HTTPException) as error:
        modulo.presentante_retiro(conn, 7, 9, "C", "0999999999")
    assert codigo(error) == "DOCUMENTO_NO_COINCIDE"
    assert conn.execute.call_args.args[1] == {"id": 9}


@pytest.mark.parametrize(
    "campo",
    ["omitirSaldoMinimo", "retiroCierre", "idSolicitudCierre", "saldoMinimo"],
)
def test_retiro_no_acepta_banderas_de_cierre_desde_el_cuerpo(campo: str) -> None:
    """La excepción de saldo mínimo nunca la decide un dato enviado por el frontend."""
    with pytest.raises(ValidationError):
        RetiroVentanilla.model_validate({**BASE, campo: True})


# --- CAJ_SERIES_DENOMINACIONES -------------------------------------------------------

# Billetes activos del catálogo ficticio; la moneda de 1 (id 9) nunca aparece aquí.
BILLETES = {1: Decimal("10.00"), 2: Decimal("20.00"), 3: Decimal(50), 4: Decimal(100)}


def catalogo(monkeypatch: pytest.MonkeyPatch, parametro: object) -> None:
    from app.modules.caja import service

    monkeypatch.setattr(service, "valor_parametro", Mock(return_value=parametro))
    monkeypatch.setattr(
        service.denominaciones_serie,
        "billetes_activos",
        lambda _conn, faciales: {k: v for k, v in BILLETES.items() if v in faciales},
    )


@pytest.mark.parametrize(
    ("parametro", "esperado"),
    [
        (["10.00"], [1]),
        (["10", "50.00"], [1, 3]),
        (["100.00"], None),
        ([], None),
    ],
)
def test_series_segun_parametro(
    monkeypatch: pytest.MonkeyPatch, parametro: list[str], esperado: list[int] | None
) -> None:
    from app.modules.caja import service

    catalogo(monkeypatch, parametro)
    desglose = [Desglose(id_denominacion=i, cantidad=1) for i in (3, 1, 2)]
    assert service._denominaciones_con_serie(Mock(), desglose, FECHA, "001") == esperado


def test_series_no_alcanzan_monedas_del_mismo_valor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Solo billetes: una moneda con el valor de un billete de la lista no exige serie."""
    from app.modules.caja import service

    catalogo(monkeypatch, ["10.00"])
    desglose = [Desglose(id_denominacion=9, cantidad=5)]
    assert service._denominaciones_con_serie(Mock(), desglose, FECHA, "001") is None


def test_series_sin_parametro_no_exige_nada(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.modules.caja import service

    falta = HTTPException(404, {"code": "VALOR_NO_DISPONIBLE"})
    monkeypatch.setattr(service, "valor_parametro", Mock(side_effect=falta))
    desglose = [Desglose(id_denominacion=1, cantidad=1)]
    assert service._denominaciones_con_serie(Mock(), desglose, FECHA, "001") is None
    assert service._denominaciones_con_serie(Mock(), None, FECHA, "001") is None


@pytest.mark.parametrize(
    "parametro",
    [
        ["diez"],  # formato
        ["10", "10.00"],  # repetido por valor
        ["0.00"],  # no positivo
        ["7.00"],  # no es billete activo del catálogo
        ["10.00", "7.00"],  # uno de los valores no es billete activo
        "10.00",  # no es lista
    ],
)
def test_series_lista_invalida_falla_cerrado(
    monkeypatch: pytest.MonkeyPatch, parametro: object
) -> None:
    from app.modules.caja import service

    catalogo(monkeypatch, parametro)
    with pytest.raises(HTTPException) as error:
        service._denominaciones_con_serie(
            Mock(), [Desglose(id_denominacion=1, cantidad=1)], FECHA, "001"
        )
    assert error.value.status_code == 503
    assert codigo(error) == "CONFIGURACION_INCOMPLETA"
