"""CLI-I01 (#928): el débito de un menor solo entra por donde se ve a su tutor."""

from datetime import date
from unittest.mock import MagicMock

import pytest

from app.modules.cuentas import service


@pytest.mark.parametrize(
    ("canal", "movimiento", "rechaza"),
    [
        ("ATM", "D", True),
        ("CANAL_NUEVO", "D", True),
        ("VENT", "D", False),
        ("SIS", "D", False),
        ("ATM", "C", False),
    ],
)
def test_debito_de_menor_segun_canal(
    monkeypatch, canal: str, movimiento: str, rechaza: bool
) -> None:
    monkeypatch.setattr(
        service.transacciones_repo,
        "restricciones_cuenta",
        lambda *_: {
            "IdCliente": 1,
            "TipoCliente": "Natural",
            "FechaNacimiento": date(2016, 1, 1),
        },
    )
    monkeypatch.setattr(service, "alertas_operativas", lambda *_: [])
    monkeypatch.setattr(service, "hoy", lambda: date(2026, 12, 31))
    monkeypatch.setattr(service, "edad_mayoria", lambda *_: 18)
    monkeypatch.setattr(
        service,
        "relacion_vigente",
        lambda *_: {"IdClienteRelacionado": 2, "IdRelacion": 3},
    )

    _, motivos = service.cuenta_operable(MagicMock(), 1, movimiento, canal)

    assert ("MENOR_REQUIERE_REPRESENTANTE" in motivos) is rechaza
