#!/usr/bin/env python3
"""Falla si el cambio agrega una cédula ecuatoriana, un RUC de persona o un número de tarjeta con dígito válido.

  python datos_personales.py origin/develop      # líneas agregadas desde donde la rama se separó de esa referencia

No marca lo que ya está en la base ni los números de prueba de las marcas de tarjeta. Un dato inventado que por
casualidad valide se declara en la misma línea con `dato-sintetico`, a la vista del revisor. Nunca imprime el valor.
"""

import re
import subprocess
import sys

MARCA = "dato-sintetico"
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
# Seguidos o agrupados como se imprimen (4-4-4-4, 4-6-5); nunca pegados a letras ni a decimales
NUMERO = re.compile(
    r"(?<![\w.])(?:\d{4}([ -])\d{4}\1\d{4}\1\d{1,4}|\d{4}([ -])\d{6}\2\d{4,5}|\d{9}-\d|\d{10,19})(?!\w|\.\d)"
)
PREFIJOS = re.compile(
    r"4(\d{12}|\d{15}|\d{18})|(5[1-5]|222[1-9]|22[3-9]\d|2[3-6]\d\d|27[01]\d|2720)\d+|3[47]\d{13}"
    r"|3(0[0-5]|[68])\d{11,12}|(6011|65\d\d)\d{12}"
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
    """(valor tal como está escrito, tipo) de cada dato personal de la línea."""
    if MARCA in linea:
        return
    for m in NUMERO.finditer(linea):
        clase = tipo(re.sub(r"[ -]", "", m.group()))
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
    base = sys.argv[1]
    diff = git("diff", "-U0", "--no-color", "--no-ext-diff", f"{base}...HEAD")
    if diff.returncode:  # sin la referencia no se revisó nada: no es un éxito
        sys.exit(f"::error::No se pudo comparar con {base}: {diff.stderr.strip()}")
    total = 0
    for archivo, n, texto in agregadas(diff.stdout):
        for valor, clase in hallazgos(texto):
            if git("grep", "-qF", "-e", valor, base).returncode == 0:
                continue
            total += 1
            print(
                f"::error file={archivo},line={n}::Posible {clase} real en {archivo}:{n}"
            )
    if total:
        sys.exit(
            f"{total} posible(s) dato(s) personal(es). Usa datos sintéticos o marca la línea con `{MARCA}`."
        )
    print("Datos personales: nada nuevo.")


if __name__ == "__main__":
    main()
