import json
from datetime import date
from unittest.mock import Mock

import pytest

from app.core.security.auth import ROLES
from app.modules.aprobaciones.manejadores import Parametro
from app.modules.aprobaciones.registro import Objetivo
from app.modules.auth.politica_roles import CLAVE
from app.modules.parametros import general


@pytest.mark.parametrize("nulo", [False, True])
def test_e008_prepara_authkit_sin_activar_ni_perder_propiedades(monkeypatch, nulo):
    anterior = {
        "activa": False,
        "recuperar_correo": True,
        "permiso": "seg:roles",
        "politica": {
            "niveles": dict.fromkeys(sorted(ROLES), 1),
            "privilegiados": ["ADMIN"],
            "incompatibles": [["ADMIN", "CAJERO"]],
            **({"excepcion_authkit": None} if nulo else {}),
        },
    }
    fila = {
        "IdParametroValor": 17,
        "IdAgencia": None,
        "Estado": "A",
        "Valor": json.dumps(anterior),
        "VigenciaDesde": date(2026, 12, 1),
        "VigenciaHasta": None,
    }
    definicion = {
        "IdParametro": 8,
        "Estado": "A",
        "TipoDato": "Texto",
        "EsSensible": True,
    }
    monkeypatch.setattr(general, "definicion", Mock(return_value=definicion))
    monkeypatch.setattr(general, "historial", Mock(return_value=[fila]))
    propuesta = json.loads(fila["Valor"])
    propuesta["politica"]["excepcion_authkit"] = ["CAJERO"]
    contenido = {
        "valor": json.dumps(propuesta, separators=(",", ":")),
        "vigenciaDesde": "2026-12-31",
    }
    conn = Mock()
    objetivo = Objetivo("Parametro", CLAVE, None)
    manejador = Parametro()
    plan = manejador.preparar(conn, objetivo, contenido, date(2026, 12, 30))
    assert plan.antes["valores"][0]["valor"] == fila["Valor"]
    conn.execute.assert_not_called()

    def ejecutar(sql, params):
        resultado = Mock()
        resultado.mappings.return_value.first.return_value = (
            fila if "SELECT TOP(1)" in str(sql) else None
        )
        resultado.scalar.return_value = None
        resultado.scalar_one.return_value = 18
        return resultado

    conn.execute.side_effect = ejecutar
    manejador.aplicar(conn, objetivo, plan.contenido, "user_prueba", 42)
    escrituras = [
        parametros
        for (sql, parametros), _ in conn.execute.call_args_list
        if str(sql).strip().startswith(("INSERT", "UPDATE"))
    ]
    cierre, alta, enlace = escrituras
    assert cierre == {"hasta": date(2026, 12, 30), "id": 17}
    assert alta["id"] == 8 and alta["solicitud"] == 42 and alta["agencia"] is None
    assert json.loads(alta["valor"]) == propuesta
    assert enlace == {"id": 18, "anterior": 17, "hasta": None}
