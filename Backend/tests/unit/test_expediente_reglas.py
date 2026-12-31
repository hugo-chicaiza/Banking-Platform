"""GOB-I01 (#1020) · Reglas puras del expediente."""

from datetime import date
from unittest.mock import MagicMock

import pytest
from sqlalchemy.exc import OperationalError

from app.modules.organizacion import expediente
from app.modules.organizacion import expediente_reglas as reglas

HOY = date(2026, 12, 30)


def _impide(codigo: str, hecho: date, gravedad: str | None = None) -> bool:
    return reglas.impide(reglas.Respuesta(codigo, True, hecho, gravedad), HOY)


@pytest.mark.parametrize(
    ("codigo", "dentro", "fuera", "gravedad"),
    [
        ("DestituidoCooperativa", date(2022, 12, 31), date(2022, 12, 30), None),
        ("CastigoCartera", date(2021, 12, 31), date(2021, 12, 30), None),
        ("RemocionControl", date(2021, 12, 31), date(2021, 12, 30), None),
        ("CondenaCumplida", date(2021, 12, 31), date(2021, 12, 30), None),
        ("LiquidacionForzosa", date(2021, 12, 31), date(2021, 12, 30), None),
        ("EntidadLiquidada", date(2021, 12, 31), date(2021, 12, 30), None),
        ("EmpresaQuiebra", date(2021, 12, 31), date(2021, 12, 30), None),
        ("RemovidoSeps", date(2021, 12, 31), date(2021, 12, 30), None),
        ("Proveedor", date(2024, 12, 31), date(2024, 12, 30), None),
        ("SancionSeps", date(2021, 12, 31), date(2021, 12, 30), "MuyGrave"),
        ("SancionSeps", date(2023, 12, 31), date(2023, 12, 30), "Grave"),
        ("SancionSeps", date(2026, 7, 1), date(2026, 6, 30), "Leve"),
    ],
)
def test_cada_impedimento_bloquea_solo_dentro_de_su_ventana(
    codigo, dentro, fuera, gravedad
):
    assert _impide(codigo, dentro, gravedad)
    assert not _impide(codigo, fuera, gravedad)


@pytest.mark.parametrize(
    "codigo",
    ["Litigio", "EnExclusion", "DeudaFirme", "MoraSistemaFinanciero", "Candidato"],
)
def test_sin_ventana_bloquea_por_antiguo_que_sea(codigo):
    assert _impide(codigo, date(1, 1, 1))
    assert not reglas.impide(reglas.Respuesta(codigo, False), HOY)


def test_una_ventana_de_meses_desde_fin_de_mes():
    r = reglas.Respuesta("SancionSeps", True, date(2026, 8, 31), "Leve")
    assert reglas.impide(r, date(2027, 2, 27))
    assert not reglas.impide(r, date(2027, 2, 28))


def test_cada_cargo_y_comite_tiene_sus_preguntas():
    vocal, gerente = set(reglas.codigos("Vocal")), set(reglas.codigos("Gerente"))
    assert vocal - gerente == {
        "EntidadLiquidada",
        "EmpresaQuiebra",
        "RemovidoSeps",
        "SancionSeps",
        "Proveedor",
    }
    assert reglas.codigos("GerenteSubrogante") == reglas.codigos("Gerente")
    propias = [
        "EnExclusion",
        "Litigio",
        "VinculoContractual",
        "ProhibicionEstatutaria",
        "IncapacidadLegal",
        "DestituidoCooperativa",
    ]
    assert reglas.codigos("Representante") == [
        *propias,
        "ParienteDirectivo",
        "ParienteEmpleado",
    ]
    assert "ParienteDirectivo" in vocal & gerente
    assert "ParienteEmpleado" not in vocal | gerente
    elecciones = reglas.codigos(tipo_comite="Elecciones")
    assert elecciones == [
        "Candidato",
        "ParienteDeCandidato",
        "ConyugeDeDirectivo",
        *propias,
    ]
    assert reglas.codigos("Control", "Control") == [
        "DestituidoCooperativa",
        "ConflictoInteres",
        "ParienteDirectivo",
    ]
    assert reglas.codigos(tipo_comite="Educacion") == [
        "DestituidoCooperativa",
        "ConflictoInteres",
    ]


