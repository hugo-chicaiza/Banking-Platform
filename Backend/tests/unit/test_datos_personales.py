"""Control de datos personales del pipeline (.github/datos_personales.py).

Los números se arman al ejecutar: escritos enteros, el propio control los marcaría.
"""

import runpy
from pathlib import Path
from types import SimpleNamespace

import pytest

_RUTA = Path(__file__).resolve().parents[3] / ".github" / "datos_personales.py"
control = SimpleNamespace(**runpy.run_path(str(_RUTA)))


def _cedula(cuerpo: str) -> str:
    return next(cuerpo + str(d) for d in range(10) if control.cedula(cuerpo + str(d)))


def _tarjeta(cuerpo: str) -> str:
    return next(cuerpo + str(d) for d in range(10) if control.luhn(cuerpo + str(d)))


CEDULA = _cedula("17" + "1234567")
TARJETA = _tarjeta("4" + "53201511283036"[:14])


@pytest.mark.parametrize(
    "linea",
    [
        f'cedula = "{CEDULA}"',
        f"ruc: {CEDULA}001",
        f"socio {CEDULA[:9]}-{CEDULA[9]}.",
        f"PAN={TARJETA}",
        "tarjeta " + " ".join(TARJETA[i : i + 4] for i in range(0, 16, 4)),
    ],
)
def test_marca_el_dato(linea):
    assert list(control.hallazgos(linea))


@pytest.mark.parametrize(
    "linea",
    [
        f'cedula = "99{CEDULA[2:]}"',  # provincia inexistente: la convención sintética
        f"cedula = {CEDULA[:9]}{(int(CEDULA[9]) + 1) % 10}",  # dígito verificador malo
        f'cedula = "{CEDULA}"  # {control.MARCA}',
        "PAN=" + "4" + "1" * 15,  # número de prueba de la marca
        f"sha-{CEDULA}abc",
        f"monto = 1.{CEDULA}",
        "cuenta = 0000000000",
    ],
)
def test_no_marca(linea):
    assert not list(control.hallazgos(linea))


# Las líneas se arman aquí: escritas enteras, el propio control las marcaría
_CLAVE = "Zx9" + "kQ2mLp"
_PWD = "P" + "wd="
_MONGO = "mongo" + "db+srv://app:"
_SQLCMD = "sql" + "cmd -S srv -U sa "
_ENV = "SQLCMD" + "PASSWORD"
_LOGIN = "CREATE " + "LOGIN app WITH "
_PASS = "PASS" + "WORD"


@pytest.mark.parametrize(
    "linea",
    [
        f"Server=db;Uid=sa;{_PWD}{_CLAVE};Encrypt=yes",
        f"Server=db;User Id=sa;{_PASS.title()}={_CLAVE}",
        f"{_SQLCMD}-P {_CLAVE} -Q x",
        f'{_SQLCMD}-P "{_CLAVE}"',
        f"export {_ENV}={_CLAVE}",
        f"  {_ENV}: {_CLAVE}",
        f"uri = '{_MONGO}{_CLAVE}@cluster/db'",
        f"{_LOGIN}{_PASS} = '{_CLAVE}';",
        f"    WITH {_PASS} = N'{_CLAVE}'",
        f"id_{CEDULA}",
        f"No.{CEDULA}",
    ],
)
def test_marca_la_contrasena_o_el_dato(linea):
    assert list(control.hallazgos(linea))


@pytest.mark.parametrize(
    "linea",
    [
        f"Server=db;Uid=sa;{_PWD}${{SA_PASSWORD}};Encrypt=no",
        f'f"Uid={{u}};{_PWD}{{clave}};"',
        f'"{_PWD}" + os.environ["DB_PASSWORD"]',
        f'{_SQLCMD}-P "$SA_PASSWORD" -C',
        f"{_SQLCMD}-P $(Clave)",
        f"{_SQLCMD}-p 1433",
        f'export {_ENV}="$SA_PASSWORD"',
        f"  {_ENV}: ${{{{ secrets.SA }}}}",
        f'env["{_ENV}"] = password',
        f'env={{"{_ENV}": password}}',
        f"{_MONGO}${{MONGO_PASSWORD}}@cluster/db",
        f"{_MONGO}{{quote_plus(clave)}}@cluster/db",
        f"{_LOGIN}{_PASS} = '$(Clave)';",
        "password = settings.cooperativa_db_password",
    ],
)
def test_no_marca_variables(linea):
    assert not list(control.hallazgos(linea))


_DIFICIL = "P@ss" + "w0rd123"
_PG = "PG" + "PASSWORD"
_PGURI = "postgres" + "ql://app:"


