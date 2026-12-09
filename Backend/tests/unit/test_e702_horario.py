"""E7-02: horario de atención para abrir la caja (sin BD; horarios ficticios)."""

from datetime import date, datetime, time
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.core.api.errors import problema
from app.modules.caja import horario
from app.modules.parametros import horarios, tipos

MIERCOLES = date(2026, 12, 9)


@pytest.mark.parametrize(
    ("valor", "esperado"),
    [
        ("CERRADO", []),
        ("08:00-12:00", [(time(8), time(12))]),
        ("08:00-12:00,12:00-17:30", [(time(8), time(12)), (time(12), time(17, 30))]),
    ],
)
def test_lee_horarios(valor: str, esperado: list) -> None:
    assert horarios.leer(valor) == esperado


@pytest.mark.parametrize(
    "valor",
    [
        "",
        "cerrado",
        "8:00-12:00",
        "08:00-24:00",
        "12:00-08:00",
        "08:00-08:00",
        "08:00-12:00,11:00-13:00",
        "14:00-17:00,08:00-12:00",
        "08:00-12:00, 14:00-17:00",
        "٠٨:00-12:00",
        None,
    ],
)
def test_rechaza_horarios_mal_escritos(valor: object) -> None:
    with pytest.raises((ValueError, TypeError)):
        horarios.leer(valor)


@pytest.mark.parametrize(
    "valor",
    [
        "2026-12-09 CERRADO",
        ["2026-12-09"],
        ["2026-02-30 CERRADO"],
        ["20261209 CERRADO"],
        ["2026-12-09 CERRADO", "2026-12-09 08:00-10:00"],
    ],
)
def test_rechaza_excepciones_mal_escritas(valor: object) -> None:
    with pytest.raises((ValueError, TypeError)):
        horarios.leer_excepciones(valor)


@pytest.mark.parametrize(
    ("clave", "tipo", "bueno", "malo"),
    [
        ("CAJ_HORARIO_LUNES", "Texto", "08:00-12:00", "8 a 12"),
        (
            "CAJ_HORARIO_EXCEPCIONES",
            "Lista",
            '["2026-12-24 08:00-10:00"]',
            '["mañana CERRADO"]',
        ),
    ],
)
def test_la_administracion_rechaza_el_valor_al_guardarlo(
    clave: str, tipo: str, bueno: str, malo: str
) -> None:
    definicion = {"Clave": clave, "TipoDato": tipo}
    tipos.convertir(definicion, bueno)
    with pytest.raises(HTTPException) as error:
        tipos.convertir(definicion, malo)
    assert error.value.status_code == 422
    tipos.convertir({**definicion, "Clave": "OTRA_CLAVE"}, malo)


