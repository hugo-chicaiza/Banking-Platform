"""PAR-I01: cierre con reasignación, apertura autorizada y segmento con vigencia."""

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.modules.organizacion import segmento, service
from app.modules.organizacion import repository as repo
from app.modules.organizacion.schemas import MatrizOficina, PropuestaCierreAgencia

VENTANILLA = {"TipoAgencia": "Ventanilla", "Estado": "A"}


def _codigo(error: pytest.ExceptionInfo[HTTPException]) -> str:
    detalle: Any = error.value.detail
    return str(detalle["code"])


@pytest.fixture
def limpia(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """Oficina sin cuentas, créditos, recursos ni cajeros."""
    monkeypatch.setattr(repo, "bloquear_corte_asignaciones", lambda _: None)
    monkeypatch.setattr(repo, "cuentas_asignadas", lambda *_: (0, []))
    monkeypatch.setattr(repo, "dependencias_activas", lambda *_: [])
    monkeypatch.setattr(repo, "tiene_creditos_vigentes", lambda *_: False)
    monkeypatch.setattr(service, "_cajeros_vigentes", lambda _: False)
    return monkeypatch


def test_cierre_pide_reasignar_las_cuentas(limpia: pytest.MonkeyPatch) -> None:
    limpia.setattr(repo, "cuentas_asignadas", lambda *_: (3, []))
    with pytest.raises(HTTPException) as error:
        service.validar_cierre(MagicMock(), "005", VENTANILLA)
    assert _codigo(error) == "AGENCIA_CON_CUENTAS"


def test_cierre_con_creditos_vigentes_o_matriz_se_rechaza(
    limpia: pytest.MonkeyPatch,
) -> None:
    service.validar_cierre(MagicMock(), "005", VENTANILLA)
    limpia.setattr(repo, "tiene_creditos_vigentes", lambda *_: True)
    with pytest.raises(HTTPException) as error:
        service.validar_cierre(MagicMock(), "005", VENTANILLA)
    assert _codigo(error) == "AGENCIA_CON_OPERACION"
    with pytest.raises(HTTPException) as error:
        service.validar_cierre(
            MagicMock(), "001", {"TipoAgencia": "Matriz", "Estado": "A"}
        )
    assert _codigo(error) == "MATRIZ_NO_DESACTIVABLE"


@pytest.mark.parametrize(
    ("aviso", "dispuesto", "valido"),
    [
        ("2026-12-05", False, True),
        ("2026-12-06", False, False),
        (None, False, False),
        (None, True, True),
    ],
)
def test_aviso_de_cierre_con_cinco_dias(
    aviso: str | None, dispuesto: bool, valido: bool
) -> None:
    datos = {
        "estado": "C",
        "fechaCierre": "2026-12-10",
        "resolucionCierre": "CA-2026-10",
        "motivo": "Cierre",
        "fechaAvisoCierre": aviso,
        "cierreDispuestoPorControl": dispuesto,
    }
    if valido:
        PropuestaCierreAgencia.model_validate(datos)
    else:
        with pytest.raises(ValidationError):
            PropuestaCierreAgencia.model_validate(datos)


@pytest.mark.parametrize(
    ("fila", "bloqueos"),
    [
        ({"TipoAgencia": "Matriz"}, 0),
        ({"TipoAgencia": "Ventanilla"}, 2),
        (
            {
                "TipoAgencia": "Ventanilla",
                "ResolucionApertura": "CA-1",
                "PermisoFuncionamiento": "SEPS-1",
            },
            0,
        ),
    ],
)
def test_apertura_exige_resolucion_y_permiso(
    monkeypatch: pytest.MonkeyPatch, fila: dict[str, str], bloqueos: int
) -> None:
    monkeypatch.setattr(repo, "obtener_agencia", lambda *_, **__: fila)
    assert len(service._bloqueos_autorizacion(MagicMock(), "005")) == bloqueos


@pytest.mark.parametrize(
    ("activos", "esperado"),
    [("80000000.01", 1), ("80000000", 2), ("5000000.01", 3), ("1", 5), ("0", 5)],
)
def test_segmento_por_activos(activos: str, esperado: int) -> None:
    limites = [
        (1, Decimal(80_000_000)),
        (2, Decimal(20_000_000)),
        (3, Decimal(5_000_000)),
        (4, Decimal(1_000_000)),
        (5, Decimal(0)),
    ]
    assert segmento.calcular(Decimal(activos), limites) == esperado


def test_quien_baja_de_segmento_sigue_un_anio_con_el_anterior() -> None:
    assert segmento.rige_desde(2027, 3, 2) == date(2027, 6, 1)
    assert segmento.rige_desde(2027, 2, 3) == date(2028, 6, 1)
    assert segmento.rige_desde(2027, None, 3) == date(2027, 6, 1)


def test_matriz_vacia_o_repetida_se_rechaza() -> None:
    fila = {"codigoTransaccion": "Deposito", "permitida": True}
    for actividades in ([], [fila, fila]):
        with pytest.raises(ValidationError):
            MatrizOficina.model_validate(
                {"actividades": actividades, "motivo": "Alta"}
            )