@pytest.mark.parametrize(
    "clave", [_DIFICIL, f"P;{_DIFICIL}", f"${_DIFICIL}", f"({_DIFICIL}"]
)
@pytest.mark.parametrize(
    "linea",
    [
        'Server=db;Uid=sa;{pwd}"{clave}";Encrypt=yes',
        "Server=db;Uid=sa;{pwd}{{{clave}}};Encrypt=yes",
        "{sqlcmd}-P '{clave}' -Q x",
        "export {env}='{clave}'",
        "export {pg}='{clave}'",
        "uri = '{mongo}{clave}@cluster/db'",
        "{pguri}{clave}@localhost:5432/db",
        "{login}{palabra} = '{clave}';",
    ],
)
def test_marca_claves_con_simbolos(linea, clave):
    texto = linea.format(
        pwd=_PWD,
        sqlcmd=_SQLCMD,
        env=_ENV,
        pg=_PG,
        mongo=_MONGO,
        pguri=_PGURI,
        login=_LOGIN,
        palabra=_PASS,
        clave=clave,
    )
    assert list(control.hallazgos(texto))


@pytest.mark.parametrize(
    "variable",
    [
        "$CLAVE",
        "$env:CLAVE",
        "${CLAVE}",
        "$(cat /run/clave)",
        "%CLAVE%",
        "<clave>",
        "{clave}",
        "{{{os.environ['CLAVE']}}}",
    ],
)
@pytest.mark.parametrize(
    "linea",
    [
        f"Server=db;{_PWD}{{v}};x",
        f"{_SQLCMD}-P {{v}} -C",
        f'export {_PG}="{{v}}"',
        f"{_PGURI}{{v}}@localhost/db",
    ],
)
def test_no_marca_ninguna_forma_de_variable(linea, variable):
    assert not list(control.hallazgos(linea.replace("{v}", variable)))


def test_no_marca_un_argumento_de_llamada():
    assert not list(control.hallazgos("f(pwd=_CLAVE, user=u)"))
    assert not list(control.hallazgos("conectar(pwd=settings.clave)"))


def test_cedula_con_siglas_o_con_puntos():
    puntos = f"{CEDULA[:3]}.{CEDULA[3:6]}.{CEDULA[6:9]}-{CEDULA[9]}"
    for linea in (f"CED{CEDULA}", f"ci{CEDULA}", puntos):
        assert list(control.hallazgos(linea)), linea[:3]
    # Un importe con separador de miles no es una cédula
    miles = f"{CEDULA[0]}.{CEDULA[1:4]}.{CEDULA[4:7]}.{CEDULA[7:]}"
    assert not list(control.hallazgos(miles))


def test_solo_lee_las_lineas_agregadas():
    diff = (
        "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1 +7,2 @@\n-vieja\n+una\n+++ dos\n"
        "diff --git a/package-lock.json b/package-lock.json\n+++ b/package-lock.json\n@@ -0,0 +1 @@\n+tres\n"
    )
    assert list(control.agregadas(diff)) == [("x.py", 7, "una"), ("x.py", 8, "++ dos")]


_ARROBA = "@"  # las direcciones se arman aquí por la misma razón


@pytest.mark.parametrize(
    "direccion",
    [
        ("ana.perez", "correo.ec"),
        ("j_lopez+x", "empresa.com.ec"),
        ("ab", "dominio.io"),
        ("persona", "example.ec"),
    ],
)
def test_marca_el_correo(direccion):
    correo = _ARROBA.join(direccion)
    assert [c for _, c in control.hallazgos(f'email = "{correo}",')] == [
        "correo de una persona"
    ]


@pytest.mark.parametrize(
    "linea",
    [
        "x{a}example.com y x{a}sub.example.org",
        "qa{a}lab.invalid, qa{a}x.test, qa{a}y.local, qa{a}z.example",
        "no-reply{a}empresa.com 1+u{a}users.noreply.github.com",
        "git{a}github.com:org/repo.git",
        'src="logo{a}2x.png"',
        "a{a}dominio.com ab{a}localhost ab{a}b.c",
        "actions/checkout{a}v4 paquete{a}1.2.3",
        "https://usuario:$CLAVE{a}servidor.com/x",
    ],
)
def test_no_marca_lo_que_no_es_correo_de_nadie(linea):
    assert not list(control.hallazgos(linea.replace("{a}", _ARROBA)))


def test_un_correo_que_contiene_noreply_no_es_de_no_respuesta():
    assert list(control.hallazgos(f"juanoreply{_ARROBA}empresa.com"))
    assert not list(control.hallazgos(f"noreply{_ARROBA}empresa.com"))


def test_los_dominios_de_datos_de_prueba_solo_se_admiten_en_pruebas():
    correo, clase = f"u3{_ARROBA}correo.ec", "correo de una persona"
    assert control.admitido_en_pruebas("Backend/tests/unit/test_x.py", correo, clase)
    assert control.admitido_en_pruebas("src/features/x/x.test.tsx", correo, clase)
    assert not control.admitido_en_pruebas("Backend/app/x.py", correo, clase)
    assert not control.admitido_en_pruebas(
        "Backend/tests/unit/test_x.py", f"ana{_ARROBA}empresa.com.ec", clase
    )
    assert not control.admitido_en_pruebas(
        "Backend/tests/unit/test_x.py",
        f"{_MONGO}{_CLAVE}{_ARROBA}correo.ec",
        "contraseña escrita",
    )