class Config:
    """Parámetros por (clave, agencia); como E0-09, sin valor de agencia rige el global."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.valores: dict[tuple[str, str | None], Any] = {
            (horario.FUNCION, None): True
        }
        self.dia: dict[str, Any] | None = {"es_feriado": False}
        self.feriado_local = False
        monkeypatch.setattr(horario.general, "valor", self.valor)
        monkeypatch.setattr(
            horario.contabilidad, "obtener_por_fecha", lambda *_: self.dia
        )
        monkeypatch.setattr(
            horario.feriados, "es_feriado_local", lambda *_: self.feriado_local
        )

    def valor(self, _conn: Any, clave: str, _fecha: date, agencia: str | None) -> Any:
        for alcance in (agencia, None):
            if (clave, alcance) in self.valores:
                valor = self.valores[clave, alcance]
                if isinstance(valor, Exception):
                    raise valor
                return valor
        raise problema(404, "VALOR_NO_DISPONIBLE", "Prueba.")

    def abrir(self, hora: time = time(9), fecha: date = MIERCOLES) -> str | None:
        try:
            horario.exigir(MagicMock(), "001", datetime.combine(fecha, hora))
        except HTTPException as error:
            assert error.status_code == 409
            detalle: Any = error.detail
            return detalle["code"]
        return None


@pytest.fixture
def config(monkeypatch: pytest.MonkeyPatch) -> Config:
    return Config(monkeypatch)


@pytest.mark.parametrize(
    ("hora", "esperado"),
    [
        (time(7, 59, 59), "FUERA_DE_HORARIO"),
        (time(8), None),
        (time(11, 59, 59), None),
        (time(12), "FUERA_DE_HORARIO"),
        (time(14), None),
        (time(17), "FUERA_DE_HORARIO"),
    ],
)
def test_limites_del_horario(config: Config, hora: time, esperado: str | None) -> None:
    config.valores["CAJ_HORARIO_MIERCOLES", None] = "08:00-12:00,14:00-17:00"
    assert config.abrir(hora) == esperado


@pytest.mark.parametrize("apagada", [False, None])
def test_apagada_no_restringe_ni_consulta_horarios(
    config: Config, apagada: bool | None
) -> None:
    config.valores = {} if apagada is None else {(horario.FUNCION, None): apagada}
    config.dia = None
    assert config.abrir(time(3)) is None


def test_encendida_solo_en_otra_agencia(config: Config) -> None:
    config.valores = {(horario.FUNCION, "002"): True}
    assert config.abrir(time(3)) is None


def test_encendida_sin_horario_no_abre(config: Config) -> None:
    assert config.abrir() == "HORARIO_NO_CONFIGURADO"
    config.valores["CAJ_HORARIO_MIERCOLES", None] = problema(422, "X", "Dañado.")
    assert config.abrir() == "HORARIO_NO_CONFIGURADO"


def test_un_error_de_lectura_no_se_confunde_con_apagada(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    error = HTTPException(503)
    monkeypatch.setattr(
        horario.general, "verificar_funcion", MagicMock(side_effect=error)
    )
    with pytest.raises(HTTPException) as capturado:
        horario.exigir(MagicMock(), "001", datetime(2026, 12, 9, 9))
    assert capturado.value is error


def test_un_error_al_leer_el_horario_se_propaga(config: Config) -> None:
    error = HTTPException(503)
    config.valores["CAJ_HORARIO_MIERCOLES", None] = error
    with pytest.raises(HTTPException) as capturado:
        horario.exigir(MagicMock(), "001", datetime(2026, 12, 9, 9))
    assert capturado.value is error


def test_el_horario_de_la_agencia_prevalece(config: Config) -> None:
    config.valores["CAJ_HORARIO_MIERCOLES", None] = "08:00-17:00"
    config.valores["CAJ_HORARIO_MIERCOLES", "001"] = "10:00-17:00"
    assert config.abrir() == "FUERA_DE_HORARIO"


@pytest.mark.parametrize(
    ("fecha", "clave"),
    [(date(2026, 12, 12), "SABADO"), (date(2026, 12, 13), "DOMINGO")],
)
def test_fin_de_semana(config: Config, fecha: date, clave: str) -> None:
    config.valores[f"CAJ_HORARIO_{clave}", None] = "CERRADO"
    assert config.abrir(fecha=fecha) == "FUERA_DE_HORARIO"
    config.valores[f"CAJ_HORARIO_{clave}", "001"] = "08:00-12:00"
    assert config.abrir(fecha=fecha) is None


@pytest.mark.parametrize("local", [False, True])
def test_feriado(config: Config, local: bool) -> None:
    config.valores["CAJ_HORARIO_MIERCOLES", None] = "08:00-17:00"
    config.valores["CAJ_HORARIO_FERIADO", None] = "CERRADO"
    assert config.abrir() is None
    config.dia, config.feriado_local = {"es_feriado": not local}, local
    assert config.abrir() == "FUERA_DE_HORARIO"


def test_fecha_fuera_del_calendario(config: Config) -> None:
    config.valores["CAJ_HORARIO_MIERCOLES", None] = "08:00-17:00"
    config.dia = None
    assert config.abrir() == "CALENDARIO_SIN_FECHA"


def test_excepciones(config: Config) -> None:
    clave = "CAJ_HORARIO_EXCEPCIONES"
    config.valores["CAJ_HORARIO_MIERCOLES", None] = "08:00-17:00"
    config.valores[clave, None] = ["2026-12-09 CERRADO"]
    assert config.abrir() == "FUERA_DE_HORARIO"
    # La lista de la agencia no tiene la fecha: sigue rigiendo la institucional.
    config.valores[clave, "001"] = ["2026-12-10 08:00-17:00"]
    assert config.abrir() == "FUERA_DE_HORARIO"
    config.valores[clave, "001"] = ["2026-12-09 08:00-10:00"]
    assert config.abrir() is None
    # La excepción también prevalece sobre un feriado.
    config.dia = {"es_feriado": True}
    assert config.abrir() is None
