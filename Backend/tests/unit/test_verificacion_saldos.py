"""E4-08 (#386): comparación nocturna de saldos contables y su corrección."""

from contextlib import nullcontext
from decimal import Decimal
from unittest.mock import MagicMock, Mock

import pytest

from app.modules.contabilidad import verificacion_saldos as vs

D = Decimal
# IdCuentaContable, CodigoCuenta, Estado, Saldo, SaldoLineas
IGUAL = (1, "1101", True, D("50.00"), D("50.00"))
DISTINTA = (2, "110105", True, D("273625.63"), D("120200.00"))
INACTIVA_EN_CERO = (3, "1402", False, D("8.00"), D("0.00"))
INACTIVA_CON_LINEAS = (4, "1404", False, D("0.00"), D("9.00"))


class _Conn:
    def __init__(self, filas):
        self.filas, self.cambios = filas, []

    def execute(self, sql, params=None):
        if "UPDATE Contabilidad.CuentasContables" in str(sql):
            self.cambios.append(params)
        return Mock(all=lambda: self.filas)


@pytest.fixture
def armar(monkeypatch):
    def _armar(*filas):
        conn = _Conn(list(filas))
        orden = Mock()
        orden.bloqueo = Mock()
        monkeypatch.setattr(vs, "bloquear_contabilizacion", orden.bloqueo)
        engine = MagicMock()
        engine.begin.side_effect = lambda: nullcontext(conn)
        monkeypatch.setattr(vs, "get_engine", lambda base: engine)
        evento, encolado = Mock(), Mock()
        monkeypatch.setattr(vs.audit, "registrar_en_transaccion", evento)
        monkeypatch.setattr(vs, "encolar_evento", encolado)
        monkeypatch.setattr(vs, "_usuario_activo", lambda sujeto: sujeto == "user_1")
        return conn, orden.bloqueo, evento, encolado

    return _armar


def test_sin_diferencias_no_reporta(armar):
    _, bloqueo, evento, _ = armar(IGUAL)

    conteo = vs.ejecutar()

    assert (conteo.procesados, conteo.modificados, conteo.errores) == (1, 0, 0)
    bloqueo.assert_called_once()
    evento.assert_not_called()


def test_reporta_la_cuenta_y_la_diferencia_sin_corregir(armar):
    conn, _, evento, _ = armar(IGUAL, DISTINTA)

    conteo = vs.ejecutar()

    assert (conteo.procesados, conteo.modificados, conteo.errores) == (2, 0, 1)
    assert conn.cambios == []
    (registrado,) = [c.args[1] for c in evento.call_args_list]
    assert registrado.accion == "CON_SALDO_DIFERENCIA"
    assert registrado.id_registro == "2"
    assert registrado.cambios == {
        "codigoCuenta": "110105",
        "saldoGuardado": "273625.63",
        "saldoLineas": "120200.00",
        "diferencia": "153425.63",
    }


def test_corregir_iguala_el_saldo_y_audita_antes_y_despues(armar):
    conn, bloqueo, _, encolado = armar(IGUAL, DISTINTA, INACTIVA_EN_CERO)

    corregidas = vs.corregir(conn, "user_1", "Carga inicial")

    bloqueo.assert_called_once_with(conn)
    assert [d.codigo for d in corregidas] == ["110105", "1402"]
    assert conn.cambios == [
        {"saldo": D("120200.00"), "id": 2},
        {"saldo": D("0.00"), "id": 3},
    ]
    datos = encolado.call_args_list[0].kwargs
    assert (datos["codigo"], datos["sujeto"]) == ("CON_SALDO_CORREGIDO", "user_1")
    assert datos["cambios"]["antes"] == {"saldo": "273625.63"}
    assert datos["cambios"]["despues"] == {"saldo": "120200.00"}
    assert datos["cambios"]["motivo"] == "Carga inicial"


def test_cuenta_inactiva_con_lineas_detiene_todo(armar):
    conn, _, _, encolado = armar(DISTINTA, INACTIVA_CON_LINEAS)

    with pytest.raises(vs.CorreccionRechazada, match="1404"):
        vs.corregir(conn, "user_1", "Carga inicial")

    assert conn.cambios == []
    encolado.assert_not_called()


def test_comando_solo_muestra_si_no_se_pide_aplicar(armar, capsys):
    conn, _, _, encolado = armar(DISTINTA)

    assert vs.main(["--por", "user_1", "--motivo", "Revisión"]) == 0

    salida = capsys.readouterr().out
    assert "110105: 273625.63 -> 120200.00" in salida
    assert "por corregir: 1" in salida
    assert conn.cambios == []
    encolado.assert_not_called()


def test_comando_aplica(armar, capsys):
    conn, _, _, encolado = armar(DISTINTA)

    assert vs.main(["--por", "user_1", "--motivo", "Revisión", "--aplicar"]) == 0

    assert "corregidas: 1" in capsys.readouterr().out
    assert len(conn.cambios) == 1
    encolado.assert_called_once()


@pytest.mark.parametrize(("por", "motivo"), [("user_1", "  "), ("otro", "Revisión")])
def test_comando_exige_motivo_y_usuario_activo(armar, por, motivo):
    conn, bloqueo, _, _ = armar(DISTINTA)

    assert vs.main(["--por", por, "--motivo", motivo, "--aplicar"]) == 1

    bloqueo.assert_not_called()
    assert conn.cambios == []
