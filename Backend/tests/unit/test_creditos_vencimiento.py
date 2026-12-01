from datetime import date
from unittest.mock import MagicMock

import pytest

from app.core.tareas.ejecutor import TareaRechazada
from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.creditos import vencimiento


def test_limite_inclusivo_reutiliza_parametro_institucional(monkeypatch):
    conn = MagicMock()
    parametro = MagicMock(return_value=30)
    monkeypatch.setattr(vencimiento.general, "valor", parametro)
    fecha = date(2026, 12, 1)
    assert vencimiento.fecha_limite(conn, fecha) == date(2026, 11, 1)
    parametro.assert_called_once_with(conn, "CRE_VIGENCIA_APROBACION", fecha)
    parametro.return_value = 0
    with pytest.raises(TareaRechazada):
        vencimiento.fecha_limite(conn, fecha)


@pytest.mark.parametrize("versionada", [None, 3])
def test_inicia_en_fecha_vigente_o_usa_la_resolucion_legada(versionada):
    conn = MagicMock()
    conn.execute.return_value.scalar.return_value = versionada
    limite = date(2026, 11, 1)
    vencimiento._candidatas(conn, limite)
    consulta = str(conn.execute.call_args.args[0])
    assert "WITH (UPDLOCK,HOLDLOCK)" in consulta
    assert "Estado='APROBADA'" in consulta
    assert ("InicioVigenciaAprobacion<:limite" in consulta) is (versionada is not None)
    assert conn.execute.call_args.args[1]["limite"] == limite


def test_cambio_y_auditoria_comparten_la_transaccion(monkeypatch):
    conn = MagicMock()
    candidatas = MagicMock(side_effect=[[{"IdSolicitud": 51, "IdAgencia": "002"}], []])
    evento = MagicMock()
    monkeypatch.setattr(vencimiento, "_candidatas", candidatas)
    monkeypatch.setattr(vencimiento, "encolar", evento)
    limite = date(2026, 11, 1)
    contexto = ContextoAuditoria(correlacion="qa-vencimiento", canal="TAREA")
    assert vencimiento.vencer_lote(conn, limite, contexto) == 1
    assert vencimiento.vencer_lote(conn, limite, contexto) == 0
    assert "CreditoSolicitudHistorialEstado" in str(conn.execute.call_args.args[0])
    evento.assert_called_once()
    assert evento.call_args.args[0] is conn
    assert evento.call_args.args[1] == "CRE_APROBACION_VENCIDA"
    assert evento.call_args.args[5] == contexto
    conn.commit.assert_not_called()
