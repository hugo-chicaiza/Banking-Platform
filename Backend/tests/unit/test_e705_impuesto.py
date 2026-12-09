"""E7-05 (D-18): impuesto de las comisiones (sin BD; porcentajes ficticios)."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException

from app.core.api.errors import problema
from app.modules.aprobaciones.registro import Objetivo
from app.modules.parametros import impuesto_comision as tratamientos
from app.modules.parametros.schemas import CobroComision
from app.modules.transacciones import cobro_ventanilla, nucleo
from app.modules.transacciones import impuesto_comision as modulo
from app.modules.transacciones.impuesto_comision import Regla
from app.modules.transacciones.repository import CapasAutorizacion

HOY = date(2026, 12, 8)
LUNES = date(2026, 12, 14)
VIERNES = date(2026, 12, 11)
EXENTA = Regla(4, "EXENTA")


def cobro(monto: str, base: str = "2.00", regla: int | None = None) -> CobroComision:
    return CobroComision(
        id_comision=1,
        monto_base=Decimal(base),
        monto_cobrar=Decimal(monto),
        id_exoneracion=regla,
    )


def gravada(porcentaje: str, *, incluye: bool = False) -> Regla:
    return Regla(3, "GRAVADA", incluye, Decimal(porcentaje), 9)


def codigo(error: pytest.ExceptionInfo[HTTPException]) -> str:
    detalle: Any = error.value.detail
    return detalle["code"]


@pytest.mark.parametrize(
    ("monto", "regla", "base", "impuesto", "total"),
    [
        ("2.00", gravada("10"), "2.00", "0.20", "2.20"),
        ("0.45", gravada("10"), "0.45", "0.05", "0.50"),  # 0.045 sube
        ("0.44", gravada("10"), "0.44", "0.04", "0.48"),
        ("0.01", gravada("10"), "0.01", "0.00", "0.01"),
        ("2.00", gravada("0"), "2.00", "0.00", "2.00"),
        ("2.20", gravada("10", incluye=True), "2.00", "0.20", "2.20"),
        ("0.45", gravada("10", incluye=True), "0.41", "0.04", "0.45"),
        ("0.01", gravada("100", incluye=True), "0.01", "0.00", "0.01"),
        ("2.00", EXENTA, "2.00", "0.00", "2.00"),
        ("2.00", Regla(5, "NO_SUJETA"), "2.00", "0.00", "2.00"),
    ],
)
def test_calculo_y_redondeo(
    monto: str, regla: Regla, base: str, impuesto: str, total: str
) -> None:
    resultado = modulo.calcular(cobro(monto), regla)
    assert resultado.impuesto is not None
    assert resultado.impuesto.base == Decimal(base)
    assert resultado.impuesto.monto == Decimal(impuesto)
    assert resultado.monto_cobrar == Decimal(total)
    assert resultado.impuesto.porcentaje == regla.porcentaje


def test_exoneracion_parcial_grava_lo_cobrado_y_la_total_nada(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    regla = Mock(return_value=gravada("10"))
    monkeypatch.setattr(modulo, "_regla", regla)
    parcial, total = modulo.aplicar(
        MagicMock(), [cobro("1.00", regla=7), cobro("0.00", regla=8)], HOY, HOY
    )
    assert parcial.impuesto is not None and parcial.impuesto.monto == Decimal("0.10")
    assert parcial.id_exoneracion == 7
    # La exoneración total ni siquiera necesita tratamiento.
    assert total.impuesto is None and total.monto_cobrar == 0
    regla.assert_called_once()


def test_apagada_no_cambia_el_cobro(monkeypatch: pytest.MonkeyPatch) -> None:
    conn = MagicMock()
    monkeypatch.setattr(
        modulo.general,
        "verificar_funcion",
        Mock(side_effect=problema(404, "FUNCION_NO_DISPONIBLE", "x")),
    )
    original = cobro("2.00")
    assert modulo.aplicar(conn, [original], HOY, HOY) == [original]
    conn.execute.assert_not_called()


def test_un_error_de_lectura_no_se_confunde_con_apagada(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        modulo.general, "verificar_funcion", Mock(side_effect=HTTPException(500))
    )
    with pytest.raises(HTTPException) as error:
        modulo.aplicar(MagicMock(), [cobro("2.00")], HOY, HOY)
    assert error.value.status_code == 500


def conexion(monkeypatch: pytest.MonkeyPatch, tratamiento: str | None) -> MagicMock:
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = (
        {
            "IdComisionImpuesto": 3,
            "Tratamiento": tratamiento,
            "TarifaIncluyeImpuesto": False,
        }
        if tratamiento
        else None
    )
    monkeypatch.setattr(modulo.general, "verificar_funcion", Mock())
    return conn


def test_sin_tratamiento_no_se_asume_exenta(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(HTTPException) as error:
        modulo.aplicar(conexion(monkeypatch, None), [cobro("2.00")], HOY, HOY)
    assert (error.value.status_code, codigo(error)) == (
        503,
        "IMPUESTO_COMISION_NO_CONFIGURADO",
    )


@pytest.mark.parametrize(
    "valor", [problema(404, "X", "x"), problema(422, "X", "x"), (9, "diez")]
)
def test_gravada_sin_porcentaje_valido(
    monkeypatch: pytest.MonkeyPatch, valor: Any
) -> None:
    conn = conexion(monkeypatch, "GRAVADA")
    monkeypatch.setattr(modulo.general, "valor_vigente", Mock(side_effect=[valor]))
    with pytest.raises(HTTPException) as error:
        modulo.aplicar(conn, [cobro("2.00")], HOY, HOY)
    assert codigo(error) == "IMPUESTO_COMISION_NO_CONFIGURADO"


def test_resuelve_gravada_y_exenta(monkeypatch: pytest.MonkeyPatch) -> None:
    porcentaje = Mock(return_value=(9, Decimal(10)))
    monkeypatch.setattr(modulo.general, "valor_vigente", porcentaje)
    (resultado,) = modulo.aplicar(
        conexion(monkeypatch, "GRAVADA"), [cobro("2.00")], HOY, HOY
    )
    assert resultado.monto_cobrar == Decimal("2.20")
    assert resultado.impuesto is not None
    assert resultado.impuesto.id_parametro_valor == 9
    assert porcentaje.call_args.args[1:] == (modulo.PORCENTAJE, HOY)
    (exenta,) = modulo.aplicar(
        conexion(monkeypatch, "EXENTA"), [cobro("2.00")], HOY, HOY
    )
    assert exenta.impuesto is not None and exenta.impuesto.porcentaje is None
    porcentaje.assert_called_once()


@pytest.mark.parametrize(
    ("en_viernes", "permitido"),
    [
        (
            Regla(2, "GRAVADA", False, Decimal(10), 8),
            True,
        ),  # otra versión, igual efecto
        (gravada("12"), False),
        (EXENTA, False),
        (None, False),
    ],
)
def test_fecha_contable_y_real_con_reglas_distintas(
    monkeypatch: pytest.MonkeyPatch, en_viernes: Regla | None, permitido: bool
) -> None:
    reglas = {VIERNES: en_viernes, LUNES: gravada("10")}
    monkeypatch.setattr(modulo, "_regla", lambda _conn, _id, fecha: reglas[fecha])
    if permitido:
        (resultado,) = modulo.aplicar(MagicMock(), [cobro("2.00")], LUNES, VIERNES)
        assert resultado.impuesto is not None
        assert resultado.impuesto.id_comision_impuesto == 3  # la de la fecha contable
        return
    with pytest.raises(HTTPException) as error:
        modulo.aplicar(MagicMock(), [cobro("2.00")], LUNES, VIERNES)
    assert codigo(error) == "IMPUESTO_VIGENCIA_INCOMPATIBLE"


def test_el_impuesto_entra_en_fondos_y_limites(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        nucleo, "calcular_comisiones", Mock(return_value=[cobro("2.00")])
    )
    monkeypatch.setattr(nucleo, "obtener_por_id", Mock(return_value={"fecha": LUNES}))
    monkeypatch.setattr(modulo, "_regla", Mock(return_value=gravada("10")))
    autorizar = Mock(return_value={})
    monkeypatch.setattr(nucleo.repository, "autorizar_operacion", autorizar)
    _, cobros = nucleo.autorizar(
        MagicMock(),
        "Retiro",
        1,
        2,
        Decimal(50),
        datetime(2026, 12, 14, 9),
        capas=CapasAutorizacion(14, True),
    )
    assert autorizar.call_args.kwargs["comision_aplicada"] == Decimal("2.20")
    assert cobros is not None and cobros[0].monto_cobrar == Decimal("2.20")


def test_sin_dia_contable_no_calcula_impuesto(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        nucleo, "calcular_comisiones", Mock(return_value=[cobro("2.00")])
    )
    monkeypatch.setattr(nucleo, "obtener_por_id", Mock(return_value=None))
    monkeypatch.setattr(nucleo, "fecha_contable", Mock(return_value=14))
    with pytest.raises(HTTPException) as error:
        nucleo.autorizar(
            MagicMock(), "Retiro", 1, 2, Decimal(50), datetime(2026, 12, 14, 9)
        )
    assert codigo(error) == "FECHA_CONTABLE_NO_CONFIGURADA"


@pytest.mark.parametrize("componentes", [None, ["COMISION"], ["COMISION", "IMPUESTO"]])
def test_la_plantilla_debe_contabilizar_el_impuesto(
    monkeypatch: pytest.MonkeyPatch, componentes: list[str] | None
) -> None:
    monkeypatch.setattr(
        cobro_ventanilla,
        "obtener_plantilla",
        Mock(return_value={"IdPlantillaAsiento": 1} if componentes else None),
    )
    monkeypatch.setattr(
        cobro_ventanilla,
        "obtener_lineas_plantilla",
        Mock(
            return_value=[
                {"TipoMovimiento": lado, "ComponenteImporte": c}
                for c in componentes or []
                for lado in ("DEBITO", "CREDITO")
            ]
        ),
    )
    comprobar = cobro_ventanilla._exigir_plantilla_con_impuesto
    if componentes and "IMPUESTO" in componentes:
        comprobar(MagicMock(), "P", HOY)
        return
    with pytest.raises(HTTPException) as error:
        comprobar(MagicMock(), "P", HOY)
    assert codigo(error) == "IMPUESTO_COMISION_NO_CONFIGURADO"


def test_persiste_solo_si_se_aplico() -> None:
    conn = MagicMock()
    modulo.persistir(conn, 6, cobro("2.00"))
    conn.execute.assert_not_called()
    modulo.persistir(conn, 6, modulo.calcular(cobro("2.00"), gravada("10")))
    assert conn.execute.call_args.args[1] == {
        "tratamiento": 3,
        "base": Decimal("2.00"),
        "porcentaje": Decimal(10),
        "valor": 9,
        "impuesto": Decimal("0.20"),
        "principal": 6,
        "comision": 1,
    }


# --- Aprobación del tratamiento (E0-08) ---

OBJETIVO = Objetivo("ComisionImpuesto", "1", None)
VERSION = {
    "id_comision_impuesto": 3,
    "tratamiento": "EXENTA",
    "tarifa_incluye_impuesto": None,
    "vigencia_desde": date(2026, 12, 1),
    "vigencia_hasta": None,
}


def propuesta(**cambios: Any) -> dict[str, Any]:
    return {
        "tratamiento": "GRAVADA",
        "tarifaIncluyeImpuesto": False,
        "vigenciaDesde": "2026-12-15",
        **cambios,
    }


@pytest.fixture
def catalogo(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    estado: dict[str, Any] = {
        "comision": {"id_comision": 1, "estado": "A"},
        "versiones": [VERSION],
    }
    monkeypatch.setattr(tratamientos.repo, "bloquear_comisiones", Mock())
    monkeypatch.setattr(
        tratamientos.repo, "obtener_comision", lambda *_: estado["comision"]
    )
    monkeypatch.setattr(tratamientos, "versiones", lambda *_: estado["versiones"])
    monkeypatch.setattr("app.modules.parametros.service.hoy", lambda: HOY)
    return estado


@pytest.mark.usefixtures("catalogo")
def test_prepara_y_aplica_cerrando_la_version_anterior() -> None:
    manejador = tratamientos.ImpuestoDeComision()
    conn = MagicMock()
    plan = manejador.preparar(conn, OBJETIVO, propuesta(), HOY)
    assert plan.contenido == propuesta()
    assert plan.antes["tratamiento"]["tratamiento"] == "EXENTA"
    assert plan.version == manejador.version(conn, OBJETIVO)
    manejador.aplicar(conn, OBJETIVO, plan.contenido, "user_x", 77)
    cierre, alta = (llamada.args[1] for llamada in conn.execute.call_args_list)
    assert cierre == {"desde": date(2026, 12, 15), "id": 3}
    assert alta["solicitud"] == 77 and alta["tratamiento"] == "GRAVADA"


def test_primera_version(catalogo: dict[str, Any]) -> None:
    catalogo["versiones"] = []
    conn = MagicMock()
    manejador = tratamientos.ImpuestoDeComision()
    plan = manejador.preparar(conn, OBJETIVO, propuesta(), HOY)
    assert plan.antes["tratamiento"] is None
    manejador.aplicar(conn, OBJETIVO, plan.contenido, "user_x", 77)
    conn.execute.assert_called_once()


def test_la_version_cambia_con_el_tratamiento(catalogo: dict[str, Any]) -> None:
    manejador = tratamientos.ImpuestoDeComision()
    antes = manejador.version(MagicMock(), OBJETIVO)
    catalogo["versiones"] = []
    assert manejador.version(MagicMock(), OBJETIVO) != antes


@pytest.mark.usefixtures("catalogo")
@pytest.mark.parametrize(
    ("cambios", "esperado"),
    [
        ({"tratamiento": "OTRO"}, "CONTENIDO_INVALIDO"),
        ({"tarifaIncluyeImpuesto": None}, "CONTENIDO_INVALIDO"),
        ({"tratamiento": "EXENTA"}, "CONTENIDO_INVALIDO"),
        ({"vigenciaDesde": "2026-12-08"}, "VIGENCIA_IMPUESTO_NO_FUTURA"),
    ],
)
def test_rechaza_propuestas_invalidas(cambios: dict[str, Any], esperado: str) -> None:
    with pytest.raises(HTTPException) as error:
        tratamientos.ImpuestoDeComision().preparar(
            MagicMock(), OBJETIVO, propuesta(**cambios), HOY
        )
    assert codigo(error) == esperado


@pytest.mark.parametrize(
    ("comision", "desde", "esperado"),
    [
        (None, date(2026, 12, 1), "COMISION_NO_ENCONTRADA"),
        ({"id_comision": 1, "estado": "I"}, date(2026, 12, 1), "COMISION_INACTIVA"),
        (
            {"id_comision": 1, "estado": "A"},
            date(2026, 12, 15),
            "IMPUESTO_VIGENCIA_SOLAPADA",
        ),
    ],
)
def test_rechaza_segun_el_estado(
    catalogo: dict[str, Any], comision: Any, desde: date, esperado: str
) -> None:
    catalogo["comision"] = comision
    catalogo["versiones"] = [{**VERSION, "vigencia_desde": desde}]
    with pytest.raises(HTTPException) as error:
        tratamientos.ImpuestoDeComision().preparar(
            MagicMock(), OBJETIVO, propuesta(), HOY
        )
    assert codigo(error) == esperado


@pytest.mark.parametrize(
    "objetivo",
    [
        Objetivo("ComisionImpuesto", "x", None),
        Objetivo("ComisionImpuesto", "0", None),
        Objetivo("ComisionImpuesto", "1", "001"),
    ],
)
def test_objetivo_invalido(objetivo: Objetivo) -> None:
    with pytest.raises(HTTPException) as error:
        tratamientos.ImpuestoDeComision().version(MagicMock(), objetivo)
    assert codigo(error) == "OBJETIVO_INVALIDO"


def test_lista_los_tratamientos(catalogo: dict[str, Any]) -> None:
    (fila,) = tratamientos.listar(MagicMock(), 1)
    assert fila.tratamiento == "EXENTA"
    catalogo["comision"] = None
    with pytest.raises(HTTPException) as error:
        tratamientos.listar(MagicMock(), 1)
    assert codigo(error) == "COMISION_NO_ENCONTRADA"
