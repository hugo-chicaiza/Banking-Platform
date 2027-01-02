"""El proveedor de llaves y la lista de exclusión pertenecen al servidor."""

import hmac
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field

from cryptography.exceptions import InvalidKey
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

DIA = 86400


def derivar(clave: str) -> str:
    kdf = Argon2id(
        salt=secrets.token_bytes(16),
        length=32,
        iterations=2,
        lanes=1,
        memory_cost=19456,
    )
    return kdf.derive_phc_encoded(clave.encode())


def coincide(clave: str, valor: str) -> bool:
    try:
        Argon2id.verify_phc_encoded(clave.encode(), valor)
        return True
    except InvalidKey:
        return False


def codigo() -> str:
    return f"{secrets.randbelow(100_000_000):08d}"


@dataclass(frozen=True)
class Politica:
    excluida: Callable[[str], bool]
    minimo: int = 12
    vigencia: int = 300
    empresa: bool = False

    def __post_init__(self):
        if not 12 <= self.minimo <= 128 or not 1 <= self.vigencia <= 600:
            raise ValueError("Política fuera de los límites del canal")

    def evaluar(self, clave: str, usuario: str) -> str | None:
        if not self.minimo <= len(clave) <= 128:
            return f"Usa entre {self.minimo} y 128 caracteres."
        if not any(c.isalpha() for c in clave) or not any(c.isdecimal() for c in clave):
            return "Incluye letras y números."
        if any(
            p in clave.casefold() for p in (usuario.casefold(), "enquo", "cooperativa")
        ):
            return "Evita tu usuario y el nombre de la institución."
        if self.excluida(clave):
            return "Esta clave es común o figura en una filtración."
        return None


@dataclass(frozen=True, repr=False)
class Secretos:
    cifrador: Fernet
    llave: bytes = field(repr=False)

    def mac(self, entidad: int, uso: str, valor: str) -> str:
        return hmac.digest(
            self.llave, f"{entidad}:{uso}:{valor}".encode(), "sha256"
        ).hex()

    def cifrar(self, valor: str) -> str:
        return self.cifrador.encrypt(valor.encode()).decode()

    def abrir(self, valor: str) -> str:
        return self.cifrador.decrypt(valor.encode()).decode()
