"""Fuga entre dos entidades contra SQL Server: corre `scripts.probar_fuga` sobre una copia
desechable con la fase 4 aplicada (ver ese módulo). Escribe en ella.

    FUGA_ODBC="<cadena ODBC de administrador de la copia>" pytest <este archivo>

Una vez por base. Sin FUGA_ODBC se salta; no usa Settings ni .env. El mismo guion corre en
`restaurar-bd.yml` (modo=ensayo).
"""

import os

import pytest

from scripts import probar_fuga
from scripts.ensayo_multientidad import solo_sin_datos


@pytest.mark.skipif(
    not os.environ.get("FUGA_ODBC"), reason="Sin base desechable (FUGA_ODBC)."
)
def test_ninguna_entidad_alcanza_datos_de_otra(capsys):
    codigo = probar_fuga.main()
    salida = capsys.readouterr().out
    # 2 solo se admite si lo único sin probar son tablas vacías
    assert codigo == 0 or (codigo == 2 and solo_sin_datos(salida)), salida
