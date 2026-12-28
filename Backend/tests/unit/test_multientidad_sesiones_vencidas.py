"""El cierre de sesiones por tiempo usa los límites de cada cooperativa."""

from contextlib import contextmanager
from unittest.mock import MagicMock

from app.core.database import entidad
from app.core.database.entidad import Entidad
from app.core.tareas import catalogo
from app.modules.auth import sesiones_tarea

DOS = [Entidad(1, "org_uno"), Entidad(2, "org_dos")]
# Minutos de inactividad permitidos por cooperativa
LIMITES = {1: 15, 2: 60}


def test_cada_cooperativa_cierra_solo_sus_sesiones_con_su_limite(monkeypatch):
    # (cooperativa, minutos sin actividad) -> abierta
    abiertas = {(1, 30): True, (2, 30): True}

    def execute(sql, parametros):
        assert "IdEntidad = :entidad" in str(sql)
        vencidas = [
            s
            for s, abierta in abiertas.items()
            if abierta
            and s[0] == parametros["entidad"]
            and s[1] >= parametros["minutos"]
        ]
        abiertas.update(dict.fromkeys(vencidas, False))
        return MagicMock(scalar_one=lambda: len(vencidas))

    @contextmanager
    def begin():
        yield MagicMock(execute=execute)

    monkeypatch.setattr(sesiones_tarea, "get_engine", lambda _: MagicMock(begin=begin))
    monkeypatch.setattr(
        sesiones_tarea, "limites_sesion", lambda: (LIMITES[entidad.id_actual()], 8)
    )
    monkeypatch.setattr(catalogo, "entidades_activas", lambda: DOS)

    for cooperativa in catalogo.entidades_de("SES_CIERRE_VENCIDAS"):
        with entidad.en_entidad(cooperativa):
            sesiones_tarea.ejecutar()

    assert abiertas == {(1, 30): False, (2, 30): True}
