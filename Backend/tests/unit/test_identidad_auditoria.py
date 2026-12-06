"""Todo evento de una persona lleva su usuario y su agencia (operativa, asignada o Matriz)."""

from unittest.mock import MagicMock

import pytest

from app.core.security import identidad_auditoria as identidad


@pytest.fixture(autouse=True)
def _matriz(monkeypatch):
    monkeypatch.setattr(identidad, "codigo_matriz", lambda: "001")


def _conn(fila):
    conn = MagicMock()
    # (UsuarioID, AgenciaID asignada, agencia del contexto de la sesión)
    if fila is not None and len(fila) == 2:
        fila = (*fila, None)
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


def test_usa_la_agencia_del_contexto_de_la_sesion_con_una_sola_consulta():
    conn = _conn((12, 5, "004"))
    assert identidad.completar(conn, None, "user_01X", None, "sid_1") == (12, "004")
    conn.execute.assert_called_once()
    assert conn.execute.call_args.args[1]["sesion"] == identidad._hash_sesion("sid_1")


def test_sin_sesion_no_hay_contexto():
    conn = _conn((12, 5, None))
    assert identidad.completar(conn, None, "user_01X", None) == (12, "005")
    assert conn.execute.call_args.args[1]["sesion"] is None


def test_el_sistema_es_el_usuario_sys_en_la_matriz():
    # sys no tiene AgenciaID: su agencia es la Matriz
    conn = _conn((40, None, None))
    assert identidad.completar(conn, None, identidad.SUJETO_SISTEMA, None) == (
        40,
        "001",
    )
    assert conn.execute.call_args.args[1]["sujeto"] == "sys"
