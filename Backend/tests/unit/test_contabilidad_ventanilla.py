from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.modules.transacciones import contabilidad_ventanilla as modulo
from app.modules.transacciones.dependencias import DependenciasNoConfiguradas


@pytest.mark.parametrize("hay_calendario", [True, False])
def test_deposito_usa_capital_vigente_y_conexion_del_productor(
    monkeypatch: pytest.MonkeyPatch, hay_calendario: bool
) -> None:
    conexion = Mock()
    fecha = date(2026, 11, 30)
    calendario = {"fecha": fecha} if hay_calendario else None
    resolver = Mock(return_value=501)
    motor = Mock(return_value=701)
    monkeypatch.setattr(modulo, "obtener_por_id", Mock(return_value=calendario))
    monkeypatch.setattr(modulo, "cuenta_contable", resolver)
    monkeypatch.setattr(modulo, "generar_asiento", motor)

    def contabilizar() -> int:
        return modulo.contabilizar_deposito(
            conexion,
            id_transaccion=601,
            id_subproducto=301,
            id_agencia="002",
            id_fecha_contable=20261130,
            id_cajero=101,
            fecha_hora=datetime(2026, 11, 29, 17),
            monto=Decimal("100.00"),
        )

    if not hay_calendario:
        with pytest.raises(HTTPException, match="FECHA_CONTABLE_NO_CONFIGURADA"):
            contabilizar()
        resolver.assert_not_called()
        motor.assert_not_called()
        return

    assert contabilizar() == 701
    resolver.assert_called_once_with(conexion, 301, "CAPITAL", fecha)
    conexion_motor, operacion = motor.call_args.args
    assert conexion_motor is conexion
    assert operacion.clave_evento == "CAJA_DEPOSITO:601"
    assert operacion.id_transaccion == 601
    assert operacion.cuentas_por_rol == {("PRODUCTO", "CAPITAL"): 501}


def _con_canal(
    monkeypatch: pytest.MonkeyPatch, clase: type[modulo.DependenciasVentanilla]
) -> modulo.DependenciasVentanilla:
    monkeypatch.setattr(modulo.catalogo_operacion, "id_canal", Mock(return_value=4))
    return clase().con_canal(Mock())


def _fila(**cambios: str | None) -> dict[str, str | None]:
    return {
        "CodigoProcesamiento": "210001",
        "CodigoTipoAsiento": "CAJA_DEPOSITO",
        "CodigoMovimientoCaja": "DEPOSITO",
        "PrefijoComprobante": "VEN",
    } | cambios


@pytest.mark.parametrize(
    "fabrica,clase",
    [
        (modulo.dependencias_deposito, modulo.DependenciasDeposito),
        (modulo.dependencias_retiro, modulo.DependenciasRetiro),
    ],
)
def test_dependencias_no_dependen_del_entorno(fabrica, clase) -> None:
    dependencias = fabrica(DependenciasNoConfiguradas())
    assert type(dependencias) is clase
    dependencias.verificar_habilitadas()
    # Sin catálogo no hay canal, país ni movimiento: nunca se inventa un valor.
    for leer in (
        lambda: dependencias.id_canal_ventanilla,
        lambda: dependencias.codigo_pais_origen,
        lambda: dependencias.codigo_tipo_movimiento_caja(clase.tipo, clase.naturaleza),
    ):
        with pytest.raises(RuntimeError, match="catálogo"):
            leer()
    with pytest.raises(HTTPException, match="NO_DISPONIBLE"):
        dependencias.registrar_comision(Mock(), 1, Decimal("0.45"))
    # Unas dependencias inyectadas (pruebas, otros canales) se respetan.
    otra = Mock()
    assert fabrica(otra) is otra


def test_canal_y_pais_salen_del_catalogo(monkeypatch: pytest.MonkeyPatch) -> None:
    canal = Mock(return_value=4)
    pais = Mock(return_value="ECU")
    monkeypatch.setattr(modulo.catalogo_operacion, "id_canal", canal)
    monkeypatch.setattr(modulo.catalogo_operacion, "pais_agencia", pais)
    conn = Mock()
    original = modulo.DependenciasDeposito()
    con_canal = original.con_canal(conn)
    resuelto = con_canal.con_pais(conn, "002")
    canal.assert_called_once_with(conn, "VENT")
    pais.assert_called_once_with(conn, "002")
    assert (resuelto.id_canal_ventanilla, resuelto.codigo_pais_origen) == (4, "ECU")
    # Cada resolución devuelve una copia: la instancia original sigue sin resolver.
    assert original is not con_canal and con_canal is not resuelto
    with pytest.raises(RuntimeError):
        assert original.id_canal_ventanilla
    with pytest.raises(RuntimeError):
        assert con_canal.codigo_pais_origen


@pytest.mark.parametrize("fila_valida", [True, False])
def test_catalogo_resuelve_procesamiento_y_movimiento(
    monkeypatch: pytest.MonkeyPatch, fila_valida: bool
) -> None:
    conn = Mock()
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = (
        _fila() if fila_valida else None
    )
    original = _con_canal(monkeypatch, modulo.DependenciasDeposito)
    if not fila_valida:
        with pytest.raises(HTTPException, match="CONFIGURACION_INCOMPLETA"):
            original.con_catalogo(conn)
        return
    configurado = original.con_catalogo(conn)
    assert configurado is not original
    assert configurado.codigo_tipo_movimiento_caja("Deposito", "I") == "DEPOSITO"
    assert configurado._config is not None
    assert configurado._config.procesamiento == "210001"
    assert configurado._config.prefijo == "VEN"
    assert conn.execute.call_args.args[1] | {} == {
        "tipo": "Deposito",
        "canal": 4,
        "codigo": "VENT",
        "sin_jornada": 0,
        "reverso": 0,
    }
    with pytest.raises(RuntimeError):
        original.codigo_tipo_movimiento_caja("Deposito", "I")


