#!/usr/bin/env python3
"""Falla si el cambio agrega un dato personal real o una contraseña escrita.

  python datos_personales.py      # líneas agregadas desde donde la rama se separó de origin/develop

Datos personales: cédula ecuatoriana, RUC de persona natural o número de tarjeta con dígito verificador válido, y
correo de estructura real (parte local de 2 o más caracteres, terminación de 2 o más letras) en un dominio que no
sea de ejemplo o reservado (example.com/org/net, .test, .invalid, .local, .localhost, .example) ni de no-respuesta.
En archivos de pruebas se admiten además los dominios que ya usan sus datos (DOMINIOS_DE_PRUEBAS).
Los nombres de persona no se buscan: un nombre inventado y uno real tienen la misma forma.
Contraseñas: en una cadena de conexión, en la línea de órdenes o las variables de sqlcmd y PostgreSQL, en una URI
de MongoDB o PostgreSQL y al crear o cambiar un usuario o login de SQL. Una variable ($X, ${X}, $(X), {x}, %X%, <x>)
no es una contraseña.

No marca lo que ya está en la base ni los números de prueba de las marcas de tarjeta. Un dato inventado que el
control confunda con uno real se declara en la misma línea con `dato-sintetico`, a la vista del revisor. Nunca
imprime el valor.
"""

import re
import subprocess
import sys

MARCA = "dato-sintetico"
BASE = "origin/develop"
OMITIDOS = re.compile(r"(^|/)(package-lock\.json|requirements[\w-]*\.txt)$")
# Números de prueba publicados por las marcas y pasarelas: no son de nadie
TARJETAS_DE_PRUEBA = {
    "4111111111111111",
    "4012888888881881",
    "4242424242424242",
    "4000000000000002",
    "4222222222222",
    "5555555555554444",
    "5105105105105100",
    "2223003122003222",
    "378282246310005",
    "371449635398431",
    "6011111111111117",
    "6011000990139424",
    "30569309025904",
    "38520000023237",
}
# Seguidos o agrupados como se imprimen (4-4-4-4, 4-6-5, o con puntos). Un guion bajo, un punto de abreviatura o las
# siglas CED, CI o RUC delante no los esconden; pegados a otras letras o como decimales, no son un identificador
NUMERO = re.compile(
    r"(?:(?<![A-Za-z0-9])(?<!\d\.)|(?<=(?<![A-Za-z])CED)|(?<=(?<![A-Za-z])CI)|(?<=(?<![A-Za-z])RUC))"
    r"(?:\d{4}([ .-])\d{4}\1\d{4}\1\d{1,4}|\d{4}([ -])\d{6}\2\d{4,5}|\d{3}\.\d{3}\.\d{3}-\d"
    r"|\d{10}-001|\d{9}-\d|\d{10,19})"
    r"(?![A-Za-z0-9]|\.\d)",
    re.IGNORECASE,
)
# Lo que sigue a `=`, `-P` o `usuario:`. Entre comillas, sin empezar por espacio ni por un operador (así no se toma
# como valor lo que viene después de cerrar una cadena); sin comillas, hasta el espacio, la comilla o el `;`
_VALOR = r"""(?:"(?P<doble>[^\s+,;)"][^"]*)"|'(?P<simple>[^\s+,;)'][^']*)'|(?P<suelto>\{[^{}\n]*\}|[^\s"';]+))"""
CONTRASENAS = tuple(
    re.compile(patron, re.IGNORECASE)
    for patron in (
        # Cadena de conexión
        rf"(?:;\s*(?:pwd|password)|\bpwd)={_VALOR}",
        rf"\bsqlcmd\b.*?\s(?-i:-P)\s*{_VALOR}",
        rf"""\b(?:SQLCMD|PG)PASSWORD(?:["']?\s*=\s*|["']\s*:\s*(?=["'])|:\s*(?=\S+\s*$)){_VALOR}""",
        # La contraseña puede llevar @: llega hasta la última antes del servidor
        r"""\b(?:mongodb(?:\+srv)?|postgres(?:ql)?(?:\+\w+)?)://[^\s/:@"']*:(?P<suelto>[^\s"'/]+)@""",
        r"""(?:\b(?:create|alter)\s+(?:user|login)\b.*?|^\s*(?:with\s+)?)\bpassword\s*=\s*N?'(?P<simple>[^\s+'][^']*)'""",
    )
)
# Variables, marcadores y expresiones: no son una contraseña escrita
VARIABLE = re.compile(
    r"""\$[({].*"""  # $(...) y ${...}
    r"""|\$[A-Za-z_][\w:.]*(\[.*\])?"""  # $VAR, $env:VAR
    r"""|%\w+%|%[sd]|%\(\w+\)s|<[^>]*>|\*+|\.+"""
    r"""|\{+([A-Za-z_][\w.\[\]()'"]*)?\}+"""  # {x} de una f-string
    r"""|\([A-Za-z]+-\w+.*"""  # (Get-Secret ...)
    r"""|\{*[A-Za-z_][\w.]*[\[(].*"""  # os.environ[...], funcion(...), {{{x[...
)


def es_variable(valor: str) -> bool:
    if len(valor) < 3 or re.fullmatch(
        r"[A-Za-z_][\w.]*[,)]+", valor
    ):  # pwd=nombre, en una llamada
        return True
    return VARIABLE.fullmatch(valor.rstrip("),`\\")) is not None


PREFIJOS = re.compile(
    r"4(\d{12}|\d{15}|\d{18})|(5[1-5]|222[1-9]|22[3-9]\d|2[3-6]\d\d|27[01]\d|2720)\d+|3[47]\d{13}"
    r"|3(0[0-5]|[68])\d{11,12}|(6011|65\d\d)\d{12}"
)