def test_una_declaracion_responde_todo_y_una_sola_vez():
    codigos = ["Litigio", "SancionSeps"]

    def valida(*respuestas) -> str | None:
        return reglas.validar_respuestas(respuestas, codigos, HOY)

    litigio = reglas.Respuesta("Litigio", False)
    sancion = reglas.Respuesta("SancionSeps", True, HOY, "Leve")
    assert valida(litigio, sancion) is None
    for malas in (
        (litigio,),
        (litigio, litigio, sancion),
        (litigio, sancion, reglas.Respuesta("Proveedor", False)),
        (litigio, reglas.Respuesta("SancionSeps", True, HOY)),
        (litigio, reglas.Respuesta("SancionSeps", True, None, "Leve")),
        (litigio, reglas.Respuesta("SancionSeps", True, date(2027, 1, 1), "Leve")),
        (reglas.Respuesta("Litigio", True, HOY, "Leve"), sancion),
        (reglas.Respuesta("Litigio", False, HOY), sancion),
    ):
        assert valida(*malas)


@pytest.mark.parametrize(
    ("vinculo", "grado", "cercano"),
    [
        ("Consanguinidad", 4, True),
        ("Consanguinidad", 5, False),
        ("Afinidad", 2, True),
        ("Afinidad", 3, False),
        ("Conyuge", None, True),
        ("Conviviente", None, True),
    ],
)
def test_hasta_que_grado_cuenta_el_parentesco(vinculo, grado, cercano):
    assert reglas.parentesco_cercano(vinculo, grado) is cercano


def test_segmento_5_y_autorizacion_entre_vocales():
    assert not reglas.parentesco_alcanza("Vocal", "Gerente", 5)
    assert not reglas.parentesco_alcanza("GerenteSubrogante", "Vocal", 5)
    assert reglas.parentesco_alcanza("Vocal", "Gerente", 4)
    assert reglas.parentesco_alcanza("Vocal", "Vocal", 5)
    assert reglas.parentesco_alcanza("Representante", "Gerente", 5)
    assert reglas.admite_autorizacion("Vocal", "Vocal")
    assert not reglas.admite_autorizacion("Vocal", "Gerente")


@pytest.mark.parametrize(
    ("segmento", "horas"), [(1, 60), (2, 40), (3, 40), (4, 20), (5, 20), (None, 20)]
)
def test_horas_de_capacitacion_por_segmento(segmento, horas):
    def faltan(cursadas: int) -> list[str]:
        curso = reglas.Papel("Capacitacion", date(2023, 12, 30), cursadas)
        papeles = [curso, *(reglas.Papel(c, HOY) for c in reglas.PAPELES_VOCAL)]
        return [c for c, _ in reglas.papeles_faltantes("Vocal", segmento, papeles, HOY)]

    assert faltan(horas) == []
    assert faltan(horas - 1) == ["CAPACITACION_INSUFICIENTE"]


def test_un_curso_de_hace_mas_de_tres_anios_no_cuenta():
    viejo = reglas.Papel("Capacitacion", date(2023, 12, 29), 100)
    assert reglas.horas_constantes([viejo], HOY) == 0
    # Ni lo posterior a la referencia, ni fallo en los primeros años del calendario
    assert reglas.horas_constantes([viejo], date(2023, 12, 28)) == 0
    antiguo = reglas.Papel("Capacitacion", date(1, 1, 1), 5)
    assert reglas.horas_constantes([antiguo], date(1, 1, 1)) == 5


