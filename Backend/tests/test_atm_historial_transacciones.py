"""E10-02/E10-E: historial de estados y transacciones del terminal para el personal."""
# pyright: reportArgumentType=false, reportCallIssue=false, reportIndexIssue=false, reportOptionalSubscript=false

from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.core.security.auth import Usuario
from app.modules.atm import historial_estados, transacciones_personal
from app.modules.atm import terminales_service as svc


def _usuario(agencias=("001",)) -> Usuario:
    return Usuario(
        "u", "s", None, "A", "a@x.invalid", ("SUPERVISOR",), (), id_agencias=agencias
    )


class _Res:
    def __init__(self, filas=None, escalar=0):
        self._f, self._e = filas or [], escalar

    def mappings(self):
        return self

    def all(self):
        return self._f

    def __iter__(self):
        return iter(self._f)

    def scalar_one(self):
        return self._e


def test_historial_lee_solo_cambios_de_estado_del_terminal():
    visto = {}

    def ejecutar(sql, params):
        visto.update(sql=str(sql), params=params)
        return _Res(
            [
                {
                    "fecha_hora_utc": datetime(2026, 12, 15, 10),
                    "usuario_id": 4,
                    "nombre_usuario": "Ana Paz",
                    "anterior": "A",
                    "nuevo": "M",
                    "motivo": "revisión",
                }
            ]
        )

    r = historial_estados.listar(SimpleNamespace(execute=ejecutar), 7)
    assert visto["params"] == {"id": "7"}
    assert "ATM_TERMINAL_EDITADO" in visto["sql"] and "$.nuevo" in visto["sql"]
    assert (r[0].anterior, r[0].nuevo, r[0].motivo) == ("A", "M", "revisión")


def test_historial_respeta_alcance_de_agencia(monkeypatch):
    terminal = {"id_agencia": "002", "estado": "A"}
    monkeypatch.setattr(svc.repo, "obtener", lambda c, i, bloquear=False: terminal)
    llamado = []
    monkeypatch.setattr(svc.historial, "listar", lambda s, i: llamado.append(i) or [])
    with pytest.raises(HTTPException) as e:
        svc.historial_estados(None, None, _usuario(), 1)
    assert e.value.status_code == 403 and llamado == []


def test_transacciones_solo_enmascaradas_y_sin_consultas():
    sqls = []

    def ejecutar(sql, params):
        sqls.append((str(sql), params))
        if "COUNT" in str(sql):
            return _Res(escalar=1)
        return _Res(
            [
                {
                    "IdTransaccion": 9,
                    "NumeroComprobante": "C-1 ",
                    "TipoTransaccion": "Retiro",
                    "TipoOperacion": "Normal",
                    "Estado": "Completada",
                    "Monto": Decimal("40.00"),
                    "Ultimos4": "1234",
                    "CodigoRespuesta": "00",
                    "IdTransaccionRelacionada": None,
                    "FechaHoraSistema": datetime(2026, 12, 15, 9),
                }
            ]
        )

    pagina = transacciones_personal.listar(
        SimpleNamespace(execute=ejecutar), 7, None, None, "Retiro", None, 2, 10
    )
    assert pagina.total == 1 and pagina.items[0].tarjeta == "****1234"
    dump = pagina.model_dump_json(by_alias=True)
    assert "numeroTarjeta" not in dump and "hash" not in dump.lower()
    for sql, _ in sqls:
        assert "HashNumeroTarjeta" not in sql and "TokenTarjeta" not in sql
        assert "'Consulta'" in sql
    assert sqls[1][1]["fila"] == 10 and sqls[1][1]["limite"] == 10


def test_transacciones_respeta_alcance(monkeypatch):
    monkeypatch.setattr(
        svc.repo, "obtener", lambda c, i, bloquear=False: {"id_agencia": "002"}
    )
    with pytest.raises(HTTPException) as e:
        svc.transacciones(None, _usuario(), 1, None, None, None, None, 1, 20)
    assert e.value.status_code == 403
