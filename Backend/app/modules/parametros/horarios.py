"""Formato de los horarios de caja que se guardan como parámetros (E7-02). Sin BD.

- `CAJ_HORARIO_<DIA>` y `CAJ_HORARIO_FERIADO` (Texto): `CERRADO` o intervalos
  `HH:MM-HH:MM` separados por coma, en orden y sin cruces.
- `CAJ_HORARIO_EXCEPCIONES` (Lista): `AAAA-MM-DD <horario>`, una por fecha.

La hora inicial está incluida; la final, no.
"""

import re
from datetime import date, time

PREFIJO = "CAJ_HORARIO_"
EXCEPCIONES = PREFIJO + "EXCEPCIONES"
CERRADO = "CERRADO"
_HORA = r"(?:[01]\d|2[0-3]):[0-5]\d"
_INTERVALO = re.compile(rf"({_HORA})-({_HORA})", re.ASCII)
_FECHA = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)

Horario = list[tuple[time, time]]


def leer(valor: object) -> Horario:
    """Intervalos del día; vacío si está cerrado. ValueError si el formato no es válido."""
    if not isinstance(valor, str):
        raise TypeError("El horario debe ser texto.")
    if valor == CERRADO:
        return []
    horario: Horario = []
    for tramo in valor.split(","):
        partes = _INTERVALO.fullmatch(tramo)
        if partes is None:
            raise ValueError("El horario no tiene el formato HH:MM-HH:MM.")
        inicio, fin = (time.fromisoformat(p) for p in partes.groups())
        if inicio >= fin or (horario and inicio < horario[-1][1]):
            raise ValueError("Los intervalos deben estar en orden y sin cruces.")
        horario.append((inicio, fin))
    return horario


def leer_excepciones(valor: object) -> dict[date, Horario]:
    if not isinstance(valor, list):
        raise TypeError("Las excepciones deben ser una lista.")
    excepciones: dict[date, Horario] = {}
    for item in valor:
        texto, _, horario = str(item).partition(" ")
        if not _FECHA.fullmatch(texto):
            raise ValueError("La excepción debe empezar con una fecha AAAA-MM-DD.")
        fecha = date.fromisoformat(texto)
        if fecha in excepciones:
            raise ValueError("Hay dos excepciones para la misma fecha.")
        excepciones[fecha] = leer(horario)
    return excepciones


def validar(clave: str, valor: object) -> None:
    """Comprueba el valor si la clave es de un horario; las demás no se tocan."""
    if clave == EXCEPCIONES:
        leer_excepciones(valor)
    elif clave.startswith(PREFIJO):
        leer(valor)