def test_papeles_por_cargo_y_segmento():
    def clases(cargo: str, segmento: int) -> int:
        faltan = reglas.papeles_faltantes(cargo, segmento, [], HOY)
        return sum(c == "DOCUMENTO_FALTANTE" for c, _ in faltan)

    assert [clases("Vocal", s) for s in (1, 2, 3, 4, 5)] == [6, 6, 6, 0, 0]
    assert clases("Representante", 1) == 0
    assert reglas.papeles_faltantes("Gerente", 1, [], HOY) == []


def test_antiguedad_rige_la_mayor():
    assert reglas.antiguedad_exigida(None) == 2
    assert reglas.antiguedad_exigida(0) == 2
    assert reglas.antiguedad_exigida(5) == 5
    assert reglas.con_antiguedad(date(2024, 12, 30), HOY, 2)
    assert not reglas.con_antiguedad(date(2024, 12, 31), HOY, 2)
    assert not reglas.con_antiguedad(None, HOY, 2)


@pytest.mark.parametrize(
    ("segmento", "minimos"),
    [
        (1, {9: 5, 7: 4, 5: 3, 3: 2, 1: 1}),
        (2, {9: 5, 7: 4, 5: 3, 3: 2}),
        (3, {9: 4, 7: 3, 5: 2, 3: 2}),
        (4, {9: 2, 5: 2, 1: 1}),
        (5, {9: 0}),
        (None, {9: 0}),
    ],
)
def test_minimo_de_titulados(segmento, minimos):
    assert {n: reglas.titulados_minimos(n, segmento) for n in minimos} == minimos


def test_cuando_ya_no_se_puede_llegar_al_minimo():
    assert not reglas.titulados_imposibles(5, 3, 2)
    assert reglas.titulados_imposibles(5, 3, 3)


def test_el_titulo_afin():
    otro = [reglas.Papel("Titulo", HOY, afin=False)]
    assert reglas.tiene_titulo(otro) and not reglas.tiene_titulo(otro, afin=True)
    assert reglas.tiene_titulo([reglas.Papel("Titulo", HOY, afin=True)], afin=True)
    assert not reglas.tiene_titulo([])


def test_proveedor_se_cuenta_desde_la_eleccion():
    r = reglas.Respuesta("Proveedor", True, date(2024, 6, 1))
    assert reglas.impide(r, HOY, date(2026, 1, 10))
    assert not reglas.impide(r, HOY, date(2026, 6, 1))
    assert not reglas.impide(r, HOY)


def test_la_declaracion_sirve_seis_meses():
    assert reglas.declaracion_vigente(date(2026, 6, 30), HOY)
    assert not reglas.declaracion_vigente(date(2026, 6, 29), HOY)


@pytest.mark.parametrize("codigo", sorted(reglas.SIN_FECHA))
def test_las_condiciones_actuales_no_piden_fecha(codigo):
    r = reglas.Respuesta(codigo, True)
    assert reglas.validar_respuestas([r], [codigo], HOY) is None
    assert reglas.impide(r, HOY)


def test_al_provisional_se_le_pide_su_designacion_y_no_la_eleccion():
    faltan = reglas.papeles_faltantes("Vocal", 1, [], HOY, True)
    detalles = [d for c, d in faltan if c == "DOCUMENTO_FALTANTE"]
    assert "acta de designación de directivos" in detalles
    assert not {"convocatoria", "acta de elección"} & set(detalles)


def test_un_fallo_al_calcular_el_aviso_no_da_por_fallido_lo_ya_guardado(monkeypatch):
    def falla(_conn):
        raise OperationalError("SELECT 1", {}, Exception("sin conexión"))

    monkeypatch.setattr(expediente, "_conocer", falla)
    avisos = expediente.avisos_de_impedimento(MagicMock(), [7, 9])
    assert [(a.codigo, a.id_miembro) for a in avisos] == [
        ("IMPEDIMENTO_NO_COMPROBADO", 7),
        ("IMPEDIMENTO_NO_COMPROBADO", 9),
    ]
