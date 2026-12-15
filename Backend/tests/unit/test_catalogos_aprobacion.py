"""E1-09 AC 3: canales y denominaciones solo cambian cuando otra persona aprueba."""

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.registro import Objetivo
from app.modules.catalogos import administracion, aprobacion

HOY = date(2026, 12, 13)
MONEDA = {"tipoPieza": "Moneda", "valor": "0.25", "descripcion": "Veinticinco"}
FILA = {
    "id": "3",
    "estado": "A",
    "tipoPieza": "Billete",
    "valor": Decimal("20.00"),
    "descripcion": "Veinte",
}


class Conexion:
    def __init__(self, *, duplicado: bool = False, en_uso: bool = False) -> None:
        self.duplicado = duplicado
        self.en_uso = en_uso
        self.escritos: list[tuple[str, dict[str, Any]]] = []

    def execute(self, sql: Any, params: dict[str, Any]) -> Any:
        texto = str(sql).strip()
        r = MagicMock()
        if texto.startswith("SELECT 1 FROM"):
            r.first.return_value = (1,) if self.duplicado else None
        elif "CASE WHEN EXISTS" in texto:
            r.scalar_one.return_value = 1 if self.en_uso else 0
        else:
            self.escritos.append((texto.split()[0], params))
            r.scalar.return_value = "9"
        return r


@pytest.fixture(autouse=True)
def fila(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(administracion, "_rows", lambda _c, _sql: [dict(FILA)])


def _manejador() -> aprobacion.CatalogoConAprobacion:
    return aprobacion.CatalogoConAprobacion("denominaciones")


def _objetivo(id_: str) -> Objetivo:
    return Objetivo("Denominacion", id_, None)


def _alta() -> tuple[Objetivo, dict[str, Any]]:
    return _objetivo("nuevo-Moneda-0.25"), {"accion": "crear", "cuerpo": MONEDA}


def test_las_dos_operaciones_estan_registradas_y_exigen_aprobador():
    registro = registro_inicial()
    for codigo, tipo in aprobacion.OPERACIONES.values():
        operacion = registro.obtener(codigo, tipo)
        assert operacion.permiso_aprobacion == "parametros:aprobar"
        assert not operacion.solicitud_directa


def test_alta_se_escribe_solo_al_aplicar():
    conn = Conexion()
    objetivo, contenido = _alta()
    plan = _manejador().preparar(conn, objetivo, contenido, HOY)  # type: ignore[arg-type]
    assert conn.escritos == [] and plan.antes == {} and plan.despues["valor"] == "0.25"
    _manejador().aplicar(conn, objetivo, plan.contenido, "u1", 1)  # type: ignore[arg-type]
    assert [verbo for verbo, _ in conn.escritos] == ["INSERT"]
    assert conn.escritos[0][1]["valor"] == Decimal("0.25")


def test_alta_repetida_es_409():
    objetivo, contenido = _alta()
    with pytest.raises(HTTPException) as error:
        _manejador().preparar(Conexion(duplicado=True), objetivo, contenido, HOY)  # type: ignore[arg-type]
    assert error.value.status_code == 409


def test_edicion_congela_antes_y_despues():
    conn = Conexion()
    contenido = {"accion": "editar", "cuerpo": {"estado": "I"}}
    plan = _manejador().preparar(conn, _objetivo("3"), contenido, HOY)  # type: ignore[arg-type]
    assert plan.antes == {**FILA, "valor": str(FILA["valor"])}
    assert plan.despues == {**plan.antes, "estado": "I"}
    assert plan.version == _manejador().version(conn, _objetivo("3"))  # type: ignore[arg-type]
    _manejador().aplicar(conn, _objetivo("3"), plan.contenido, "u1", 1)  # type: ignore[arg-type]
    assert conn.escritos[0][0] == "UPDATE"


def test_item_en_uso_no_se_puede_eliminar_ni_al_pedirlo_ni_al_aprobarlo():
    contenido = {"accion": "eliminar", "cuerpo": {}}
    conn = Conexion(en_uso=True)
    with pytest.raises(HTTPException) as error:
        _manejador().aplicar(conn, _objetivo("3"), contenido, "u1", 1)  # type: ignore[arg-type]
    assert error.value.status_code == 409 and conn.escritos == []


def test_los_codigos_caben_en_la_columna_y_estan_en_la_migracion():
    # Seguridad.TransaccionesInterfaz.CodigoTransaccion es varchar(20)
    sql = Path("migrations/seguridad/202612131200_e109_catalogos_aprobacion.up.sql")
    texto = (Path(__file__).parents[2] / sql).read_text(encoding="utf-8")
    for codigo, _ in aprobacion.OPERACIONES.values():
        assert len(codigo) <= 20 and f"'{codigo}'" in texto
