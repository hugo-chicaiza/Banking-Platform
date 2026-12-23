from datetime import date, datetime
from decimal import Decimal
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.modules.creditos import provision
from app.modules.creditos.configuracion_schemas import Categoria
from app.modules.creditos.devengo import BaseDevengo
from app.modules.creditos.provision import ProvisionMes, calcular

CATEGORIAS = [
    Categoria(
        dias_desde=0, dias_hasta=30, categoria="A1", porcentaje_provision=Decimal(1)
    ),
    Categoria(
        dias_desde=31, dias_hasta=60, categoria="B1", porcentaje_provision=Decimal(10)
    ),
    Categoria(dias_desde=61, categoria="C1", porcentaje_provision=Decimal(30)),
]


@pytest.mark.parametrize(
    ("actual", "anterior", "aumento", "liberacion", "recuperacion"),
    [(20, 50, 30, 0, 0), (50, 50, 0, 0, 0), (10, 120, 0, 10, 20)],
)
def test_cuarenta_dias_califica_y_calcula_solo_la_diferencia(
    actual: int, anterior: int, aumento: int, liberacion: int, recuperacion: int
) -> None:
    assert calcular(
        capital=Decimal(1000),
        dias_mora=40,
        categorias=CATEGORIAS,
        provision_ejercicio=Decimal(actual),
        provision_anteriores=Decimal(anterior),
    ) == ProvisionMes(
        "B1",
        Decimal(10),
        Decimal(100),
        Decimal(aumento),
        Decimal(liberacion),
        Decimal(recuperacion),
    )


@pytest.mark.parametrize("categorias", [[], [CATEGORIAS[1], CATEGORIAS[1]]])
def test_detiene_calificacion_si_falta_una_categoria_inequivoca(
    categorias: list[Categoria],
) -> None:
    with pytest.raises(HTTPException, match="CATEGORIA_RIESGO_NO_DETERMINADA"):
        calcular(
            capital=Decimal(1000),
            dias_mora=40,
            categorias=categorias,
            provision_ejercicio=Decimal(0),
            provision_anteriores=Decimal(0),
        )


@pytest.mark.parametrize(
    ("previa", "dias", "recuperacion", "categoria", "aumento", "rebaja"),
    [
        ("C1", 0, False, "C1", 0, 0),
        ("C1", 0, True, "B1", 0, 200),
        ("B1", 0, True, "A1", 0, 90),
        ("A1", 61, False, "C1", 290, 0),
    ],
)
def test_credito_revisado_no_mejora_sin_evidencia_y_solo_avanza_un_nivel(
    previa, dias, recuperacion, categoria, aumento, rebaja
):
    porcentaje = next(
        f.porcentaje_provision for f in CATEGORIAS if f.categoria == previa
    )
    resultado = calcular(
        capital=Decimal(1000),
        dias_mora=dias,
        categorias=CATEGORIAS,
        provision_ejercicio=porcentaje * 10,
        provision_anteriores=Decimal(0),
        categoria_previa=previa,
        recuperacion_acreditada=recuperacion,
    )
    assert resultado.categoria == categoria
    assert resultado.aumento == Decimal(aumento)
    assert resultado.liberar_ejercicio == Decimal(rebaja)


def test_credito_revisado_bloquea_si_el_catalogo_no_reconoce_categoria_historica():
    with pytest.raises(HTTPException, match="CATEGORIA_RIESGO_HISTORICA_NO_CONCILIADA"):
        calcular(
            capital=Decimal(1000),
            dias_mora=0,
            categorias=CATEGORIAS,
            provision_ejercicio=Decimal(0),
            provision_anteriores=Decimal(0),
            categoria_previa="C2",
        )


def test_rebaja_separa_ejercicios_en_el_mismo_asiento(monkeypatch) -> None:
    conn = Mock()
    conn.execute.return_value.scalar_one_or_none.return_value = 3
    monkeypatch.setattr(
        provision,
        "cuenta_contable",
        lambda _conn, _subproducto, rol, _fecha, **_: {
            "PROVISION": 1,
            "GASTO_PROVISION": 2,
        }[rol],
    )
    monkeypatch.setattr(
        provision.repository,
        "cuenta_para_plantilla",
        lambda _conn, cuenta: {
            "CodigoCuenta": {1: "149910", 2: "440220", 3: "560410"}[cuenta]
        },
    )
    asentar = Mock(return_value=197)
    monkeypatch.setattr(provision, "_asentar", asentar)
    base = BaseDevengo(7, "001", 4, "ORIGINAL", Decimal(1000), Decimal("0.16"))
    assert (
        provision.contabilizar_diferencia(
            conn,
            base=base,
            fecha=date(2026, 12, 31),
            id_fecha=91,
            instante=datetime(2026, 12, 31, 16),
            actor=25,
            resultado=ProvisionMes(
                "B1", Decimal(10), Decimal(100), Decimal(0), Decimal(10), Decimal(20)
            ),
        )
        == 197
    )
    assert asentar.call_args.args[2] == {
        ("DEBITO", 1): Decimal(30),
        ("CREDITO", 2): Decimal(10),
        ("CREDITO", 3): Decimal(20),
    }