CORREO = re.compile(
    r"(?<![A-Za-z0-9._%+-])(?=[A-Za-z0-9._%+-]{2,}@)[A-Za-z0-9_%+-]+(?:\.[A-Za-z0-9_%+-]+)*"
    r"@(?P<dominio>(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,})(?![A-Za-z0-9-])"
)
# Dominios de ejemplo o reservados, y lo que tiene `@` sin ser un correo (logo@2x.png, git@servidor)
NO_PERSONAL = re.compile(
    r"(?:(?:^git@)|(?:^(?:no-?reply|do-?not-?reply)@)|(?:[@.]no-?reply\.)|(?:[@.](?:example\.(?:com|org|net)|test|invalid|local|localhost|example|png|jpe?g|gif|svg|webp)$))",
    re.IGNORECASE,
)


# Dominios de los datos de prueba anteriores a la regla: se admiten solo en archivos de pruebas
DOMINIOS_DE_PRUEBAS = {"correo.ec", "correo.com", "ejemplo.com"}
ARCHIVO_DE_PRUEBAS = re.compile(
    r"(?:(?:^|/)(?:tests?|e2e|__tests__)/)|(?:\.(?:test|spec)\.[jt]sx?$)"
)


def admitido_en_pruebas(archivo: str, valor: str, clase: str) -> bool:
    # Solo correos: una contraseña que termine en uno de esos dominios no se esconde
    dominio = valor.rpartition("@")[2].lower()
    return (
        clase == "correo de una persona"
        and bool(ARCHIVO_DE_PRUEBAS.search(archivo))
        and dominio in DOMINIOS_DE_PRUEBAS
    )


def luhn(numero: str) -> bool:
    total = 0
    for i, c in enumerate(reversed(numero)):
        d = int(c) * (1 + i % 2)
        total += d - 9 if d > 9 else d
    return total % 10 == 0


def cedula(numero: str) -> bool:
    if not (1 <= int(numero[:2]) <= 24 or numero[:2] == "30") or int(numero[2]) > 5:
        return False
    total = sum(sum(divmod(int(c) * (2 - i % 2), 10)) for i, c in enumerate(numero[:9]))
    return (10 - total % 10) % 10 == int(numero[9])


def tipo(numero: str) -> str | None:
    if len(set(numero)) == 1:
        return None
    if len(numero) == 10 and cedula(numero):
        return "cédula"
    if len(numero) == 13 and numero.endswith("001") and cedula(numero[:10]):
        return "RUC de persona natural"
    if PREFIJOS.fullmatch(numero) and numero not in TARJETAS_DE_PRUEBA and luhn(numero):
        return "número de tarjeta"
    return None


def hallazgos(linea: str):
    """(valor tal como está escrito, tipo) de cada dato personal o contraseña de la línea."""
    if MARCA in linea:
        return
    for patron in CONTRASENAS:
        for m in patron.finditer(linea):
            valor = next(v for v in m.groupdict().values() if v is not None)
            if not es_variable(valor):
                yield m.group().strip(), "contraseña escrita"
    for m in CORREO.finditer(linea):
        # En una URI, lo que precede a `@` es la credencial: la cubre el control de contraseñas
        if not NO_PERSONAL.search(m.group()) and not re.search(
            r"://[^\s/\"']*$", linea[: m.start()]
        ):
            yield m.group(), "correo de una persona"
    for m in NUMERO.finditer(linea):
        clase = tipo(re.sub(r"[ .-]", "", m.group()))
        if clase:
            yield m.group(), clase


def agregadas(diff: str):
    """(archivo, número de línea, texto) de cada línea agregada de un `git diff -U0`."""
    archivo, n, en_bloque = None, 0, False
    for linea in diff.split("\n"):
        if linea.startswith("diff --git "):
            archivo, en_bloque = None, False
        elif not en_bloque and linea.startswith("+++ "):
            archivo = linea[6:].rstrip("\t") if linea.startswith("+++ b/") else None
        elif linea.startswith("@@"):
            n, en_bloque = int(re.search(r"\+(\d+)", linea).group(1)), True
        elif en_bloque and linea.startswith("+"):
            if archivo and not OMITIDOS.search(archivo):
                yield archivo, n, linea[1:]
            n += 1


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-c", "core.quotePath=false", *args],
        check=False,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )


def main() -> None:
    # --text y sin NUL: también se revisan los scripts guardados en UTF-16
    diff = git("diff", "-U0", "--text", "--no-color", "--no-ext-diff", f"{BASE}...HEAD")
    if diff.returncode:  # sin la referencia no se revisó nada: no es un éxito
        sys.exit(f"::error::No se pudo comparar con {BASE}: {diff.stderr.strip()}")
    total = 0
    for archivo, n, texto in agregadas(diff.stdout.replace("\x00", "")):
        for valor, clase in hallazgos(texto):
            if admitido_en_pruebas(archivo, valor, clase):
                continue
            if git("grep", "-qF", "-e", valor, BASE).returncode == 0:
                continue
            total += 1
            print(f"::error file={archivo},line={n}::Posible {clase} en {archivo}:{n}")
    if total:
        sys.exit(
            f"{total} posible(s) dato(s) personal(es) o contraseña(s). Usa variables de entorno o datos sintéticos; si es\n"
            f"inventado, marca la línea con `{MARCA}`."
        )
    print("Datos personales y contraseñas: nada nuevo.")


if __name__ == "__main__":
    main()
