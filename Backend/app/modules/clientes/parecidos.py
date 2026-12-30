"""CLI-I02.4 · Nombres que suenan igual y teléfonos escritos de otra forma.

`clave_sonido` escribe un nombre como suena: González, Gonzales y Gonsalez dan la misma
clave. `repository.consultar_clientes` aplica estas reglas, en este orden, a los nombres
guardados: si cambias una aquí, cámbiala allí (las compara test_clientes_parecidos).
"""

import re
import unicodedata

# Letra por letra: sin tildes, seseo, B/V, Y/I y los signos como espacio.
LETRAS = "ÁÀÂÄÃÉÈÊËÍÌÎÏÓÒÔÖÕÚÙÛÜÑÇZVWY$%_[]^.,-/&()'"
SONIDOS = "AAAAAEEEEIIIIOOOOOUUUUNSSBBI" + " " * 14
# Después, por grupos. $ guarda el sonido de CH mientras se quita la H muda.
GRUPOS = (
    ("CHR", "KR"),
    ("CH", "$"),
    ("PH", "F"),
    ("H", ""),
    ("QU", "K"),
    ("Q", "K"),
    ("LL", "I"),
    ("CE", "SE"),
    ("CI", "SI"),
    ("C", "K"),
    ("GE", "JE"),
    ("GI", "JI"),
    (" X", " J"),
    ("DD", "D"),
    ("FF", "F"),
    ("KK", "K"),
    ("MM", "M"),
    ("NN", "N"),
    ("PP", "P"),
    ("SS", "S"),
    ("TT", "T"),
)
_TABLA = str.maketrans(LETRAS, SONIDOS)
_MINIMO_PALABRA = 3
PALABRAS = 6
MINIMO_DIGITOS = 7


def clave_sonido(nombre: str) -> str | None:
    """Las palabras del nombre como suenan, o None si son muy cortas para comparar."""
    clave = f" {unicodedata.normalize('NFC', nombre).upper()}".translate(_TABLA)
    for grupo, sonido in GRUPOS:
        clave = clave.replace(grupo, sonido)
    palabras = clave.split()
    # Con una o dos letras saldría media cartera.
    if max(map(len, palabras), default=0) < _MINIMO_PALABRA:
        return None
    return " ".join(palabras)


def patrones_sonido(nombre: str | None) -> list[str | None]:
    """Un LIKE por palabra buscada, para encontrarlas en cualquier orden. Si hay más de
    PALABRAS, la última lleva el resto. La clave ya no trae comodines."""
    clave = clave_sonido(nombre) if nombre else None
    palabras = clave.split(" ", PALABRAS - 1) if clave else []
    patrones: list[str | None] = [f"% {palabra}%" for palabra in palabras]
    return patrones + [None] * (PALABRAS - len(patrones))


def numero_nacional(telefono: str) -> str:
    """Los dígitos sin prefijos: +593 99 123 4567 y 0991234567 son el mismo número."""
    numero = re.sub(r"[^0-9+]", "", telefono)
    if numero.startswith("00"):
        numero = "+" + numero[2:]
    if numero.startswith("+593"):
        numero = numero[4:]
    elif len(numero) > 10:
        numero = numero.removeprefix("593")
    return numero.replace("+", "").removeprefix("0")