def test_rechazos_y_exitos_se_numeran_con_la_misma_fila(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = Mock()
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = _fila()
    numerar = Mock(return_value="numeracion")
    reservar = Mock(return_value="000123")
    monkeypatch.setattr(modulo, "bloquear_numeracion", Mock(return_value=True))
    monkeypatch.setattr(modulo, "reservar_comprobante_ventanilla", reservar)
    monkeypatch.setattr(modulo, "numerar_transaccion", numerar)
    ahora = datetime(2026, 12, 9, 10)
    sin_catalogo = _con_canal(monkeypatch, modulo.DependenciasDeposito)
    # Rechazo: antes de `con_catalogo`, sin exigir Permitido.
    assert sin_catalogo.numerar_ventanilla(conn, ahora, "002") == "numeracion"
    assert conn.execute.call_args.args[1]["reverso"] == 1
    rechazo = numerar.call_args.args
    # Éxito: con la configuración ya resuelta (Permitido exigido).
    configurado = sin_catalogo.con_catalogo(conn)
    llamadas = conn.execute.call_count
    configurado.numerar_ventanilla(conn, ahora, "002")
    assert conn.execute.call_count == llamadas
    assert numerar.call_args.args == rechazo == (conn, ahora, "VEN", "210001", "000123")
    reservar.assert_called_with(conn, "002", 4, "VEN")


def test_numeracion_sin_consecutivo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(modulo, "bloquear_numeracion", Mock(return_value=False))
    dependencias = _con_canal(monkeypatch, modulo.DependenciasRetiro)
    with pytest.raises(HTTPException, match="NUMERACION_NO_DISPONIBLE"):
        dependencias.numerar_ventanilla(Mock(), datetime(2026, 12, 9), "002")


@pytest.mark.parametrize(
    "campo,valor",
    [
        ("CodigoProcesamiento", None),
        ("CodigoProcesamiento", "21000"),
        ("CodigoProcesamiento", "ABCDEF"),
        ("CodigoProcesamiento", "２１００００"),
        ("CodigoMovimientoCaja", ""),
        ("CodigoMovimientoCaja", "RETIRO"),
        ("CodigoTipoAsiento", ""),
        ("CodigoTipoAsiento", "CAJA_RETIRO"),
        ("PrefijoComprobante", None),
        ("PrefijoComprobante", "VE"),
        ("PrefijoComprobante", "ven"),
        ("PrefijoComprobante", "V3N"),
    ],
)
def test_catalogo_deposito_invalido(
    monkeypatch: pytest.MonkeyPatch, campo: str, valor: str | None
) -> None:
    conn = Mock()
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = _fila(
        **{campo: valor}
    )
    original = _con_canal(monkeypatch, modulo.DependenciasDeposito)
    for intento in (
        lambda: original.con_catalogo(conn),
        # La numeración de un rechazo valida la fila igual que el éxito.
        lambda: original._catalogo_numeracion(conn),
    ):
        with pytest.raises(HTTPException) as error:
            intento()
        assert error.value.status_code == 503
        assert (
            cast(dict[str, str], error.value.detail)["code"]
            == "CONFIGURACION_INCOMPLETA"
        )


def test_catalogo_retiro_valido(monkeypatch: pytest.MonkeyPatch) -> None:
    conn = Mock()
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = _fila(
        CodigoProcesamiento="010000",
        CodigoTipoAsiento="CAJA_RETIRO",
        CodigoMovimientoCaja="RETIRO",
    )
    original = _con_canal(monkeypatch, modulo.DependenciasRetiro)
    configurado = original.con_catalogo(conn)
    assert configurado is not original
    assert configurado.codigo_tipo_movimiento_caja("Retiro", "E") == "RETIRO"
    # Otro tipo u otra naturaleza no se resuelven con este adaptador.
    with pytest.raises(HTTPException, match="OPERACION_NO_HABILITADA"):
        configurado.codigo_tipo_movimiento_caja("Deposito", "I")


@pytest.mark.parametrize(
    "tipo,evento", [("Deposito", "CAJA_DEPOSITO"), ("Retiro", "RET_EFECTIVO_CAJA")]
)
def test_contabiliza_con_la_plantilla_del_tipo(
    monkeypatch: pytest.MonkeyPatch, tipo: str, evento: str
) -> None:
    plantilla = Mock(return_value=9)
    monkeypatch.setattr(modulo, "contabilizar_por_plantilla", plantilla)
    clase = (
        modulo.DependenciasDeposito if tipo == "Deposito" else modulo.DependenciasRetiro
    )
    datos = SimpleNamespace(tipo_transaccion=tipo, tipo_operacion="Normal")
    conn = Mock()
    assert clase().contabilizar(conn, datos) == 9  # type: ignore[arg-type]
    plantilla.assert_called_once_with(conn, datos, evento)
    reverso = SimpleNamespace(tipo_transaccion=tipo, tipo_operacion="Reverso")
    with pytest.raises(HTTPException, match="OPERACION_NO_HABILITADA"):
        clase().contabilizar(conn, reverso)  # type: ignore[arg-type]
