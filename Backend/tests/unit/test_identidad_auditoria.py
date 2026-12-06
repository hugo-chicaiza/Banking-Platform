"""Todo evento de una persona lleva su usuario y su agencia (operativa, asignada o Matriz)."""

from unittest.mock import MagicMock

import pytest

from app.core.security import identidad_auditoria as identidad


@pytest.fixture(autouse=True)
def _matriz(monkeypatch):
    monkeypatch.setattr(identidad, "codigo_matriz", lambda: "001")


def _conn(fila):
    conn = MagicMock()
    conn.execute.return_value.first.return_value = fila
    return conn


def test_busca_el_usuario_por_el_id_de_workos_y_usa_su_agencia_asignada():
    assert identidad.completar(_conn((12, 5)), None, "user_01X", None) == (12, "005")


def test_la_agencia_operativa_manda_sobre_la_asignada():
    assert identidad.completar(_conn((12, 5)), None, "user_01X", "002") == (12, "002")


def test_administrador_sin_agencia_seleccionada_queda_en_su_matriz():
    # AgenciaID = 1 es la Matriz '001'
    assert identidad.completar(_conn((8, 1)), None, "user_01X", None) == (8, "001")


def test_usuario_conocido_sin_agencia_toma_la_asignada():
    assert identidad.completar(_conn((None, 2)), 36, None, None) == (36, "002")


def test_usuario_sin_agencia_asignada_cae_en_la_matriz():
    assert identidad.completar(_conn((9, None)), None, "user_01X", None) == (9, "001")


def test_persona_no_encontrada_se_atribuye_a_la_matriz_sin_inventar_usuario():
    assert identidad.completar(_conn(None), None, "user_01X", None) == (None, "001")


def test_evento_sin_persona_no_se_atribuye_a_ninguna_agencia():
    conn = MagicMock()
    assert identidad.completar(conn, None, None, None) == (None, None)
    assert identidad.completar(conn, None, None, "002") == (None, "002")
    conn.execute.assert_not_called()


def test_si_la_base_falla_el_evento_conserva_lo_que_traia():
    from sqlalchemy.exc import OperationalError

    conn = MagicMock()
    conn.execute.side_effect = OperationalError("x", {}, Exception("caída"))
    assert identidad.completar(conn, 7, "user_01X", "002") == (7, "002")


def test_agencia_operativa_ignora_un_fallo_al_leerla():
    class Falla:
        def agencia(self):
            raise RuntimeError("sin contexto")

    class Ok:
        def agencia(self):
            return "004"

    assert identidad.agencia_operativa(Falla()) is None
    assert identidad.agencia_operativa(Ok()) == "004"
    assert identidad.interno_de(Falla()) is None
