"""Laboratorio desechable. python -m scripts.seg_i08_local"""

import secrets
import sys

import uvicorn
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from app.core.database.entidad import Entidad
from app.modules.socios.api import crear_app
from app.modules.socios.canal import Canal, Entrega
from app.modules.socios.credenciales import Politica, Secretos
from app.modules.socios.tablas import esquema


def laboratorio(enviar, reloj=None):
    motor = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
        execution_options={"schema_translate_map": {"Clientes": None}},
        hide_parameters=True,
    )
    esquema.create_all(motor)
    secretos = Secretos(Fernet(Fernet.generate_key()), secrets.token_bytes(32))
    # Muestra solo para QA. La cuenta institucional deberá inyectar el control de claves filtradas.
    politica = Politica(
        lambda v: v.casefold().startswith(
            ("password", "contraseña", "qwerty", "123456")
        )
    )
    return Canal(
        motor,
        Entidad(1),
        secretos,
        politica,
        enviar,
        **({"reloj": reloj} if reloj else {}),
    )


def main():
    # Nunca se conecta a las bases del proyecto ni acepta cuentas reales.
    def bandeja(e: Entrega):
        print(f"[SIMULACIÓN] {e.tipo} > {e.destino} | {e.contenido}", flush=True)

    if not sys.stdout.isatty():
        raise SystemExit("Abre una terminal interactiva privada para la simulación.")
    canal = laboratorio(bandeja)
    token = canal.invitar(
        1, "socioqa", "0000000000", "+593990000000", "socio@example.invalid"
    )
    print(
        "Solo datos ficticios. Usuario socioqa. Invitación de 24 horas",
        token,
        flush=True,
    )
    uvicorn.run(
        crear_app(canal, "http://127.0.0.1:5173"),
        host="127.0.0.1",
        port=8472,
        access_log=False,
        proxy_headers=False,
    )


if __name__ == "__main__":
    main()
